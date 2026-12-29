from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import common, prov
from .addresses import CHANNEL

SUPPLY_PIN = re.compile(r"^(VDD\w*|VCC\w*|VIN|VS|VBAT|AVDD|DVDD|VDDIO|IN|\+)$", re.I)
OUTPUT_PIN = re.compile(r"^(VOUT\w*|OUT|SYS|VO|VREG)$", re.I)
ENABLE_PIN = re.compile(r"^(EN|ENABLE|CE|SHDN#?|nSHDN|EN\d)$", re.I)
SWITCH_NODE = re.compile(r"^(SW|LX)\d*$", re.I)
EVENT_PIN = re.compile(r"^(INT\d*|nINT|IRQ|ALRT|ALERT|DRDY|INTB?)$", re.I)
INTERRUPT_PROPS = re.compile(r"(^|-)(int\d*|irq|alert|drdy|interrupt)s?-gpios$")
GROUND = re.compile(r"^(A|D|P|S|C)?GND\w*$|^VSS\w*$|^0V$", re.I)


class View:
    def __init__(self, b, ad: Path, atlas: Path):
        self.b, self.ad, self.atlas = b, ad, atlas
        self.by_sp: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.by_op: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for c in b.claims.values():
            self.by_sp[(c["s"], c["p"])].append(c)
            if c["o"]:
                self.by_op[(c["o"], c["p"])].append(c)
        self.nl = {}
        for p in sorted(ad.glob("boards/*/netlist.json")):
            try:
                self.nl[p.parent.name] = common.read_json(p)
            except (OSError, ValueError):
                pass

    def objs(self, s: str, p: str) -> list[dict]:
        return self.by_sp.get((s, p), [])

    def subs(self, o: str, p: str) -> list[dict]:
        return self.by_op.get((o, p), [])

    def pin_name(self, pad: str) -> str | None:
        _, board, rest = pad.split(":", 2)
        ref, _, num = rest.rpartition("-")
        return (((self.nl.get(board) or {}).get("components") or {}).get(ref, {}).get("pins") or {}).get(num, {}).get("name")

    def comp(self, hw: str) -> dict:
        _, board, ref = hw.split(":", 2)
        return ((self.nl.get(board) or {}).get("components") or {}).get(ref) or {}


def _weak(*cs: dict) -> str:
    return prov.weakest(*(c["prov"] for c in cs if c)) or "deterministic"


def _label(c: dict) -> str:
    x = c.get("extra") or {}
    for k in ("label", "record_prov"):
        if x.get(k) in prov.LABEL_RANK:
            return x[k]
    return c["prov"]


def _add(b, s, p, o, premises: list[dict], v: Any = None, status: str = "confirmed", extra: dict | None = None):
    label = prov.weakest_label(*(_label(c) for c in premises if c)) or "deterministic"
    return b.add(s, p, o, v=v, prov=_weak(*premises), status=status, src={"kind": "derivation", "path": f"derive.{p}"},
                 premises=[c["id"] for c in premises], extra={**(extra or {}), "label": label})


def net_mates(v: View) -> dict[str, list[tuple[str, list[dict]]]]:
    out: dict[str, list[tuple[str, list[dict]]]] = defaultdict(list)
    for c in [c for cs in v.by_sp.values() for c in cs if c["p"] == "mates" and c["s"].startswith("pad:")]:
        na = v.objs(c["s"], "on-net")
        nb = v.objs(c["o"], "on-net")
        for x in na:
            for y in nb:
                out[x["o"]].append((y["o"], [c, x, y]))
                out[y["o"]].append((x["o"], [c, y, x]))
    return out


def same_net(v: View, mates: dict, net: str) -> list[tuple[str, list[dict]]]:
    seen, out, todo = {net}, [(net, [])], [(net, [])]
    while todo:
        n, path = todo.pop()
        for m, prem in mates.get(n, []):
            if m not in seen:
                seen.add(m)
                out.append((m, path + prem))
                todo.append((m, path + prem))
    return out


