from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import claims, common, ontology, prov
from .addresses import CHANNEL

SUPPLY = re.compile(r"^(VDD\w*|VCC\w*|VIN|VS|VBAT|AVDD|DVDD|VDDIO|\+)$", re.I)
EVENT = re.compile(r"^(INT\d*|nINT|IRQ|ALRT|ALERT|DRDY|INTB?)$", re.I)
TP = re.compile(r"^hw:[^:]+:TP\d+" + CHANNEL + "$")
GROUND = re.compile(r"^net:[^:]+:((A|D|P|S|C)?GND\w*|VSS\w*|0V)$", re.I)
DEFAULT = {"hw": "power", "pad": "signal", "net": "probe", "pin": "signal", "dt": "identity", "dtprop": "config",
           "cfg": "config", "type": "limit", "reg": "register", "periph": "register"}
PAD_NAME = re.compile(r"^(?:([A-Za-z0-9_]+):)?([A-Za-z]+\d+[A-Za-z]?" + CHANNEL + r")-(\w+)$")
SECTION_LINES = 12
SECTIONS_LINES = 24
SECTIONS_MAX = 4


@dataclass
class Result:
    walk: str
    start: str
    lines: list[str] = field(default_factory=list)
    used: list[str] = field(default_factory=list)
    cites: list[str] = field(default_factory=list)
    next: list[str] = field(default_factory=list)

    def cite(self, *addrs: str | None) -> None:
        for a in addrs:
            if a and a not in self.cites:
                self.cites.append(a)

    def use(self, *cids: str | None) -> None:
        for c in cids:
            if c and c not in self.used:
                self.used.append(c)


class Graph:
    def __init__(self, ad: Path, atlas: Path):
        self.ad, self.atlas = Path(ad), Path(atlas)
        self.db = claims.ensure(self.ad, self.atlas)
        self.con = claims.connect(self.db)
        self.nl = {}
        for p in sorted(self.ad.glob("boards/*/netlist.json")):
            try:
                self.nl[p.parent.name] = common.read_json(p)
            except (OSError, ValueError):
                pass
        self._facts: dict[str, str] | None = None

    def close(self) -> None:
        self.con.close()

    def out(self, s: str, p: str) -> list[sqlite3.Row]:
        return list(self.con.execute("SELECT * FROM claims WHERE s = ? AND p = ? ORDER BY o", (s, p)))

    def inn(self, o: str, p: str) -> list[sqlite3.Row]:
        return list(self.con.execute("SELECT * FROM claims WHERE o = ? AND p = ? ORDER BY s", (o, p)))

    def get(self, cid: str) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM claims WHERE id = ?", (cid,)).fetchone()

    def exists(self, addr: str) -> bool:
        return bool(self.con.execute("SELECT 1 FROM claims WHERE s = ? OR o = ? LIMIT 1", (addr, addr)).fetchone())

    def comp(self, hw: str) -> dict:
        _, board, ref = hw.split(":", 2)
        return ((self.nl.get(board) or {}).get("components") or {}).get(ref) or {}

    def pin_name(self, pad: str) -> str:
        if pad.count(":") < 2:
            return pad.partition(":")[2]
        _, board, rest = pad.split(":", 2)
        ref, _, num = rest.rpartition("-")
        return ((((self.nl.get(board) or {}).get("components") or {}).get(ref) or {}).get("pins") or {}).get(num, {}).get("name") or num

    def label(self, hw: str) -> str:
        c = self.comp(hw)
        return " ".join(x for x in (hw[3:], c.get("mpn") or "", c.get("value") or "") if x)

    def same(self, net: str) -> list[tuple[str, list[str]]]:
        seen, out, todo = {net}, [(net, [])], [(net, [])]
        while todo:
            n, via = todo.pop()
            for c in self.out(n, "mates"):
                if c["o"].startswith("net:") and c["o"] not in seen:
                    seen.add(c["o"])
                    out.append((c["o"], via + [c["id"]]))
                    todo.append((c["o"], via + [c["id"]]))
        return out

    def facts(self) -> dict[str, str]:
        if self._facts is None:
            self._facts = {}
            for f in sorted(self.ad.glob("docs/*/facts.txt")):
                for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
                    rid = ln.split(" ", 1)[0]
                    if rid:
                        self._facts[rid] = ln
        return self._facts

    def nets_of(self, hw: str) -> list[tuple[str, str, str]]:
        out = []
        for hp in self.out(hw, "has-pin"):
            for on in self.out(hp["o"], "on-net"):
                out.append((hp["o"], self.pin_name(hp["o"]), on["o"]))
        return out

    def mcu_pins(self, net: str) -> list[sqlite3.Row]:
        return [c for c in self.inn(net, "on-net") if c["s"].startswith("pin:")]

    def dt_users(self, pin: str) -> list[sqlite3.Row]:
        return self.inn(pin, "uses-pin")

    def src_of(self, c: sqlite3.Row) -> str:
        for s in json.loads(c["src"] or "[]"):
            if s.get("kind") in ("file", "tu"):
                return f"{s['path']}:{s['line']}" if s.get("line") else s["path"]
        return ""

    def pads(self, name: str, board: str | None = None) -> list[str]:
        m = PAD_NAME.match(name.strip())
        if not m:
            return []
        b, ref, pin = m.groups()
        out = []
        for bd in [b] if b else ([board] if board else sorted(self.nl)):
            pins = ((((self.nl.get(bd) or {}).get("components") or {}).get(ref)) or {}).get("pins") or {}
            nums = [pin] if pin in pins else [k for k, v in sorted(pins.items()) if str(v.get("name") or "").upper() == pin.upper()]
            out += [f"pad:{bd}:{ref}-{k}" for k in nums if self.exists(f"pad:{bd}:{ref}-{k}")]
        return out

    def resolve(self, name: str, scope: str | None = None) -> list[str]:
        n = name.strip()
        if ":" in n and ontology.class_of(n) and self.exists(n):
            return [n]
        if scope and ":" not in n:
            scoped = self.resolve(f"{scope}:{n}")
            if scoped:
                return scoped
        hits = []
        for board in sorted(self.nl):
            if n in ((self.nl[board].get("components") or {})):
                hits.append(f"hw:{board}:{n}")
            if n in (self.nl[board].get("nets") or {}):
                hits.append(f"net:{board}:{n}")
        if ":" in n:
            b, _, r = n.partition(":")
            if r in ((self.nl.get(b) or {}).get("components") or {}):
                hits.append(f"hw:{b}:{r}")
            if r in ((self.nl.get(b) or {}).get("nets") or {}):
                hits.append(f"net:{b}:{r}")
        for cand in (f"pin:{n}", f"dt:{n.lstrip('&')}", f"cfg:{n.removeprefix('CONFIG_')}", f"type:{n}", f"periph:{n.upper()}"):
            if self.exists(cand):
                hits.append(cand)
        if not hits:
            hits = self.pads(n, scope)
        if not hits:
            up = n.upper()
            for board in sorted(self.nl):
                for ref, c in (self.nl[board].get("components") or {}).items():
                    if c.get("mpn") and up and c["mpn"].upper().startswith(up):
                        hits.append(f"hw:{board}:{ref}")
            m = re.match(r"^([\w-]+)\.(\w+)$", n)
            if m:
                for c in self.con.execute("SELECT DISTINCT o FROM claims WHERE p = 'contains' AND o LIKE ?", (f"reg:%{m.group(2)}",)):
                    if m.group(1).lower() in c["o"].lower():
                        hits.append(c["o"])
        return list(dict.fromkeys(hits))


