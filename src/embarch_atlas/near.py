from __future__ import annotations

import collections
import hashlib
import json
from pathlib import Path

from embarch_atlas import addresses, planes as planesmod

SCHEMA = 1
FILE = "near.json"
MOVES = ("up", "down", "above", "below", "next", "prev", "beside", "across", "flags")
PAIRS = (("up", "down"), ("above", "below"), ("next", "prev"))
BESIDE_NET_CAP = 6
UP_LATE = 5
DRAFT = ("deterministic", "llm-unverified")
ROW_OF_ZONE = {"interface": -1, "auxiliary": -1, "west-core": 0, "origin": 0, "east-core": 0, "transport": 0, "platform": 1,
               "power": 1, "service": 1, "dormant": 1, "untiered": 2, "drawer": 3}
PLANE = dict(addresses.PLANE)
FOOTPRINT_CAP = 6
FOOTPRINT_KINDS = ("feature", "group", "periph")
PLANE_RANK = {"bind": 0, "code": 1, "prod": 2}
BREAK_MARK = "⌿"
OPEN_HOP = "open-hop"


def path(atlas: Path) -> Path:
    return Path(atlas) / FILE


class Table:
    def __init__(self):
        self.rel: dict[str, dict[str, dict[str, str | None]]] = {m: collections.defaultdict(dict) for m in ("up", "above", "next", "beside", "across", "flags")}
        self.order: dict[tuple[str, str, str], tuple] = {}

    def link(self, move: str, a: str, b: str, prov: str | None = None, rank: tuple = ()) -> None:
        if a == b or not a or not b:
            return
        have = self.rel[move][a].get(b)
        if b not in self.rel[move][a] or (prov in DRAFT and have not in DRAFT):
            self.rel[move][a][b] = prov
        if move == "beside":
            self.rel[move][b].setdefault(a, prov)
        self.order.setdefault((move, a, b), rank)
        if move == "beside":
            self.order.setdefault((move, b, a), rank)


