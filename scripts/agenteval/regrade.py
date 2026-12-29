"""What changed when stored runs are graded again by today's code: each verdict, each trusted label, and why. It reads files only: no
agent, no judge, nothing written."""
from __future__ import annotations

from collections import Counter

from . import golden as golden_mod
from .answer import TRUSTED
from .report import from_second_look


def why_verdict(old: dict, new: dict, golden_sha: str) -> str:
    if old.get("attempt") != new.get("attempt") or new.get("reclassified"):
        return f"the lookup rule: attempt {new.get('attempt')} is the final one, now {new.get('status')}"
    if from_second_look(new):
        return f"the second look, {new['verdict_from']}"
    if new.get("type") == "judge":
        return "judged since the run" if old.get("verdict") == "unjudged" else "another judgement on file"
    changed = "; the golden set changed since the run" if old.get("golden_sha256") not in (None, golden_sha) else ""
    return f"the grader: {new.get('reason') or 'no reason given'}{changed}"


def label_before(r: dict) -> tuple[str | None, str]:
    """A record from before the computed label holds only the agent's word."""
    if r.get("label"):
        return r["label"].get("label"), "computed"
    return (r.get("answer") or {}).get("label"), "written by the agent"


def changes(raw_finals: dict[str, dict], now: list[dict], golden_sha: str) -> tuple[list[dict], list[dict]]:
    verdicts, labels = [], []
    for r in now:
        old = raw_finals.get(r["run_id"])
        if old is None:
            old = {"verdict": "not final"}
        row = {"run_id": r["run_id"], "sealed": r.get("split") in golden_mod.SEALED}
        if old.get("verdict") != r.get("verdict"):
            verdicts.append({**row, "was": old.get("verdict"), "now": r.get("verdict"), "why": why_verdict(old, r, golden_sha)})
        was, how = label_before(old)
        label = r.get("label") or {}
        if was != label.get("label") and (was in TRUSTED or label.get("label") in TRUSTED):
            labels.append({**row, "was": f"{was or 'none'} ({how})", "now": label.get("label") or "none", "why": label.get("why") or "-"})
    return verdicts, labels


def _table(rows: list[dict]) -> list[str]:
    shown = [r for r in rows if not r["sealed"]]
    out = []
    if shown:
        out = ["| run | was | now | why |", "|---|---|---|---|"]
        out += [f"| {r['run_id']} | {r['was']} | {r['now']} | {str(r['why']).replace('|', '/').replace(chr(10), ' ')} |" for r in shown]
    sealed = Counter((r["was"], r["now"]) for r in rows if r["sealed"])
    if sealed:
        out += [""] * bool(out) + ["Sealed questions, counts only: " + ", ".join(f"{a} to {b} {n}" for (a, b), n in sorted(sealed.items(), key=str)) + "."]
    return out or ["none"]


def render(raw_finals: dict[str, dict], now: list[dict], golden_sha: str) -> str:
    verdicts, labels = changes(raw_finals, now, golden_sha)
    lost = sum(1 for r in now if (r.get("label") or {}).get("lost"))
    d6 = ["| arm | model | wrong under a trusted label, as stored | now |", "|---|---|---:|---:|"]
    before, after = Counter(), Counter()
    for r in now:
        key = (r["arm"], r["model_alias"])
        before[key] += bool(((raw_finals.get(r["run_id"]) or {}).get("classes") or {}).get("wrong_trusted"))
        after[key] += bool(r["classes"]["wrong_trusted"])
    d6 += [f"| {a} | {m} | {before[(a, m)]} | {after[(a, m)]} |" for a, m in sorted(before)]
    lines = [f"# Regrade: {len(now)} final runs, {len(verdicts)} verdicts and {len(labels)} trusted labels changed", "",
             "No agent and no judge was called, and nothing was written."]
    if lost:
        lines.append(f"{lost} runs have no stream left, so their label could not be computed.")
    for title, table in ((f"Verdicts changed: {len(verdicts)}", _table(verdicts)), (f"Trusted labels changed: {len(labels)}", _table(labels)),
                         ("D6 before and after", d6)):
        lines += ["", f"## {title}", "", *table]
    return "\n".join(lines) + "\n"
