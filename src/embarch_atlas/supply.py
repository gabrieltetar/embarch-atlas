from __future__ import annotations

import collections
import re
from pathlib import Path

from . import roles
from .common import read_json
from .join import ohms, split_key
from .nettrace import members
from .prov import weakest

SERIES_MAX_OHMS = 100.0
OUT_NAME = re.compile(r"^(V?OUT\d*|VO|OUTPUT|VREG|REGOUT|LDO_?OUT|BUCK_?OUT|BOOST_?OUT|VREF_?OUT)$", re.I)
SUPPLY_TYPES = ("supply", "power", "pwr")
PIN_KINDS = ("part", "cap", "series", "connector", "mcu", "testpoint")
AMPLIFIER_PIN = re.compile(r"^([+-]?IN[+-]?|IN[PN]|V?IN[PN]|NONINV|INV)$", re.I)
GPIO_PORT = re.compile(r"^P([A-Z])\d+$")
GPIO_PORT_NUM = re.compile(r"^P(\d+)\.\d+$")
GLOBAL_PREFIX = re.compile(r"^GLOBAL_")
CONNECTOR = re.compile(r"^(J|P|CN|X)\d+", re.I)
SOC_LAYER = ("zephyr:soc/",)
MAYBE_SOURCES = 3
OFF_BOARD = "off-board"
GATE_DRIVE_DESC = re.compile(r"gate driv", re.I)
GATE_DRIVE_NAME = re.compile(r"^(HI?DRV|LO?DRV|BATDRV|GDRV|GATE|DR\d*[HL])\w*", re.I)
DIVIDER_MIN_OHMS = 1000.0
CATHODE_NAME = re.compile(r"^(K|KA|C|CATHODE)$", re.I)
TRANSISTOR = re.compile(r"^Q\d+", re.I)
SWITCH_NODE_PASSIVE = re.compile(r"^D\d+", re.I)
IN_NAME = re.compile(r"^(V?IN\d*|VDD\w*|VCC\w*|AVDD|DVDD|VSYS|PVIN)$", re.I)
SECURE_SUFFIX = re.compile(r"_(S|NS)$")
REACH_CLASSES = ("product", "init")
POSSIBLE_CLASSES = ("possible",)
POSSIBLE_VIA = "possible:"
BENCH_SHOWN = 4


def signal_named(net: str) -> bool:
    return any(roles.SIGNAL_TOKEN.match(t) for t in re.split(r"[_\-./\s]+", net) if t)


def power_feeds(ad: Path) -> list[dict]:
    p = Path(ad) / "boards" / "system.json"
    try:
        return list((read_json(p).get("power_feeds") or [])) if p.is_file() else []
    except (OSError, ValueError):
        return []


def _amplifier(J, board: str, ref: str) -> bool:
    B = J.boards[board]
    return any(AMPLIFIER_PIN.match(str(J.part_pin_name(board, p) or B.pin_name.get(p) or "")) and
               str(J.part_pin_name(board, p) or B.pin_name.get(p) or "").upper() not in ("IN", "VIN")
               for p in B.pins(ref))


def _source_pins(J, board: str, net: str) -> list[tuple[str, str]]:
    out = []
    if signal_named(net):
        return out
    for it in members(J, board, net):
        if it["kind"] != "part":
            continue
        rec = it.get("rec") or {}
        other_package = str(rec.get("type") or "").lower() == "ground" and not J.is_ground(net)
        names = ([] if other_package else [str(it.get("pin_name") or "")]) + [str(J.boards[board].pin_name.get(it["key"]) or "")]
        out_name = next((n for n in names if OUT_NAME.match(n)), None)
        if not other_package and rec.get("flow") == "source" and (str(rec.get("type") or "").lower() in SUPPLY_TYPES or J.is_rail(board, net)):
            out.append((it["key"], f"{it['key']} sources it by its datasheet pin record"))
        elif out_name and not _amplifier(J, board, it["ref"]):
            out.append((it["key"], f"{it['key']} pin {out_name} drives it" + (
                " (the schematic's pin name: its datasheet pin record, a ground on a supply net, is for another package)"
                if other_package else "")))
    return out


def _gate_driver(it: dict, name: str) -> bool:
    desc = str((it.get("rec") or {}).get("desc") or "")
    return bool(GATE_DRIVE_DESC.search(desc) or GATE_DRIVE_NAME.match(name))


