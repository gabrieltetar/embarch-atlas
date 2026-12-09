from __future__ import annotations

import json
from pathlib import Path

from . import features
from .common import read_json, write_json

SCHEMA = 1
FILE = "changes.json"
PART_FIELDS = ("value", "mpn", "dni")


def path(atlas: Path) -> Path:
    return Path(atlas) / FILE


def problem_key(p: dict) -> str:
    return f"{p.get('cls')}:" + ",".join(sorted(p.get("marks") or p.get("nodes") or []))


def previous(ad: Path, atlas: Path) -> Path | None:
    me = read_json(atlas / "atlas.json") if (atlas / "atlas.json").is_file() else {}
    created = me.get("created") or ""
    best = None
    for d in sorted((Path(ad) / "atlases").glob("*/atlas.json")):
        if d.parent.resolve() == Path(atlas).resolve() or not (d.parent / "graph.json").is_file():
            continue
        try:
            stamp = read_json(d)
        except (OSError, ValueError):
            continue
        c = stamp.get("created") or ""
        if c <= created and (best is None or c > best[0]):
            best = (c, d.parent)
    return best[1] if best else None


def _load(atlas: Path, name: str) -> dict:
    p = Path(atlas) / name
    try:
        return read_json(p) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def _tool(stamp: dict) -> str | None:
    t = stamp.get("tool") or {}
    return t.get("git") or t.get("version")


def _parts(g: dict) -> dict[str, dict]:
    out = {}
    for n in g.get("nodes") or []:
        if n.get("kind") == "part":
            nets = sorted(f"{p.get('n')}={p.get('net')}" for p in (n.get("sym") or {}).get("pins") or [])
            out[n["id"]] = {"value": n.get("value"), "mpn": n.get("mpn"), "dni": bool(n.get("dni")), "pins": nets}
    return out


def _gained(a: set, b: set, fields: tuple) -> dict:
    return {"gained": [dict(zip(fields, x)) for x in sorted(b - a)], "lost": [dict(zip(fields, x)) for x in sorted(a - b)]}


def _chain_links(chain: dict) -> set[tuple]:
    return {(l["from"], l["to"], l["kind"]) for links in (chain.get("groups") or {}).values() for l in links}


def _renames(a: dict[str, dict], b: dict[str, dict], key) -> list[dict]:
    gone = {key(x): i for i, x in b.items() if i not in a}
    out = []
    for i, x in sorted(a.items()):
        if i not in b and key(x) in gone:
            out.append({"was": gone.pop(key(x)), "now": i})
    return out


def flow_changes(fa: dict, fb: dict) -> tuple[dict, dict]:
    if not fa or not fb:
        return {"added": [], "removed": [], "aliases": [], "reach_changed": [], "reaches_changed": []}, \
            {"added": [], "removed": [], "aliases": []}
    aa = {x["id"]: x for x in fa.get("activities") or []}
    ab = {x["id"]: x for x in fb.get("activities") or []}
    act_alias = _renames(aa, ab, lambda x: tuple(sorted(tuple(f) for f in x.get("fns") or [])))
    ta = {x["id"]: x for x in fa.get("threads") or []}
    tb = {x["id"]: x for x in fb.get("threads") or []}
    thr_alias = _renames(ta, tb, lambda x: (tuple(x.get("entry") or []), tuple(x.get("created_in") or [])))
    was_of = {r["now"]: r["was"] for r in act_alias}
    reach, reaches = [], []
    for i, x in sorted(aa.items()):
        old = ab.get(was_of.get(i, i))
        if not old:
            continue
        if old.get("reach") != x.get("reach"):
            reach.append({"id": i, "was": old.get("reach"), "now": x.get("reach")})
        if sorted(old.get("modules") or []) != sorted(x.get("modules") or []):
            reaches.append(i)
    acts = {"added": sorted(set(aa) - set(ab) - set(was_of)), "removed": sorted(set(ab) - set(aa) - {r["was"] for r in act_alias}),
            "aliases": act_alias, "reach_changed": reach, "reaches_changed": reaches}
    thr_now = {r["now"] for r in thr_alias}
    thrs = {"added": sorted(set(ta) - set(tb) - thr_now), "removed": sorted(set(tb) - set(ta) - {r["was"] for r in thr_alias}),
            "aliases": thr_alias}
    return acts, thrs


