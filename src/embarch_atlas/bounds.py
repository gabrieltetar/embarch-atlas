from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import limits as LM
from .common import read_json, write_json

FILE = "bounds.json"
REPORT = "check.json"
LIMIT_RULES = tuple(LM.CLASS_OF.values())
SCALED_PREFIXES = ("relation ", "bound stated")
NEEDS_KIND = {"dt": "devicetree", "kconfig": "kconfig", "elf": "code", "flow": "code"}


def address(dt: dict, node: str, prop: str) -> str:
    from .claims import dt_addr
    return f"{dt_addr(dt, node)}#{prop}"


def compare_kind(lo: float | None, hi: float | None) -> str:
    if lo is not None and hi is not None:
        return "within"
    return "max" if hi is not None else "min" if lo is not None else "none"


def table(rep: dict, dt: dict, docs=None) -> list[dict]:
    rows_by_id = {}
    if docs is not None:
        for kind in ("limit", "timing"):
            for d, r in docs.all_records(kind):
                if r.get("id"):
                    rows_by_id.setdefault(str(r["id"]), LM.make_row(d, r))
    out = []
    for x in rep.get("properties") or []:
        seen: dict[str, dict] = {}
        for c in x.get("comparisons") or []:
            for rid in c["records"]:
                seen.setdefault(rid, c)
        skipped = {s["record"]: s["why"] for s in x.get("skipped") or []}
        for m in x.get("mapped") or []:
            rid = str(m["record"])
            c = seen.get(rid)
            r = rows_by_id.get(rid)
            scaled = (c or {}).get("scaled") or ({} if not str(m.get("why") or "").startswith(SCALED_PREFIXES) else {"formula": m.get("why")})
            out.append({
                "property": address(dt, x["node"], x["prop"]), "node": x["node"], "label": x["label"], "prop": x["prop"],
                "loc": x.get("loc"), "dim": x.get("dim"), "record": rid, "group": m.get("group"), "mapping": m.get("mapping"),
                "via": "scaled" if scaled else "direct", "scale": ({"by": scaled.get("sense"), "si": scaled.get("sense_si")}
                                                                   if scaled.get("sense") else None),
                "doc": r.doc if r else None, "sym": (r.rec.get("sym") if r else None), "row_dim": r.dim if r else None,
                "lo": r.lo if r else None, "hi": r.hi if r else None, "cite": r.cite if r else None,
                "prov": (r.rec.get("prov") if r else None) or "llm-unverified",
                "compare": compare_kind(r.lo, r.hi) if r else "none",
                "verdict": (c["status"] if c else ("skipped" if rid in skipped else "not compared")),
                "why": skipped.get(rid), "weight": (c or {}).get("weight") or LM.WEIGHT.get(str(m.get("group")), "info")})
    return sorted(out, key=lambda r: (r["property"], r["record"]))


def write(atlas: Path, rows: list[dict]) -> None:
    write_json(Path(atlas) / FILE, {"columns": ["property", "record", "compare"], "rows": rows})


def load(atlas: Path) -> list[dict]:
    p = Path(atlas) / FILE
    return list((read_json(p) or {}).get("rows") or []) if p.is_file() else []


def values_of(dt: dict, node: str, prop: str) -> list[float] | None:
    n = (dt.get("nodes") or {}).get(node) or {}
    pv = (n.get("props") or {}).get(prop)
    if pv is None or not n.get("okay", True):
        return None
    p = LM.make_prop(node, prop, "", prop, pv)
    return p.values if p else None


def judge(rows: list[dict], dt: dict) -> dict[str, dict]:
    by: dict[str, list[dict]] = {}
    for r in rows:
        if r["verdict"] in ("inside", "outside"):
            by.setdefault(r["property"], []).append(r)
    out = {}
    for addr, rs in sorted(by.items()):
        vals = values_of(dt, rs[0]["node"], rs[0]["prop"])
        if vals is None:
            out[addr] = {"status": "gone", "rows": rs, "values": None, "comparisons": []}
            continue
        comps = []
        for via in ("direct", "scaled"):
            grp = [r for r in rs if r["via"] == via]
            if not grp:
                continue
            vs = vals
            if via == "scaled":
                sc = grp[0].get("scale") or {}
                factor = values_of(dt, rs[0]["node"], sc["by"]) if sc.get("by") else None
                if not factor:
                    continue
                vs = [v * factor[0] for v in vals]
            lrows = [LM.Row(r["doc"] or "", {"sym": r["sym"], "prov": r["prov"]}, r["record"], r["group"] or "other",
                            r["row_dim"], r["lo"], r["hi"], r["cite"] or "") for r in grp]
            comps += LM.compare(vs, lrows, grp[0]["row_dim"] or grp[0]["dim"] or "", {r["record"]: r["mapping"] for r in grp}, via)
        bad = sorted((c for c in comps if c["status"] == "outside"), key=lambda c: LM.SEV_RANK[c["weight"]])
        out[addr] = {"status": "outside" if bad else "inside", "values": vals, "comparisons": comps,
                     "rule": LM.CLASS_OF[bad[0]["weight"]] if bad else None, "label": rs[0]["label"], "prop": rs[0]["prop"],
                     "worst": bad[0] if bad else None}
    return out


