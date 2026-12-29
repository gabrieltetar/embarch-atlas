from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from . import crossing
from .view import Index, tail

WALK_NAMES = ("signal", "power", "clock", "irq", "bus")
PATH_HOPS = 10
SUPPLY_PIN = re.compile(r"(?i)^(v[a-z0-9_]*|.*vin.*|.*vcc.*|.*vdd.*|in[0-9]*|vbus|bat.*|sys|pvcc|avdd)$")
ENABLE_PIN = re.compile(r"(?i)(^|_|n)(en|enable|shdn|on|ce)(_|$|b$|n$)")
OUTPUT_TEXT = re.compile(r"(?i)\b(output|regulated|switch node|drives)\b")
INPUT_TEXT = re.compile(r"(?i)\b(input|supply|power)\b")


@dataclass
class Walk:
    name: str
    rows: list[dict] = field(default_factory=list)
    path: list[str] = field(default_factory=list)
    fail: str | None = None
    start: str | None = None
    nets: list[str] = field(default_factory=list)
    pins: list[str] = field(default_factory=list)
    crossed: list[crossing.Crossing] = field(default_factory=list)
    stops: list[crossing.Stop] = field(default_factory=list)
    far: dict[str, crossing.Crossing] = field(default_factory=dict)     # a net reached only across a part, and the first part crossed

    def add(self, *facts: dict | None) -> None:
        seen = {id(x) for x in self.rows}
        for f in facts:
            if f is not None and id(f) not in seen:
                seen.add(id(f))
                self.rows.append(f)

    def hop(self, address: str | None) -> None:
        if address and address not in self.path and len(self.path) < PATH_HOPS:
            self.path.append(address)

    def line(self) -> str:
        when = "; ".join(dict.fromkeys(c.when for c in self.crossed if c.when))
        return f"walk {self.name}: " + (" > ".join(self.path) or "none") + (f" | when {when}" if when else "")


def visible(f: Mapping[str, Any], image: str | None) -> bool:
    if image is None:
        return True
    scope = f.get("scope") or {}
    return scope.get("image") in (None, image)


def pads_on_net(ix: Index, net: str) -> list[dict]:
    return sorted(ix.referrers(net, "net", "pad"), key=lambda f: f["a"])


def pads_of_part(ix: Index, part: str) -> list[dict]:
    return sorted(ix.referrers(part, "part", "pad"), key=lambda f: natural(f["a"]))