def build(graph: dict, chains: dict[str, list[dict]] | None, organize: dict | None, atlas_id: str, keys: dict,
          supplies: list[dict] | None = None) -> dict:
    nodes = {n["id"]: n for n in graph["nodes"]}
    groups = {g["id"]: g for g in graph.get("groups") or []}
    feats = {f["id"]: f for f in graph.get("features") or []}
    entities = {e["id"]: e for e in graph.get("entities") or []}
    fps = {f["id"]: f for f in (graph.get("map") or {}).get("footprints") or []}
    origin = (graph.get("map") or {}).get("origin")
    top = {}
    for fid, f in feats.items():
        top[fid] = f["parent"] or fid
    T = Table()
    label: dict[str, str] = {}
    state: dict[str, str | None] = {}
    kind: dict[str, str] = {}

    def note(a: str, lab: str, k: str, prov: str | None = None) -> None:
        label.setdefault(a, lab)
        kind.setdefault(a, k)
        if prov is not None:
            state[a] = prov

    note("product", (graph.get("product") or {}).get("name") or "product", "product",
         ((graph.get("story") or {}).get("prov")))
    for fid, f in feats.items():
        note(fid, f["name"], "feature", f["prov"])
        T.link("up", fid, f["parent"] or "product", f["prov"], (0,))
    tiers_order = {t["id"]: k for k, t in enumerate((graph.get("vocab") or {}).get("tiers") or [])}
    panel = [i for p in (graph.get("map") or {}).get("panel") or [] for i in p.get("ids") or [] if i in feats]
    for k, fid in enumerate(panel):
        T.order[("up", fid, "product")] = (k,)
    for gid, g in groups.items():
        note(gid, g["name"], "group", g["prov"])
        home = g["home"]
        if home and not home.get("missing") and home["feature"] in feats:
            T.link("up", gid, home["feature"], home["prov"])
        for m in g["members"]:
            if not m["missing"] and m["id"] in nodes:
                T.link("up", m["id"], gid, m["prov"])
    for i, n in nodes.items():
        if n["kind"] == "part":
            note(i, n["label"].split(":", 1)[-1] + (f" {n.get('mpn') or n.get('value') or ''}".rstrip()), "part")
        elif n["kind"] == "periph":
            note(i, n["label"], "periph")
        elif n["kind"] == "pin":
            note(i, n["label"], "pin")
        elif n["kind"] == "module":
            note(i, n["label"], "module")
    for nid, n in (graph.get("nets") or {}).items():
        if n.get("ground"):
            continue
        a = f"net:{nid}"
        note(a, n["name"], "net")
        if n.get("group"):
            T.link("up", a, n["group"], "deterministic")
    for e in entities.values():
        note(e["id"], e.get("label") or e["id"], e["kind"])
    for f in fps.values():
        if f["kind"] == "outside":
            note(f["id"], f.get("name") or f["id"], "outside")
            T.link("up", f["id"], "product", "deterministic", (UP_LATE,))
    for f in feats.values():
        for link in f.get("externals") or []:
            note(link["id"], link["id"][4:].replace("-", " "), "outside")
            T.link("up", link["id"], "product", "deterministic", (UP_LATE,))
    for i, n in nodes.items():
        if n["kind"] == "module":
            for l in n.get("features") or []:
                if l["id"] in feats:
                    T.link("up", i, l["id"], l.get("prov"), (UP_LATE,))
    for e in entities.values():
        for fid in e.get("features") or []:
            if fid in feats:
                T.link("up", e["id"], fid, next((l["prov"] for l in feats[fid].get("dt", []) + feats[fid].get("requirements", [])
                                                 if l["id"] == e["id"]), "deterministic"), (UP_LATE,))
    portals = {p["id"]: p for p in graph.get("portals") or []}
    for pid, p in portals.items():
        note(pid, f"{p['board']} {', '.join(p['refs'])} {p['label']}"[:80], "portal", p.get("prov"))
        for gid in p.get("claims") or []:
            if gid in groups:
                T.link("up", gid, pid, "deterministic")
    for pid, p in portals.items():
        if p.get("mate") in portals:
            T.link("across", pid, p["mate"], p.get("prov"), (0,))
    for f in feats.values():
        for k in ("dt", "modules", "requirements"):
            for l in f.get(k) or []:
                if not l.get("missing") and (l["id"] in nodes or l["id"] in entities):
                    T.link("above", f["id"], l["id"], l["prov"])
    blocks = {f["of"]: f["parent"] for f in fps.values() if f["kind"] == "periph"}
    for pid, parent in blocks.items():
        if pid in nodes and not T.rel["up"][pid] and parent in feats:
            T.link("up", pid, parent, "deterministic")
    for gid, links in (chains or {}).items():
        g = groups.get(gid) or next((x for x in groups.values() if gid in x.get("aliases", [])), None)
        if not g:
            continue
        for l in links:
            a, b = l["from"], l["to"]
            if l["kind"] == "pin" and b in nodes:
                T.link("above", g["id"], b, "deterministic")
            elif l["kind"] == "dt" and a in nodes and b in entities:
                T.link("above", a, b, "deterministic")
            elif l["kind"] == "driver" and a in entities and b in nodes:
                T.link("above", a, b, "deterministic")
            elif l["kind"] == "caller" and a in nodes and b in nodes:
                T.link("above", a, b, "deterministic")
    for e in graph.get("edges") or []:
        if e["kind"] == "periph" and e["a"] in nodes and e["b"] in nodes:
            T.link("above", e["b"], e["a"], "deterministic")
    block_parent = {f["of"]: f["parent"] for f in fps.values() if f["kind"] == "periph"}

    def tile_of(a: str) -> str:
        if a in feats:
            return top.get(a, a)
        g = groups.get(a)
        if g and g["home"] and not g["home"].get("missing") and g["home"]["feature"] in feats:
            return top.get(g["home"]["feature"], g["home"]["feature"])
        if block_parent.get(a) in feats:
            return top.get(block_parent[a], block_parent[a])
        return a

    for c in (organize or {}).get("chains") or []:
        stages = [s.get("resolved") for s in c["stages"]]
        for k in range(1, len(stages)):
            a, b = stages[k - 1], stages[k]
            if not (a and b and _known(a, label) and _known(b, label)):
                continue
            hop = bool(c["stages"][k].get("hop"))
            T.link("next", a, b, "llm-unverified" if hop else OPEN_HOP, (0 if hop else 1, k))
            ta, tb = tile_of(a), tile_of(b)
            if ta != tb:
                if ta != a and _known(ta, label):
                    T.link("next", ta, b, "llm-unverified", (2, k))
                if tb != b and _known(tb, label):
                    T.link("next", a, tb, "llm-unverified", (2, k))
    for s in supplies or []:
        if s.get("source") in groups:
            for c in s.get("consumers") or []:
                if c in groups:
                    T.link("next", s["source"], c, s["prov"], (1,))
        for p in g["ports"]:
            if p["dir"] == "out":
                for t in p["to"]:
                    if t in groups and t != gid:
                        far = next((q for q in groups[t]["ports"] if q["net"] == p["net"]), None)
                        if far and far["dir"] in ("in", "bidir", None):
                            T.link("next", gid, t, "deterministic", (2,))
    periph_names = {i[7:].upper(): i for i in nodes if i.startswith("periph:")}
    for i, n in nodes.items():
        if n["kind"] != "pin" or not n.get("net"):
            continue
        hit = set()
        for u in n.get("uses") or []:
            func = u.get("func") if u.get("kind") == "pinctrl" else None
            head = (func or "").split("_", 1)[0].upper()
            if head in periph_names:
                hit.add(periph_names[head])
        for pid in hit:
            for gid, g in groups.items():
                port = next((p for p in g["ports"] if p["net"] == f"net:{n['net']}"), None)
                if port is None or port["dir"] == "power":
                    continue
                if port["dir"] == "out":
                    T.link("next", gid, pid, "deterministic", (3,))
                else:
                    T.link("next", pid, gid, "deterministic", (3,))
    siblings: dict[str, list[str]] = collections.defaultdict(list)
    for f in fps.values():
        if f["kind"] in ("group", "feature") and f["id"] in label:
            siblings[f["parent"] or "floor"].append(f["id"])
    for parent, ids in siblings.items():
        for a in ids:
            for b in ids:
                if a < b:
                    T.link("beside", a, b, "deterministic", (0,))
    for nid, n in (graph.get("nets") or {}).items():
        gs = [g for g in n.get("groups") or [] if g in groups]
        if n.get("ground") or n.get("rail") or len(gs) < 2:
            continue
        if len(gs) > BESIDE_NET_CAP:
            continue
        for a in gs:
            for b in gs:
                if a < b:
                    T.link("beside", a, b, "deterministic", (1,))
    for p in graph.get("problems") or []:
        for i in p.get("marks", p.get("nodes", [])):
            if i in label:
                T.link("flags", i, f"prob:{p['id']}", None, (0,))
                note(f"prob:{p['id']}", f"{p['id']} {p.get('title', '')}".strip()[:60], "problem")
    for q in (organize or {}).get("questions") or []:
        if q["state"] in ("open", "reopened"):
            for a in q["about"]:
                if a in label:
                    T.link("flags", a, q["id"], None, (1, q["rank"]))
                    note(q["id"], q["gap"] + " " + q["ask"][:50], "question")
    for c in (organize or {}).get("checks") or []:
        for a in c["about"]:
            if a in label:
                T.link("flags", a, f"check:{c['key']}", None, (2,))
                note(f"check:{c['key']}", c["summary"][:60], "check")
    breaks = planes_rows(graph, T, nodes, entities, fps, note, origin)
    problem_of = {a for a, fl in T.rel["flags"].items() if any(x.startswith("prob:") for x in fl)}
    mark = {a: _mark(state.get(a), a in problem_of) for a in label}
    grid = _grid(graph)
    stage = {}
    for c in (organize or {}).get("chains") or []:
        for k, s in enumerate(c["stages"]):
            if s.get("resolved"):
                stage.setdefault(s["resolved"], f"{c['id']}#{k}")
    rows = {}
    down = collections.defaultdict(dict)
    for a, ups in T.rel["up"].items():
        for b, prov in ups.items():
            down[b][a] = prov
    below = collections.defaultdict(dict)
    for a, ab in T.rel["above"].items():
        for b, prov in ab.items():
            below[b][a] = prov
    prev = collections.defaultdict(dict)
    for a, nx in T.rel["next"].items():
        for b, prov in nx.items():
            prev[b][a] = prov
    rel = {"up": T.rel["up"], "down": down, "above": T.rel["above"], "below": below, "next": T.rel["next"], "prev": prev,
           "beside": T.rel["beside"], "across": T.rel["across"], "flags": T.rel["flags"]}
    inverse = {"down": "up", "below": "above", "prev": "next"}
    for a in sorted(label):
        row = {"label": label[a], "mark": mark.get(a, ""), "kind": kind.get(a, a.split(":", 1)[0]),
               "at": _at(a, graph, groups, feats, top, stage, grid)}
        for move in MOVES:
            items = rel[move].get(a, {})
            src = inverse.get(move, move)

            def rank(b, move=move, src=src):
                key = (src, b, a) if move in inverse else (move, a, b)
                return (T.order.get(key, (9,)), b)
            row[move] = [[b, label.get(b, b), _pointer_mark(mark.get(b, ""), prov)] for b, prov in sorted(items.items(), key=lambda kv: rank(kv[0]))]
            if not row[move] and move in breaks.get(a, {}):
                row[move] = [breaks[a][move]]
        if row["kind"] in FOOTPRINT_KINDS:
            for move in ("above", "below"):
                ordered = sorted(row[move], key=lambda p: PLANE_RANK.get(PLANE.get(str(p[0]).split(":", 1)[0]) or "", 3))
                if len(ordered) > FOOTPRINT_CAP:
                    row.setdefault("more", {})[move] = len(ordered) - FOOTPRINT_CAP
                row[move] = ordered[:FOOTPRINT_CAP]
        for d in ("w", "e", "n", "s"):
            row[d] = None
        rows[a] = row
    _spatial(rows, fps, label, mark)
    if origin:
        o = dict(rows.get(origin["tile"]) or rows.get(origin["entity"]) or {})
        if o:
            rows["origin"] = {**o, "kind": "origin", "label": o.get("label", "origin")}
    return {"schema": SCHEMA, "atlas": atlas_id, "keys": keys, "rows": rows}


