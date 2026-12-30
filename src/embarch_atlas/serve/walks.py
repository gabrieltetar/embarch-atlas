"""The walks: paths over the contract's predicates that answer one question each. `data/walks.toml` names the steps each may take."""
from __future__ import annotations

import functools
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..factstore import store as st
from ..factstore import vocab
from . import crossing, render
from .pins import record_of, records, type_claim
from .view import Index, tail

TABLE = Path(__file__).resolve().parent / "data" / "walks.toml"
WALK_NAMES = ("signal", "power", "clock", "irq", "bus")
PATH_HOPS = 10
RELATIONS = "relations"
RELATED_ASKS = "What else do the claims say of this, in one step?"
RELATED_SHOWN = 3
RESTS_ON, NAMES = "rests-on", "names"      # the two edges no claim states: a fact's premise, and an address whose name a fact's value holds
SPELLED = ("on-chip", "in-periph", "in-register", "pin-of")       # the address already says it
SOURCES = ("regulated-by", "switched-by")                         # what makes a rail


@functools.lru_cache(maxsize=1)
def table() -> dict[str, dict]:
    return tomllib.loads(TABLE.read_text(encoding="utf-8"))


def as_claim(address: str, step: str, other: str) -> tuple[str, str, str]:
    """One step as the claim it reads: subject, predicate, object."""
    return (address, step, other) if step in vocab.predicates() else (other, vocab.inverses()[step], address)


@dataclass
class Walk:
    ix: Index
    name: str
    start: str | None = None
    image: str | None = None
    under: bool = False                                 # printed under an answer that ran none: its facts are no rows of it
    rows: list[dict] = field(default_factory=list)
    path: list[str] = field(default_factory=list)
    past: set[str] = field(default_factory=set)         # hops past the ones the line prints
    steps: list[str] = field(default_factory=list)
    fail: str | None = None
    crossed: list[crossing.Crossing] = field(default_factory=list)
    stops: list[crossing.Stop] = field(default_factory=list)
    edges: dict[tuple[str, str, str], bool] = field(default_factory=dict)      # each step taken; whether the walk went on along it

    def edge(self, a: str, relation: str, b: str, leads: bool = True) -> None:
        self.edges[a, relation, b] = self.edges.get((a, relation, b), False) or leads

    def tie(self, a: str, relation: str, b: str, to: str | None = None) -> None:
        """A hop no step led to: the claims it has with `to`, else the relation that made it one."""
        claims = {as_claim(a, step, other) for step, _, other in self.ix.claims_at(a) if other == to}
        for x in sorted(claims) or [(b, relation, a)]:
            self.edge(*x)

    def drawn(self) -> list[list[str]]:
        """The edges that lead to each printed hop, the others between the same addresses, and one at least for each printed step."""
        near: dict[str, dict[str, None]] = {}
        for a, _, b in (e for e, leads in self.edges.items() if leads):
            near.setdefault(a, {})[b] = near.setdefault(b, {})[a] = None
        kept = {x for x in (self.start, *self.path[:1]) if x}
        for hop in self.path[1:]:
            back, line = {hop: hop}, [hop]
            for x in line:
                if x in kept:
                    while x != hop:
                        x = back[x]
                        kept.add(x)
                    break
                line += [y for y in near.get(x, ()) if y not in back]
                back.update({y: x for y in near.get(x, ()) if y not in back})
            kept.add(hop)
        out = [e for e, leads in self.edges.items() if leads and e[0] in kept and e[2] in kept]
        for step in self.steps:
            predicate = vocab.inverses().get(step, step)
            if not any(e[1] == predicate for e in out):
                out += [e for e in sorted(self.edges, key=self.edges.get, reverse=True) if e[1] == predicate][:1]
        return [list(e) for e in out]

    def data(self) -> dict:
        when = "; ".join(dict.fromkeys(c.when for c in self.crossed if c.when))
        return {"name": self.name, "asks": table()[self.name]["asks"], "path": self.path, "past": len(self.past), "steps": self.steps,
                "when": when or None, "fail": self.fail, "weakest": render.weakest(self.rows), "under": self.under}

    def add(self, *facts: dict | None) -> None:
        seen = {id(x) for x in self.rows}
        for f in facts:
            if f is not None and id(f) not in seen:
                seen.add(id(f))
                self.rows.append(f)

    def hop(self, address: str | None) -> None:
        if address and address not in self.path:
            if len(self.path) < PATH_HOPS:
                self.path.append(address)
            else:
                self.past.add(address)

    def linked(self, address: str, step: str, kind: str | None = None) -> list[tuple[dict, str]]:
        """One step from an address: each claim's fact and the address it leads to. A step that led somewhere is named under the answer."""
        got = self.ix.linked(address, step, kind)
        if got:
            self.took(step)
        for f, other in got:
            self.edge(*as_claim(address, step, other), visible(f, self.image) or f["a"] == self.start)
        return got

    def pad(self, pad: dict) -> None:
        """A pad with the datasheet's record of its pin."""
        tpin = tpin_for(self.ix, pad)
        self.add(pad, tpin)
        if tpin:
            self.documented(pad["v"]["part"], tpin)

    def documented(self, part: str, record: dict) -> None:
        """The two claims by which a datasheet's record speaks of a part."""
        self.took("is-a", "documented-by")
        for step, _, ty in self.ix.claims_at(record["a"]):
            if step == "documents":
                self.edge(part, "is-a", ty, leads=False)
                self.edge(record["a"], step, ty, leads=False)

    def crosses(self, c: crossing.Crossing) -> None:
        self.edge(c.near["a"], "pin-of", c.part["a"])
        self.edge(c.far["a"], "pin-of", c.part["a"])
        self.edge(c.far["a"], "on-net", c.far["v"]["net"])
        self.documented(c.part["a"], c.rec)

    def took(self, *steps: str) -> None:
        for step in steps:
            if step not in table()[self.name]["steps" if "steps" in table()[self.name] else "path"]:
                raise ValueError(f"the {self.name} walk has no step {step}")
            if step not in self.steps:
                self.steps.append(step)


