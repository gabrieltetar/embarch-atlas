"""The violation ledger: every finding of every rule, keyed by rule, variant and subject, in one file per build and
hardware configuration (`violations.json`)."""
from __future__ import annotations

import collections
import json
import re
from pathlib import Path

from embarch_atlas import rules
from embarch_atlas.addresses import CHANNEL
from embarch_atlas.common import read_json, read_jsonl, write_json

SCHEMA = 1
FILE = "violations.json"
LIVE = ("open", "lapsed", "not-evaluated", "would-fix", "exception-lapsed")
ORDER = ("error", "warning", "info")
PASSED = "passed"
ADDRESS_PREFIXES = ("grp:", "feat:", "net:", "req:", "dt:", "hw:", "pin:", "pad:", "periph:", "code:", "act:", "st:", "sm:",
                    "thr:", "obj:", "api:", "ent:", "issue:", "rw:", "record:", "doc:", "chain:", "q:", "sw:", "product")
PAD_RE = re.compile(r"^([A-Za-z0-9_]+):([A-Z]+\d+\w*" + CHANNEL + r")-(\w+)$")
EXTI_RE = re.compile(r"^EXTI(\d+)$")
RAW_PREFIX = {"reg-": "const", "api-ambiguous": "call", "dt-limit-over-abs-max": "prop", "dt-l": "prop"}


def key_of(rule: str, variant: str | None, subject: list[str]) -> str:
    return f"{rule}|{variant or ''}|{','.join(sorted(subject))}"


def subject_of(c: dict, boards: set[str], feature_root: dict[str, str] | None = None) -> list[str]:
    from embarch_atlas.mapq import PORT_RE, entity_of
    if c.get("subject"):
        subj = list(c["subject"])
    else:
        key = str(c.get("key") or "")
        cls = c.get("class") or ""
        if key.startswith(cls + ":") and c.get("about"):
            subj = list(c["about"])
        else:
            if key.startswith(cls + ":"):
                key = key[len(cls) + 1:]
            ent = entity_of({"key": key}, boards)
            m = PAD_RE.match(key)
            if ent:
                subj = [ent]
            elif key.startswith(ADDRESS_PREFIXES):
                subj = [key]
            elif m and m[1] in boards:
                subj = [f"pad:{m[1]}:{m[2]}-{m[3]}"]
            elif EXTI_RE.match(key):
                subj = [f"exti:{EXTI_RE.match(key)[1]}"]
            elif PORT_RE.match(key):
                subj = [f"pin:{key}"]
            else:
                subj = [f"{RAW_PREFIX.get(cls) or RAW_PREFIX.get(cls[:4]) or 'key'}:{key}"]
    root = feature_root or {}
    return sorted({root.get(s, s) for s in subj})


def feature_roots(ad: Path) -> dict[str, str]:
    p = Path(ad) / "features.json"
    if not p.is_file():
        return {}
    out = {}
    for f in read_json(p).get("features") or []:
        first = (f.get("aliases") or [f["id"]])[0]
        out[f["id"]] = first
        for a in f.get("aliases") or []:
            out[a] = first
    return out


def evidence_rows(ev: list) -> list[dict]:
    rows = []
    for e in ev or []:
        if isinstance(e, dict):
            rows.append({"src": str(e.get("src") or ""), "says": str(e.get("says") or ""), **({"cite": e["cite"]} if e.get("cite") else {})})
        else:
            src, _, says = str(e).partition(" ")
            rows.append({"src": src, "says": says or src})
    return rows


