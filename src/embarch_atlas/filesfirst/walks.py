from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterable

from ..factstore import store as st
from .view import View, is_address, parts

WALKS = ("signal", "power", "clock", "irq", "bus")
POWER_DEPTH = 4
POWER_NETS = 24
CLOCK_DEPTH = 4
CHAIN_SHOWN = 4
SERIES_REFS = re.compile(r"^(L|FB|R|J|JP|SJ)\d", re.I)
SERIES_OHMS = Decimal("1")
RAIL = re.compile(r"(?i)(^[+-]?\d+V\d*|^\+|^V\d|^V_[A-Z0-9]|VCC|VDD|VBAT|VBUS|VIN|VOUT|VSYS|VREF|VCHG|VSTOR|VMAIN|VPP|AVDD|DVDD|PVDD|VLED)")
GROUND = re.compile(r"(?i)(GND|VSS|EARTH)")
OUT_PIN = re.compile(r"(?i)^(V?OUT\d*|SW\d*|VSYS|SYS|VREG|LX\d*|PH)$")
IN_PIN = re.compile(r"(?i)^(V?IN\d*|PVIN\d*|VBUS|VCC|VDD|VCHG|BAT|VBAT)$")
EDGE = "interrupt-edge"


@dataclass
class Walk:
    name: str
    start: str
    chain: list[str] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    next: list[str] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)

    def add(self, fact: dict | None) -> None:
        if fact is not None and st.fact_key(fact) not in self.seen:
            self.seen.add(st.fact_key(fact))
            self.facts.append(fact)

    def hop(self, *addresses: str) -> None:
        self.chain.append(" > ".join(addresses))


def joined(addresses: Iterable[str]) -> str:
    shown = sorted(set(addresses))
    more = len(shown) - CHAIN_SHOWN
    return ", ".join(shown[:CHAIN_SHOWN]) + (f" (+{more})" if more > 0 else "")


def part_of(view: View, pad: dict) -> dict | None:
    return view.get(str(pad["v"].get("part")))


def chip_pins_on(view: View, net: str) -> list[str]:
    return sorted({p["v"]["chip_pin"] for p in view.pads_on_net.get(net, []) if p["v"].get("chip_pin")})


def net_reach(view: View, w: Walk, net: str, skip_pad: str | None, crossed: set[str]) -> None:
    w.add(view.get(net))
    others = [p for p in view.pads_on_net.get(net, []) if p["a"] != skip_pad]
    far = []
    for p in others:
        w.add(p)
        part = part_of(view, p)
        w.add(part)
        if part is not None:
            far.append(part["a"])
        for m in view.mates_of_pad.get(p["a"], []):
            w.add(m)
            to = m["v"]["to"] if m["v"].get("pad") == p["a"] else m["v"].get("pad")
            mate_pad = view.get(str(to))
            if mate_pad is None:
                w.failed.append(f"{m['a']}: the mated pad {to} is not on any board the store holds")
                continue
            w.add(mate_pad)
            other_net = mate_pad["v"].get("net")
            if other_net and other_net not in crossed:
                crossed.add(other_net)
                w.hop(net, p["a"], m["a"], mate_pad["a"], other_net)
                net_reach(view, w, other_net, mate_pad["a"], crossed)
    if far:
        w.hop(net, joined(far))
    for pin in chip_pins_on(view, net):
        for u in view.uses_of.get(pin, []):
            w.add(u)


def signal(view: View, start: str) -> Walk:
    w = Walk("signal", start)
    kind = start.partition(":")[0]
    if kind == "pin":
        w.add(view.get(start))
        pads = view.pads_at_pin.get(start, [])
        if not pads:
            w.failed.append(f"{start}: no schematic pad is tied to this MCU pin in the board facts")
        for pad in pads:
            w.add(pad)
            net = pad["v"].get("net")
            if not net:
                w.failed.append(f"{pad['a']}: the pad has no net")
                continue
            w.hop(start, pad["a"], net)
            net_reach(view, w, net, pad["a"], {net})
        for u in view.uses_of.get(start, []):
            w.add(u)
        if not view.uses_of.get(start):
            w.failed.append(f"{start}: no image line says how this pin is used")
    elif kind == "pad":
        pad = view.get(start)
        w.add(pad)
        net = pad["v"].get("net") if pad else None
        if net:
            net_reach(view, w, net, start, {net})
        else:
            w.failed.append(f"{start}: the pad has no net")
    elif kind == "net":
        net_reach(view, w, start, None, {start})
        if not chip_pins_on(view, start):
            w.failed.append(f"{start}: no MCU pin is on this net (no pad on it is tied to a chip pin)")
    return w


