"""One hardware configuration as a circuit, and the lookups the rules share: what a net reaches, which nets are rails, whose pin is whose.

A net is a ground or has a voltage when its fact says so, or when its printed name is exactly that (`GND`, `3V3`, `VDD_1V8`). Nothing
else is read off a name here.
"""
from __future__ import annotations

import functools
import re
from decimal import Decimal
from typing import Any, Iterable, Mapping, NamedTuple

from . import store as st

GROUND = re.compile(r"^[ADPS]?(GND|VSS)(_?(A|D|P|ISO|\d+))?$", re.I)
VOLTS = re.compile(r"^(?:V|VDD_?|VCC_?|\+|P)?(\d{1,2})V(\d{0,2})$", re.I)
SEPARATOR = re.compile(r"[/_,()\s|]+")
PLAIN = re.compile(r"[^A-Z0-9]")
SERIES_MAX = Decimal(1000)      # a resistor up to this carries a signal on; a larger one pulls


class Reach(NamedTuple):
    nets: tuple[str, ...]
    pads: tuple[dict, ...]
    through: tuple[dict, ...]       # the parts and contacts crossed


def plain(text: Any) -> str:
    return PLAIN.sub("", str(text or "").upper())


def tokens(name: Any) -> set[str]:
    """`SDO/SA0` is SDO, SA0 and SDOSA0."""
    return {plain(x) for x in [str(name or ""), *SEPARATOR.split(str(name or ""))]} - {""}


def fitted(part: Mapping[str, Any] | None) -> bool:
    return part is not None and part["v"].get("fitted") is not False


def ohms(part: Mapping[str, Any]) -> Decimal | None:
    q = part["v"].get("value")
    return st.amount(q) if st.is_quantity(q) and q["u"] == "Ohm" else None


class Shared:
    """What no configuration changes, by what the rules look it up with."""
    def __init__(self, store: st.Store):
        self.of: dict[tuple[str, str], list[dict]] = {}         # (kind, the type or chip it documents) -> facts
        for kind in ("limit", "timing", "tpin", "strap", "treg", "tpass"):
            for f in store.select(kind=kind, held=True):
                self.of.setdefault((kind, f["v"]["of"]), []).append(f)
        self.uses: dict[str, dict[tuple[str, str], dict]] = {}   # image -> (subject, setting) -> the chip-use line, whatever its status
        for f in store.select(kind="use"):
            v = f["v"]
            self.uses.setdefault(f["scope"]["image"], {})[(v["subject"], v["setting"])] = f
        self.props: dict[str, list[dict]] = {}
        for f in store.select(kind="prop", held=True):
            self.props.setdefault(f["v"]["node"], []).append(f)