def _gate_driven(J, board: str, net: str) -> list[tuple[str, str]]:
    if signal_named(net):
        return []
    B = J.boards[board]
    here = members(J, board, net)
    takers = set()
    for it in here:
        rec = it.get("rec") or {}
        name = str(it.get("pin_name") or B.pin_name.get(it["key"]) or "")
        if it["kind"] == "part" and (rec.get("flow") == "sink" or (not rec and IN_NAME.match(name) and name.upper() != "VSYS")):
            takers.add(it["ref"])
    out, seen = [], set()
    for it in here:
        ref = it["ref"]
        if it["kind"] != "part" or not TRANSISTOR.match(ref) or ref in seen:
            continue
        seen.add(ref)
        if sum(1 for k in B.pins(ref) if B.net(k) == net) < 2:
            continue
        for k in B.pins(ref):
            gate_net = B.net(k)
            if not gate_net or gate_net == net or J.is_ground(gate_net) or sum(1 for q in B.pins(ref) if B.net(q) == gate_net) != 1:
                continue
            for d in members(J, board, gate_net):
                dname = str(d.get("pin_name") or B.pin_name.get(d["key"]) or "")
                if d["kind"] == "part" and not TRANSISTOR.match(d["ref"]) and d["ref"] not in takers and _gate_driver(d, dname):
                    out.append((d["key"], f"{d['key']} {dname} drives {ref} onto it (a gate driver, and its IC takes no power from it)"))
    return out


def _switch_pins(J, board: str, net: str) -> list[dict]:
    if signal_named(net):
        return []
    out = []
    for it in members(J, board, net):
        rec = it.get("rec") or {}
        if it["kind"] == "part" and rec.get("flow") == "bidir" and str(rec.get("type") or rec.get("dir") or "").lower() in SUPPLY_TYPES:
            out.append(it)
    return out


def _far_sides(J, board: str, it: dict, net: str) -> list[str]:
    B = J.boards[board]
    return sorted({B.net(k) for k in B.pins(it["ref"]) if B.net(k) and B.net(k) != net and not J.is_ground(B.net(k))
                   and any(m["key"] == k for m in _switch_pins(J, board, B.net(k)))})


def _fed_here(J, board: str, net: str, feeds: dict) -> bool:
    feed = feeds.get((board, net)) or feeds.get(("", net))
    if feed and feed.get("from") not in ("bus", OFF_BOARD):
        return True
    return bool(_source_pins(J, board, net) or _switcher_output(J, board, net) or _diode_feeds(J, board, net))


def _bidir_pins(J, board: str, net: str, feeds: dict | None = None) -> list[tuple[str, str]]:
    out = []
    for it in _switch_pins(J, board, net):
        fed = [n for n in _far_sides(J, board, it, net) if _fed_here(J, board, n, feeds or {})]
        if fed:
            out.append((it["key"], f"{it['key']} switches it in either direction from {fed[0]}, which this board feeds"))
    return out


def _pass_through(J, board: str, net: str, feeds: dict | None = None) -> list[str]:
    driving = {k for k, _w in _bidir_pins(J, board, net, feeds)}
    return [it["key"] for it in _switch_pins(J, board, net) if it["key"] not in driving]


def _switcher_output(J, board: str, net: str) -> list[tuple[str, str]]:
    if signal_named(net):
        return []
    here = {it["ref"] for it in members(J, board, net) if it["kind"] == "part"}
    out = []
    for it in members(J, board, net):
        if it["kind"] != "series" or not it["ref"].startswith("L") or not it.get("to_net") or it.get("to_ground"):
            continue
        node = [m for m in members(J, board, it["to_net"]) if m["kind"] == "part" and not SWITCH_NODE_PASSIVE.match(m["ref"])]
        ics = {m["ref"] for m in node}
        if len(ics) == 1 and not ics & here:
            key = node[0]["key"]
            out.append((key, f"{key} switches it through the power inductor {it['ref']} (a switching regulator's output)"))
    return out


def _connector_on(J, board: str, net: str) -> bool:
    def has_connector(n: str | None) -> bool:
        return bool(n) and any(m["kind"] in ("connector", "mate") for m in members(J, board, n))

    if has_connector(net):
        return True
    for it in members(J, board, net):
        if it["kind"] == "series" and it.get("to_net") and not it.get("to_ground") and has_connector(it["to_net"]):
            return True
        if it["kind"] == "part" and TRANSISTOR.match(it["ref"]) and J is not None:
            B = J.boards[board]
            if len(B.pins(it["ref"])) <= 3 and any(has_connector(B.net(q)) for q in B.pins(it["ref"]) if B.net(q) != net):
                return True
    return False


def _takes_power(J, board: str, net: str) -> bool:
    for it in members(J, board, net):
        if it["kind"] != "part":
            continue
        rec = it.get("rec") or {}
        if rec.get("flow") == "sink" and str(rec.get("type") or "").lower() in SUPPLY_TYPES:
            return True
        if not rec and IN_NAME.match(str(J.boards[board].pin_name.get(it["key"]) or "")):
            return True
    return False


def _connector_groups(docs: dict[str, dict]) -> dict[tuple[str, str], list[str]]:
    out: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for board, doc in docs.items():
        for g in doc["groups"]:
            refs = list(g.get("anchors") or []) + [m["ref"] for m in g["members"] if not m.get("missing")]
            if not any(CONNECTOR.match(r) for r in refs):
                continue
            for p in g.get("ports") or []:
                if p.get("dir") == "power" and g["id"] not in out[(board, p["net"])]:
                    out[(board, p["net"])].append(g["id"])
    return out


