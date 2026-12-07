from __future__ import annotations

import collections
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import read_json, sha256_file, write_json
from .join import Join, ohms

PROV = "deterministic"
RULES_VERSION = 1

KINDS = {
    "pull-up": "pull-up", "pull-down": "pull-down", "series": "series resistor", "decoupling": "decoupling",
    "bulk": "bulk capacitor", "divider": "divider", "shunt": "shunt", "bootstrap": "bootstrap", "strap": "strap",
    "esd": "ESD protection", "test-point": "test point", "feedback": "feedback network", "filter": "filter",
    "load-cap": "load capacitor", "ac-coupling": "AC coupling", "current-limit": "current limit",
    "matching": "matching network", "protection": "protection", "jumper": "jumper", "indicator": "indicator",
    "soft-start": "soft-start capacitor", "compensation": "compensation", "timing": "timing capacitor",
    "reset": "reset filter", "setting": "setting resistor", "power-inductor": "power inductor",
    "supply-filter": "supply filter", "clock": "clock source", "button": "button",
    "temperature-sense": "temperature sense",
}

ANCHOR = {"ic", "connector", "transistor", "crystal", "thermistor", "switch", "antenna"}

SHUNT_MAX_OHMS = 1.0
SERIES_MAX_OHMS = 1000.0
PULL_MIN_OHMS = 1000.0
BULK_MIN_FARADS = 4.7e-6
MATCH_HOPS = 2

FB_PIN = re.compile(r"^(V?FB\w*|ADJ\w*|VSET|VSENSE|FBK)$", re.I)
SET_PIN = re.compile(r"^(I?SET\w*|R?SET\w*|I?PROG\w*|ILIM\w*|RLIM\w*|ICHG\w*|IREF|RT|RT/\w+|FREQ|IADJ|ITERM)$", re.I)
STRAP_PIN = re.compile(r"^(ADDR?\d*|ADR\d*|A[0-2]|SA0|SDO/SA0|BOOT\d*|MODE\d*|SEL\d*|CFG\d*|CONFIG\d*|ID\d*|AD[0-2])$", re.I)
OPAMP_IN = re.compile(r"^(IN[+-]\w*|[+-]IN\w*|IN[PN]\d*|V?IN[+-]|NONINV\w*|INV\w*)$", re.I)
INVERTING = re.compile(r"^(IN-\w*|-IN\w*|INN\d*|V?IN-|INV\w*)$", re.I)
SS_PIN = re.compile(r"^(T?SS\w*|SOFT\w*|SS/TR)$", re.I)
COMP_PIN = re.compile(r"^(COMP\w*|ITH|VC)$", re.I)
BYPASS_PIN = re.compile(r"^(V?REF\w*|BYP\w*|VCAP\w*|REGOUT\w*|DEC\w*|CAP\w*|NR|NR/SS|VDDCORE|VREG\w*|LDO\w*|VINT\w*|VCC_?INT)$", re.I)
RESET_PIN = re.compile(r"^(N?RST\w*|N?RESET\w*|MR|NMR)$", re.I)
BOOTMODE_PIN = re.compile(r"^(BOOT\d*|N?RST\w*|N?RESET\w*)$", re.I)
TIMING_PIN = re.compile(r"^(CT|TIMER|C?DLY\w*|DELAY\w*|CDELAY)$", re.I)
BOOT_PIN = re.compile(r"^(BST|BOOT\w*|CB|BS|CBOOT|BTST)$", re.I)
SWITCH_PIN = re.compile(r"^(SW\d*|\w*LX\w*|PH|L[12]|SW[AB]|DCC\w*|VSW)$", re.I)
SUPPLY_PIN = re.compile(r"^(A|D|P)?(VDD\w*|VCC\w*|VIN\d*|VBATT?|VSYS|SYS|VBUS|VS|VDDIO|VIO|VDDA|PVIN\d*|AVIN|VREF\w*|VL|VM|VLED\+?|BAT|V\+|VS\+|\+VS|VTREF)$", re.I)
SOURCE_PIN = re.compile(r"^(V?OUT\d*|SYS|VREG\w*|LDO\w*|VBAT|BAT)$", re.I)
POWER_TOKEN = re.compile(r"^(\d+V\d*|\d+P\d+V?\d*|V?BATT?|VSYS|SYS|VBUS|VIN\d*|VOUT\d*|VCC\w*|VDD\w*|AVDD|DVDD|PVIN|VM|VMOT|VREG|VLED|VCORE|VPP|VDDIO|VIO)$", re.I)
SIGNAL_TOKEN = re.compile(r"^N?(EN|ENABLE|SNS|SENSE|ADC|DIV|MON|DET|PG|PGOOD|OK|FLT|FAULT|ALRT|ALERT|INT|IRQ|CTRL|ON|OFF|SEL|PWM|CS|SCL|SDA|TX|RX|DRV|GATE|STAT|STATUS|RST|RESET|SW|LX|FB|ID|CC\d|DP|DM|D[+-]|SHUTDOWN|SHDN|TURNON|WAKE|KILL|DISCHARGE|DSCHG|COMP|CRC|PSYS|PROCHOT|ACOK|PWROK|PWRGD)$", re.I)
THERM_PREFIX = re.compile(r"^(NTC|PTC|RT|TH)\d", re.I)
ANT_PREFIX = re.compile(r"^(ANT|AE)\d", re.I)
CRYSTAL_TEXT = re.compile(r"CRYSTAL|XTAL|RESONATOR|OSCILLATOR|\bMHZ\b|\bKHZ\b|\d(\.\d+)?\s*[MK]HZ", re.I)
ESD_TEXT = re.compile(r"\bTVS\b|\bESD\b|ZENER|SUPPRESS", re.I)
LED_TEXT = re.compile(r"\bLED\b", re.I)
ANT_TEXT = re.compile(r"ANTENNA", re.I)
KIND_RANK = {"ic": 0, "transistor": 1, "thermistor": 2, "switch": 2, "antenna": 2, "crystal": 3, "connector": 4}


