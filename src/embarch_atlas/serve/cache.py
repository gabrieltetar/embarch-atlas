from __future__ import annotations

import argparse
import functools
import hashlib
import importlib.metadata
import json
import os
import pickle
import shutil
import stat
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..factstore import readers
from ..factstore import store as st
from . import stores as stores_mod
from .view import Index

ENV = "ATLAS_INDEX_CACHE"
FORMAT = 1
VIEW_DIR = "view"
FRESH_DIR = "fresh"
SUFFIX = ".pickle"
KEY_CHARS = 24
PART_CHARS = 16
STORE_FILES = (st.MANIFEST, *st.contract()["fact_files"], *st.contract()["content_files"], *st.contract()["unhashed_files"],
               readers.REQUEST)
PACKAGE = Path(__file__).resolve().parents[1]
CODE_SKIP = ("__pycache__",)
SYSTEM_DIRS = ("/proc", "/sys", "/dev")
CHUNK = 1 << 20
FILE, DIR, LINK, MISSING = "f", "d", "l", "x"
TARGET, SIZE, MODE, SHA = 1, 2, 5, 6
LISTING_EVENTS = ("os.listdir", "os.scandir")
STAT_FUNCS = ("stat", "lstat", "access", "readlink")
ACTIVE: list["Tracer"] = []
HOOKED: list[bool] = []


def warn(text: str) -> None:
    sys.stderr.write(f"embarch-atlas serve: index cache: {text}\n")
    sys.stderr.flush()


def file_sha(path: str | Path) -> str | None:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


@functools.lru_cache(maxsize=1)
def code_key() -> str:
    rows = [[p.relative_to(PACKAGE).as_posix(), file_sha(p)] for p in sorted(PACKAGE.rglob("*"))
            if p.is_file() and not any(part in CODE_SKIP for part in p.parts)]
    dists = sorted({(d.metadata["Name"] or "", d.version) for d in importlib.metadata.distributions()})
    return st.digest(st.canon([FORMAT, sys.version, rows, [list(d) for d in dists]]))


STORE_KEYS: dict[tuple, str] = {}


def store_key(root: Path) -> str:
    sig = []
    for name in STORE_FILES:
        try:
            s = os.stat(Path(root) / name)
            sig.append((name, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino))
        except OSError:
            sig.append((name,))
    memo = (str(root), tuple(sig))
    if memo not in STORE_KEYS:
        STORE_KEYS[memo] = st.digest(st.canon([[name, file_sha(Path(root) / name)] for name in STORE_FILES]))
    return STORE_KEYS[memo]


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def view_key(names: list[str], stores: list[st.Store], matched: bool) -> str:
    return st.digest(st.canon([code_key(), matched, [[n, store_key(s.root)] for n, s in zip(names, stores)]]))


def view_path(folder: Path, key: str) -> Path:
    return Path(folder) / VIEW_DIR / f"{key[:KEY_CHARS]}{SUFFIX}"


def save_view(folder: Path, state: stores_mod.State, ix: Index) -> Path:
    key = view_key(state.names, state.stores, state.matched)
    order = {id(s): i for i, s in enumerate(state.stores)}
    origin, state.origin = state.origin, {}
    try:
        data = pickle.dumps({"key": key, "state": state, "index": ix, "origin": [order[id(origin[id(f)])] for f in state.facts]},
                            protocol=pickle.HIGHEST_PROTOCOL)
    finally:
        state.origin = origin
    path = view_path(folder, key)
    atomic_write(path, data)
    return path


def load_view(folder: Path, p: stores_mod.Pick, held: Mapping[str, st.Store]) -> tuple[stores_mod.State, Index] | None:
    stores = [held[n] for n in p.names]
    key = view_key(p.names, stores, p.matched)
    path = view_path(folder, key)
    if not path.is_file():
        warn(f"no view entry {path.name} for the stores {', '.join(p.names)} as they are now; building the index in memory")
        return None
    try:
        got = pickle.loads(path.read_bytes())
    except Exception as e:
        warn(f"the view entry {path.name} is unreadable ({type(e).__name__}); building the index in memory")
        return None
    if got.get("key") != key:
        warn(f"the view entry {path.name} holds another key; building the index in memory")
        return None
    state, ix = got["state"], got["index"]
    state.origin = {id(f): state.stores[i] for f, i in zip(state.facts, got["origin"])}
    for s, now in zip(state.stores, stores):
        s.root = now.root
    state.names, state.head, state.label, state.held_labels = list(p.names), p.head, p.label, list(p.held_labels)
    return state, ix


