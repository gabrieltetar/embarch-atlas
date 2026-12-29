from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from . import probe, routing, rules
from . import store as st

SCHEMA = 2
NEED_RESULTS = ("held", "held-proposed", "gap", "missing", "outside", "no-probe", "unrouted")
CASE_RESULTS = ("raised-rule", "raised-bridge", "comparable", "one-side", "no-side", "outside", "no-probe", "unrouted")
USE_COUNTS = ("slots", "read", "inferred", "confirmed", "gap", "absent", "na")
COST_FIELDS = ("seconds", "tokens", "llm_calls", "usd")
SHORT_UNDER = "0.8"
SHORT_PERCENT = 80
Loader = Callable[[str], st.Store]


def share(part: int, whole: int) -> str | None:
    return None if not whole else st.decimal_text((st.Decimal(part) / st.Decimal(whole)).quantize(st.Decimal("0.001")))


def routes(rows: list[dict], kind: str) -> dict[str, dict]:
    return {r["item"]: r for r in rows if r["kind"] == kind}


def usable(p: Mapping[str, Any] | None, errors: list[str]) -> bool:
    if p is None:
        return False
    found = probe.lint(p)
    errors += [f"{p['id']}: {e}" for e in found]
    return not found


def needs(stores: Mapping[str, st.Store], routed: list[dict], questions: list[dict], probes: list[dict]) -> dict:
    by_id = {p["id"]: p for p in probes}
    route = routes(routed, "question")
    counts = {r: 0 for r in NEED_RESULTS}
    planes: dict[str, dict[str, int]] = {}
    reasons: dict[str, int] = {}
    rows, errors = [], []
    with_needs = answerable = with_outside = no_inside = 0
    for q in questions:
        r = route.get(q["id"]) or {}
        store = stores.get(r.get("store"))
        results = []
        for n, need in enumerate(q.get("needs") or []):
            need_id = f"{q['id']}#{n}"
            p = by_id.get(need_id)
            row = {"result": "no-probe", "facts": [], "prov": None}
            if usable(p, errors):
                if p.get("outside"):
                    row = probe.evaluate(None, p)
                    reasons[row["reason"]] = reasons.get(row["reason"], 0) + 1
                elif store is None:
                    row = {"result": "unrouted", "facts": [], "prov": None}
                else:
                    row = probe.evaluate(store, p, r.get("image"), store.default_config(r.get("image")))
            counts[row["result"]] += 1
            plane = planes.setdefault(str(need.get("plane")), {x: 0 for x in NEED_RESULTS})
            plane[row["result"]] += 1
            results.append(row["result"])
            rows.append({"need": need_id, "plane": need.get("plane"), "store": r.get("store"), "result": row["result"],
                         "prov": row["prov"], "facts": row["facts"]})
        if results:
            with_needs += 1
            answerable += all(x == "held" for x in results)
            with_outside += any(x == "outside" for x in results)
            no_inside += all(x == "outside" for x in results)
    inside = sum(counts.values()) - counts["outside"] - counts["unrouted"]
    return {"questions": with_needs, "answerable": answerable, "answerable_share": share(answerable, with_needs),
            "outside_questions": with_outside, "no_inside": no_inside, "needs": sum(counts.values()), "inside": inside,
            "counts": counts, "held_share": share(counts["held"], inside), "by_plane": planes, "outside_reasons": reasons,
            "probe_errors": errors, "rows": rows}


def chip_use(stores: Mapping[str, st.Store]) -> dict:
    rows = []
    for name, store in sorted(stores.items()):
        for image in store.manifest["images"]:
            c = {"store": name, "image": image["id"], "binding": image["binding"], "built": image["built"], **{k: 0 for k in USE_COUNTS}}
            c["slots"] = sum(len(v) for v in st.slots(store, image).values())
            for f in store.select(kind="use", image=image["id"]):
                if f["status"] != "held":
                    c[f["status"]] += 1
                elif f["v"]["basis"] == "read":
                    c["read"] += 1
                elif f["prov"] == "proposed":
                    c["inferred"] += 1
                else:
                    c["confirmed"] += 1
            rows.append(c)
    return {"images": sum(1 for r in rows if r["built"]), **{k: sum(r[k] for r in rows) for k in USE_COUNTS}, "rows": rows}


def on_disk(store: st.Store) -> tuple[dict, str]:
    files = st.disk_files(store.root)
    return files, st.content_of(files, store.manifest)