def _flags(c) -> str:
    return f" {c['v']}" if c["v"] else ""


def power(g: Graph, start: str) -> Result:
    r = Result("power", start)
    hws = [start] if start.startswith("hw:") else [x["s"] for x in g.inn(start, "on-net") if x["s"].startswith("pad:")]
    hws = [h if h.startswith("hw:") else h.rsplit("-", 1)[0].replace("pad:", "hw:", 1) for h in hws]
    for hw in dict.fromkeys(hws):
        fed = g.inn(hw, "powers")
        if not fed:
            supplies = [(pad, name, net) for pad, name, net in g.nets_of(hw) if SUPPLY.match(name) and not GROUND.match(net)]
            for pad, name, net in supplies:
                r.lines.append(f"{hw} {name} ({pad}) on {net}: no regulator found upstream in the netlist")
                r.cite(hw, pad, net)
            if not supplies:
                r.lines.append(f"{hw}: no supply pin found")
            continue
        for pc in fed:
            r.use(pc["id"])
            net = pc["s"]
            eq = [n for n, _ in g.same(net)]
            regs = [c for n in eq for c in g.inn(n, "regulates")]
            for reg in regs:
                r.use(reg["id"])
                sw = " (switch)" if g.out(reg["s"], "switches") else ""
                pads = [(pad, name, n) for pad, name, n in g.nets_of(hw) if n in eq and SUPPLY.match(name)]
                pin_txt = ", ".join(f"{name} ({pad[4:]})" for pad, name, _ in pads) or "supply"
                path = f"{hw} {pin_txt} on {' = '.join(eq)}; regulated by {g.label(reg['s'])}{sw}"
                r.cite(hw, *eq, reg["s"])
                ens = g.inn(reg["s"], "enables")
                en_txt = []
                for e in ens:
                    r.use(e["id"])
                    if e["s"].startswith("pin:"):
                        users = g.dt_users(e["s"])
                        u = "; ".join(f"{x['s']}{_flags(x)} ({g.src_of(x)})" for x in users) or "no devicetree user"
                        en_txt.append(f"{e['s']} <- {u}")
                        r.cite(e["s"], *[x["s"] for x in users])
                        r.use(*[x["id"] for x in users])
                    else:
                        en_txt.append(e["s"])
                        r.cite(e["s"])
                if en_txt:
                    path += "; enabled by " + ", ".join(en_txt)
                upstream = [c for n in g.nets_of(reg["s"]) if SUPPLY.match(n[1]) or n[1].upper() in ("VIN", "IN")
                            for c in [n] if not GROUND.match(n[2])]
                if upstream:
                    path += "; its input " + ", ".join(f"{name} on {net_}" for _, name, net_ in upstream if net_ not in eq)
                r.lines.append(path)
            caps = sorted({c["s"] for n in eq for c in g.inn(n, "decouples")})
            tps = sorted({x["s"].rsplit("-", 1)[0].replace("pad:", "hw:", 1) for n in eq for x in g.inn(n, "on-net")
                          if TP.match(x["s"].rsplit("-", 1)[0].replace("pad:", "hw:", 1))})
            r.lines.append(f"  rail {' = '.join(eq)}: decoupled by {', '.join(c[3:] for c in caps) or 'none'}; "
                           f"test points {', '.join(t[3:] for t in tps) or 'none'}")
            r.cite(*caps, *tps)
    r.next = [f'trace(from="{start}", via="probe")', f'trace(from="{start}", via="identity")']
    return r


