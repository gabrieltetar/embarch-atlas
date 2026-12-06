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
        name = str(it.get("pin_name") or "")
        if rec.get("flow") == "source" and (str(rec.get("type") or "").lower() in SUPPLY_TYPES or J.is_rail(board, net)):
            out.append((it["key"], f"{it['key']} sources it by its datasheet pin record"))
        elif OUT_NAME.match(name) and not _amplifier(J, board, it["ref"]):
            out.append((it["key"], f"{it['key']} pin {name} drives it"))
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
    for board in sorted(J.boards):
        B = J.boards[board]
        for net in sorted(B.nets):
            if J.is_ground(net):
                continue
            src = _source_pins(J, board, net)
            feed = feeds.get((board, net)) or feeds.get(("", net))
            if src:
                candidates[(board, net)] = {"pins": src, "proof": "deterministic", "feed": None}
            elif feed:
                candidates[(board, net)] = {"pins": [], "proof": feed.get("prov") or "engineer-declared", "feed": feed}
            elif len(ports.get((board, net), ())) >= 2 and not signal_named(net):
                candidates[(board, net)] = {"pins": [], "proof": None, "feed": None}
    reached: dict[tuple[str, str], tuple[str, str]] = {}
    out = []
    for (board, net), cand in sorted(candidates.items(), key=lambda kv: (not (kv[1]["pins"] or kv[1]["feed"]), kv[0])):
        if (board, net) in reached:
            continue
        nets, behind_dnf, crossed = _walk(J, board, net, candidates)
        for k in nets:
            reached.setdefault(k, (board, net))
        source = None
        if cand["pins"]:
            key = cand["pins"][0][0]
            g = owner.get((board, split_key(key)[0]))
            source = g[0]["id"] if g else None
        consumers, unknown, provs = {}, [], [cand["proof"]] if cand["proof"] else []
        for (b, n) in nets:
            for it in members(J, b, n):
                if it["kind"] not in PIN_KINDS or (b, it["ref"]) in crossed or it["kind"] == "mate":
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
        why = cand["pins"][0][1] if cand["pins"] else (
            f"fed from {cand['feed'].get('from')} by power_feeds" if cand["feed"] else "no pin of this net is known to drive it")
        basis = f"{why}; {len(consumers)} consumer groups in {len(feats)} top-level features" + (
            f"; unknown: {', '.join(sorted(set(unknown))[:3])}" if unknown and scope != "shared" else "")
        out.append({"net": f"net:{board}:{net}", "nets": [f"net:{b}:{n}" for b, n in sorted(nets)], "source": source,
                    "source_pin": cand["pins"][0][0] if cand["pins"] else None, "consumers": sorted(consumers),
                    "scope": scope, "to": to, "prov": weakest(*provs) or "deterministic", "basis": basis})
    return out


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


def periph_of_pin(port: str, func: str | None, names: set[str]) -> str | None:
    if func:
        head = func.split("_", 1)[0].upper()
        if head in names:
            return head
    m = GPIO_PORT.match(port) or GPIO_PORT_NUM.match(port)
    if m and not func:
        for cand in (f"GPIO{m[1]}", f"GPIO_P{m[1]}", f"P{m[1]}"):
            if cand in names:
                return cand
    return None


def peripherals(J, pins: dict, code: dict | None, docs: dict[str, dict], fdoc: dict | None, chains: dict[str, list[dict]],
                derived_homes: dict[str, dict], derived_links: dict[str, dict]) -> list[dict]:
    from .features import _node_files, chain_of, module_for_file
    from .graph import driver_names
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
                if l["id"] in mods:
                    hit(name, f["id"], l["id"], l["prov"])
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
                    name = periph_of_pin(port, u.get("func") if u.get("kind") == "pinctrl" else None, set(in_use))
                    if name:
                        hit(name, home["feature"], l["to"], home["prov"])
    out = []
    for name in sorted(in_use):
        feats = reach.get(name, {})
        scope = "dedicated" if len(feats) == 1 else ("shared" if feats else "none")
        out.append({"id": f"periph:{name}", "node": in_use[name].get("node"), "scope": scope,
                    "features": [{"id": f, "via": v, "prov": pv} for f, (v, pv) in sorted(feats.items())],
                    "prov": weakest(*(pv for _v, pv in feats.values())) or "deterministic"})
    return out