def is_rail(view: View, net: dict) -> bool:
    v = net.get("v") or {}
    name = str(v.get("name") or parts(net["a"])[-1])
    if GROUND.search(name):
        return False
    return v.get("role") == "power" or bool(v.get("voltage")) or bool(RAIL.search(name))


def ohms(part: dict) -> Decimal | None:
    q = (part.get("v") or {}).get("value")
    if st.is_quantity(q) and q["u"] == "Ohm":
        return Decimal(q["n"])
    return None


def is_series(view: View, part: dict) -> bool:
    ref = str(part["v"].get("ref") or "")
    if len(view.pads_of_part.get(part["a"], [])) != 2 or not SERIES_REFS.match(ref):
        return False
    if ref[:1].upper() == "R":
        value = ohms(part)
        return value is not None and value <= SERIES_OHMS
    return True


def tpin_of(view: View, part: dict, number: str) -> dict | None:
    t = part["v"].get("type")
    return view.tpin_at.get((t, number)) if t else None


def pin_name(view: View, part: dict, pad: dict) -> str | None:
    tp = tpin_of(view, part, str(pad["v"].get("number")))
    return str(tp["v"]["name"]) if tp else (str(pad["v"]["name"]) if pad["v"].get("name") else None)


def power(view: View, start: str) -> Walk:
    w = Walk("power", start)
    queue, visited = [(start, 0)], {start}
    while queue and len(visited) <= POWER_NETS:
        net, depth = queue.pop(0)
        w.add(view.get(net))
        for pad in view.pads_on_net.get(net, []):
            part = part_of(view, pad)
            w.add(pad)
            w.add(part)
            if part is None:
                continue
            tp = tpin_of(view, part, str(pad["v"].get("number")))
            w.add(tp)
            if part["v"].get("type") and tp is None and not pad["v"].get("name"):
                w.failed.append(f"{pad['a']}: {part['v']['type']} has no pin entry for pad {pad['v'].get('number')}")
            if depth >= POWER_DEPTH:
                continue
            nxt = []
            if is_series(view, part):
                nxt = [p for p in view.pads_of_part.get(part["a"], []) if p["a"] != pad["a"]]
            elif OUT_PIN.match(pin_name(view, part, pad) or ""):
                nxt = [p for p in view.pads_of_part.get(part["a"], []) if IN_PIN.match(pin_name(view, part, p) or "")]
                for p in nxt:
                    w.add(tpin_of(view, part, str(p["v"].get("number"))))
            for p in nxt:
                other = p["v"].get("net")
                if other and other not in visited and not GROUND.search(parts(other)[-1]):
                    visited.add(other)
                    w.add(p)
                    w.hop(net, part["a"], other)
                    queue.append((other, depth + 1))
    if queue:
        w.failed.append(f"{start}: the walk stopped at {POWER_NETS} nets or {POWER_DEPTH} hops; {joined(n for n, _ in queue)} not walked")
    return w


def clock_of(view: View, w: Walk, clk: str, depth: int) -> None:
    f = view.get(clk)
    if f is None:
        w.failed.append(f"{clk}: no such clock in the silicon facts")
        return
    w.add(f)
    enable = f["v"].get("enable")
    if enable:
        w.add(view.get(enable))
        for r in view.regops_on.get(enable, []):
            w.add(r)
    sources = list(f["v"].get("sources") or [])
    for u in view.uses_of.get(clk, []):
        w.add(u)
        if u["v"].get("setting") == "source" and is_address(u["v"].get("value")):
            sources.append(u["v"]["value"])
    if depth >= CLOCK_DEPTH:
        return
    for s in sorted(set(sources)):
        if s != clk:
            w.hop(clk, s)
            clock_of(view, w, s, depth + 1)


def clock(view: View, start: str) -> Walk:
    w = Walk("clock", start)
    if start.startswith("periph:"):
        w.add(view.get(start))
        clocks = []
        for u in view.uses_of.get(start, []):
            if u["v"].get("setting") in ("clock", "enabled", "prescaler", "frequency"):
                w.add(u)
            if u["v"].get("setting") == "clock" and is_address(u["v"].get("value")):
                clocks.append(u["v"]["value"])
        for g in view.gates_of.get(start, []):
            w.add(g)
            fld = view.get(str(g["v"].get("field")))
            w.add(fld)
            if fld is not None:
                for r in view.regops_on.get(fld["a"], []) + view.regops_on.get(str(fld["v"].get("reg")), []):
                    w.add(r)
        if not clocks:
            w.failed.append(f"{start}: no image line names the clock that feeds this peripheral")
        for c in sorted(set(clocks)):
            w.hop(start, c)
            clock_of(view, w, c, 0)
    else:
        clock_of(view, w, start, 0)
    return w


