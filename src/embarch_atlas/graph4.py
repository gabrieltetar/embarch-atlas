"""`graph.json` schema 4: the rule check's panel, the rules it names, the violations each footprint holds, the four new
lenses, the build kind, and for an atlas with hardware configurations the configuration bar and the rework marks.

Everything here is read from `violations.json`, the registry and the hardware files: the tab draws it and computes none.
"""
from __future__ import annotations

from pathlib import Path

from embarch_atlas import overlay, rules, violation

ORDER = ("error", "warning", "info")
LENS = {
    "violations": ("Violations", "what the rule check raises here; the panel lists them"),
    "firmware-coverage": ("Firmware coverage", "hardware a feature homes that the firmware does not reach in product"),
    "reworks": ("Reworks", "what the reworks of this revision touch; dashed when proposed, ghosted when off"),
    "fixed": ("Fixed by rework", "findings a confirmed rework fixes here: the board as fabricated has them"),
}
LENS_PREFIX = ("hw:", "net:", "pad:", "pin:", "periph:", "code:", "ext:", "grp:", "feat:", "dt:", "req:", "prob:", "trail:", "link:")
FOOT_KEYS = ("error", "warning", "info", "fixed", "waived")


def drawn(g: dict) -> set[str]:
    m = g.get("map") or {}
    out = {n["id"] for n in g.get("nodes") or []}
    out |= {f["id"] for f in m.get("footprints") or []}
    out |= set(((m.get("pos") or {}).get("sch") or {}))
    out |= {f"net:{k}" for k in (g.get("nets") or {})}
    out |= {x["id"] for x in g.get("groups") or []} | {x["id"] for x in g.get("features") or []}
    return out


def mcu_node(g: dict) -> str | None:
    return next((n["id"] for n in g.get("nodes") or [] if n.get("kind") == "part" and n.get("mcu")), None)


def target(addr: str, seen: set[str], mcu: str | None) -> str | None:
    if addr in seen:
        return addr
    if addr.startswith("pad:"):
        board, _, rp = addr[4:].partition(":")
        cand = f"hw:{board}:{rp.rsplit('-', 1)[0]}"
        return cand if cand in seen else None
    if addr.startswith("pin:") and mcu:
        return mcu
    return None


def focus(v: dict, seen: set[str], mcu: str | None) -> str | None:
    for a in [v.get("entity")] + list(v.get("subject") or []) + list(v.get("marks") or []):
        t = target(a or "", seen, mcu)
        if t:
            return t
    return None


def footprints_of(addr: str, g: dict) -> list[str]:
    m = g.get("map") or {}
    fps = {f["id"]: f for f in m.get("footprints") or []}
    sch = (m.get("pos") or {}).get("sch") or {}
    out = []
    cur = (sch.get(addr) or {}).get("in") if addr not in fps else addr
    while cur and cur in fps and cur not in out:
        out.append(cur)
        cur = fps[cur].get("parent")
    return out


def panel(doc: dict, rows: list[dict]) -> dict:
    live = [v for v in rows if v["state"] in violation.LIVE and not v.get("built_for")]
    by_rule = {r["id"]: r for r in doc.get("rules") or []}
    groups = []
    for sev in ORDER:
        for rid in sorted({v["rule"] for v in live if v["severity"] == sev}):
            ids = [v["id"] for v in live if v["severity"] == sev and v["rule"] == rid]
            r = by_rule.get(rid) or {}
            groups.append({"severity": sev, "rule": rid, "cls": (rules.get(rid) or {}).get("cls") or "", "n": len(ids),
                           "collapsed": len(ids) > 10, "measured": r.get("measured") or (rules.get(rid) or {}).get("measured") or "unmeasured",
                           "rows": ids})
    folds = {"fixed": [v["id"] for v in rows if v["state"] == "fixed"],
             "waived": [v["id"] for v in rows if v["state"] == "waived"],
             "excepted": [v["id"] for v in rows if v["state"] == "excepted"],
             "not_evaluated": [v["id"] for v in rows if v["state"] == "not-evaluated"],
             "built_for": [v["id"] for v in rows if v.get("built_for")]}
    return {"counts": doc["counts"], "config": doc["config"], "judged_against": doc.get("judged_against") or {},
            "groups": groups, "folds": folds, "rows": rows}