def determinism(stores: Mapping[str, st.Store], second: Mapping[str, st.Store] | None) -> dict:
    if second is None:
        return {"checked": 0, "same": None, "rows": []}
    rows = []
    for name, store in sorted(stores.items()):
        other = second.get(name)
        if other is None:
            rows.append({"store": name, "same": False, "differing": ["no second build"], "errors": []})
            continue
        (a, ca), (b, cb) = on_disk(store), on_disk(other)
        differing = sorted(n for n in set(a) | set(b) if a.get(n) != b.get(n))
        if st.manifest_body(store.manifest) != st.manifest_body(other.manifest):
            differing.append(st.MANIFEST)
        errors = st.check(store) + st.check(other)
        rows.append({"store": name, "same": not differing and ca == cb and not errors, "differing": differing, "errors": errors})
    return {"checked": len(rows), "same": sum(1 for r in rows if r["same"]), "rows": rows}


def side_matches(found: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    if found.get("absent"):
        return any(a.get("kind", (a.get("fact") or {}).get("kind")) == found["absent"]["kind"]
                   and (a.get("fact") is None or found.get("fact") in (None, a["fact"]["a"])) for a in wanted["absent"])
    return found.get("fact") in {k.partition("|")[0] for k in wanted["facts"]}


def finding_for(store: st.Store, p: Mapping[str, Any], sides: list[dict], image: str | None, config: str) -> dict | None:
    for f in store.findings:
        if f["state"] != "raised" or f["config"] != config or (image and f.get("image") not in (None, image)):
            continue
        if p.get("rule") and rules.family(f["rule"]) != p["rule"]:
            continue
        if p.get("field") and f.get("field") != p["field"]:
            continue
        a, b = f["sides"]
        if a.get("fact") is not None and a.get("fact") == b.get("fact"):
            continue
        if (side_matches(a, sides[0]) and side_matches(b, sides[1])) or (side_matches(a, sides[1]) and side_matches(b, sides[0])):
            return f
    return None


def cases(stores: Mapping[str, st.Store], routed: list[dict], tasks: list[dict], probes: list[dict]) -> dict:
    by_id = {p["id"]: p for p in probes}
    route = routes(routed, "case")
    counts = {r: 0 for r in CASE_RESULTS}
    rows, errors, bridges = [], [], []
    reasons: dict[str, int] = {}
    scored = [t for t in tasks if t.get("scored", True)]
    for task in scored:
        p = by_id.get(task["id"])
        r = route.get(task["id"]) or {}
        store = stores.get(r.get("store"))
        row = {"case": task["id"], "pair": task.get("pair"), "store": r.get("store"), "finding": None, "result": "no-probe"}
        said = [s["outside"]["reason"] for s in p["sides"] if s.get("outside")] if usable(p, errors) else []
        if said:
            row["result"] = "outside"
            for reason in said:
                reasons[reason] = reasons.get(reason, 0) + 1
        elif usable(p, []) and store is None:
            row["result"] = "unrouted"
        elif usable(p, []):
            config = store.default_config(r.get("image"))
            sides = probe.evaluate_sides(store, p, r.get("image"), config)
            held = [s for s in sides if s["result"] in ("held", "held-proposed")]
            hit = finding_for(store, p, sides, r.get("image"), config) if len(held) == 2 else None
            if hit and rules.family(hit["rule"]) in rules.GENERIC:
                row.update(result="raised-rule", finding=hit["key"])
            elif hit:
                bridge = store.get("bridge:" + hit["rule"].partition(":")[2])
                row.update(result="raised-bridge", finding=hit["key"])
                bridges.append({"case": task["id"], "bridge": bridge["a"], "prov": bridge["prov"], "by": bridge["v"].get("by"),
                                "verified_by": bridge["v"].get("verified_by")})
            elif len(held) == 2:
                row["result"] = "comparable"
            else:
                row["result"] = "one-side" if held else "no-side"
        counts[row["result"]] += 1
        rows.append(row)
    states = {s: sum(1 for store in stores.values() for f in store.findings if f["state"] == s) for s in st.FINDING_STATES}
    raised = counts["raised-rule"] + counts["raised-bridge"]
    routed = len(scored) - counts["unrouted"] - counts["outside"]
    return {"cases": len(scored), "routed": routed, "unscored": len(tasks) - len(scored), "counts": counts, "outside_reasons": reasons,
            "raised_share": share(raised, routed),
            "bridges": bridges, "findings": states, "probe_errors": errors, "rows": rows}


def staleness(stores: Mapping[str, st.Store], edits: list[dict], load: Loader | None = None) -> dict:
    rows = []
    for edit in edits:
        store = stores.get(edit["store"]) or load(edit["store"])
        rebuilt = load(edit["rebuilt"])
        updated = load(edit["updated"]) if edit.get("updated") else None
        marks = st.marks(store, edit["versions"], edit.get("unseen") or (), edit.get("new") or ())
        before = {st.fact_key(f): st.canon(f) for f in store.facts}
        after = {st.fact_key(f): st.canon(f) for f in rebuilt.facts}
        changed = sorted(k for k in before if after.get(k) != before[k])
        unchanged = sorted(k for k in before if after.get(k) == before[k])
        paths = set(edit["paths"])
        named = [k for k in changed if marks[k]["mark"] == "stale" and set(marks[k]["files"]) & paths]
        kept = [k for k in unchanged if marks[k]["mark"] == "fresh"]
        row = {"edit": edit["id"], "store": edit["store"], "changed": len(changed), "stale_named": len(named), "unchanged": len(unchanged),
               "kept_fresh": len(kept), "marked_stale": sum(1 for m in marks.values() if m["mark"] == "stale"),
               "marked_unknown": sum(1 for m in marks.values() if m["mark"] == "unknown"),
               "missed": [k for k in changed if k not in named][:20], "new_facts": len(set(after) - set(before)),
               "state_moved": store.manifest["state"]["id"] != rebuilt.manifest["state"]["id"],
               "refresh_same": None, "refresh_differing": [], "errors": st.check(rebuilt)}
        if updated is not None:
            (a, ca), (b, cb) = on_disk(updated), on_disk(rebuilt)
            row["refresh_differing"] = sorted(n for n in set(a) | set(b) if a.get(n) != b.get(n))
            row["errors"] += st.check(updated)
            row["refresh_same"] = ca == cb and not row["errors"]
        rows.append(row)
    total = lambda k: sum(r[k] for r in rows)
    return {"edits": len(edits), "changed": total("changed"), "stale_named": total("stale_named"), "unchanged": total("unchanged"),
            "kept_fresh": total("kept_fresh"), "marked_stale": total("marked_stale"),
            "refreshed": sum(1 for r in rows if r["refresh_same"] is not None), "refresh_ok": sum(1 for r in rows if r["refresh_same"]),
            "rows": rows}


def cost_of(found: list[st.Store], phase: str) -> dict:
    out: dict[str, Any] = {k: None for k in COST_FIELDS}
    how: dict[str, set[str]] = {h: set() for h in st.contract()["cost_how"]}
    for store in found:
        for reader, row in sorted((store.cost.get(phase) or {}).items()):
            how.setdefault(row.get("how"), set()).add(reader)
            if row.get("how") == "measured":
                for k in COST_FIELDS:
                    if row.get(k) is not None:
                        out[k] = (out[k] or 0) + row[k]
    if out["seconds"] is not None:
        out["seconds"] = round(out["seconds"], 3)
    return {**out, **{h.replace("-", "_"): sorted(names) for h, names in how.items() if h in st.contract()["cost_how"]}}


def score(stores: Mapping[str, st.Store], family: str, routed: list[dict] = (), questions: list[dict] = (),
          need_probes: list[dict] = (), tasks: list[dict] = (), case_probes: list[dict] = (),
          second: Mapping[str, st.Store] | None = None, edits: list[dict] = (), load: Loader | None = None) -> dict:
    routed, edits = list(routed), list(edits)
    built = []
    for name, store in sorted(stores.items()):
        m = store.manifest
        built.append({"store": name, "project": m["project"], "target": m["target"], "state": m["state"]["id"], "version": m["version"],
                      "contract": m["contract"], "content": m["content"], "images": len(m["images"]),
                      "unbuilt": sorted(i["id"] for i in m["images"] if not i["built"]), "errors": st.check(store)})
    facts = {p: {s: sum(1 for store in stores.values() for f in store.select(plane=p) if f["status"] == s)
                 for s in st.contract()["statuses"]} for p in st.contract()["planes"]}
    updated = [load(e["updated"]) for e in edits if e.get("updated")]
    need_row, second_row = needs(stores, routed, list(questions), list(need_probes)), determinism(stores, second)
    return {"schema": SCHEMA, "short": short(need_row, second_row), "family": family, "contract": st.VERSION, "versions": sorted({b["version"] for b in built}),
            "stores": {"built": len(built), "rows": built},
            "unrouted": [{k: r.get(k) for k in ("item", "kind", "state", "reason")} for r in routed if r.get("store") not in stores],
            "contract_errors": sum(len(b["errors"]) for b in built), "facts": facts,
            "needs": need_row, "chip_use": chip_use(stores),
            "determinism": second_row, "cases": cases(stores, routed, list(tasks), list(case_probes)),
            "staleness": staleness(stores, edits, load),
            "cost": {"build": cost_of(list(stores.values()), "build"), "update": cost_of(updated, "update")}}


def short(needs_row: Mapping[str, Any], second: Mapping[str, Any]) -> dict:
    boundary = needs_row["needs"] - needs_row["counts"]["outside"]
    held = None if not boundary else st.Decimal(needs_row["counts"]["held"]) / st.Decimal(boundary) < st.Decimal(SHORT_UNDER)
    differ = None if not second["checked"] else second["same"] < second["checked"]
    return {"needs": held, "bytes": differ, "short": None if held is None and differ is None else bool(held or differ)}


def short_cell(s: Mapping[str, Any]) -> str:
    why = [text for flag, text in ((s["needs"], f"needs held under {SHORT_PERCENT} %"), (s["bytes"], "bytes differ on a second build")) if flag]
    return "not known" if s["short"] is None else ("yes: " + ", ".join(why) if why else "no")


def cost_cell(c: Mapping[str, Any]) -> str:
    said = "not measured" if c["seconds"] is None else f"{c['seconds']} s, {c['tokens']} tokens"
    said += f", ${c['usd']:.2f}" if c["usd"] is not None else ""
    return said + (f"; imported, not measured: {', '.join(c['imported'])}" if c["imported"] else "")


def table(scores: list[Mapping[str, Any]]) -> str:
    head = ["Family", "Contract, store versions", "Stores built, items unrouted", "Need lists held (outside)", "Questions answerable",
            "Chip use: slots; read, inferred, confirmed, gap, absent, n/a", "Same bytes on a second build",
            "Cases raised by a rule, by a bridge (comparable)", "Edits: stale named, kept fresh, marked; refreshed", "Build cost",
            "Update cost", "Short"]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for s in scores:
        n, c, t, d, u = s["needs"], s["cases"], s["staleness"], s["determinism"], s["chip_use"]
        unbuilt = sum(len(b["unbuilt"]) for b in s["stores"]["rows"])
        out.append("| " + " | ".join([
            s["family"], f"{s['contract']}; {', '.join(s['versions']) or 'no store'}",
            f"{s['stores']['built']}, {len(s['unrouted'])}" + (f" ({unbuilt} images unbuilt)" if unbuilt else ""),
            f"{n['counts']['held']} of {n['inside']} ({n['counts']['outside']})",
            f"{n['answerable']} of {n['questions']} ({n['outside_questions']} with a need outside)",
            f"{u['slots']}; " + ", ".join(str(u[k]) for k in USE_COUNTS[1:]) + f" over {u['images']} images",
            "not checked" if not d["checked"] else f"{d['same']} of {d['checked']}",
            f"{c['counts']['raised-rule']}, {c['counts']['raised-bridge']} ({c['counts']['comparable']}) of {c['routed']}"
            + (f"; {c['unscored']} unscored" if c["unscored"] else "") + (f"; {c['counts']['outside']} outside" if c["counts"]["outside"] else ""),
            f"{t['stale_named']} of {t['changed']}, {t['kept_fresh']} of {t['unchanged']}, {t['marked_stale']}; {t['refresh_ok']} of {t['refreshed']}",
            cost_cell(s["cost"]["build"]), cost_cell(s["cost"]["update"]), short_cell(s["short"])]) + " |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.factstore.score")
    ap.add_argument("stores", type=Path)
    ap.add_argument("--family", required=True)
    ap.add_argument("--routing", type=Path)
    ap.add_argument("--needs", type=Path)
    ap.add_argument("--need-probes", type=Path)
    ap.add_argument("--cases", type=Path)
    ap.add_argument("--case-probes", type=Path)
    ap.add_argument("--second", type=Path)
    ap.add_argument("--edits", type=Path)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    rows = {k: st.read_jsonl(p) if p else [] for k, p in (("r", a.routing), ("q", a.needs), ("np", a.need_probes), ("c", a.cases),
                                                           ("cp", a.case_probes), ("e", a.edits))}
    load = (lambda name: st.Store.load(a.edits.parent / name)) if a.edits else None
    s = score(routing.load_stores(a.stores), a.family, rows["r"], rows["q"], rows["np"], rows["c"], rows["cp"],
              routing.load_stores(a.second) if a.second else None, rows["e"], load)
    if a.json:
        st.write_text(a.json, json.dumps(s, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    sys.stdout.write(table([s]))
    return 1 if s["contract_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