class Ledger:
    def __init__(self, boards: set[str], feature_root: dict[str, str] | None = None):
        self.boards = boards
        self.root = feature_root or {}
        self.rows: dict[str, dict] = {}
        self.evaluated: dict[str, set[str]] = collections.defaultdict(set)
        self.not_run: list[dict] = []

    def emit(self, rule: str, subject: list[str], summary: str, *, variant: str | None = None, severity: str | None = None,
             marks: list[str] | None = None, values: dict | None = None, evidence: list | None = None, settle: str | None = None,
             basis: str | None = None, severity_reason: str | None = None, reads: list[str] | None = None,
             entity: str | None = None, planes: list[str] | None = None, source: str = "detector") -> dict | None:
        r = rules.require(rule)
        if severity == "check" and r["severity"] in ORDER:
            severity = r["severity"]
        sev = severity if severity in ORDER else rules.migrate(severity) if severity else r["severity"]
        subj = sorted({self.root.get(s, s) for s in subject})
        key = key_of(r["id"], variant, subj)
        self.evaluated[r["id"]].add(key)
        if sev == PASSED:
            return None
        if basis == "pin-name" and sev in ORDER:
            sev = rules.move(sev, -1)
            severity_reason = severity_reason or "fallback: the schematic's pin name, no datasheet record"
        row = self.rows.get(key)
        if row:
            row["evidence"] += [e for e in evidence_rows(evidence) if e not in row["evidence"]]
            if ORDER.index(sev) < ORDER.index(row["severity"]):
                row["severity"] = sev
            return row
        row = {"rule": r["id"], "cls": r["cls"], "variant": variant, "severity": sev, "severity_reason": severity_reason,
               "basis": basis, "state": "open", "key": key, "subject": subj, "entity": entity or subj[0],
               "marks": sorted(set(marks or subj)), "reads": sorted(set(reads or [])), "reads_declared": reads is not None,
               "values": values or {}, "planes": planes or [], "summary": summary, "evidence": evidence_rows(evidence),
               "settle": settle or rules.settle_text(r["id"]), "settle_cmd": None,
               "waive_cmd": (f"embarch-atlas waive {r['id']} {subj[0]} --reason \"<why>\" --basis \"<who, where>\""
                             if r["waivable"] else None),
               "waiver": None, "fixed_by": [], "fixed_kind": None, "fixed_kind_basis": None, "would_fix_by": [], "fix": [], "introduced_by": [],
               "not_evaluated": None, "exception": None, "built_for": None, "in_configs": [], "issue": None, "new": False,
               "tier": None, "feature": None, "question": None, "focus": f"#atlas?focus={entity or subj[0]}", "_source": source}
        self.rows[key] = row
        return row

    def seen(self, rule: str, subject: list[str], variant: str | None = None) -> None:
        r = rules.require(rule)
        self.evaluated[r["id"]].add(key_of(r["id"], variant, sorted({self.root.get(s, s) for s in subject})))

    def from_candidate(self, c: dict, source: str = "mismatch") -> dict | None:
        subj = subject_of(c, self.boards, self.root)
        return self.emit(c["class"], subj, c.get("summary") or c["class"], variant=c.get("variant"), severity=c.get("severity"),
                         marks=c.get("marks"), values=c.get("values"), evidence=c.get("evidence"), settle=c.get("settle"),
                         basis=c.get("basis"), entity=c.get("entity"), source=source, reads=c.get("reads"))


def doc_check_rollup(L: Ledger, ad: Path, atlas: Path) -> None:
    used = {r.get("id") for r in read_jsonl(atlas / "second_look_queue.jsonl")} if (atlas / "second_look_queue.jsonl").is_file() else set()
    docs = Path(ad) / "docs"
    if not docs.is_dir():
        return
    for d in sorted(p for p in docs.iterdir() if (p / "checks.json").is_file()):
        try:
            j = read_json(d / "checks.json")
        except (OSError, ValueError):
            continue
        failing = [r for r in j.get("records") or [] if r.get("status") == "failed" or r.get("issues")]
        if not failing:
            continue
        hot = [r for r in failing if r.get("id") in used]
        total = len(j.get("records") or [])
        sev = "warning" if hot else "info"
        what = (f"{len(hot)} record(s) the atlas uses fail their translation checks ({', '.join(sorted(r['id'] for r in hot)[:3])})"
                if hot else f"{len(failing)} of {total} records fail their translation checks; none of them is one the atlas uses")
        L.emit("doc-check-failing", [f"doc:{d.name}"], f"{d.name}: {what}", severity=sev,
               evidence=[{"src": "doc check", "says": "; ".join(sorted({i for r in (hot or failing)[:5] for i in r.get("issues") or []}))[:400]}],
               settle="fix the record, then `doc check` again", source="doc-check")


def ordered(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda v: (ORDER.index(v["severity"]), v["rule"], v["key"]))