@dataclass
class Part:
    ref: str
    kind: str
    mpn: str | None
    value: str | None
    desc: str
    sheet: str | None
    page: int | None
    dni: bool
    pins: dict[str, str | None] = field(default_factory=dict)


def farads(v: str | None) -> float | None:
    if not v:
        return None
    s = str(v).replace(" ", "").replace("μ", "u").replace("µ", "u").rstrip("Ff")
    m = re.fullmatch(r"(\d+)([pnum])(\d+)", s)
    if m:
        s = f"{m[1]}.{m[3]}{m[2]}"
    m = re.fullmatch(r"([\d.]+)([pnum]?)", s)
    if not m:
        return None
    try:
        x = float(m[1])
    except ValueError:
        return None
    return x * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0}[m[2]]


class BoardView:
    def __init__(self, J: Join, label: str, bom: dict[str, dict] | None = None, geometry: dict | None = None):
        self.J = J
        self.label = label
        self.B = J.boards[label]
        self.bom = bom or {}
        self.parts: dict[str, Part] = {}
        for ref, c in self.B.comps.items():
            b = self.bom.get(ref) or {}
            pins = {str(num): (p.get("net") or self.B.net(f"{ref}-{num}")) for num, p in (c.get("pins") or {}).items()}
            sheets = c.get("sheets") or []
            pages = c.get("pages") or []
            desc = " ".join(str(b.get(k) or "") for k in ("description", "comment")).strip()
            self.parts[ref] = Part(ref, part_class(ref, c, b), c.get("mpn") or None, c.get("value") or None, desc,
                                   sheets[0] if sheets else None, pages[0] if pages else None, bool(c.get("dni")), pins)
        self.net_pins: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
        for ref, p in self.parts.items():
            for num, net in p.pins.items():
                if net:
                    self.net_pins[net].append((ref, num))
        self._centre = centres(geometry or {}, self.parts)
        self._power: dict[str, bool] = {}
        self.mcu_ref = J.mcu[1] if J.mcu and J.mcu[0] == label else None

    def rail(self, net: str | None) -> bool:
        if not net or self.J.is_ground(net):
            return False
        if net not in self._power:
            self._power[net] = self._is_power(net)
        return self._power[net]

    def _is_power(self, net: str) -> bool:
        sourced = False
        for r, n in self.anchors_on(net):
            if self.parts[r].kind not in ("ic", "transistor"):
                continue
            flow = _pin_flow(self, r, n)
            if flow == "sink":
                return True
            sourced = sourced or flow == "source"
            name = self.pin_name(r, n)
            if name and SUPPLY_PIN.match(name.strip()) and not self.is_mcu(r):
                return True
        tokens = [t for t in re.split(r"[^A-Za-z0-9+]+", net) if t]
        if any(SIGNAL_TOKEN.match(t) for t in tokens):
            return False
        if self.J.is_rail(self.label, net) or any(POWER_TOKEN.match(t.rstrip("+")) for t in tokens):
            return True
        if sourced:
            return bool([x for x, _ in self.on_net(net) if self.parts[x].kind == "capacitor"
                         and any(self.J.is_ground(o) for o in self.parts[x].pins.values())])
        return False

    def ground(self, net: str | None) -> bool:
        return bool(net) and self.J.is_ground(net)

    def signal(self, net: str | None) -> bool:
        return bool(net) and not self.ground(net) and not self.rail(net)

    def pin_name(self, ref: str, num: str) -> str | None:
        return self.J.part_pin_name(self.label, f"{ref}-{num}")

    def pin_record(self, ref: str, num: str) -> tuple[str, dict] | None:
        if self.parts[ref].kind not in ANCHOR:
            return None
        return self.J.part_pin_record(self.label, f"{ref}-{num}")

    def on_net(self, net: str | None, exclude: str | None = None) -> list[tuple[str, str]]:
        return [(r, n) for r, n in self.net_pins.get(net or "", []) if r != exclude]

    def anchors_on(self, net: str | None, exclude: str | None = None) -> list[tuple[str, str]]:
        return [(r, n) for r, n in self.on_net(net, exclude) if self.parts[r].kind in ANCHOR]

    def centre(self, ref: str) -> tuple[int, float, float] | None:
        return self._centre.get(ref)

    def distance(self, a: str, b: str) -> float:
        ca, cb = self._centre.get(a), self._centre.get(b)
        if not ca or not cb or ca[0] != cb[0]:
            return math.inf
        return math.hypot(ca[1] - cb[1], ca[2] - cb[2])

    def is_mcu(self, ref: str | None) -> bool:
        return bool(ref) and ref == self.mcu_ref