def probe(g: Graph, start: str) -> Result:
    r = Result("probe", start)
    nets = [start] if start.startswith("net:") else [n for _, name, n in g.nets_of(start) if not GROUND.match(n)] \
        if start.startswith("hw:") else [c["o"] for c in g.out(start, "on-net")]
    done: set[str] = set()
    for net in dict.fromkeys(nets):
        if net in done:
            continue
        eq = g.same(net)
        allnets = [n for n, _ in eq]
        done.update(allnets)
        tps, caps, conn = set(), set(), set()
        for n in allnets:
            for x in g.inn(n, "on-net"):
                hw = x["s"].rsplit("-", 1)[0].replace("pad:", "hw:", 1)
                if TP.match(hw):
                    tps.add(hw)
                elif re.match(r"^hw:[^:]+:J\d+" + CHANNEL + "$", hw):
                    conn.add(x["s"])
            caps.update(c["s"] for c in g.inn(n, "decouples"))
        r.lines.append(f"{' = '.join(allnets)}: test points {', '.join(sorted(t[3:] for t in tps)) or 'none'}; "
                       f"capacitor pads {', '.join(sorted(c[3:] for c in caps)) or 'none'}; connector pins "
                       f"{', '.join(sorted(c[4:] for c in conn)) or 'none'}")
        r.cite(*allnets, *sorted(tps), *sorted(caps))
        for _, via in eq:
            r.use(*via)
    r.next = [f'trace(from="{start}", via="power")']
    return r


def signal(g: Graph, start: str) -> Result:
    r = Result("signal", start)
    if start.startswith("pin:"):
        nets = [c["o"] for c in g.out(start, "on-net")]
    elif start.startswith("hw:"):
        nets = [n for _, name, n in g.nets_of(start) if not GROUND.match(n) and not SUPPLY.match(name)]
    elif start.startswith("pad:"):
        nets = [c["o"] for c in g.out(start, "on-net")]
    else:
        nets = [start]
    done: set[str] = set()
    for net in dict.fromkeys(nets):
        if net in done:
            continue
        eq = g.same(net)
        allnets = [n for n, _ in eq]
        done.update(allnets)
        parts = []
        for n in allnets:
            for x in g.inn(n, "on-net"):
                if x["s"].startswith("pad:"):
                    parts.append(f"{x['s'][4:]}/{g.pin_name(x['s'])}")
        mcu = list({p["s"]: p for n in allnets for p in g.mcu_pins(n)}.values())
        line = f"{' = '.join(allnets)}: {', '.join(parts[:12])}"
        for p in mcu:
            users = g.dt_users(p["s"])
            line += f"; MCU {p['s'][4:]}" + ("".join(f" <- {u['s']}{_flags(u)} ({g.src_of(u)})" for u in users) or " (no devicetree user)")
            r.cite(p["s"], *[u["s"] for u in users])
            r.use(p["id"], *[u["id"] for u in users])
        series = [c for n in allnets for c in g.inn(n, "connects")]
        if series:
            line += "; two-pin parts on it " + ", ".join(sorted({f"{c['s'][3:]} {c['v'] or ''}".strip() for c in series}))
        r.lines.append(line)
        r.cite(*allnets)
    r.next = [f'trace(from="{start}", via="interrupt")', f'trace(from="{start}", via="probe")']
    return r


def edge_ports(g: Graph) -> set[str] | None:
    from .derive import edge_ports as ep
    return ep(g.atlas)


