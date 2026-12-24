from __future__ import annotations

import argparse
import contextlib
import functools
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..factstore import store as st
from ..factstore import readers
from ..factstore.readers import versions
from . import render as rd
from .view import View, label_of

FILES = "files"
UNCHECKED_KINDS = ("file", "document", "translation", "declaration")
GIT_ENV = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}
ZEPHYR = "zephyr"
NEW_SHOWN = 20
BUILD = "build"


def git(repo: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, env={**os.environ, **GIT_ENV})
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.decode(st.UTF8, "replace").strip() or None


def store_dirs(folder: Path) -> list[Path]:
    folder = Path(folder)
    if (folder / st.MANIFEST).is_file():
        return [folder]
    return sorted(p.parent for p in folder.glob("*/" + st.MANIFEST))


def manifest(path: Path) -> dict:
    return json.loads((Path(path) / st.MANIFEST).read_bytes().decode(st.UTF8))


def firmware_commit(m: Mapping[str, Any]) -> str:
    return next((str(r.get("commit") or "") for r in (m.get("state") or {}).get("roots") or [] if r.get("role") == "firmware"), "")


def at_head(repo: Path, m: Mapping[str, Any], head: str) -> bool:
    label = str((m.get("state") or {}).get("label") or "")
    commit = firmware_commit(m)
    if commit and commit == head:
        return True
    if label and head.startswith(label):
        return True
    return bool(label) and git(repo, "rev-parse", "--verify", "-q", f"{label}^{{commit}}") == head


def select(folder: Path, repo: Path) -> tuple[list[Path], dict]:
    dirs = store_dirs(folder)
    manifests = {p: manifest(p) for p in dirs}
    labels = sorted({str((m.get("state") or {}).get("label") or "") for m in manifests.values()})
    head = git(repo, "rev-parse", "HEAD")
    info = {"head": head, "labels": labels, "stores": len(dirs)}
    if head:
        hits = [p for p, m in manifests.items() if at_head(repo, m, head)]
        if hits:
            return hits, {**info, "picked": "at HEAD"}
    if len(labels) == 1 and dirs:
        why = f"its label could not be resolved to HEAD {head}" if head else "the repository has no git history"
        return dirs, {**info, "picked": f"every store holds the one state {labels[0]} and {why}; the version check below says what differs"}
    return [], {**info, "picked": f"no store at {head or 'an unknown commit'}"}


def zephyr_roots(build: Path) -> dict[str, Path]:
    from ..factstore.readers.zephyr import build_meta
    meta = build_meta(build)
    out = {name: Path(path) for name, path in meta.modules.items() if path and Path(path).is_dir()}
    if meta.zephyr_base and Path(meta.zephyr_base).is_dir():
        out[ZEPHYR] = Path(meta.zephyr_base)
    return out


def fw_root(store: st.Store, repo: Path) -> Path:
    rows = [s for s in store.sources.values() if s.get("root") == "fw" and s["kind"] == "file" and s.get("path")][:5]
    places = [Path(repo)]
    for image in store.manifest.get("images") or []:
        target = str(image.get("target") or "")
        if target and not Path(target).is_absolute():
            places += [Path(repo) / target, (Path(repo) / target).parent]
    return next((p for p in places if rows and all((p / str(s["path"])).is_file() for s in rows)), Path(repo))


def roots_for(store: st.Store, repo: Path, given: Mapping[str, Path]) -> dict[str, Path]:
    roots: dict[str, Path] = {"fw": fw_root(store, repo)}
    named = {r["name"] for r in (store.manifest.get("state") or {}).get("roots") or []}
    used = {s.get("root") for s in store.sources.values() if s.get("root")}
    for name in sorted(used - named):
        rows = [s for s in store.sources.values() if s.get("root") == name and s.get("path")]
        if rows and all((Path(repo) / str(s["path"])).is_file() for s in rows[:5]):
            roots[name] = Path(repo)
    bindings = {i.get("binding") for i in store.manifest.get("images") or []}
    build = given.get(BUILD)
    if build is not None and "zephyr" in bindings:
        for name, path in zephyr_roots(Path(build)).items():
            if name in named or name == ZEPHYR:
                roots.setdefault(name, path)
    roots.update({k: Path(v) if Path(v).is_absolute() else Path(repo) / v for k, v in given.items()})
    return roots