def counts(rows: list[dict]) -> dict:
    live = [v for v in rows if v["state"] in LIVE and not v.get("built_for")]
    st = collections.Counter(v["state"] for v in rows)
    return {"error": sum(v["severity"] == "error" for v in live), "warning": sum(v["severity"] == "warning" for v in live),
            "info": sum(v["severity"] == "info" for v in live), "waived": st["waived"],
            "waived_error": sum(1 for v in rows if v["state"] == "waived" and v["severity"] == "error"),
            "lapsed": st["lapsed"], "fixed": st["fixed"], "excepted": st["excepted"], "not_evaluated": st["not-evaluated"],
            "hidden": 0, "new": 0, "cleared": 0}


def rule_rows(L: Ledger, rows: list[dict]) -> list[dict]:
    out = []
    for rid in sorted(set(L.evaluated) | {v["rule"] for v in rows}):
        r = rules.require(rid)
        mine = [v for v in rows if v["rule"] == rid]
        live = [v for v in mine if v["state"] in LIVE]
        ran = max(len(L.evaluated.get(rid, ())), len(mine))
        out.append({"id": rid, "cls": r["cls"], "severity": r["severity"] if r["severity"] in ORDER else "info",
                    "default": r["severity"] if r["severity"] in ORDER else "info", "configured": None, "ran": ran,
                    "passed": ran - len(mine), "open": len(live), "hidden": 0, "collapsed": len(live) > 10,
                    "measured": r.get("measured") or "unmeasured"})
    return out


def check_rules(report: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for c in report.get("candidates") or []:
        if c.get("check"):
            out.setdefault(c["check"], c["class"])
    return out


def not_run_rows(report: dict) -> list[dict]:
    named = check_rules(report)
    rows = []
    for n in report.get("not_run") or []:
        name = n.get("check") or n.get("name") or ""
        rows.append({"rule": named.get(name) or name, "why": n.get("why") or n.get("needs") or "not run"})
    for c in report.get("checks_with_nothing_to_check") or []:
        name = c if isinstance(c, str) else (c.get("check") or "")
        rows.append({"rule": named.get(name) or name, "why": "nothing to compare: the check found no item, which is not a pass"})
    return rows


def finish(L: Ledger, atlas_id: str, *, config: dict, build_kind: str = "bring-up", report: dict | None = None,
           judged_against: dict | None = None) -> dict:
    rows = ordered(list(L.rows.values()))
    for i, v in enumerate(rows, 1):
        v["id"] = f"V{i}"
    out_rows = [{"id": v["id"], **{k: x for k, x in v.items() if k not in ("id", "_source")}} for v in rows]
    doc = {"schema": SCHEMA, "atlas": atlas_id, "config": config, "base": None, "build_kind": build_kind,
           "judged_against": judged_against or {"expr": config["expr"], "newer": None, "built_for": None},
           "rules_version": rules.version(), "counts": counts(out_rows), "rules": rule_rows(L, out_rows),
           "not_run": not_run_rows(report or {}) + L.not_run,
           "evaluated": {k: sorted(v) for k, v in sorted(L.evaluated.items())}, "skipped": [], "violations": out_rows}
    return doc


DEFAULT_CONFIG = {"id": "default", "expr": "default", "name": None, "key": "0" * 64, "primary": True, "preview": False}


def build(ad: Path, atlas: Path, report: dict, boards: set[str], stamp: dict | None = None, config: dict | None = None) -> dict:
    L = Ledger(boards, feature_roots(ad))
    for c in report.get("candidates") or []:
        L.from_candidate(c)
    for rid, raw in (report.get("evaluated") or {}).items():
        for k in raw:
            if k.startswith("["):
                variant, subj = json.loads(k)
                L.seen(rid, subj, variant)
            else:
                L.seen(rid, subject_of({"key": k, "class": rid}, boards, L.root))
    org = read_json(atlas / "organize.json") if (atlas / "organize.json").is_file() else {}
    for c in org.get("checks") or []:
        L.from_candidate(c, source="organizer")
    g = read_json(atlas / "graph.json") if (atlas / "graph.json").is_file() else {}
    for p in g.get("problems") or []:
        if p.get("cls") == "second-look":
            L.emit("second-look", [f"doc:{p['key']}"], p.get("title") or "a fact the atlas uses has no confirming second look",
                   severity="warning", marks=p.get("marks") or p.get("nodes"), settle=p.get("settle"),
                   evidence=[{"src": r.get("src", ""), "says": r.get("says", "")} for r in p.get("rows") or []], source="graph")
    doc_check_rollup(L, ad, atlas)
    from embarch_atlas import fwcover, hwissues
    fwcover.run(L, ad, atlas, build_kind(ad, (stamp or {}).get("target")))
    from embarch_atlas import platform as PF
    PF.emit(L, stamp or {})
    PF.emit_decoders(L, atlas)
    PF.emit_toolchain(L, stamp or {})
    from embarch_atlas import dtprops
    dtprops.emit(L, stamp or {}, ad, atlas)
    st = hwissues.emit(L, hwissues.load(ad)["issues"], list(L.rows.values()))
    kind = build_kind(ad, (stamp or {}).get("target"))
    doc = finish(L, (stamp or {}).get("id") or atlas.name, config=dict(config or DEFAULT_CONFIG), build_kind=kind, report=report)
    if st:
        doc["issues"] = st
    from embarch_atlas import ruleconfig, waivers
    return waivers.apply(recount(ruleconfig.apply(doc, ruleconfig.load(ad), ad)), ad, atlas)


def recount(doc: dict) -> dict:
    rows = ordered(doc["violations"])
    for i, v in enumerate(rows, 1):
        v["id"] = f"V{i}"
    doc["violations"] = [{"id": v["id"], **{k: x for k, x in v.items() if k != "id"}} for v in rows]
    keep = {k: doc["counts"].get(k, 0) for k in ("hidden", "new", "cleared")}
    doc["counts"] = {**counts(doc["violations"]), **keep}
    for r in doc["rules"]:
        r["open"] = sum(1 for v in doc["violations"] if v["rule"] == r["id"] and v["state"] in LIVE and not v.get("built_for"))
        r["collapsed"] = r["open"] > 10
    return doc


def build_kind(ad: Path, target: str | None) -> str:
    try:
        from embarch_atlas.build import load_toml
        cfg = load_toml(ad)
    except (OSError, ValueError, KeyError, ImportError):
        return "bring-up"
    for t in cfg.get("targets") or []:
        if target is None or t.get("name") == target:
            k = t.get("kind")
            return k if k in ("bring-up", "production") else "bring-up"
    return "bring-up"


def write(atlas: Path, doc: dict) -> None:
    write_json(atlas / FILE, doc)


def load(atlas: Path) -> dict | None:
    p = Path(atlas) / FILE
    return read_json(p) if p.is_file() else None


def dumps(doc: dict) -> str:
    return json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=False)