def brk(cls: str) -> list:
    return [None, f"{cls}: {planesmod.BREAK.get(cls, cls)}", BREAK_MARK]


def planes_rows(graph: dict, T: Table, nodes: dict, entities: dict, fps: dict, note, origin: dict | None) -> dict[str, dict[str, list]]:
    from embarch_atlas import supply
    breaks: dict[str, dict[str, list]] = collections.defaultdict(dict)
    by_path = {e["node"]: e["id"] for e in entities.values() if e["kind"] == "dt" and e.get("node")}
    pins_by_net: dict[str, list[str]] = collections.defaultdict(list)
    for i, n in nodes.items():
        if n["kind"] == "pin" and n.get("net"):
            pins_by_net[n["net"]].append(i)
    names = {i[7:] for i in nodes if i.startswith("periph:")}
    for i, n in sorted(nodes.items()):
        if n["kind"] != "pin":
            continue
        uses = n.get("uses") or []
        for k, u in enumerate(sorted(uses, key=lambda u: (u.get("kind") == "pinctrl", u.get("label") or ""))):
            if by_path.get(u.get("node")):
                T.link("above", i, by_path[u["node"]], "deterministic", (0, k))
        port = n.get("label") or i[4:]
        func = next((u["func"] for u in uses if u.get("func")), None)
        pid = supply.periph_of_pin(port, func, names) or (supply.periph_of_pin(port, None, names) if uses else None)
        if pid and f"periph:{pid}" in nodes:
            T.link("above", i, f"periph:{pid}", "deterministic", (1,))
        devices = [by_path[u["node"]] for u in uses if u.get("kind") != "pinctrl" and by_path.get(u.get("node"))]
        owners = [by_path[u["node"]] for u in uses if u.get("kind") == "pinctrl" and by_path.get(u.get("node"))]
        for b in T.rel["above"].get(i, {}):
            T.order[("above", i, b)] = (0, devices.index(b)) if b in devices else (1, owners.index(b)) if b in owners else \
                (2,) if b.startswith("periph:") else (3,)
    for i, n in sorted(nodes.items()):
        if n["kind"] != "part":
            continue
        nets = {p.get("net") for p in (n.get("sym") or {}).get("pins") or [] if p.get("net")}
        pins = sorted({p for net in nets for p in pins_by_net.get(net, [])})
        if not pins and n.get("group"):
            pins = sorted(b for b in T.rel["above"].get(n["group"], {}) if b.startswith("pin:"))
        for p in pins:
            T.link("above", i, p, "deterministic", (0,))
        if not pins and not any(b.startswith("dt:") for b in T.rel["above"].get(i, {})):
            breaks[i]["above"] = brk("no-peripheral")
    acts = {a["id"]: a for a in graph.get("activities") or []}
    if not acts:
        return breaks
    tile = origin["tile"] if origin and origin.get("tile") in fps else "product"
    feats = {f["id"]: f for f in graph.get("features") or []}

    def home(f: str | None) -> str:
        return f if f in feats else tile

    for c in graph.get("cards") or []:
        if c["id"].startswith("dt:") and c["module"] in nodes:
            T.link("above", c["id"], c["module"], "deterministic", (-1,))
    traced = {e["covered"]["by"]: e["id"] for e in entities.values() if e["kind"] == "req" and (e.get("covered") or {}).get("by")}
    cards = {c["id"] for c in graph.get("cards") or []}
    for aid, a in sorted(acts.items()):
        note(aid, a["name"], "activity", a.get("prov"))
        T.link("up", aid, home(a["feature"]), a.get("prov"), (0,))
        if a.get("thread"):
            T.link("up", aid, a["thread"], "deterministic", (1,))
        reqs = [traced[aid]] if aid in traced else [l["id"] for l in (feats.get(a["feature"]) or {}).get("requirements") or []
                                                    if l["id"] in entities]
        for r in reqs:
            T.link("above", aid, r, "deterministic" if aid in traced else "llm-unverified", (0,))
        if not reqs:
            breaks[aid]["above"] = brk("no-requirement")
        hw = [s for s in a["sinks"] if s in cards]
        for s in hw:
            T.link("above", s, aid, "deterministic", (2,))
        if not hw:
            breaks[aid]["below"] = brk("no-device")
    for t in graph.get("threads") or []:
        note(t["id"], t["name"], "thread")
        T.link("up", t["id"], home(t["feature"]), "deterministic", (0,))
    prio: dict[int, list[str]] = collections.defaultdict(list)
    for t in graph.get("threads") or []:
        if isinstance(t.get("prio"), int):
            prio[t["prio"]].append(t["id"])
    for ids in prio.values():
        for x in ids:
            for y in ids:
                if x < y:
                    T.link("beside", x, y, "deterministic", (0,))
    modes = {m["state"]: m["id"] for m in graph.get("modes") or [] if m.get("state")}
    for m in graph.get("machines") or []:
        note(m["id"], m["name"], "machine")
        T.link("up", m["id"], home(m["feature"]) if m["own"] or m["feature"] else home(None), "deterministic", (0,))
        for s in m["states"]:
            note(s["id"], f"{m['name']} {s['name']}", "state")
            T.link("up", s["id"], m["id"], "deterministic", (0,))
            for x in s["starts"]:
                if x in acts:
                    T.link("next", s["id"], x, "deterministic", (0,))
            if s["id"] in modes:
                T.link("above", s["id"], modes[s["id"]], "llm-unverified", (0,))
    for o in graph.get("objects") or []:
        note(o["id"], o["name"], "object")
        T.link("up", o["id"], home(o["feature"]), "deterministic", (0,))
        for w in o["writers"]:
            T.link("next", w, o["id"], "deterministic", (0,))
        for r in o["readers"]:
            T.link("next", o["id"], r, "deterministic", (0,))
    for x in graph.get("apis") or []:
        note(x["id"], x["name"], "api")
        T.link("up", x["id"], "product", "deterministic", (9,))
        for d in x["devices"]:
            if d in entities:
                T.link("above", d, x["id"], "deterministic", (1,))
    for s in graph.get("settings") or []:
        note(s["id"], s["name"], "setting")
        T.link("up", s["id"], home(s["feature"]), "deterministic", (0,))
        for g in s.get("gates") or []:
            if g in nodes:
                T.link("above", s["id"], g, "deterministic", (0,))
    for i in graph.get("ifc") or []:
        note(i["id"], i["name"], "interface")
        T.link("up", i["id"], home(i["feature"]), "deterministic", (0,))
    for m in graph.get("modes") or []:
        note(m["id"], m["name"], "mode", m.get("prov"))
        T.link("up", m["id"], "product", m.get("prov"), (0,))
    return breaks