def unreadable(store: st.Store, roots: Mapping[str, Path]) -> list[str]:
    return sorted(s["id"] for s in store.sources.values() if s["kind"] in UNCHECKED_KINDS and s.get("root")
                  and s["root"] not in roots and not Path(str(s.get("path") or "")).is_absolute())


def quick_marks(store: st.Store, seen: Mapping[str, Any], unseen: list[str]) -> dict[str, dict] | None:
    if unseen or st._moved(store, seen["versions"]) or st._widened(store, seen["new"]):
        return None
    fresh, unknown = {"mark": "fresh", "files": []}, {"mark": "unknown", "files": []}
    out = {}
    for f in store.facts:
        empty = f["status"] == "held" and not store.fact_direct(f) and not store.fact_sources(f)
        out[st.fact_key(f)] = unknown if empty else fresh
    return out


@contextlib.contextmanager
def hashed_once():
    from ..factstore.readers import stm32cube
    patched = [(readers, "file_hash"), (stm32cube, "read_source")]
    plain = [getattr(m, name) for m, name in patched]
    for (m, name), f in zip(patched, plain):
        setattr(m, name, functools.lru_cache(maxsize=None)(f))
    try:
        yield
    finally:
        for (m, name), f in zip(patched, plain):
            setattr(m, name, f)


def check(stores: list[st.Store], repo: Path, given: Mapping[str, Path]) -> tuple[dict[str, dict], dict]:
    with hashed_once():
        return check_each(stores, repo, given)


def check_each(stores: list[st.Store], repo: Path, given: Mapping[str, Path]) -> tuple[dict[str, dict], dict]:
    marks: dict[str, dict] = {}
    report = {"not_checked": {}, "unseen": 0, "new": [], "changed": []}
    for i, store in enumerate(stores):
        roots = roots_for(store, repo, given)
        seen = versions(store, roots)
        skip = set(unreadable(store, roots))
        unseen = [u for u in seen["unseen"] if u not in skip]
        for sid in skip:
            root = store.sources[sid].get("root")
            report["not_checked"][root] = report["not_checked"].get(root, 0) + 1
        report["unseen"] += len(unseen)
        report["new"] += [f"{n['root']}:{n['path']}" for n in seen["new"]]
        report["changed"] += sorted(store.sources[k].get("path") or k for k, v in seen["versions"].items()
                                    if k in store.sources and store.sources[k]["version"] != v
                                    and store.sources[k]["kind"] not in ("set", "output", "slice"))
        got = quick_marks(store, seen, unseen) or st.marks(store, seen["versions"], unseen, seen["new"])
        for f in store.facts:
            if i == 0 or f.get("plane") not in ("silicon", "board", "knowledge", "product"):
                marks.setdefault(st.fact_key(f), got[st.fact_key(f)])
    report["new"] = sorted(set(report["new"]))
    report["changed"] = sorted(set(report["changed"]))
    return marks, report


def stale_text(view: View, marks: Mapping[str, dict], report: Mapping[str, Any], head: str | None, files: Mapping[str, str],
               picked: str = "") -> str:
    stale = [f for f in view.facts if marks.get(st.fact_key(f), {}).get("mark") == "stale"]
    unknown = [f for f in view.facts if marks.get(st.fact_key(f), {}).get("mark") == "unknown"]
    out = [f"freshness checked against the working tree at {head or 'an unknown commit'}, store state {view.label}",
           f"tree: {'changed files ' + ', '.join(report['changed']) if report['changed'] else 'no file the store read has changed'}"]
    if picked and picked != "at HEAD":
        out.insert(1, f"store: {picked}")
    if report.get("new"):
        new = report["new"]
        out.append(f"new files the store has not read: {len(new)}: " + ", ".join(new[:NEW_SHOWN]) + (" ..." if len(new) > NEW_SHOWN else ""))
    for root, n in sorted(report.get("not_checked", {}).items()):
        out.append(f"not checked: {n} sources under root {root}, which this view does not hold")
    out.append(f"stale: {len(stale)} facts" if stale else "stale: none")
    homes = {}
    for path, text in files.items():
        if path.startswith(rd.THINGS + "/"):
            homes.setdefault(path, text)
    for f in stale:
        changed = ", ".join(marks[st.fact_key(f)].get("files") or [])
        out.append(rd.SEP.join([f["a"], f"changed {changed}", rd.home(view, f)]))
    out.append(f"freshness unknown: {len(unknown)} facts" + (" (a source the view could not read, or a new file a glob now matches)"
                                                            if unknown else ""))
    for f in unknown[:200]:
        out.append(rd.SEP.join([f["a"], "unknown: " + ", ".join(marks[st.fact_key(f)].get("files") or []), rd.home(view, f)]))
    if len(unknown) > 200:
        out.append(f"... {len(unknown) - 200} more unknown")
    return "\n".join(out) + "\n"


