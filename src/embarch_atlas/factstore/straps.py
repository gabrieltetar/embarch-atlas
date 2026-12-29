"""The bus address a board gives a part: its datasheet's strap records read against what the strap pads are tied to.

A row fits, does not fit, or cannot be told: a pad something may drive, a condition whose words are not known, a resistor of no value.
What cannot be told stays among the addresses the part may answer at.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Iterator, Mapping, NamedTuple

from . import store as st
from .circuit import View, fitted, ohms, tokens

ADDRESS = re.compile(r"^0x([0-9a-f]{2})\b", re.I)
LOW = {"low", "0", "gnd", "agnd", "dgnd", "vss", "ground", "l", "down"}
HIGH = {"high", "1", "vdd", "vcc", "vio", "vddio", "avdd", "dvdd", "vs", "supply", "h", "up"}
OPEN = {"open", "float", "floating", "unconnected", "nc"}
UNCONNECTED = re.compile(r"\b(?:not|no)[ -]connect(?:ed|ion)?\b", re.I)
RESISTOR = re.compile(r"(\d+(?:\.\d+)?)\s*([kKmM]?)\s*(?:Ω|Ω|ohms?|R)(?![a-z])", re.I)
SCALE = {"": 1, "k": 1000, "K": 1000, "M": 10 ** 6, "m": Decimal("0.001")}
FIXED = ("fixed", "always", "")
SEVERAL = re.compile(r"\s*(?:[,;&+]|\band\b)\s*", re.I)
SAME = Decimal("0.02")          # a strap resistor is the value the table names when it is this near


class Tie(NamedTuple):
    level: str | None           # low, high or open; None where another part may drive the pad
    ohms: Decimal | None        # what ties it there: 0 for a wire
    own: list[dict]             # signal pads of the same part on its net
    read: list[dict]


class Row(NamedTuple):
    fact: dict
    value: int
    fits: bool | None
    pads: list[dict]
    ties: list[Tie]


class Address(NamedTuple):
    rows: list[Row]             # the rows that may hold, each with its value; none when nothing can be said
    sure: bool                  # one address is left
    why: str                    # what is missing where it is not sure

    @property
    def read(self) -> list[dict]:
        return [f for r in self.rows for f in (r.fact, *(x for t in r.ties for x in t.read))]

    def is_at(self, address: int) -> bool | None:
        """Whether the part answers there. A printed address above 0x7f has its read/write bit; a lower one may, which only leaves it open."""
        if not self.rows:
            return None
        if not any(address in (r.value, r.value >> 1) for r in self.rows):
            return False
        return True if self.sure and address == seven_bit(self.rows[0].value) else None


def seven_bit(value: int) -> int:
    return value if value < 0x80 else value >> 1


def texts(x: Any) -> list[str]:
    return [v for v in (x.values() if isinstance(x, Mapping) else x if isinstance(x, list) else [x]) if isinstance(v, str)]


def address_of(c: View, part: Mapping[str, Any]) -> Address | None:
    """None where no record of the part's type gives an address."""
    stated = [(f, int(m[1], 16)) for f in c.documents("strap", part) for x in texts(f["v"]["selects"]) if (m := ADDRESS.match(x))]
    if not stated:
        return None
    rows = [judged(c, part, f, value) for f, value in stated]
    if any(r.pads for r in rows) or any(is_fixed(r.fact) for r in rows):
        rows = [r for r in rows if r.pads or is_fixed(r.fact)]
    else:
        return Address([], False, f"no pad of {part['a']} is the strap pin its datasheet names")
    if len({frozenset(p["a"] for p in r.pads) for r in rows}) > 1:
        return Address([r for r in rows if r.fits is not False], False, f"the datasheet straps the address of {part['a']} in more than one way")
    left = [r for r in rows if r.fits] or [r for r in rows if r.fits is None]
    sure = len({r.value for r in left}) == 1 and all(r.fits for r in left)
    pads = " and ".join(p["a"] for p in rows[0].pads)
    open_ = any(t.level == "open" for t in rows[0].ties)
    return Address(left, sure, "" if sure else f"{pads} is open and no strap record says what that selects" if open_ and not left
                   else f"what {pads} is tied to is not a level a strap record names")


def is_fixed(f: Mapping[str, Any]) -> bool:
    return not f["v"]["pin"] and f["v"]["condition"].strip().lower() in FIXED


def judged(c: View, part: Mapping[str, Any], f: dict, value: int) -> Row:
    if is_fixed(f):
        return Row(f, value, True, [], [])
    pads, ties, fits = [], [], []
    for pin, said in pins_of(c, part, f["v"]["pin"], f["v"]["condition"]):
        on = [p for p in c.pads_of.get(part["a"], []) if c.names(p) & tokens(pin)]
        if len(on) != 1:
            return Row(f, value, None, [], [])
        tie = tied(c, on[0])
        pads.append(on[0])
        ties.append(tie)
        fits.append(None if said is None else holds(c, part, tie, pin, said))
    return Row(f, value, False if False in fits else None if None in fits else True, pads, ties)