def irq(view: View, start: str) -> Walk:
    w = Walk("irq", start)
    if start.startswith("irq:"):
        f = view.get(start)
        w.add(f)
        for p in (f["v"].get("periphs") or []) if f else []:
            w.add(view.get(p))
        for u in view.uses_of.get(start, []):
            w.add(u)
            if u["v"].get("setting") == "handler" and u["v"].get("value"):
                image = parts(u["a"])[1]
                for s in view.symb_named.get((image, str(u["v"]["value"])), []):
                    w.add(s)
                    w.hop(start, s["a"])
                    w.next.append(s["a"])
        if not view.uses_of.get(start):
            w.failed.append(f"{start}: no image line says whether this interrupt is enabled")
    else:
        s = signal(view, start)
        for f in s.facts:
            w.add(f)
        w.chain += s.chain
        w.failed += s.failed
        for d in view.kind("dev"):
            if start in (d["v"].get("interrupts") or []):
                w.add(d)
                w.hop(d["a"], start)
    return w


def bus_pins(view: View, periph: str) -> list[str]:
    name = parts(periph)[-1]
    pins = {f["v"]["pin"] for f in view.pinfn_of_periph.get(periph, []) if f["v"].get("pin")}
    for u in view.kind("use"):
        if u["v"].get("setting") == "signal" and str(u["v"].get("value") or "").startswith(name + "_"):
            pins.add(u["v"]["subject"])
    return sorted(pins)


def bus(view: View, start: str) -> Walk:
    w = Walk("bus", start)
    w.add(view.get(start))
    for d in view.devs_on_bus.get(start, []):
        w.add(d)
        node = "node:" + d["a"].partition(":")[2]
        w.add(view.get(node))
        rep = d["v"].get("represents")
        if rep:
            w.add(view.get(rep))
            w.hop(start, d["a"], rep)
        else:
            w.hop(start, d["a"])
            w.failed.append(f"{d['a']}: no fact says which schematic part this device is")
        for pin in [d["v"].get("select"), *(d["v"].get("interrupts") or [])]:
            if pin:
                w.add(view.get(pin))
                w.hop(d["a"], pin)
    for pin in bus_pins(view, start):
        s = signal(view, pin)
        for f in s.facts:
            w.add(f)
        w.chain += s.chain
        w.failed += [x for x in s.failed if "no image line" not in x]
    if not view.devs_on_bus.get(start) and not bus_pins(view, start):
        w.failed.append(f"{start}: no device and no pin of this peripheral in the image")
    return w


def power_starts(view: View) -> list[str]:
    return sorted(n["a"] for n in view.kind("net") if is_rail(view, n) and view.pads_on_net.get(n["a"]))


def clock_starts(view: View) -> list[str]:
    clocks = [c["a"] for c in view.kind("clk")]
    periphs = sorted({u["v"]["subject"] for u in view.kind("use") if u["v"].get("aspect") == "periph"
                      and u["v"].get("setting") == "clock" and u["status"] == "held"})
    return clocks + periphs


def irq_starts(view: View) -> list[str]:
    irqs = sorted({u["v"]["subject"] for u in view.kind("use") if u["v"].get("aspect") == "irq" and u["status"] == "held"})
    pins = {u["v"]["subject"] for u in view.kind("use") if u["v"].get("setting") == EDGE and u["status"] == "held"}
    pins |= {p for d in view.kind("dev") for p in d["v"].get("interrupts") or []}
    return irqs + sorted(pins)


def bus_starts(view: View) -> list[str]:
    periphs = set(view.devs_on_bus) | set(view.pinfn_of_periph)
    for u in view.kind("use"):
        if u["v"].get("setting") == "signal" and u["status"] == "held":
            name = str(u["v"].get("value") or "").partition("_")[0]
            chip = parts(str(u["v"]["subject"]))[1]
            if view.get(f"periph:{chip}:{name}"):
                periphs.add(f"periph:{chip}:{name}")
    return sorted(periphs)


STARTS = {"power": power_starts, "clock": clock_starts, "irq": irq_starts, "bus": bus_starts}
RUN = {"signal": signal, "power": power, "clock": clock, "irq": irq, "bus": bus}