def stamp_matches(folder: Path, view: View) -> bool:
    p = Path(folder) / rd.STAMP
    return p.is_file() and json.loads(p.read_bytes().decode(st.UTF8)) == rd.stamp(view)


def point(link: Path, target: Path) -> None:
    if link.is_symlink() or link.is_file():
        link.unlink()
    elif link.is_dir():
        shutil.rmtree(link)
    link.symlink_to(os.path.relpath(target, link.parent), target_is_directory=True)


def preload(stores_folder: Path, repo: Path, out: Path, rendered: Path | None, given: Mapping[str, Path]) -> dict:
    started = time.monotonic()
    dirs, info = select(stores_folder, repo)
    if not dirs:
        newest = store_dirs(stores_folder)[-1:]
        view = View([st.Store.load(p) for p in newest])
        files = rd.render(rd.hardware_only(view))
        text = (f"no store at {info['head'] or 'an unknown commit'}: the firmware things are left out; board, silicon, "
                f"knowledge and product things come from the store of state {view.label}; states held: {', '.join(info['labels'])}\n")
        rd.write(files, out, rd.stamp(view), text)
        return {"state": "no store at HEAD", **info, "seconds": round(time.monotonic() - started, 2)}
    stores = [st.Store.load(p) for p in dirs]
    view = View(stores)
    marks, report = check(stores, repo, given)
    checked = time.monotonic()
    stale = any(m.get("mark") == "stale" for m in marks.values())
    cached = Path(rendered) / st.esc(view.label) if rendered is not None else None
    if cached is not None and not stale and stamp_matches(cached, view):
        files = {}
        point(Path(out), cached)
        Path(out, rd.STALE).write_bytes(stale_text(view, marks, report, info["head"], files, info["picked"]).encode(st.UTF8))
        how = "pre-rendered"
    else:
        files = rd.render(view, marks)
        rd.write(files, out, rd.stamp(view), stale_text(view, marks, report, info["head"], files, info["picked"]))
        how = "rendered"
    n_stale = sum(1 for m in marks.values() if m.get("mark") == "stale")
    return {"state": f"{view.label}: {how}, {n_stale} stale", **info, "label": view.label, "how": how, "stale": n_stale,
            "check_s": round(checked - started, 2), "seconds": round(time.monotonic() - started, 2)}


def prerender(stores_folder: Path, out: Path) -> list[dict]:
    groups: dict[str, list[Path]] = {}
    for p in store_dirs(stores_folder):
        groups.setdefault(str((manifest(p).get("state") or {}).get("label") or p.name), []).append(p)
    rows = []
    for label, dirs in sorted(groups.items()):
        started = time.monotonic()
        view = View([st.Store.load(p) for p in dirs])
        files = rd.render(view)
        rd.write(files, Path(out) / st.esc(view.label), rd.stamp(view))
        rows.append({"label": label, "stores": len(dirs), "files": len(files), "bytes": sum(len(t.encode(st.UTF8)) for t in files.values()),
                     "seconds": round(time.monotonic() - started, 2)})
    return rows


def parse_roots(items: Iterable[str]) -> dict[str, Path]:
    return {name: Path(path) for name, _, path in (x.partition("=") for x in items)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.filesfirst.session")
    sub = ap.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("preload", help="pick the stores at HEAD, check freshness, and write the files folder")
    p.add_argument("--stores", type=Path, required=True)
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rendered", type=Path, help="a folder of pre-rendered states, used when nothing is stale")
    p.add_argument("--root", action="append", default=[], help="name=path for a root the store read outside the repository")
    r = sub.add_parser("prerender", help="render every state of a folder of stores")
    r.add_argument("--stores", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.verb == "preload":
        result = preload(a.stores, a.repo, a.out, a.rendered, parse_roots(a.root))
        sys.stdout.write(json.dumps(result, sort_keys=True) + "\n")
    else:
        for row in prerender(a.stores, a.out):
            sys.stdout.write(json.dumps(row, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