def roots_key(roots: Mapping[str, Path]) -> list[list[str]]:
    return sorted([name, str(path)] for name, path in roots.items())


def entry_prefix(store: st.Store, roots: Mapping[str, Path]) -> str:
    return store_key(store.root)[:KEY_CHARS] + "-" + st.digest(st.canon([code_key(), roots_key(roots)]))[:PART_CHARS]


def inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def node(path: str, digest: bool = False) -> tuple:
    try:
        s = os.lstat(path)
    except OSError:
        return (MISSING,)
    target = None
    if stat.S_ISLNK(s.st_mode):
        target = os.readlink(path)
        try:
            s = os.stat(path)
        except OSError:
            return (LINK, target)
    if stat.S_ISDIR(s.st_mode):
        return (DIR, target)
    sha = file_sha(path) if digest and stat.S_ISREG(s.st_mode) else None
    return (FILE, target, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode, sha)


def tree(root: Path, digest_under: str | None = None) -> dict[str, tuple]:
    out: dict[str, tuple] = {}
    seen: set[str] = set()
    top_s = str(root)
    for top, dirs, files in os.walk(top_s, followlinks=True):
        real = os.path.realpath(top)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        dirs[:] = sorted(d for d in dirs if d not in readers.SKIPPED_DIRS)
        rel_top = os.path.relpath(top, top_s)
        for name in [*dirs, *sorted(files)]:
            p = os.path.join(top, name)
            digest = digest_under is not None and inside(os.path.realpath(p), digest_under)
            out[os.path.normpath(os.path.join(rel_top, name))] = node(p, digest)
    return out


def same_node(path: str, was: tuple, now: tuple) -> bool:
    if was[:SHA] == now[:SHA]:
        return True
    if was[0] != FILE or now[0] != FILE or was[SHA] is None or any(was[i] != now[i] for i in (TARGET, SIZE, MODE)):
        return False
    return file_sha(path) == was[SHA]


def tree_difference(root: str, was: Mapping[str, tuple], now: Mapping[str, tuple]) -> str | None:
    if was.keys() != now.keys():
        extra, gone = sorted(set(now) - set(was)), sorted(set(was) - set(now))
        return f"{os.path.join(root, (extra or gone)[0])} {'appeared' if extra else 'is gone'}"
    for rel, node_was in was.items():
        if not same_node(os.path.join(root, rel), node_was, now[rel]):
            return f"{os.path.join(root, rel)} differs"
    return None


def listing(path: str) -> list[str] | None:
    try:
        return sorted(os.listdir(path))
    except OSError:
        return None


def which(exe: str, cwd: str | None, env: Mapping[str, str] | None = None) -> str | None:
    if os.sep in exe:
        return os.path.normpath(os.path.join(cwd or os.getcwd(), exe))
    return shutil.which(exe, path=os.pathsep.join(os.get_exec_path(env)))


def audit(event: str, args: tuple) -> None:
    for t in ACTIVE:
        t.hook(event, args)


def text_of(raw: Any) -> str | None:
    if raw is None or isinstance(raw, int):
        return None
    try:
        return os.fsdecode(os.fspath(raw))
    except TypeError:
        return None