FIRMWARE_NEEDS = ("dt", "kconfig", "elf", "flow")


def needs_firmware(rule: str) -> bool:
    r = rules.get(rule) or {}
    return bool(set(r.get("needs") or []) & set(FIRMWARE_NEEDS))


BUILD_READS = ("dt:", "cfg:", "code:", "fw:", "build:", "kconfig:", "act:")


def fixed_kind_of(v: dict) -> tuple[str, str]:
    reads = v.get("reads") or []
    if v.get("reads_declared") and reads:
        return ("build-dependency" if any(str(r).startswith(BUILD_READS) for r in reads) else "hardware-fault"), "finding"
    return ("build-dependency" if needs_firmware(v["rule"]) else "hardware-fault"), "rule"


def keys_of(doc: dict | None) -> set[str]:
    return {v["key"] for v in (doc or {}).get("violations") or [] if v["state"] not in ("fixed", "would-fix", "not-evaluated")}


def evaluated_in(doc: dict, key: str) -> bool:
    """The key itself was evaluated, or its rule recorded, with no variant, a subject the key's subject contains: a rule
    that evaluated a regulator evaluated every comparison it derives from it."""
    rule, _variant, subj = key.split("|", 2)
    ev = set((doc.get("evaluated") or {}).get(rule) or [])
    if key in ev or f"{rule}||{subj}" in ev:
        return True
    have = set(subj.split(","))
    return any(k.split("|", 2)[1] == "" and set(k.split("|", 2)[2].split(",")) <= have for k in ev)


