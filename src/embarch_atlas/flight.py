"""Work in flight (DESIGN.md "Work in flight"): `atlases/<id>/flight.json`, derived from the firmware repo's local refs
and git objects, never from a fetch. It keeps the third kind of fact apart: a build fact lives in graph.json, a product
claim in story.json, a ref fact here and nowhere else. The tab and the lookups overlay it at read time; remove the file
and the atlas is exactly what it was. Every reader checks `refs_key` and rebuilds a stale ledger before printing."""
from __future__ import annotations

import json
import os
import posixpath
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import common, flightmap, flightrefs
from .common import read_json, write_json
from .flightrefs import GitError

NAME = "flight.json"
TAG = "in flight, not in the built commit"
GHOST_W, GHOST_H, GHOST_GAP = 96.0, 14.0, 4.0
STRIP = "map:flight-unassigned"
STRIP_MAX = 48
KIND_ORDER = ("module", "dt", "activity", "kconfig")
HOP_RISE = 12.0
MARK = {"pointer": "⇡", "hop": "⇢"}
VOCAB = {"states": ["in-flight", "landed-unbuilt"], "token": "flight", "hatch": "diagonal",
         "marks": dict(MARK), "evidence": ["path", "text", "built"]}


def path(atlas: Path) -> Path:
    return Path(atlas) / NAME


def load(atlas: Path | None) -> dict | None:
    if atlas is None or not path(atlas).is_file():
        return None
    try:
        return read_json(path(atlas))
    except (OSError, ValueError):
        return None


def _cfg(ad: Path) -> dict:
    from . import project
    try:
        return project.load_config(ad)
    except (FileNotFoundError, OSError, ValueError):
        return {}


def fw_of(ad: Path, atlas: Path, fw: Path | None = None) -> Path | None:
    from . import project
    cands = [fw] if fw else []
    cfg = _cfg(ad)
    if (cfg.get("project") or {}).get("fw"):
        cands.append(Path(cfg["project"]["fw"]))
    stamp = _json(Path(atlas) / "atlas.json") or {}
    if (stamp.get("build") or {}).get("fw"):
        cands.append(Path(stamp["build"]["fw"]))
    cands.append(project.configured_fw(ad, cfg))
    for c in cands:
        if c and Path(c).is_dir() and flightrefs.is_repo(Path(c)):
            return Path(c)
    return None


def _json(p: Path) -> Any:
    try:
        return read_json(p)
    except (OSError, ValueError):
        return None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _features(ad: Path, graph: dict) -> dict:
    from . import features as featmod
    by: dict[str, dict] = {}
    for f in (featmod.load(ad) or {}).get("features") or []:
        by[f["id"]] = {"id": f["id"], "parent": f.get("parent"), "name": f.get("name"),
                       "modules": list(f.get("modules") or []), "dt": list(f.get("dt") or [])}
    for f in graph.get("features") or []:
        cur = by.setdefault(f["id"], {"id": f["id"], "parent": f.get("parent"), "name": f.get("name"), "modules": [], "dt": []})
        have = {m["id"] for m in cur["modules"]}
        cur["modules"] += [m for m in f.get("modules") or [] if m["id"] not in have]
        have = {d["id"] for d in cur["dt"]}
        cur["dt"] += [d for d in f.get("dt") or [] if d["id"] not in have]
        cur["peripherals"] = [p["id"] for p in f.get("peripherals") or []]
    return {"features": list(by.values())}