def run(b, ad: Path, atlas: Path) -> None:
    v = View(b, ad, atlas)
    mates = net_mates(v)
    for net, others in sorted(mates.items()):
        for other, prem in others:
            if net.split(":")[1] != other.split(":")[1]:
                _add(b, net, "mates", other, prem[:1])
    pads_by_net: dict[str, list[dict]] = defaultdict(list)
    for (s, p), cs in v.by_sp.items():
        if p == "on-net" and s.startswith("pad:"):
            for c in cs:
                pads_by_net[c["o"]].append(c)
    hwpins = [c for (s, p), cs in v.by_sp.items() if p == "has-pin" and s.startswith("hw:") for c in cs if c["o"].startswith("pad:")]
    regulated: dict[str, list[tuple[str, list[dict]]]] = defaultdict(list)
    for hp in hwpins:
        name = v.pin_name(hp["o"]) or ""
        for on in v.objs(hp["o"], "on-net"):
            if OUTPUT_PIN.match(name) and not GROUND.match(on["o"].split(":")[-1]):
                cid = _add(b, hp["s"], "regulates", on["o"], [hp, on])
                regulated[on["o"]].append((hp["s"], [hp, on]))
                if len(v.comp(hp["s"]).get("pins") or {}) <= 6 and any(
                        ENABLE_PIN.match(v.pin_name(x["o"]) or "") for x in v.objs(hp["s"], "has-pin")):
                    _add(b, hp["s"], "switches", on["o"], [hp, on])
            if SWITCH_NODE.match(name):
                for other in pads_by_net.get(on["o"], []):
                    oref = other["s"].rsplit("-", 1)[0].replace("pad:", "hw:", 1)
                    if re.match(r"^hw:[^:]+:D\d+" + CHANNEL + "$", oref) and (v.pin_name(other["s"]) or "").upper() in ("A", "ANODE"):
                        for k in v.objs(oref, "has-pin"):
                            if (v.pin_name(k["o"]) or "").upper() in ("K", "CATHODE"):
                                for kon in v.objs(k["o"], "on-net"):
                                    _add(b, hp["s"], "regulates", kon["o"], [hp, on, other, k, kon])
                                    regulated[kon["o"]].append((hp["s"], [hp, on, other, k, kon]))
            if ENABLE_PIN.match(name):
                _add(b, on["o"], "enables", hp["s"], [hp, on])
                for pc in v.subs(on["o"], "on-net"):
                    if pc["s"].startswith("pin:"):
                        _add(b, pc["s"], "enables", hp["s"], [hp, on, pc])
                        users = [u for u in v.subs(pc["s"], "uses-pin") if not INTERRUPT_PROPS.search(u["s"].split("#")[-1])]
                        if users:
                            _add(b, pc["s"], "drives", on["o"], [pc, *users])
    for net, regs in sorted(regulated.items()):
        for eq, prem_m in same_net(v, mates, net):
            for pc in pads_by_net.get(eq, []):
                name = v.pin_name(pc["s"]) or ""
                hw = pc["s"].rsplit("-", 1)[0].replace("pad:", "hw:", 1)
                if hw in {r for r, _ in regs}:
                    continue
                if SUPPLY_PIN.match(name) or (name.upper() in ("A", "ANODE") and hw.split(":")[-1].startswith("D")):
                    for reg_hw, prem in regs:
                        _add(b, net, "powers", hw, prem + prem_m + [pc])
                        _add(b, net, "powers", pc["s"], prem + prem_m + [pc])
    for hp in hwpins:
        ref = hp["s"].split(":")[-1]
        if not re.match(r"^C\d+" + CHANNEL + "$", ref) or len(v.comp(hp["s"]).get("pins") or {}) != 2:
            continue
        nets = [on for x in v.objs(hp["s"], "has-pin") for on in v.objs(x["o"], "on-net")]
        if len(nets) == 2 and sum(1 for n in nets if GROUND.match(n["o"].split(":")[-1])) == 1:
            rail = next(n for n in nets if not GROUND.match(n["o"].split(":")[-1]))
            _add(b, hp["s"], "decouples", rail["o"], [hp, rail], v=v.comp(hp["s"]).get("value"))
    ports_ok = edge_ports(atlas)
    for hp in hwpins:
        name = v.pin_name(hp["o"]) or ""
        if not EVENT_PIN.match(name):
            continue
        for on in v.objs(hp["o"], "on-net"):
            for eq, prem_m in same_net(v, mates, on["o"]):
                for pc in v.subs(eq, "on-net"):
                    if not pc["s"].startswith("pin:"):
                        continue
                    port = pc["s"][4:].split(".")[0]
                    if ports_ok is not None and port not in ports_ok:
                        b.gaps.append(f"{hp['s']} {name} reaches {pc['s']}, whose port has no edge interrupt: no interrupts claim")
                        continue
                    _add(b, hp["s"], "interrupts", pc["s"], [hp, on, *prem_m, pc], v=name)
    derive_dt(b, v, atlas)
    mcu = None
    try:
        key = (common.read_json(atlas / "pins.json").get("mcu") or {}).get("key")
        mcu = f"hw:{key}" if key else None
    except (OSError, ValueError):
        pass
    represents_by_pin(b, v, atlas, mcu)
    derive_straps(b, View(b, ad, atlas), ad)


