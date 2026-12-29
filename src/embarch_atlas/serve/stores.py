"""Which fact stores answer: one of each firmware target, for the state the firmware repository is in now.

A store's label is `<commit12>`, or `<commit12>+<digest>` for a tree with edits: `tree_key` of the tree it was built from. The pick is
the working tree's store, else its commit's, else one of another edit at the same commit (each fact then says whether the tree still
agrees); else no firmware plane, and the newest store serves its hardware. A store its check refuses is never served. Targets at one state are
served together: the hardware once, the firmware facts under each target's own images.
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


def target_of(store: st.Store) -> str:
    """The target a store was built of. A store that names none is told apart by its images."""
    return str(store.manifest.get("target") or ",".join(sorted(built_images(store))))


def built_images(store: st.Store) -> list[str]:
    return [i["id"] for i in store.manifest.get("images") or [] if i.get("built") and i.get("id")]


def default_config(store: st.Store) -> str | None:
    """The hardware configuration a store's facts are read in."""
    paired = [i for i in store.manifest.get("images") or [] if i.get("pairing", {}).get("default")]
    if paired:
        return min(paired, key=lambda i: i["id"])["pairing"]["default"]
    hw = store.manifest.get("hardware") or []
    return hw[0]["id"] if hw else None


@dataclass
class State:
    """What the stores of one state hold for the repository as it is now: every plane, or without a store of its firmware the hardware
    alone. A fact two stores hold is served once, from the one loaded last."""
    names: list[str]
    stores: list[st.Store]
    head: str | None
    label: str
    matched: bool
    held_labels: list[str]
    why: str | None = None
    without: list[str] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    by_address: dict[str, list[dict]] = field(default_factory=dict)
    by_kind: dict[str, list[dict]] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)
    owner: dict[str, int] = field(default_factory=dict)     # by fact or finding key: the store it is served from, when not the first

    def __post_init__(self) -> None:
        for n, store in enumerate(self.stores):
            if n:
                share(self.primary, store)
            active, before = default_config(store), set(self.by_address)
            for f in store.facts:
                configs = (f.get("scope") or {}).get("configs")
                if (configs and active not in configs) or (f.get("plane") in FIRMWARE_PLANES and not self.matched) or f["a"] in before:
                    continue
                if n:
                    self.owner[st.fact_key(f)] = n
                self.facts.append(f)
                self.by_address.setdefault(f["a"], []).append(f)
                self.by_kind.setdefault(f["kind"], []).append(f)
            known = {finding_id(g) for g in self.findings}
            for g in store.findings if self.matched else ():
                if finding_id(g) not in known:
                    self.findings.append(g)
                    if n:
                        self.owner[finding_id(g)] = n

    @property
    def primary(self) -> st.Store:
        return self.stores[0]

    def images(self) -> list[dict]:
        return sorted((i for i in self.all_images() if i.get("built")), key=lambda i: i["id"]) if self.matched else []

    def all_images(self) -> list[dict]:
        return [i for s in self.stores for i in s.manifest.get("images") or []]

    def image_ids(self) -> list[str]:
        return [i["id"] for i in self.images()]

    def image_named(self, text: str) -> str | None:
        """The image an argument names: its id, its bare name, or a target of one image."""
        low = text.strip().lower()
        ids = {i.lower(): i for i in self.image_ids()}
        of_target = {target_of(s).lower(): built_images(s) for s in self.stores}
        alone = of_target.get(low) or []
        return ids.get(low) or ids.get(f"img:{low}") or (alone[0] if len(alone) == 1 else None)

    def config(self, image: str | None = None) -> str | None:
        """The configuration of an image, else the one of every store; the first store's when they differ."""
        return default_config(next((s for s in self.stores if image in built_images(s)), self.primary))

    def configs(self, image: str | None = None) -> list[str]:
        held = [self.config(image)] if image else [default_config(s) for s in self.stores]
        return sorted({c for c in held if c})

    def get(self, address: str) -> dict | None:
        rows = self.by_address.get(address) or []
        return rows[0] if rows else None

    def all(self, address: str) -> list[dict]:
        return list(self.by_address.get(address) or [])

    def store_of(self, fact: Mapping[str, Any]) -> st.Store:
        """The store a fact, or a finding or its row, is served from."""
        return self.stores[self.owner.get(finding_id(fact) if fact.get("key") else st.fact_key(fact), 0)]

    def content(self) -> str:
        return content_key(self.stores, self.matched)