def compute(atlas: Path, base: Path) -> dict:
    g, b = _load(atlas, "graph.json"), _load(base, "graph.json")
    sa, sb = _load(atlas, "atlas.json"), _load(base, "atlas.json")
    ca, cb = _load(atlas, "chain.json"), _load(base, "chain.json")
    oa, ob = _load(atlas, "organize.json"), _load(base, "organize.json")
    warnings = []
    ta, tb = _tool(sa), _tool(sb)
    if ta and tb and ta != tb:
        warnings.append(f"the two atlases were built by different embarch-atlas versions ({tb} and {ta}); "
                        "a difference below may come from the tool and not from the board or the firmware")
    entities: dict[str, dict] = {}
    pa, pb = _parts(g), _parts(b)
    base_nets = set(b.get("nets") or {})
    back = {k: old for k, n in (g.get("nets") or {}).items() if k not in base_nets for old in n.get("aliases") or [] if old in base_nets}
    for rec in pa.values():
        rec["pins"] = sorted("=".join([x.split("=", 1)[0], back.get(x.split("=", 1)[1], x.split("=", 1)[1])]) for x in rec["pins"])
    changed = []
    for i in sorted(set(pa) & set(pb)):
        diffs = [{"field": f, "was": pb[i][f], "now": pa[i][f]} for f in PART_FIELDS if pa[i][f] != pb[i][f]]
        if pa[i]["pins"] != pb[i]["pins"]:
            diffs.append({"field": "pins", "was": len(pb[i]["pins"]), "now": len(pa[i]["pins"])})
        if diffs:
            changed.append({"id": i, "changes": diffs})
            entities[i] = {"kind": "changed", "was": {d["field"]: d["was"] for d in diffs}, "now": {d["field"]: d["now"] for d in diffs},
                           "why": None}
    for i in sorted(set(pb) - set(pa)):
        entities[i] = {"kind": "removed", "was": i.rsplit(":", 1)[-1], "now": None, "why": None}
    for i in sorted(set(pa) - set(pb)):
        entities[i] = {"kind": "added", "was": None, "now": i.rsplit(":", 1)[-1], "why": None}
    na, nb = set((g.get("nets") or {})), set((b.get("nets") or {}))
    renamed = []
    for k in sorted(na - nb):
        for old in (g["nets"][k].get("aliases") or []):
            if old in nb - na:
                renamed.append({"was": f"net:{old}", "now": f"net:{k}"})
                entities[f"net:{k}"] = {"kind": "renamed", "was": f"net:{old}", "now": f"net:{k}", "why": "an auto-named net renamed by a rework"}
    gone_names = {r["was"][4:] for r in renamed}
    new_names = {r["now"][4:] for r in renamed}
    ga = {x["id"]: x for x in g.get("groups") or []}
    gb = {x["id"]: x for x in b.get("groups") or []}
    alias_b = {a: x["id"] for x in gb.values() for a in x.get("aliases") or []}

    def base_group(gid: str, aliases: list[str]) -> dict | None:
        for i in [gid] + list(aliases):
            hit = gb.get(i) or gb.get(alias_b.get(i, ""))
            if hit:
                return hit
        return None

    members_changed, homes = [], []
    seen_base = set()
    for gid, x in sorted(ga.items()):
        old = base_group(gid, x.get("aliases") or [])
        if old is None:
            entities.setdefault(gid, {"kind": "added", "was": None, "now": x["name"], "why": None})
            continue
        seen_base.add(old["id"])
        ma = {m["id"] for m in x["members"] if not m["missing"]}
        mb = {m["id"] for m in old["members"] if not m["missing"]}
        if ma != mb:
            members_changed.append({"id": gid, "added": sorted(ma - mb), "removed": sorted(mb - ma)})
            entities.setdefault(gid, {"kind": "changed", "was": sorted(mb - ma), "now": sorted(ma - mb), "why": "members changed"})
        ha = (x.get("home") or {}).get("feature")
        hb = (old.get("home") or {}).get("feature")
        if ha != hb:
            la = features.chain_targets((ca.get("groups") or {}).get(gid, []))
            lb = features.chain_targets((cb.get("groups") or {}).get(old["id"], []))
            why, link = None, None
            declared = {l["id"] for f in b.get("features") or [] if f["id"] in (ha, hb) for k in ("modules", "dt")
                        for l in f.get(k) or [] if l.get("prov") != "deterministic"}
            if lb - la:
                t = sorted(lb - la, key=lambda x: (x not in declared, x))[0]
                why, link = f"its chain no longer reaches {t} in this build", {"from": gid, "to": t, "kind": "lost"}
            elif la - lb:
                t = sorted(la - lb, key=lambda x: (x not in declared, x))[0]
                why, link = f"its chain now reaches {t}", {"from": gid, "to": t, "kind": "gained"}
            homes.append({"id": gid, "was": hb, "now": ha, "why": why, "link": link})
            entities[gid] = {"kind": "moved", "was": hb, "now": ha, "why": why}
    for gid in sorted(set(gb) - seen_base):
        entities.setdefault(gid, {"kind": "removed", "was": gb[gid]["name"], "now": None, "why": None})
    fa = {(f["id"], k, l["id"]) for f in g.get("features") or [] for k in ("modules", "dt") for l in f.get(k) or [] if not l.get("missing")}
    fb = {(f["id"], k, l["id"]) for f in b.get("features") or [] for k in ("modules", "dt") for l in f.get(k) or [] if not l.get("missing")}
    hops = []
    sb_ = {(c["id"], s["label"]): s.get("hop") for c in ob.get("chains") or [] for s in c["stages"]}
    for c in oa.get("chains") or []:
        for s in c["stages"]:
            was = sb_.get((c["id"], s["label"]), "absent")
            if was != "absent" and bool(was) != bool(s.get("hop")):
                hops.append({"chain": c["id"], "stage": s["label"], "was": was, "now": s.get("hop")})
    sup_a = {(s["net"], s.get("source") or "", s["scope"]) for s in ca.get("supplies") or []}
    sup_b = {(s["net"], s.get("source") or "", s["scope"]) for s in cb.get("supplies") or []}
    per_a = {(p["id"], f["id"], p["scope"]) for p in ca.get("peripherals") or [] for f in p.get("features") or []}
    per_b = {(p["id"], f["id"], p["scope"]) for p in cb.get("peripherals") or [] for f in p.get("features") or []}
    tiles = []
    oa_, ob_ = (g.get("map") or {}).get("origin"), (b.get("map") or {}).get("origin")
    if oa_ and ob_:
        fpa = {f["id"]: f for f in (g.get("map") or {}).get("footprints") or [] if f["parent"] is None}
        fpb = {f["id"]: f for f in (b.get("map") or {}).get("footprints") or [] if f["parent"] is None}
        for t in sorted(set(fpa) & set(fpb)):
            if t.startswith("map:"):
                continue
            ra = (fpa[t]["x"] - oa_["x"], fpa[t]["y"] - oa_["y"])
            rb = (fpb[t]["x"] - ob_["x"], fpb[t]["y"] - ob_["y"])
            if ra != rb:
                tiles.append({"id": t, "was": list(rb), "now": list(ra)})
    ka = {problem_key(p) for p in g.get("problems") or []}
    kb = {problem_key(p) for p in b.get("problems") or []}
    acts, thrs = flow_changes(_load(atlas, "flow.json"), _load(base, "flow.json"))
    for i in acts["added"] + thrs["added"]:
        entities[i] = {"kind": "added", "was": None, "now": i.split(":", 1)[1], "why": None}
    for i in acts["removed"] + thrs["removed"]:
        entities[i] = {"kind": "removed", "was": i.split(":", 1)[1], "now": None, "why": None}
    for r in acts["aliases"] + thrs["aliases"]:
        entities[r["now"]] = {"kind": "renamed", "was": r["was"], "now": r["now"], "why": "its entry function is the same"}
    for r in acts["reach_changed"]:
        entities.setdefault(r["id"], {"kind": "changed", "was": {"reach": r["was"]}, "now": {"reach": r["now"]}, "why": "reach class"})
    return {"schema": SCHEMA, "atlas": sa.get("id") or Path(atlas).name, "base": sb.get("id") or Path(base).name,
            "tools": {"atlas": ta, "base": tb}, "warnings": warnings,
            "parts": {"added": sorted(set(pa) - set(pb)), "removed": sorted(set(pb) - set(pa)), "changed": changed},
            "nets": {"renamed": renamed, "added": sorted(f"net:{k}" for k in na - nb if k not in new_names),
                     "removed": sorted(f"net:{k}" for k in nb - na if k not in gone_names)},
            "groups": {"added": sorted(set(ga) - {x for x in ga if base_group(x, ga[x].get("aliases") or [])}),
                       "removed": sorted(set(gb) - seen_base), "members_changed": members_changed},
            "homes": homes,
            "feature_links": _gained(fb, fa, ("from", "kind", "to")),
            "chain_links": _gained(_chain_links(cb), _chain_links(ca), ("from", "to", "kind")),
            "supplies": _gained(sup_b, sup_a, ("from", "to", "kind")),
            "peripherals": _gained(per_b, per_a, ("from", "to", "kind")),
            "hops": hops, "tiles": tiles,
            "problems": {"gained": sorted(ka - kb), "cleared": sorted(kb - ka)},
            "activities": acts, "threads": thrs,
            "entities": dict(sorted(entities.items())),
            **_platform(atlas, base)}


