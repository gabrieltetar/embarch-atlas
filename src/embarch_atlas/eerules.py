"""Electrical rules on the schematic alone: what an electrical engineer reads off a netlist, a BOM and the datasheets.

Every rule reads datasheet pin records first and falls back to the schematic's pin name where a part has no
document; a fallback finding says so and is one level lower. Test points and not-fitted parts are never drivers,
sources, loads or pulls. Mated connectors are followed to the far board. Every finding cites the schematic page of
each part it names.
"""
from __future__ import annotations

import collections
import re

from embarch_atlas.common import read_json
from embarch_atlas.join import ohms
from embarch_atlas.roles import BoardView, farads, load_view

PART_NUMBER = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9][A-Za-z0-9,./+#-]{5,}$")
VALUE_LIKE = re.compile(r"^[\d.]+\s*[pnuµmkKMGR]?[FHΩRV]?$|^\d+[RrKkMm]\d+$", re.I)
PACKAGING = re.compile(r"([,/#-](TR|T&R|CT|ND|L3F|LF|RL|R7|TA|T1|T2|T3|G4|PBF|E3|R2|R3|Q1)|[,/].*)$", re.I)
ISSUE_PAIR = re.compile(r"^(\S+): printed Comment (.+?) differs from its MPN parameter (.+)$")
POWER_IN_NAME = re.compile(r"^(IN\d*|VIN\d*|PVIN\d*|VM|VBUS|VCC\w*|VDD\w*|AVDD|DVDD|VS|VSUP|VREF\+?|VBAT|VDDA|VDDIO\d*|V\+)$", re.I)
GROUND_NAME = re.compile(r"^(A|D|P)?(GND\w*|VSS\w*|EP|PAD|0V)$", re.I)
OUT_NAME = re.compile(r"^(\d*Y\d*|V?OUT\w*|O\d*|Q\d*|TX\w*|SDO|MISO|DOUT|INT\w*|N?IRQ|ALERT|DRDY|PG\w*|N?FLT\w*|STAT\w*)$", re.I)
LOGIC_IN_NAME = re.compile(r"^(\d*A\d*|\d*B\d*|EN\d*|N?OE\d*|RX\w*|SDI|MOSI|DIN|CLK|SCLK|N?CS|N?RST\w*|N?RESET\w*|SEL\d*|CTRL\w*|SHDN|N?SHDN)$", re.I)
CAP_WORDS = re.compile(r"capacitor|decoupl|bypass|\d\s*[µu]F|\d\s*nF", re.I)
FLOAT_OK = re.compile(r"float|leave (it )?(open|unconnected)|not connected|\bNC\b|may be left|tie to (ground|GND) (when|if) unused", re.I)
CONDITIONAL = re.compile(r"\b(when|if|only)\b", re.I)
LEAK = re.compile(r"([\d.]+)\s*(mA|uA|µA|μA)\s*@\s*([\d.]+)\s*V", re.I)
SCHOTTKY = re.compile(r"schottky|\bSBD\b", re.I)
SINK_KINDS = ("ic",)
HARD_FEED_KINDS = ("inductor", "ferrite", "diode", "connector", "fuse")
NOT_PART = ("testpoint",)
PULL_MAX_OHMS = 1e6
DECOUPLE_JOIN_MAX_OHMS = 1.0
LEAK_MIN_A = 100e-6
LEAK_DROP_V = 0.3
RESISTOR_WARNING_OHMS = 100.0
RESISTOR_ERROR_OHMS = 1000.0
SAMPLE = 3
NC_NAME = re.compile(r"^(N\.?C\.?|DNC|NIC)$", re.I)
NOT_LOGIC_PIN = re.compile(r"^(SW\w*|\w*LX\w*|BOOT\w*|BST|CB|DITH\w*|COMP\w*|T?SS\w*|V?FB\w*|ISNS\w*|CS[PN]\w*|VREF\w*|REF\w*|ILIM\w*|RT|CT|NR)$", re.I)
RESISTOR_WORDS = re.compile(r"resistor|\d\s*-?\s*[kKM]?Ω|\bohm", re.I)


def _norm(s) -> str:
    return re.sub(r"[^A-Z0-9+]", "", str(s or "").upper())


class Ctx:
    def __init__(self, J, R, params: dict | None = None):
        self.J = J
        self.R = R
        self.params = params or {}
        self.views: dict[str, BoardView] = {}
        chain = J.atlas / "chain.json" if getattr(J, "atlas", None) else None
        self.supplies = {s["net"]: s for s in (read_json(chain).get("supplies") or [])} if chain and chain.is_file() else {}
        for lab in sorted(J.boards):
            try:
                self.views[lab] = load_view(J.ad, J, lab, log=lambda *a: None)
            except (OSError, ValueError, KeyError) as e:
                R.not_run.append({"check": "electrical rules on the schematic", "why": f"board {lab}: {e}"})

    def cite(self, V: BoardView, ref: str) -> str:
        p = V.parts[ref].page
        return f"schematic {V.label}:{ref}" + (f" p{p}" if p else "")

    def record(self, V: BoardView, ref: str, num: str) -> dict | None:
        if V.parts[ref].kind != "ic":
            return None
        rec = V.J.part_pin_record(V.label, f"{ref}-{num}")
        return rec[1] if rec else None

    def documented(self, V: BoardView, ref: str) -> bool:
        return bool(V.J.part_docs.get((V.label, ref)))


def live(V: BoardView, net: str | None, exclude: str | None = None) -> list[tuple[str, str]]:
    return [(r, n) for r, n in V.on_net(net, exclude) if not V.parts[r].dni and V.parts[r].kind not in NOT_PART]


def pin_addr(V: BoardView, ref: str, num: str) -> str:
    return f"pad:{V.label}:{ref}-{num}"


def part_addr(V: BoardView, ref: str) -> str:
    return f"hw:{V.label}:{ref}"


def other_nets(V: BoardView, ref: str, net: str) -> list[str]:
    return [n for n in V.parts[ref].pins.values() if n and n != net]


def supply_in(C: Ctx, V: BoardView, ref: str, num: str) -> tuple[bool, str] | None:
    rec = C.record(V, ref, num)
    name = (V.pin_name(ref, num) or "").strip()
    symbol = (V.B.pin_name.get(f"{ref}-{num}") or "").strip()
    if NC_NAME.match(symbol):
        return None
    if rec and symbol and _norm(symbol) != _norm(rec.get("name")):
        return None
    if rec:
        t = str(rec.get("type") or "").lower()
        d = str(rec.get("dir") or "").lower()
        if t == "ground" or GROUND_NAME.match(name):
            return None
        if (t in ("supply", "power") or d == "power") and rec.get("flow") != "source":
            return True, "records"
        return None
    if C.documented(V, ref):
        return None
    if name and POWER_IN_NAME.match(name) and not V.is_mcu(ref):
        return True, "pin-name"
    if name and V.is_mcu(ref) and re.match(r"^(VREF\+?|VBAT|VDDA|VDD\w*)$", name, re.I):
        return True, "pin-name"
    return None


def bom_part_mismatch(C: Ctx) -> None:
    name = "BOM part number vs the printed part"
    C.R.check(name, "netlist.json issues, bom.json")
    for lab, V in C.views.items():
        pairs = collections.defaultdict(list)
        other = []
        for line in V.B.nl.get("issues") or []:
            m = ISSUE_PAIR.match(str(line))
            if not m:
                other.append(str(line))
                continue
            ref, printed, mpn = m[1], m[2].strip(), m[3].strip()
            if ref not in V.parts or V.parts[ref].dni:
                continue
            C.R.check(name, "", 1, 0)
            if not PART_NUMBER.match(printed) or VALUE_LIKE.match(printed) or " " in printed:
                C.R.checks[name]["passed"] += 1
                continue
            a, b = PACKAGING.sub("", printed).upper(), PACKAGING.sub("", mpn).upper()
            if a == b or a in b or b in a:
                C.R.checks[name]["passed"] += 1
                continue
            pairs[(printed, mpn)].append(ref)
        for (printed, mpn), refs in sorted(pairs.items()):
            refs = sorted(refs)
            C.R.cand("bom-part-mismatch", f"{lab}:{refs[0]}",
                     f"{len(refs)} part(s) on {lab} ({', '.join(refs)}) print {printed} on the schematic and order {mpn} on the BOM: "
                     f"the assembler fits the BOM part", [C.cite(V, r) for r in refs[:SAMPLE]] + [f"bom.json {lab}: {mpn}"],
                     name, "error", "which part is meant: correct the BOM, or the schematic's printed part number",
                     subject=[part_addr(V, r) for r in refs], variant=None, values={"printed": printed, "bom": mpn, "refs": refs},
                     basis="bom-line")
        for line in other:
            C.R.cand("netlist-issue", f"{lab}:{line[:60]}", f"{lab} netlist: {line[:300]}", [f"netlist.json {lab} issues"],
                     "netlist issues read", "info", "the schematic ingest's own note: re-extract, or declare the answer",
                     subject=[f"issue-line:{lab}:{_slug(line)}"])


def _slug(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def supply_pins(C: Ctx) -> None:
    na, nb = "a supply pin's net has a source", "a supply pin a record says to decouple has a capacitor"
    C.R.check(na, "netlist, pin records (type supply, dir power), pin names where no document")
    C.R.check(nb, "netlist, BOM, the part's rule and figure records")
    for lab, V in C.views.items():
        for ref, p in V.parts.items():
            if p.kind != "ic" or p.dni:
                continue
            for num, net in p.pins.items():
                si = supply_in(C, V, ref, num)
                if not si:
                    continue
                basis = si[1]
                subj = [pin_addr(V, ref, num)]
                pname = V.pin_name(ref, num) or num
                C.R.check(na, "", 1, 0)
                C.R.seen("supply-pin-unpowered", subj)
                if net and V.ground(net):
                    C.R.checks[na]["passed"] += 1
                    continue
                others = [r for r, _n in live(V, net) if r != ref]
                if not net or not others:
                    rec = C.record(V, ref, num) or {}
                    sev = "info" if FLOAT_OK.search(str(rec.get("desc") or "")) else "error"
                    C.R.cand("supply-pin-unpowered", f"{lab}:{ref}-{num}",
                             f"{lab}:{ref} pin {num} ({pname}) is a supply input, and its net {net or '(none)'} holds no other fitted part: "
                             f"nothing can power it" + (" (the datasheet lets it float)" if sev == "info" else ""),
                             [C.cite(V, ref), f"net {lab}:{net}: {', '.join(V.B.net_pins(net)) or 'no pins'}"]
                             + ([f"pin record {rec.get('id')}: {rec.get('desc')}"] if rec else [f"pin name {pname} (no datasheet)"]),
                             na, sev, "a source for the pin: a rail, a regulator, or the datasheet's word that it may float",
                             subject=subj, basis=basis)
                    continue
                C.R.checks[na]["passed"] += 1
                decouple(C, V, ref, num, net, pname, subj, nb)


def decouple(C: Ctx, V: BoardView, ref: str, num: str, net: str, pname: str, subj: list[str], nb: str) -> None:
    recs = []
    for d in V.J.part_docs.get((V.label, ref), []):
        for kind in ("rule", "figure"):
            for r in V.J.docs.records(d, kind):
                text = " ".join(str(r.get(k) or "") for k in ("q", "text", "desc", "rule"))
                if re.search(rf"(?<![A-Za-z0-9]){re.escape(pname)}(?![A-Za-z0-9])", text) and CAP_WORDS.search(text):
                    recs.append((d, r, text))
    if not recs:
        return
    C.R.check(nb, "", 1, 0)
    C.R.seen("supply-pin-no-decoupling", subj)
    nets = {net}
    for r, _n in live(V, net):
        if V.parts[r].kind in ("ferrite", "inductor") or (V.parts[r].kind == "resistor" and (ohms(V.parts[r].value) or 1e9) <= DECOUPLE_JOIN_MAX_OHMS):
            nets |= set(other_nets(V, r, net))
    caps = [r for n in nets for r, _ in live(V, n) if V.parts[r].kind == "capacitor" and any(V.ground(o) for o in V.parts[r].pins.values())]
    if caps:
        C.R.checks[nb]["passed"] += 1
        return
    d, r, text = recs[0]
    sev = "info" if CONDITIONAL.search(text) else "warning"
    C.R.cand("supply-pin-no-decoupling", f"{V.label}:{ref}-{num}",
             f"{V.label}:{ref} pin {num} ({pname}) on {net} has no fitted capacitor to ground, and {d} asks for one: \"{text[:160]}\"",
             [C.cite(V, ref), f"datasheet {d} {r.get('id')} p{r.get('p')}"], nb, sev,
             "the capacitor the record asks for, on the pin's net", subject=subj, basis="records")


def power_input_through_resistor(C: Ctx) -> None:
    name = "a power input is not fed only through a resistor"
    C.R.check(name, "netlist, BOM values, pin records (flow sink) or pin names")
    warn_ohm = float(C.params.get("warning_ohm", RESISTOR_WARNING_OHMS))
    err_ohm = float(C.params.get("error_ohm", RESISTOR_ERROR_OHMS))
    for lab, V in C.views.items():
        for net in sorted(V.net_pins):
            if V.ground(net):
                continue
            members = live(V, net)
            ics = [(r, n) for r, n in members if V.parts[r].kind in SINK_KINDS]
            sinks = []
            for r, n in ics:
                si = supply_in(C, V, r, n)
                if si and _only_supply_pin(C, V, r, n, si[1]):
                    sinks.append((r, n, si[1]))
            if not sinks or len({r for r, _ in ics}) != len({r for r, _n, _b in sinks}):
                continue
            C.R.check(name, "", 1, 0)
            for r, n, _b in sinks:
                C.R.seen("power-input-through-resistor", [pin_addr(V, r, n)])
            sup = C.supplies.get(f"net:{lab}:{net}")
            divided = bool(sup) and not sup.get("source") and not sup.get("drivers") and \
                {f.get("kind") for f in sup.get("fed_from") or []} == {"divider"}
            hard = [r for r, n in members if V.parts[r].kind in HARD_FEED_KINDS
                    or (V.parts[r].kind == "transistor" and not divided and _power_fet(V, r, net))
                    or (V.parts[r].kind == "ic" and _source(C, V, r, n))]
            if any(_application_resistor(C, V, r, n) for r, n, _b in sinks):
                C.R.checks[name]["passed"] += 1
                continue
            feeds = [(r, ohms(V.parts[r].value)) for r, _n in members if V.parts[r].kind == "resistor"
                     and not any(V.ground(o) for o in other_nets(V, r, net))]
            big = [(r, v) for r, v in feeds if v is not None and v >= warn_ohm]
            if hard or not big or len(big) != len(feeds):
                C.R.checks[name]["passed"] += 1
                continue
            low = min(v for _r, v in big)
            to_gnd = [r for r, _n in members if V.parts[r].kind == "resistor" and any(V.ground(o) for o in other_nets(V, r, net))]
            sev = "error" if low >= err_ohm else "warning"
            basis = "records" if all(b == "records" for _r, _n, b in sinks) else "pin-name"
            by_part = collections.defaultdict(list)
            for r, n, _b in sinks:
                by_part[r].append(n)
            for r, nums in sorted(by_part.items()):
                n = nums[0]
                pname = V.pin_name(r, n) or n
                src = sorted({o for x, _v in big for o in other_nets(V, x, net)})
                C.R.cand("power-input-through-resistor", f"{lab}:{r}-{n}",
                         f"{lab}:{r} pin{'s' if len(nums) > 1 else ''} {', '.join(nums)} ({pname}) take{'' if len(nums) > 1 else 's'} its power from {net}, which is fed only through "
                         f"{', '.join(f'{x} {V.parts[x].value}' for x, _v in big)}" + (f" from {', '.join(src)}" if src else "")
                         + (f", with {', '.join(to_gnd)} to ground: a divider, not a supply" if to_gnd else "")
                         + f"; 0.1 V drops across {low:.0f} Ω at {0.1 / low * 1000:.3g} mA",
                         [C.cite(V, r)] + [C.cite(V, x) for x, _v in big] + [C.cite(V, x) for x in to_gnd[:1]],
                         name, sev, "a supply that can carry the part's current, or the datasheet's word that this input draws none",
                         subject=[pin_addr(V, r, x) for x in nums], values={"series_ohm": low, "via": [x for x, _v in big], "to_ground": to_gnd},
                         basis=basis, marks=[part_addr(V, r)] + [part_addr(V, x) for x, _v in big])


def _application_resistor(C: Ctx, V: BoardView, ref: str, num: str) -> bool:
    pname = V.pin_name(ref, num) or ""
    for d in V.J.part_docs.get((V.label, ref), []):
        for kind in ("rule", "figure"):
            for r in V.J.docs.records(d, kind):
                text = " ".join(str(x) for k in ("q", "text", "desc", "caption") for x in (r.get(k) if isinstance(r.get(k), list) else [r.get(k) or ""]))
                if pname and re.search(rf"(?<![A-Za-z0-9]){re.escape(pname)}(?![A-Za-z0-9])", text) and RESISTOR_WORDS.search(text):
                    return True
    return False


def _only_supply_pin(C: Ctx, V: BoardView, ref: str, num: str, basis: str) -> bool:
    if basis == "records":
        rec = C.record(V, ref, num) or {}
        return rec.get("flow") == "sink" or sum(1 for n in V.parts[ref].pins if supply_in(C, V, ref, n)) == 1
    return sum(1 for n in V.parts[ref].pins if supply_in(C, V, ref, n)) == 1


def _source(C: Ctx, V: BoardView, ref: str, num: str) -> bool:
    rec = C.record(V, ref, num)
    if rec:
        return rec.get("flow") == "source" or str(rec.get("dir") or "").lower() == "out" and str(rec.get("type") or "").lower() in ("power", "supply")
    name = V.pin_name(ref, num) or ""
    return bool(re.match(r"^(V?OUT\w*|SW\d*|LX\d*|VO|SYS)$", name, re.I))


def _power_fet(V: BoardView, ref: str, net: str) -> bool:
    nets = [n for n in V.parts[ref].pins.values() if n]
    return sum(1 for n in nets if n == net) >= 1 and any(V.rail(n) for n in nets if n != net)


def direction(C: Ctx, V: BoardView, ref: str, num: str) -> tuple[str | None, str]:
    rec = C.record(V, ref, num)
    if rec:
        d = str(rec.get("dir") or "").lower()
        return ({"in": "in", "input": "in", "out": "out", "output": "out", "io": "io", "inout": "io", "bidir": "io",
                 "od": "out", "oc": "out"}.get(d), "records")
    if C.documented(V, ref):
        return None, "records"
    name = (V.pin_name(ref, num) or "").strip()
    if OUT_NAME.match(name):
        return "out", "pin-name"
    if LOGIC_IN_NAME.match(name):
        return "in", "pin-name"
    return None, "pin-name"


def internal_pull(C: Ctx, V: BoardView, ref: str, num: str) -> bool:
    rec = C.record(V, ref, num) or {}
    return bool(rec.get("pull")) or bool(re.search(r"internal(ly)? pull|pull-?(up|down)", str(rec.get("desc") or ""), re.I))


def far_members(C: Ctx, V: BoardView, ref: str, num: str) -> list[tuple[BoardView, str, str]] | None:
    m = C.J.mate.get((V.label, f"{ref}-{num}"))
    if not m or m[0] not in C.views:
        return None
    FV = C.views[m[0]]
    fnet = FV.B.net(m[1])
    return [(FV, r, n) for r, n in live(FV, fnet) if f"{r}-{n}" != m[1]]


def input_undriven(C: Ctx) -> None:
    name = "a logic input has a driver or a pull"
    C.R.check(name, "netlist, pin records (dir, pull) or pin names, BOM, mated connectors")
    for lab, V in C.views.items():
        for net in sorted(V.net_pins):
            if V.ground(net) or V.rail(net):
                continue
            members = live(V, net)
            ins, drivers, pulls, bases = [], [], [], set()
            if any(V.parts[r].kind in ("inductor", "ferrite") for r, _n in members):
                continue
            conns = [(r, n) for r, n in V.on_net(net) if V.parts[r].kind == "connector"]
            for r, n in members:
                k = V.parts[r].kind
                if k == "connector":
                    continue
                elif k == "resistor":
                    if any(V.rail(o) or V.ground(o) for o in other_nets(V, r, net)) and (ohms(V.parts[r].value) or 0) <= PULL_MAX_OHMS:
                        pulls.append(r)
                    elif other_nets(V, r, net):
                        drivers.append(r)
                elif k == "ic":
                    if V.is_mcu(r):
                        drivers.append(r)
                        continue
                    d, b = direction(C, V, r, n)
                    bases.add(b)
                    rec = C.record(V, r, n) or {}
                    first = re.split(r"[/\s]", (V.pin_name(r, n) or "").strip())[0]
                    if d == "in" and (NOT_LOGIC_PIN.match(first) or FLOAT_OK.search(str(rec.get("desc") or ""))
                                      or str(rec.get("type") or "").lower() in ("analog", "power", "supply")):
                        continue
                    if d == "in":
                        ins.append((r, n))
                    elif d in ("out", "io") or d is None:
                        drivers.append(r)
                elif k in ("transistor", "switch", "diode", "crystal"):
                    drivers.append(r)
            if not ins:
                continue
            C.R.check(name, "", 1, 0)
            subj = [pin_addr(V, r, n) for r, n in ins]
            C.R.seen("input-undriven", subj, "a")
            if drivers or pulls or any(internal_pull(C, V, r, n) for r, n in ins):
                C.R.checks[name]["passed"] += 1
                continue
            basis = "records" if bases == {"records"} else "pin-name"
            if not conns:
                C.R.cand("input-undriven", f"a:{lab}:{net}",
                         f"{lab}:{net} holds the input(s) {', '.join(f'{r}-{n}' for r, n in ins)} and nothing that drives or pulls it",
                         [C.cite(V, r) for r, _n in ins[:SAMPLE]], name, "error",
                         "a driver or a pull on the net, or the datasheet's word that the input may float",
                         subject=subj, variant="a", basis=basis)
                continue
            far = [far_members(C, V, r, n) for r, n in conns]
            if any(fm is not None for fm in far):
                C.R.checks[name]["passed"] += 1
                continue
            C.R.cand("input-undriven", f"b:{lab}:{net}",
                     f"{lab}:{net} holds the input(s) {', '.join(f'{r}-{n}' for r, n in ins)}, and its only driver is "
                     f"{', '.join(r for r, _n in conns)}, which mates with nothing in the product: it floats whenever nothing is plugged in",
                     [C.cite(V, r) for r, _n in ins[:SAMPLE]] + [C.cite(V, r) for r, _n in conns[:1]], name, "warning",
                     "a pull on the net (or the part's internal pull, quoted), so the input holds a level when nothing is attached",
                     subject=subj, variant="b", basis=basis, marks=subj + [part_addr(V, r) for r, _n in conns])


def diode_or_leakage(C: Ctx) -> None:
    name = "OR-ing diodes do not leak into a net nothing loads"
    C.R.check(name, "netlist, BOM descriptions (reverse current), resistive paths to ground")
    for lab, V in C.views.items():
        by_cathode = collections.defaultdict(list)
        for ref, p in V.parts.items():
            if p.kind != "diode" or p.dni or len(p.pins) != 2:
                continue
            k, a = _diode_ends(V, ref)
            if k and a and not V.ground(k) and not V.ground(a):
                by_cathode[k].append((ref, a))
        for cath, ds in sorted(by_cathode.items()):
            if len(ds) < 2:
                continue
            for ref, an in ds:
                p = V.parts[ref]
                C.R.check(name, "", 1, 0)
                C.R.seen("diode-or-leakage", [part_addr(V, ref)])
                if any(V.parts[r].kind in ("inductor",) for r, _n in live(V, an)):
                    C.R.checks[name]["passed"] += 1
                    continue
                m = LEAK.search(p.desc)
                leak = float(m[1]) * (1e-3 if m[2].lower() == "ma" else 1e-6) if m else None
                schottky = bool(SCHOTTKY.search(p.desc + " " + (p.mpn or "")))
                if not (leak is not None and leak >= LEAK_MIN_A or leak is None and schottky):
                    C.R.checks[name]["passed"] += 1
                    continue
                rg = _r_to_ground(V, an)
                limit = LEAK_DROP_V / (leak or LEAK_MIN_A)
                if rg is not None and rg <= limit:
                    C.R.checks[name]["passed"] += 1
                    continue
                readers = sorted({f"{r}-{n}" for r, n in live(V, an) if V.parts[r].kind == "ic"})
                C.R.cand("diode-or-leakage", f"{lab}:{ref}",
                         f"{lab}:{ref} ({p.mpn}) ORs {an} onto {cath}: with {cath} fed by another diode and {an} unpowered, "
                         f"up to {('%.3g mA' % (leak * 1e3)) if leak else 'an unknown Schottky reverse current'} leaks back, and "
                         + (f"{rg:.0f} Ω to ground lifts {an} to {(leak or LEAK_MIN_A) * rg:.2g} V" if rg else f"nothing on {an} sinks it")
                         + (f"; read by {', '.join(readers[:SAMPLE])}" if readers else ""),
                         [C.cite(V, ref), f"bom.json {lab}:{ref}: {p.desc[:120]}"], name, "warning",
                         f"a risk from the datasheet maximum, not a measurement: measure {an} with the multimeter while its source is absent",
                         subject=[part_addr(V, ref)], values={"leak_a": leak, "r_ground": rg}, basis="bom-line" if leak else "pin-name")


def _diode_ends(V: BoardView, ref: str) -> tuple[str | None, str | None]:
    pins = V.parts[ref].pins
    names = {n: (V.pin_name(ref, n) or "").upper() for n in pins}
    k = next((n for n, x in names.items() if x in ("K", "C", "CATHODE")), None)
    a = next((n for n, x in names.items() if x in ("A", "ANODE")), None)
    if not (k and a):
        k, a = ("1", "2") if set(pins) == {"1", "2"} else (None, None)
    return (pins.get(k), pins.get(a)) if k and a else (None, None)


def _r_to_ground(V: BoardView, net: str) -> float | None:
    paths = []
    for r, _n in live(V, net):
        if V.parts[r].kind != "resistor":
            continue
        r1 = ohms(V.parts[r].value)
        o = other_nets(V, r, net)
        if not r1 or not o:
            continue
        if V.ground(o[0]):
            paths.append(r1)
            continue
        for x, _m in live(V, o[0]):
            if x != r and V.parts[x].kind == "resistor" and any(V.ground(z) for z in other_nets(V, x, o[0])) and ohms(V.parts[x].value):
                paths.append(r1 + ohms(V.parts[x].value))
    return 1 / sum(1 / x for x in paths) if paths else None


def net_not_crossing_mate(C: Ctx) -> None:
    name = "a named net both boards use crosses their mated connector"
    C.R.check(name, "both netlists, the mating rules, pin records or pin names")
    labs = sorted(C.views)
    if len(labs) < 2 or not C.J.mate:
        return
    mated = collections.defaultdict(set)
    for (b, key), (fb, fkey) in C.J.mate.items():
        mated[b].add(C.views[b].B.net(key) if b in C.views else None)
    for i, a in enumerate(labs):
        for b in labs[i + 1:]:
            Va, Vb = C.views[a], C.views[b]
            for net in sorted(set(Va.net_pins) & set(Vb.net_pins)):
                if Va.ground(net) or net.startswith("Net") or Va.rail(net):
                    continue
                C.R.check(name, "", 1, 0)
                C.R.seen("net-not-crossing-mate", [f"net:{a}:{net}", f"net:{b}:{net}"])
                if net in mated[a] or net in mated[b]:
                    C.R.checks[name]["passed"] += 1
                    continue
                da, db = _drives(C, Va, net), _drives(C, Vb, net)
                if da == db:
                    C.R.checks[name]["passed"] += 1
                    continue
                drv, use = (a, b) if da else (b, a)
                C.R.cand("net-not-crossing-mate", f"{a}:{b}:{net}",
                         f"{net} is driven on {drv} and used on {use}, and no mated contact carries it between the two boards",
                         [f"net {drv}:{net}", f"net {use}:{net}"], name, "error",
                         "add the net to the board-to-board connector, or rename the local net",
                         subject=[f"net:{a}:{net}", f"net:{b}:{net}"], basis="netlist")


def _drives(C: Ctx, V: BoardView, net: str) -> bool:
    for r, n in live(V, net):
        k = V.parts[r].kind
        if V.is_mcu(r) or k in ("transistor",):
            return True
        if k == "ic" and direction(C, V, r, n)[0] in ("out", "io"):
            return True
        if k == "resistor" and any(V.rail(o) for o in other_nets(V, r, net)):
            return True
    return False


def run(J, R, params: dict | None = None) -> None:
    C = Ctx(J, R, params)
    if not C.views:
        return
    bom_part_mismatch(C)
    supply_pins(C)
    power_input_through_resistor(C)
    input_undriven(C)
    diode_or_leakage(C)
    net_not_crossing_mate(C)
