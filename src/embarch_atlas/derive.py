from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import common, prov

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
                    if re.match(r"^hw:[^:]+:D\d+$", oref) and (v.pin_name(other["s"]) or "").upper() in ("A", "ANODE"):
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
        if not re.match(r"^C\d+$", ref) or len(v.comp(hp["s"]).get("pins") or {}) != 2:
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