@dataclass
class Relations:
    """What the claims say of a thing in one step: `groups` has each step with the addresses named and how many there are, and none named
    where the answer has printed them all."""
    start: str
    groups: list[tuple[str, list[str], int]]
    edges: list[tuple[str, str, str]]
    weakest: str | None
    name: str = RELATIONS
    under: bool = True
    crossed: tuple = ()
    stops: tuple = ()

    def drawn(self) -> list[list[str]]:
        return [list(e) for e in dict.fromkeys(self.edges)]

    def data(self) -> dict:
        return {"name": self.name, "asks": RELATED_ASKS, "path": [self.start], "past": 0, "steps": [step for step, _, _ in self.groups],
                "when": None, "fail": None, "weakest": self.weakest, "under": True,
                "groups": [{"step": step, "to": to, "count": n} for step, to, n in self.groups]}


def line(w: Mapping[str, Any], said: str = "") -> str | None:
    """A reply's walk as one line. One whose answer does not end `in part` for it says here where it stops. None when it went nowhere and
    the answer has its reason."""
    if "groups" in w:
        return " | ".join([f"walk {w['name']}: {w['path'][0]}", *(group_text(**g) for g in w["groups"])])
    stops = w["fail"] if w["fail"] and w["fail"] not in said else None
    if len(w["path"]) < 2 and not (w["path"] and w["steps"]) and not stops:
        return None
    out = f"walk {w['name']}: " + (" > ".join(w["path"]) or "none") + (f" (+{w['past']})" if w["past"] else "")
    out += f" | when {w['when']}" if w["when"] else ""
    out += f" | by {', '.join(w['steps'])}" if w["steps"] else ""
    return out + (f" | stops: {stops}" if stops else "")