def _known(a: str, label: dict) -> bool:
    return a in label


def _consumers(graph: dict, net: str, source: str) -> list[str]:
    n = (graph.get("nets") or {}).get(net[4:]) or {}
    return [g for g in n.get("groups") or [] if g != source]


def _mark(prov: str | None, problem: bool) -> str:
    if problem:
        return "!"
    return "?" if prov in DRAFT else ""


def _pointer_mark(target: str, prov: str | None) -> str:
    if prov == OPEN_HOP:
        return BREAK_MARK
    if target == "!":
        return "!"
    if prov in DRAFT or target == "?":
        return "?"
    return target


def _grid(graph: dict) -> dict[str, dict]:
    m = graph.get("map") or {}
    origin = m.get("origin")
    if not origin or not m.get("core"):
        return {}
    fps = {f["id"]: f for f in m.get("footprints") or []}
    tile = fps.get(origin["tile"])
    ocx = (tile["x"] + tile["w"] / 2) if tile else origin["x"]
    out = {}
    for z in m.get("zones") or []:
        row = ROW_OF_ZONE.get(z["id"], 2)
        for t in z["tiles"]:
            if t in fps:
                out[t] = {"row": row, "zone": z["id"]}
    by_row = collections.defaultdict(list)
    for t, g in out.items():
        by_row[g["row"]].append(t)
    otile = origin["tile"]
    for row, ts in by_row.items():
        ts.sort(key=lambda t: fps[t]["x"])
        left = [t for t in ts if t != otile and fps[t]["x"] + fps[t]["w"] / 2 < ocx]
        right = [t for t in ts if t not in left and t != otile]
        for k, t in enumerate(reversed(left)):
            out[t]["col"] = -(k + 1)
        for k, t in enumerate(right):
            out[t]["col"] = (1 if row == 0 else 0) + k
        if otile in out:
            out[otile]["col"] = 0
        for k, t in enumerate(ts):
            out[t]["order"] = k
    for f in fps.values():
        if f["parent"] in out and f["id"] not in out:
            p = out[f["parent"]]
            out[f["id"]] = {**p}
    for t, g in out.items():
        g.setdefault("col", 0)
        g.setdefault("order", 0)
    return out


