"""The code plane in `graph.json`: the firmware's entities, the rows of every feature tile's strip in their fixed order,
the driver cards on the member footprints, the routes of exact links, the links between tiles, and each lane hop's
state. Everything is read from `flow.json` and the laid-out footprints; the tab computes no order, count or budget.
"""
from __future__ import annotations

import collections

from embarch_atlas import flow

SHOWN_ROWS = 3
CARDS_PER_MEMBER = 2
CARD_H = 22.0
CARD_GAP = 4.0
CARD_PAD = 8.0
CARD_W = 160.0
OWN_TREE = "code:fw:"
CHAR_PX = 7.0
VIEW_W, VIEW_H, FILL = 1076.0, 704.0, 0.6
Z2_ZOOM = 2.0
LAYER_ORDER = {"app": 0, "mw": 1, "drv": 2}
ROW_RANK = {"lead": 0, "callback": 1, "machine": 2, "other": 3, "init": 4, "bench": 5}
LEADS = ("thread", "isr", "work", "timer")
WARN = ("bench-only", "unreached")


def _layer(mod: str | None, reach: dict) -> int:
    lay = (reach.get(mod or "") or {}).get("layer")
    if lay in LAYER_ORDER:
        return LAYER_ORDER[lay]
    rest = (mod or "").split(":", 2)[-1]
    return 2 if rest.startswith("drivers/") or "/drivers/" in rest else 1 if rest.startswith(("lib/", "subsys/")) else 0


def short(name: str) -> str:
    return name if len(name) <= flow.SHORT_NAME_MAX else name[:flow.SHORT_NAME_MAX - 1].rstrip() + "…"


def activities(fl: dict, claims: dict[str, dict], home: dict[str, str | None]) -> list[dict]:
    reach = fl.get("reach") or {}
    out = []
    for a in fl.get("activities") or []:
        c = claims.get(a["id"]) or {}
        own = a["module"]
        reaches = sorted({m for m in a.get("modules") or [] if m and m != own}, key=lambda m: (_layer(m, reach), m))
        bounded = [{"api": s["api"], "n": len(s.get("devices") or []), "candidates": list(s.get("devices") or [])}
                   for s in a.get("steps") or [] if s.get("via") == "api" and s.get("scope") == "class" and len(s.get("devices") or []) > 1]
        rate = a.get("rate")
        row = {"id": a["id"], "name": short(c.get("name") or a.get("name") or a["id"][4:]), "feature": home.get(a["id"]),
               "prov": c.get("prov") or "deterministic", "status": c.get("status") or "proposed", "kind": a["kind"],
               "mark": a.get("mark") or flow.TRIGGER.get(a["kind"], ""), "trigger": a.get("trigger") or a["kind"],
               "sentence": a.get("sentence") or "", "module": own, "thread": a.get("thread"), "reach": a.get("reach") or "unreached",
               "gated": a.get("gated"), "rate": {k: rate[k] for k in ("value", "unit", "on")} if rate else None,
               "reaches": reaches, "sinks": list(a.get("sinks") or []), "states": list(a.get("states") or []), "bounded": bounded,
               "calls_out": bool(a.get("calls_out")), "bench": a.get("reach") == "bench-only"}
        if c.get("aliases"):
            row["aliases"] = list(c["aliases"])
        out.append(row)
    return out


def threads(fl: dict, acts: list[dict]) -> list[dict]:
    by = collections.defaultdict(list)
    for a in acts:
        if a["thread"]:
            by[a["thread"]].append(a)
    out = []
    for t in fl.get("threads") or []:
        mine = by.get(t["id"], [])
        feats = {a["feature"] for a in mine}
        entry = t.get("entry") or [None, None]
        created = t.get("created_in") or [None, None]
        out.append({"id": t["id"], "name": t.get("name") or t["id"][4:], "feature": next(iter(feats)) if len(feats) == 1 else None,
                    "prov": "deterministic", "entry": entry[1], "prio": t.get("prio"), "prio_basis": t.get("prio_basis"),
                    "static": bool(t.get("static")), "created_in": created[1], "reach": t.get("class") or t.get("reach"),
                    "activities": [a["id"] for a in mine]})
    return out


