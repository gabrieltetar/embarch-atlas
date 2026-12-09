"""The binding and product planes' data: what each member footprint holds there, which settings belong to which
feature, how far each requirement is traced into the firmware, the interface items and the modes.

Everything is computed per build from the files the join already reads and written only to `graph.json`; a product
file never receives any of it.
"""
from __future__ import annotations

import collections
import re

from embarch_atlas import addresses

FW_ROOT = "fw:"
SHORT_NAME_MAX = 24
NODE_CHIPS = 2
CHIP_H = 22.0
CHIP_PAD = 8.0
CHIP_W = 160.0
SYMBOL = re.compile(r"\b[A-Z][A-Z0-9_]+\b")
CLASS_WORD = re.compile(r"[^A-Za-z0-9]+")
TRACED, LINKED, NO_CODE = "traced", "linked", "no-code"
ENGINEER = ("engineer-confirmed", "engineer-declared")


def vendor_name(label: str) -> str:
    return re.sub(r"_(S|NS)$", "", re.sub(r"^GLOBAL_", "", str(label)))


def node_class(path: str) -> str:
    base = path.rstrip("/").rsplit("/", 1)[-1].split("@", 1)[0]
    return CLASS_WORD.sub(" ", base).strip().upper()


def block_full_name(label: str, node: str | None, dt_nodes: dict) -> str:
    n = dt_nodes.get(node) if node else None
    labels = (n or {}).get("labels") or []
    if not labels:
        return vendor_name(label)
    cls = node_class(node)
    return f"{labels[0]} · {cls}" if cls else labels[0]


def short_block_name(full: str) -> str:
    if len(full) <= SHORT_NAME_MAX:
        return full
    head = full.split(" · ", 1)[0]
    return head if len(head) <= SHORT_NAME_MAX else head[:SHORT_NAME_MAX - 1] + "…"


def block_name(label: str, node: str | None, dt_nodes: dict) -> tuple[str, str]:
    return short_block_name(block_full_name(label, node, dt_nodes)), vendor_name(label)


def _module_dir(mod: str) -> str | None:
    if not mod.startswith("code:"):
        return None
    root, _, path = mod[5:].partition(":")
    if not path or re.search(r"\.[ch]$", path):
        return None
    return f"{root}:{path.rstrip('/')}/"


def _module_owners(features: list[dict], top_of: dict) -> dict[str, set[str]]:
    out: dict[str, set[str]] = collections.defaultdict(set)
    for f in features:
        for link in f.get("modules") or []:
            if not link.get("missing"):
                out[link["id"]].add(top_of.get(f["id"], f["id"]))
    return out


def settings(kconfig: dict | None, features: list[dict], top_of: dict) -> tuple[list[dict], int]:
    syms = (kconfig or {}).get("symbols") or {}
    owners = _module_owners(features, top_of)
    dirs = {d: (m, tops) for m, tops in owners.items() if (d := _module_dir(m))}
    chosen = {s: e for s, e in syms.items() if e.get("asg") or (any(str(a).startswith(FW_ROOT) for a in e.get("at") or [])
                                                                  and e.get("v") not in (None, ""))}
    home: dict[str, tuple[str | None, str, str, list[str]]] = {}
    for sym, e in sorted(chosen.items()):
        hits = [(d, m, tops) for d, (m, tops) in dirs.items() for a in e.get("at") or [] if str(a).startswith(d)]
        tops = set().union(*(t for _d, _m, t in hits)) if hits else set()
        if tops:
            mods = sorted({m for _d, m, _t in hits})
            feat = next(iter(tops)) if len(tops) == 1 else None
            home[sym] = (feat, "1", f"defined under {', '.join(sorted({d.rstrip('/') for d, _m, _t in hits}))}, a module of "
                                    + (feat if feat else "two features"), mods)
    for sym, e in sorted(chosen.items()):
        if sym in home:
            continue
        named = [s for s in SYMBOL.findall(str(e.get("dep") or "")) if s in home and home[s][0]]
        tops = {home[s][0] for s in named}
        if tops:
            feat = next(iter(tops)) if len(tops) == 1 else None
            home[sym] = (feat, "2", f"depends on {', '.join(sorted(named))}", sorted({m for s in named for m in home[s][3]}))
    out = []
    for sym in sorted(home):
        feat, rule, basis, mods = home[sym]
        e = syms[sym]
        out.append({"id": f"cfg:{sym}", "name": sym, "feature": feat, "prov": "deterministic", "value": _value(e),
                    "gates": mods, "rule": f"rule {rule}: {basis}"})
    return out, len(chosen) - len(home)