def lens(lid: str, marks: list[str], on: bool) -> dict:
    name, note = LENS[lid]
    ms = sorted({m for m in marks if m and m.startswith(LENS_PREFIX)})
    return {"id": lid, "name": name, "on": on, "marks": ms, "count": len(ms), "note": note}


def rework_marks(g: dict, hardware: dict | None) -> list[dict]:
    if not hardware:
        return []
    nodes = {n["id"]: n for n in g.get("nodes") or [] if "x" in n}
    out = []
    for r in hardware.get("reworks") or []:
        state = "absorbed" if r.get("state") == "absorbed" else ("on" if r.get("on") else "off")
        board = r["id"].split(":")[1]
        for i, op in enumerate(r.get("ops_raw") or []):
            refs = [p.rsplit("-", 1)[0] for p in (op.get("isolate") or [])] + \
                   [j.rsplit("-", 1)[0] for j in (op.get("join") or []) if "-" in j] + ([op["ref"]] if op.get("ref") else [])
            ats = [f"hw:{board}:{x}" for x in refs if f"hw:{board}:{x}" in nodes]
            if op["op"] == "wire":
                for net in (j for j in op["join"] if "-" not in j):
                    pins = ((g.get("nets") or {}).get(f"{board}:{net}") or {}).get("pins") or []
                    far = [f"hw:{board}:{q.rsplit('-', 1)[0]}" for q in pins if f"hw:{board}:{q.rsplit('-', 1)[0]}" not in ats]
                    ats += [a for a in far if a in nodes][:1]
            pts = [[nodes[a]["x"], nodes[a]["y"]] for a in dict.fromkeys(ats)]
            out.append({"id": f"{r['id']}#{i}", "kind": op["op"], "rw": r["id"], "prov": r.get("prov"), "status": r.get("status"),
                        "state": state, "at": ats[0] if ats else r["id"], "pts": pts, "text": overlay.describe(op)})
    return out


def upgrade(g: dict, doc: dict, hardware: dict | None = None) -> dict:
    """The schema-4 sections of one configuration's graph, from its `violations.json` and the hardware bar."""
    seen, mcu = drawn(g), mcu_node(g)
    rows = []
    for v in doc["violations"]:
        row = dict(v)
        t = focus(v, seen, mcu)
        if t:
            row["focus"] = f"#atlas?focus={t}"
        rows.append(row)
    g["schema"] = 4
    g["build_kind"] = doc.get("build_kind") or "bring-up"
    g["violations"] = panel(doc, rows)
    used = {v["rule"] for v in rows}
    g["rules"] = [{"id": r["id"], "cls": r["cls"], "title": r["title"], "severity": r["severity"] if r["severity"] in ORDER else "info",
                   "measured": r.get("measured") or "unmeasured", "state": r["state"]}
                  for r in rules.catalogue()["rules"] if r["id"] in used]
    m = g.setdefault("map", {})
    per: dict[str, dict] = {}
    for v in rows:
        key = "fixed" if v["state"] == "fixed" else "waived" if v["state"] == "waived" else \
            v["severity"] if v["state"] in violation.LIVE and not v.get("built_for") else None
        t = (v.get("focus") or "").split("focus=", 1)[-1] if v.get("focus") else None
        if not key or not t:
            continue
        for fp in footprints_of(t, g):
            c = per.setdefault(fp, {k: 0 for k in FOOT_KEYS})
            c[key] += 1
    for f in m.get("footprints") or []:
        if f["id"] in per:
            f["viol"] = per[f["id"]]
        else:
            f.pop("viol", None)
    focus_of = {v["id"]: (v.get("focus") or "").split("focus=", 1)[-1] for v in rows}
    live = [v for v in rows if v["state"] in violation.LIVE and not v.get("built_for")]
    new = [lens("violations", [focus_of[v["id"]] for v in live], False),
           lens("firmware-coverage", [focus_of[v["id"]] for v in live if v["cls"] == "firmware-coverage"]
                + [s for v in live if v["cls"] == "firmware-coverage" for s in v.get("subject") or []], False),
           lens("fixed", [focus_of[v["id"]] for v in rows if v["state"] == "fixed"], False)]
    if hardware:
        touched = [t for r in hardware.get("reworks") or [] if r.get("on") for t in r.get("touched") or []]
        new.append(lens("reworks", [t for t in touched if t in seen], bool(touched)))
        m["marks"] = rework_marks(g, hardware)
        g["hardware"] = {k: v for k, v in hardware.items()}
        for r in g["hardware"].get("reworks") or []:
            r.pop("ops_raw", None)
    ids = {x["id"] for x in new}
    m["lenses"] = [x for x in m.get("lenses") or [] if x["id"] not in ids] + new
    from . import graphview
    return graphview.annotate(g)


