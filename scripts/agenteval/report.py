from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable

from . import answer as ans
from . import byhand
from . import golden as golden_mod
from . import grade as grade_mod
from .metrics import capped, family_of

VERDICTS = ("correct", "wrong", "abstained", "invalid", "unjudged")
PAIRS = (("A", "B"), ("B", "C"))
AGREEMENT_FLOOR = 0.9


JUDGED = ("correct", "wrong", "abstained")
SECOND_LOOK = "second look"


def usable_judgement(r: dict, judged: dict[str, dict[str, dict]], judge_model: str) -> dict | None:
    for j in (r.get("judge"), judged.get(r["run_id"], {}).get(judge_model)):
        if j and j.get("verdict") in JUDGED:
            return j
    return None


def disagree(a: dict, b: dict) -> bool:
    return (a.get("must", []) + a.get("must_not", []) != b.get("must", []) + b.get("must_not", [])
            or a.get("verdict") != b.get("verdict"))


def judgement_used(r: dict, judged: dict[str, dict[str, dict]], judge_model: str,
                   second_model: str | None) -> tuple[dict | None, str | None]:
    first = usable_judgement(r, judged, judge_model)
    second = judged.get(r["run_id"], {}).get(second_model) if second_model else None
    if first and second and second.get("verdict") in JUDGED and disagree(first, second):
        return second, f"{SECOND_LOOK}, {second_model}"
    return first, (f"judge, {judge_model}" if first else None)


def from_second_look(r: dict) -> bool:
    return str(r.get("verdict_from") or "").startswith(SECOND_LOOK)


def load_judged(path: Path) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = defaultdict(dict)
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            out[d["run_id"]][d["model"]] = d["judgement"]
    return out


def regrade(records: dict[str, dict], gs: golden_mod.GoldenSet, judged: dict[str, dict[str, dict]],
            judge_model: str, second_model: str | None = None,
            pins_for: Callable[[str], grade_mod.PinNets | None] | None = None,
            of_run: Callable[[dict], dict] | None = None, meaning: grade_mod.Meaning | None = None) -> list[dict]:
    """Every final run graded again from what is stored. `of_run` reads a run's stream for its computed label and its lookups' bytes."""
    qby = gs.by_id()
    out = []
    for rid in sorted(records):
        r = dict(records[rid])
        q = qby.get(r["qid"])
        if q is None:
            continue
        block = r.get("answer")
        if r.get("status") == "valid" and block is not None:
            if q["type"] == "judge":
                first = usable_judgement(r, judged, judge_model)
                j, source = judgement_used(r, judged, judge_model, second_model)
                r["verdict"] = j["verdict"] if j else "unjudged"
                r["judge"] = j
                if source:
                    r["verdict_from"] = source
                if j is not first:
                    r["first_judge"] = first
            else:
                g = grade_mod.grade(q, block, pins_for(r["arm"]) if pins_for else None, meaning)
                r["verdict"], r["reason"] = g.verdict, g.reason
        if of_run is not None:
            r.update(of_run(r))
        r["classes"] = ans.classes(q, r.get("verdict") or ans.INVALID, block, (r.get("label") or {}).get("label"), r.get("final_text"))
        r["kind"], r["difficulty"], r["leak"], r["type"] = q["kind"], q["difficulty"], q["leak"], q["type"]
        r["covered"] = golden_mod.covered(q)
        r["split"] = golden_mod.split_of(q)
        out.append(r)
    return out


def _median(xs: list[float]) -> float | None:
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def _tokens(r: dict) -> int:
    t = r["metrics"].get("tokens") or {}
    return sum(int(t.get(k) or 0) for k in ("input", "output", "cache_write", "cache_read"))


def _cost(r: dict) -> float:
    return float(r["metrics"].get("cost_usd") or 0)


def _secs(r: dict) -> float | None:
    d = r["metrics"].get("duration_ms")
    return d / 1000 if isinstance(d, (int, float)) else None


def cells(runs: list[dict]) -> dict[tuple[str, str], list[dict]]:
    out: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in runs:
        out[(r["arm"], r["model_alias"])].append(r)
    return dict(sorted(out.items()))