def pins_of(c: View, part: Mapping[str, Any], pin: str, condition: str) -> Iterator[tuple[str, str | None]]:
    """Each strap pin with its own condition. `A1, A0` with `GND, VS` is two pins, `SDO/SA0` one pin of two names."""
    names = [x for x in SEVERAL.split(pin) if x]
    if len(names) == 1 and "/" in pin and len({p["a"] for p in c.pads_of.get(part["a"], []) if c.names(p) & tokens(pin)}) > 1:
        names = [x for x in pin.split("/") if x]
    if len(names) < 2:
        yield pin, condition
        return
    said = [x for x in SEVERAL.split(condition) if x]
    if len(said) < len(names) and "/" in condition:
        said = [x for x in condition.split("/") if x]
    by_name = {n: x for x in said for n in names if re.match(rf"\s*{re.escape(n)}(?![A-Za-z0-9])", x, re.I)}
    if len(by_name) != len(names):
        by_name = dict(zip(names, said)) if len(said) == len(names) and not by_name else {}
    for n in names:
        yield n, by_name.get(n)


def tied(c: View, pad: dict) -> Tie:
    """What a pad is tied to: a rail, one through fitted resistors, or nothing. Capacitors and test points tie it to nothing."""
    net = pad["v"].get("net")
    record = [r] if (r := c.record(pad)) else []
    if not net:
        return Tie("open", None, [], [pad, *record])
    if c.is_rail(net):
        return Tie("low" if c.is_ground(net) else "high", Decimal(0), [], [pad, *record, *c.supply_facts(net)])
    reach = c.reach(net)
    found, read, own = [], [pad, *record, *reach.through], []
    straps = {n for f in c.documents("strap", c.facts[pad["v"]["part"]]) for n in tokens(f["v"]["pin"])}
    for p in reach.pads:
        part, others = c.facts[p["v"]["part"]], [q for q in c.pads_of[p["v"]["part"]] if q["a"] != p["a"]]
        value = part["v"].get("value")
        if p["a"] == pad["a"] or not others or (st.is_quantity(value) and value["u"] == "F"):
            continue
        if part["a"] == pad["v"]["part"]:
            supply = [level for level, names in (("low", LOW), ("high", HIGH)) if {n.lower() for n in c.names(p)} & names]
            if len(supply) == 1:
                return Tie(supply[0], Decimal(0), [], [*read, p])
            own += [p] if not c.names(p) & straps else []
            continue
        to = others[0]["v"].get("net") if len(others) == 1 else None
        if to in reach.nets or part in reach.through or any(m in reach.through for m, _ in c.contacts.get(p["a"], [])):
            continue                    # a part or a contact the net already goes on through
        if ohms(part) is not None and c.is_rail(to):
            found.append(("low" if c.is_ground(to) else "high", ohms(part)))
            read += [part, p, others[0], *c.supply_facts(to)]
        else:
            found.append((None, None))
    if not found:
        return Tie(None if own else "open", None, own, read + own)
    levels = {level for level, _ in found}
    if len(levels) != 1 or own:
        return Tie(None, None, own, read + own)
    return Tie(levels.pop(), found[0][1] if len(found) == 1 else None, own, read)


def holds(c: View, part: Mapping[str, Any], tie: Tie, pin: str, condition: str) -> bool | None:
    """Whether a tie is what a condition's words name: a level, a resistor to it, nothing, or another pin of the part."""
    sizes = RESISTOR.findall(condition)
    words = set(re.split(r"[^a-z0-9]+", RESISTOR.sub(" ", condition).lower())) - {x.lower() for x in tokens(pin)} - {""}
    others = {n for p in c.pads_of[part["a"]] for n in c.names(p)}
    levels = [name for name, said in (("low", LOW), ("high", HIGH), ("open", OPEN)) if words & said]
    if UNCONNECTED.search(condition):
        levels = [*[x for x in levels if x != "open"], "open"]
    to = sorted(w.upper() for w in words if w.upper() in others and w not in LOW | HIGH | OPEN and not w.isdigit())
    if len(sizes) > 1 or len(levels) + len(to) != 1 and not (sizes and not levels and not to):
        return None
    if to:
        named = [p for p in c.pads_of[part["a"]] if to[0] in c.names(p)]
        return True if any(p in tie.own for p in named) else False if all(p["v"].get("net") for p in named) else None
    if tie.own:
        return False
    if tie.level is None:
        return None
    want = levels[0] if levels else "low"           # a resistor table names no rail where the resistor goes to ground
    if tie.level != want:
        return False if levels else None
    if not sizes:
        return True
    size = Decimal(sizes[0][0]) * SCALE[sizes[0][1]]
    return None if tie.ohms is None else abs(tie.ohms - size) <= SAME * size


def shown(tie: Tie) -> str:
    return tie.level or "to " + "/".join(str(p["v"].get("name") or p["v"]["number"]) for p in tie.own)
