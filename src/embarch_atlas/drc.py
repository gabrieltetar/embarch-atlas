"""`embarch-atlas drc`: the rule check's report, read from violations.json. It runs nothing; `join` writes the file."""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

from embarch_atlas import ruleconfig, rules, violation

SENTENCE = "Every violation is two cited sources that disagree, or an absence with its search. It is not a measurement."
TIER_ORDER = ("core", "safety", "transport", "interface", "platform", "power", "service")
COLLAPSE = 10
LIVE = violation.LIVE
FOLDS = (("fixed", "FIXED BY REWORK", "the board as fabricated has these; the next layout must take the fix in"),
         ("waived", "WAIVED", None), ("excepted", "EXCEPTED", None), ("not-evaluated", "NOT EVALUATED", None))


def tier_rank(v: dict) -> int:
    return TIER_ORDER.index(v["tier"]) if v.get("tier") in TIER_ORDER else len(TIER_ORDER)


def counts_line(doc: dict) -> str:
    c = doc["counts"]
    parts = [f"{c['error']} error{'s' if c['error'] != 1 else ''}", f"{c['warning']} warning{'s' if c['warning'] != 1 else ''}",
             f"{c['info']} info", f"{c['fixed']} fixed by rework", f"{c['waived']} waived", f"{c['lapsed']} waiver lapsed",
             f"{c['excepted']} excepted"]
    if c.get("not_evaluated"):
        parts.append(f"{c['not_evaluated']} not evaluated")
    if c.get("hidden"):
        parts.append(f"{c['hidden']} hidden by atlas.toml")
    return "   ".join(parts)


def keys_of(doc: dict) -> set[str]:
    return {v["key"] for v in doc.get("violations") or []}


def select(doc: dict, rule: str | None = None, cls: str | None = None, severity: str | None = None, entity: str | None = None,
           state: str | None = None, new: set[str] | None = None) -> list[dict]:
    out = []
    for v in doc["violations"]:
        if rule and v["rule"] != rule:
            continue
        if cls and v["cls"] != cls:
            continue
        if severity and v["severity"] != severity:
            continue
        if entity and entity not in set(v["subject"]) | set(v["marks"]) | {v["entity"]}:
            continue
        if state and v["state"] != state:
            continue
        if new is not None and v["key"] not in new:
            continue
        out.append(v)
    return out


def render(doc: dict, *, rows: list[dict] | None = None, show_info: bool = False, hide: tuple[str, ...] = ("map",),
           base: dict | None = None, base_name: str | None = None, config_line: str | None = None) -> str:
    rows = doc["violations"] if rows is None else rows
    cfg = doc["config"]
    ja = doc.get("judged_against") or {}
    head = f"Rule check: {doc['atlas']}, hardware configuration {cfg['expr']} ({doc['build_kind']} build)"
    if ja.get("newer"):
        head += f"; judged against {ja['expr']}, and a newer revision {ja['newer']} exists"
    if ja.get("built_for"):
        head += f"; this firmware was built for {ja['built_for']}"
    if doc.get("skipped"):
        head += f"; {len(doc['skipped'])} configuration(s) not computed past the cap: {', '.join(doc['skipped'])}"
    L = [head, SENTENCE, "", "  " + counts_line(doc)]
    if base is not None:
        new, gone = keys_of(doc) - keys_of(base), keys_of(base) - keys_of(doc)
        L.append(f"  new since {base_name}: +{len(new)}  -{len(gone)}")
    ran = [r for r in doc["rules"] if r["ran"]]
    L.append(f"  {len(ran)} rules ran, {len(doc['not_run'])} not run, {len(rules.proposed())} proposed and not built")
    if config_line:
        L.append(f"  {config_line}")
    live = [v for v in rows if v["state"] in LIVE and v["cls"] not in hide and not v.get("built_for")]
    for sev in ("error", "warning"):
        sel = sorted((v for v in live if v["severity"] == sev), key=lambda v: (tier_rank(v), v["rule"], v["key"]))
        if not sel:
            continue
        L += ["", f"{sev.upper()} ({len(sel)})"]
        by = collections.OrderedDict()
        for v in sel:
            by.setdefault(v["rule"], []).append(v)
        for rid, vs in by.items():
            L.append(f"  {rid} ({len(vs)})".ljust(52) + vs[0]["cls"])
            if len(vs) > COLLAPSE:
                L.append(f"    {rid}: {len(vs)} findings, likely one cause (`drc --rule {rid}` lists them)")
                continue
            for v in vs:
                tag = "  waiver lapsed" if v["state"] == "lapsed" else ("  exception lapsed" if v["state"] == "exception-lapsed" else "")
                tag += "  new" if v.get("new") else ""
                L.append(f"    {v['id']}  {v['entity']}   {v['summary'][:150]}{tag}")
    info = [v for v in live if v["severity"] == "info"]
    if info:
        L += ["", f"INFO ({len(info)})"]
        if show_info:
            L += [f"    {v['id']}  {v['rule']}  {v['entity']}   {v['summary'][:150]}" for v in info]
        else:
            L += [f"  {rid}: {n}" for rid, n in sorted(collections.Counter(v["rule"] for v in info).items())]
    for state, title, note in FOLDS:
        sel = [v for v in rows if v["state"] == state]
        if not sel:
            continue
        L += ["", f"{title} ({len(sel)})" + (f"        {note}" if note else "")]
        for v in sel:
            if state == "fixed" and v.get("fixed_kind") == "build-dependency":
                L.append(f"  {v['rule']}   {v['entity']}   this build needs rework {', '.join(v.get('fixed_by') or ['?'])}: "
                         f"on a board without it, {v['summary'][:160]}")
                continue
            extra = ", ".join(v.get("fixed_by") or []) if state == "fixed" else (
                (v.get("waiver") or {}).get("reason", "") if state == "waived" else (v.get("exception") or {}).get("says", "") or v.get("not_evaluated") or "")
            L.append(f"  {v['rule']}   {v['entity']}   {extra}".rstrip())
    if any(v["state"] == "fixed" for v in rows):
        L.append(f"  {sum(1 for v in rows if v['state'] == 'fixed')} violations are fixed by rework and not by the layout.")
    built = [v for v in rows if v.get("built_for")]
    if built:
        L += ["", f"FIRMWARE BUILT FOR {built[0]['built_for']} ({len(built)} differences)        "
                  "outside this view's counts: the build's devicetree and image judged against hardware it was not built for"]
        L += [f"  {v['rule']}   {v['entity']}   {v['summary'][:120]}" for v in built[:20]]
    if doc["not_run"]:
        L += ["", f"NOT RUN ({len(doc['not_run'])})"]
        L += [f"  {r['rule']}: {r['why']}" for r in doc["not_run"][:30]]
    hidden = [c for c in hide if any(v["cls"] == c for v in rows)]
    if hidden:
        L += ["", f"Hidden classes: {', '.join(hidden)} (`drc --class <name>` shows them)"]
    return "\n".join(L) + "\n"