def headline(rs: list[dict]) -> dict:
    v = Counter(r["verdict"] for r in rs)
    valid = sum(v[k] for k in ("correct", "wrong", "abstained"))
    hand = sum(r["metrics"].get("by_hand") or 0 for r in rs if r.get("covered"))
    looks = sum(r["metrics"].get("lookups") or 0 for r in rs if r.get("covered"))
    correct = v["correct"]
    kept = [r for r in rs if not capped(r)]
    cost = sum(_cost(r) for r in kept)
    secs = sum(_secs(r) or 0 for r in kept)
    return {
        "runs": len(rs), "valid": valid, **{k: v[k] for k in VERDICTS},
        "correct_pct": (100 * correct / valid) if valid else None,
        "wrong_confident": sum(1 for r in rs if (r.get("classes") or {}).get("wrong_confident")),
        "wrong_trusted": sum(1 for r in rs if (r.get("classes") or {}).get("wrong_trusted")),
        "bypass": byhand.bypass_rate(hand, looks), "by_hand": hand, "lookups": looks,
        "med_tools": _median([sum((r["metrics"].get("tool_calls") or {}).values()) for r in kept]),
        "med_tokens": _median([_tokens(r) for r in kept]),
        "med_secs": _median([_secs(r) for r in kept]),
        "med_usd": _median([_cost(r) for r in kept]),
        "capped": len(rs) - len(kept),
        "usd": cost, "secs": secs,
        "usd_per_correct": cost / correct if correct else None,
        "secs_per_correct": secs / correct if correct else None,
        "models": sorted({r["metrics"].get("model") for r in rs if r["metrics"].get("model")}),
        "hidden": sum(1 for r in rs if r.get("hidden_reads")),
        "looked_up": sum(1 for r in rs if r.get("lookups")),
    }


def _f(x, fmt="{:.0f}") -> str:
    return "-" if x is None else fmt.format(x)