def _value(e: dict):
    v, t = e.get("v"), e.get("t")
    if t in ("int", "hex") and isinstance(v, str):
        try:
            return int(v, 0)
        except ValueError:
            return v
    return v


def requirement_cover(req: dict, features: dict[str, dict], children: dict[str, list[str]], homed: set[str],
                      acts: dict[str, dict], calls_nothing: set[str], shared: set[str] = frozenset()) -> dict:
    fids = [f for f in req.get("features") or [] if f in features]
    fam = {x for f in fids for x in [f, *children.get(f, [])]}
    circuit = bool(fam & homed)
    drafted = any(link["id"] == req["id"] and link.get("prov") not in ENGINEER
                  for f in fids for link in features[f].get("requirements") or [])
    mods = {link["id"] for f in fam for link in features[f].get("modules") or [] if not link.get("missing") and link["id"] not in shared}

    def doing(a: dict | None) -> bool:
        return bool(a) and a.get("reach") == "product" and a["id"] not in calls_nothing and bool(a.get("calls_out") or a.get("sinks"))

    claims = [c for f in fam for c in features[f].get("activities") or [] if req["id"] in (c.get("requirements") or [])]
    for c in claims:
        if c.get("prov") in ENGINEER and doing(acts.get(c["id"])):
            return {"circuit": circuit, "code": TRACED, "drafted": drafted, "by": c["id"]}
    drafted = drafted or any(c.get("prov") not in ENGINEER for c in claims)
    own = [a for a in acts.values() if a.get("feature") in fam]
    if not mods or (claims and not any(doing(acts.get(c["id"])) for c in claims)) or (own and not any(doing(a) for a in own)):
        return {"circuit": circuit, "code": NO_CODE, "drafted": drafted, "by": None}
    return {"circuit": circuit, "code": LINKED, "drafted": drafted, "by": None}


def shared_modules(features: list[dict], top_of: dict, origin: str | None) -> set[str]:
    owners = _module_owners(features, top_of)
    return {m for m, tops in owners.items() if len(tops) > 1 or (origin is not None and origin in tops)}


def ifc_items(fl: dict | None, fmods: dict[str, str]) -> tuple[list[dict], int]:
    items = (fl or {}).get("ifc") or []
    by_feat = collections.Counter(fmods.get(i.get("module") or "") for i in items)
    out, rest = [], 0
    for i in items:
        handlers = i.get("handlers") or []
        own = str(i.get("module") or "").startswith("code:" + FW_ROOT) or any(str(h[0] or "").startswith("code:" + FW_ROOT)
                                                                              for h in handlers)
        feat = fmods.get(i.get("module") or "")
        if not own and by_feat[feat] != 1:
            rest += 1
            continue
        if not addresses.well_formed(i["id"]):
            rest += 1
            continue
        out.append({"id": i["id"], "name": i.get("name") or i["id"].rsplit(":", 1)[-1], "feature": feat, "prov": "deterministic",
                    "kind": i.get("kind") or "table", "own": own,
                    "handlers": [h[1] for h in handlers if str(h[0] or "").startswith("code:" + FW_ROOT)] or [h[1] for h in handlers],
                    "ext": i.get("ext")})
    return out, rest


def modes(story: dict | None) -> list[dict]:
    out = []
    for m in (story or {}).get("modes") or []:
        out.append({"id": m["id"], "name": m["name"], "feature": None, "prov": m.get("prov") or "llm-unverified",
                    "status": m.get("status") or "proposed", "state": m.get("state"), "cite": m.get("cite"),
                    "requirements": list(m.get("requirements") or [])})
    return out


