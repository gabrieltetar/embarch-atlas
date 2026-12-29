from __future__ import annotations

import re
from typing import Any, Iterator, Mapping

from ..factstore import store as st
from ..factstore import vocab
from .stores import State

KINDS = tuple(st.contract()["kinds"])
ADDRESS = re.compile(r"^(" + "|".join(KINDS) + r"):\S+$")
NAMED = re.compile(r"(?<![\w:/%.-])(?:" + "|".join(KINDS) + r"):(?:(?!,(?:" + "|".join(KINDS) + r"):)[A-Za-z0-9_.+/$,@%:#!>~-])+")
NAME_FIELDS = ("name", "ref", "path", "callee", "target", "param", "pin", "signal", "on")
LIST_NAME_FIELDS = ("labels", "mpn", "compatible")


def unesc(text: str) -> str:
    return st.unesc(text) if "%" in text else text


def tail(address: str) -> str:
    return unesc(address.split(":", 1)[1]) if ":" in address else address


def walk_strings(x: Any, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(x, str):
        yield path, x
    elif isinstance(x, Mapping):
        for k, v in x.items():
            yield from walk_strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from walk_strings(v, path)


def names_of(f: Mapping[str, Any]) -> set[str]:
    a = f["a"]
    kind = f["kind"]
    v = f.get("v") or {}
    out = set()
    parts = [unesc(p) for p in a.split(":")[1:]]
    if parts:
        out.add(parts[-1])
    if kind in ("pad",) and len(parts) >= 3:
        out.add(f"{parts[1]}-{parts[2]}")
        out.add(f"{parts[0]}:{parts[1]}-{parts[2]}")
        if v.get("name"):
            out.add(f"{parts[1]}-{v['name']}")
    if kind in ("part", "net", "bom") and len(parts) >= 2:
        out.add(f"{parts[0]}:{parts[1]}")
    if kind == "reg" and len(parts) >= 3:
        out.add(f"{parts[1]}.{parts[2]}")
    if kind == "field" and len(parts) >= 4:
        out.add(f"{parts[1]}.{parts[2]}.{parts[3]}")
        out.add(f"{parts[2]}.{parts[3]}")
    if kind == "prop" and "#" in a:
        out.add(unesc(a.rsplit("#", 1)[1]))
    if kind == "use":
        subject = str(v.get("subject") or "")
        if subject:
            out.add(tail(subject).split(":")[-1])
    if kind in ("limit", "timing", "tpin", "tpass", "treg", "quirk", "strap", "formula", "std", "says", "trait") and parts:
        out.add(parts[-1].split(".")[-1])
    for k in NAME_FIELDS:
        val = v.get(k)
        if isinstance(val, str) and val and len(val) < 80:
            out.add(val)
    for k in LIST_NAME_FIELDS:
        val = v.get(k)
        if isinstance(val, list):
            out |= {x for x in val if isinstance(x, str) and x}
    if kind == "sym" and str(v.get("name", "")).startswith("CONFIG_"):
        out.add(str(v["name"])[len("CONFIG_"):])
    return {n for n in out if n}


def text_of(f: Mapping[str, Any]) -> str:
    v = f.get("v") or {}
    bits = [f["a"]]
    for _, s in walk_strings(v):
        if len(s) < 400:
            bits.append(s)
    for key in ("gap", "absent", "na"):
        if f.get(key):
            bits.append(str((f.get(key) or {}).get("reason") or ""))
    return " ".join(bits)


class Index:
    def __init__(self, state: State):
        self.state = state
        self._mcu: list[str] | None = None
        self._claims: dict[str, list[tuple[str, dict, str]]] = {}
        self.names: dict[str, set[str]] = {}
        self.refs: dict[str, list[tuple[str, dict]]] = {}
        self.text: list[tuple[dict, str]] = []
        known = state.by_address
        for f in state.facts:
            for n in names_of(f):
                self.names.setdefault(n.lower(), set()).add(f["a"])
            for path, s in walk_strings(f.get("v") or {}):
                if s in known and s != f["a"]:
                    self.refs.setdefault(s, []).append((path, f))
            for p in f.get("premises") or []:
                if p in known:
                    self.refs.setdefault(p, []).append(("premises", f))
            self.text.append((f, text_of(f)))
        self.types = sorted({f["a"] for f in state.by_kind.get("type", [])})
        self.type_names: dict[str, str] = {}
        for f in state.by_kind.get("type", []):
            v = f.get("v") or {}
            for n in [v.get("name")] + list(v.get("mpn") or []) + [tail(f["a"])]:
                if isinstance(n, str) and n:
                    self.type_names[n.lower()] = f["a"]

    def names_for(self, f: Mapping[str, Any]) -> set[str]:
        return names_of(f)

    def named(self, name: str) -> list[str]:
        return sorted(self.names.get(name.lower(), set()))

    def referrers(self, address: str, field: str | None = None, kind: str | None = None) -> list[dict]:
        out, seen = [], set()
        for path, f in self.refs.get(address, []):
            if field is not None and path.split(".")[0] != field:
                continue
            if kind is not None and f["kind"] != kind:
                continue
            if id(f) not in seen:
                seen.add(id(f))
                out.append(f)
        return out

    def claims_at(self, address: str) -> list[tuple[str, dict, str]]:
        """Every claim that holds an address: the relation read from it (a predicate or its inverse), the fact that states it, the other end."""
        if address in self._claims:
            return self._claims[address]
        stating = {id(f): f for f in [*self.state.all(address), *(f for _, f in self.refs.get(address, []))]}
        out = []
        for f in stating.values():
            for c in vocab.claims(f):
                if c.subject == address:
                    out.append((c.predicate, f, c.object))
                elif c.object == address:
                    out.append((vocab.predicates()[c.predicate]["inverse"], f, c.subject))
        order = {p: n for n, p in enumerate(vocab.predicates())}
        backward = {p["inverse"]: order[name] for name, p in vocab.predicates().items()}
        self._claims[address] = sorted(out, key=lambda r: order.get(r[0], backward.get(r[0], 0)))
        return self._claims[address]

    def linked(self, address: str, step: str, kind: str | None = None) -> list[tuple[dict, str]]:
        """One step along a predicate or an inverse: the fact that states each claim, and the address it leads to."""
        return [(f, other) for name, f, other in self.claims_at(address) if name == step and (kind is None or st.kind_of(other) == kind)]

    def by_kind(self, kind: str) -> list[dict]:
        return self.state.by_kind.get(kind, [])

    def type_of(self, text: str) -> str | None:
        t = text.strip().lower()
        if t in self.type_names:
            return self.type_names[t]
        if t.startswith("type:") and t in {x.lower() for x in self.types}:
            return next(x for x in self.types if x.lower() == t)
        longest = max((n for n in self.type_names if len(n) >= 4 and t.startswith(n)), key=len, default=None)
        if longest:
            return self.type_names[longest]
        begun = {a for n, a in self.type_names.items() if len(t) >= 5 and n.startswith(t)}
        return begun.pop() if len(begun) == 1 else None         # a beginning that two types share names neither

    def mcu_parts(self) -> list[str]:
        if self._mcu is None:
            imgs = self.state.primary.manifest.get("images") or [] if self.state.primary else []
            self._mcu = sorted({i["part"] for i in imgs if i.get("part")})
        return self._mcu

    def chip_of(self, part: str) -> str | None:
        """The chip of an MCU part: what the part states, else what its image was built for."""
        if part not in self.mcu_parts():
            return None
        stated = ((self.state.get(part) or {}).get("v") or {}).get("chip")
        built = {i["chip"] for i in self.state.primary.manifest["images"] if i.get("part") == part and i.get("chip")}
        return stated or (built.pop() if len(built) == 1 else None)

    def chips(self) -> list[str]:
        return sorted(f["a"] for f in self.by_kind("chip"))


def addresses(text: str) -> list[str]:
    """The addresses a printed line names, each once. A comma parts two of them, though a name may hold one."""
    return list(dict.fromkeys(m.group(0).rstrip(".,:") for m in NAMED.finditer(text) if not m.group(0).endswith("...")))


def is_address(text: str) -> bool:
    return bool(ADDRESS.match(text.strip()))