def _platform(atlas: Path, base: Path) -> dict:
    from .bindingdiff import platform_block
    from .platformview import headline
    block = platform_block(base, atlas)
    if block is None:
        return {}
    sa, sb = _load(atlas, "atlas.json"), _load(base, "atlas.json")
    return {"platform": {"moved": block["moved"], "from": headline(sb["platform"]), "to": headline(sa["platform"]),
                         "projects": [{"name": x["name"], "from": x["from"], "to": x["to"]} for x in block["projects"]],
                         "bindings": len(block["bindings"])}}


def empty(atlas_id: str) -> dict:
    return {"schema": SCHEMA, "atlas": atlas_id, "base": None, "tools": {"atlas": None, "base": None},
            "warnings": ["no base atlas to compare with"], "parts": {"added": [], "removed": [], "changed": []},
            "nets": {"renamed": [], "added": [], "removed": []}, "groups": {"added": [], "removed": [], "members_changed": []},
            "homes": [], "feature_links": {"gained": [], "lost": []}, "chain_links": {"gained": [], "lost": []},
            "supplies": {"gained": [], "lost": []}, "peripherals": {"gained": [], "lost": []}, "hops": [], "tiles": [],
            "problems": {"gained": [], "cleared": []}, "activities": flow_changes({}, {})[0], "threads": flow_changes({}, {})[1],
            "entities": {}}