def hardware_bar(ad: Path, e, current: dict, index: dict | None, docs: dict[str, dict], primary_expr: str) -> dict:
    """The configuration bar of one configuration: the revisions, every rework of the drawn revisions with whether it is on,
    the variants, the named and computed configurations with their file or build command, the units and the issues."""
    from embarch_atlas import boardfiles, hw
    on = set(e.reworks())
    revs = {lab: rev for lab, rev, _ in e.boards}
    fixes: dict[str, set[str]] = {}
    intro: dict[str, set[str]] = {}
    for d in docs.values():
        for v in d.get("violations") or []:
            for r in v.get("fixed_by") or []:
                fixes.setdefault(r, set()).add(v["key"])
            for r in v.get("introduced_by") or []:
                intro.setdefault(r, set()).add(v["key"])
    reworks = []
    for lab in boardfiles.labels(ad):
        for r in hw.reworks(ad, lab):
            st = ((r.get("revisions") or {}).get(revs.get(lab)) or {}).get("state")
            if r.get("base") != revs.get(lab) and st not in ("absorbed", "still-needed", "partly", "differs"):
                continue
            t = hw.touched(ad, r["id"])
            reworks.append({"id": r["id"], "name": r["name"], "status": r["status"], "on": r["id"] in on,
                            "state": st or ("applies" if r.get("base") == revs.get(lab) else None), "prov": r.get("prov"),
                            "ops": [{"text": overlay.describe(op)} for op in r["ops"]], "ops_raw": r["ops"],
                            "touched": sorted(set(t["adds"]) | set(t["removes"]) | set(t["changes"]) | set(t["nets"])),
                            "fixes": sorted(fixes.get(r["id"], ())), "introduces": sorted(intro.get(r["id"], ())),
                            "confirm_cmd": None if r["status"] != "proposed" else
                            f"embarch-atlas declare-rework {r['id']} --confirm --basis \"<who, where>\""})
    computed = {c["expr"]: c for c in (index or {}).get("configs") or []}
    cfgs = [{"id": c["id"], "expr": c["expr"], "name": c.get("name"), "key12": c["key"][:12], "file": f"{c['dir']}/overlay.json",
             "build_cmd": None, "why": c["why"]} for c in computed.values()]
    for c in hw.configs(ad):
        try:
            ex = overlay.canon(hw.resolve(ad, c["id"])[0])
        except hw.ConfigError:
            continue
        if ex not in computed:
            cfgs.append({"id": c["id"], "expr": ex, "name": c.get("name"), "key12": None, "file": None,
                         "build_cmd": f"embarch-atlas config build \"{ex}\"", "why": "named"})
    matrix = {"reworks_by_rev": {r["id"]: {k: v.get("state") for k, v in (r.get("revisions") or {}).items()}
                                 for lab in boardfiles.labels(ad) for r in hw.reworks(ad, lab)},
              "configs": [{"id": c["id"], "expr": c["expr"], "live": sum(docs[c["expr"]]["counts"][s] for s in ORDER),
                           "fixed": docs[c["expr"]]["counts"]["fixed"]} for c in computed.values() if c["expr"] in docs]}
    cur_doc = docs.get(current["expr"]) or {}
    return {"current": {**current, "built_for": None if current["expr"] == primary_expr else primary_expr},
            "boards": [{"label": lab, "revs": boardfiles.revisions(ad, lab)} for lab in boardfiles.labels(ad)],
            "reworks": reworks,
            "variants": [{"id": v["id"], "name": v["name"], "default": v["id"] == hw.default_variant(ad)}
                         for v in hw.variants_doc(ad).get("variants") or []],
            "configs": [{k: c[k] for k in ("id", "expr", "name", "key12", "file", "build_cmd")} for c in cfgs],
            "units": [{"id": u["id"], "config": u["config"], "name": u.get("name")} for u in hw.units(ad)],
            "issues": [{"id": i["id"], "state": i["state"]} for i in cur_doc.get("issues") or []],
            "matrix": matrix}
