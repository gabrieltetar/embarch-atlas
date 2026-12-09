from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

from . import treehash as TH
from .platformlock import read_env

INDEX = "index.json"
LOCK = ".lock"
META = ".tree.json"
OBJECTS = "objects"
KEY_LEN = 12
CACHE_ENV = "EMBARCH_ATLAS_CACHE"
MISSING_SHOWN = 5


class StoreError(RuntimeError):
    pass


def product_store(fw: Path, configured: str | None = None) -> Path:
    if configured:
        return Path(configured).expanduser().resolve()
    base = Path(os.environ.get(CACHE_ENV) or Path.home() / ".cache" / "embarch-atlas")
    real = str(Path(fw).resolve())
    return base / f"{Path(real).name}-{hashlib.sha256(real.encode()).hexdigest()[:8]}" / "store"


@contextlib.contextmanager
def locked(store: Path):
    store.mkdir(parents=True, exist_ok=True)
    with open(store / LOCK, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def objects_repo(store: Path, project: str) -> Path:
    repo = store / OBJECTS / f"{project}.git"
    if not (repo / "HEAD").is_file():
        repo.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["git", "init", "-q", "--bare", str(repo)], capture_output=True, text=True, env=read_env())
        if r.returncode:
            raise StoreError(f"cannot make the object store {repo}: {r.stderr.strip()}")
    return repo


def _git(repo: Path, *argv: str, data: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", f"--git-dir={repo}", *argv], capture_output=True, input=data, env=read_env())


def keep_blobs(repo: Path, contents: dict[str, bytes]) -> None:
    for path, data in sorted(contents.items()):
        r = _git(repo, "hash-object", "-w", "--stdin", data=data)
        if r.returncode:
            raise StoreError(f"cannot keep {path} in {repo}: {r.stderr.decode().strip()}")


def entry_key(project: str, tree: str) -> str:
    return f"{project}/{tree[:KEY_LEN]}"


def entry_root(store: Path, project: str, tree: str) -> Path:
    return store / project / tree[:KEY_LEN]


def meta_path(store: Path, project: str, tree: str) -> Path:
    return store / project / f"{tree[:KEY_LEN]}{META}"


class Blobs:
    def __init__(self, repos: list[Path], contents: dict[str, bytes] | None = None):
        self.readers = [TH.BlobReader(r) for r in repos if r is not None and r.exists()]
        self.contents = contents or {}
        self.missing: list[tuple[str, str]] = []

    def get(self, path: str, oid: str) -> bytes | None:
        data = self.contents.get(path)
        if data is not None and TH.blob_id(data) == oid:
            return data
        for r in self.readers:
            try:
                return r.read(oid)
            except KeyError:
                continue
        self.missing.append((path, oid))
        return None

    def close(self) -> None:
        for r in self.readers:
            r.close()


def write_tree(dst: Path, flat: dict, blobs: Blobs) -> None:
    for path in sorted(flat):
        mode, oid = flat[path]
        f = dst / path
        f.parent.mkdir(parents=True, exist_ok=True)
        if mode == TH.GITLINK:
            f.mkdir(exist_ok=True)
            continue
        data = blobs.get(path, oid)
        if data is None:
            continue
        if mode == TH.SYMLINK:
            os.symlink(data.decode(), f)
            continue
        f.write_bytes(data)
        if mode == TH.EXECUTABLE:
            f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def read_meta(store: Path, project: str, tree: str) -> dict | None:
    m = meta_path(store, project, tree)
    if not m.is_file():
        cands = sorted((store / project).glob(f"{tree[:KEY_LEN]}*{META}")) if (store / project).is_dir() else []
        m = cands[0] if cands else m
    if not m.is_file():
        return None
    doc = json.loads(m.read_text(encoding="utf-8"))
    doc["flat"] = {k: tuple(v) for k, v in doc["flat"].items()}
    return doc


def verify(store: Path, project: str, tree: str) -> list[str]:
    meta = read_meta(store, project, tree)
    if meta is None:
        return [f"{entry_key(project, tree)}: no record of this entry"]
    d = entry_root(store, project, tree) / meta["dirname"]
    if not d.is_dir():
        return [f"{entry_key(project, tree)}: not on disk"]
    problems = []
    seen = set()
    for root, dirs, files in os.walk(d):
        for name in files + [x for x in dirs if (Path(root) / x).is_symlink()]:
            f = Path(root) / name
            rel = f.relative_to(d).as_posix()
            seen.add(rel)
            want = meta["flat"].get(rel)
            if want is None:
                problems.append(f"{rel}: not in the tree")
                continue
            st = f.lstat()
            data = os.readlink(f).encode() if stat.S_ISLNK(st.st_mode) else f.read_bytes()
            if (TH.file_mode(st), TH.blob_id(data)) != (want[0], want[1]):
                problems.append(f"{rel}: differs from the tree")
    for rel, (mode, _) in meta["flat"].items():
        if mode != TH.GITLINK and rel not in seen:
            problems.append(f"{rel}: missing")
    return sorted(problems)


def _index(store: Path) -> dict:
    f = store / INDEX
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"entries": {}}


