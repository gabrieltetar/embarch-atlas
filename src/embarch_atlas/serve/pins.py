"""Which pin of a datasheet a pad is: by name, and by number where the record gives one. Every join of the two goes through `record_of`."""
from __future__ import annotations

import functools
import re
from typing import Any, Iterable, Mapping

from . import render
from .view import Index

# The marks of an active-low pin: nCS, /CS, ~CS, !CS, CS#, CS*, CS_N, CS_B.
MARK = re.compile(r"^(?:n(?=[A-Z])|[/~!])|(?:[#*]|_[nNbB])$")
DRAWN = re.compile(r"[\\{}\s]")                                              # an overbar as schematic tools write it: ~{CS}, C\S\
SEPARATOR = re.compile(r"(?<=[^\W_])[_.\-/]+(?=[^\W\d_])|(?<=[^\W\d_])[_.\-/]+(?=[^\W_])")     # never between two digits: P1.10 is not P11.0
BALL = re.compile(r"[a-z]{1,2}\d+$")


def norm(x: Any) -> str:
    return str(x if x is not None else "").strip().casefold()


@functools.lru_cache(maxsize=8192)
def plain(name: str) -> str:
    """A pin's name without case, active-low mark and separators. The sign of D+ and D- stays."""
    return SEPARATOR.sub("", MARK.sub("", DRAWN.sub("", name))).casefold()


@functools.lru_cache(maxsize=8192)
def alternates(name: str) -> frozenset[str]:
    """The functions of a name such as SDO/SA0."""
    return frozenset(x for x in (plain(part) for part in re.split(r"[/(),|]", name)) if len(x) > 1)


def name_of(pad: Mapping[str, Any]) -> str:
    v = pad.get("v") or {}
    return "" if norm(v.get("name")) == norm(v.get("number")) else str(v.get("name") or "").strip()


def number_of(pad: Mapping[str, Any]) -> str:
    return norm((pad.get("v") or {}).get("number"))


def pin_name(tpin: Mapping[str, Any]) -> str:
    return str(tpin["v"].get("name") or "")


def numbers_of(tpin: Mapping[str, Any]) -> set[str]:
    return {norm(n) for n in tpin["v"].get("numbers") or []}


def held(rows: Iterable[dict]) -> list[dict]:
    one = {f["a"]: f for f in reversed(list(rows)) if f.get("status") == "held"}
    return [one[a] for a in sorted(one)]


def alike(pad: Mapping[str, Any], pads: list[dict], tpins: list[dict]) -> list[dict]:
    """The records with a named pad's name. One that differs by its marks counts only when no other pad and no other record does: Q is not /Q."""
    name = name_of(pad)
    exact = [t for t in tpins if norm(pin_name(t)) == norm(name)]
    if exact:
        return exact
    loose = [t for t in tpins if plain(pin_name(t)) == plain(name)]
    spelled = {norm(pin_name(t)) for t in loose}, {norm(name_of(p)) for p in pads if plain(name_of(p)) == plain(name)}
    if loose:
        return loose if all(len(x) == 1 for x in spelled) else []
    mine = alternates(name)
    return [t for t in tpins if number_of(pad) in numbers_of(t) and mine and (theirs := alternates(pin_name(t)))
            and (mine <= theirs or theirs <= mine)]


def by_name(pad: Mapping[str, Any], pads: list[dict], tpins: list[dict]) -> list[dict]:
    rows = alike(pad, pads, tpins)
    return [t for t in rows if number_of(pad) in numbers_of(t)] or [t for t in rows if not numbers_of(t)]


def renumbered(pads: list[dict], tpins: list[dict]) -> dict | None:
    """A named pad whose name and number the records do not give together: the board fits another package than they number."""
    for p in pads:
        if name_of(p) and not by_name(p, pads, tpins) and (alike(p, pads, tpins) or any(number_of(p) in numbers_of(t) for t in tpins)):
            return p
    return None


def one_package(pads: list[dict], tpins: list[dict]) -> bool:
    """Whether the records number one package: each number is one pin's, all are written one way, and the part has a pad for each."""
    names: dict[str, set[str]] = {}
    for t in tpins:
        for n in numbers_of(t):
            names.setdefault(n, set()).add(norm(pin_name(t)))
    styles = {bool(BALL.match(n)) for n in names}
    return all(len(x) == 1 for x in names.values()) and len(styles) < 2 and len(names) <= len(pads)


def record_of(pad: Mapping[str, Any], pads: list[dict], tpins: list[dict]) -> dict | None:
    """The datasheet's record of a pad's pin, or None. The names must agree, and the number where the record gives one: the store holds no
    package for either, so a number that differs may be another pin's. A pad with no name goes by its number only where the records number
    one package and no named pad of the part contradicts them."""
    if name_of(pad):
        rows = by_name(pad, pads, tpins)
    elif one_package(pads, tpins) and renumbered(pads, tpins) is None:
        rows = [t for t in tpins if number_of(pad) in numbers_of(t)]
    else:
        rows = []
    return min(rows, key=lambda t: (-render.rank(render.prov(t)), t["a"])) if rows else None


def type_claim(ix: Index, part: str) -> tuple[dict, str] | None:
    """The claim that gives a part its datasheet type, and the type. None where claims name two."""
    got = ix.linked(part, "is-a", "type")
    return got[0] if len({t for _, t in got}) == 1 else None


def records(ix: Index, of: str, kind: str = "tpin") -> list[dict]:
    return held(f for f, _ in ix.linked(of, "documented-by", kind))
