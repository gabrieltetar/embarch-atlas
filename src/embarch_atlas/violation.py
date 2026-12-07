"""The violation ledger: every finding of every rule, keyed by rule, variant and subject, in one file per build and
hardware configuration (`violations.json`)."""
from __future__ import annotations

import collections
import json
import re
from pathlib import Path

from embarch_atlas import rules
from embarch_atlas.common import read_json, read_jsonl, write_json

SCHEMA = 1
FILE = "violations.json"
LIVE = ("open", "lapsed", "not-evaluated", "would-fix", "exception-lapsed")
ORDER = ("error", "warning", "info")
PASSED = "passed"
ADDRESS_PREFIXES = ("grp:", "feat:", "net:", "req:", "dt:", "hw:", "pin:", "pad:", "periph:", "code:", "act:", "st:", "sm:",
                    "thr:", "obj:", "api:", "ent:", "issue:", "rw:", "record:", "doc:", "chain:", "q:", "product")
PAD_RE = re.compile(r"^([A-Za-z0-9_]+):([A-Z]+\d+\w*)-(\w+)$")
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
               "waiver": None, "fixed_by": [], "fixed_kind": None, "would_fix_by": [], "fix": [], "introduced_by": [],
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
                         basis=c.get("basis"), entity=c.get("entity"), source=source)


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
    live = [v for v in rows if v["state"] in LIVE]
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
        r["open"] = sum(1 for v in doc["violations"] if v["rule"] == r["id"] and v["state"] in LIVE)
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


def compare_all(ad: Path, rows: list[dict], results: dict[str, tuple[dict, dict]], by_expr: dict[str, dict],
                primary_expr: str) -> dict[str, dict]:
    return {r["eff"]["key"]: results[r["eff"]["key"]][1] for r in rows}