def machines(fl: dict, mod_feature: dict[str, str]) -> list[dict]:
    out = []
    for m in fl.get("machines") or []:
        own = str(m.get("module") or "").startswith("code:fw:")
        out.append({"id": m["id"], "name": m.get("name") or m["id"][3:], "feature": None if own else mod_feature.get(m.get("module") or ""),
                    "prov": "deterministic", "module": m.get("module"), "own": own, "transitions_read": bool(m.get("transitions")),
                    "count": len(m.get("states") or []),
                    "states": [{"id": s["id"], "name": s["name"], "starts": [x["activity"] for x in s.get("starts") or []],
                                "starts_nothing": own and not s.get("reaches_out")} for s in m.get("states") or []]})
    return out


def objects(fl: dict, acts: list[dict]) -> list[dict]:
    w, r = collections.defaultdict(set), collections.defaultdict(set)
    feat = {a["id"]: a["feature"] for a in acts}
    for a in fl.get("activities") or []:
        for s in a.get("steps") or []:
            if s.get("via") == "msg" and s.get("object"):
                (w if s.get("op") == "write" else r)[s["object"]].add(a["id"])
    out = []
    for o in fl.get("objects") or []:
        users = w[o["id"]] | r[o["id"]]
        feats = {feat.get(u) for u in users}
        out.append({"id": o["id"], "name": o.get("symbol") or o["id"].rsplit(":", 1)[-1], "feature": next(iter(feats)) if len(feats) == 1 else None,
                    "prov": "deterministic", "kind": o["kind"], "module": o.get("module"), "writers": sorted(w[o["id"]]),
                    "readers": sorted(r[o["id"]])})
    return out


def apis(fl: dict) -> list[dict]:
    return [{"id": x["id"], "name": x.get("type") or x["id"][4:], "feature": None, "prov": "deterministic",
             "devices": [d["dt"] for d in x.get("devices") or []]} for x in fl.get("apis") or []]


def cards(fl: dict, node_home: dict[str, str], stacks: dict[str, str], top_of_fp) -> list[dict]:
    reach = fl.get("reach") or {}
    out, seen = [], set()
    for d in fl.get("devices") or []:
        holder = node_home.get(d["dt"])
        if not holder or d["dt"] in seen:
            continue
        seen.add(d["dt"])
        out.append({"id": d["dt"], "name": d.get("name") or d["dt"][3:], "feature": top_of_fp(holder), "prov": "deterministic",
                    "module": d.get("driver") or "code:unknown:driver", "api": d.get("api"),
                    "reach": (reach.get(d.get("driver") or "") or {}).get("class") or "unreached", "in": holder})
    drivers = {d.get("driver") for d in fl.get("devices") or []}
    for mod, holder in sorted(stacks.items()):
        if mod in drivers or mod in seen:
            continue
        seen.add(mod)
        out.append({"id": mod, "name": mod.rstrip("/").rsplit("/", 1)[-1], "feature": top_of_fp(holder), "prov": "deterministic",
                    "module": mod, "api": None, "reach": (reach.get(mod) or {}).get("class") or "unreached", "in": holder})
    return out


def _rank(a: dict) -> int:
    if a["reach"] == "bench-only":
        return ROW_RANK["bench"]
    if a["kind"] == "init":
        return ROW_RANK["init"]
    if a["kind"] in LEADS and a["reach"] == "product" and a["sinks"]:
        return ROW_RANK["lead"]
    if a["kind"] == "callback":
        return ROW_RANK["callback"]
    return ROW_RANK["other"]