def chips(holder: dict, ids: list[str], top: float = CHIP_PAD) -> dict[str, dict]:
    out = {}
    w = round(max(min(holder["w"] - 2 * CHIP_PAD, CHIP_W), 1.0), 1)
    for k, i in enumerate(ids[:NODE_CHIPS]):
        y = top + k * (CHIP_H + 4)
        if y + CHIP_H > holder["h"]:
            break
        out[i] = {"in": holder["id"], "x": CHIP_PAD, "y": y, "w": w, "h": CHIP_H}
    return out


SHOWN = 3
PIN_CHIP_PX = 40.0
COUNT_PX = 130.0
COUNT_SHARE = 0.35
SETTING_CHIP_PX = 100.0
REQ_CHIP_PX = 110.0
MODE_CHIP_PX = 70.0
ROW_LINE = 14.0
TINTS = 6
NATURAL = re.compile(r"(\d+)")


def natural(i: str) -> list:
    return [int(x) if x.isdigit() else x for x in NATURAL.split(i)]


def descendants(fid: str, children: dict[str, list[str]]) -> set[str]:
    out, todo = set(), [fid]
    while todo:
        cur = todo.pop()
        if cur not in out:
            out.add(cur)
            todo += children.get(cur, [])
    return out


def _zoom(f: dict) -> float:
    from embarch_atlas import codeplane as C
    return C.px_width(f["w"], f["h"]) / f["w"] if f["w"] > 0 else 1.0


def count_box(f: dict, s: dict) -> dict[str, float]:
    w = round(min(COUNT_SHARE * s["w"], COUNT_PX / _zoom(f)), 1)
    return {"x": round(s["w"] - w, 1), "y": 0.0, "w": w, "h": s["h"]}


def _chars(f: dict, s: dict, shown: int) -> dict[str, int]:
    from embarch_atlas import codeplane as C
    z1 = (s["w"] - count_box(f, s)["w"]) * _zoom(f) / max(1, shown)
    return {"Z0": 0, "Z1": min(SHORT_NAME_MAX, int(z1 / C.CHAR_PX)), "Z2": int(z1 * C.Z2_ZOOM / C.CHAR_PX)}