def edge_ports(atlas: Path) -> set[str] | None:
    try:
        dt = common.read_json(atlas / "dt.json")
    except (OSError, ValueError):
        return None
    if dt.get("pin_decoder") != "nordic":
        return None
    nodes = dt.get("nodes") or {}
    out = set()
    for path, port in (dt.get("gpio_controllers") or {}).items():
        refs = (nodes.get(path) or {}).get("refs") or []
        if any(r.get("prop") == "gpiote-instance" for r in refs):
            out.add(f"P{port}")
    return out


def derive_dt(b, v: View, atlas: Path) -> None:
    try:
        dt = common.read_json(atlas / "dt.json")
    except (OSError, ValueError):
        return
    from .claims import dt_addr
    nodes = dt.get("nodes") or {}
    inuse = {}
    try:
        inuse = common.read_json(atlas / "in_use.json").get("peripherals") or {}
    except (OSError, ValueError):
        pass
    for name, p in sorted(inuse.items()):
        if p.get("node") in nodes and p.get("dt_okay"):
            me = dt_addr(dt, p["node"])
            c = b.add(me, "instance-of", f"periph:{name}", src={"kind": "store", "path": f"atlases/{atlas.name}/in_use.json"})
    pins = {}
    try:
        pins = common.read_json(atlas / "pins.json")
    except (OSError, ValueError):
        pass
    part_docs = pins.get("part_docs") or {}
    doc_part = {}
    for dj in sorted(v.ad.glob("docs/*/doc.json")):
        try:
            d = common.read_json(dj)
        except (OSError, ValueError):
            continue
        if isinstance(d.get("part"), str):
            doc_part[dj.parent.name] = d["part"]
    for bref, docs in sorted(part_docs.items()):
        for d in docs:
            if d in doc_part:
                b.add(f"hw:{bref}", "is-a", f"type:{doc_part[d]}", src={"kind": "store", "path": f"atlases/{atlas.name}/pins.json"})
    mpns = {f"hw:{board}:{ref}": (c.get("mpn") or "") for board, nl in v.nl.items()
            for ref, c in (nl.get("components") or {}).items()}
    for path, n in sorted(nodes.items()):
        me = dt_addr(dt, path)
        for compat in n.get("compats") or []:
            tok = re.sub(r"[^a-z0-9]", "", compat.split(",")[-1].lower())
            if len(tok) < 4:
                continue
            hits = sorted(h for h, m in mpns.items() if re.sub(r"[^a-z0-9]", "", m.lower()).startswith(tok))
            if not hits:
                continue
            for h in hits:
                b.add(me, "represents", h, prov="deterministic" if len(hits) == 1 else "llm-unverified",
                      status="confirmed" if len(hits) == 1 else "proposed",
                      src={"kind": "derivation", "path": "derive.represents"}, extra={"by": "compatible", "compatible": compat})