def px_width(w: float, h: float, zoom: float = 1.0) -> float:
    if w <= 0 or h <= 0:
        return 0.0
    return w * min(VIEW_W * FILL / w, VIEW_H * FILL / h) * zoom


def slots(shown: int, strip_rows: int) -> tuple[int, int]:
    lines = max(1, min(strip_rows, shown))
    return lines, max(1, -(-shown // lines))


def rows(tile_ids: list[str], acts: list[dict], machs: list[dict], fps: dict, cover: dict, quiet: set[str],
         origin_tile: str | None, strip_rows: int = SHOWN_ROWS) -> dict[str, dict]:
    by: dict[str, list[dict]] = collections.defaultdict(list)
    for a in acts:
        tile = a["feature"] if a["feature"] in fps else origin_tile
        if tile and a["kind"] != "state":
            by[tile].append(a)
    state_of = {s["id"]: m for m in machs for s in m["states"]}
    folded_states: dict[str, list[str]] = collections.defaultdict(list)
    for a in acts:
        if a["kind"] == "state":
            m = next((state_of[s] for s in a["states"] if s in state_of), None) or next(
                (m for m in machs if any(a["id"] in s["starts"] for s in m["states"])), None)
            m = m or next((x for x in machs if x["module"] == a["module"]), None)
            if m:
                folded_states[m["id"]].append(a["id"])
    out = {}
    for fid in tile_ids:
        f = fps[fid]
        mine = sorted(by.get(fid, []), key=lambda a: (_rank(a), a["id"]))
        lead = [a["id"] for a in mine if _rank(a) < ROW_RANK["machine"]]
        mach = [m["id"] for m in machs if (m["feature"] == fid or (m["feature"] is None and fid == origin_tile and m["own"]))]
        sdk = [m["id"] for m in machs if m["id"] in mach and not m["own"]]
        rest = [a["id"] for a in mine if ROW_RANK["machine"] < _rank(a) < ROW_RANK["bench"]]
        bench = [a["id"] for a in mine if _rank(a) == ROW_RANK["bench"]]
        ids = lead + [m for m in mach if m not in sdk] + rest + sdk + bench[:1]
        folded = {m: sorted(folded_states.get(m, [])) for m in mach}
        if len(bench) > 1:
            folded[bench[0]] = bench[1:]
        warn = sum(1 for a in mine if a["reach"] in WARN or a["id"] in quiet)
        warn += sum(1 for m in machs if m["id"] in mach for s in m["states"] if s["starts_nothing"])
        total = len(mine) + sum(len(v) for k, v in folded.items() if k in mach)
        unresolved = (cover.get(fid) or {}).get("unresolved_indirect") or 0
        shown = min(SHOWN_ROWS, len(ids))
        z1 = px_width(f["w"], f["h"]) / slots(shown, strip_rows)[1]
        row = {"strip": "strip:" + fid[5:], "ids": ids, "shown": shown, "more": len(ids) - shown,
               "count": f"{total}" + (f" · {warn} !" if warn else ""),
               "notice": f"≈ {unresolved} calls not followed" if unresolved else None,
               "chars": {"Z0": 0, "Z1": min(flow.SHORT_NAME_MAX, int(z1 / CHAR_PX)), "Z2": int(z1 * Z2_ZOOM / CHAR_PX)}}
        if {k: v for k, v in folded.items() if v}:
            row["folded"] = {k: v for k, v in folded.items() if v}
        out[fid] = row
    return out


def strip_positions(row_map: dict[str, dict], fps: dict, strip_rows: int = SHOWN_ROWS) -> dict[str, dict]:
    out = {}
    for fid, row in row_map.items():
        s = fps.get(row["strip"])
        if not s:
            continue
        lines, cols = slots(row["shown"], strip_rows)
        h, w = round(s["h"] / lines, 1), round(s["w"] / cols, 1)
        for k, i in enumerate(row["ids"][:row["shown"]]):
            out[i] = {"in": s["id"], "x": round((k % cols) * w, 1), "y": round((k // cols) * h, 1), "w": w, "h": h}
    return out


def card_positions(card_list: list[dict], fps: dict, heads: dict[str, float] | None = None) -> tuple[dict[str, dict], dict[str, dict]]:
    pos, blocks = {}, {}
    by = collections.defaultdict(list)
    for c in card_list:
        by[c["in"]].append(c)
    for holder, cs in sorted(by.items()):
        f = fps[holder]
        w = round(max(min(f["w"] - 2 * CARD_PAD, CARD_W), 1.0), 1)
        top = (heads or {}).get(holder, CARD_PAD)
        for k, c in enumerate(cs[:CARDS_PER_MEMBER]):
            y = top + k * (CARD_H + CARD_GAP)
            if y + CARD_H <= f["h"]:
                pos[c["id"]] = {"in": holder, "x": CARD_PAD, "y": y, "w": w, "h": CARD_H}
        n = len(cs)
        blocks[holder] = {"mark": "!" if any(c["reach"] in WARN for c in cs) else "◈",
                          "count": f"{n} driver{'s' if n != 1 else ''}", "items": [c["id"] for c in cs]}
    return pos, blocks


def centre(addr: str, pos: dict, fps: dict) -> list[float] | None:
    p = pos.get(addr)
    if not p or p["in"] not in fps:
        return None
    h = fps[p["in"]]
    return [round(h["x"] + p["x"] + p["w"] / 2, 1), round(h["y"] + p["y"] + p["h"] / 2, 1)]


def routes(fl: dict, pos: dict, fps: dict) -> list[dict]:
    out = []
    for a in fl.get("activities") or []:
        hops, last = [], a["id"]
        for s in a.get("steps") or []:
            if s.get("via") != "api" or s.get("scope") != "exact" or len(s.get("devices") or []) != 1:
                continue
            dev = s["devices"][0]
            if dev != last:
                hops.append({"from": last, "to": dev, "via": "api"})
                last = dev
        pts = [centre(x, pos, fps) for x in [a["id"]] + [h["to"] for h in hops]]
        if hops and all(pts):
            out.append({"of": a["id"], "hops": hops, "pts": pts})
    return out


def plane_links(objs: list[dict], acts: list[dict], top_of_feature, fps: dict, chained: set[frozenset], origin_tile: str | None) -> list[dict]:
    feat = {a["id"]: top_of_feature(a["feature"]) if a["feature"] else origin_tile for a in acts}
    pairs: dict[tuple, list[str]] = collections.defaultdict(list)
    for o in objs:
        for w in o["writers"]:
            for r in o["readers"]:
                a, b = feat.get(w), feat.get(r)
                if a and b and a != b and a in fps and b in fps and frozenset((a, b)) not in chained:
                    pairs[tuple(sorted((a, b)))].append(o["id"])
    out = []
    for (a, b), items in sorted(pairs.items()):
        fa, fb = fps[a], fps[b]
        pa = [round(fa["x"] + fa["w"] / 2, 1), round(fa["y"] + fa["h"] / 2, 1)]
        pb = [round(fb["x"] + fb["w"] / 2, 1), round(fb["y"] + fb["h"] / 2, 1)]
        items = sorted(set(items))
        out.append({"a": a, "b": b, "kind": "msg", "items": items, "n": len(items), "pts": [pa, pb],
                    "through_origin": origin_tile in (a, b) or any(o["feature"] is None for o in objs if o["id"] in items)})
    return out


def own(module: str | None) -> bool:
    return str(module or "").startswith(OWN_TREE)


def roster(thr: list[dict], objs: list[dict], acts: list[dict]) -> dict:
    read = sorted((t for t in thr if isinstance(t.get("prio"), int)), key=lambda t: (t["prio"], t["id"]))
    with_thread = sum(1 for a in acts if a["thread"])
    return {"read": [{"id": t["id"], "prio": t["prio"], "basis": t.get("prio_basis") or "read"} for t in read],
            "not_read": sorted(t["id"] for t in thr if not isinstance(t.get("prio"), int)),
            "objects": sorted(o["id"] for o in objs if o["feature"] is None and own(o.get("module"))),
            "sdk_objects": sum(1 for o in objs if o["feature"] is None and not own(o.get("module"))),
            "init": [a["id"] for a in acts if a["kind"] == "init"],
            "coverage": f"{with_thread} of {len(acts)} rows have a thread"}


def lenses(acts: list[dict], card_list: list[dict]) -> list[dict]:
    bench = [a["id"] for a in acts if a["reach"] == "bench-only"] + [c["id"] for c in card_list if c["reach"] == "bench-only"]
    gone = [c["id"] for c in card_list if c["reach"] == "unreached"] + [a["id"] for a in acts if a["reach"] == "unreached"]
    holders = {c["id"]: c["in"] for c in card_list}
    out = []
    for lid, name, ids, note in (("bench-only", "Bench only", bench, flow.REACH_WORDS["bench-only"]),
                                 ("unreached", "Unreached", gone, flow.REACH_WORDS["unreached"])):
        marks = sorted(set(ids) | {holders[i] for i in ids if i in holders})
        out.append({"id": lid, "name": name, "on": False, "marks": marks, "count": len(set(ids)), "note": note})
    return out


CODE_LEVELS = {
    "Z0": (["feature-tile", "feature-link", "fw-strip", "strip-mark", "flow-cover", "lane-hop", "state-strip"], ["feature-name", "count"]),
    "Z1": (["feature-tile", "fw-strip", "activity-row", "group-outline", "periph-block", "driver-card", "block-mark", "api-chip",
            "plane-link", "state-strip", "lane-hop", "chain-ribbon"], ["feature-name", "activity-name", "trigger", "reach", "count", "group-name", "periph-name"]),
    "Z2": (["feature-tile", "fw-strip", "activity-row", "group-outline", "periph-block", "driver-card", "api-chip", "route", "state-strip"],
           ["activity-name", "trigger", "thread-tag", "state-tag", "reach", "rate", "group-name", "periph-name"]),
    "Z3": (["group-outline", "periph-block", "driver-card", "route"], ["activity-name", "reach", "group-name", "periph-name"]),
}
CODE_CORE_Z0 = (["group-block", "periph-block", "block-mark", "chain-ribbon"], ["group-name", "periph-name"])


def levels(levels_doc: list[dict], tiers) -> None:
    for lv in levels_doc:
        draw, label = CODE_LEVELS[lv["id"]]
        lv["planes"]["code"] = {"draw": list(draw), "label": list(label)}
        if lv["id"] == "Z0":
            lv["planes"]["code"]["by_tier"] = {t: ({"draw": draw + CODE_CORE_Z0[0], "label": label + CODE_CORE_Z0[1]} if t == "core"
                                                   else {"draw": list(draw), "label": list(label)}) for t in tiers}


def lane_hops(lane: dict) -> list[dict]:
    out = []
    marks = lane.get("marks") or []
    for k in range(len(marks) - 1):
        nxt = marks[k + 1]
        hop = nxt.get("hop")
        if nxt.get("label") == "MCU" and hop is None:
            code, via, basis = "not-traced", None, "the lanes meet at the MCU"
        elif hop is None:
            code, via, basis = "break", None, "no link the atlas reads closes this hop"
        elif hop.get("kind") in ("msg", "api"):
            code, via, basis = "closed", hop["kind"], hop.get("basis")
        else:
            code, via, basis = "not-traced", None, f"closed by {hop.get('kind')}, no traced flow link"
        out.append({"i": marks[k]["i"], "code": code, "via": via, "basis": basis})
    return out