def compute(ad: Path, atlas: Path, fw: Path | None = None, all_refs: bool = False, now: str | None = None) -> dict | None:
    ad, atlas = Path(ad), Path(atlas)
    repo = fw_of(ad, atlas, fw)
    stamp = _json(atlas / "atlas.json") or {}
    commit = stamp.get("commit")
    if repo is None or not flightrefs.has_commit(repo, commit):
        return None
    cfg = _cfg(ad)
    prev = load(atlas)
    cen = flightrefs.census(repo, commit, cfg)
    conf = cen["conf"]
    graph = _json(atlas / "graph.json") or {}
    feats = _features(ad, graph)
    ctx = flightmap.Ctx(repo, commit, graph, feats, stamp, _json(atlas / "kconfig.json"), _json(atlas / "flow.json"),
                        _json(atlas / "dt.json"))
    refs: list[flightrefs.Ref] = cen["refs"]
    trunk = cen["trunk"]
    flying = sorted([r for r in refs if r.state == "in-flight"], key=lambda r: (-r.date, r.name))
    cap = None if all_refs else conf["max_refs"]
    drawn = flying if cap is None else flying[:cap]
    rest = [] if cap is None else flying[cap:]
    rows = ([trunk] if trunk and cen["trunk_ahead"] else []) + drawn
    slug = flightrefs.slugs([r.name for r in rows])
    by_name = {r.name: r for r in rows}
    prev_rows = {r["ref"]: r for r in (prev or {}).get("refs") or []}
    out_refs = []
    for r in rows:
        base = r.base
        if r.stack_on and r.stack_on in by_name:
            base = by_name[r.stack_on].tip
        rm = flightmap.map_ref(ctx, slug[r.name], r.tip, base)
        out_refs.append(_row(r, slug, rm, prev_rows.get(r.name), repo, cen))
    _also_on(out_refs)
    org = _json(atlas / "organize.json") or {}
    builds = built_atlases(ad)
    for row in out_refs:
        row["closes"] = closes(row, org, feats, graph)
        built_rung(row, builds.get(row["ref"]), org, repo)
    doc = {
        "schema": 1, "atlas": atlas.name, "commit": commit[:12], "commit_on_trunk": cen["on_trunk"],
        "commit_ref": cen["commit_ref"],
        "trunk": ({"ref": trunk.name, "tip": trunk.tip[:12], "ahead": cen["trunk_ahead"], "behind": cen["trunk_behind"]}
                  if trunk else None),
        "refs_key": cen["key"], "read": now or _now(), "note": flightmap.NOTE,
        "config": {k: conf[k] for k in ("exclude", "dormant_days", "max_refs")},
        "counts": {"refs": len(refs), **{s: sum(1 for r in refs if r.state == s) for s in flightrefs.STATES}},
        "refs": out_refs,
        "landed_unbuilt": [_listed(r) for r in refs if r.state == "landed-unbuilt" and r is not trunk],
        "skipped": [_listed(r) for r in refs if r.state in ("skipped", "duplicate") and not (r.state == "duplicate" and r.of in by_name)],
        "dormant": [_listed(r) for r in refs if r.state == "dormant"],
        "landed": [_listed(r) for r in refs if r.state == "landed"],
        "more": len(rest), "more_refs": [r.name for r in rest],
        "answers": {}, "lens": {"on": False, "count": 0, "marks": [], "reason": ""},
        "strips": [], "ghosts": [], "marks": [], "hops": [], "near": {},
        "errors": [] if trunk else ["no trunk found (atlas.toml [flight] trunk, origin/HEAD, origin/main, main, master)"],
    }
    doc["answers"] = answer_states(ad, repo, doc, refs, trunk)
    layout(doc, graph)
    return doc


def _listed(r: flightrefs.Ref) -> dict:
    out = {"ref": r.name, "tip": r.tip[:12], "reason": r.reason or {"landed-unbuilt": "on the trunk, not built",
                                                                     "dormant": "dormant"}.get(r.state, r.state)}
    if r.pattern:
        out["pattern"] = r.pattern
    if r.state == "dormant":
        out["last_commit"] = r.day
    if r.of:
        out["of"] = r.of
    return out


def _row(r: flightrefs.Ref, slug: dict, rm: flightmap.RefMap, prev: dict | None, repo: Path, cen: dict) -> dict:
    was, rebased = None, False
    if prev:
        if prev.get("tip") and not r.tip.startswith(prev["tip"]):
            was = prev["tip"]
            try:
                rebased = not flightrefs.is_ancestor(repo, prev["tip"], r.tip)
            except GitError:
                rebased = True
        else:
            was, rebased = prev.get("was_tip"), bool(prev.get("rebased"))
    counts: dict[str, int] = {}
    for f in rm.files:
        counts[f["class"]] = counts.get(f["class"], 0) + 1
    files = sorted(rm.files, key=lambda f: (f["class"] != "product", f["path"]))
    return {"id": f"flight:{slug[r.name]}", "ref": r.name, "aliases": list(r.aliases), "state": r.state,
            "local": r.local, "tip": r.tip[:12], "was_tip": was, "rebased": rebased, "base": (r.base or r.tip)[:12],
            "ahead": r.ahead, "behind": r.behind, "last_commit": r.day, "subject": r.subject[:120],
            "stack_on": f"flight:{slug[r.stack_on]}" if r.stack_on and r.stack_on in slug else None,
            "upstream_gone": r.gone, "work_item": None, "evidence": rm.evidence, "built_atlas": None,
            "errors": rm.errors, "counts": counts, "files": files[:400], "files_more": max(0, len(files) - 400),
            "entities": sorted(rm.entities.values(), key=lambda e: (e["kind"], e["id"])), "links": rm.links, "closes": []}