def _at(a: str, graph: dict, groups: dict, feats: dict, top: dict, stage: dict, grid: dict) -> dict:
    kind = a.split(":", 1)[0]
    group = feature = None
    if kind == "grp":
        group = a
    elif kind == "hw":
        n = next((x for x in graph["nodes"] if x["id"] == a), None)
        group = (n or {}).get("group")
    if group and group in groups and groups[group]["home"] and not groups[group]["home"].get("missing"):
        feature = top.get(groups[group]["home"]["feature"])
    if kind == "feat":
        feature = top.get(a, a)
    tier = None
    if feature and feature in feats and feats[feature].get("tier"):
        tier = feats[feature]["tier"]["id"]
    g = grid.get(a) or (grid.get(group) if group else None) or (grid.get(feature) if feature else None)
    return {"tier": tier, "feature": feature, "group": group, "plane": PLANE.get(kind), "stage": stage.get(a),
            "grid": {k: g[k] for k in ("row", "col", "order", "zone")} if g else None}


def _spatial(rows: dict, fps: dict, label: dict, mark: dict) -> None:
    by_parent = collections.defaultdict(list)
    for f in fps.values():
        if f["id"] in rows:
            by_parent[f["parent"]].append(f)
    for parent, items in by_parent.items():
        for f in items:
            cx, cy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
            best = {}
            for o in items:
                if o is f:
                    continue
                ox, oy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
                dx, dy = ox - cx, oy - cy
                d = "e" if abs(dx) >= abs(dy) and dx > 0 else "w" if abs(dx) >= abs(dy) else ("s" if dy > 0 else "n")
                dist = abs(dx) + abs(dy)
                if d not in best or dist < best[d][0]:
                    best[d] = (dist, o["id"])
            for d, (_dist, oid) in best.items():
                rows[f["id"]][d] = [oid, label.get(oid, oid), mark.get(oid, "")]