def centres(geometry: dict, parts: dict[str, Part]) -> dict[str, tuple[int, float, float]]:
    out: dict[str, tuple[int, float, float]] = {}
    by_page: dict[str, dict[str, list]] = {}
    for pg, page in ((geometry or {}).get("pages") or {}).items():
        acc: dict[str, list] = collections.defaultdict(list)
        for p in (page.get("pins") or {}).values():
            if p.get("part") and p.get("at"):
                acc[p["part"]].append(p["at"])
        by_page[str(pg)] = acc
    for ref, part in parts.items():
        pts = by_page.get(str(part.page), {}).get(ref)
        if pts:
            out[ref] = (int(part.page), sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    return out


def part_class(ref: str, comp: dict, bom: dict | None) -> str:
    from .graph import symbol_kind
    prefix = (re.match(r"[A-Za-z]+", ref) or [""])[0].upper()
    n = len(comp.get("pins") or {})
    desc = " ".join(str((bom or {}).get(k) or "") for k in ("description", "comment"))
    text = f"{desc} {comp.get('value') or ''} {comp.get('mpn') or ''}"
    if THERM_PREFIX.match(ref) and n == 2:
        return "thermistor"
    if ANT_PREFIX.match(ref) or (prefix in ("E", "ANT") and ANT_TEXT.search(desc)):
        return "antenna"
    if prefix in ("Y", "XTAL", "XT", "OSC") or (prefix == "X" and CRYSTAL_TEXT.search(text)):
        return "crystal"
    if n in (3, 4) and CRYSTAL_TEXT.search(desc) and prefix not in ("U", "Q", "J", "P"):
        return "crystal"
    if prefix in ("LED",) or (prefix == "D" and LED_TEXT.search(desc)):
        return "led"
    if prefix == "D" and n > 2:
        return "tvs" if ESD_TEXT.search(desc) else "diode"
    if prefix == "R" and n == 2 and re.search(r"\bNTC\b|THERMISTOR", desc, re.I):
        return "thermistor"
    kind = symbol_kind(ref, comp, bom)
    if kind == "switch" or (prefix in ("SW", "BTN") and kind == "ic"):
        return "switch"
    return kind


def load_view(ad: Path, J: Join, label: str, log=print) -> BoardView:
    from embarch_atlas import boardfiles
    bd = boardfiles.rev_dir(ad, label)
    bom, geo = {}, {}
    try:
        if (bd / "bom.json").is_file():
            bom = {r.get("ref"): r for r in read_json(bd / "bom.json")}
    except (OSError, ValueError, AttributeError) as e:
        log(f"roles {label}: bom.json not read ({e}); roles go without values and descriptions")
        bom = {}
    try:
        if (bd / "geometry.json").is_file():
            geo = read_json(bd / "geometry.json")
    except (OSError, ValueError) as e:
        log(f"roles {label}: geometry.json not read ({e}); roles go without page distances")
        geo = {}
    return BoardView(J, label, bom, geo)


def _role(V: BoardView, ref: str, kind: str, net: str | None, of: str | None = None, basis: str = "",
          noun: str | None = None) -> dict:
    noun = noun or KINDS[kind]
    text = f"{noun} of {of} on {net}" if of and net else (f"{noun} of {of}" if of else (f"{noun} on {net}" if net else noun))
    p = V.parts[ref]
    cite = {"t": "doc", "doc": f"sch:{V.label}", "p": p.page, "sec": p.sheet} if p.page else None
    return {"kind": kind, "of": of, "net": net, "text": text, "prov": PROV, "basis": basis or None, "cite": cite}


def _pin_flow(V: BoardView, ref: str, num: str) -> str | None:
    rec = V.pin_record(ref, num)
    if rec:
        r = rec[1]
        if r.get("flow"):
            return r["flow"]
        if str(r.get("type") or "").lower() in ("supply", "power", "pwr"):
            return "sink"
    return None


def _supply_pin(V: BoardView, ref: str, num: str) -> bool:
    flow = _pin_flow(V, ref, num)
    if flow:
        return flow in ("sink", "source", "local", "bidir")
    name = V.pin_name(ref, num)
    return bool(name) and bool(SUPPLY_PIN.match(name.strip()))


def _source_pin(V: BoardView, ref: str, num: str) -> bool:
    flow = _pin_flow(V, ref, num)
    if flow:
        return flow == "source"
    name = V.pin_name(ref, num)
    return bool(name) and bool(SOURCE_PIN.match(name.strip())) and V.parts[ref].kind == "ic" and not V.is_mcu(ref)


def _rank(V: BoardView, ref: str) -> tuple:
    return (KIND_RANK.get(V.parts[ref].kind, 9), V.is_mcu(ref), _natural(ref))


def _named(V: BoardView, net: str | None, rx: re.Pattern, exclude: str | None = None) -> tuple[str, str, str] | None:
    hits = []
    for r, n in V.anchors_on(net, exclude):
        name = V.pin_name(r, n)
        if name and rx.match(name.strip()):
            hits.append((r, n, name.strip()))
    hits.sort(key=lambda h: (_rank(V, h[0]), h[1]))
    return hits[0] if hits else None


def _nearest(V: BoardView, ref: str, cands: list[str]) -> str | None:
    cands = sorted(set(cands), key=_natural)
    if not cands:
        return None
    dist = sorted((V.distance(ref, c), _natural(c), c) for c in cands)
    if dist[0][0] < math.inf and (len(dist) == 1 or dist[0][0] < dist[1][0]):
        return dist[0][2]
    return cands[0] if len(cands) == 1 else None


def _drive_anchor(V: BoardView, ref: str, net: str | None) -> str | None:
    anchors = sorted({r for r, _ in V.anchors_on(net, ref)}, key=_natural)
    if not anchors:
        return None
    if len(anchors) == 1:
        return anchors[0]
    mcu_pin = [n for r, n in V.anchors_on(net, ref) if V.is_mcu(r)]
    if mcu_pin and any(BOOTMODE_PIN.match((V.pin_name(V.mcu_ref, n) or "").strip()) for n in mcu_pin):
        return V.mcu_ref
    non_mcu = [a for a in anchors if not V.is_mcu(a)]
    if len(non_mcu) == 1:
        return non_mcu[0]
    best = sorted(non_mcu or anchors, key=lambda a: _rank(V, a))
    if len(best) > 1 and _rank(V, best[0])[0] < _rank(V, best[1])[0]:
        return best[0]
    return _nearest(V, ref, best)


def _other_net(V: BoardView, ref: str, num: str) -> str | None:
    pins = V.parts[ref].pins
    if len(pins) != 2:
        return None
    return next(x for k, x in pins.items() if k != num)


def _resistors_on(V: BoardView, net: str | None, exclude: str) -> list[tuple[str, str, str | None]]:
    return [(r, n, _other_net(V, r, n)) for r, n in V.on_net(net, exclude)
            if V.parts[r].kind == "resistor" and len(V.parts[r].pins) == 2]


def _kind_on(V: BoardView, net: str | None, kinds: set[str], exclude: str | None = None) -> list[str]:
    return sorted({r for r, _ in V.on_net(net, exclude) if V.parts[r].kind in kinds}, key=_natural)


def _across_series(V: BoardView, net: str | None, exclude: str) -> list[tuple[str, str]]:
    out = []
    for r, n, far in _resistors_on(V, net, exclude):
        if far and V.signal(far):
            out += [(a, m) for a, m in V.anchors_on(far, r)]
    return out


def _both_on_one_anchor(V: BoardView, ref: str, a: str | None, b: str | None, hop: bool = False) -> tuple[str, str, str] | None:
    def reach(net):
        out = {r: n for r, n in V.anchors_on(net, ref)}
        if hop:
            for r, n in _across_series(V, net, ref):
                out.setdefault(r, n)
        return out
    pa = reach(a)
    for r, n in sorted(reach(b).items(), key=lambda kv: _rank(V, kv[0])):
        if r in pa and pa[r] != n:
            return r, pa[r], n
    return None


def resistor_role(V: BoardView, ref: str) -> dict | None:
    p = V.parts[ref]
    (n1, a), (n2, b) = sorted(p.pins.items())
    val = ohms(p.value)
    if a is None or b is None or a == b:
        return None
    if V.ground(a) and V.ground(b):
        return _role(V, ref, "jumper", a, basis=f"joins grounds {a} and {b}")
    if val == 0:
        sig = a if V.signal(a) else b
        return _role(V, ref, "jumper", sig, _drive_anchor(V, ref, sig) or _drive_anchor(V, ref, b if sig == a else a),
                     basis=f"zero-ohm link between {a} and {b}")
    ga, gb, ra, rb = V.ground(a), V.ground(b), V.rail(a), V.rail(b)
    if ((ga or ra) and not (gb or rb)) or (ga and rb):
        a, b, n1, n2, ga, gb, ra, rb = b, a, n2, n1, gb, ga, rb, ra
    if val is not None and val < SHUNT_MAX_OHMS:
        both = _both_on_one_anchor(V, ref, a, b, hop=True)
        return _role(V, ref, "shunt", a, both[0] if both else None,
                     basis=f"{val:g} ohm" + (f" across two inputs of {both[0]}" if both else " in series"))
    sa, sb = not (ga or ra), not (gb or rb)
    if sa and sb:
        return _signal_signal_resistor(V, ref, a, b, val)
    if sa:
        return _signal_rail_resistor(V, ref, a, b, val, ground=gb)
    if ra and (rb or gb):
        tap = _divider_tap(V, ref, a, b)
        if tap:
            return _role(V, ref, "divider", tap, _drive_anchor(V, ref, tap), basis=f"leg of a divider making {tap}")
    if ra and rb:
        return _role(V, ref, "series", a, basis=f"between rails {a} and {b}")
    return None


def _divider_tap(V: BoardView, ref: str, a: str, b: str) -> str | None:
    for tap, far in ((a, b), (b, a)):
        if V.ground(tap):
            continue
        for r, n, other in _resistors_on(V, tap, ref):
            if other and other != far and (V.rail(other) or V.ground(other)) and V.ground(far) != V.ground(other):
                return tap
    return None


def _signal_signal_resistor(V: BoardView, ref: str, a: str, b: str, val: float | None) -> dict:
    for net in (a, b):
        led = _kind_on(V, net, {"led"}, ref)
        if len(led) == 1:
            return _role(V, ref, "current-limit", net, led[0], basis=f"in series with the LED {led[0]}")
    fb_a, fb_b = _named(V, a, FB_PIN, ref), _named(V, b, FB_PIN, ref)
    fb = fb_a or fb_b
    if fb:
        net = a if fb_a else b
        if any(o for o in _resistors_on(V, net, ref) if o[2] and (V.ground(o[2]) or V.rail(o[2]))):
            return _role(V, ref, "divider", net, fb[0], basis=f"upper leg on {fb[0]} {fb[2]}", noun="feedback divider")
    both = _both_on_one_anchor(V, ref, a, b)
    if both and not V.is_mcu(both[0]) and V.parts[both[0]].kind == "ic":
        r, x, y = both
        return _role(V, ref, "feedback", a, r, basis=f"between {r} {V.pin_name(r, x) or x} and {V.pin_name(r, y) or y}")
    side = [(net, r, n) for net in (a, b) for r, n in V.anchors_on(net, ref)]
    pick = _series_pick(V, side)
    if pick:
        return _role(V, ref, "series", pick[0], pick[1], basis=f"between {a} and {b}")
    return _role(V, ref, "series", b, basis=f"between {a} and {b}")


def _series_pick(V: BoardView, side: list[tuple[str, str, str]]) -> tuple[str, str] | None:
    if not side:
        return None
    nets_with_mcu = {net for net, r, _ in side if V.is_mcu(r)}
    pool = ([s for s in side if s[0] not in nets_with_mcu and not V.is_mcu(s[1])]
            or [s for s in side if not V.is_mcu(s[1])] or list(side))
    inputs = [s for s in pool if OPAMP_IN.match((V.pin_name(s[1], s[2]) or "").strip())
              or _pin_dir_word(V, s[1], s[2]) == "in"]
    pool = inputs or pool
    pool.sort(key=lambda s: _rank(V, s[1]))
    return pool[0][0], pool[0][1]


def _pin_dir_word(V: BoardView, ref: str, num: str) -> str | None:
    rec = V.pin_record(ref, num)
    d = str((rec[1].get("dir") if rec else "") or "").lower()
    return {"in": "in", "input": "in", "out": "out", "output": "out"}.get(d)


def _signal_rail_resistor(V: BoardView, ref: str, sig: str, rail: str, val: float | None, ground: bool) -> dict:
    to = "ground" if ground else rail
    led = _kind_on(V, sig, {"led"}, ref)
    if len(led) == 1:
        return _role(V, ref, "current-limit", sig, led[0], basis=f"in series with the LED {led[0]}")
    opposite = [o for o in _resistors_on(V, sig, ref) if o[2] and o[2] != rail
                and (V.ground(o[2]) if not ground else V.rail(o[2]))]
    fb = _named(V, sig, FB_PIN, ref)
    if fb and opposite:
        return _role(V, ref, "divider", sig, fb[0], basis=f"{'lower' if ground else 'upper'} leg on {fb[0]} {fb[2]}",
                     noun="feedback divider")
    amp = _named(V, sig, OPAMP_IN, ref)
    if amp and V.parts[amp[0]].kind == "ic":
        if INVERTING.match(amp[2]) or ground:
            return _role(V, ref, "feedback", sig, amp[0], basis=f"from {amp[0]} {amp[2]} to {to}")
        if "REF" in rail.upper():
            return _role(V, ref, "pull-up", sig, amp[0], basis=f"biases {amp[0]} {amp[2]} to the reference {rail}")
        return _role(V, ref, "series", sig, amp[0], basis=f"from {rail} into {amp[0]} {amp[2]}")
    therm = _kind_on(V, sig, {"thermistor"}, ref)
    if therm:
        return _role(V, ref, "divider", sig, therm[0], basis=f"{'lower' if ground else 'upper'} leg with {therm[0]}")
    on_sig = V.on_net(sig, ref)
    if on_sig and all(V.parts[r].kind in ANCHOR and _pin_flow(V, r, n) == "sense" for r, n in on_sig):
        r, n = sorted(on_sig)[0]
        return _role(V, ref, "series", sig, r, basis=f"from {rail} into the sense pin {V.pin_name(r, n) or n} of {r}")
    if not ground and _kind_on(V, sig, {"capacitor"}, ref):
        fed = sorted(((r, n) for r, n in V.anchors_on(sig, ref) if _supply_pin(V, r, n)), key=lambda x: _rank(V, x[0]))
        if fed:
            r, n = fed[0]
            return _role(V, ref, "supply-filter", sig, r, basis=f"from {rail} into the supply pin {V.pin_name(r, n) or n} of {r}")
    if ground:
        st = _named(V, sig, SET_PIN, ref)
        if st:
            return _role(V, ref, "setting", sig, st[0], basis=f"from {st[0]} {st[2]} to ground")
    strap = _named(V, sig, STRAP_PIN, ref)
    if strap and (val is None or val >= PULL_MIN_OHMS) and not V.is_mcu(strap[0]):
        return _role(V, ref, "strap", sig, strap[0], basis=f"{'down' if ground else 'up'} on {strap[0]} {strap[2]}")
    if val is not None and val < SERIES_MAX_OHMS:
        return _role(V, ref, "series", sig, _drive_anchor(V, ref, sig), basis=f"{val:g} ohm from {sig} to {to}")
    if opposite:
        return _role(V, ref, "divider", sig, _drive_anchor(V, ref, sig),
                     basis=f"{'lower' if ground else 'upper'} leg, with {opposite[0][0]}")
    q = sorted({r for r, _ in V.anchors_on(sig, ref) if V.parts[r].kind == "transistor"}, key=_natural)
    of = q[0] if len(q) == 1 else _drive_anchor(V, ref, sig)
    return _role(V, ref, "pull-down" if ground else "pull-up", sig, of, basis=f"from {sig} to {to}")


def capacitor_role(V: BoardView, ref: str) -> dict | None:
    p = V.parts[ref]
    (n1, a), (n2, b) = sorted(p.pins.items())
    if a is None or b is None or a == b:
        return None
    ga, gb, ra, rb = V.ground(a), V.ground(b), V.rail(a), V.rail(b)
    if ga and not gb:
        a, b, ga, gb, ra, rb = b, a, gb, ga, rb, ra
    if ga and gb:
        return None
    match = _matching(V, ref)
    if match:
        return match
    if gb and ra:
        return _decoupling(V, ref, a)
    if gb:
        return _signal_cap(V, ref, a)
    boot = _named(V, a, BOOT_PIN, ref) or _named(V, b, BOOT_PIN, ref)
    sw = _named(V, a, SWITCH_PIN, ref) or _named(V, b, SWITCH_PIN, ref)
    if boot and sw and boot[0] == sw[0]:
        return _role(V, ref, "bootstrap", a, boot[0], basis=f"between {boot[2]} and {sw[2]} of {boot[0]}",
                     noun="bootstrap capacitor")
    if not (ra or rb):
        both = _both_on_one_anchor(V, ref, a, b, hop=True)
        if both and not V.is_mcu(both[0]) and V.parts[both[0]].kind == "ic":
            return _role(V, ref, "feedback", a, both[0], basis=f"across two pins of {both[0]}")
        da, db = _drive_anchor(V, ref, a), _drive_anchor(V, ref, b)
        if da and db and da != db:
            return _role(V, ref, "ac-coupling", b, db, basis=f"in series between {a} and {b}")
    return None


def _decoupling(V: BoardView, ref: str, rail: str) -> dict:
    sheet = V.parts[ref].sheet
    pins = [(r, n) for r, n in V.anchors_on(rail, ref) if V.parts[r].kind in ("ic", "transistor", "connector")]
    same = [(r, n) for r, n in pins if V.parts[r].sheet == sheet]
    supply_same = [(r, n) for r, n in same if V.parts[r].kind != "connector" and _supply_pin(V, r, n)]
    of = None
    if same and V.centre(ref):
        of = _nearest(V, ref, [r for r, _ in same])
    if not of and supply_same:
        of = _nearest(V, ref, [r for r, _ in supply_same]) if len({r for r, _ in supply_same}) > 1 else supply_same[0][0]
    if not of and len({r for r, _ in same}) == 1:
        of = same[0][0]
    if not of and not same:
        cross = sorted({r for r, n in pins if V.parts[r].kind != "connector" and _supply_pin(V, r, n)}, key=_natural)
        of = cross[0] if len(cross) == 1 else None
    f = farads(V.parts[ref].value)
    sourced = bool(of) and any(_source_pin(V, r, n) for r, n in pins if r == of)
    if sourced or (f is not None and f >= BULK_MIN_FARADS):
        why = f"on the output of {of}" if sourced else f"{V.parts[ref].value} from {rail} to ground"
        return _role(V, ref, "bulk", rail, of, basis=why)
    where = f", nearest {of} on its sheet" if of and len({r for r, _ in same}) > 1 else ""
    return _role(V, ref, "decoupling", rail, of, basis=f"from {rail} to ground{where}")


def _signal_cap(V: BoardView, ref: str, sig: str) -> dict | None:
    xt = _kind_on(V, sig, {"crystal"}, ref)
    if xt:
        return _role(V, ref, "load-cap", sig, xt[0], basis=f"from a pin of {xt[0]} to ground")
    for rx, kind, noun in ((SS_PIN, "soft-start", None), (COMP_PIN, "compensation", None),
                           (BYPASS_PIN, "decoupling", None), (RESET_PIN, "reset", None),
                           (TIMING_PIN, "timing", None), (FB_PIN, "feedback", None)):
        hit = _named(V, sig, rx, ref)
        if hit:
            return _role(V, ref, kind, sig, hit[0], basis=f"from {hit[0]} {hit[2]} to ground", noun=noun)
    therm = _kind_on(V, sig, {"thermistor"}, ref)
    if therm:
        return _role(V, ref, "filter", sig, therm[0], basis=f"to ground on the divider of {therm[0]}")
    series = [o for o in _resistors_on(V, sig, ref) if o[2] and V.signal(o[2])]
    across = sorted((a for a, _ in _across_series(V, sig, ref) if not V.is_mcu(a)), key=lambda a: _rank(V, a))
    direct = _drive_anchor(V, ref, sig)
    of = direct if direct and not V.is_mcu(direct) else (across[0] if across else direct)
    if series:
        return _role(V, ref, "filter", sig, of, basis=f"to ground after the series resistor {series[0][0]}")
    if of:
        return _role(V, ref, "filter", sig, of, basis=f"from {sig} to ground")
    return None


def _matching(V: BoardView, ref: str) -> dict | None:
    if V.parts[ref].kind not in ("capacitor", "inductor", "ferrite"):
        return None
    start = [n for n in V.parts[ref].pins.values() if V.signal(n)]
    seen = set(start)
    frontier = list(start)
    for _ in range(MATCH_HOPS):
        nxt = []
        for net in frontier:
            ant = _kind_on(V, net, {"antenna"}, ref)
            if ant:
                net0 = net if net in start else start[0]
                return _role(V, ref, "matching", net0, ant[0], basis=f"on the RF path to {ant[0]}")
            for r, n in V.on_net(net, ref):
                if V.parts[r].kind in ("capacitor", "inductor", "ferrite") and len(V.parts[r].pins) == 2:
                    o = _other_net(V, r, n)
                    if o and V.signal(o) and o not in seen:
                        seen.add(o)
                        nxt.append(o)
        frontier = nxt
    return None


def inductor_role(V: BoardView, ref: str) -> dict | None:
    nets = list(V.parts[ref].pins.values())
    if len(nets) != 2 or None in nets or nets[0] == nets[1]:
        return None
    a, b = nets
    if V.ground(a) and V.ground(b):
        return _role(V, ref, "jumper", a, basis=f"joins grounds {a} and {b}")
    match = _matching(V, ref)
    if match:
        return match
    sw_a, sw_b = _named(V, a, SWITCH_PIN, ref), _named(V, b, SWITCH_PIN, ref)
    sw = sw_a or sw_b
    if sw:
        return _role(V, ref, "power-inductor", a if sw_a else b, sw[0], basis=f"in series from the switch pin {sw[2]} of {sw[0]}")
    one = _both_on_one_anchor(V, ref, a, b)
    if one and V.parts[one[0]].kind == "ic" and (V.signal(a) or V.signal(b)):
        return _role(V, ref, "power-inductor", a, one[0], basis=f"between two pins of {one[0]}")
    if V.rail(a) or V.rail(b):
        rail = a if V.rail(a) else b
        other = b if rail == a else a
        conn = _connector_side(V, ref)
        return _role(V, ref, "supply-filter", other, conn or _drive_anchor(V, ref, other),
                     basis=f"in series between {rail} and {other}")
    if V.signal(a) and V.signal(b):
        pick = _series_pick(V, [(net, r, n) for net in (a, b) for r, n in V.anchors_on(net, ref)])
        return _role(V, ref, "series", pick[0] if pick else b, pick[1] if pick else None,
                     basis=f"in series between {a} and {b}", noun="series inductor")
    return None


def _connector_side(V: BoardView, ref: str) -> str | None:
    for num, net in sorted(V.parts[ref].pins.items()):
        if any(V.parts[r].kind in ("ic", "transistor") for r, _ in V.anchors_on(net, ref)):
            continue
        direct = sorted({r for r, _ in V.anchors_on(net, ref) if V.parts[r].kind == "connector"}, key=_natural)
        if direct:
            return direct[0]
        for r, n in V.on_net(net, ref):
            if V.parts[r].kind in ("fuse", "ferrite", "inductor", "resistor") and len(V.parts[r].pins) == 2:
                c = sorted({x for x, _ in V.anchors_on(_other_net(V, r, n), r) if V.parts[x].kind == "connector"}, key=_natural)
                if c:
                    return c[0]
    return None


def diode_role(V: BoardView, ref: str) -> dict | None:
    p = V.parts[ref]
    nets = [n for n in p.pins.values() if n]
    sig = sorted({n for n in nets if V.signal(n)}, key=_natural)
    rails = sorted({n for n in nets if V.rail(n)}, key=_natural)
    gnd = any(V.ground(n) for n in nets)
    if p.kind == "tvs":
        on = sig or rails
        if not on:
            return None
        conn = None
        for n in on:
            cs = sorted({r for r, _ in V.anchors_on(n, ref) if V.parts[r].kind == "connector"}, key=_natural)
            if cs:
                conn = cs[0]
                break
        return _role(V, ref, "esd", on[0], conn or _drive_anchor(V, ref, on[0]),
                     basis="suppressor from " + ", ".join(on[:3]) + " to ground")
    if len(p.pins) == 2 and len(rails) == 2:
        return _role(V, ref, "protection", rails[1], basis=f"between rails {rails[0]} and {rails[1]}", noun="power-path diode")
    if len(p.pins) == 2 and rails and sig and not gnd:
        s = sig[0]
        q = sorted({r for r, _ in V.anchors_on(s, ref) if V.parts[r].kind in ("transistor", "connector")}, key=_natural)
        if q or _kind_on(V, s, {"inductor"}, ref):
            return _role(V, ref, "protection", s, q[0] if q else None, basis=f"from {s} back to {rails[0]}", noun="flyback diode")
    return None


def led_role(V: BoardView, ref: str) -> dict | None:
    p = V.parts[ref]
    sig = [n for n in p.pins.values() if n and V.signal(n)]
    for net in sig:
        direct = sorted({r for r, _ in V.anchors_on(net, ref)}, key=lambda r: (V.is_mcu(r), _rank(V, r)))
        if direct:
            return _role(V, ref, "indicator", net, direct[0], basis=f"driven on {net}")
        for r, n, onet in _resistors_on(V, net, ref):
            if onet and V.signal(onet):
                far = sorted({x for x, _ in V.anchors_on(onet, r)}, key=lambda x: (V.is_mcu(x), _rank(V, x)))
                if far:
                    return _role(V, ref, "indicator", onet, far[0], basis=f"driven on {onet} through {r}")
    return _role(V, ref, "indicator", sig[0], basis="no driver found") if sig else None


def other_role(V: BoardView, ref: str) -> dict | None:
    p = V.parts[ref]
    nets = [n for n in p.pins.values() if n]
    if p.kind == "testpoint":
        return _role(V, ref, "test-point", nets[0], basis="single-pin part on the net") if nets else None
    if p.kind == "fuse" and nets:
        rails = [n for n in nets if V.rail(n)]
        return _role(V, ref, "protection", (rails or nets)[0], _connector_side(V, ref),
                     basis="fuse in series with " + ", ".join(nets), noun="fuse")
    if p.kind == "nettie" and len(nets) >= 2:
        return _role(V, ref, "jumper", nets[0], basis=f"net tie joining {', '.join(nets)}")
    return None


def anchor_role(V: BoardView, ref: str) -> dict | None:
    p = V.parts[ref]
    if p.kind not in ("crystal", "thermistor", "switch"):
        return None
    sig = sorted({n for n in p.pins.values() if n and V.signal(n)}, key=_natural)
    if not sig:
        return None
    if p.kind == "switch":
        to = next((n for n in p.pins.values() if n and (V.ground(n) or V.rail(n))), None)
        return _role(V, ref, "button", sig[0], basis=f"switches {sig[0]} to {to}" if to else f"switch on {sig[0]}")
    ics = sorted({(r, n, net) for net in sig for r, n in V.anchors_on(net, ref) if V.parts[r].kind == "ic"},
                 key=lambda x: (_rank(V, x[0]), _natural(x[2])))
    if not ics:
        return None
    r, n, net = ics[0]
    kind = "clock" if p.kind == "crystal" else "temperature-sense"
    return _role(V, ref, kind, net, r, basis=f"on {r} {V.pin_name(r, n) or n}")


def part_role(V: BoardView, ref: str) -> dict | None:
    p = V.parts[ref]
    k = p.kind
    if k in ANCHOR:
        return anchor_role(V, ref)
    if k == "resistor" and len(p.pins) == 2:
        return resistor_role(V, ref)
    if k == "capacitor" and len(p.pins) == 2:
        return capacitor_role(V, ref)
    if k in ("inductor", "ferrite"):
        return inductor_role(V, ref)
    if k in ("diode", "tvs"):
        return diode_role(V, ref)
    if k == "led":
        return led_role(V, ref)
    return other_role(V, ref)


def board_roles(V: BoardView) -> dict[str, dict]:
    out = {}
    for ref in sorted(V.parts, key=_natural):
        r = part_role(V, ref)
        if r is not None:
            out[ref] = r
    return out


def _natural(s: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s or "")]


def unknown(V: BoardView, roles: dict[str, dict]) -> list[str]:
    return sorted((r for r, p in V.parts.items() if p.kind not in ANCHOR and r not in roles), key=_natural)


def counts(V: BoardView, roles: dict[str, dict]) -> dict[str, Any]:
    small = [r for r, p in V.parts.items() if p.kind not in ANCHOR]
    c = collections.Counter(r["kind"] for r in roles.values())
    return {"small": len(small), "roled": len(roles), "unknown": len(small) - len(roles), "by_kind": dict(sorted(c.items()))}


def document(V: BoardView, roles: dict[str, dict], netlist: Path) -> dict:
    return {"schema": 1, "board": V.label, "revision": None,
            "source": {"netlist_sha256": sha256_file(netlist), "rules": RULES_VERSION},
            "roles": {ref: roles[ref] for ref in sorted(roles, key=_natural)}}


def roles_path(ad: Path, label: str) -> Path:
    from embarch_atlas import boardfiles
    return boardfiles.file(ad, label, "roles.json")


def write(ad: Path, V: BoardView, roles: dict[str, dict]) -> Path:
    path = roles_path(ad, V.label)
    write_json(path, document(V, roles, Path(ad) / "boards" / V.label / "netlist.json"))
    return path