def _also_on(rows: list[dict]) -> None:
    by = {r["id"]: r for r in rows}
    above: dict[str, list[str]] = {r["id"]: [] for r in rows}
    for r in rows:
        p, seen = r["stack_on"], 0
        while p and p in by and seen < 16:
            above[p].append(r["id"])
            p, seen = by[p]["stack_on"], seen + 1
    for r in rows:
        for e in r["entities"]:
            e["also_on"] = sorted(above[r["id"]])


def _side(stage: dict, feats: dict, graph: dict) -> tuple[str | None, set[str]]:
    at = stage.get("resolved") or stage.get("at") or ""
    if at.startswith("ext:"):
        return None, set()
    by = {f["id"]: f for f in feats["features"]}
    fid = at if at.startswith("feat:") else stage.get("home")
    out = {at}
    if at.startswith("periph:"):
        node = next((n for n in graph.get("nodes") or [] if n.get("id") == at), None)
        dt = graph.get("entities") or []
        if node and node.get("node"):
            out |= {e["id"] for e in dt if e.get("path") == node["node"] or e.get("node") == node["node"]}
        for f in by.values():
            if at in (f.get("peripherals") or []):
                out |= {m["id"] for m in f["modules"] if m["id"].startswith("code:zephyr:drivers")}
    if fid and fid in by:
        todo = [fid]
        while todo:
            f = by.get(todo.pop())
            if not f:
                continue
            out |= {m["id"] for m in f["modules"]} | {d["id"] for d in f["dt"]} | set(f.get("peripherals") or [])
            todo += [c["id"] for c in by.values() if c.get("parent") == f["id"]]
    return fid, out


def _label(addr: str) -> str:
    return posixpath.basename(addr.split(":", 2)[-1].rstrip("/")) if addr.startswith("code:") else addr.split(":", 1)[-1]


def _say(hub: str, links: list[dict]) -> str:
    inc = [posixpath.basename(l["text"].split('"')[1] if '"' in l["text"] else l["to"]) if l["kind"] == "include" else _label(l["to"])
           for l in links]
    kinds = {l["kind"] for l in links}
    verb = "includes" if kinds == {"include"} else ("calls into" if kinds == {"call"} else "links")
    names = list(dict.fromkeys(inc))
    return f"{_label(hub)} {verb} {' and '.join(names[:3])}"


def closes(row: dict, org: dict, feats: dict, graph: dict) -> list[dict]:
    out = []
    mine = {e["id"]: e for e in row["entities"]}
    for c in org.get("chains") or []:
        st = c.get("stages") or []
        for k in range(1, len(st)):
            a, b = st[k - 1], st[k]
            if b.get("hop") is not None or a.get("missing") or b.get("missing"):
                continue
            fa, sa = _side(a, feats, graph)
            fb, sb = _side(b, feats, graph)
            if not sa or not sb:
                continue
            sa |= {e for e, v in mine.items() if fa and v["feature"] == fa}
            sb |= {e for e, v in mine.items() if fb and v["feature"] == fb}
            hit = None
            by_from: dict[str, list[dict]] = {}
            for l in row["links"]:
                by_from.setdefault(l["from"], []).append(l)
            for frm, ls in by_from.items():
                ta = [l for l in ls if l["to"] in sa]
                tb = [l for l in ls if l["to"] in sb]
                if ta and tb:
                    hit = (frm, ta[:1] + tb[:1])
                    break
            if not hit:
                for l in row["links"]:
                    if (l["from"] in sa and l["to"] in sb) or (l["from"] in sb and l["to"] in sa):
                        hit = (l["from"], [l])
                        break
            label = f"{a['label']} ⌿ {b['label']}"
            trail = None if hit else _trail(row, mine, sa, sb)
            base = {"chain": c["id"], "stage": k, "from": a.get("resolved") or a["at"], "to": b.get("resolved") or b["at"],
                    "label": label}
            if hit:
                out.append({**base, "evidence": "link", "basis": _say(hit[0], hit[1])})
                continue
            if trail:
                inner = ", ".join(_label(x) for x in trail[1:-1])
                out.append({**base, "evidence": "link", "basis": f"adds {inner}, which link {_label(trail[0])} to "
                            f"{_label(trail[-1])} by text ({len(trail) - 1} includes or calls)"})
                continue
            touched_a = [e for e, v in mine.items() if v["kind"] == "module" and v["class"] == "product" and e in sa]
            touched_b = [e for e, v in mine.items() if v["kind"] == "module" and v["class"] == "product" and e in sb]
            if touched_a and touched_b:
                out.append({**base, "evidence": "both-sides",
                            "basis": f"touches {_label(touched_a[0])} and {_label(touched_b[0])}; no link read"})
    return out


