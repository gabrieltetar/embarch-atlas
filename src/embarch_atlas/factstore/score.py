from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

from . import probe
from . import store as st

SCHEMA = 1
NEED_RESULTS = ("held", "held-proposed", "gap", "missing", "outside", "no-probe")
CASE_RESULTS = ("raised", "comparable", "one-side", "no-side", "no-probe")


def share(part: int, whole: int) -> str | None:
    return None if not whole else st.decimal_text((st.Decimal(part) / st.Decimal(whole)).quantize(st.Decimal("0.001")))


def primary(store: st.Store) -> str:
    return next(h["id"] for h in store.manifest["hardware"] if h.get("primary"))


def needs(store: st.Store, questions: list[dict], probes: list[dict]) -> dict:
    by_id = {p["id"]: p for p in probes}
    counts = {r: 0 for r in NEED_RESULTS}
    planes: dict[str, dict[str, int]] = {}
    rows, answerable, with_needs = [], 0, 0
    for q in questions:
        results = []
        for n, need in enumerate(q.get("needs") or []):
            need_id = f"{q['id']}#{n}"
            p = by_id.get(need_id)
            r = probe.evaluate(store, p, config=primary(store)) if p else {"result": "no-probe", "facts": [], "prov": None}
            counts[r["result"]] += 1
            plane = planes.setdefault(str(need.get("plane")), {x: 0 for x in NEED_RESULTS})
            plane[r["result"]] += 1
            results.append(r["result"])
            rows.append({"need": need_id, "plane": need.get("plane"), "result": r["result"], "prov": r["prov"], "facts": r["facts"]})
        if results:
            with_needs += 1
            answerable += all(r in ("held", "outside") for r in results)
    inside = sum(counts.values()) - counts["outside"]
    return {"questions": with_needs, "answerable": answerable, "answerable_share": share(answerable, with_needs),
            "needs": sum(counts.values()), "counts": counts, "held_share": share(counts["held"], inside), "by_plane": planes,
            "rows": rows}


def chip_use(store: st.Store) -> dict:
    out = {}
    for image in store.manifest["images"]:
        c = {"binding": image["binding"], "built": image["built"], "read": 0, "inferred": 0, "confirmed": 0, "gap": 0}
        for f in store.select(kind="use", image=image["id"]):
            if f["status"] == "gap":
                c["gap"] += 1
            elif f["v"]["basis"] == "read":
                c["read"] += 1
            elif f["prov"] == "proposed":
                c["inferred"] += 1
            else:
                c["confirmed"] += 1
        out[image["id"]] = c
    return out


def determinism(store: st.Store, second: st.Store | None) -> dict:
    if second is None:
        return {"checked": False, "same": None, "differing": []}
    a, b = store.manifest["files"], second.manifest["files"]
    differing = sorted(n for n in set(a) | set(b) if a.get(n) != b.get(n))
    return {"checked": True, "same": not differing and store.manifest["content"] == second.manifest["content"],
            "differing": differing}


def cases(store: st.Store, tasks: list[dict], probes: list[dict]) -> dict:
    by_id = {p["id"]: p for p in probes}
    counts = {r: 0 for r in CASE_RESULTS}
    rows = []
    for task in tasks:
        p = by_id.get(task["id"])
        row = {"case": task["id"], "pair": task.get("pair"), "scored": task.get("scored", True), "finding": None}
        if p is None:
            row["result"] = "no-probe"
        else:
            sides = [probe.evaluate(store, s, config=primary(store)) for s in p["sides"]]
            held = [s for s in sides if s["result"] in ("held", "held-proposed")]
            addresses = [{k.partition("|")[0] for k in s["facts"]} for s in sides]
            hit = next((f for f in store.findings if f["state"] == "raised" and f["config"] == primary(store) and held and len(held) == len(sides)
                        and all(a & (set(f["subject"]) | {x["fact"] for x in f["sides"]}) for a in addresses)), None)
            if hit:
                row.update(result="raised", finding=hit["key"])
            elif len(held) == len(sides):
                row["result"] = "comparable"
            else:
                row["result"] = "one-side" if held else "no-side"
        counts[row["result"]] += 1
        rows.append(row)
    states = {s: sum(1 for f in store.findings if f["state"] == s) for s in st.FINDING_STATES}
    return {"cases": len(tasks), "counts": counts, "raised_share": share(counts["raised"], len(tasks)), "findings": states,
            "rows": rows}


