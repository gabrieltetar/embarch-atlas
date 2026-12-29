"""Which fact store answers: exactly one, for the state the firmware repository is in now.

A store's label is `<commit12>`, or `<commit12>+<digest>` for a tree with edits: `tree_key` of the tree it was built from. The pick is
the working tree's store, else its commit's, else one of another edit at the same commit (each fact then says whether the tree still
agrees); else no firmware plane, and the newest store serves its hardware. A store its check refuses is never served.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from ..factstore import store as st
from ..factstore.ledger import file_hash

FIRMWARE_PLANES = ("binding", "code")
HEX_LABEL = re.compile(r"^[0-9a-f]{4,40}$")
GIT_ENV = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
EDITED = "+"
ATLAS_FOLDER = "embarch/"
BUILD_MARKS = ("embarch-build.json", "CMakeCache.txt")


def git(repo: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], capture_output=True, check=True,
                              env={**os.environ, **GIT_ENV}, timeout=60)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode(st.UTF8, "replace")


def commit_of(repo: Path, name: str = "HEAD") -> str | None:
    out = (git(repo, "rev-parse", "--verify", "-q", f"{name}^{{commit}}") or "").strip()
    return out or None


head_of = commit_of


def tracked_changes(repo: Path) -> list[str]:
    out = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=no") or ""
    return sorted(e[3:] for e in out.split("\0") if len(e) > 3)


def changed_files(repo: Path, base: str) -> list[str]:
    """The files that differ from a commit, untracked ones included; the atlas's folder and build folders are no part of a tree."""
    known: dict[Path, bool] = {}

    def in_build(folder: Path) -> bool:
        if folder == Path("."):
            return False
        if folder not in known:
            known[folder] = any((repo / folder / m).is_file() for m in BUILD_MARKS) or in_build(folder.parent)
        return known[folder]

    names = (git(repo, "diff", "--name-only", "--no-renames", "--relative", "-z", base) or "").split("\0")
    names += [n for n in (git(repo, "ls-files", "--others", "--exclude-standard", "-z") or "").split("\0") if n and not in_build(Path(n).parent)]
    return sorted({n for n in names if n and not n.startswith(ATLAS_FOLDER)})


def tree_stamp(repo: Path) -> str:
    """Changes when the commit or a changed file does, by time and size: cheaper than `tree_key`, for a check that hashes on its own."""
    repo, head, rows = Path(repo), commit_of(repo), []
    for name in changed_files(repo, head) if head else []:
        try:
            s = (repo / name).stat()
            rows.append([name, s.st_mtime_ns, s.st_size])
        except OSError:
            rows.append([name, None, None])
    return st.digest(st.canon([head, rows]))


def tree_key(repo: Path, base: str = "HEAD") -> str | None:
    """The working tree by content: a commit, and a digest of every file that differs from it."""
    repo = Path(repo)
    commit = commit_of(repo, base)
    if commit is None:
        return None
    rows = []
    for name in changed_files(repo, commit):
        path = repo / name
        rows.append([name, os.readlink(path) if path.is_symlink() else tree_key(path) if path.is_dir() else file_hash(path)])
    return commit[:12] + (EDITED + st.digest(st.canon(rows))[:8] if rows else "")


def store_dirs(folder: Path) -> dict[str, Path]:
    folder = Path(folder)
    if (folder / st.MANIFEST).is_file():
        return {folder.name: folder}
    return {p.parent.name: p.parent for p in sorted(folder.glob("*/" + st.MANIFEST)) if not p.parent.name.startswith(".")}


def load_manifests(folder: Path) -> dict[str, st.Store]:
    out = {}
    for name, root in store_dirs(folder).items():
        try:
            manifest = json.loads(st.read_text(root / st.MANIFEST))
        except (OSError, ValueError):
            manifest = None
        out[name] = st.Store(manifest if isinstance(manifest, dict) else {}, [], [], root=root)
    return out