NOT_A_DEVICE = re.compile(r"^hw:[^:]+:(R|C|L|FB|D|TP|J|SW|Y|BT)\d+$")


def represents_by_pin(b, v: View, atlas: Path, mcu: str | None) -> None:
    try:
        dt = common.read_json(atlas / "dt.json")
    except (OSError, ValueError):
        return
    from .claims import dt_addr
    nodes = dt.get("nodes") or {}
    mates = net_mates(v)
    children: dict[str, dict[int, str]] = defaultdict(dict)
    for path, n in nodes.items():
        if n.get("parent") in nodes and n.get("regs") and isinstance((n["regs"][0] or [None])[0], int):
            children[n["parent"]][n["regs"][0][0]] = path
    for u in dt.get("uses") or []:
        node, pin = u.get("node"), u.get("pin")
        if node not in nodes or not pin or u.get("kind") != "gpio":
            continue
        target = node
        if u.get("prop") == "cs-gpios":
            target = children.get(node, {}).get(int(u.get("index") or 0))
            if not target:
                continue
        uses = v.subs(f"pin:{pin}", "uses-pin")
        prem_u = [c for c in uses if c["s"] == f"{dt_addr(dt, node)}#{u.get('prop')}"]
        hits: dict[str, list[dict]] = {}
        for on in v.objs(f"pin:{pin}", "on-net"):
            for eq, prem_m in same_net(v, mates, on["o"]):
                for pc in v.subs(eq, "on-net"):
                    if not pc["s"].startswith("pad:"):
                        continue
                    hw = pc["s"].rsplit("-", 1)[0].replace("pad:", "hw:", 1)
                    if hw == mcu or NOT_A_DEVICE.match(hw):
                        continue
                    hits.setdefault(hw, [*prem_u, on, *prem_m, pc])
        if len(hits) == 1:
            hw, prem = next(iter(hits.items()))
            _add(b, dt_addr(dt, target), "represents", hw, prem, extra={"by": "pin", "pin": pin, "prop": u.get("prop")})


STRAP_LOW = re.compile(r"^(?:(?:a|d|p|s)?gnd|ground|vss|low|logic\s*(?:low|0)|0|0\s*v|l)$", re.I)
STRAP_SUPPLY = re.compile(r"^(?:VDD\w*|VCC\w*|AVDD|DVDD|VIO)$", re.I)
STRAP_HIGH = re.compile(r"^(?:v[dc]{2}\w*|vio|vs|v\+|supply(?:\s+voltage)?|(?:power\s+)?supply\s+rail|high|logic\s*(?:high|1)|1|h)$", re.I)
STRAP_OPEN = re.compile(r"^(?:float(?:ing)?|(?:left\s+)?open|nc|n\.c\.|unconnected|not\s+connected|no\s+connect(?:ion)?)$", re.I)
STRAP_LEAD = re.compile(r"^\s*(?:=|:|-|is\b|at\b)?\s*(?:tied|connected|pulled(?:\s+(?:up|down))?|strapped|set)?\s*(?:to\b)?\s*", re.I)
STRAP_OHMS = re.compile(r"(\d+(?:\.\d+)?)\s*([kKmM]?)\s*(?:Ω|Ω|ohms?|R)(?![a-z])", re.I)
RESISTOR = re.compile(r"^hw:[^:]+:R\d+\w*" + CHANNEL + "$")