class View:
    def __init__(self, store: st.Store, config: str, shared: Shared):
        self.store, self.config, self.shared = store, config, shared
        held = lambda kind: store.select(kind=kind, config=config, held=True)
        self.facts = {f["a"]: f for kind in ("part", "net", "pad", "mate") for f in held(kind)}
        self.pads_of: dict[str, list[dict]] = {}
        self.pads_on: dict[str, list[dict]] = {}
        self.pads_for: dict[str, list[dict]] = {}                # a chip pin -> its pads
        for f in (x for x in self.facts.values() if x["kind"] == "pad"):
            self.pads_of.setdefault(f["v"]["part"], []).append(f)
            if f["v"].get("net"):
                self.pads_on.setdefault(f["v"]["net"], []).append(f)
            if f["v"].get("chip_pin"):
                self.pads_for.setdefault(f["v"]["chip_pin"], []).append(f)
        self.contacts: dict[str, list[tuple[dict, str]]] = {}
        for f in (x for x in self.facts.values() if x["kind"] == "mate"):
            self.contacts.setdefault(f["v"]["pad"], []).append((f, f["v"]["to"]))
            self.contacts.setdefault(f["v"]["to"], []).append((f, f["v"]["pad"]))
        self.claims: dict[str, list[dict]] = {}
        for f in held("rel"):
            self.claims.setdefault(f["v"]["predicate"], []).append(f)
        self.powering = {f["v"]["subject"]: f for f in self.claims.get("powers", [])}
        self._reach: dict[str, Reach] = {}
        self._trace: dict[str, Reach] = {}

    # ---------------------------------------------------------------- nets

    def net(self, address: str | None) -> dict | None:
        return self.facts.get(address or "")

    def is_ground(self, address: str | None) -> bool:
        net = self.net(address)
        return net is not None and (net["v"].get("role") == "ground" or bool(GROUND.match(net["v"]["name"])))

    def voltage(self, address: str | None) -> dict | None:
        net = self.net(address)
        if net is None or net["v"].get("voltage"):
            return net and net["v"]["voltage"]
        m = VOLTS.match(net["v"]["name"])
        return st.quantity(f"{m[1]}.{m[2] or 0} V") if m else None

    def is_supply(self, address: str | None) -> bool:
        net = self.net(address)
        return net is not None and not self.is_ground(address) and (net["v"].get("role") == "rail" or address in self.powering
                                                                    or self.voltage(address) is not None)

    def supply_facts(self, address: str) -> list[dict]:
        """Why a net is a rail, for a finding's premises."""
        return [f for f in (self.net(address), self.powering.get(address)) if f]

    def is_rail(self, address: str | None) -> bool:
        return self.is_ground(address) or self.is_supply(address)

    def reach(self, address: str) -> Reach:
        """The net and what series parts of two pads and mated contacts join it to, never through a rail or a capacitor."""
        if address in self._reach:
            return self._reach[address]
        nets, through = [address], {}
        if not self.is_rail(address):
            for net in nets:
                for pad in self.pads_on.get(net, []):
                    part = self.facts.get(pad["v"]["part"])
                    if not fitted(part):
                        continue
                    steps = [(part, p) for p in self.pads_of[part["a"]] if p["a"] != pad["a"]] if self.is_series(part) else []
                    steps += [(mate, self.facts.get(to)) for mate, to in self.contacts.get(pad["a"], [])]
                    for by, far in steps:
                        to = far["v"].get("net") if far else None
                        if to and to not in nets and not self.is_rail(to):
                            nets.append(to)
                            through[by["a"]] = by
        out = Reach(tuple(nets), tuple(p for n in nets for p in self.pads_on.get(n, []) if fitted(self.facts.get(p["v"]["part"]))),
                    tuple(through.values()))
        self._reach[address] = out
        return out

    def trace(self, address: str) -> Reach:
        """`reach`, and on through a part of several channels where its datasheet pairs two pins that pair with nothing else."""
        if address in self._trace:
            return self._trace[address]
        first = self.reach(address)
        nets, pads, through = list(first.nets), list(first.pads), {f["a"]: f for f in first.through}
        for pad in pads:
            for far, by in self.paired(pad) if not self.is_rail(pad["v"]["net"]) else ():
                to = far["v"].get("net")
                if to and to not in nets and not self.is_rail(to):
                    on = self.reach(to)
                    nets += [n for n in on.nets if n not in nets]
                    pads += [p for p in on.pads if p not in pads]
                    through.update({f["a"]: f for f in [*by, *on.through]})
        out = self._trace[address] = Reach(tuple(nets), tuple(pads), tuple(through.values()))
        return out

    def paired(self, pad: Mapping[str, Any]) -> list[tuple[dict, list[dict]]]:
        """The one pad of its part a pad passes its signal to, and the facts that say so."""
        part = self.facts.get(pad["v"]["part"])
        rows = self.documents("tpass", part) if fitted(part) and not part["v"].get("chip") else []
        if not rows:
            return []
        ends = {str(r["v"][k]): [p for p in self.pads_of[part["a"]] if p["v"]["number"] == str(r["v"][k]) or tokens(r["v"][k]) & self.names(p)]
                for r in rows for k in ("from", "to")}
        pairs = [(ends[str(a)], ends[str(b)], r) for r in rows for a, b in ((r["v"]["from"], r["v"]["to"]), (r["v"]["to"], r["v"]["from"]))]
        mine = [(far, r) for near, far, r in pairs if pad in near]
        if not mine or any(len(near) != 1 or len(far) != 1 for near, far, r in pairs if pad in near or pad in far):
            return []
        far = mine[0][0][0]
        partners = [x for near, to, _ in pairs if far in near for x in to]
        if any(to[0] != far for to, _ in mine) or any(x != pad for x in partners):
            return []
        records = [t for p in (pad, far) if (t := self.record(p))]
        return [(far, [part, pad, far, mine[0][1], *records])]

    def is_series(self, part: Mapping[str, Any]) -> bool:
        value = part["v"].get("value")
        if len(self.pads_of.get(part["a"], [])) != 2 or (st.is_quantity(value) and value["u"] == "F"):
            return False
        r = ohms(part)
        return r is None or r <= SERIES_MAX

    def pulls(self, net: str) -> list[tuple[dict, dict]]:
        """Each two-pad resistor above a series value on a net, with its far pad. One that is not fitted is given too: the caller reads it."""
        out = []
        for pad in self.pads_on.get(net, []):
            part = self.facts.get(pad["v"]["part"])
            pads = self.pads_of.get(pad["v"]["part"], [])
            r = ohms(part) if part else None
            if r is not None and r > SERIES_MAX and len(pads) == 2:
                out.append((part, next(p for p in pads if p["a"] != pad["a"])))
        return out

    # ---------------------------------------------------------------- pins

    def chip_pads(self, pin: str, part: str) -> list[dict]:
        return [p for p in self.pads_for.get(pin, []) if p["v"]["part"] == part]

    def chip_net(self, pin: str, part: str) -> tuple[dict, str] | None:
        """The one net a chip pin is on, with its pad."""
        pads = [p for p in self.chip_pads(pin, part) if p["v"].get("net")]
        return (pads[0], pads[0]["v"]["net"]) if len({p["v"]["net"] for p in pads}) == 1 else None

    def record(self, pad: Mapping[str, Any]) -> dict | None:
        """The datasheet's record of a pad: by its number, unless the sheet names the pad otherwise."""
        part = self.facts.get(pad["v"]["part"])
        found = [t for t in self.shared.of.get(("tpin", (part or {"v": {}})["v"].get("type") or ""), [])
                 if pad["v"]["number"] in t["v"]["numbers"]
                 and (not pad["v"].get("name") or tokens(pad["v"]["name"]) & tokens(t["v"]["name"]))]
        return found[0] if len(found) == 1 else None

    def names(self, pad: Mapping[str, Any]) -> set[str]:
        record = self.record(pad)
        return tokens(pad["v"].get("name")) | (tokens(record["v"]["name"]) if record else set())

    def documents(self, kind: str, part: Mapping[str, Any]) -> list[dict]:
        return self.shared.of.get((kind, part["v"].get("type") or ""), [])

    def board_search(self, nets: Iterable[str]) -> list[str] | None:
        """The sources that hold every pad of the boards some nets are on, or None where one was not read in full."""
        rows = [self.store.covered("pad", "board:" + b) for b in sorted({n.split(":")[1] for n in nets})]
        return sorted({s for r in rows for s in r["sources"]}) if all(rows) else None


def view(store: st.Store, config: str) -> View:
    """The circuit of a configuration, made once: every rule of a run reads the same one, and `rules.run` drops them when it is done."""
    held = store.__dict__.setdefault("_circuits", {})
    if config not in held:
        shared = held.setdefault("", None) or Shared(store)
        held[""] = shared
        held[config] = View(store, config, shared)
    return held[config]


@functools.lru_cache(maxsize=None)
def as_int(text: str) -> int | None:
    try:
        return int(text, 0)
    except ValueError:
        return None
