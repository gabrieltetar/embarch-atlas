"""Which part of the boards a device of the firmware is: a `rep` fact for each device whose driver names a part.

The compatible names the type, against the parts' own numbers and those of their datasheets. Of several such parts the evidence is the
bus, whose chip pins reach the part's pads, and the address, which its straps select. A part is taken when it is shown to be the one,
or when every other one is shown not to be; else the fact is a gap that names what is left. Whatever a binding's reader wrote for a
device and its bus is enough: nothing here knows a framework. Where an engineer said which part a device is, that stands.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple

from . import circuit, crosschecks, straps
from . import store as st
from .ledger import Ledger
from .settled import SAID, Settled

CODE = tuple(Path(m).resolve() for m in (__file__, circuit.__file__, straps.__file__, crosschecks.__file__))
BUS_NODE = re.compile(r"i2c|twi|spi|uart|serial|i3c|smbus")
TWO_WIRE = re.compile(r"i2c|twi|i3c|smbus")
MODEL = re.compile(r"(?=.*\d)[a-z0-9]{4,}$")
SHOWN = 6


class Named(NamedTuple):
    parts: list[dict]
    exact: bool                 # the number itself, and not a family that holds it


class Evidence(NamedTuple):
    part: dict
    bus: bool | None
    address: bool | None
    read: list[dict]
    why: str                    # what could not be told

    @property
    def out(self) -> bool:
        return self.bus is False or self.address is False


def write(L: Ledger, store: st.Store, image: Mapping[str, Any], said: Iterable[Settled] = ()) -> None:
    config = image["pairing"].get("default")
    if not config:
        return
    try:
        Resolver(L, store, image, circuit.view(store, config), said).run()
    finally:
        store.__dict__.pop("_circuits", None)


def plain(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def model_of(compatible: str) -> str | None:
    """`vendor,abc7xx-alert` is abc7xx. None where the name has no part number in it."""
    token = re.split(r"[-_]", compatible.partition(",")[2].lower())[0]
    return token if MODEL.match(token) else None


def fits(model: str, number: str) -> int:
    """2 when a part number is the model's own, or that and its package; 1 when it only begins as the model does, which a family and a
    sister part do too; 0."""
    if number == model or number.startswith(model) and model[-1].isdigit() and number[len(model)].isalpha():
        return 2
    return int(bool(re.match("".join("[0-9a-z]" if ch == "x" else ch for ch in model), number)))


class Resolver:
    def __init__(self, L: Ledger, store: st.Store, image: Mapping[str, Any], c: circuit.View, said: Iterable[Settled]):
        self.L, self.store, self.image, self.c = L, store, image, c
        self.uses = c.shared.uses.get(image["id"], {})
        self.nodes = {f["a"].partition(":")[2]: f for f in store.select(kind="node", image=image["id"], held=True)}
        self.devs = {f["a"].partition(":")[2]: f for f in store.select(kind="dev", image=image["id"], held=True)}
        self.parts = [f for f in sorted(c.facts.values(), key=lambda f: f["a"]) if f["kind"] == "part" and not f["v"].get("chip")]
        self.done: dict[str, dict] = {}         # a device's tail -> the part it is
        mine = [s for s in said if s.draft.get("config") in (None, c.config)]
        self.said = {s.draft["claim"]["subject"]: s for s in mine if s.confirmed}
        self.refused: dict[str, list[Settled]] = {}
        for s in mine:
            if not s.confirmed:
                self.refused.setdefault(s.draft["claim"]["subject"], []).append(s)

    def run(self) -> None:
        named = {tail: got for tail, dev in sorted(self.devs.items()) if (got := self.named(tail, dev)) is not None}
        found: dict[str, tuple[Evidence | None, list[Evidence], str]] = {}
        for tail in [t for t, dev in self.devs.items() if dev["a"] in self.said]:
            self.stated(tail, self.said[self.devs[tail]["a"]])
            named.pop(tail, None)
        for tail, (parts, exact) in named.items():
            rivals = [t for t in named if t != tail and self.driver(t) == self.driver(tail) and named[t].parts]
            found[tail] = self.choose(tail, parts, exact, alone=not rivals)
        taken: dict[tuple[str, str], list[str]] = {}
        for tail, (one, _, _) in found.items():
            if one:
                taken.setdefault((self.driver(tail), one.part["a"]), []).append(tail)
        for tail, (one, left, why) in found.items():
            others = [t for t in taken[(self.driver(tail), one.part["a"])] if t != tail] if one else []
            if others and not (sure(one) and not any(sure(found[t][0]) for t in others)):
                why, one = f"{one.part['a']} is also the only part left for {', '.join(self.devs[t]['a'] for t in others)}", None
            above = self.above(tail)
            if one is None and above in self.done and any(e.part is self.done[above] for e in left) and not self.devs[tail]["v"].get("address"):
                one = Evidence(self.done[above], None, None, [self.devs[above]], "")       # a function of the part its parent node is
            if one:
                self.done[tail] = one.part
            self.fact(tail, one, left, why)

    # ---------------------------------------------------------------- what the firmware says of a device

    def driver(self, tail: str) -> str:
        return str(self.devs[tail]["v"].get("driver"))

    def above(self, tail: str) -> str | None:
        """The nearest device a node is nested in."""
        while "/" in tail:
            tail = tail.rpartition("/")[0]
            if tail in self.devs:
                return tail
        return None

    def on_board(self, tail: str) -> bool:
        """A node of the chip's own is no part of a board: one is outside the chip, or on a bus the chip has."""
        if "/soc/" not in tail:
            return True
        while "/" in tail:
            tail = tail.rpartition("/")[0]
            compatible = " ".join((self.nodes.get(tail) or {"v": {}})["v"].get("compatible") or [])
            if BUS_NODE.search(compatible):
                return True
        return False

    def named(self, tail: str, dev: Mapping[str, Any]) -> Named | None:
        """The parts the driver's name can mean. None where it means none and nothing says the device is on a bus: no part is expected."""
        if not self.on_board(tail):
            return None
        for compatible in (self.nodes.get(tail) or {"v": {}})["v"].get("compatible") or [dev["v"].get("driver") or ""]:
            model = model_of(compatible)
            by = {2: [], 1: []}
            for part in self.parts if model else []:
                grade = max((fits(model, n) for n in self.numbers(part)), default=0)
                if grade:
                    by[grade].append(part)
            if by[2] or by[1]:
                return Named(by[2] or by[1], bool(by[2]))
        return Named([], False) if dev["v"].get("address") else None

    def numbers(self, part: Mapping[str, Any]) -> set[str]:
        """A part's number and the names its datasheet gives it; the schematic's text only where neither is there."""
        kind = self.c.store.get(part["v"].get("type") or "", self.c.config)
        said = [part["v"].get("mpn"), *([kind["v"]["name"], *(kind["v"].get("mpn") or [])] if crosschecks.held(kind) else [])]
        return {plain(x) for x in said if x} or {plain(part["v"].get("text"))}

    def designators(self, tail: str) -> set[str]:
        """The words of a node's labels and name that could be a designator."""
        node = (self.nodes.get(tail) or {"v": {}})["v"]
        words = [*(node.get("labels") or []), tail.rpartition("/")[2].partition("@")[0]]
        return {w.upper() for x in words for w in re.split(r"[^A-Za-z0-9]+", x) if re.fullmatch(r"[A-Za-z]{1,3}\d+[A-Za-z]?", w)}

    # ---------------------------------------------------------------- choosing

    def choose(self, tail: str, parts: list[dict], exact: bool, alone: bool) -> tuple[Evidence | None, list[Evidence], str]:
        """The part, what is left where there is none, and what stands in the way."""
        refs = self.designators(tail)
        not_it = {s.draft["claim"]["object"] for s in self.refused.get(self.devs[tail]["a"], [])}
        left = [self.evidence(tail, p) for p in parts or [p for p in self.parts if p["v"]["ref"].upper() in refs] if p["a"] not in not_it]
        if not parts:       # the driver names no part: only a designator on the device's own bus says which
            left = [e for e in left if e.bus]
            return (left[0], left, "") if len(left) == 1 else (None, [], "no part of the boards has the number its driver names")
        labelled = [e for e in left if e.part["v"]["ref"].upper() in refs]
        if len(labelled) == 1 and not labelled[0].out:
            return labelled[0], left, ""
        if len(left) == 1 and alone and (exact or left[0].bus or left[0].address):
            return left[0], left, ""        # what contradicts it is for the rules to say
        shown = [e for e in left if sure(e)]
        if len(shown) > 1:
            shown = [e for e in shown if circuit.fitted(e.part)]
        if len(shown) == 1:
            return shown[0], left, ""
        rest = [e for e in left if not e.out]
        if len(rest) == 1 and (rest[0].bus or rest[0].address):
            return rest[0]._replace(read=[f for e in left for f in (e.part, *e.read)]), left, ""
        return None, rest or left, "" if rest else "every part of that number is on another bus or at another address"

    def evidence(self, tail: str, part: dict) -> Evidence:
        dev = self.devs[tail]
        on, read, why = self.on_bus(dev, part)
        at, more = on if dev["v"].get("select") else None, ""        # a select pin is the part's own
        address = circuit.as_int(str(dev["v"].get("address") or ""))
        if address is not None and self.two_wire(tail, dev):
            given = straps.address_of(self.c, part)
            at, more = (given.is_at(address), given.why) if given else (None, "no strap record gives its address")
            read = [*read, *(given.read if given and at is not None else [])]
        return Evidence(part, on, at, read, "; ".join(x for x in (why, more if at is None else "") if x))

    def two_wire(self, tail: str, dev: Mapping[str, Any]) -> bool:
        node = self.nodes.get(tail.rpartition("/")[0]) or {"v": {}}
        return bool(TWO_WIRE.search(" ".join(node["v"].get("compatible") or []) or str(dev["v"].get("bus") or "").rpartition(":")[2].lower()))

    def on_bus(self, dev: Mapping[str, Any], part: dict) -> tuple[bool | None, list[dict], str]:
        """Whether the bus's chip pins reach the part. It is on another bus only when its own pad for a signal reaches another chip pin."""
        c, chip = self.c, self.image.get("part")
        lines = [(use, use["v"]["subject"], crosschecks.BUS[role].__contains__) for use, role in crosschecks.bus_lines(dev["v"].get("bus"), self.uses)]
        if dev["v"].get("select"):
            lines = [(dev, dev["v"]["select"], lambda n: bool(crosschecks.SELECT.match(n)))]       # every part of the bus shares the rest
        if not lines or not chip:
            return None, [], "the chip pins of its bus are not held"
        seen: list[tuple[bool, list[dict]]] = []
        for fact, pin, is_role in lines:
            at = c.chip_net(pin, chip)
            if at is None:
                continue
            for pad in c.pads_of.get(part["a"], []):
                if not pad["v"].get("net") or not any(is_role(n) for n in c.names(pad)):
                    continue
                way = c.trace(pad["v"]["net"])
                record = [r] if (r := c.record(pad)) else []
                if at[1] in way.nets:
                    seen.append((True, [fact, at[0], pad, *way.through, *record]))
                elif far := [p for p in way.pads if p["v"]["part"] == chip and p["v"].get("chip_pin")]:
                    seen.append((False, [fact, at[0], pad, far[0], *way.through, *record]))
        found = {hit for hit, _ in seen}
        if len(found) != 1:
            return None, [], "its bus pads reach pins of two buses" if found else "no pad of it is traced to a bus of the chip"
        return found.pop(), [f for _, read in seen for f in read], ""

    # ---------------------------------------------------------------- the fact

    def stated(self, tail: str, said: Settled) -> None:
        dev, part = self.devs[tail], self.c.facts.get(said.draft["claim"]["object"])
        if part is None:
            self.L.gap(f"rep:{tail}", {"dev": dev["a"]}, f"{said.basis['by']} named {said.draft['claim']['object']}, which the boards do not hold", said.deps,
                       image=self.image["id"])
            return
        self.done[tail] = part
        self.L.fact(f"rep:{tail}", {"dev": dev["a"], "part": part["a"]}, said.cites, SAID, image=self.image["id"], deps=said.deps, basis=said.basis)

    def fact(self, tail: str, one: Evidence | None, left: list[Evidence], why: str) -> None:
        dev = self.devs[tail]
        address, v = f"rep:{tail}", {"dev": dev["a"]}
        if one is None:
            self.L.gap(address, v, self.reason(tail, left, why), sorted({c["src"] for f in (dev, *(e.part for e in left)) for c in f["cites"]}),
                       image=self.image["id"])
            return
        node = self.nodes.get(tail)
        kind = self.c.store.get(one.part["v"].get("type") or "", self.c.config)
        read = {f["a"]: f for f in (dev, one.part, *([node] if node else []), *([kind] if crosschecks.held(kind) else []), *one.read)}
        said = self.refused.get(dev["a"], [])       # what he said it is not leaves fewer to tell apart
        cites = [c for x in (*read.values(), *(s._asdict() for s in said)) for c in x.get("cites") or []]
        prov = st.weakest(["deterministic", *(f["prov"] for a in read for f in self.store.by_address.get(a, []) if f.get("prov"))])
        self.L.fact(address, {**v, "part": one.part["a"]}, unique(cites), prov, image=self.image["id"], premises=read, deps={c["src"] for c in cites} if said else None)

    def reason(self, tail: str, left: list[Evidence], why: str) -> str:
        name = self.driver(tail)
        if not left:
            return f"{why} ({name}); a part number on the part, or its designator in the node's label, would settle it"
        shown = "; ".join(e.part["a"] + (f" ({e.why})" if e.why else "") for e in left[:SHOWN]) + (f"; {len(left) - SHOWN} more" if len(left) > SHOWN else "")
        count = f"{len(left)} part{'s' if len(left) > 1 else ''} of {name} left: {shown}"
        settle = [text for word, text in (("strap", "the strap records of its datasheet"), ("traced", "a passthrough record of the part between them"),
                                          ("not held", "the bus's pins")) if any(word in e.why for e in left)]
        return "; ".join([*([why] if why else []), count, "it would be settled by " + ", ".join([*settle, "a designator in the node's label"])])


def sure(e: Evidence) -> bool:
    return bool(e.bus and e.address)


def unique(rows: Iterable[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        if r not in out:
            out.append(r)
    return out