def interrupt(g: Graph, start: str) -> Result:
    r = Result("interrupt", start)
    ports = edge_ports(g)
    hws = [start] if start.startswith("hw:") else []
    if start.startswith("dt:"):
        hws = [c["o"] for c in g.out(start.split("#")[0], "represents")]
    for hw in hws:
        found = False
        for pad, name, net in g.nets_of(hw):
            if not EVENT.match(name):
                continue
            found = True
            eq = g.same(net)
            pins = [p for n, _ in eq for p in g.mcu_pins(n)]
            if not pins:
                r.lines.append(f"{hw} {name} ({pad[4:]}) on {' = '.join(n for n, _ in eq)}: reaches no MCU pin")
                continue
            for p in {x["s"]: x for x in pins}.values():
                port = p["s"][4:].split(".")[0]
                cap = "unknown" if ports is None else ("can raise an edge interrupt" if port in ports else
                                                       f"CANNOT raise an edge interrupt (port {port} has no GPIOTE link in the devicetree)")
                users = g.dt_users(p["s"])
                pulls = [c for n, _ in eq for c in g.inn(n, "connects") if re.match(r"^hw:[^:]+:R\d+" + CHANNEL + "$", c["s"])]
                pull_txt = ", ".join(sorted({f"{c['s'][3:]} {c['v'] or ''}".strip() for c in pulls})) or "no resistor on the net"
                u = "; ".join(f"{x['s']}{_flags(x)} ({g.src_of(x)})" for x in users) or "no devicetree user"
                r.lines.append(f"{hw} {name} ({pad[4:]}) -> {' = '.join(n for n, _ in eq)} -> {p['s']}: {cap}; "
                               f"resistors on the net: {pull_txt}; devicetree: {u}")
                r.cite(hw, pad, *[n for n, _ in eq], p["s"], *[x["s"] for x in users])
                r.use(*[x["id"] for x in users], *[c["id"] for c in g.out(hw, "interrupts") if c["o"] == p["s"]])
        if not found:
            r.lines.append(f"{hw}: no interrupt or alert pin by name")
    r.next = [f'trace(from="{start}", via="signal")']
    return r


def _type_of(g: Graph, start: str) -> list[str]:
    if start.startswith("type:"):
        return [start]
    hws = [start] if start.startswith("hw:") else [c["o"] for c in g.out(start.split("#")[0], "represents")]
    return list(dict.fromkeys(c["o"] for h in hws for c in g.out(h, "is-a")))


def limit(g: Graph, start: str) -> Result:
    r = Result("limit", start)
    node = start.split("#")[0]
    if node.startswith("dt:"):
        for c in g.inn(node, "configures"):
            if c["s"].startswith(node + "#"):
                r.lines.append(f"{c['s']} = {json.loads(c['v']) if c['v'] else c['v']} ({g.src_of(c) or 'binding default'})")
                r.cite(c["s"])
                r.use(c["id"])
    for t in _type_of(g, start):
        facts = [c for c in g.inn(t, "documents")]
        lines = [g.facts().get(c["s"][5:]) for c in facts]
        kept = [ln for ln in lines if ln and ("kind=limit" in ln or "kind=timing" in ln)]
        r.lines.append(f"{t} limits ({len(kept)}):")
        r.lines += [f"  {ln}" for ln in kept[:40]]
        r.cite(t)
        r.use(*[c["id"] for c in facts])
    if not r.lines:
        r.lines.append(f"{start}: no fitted part or configured value to compare")
    r.next = [f'trace(from="{start}", via="identity")']
    return r


def register(g: Graph, start: str) -> Result:
    r = Result("register", start)
    node = start.split("#")[0]
    periphs = [start] if start.startswith("periph:") else [c["o"] for c in g.out(node, "instance-of")]
    for p in periphs:
        inst = p.split(":", 1)[1]
        regs = list(g.con.execute("SELECT * FROM claims WHERE p = 'contains' AND o LIKE ?", (f"reg:%.{inst}.%",)))
        r.lines.append(f"{node} is {p}" + (f"; registers: " + ", ".join(sorted({x['o'][4:] for x in regs})) if regs else ""))
        for x in regs:
            for fc in g.inn(x["o"], "documents"):
                ln = g.facts().get(fc["s"][5:])
                if ln:
                    r.lines.append(f"  {ln}")
                    r.use(fc["id"])
            r.use(x["id"])
        r.cite(node, p)
    for t in _type_of(g, start):
        regs = g.out(t, "contains")
        if regs:
            r.lines.append(f"{t} registers:")
            for x in regs:
                for fc in g.inn(x["o"], "documents"):
                    ln = g.facts().get(fc["s"][5:])
                    if ln:
                        r.lines.append(f"  {ln}")
                        r.use(fc["id"])
            r.cite(t)
    on_bus = g.out(node, "on-bus")
    for b in on_bus:
        r.lines.append(f"{node} on {b['o']} at {hex(int(b['v'])) if b['v'] and str(b['v']).isdigit() else b['v']}")
        r.cite(b["o"])
        r.use(b["id"])
        for p in g.out(b["o"], "instance-of"):
            inst = p["o"].split(":", 1)[1]
            r.lines.append(f"  the bus {b['o']} is {p['o']}")
            r.cite(p["o"])
            r.use(p["id"])
            for x in g.con.execute("SELECT * FROM claims WHERE p = 'contains' AND o LIKE ?", (f"reg:%.{inst}.%",)):
                for fc in g.inn(x["o"], "documents"):
                    ln = g.facts().get(fc["s"][5:])
                    if ln:
                        r.lines.append(f"    {ln}")
                        r.use(fc["id"])
    if not r.lines:
        r.lines.append(f"{start}: no peripheral instance or register map found")
    r.next = [f'trace(from="{start}", via="identity")']
    return r