def addresses(v: dict) -> set[str]:
    return set(v.get("subject") or []) | set(v.get("marks") or []) | {r.split(".")[0] for r in v.get("reads") or []}


def resolution(c_doc: dict, base_doc: dict, on: list[str], minus: dict[str, dict | None], touched: dict[str, set[str]],
               proposed: set[str]) -> dict:
    """The one comparison of a configuration with its base (settlement 2). A key raised on the base and absent here is
    fixed only when its subject was evaluated and passed here, else not-evaluated. The rework that fixed it is the single
    switch whose configuration without it raises the key again; with none, every rework whose touched parts and nets
    meet the violation. A key raised here and not on the base was introduced, attributed the same way."""
    here, there = keys_of(c_doc), keys_of(base_doc)
    rows = {v["key"]: v for v in base_doc.get("violations") or []}
    fixed, not_eval, introduced = [], [], {}
    for k in sorted(there - here):
        b = rows[k]
        exact = [r for r in on if minus.get(r) is not None and k in keys_of(minus[r])]
        who = exact or [r for r in on if touched.get(r, set()) & addresses(b)]
        if evaluated_in(c_doc, k):
            fixed.append((b, who))
        else:
            why = next((n["why"] for n in c_doc.get("not_run") or [] if n["rule"] == b["rule"]), None)
            not_eval.append((b, who, why or "its rule did not evaluate the subject here"))
    for v in c_doc.get("violations") or []:
        if v["key"] in here - there:
            exact = [r for r in on if minus.get(r) is not None and v["key"] not in keys_of(minus[r])]
            introduced[v["key"]] = exact or [r for r in on if touched.get(r, set()) & addresses(v)]
    return {"fixed": fixed, "not_evaluated": not_eval, "introduced": introduced, "proposed": proposed}


def _copy_row(b: dict, **kw) -> dict:
    row = json.loads(json.dumps(b))
    row.update({"waiver": None, "fix": [], "introduced_by": [], "fixed_by": [], "would_fix_by": [], "fixed_kind": None, "fixed_kind_basis": None,
                "not_evaluated": None, "built_for": None, **kw})
    return row


def issue_states(ad: Path, e, rows: list[dict]) -> list[dict]:
    from embarch_atlas import hw, hwissues
    issues = hwissues.load(ad)["issues"]
    base = hwissues.states(issues, rows)
    on = set(e.reworks())
    out = []
    for s, i in zip(base, issues):
        st = s["state"]
        if st != "not-electrical":
            revs = {f"rev:{lab}:{rev}" for lab, rev, _ in e.boards}
            linked = [hw.rework(ad, r) for r in i.get("reworks") or []]
            linked = [r for r in linked if r and r.get("status") != "proposed"]
            fixed_in = set(i.get("fixed_in") or [])
            absorbed = linked and all(any((x.get("state") == "absorbed") for x in (r.get("revisions") or {}).values()) and
                                      any(f"rev:{r['id'].split(':')[1]}:{rv}" in revs for rv, x in (r.get("revisions") or {}).items()
                                          if x.get("state") == "absorbed") for r in linked)
            if fixed_in & revs or absorbed:
                st = "fixed"
            elif any(r["id"] in on for r in linked):
                st = "reworked"
            elif linked:
                st = "rework-available"
        out.append({"id": s["id"], "state": st, "violations": s["violations"]})
    return out