class Stores(Mapping):
    """The stores of a folder: their manifests as they are now, and one of them whole when it is asked for."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.last: tuple[Path, int, st.Store] | None = None

    def manifests(self) -> dict[str, st.Store]:
        return load_manifests(self.folder)

    def __getitem__(self, name: str) -> st.Store:
        root = store_dirs(self.folder)[name]
        when = (root / st.MANIFEST).stat().st_mtime_ns
        if self.last is None or self.last[:2] != (root, when):
            self.last = (root, when, st.Store.load(root))
        return self.last[2]

    def __iter__(self) -> Iterator[str]:
        return iter(store_dirs(self.folder))

    def __len__(self) -> int:
        return len(store_dirs(self.folder))


def load_all(folder: Path) -> Stores:
    return Stores(folder)


def now(folder: Path, repo: Path) -> str:
    """Changes whenever the pick may: the tree was edited or moved to another commit, or a store was loaded or removed."""
    held = [[name, (root / st.MANIFEST).stat().st_mtime_ns] for name, root in store_dirs(folder).items()]
    return st.digest(st.canon([tree_key(repo), held]))


def label_of(store: st.Store) -> str:
    state = store.manifest.get("state") or {}
    commit = next((r.get("commit") for r in state.get("roots") or [] if r.get("role") == "firmware"), None)
    return str(state.get("label") or commit or (Path(store.root).name.rpartition("@")[2] if store.root else ""))


def has_firmware(store: st.Store) -> bool:
    return not store.manifest or any(i.get("built") for i in store.manifest.get("images") or [])


def resolves_to(repo: Path, label: str, head: str, aliases: Mapping[str, str]) -> bool:
    if not label or not head or EDITED in label:
        return False
    if label in aliases:
        target = aliases[label].lower()
        return bool(target) and head.lower().startswith(target)
    if HEX_LABEL.match(label) and head.lower().startswith(label.lower()):
        return True
    return commit_of(repo, label) == head


def newest(stores: Mapping[str, st.Store]) -> list[str]:
    """The name of the store loaded last, alone in its list; of two at one time, the last by name."""
    held = stores.manifests() if isinstance(stores, Stores) else stores

    def when(name: str) -> tuple:
        try:
            return ((Path(held[name].root) / st.MANIFEST).stat().st_mtime_ns, name)
        except (OSError, TypeError):
            return (0, name)
    return [max(held, key=when)] if held else []


@dataclass
class State:
    """What one store holds for the repository as it is now: every plane, or without a store of its firmware the hardware alone."""
    names: list[str]
    stores: list[st.Store]
    head: str | None
    label: str
    matched: bool
    held_labels: list[str]
    why: str | None = None
    facts: list[dict] = field(default_factory=list)
    by_address: dict[str, list[dict]] = field(default_factory=dict)
    by_kind: dict[str, list[dict]] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        active = self.config()
        for f in self.primary.facts:
            configs = (f.get("scope") or {}).get("configs")
            if (configs and active not in configs) or (f.get("plane") in FIRMWARE_PLANES and not self.matched):
                continue
            self.facts.append(f)
            self.by_address.setdefault(f["a"], []).append(f)
            self.by_kind.setdefault(f["kind"], []).append(f)
        self.findings = list(self.primary.findings) if self.matched else []

    @property
    def primary(self) -> st.Store:
        return self.stores[0]

    def images(self) -> list[dict]:
        built = [i for i in self.primary.manifest.get("images") or [] if i.get("built")] if self.matched else []
        return sorted(built, key=lambda i: i["id"])

    def image_ids(self) -> list[str]:
        return [i["id"] for i in self.images()]

    def config(self) -> str | None:
        paired = [i for i in self.primary.manifest.get("images") or [] if i.get("pairing", {}).get("default")]
        if paired:
            return min(paired, key=lambda i: i["id"])["pairing"]["default"]
        hw = self.primary.manifest.get("hardware") or []
        return hw[0]["id"] if hw else None

    def get(self, address: str) -> dict | None:
        rows = self.by_address.get(address) or []
        return rows[0] if rows else None

    def all(self, address: str) -> list[dict]:
        return list(self.by_address.get(address) or [])

    def store_of(self, fact: Mapping[str, Any]) -> st.Store:
        return self.primary

    def content(self) -> str:
        return content_key(self.stores, self.matched)


def content_key(stores: Iterable[st.Store], matched: bool) -> str:
    return st.digest(st.canon([[str(s.manifest.get("content")) for s in stores], matched]))


@dataclass
class Pick:
    names: list[str]            # one store
    head: str | None
    label: str
    matched: bool               # it holds the firmware plane of the repository as it is now
    held_labels: list[str]      # the states held; when none matches, the last one ends with `why` in brackets
    why: str | None = None      # what to do when it does not


def at_state(stores: Mapping[str, st.Store], repo: Path, head: str, aliases: Mapping[str, str]) -> list[str]:
    """The stores of the working tree, else of its commit, else of another edit at that commit."""
    key = tree_key(repo) or ""
    labels = {n: label_of(s) for n, s in stores.items() if has_firmware(s)}
    keys = {base: tree_key(repo, base) for base in {x.partition(EDITED)[0] for x in labels.values() if EDITED in x}}
    tree = [n for n, x in labels.items() if x in (key, keys.get(x.partition(EDITED)[0]))]
    return tree or [n for n, x in labels.items() if resolves_to(repo, x, head, aliases)] \
        or [n for n, x in labels.items() if x.startswith(head[:12] + EDITED)]


def failure_of(folder: Path) -> Path:
    return Path(folder) / "failed.json"


def build_that_loads(stores: Mapping[str, st.Store], repo: Path) -> str:
    targets = " or ".join(sorted({str(s.manifest["target"]) for s in stores.values() if s.manifest.get("target")})) or "the firmware"
    key = tree_key(repo)
    try:
        failed = json.loads(failure_of(Path(next(iter(stores.values())).root).parent).read_text())
    except (OSError, ValueError, TypeError):
        failed = {}
    if key and failed.get("state") == key:
        return f"the last build of this state was not loaded: {failed.get('why')}"
    text = f"build {targets} with the EmbArch build tool to load this state"
    others = {i.get("binding") for s in stores.values() for i in s.manifest.get("images") or []} - {"zephyr"}
    return text if key is None or EDITED in key or others else f"{text}, or run `embarch-atlas states build {key}`"


def pick(stores: Mapping[str, st.Store], repo: Path, aliases: Mapping[str, str] | None = None,
         refused: Mapping[str, str] | None = None) -> Pick | None:
    refused = refused or {}
    if not stores:
        return None
    head = commit_of(repo)
    held = sorted({label_of(s) for s in stores.values() if has_firmware(s)})
    at = newest({n: stores[n] for n in at_state(stores, repo, head or "", dict(aliases or {}))}) if head else []
    if at and at[0] not in refused:
        return Pick(at, head, label_of(stores[at[0]]), True, held)
    why = f"the check refuses the store of this state: {refused[at[0]]}" if at else build_that_loads(stores, repo)
    names = newest({n: s for n, s in stores.items() if n not in refused})
    held = [*held[:-1], f"{held[-1] if held else 'no commit'} ({why})"]
    return Pick(names, head, label_of(stores[names[0]]), False, held, why) if names else None


def select(stores: Stores, repo: Path, aliases: Mapping[str, str] | None = None) -> State | None:
    from .cache import refusal
    held, refused = stores.manifests(), {}
    while True:
        p = pick(held, repo, aliases, refused)
        if p is None:
            for name, reason in refused.items():
                sys.stderr.write(f"embarch-atlas serve: the store {name} is not served: {reason}\n")
            return None
        name = p.names[0]
        reason = refusal(held[name].root, lambda: stores[name])
        if reason is None:
            return State(p.names, [stores[name]], p.head, p.label, p.matched, p.held_labels, p.why)
        refused[name] = reason


def parse_pairs(items: Iterable[str]) -> dict[str, str]:
    out = {}
    for item in items or []:
        k, sep, v = item.partition("=")
        if sep:
            out[k.strip()] = v.strip()
    return out