def exit_code(doc: dict, fail_on: str) -> int:
    if fail_on == "never":
        return 0
    want = ("error",) if fail_on == "error" else ("error", "warning")
    return int(any(v["state"] in LIVE and v["severity"] in want and not v.get("built_for") for v in doc["violations"]))


def one(doc: dict, vid: str) -> str | None:
    v = next((x for x in doc["violations"] if x["id"] == vid or x["key"] == vid), None)
    if v is None:
        return None
    L = [f"{v['severity']}  {v['rule']}  {v['entity']}   [{v['state']}]", f"  {v['summary']}"]
    if v.get("severity_reason"):
        L.append(f"  severity: {v['severity_reason']}")
    L += [f"  evidence  {e['src']}  {e['says']}" for e in v["evidence"]]
    L.append(f"  settle    {v['settle']}")
    for k in ("settle_cmd", "waive_cmd"):
        if v.get(k):
            L.append(f"  {k[:-4]:9} {v[k]}")
    if v.get("exception"):
        L.append(f"  exception {v['exception']['kind']}: {v['exception']['says']}")
    if v.get("values"):
        L.append(f"  values    {json.dumps(v['values'], ensure_ascii=False)[:300]}")
    L.append(f"  key       {v['key']}")
    return "\n".join(L) + "\n"


def entity_lines(doc: dict | None, entity: str) -> list[str]:
    if not doc:
        return []
    out = []
    for v in select(doc, entity=entity):
        out.append(f"violation {v['rule']} {v['severity']} [{v['state']}]: {v['summary'][:140]}"
                   + (f"; waive: {v['waive_cmd']}" if v.get("waive_cmd") and v["state"] in LIVE else ""))
    return out


COMPACT_TOP_RULES = 3


def top_rules(doc: dict, n: int = COMPACT_TOP_RULES) -> list[tuple[str, int]]:
    by = collections.Counter(v["rule"] for v in doc["violations"] if v["state"] in LIVE and v["severity"] != "info"
                             and not v.get("built_for"))
    return sorted(by.items(), key=lambda kv: (-kv[1], kv[0]))[:n]