def config(g: Graph, start: str) -> Result:
    r = Result("config", start)
    if start.startswith("cfg:"):
        for c in g.out(start, "configures"):
            r.lines.append(f"{start} = {c['v']} ({g.src_of(c) or 'Kconfig default'})")
            r.use(c["id"])
        for c in g.out(start, "requires"):
            r.lines.append(f"  depends on {c['o']}")
        sym = "CONFIG_" + start[4:]
        users = []
        for rel in _fw_files(g):
            try:
                text = (_fw_root(g) / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for i, ln in enumerate(text.splitlines(), 1):
                if re.search(rf"\b{sym}\b", ln):
                    users.append(f"fw:{rel}:{i}")
        if users:
            r.lines.append(f"  read in {', '.join(users[:8])}")
        r.cite(start)
    else:
        node = start.split("#")[0]
        rows = [c for c in g.inn(node, "configures") if c["s"].startswith(node + "#") and (start == node or c["s"] == start)]
        for c in rows:
            r.lines.append(f"{c['s']} = {json.loads(c['v']) if c['v'] else c['v']} ({g.src_of(c) or 'binding default'})")
            r.use(c["id"])
            r.cite(c["s"])
        for c in g.out(node, "binds"):
            r.lines.append(f"  driver {c['o']}")
    if not r.lines:
        r.lines.append(f"{start}: no configured value")
    r.next = [f'trace(from="{start}", via="code")']
    return r


def _fw_root(g: Graph) -> Path:
    from . import project
    try:
        cfg = project.load_config(g.ad)
    except (FileNotFoundError, OSError, ValueError):
        cfg = {}
    return project.fw_dir(g.ad, cfg)


def _fw_files(g: Graph) -> list[str]:
    from . import usedfiles as UF
    rows = UF.read(g.atlas / UF.FW_FILE)
    return sorted({x["path"] for x in rows if x.get("project") == UF.FW_PROJECT and x.get("role") in ("tu", "header")})


def loads(g: Graph, hw: str, r: Result) -> list[tuple[list[str], list[tuple[str, list[str]]]]]:
    out = []
    for reg in g.out(hw, "regulates"):
        r.use(reg["id"])
        eq = [n for n, _ in g.same(reg["o"])]
        fed: list[tuple[str, list[str]]] = []
        for n in eq:
            for pc in g.out(n, "powers"):
                if pc["o"].startswith("hw:") and pc["o"] != hw and pc["o"] not in [x for x, _ in fed]:
                    r.use(pc["id"])
                    pins = [name for _, name, net in g.nets_of(pc["o"]) if net in eq and SUPPLY.match(name)]
                    fed.append((pc["o"], pins))
        r.cite(*eq, *[x for x, _ in fed])
        out.append((eq, fed))
    return out


def loads_line(g: Graph, hw: str, eq: list[str], fed: list[tuple[str, list[str]]]) -> str:
    verb = "switches" if g.out(hw, "switches") else "regulates"
    return (f"{hw[3:]} {verb} {' = '.join(eq)}: powers "
            + (", ".join(g.label(x) + (f" ({', '.join(pins)})" if pins else "") for x, pins in fed) or "nothing found"))


def timing_lines(g: Graph, hw: str, r: Result, most: int = 3) -> list[str]:
    out = []
    for t in [c["o"] for c in g.out(hw, "is-a")]:
        for c in g.inn(t, "documents"):
            ln = g.facts().get(c["s"][5:])
            if ln and "kind=timing" in ln and len(out) < most:
                out.append(f"{hw[3:]} timing: {ln}")
                r.use(c["id"])
    return out


def init(g: Graph, start: str) -> Result:
    r = Result("init", start)
    node = start.split("#")[0]
    for req in g.out(node, "requires"):
        tgt = req["o"]
        r.lines.append(f"{node} {req['v'] or 'requires'} -> {tgt}")
        r.use(req["id"])
        r.cite(tgt)
        for c in g.inn(tgt, "configures"):
            if c["s"].startswith(tgt + "#"):
                r.lines.append(f"  {c['s']} = {json.loads(c['v']) if c['v'] else c['v']} ({g.src_of(c) or 'binding default'})")
        for prop_c in g.con.execute("SELECT * FROM claims WHERE p = 'uses-pin' AND s LIKE ?", (f"{tgt}#%",)):
            r.lines.append(f"  {prop_c['s']} -> {prop_c['o']}{_flags(prop_c)} ({g.src_of(prop_c)})")
            r.cite(prop_c["o"])
        for hw in [c["o"] for c in g.out(tgt, "represents")]:
            r.lines.append(f"  {tgt} is {g.label(hw)}")
    for t in _type_of(g, node):
        for c in g.inn(t, "documents"):
            ln = g.facts().get(c["s"][5:])
            if ln and "kind=timing" in ln:
                r.lines.append(f"  {t} timing: {ln}")
                r.use(c["id"])
    own = [node] if node.startswith("hw:") else [c["o"] for c in g.out(node, "represents")]
    for hw in own:
        for eq, fed in loads(g, hw, r):
            r.lines.append("  " + loads_line(g, hw, eq, fed))
            for x, _ in fed:
                r.lines += [f"    {ln}" for ln in timing_lines(g, x, r)]
    if not r.lines:
        r.lines.append(f"{start}: requires nothing the devicetree names")
    r.next = [f'trace(from="{start}", via="power")']
    return r


def identity(g: Graph, start: str) -> Result:
    r = Result("identity", start)
    node = start.split("#")[0]
    if start.startswith("type:"):
        hws = [c["s"] for c in g.inn(start, "is-a")]
    else:
        hws = [start] if start.startswith("hw:") else [c["o"] for c in g.out(node, "represents")]
    nodes = [node] if node.startswith("dt:") else [c["s"] for h in hws for c in g.inn(h, "represents")]
    for n in nodes:
        for b in g.out(n, "on-bus"):
            addr = hex(int(b["v"])) if b["v"] and str(b["v"]).isdigit() else b["v"]
            r.lines.append(f"{n} on {b['o']} at {addr}")
            r.cite(n, b["o"])
            r.use(b["id"])
    addrs = {}
    for n in nodes:
        for b in g.out(n, "on-bus"):
            if b["v"] and str(b["v"]).isdigit():
                addrs[n] = int(b["v"])
    for hw in hws:
        types = [c["o"] for c in g.out(hw, "is-a")]
        r.lines.append(f"{n if nodes else start} represents {g.label(hw)}" + (f", a {', '.join(types)}" if types else ""))
        r.cite(hw, *types)
        r.use(*[c["id"] for c in g.inn(hw, "represents")], *[c["id"] for c in g.out(hw, "is-a")])
        for eq, fed in loads(g, hw, r):
            r.lines.append("  " + loads_line(g, hw, eq, fed))
        picked = {}
        for hp in g.out(hw, "has-pin"):
            for c in g.out(hp["o"], "selects"):
                picked[c["o"][5:]] = c
                r.lines.append("  " + strap_line(g, hp["o"], c, addrs))
                r.use(c["id"])
                x = json.loads(c["extra"] or "{}")
                r.cite(hp["o"], x.get("net"), x.get("to"), x.get("via"))
        for t in types:
            for c in g.inn(t, "documents"):
                ln = g.facts().get(c["s"][5:])
                if ln and "kind=strap" in ln:
                    m = re.search(r"pin=([^;]+);", ln)
                    strap_pin = m.group(1).strip() if m else ""
                    nets = [net for _, name, net in g.nets_of(hw) if strap_pin and name == strap_pin]
                    mark = "  [selected on this board]" if c["s"][5:] in picked else ""
                    if not picked and strap_pin:
                        mark = "  [no selection derived: the netlist ties the pin to no rail, ground or single pull]"
                    r.lines.append(f"  strap {ln}" + (f"  [{strap_pin} is on {', '.join(nets)}]" if nets else "") + mark)
                    r.use(c["id"])
    if not r.lines:
        r.lines.append(f"{start}: no part or bus identity found")
    r.next = [f'trace(from="{start}", via="register")', f'trace(from="{start}", via="limit")']
    return r


ADDRESS_VALUE = re.compile(r"^\s*0x([0-9a-f]+)\s*$", re.I)


def strap_line(g: Graph, pad: str, c, addrs: dict[str, int]) -> str:
    x = json.loads(c["extra"] or "{}")
    if x.get("tie") == "pulled":
        how = f"pulled {'up' if x.get('level') == 'high' else 'down'} to {x.get('to')} by {g.label(x['via'])}"
    elif x.get("tie") == "tied":
        how = f"tied to {x.get('to')}"
    else:
        how = "left open"
    if x.get("driven_by"):
        how += f" (also on {', '.join(x['driven_by'])}, which firmware can drive)"
    prem = json.loads(c["premises"] or "[]")
    line = (f"strap {x.get('pin')} ({pad[4:]}) on {x.get('net')}: {how} -> selects {c['v']} "
            f"(derived from {len(prem)} claims by {c['o'][5:]}: {x.get('condition')}; prov={label_of(c)})")
    m = ADDRESS_VALUE.match(str(c["v"] or ""))
    if m:
        for node, a in sorted(addrs.items()):
            line += (f"; {node}'s reg {hex(a)} agrees" if a == int(m.group(1), 16)
                     else f"; {node}'s reg {hex(a)} DIFFERS from the strap's {c['v']}")
    return line


def code(g: Graph, start: str) -> Result:
    r = Result("code", start)
    node = start.split("#")[0]
    for c in g.out(node, "binds"):
        r.lines.append(f"{node} bound by {c['o']}")
        r.cite(c["o"])
        r.use(c["id"])
    for p in ("reads", "calls"):
        rows = g.out(node, p) if node.startswith("code:") else g.inn(node, p)
        for c in rows[:12]:
            other = c["o"] if node.startswith("code:") else c["s"]
            verb = p if node.startswith("code:") else ("read by" if p == "reads" else "called by")
            r.lines.append(f"{node} {verb} {other} ({g.src_of(c)})")
            r.cite(other)
            r.use(c["id"])
    if start.startswith("cfg:"):
        return config(g, start)
    try:
        dt = common.read_json(g.atlas / "dt.json")
    except (OSError, ValueError):
        dt = {}
    label = node[3:]
    for f in (dt.get("consumers") or {}).get(label, []):
        r.lines.append(f"{node} referenced by label in {f}")
    if not r.lines:
        r.lines.append(f"{start}: no code binds or names it")
    return r


def impact(g: Graph, start: str) -> Result:
    r = Result("impact", start)
    if start.startswith("hw:"):
        for c in g.out(start, "connects"):
            parts = sorted({x["s"].rsplit("-", 1)[0][4:] for x in g.inn(c["o"], "on-net") if x["s"].startswith("pad:")})
            r.lines.append(f"{start[3:]} {c['v'] or ''} joins {c['o']}: {', '.join(parts)}")
            r.cite(c["o"])
            r.use(c["id"])
        for eq, fed in loads(g, start, r):
            r.lines.append(loads_line(g, start, eq, fed))
        for c in g.inn(start, "represents"):
            r.lines.append(f"{start[3:]} is described by {c['s']}")
            r.cite(c["s"])
            r.use(c["id"])
    else:
        return limit(g, start)
    if not r.lines:
        r.lines.append(f"{start}: no relation to follow")
    return r


def cause(g: Graph, start: str) -> Result:
    r = Result("cause", start)
    for w in (power, interrupt, init):
        x = w(g, start)
        r.lines += [f"[{x.walk}] {ln}" for ln in x.lines]
        r.cite(*x.cites)
        r.use(*x.used)
    r.lines.append("candidates to check on the bench, never a verdict")
    return r


WALKS = {"power": power, "probe": probe, "signal": signal, "interrupt": interrupt, "limit": limit, "register": register,
         "config": config, "init": init, "identity": identity, "code": code, "impact": impact, "cause": cause}


def label_of(c) -> str:
    extra = json.loads(c["extra"] or "{}") if isinstance(c["extra"], str) else (c["extra"] or {})
    for k in ("label", "record_prov"):
        if extra.get(k) in prov.LABEL_RANK:
            return extra[k]
    return c["prov"]


def stale_tag(g: Graph, cid: str, f=None) -> str:
    if f is None or not f.known:
        return ""
    mk, why = claims.freshness(g.con, cid, f)
    return f" [stale ({why})]" if mk == "stale" and why else ""


def footer(g: Graph, r: Result, f=None) -> list[str]:
    provs, marks, stale, spared = [], {"fresh": 0, "stale": 0, "unknown": 0}, [], []
    for cid in r.used:
        c = g.get(cid)
        if c is None:
            continue
        provs.append(label_of(c))
        if f is not None and f.known:
            mk, why = claims.freshness(g.con, cid, f)
            marks[mk] += 1
            if mk == "stale" and why and why not in stale:
                stale.append(why)
            if mk == "fresh":
                for rel in sorted(claims.fw_files(g.con, cid)):
                    spared += [x for x in f.unaffected(rel) if x not in spared]
    weakest = prov.weakest_label(*provs) or "none"
    out = [f"— {g.atlas.name} · pinned build · image application · {len(r.used)} claims · weakest: {weakest}"]
    if f is not None and f.known and r.used:
        out.append(f"  fresh {marks['fresh']}" + (f" (unaffected by your edit to {', '.join(spared)})" if spared and marks["fresh"] else "")
                   + (f" · stale {marks['stale']}: {', '.join(stale)} (edited, not built)" if marks["stale"] else "")
                   + (f" · unknown {marks['unknown']}" if marks["unknown"] else ""))
    if r.cites:
        out.append("  cites: " + " ".join(r.cites[:16]))
    if r.next:
        out.append("  next: " + " · ".join(r.next))
    return out


def run(ad: Path, atlas: Path, start: str, via: str, f=None) -> str:
    g = Graph(ad, atlas)
    try:
        starts = g.resolve(start)
        if not starts:
            return f"{start!r} names nothing in this atlas (a ref, net, pin, devicetree label, symbol or part number)\n"
        if via not in WALKS:
            return f"no walk {via!r}; walks: {', '.join(WALKS)}\n"
        out = []
        for s in starts[:3]:
            r = WALKS[via](g, s)
            out += [f"walk {via} from {s}:"] + [f"  {ln}" for ln in r.lines] + footer(g, r, f)
        return "\n".join(out) + "\n"
    finally:
        g.close()


def default_walk(ad: Path, atlas: Path, start: str, f=None, max_lines: int = 12, via: str | None = None,
                 board: str | None = None) -> list[str]:
    try:
        g = Graph(ad, atlas)
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        return []
    try:
        starts = g.resolve(start, board)
        if not starts:
            return []
        s = starts[0]
        name = via or DEFAULT.get(ontology.class_of(s) or "")
        if not name:
            return []
        r = WALKS[name](g, s)
        return [f"walk {name} from {s}:"] + [f"  {ln}" for ln in r.lines[:max_lines]] + footer(g, r, f)
    except (sqlite3.Error, KeyError, ValueError):
        return []
    finally:
        g.close()


def part_walk(g: Graph, hw: str) -> str:
    if g.out(hw, "connects"):
        return "impact"
    if any(SUPPLY.match(name) and not GROUND.match(net) for _, name, net in g.nets_of(hw)):
        return "power"
    return "signal"


def sections(ad: Path, atlas: Path, plan: list[tuple[str, object]], f=None, board: str | None = None,
             max_starts: int = SECTIONS_MAX) -> list[str]:
    try:
        g = Graph(ad, atlas)
    except (OSError, sqlite3.Error, RuntimeError, ValueError):
        return []
    try:
        todo: list[tuple[str, object]] = []
        for start, via in plan:
            for s in g.resolve(start, board)[:1]:
                if s not in [x for x, _ in todo]:
                    todo.append((s, via))
            if len(todo) >= max_starts:
                break
        if not todo:
            return []
        per = min(SECTION_LINES, max(4, SECTIONS_LINES // len(todo)))
        merged, out = Result("sections", todo[0][0]), []
        for s, via in todo:
            if s in merged.cites:
                continue
            name = via(g, s) if callable(via) else (via or DEFAULT.get(ontology.class_of(s) or ""))
            if name not in WALKS:
                continue
            r = WALKS[name](g, s)
            out += [f"walk {name} from {s}:"] + [f"  {ln}" for ln in r.lines[:per]]
            merged.use(*r.used)
            merged.cite(s, *r.cites)
            merged.next = merged.next or r.next
        return out + footer(g, merged, f) if out else []
    except (sqlite3.Error, KeyError, ValueError):
        return []
    finally:
        g.close()


def about(ad: Path, atlas: Path, thing: str, f=None) -> str:
    g = Graph(ad, atlas)
    try:
        starts = g.resolve(thing)
        if not starts:
            return f"{thing!r} names nothing in this atlas (a ref, net, pin, devicetree label, symbol, part number or register)\n"
        out = []
        for s in starts[:3]:
            out.append(f"{s} ({ontology.class_of(s)})" + (f": {g.label(s)}" if s.startswith("hw:") else ""))
            groups: dict[str, list[str]] = {}
            for c in g.con.execute("SELECT * FROM claims WHERE s = ? ORDER BY p, o", (s,)):
                groups.setdefault(c["p"], []).append((c["o"] or "") + (f" = {c['v']}" if c["v"] and not c["o"] else (f" [{c['v']}]" if c["v"] else ""))
                                                     + stale_tag(g, c["id"], f))
            inv = ontology.predicates()
            for c in g.con.execute("SELECT * FROM claims WHERE o = ? ORDER BY p, s", (s,)):
                groups.setdefault(inv[c["p"]]["inverse"], []).append(c["s"] + (f" [{c['v']}]" if c["v"] else "") + stale_tag(g, c["id"], f))
            for p in sorted(groups):
                vals = groups[p]
                out.append(f"  {p} ({len(vals)}): " + ", ".join(vals[:10]) + (f" … +{len(vals) - 10}" if len(vals) > 10 else ""))
            name = part_walk(g, s) if ontology.class_of(s) == "hw" else DEFAULT.get(ontology.class_of(s) or "")
            if name:
                r = WALKS[name](g, s)
                out += [f"walk {name}:"] + [f"  {ln}" for ln in r.lines[:12]] + footer(g, r, f)
            starts_for = [w["name"] for w in ontology.load()["walks"] if ontology.class_of(s) in w["start"]]
            if starts_for:
                out.append(f"  walks from here: {', '.join(starts_for)} (trace(from=\"{s}\", via=<walk>))")
        return "\n".join(out) + "\n"
    finally:
        g.close()