def write(atlas: Path, doc: dict) -> Path:
    write_json(path(atlas), doc)
    return path(atlas)


def dumps(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True)


def apply(graph: dict, rows: dict, doc: dict, tombs: dict, base_graph: dict | None) -> None:
    if not doc.get("base"):
        graph["changes"] = None
        return
    ents = doc["entities"]
    graph["changes"] = {"base": doc["base"], "warnings": list(doc["warnings"]), "entities": ents}
    nodes = {n["id"] for n in graph["nodes"]}
    groups = {g["id"] for g in graph.get("groups") or []}
    feats = {f["id"] for f in graph.get("features") or []}
    nets = {f"net:{k}" for k in graph.get("nets") or {}}
    nets |= {x["id"] for k in ("activities", "threads") for x in graph.get(k) or []}
    live = [a for a, e in ents.items() if e["kind"] != "removed" and (a in nodes or a in groups or a in feats or a in nets)]
    graph["map"]["lenses"].append({"id": "changed", "name": f"Changed since {doc['base']}", "on": False, "marks": sorted(live),
                                   "count": len(live), "note": doc["warnings"][0] if doc["warnings"] else None})
    fps = {f["id"]: f for f in graph["map"]["footprints"]}
    base_nodes = {n["id"]: n for n in (base_graph or {}).get("nodes") or []}
    base_groups = {g["id"]: g for g in (base_graph or {}).get("groups") or []}
    ghosts = []
    for a, e in sorted(ents.items()):
        if e["kind"] != "removed":
            continue
        t = tombs.get(a)
        if a.startswith("hw:"):
            sym = (base_nodes.get(a) or {}).get("sym") or {}
            w, h = float(sym.get("w") or 20), float(sym.get("h") or 20)
            if t and t.get("in") in fps:
                box = fps[t["in"]]
                ghosts.append({"id": a, "kind": "part", "in": t["in"], "x": round(box["x"] + t["x"], 1), "y": round(box["y"] + t["y"], 1),
                               "w": w, "h": h, "name": a.rsplit(":", 1)[-1]})
        elif a.startswith("grp:") and t and "w" in t:
            ghosts.append({"id": a, "kind": "group", "in": t.get("in") if t.get("in") in fps else None, "x": t["x"], "y": t["y"],
                           "w": t["w"], "h": t["h"], "name": (base_groups.get(a) or {}).get("name") or a.rsplit(":", 1)[-1]})
    base_acts = {x["id"]: x for x in (base_graph or {}).get("activities") or []}
    origin = (graph["map"].get("origin") or {}).get("tile")
    for a, e in sorted(ents.items()):
        if e["kind"] != "removed" or not a.startswith("act:"):
            continue
        was = base_acts.get(a) or {}
        tile = was.get("feature") if was.get("feature") in fps else origin
        strip = fps.get("strip:" + tile[5:]) if tile else None
        if strip:
            ghosts.append({"id": a, "kind": "activity", "in": strip["id"], "x": strip["x"], "y": strip["y"], "w": strip["w"],
                           "h": strip["h"], "name": was.get("name") or a[4:]})
    graph["map"]["ghosts"] = ghosts
    for a, row in rows.items():
        if a in ents and ents[a]["kind"] != "removed" and row["mark"] != "!":
            row["mark"] = "Δ"
        for move in ("up", "down", "above", "below", "next", "prev", "beside", "flags"):
            for p in row[move]:
                if p[0] in ents and p[2] != "!":
                    p[2] = "Δ"
    hw = [a for a in doc["parts"]["added"] + [c["id"] for c in doc["parts"]["changed"]] if a in nodes]
    hw += [r["now"] for r in doc["nets"]["renamed"] if r["now"] in nets]
    if hw or doc["parts"]["removed"]:
        for p in graph.get("planes") or []:
            if p["id"] == "sch":
                p["state"] = "moved"
                p["moved"] = sorted(set(hw))
                p["reason"] = (f"since {doc['base']}: {len(doc['parts']['added'])} parts added, {len(doc['parts']['removed'])} removed, "
                               f"{len(doc['parts']['changed'])} changed, {len(doc['nets']['renamed'])} nets renamed")