def _owner(docs: dict[str, dict]) -> dict[tuple[str, str], tuple[dict, dict]]:
    out = {}
    for board, doc in docs.items():
        for g in doc["groups"]:
            for m in g["members"]:
                if not m.get("missing"):
                    out[(board, m["ref"])] = (g, m)
    return out


def _top(fdoc: dict | None) -> dict[str, str]:
    feats = {f["id"]: f for f in (fdoc or {}).get("features") or []}
    out = {}
    for fid, f in feats.items():
        top, seen = f, {fid}
        while top.get("parent") in feats and top["parent"] not in seen:
            seen.add(top["parent"])
            top = feats[top["parent"]]
        out[fid] = top["id"]
    return out


def tree(J, docs: dict[str, dict], fdoc: dict | None, ad: Path | None = None) -> list[dict]:
    owner = _owner(docs)
    top = _top(fdoc)
    feeds = {(f.get("board") or "", f["net"]): f for f in power_feeds(ad or J.ad) if f.get("net")}
    candidates: dict[tuple[str, str], dict] = {}
    ports: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    for board, doc in docs.items():
        for g in doc["groups"]:
            for p in g.get("ports") or []:
                if p.get("dir") == "power":
                    ports[(board, p["net"])].add(g["id"])
    inlets = _connector_groups(docs)
    for board in sorted(J.boards):
        B = J.boards[board]
        for net in sorted(B.nets):
            if J.is_ground(net):
                continue
            src = _source_pins(J, board, net) or _switcher_output(J, board, net)
            if not src and len(ports.get((board, net), ())) >= 2:
                src = _gate_driven(J, board, net)
            feed = feeds.get((board, net)) or feeds.get(("", net))
            inlet = inlets.get((board, net)) or []
            if src:
                candidates[(board, net)] = {"pins": src, "proof": "deterministic", "feed": feed}
            elif feed:
                candidates[(board, net)] = {"pins": [], "proof": feed.get("prov") or "engineer-declared", "feed": feed}
            elif len(inlet) == 1 and not signal_named(net) and _takes_power(J, board, net) and _connector_on(J, board, net):
                candidates[(board, net)] = {"pins": [], "proof": "deterministic", "feed": None, "inlet": inlet[0]}
            elif _bidir_pins(J, board, net, feeds):
                candidates[(board, net)] = {"pins": [], "proof": None, "feed": None}
            elif len(ports.get((board, net), ())) >= 2 and not signal_named(net):
                candidates[(board, net)] = {"pins": [], "proof": None, "feed": None}
    reached: dict[tuple[str, str], tuple[str, str]] = {}
    out = []
    for (board, net), cand in sorted(candidates.items(), key=lambda kv: (not kv[1]["pins"], not kv[1]["feed"], not kv[1].get("inlet"), kv[0])):
        if (board, net) in reached:
            continue
        nets, behind_dnf, crossed = _walk(J, board, net, candidates)
        for k in nets:
            reached.setdefault(k, (board, net))
        source = None
        drivers: list[str] = []
        driving = [(board, key, False) for key, _w in cand["pins"]]
        for b, n in nets:
            driving += [(b, key, False) for key, _w in ([] if (b, n) == (board, net) else _source_pins(J, b, n))]
            driving += [(b, key, True) for key, _w in _bidir_pins(J, b, n, feeds)]
        passing = sorted({owner[(b, split_key(k)[0])][0]["id"] for b, n in nets for k in _pass_through(J, b, n, feeds)
                          if (b, split_key(k)[0]) in owner})
        bidir_only = not cand["pins"]
        either_way: set[str] = set()
        for b, key, both in driving:
            g = owner.get((b, split_key(key)[0]))
            if g and g[0]["id"] not in drivers:
                drivers.append(g[0]["id"])
            if g and both:
                either_way.add(g[0]["id"])
        declared = cand["feed"] and str(cand["feed"].get("from") or "").startswith("grp:")
        if len(drivers) > 1 or (drivers and bidir_only and not declared and not cand.get("inlet")):
            source = cand["feed"]["from"] if declared else None
        elif cand["pins"]:
            source = drivers[0] if drivers else None
        elif cand["feed"] and str(cand["feed"].get("from") or "").startswith("grp:"):
            source = cand["feed"]["from"]
        elif cand.get("inlet"):
            source = cand["inlet"]
        consumers, unknown, provs = {}, [], [cand["proof"]] if cand["proof"] else []
        for (b, n) in nets:
            for it in members(J, b, n):
                if it["kind"] not in PIN_KINDS or (b, it["ref"]) in crossed or it["kind"] == "mate" or it.get("dni"):
                    continue
                if cand["pins"] and it["key"] in {k for k, _w in cand["pins"]}:
                    continue
                hit = owner.get((b, it["ref"]))
                if hit is None:
                    unknown.append(f"{b}:{it['ref']} is in no group")
                    continue
                g, m = hit
                if g["id"] == source:
                    continue
                consumers.setdefault(g["id"], (g, m))
        feats = set()
        for gid, (g, m) in sorted(consumers.items()):
            provs.append(m["prov"])
            home = g.get("home")
            if not home or home["feature"] not in top:
                unknown.append(f"{gid} has no feature")
                continue
            provs.append(home["prov"])
            feats.add(top[home["feature"]])
        unknown += [f"behind {r}, not fitted" for r in behind_dnf]
        if len(feats) >= 2:
            scope = "shared"
        elif unknown or not feats:
            scope = "unknown"
        else:
            scope = "dedicated"
        to = next(iter(feats)) if scope == "dedicated" else None
        agree = ""
        if cand["pins"] and cand["feed"]:
            said = cand["feed"].get("from")
            agree = (f"; power_feeds declares the same, {said}" if said in (source, split_key(cand["pins"][0][0])[0])
                     else f"; power_feeds declares {said} instead")
        several = f"several groups drive it ({', '.join(drivers)}): a bus with no single source" if len(drivers) > 1 else (
            f"only {drivers[0]}'s bidirectional switch drives it: a bus end with no proven source"
            if drivers and source is None and bidir_only else None)
        if several and source:
            several = f"fed from {source} by power_feeds; {several}"
        if cand["feed"] and cand["feed"].get("from") == "bus":
            several = f"{several}; power_feeds declares it a shared bus" if several else "power_feeds declares it a shared bus"
        fed = _fed_from(J, board, net, feeds) if source is None and not drivers and not cand["feed"] and not cand.get("inlet") else []
        fed_text = "; ".join(_fed_text(e) for e in fed)
        off_board = bool(cand["feed"]) and cand["feed"].get("from") == OFF_BOARD
        alone = source is None and not drivers and not fed and not cand["pins"] and not cand.get("inlet") and passing
        if off_board:
            several = "power_feeds declares it fed only from off the board" + (
                f" (pass-through switches: {', '.join(passing)})" if passing else "")
        elif alone and not cand["feed"]:
            several = (f"no on-board source: only pass-through switches touch it ({', '.join(passing)}), and their other sides "
                       "leave the board; no rail of this board and no power_feeds entry reaches it")
        why = several or (cand["pins"][0][1] + agree if cand["pins"] else (
            f"fed from {cand['feed'].get('from')} by power_feeds" if cand["feed"] else (
                f"{cand['inlet']} brings it onto the board through its connector, the only connector group with a power port on it"
                if cand.get("inlet") else (fed_text or "no pin of this net is known to drive it"))))
        basis = f"{why}; {len(consumers)} consumer groups in {len(feats)} top-level features" + (
            f"; unknown: {', '.join(sorted(set(unknown))[:3])}" if unknown and scope != "shared" else "")
        rec = {"net": f"net:{board}:{net}", "nets": [f"net:{b}:{n}" for b, n in sorted(nets)], "source": source,
                    "source_pin": cand["pins"][0][0] if cand["pins"] and len(drivers) <= 1 else None, "consumers": sorted(consumers),
                    "scope": scope, "to": to, "prov": weakest(*provs) or "deterministic", "basis": basis}
        if len(drivers) > 1 or (drivers and source is None):
            rec["drivers"] = drivers
            rec["one_way"] = [g for g in drivers if g not in either_way]
        if cand["feed"] and cand["feed"].get("from") == "bus":
            rec["bus"] = cand["feed"].get("prov") or "engineer-declared"
        if fed:
            rec["fed_from"] = fed
        if passing:
            rec["pass_through"] = passing
        if alone:
            rec["onboard"] = False
        if off_board:
            rec["off_board"] = cand["feed"].get("prov") or "engineer-declared"
        if source is None:
            rec["candidates"] = drivers or _maybe_sources(J, nets, owner, crossed)
        out.append(rec)
    return out