def staleness(store: st.Store, edits: list[dict], refreshed: st.Store | None) -> dict:
    rows = []
    for edit in edits:
        marks = st.marks(store, edit["versions"])
        by_address: dict[str, list[dict]] = {}
        for key, mark in marks.items():
            by_address.setdefault(key.partition("|")[0], []).append(mark)
        paths = {store.sources[s].get("path") for s in edit["versions"] if s in store.sources}
        named = [a for a in edit.get("stale") or []
                 if by_address.get(a) and all(m["mark"] == "stale" and set(m["files"]) & paths for m in by_address[a])]
        kept = [a for a in edit.get("fresh") or [] if by_address.get(a) and all(m["mark"] == "fresh" for m in by_address[a])]
        row = {"edit": edit["id"], "stale": len(edit.get("stale") or []), "stale_named": len(named),
               "fresh": len(edit.get("fresh") or []), "kept_fresh": len(kept), "marked_stale": sum(1 for m in marks.values() if m["mark"] == "stale"),
               "refreshed": None, "refresh_ok": None, "state_moved": None, "files_untouched": []}
        if refreshed is not None:
            after = st.marks(refreshed, {})
            ok = 0
            for address, want in (edit.get("refreshed") or {}).items():
                fact = refreshed.get(address)
                ok += bool(fact and fact["status"] == "held" and probe.same(probe.dig(fact, want["field"]), want["equals"])
                           and after[st.fact_key(fact)]["mark"] == "fresh"
                           and all(refreshed.sources[s]["version"] == v for s, v in edit["versions"].items() if s in refreshed.sources and v))
            a, b = store.manifest["files"], refreshed.manifest["files"]
            row.update(refreshed=len(edit.get("refreshed") or {}), refresh_ok=ok,
                       state_moved=store.manifest["state"]["id"] != refreshed.manifest["state"]["id"],
                       files_untouched=sorted(n for n in a if a[n] == b.get(n)))
        rows.append(row)
    return {"edits": len(edits), "stale": sum(r["stale"] for r in rows), "stale_named": sum(r["stale_named"] for r in rows),
            "fresh": sum(r["fresh"] for r in rows), "kept_fresh": sum(r["kept_fresh"] for r in rows),
            "refreshed": sum(r["refreshed"] or 0 for r in rows), "refresh_ok": sum(r["refresh_ok"] or 0 for r in rows), "rows": rows}


def cost(store: st.Store, refreshed: st.Store | None) -> dict:
    blank = {"seconds": None, "tokens": None, "llm_calls": None}
    return {"build": {**blank, **(store.cost.get("build") or {})},
            "update": {**blank, **((refreshed.cost if refreshed else store.cost).get("update") or {})}}


def score(store: st.Store, family: str, questions: list[dict] = (), need_probes: list[dict] = (), tasks: list[dict] = (),
          case_probes: list[dict] = (), second: st.Store | None = None, edits: list[dict] = (),
          refreshed: st.Store | None = None) -> dict:
    m = store.manifest
    facts = {p: {"held": len(store.select(plane=p, held=True)), "gap": len(store.select(plane=p)) - len(store.select(plane=p, held=True))}
             for p in st.contract()["planes"]}
    return {"schema": SCHEMA, "family": family,
            "store": {"project": m["project"], "state": m["state"]["id"], "version": m["version"], "contract": m["contract"],
                      "content": m["content"]},
            "contract_errors": st.check(store), "facts": facts,
            "needs": needs(store, list(questions), list(need_probes)), "chip_use": chip_use(store),
            "determinism": determinism(store, second), "cases": cases(store, list(tasks), list(case_probes)),
            "staleness": staleness(store, list(edits), refreshed), "cost": cost(store, refreshed)}


def cell(value: Any) -> str:
    return "not measured" if value is None else str(value)


def table(scores: list[Mapping[str, Any]]) -> str:
    head = ["Family", "Store version", "Need lists held", "Questions answerable", "Chip use: read, inferred, confirmed, gap",
            "Same bytes on a second read", "Cases raised (comparable)", "Stale named, kept fresh, refreshed",
            "Build: seconds, tokens", "Update: seconds, tokens"]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for s in scores:
        n, c, t, d = s["needs"], s["cases"], s["staleness"], s["determinism"]
        inside = n["needs"] - n["counts"]["outside"]
        use = "; ".join(f"{i.partition(':')[2]} ({u['binding']}) {u['read']}, {u['inferred']}, {u['confirmed']}, {u['gap']}"
                        for i, u in sorted(s["chip_use"].items()))
        out.append("| " + " | ".join([
            s["family"], s["store"]["version"], f"{n['counts']['held']} of {inside}", f"{n['answerable']} of {n['questions']}", use,
            "not checked" if not d["checked"] else ("yes" if d["same"] else "no: " + ", ".join(d["differing"])),
            f"{c['counts']['raised']} of {c['cases']} ({c['counts']['comparable']})",
            f"{t['stale_named']} of {t['stale']}, {t['kept_fresh']} of {t['fresh']}, {t['refresh_ok']} of {t['refreshed']}",
            f"{cell(s['cost']['build']['seconds'])}, {cell(s['cost']['build']['tokens'])}",
            f"{cell(s['cost']['update']['seconds'])}, {cell(s['cost']['update']['tokens'])}"]) + " |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.factstore.score")
    ap.add_argument("store", type=Path)
    ap.add_argument("--family", required=True)
    ap.add_argument("--needs", type=Path)
    ap.add_argument("--need-probes", type=Path)
    ap.add_argument("--cases", type=Path)
    ap.add_argument("--case-probes", type=Path)
    ap.add_argument("--second", type=Path)
    ap.add_argument("--edits", type=Path)
    ap.add_argument("--refreshed", type=Path)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    rows = {k: st.read_jsonl(p) if p else [] for k, p in (("q", a.needs), ("np", a.need_probes), ("c", a.cases),
                                                           ("cp", a.case_probes), ("e", a.edits))}
    s = score(st.Store.load(a.store), a.family, rows["q"], rows["np"], rows["c"], rows["cp"],
              st.Store.load(a.second) if a.second else None, rows["e"], st.Store.load(a.refreshed) if a.refreshed else None)
    if a.json:
        a.json.write_text(json.dumps(s, sort_keys=True, indent=1) + "\n")
    sys.stdout.write(table([s]))
    return 1 if s["contract_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