def _write_index(store: Path, doc: dict) -> None:
    tmp = store / f"{INDEX}.tmp-{os.getpid()}"
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, store / INDEX)


def note(store: Path, key: str, **fields) -> None:
    doc = _index(store)
    doc["entries"].setdefault(key, {}).update(fields)
    _write_index(store, doc)


def _build(store: Path, project: str, dirname: str, meta: dict, blobs: Blobs) -> Path:
    tree = meta["tree"]
    final = entry_root(store, project, tree)
    tmp = store / project / f".tmp-{tree[:KEY_LEN]}-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    write_tree(tmp / dirname, meta["flat"], blobs)
    if blobs.missing:
        shutil.rmtree(tmp, ignore_errors=True)
        shown = ", ".join(f"{p} ({o[:12]})" for p, o in blobs.missing[:MISSING_SHOWN])
        raise StoreError(f"{entry_key(project, tree)}: {len(blobs.missing)} objects are in neither the atlas's object store "
                         f"nor a clone given: {shown}{', …' if len(blobs.missing) > MISSING_SHOWN else ''}; restore it with "
                         f"a clone that holds {meta['sha'][:12]}")
    if final.exists():
        shutil.rmtree(final)
    os.rename(tmp, final)
    return final / dirname


def materialize(store: Path, project: str, dirname: str, clone: Path, sha: str, patches: list[dict],
                scratch: Path | None = None) -> dict:
    exp = TH.expected_state(clone, sha, patches, scratch_root=scratch, keep_contents=True)
    if exp["tree"] is None:
        why = exp.get("unverified") or (f"patch {exp['failed']['patch']} does not apply" if exp.get("failed") else "no tree")
        raise StoreError(f"{project} at {sha[:12]}: {why}")
    tree = exp["tree"]
    key = entry_key(project, tree)
    with locked(store):
        meta = read_meta(store, project, tree)
        path = entry_root(store, project, tree) / dirname
        if meta is not None and path.is_dir() and not verify(store, project, tree):
            note(store, key, project=project, tree=tree, sha=sha, on_disk=True)
            return {"entry": key, "tree": tree, "path": path, "made": False}
        repo = objects_repo(store, project)
        keep_blobs(repo, exp["contents"])
        meta = {"project": project, "dirname": dirname, "sha": sha, "tree": tree,
                "patches": [p.get("path") for p in patches], "applied": exp["applied"], "carried": exp["carried"],
                "flat": {k: list(v) for k, v in sorted(exp["flat"].items())}}
        meta_path(store, project, tree).parent.mkdir(parents=True, exist_ok=True)
        meta_path(store, project, tree).write_text(json.dumps(meta, sort_keys=True) + "\n", encoding="utf-8")
        meta["flat"] = exp["flat"]
        blobs = Blobs([clone, repo], exp["contents"])
        try:
            path = _build(store, project, dirname, meta, blobs)
        finally:
            blobs.close()
        note(store, key, project=project, tree=tree, sha=sha, on_disk=True)
    return {"entry": key, "tree": tree, "path": path, "made": True}


