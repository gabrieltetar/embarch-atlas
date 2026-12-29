from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from ..factstore import readers
from ..factstore import store as st
from . import cache as cache_mod
from . import stores as stores_mod

FILE_KINDS = ("file", "document", "translation", "declaration")
BUILD_KINDS = ("slice", "tool")
BUILD_ROOT = "build"
KEPT = "build"          # in a store: the text files of its build that the check reads, since the build folder moves on
ZEPHYR_MARKS = ("CMakeCache.txt", "zephyr/.config")
SEARCH_DEPTH = 2
UNKNOWN = {"mark": "unknown", "files": []}


@dataclass
class Check:
    mark: Callable[[Mapping[str, Any]], dict]
    unchecked: list[str]
    roots: dict[str, Path]


def fact_marker(store: st.Store, changed: Mapping[str, str | None], unseen: list[str], new: list[Mapping[str, str]]):
    unseen_set = set(unseen)
    moved, widened = st._moved(store, changed), st._widened(store, new)

    def mark(f: Mapping[str, Any]) -> dict:
        direct = [x for a in [f, *store.premise_closure(f)] for x in store.fact_direct(a)]
        return st._mark(store, store.fact_sources(f), direct, moved, widened, unseen_set, changed, f["status"] == "held")

    return mark


def zephyr_build(repo: Path, given: Path | None) -> Path | None:
    if given is not None:
        return given if all((given / m).exists() for m in ZEPHYR_MARKS) else None
    found = []
    for top, dirs, _ in os.walk(repo):
        depth = len(Path(top).relative_to(repo).parts)
        dirs[:] = sorted(d for d in dirs if d != ".git" and depth < SEARCH_DEPTH)
        if all((Path(top) / m).exists() for m in ZEPHYR_MARKS):
            found.append(Path(top))
            dirs[:] = []
    return found[0] if found else None


def hardware_roots(request: Mapping[str, Any], repo: Path) -> dict[str, Path]:
    """The documents and their translations: where the store was made from, or the repository when that is not on this machine."""
    hw = request.get("hardware") or {}
    documents = Path(str(hw.get("fw_path") or repo))
    folders = {"atlas": hw.get("atlas"), **{s["name"]: s["atlas"] for s in hw.get("shared") or []}}
    return {str(hw.get("fw_root") or "hw"): documents if documents.is_dir() else repo,
            **{name: Path(f) for name, f in folders.items() if f and Path(f).is_dir()}}


def zephyr_roots(folder: Path, request: Mapping[str, Any]) -> dict[str, Path]:
    from ..factstore.readers import zephyr as zr
    meta = zr.build_meta(folder)
    if not meta.zephyr_base or not Path(meta.zephyr_base).is_dir():
        return {}
    wanted = {name: path for name, path in meta.modules.items() if name in (request.get("roots") or {}) and name not in ("fw", "zephyr")}
    return {BUILD_ROOT: folder, "zephyr": Path(meta.zephyr_base), **{n: Path(p) for n, p in wanted.items() if p and Path(p).is_dir()}}


def roots_for(store: st.Store, repo: Path, extra: Mapping[str, str], build: Path | None) -> dict[str, Path]:
    request = readers.stored_request(store)
    roots = {**hardware_roots(request, repo), "fw": repo}
    bindings = {i.get("binding") for i in store.manifest.get("images") or [] if i.get("built")}
    if "zephyr" in bindings:
        kept = kept_build(store) if build is None else None
        folder = kept or zephyr_build(repo, build)
        if folder is not None:
            roots = {**zephyr_roots(folder, request), **roots}
    if "nrf5" in bindings and kept_build(store) is not None:
        roots.update({f"{BUILD_ROOT}.{i['name']}": kept_build(store) for i in store.manifest["images"]})
    toolchain = request.get("toolchain")
    if toolchain and Path(toolchain).is_dir():
        roots["toolchain"] = Path(toolchain)
    return {**roots, **{k: Path(v) for k, v in extra.items()}}


