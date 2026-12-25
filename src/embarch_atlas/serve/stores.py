from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..factstore import store as st

FIRMWARE_PLANES = ("binding", "code")
HARDWARE_PLANES = ("silicon", "board", "knowledge", "product")
HEX_LABEL = re.compile(r"^[0-9a-f]{4,40}$")
GIT_ENV = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}


def git(repo: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], capture_output=True, check=True,
                              env={**os.environ, **GIT_ENV}, timeout=60)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode(st.UTF8, "replace")


def head_of(repo: Path) -> str | None:
    out = (git(repo, "rev-parse", "--verify", "-q", "HEAD") or "").strip()
    return out or None


def tracked_changes(repo: Path) -> list[str]:
    out = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=no") or ""
    return sorted(e[3:] for e in out.split("\0") if len(e) > 3)


def tree_stamp(repo: Path) -> str:
    status = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=normal") or ""
    rows = []
    for entry in status.split("\0"):
        if len(entry) < 4:
            continue
        p = repo / entry[3:]
        try:
            s = p.stat()
            rows.append([entry, s.st_mtime_ns, s.st_size])
        except OSError:
            rows.append([entry, None, None])
    return st.digest(st.canon([head_of(repo), rows]))


def store_dirs(folder: Path) -> dict[str, Path]:
    folder = Path(folder)
    found = {}
    if (folder / st.MANIFEST).is_file():
        found[folder.name] = folder
    for p in sorted(folder.glob("*/" + st.MANIFEST)):
        found[p.parent.name] = p.parent
    return found


def load_all(folder: Path) -> dict[str, st.Store]:
    return {name: st.Store.load(root) for name, root in store_dirs(folder).items()}


def load_manifests(folder: Path) -> dict[str, st.Store]:
    return {name: st.Store(json.loads(st.read_text(root / st.MANIFEST)), [], [], root=root) for name, root in store_dirs(folder).items()}


def firmware_commit(store: st.Store) -> str | None:
    for r in store.manifest.get("state", {}).get("roots") or []:
        if r.get("role") == "firmware":
            return r.get("commit")
    return None


def label_of(store: st.Store) -> str:
    return str(store.manifest.get("state", {}).get("label") or firmware_commit(store) or "")


def resolves_to(repo: Path, label: str, head: str, aliases: Mapping[str, str]) -> bool:
    if not label or not head:
        return False
    if label in aliases:
        target = aliases[label].lower()
        return bool(target) and head.lower().startswith(target)
    if HEX_LABEL.match(label) and head.lower().startswith(label.lower()):
        return True
    got = (git(repo, "rev-parse", "--verify", "-q", f"{label}^{{commit}}") or "").strip()
    return bool(got) and got == head


def newest(stores: Mapping[str, st.Store]) -> list[str]:
    def when(name: str) -> tuple:
        root = stores[name].root
        try:
            return ((Path(root) / st.MANIFEST).stat().st_mtime_ns, name)
        except (OSError, TypeError):
            return (0, name)
    if not stores:
        return []
    best = max(stores, key=when)
    label = label_of(stores[best])
    return sorted(n for n, s in stores.items() if label_of(s) == label)


@dataclass
class State:
    names: list[str]
    stores: list[st.Store]
    head: str | None
    label: str
    matched: bool
    held_labels: list[str]
    facts: list[dict] = field(default_factory=list)
    origin: dict[int, st.Store] = field(default_factory=dict)
    by_address: dict[str, list[dict]] = field(default_factory=dict)
    by_kind: dict[str, list[dict]] = field(default_factory=dict)
    findings: list[dict] = field(default_factory=list)
    finding_origin: dict[str, st.Store] = field(default_factory=dict)

    def __post_init__(self) -> None:
        seen = set()
        primary = self.stores[0] if self.stores else None
        active = self.config()
        for s in self.stores:
            for f in s.facts:
                configs = (f.get("scope") or {}).get("configs")
                if configs and active not in configs:
                    continue
                fw = f.get("plane") in FIRMWARE_PLANES
                if not fw and s is not primary:
                    continue
                if fw and not self.matched:
                    continue
                key = st.fact_key(f)
                if key in seen:
                    continue
                seen.add(key)
                self.facts.append(f)
                self.origin[id(f)] = s
                self.by_address.setdefault(f["a"], []).append(f)
                self.by_kind.setdefault(f["kind"], []).append(f)
            if self.matched:
                for g in s.findings:
                    if g["key"] not in self.finding_origin:
                        self.finding_origin[g["key"]] = s
                        self.findings.append(g)

    @property
    def primary(self) -> st.Store | None:
        return self.stores[0] if self.stores else None

    def images(self) -> list[dict]:
        if not self.matched:
            return []
        out = []
        for s in self.stores:
            out += [i for i in s.manifest.get("images") or [] if i.get("built")]
        return sorted(out, key=lambda i: i["id"])

    def image_ids(self) -> list[str]:
        return [i["id"] for i in self.images()]

    def config(self) -> str | None:
        p = self.primary
        if p is None:
            return None
        imgs = [i for i in p.manifest.get("images") or [] if i.get("pairing", {}).get("default")]
        if imgs:
            return sorted(imgs, key=lambda i: i["id"])[0]["pairing"]["default"]
        hw = p.manifest.get("hardware") or []
        return hw[0]["id"] if hw else None

    def get(self, address: str) -> dict | None:
        rows = self.by_address.get(address) or []
        return rows[0] if rows else None

    def all(self, address: str) -> list[dict]:
        return list(self.by_address.get(address) or [])

    def store_of(self, fact: Mapping[str, Any]) -> st.Store | None:
        return self.origin.get(id(fact))

    def content(self) -> str:
        return content_key(self.stores, self.matched)


def content_key(stores: Iterable[st.Store], matched: bool) -> str:
    return st.digest(st.canon(sorted(str(s.manifest.get("content")) for s in stores)) + str(matched))


@dataclass
class Pick:
    names: list[str]
    head: str | None
    label: str
    matched: bool
    held_labels: list[str]


def pick(stores: Mapping[str, st.Store], repo: Path, aliases: Mapping[str, str] | None = None) -> Pick | None:
    if not stores:
        return None
    aliases = dict(aliases or {})
    head = head_of(repo)
    held = sorted({label_of(s) for s in stores.values()})
    at = sorted(n for n, s in stores.items() if resolves_to(repo, label_of(s), head or "", aliases))
    if at:
        return Pick(at, head, label_of(stores[at[0]]), True, held)
    names = newest(stores)
    return Pick(names, head, label_of(stores[names[0]]), False, held)


def select(stores: Mapping[str, st.Store], repo: Path, aliases: Mapping[str, str] | None = None) -> State | None:
    p = pick(stores, repo, aliases)
    if p is None:
        return None
    return State(p.names, [stores[n] for n in p.names], p.head, p.label, p.matched, p.held_labels)


def parse_pairs(items: Iterable[str]) -> dict[str, str]:
    out = {}
    for item in items or []:
        k, sep, v = item.partition("=")
        if sep:
            out[k.strip()] = v.strip()
    return out