class Tracer:
    def __init__(self, covered: Iterable[str]):
        self.covered = sorted({r for c in covered for r in (os.path.normpath(c), os.path.realpath(c))})
        self.ignored = sorted({os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, str(PACKAGE))}
                              | {os.path.realpath(p) for p in sys.path if p and "site-packages" in p})
        self.paths: set[str] = set()
        self.dirs: set[str] = set()
        self.exes: dict[tuple[str, str | None], str | None] = {}
        self.saved: dict[str, Callable] = {}
        self.on = False

    def note(self, raw: Any, into: set[str], cwd: str | None = None) -> None:
        text = text_of(raw)
        if text is None:
            return
        path = os.path.normpath(os.path.join(cwd or os.getcwd(), text))
        if not any(inside(path, d) for d in (*SYSTEM_DIRS, *self.ignored)):
            into.add(path)

    def hook(self, event: str, args: tuple) -> None:
        if not self.on:
            return
        if event == "open":
            self.note(args[0], self.paths)
        elif event in LISTING_EVENTS:
            self.note(args[0] if args and args[0] is not None else ".", self.dirs)
        elif event == "subprocess.Popen":
            executable, argv, cwd, env = args
            argv = [argv] if text_of(argv) is not None else list(argv or [])
            where = text_of(cwd)
            exe = text_of(executable) or (text_of(argv[0]) if argv else None)
            if exe:
                self.exes[(exe, where)] = which(exe, where, env)
            for a in argv[1:]:
                text = text_of(a) or ""
                for cand in (text, text[2:] if text.startswith("-I") else ""):
                    if cand and os.path.lexists(os.path.join(where or os.getcwd(), cand)):
                        self.note(cand, self.paths, where)

    def wrapped(self, fn: Callable) -> Callable:
        def call(path, *a, **k):
            if self.on:
                self.note(path, self.paths)
            return fn(path, *a, **k)
        return call

    def __enter__(self) -> "Tracer":
        if not HOOKED:
            sys.addaudithook(audit)
            HOOKED.append(True)
        for name in STAT_FUNCS:
            self.saved[name] = getattr(os, name)
            setattr(os, name, self.wrapped(self.saved[name]))
        ACTIVE.append(self)
        self.on = True
        return self

    def __exit__(self, *exc) -> None:
        self.on = False
        ACTIVE.remove(self)
        for name, fn in self.saved.items():
            setattr(os, name, fn)

    def covers(self, path: str) -> bool:
        for cand in {path, os.path.realpath(path)}:
            for c in self.covered:
                if inside(cand, c) and not any(part in readers.SKIPPED_DIRS for part in Path(os.path.relpath(cand, c)).parts):
                    return True
        return False

    def record(self) -> dict:
        return {"paths": {p: node(p) for p in sorted(self.paths) if not self.covers(p)},
                "dirs": {d: listing(d) for d in sorted(self.dirs) if not self.covers(d)},
                "exes": [[exe, cwd, w, node(w, True) if w else None] for (exe, cwd), w in sorted(self.exes.items(), key=str)]}


def outside_difference(rec: Mapping[str, Any]) -> str | None:
    for p, was in rec["paths"].items():
        if not same_node(p, was, node(p)):
            return f"{p} differs"
    for d, was in rec["dirs"].items():
        if listing(d) != was:
            return f"the listing of {d} differs"
    for exe, cwd, w, was in rec["exes"]:
        if which(exe, cwd) != w or (w and not same_node(w, was, node(w))):
            return f"the program {exe} differs"
    return None


def computed(store: st.Store, roots: Mapping[str, Path]) -> dict:
    try:
        return {"seen": readers.versions(store, roots), "error": None}
    except Exception as e:
        return {"seen": None, "error": type(e).__name__}


def build_fresh(folder: Path, pairs: list[tuple[st.Store, Mapping[str, Path]]]) -> list[tuple[Path, dict]]:
    unique = sorted({str(p) for _, roots in pairs for p in roots.values()})
    with Tracer(unique) as t:
        results = [computed(s, roots) for s, roots in pairs]
    outside = t.record()
    trees: dict[tuple[str, str | None], dict] = {}
    out = []
    for (s, roots), result in zip(pairs, results):
        fw = roots.get("fw")
        under = os.path.realpath(fw) if fw is not None else None
        for p in {str(p) for p in roots.values()}:
            if (p, under) not in trees:
                trees[(p, under)] = tree(Path(p), under)
        mine = {p: trees[(p, under)] for p in sorted({str(p) for p in roots.values()})}
        entry = {"format": FORMAT, "code": code_key(), "store": store_key(s.root), "roots": roots_key(roots), "trees": mine,
                 "outside": outside, **result}
        body = st.digest(st.canon([mine, outside]))[:PART_CHARS]
        path = Path(folder) / FRESH_DIR / f"{entry_prefix(s, roots)}-{body}{SUFFIX}"
        atomic_write(path, pickle.dumps(entry, protocol=pickle.HIGHEST_PROTOCOL))
        out.append((path, entry))
    return out