def subject_of(label: str, prop: str) -> str:
    return f"prop:{label}.{prop}"


def ledger_limits(atlas: Path) -> dict[str, dict]:
    from . import violation
    doc = violation.load(atlas) or {}
    return {v["subject"][0]: v for v in doc.get("violations") or []
            if v.get("rule") in LIMIT_RULES and v.get("subject") and v["state"] in violation.LIVE}


def would(rows: list[dict], pinned_dt: dict, layer_dt: dict, atlas: Path) -> dict:
    before, after = judge(rows, pinned_dt), judge(rows, layer_dt)
    ledger = ledger_limits(atlas)
    opens, closes, moved, same = [], [], [], 0
    for addr in sorted(set(before) | set(after)):
        a, b = before.get(addr) or {}, after.get(addr) or {}
        subj = subject_of(a.get("label") or b.get("label") or "", a.get("prop") or b.get("prop") or "")
        was = ledger.get(subj, {}).get("rule") or a.get("rule")
        now = b.get("rule")
        line = {"property": addr, "subject": subj, "pinned": a.get("values"), "build": b.get("values"),
                "was": was, "now": now, "why": _why(b) if now else _why(a)}
        if was == now:
            same += 1
        elif was and not now:
            closes.append(line)
        elif now and not was:
            opens.append(line)
        else:
            moved.append(line)
    return {"would_open": opens, "would_close": closes, "would_move": moved, "unchanged": same}


def _why(j: dict) -> str | None:
    w = j.get("worst") or {}
    if not w:
        c = (j.get("comparisons") or [{}])[0]
        return f"inside {c.get('records', ['?'])[0]} {c.get('ranges', [''])[0]}" if c else None
    return f"{LM.fmt_si(w['value'], w['dim'])} outside {w['records'][0]} {w['ranges'][0]} ({w['group']})"


def stale_rules(f) -> dict[str, list[str]]:
    from . import rules
    kinds = {k: f.edited(k) for k in ("devicetree", "kconfig", "code")} if f is not None and f.known else {}
    out = {}
    for r in rules.built():
        hit = sorted({x for n in r["needs"] for x in kinds.get(NEEDS_KIND.get(n, ""), [])})
        if hit:
            out[r["id"]] = hit
    return out


def limit_claims_stale(ad: Path, atlas: Path, f) -> list[tuple[str, str, str]]:
    from . import claims
    out = []
    try:
        con = claims.connect(claims.ensure(ad, atlas))
    except (OSError, RuntimeError, ValueError):
        return out
    try:
        for c in con.execute("SELECT id, s, o, v FROM claims WHERE p = 'limits' ORDER BY o, s"):
            mk, why = claims.freshness(con, c["id"], f)
            if mk == "stale":
                out.append((c["o"], c["s"][5:], f"{c['v']} in the pinned build; stale ({why})"))
    finally:
        con.close()
    return out