TRAIL_HOPS = 4


def _trail(row: dict, mine: dict, sa: set[str], sb: set[str]) -> list[str] | None:
    inner = {e for e, v in mine.items() if v["kind"] == "module" and v["change"] == "added" and e not in sa and e not in sb}
    nbr: dict[str, set[str]] = {}
    for l in row["links"]:
        if l["kind"] in ("include", "call") and l["from"] != l["to"]:
            nbr.setdefault(l["from"], set()).add(l["to"])
            nbr.setdefault(l["to"], set()).add(l["from"])
    starts = sorted(x for x in nbr if x in sa)
    prev: dict[str, str | None] = {s: None for s in starts}
    frontier = list(starts)
    for _depth in range(TRAIL_HOPS):
        nxt = []
        for x in frontier:
            for y in sorted(nbr.get(x, ())):
                if y in prev:
                    continue
                if y in sb and x in inner:
                    path = [y, x]
                    while prev[path[-1]] is not None:
                        path.append(prev[path[-1]])
                    return list(reversed(path))
                if y in inner:
                    prev[y] = x
                    nxt.append(y)
        frontier = nxt
    return None


def built_atlases(ad: Path) -> dict[str, list[tuple[str, dict]]]:
    out: dict[str, list[tuple[str, dict]]] = {}
    for st in sorted(Path(ad).glob("atlases/*/atlas.json")):
        stamp = _json(st) or {}
        of = stamp.get("flight_of") or {}
        if of.get("ref") and stamp.get("commit"):
            out.setdefault(of["ref"], []).append((st.parent.name, {**stamp, "_dir": str(st.parent)}))
    return out


def built_rung(row: dict, builds: list[tuple[str, dict]] | None, org: dict, repo: Path) -> None:
    if not builds:
        return
    now = [(aid, s) for aid, s in builds if s["commit"].startswith(row["tip"])]
    if not now:
        aid, s = max(builds, key=lambda b: (b[1].get("created") or "", b[0]))
        try:
            behind = flightrefs.counts(repo, s["commit"], row["tip"])[1]
        except GitError:
            behind = None
        row["differ"] = row.get("differ", []) + [f"built at {s['commit'][:12]}" + (f", {behind} commits behind the branch" if behind is not None else "")
                                                   + "; its text facts are shown"]
        return
    aid, s = now[0]
    ref_org = _json(Path(s["_dir"]) / "organize.json")
    row["built_atlas"] = aid
    row["evidence"] = "built"
    if ref_org is None:
        return
    hops = {(c["id"], k): s.get("hop") for c in ref_org.get("chains") or [] for k, s in enumerate(c.get("stages") or [])}
    text = {(c["chain"], c["stage"]): c for c in row["closes"]}
    out = []
    for c in org.get("chains") or []:
        for k, st in enumerate(c.get("stages") or []):
            if not k or st.get("hop") is not None:
                continue
            hop = hops.get((c["id"], k))
            t = text.get((c["id"], k))
            if hop:
                prev = c["stages"][k - 1]
                out.append({"chain": c["id"], "stage": k, "from": prev.get("resolved") or prev["at"], "to": st.get("resolved") or st["at"],
                            "label": f"{prev['label']} ⌿ {st['label']}", "evidence": "built",
                            "basis": f"has the hop, built at {row['tip']}: {hop.get('kind')}: {hop.get('basis')}"})
            elif t and t["evidence"] == "link":
                row["differ"] = row.get("differ", []) + [f"flight-text-built-differ: the text reads {t['label']} closed ({t['basis']}); "
                                                           f"the build at {row['tip']} has no hop there"]
    row["also_text"] = [c for c in row["closes"] if c["evidence"] != "built"]
    row["closes"] = out