def restore(store: Path, project: str, tree: str, clone: Path | None = None) -> Path:
    with locked(store):
        meta = read_meta(store, project, tree)
        if meta is None:
            raise StoreError(f"{entry_key(project, tree)}: the store has no record of this entry")
        if not verify(store, project, meta["tree"]):
            return entry_root(store, project, meta["tree"]) / meta["dirname"]
        blobs = Blobs([clone, objects_repo(store, project)])
        try:
            path = _build(store, project, meta["dirname"], meta, blobs)
        finally:
            blobs.close()
        note(store, entry_key(project, meta["tree"]), on_disk=True)
    return path


def remove(store: Path, project: str, tree: str) -> None:
    with locked(store):
        root = entry_root(store, project, tree)
        if root.exists():
            shutil.rmtree(root)
        note(store, entry_key(project, tree), on_disk=False)


FETCH_TIMEOUT_S = 600
KEEP = 2


def fetch(store: Path, project: str, url: str, revision: str, timeout: int = FETCH_TIMEOUT_S) -> str:
    from .platformlock import FULL_SHA, rev_parse
    repo = objects_repo(store, project)
    refspec = revision if FULL_SHA.fullmatch(revision) else f"+refs/tags/{revision}:refs/tags/{revision}"
    env = read_env()
    env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    cmd = ["git", f"--git-dir={repo}", "fetch", "--depth", "1", "--no-tags", url, refspec]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise StoreError(f"fetching {project} {revision} from {url} took more than {timeout} s") from e
    if r.returncode:
        raise StoreError(f"fetching {project} {revision} from {url} failed: {r.stderr.strip()[:300]}")
    sha = rev_parse(repo, revision) or rev_parse(repo, "FETCH_HEAD")
    if not sha:
        raise StoreError(f"fetched {project} from {url} but {revision} is not a commit there")
    return sha


def cached_commit(store: Path, project: str, revision: str) -> str | None:
    from .platformlock import rev_parse
    repo = store / OBJECTS / f"{project}.git"
    if not (repo / "HEAD").is_file():
        return None
    return rev_parse(repo, revision) or rev_parse(repo, f"refs/tags/{revision}")


def remember(store: Path, target: str, key: str | None, entries: list[str], atlas: str, at: str) -> None:
    doc = _index(store)
    rows = [r for r in doc.setdefault("keys", {}).setdefault(target, []) if r["key"] != key]
    rows.append({"key": key, "entries": sorted(entries), "atlas": atlas, "at": at})
    doc["keys"][target] = rows
    _write_index(store, doc)


def evict(store: Path, keep: int = KEEP) -> list[dict]:
    with locked(store):
        doc = _index(store)
        kept: set[str] = set()
        last_user: dict[str, str] = {}
        for rows in doc.get("keys", {}).values():
            for r in rows[-keep:]:
                kept.update(r["entries"])
            for r in rows:
                for e in r["entries"]:
                    last_user[e] = r["atlas"]
        out = []
        for key, info in sorted(doc.get("entries", {}).items()):
            if key in kept or not info.get("on_disk"):
                continue
            root = store / key
            if root.exists():
                shutil.rmtree(root)
            info["on_disk"] = False
            out.append({"entry": key, "last_used_by": last_user.get(key)})
        doc["evicted_atlases"] = sorted({x["last_used_by"] for x in out if x["last_used_by"]}
                                        | set(doc.get("evicted_atlases") or []))
        _write_index(store, doc)
    return out


def entries_of(store: Path) -> dict:
    return _index(store).get("entries", {})
