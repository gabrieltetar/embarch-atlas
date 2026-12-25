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


def document_root(store: st.Store) -> str:
    request = readers.stored_request(store)
    return str((request.get("hardware") or {}).get("fw_root") or "hw")


def roots_for(store: st.Store, repo: Path, extra: Mapping[str, str], build: Path | None) -> dict[str, Path]:
    roots: dict[str, Path] = {"fw": repo, document_root(store): repo}
    bindings = {i.get("binding") for i in store.manifest.get("images") or [] if i.get("built")}
    if "zephyr" in bindings:
        folder = zephyr_build(repo, build)
        if folder is not None:
            from ..factstore.readers import zephyr as zr
            meta = zr.build_meta(folder)
            base = Path(meta.zephyr_base) if meta.zephyr_base else None
            if base is not None and base.is_dir():
                roots[BUILD_ROOT] = folder
                roots["zephyr"] = base
                wanted = set((readers.stored_request(store).get("roots") or {}).keys())
                for name, path in meta.modules.items():
                    if name in wanted and name not in roots and path and Path(path).is_dir():
                        roots[name] = Path(path)
    for k, v in extra.items():
        roots[k] = Path(v)
    return roots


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
    return Check(fact_marker(store, versions, unseen, seen.get("new") or []), sorted(unchecked), roots)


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