def finding_id(g: Mapping[str, Any]) -> str:
    """A finding of one image: two images may each have one of the same rule, configuration and subject."""
    return f"{g['key']}|{g.get('image') or (g.get('scope') or {}).get('image') or '*'}"


def share(first: st.Store, other: st.Store) -> None:
    """Hold what two stores state alike once: the hardware is most of a store, and the same in every target's."""
    def same(f: dict) -> dict:
        return next((g for g in first.by_address.get(f["a"], ()) if g == f), f)
    if any(f.get("plane") not in FIRMWARE_PLANES for f in other.facts):
        swap = {id(f): same(f) for f in other.facts if f.get("plane") not in FIRMWARE_PLANES}
        other.facts = [swap.get(id(f), f) for f in other.facts]
        for index in (other.by_address, other.by_kind):
            for key, rows in index.items():
                index[key] = [swap.get(id(f), f) for f in rows]
    other.sources = {k: first.sources[k] if first.sources.get(k) == s else s for k, s in other.sources.items()}


def content_key(stores: Iterable[st.Store], matched: bool) -> str:
    return st.digest(st.canon([[str(s.manifest.get("content")) for s in stores], matched]))


@dataclass
class Pick:
    names: list[str]            # one store a target, the one loaded last first
    head: str | None
    label: str
    matched: bool               # it holds the firmware plane of the repository as it is now
    held_labels: list[str]      # the states held; when none matches, the last one ends with `why` in brackets
    why: str | None = None      # what to do when it does not
    without: list[str] = field(default_factory=list)       # targets held at other states only, or refused by the check


def at_state(stores: Mapping[str, st.Store], repo: Path, head: str, aliases: Mapping[str, str]) -> list[str]:
    """The stores of the working tree, else of its commit, else of another edit at that commit."""
    key = tree_key(repo) or ""
    labels = {n: label_of(s) for n, s in stores.items() if has_firmware(s)}
    keys = {base: tree_key(repo, base) for base in {x.partition(EDITED)[0] for x in labels.values() if EDITED in x}}
    tree = [n for n, x in labels.items() if x in (key, keys.get(x.partition(EDITED)[0]))]
    return tree or [n for n, x in labels.items() if resolves_to(repo, x, head, aliases)] \
        or [n for n, x in labels.items() if x.startswith(head[:12] + EDITED)]


def by_target(stores: Mapping[str, st.Store]) -> dict[str, dict[str, st.Store]]:
    out: dict[str, dict[str, st.Store]] = {}
    for n, s in stores.items():
        if has_firmware(s):
            out.setdefault(target_of(s), {})[n] = s
    return out


def order(stores: Mapping[str, st.Store], names: Iterable[str]) -> list[str]:
    """The names, the store loaded last first."""
    left, out = {n: stores[n] for n in names}, []
    while left:
        out += newest(left)
        del left[out[-1]]
    return out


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
    targets = by_target(stores)
    last = {t: newest({n: s[n] for n in at_state(s, repo, head, dict(aliases or {}))}) for t, s in targets.items()} if head else {}
    at, taken = [], set()
    for name in order(stores, (n for names in last.values() for n in names)):
        images = set(built_images(stores[name]))
        if not images & taken:          # an image two targets both have is the one loaded last
            at.append(name)
            taken |= images
    good = [n for n in at if n not in refused]
    if good:
        without = sorted([f"{t} (no store at this state)" for t in targets if not last[t]]
                         + [f"{target_of(stores[n])} (its store is refused: {refused[n]})" for n in at if n in refused])
        return Pick(good, head, label_of(stores[good[0]]), True, held, without=without)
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
        found = {n: reason for n in p.names if (reason := refusal(held[n].root, lambda: stores[n])) is not None}
        if not found:
            return State(p.names, [stores[n] for n in p.names], p.head, p.label, p.matched, p.held_labels, p.why, p.without)
        refused.update(found)


def parse_pairs(items: Iterable[str]) -> dict[str, str]:
    out = {}
    for item in items or []:
        k, sep, v = item.partition("=")
        if sep:
            out[k.strip()] = v.strip()
    return out