def fit(f: dict, s: dict, n: int, chip_px: float, cap: int = SHOWN) -> int:
    room = (s["w"] - count_box(f, s)["w"]) * _zoom(f)
    return min(n, cap, max(1, int(room // chip_px))) if n else 0


def strip_positions(row_map: dict[str, dict], fps: dict) -> dict[str, dict]:
    out = {}
    for row in row_map.values():
        s = fps.get(row["strip"])
        if not s or not row["shown"]:
            continue
        w = round((s["w"] - row["count_box"]["w"]) / row["shown"], 1)
        for k, i in enumerate(row["ids"][:row["shown"]]):
            out[i] = {"in": s["id"], "x": round(k * w, 1), "y": 0.0, "w": w, "h": s["h"]}
    return out


def pinout(blocks: dict[str, dict], fps: dict, pin_feature: dict[str, str | None], tops: list[str]) -> dict:
    groups = []
    for holder in sorted((h for h, b in blocks.items() if fps.get(h, {}).get("kind") == "periph"),
                         key=lambda h: natural(fps[h].get("vendor") or h)):
        pins = sorted((i for i in blocks[holder].get("items") or [] if i.startswith("pin:")), key=natural)
        if pins:
            groups.append({"periph": holder, "name": fps[holder].get("name") or holder[7:], "pins": pins})
    used = [t for t in tops if any(pin_feature.get(p) == t for g in groups for p in g["pins"])]
    tint = {p: used.index(pin_feature[p]) % TINTS for g in groups for p in g["pins"] if pin_feature.get(p) in used}
    return {"groups": groups, "tint": tint, "tints": used}


def mismatches(problems: list[dict], held: set[str]) -> list[dict]:
    return [p for p in problems if p.get("sev") == "mis" and held & set(p.get("marks") or p.get("nodes") or [])]


def bind_rows(tiles: list[str], fps: dict, settings_rows: list[dict], blocks: dict[str, dict], problems: list[dict],
              origin: str | None, pins_out: dict, members: dict[str, set[str]]) -> dict[str, dict]:
    def under(h: str, fid: str) -> bool:
        cur = fps.get(h, {}).get("parent")
        while cur:
            if cur == fid:
                return True
            cur = fps.get(cur, {}).get("parent")
        return False

    out = {}
    for fid in tiles:
        f, strip = fps[fid], "strip:" + fid[5:]
        if strip not in fps:
            continue
        mine = [h for h in blocks if under(h, fid)]
        items = {i for h in mine for i in blocks[h].get("items") or []}
        pins = sorted(i for i in items if i.startswith("pin:"))
        nodes = sorted(i for i in items if i.startswith("dt:"))
        mis = [p["id"] for p in mismatches(problems, items | {m for h in mine for m in members.get(h, ())})]
        if fid == origin:
            ids = [p for g in pins_out["groups"] for p in g["pins"]]
            shown = fit(f, fps[strip], len(ids), PIN_CHIP_PX, len(ids))
            count = f"{len(ids)} pins · {len(pins_out['groups'])} peripherals" if ids else "no pin used"
        else:
            ids = [s["id"] for s in settings_rows if s["feature"] == fid]
            shown = fit(f, fps[strip], len(ids), SETTING_CHIP_PX)
            bits = [f"{n} {w}{'s' if n != 1 else ''}" for n, w in ((len(pins), "pin"), (len(nodes), "node"), (len(ids), "setting")) if n]
            count = " · ".join(bits) or "no pin, node or setting"
        if mis:
            count = f"{len(mis)} ✗ · {count}"
        row = {"strip": strip, "ids": ids, "shown": shown, "more": len(ids) - shown, "count": count,
               "chars": _chars(f, fps[strip], shown or 1), "count_box": count_box(f, fps[strip]), "mis": mis}
        if fid == origin:
            row.update({"groups": pins_out["groups"], "tint": pins_out["tint"], "tints": pins_out["tints"]})
        out[fid] = row
    return out


def bind_detail(blocks: dict[str, dict], fps: dict, pos_bind: dict[str, dict], problems: list[dict], pin_nodes: dict[str, dict],
                net_groups: dict[str, list[str]], members: dict[str, set[str]], net_name) -> None:
    for holder, b in blocks.items():
        f = fps.get(holder)
        if not f:
            continue
        items = set(b.get("items") or [])
        rows = [{"mis": p["id"], "title": p.get("title") or p["id"],
                 "sides": [{"src": r.get("src") or "", "says": r.get("says") or ""} for r in p.get("rows") or []]}
                for p in mismatches(problems, items | members.get(holder, set()))]
        if f["kind"] == "group":
            pins = sorted((i for i, n in pin_nodes.items() if holder in net_groups.get(n.get("net") or "", ())), key=natural)
        else:
            pins = sorted((i for i in items if i.startswith("pin:")), key=natural)
        for i in pins:
            n = pin_nodes.get(i) or {}
            uses = n.get("uses") or []
            rows.append({"pin": i, "net": net_name(n.get("net")), "func": next((u["func"] for u in uses if u.get("func")), None),
                         "uses": [f"{u.get('label') or u.get('node')}.{u.get('prop')}" for u in uses]})
        if not rows:
            continue
        b["rows"] = rows
        chips = [p for p in pos_bind.values() if p["in"] == holder]
        y = max([p["y"] + p["h"] for p in chips] + [CHIP_PAD]) + 4
        h = f["h"] - y - CHIP_PAD
        if h >= ROW_LINE:
            b["at"] = {"x": CHIP_PAD, "y": round(y, 1), "w": round(max(f["w"] - 2 * CHIP_PAD, 1.0), 1), "h": round(h, 1)}


def prod_rows(tiles: list[str], fps: dict, reqs: list[dict], children: dict[str, list[str]], origin: str | None,
              mode_rows: list[dict]) -> dict[str, dict]:
    home = {}
    for e in reqs:
        home[e["id"]] = next((x for x in e.get("features") or [] if "strip:" + x[5:] in fps), None)
    out = {}
    for fid in tiles:
        f, strip = fps[fid], "strip:" + fid[5:]
        if strip not in fps:
            continue
        fam = descendants(fid, children)
        mine = [e["id"] for e in reqs if home.get(e["id"]) == fid]
        allr = [e for e in reqs if fam & set(e.get("features") or [])]
        bar = collections.Counter((e.get("covered") or {}).get("code") or NO_CODE for e in allr)
        ids = ([m["id"] for m in mode_rows] if fid == origin else []) + mine
        shown = fit(f, fps[strip], len(ids), MODE_CHIP_PX if fid == origin and mode_rows else REQ_CHIP_PX)
        count = f"{bar[TRACED]} of {len(allr)} traced" if allr else "no requirement"
        if fid == origin and mode_rows:
            count = f"{len(mode_rows)} mode{'s' if len(mode_rows) != 1 else ''}" + (" · " + count if allr else "")
        out[fid] = {"strip": strip, "ids": ids, "shown": shown, "more": len(ids) - shown, "count": count,
                    "chars": _chars(f, fps[strip], shown or 1), "count_box": count_box(f, fps[strip]),
                    "bar": {k: bar[k] for k in (TRACED, LINKED, NO_CODE)},
                    "drafted": any((e.get("covered") or {}).get("drafted") for e in allr)}
    return out


BIND_LEVELS = {
    "Z0": (["feature-tile", "feature-link", "fw-strip"], ["feature-name", "count"]),
    "Z1": (["feature-tile", "fw-strip", "group-outline", "periph-block", "block-mark", "node-chip", "setting-chip", "pinout",
            "chain-ribbon"], ["feature-name", "count", "group-name", "periph-name"]),
    "Z2": (["feature-tile", "fw-strip", "group-outline", "periph-block", "node-chip", "setting-chip", "pinout", "pin-chip"],
           ["count", "group-name", "periph-name", "prop-value"]),
    "Z3": (["group-outline", "periph-block", "node-chip", "pin-chip"], ["group-name", "periph-name", "prop-value"]),
}
PROD_LEVELS = {
    "Z0": (["feature-tile", "feature-link", "fw-strip", "coverage-bar"], ["feature-name", "count"]),
    "Z1": (["feature-tile", "fw-strip", "req-card", "coverage-bar", "mode-chip", "group-outline", "periph-block", "chain-ribbon"],
           ["feature-name", "req-text", "count", "group-name", "periph-name"]),
    "Z2": (["feature-tile", "fw-strip", "req-card", "coverage-bar", "mode-chip", "group-outline", "periph-block"],
           ["req-text", "count", "group-name", "periph-name"]),
    "Z3": (["group-outline", "periph-block", "req-card"], ["req-text", "group-name", "periph-name"]),
}
CORE_Z0 = {"bind": (["group-block", "periph-block", "block-mark", "chain-ribbon"], ["group-name", "periph-name"]),
           "prod": (["group-block", "periph-block", "chain-ribbon"], ["group-name", "periph-name"])}


def levels(levels_doc: list[dict], tiers, planes: tuple[str, ...] = ("bind", "prod")) -> None:
    for plane in planes:
        table = BIND_LEVELS if plane == "bind" else PROD_LEVELS
        for lv in levels_doc:
            draw, label = table[lv["id"]]
            lv["planes"][plane] = {"draw": list(draw), "label": list(label)}
            if lv["id"] == "Z0":
                extra = CORE_Z0[plane]
                lv["planes"][plane]["by_tier"] = {t: ({"draw": draw + extra[0], "label": label + extra[1]} if t == "core"
                                                      else {"draw": list(draw), "label": list(label)}) for t in tiers}