def answer_states(ad: Path, repo: Path, doc: dict, refs: list, trunk) -> dict:
    from . import story as storymod
    story = storymod.load(ad) or {}
    out = {}
    present = {r["ref"]: r for r in doc["refs"]}
    for row in doc["refs"]:
        for a in row["aliases"]:
            present.setdefault(a, row)
    landed = {x["ref"] for x in doc["landed"]} | {x["ref"] for x in doc["landed_unbuilt"]}
    built = {r.name for r in refs if r.state == "built"}
    for key, a in (story.get("answers") or {}).items():
        fl = a.get("flight") or {}
        if a.get("state") != "in-flight" or not fl.get("ref"):
            continue
        ref = fl["ref"]
        row = present.get(ref)
        if row and row["state"] == "in-flight":
            state = "present"
        elif ref in landed or ref in built or (row and row["state"] == "landed-unbuilt"):
            state = "landed"
        elif trunk and fl.get("tip") and flightrefs.has_commit(repo, fl["tip"]) and _on_trunk(repo, fl["tip"], trunk.tip):
            state = "landed"
        else:
            state = "gone"
        out[key] = {"question": a.get("question") or "", "ref": ref, "tip": fl.get("tip"), "state": state}
    return out


def _on_trunk(repo: Path, tip: str, t: str) -> bool:
    try:
        if flightrefs.is_ancestor(repo, tip, t):
            return True
        mb = flightrefs.merge_base(repo, tip, t)
        if not mb:
            return False
        changed = set(flightrefs.names(repo, mb, tip))
        return bool(changed) and not (changed & set(flightrefs.names(repo, t, tip)))
    except GitError:
        return False


def _overlap(a: tuple, b: tuple) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _short(name: str) -> str:
    return name.split("/", 1)[1] if "/" in name and name.split("/", 1)[0] in ("feature", "feat", "fix", "origin", "bugfix") else name