def _names(pin: str) -> set[str]:
    return {x.strip().upper() for x in re.split(r"[/|]", pin or "") if x.strip()}


def strap_condition(cond: str, pin: str, part_pins: set[str]) -> tuple[str | None, float | None, str | None]:
    text = str(cond or "").strip()
    for name in sorted(_names(pin) | {str(pin or "").upper()}, key=len, reverse=True):
        if name and text.upper().startswith(name):
            text = text[len(name):]
            break
    text = STRAP_LEAD.sub("", text, count=1).strip()
    want = None
    m = STRAP_OHMS.search(text)
    if m:
        want = float(m[1]) * {"k": 1e3, "K": 1e3, "M": 1e6, "m": 1e-3, "": 1}[m[2]]
        text = re.sub(r"^\s*(?:to|through|via)?\s*", "", (text[:m.start()] + text[m.end():]).strip(" ,;")).strip()
        text = STRAP_LEAD.sub("", text, count=1).strip()
    text = text.strip(" .;,()")
    if STRAP_OPEN.match(text):
        return "open", want, None
    if text.upper() in part_pins:
        return ("high" if STRAP_HIGH.match(text) else "low" if STRAP_LOW.match(text) else None), want, text.upper()
    if STRAP_LOW.match(text):
        return "low", want, None
    if STRAP_HIGH.match(text):
        return "high", want, None
    return None, want, None


def _rail(v: View, net: str, pads_by_net: dict) -> dict | None:
    for c in v.subs(net, "regulates"):
        return c
    for c in v.objs(net, "powers"):
        return c
    for pc in pads_by_net.get(net, []):
        if STRAP_SUPPLY.match(v.pin_name(pc["s"]) or "") and not GROUND.match(net.split(":")[-1]):
            return pc
    return None


def _level(v: View, mates: dict, net: str, pads_by_net: dict) -> tuple[str, str, list[dict]] | None:
    for eq, prem in same_net(v, mates, net):
        if GROUND.match(eq.split(":")[-1]):
            return "low", eq, prem
        rail = _rail(v, eq, pads_by_net)
        if rail:
            return "high", eq, prem + [rail]
    return None


def strap_tie(v: View, mates: dict, net: str, pad: str, pads_by_net: dict) -> dict:
    direct = _level(v, mates, net, pads_by_net)
    eqs = same_net(v, mates, net)
    mcu = sorted({c["s"] for eq, _ in eqs for c in v.subs(eq, "on-net") if c["s"].startswith("pin:")})
    if direct:
        lvl, to, prem = direct
        return {"tie": "tied", "level": lvl, "to": to, "via": None, "prem": prem, "mcu": mcu}
    pulls = []
    for eq, prem_m in eqs:
        for c in v.subs(eq, "connects"):
            if not RESISTOR.match(c["s"]) or v.comp(c["s"]).get("dni"):
                continue
            for other in v.objs(c["s"], "connects"):
                if other["o"] == eq:
                    continue
                far = _level(v, mates, other["o"], pads_by_net)
                if far:
                    pulls.append((far[0], far[1], c["s"], prem_m + [c, other] + far[2]))
    levels = {p[0] for p in pulls}
    if len(levels) == 1:
        lvl, to, via, prem = pulls[0]
        return {"tie": "pulled", "level": lvl, "to": to, "via": via, "prem": prem, "mcu": mcu,
                "value": v.comp(via).get("value")}
    if len(levels) > 1:
        return {"tie": None, "why": "pulled both up and down (" + ", ".join(sorted({p[2][3:] for p in pulls})) + ")", "mcu": mcu}
    others = [c for eq, _ in eqs for c in v.subs(eq, "on-net") if c["s"] != pad]
    if not others:
        return {"tie": "open", "level": "open", "to": net, "via": None, "prem": [], "mcu": mcu}
    if mcu:
        return {"tie": None, "why": f"driven by {', '.join(mcu)} with no pull to a rail or ground", "mcu": mcu}
    return {"tie": None, "why": "no rail, ground or single pull resistor on the net", "mcu": mcu}