def map_section(doc: dict | None, compact: bool = False) -> list[str]:
    if not doc:
        return []
    c = doc["counts"]
    if compact:
        top = top_rules(doc)
        return ["## Rule check", f"{c['error']} errors, {c['warning']} warnings, {c['info']} info ({doc['build_kind']} build)."
                + (" Top rules: " + ", ".join(f"{r} {k}" for r, k in top) + "." if top else ""),
                "Full list: `embarch-atlas drc`, or the `violations` lookup.", ""]
    L = ["## Rule check", f"{c['error']} errors, {c['warning']} warnings, {c['info']} info; {c['fixed']} fixed by rework, "
                          f"{c['waived']} waived, {c['excepted']} excepted ({doc['build_kind']} build)."]
    errs = [v for v in doc["violations"] if v["state"] in LIVE and v["severity"] == "error"][:3]
    L += [f"- error: {v['rule']} {v['entity']}" for v in errs]
    cov = sorted({v["feature"] for v in doc["violations"] if v["rule"] == "feature-no-code" and v["state"] in LIVE
                  and v["severity"] != "info" and v.get("feature")})
    if cov:
        L.append(f"- firmware coverage: {len(cov)} feature(s) have hardware and no code in product reach ({', '.join(cov[:4])})")
    L += ["Full list: `embarch-atlas drc`, or the `violations` lookup.", ""]
    return L


def mcp_violations(atlas: Path, rule=None, cls=None, severity=None, entity=None, state=None, limit: int = 40) -> str:
    doc = violation.load(atlas)
    if doc is None:
        return "src: none\n\nNo violations.json in this atlas: run `embarch-atlas join`.\n"
    rows = select(doc, rule, cls, severity, entity, state)
    body = [counts_line(doc), SENTENCE, ""]
    body += [f"{v['id']} {v['severity']} {v['rule']} [{v['state']}] {v['entity']}: {v['summary'][:200]}" for v in rows[:limit]]
    if len(rows) > limit:
        body.append(f"... {len(rows) - limit} more (filter by rule, cls, severity, entity or state)")
    return f"src: {atlas.name}/violations.json\n\n" + "\n".join(body) + "\n"


def cmd_drc(args) -> int:
    from embarch_atlas.build import resolve_atlas, resolve_atlas_dir
    from embarch_atlas.query import current_atlas
    ad = resolve_atlas_dir(args)
    try:
        atlas = resolve_atlas(ad, args.atlas) if args.atlas else current_atlas(ad, None)
    except (SystemExit, FileNotFoundError, ValueError) as e:
        print(f"drc: {e}", file=sys.stderr)
        return 2
    doc = violation.load(atlas) if atlas else None
    if doc is None:
        print(f"drc: no violations.json in {atlas.name}: run `embarch-atlas join` first", file=sys.stderr)
        return 2
    cfg = ruleconfig.load(ad)
    if cfg.refused:
        for r in cfg.refused:
            print(f"drc: refused: {r}", file=sys.stderr)
        return 2
    if args.id:
        text = one(doc, args.id)
        if text is None:
            print(f"drc: no violation {args.id!r} in {atlas.name}", file=sys.stderr)
            return 2
        print(text, end="")
        return 0
    base = base_name = None
    new = None
    if args.base or args.new:
        try:
            batlas = resolve_atlas(ad, args.base) if args.base else None
        except (SystemExit, FileNotFoundError, ValueError) as e:
            print(f"drc: {e}", file=sys.stderr)
            return 2
        base = violation.load(batlas) if batlas else None
        if base is None:
            print("drc: --new needs --base <atlas> with a violations.json", file=sys.stderr)
            return 2
        base_name = batlas.name
        new = keys_of(doc) - keys_of(base) if args.new else None
    state = "waived" if args.waived else ("fixed" if args.fixed else None)
    rows = select(doc, args.rule, args.cls, args.severity, args.entity, state, new)
    hide = () if (args.all or args.cls) else tuple(cfg.hide)
    if args.json:
        print(json.dumps({**doc, "violations": rows}, indent=1, ensure_ascii=False))
    else:
        print(render(doc, rows=rows, show_info=args.all or args.severity == "info", hide=hide, base=base, base_name=base_name,
                     config_line=ruleconfig.changed_line(doc)), end="")
    return exit_code({**doc, "violations": rows}, args.fail_on or cfg.fail_on)


def register(sub, groups) -> None:
    p = sub.add_parser("drc", help="the rule check's report: every violation of this build and hardware configuration")
    p.add_argument("id", nargs="?", help="one violation, V<n> or its key, in full")
    p.add_argument("--atlas", help="an atlas id (default: current)")
    p.add_argument("--rule")
    p.add_argument("--class", dest="cls", choices=rules.CLASSES)
    p.add_argument("--severity", choices=("error", "warning", "info"))
    p.add_argument("--entity", help="an address the violation names")
    p.add_argument("--new", action="store_true", help="only what is new since --base")
    p.add_argument("--base", help="an older atlas to compare with")
    p.add_argument("--waived", action="store_true")
    p.add_argument("--fixed", action="store_true")
    p.add_argument("--all", action="store_true", help="info rows in full, and every class")
    p.add_argument("--json", action="store_true")
    p.add_argument("--fail-on", dest="fail_on", choices=ruleconfig.FAIL_ON)
    p.set_defaults(func=cmd_drc)