def kept_build(store: st.Store) -> Path | None:
    folder = Path(store.root) / KEPT if store.root is not None else None
    return folder if folder is not None and folder.is_dir() else None


def available(source: Mapping[str, Any], roots: Mapping[str, Path]) -> bool:
    if source["kind"] in FILE_KINDS:
        path = Path(str(source.get("path", "")))
        if path.is_absolute():
            return path.parent.exists()
        root = source.get("root")
        return root in roots and Path(roots[root]).exists()
    if source["kind"] in BUILD_KINDS:
        return BUILD_ROOT in roots
    return True


def check(store: st.Store, repo: Path, extra: Mapping[str, str], build: Path | None) -> Check:
    roots = roots_for(store, repo, extra, build)
    try:
        seen = readers.versions(store, roots)
    except Exception as e:
        return Check(lambda f: dict(UNKNOWN, why=f"{type(e).__name__}"), ["all: the reader's versions() failed"], roots)
    return checked(store, roots, seen)


def checked(store: st.Store, roots: dict[str, Path], seen: Mapping[str, Any]) -> Check:
    versions = dict(seen["versions"])
    unseen, unchecked = [], set()
    for sid in seen["unseen"]:
        source = store.sources.get(sid) or {}
        if source and not available(source, roots):
            versions[sid] = source["version"]
            unchecked.add(str(source.get("root") or ("build outputs" if source.get("kind") in BUILD_KINDS else source.get("kind"))))
        else:
            unseen.append(sid)
    kept = kept_build(store)
    if kept is not None and roots.get(BUILD_ROOT) == kept:
        versions = with_its_tools(store, versions)
    return Check(fact_marker(store, versions, unseen, seen.get("new") or []), sorted(unchecked), roots)


def with_its_tools(store: st.Store, versions: Mapping[str, str | None]) -> dict[str, str | None]:
    """The tools of a store's own build are the ones it recorded: the ELF that names them is not among the files kept."""
    out = {**versions, **{s["id"]: s["version"] for s in store.sources.values() if s["kind"] == "tool"}}
    out.update(readers.set_versions(store, out))
    for s in store.sources.values():
        if s["kind"] == "output":
            out[s["id"]] = st.output_version(s["role"], s["path"], str(out.get(s["from"]) or store.sources[s["from"]]["version"]))
    return out


class Freshness:
    def __init__(self, repo: Path, extra: Mapping[str, str] | None = None, build: Path | None = None, held: Path | None = None):
        self.repo = Path(repo)
        self.extra = dict(extra or {})
        self.build = build
        self.cache: dict[tuple[str, str], Check] = {}
        self.stamp: str | None = None
        self.held = cache_mod.Fresh(held) if held is not None else None

    def refresh(self) -> str:
        self.stamp = stores_mod.tree_stamp(self.repo)
        return self.stamp

    def checker(self, store: st.Store) -> Check:
        stamp = self.stamp or self.refresh()
        key = (str(store.manifest.get("content")), stamp)
        if key not in self.cache:
            self.cache = {k: v for k, v in self.cache.items() if k[1] == stamp}
            self.cache[key] = self.computed(store, stamp)
        return self.cache[key]

    def roots(self, store: st.Store) -> dict[str, Path]:
        return roots_for(store, self.repo, self.extra, self.build)

    def computed(self, store: st.Store, stamp: str) -> Check:
        if self.held is not None:
            roots = self.roots(store)
            entry = self.held.lookup(store, roots, stamp)
            if entry is not None and entry["error"] is None:
                return checked(store, roots, entry["seen"])
        return check(store, self.repo, self.extra, self.build)

    def mark(self, store: st.Store | None, fact: Mapping[str, Any]) -> dict:
        if store is None:
            return UNKNOWN
        return self.checker(store).mark(fact)


def mark_text(m: Mapping[str, Any]) -> str:
    if m.get("mark") == "stale":
        return "stale(" + ",".join(m.get("files") or []) + ")"
    return str(m.get("mark") or "unknown")