def group_text(step: str, to: list[str], count: int) -> str:
    return f"{step} " + (", ".join(to) + (f" (+{count - len(to)})" if count > len(to) else "") if to else f"×{count}")


def visible(f: Mapping[str, Any], image: str | None) -> bool:
    if image is None:
        return True
    scope = f.get("scope") or {}
    return scope.get("image") in (None, image)


Links = Index | Walk        # both answer `linked`; a walk also notes the step


def facts(pairs: Iterable[tuple[dict, str]]) -> list[dict]:
    return list({id(f): f for f, _ in pairs}.values())


def first(pairs: list[tuple[dict, str]]) -> str | None:
    return pairs[0][1] if pairs else None


def pads_on_net(g: Links, net: str) -> list[dict]:
    return sorted(facts(g.linked(net, "net-of", "pad")), key=lambda f: f["a"])


def pads_of_part(g: Links, part: str) -> list[dict]:
    return sorted(facts(g.linked(part, "has-pin", "pad")), key=lambda f: natural(f["a"]))


def natural(text: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", text)]


def marked_no_connect(pad: Mapping[str, Any]) -> bool:
    return (pad.get("v") or {}).get("no_connect") is True


def chip_pin_of(w: Walk, pad: Mapping[str, Any]) -> str | None:
    pin = first(w.linked(pad["a"], "is-chip-pin"))
    v = pad.get("v") or {}
    chip = w.ix.chip_of(str(v.get("part")))
    if pin is None and chip and v.get("name"):          # an import that names the pad and not its pin
        named = f"pin:{tail(chip)}:{v['name']}"
        pin = named if w.ix.state.get(named) else None
        if pin:
            w.edge(pad["a"], NAMES, pin)
    return pin


def pads_of_pin(w: Walk, pin: str) -> list[dict]:
    pads = facts(w.linked(pin, "chip-pad", "pad"))
    if not pads:
        chip, name = tail(pin).split(":", 1)
        pads = [p for part in w.ix.mcu_parts() if w.ix.chip_of(part) == f"chip:{chip}" for p in pads_of_part(w.ix, part)
                if (p.get("v") or {}).get("name") == name]
        for p in pads:
            w.edge(p["a"], NAMES, pin)
    return sorted(pads, key=lambda f: f["a"])


def uses_of(g: Links, subject: str, image: str | None) -> list[dict]:
    rows = [u for u in facts(g.linked(subject, "configured-by", "use")) if visible(u, image)]
    return sorted(rows, key=lambda u: (str((u.get("scope") or {}).get("image")), str((u.get("v") or {}).get("setting"))))


def signal_uses(ix: Index, periph: str, image: str | None) -> list[dict]:
    """The pins the image gives a peripheral's signals: a use's value names the signal, and no predicate states that."""
    chip, name = tail(periph).upper().split(":", 1)
    return [u for u in ix.by_kind("use") if u["v"].get("setting") == "signal" and visible(u, image)
            and str(u["v"].get("value", "")).upper().startswith(name + "_") and tail(str(u["v"].get("subject"))).upper().startswith(chip + ":")]


def premises(ix: Index, f: Mapping[str, Any]) -> list[dict]:
    out = []
    for a in f.get("premises") or []:
        g = ix.state.get(a)
        if g is not None and g["kind"] not in ("pin", "clk", "periph", "irq", "chip"):
            out.append(g)
    return out


def type_of_part(ix: Index, part: Mapping[str, Any] | None) -> str | None:
    claim = type_claim(ix, part["a"]) if part is not None else None
    return claim[1] if claim else None


def tpin_for(ix: Index, pad: Mapping[str, Any]) -> dict | None:
    """The datasheet's record of a pad's pin."""
    part = str((pad.get("v") or {}).get("part"))
    t = type_of_part(ix, ix.state.get(part))
    return record_of(pad, pads_of_part(ix, part), records(ix, t)) if t else None


def pins_named(g: Links, f: Mapping[str, Any]) -> list[tuple[dict, str]]:
    """The MCU pins a fact names, each with the fact that says so: what a property or symbol refers to, a device or a use is on."""
    out = [x for step in ("refers-to", "uses-pin", "configures", "function-of") for x in g.linked(f["a"], step, "pin")]
    if f["kind"] == "node":
        out += [x for p in facts(g.linked(f["a"], "configured-by", "prop")) for x in g.linked(p["a"], "refers-to", "pin")]
    return out


def signal(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk(ix, "signal", start["a"], image)
    pads, nets, pins = [], [], []
    k = start["kind"]
    if k == "pin":
        pins.append(start["a"])
        pads = pads_of_pin(w, start["a"])
        if not pads:
            w.fail = f"no pad on the schematic is wired to {start['a']}"
    elif k == "pad":
        pads = [start]
    elif k == "net":
        nets = [start["a"]]
    elif k == "part":
        pads = pads_of_part(w, start["a"])
    else:
        w.hop(start["a"])
        for by, pin in pins_named(w, start):
            w.add(by)
            if pin in pins:
                continue
            pins.append(pin)
            w.hop(pin)
            pads += pads_of_pin(w, pin)
        if not pins:
            w.fail = f"{start['a']} names no MCU pin"
    for p in pads:
        w.add(p)
        w.hop(p["a"])
        net = first(w.linked(p["a"], "on-net"))
        if net:
            nets.append(net)
        elif w.fail is None and not marked_no_connect(p):
            w.fail = f"{p['a']} is on no net"
        cp = chip_pin_of(w, p)
        if cp and cp not in pins:
            pins.append(cp)
    seen_nets, seen_pairs = set(), set()
    across: list[str] = []
    while nets or across:
        if nets:
            net = nets.pop(0)
        else:       # every net of the near side is walked first: a net it reaches is not a far one
            net = across.pop(0)
        if net in seen_nets:
            continue
        seen_nets.add(net)
        nf = ix.state.get(net)
        w.add(nf)
        w.hop(net)
        for p in pads_on_net(w, net):
            w.add(p)
            part = first(w.linked(p["a"], "pin-of"))
            if ix.state.get(str(part)) and part not in ix.mcu_parts():
                w.hop(part)
            cp = chip_pin_of(w, p)
            if cp and cp not in pins:
                pins.append(cp)
            mates = w.linked(p["a"], "mates")
            for m, other in mates:
                w.add(m, ix.state.get(other))
                w.hop(other)
                nets += [x for _, x in w.linked(other, "on-net")]
            crossed, stops = crossing.at(ix, p, bool(mates))
            w.stops += stops
            for c in crossed:
                if c.key in seen_pairs:
                    continue
                seen_pairs.add(c.key)
                w.crossed.append(c)
                w.add(*c.facts())
                w.hop(c.far["a"])
                across.append(c.far["v"]["net"])
                w.crosses(c)
    gap = next((s for s in w.stops if s.gap), None)
    if gap is not None and w.fail is None:
        w.fail = f"stops at {gap.text()}"
    for pin in pins:
        pf = ix.state.get(pin)
        w.add(pf)
        w.hop(pin)
        uses = uses_of(w, pin, image)
        if not uses and ix.state.matched and w.fail is None:
            w.fail = f"the image says nothing about {pin}"
        functions = [u for u in uses if (u.get("v") or {}).get("setting") == "function"]
        goes_on = [u for u in functions if u.get("status") != "absent"] or functions[:1]      # one absence stands for every image's
        for u in uses:
            w.add(u)
            if u in goes_on:
                w.hop(u["a"])
            for p in premises(ix, u):
                w.add(p)
                w.hop(p["a"])
                w.tie(p["a"], RESTS_ON, u["a"], pin)
    if pins and not ix.state.matched and w.fail is None:
        w.fail = "no store at HEAD, so the image's use of the pin is not served"
    return w


def supplies(w: Walk, part: str) -> list[str]:
    """The nets a claim says power a part. With no such claim, the nets its pads are on that the board states a supply role or voltage for,
    and the walk says so: a pin's name is never read for its role."""
    ix = w.ix
    pads = pads_of_part(w, part)
    claims = [c for a in (part, *(p["a"] for p in pads)) for c in w.linked(a, "powered-by")]
    w.add(*facts(claims))
    if claims:
        w.add(*(ix.state.get(x) for _, x in claims))
        for _, x in claims:
            if st.kind_of(x) != "net":
                w.hop(x)
        return [x for _, x in claims if st.kind_of(x) == "net"]
    w.fail = w.fail or f"no claim says what powers {part}"
    out = []
    for p in pads:
        net = first(w.linked(p["a"], "on-net"))
        v = (ix.state.get(str(net)) or {}).get("v") or {}
        if v.get("role") in crossing.SUPPLY_ROLES and v["role"] != "ground" or v.get("voltage"):
            w.pad(p)
            out.append(net)
    return out


def power(ix: Index, start: Mapping[str, Any], image: str | None, depth: int = 3) -> Walk:
    w = Walk(ix, "power", start["a"], image)
    nets: list[str] = [start["a"]] if start["kind"] == "net" else []
    if start["kind"] == "pad":
        nets = [x for _, x in w.linked(start["a"], "powered-by", "net") or w.linked(start["a"], "on-net")]
    elif start["kind"] == "part":
        w.add(start)
        w.hop(start["a"])
        nets = supplies(w, start["a"])
    elif start["kind"] == "grp":
        w.add(start)
        w.hop(start["a"])
        for by, part in w.linked(start["a"], "contains"):       # a resistor has no supply: a member that has one is documented, or a claim says so
            if type_of_part(ix, ix.state.get(part)) or any(ix.linked(a, "powered-by") for a in (part, *(p["a"] for p in pads_of_part(ix, part)))):
                w.add(by, ix.state.get(part))
                w.hop(part)
                nets += supplies(w, part)
        if len(w.path) == 1:
            w.fail = f"no part of {start['a']} has a datasheet or a claim that says what powers it"
    elif not nets:
        w.fail = f"a power walk starts at a circuit, a part, a pad or a net, not a {start['kind']}"
    seen: set[str] = set()
    for _ in range(depth):
        feeds = []
        for net in dict.fromkeys(nets):
            if net in seen:
                continue
            seen.add(net)
            w.add(ix.state.get(net))
            w.hop(net)
            for p in pads_on_net(w, net):
                w.pad(p)
            made = [c for step in SOURCES for c in w.linked(net, step, "part")]
            if not made and ix.linked(net, "powers"):           # an output on a net that powers a part is what feeds it
                made = w.linked(net, "driven-by", "part")
            if not made:
                w.fail = w.fail or f"no claim says what regulates or switches {net}"
            for claim, part in made:
                w.add(claim, ix.state.get(part))
                w.hop(part)
                enabled(w, part, image)
                feeds.append(part)
        if not feeds:
            break
        nets = [n for part in dict.fromkeys(feeds) for n in supplies(w, part)]
    return w


def enabled(w: Walk, part: str, image: str | None) -> None:
    """What enables a part, down to the MCU pin that drives it and what the image makes of that pin."""
    ix = w.ix
    for claim, by in w.linked(part, "enabled-by"):
        w.add(claim, ix.state.get(by))
        w.hop(by)
        pins = [(None, by)] if st.kind_of(by) == "pin" else [(p, chip_pin_of(w, p)) for p in pads_on_net(w, by)]
        for pad, pin in pins:
            if pin:
                w.add(pad, ix.state.get(pin), *uses_of(w, pin, image))
                w.hop(pin)


def periph_of(g: Links, ix: Index, start: Mapping[str, Any]) -> str | None:
    if start["kind"] == "periph":
        return start["a"]
    if start["kind"] == "node":
        devs = [d["a"] for d in ix.referrers(start["a"], "premises", "dev")]
        return next((x for d in devs for _, x in g.linked(d, "on-bus")), None)
    return next((x for step in ("configures", "on-bus", "gates", "raised-by") for _, x in g.linked(start["a"], step, "periph")), None)


def clock(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk(ix, "clock", start["a"], image)
    clks: list[str] = []
    periph = periph_of(w, ix, start)
    if start["kind"] == "clk":
        clks.append(start["a"])
    elif start["kind"] == "use":
        clks += [x for _, x in w.linked(start["a"], "configures", "clk")]
    if periph:
        w.add(ix.state.get(periph))
        w.hop(periph)
        for u in uses_of(w, periph, image):
            w.add(u)
        for u, clk in w.linked(periph, "clocked-by"):
            if visible(u, image):
                clks.append(clk)
                w.hop(u["a"])
        for g in facts(w.linked(periph, "gated-by", "gate")):
            w.add(g)
            for _, fld in w.linked(g["a"], "enable-bit"):
                w.add(ix.state.get(fld))
                w.hop(fld)
                for op in facts(ix.linked(fld, "accessed-by")):
                    if visible(op, image):
                        w.took("accessed-by")
                        w.add(op)
                        w.hop(op["a"])
                        for c in vocab.claims(op):
                            w.edge(*c)
        if not clks and w.fail is None:
            w.fail = f"the image names no clock for {periph}" if ix.state.matched else "no store at HEAD"
    seen = set()
    while clks:
        c = clks.pop(0)
        if c in seen:
            continue
        seen.add(c)
        cf = ix.state.get(c)
        w.add(cf)
        w.hop(c)
        for u in uses_of(w, c, image):
            w.add(u)
        clks += [s for _, s in w.linked(c, "fed-by")]
    if start["kind"] not in ("clk", "periph", "use", "dev", "gate", "irq", "node") and w.fail is None:
        w.fail = f"a clock walk starts at a peripheral or a clock, not a {start['kind']}"
    return w


def irq(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk(ix, "irq", start["a"], image)
    irqs = []
    if start["kind"] == "irq":
        irqs = [start]
    elif start["kind"] == "use" and w.linked(start["a"], "configures", "irq"):
        irqs = [ix.state.get(x) for _, x in w.linked(start["a"], "configures", "irq") if ix.state.get(x)]
    else:
        periph = periph_of(w, ix, start)
        if periph:
            w.add(ix.state.get(periph))
            w.hop(periph)
            irqs = facts(w.linked(periph, "raises", "irq"))
        if start["kind"] == "pin":
            for u in uses_of(w, start["a"], image):
                if (u.get("v") or {}).get("setting") == "interrupt-edge":
                    w.add(u)
                    w.hop(u["a"])
    if not irqs and w.fail is None:
        w.fail = "no interrupt line of the MCU names this peripheral"
    for q in irqs:
        w.add(q)
        w.hop(q["a"])
        uses = uses_of(w, q["a"], image)
        for u in uses:
            w.add(u)
            v = u.get("v") or {}
            if v.get("setting") == "handler" and isinstance(v.get("value"), str):
                img = (u.get("scope") or {}).get("image") or ""
                handler = f"symb:{img.split(':', 1)[-1]}:{v['value']}"
                w.add(ix.state.get(handler))
                w.hop(handler)
                w.edge(u["a"], NAMES, handler)
        if not uses and w.fail is None:
            w.fail = f"the image says nothing about {q['a']}" if ix.state.matched else "no store at HEAD"
    return w


def bus(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk(ix, "bus", start["a"], image)
    periph = periph_of(w, ix, start)
    if periph is None:
        w.fail = f"{start['a']} names no bus peripheral"
        return w
    w.add(ix.state.get(periph))
    w.hop(periph)
    devs = [d for d in facts(w.linked(periph, "bus-of", "dev")) if visible(d, image)]
    for d in devs:
        w.add(d)
        w.hop(d["a"])
        for n in d.get("premises") or []:
            w.add(ix.state.get(n))
        w.add(*ix.referrers(d["a"], "dev", "rep"))
        for _, part in w.linked(d["a"], "represents"):
            w.add(ix.state.get(part))
            w.hop(part)
    for u in signal_uses(ix, periph, image):
        w.add(u)
        w.edge(u["a"], NAMES, periph)
        for _, pin in w.linked(u["a"], "configures", "pin"):
            w.hop(pin)
            for p in pads_of_pin(w, pin):
                w.add(p, *(ix.state.get(n) for _, n in w.linked(p["a"], "on-net")))
    if not devs and w.fail is None:
        w.fail = f"no device of the image sits on {periph}" if ix.state.matched else "no store at HEAD"
    return w


def along(name: str) -> Callable[[Index, Mapping[str, Any], str | None], Walk]:
    """A walk that is its path: each step in order, from every address the walk has reached."""
    def run(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
        w = Walk(ix, name, start["a"], image)
        w.add(start)
        w.hop(start["a"])
        reached = [start["a"]]
        for step in table()[name]["path"]:
            for a in list(reached):
                for f, other in w.linked(a, step):
                    if other not in reached and visible(f, image) and st.kind_of(other) != "bom":
                        reached.append(other)
                        w.add(ix.state.get(other))
                        w.hop(other)
        if len(reached) == 1:
            w.fail = f"no claim leads on from {start['a']}"
        elif not any(st.kind_of(a) == "part" for a in reached):
            w.fail = "no part on the boards is of this type"
        return w
    return run


WALKS: dict[str, Callable[[Index, Mapping[str, Any], str | None], Walk]] = {
    "signal": signal, "power": power, "clock": clock, "irq": irq, "bus": bus,
    **{name: along(name) for name, row in table().items() if "path" in row}}
VIA_ALIASES = {"interrupt": "irq", "interrupts": "irq", "clocks": "clock", "supply": "power", "net": "signal", "i2c": "bus", "spi": "bus"}


def default_walk(ix: Index, f: Mapping[str, Any]) -> str | None:
    """The walk a thing's kind starts, or the one its own claims give it."""
    k = f["kind"]
    named = next((name for name, row in table().items() if k in row["kinds"]), None)
    if named:
        return named
    if k in ("periph", "dev", "node"):
        p = periph_of(ix, ix, f)
        if p and ix.linked(p, "bus-of", "dev"):
            return "bus"
        if k == "periph":
            return "clock"
    if k == "part":
        return "power" if type_of_part(ix, f) else None
    if k == "use":
        return {"clock": "clock", "periph": "clock", "irq": "irq"}.get(str(f["v"].get("aspect")), "signal")
    return "signal" if pins_named(ix, f) else None


def relations(ix: Index, f: Mapping[str, Any], shown: set[str], image: str | None, alone: bool) -> Relations | None:
    """What the claims say of a thing in one step and the answer has not printed. `alone`: no other walk is printed, so the relations are
    there even when they have nothing to add."""
    groups: dict[str, dict[str, dict]] = {}
    for step, by, other in ix.claims_at(f["a"]):
        if step not in SPELLED and visible(by, image):
            groups.setdefault(step, {}).setdefault(other, by)
    out, stated = [], []
    for step, others in groups.items():
        new = sorted((x for x in others if x not in shown and not any(y.startswith(f"{st.kind_of(y)}:{tail(x)}:") for y in others)), key=natural)
        if new:
            stated += [others[x] for x in new[:RELATED_SHOWN]]
            out.append((step, new[:RELATED_SHOWN], len(new)))
    if not out and alone:
        out = [(step, [], len(others)) for step, others in groups.items()]
    edges = [as_claim(f["a"], step, x) for step, to, _ in out for x in (to or sorted(groups[step], key=natural)[:RELATED_SHOWN])]
    return Relations(f["a"], out, edges, render.weakest(stated)) if out else None