def _cathode(J, board: str, ref: str) -> str | None:
    B = J.boards[board]
    keys = B.pins(ref)
    named = [k for k in keys if CATHODE_NAME.match(str(B.pin_name.get(k) or ""))]
    if named:
        return named[0]
    return next((k for k in keys if k.endswith("-1")), None)


def _diode_feeds(J, board: str, net: str) -> list[dict]:
    B = J.boards[board]
    out = []
    for it in members(J, board, net):
        ref = it["ref"]
        if not SWITCH_NODE_PASSIVE.match(ref) or len(B.pins(ref)) != 2 or _cathode(J, board, ref) != it["key"]:
            continue
        other = next((B.net(k) for k in B.pins(ref) if k != it["key"]), None)
        if other and not J.is_ground(other) and not signal_named(other) and other != net:
            out.append({"net": f"net:{board}:{other}", "through": f"{board}:{ref}", "kind": "diode"})
    return out


def _fed_from(J, board: str, net: str, feeds: dict) -> list[dict]:
    if signal_named(net):
        return []
    B = J.boards[board]
    out = _diode_feeds(J, board, net)
    for it in members(J, board, net):
        ref = it["ref"]
        if not TRANSISTOR.match(ref) or ref in {e["through"].split(":", 1)[1] for e in out}:
            continue
        here = [k for k in B.pins(ref) if B.net(k) == net]
        others = collections.Counter(B.net(k) for k in B.pins(ref) if B.net(k) not in (net, None))
        power = [n for n, c in others.items() if c >= 2 and not J.is_ground(n) and not signal_named(n)]
        if len(here) >= 2 and len(power) == 1:
            up = power[0]
            if _source_pins(J, board, up) or _diode_feeds(J, board, up) or (board, up) in feeds or ("", up) in feeds:
                out.append({"net": f"net:{board}:{up}", "through": f"{board}:{ref}", "kind": "switch"})
    if out:
        return out
    for it in members(J, board, net):
        if it["kind"] != "series" or not it["ref"].startswith("R") or it.get("to_ground") or not it.get("to_net"):
            continue
        top = ohms(it.get("value"))
        up = it["to_net"]
        if top is None or top < DIVIDER_MIN_OHMS or signal_named(up) or J.is_ground(up):
            continue
        lows = [m for m in members(J, board, net) if m["kind"] == "series" and m.get("to_ground") and m["ref"].startswith("R")]
        if not lows or not (_source_pins(J, board, up) or _diode_feeds(J, board, up) or _fed_from_switch_or_diode(J, board, up, feeds)):
            continue
        bottom = ohms(lows[0].get("value"))
        out.append({"net": f"net:{board}:{up}", "through": f"{board}:{it['ref']}", "kind": "divider",
                    "to_ground": f"{board}:{lows[0]['ref']}",
                    "ratio": round(bottom / (top + bottom), 3) if bottom else None})
    return out