def compare_all(ad: Path, rows: list[dict], results: dict[str, tuple[dict, dict]], by_expr: dict[str, dict],
                primary_expr: str) -> dict[str, dict]:
    """Every computed configuration's violations after the comparison with its base, then claims, issues and counts."""
    from embarch_atlas import boardfiles, hw, overlay
    docs = {r["eff"]["expr"]: json.loads(json.dumps(results[r["eff"]["key"]][1])) for r in rows}
    by_key = {r["eff"]["key"]: results[r["eff"]["key"]][1] for r in rows}
    raw = _Computed(ad, {r["eff"]["expr"]: results[r["eff"]["key"]][1] for r in rows}, by_key)
    newer = []
    pe = overlay.parse(primary_expr) if primary_expr not in ("default",) else None
    for lab, rev, _ in (pe.boards if pe else ()):
        rs = boardfiles.revisions(ad, lab)
        if rev in rs and rs.index(rev) < len(rs) - 1:
            newer.append(f"{lab}@{rs[-1]}")
    out = {}
    for row in rows:
        e, expr = row["expr"], row["eff"]["expr"]
        doc = docs[expr]
        primary = row["why"] == "primary"
        on = e.reworks()
        proposed = {r for r in on if (hw.rework(ad, r) or {}).get("status") == "proposed"}
        b = hw.base(e)
        base_doc = raw.get(overlay.canon(b)) if b else None
        minus, plus = {}, {}
        for r in on:
            lab, slug = r.split(":")[1], r.split(":")[2]
            rws = (e.board(lab) or ("", ()))[1]
            minus[r] = raw.get(overlay.canon(e.with_reworks(lab, [s for s in rws if s != slug])))
        for lab, rev, rws in e.boards:
            for rw in hw.reworks(ad, lab):
                slug = rw["id"].split(":")[2]
                if rw.get("base") == rev and slug not in rws and rw.get("status") != "proposed":
                    plus[rw["id"]] = raw.get(overlay.canon(e.with_reworks(lab, list(rws) + [slug])))
        touched = {r: hw.touched_addresses(ad, r) for r in on}
        added = []
        if base_doc is not None:
            res = resolution(raw[expr], base_doc, on, minus, touched, proposed)
            for bv, who in res["fixed"]:
                if row["eff"]["preview"] and (not who or set(who) & proposed):
                    added.append(_copy_row(bv, state="would-fix", would_fix_by=who))
                else:
                    kind, basis = fixed_kind_of(bv)
                    added.append(_copy_row(bv, state="fixed", fixed_by=who, fixed_kind=kind, fixed_kind_basis=basis))
            for bv, who, why in res["not_evaluated"]:
                added.append(_copy_row(bv, state="not-evaluated",
                                       not_evaluated=f"not checked with {', '.join(who or on) or 'this configuration'}: {why}"))
            for v in doc["violations"]:
                if v["key"] in res["introduced"]:
                    v["introduced_by"] = res["introduced"][v["key"]]
        for v in doc["violations"]:
            if v["state"] in LIVE:
                v["fix"] = sorted(r for r, d in plus.items() if d is not None and v["key"] not in keys_of(d) and evaluated_in(d, v["key"]))
        claims = {k: r for r in on for k in (hw.rework(ad, r) or {}).get("claims") or []
                  if (hw.rework(ad, r) or {}).get("status") != "proposed"}
        for v in doc["violations"]:
            r = claims.get(v["key"])
            if r and v["state"] in ("open", "lapsed"):
                v["state"] = "waived"
                v["waiver"] = {"id": f"claim:{r}", "reason": f"declared resolved by rework {r}, not checked",
                               "date": ((hw.rework(ad, r) or {}).get("origin") or {}).get("confirmed") or "", "by": "engineer",
                               "lapsed": None, "changed": []}
        doc["violations"] += added
        if not primary:
            for v in doc["violations"]:
                if needs_firmware(v["rule"]) and v["state"] in LIVE:
                    v["built_for"] = primary_expr
        st = issue_states(ad, e, doc["violations"])
        if st:
            doc["issues"] = st
            for s in st:
                if s["state"] == "reworked" and set(s["violations"]) & keys_of(doc):
                    L = Ledger(set())
                    i = next(x for x in hwissues_load(ad) if x["id"] == s["id"])
                    rw = [r for r in i.get("reworks") or [] if r in on]
                    r = L.emit("rework-does-not-resolve", rw[:1] or [s["id"]],
                               f"{', '.join(rw)} is on and {s['id']}'s violation is still raised here: "
                               f"{', '.join(sorted(set(s['violations']) & keys_of(doc))[:3])}",
                               marks=list(i.get("subject") or []), settle="the rework's operations against the issue, or the link",
                               source="configs")
                    if r:
                        doc["violations"].append({k: x for k, x in r.items() if k != "_source"})
        for w in row["eff"].get("warnings") or []:
            ref = w["target"].split(".")[0]
            r = Ledger(set()).emit("overlay-conflict", sorted(w["by"]) + [f"hw:{w['board']}:{ref}"], w["says"],
                                   marks=[f"hw:{w['board']}:{ref}"], settle="one rework supersedes the other, or their order",
                                   source="configs")
            doc["violations"].append({k: x for k, x in r.items() if k != "_source"})
        for s in row["eff"].get("skipped") or []:
            r = Ledger(set()).emit("overlay-not-applied", [s["by"]], f"{s['by']} op {s['op']} ({s['kind']}) is not applied: {s['why']}",
                                   values={"op": s["op"]}, settle="declare-rework --edit, then confirm it again on this revision",
                                   source="configs", variant=str(s["op"]))
            doc["violations"].append({k: x for k, x in r.items() if k != "_source"})
        doc["config"] = {**doc["config"], "id": row["id"], "expr": expr, "name": row.get("name"), "key": row["eff"]["key"],
                         "primary": primary, "preview": row["eff"]["preview"]}
        doc["base"] = {"atlas": (doc.get("base") or {}).get("atlas") or doc["atlas"],
                       "config": overlay.canon(b) if b and base_doc is not None else None}
        doc["judged_against"] = {"expr": primary_expr, "newer": ", ".join(newer) or None,
                                 "built_for": None if primary else primary_expr}
        out[row["eff"]["key"]] = recount(doc)
    live_in: dict[str, list[str]] = collections.defaultdict(list)
    for row in rows:
        for v in out[row["eff"]["key"]]["violations"]:
            if v["state"] in LIVE:
                live_in[v["key"]].append(row["id"])
    for d in out.values():
        for v in d["violations"]:
            v["in_configs"] = sorted(live_in.get(v["key"], []))
    return out