class Fresh:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.trees: dict[tuple[str | None, str], dict[str, tuple]] = {}

    def current(self, stamp: str | None, root: str) -> dict[str, tuple]:
        if (stamp, root) not in self.trees:
            self.trees = {k: v for k, v in self.trees.items() if k[0] == stamp}
            self.trees[(stamp, root)] = tree(Path(root))
        return self.trees[(stamp, root)]

    def lookup(self, store: st.Store, roots: Mapping[str, Path], stamp: str | None) -> dict | None:
        prefix = entry_prefix(store, roots)
        held = self.folder / FRESH_DIR
        found = sorted(held.glob(f"{prefix}-*{SUFFIX}")) if held.is_dir() else []
        if not found:
            warn(f"no freshness entry {prefix} for the store at {store.root} as it is now; checking the tree in memory")
            return None
        why = None
        for path in found:
            try:
                entry = pickle.loads(path.read_bytes())
            except Exception as e:
                why = f"the freshness entry {path.name} is unreadable ({type(e).__name__})"
                continue
            if (entry.get("format"), entry.get("code"), entry.get("store"), entry.get("roots")) != \
                    (FORMAT, code_key(), store_key(store.root), roots_key(roots)):
                why = f"the freshness entry {path.name} holds another store, code or roots"
                continue
            why = next((d for r, was in entry["trees"].items() if (d := tree_difference(r, was, self.current(stamp, r)))), None) \
                or outside_difference(entry["outside"])
            if why is None:
                return entry
        warn(f"{why}; checking the tree in memory")
        return None


def build(a: argparse.Namespace) -> dict:
    from .server import from_args
    t0, c0 = time.monotonic(), time.process_time()
    srv = from_args(a)
    state = stores_mod.select(srv.stores(), srv.repo, srv.aliases)
    if state is None:
        raise SystemExit(f"no fact store under {srv.stores_dir}")
    out = {"view": str(save_view(a.out, state, Index(state)))}
    pairs = [(s, srv.fresh.roots(s)) for s in state.stores]
    out["fresh"] = [{"entry": str(path), "files": sum(len(t) for t in entry["trees"].values()),
                     "outside": {k: len(v) for k, v in entry["outside"].items()}, "error": entry["error"]}
                    for path, entry in build_fresh(a.out, pairs)]
    out["build_s"], out["build_cpu_s"] = round(time.monotonic() - t0, 2), round(time.process_time() - c0, 2)
    return out


def verify(a: argparse.Namespace) -> dict:
    from .server import from_args
    t0, c0 = time.monotonic(), time.process_time()
    srv = from_args(a)
    held = stores_mod.load_manifests(srv.stores_dir)
    p = stores_mod.pick(held, srv.repo, srv.aliases)
    got = load_view(a.out, p, held) if p is not None else None
    hits = []
    if got is not None:
        f, stamp = Fresh(a.out), stores_mod.tree_stamp(srv.repo)
        hits = [f.lookup(s, srv.fresh.roots(s), stamp) is not None for s in got[0].stores]
    return {"view_hit": got is not None, "fresh_hits": hits, "verify_s": round(time.monotonic() - t0, 2),
            "verify_cpu_s": round(time.process_time() - c0, 2)}


def add_arguments(p: argparse.ArgumentParser) -> None:
    from .server import add_arguments as server_arguments
    server_arguments(p)
    p.add_argument("--out", required=True, type=Path, help=f"the cache folder a server reads when {ENV} names it")
    p.add_argument("--verify", action="store_true", help="build nothing: say whether a server started now would use the entries")


def run(a: argparse.Namespace) -> int:
    print(json.dumps(verify(a) if a.verify else {**build(a), **verify(a)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m embarch_atlas.serve.cache")
    add_arguments(p)
    return run(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