def _fed_from_switch_or_diode(J, board: str, net: str, feeds: dict) -> bool:
    return any(e["kind"] in ("diode", "switch") for e in _fed_from(J, board, net, feeds))


def _fed_text(e: dict) -> str:
    up, part = e["net"].split(":", 2)[2], e["through"].split(":", 1)[1]
    if e["kind"] == "diode":
        return f"fed from {up} through the diode {part}"
    if e["kind"] == "switch":
        return f"fed from {up} through the transistor switch {part}"
    ratio = f", ratio {e['ratio']}" if e.get("ratio") else ""
    return f"{up} divided by {part} and {e['to_ground'].split(':', 1)[1]} to ground{ratio}: a sense of that rail, not a supply of its own"


def _maybe_sources(J, nets, owner: dict, crossed: set) -> list[str]:
    score: collections.Counter = collections.Counter()
    takes: set[str] = set()
    for b, n in nets:
        for it in members(J, b, n):
            if it["kind"] != "part" or (b, it["ref"]) in crossed or SWITCH_NODE_PASSIVE.match(it["ref"]):
                continue
            hit = owner.get((b, it["ref"]))
            if not hit:
                continue
            gid = hit[0]["id"]
            score[gid] += 1
            name = str(it.get("pin_name") or J.boards[b].pin_name.get(it["key"]) or "")
            if IN_NAME.match(name):
                takes.add(gid)
    return sorted(score, key=lambda g: (g in takes, -score[g], g))[:MAYBE_SOURCES]


def _walk(J, board: str, net: str, candidates: dict) -> tuple[list[tuple[str, str]], list[str], set[tuple[str, str]]]:
    seen, todo, dnf, crossed = [], [(board, net)], [], set()
    while todo:
        b, n = todo.pop(0)
        if (b, n) in seen:
            continue
        seen.append((b, n))
        for it in members(J, b, n):
            if it["kind"] == "mate" and it.get("to_net"):
                ob = it["to"][0]
                if (ob, it["to_net"]) not in seen and not J.is_ground(it["to_net"]):
                    todo.append((ob, it["to_net"]))
            elif it["kind"] == "series" and it.get("to_net") and not it["to_ground"]:
                small = not it["ref"].startswith("R") or (ohms(it.get("value")) or 1e9) <= SERIES_MAX_OHMS
                nxt = (b, it["to_net"])
                if not small or nxt in seen:
                    continue
                if candidates.get(nxt, {}).get("pins") and nxt != (board, net):
                    continue
                if it.get("dni"):
                    dnf.append(f"{b}:{it['ref']}")
                    continue
                crossed.add((b, it["ref"]))
                todo.append(nxt)
    return seen, dnf, crossed