def layout(doc: dict, graph: dict) -> None:
    m = graph.get("map") or {}
    fps = m.get("footprints") or []
    by = {f["id"]: f for f in fps}
    taken: dict[str, list[tuple]] = {}
    ghosts, marks, near = [], {}, {}
    strip_items: list[tuple] = []
    placed: set[str] = set()
    flabel = {f["id"]: f.get("name") or f["id"] for f in graph.get("features") or []}
    drawn = doc["refs"]
    for row in drawn:
        chip = "main +%d" % row["ahead"] if row["state"] == "landed-unbuilt" else _short(row["ref"])
        for e in row["entities"]:
            if e["class"] != "product":
                continue
            if _is_built(graph, e):
                marks.setdefault(e["id"], []).append(row["id"])
                near.setdefault(e["id"], {"flight": []})["flight"].append([row["id"], f"{row['ref']} ({e['change']})", MARK["pointer"]])
                continue
            if e["id"] in placed:
                _near_ghost(near, e, row, flabel)
                continue
            placed.add(e["id"])
            tile = by.get(e["feature"] or "")
            gate = "off by default" if (e.get("gate") or {}).get("off_by_default") else None
            if tile is None:
                strip_items.append((e, row, chip, gate))
                continue
            cell = _free_cell(tile, fps, taken.setdefault(tile["id"], []))
            if cell is None:
                more = next((g for g in ghosts if g["kind"] == "more" and g["in"] == tile["id"]), None)
                if more:
                    more["count"] += 1
                    more["name"] = f"+{more['count']}"
                else:
                    x, y = tile["x"] + tile["w"] - GHOST_W / 2 - 4, tile["y"] + tile["h"] - GHOST_H - 4
                    ghosts.append({"id": f"more:{tile['id']}", "kind": "more", "in": tile["id"], "x": x, "y": y,
                                   "w": GHOST_W / 2, "h": GHOST_H, "name": "+1", "ref": row["id"], "chip": chip,
                                   "gate": None, "count": 1})
            else:
                taken[tile["id"]].append(cell)
                ghosts.append({"id": e["id"], "kind": e["kind"], "in": tile["id"], "x": cell[0], "y": cell[1],
                               "w": GHOST_W, "h": GHOST_H, "name": e["name"], "ref": row["id"], "chip": chip, "gate": gate})
            _near_ghost(near, e, row, flabel)
    if strip_items:
        strip_items.sort(key=lambda t: KIND_ORDER.index(t[0]["kind"]))
        over = strip_items[STRIP_MAX:]
        strip_items = strip_items[:STRIP_MAX]
        width = max(GHOST_W + 2 * GHOST_GAP, min(float(m.get("w") or 1200.0), 1200.0))
        per = max(1, int((width - GHOST_GAP) // (GHOST_W + GHOST_GAP)))
        rows_n = (len(strip_items) + bool(over) + per - 1) // per
        sy = float(m.get("h") or 0.0) + 40.0
        strip = {"id": STRIP, "name": "in flight, no feature", "x": 0.0, "y": sy, "w": width,
                 "h": rows_n * (GHOST_H + GHOST_GAP) + GHOST_GAP + 18.0}
        doc["strips"].append(strip)
        for k, (e, row, chip, gate) in enumerate(strip_items):
            cx = strip["x"] + GHOST_GAP + (k % per) * (GHOST_W + GHOST_GAP)
            cy = strip["y"] + 18.0 + (k // per) * (GHOST_H + GHOST_GAP)
            ghosts.append({"id": e["id"], "kind": e["kind"], "in": STRIP, "x": cx, "y": cy, "w": GHOST_W, "h": GHOST_H,
                           "name": e["name"], "ref": row["id"], "chip": chip, "gate": gate})
            _near_ghost(near, e, row, flabel)
        if over:
            k = len(strip_items)
            cx = strip["x"] + GHOST_GAP + (k % per) * (GHOST_W + GHOST_GAP)
            cy = strip["y"] + 18.0 + (k // per) * (GHOST_H + GHOST_GAP)
            ghosts.append({"id": f"more:{STRIP}", "kind": "more", "in": STRIP, "x": cx, "y": cy, "w": GHOST_W / 2,
                           "h": GHOST_H, "name": f"+{len(over)}", "ref": over[0][1]["id"], "chip": over[0][2], "gate": None,
                           "count": len(over)})
            for e, row, _chip, _gate in over:
                _near_ghost(near, e, row, flabel)
    for row in drawn:
        if not row["entities"]:
            continue
        near[row["id"]] = {"label": row["ref"], "kind": "flight", "feature": None,
                           "flight": [[e["id"], e["name"], MARK["pointer"]] for e in row["entities"] if e["class"] == "product"]}
    doc["ghosts"] = ghosts
    doc["marks"] = [{"id": k, "refs": sorted(set(v))} for k, v in sorted(marks.items())]
    doc["hops"] = hops(doc, m)
    doc["near"] = near
    answered = {(a["ref"]) for a in doc["answers"].values() if a["state"] == "present"}
    for h in doc["hops"]:
        ref = next(r["ref"] for r in drawn if r["id"] == h["ref"])
        h["answered"] = ref in answered
    lit = bool(doc["hops"]) or any(c["evidence"] in ("link", "built") for r in drawn for c in r["closes"])
    flying = [r for r in drawn if r["state"] == "in-flight"]
    doc["lens"] = {"on": lit, "count": len(flying) + doc["more"],
                   "marks": sorted({g["id"] for g in ghosts if g["kind"] != "more"} | set(marks)),
                   "reason": ("a branch would close a break in a chain" if lit else
                              "no branch closes a break; the count stays in the firmware plane's header")}


def _is_built(graph: dict, e: dict) -> bool:
    if e["kind"] == "module":
        return e["change"] == "changed"
    if e["kind"] == "dt":
        return any(x.get("id") == e["id"] for x in graph.get("entities") or [])
    return False


def _near_ghost(near: dict, e: dict, row: dict, flabel: dict) -> None:
    f = e["feature"]
    cur = near.get(e["id"])
    if cur and "label" in cur:
        cur["flight"].append([row["id"], row["ref"], MARK["pointer"]])
        return
    near[e["id"]] = {"label": e["name"], "kind": e["kind"], "feature": f,
                     "up": [[f, flabel.get(f, f), ""]] if f else [],
                     "flight": [[row["id"], row["ref"], MARK["pointer"]]]}
    if f:
        near.setdefault(f, {"flight": []})["flight"].append([e["id"], f"{e['name']} ({row['ref']})", MARK["pointer"]])


def _free_cell(tile: dict, fps: list[dict], taken: list[tuple]) -> tuple | None:
    x0, y0 = tile["x"] + GHOST_GAP, tile["y"] + (tile.get("head") or 24.0)
    x1, y1 = tile["x"] + tile["w"] - GHOST_GAP, tile["y"] + tile["h"] - GHOST_GAP
    inside = [(f["x"], f["y"], f["w"], f["h"]) for f in fps if f["id"] != tile["id"] and
              _overlap((f["x"], f["y"], f["w"], f["h"]), (tile["x"], tile["y"], tile["w"], tile["h"])) and
              not (f["x"] <= tile["x"] and f["y"] <= tile["y"] and f["x"] + f["w"] >= tile["x"] + tile["w"])]
    y = y1 - GHOST_H
    while y >= y0:
        x = x0
        while x + GHOST_W <= x1:
            cell = (x, y, GHOST_W, GHOST_H)
            pad = (x - GHOST_GAP / 2, y - GHOST_GAP / 2, GHOST_W + GHOST_GAP, GHOST_H + GHOST_GAP)
            if not any(_overlap(pad, o) for o in inside) and not any(_overlap(pad, t) for t in taken):
                return cell
            x += GHOST_W + GHOST_GAP
        y -= GHOST_H + GHOST_GAP
    return None


def hops(doc: dict, m: dict) -> list[dict]:
    out = []
    chains = {c["id"]: c for c in m.get("chains") or []}
    lanes: dict[tuple, int] = {}
    for row in doc["refs"]:
        chip = "main +%d" % row["ahead"] if row["state"] == "landed-unbuilt" else _short(row["ref"])
        for c in row["closes"]:
            if c["evidence"] not in ("link", "built"):
                continue
            ch = chains.get(c["chain"]) or {}
            chips = {x["stage"]: x for x in ch.get("chips") or []}
            a, b = chips.get(c["stage"] - 1), chips.get(c["stage"])
            pts, mid = [], None
            if a and b:
                n = lanes.get((c["chain"], c["stage"]), 0)
                lanes[(c["chain"], c["stage"])] = n + 1
                y = a["y"] - HOP_RISE * (n + 1)
                x1, x2 = a["x"] + a["w"], b["x"]
                pts = [[x1, max(0.0, y)], [x2, max(0.0, y)]]
                mid = [(x1 + x2) / 2, max(0.0, y)]
            out.append({"chain": c["chain"], "stage": c["stage"], "ref": row["id"], "chip": chip,
                        "evidence": c["evidence"], "answered": False, "pts": pts, "mid": mid})
    return out


def write(atlas: Path, doc: dict) -> None:
    tmp = path(atlas).with_suffix(".json.tmp")
    write_json(tmp, doc)
    os.replace(tmp, path(atlas))


def fresh(ad: Path, atlas: Path | None, fw: Path | None = None) -> tuple[dict | None, str | None]:
    """The ledger to print from: rebuilt first when its refs key no longer matches the repository. The second value is
    the one line to say when it was rebuilt, else None."""
    if atlas is None:
        return None, None
    doc = load(atlas)
    if doc is None:
        return None, None
    repo = fw_of(ad, atlas, fw)
    if repo is None:
        return doc, None
    stamp = _json(Path(atlas) / "atlas.json") or {}
    try:
        key = flightrefs.current_key(repo, stamp.get("commit") or doc["commit"], _cfg(ad))
    except GitError:
        return doc, None
    if key == doc.get("refs_key"):
        return doc, None
    new = refresh(ad, atlas, fw)
    if new is None:
        return doc, None
    return new, f"refs moved since {doc.get('read')}: flight.json rebuilt from the local refs (diffs only, no build)"


def refresh(ad: Path, atlas: Path, fw: Path | None = None) -> dict | None:
    try:
        doc = compute(ad, atlas, fw)
    except GitError as e:
        print(f"flight: {e}", file=sys.stderr)
        return None
    if doc is None:
        return None
    write(atlas, doc)
    try:
        from . import storycli
        storycli.refresh(ad, atlas)
    except Exception as e:
        print(f"flight: organize.json not refreshed: {e}", file=sys.stderr)
    return doc


def after_graph(ad: Path, atlas: Path, log=print) -> None:
    try:
        doc = compute(ad, atlas)
    except GitError as e:
        log(f"flight: skipped ({e})")
        return
    if doc is None:
        return
    write(atlas, doc)
    try:
        from . import storycli
        storycli.refresh(ad, atlas)
    except Exception as e:
        log(f"flight: organize.json not refreshed ({type(e).__name__}: {e})")
    n = sum(1 for r in doc["refs"] if r["state"] == "in-flight")
    log(f"flight: {n} ref(s) in flight" + (f", {doc['more']} more" if doc["more"] else "") + " -> flight.json")


def build_commands(ad: Path, atlas: Path, ref: str, fw: Path | None = None) -> tuple[str, list[list[str]]]:
    repo = fw_of(ad, atlas, fw)
    if repo is None:
        raise GitError("no git checkout holding the atlas's commit")
    tip = flightrefs.git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    stamp = _json(Path(atlas) / "atlas.json") or {}
    target = stamp.get("target") or Path(atlas).name.split("@")[0]
    base = [sys.executable, "-m", "embarch_atlas.cli", "--atlas-dir", str(ad)]
    return tip, [base + ["build", target, tip], base + ["join", f"{target}@{tip[:12]}", "--base", Path(atlas).name]]


def build_ref(ad: Path, atlas: Path, ref: str, fw: Path | None = None, log=print) -> Path:
    import subprocess
    tip, cmds = build_commands(ad, atlas, ref, fw)
    for c in cmds:
        log("flight build: " + " ".join(c[3:]))
        r = subprocess.run(c)
        if r.returncode != 0:
            raise GitError(f"{' '.join(c[5:7])} failed (exit {r.returncode}); the branch keeps its text facts")
    built = Path(ad) / "atlases" / f"{cmds[0][-2]}@{tip[:12]}"
    stamp = read_json(built / "atlas.json")
    stamp["flight_of"] = {"ref": ref, "base": Path(atlas).name}
    write_json(built / "atlas.json", stamp)
    return built


def cmd_flight(args) -> int:
    from .build import resolve_atlas, resolve_atlas_dir
    from . import flightq
    ad = resolve_atlas_dir(args)
    atlas = resolve_atlas(ad, args.atlas)
    if args.build:
        try:
            if args.dry_run:
                tip, cmds = build_commands(ad, atlas, args.build, Path(args.fw) if args.fw else None)
                print("\n".join(" ".join(c[3:]) for c in cmds))
                return 0
            build_ref(ad, atlas, args.build, Path(args.fw) if args.fw else None)
        except (GitError, OSError, ValueError) as e:
            print(f"flight build: {e}", file=sys.stderr)
            return 2
    try:
        doc = compute(ad, atlas, Path(args.fw) if args.fw else None, all_refs=False)
    except GitError as e:
        print(f"flight: {e}", file=sys.stderr)
        return 2
    if doc is None:
        if not args.quiet:
            print("flight: no git checkout holding the atlas's commit; nothing written", file=sys.stderr)
        return 0 if args.quiet else 2
    write(atlas, doc)
    try:
        from . import storycli
        storycli.refresh(ad, atlas)
    except Exception as e:
        print(f"flight: organize.json not refreshed ({type(e).__name__}: {e})", file=sys.stderr)
    if args.json:
        print(json.dumps(doc, ensure_ascii=False))
    elif not args.quiet:
        print("\n".join(flightq.summary(doc)))
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("flight", help="flight.json: work in flight on the firmware repo's branches, from local refs (no fetch, no build)")
    p.add_argument("--atlas", help="atlas id (default: current)")
    p.add_argument("--fw", help="the firmware git repository (default: atlas.toml [project] fw)")
    p.add_argument("--json", action="store_true", help="print the file")
    p.add_argument("--quiet", action="store_true", help="print nothing; exit 0 when there is no repository (the commit hooks)")
    p.add_argument("--build", metavar="REF", help="build one branch at its tip in its own worktree (opt-in, never automatic): rung built")
    p.add_argument("--dry-run", action="store_true", dest="dry_run", help="with --build: print the build and join it would run")
    p.set_defaults(func=cmd_flight)