def table_main(runs: list[dict]) -> list[str]:
    out = ["| arm | model | runs | valid | correct | E1 % | wrong | wrong, confident | wrong, trusted label | abstained | invalid | unjudged | E2 bypass | med tools | med tokens | med s | med $ | capped | read a hidden folder | looked up outside the view |",
           "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for (arm, model), rs in cells(runs).items():
        h = headline(rs)
        out.append(f"| {arm} | {model} | {h['runs']} | {h['valid']} | {h['correct']} | {_f(h['correct_pct'], '{:.1f}')} | "
                   f"{h['wrong']} | {h['wrong_confident']} | {h['wrong_trusted']} | {h['abstained']} | {h['invalid']} | "
                   f"{h['unjudged']} | {_f(h['bypass'] * 100 if h['bypass'] is not None else None, '{:.0f} %')} | "
                   f"{_f(h['med_tools'], '{:g}')} | {_f(h['med_tokens'], '{:.0f}')} | {_f(h['med_secs'], '{:.1f}')} | "
                   f"{_f(h['med_usd'], '{:.3f}')} | {h['capped']} | {h['hidden']} | {h['looked_up']} |")
    return out


def table_by(runs: list[dict], key: str) -> list[str]:
    cols = list(cells(runs))
    values = sorted({r[key] for r in runs})
    out = [f"| {key} | " + " | ".join(f"{a} {m}" for a, m in cols) + " |", "|---|" + "---:|" * len(cols)]
    for val in values:
        row = []
        for c in cols:
            rs = [r for r in cells(runs)[c] if r[key] == val]
            h = headline(rs)
            row.append(f"{h['correct']}/{h['valid']}" if rs else "-")
        out.append(f"| {val} | " + " | ".join(row) + " |")
    return out


def paired(runs: list[dict], a: str, b: str) -> tuple[Counter, list[tuple]]:
    idx = {(r["qid"], r["arm"], r["model_alias"], r["repeat"]): r for r in runs}
    counts, broken = Counter(), []
    for (qid, arm, model, rep), ra in sorted(idx.items()):
        if arm != a:
            continue
        rb = idx.get((qid, b, model, rep))
        if rb is None or "invalid" in (ra["verdict"], rb["verdict"]) or "unjudged" in (ra["verdict"], rb["verdict"]):
            continue
        ca, cb = ra["verdict"] == "correct", rb["verdict"] == "correct"
        key = "both right" if ca and cb else "fixed" if cb else "broken" if ca else "both wrong"
        counts[key] += 1
        if key == "broken":
            broken.append((qid, model, rep))
    return counts, broken


def table_paired(runs: list[dict]) -> list[str]:
    out = ["| pair | fixed | broken | both right | both wrong | broken questions |", "|---|---:|---:|---:|---:|---|"]
    arms = {r["arm"] for r in runs}
    for a, b in PAIRS:
        if a in arms and b in arms:
            c, broken = paired(runs, a, b)
            ids = ", ".join(f"{q} ({m} r{rep})" for q, m, rep in broken) or "-"
            out.append(f"| {a} to {b} | {c['fixed']} | {c['broken']} | {c['both right']} | {c['both wrong']} | {ids} |")
    return out


def table_split(runs: list[dict]) -> list[str]:
    out = ["| arm | model | subset | valid | correct | E1 % | wrong, confident | wrong, trusted label | E2 bypass |",
           "|---|---|---|---:|---:|---:|---:|---:|---:|"]
    for (arm, model), rs in cells(runs).items():
        for name, sub in (("all", rs), ("leak: none", [r for r in rs if r["leak"] == "none"]),
                          ("traps", [r for r in rs if r["leak"] == "repo-contradicts"])):
            h = headline(sub)
            out.append(f"| {arm} | {model} | {name} | {h['valid']} | {h['correct']} | {_f(h['correct_pct'], '{:.1f}')} | "
                       f"{h['wrong_confident']} | {h['wrong_trusted']} | "
                       f"{_f(h['bypass'] * 100 if h['bypass'] is not None else None, '{:.0f} %')} |")
    return out


def table_unknowns(runs: list[dict], local: bool) -> list[str]:
    out = ["| arm | model | unknown when unknown | of | wrong |", "|---|---|---:|---:|---|"]
    for (arm, model), rs in cells(runs).items():
        sub = [r for r in rs if r["type"] in ("unknown", "none")]
        ok = sum(1 for r in sub if (r.get("classes") or {}).get("unknown_when_unknown"))
        wrong = [r for r in sub if r["verdict"] == "wrong"]
        if local:
            shown = "; ".join(r["qid"] if r.get("split") in golden_mod.SEALED else
                              f"{r['qid']}: {json.dumps((r.get('answer') or {}).get('answer'), ensure_ascii=False)}" for r in wrong)
        else:
            shown = ", ".join(r["qid"] for r in wrong)
        out.append(f"| {arm} | {model} | {ok} | {len(sub)} | {shown or '-'} |")
    return out


def table_cost(runs: list[dict]) -> list[str]:
    out = ["| arm | model | dollars | seconds | correct | $ per correct | s per correct |", "|---|---|---:|---:|---:|---:|---:|"]
    for (arm, model), rs in cells(runs).items():
        h = headline(rs)
        out.append(f"| {arm} | {model} | {h['usd']:.2f} | {h['secs']:.0f} | {h['correct']} | "
                   f"{_f(h['usd_per_correct'], '{:.3f}')} | {_f(h['secs_per_correct'], '{:.0f}')} |")
    return out


def agreement(runs: list[dict]) -> dict[tuple[str, str], tuple[int, int]]:
    by: dict[tuple, list[str]] = defaultdict(list)
    for r in runs:
        by[(r["arm"], r["model_alias"], r["qid"])].append(r["verdict"])
    out: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for (arm, model, _), vs in by.items():
        if len(vs) < 2:
            continue
        out[(arm, model)][1] += 1
        out[(arm, model)][0] += len(set(vs)) == 1
    return {k: (v[0], v[1]) for k, v in sorted(out.items())}


def table_agreement(runs: list[dict]) -> list[str]:
    out = ["| arm | model | same verdict in every repeat | of | share |", "|---|---|---:|---:|---:|"]
    for (arm, model), (same, n) in agreement(runs).items():
        share = same / n if n else None
        flag = " (below 90 %: more repeats needed)" if share is not None and share < AGREEMENT_FLOOR else ""
        out.append(f"| {arm} | {model} | {same} | {n} | {_f(share * 100 if share is not None else None, '{:.0f} %')}{flag} |")
    if len(out) == 2:
        out.append("| - | - | - | - | one repeat only |")
    return out


def lookup_rule_rows(raw: list[dict], local: bool = False) -> list[str]:
    out = ["| run | attempt | stored as | now | final now | looked up outside the view |", "|---|---:|---|---|---|---|"]
    for r in raw:
        was = r.get("reclassified")
        if not was and "superseded_by" not in r:
            continue
        stored = f"{was.get('status')} {was.get('cause')}" if was else f"{r.get('status')}, final"
        now = r.get("status") + (f" {r['cause']}" if r.get("cause") else "")
        final = "yes" if r.get("final") else f"no (attempt {r['superseded_by']} is)" if "superseded_by" in r else "no"
        out.append(f"| {r['run_id']} | {r.get('attempt')} | {stored} | {now} | {final} | {(', '.join(r.get('lookups') or []) if local else len(r.get('lookups') or [])) or '-'} |")
    return out if len(out) > 2 else ["none"]


def invalid_causes(raw: list[dict]) -> list[str]:
    c = Counter((r["arm"], r["model_alias"], r.get("cause") or "?") for r in raw if r.get("status") != "valid")
    out = ["| arm | model | cause | attempts |", "|---|---|---|---:|"]
    out += [f"| {a} | {m} | {cause} | {n} |" for (a, m, cause), n in sorted(c.items())]
    if len(out) == 2:
        out.append("| - | - | none | 0 |")
    return out


def first_judgements(raw: list[dict], judged: dict[str, dict[str, dict]], judge_model: str) -> dict[str, dict]:
    out = {}
    for r in raw:
        if r.get("final") and r.get("type") == "judge":
            j = usable_judgement(r, judged, judge_model)
            if j:
                out[r["run_id"]] = j
    return out


def first_wrong_trusted(finals: dict[str, dict], first: dict[str, dict], qby: dict[str, dict],
                        of_run: Callable[[dict], dict]) -> set[str]:
    out = set()
    for rid, j in first.items():
        r = finals.get(rid)
        q = qby.get(r["qid"]) if r else None
        if q is None or r.get("status") != "valid":
            continue
        c = ans.classes(q, j["verdict"], r.get("answer"), of_run(r)["label"]["label"])
        if c["wrong_trusted"]:
            out.add(rid)
    return out


def second_look(raw: list[dict], judged: dict[str, dict[str, dict]], judge_model: str, second_model: str) -> list[str] | None:
    first = first_judgements(raw, judged, judge_model)
    pairs = {rid: (j, judged[rid][second_model]) for rid, j in first.items() if second_model in judged.get(rid, {})}
    if not pairs:
        return None
    return sorted(rid for rid, (a, b) in pairs.items() if disagree(a, b))


def second_look_rows(second: list[str], runs: list[dict], judged: dict[str, dict[str, dict]], judge_model: str,
                     second_model: str | None) -> list[str]:
    by = {r["run_id"]: r for r in runs}
    out = [f"| run | question | judge {judge_model} | second look {second_model or '-'} | verdict used |", "|---|---|---|---|---|"]
    for rid in second:
        r = by.get(rid)
        if r is None:
            continue
        first = r.get("first_judge") or r.get("judge") or {}
        other = judged.get(rid, {}).get(second_model) if second_model else None
        used = r["verdict"] + (f" ({r['verdict_from']})" if r.get("verdict_from") else "")
        out.append(f"| {rid} | {r['qid']} | {first.get('verdict') or '-'} | {(other or {}).get('verdict') or '-'} | {used} |")
    return out if len(out) > 2 else [*out, "| - | none | - | - | - |"]


def table_spend(raw: list[dict]) -> list[str]:
    from .runner import COST_PER_RUN, COST_PER_RUN_DEFAULT
    out = ["| model | attempts | dollars | mean per attempt | estimate per run | measured over estimate |",
           "|---|---:|---:|---:|---:|---:|"]
    by: dict[str, list[float]] = defaultdict(list)
    for r in raw:
        by[r["model_alias"]].append(float((r.get("metrics") or {}).get("cost_usd") or 0))
    total, est_total = 0.0, 0.0
    for model, costs in sorted(by.items()):
        est = COST_PER_RUN.get(family_of(model), COST_PER_RUN_DEFAULT)
        mean = sum(costs) / len(costs)
        total, est_total = total + sum(costs), est_total + est * len(costs)
        out.append(f"| {model} | {len(costs)} | {sum(costs):.2f} | {mean:.3f} | {est:.2f} | {mean / est:.2f}x |")
    if by:
        out.append(f"| all | {sum(len(c) for c in by.values())} | {total:.2f} | - | - | {total / est_total:.2f}x |")
    return out


def verdict_cell(r: dict) -> str:
    return r["verdict"] + (f" ({r['verdict_from']})" if from_second_look(r) else "")


def detail(runs: list[dict]) -> list[str]:
    out = ["| run | verdict | confidence | label | answer | reason | tools | lookups | by hand | $ |",
           "|---|---|---|---|---|---|---:|---:|---:|---:|"]
    for r in sorted(runs, key=lambda r: r["run_id"]):
        if r.get("split") in golden_mod.SEALED:
            out.append(f"| {r['run_id']} | {verdict_cell(r)} | sealed | sealed | sealed | sealed | - | - | - | - |")
            continue
        b = r.get("answer") or {}
        text = json.dumps(b.get("answer"), ensure_ascii=False)[:80].replace("|", "/")
        out.append(f"| {r['run_id']} | {verdict_cell(r)} | {b.get('confidence') or '-'} | {(r.get('label') or {}).get('label') or '-'} | {text} | "
                   f"{str(r.get('reason') or '-')[:60].replace('|', '/')} | {sum((r['metrics'].get('tool_calls') or {}).values())} | "
                   f"{r['metrics'].get('lookups') or 0} | {r['metrics'].get('by_hand') or 0} | {_cost(r):.3f} |")
    return out


def render(raw: list[dict], gs: golden_mod.GoldenSet, judged: dict[str, dict[str, dict]] | None = None,
           judge_model: str = "sonnet", local: bool = False, second: list[str] | None = None,
           splits: list[str] | None = None, second_model: str | None = None,
           pins_for: Callable[[str], grade_mod.PinNets | None] | None = None,
           of_run: Callable[[dict], dict] | None = None, meaning: grade_mod.Meaning | None = None) -> str:
    if splits:
        keep = {q["id"] for q in gs.in_splits(splits)}
        raw = [r for r in raw if r.get("qid") in keep]
    finals = {r["run_id"]: r for r in raw if r.get("final")}
    runs = regrade(finals, gs, judged or {}, judge_model, second_model, pins_for, of_run, meaning)
    shas = sorted({r.get("golden_sha256") for r in raw if r.get("golden_sha256")})
    lines = ["# Agent eval report" + (" (local detail: holds answers, never publish)" if local else " (numbers and question ids only)"), ""]
    lines.append(f"Golden set sha256 `{gs.sha256}`, {len(gs.questions)} questions; graded now against it.")
    if shas and shas != [gs.sha256]:
        lines.append(f"The runs were made against {', '.join(f'`{s[:16]}`' for s in shas)}: regraded from the stored answers.")
    lines.append(f"{len(runs)} final runs, {len(raw)} attempts.")
    moved = [r for r in raw if r.get("reclassified") or "superseded_by" in r]
    if moved:
        lines.append(f"{len(moved)} stored attempts read under the lookup rule changed: "
                     f"{sum(1 for r in moved if r.get('final') and r.get('status') == 'valid')} now valid and final, "
                     f"{sum(1 for r in moved if 'superseded_by' in r)} no longer final; each is listed under \"Attempts read under the lookup rule\".")
    if splits:
        lines.append(f"Splits: {', '.join(splits)}.")
    took = sum(1 for r in runs if from_second_look(r))
    if took:
        lines.append(f"{took} judge verdicts here are the second look's ({second_model}), where it and the first judge ({judge_model}) "
                     f"disagree; each is listed under \"Judge second look: disagreements\".")
    if local and any(r.get("split") in golden_mod.SEALED for r in runs):
        lines.append("Confirm and vault questions show their id and verdict only.")
    mixed = [f"{a} {m}: {', '.join(headline(rs)['models'])}" for (a, m), rs in cells(runs).items() if len(headline(rs)["models"]) > 1]
    if mixed:
        lines.append("**More than one model id in a column**: " + "; ".join(mixed))
    else:
        lines.append("Model ids: " + "; ".join(f"{a} {m} = {', '.join(headline(rs)['models']) or '-'}" for (a, m), rs in cells(runs).items()))
    sections = [
        ("0. Spend against the estimate, every attempt", table_spend(raw)),
        ("1. Arms and models", table_main(runs)),
        ("2a. Correct by kind", table_by(runs, "kind")),
        ("2b. Correct by difficulty", table_by(runs, "difficulty")),
        ("3. Paired change", table_paired(runs)),
        ("4-5. Leak split and traps", table_split(runs)),
        ("6. Unknowns", table_unknowns(runs, local)),
        ("7. Cost of a correct answer", table_cost(runs)),
        ("8. Repeat agreement", table_agreement(runs)),
        ("Invalid attempts by cause", invalid_causes(raw)),
        ("Attempts read under the lookup rule", lookup_rule_rows(raw, local)),
    ]
    if second is not None:
        sections.append(("Judge second look: disagreements", second_look_rows(second, runs, judged or {}, judge_model, second_model)))
    if local:
        sections.append(("Every final run", detail(runs)))
    for title, table in sections:
        lines += ["", f"## {title}", "", *table]
    lines += ["", "E1 % is correct over valid runs (correct, wrong, abstained). E2 bypass is by-hand reads over by-hand reads plus atlas lookups, "
              "on questions the atlas covers; one question per session here, a day's work per session in the recorded baseline. "
              "A capped run (wall time with no result event, the budget cap or the turn cap) counts as wrong and is left out of "
              "the medians, the dollars and the seconds of sections 1 and 7; section 0 holds every attempt's spend."]
    return "\n".join(lines) + "\n"