def _strap_records(ad: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for dj in sorted(ad.glob("docs/*/doc.json")):
        try:
            doc = common.read_json(dj)
        except (OSError, ValueError):
            continue
        part = doc.get("part")
        parts = [part] if isinstance(part, str) else list(doc.get("parts") or [])
        for rf in sorted((dj.parent / "records").glob("*.jsonl")):
            try:
                lines = rf.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for ln in lines:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("kind") == "strap" and r.get("id") and r.get("pin"):
                    for p in parts or [dj.parent.name.split("@")[0]]:
                        out[f"type:{p}"].append(r)
    return out


def _resistance(value: Any) -> float | None:
    from .join import ohms
    return ohms(str(value)) if value else None


def derive_straps(b, v: View, ad: Path) -> None:
    recs = _strap_records(ad)
    if not recs:
        return
    mates = net_mates(v)
    pads_by_net: dict[str, list[dict]] = defaultdict(list)
    for (s, p), cs in v.by_sp.items():
        if p == "on-net" and s.startswith("pad:"):
            for c in cs:
                pads_by_net[c["o"]].append(c)
    for (hw, p), isa in sorted(v.by_sp.items()):
        if p != "is-a" or not hw.startswith("hw:"):
            continue
        for t in isa:
            rows = recs.get(t["o"]) or []
            if not rows:
                continue
            hps = v.objs(hw, "has-pin")
            part_pins = {n for hp in hps for n in _names(v.pin_name(hp["o"]) or "")}
            for pin in sorted({r["pin"] for r in rows}):
                for hp in hps:
                    if not (_names(v.pin_name(hp["o"]) or "") & _names(pin)):
                        continue
                    for on in v.objs(hp["o"], "on-net"):
                        tie = strap_tie(v, mates, on["o"], hp["o"], pads_by_net)
                        if not tie["tie"]:
                            b.gaps.append(f"{hp['o']} {pin}: strap not resolved, {tie['why']}")
                            continue
                        hits = []
                        for r in [x for x in rows if x["pin"] == pin]:
                            lvl, want, named = strap_condition(r.get("condition"), pin, part_pins)
                            if named:
                                npads = [x["o"] for x in hps if named in _names(v.pin_name(x["o"]) or "")]
                                nnets = {n for x in npads for c in v.objs(x, "on-net") for n, _ in same_net(v, mates, c["o"])}
                                if npads and tie["to"] not in nnets and on["o"] not in nnets:
                                    continue
                                if not npads and lvl != tie["level"]:
                                    continue
                            elif lvl != tie["level"]:
                                continue
                            if want is not None:
                                got = _resistance(tie.get("value"))
                                if tie["tie"] != "pulled" or got is None or abs(got - want) > 0.02 * max(want, 1e-3):
                                    continue
                            hits.append(r)
                        values = sorted({str(r.get("value")) for r in hits})
                        if len(values) != 1:
                            b.gaps.append(f"{hp['o']} {pin}: {tie['tie']} {tie['level']} matches "
                                          f"{'no' if not values else 'several'} strap conditions of {t['o']}")
                            continue
                        r = hits[0]
                        doc = [c for c in v.objs(f"fact:{r['id']}", "documents") if c["o"] == t["o"]]
                        _add(b, hp["o"], "selects", f"fact:{r['id']}", [hp, on, *tie["prem"], *doc, t], v=r.get("value"),
                             extra={"by": "strap", "pin": pin, "condition": r.get("condition"), "net": on["o"], "tie": tie["tie"],
                                    "level": tie["level"], "to": tie["to"], "via": tie["via"], "via_value": tie.get("value"),
                                    "driven_by": tie["mcu"] or None})