def check(ad: Path, atlas: Path, fw: Path | None = None) -> tuple[list[str], dict]:
    from . import fresh, load as LD, project, violation
    f = fresh.for_atlas(ad, atlas)
    fw = Path(fw) if fw else (f.fw if f is not None else project.fw_dir(ad, project.load_config(ad)))
    lines = [f"check: atlas {atlas.name}, working tree {fw}"]
    report: dict = {"atlas": atlas.name, "at": time.time()}
    if f is None or not f.known:
        lines.append("  no firmware input ledger: per-rule freshness is not known for this atlas")
        return lines, report
    eds = f.edits()
    report["edits"] = eds
    lines.append("  inputs edited since the build: " + ("; ".join(eds) if eds else "none"))
    stale = stale_rules(f)
    doc = violation.load(atlas) or {}
    live = [v for v in doc.get("violations") or [] if v.get("state") in violation.LIVE]
    per = {rid: sum(1 for v in live if v["rule"] == rid) for rid in stale}
    report["stale_rules"] = {rid: {"inputs": fs, "open": per[rid]} for rid, fs in stale.items()}
    if stale:
        with_open = sorted(rid for rid in stale if per[rid])
        lines.append(f"  not checked: edited, not built: {len(stale)} rules read an edited input; "
                     f"{len(with_open)} of them have open violations ({sum(per.values())} in all):")
        for rid in with_open:
            lines.append(f"    {rid}: {per[rid]} open ({', '.join(stale[rid])})")
        rest = sorted(rid for rid in stale if not per[rid])
        if rest:
            lines.append(f"    and {len(rest)} with none open: {', '.join(rest)}")
    else:
        lines.append("  every rule's inputs match the build: the ledger is current")
    lim = limit_claims_stale(ad, atlas, f)
    report["limit_verdicts_stale"] = [{"property": p, "record": r, "was": w} for p, r, w in lim]
    for p, r, w in lim:
        lines.append(f"  limit verdict stale: {p} against {r}: {w}")
    layer = LD.product_layer(ad, atlas, fw)
    if layer is None:
        lines.append("  no bench build of the working tree is loaded: the next EmbArch build re-checks the limit rules")
        return lines, report
    rows = load(atlas)
    pinned_dt = read_json(atlas / "dt.json") if (atlas / "dt.json").is_file() else {}
    layer_dt = read_json(layer / "dt.json") if (layer / "dt.json").is_file() else {}
    w = would(rows, pinned_dt, layer_dt, atlas)
    report.update({"layer": str(layer), "layer_label": LD.layer_label(atlas, layer), **w,
                   "not_rerun": sorted(r for r in stale if r not in LIMIT_RULES)})
    lines.append(f"  {LD.layer_label(atlas, layer)}: the limit rules re-run from the bounds table "
                 f"({len(rows)} rows) against it")
    for key, word in (("would_open", "would open"), ("would_close", "would close"), ("would_move", "would move")):
        for x in w[key]:
            lines.append(f"    {word}: {x['now'] or x['was']} {x['subject']} ({x['why']})"
                         + (f"; was {x['was']}" if key == "would_move" else ""))
    lines.append(f"    unchanged: {w['unchanged']} limit verdicts")
    if report["not_rerun"]:
        lines.append(f"    not re-run on the bench build: {', '.join(report['not_rerun'])} (they run at the next atlas build)")
    write_json(layer / REPORT, report)
    lines.append(f"  report: {layer / REPORT} (the pinned ledger is not touched)")
    return lines, report


def cmd_check(args) -> int:
    from . import common
    from .query import current_atlas
    ad = common.atlas_dir(args.atlas_dir)
    atlas = current_atlas(ad, args.atlas)
    if atlas is None:
        print("check: no atlas")
        return 2
    lines, _ = check(ad, atlas)
    print("\n".join(lines))
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("check", help="which rules read an input edited since the build, which limit verdicts went stale, and "
                                     "what a loaded bench build of the working tree would open or close")
    p.add_argument("--atlas", help="atlas id (default: current)")
    p.set_defaults(func=cmd_check)


VIOLATION_LINE = re.compile(r"^(V\d+) (\w+) (\S+) \[([\w-]+)\] (\S+):")


def mark_violations(ad: Path, atlas: Path, text: str) -> str:
    from . import fresh
    f = fresh.for_atlas(ad, atlas)
    if f is None or not f.known or not f.edits():
        return text
    stale = stale_rules(f)
    touched = {p for p, _r, _w in limit_claims_stale(ad, atlas, f)}
    props = {subject_of(r["label"], r["prop"]): r["property"] for r in load(atlas)}
    named = {}
    try:
        dts, _broad = f.dts_touched()
        named = {(str(k[0]), str(k[1])): rel for k, rel in dts.items()}
    except (OSError, ValueError, AttributeError):
        pass
    out, n = [], 0
    for ln in text.split("\n"):
        m = VIOLATION_LINE.match(ln)
        if m and m.group(3) in stale:
            prop = props.get(m.group(5))
            if m.group(3) in LIMIT_RULES and prop and prop not in touched:
                out.append(ln + "  [fresh (its property is unaffected by the edit)]")
                continue
            hit = next((f"{rel}: {lab} {pr}" for (lab, pr), rel in sorted(named.items())
                        if re.search(rf"\b{re.escape(lab)}[. ]{re.escape(pr)}\b", ln)), None)
            if hit or (m.group(3) in LIMIT_RULES and prop):
                out.append(ln + f"  [stale ({hit or ', '.join(stale[m.group(3)])}): edited, not built]")
            else:
                out.append(ln + f"  [not checked: its rule reads {', '.join(stale[m.group(3)])}, edited, not built]")
            n += 1
            continue
        out.append(ln)
    body = "\n".join(out).rstrip("\n")
    if n:
        body += (f"\nfreshness: {n} of these violations come from a rule that reads an input edited since the build; "
                 "they are not checked until the next EmbArch build (`embarch-atlas check` says what a loaded bench "
                 "build of the working tree would open or close)")
    return body + "\n"