def natural(text: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", text)]


def marked_no_connect(pad: Mapping[str, Any]) -> bool:
    return (pad.get("v") or {}).get("no_connect") is True


def mated(ix: Index, pad: str) -> list[str]:
    out = []
    for m in ix.by_kind("mate"):
        v = m.get("v") or {}
        if v.get("pad") == pad and v.get("to"):
            out.append(v["to"])
        elif v.get("to") == pad and v.get("pad"):
            out.append(v["pad"])
    return out


def mates_of(ix: Index, pad: str) -> list[dict]:
    return [m for m in ix.by_kind("mate") if pad in ((m.get("v") or {}).get("pad"), (m.get("v") or {}).get("to"))]


def chip_pin_of(ix: Index, pad: Mapping[str, Any]) -> str | None:
    v = pad.get("v") or {}
    if v.get("chip_pin"):
        return v["chip_pin"]
    if v.get("part") in ix.mcu_parts() and v.get("name"):
        for chip in ix.chips():
            cand = f"pin:{chip.split(':', 1)[1]}:{v['name']}"
            if ix.state.get(cand):
                return cand
    return None


def pads_of_pin(ix: Index, pin: str) -> list[dict]:
    pads = ix.referrers(pin, "chip_pin", "pad")
    if pads:
        return sorted(pads, key=lambda f: f["a"])
    name = tail(pin).split(":")[-1]
    out = []
    for part in ix.mcu_parts():
        out += [p for p in pads_of_part(ix, part) if (p.get("v") or {}).get("name") == name]
    return out


def uses_of(ix: Index, subject: str, image: str | None) -> list[dict]:
    rows = [u for u in ix.referrers(subject, "subject", "use") if visible(u, image)]
    return sorted(rows, key=lambda u: (str((u.get("scope") or {}).get("image")), str((u.get("v") or {}).get("setting"))))


def premises(ix: Index, f: Mapping[str, Any]) -> list[dict]:
    out = []
    for a in f.get("premises") or []:
        g = ix.state.get(a)
        if g is not None and g["kind"] not in ("pin", "clk", "periph", "irq", "chip"):
            out.append(g)
    return out


def type_of_part(ix: Index, part: Mapping[str, Any] | None) -> str | None:
    if part is None:
        return None
    return (part.get("v") or {}).get("type")


def tpin_for(ix: Index, pad: Mapping[str, Any]) -> dict | None:
    v = pad.get("v") or {}
    t = type_of_part(ix, ix.state.get(str(v.get("part"))))
    if not t:
        return None
    number = str(v.get("number"))
    for tp in ix.referrers(t, "of", "tpin"):
        if number in [str(n) for n in (tp.get("v") or {}).get("numbers") or []]:
            return tp
    return None


def signal(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk("signal", start=start.get("kind"))
    pads, nets, pins = [], [], w.pins
    k = start["kind"]
    if k == "pin":
        pins.append(start["a"])
        pads = pads_of_pin(ix, start["a"])
        if not pads:
            w.fail = f"no pad on the schematic is wired to {start['a']}"
    elif k == "pad":
        pads = [start]
    elif k == "net":
        nets = [start["a"]]
    elif k == "use":
        subject = str((start.get("v") or {}).get("subject") or "")
        if subject.startswith("pin:"):
            return signal(ix, ix.state.get(subject) or {"a": subject, "kind": "pin"}, image)
    elif k == "part":
        pads = pads_of_part(ix, start["a"])
    for p in pads:
        w.add(p)
        w.hop(p["a"])
        net = (p.get("v") or {}).get("net")
        if net:
            nets.append(net)
        elif w.fail is None and not marked_no_connect(p):
            w.fail = f"{p['a']} is on no net"
        cp = chip_pin_of(ix, p)
        if cp and cp not in pins:
            pins.append(cp)
    seen_nets, seen_pairs = set(), set()
    across: list[tuple[str, crossing.Crossing]] = []
    first = None
    while nets or across:
        if nets:
            net = nets.pop(0)
        else:       # every net of the near side is walked first: a net it reaches is not a far one
            net, first = across.pop(0)
        if net in seen_nets:
            continue
        seen_nets.add(net)
        if first is not None:
            w.far[net] = first
        w.nets.append(net)
        nf = ix.state.get(net)
        w.add(nf)
        w.hop(net)
        for p in pads_on_net(ix, net):
            w.add(p)
            part = ix.state.get(str((p.get("v") or {}).get("part")))
            if part is not None and part["a"] not in ix.mcu_parts():
                w.hop(part["a"])
            cp = chip_pin_of(ix, p)
            if cp and cp not in pins:
                pins.append(cp)
            for m in mates_of(ix, p["a"]):
                w.add(m)
                for other in mated(ix, p["a"]):
                    op = ix.state.get(other)
                    w.add(op)
                    w.hop(other)
                    onet = (op or {}).get("v", {}).get("net") if op else None
                    if onet:
                        nets.append(onet)
            crossed, stops = crossing.at(ix, p, bool(mates_of(ix, p["a"])))
            w.stops += stops
            for c in crossed:
                if c.key in seen_pairs:
                    continue
                seen_pairs.add(c.key)
                w.crossed.append(c)
                w.add(*c.facts())
                w.hop(c.far["a"])
                across.append((c.far["v"]["net"], first or c))
    gap = next((s for s in w.stops if s.gap), None)
    if gap is not None and w.fail is None:
        w.fail = f"stops at {gap.text()}"
    for pin in pins:
        pf = ix.state.get(pin)
        w.add(pf)
        w.hop(pin)
        uses = uses_of(ix, pin, image)
        if not uses and ix.state.matched and w.fail is None:
            w.fail = f"the image says nothing about {pin}"
        for u in uses:
            w.add(u)
            if (u.get("v") or {}).get("setting") == "function":
                w.hop(u["a"])
            for p in premises(ix, u):
                w.add(p)
                w.hop(p["a"])
    if pins and not ix.state.matched and w.fail is None:
        w.fail = "no store at HEAD, so the image's use of the pin is not served"
    return w


def power(ix: Index, start: Mapping[str, Any], image: str | None, depth: int = 3) -> Walk:
    w = Walk("power")
    nets: list[str] = []
    if start["kind"] == "net":
        nets = [start["a"]]
    elif start["kind"] == "pad":
        net = (start.get("v") or {}).get("net")
        nets = [net] if net else []
    elif start["kind"] == "part":
        w.add(start)
        w.hop(start["a"])
        for p in pads_of_part(ix, start["a"]):
            tp = tpin_for(ix, p)
            name = str(((tp or {}).get("v") or {}).get("name") or (p.get("v") or {}).get("name") or "")
            direction = str(((tp or {}).get("v") or {}).get("direction") or "")
            if (direction == "power" or SUPPLY_PIN.match(name)) and (p.get("v") or {}).get("net"):
                w.add(p, tp)
                nets.append(p["v"]["net"])
        if not type_of_part(ix, start) and not (start.get("v") or {}).get("chip") and start["a"] not in ix.mcu_parts():
            w.fail = f"{start['a']} has no datasheet type, so its supply pins are read from pad names only"
    seen = set()
    for _ in range(depth):
        nxt = []
        for net in nets:
            if net in seen:
                continue
            seen.add(net)
            w.add(ix.state.get(net))
            w.hop(net)
            for p in pads_on_net(ix, net):
                tp = tpin_for(ix, p)
                w.add(p)
                if tp is None:
                    continue
                w.add(tp)
                tv = tp.get("v") or {}
                text = f"{tv.get('name')} {tv.get('function')}"
                if OUTPUT_TEXT.search(text) or tv.get("direction") in ("out", "output"):
                    part = ix.state.get(str(p["v"].get("part")))
                    w.add(part)
                    w.hop(part["a"] if part else None)
                    for q in pads_of_part(ix, str(p["v"].get("part"))):
                        qp = tpin_for(ix, q)
                        qv = (qp or {}).get("v") or {}
                        qname = str(qv.get("name") or "")
                        if ENABLE_PIN.search(qname) and q["v"].get("net"):
                            w.add(q, qp, ix.state.get(q["v"]["net"]))
                            w.hop(q["v"]["net"])
                            for r in pads_on_net(ix, q["v"]["net"]):
                                cp = chip_pin_of(ix, r)
                                if cp:
                                    w.add(r, ix.state.get(cp), *uses_of(ix, cp, image))
                                    w.hop(cp)
                        elif qv.get("direction") == "power" and INPUT_TEXT.search(str(qv.get("function"))) and q["v"].get("net"):
                            w.add(q, qp)
                            nxt.append(q["v"]["net"])
        nets = nxt
        if not nets:
            break
    if not any(f["kind"] == "tpin" for f in w.rows) and w.fail is None:
        w.fail = "no part on these nets has its pin functions in a held datasheet"
    return w


def periph_of(ix: Index, start: Mapping[str, Any]) -> str | None:
    k = start["kind"]
    if k == "periph":
        return start["a"]
    if k == "use":
        subj = str((start.get("v") or {}).get("subject") or "")
        return subj if subj.startswith("periph:") else None
    if k == "dev":
        return (start.get("v") or {}).get("bus")
    if k in ("gate", "irq"):
        v = start.get("v") or {}
        return v.get("periph") or (v.get("periphs") or [None])[0]
    if k == "node":
        for d in ix.referrers(start["a"], "premises", "dev"):
            if (d.get("v") or {}).get("bus"):
                return d["v"]["bus"]
    return None


def clock(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk("clock")
    clks: list[str] = []
    periph = periph_of(ix, start)
    if start["kind"] == "clk":
        clks.append(start["a"])
    if periph:
        w.add(ix.state.get(periph))
        w.hop(periph)
        for u in uses_of(ix, periph, image):
            w.add(u)
            val = (u.get("v") or {}).get("value")
            if (u.get("v") or {}).get("setting") == "clock" and isinstance(val, str) and val.startswith("clk:"):
                clks.append(val)
                w.hop(u["a"])
        for g in ix.referrers(periph, "periph", "gate"):
            w.add(g)
            fld = (g.get("v") or {}).get("field")
            if fld:
                w.add(ix.state.get(fld))
                w.hop(fld)
                for op in ix.referrers(fld, "field", "regop"):
                    if visible(op, image):
                        w.add(op)
                        w.hop(op["a"])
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
        for u in uses_of(ix, c, image):
            w.add(u)
        for s in ((cf or {}).get("v") or {}).get("sources") or []:
            clks.append(s)
    if start["kind"] not in ("clk", "periph", "use", "dev", "gate", "irq", "node") and w.fail is None:
        w.fail = f"a clock walk starts at a peripheral or a clock, not a {start['kind']}"
    return w


def irq(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk("irq")
    irqs = []
    if start["kind"] == "irq":
        irqs = [start]
    else:
        periph = periph_of(ix, start)
        if periph:
            w.add(ix.state.get(periph))
            w.hop(periph)
            irqs = ix.referrers(periph, "periphs", "irq")
        if start["kind"] == "pin":
            for u in uses_of(ix, start["a"], image):
                if (u.get("v") or {}).get("setting") == "interrupt-edge":
                    w.add(u)
                    w.hop(u["a"])
    if not irqs and w.fail is None:
        w.fail = "no interrupt line of the MCU names this peripheral"
    for q in irqs:
        w.add(q)
        w.hop(q["a"])
        uses = uses_of(ix, q["a"], image)
        for u in uses:
            w.add(u)
            v = u.get("v") or {}
            if v.get("setting") == "handler" and isinstance(v.get("value"), str):
                img = (u.get("scope") or {}).get("image") or ""
                handler = f"symb:{img.split(':', 1)[-1]}:{v['value']}"
                w.add(ix.state.get(handler))
                w.hop(handler)
        if not uses and w.fail is None:
            w.fail = f"the image says nothing about {q['a']}" if ix.state.matched else "no store at HEAD"
    return w


def bus(ix: Index, start: Mapping[str, Any], image: str | None) -> Walk:
    w = Walk("bus")
    periph = periph_of(ix, start)
    if periph is None:
        w.fail = f"{start['a']} names no bus peripheral"
        return w
    w.add(ix.state.get(periph))
    w.hop(periph)
    devs = [d for d in ix.referrers(periph, "bus", "dev") if visible(d, image)]
    for d in devs:
        w.add(d)
        w.hop(d["a"])
        for n in d.get("premises") or []:
            w.add(ix.state.get(n))
        part = (d.get("v") or {}).get("represents")
        if part:
            w.add(ix.state.get(part))
            w.hop(part)
    name = tail(periph).split(":")[-1]
    for u in ix.by_kind("use"):
        v = u.get("v") or {}
        if v.get("setting") == "signal" and str(v.get("value", "")).upper().startswith(name.upper() + "_") and visible(u, image):
            w.add(u)
            pin = str(v.get("subject"))
            w.hop(pin)
            for p in pads_of_pin(ix, pin):
                w.add(p, ix.state.get(str((p.get("v") or {}).get("net"))))
    if not devs and w.fail is None:
        w.fail = f"no device of the image sits on {periph}" if ix.state.matched else "no store at HEAD"
    return w


WALKS: dict[str, Callable[[Index, Mapping[str, Any], str | None], Walk]] = {
    "signal": signal, "power": power, "clock": clock, "irq": irq, "bus": bus}
VIA_ALIASES = {"interrupt": "irq", "interrupts": "irq", "clocks": "clock", "supply": "power", "net": "signal", "i2c": "bus", "spi": "bus"}


def default_walk(ix: Index, f: Mapping[str, Any]) -> str | None:
    k = f["kind"]
    if k in ("pin", "pad", "net"):
        return "signal"
    if k in ("periph", "dev", "node"):
        p = periph_of(ix, f)
        if p and ix.referrers(p, "bus", "dev"):
            return "bus"
        return "clock" if k == "periph" else None
    if k == "clk":
        return "clock"
    if k == "irq":
        return "irq"
    if k == "part" and type_of_part(ix, f):
        return "power"
    return None