class _Computed(dict):
    """The computed violations by expression; an expression the star deduplicated is found by its content key."""

    def __init__(self, ad: Path, by_expr: dict, by_key: dict):
        super().__init__(by_expr)
        self.ad, self.by_key = ad, by_key

    def get(self, expr, default=None):
        if expr in self:
            return self[expr]
        from embarch_atlas import hw, overlay
        try:
            e = overlay.parse(expr, hw.default_variant(self.ad))
            if hw.refusals(self.ad, e):
                return default
            doc = self.by_key.get(hw.effective(self.ad, e)["key"], default)
        except (overlay.ExprError, hw.ConfigError, OSError):
            return default
        self[expr] = doc
        return doc


def hwissues_load(ad: Path) -> list[dict]:
    from embarch_atlas import hwissues
    return hwissues.load(ad)["issues"]


def transitions(prev: dict, cur: dict) -> list[dict]:
    """Per key, what moved since the base atlas: new (was null), cleared (now null), or a state, severity or values change."""
    a = {v["key"]: v for v in prev.get("violations") or []}
    b = {v["key"]: v for v in cur.get("violations") or []}
    out = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        row = {"key": k, "rule": (y or x)["rule"], "was": x["state"] if x else None, "now": y["state"] if y else None,
               "severity_was": x["severity"] if x else None, "severity_now": y["severity"] if y else None}
        if x and y and (x.get("values") or {}) != (y.get("values") or {}):
            row["values_was"], row["values_now"] = x.get("values") or {}, y.get("values") or {}
        if row["was"] != row["now"] or row["severity_was"] != row["severity_now"] or "values_was" in row:
            out.append(row)
    return out


def since_base(atlas: Path, base: Path | None, doc: dict) -> list[dict] | None:
    """Mark new rows and count new and cleared against the base atlas's ledger; the transitions, or None with no base."""
    if base is None or not (Path(base) / FILE).is_file():
        return None
    prev = read_json(Path(base) / FILE)
    live_prev = {v["key"] for v in prev.get("violations") or [] if v["state"] in LIVE}
    live_now = {v["key"] for v in doc["violations"] if v["state"] in LIVE}
    known = {v["key"] for v in prev.get("violations") or []}
    for v in doc["violations"]:
        v["new"] = v["key"] not in known
    doc["counts"]["new"] = len(live_now - live_prev)
    doc["counts"]["cleared"] = len(live_prev - live_now)
    doc["base"] = {"atlas": Path(base).name, "config": (doc.get("base") or {}).get("config")}
    return transitions(prev, doc)