def enables(supplies: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = collections.defaultdict(list)
    for s in supplies:
        if s["source"]:
            out[s["source"]].append({"to": s["to"], "net": s["net"], "scope": s["scope"], "prov": s["prov"], "basis": s["basis"]})
    return dict(out)


def bare(name: str) -> str:
    return SECURE_SUFFIX.sub("", GLOBAL_PREFIX.sub("", name))


def periph_of_pin(port: str, func: str | None, names: set[str]) -> str | None:
    by_bare = {bare(n): n for n in sorted(names)}
    if func:
        head = func.split("_", 1)[0].upper()
        if head in names or head in by_bare:
            return head if head in names else by_bare[head]
    m = GPIO_PORT.match(port) or GPIO_PORT_NUM.match(port)
    if m and not func:
        for cand in (f"GPIO{m[1]}", f"GPIO_P{m[1]}", f"P{m[1]}"):
            if cand in names or cand in by_bare:
                return cand if cand in names else by_bare[cand]
    return None


def _periph_at(node_periph: dict[str, str], path: str | None) -> str | None:
    while path and path != "/":
        if path in node_periph:
            return node_periph[path]
        path = path.rsplit("/", 1)[0]
    return None


def _mcu_home(J, docs: dict[str, dict], derived_homes: dict[str, dict]) -> dict | None:
    mcu = getattr(J, "mcu", None)
    if not mcu:
        return None
    for g in (docs.get(mcu[0]) or {}).get("groups") or []:
        if any(m["ref"] == mcu[1] for m in g["members"]):
            home = g.get("home") if g.get("home") and g["home"]["prov"] != "deterministic" else None
            return home or derived_homes.get(g["id"])
    return None


def peripherals(J, pins: dict, code: dict | None, docs: dict[str, dict], fdoc: dict | None, chains: dict[str, list[dict]],
                derived_homes: dict[str, dict], derived_links: dict[str, dict], fl: dict | None = None) -> list[dict]:
    from .dt import CORE_BLOCKS
    from .features import _node_files, chain_of, module_for_file
    from .graph import driver_names
    from .mismatch import dt_intent
    dt = J.dt or {}
    nodes = dt.get("nodes") or {}
    names = driver_names(dt)
    label_path = {lab: p for p, n in nodes.items() for lab in n.get("labels") or []}
    in_use = {name: p for name, p in ((J.in_use or {}).get("peripherals") or {}).items()
              if p.get("instantiated") or p.get("touched_by_code") or p.get("dt_okay")}
    top = _top(fdoc)
    uses = {r["port"]: r.get("dt") or [] for r in pins.get("pins") or [] if r.get("port")}
    reach: dict[str, dict[str, tuple[str, str]]] = collections.defaultdict(dict)

    def hit(periph: str, feat: str, via: str, prov: str) -> None:
        f = top.get(feat)
        if not f:
            return
        was = reach[periph].get(f)
        if was is None or (weakest(was[1], prov) == was[1] and was[1] != prov):
            reach[periph][f] = (via, prov)

    driver_of = {}
    for name, p in in_use.items():
        node = p.get("node")
        if node:
            mods = {module_for_file(f, names) for f in _node_files(dt, node)}
            driver_of[name] = {m for m in mods if m}
    instances: collections.Counter = collections.Counter(m for mods in driver_of.values() for m in mods)
    shared_hits: list[tuple[str, str, str, str]] = []
    for f in (fdoc or {}).get("features") or []:
        links = {k: [l for l in f.get(k) or [] if not l.get("missing") and not l.get("unresolved")] +
                 (derived_links.get(f["id"]) or {}).get(k, []) for k in ("dt", "modules")}
        for l in links["dt"]:
            path = label_path.get(l["id"][3:]) or (l["id"][3:] if l["id"][3:] in nodes else None)
            if not path:
                continue
            for name, p in in_use.items():
                node = p.get("node")
                if node and (path == node or path.startswith(node + "/")):
                    hit(name, f["id"], l["id"], l["prov"])
        for l in links["modules"]:
            for name, mods in driver_of.items():
                if l["id"] in mods and instances[l["id"]] > 1:
                    shared_hits.append((name, f["id"], l["id"], l["prov"]))
                elif l["id"] in mods:
                    hit(name, f["id"], l["id"], l["prov"])
    node_periph = {p["node"]: n for n, p in sorted(in_use.items()) if p.get("node")}
    for board, doc in docs.items():
        for g in doc["groups"]:
            home = (g.get("home") if g.get("home") and g["home"]["prov"] != "deterministic" else None) or derived_homes.get(g["id"])
            if not home:
                continue
            for l in chain_of(chains, g):
                if l["kind"] != "pin":
                    continue
                port = l["to"][4:]
                for u in uses.get(port, []):
                    pinctrl = u.get("kind") == "pinctrl"
                    name = periph_of_pin(port, u.get("func") if pinctrl else None, set(in_use))
                    if not name and pinctrl:
                        name = _periph_at(node_periph, u.get("owner") or u.get("node"))
                    if name:
                        hit(name, home["feature"], l["to"], home["prov"])
    unreached = {n for n in in_use if not reach.get(n)}
    for name, feat, via, prov in shared_hits:
        if name in unreached:
            hit(name, feat, via, prov)
    deferred: list[tuple[str, str, str, str]] = []
    mod_feat = _trace(fdoc, derived_links, fl, nodes, label_path, in_use, node_periph, hit, deferred)
    unreached = {n for n in in_use if not reach.get(n)}
    for name, feat, via, prov in deferred:
        if name in unreached:
            hit(name, feat, via, prov)
    home = _mcu_home(J, docs, derived_homes)
    if home:
        for name in in_use:
            if bare(name) in {n for n, _b, _s in CORE_BLOCKS}:
                hit(name, home["feature"], "cpu-core", home["prov"])
    _reached(fl, {n for n in in_use if not reach.get(n)}, mod_feat, hit)
    _consumed(dt, {n for n in in_use if not reach.get(n)}, in_use, nodes, mod_feat, home, names, hit)
    left = {n for n in in_use if not reach.get(n)}
    known = {n: dict(f) for n, f in reach.items() if f}
    for r in (fl or {}).get("peripherals") or []:
        if r["periph"] in left:
            for q in r.get("with") or []:
                for f, (_via, pv) in sorted((known.get(q) or {}).items()):
                    hit(r["periph"], f, f"with:{q}", pv)
    direct = {name: dict(feats) for name, feats in reach.items()}
    for q, feats in sorted(direct.items()):
        for r in (nodes.get(in_use[q].get("node") or "") or {}).get("refs") or []:
            p = _periph_at(node_periph, r.get("node"))
            if p and p != q:
                for f, (_via, pv) in sorted(feats.items()):
                    hit(p, f, f"dt-ref:{_label(nodes, in_use[q]['node'])}.{r.get('prop')}", pv)
    _reached(fl, {n for n in in_use if not reach.get(n)}, mod_feat, hit, POSSIBLE_CLASSES, POSSIBLE_VIA)
    bench = _bench(fl, nodes, in_use)
    touched = {r["periph"] for r in (fl or {}).get("peripherals") or [] if r["fns"]}
    out = []
    for name in sorted(in_use):
        feats = reach.get(name, {})
        scope = "dedicated" if len(feats) == 1 else ("shared" if feats else "none")
        p = in_use[name]
        node = nodes.get(p.get("node") or "") or {}
        enabled = bool(p.get("dt_okay"))
        intent = dt_intent(J, p.get("node"), _label(nodes, p.get("node")), name) or None if enabled else None
        change = _dt_change(J, p.get("node"), _label(nodes, p.get("node")), name) if enabled else None
        out.append({"id": f"periph:{name}", "node": p.get("node"), "scope": scope,
                    "features": [{"id": f, "via": v, "prov": pv} for f, (v, pv) in sorted(feats.items())],
                    "prov": weakest(*(pv for _v, pv in feats.values())) or "deterministic",
                    "label": _label(nodes, p.get("node")), "enabled": enabled,
                    "enabled_at": ((node.get("props") or {}).get("status") or {}).get("loc") if enabled else None,
                    "touched": bool(p.get("touched_by_code")) or name in touched, "bench": bench.get(name, []),
                    "intent": intent, "change": change, "warn": scope == "none" and enabled and not intent and not change})
    return out


def _dt_change(J, *keys: str | None) -> dict | None:
    decided = (getattr(J, "bindings", None) or {}).get("dt_change") or {}
    for k in keys:
        v = decided.get(k) if k else None
        if isinstance(v, dict) and v.get("status"):
            return {"status": str(v["status"]), "overlay": v.get("overlay"), "basis": v.get("basis")}
    return None


def _label(nodes: dict, path: str | None) -> str | None:
    if not path:
        return None
    return ((nodes.get(path) or {}).get("labels") or [None])[0]


def _trace(fdoc: dict | None, derived_links: dict[str, dict], fl: dict | None, nodes: dict, label_path: dict,
           in_use: dict, node_periph: dict[str, str], hit, deferred: list | None = None) -> dict[str, list[tuple[str, str]]]:
    mod_feat: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for f in (fdoc or {}).get("features") or []:
        dts = [l for l in f.get("dt") or [] if not l.get("missing") and not l.get("unresolved")] + \
            (derived_links.get(f["id"]) or {}).get("dt", [])
        mods = [l for l in f.get("modules") or [] if not l.get("missing") and not l.get("unresolved")] + \
            (derived_links.get(f["id"]) or {}).get("modules", [])
        for l in mods:
            mod_feat[l["id"]].append((f["id"], l["prov"]))
        for l in dts:
            path = label_path.get(l["id"][3:]) or (l["id"][3:] if l["id"][3:] in nodes else None)
            if not path:
                continue
            for npath, n in sorted(nodes.items()):
                if npath != path and not npath.startswith(path + "/"):
                    continue
                for r in n.get("refs") or []:
                    first = _periph_at(node_periph, r.get("node"))
                    via = f"dt-ref:{_label(nodes, npath) or npath}.{r.get('prop')}"
                    if first:
                        hit(first, f["id"], via, l["prov"])
                    for r2 in (nodes.get(r.get("node") or "") or {}).get("refs") or []:
                        second = _periph_at(node_periph, r2.get("node"))
                        if second and second != first:
                            hit(second, f["id"], f"{via}>{_label(nodes, r.get('node')) or r.get('node')}.{r2.get('prop')}", l["prov"])
    if not fl:
        return mod_feat
    deferred = deferred if deferred is not None else []
    touches: collections.Counter = collections.Counter(m for r in fl.get("peripherals") or [] if r["periph"] in in_use
                                                       for m in set(r.get("modules") or []))
    for r in fl.get("peripherals") or []:
        if r["periph"] in in_use:
            for m in r.get("modules") or []:
                for f, pv in mod_feat.get(m, ()):
                    if touches[m] > 1:
                        deferred.append((r["periph"], f, m, pv))
                    else:
                        hit(r["periph"], f, m, pv)
    callers = _device_callers(fl)
    for name, p in sorted(in_use.items()):
        for m, scope in callers.get(f"dt:{_label(nodes, p.get('node'))}", []):
            if scope == "exact":
                for f, pv in mod_feat.get(m, ()):
                    hit(name, f, f"api:{m}", pv)
    isr = {(e.get("detail") or {}).get("irq"): e for e in fl.get("entries") or [] if e["kind"] == "isr" and e.get("module")}
    served: collections.Counter = collections.Counter()
    for name, p in sorted(in_use.items()):
        mods = {isr[q.get("irq")]["module"] for q in (nodes.get(p.get("node") or "") or {}).get("irqs") or [] if q and isr.get(q.get("irq"))}
        served.update(mods)
    for name, p in sorted(in_use.items()):
        for q in (nodes.get(p.get("node") or "") or {}).get("irqs") or []:
            e = isr.get((q or {}).get("irq"))
            for f, pv in (mod_feat.get(e["module"], ()) if e else ()):
                if served[e["module"]] > 1 or touches[e["module"]] > 1:
                    deferred.append((name, f, f"isr:{e['fn']}", pv))
                else:
                    hit(name, f, f"isr:{e['fn']}", pv)
    return mod_feat


def _device_callers(fl: dict | None) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for c in (fl or {}).get("calls") or []:
        for t in c.get("targets") or []:
            if t.get("dt") and (c["from"][0], c["scope"]) not in out[t["dt"]]:
                out[t["dt"]].append((c["from"][0], c["scope"]))
    return out


def _bench(fl: dict | None, nodes: dict, in_use: dict) -> dict[str, list[str]]:
    reach = (fl or {}).get("reach") or {}
    callers = _device_callers(fl)
    out: dict[str, list[str]] = {}
    for r in (fl or {}).get("peripherals") or []:
        out[r["periph"]] = sorted({e["module"] for e in r["entries"] if e["class"] == "bench" and e["module"]})
    for name, p in in_use.items():
        mods = [m for m, _s in callers.get(f"dt:{_label(nodes, p.get('node'))}", []) if (reach.get(m) or {}).get("class") in ("bench-only", "unreached")]
        out[name] = sorted(set(out.get(name, [])) | set(mods))[:BENCH_SHOWN]
    return out


def _consumed(dt: dict, left: set[str], in_use: dict, nodes: dict, mod_feat: dict[str, list[tuple[str, str]]],
              home: dict | None, names: dict[str, str], hit) -> None:
    from .features import module_for_file
    consumers = dt.get("consumers") or {}
    for name in sorted(left):
        node = in_use[name].get("node")
        if not node:
            continue
        for npath, n in sorted(nodes.items()):
            if npath != node and not npath.startswith(node + "/"):
                continue
            for lab in n.get("labels") or []:
                for f in consumers.get(lab) or []:
                    mod = module_for_file(f, names)
                    owners = mod_feat.get(mod, []) if mod else []
                    if not owners and home and str(f).startswith(SOC_LAYER):
                        owners = [(home["feature"], home["prov"])]
                    for feat, pv in owners:
                        hit(name, feat, f"consumer:{f}", pv)


def _reached(fl: dict | None, left: set[str], mod_feat: dict[str, list[tuple[str, str]]], hit,
             classes: tuple[str, ...] = REACH_CLASSES, mark: str = "") -> None:
    for r in (fl or {}).get("peripherals") or []:
        if r["periph"] not in left:
            continue
        for e in r.get("entries") or []:
            if e["class"] not in classes or not e.get("module"):
                continue
            for f, pv in mod_feat.get(e["module"], ()):
                hit(r["periph"], f, mark + (e["activities"][0] if e.get("activities") else f"{e['kind']}:{e['module']}"), pv)