def write(atlas: Path, doc: dict) -> Path:
    path(atlas).write_text(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    return path(atlas)


def key_of(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:12]


def mirror_errors(rows: dict) -> list[str]:
    out = []
    for a, row in rows.items():
        if a in ("origin",):
            continue
        for fwd, back in PAIRS:
            for b, _l, _m in row[fwd]:
                if b in rows and not any(x[0] == a for x in rows[b][back]) and not (rows[b].get("more") or {}).get(back):
                    out.append(f"{a} {fwd} {b}, but {b} {back} lacks {a}")
            for b, _l, _m in row[back]:
                if b in rows and not any(x[0] == a for x in rows[b][fwd]) and not (rows[b].get("more") or {}).get(fwd):
                    out.append(f"{a} {back} {b}, but {b} {fwd} lacks {a}")
        for b, _l, _m in row["beside"]:
            if b in rows and not any(x[0] == a for x in rows[b]["beside"]):
                out.append(f"{a} beside {b}, not back")
    return out


SAMPLE_PLANES = ("prod", "code", "bind", "feat", "sch")
SAMPLE_CHIPS = 3
SAMPLE_DEPTH = 4
MISSING_ABOVE = {"code": "no-requirement", "bind": "no-driver"}


def sample(rows: dict, a: str, hop_words: str) -> list[dict] | None:
    r = rows.get(a)
    home = addresses.plane_of(a)
    if not r or home not in SAMPLE_PLANES:
        return None
    cells: dict[str, dict] = {p: {"chips": [], "seen": set(), "break": None} for p in SAMPLE_PLANES}

    def put(p: list) -> None:
        cell = cells.get(addresses.plane_of(p[0]) or "")
        if cell is not None and p[0] not in cell["seen"]:
            cell["seen"].add(p[0])
            cell["chips"].append(list(p))

    def broke(plane: str | None, cls: str, words: str) -> None:
        if plane in cells and cells[plane]["break"] is None:
            cells[plane]["break"] = {"class": cls, "words": words}

    put([a, r.get("label") or a, r.get("mark") or ""])
    feats, at = ([a] if home == "feat" else []), a
    for _ in range(SAMPLE_DEPTH):
        up = next((p[0] for p in rows.get(at, {}).get("up") or [] if p[0] in rows), None)
        if not up:
            break
        if up.startswith("feat:"):
            feats.append(up)
        at = up
    feat = feats[0] if feats else (r.get("at") or {}).get("feature")
    if feat and home != "feat" and feat in rows:
        put([feat, rows[feat].get("label") or feat, rows[feat].get("mark") or ""])
    for f in feats or [x for x in [feat] if x in rows]:
        for p in rows[f].get("next") or []:
            if p[0] and p[2] == BREAK_MARK:
                broke("feat", "hop", f"{hop_words}: {rows[f].get('label') or f} to {p[1]}")
    for move, step in (("above", -1), ("below", 1)):
        frontier, seen = [a], {a}
        for _ in range(SAMPLE_DEPTH):
            nxt = []
            for x in frontier:
                for p in rows.get(x, {}).get(move) or []:
                    if p[0] is None:
                        cls, _, words = str(p[1]).partition(": ")
                        here = SAMPLE_PLANES.index(addresses.plane_of(x)) if addresses.plane_of(x) in SAMPLE_PLANES else None
                        if here is not None and 0 <= here + step < len(SAMPLE_PLANES):
                            broke(SAMPLE_PLANES[here + step], cls, words)
                    elif p[0] not in seen and addresses.plane_of(p[0]) in cells:
                        seen.add(p[0])
                        put(p)
                        nxt.append(p[0])
            frontier = nxt
            if not frontier:
                break
    reached = [p for p in SAMPLE_PLANES if cells[p]["chips"] and p != "feat"]
    top = reached[0] if reached else None
    if top in MISSING_ABOVE and not any(cells[p]["break"] for p in SAMPLE_PLANES[:SAMPLE_PLANES.index(top)]):
        broke(SAMPLE_PLANES[SAMPLE_PLANES.index(top) - 1], MISSING_ABOVE[top], planesmod.BREAK.get(MISSING_ABOVE[top], MISSING_ABOVE[top]))
    out = []
    for p in SAMPLE_PLANES:
        c = cells[p]
        stop = c["break"] if not c["chips"] or p == "feat" else None
        if c["chips"] or stop:
            out.append({"plane": p, "chips": c["chips"][:SAMPLE_CHIPS], "more": max(0, len(c["chips"]) - SAMPLE_CHIPS), "break": stop})
    return out


def samples(rows: dict, hop_words: str) -> dict[str, list[dict]]:
    out = {}
    for a, r in rows.items():
        if r.get("above") or r.get("below") or (r.get("at") or {}).get("feature"):
            s = sample(rows, a, hop_words)
            if s and len(s) > 1:
                out[a] = s
    return out
