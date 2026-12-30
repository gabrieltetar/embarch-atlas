#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import caserunner, gates, golden, guard, judge, multihop, regrade, report, runner, suspects


def cmd_golden(a) -> int:
    try:
        gs = golden.load(Path(a.file))
    except golden.GoldenError as e:
        for p in e.problems:
            print(p, file=sys.stderr)
        print(f"{len(e.problems)} problem(s); the set is refused", file=sys.stderr)
        return 1
    print(golden.summary(gs), end="")
    return 0


def make_runner(a, judging: bool = True) -> runner.Runner:
    cfg = runner.load_config(Path(a.config))
    if getattr(a, "parallel", None):
        cfg.parallel = a.parallel
    gs = golden.load(cfg.golden)
    splits = a.splits.split(",") if getattr(a, "splits", None) else cfg.splits
    pool = gs.in_splits(splits)
    qs = [q for q in pool if q.get("pilot")] if getattr(a, "pilot", False) else pool
    if getattr(a, "questions", None):
        want = set(a.questions.split(","))
        qs = [q for q in pool if q["id"] in want]
    arms = a.arms.split(",") if getattr(a, "arms", None) else cfg.arms
    models = a.models.split(",") if getattr(a, "models", None) else cfg.models
    repeats = a.repeats if getattr(a, "repeats", None) else (1 if getattr(a, "pilot", False) else cfg.repeats)
    caller = judge.claude_caller(cfg.claude, runner.agent_env(cfg), cfg.model_ids) if judging else None
    return runner.Runner(cfg, gs, arms, models, repeats, qs, judge_caller=caller, judging=judging, splits=splits)


def cmd_run(a) -> int:
    try:
        r = make_runner(a, judging=not a.no_judge)
    except (runner.EvalError, golden.GoldenError, KeyError) as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    if a.dry_run:
        print(r.dry_run(), end="")
        return 0
    return r.run()


def cmd_probe(a) -> int:
    r = make_runner(a, judging=False)
    code, text = runner.probe(r)
    print(text, end="")
    return code


def append_judged(path: Path, rid: str, model: str, j: judge.Judgement) -> None:
    with path.open("a") as f:
        f.write(json.dumps({"run_id": rid, "model": model, "judgement": j.to_json()}) + "\n")


def second_look_picks(cfg: runner.Config, qby: dict[str, dict], finals: dict[str, dict],
                      first: dict[str, dict]) -> tuple[list[str], set[str]]:
    trusted = report.first_wrong_trusted(finals, first, qby, cfg.of_run)
    rows = [{"run_id": rid, "qid": finals[rid]["qid"], "arm": finals[rid]["arm"], "model_alias": finals[rid]["model_alias"],
             "judge": j, "wrong_trusted": rid in trusted} for rid, j in first.items()]
    return judge.second_look_ids(rows), trusted


def graded_again(cfg: runner.Config, gs: golden.GoldenSet, raw: list[dict]) -> list[dict]:
    return report.regrade(runner.final_records(raw), gs, report.load_judged(cfg.results / "judged.jsonl"), cfg.judge_model,
                          cfg.second_model, cfg.pins_for, cfg.of_run, cfg.meaning())


def refused(g: guard.Guard) -> bool:
    """Whether the guard's settings forbid the paid calls a command was asked for."""
    for p in g.problems():
        print(f"refused: {p}", file=sys.stderr)
    return bool(g.problems())


def cmd_grade(a) -> int:
    r = make_runner(a, judging=True)
    cfg, gs = r.cfg, r.gs
    if (a.judge or a.second_look) and refused(r.guard):
        return 2
    qby = gs.by_id()
    raw = runner.stored_runs(cfg)
    finals = runner.final_records(raw)
    path = cfg.results / "judged.jsonl"
    judged = report.load_judged(path)
    cache = cfg.results / "judge-cache"
    todo = [rec for rec in finals.values() if rec.get("status") == "valid" and qby.get(rec["qid"], {}).get("type") == "judge"]
    first = report.first_judgements(raw, judged, cfg.judge_model)
    made = 0
    if a.judge:
        for rec in todo:
            if rec["run_id"] not in first:
                j = judge.judge(qby[rec["qid"]], rec["answer"], rec.get("final_text") or "", cfg.judge_model, r.judge_caller, cache)
                if r.guard.stopped:
                    break
                append_judged(path, rec["run_id"], cfg.judge_model, j)
                made += 1
        judged = report.load_judged(path)
        first = report.first_judgements(raw, judged, cfg.judge_model)
    looked = 0
    if a.second_look and not r.guard.stopped:
        picks, trusted = second_look_picks(cfg, qby, finals, first)
        print(f"second look: {len(picks)} runs picked, {len(trusted)} of them wrong under a trusted label")
        for rid in picks:
            if cfg.second_model not in judged.get(rid, {}):
                rec = finals[rid]
                j = judge.judge(qby[rec["qid"]], rec["answer"], rec.get("final_text") or "", cfg.second_model, r.judge_caller, cache)
                if r.guard.stopped:
                    break
                append_judged(path, rid, cfg.second_model, j)
                looked += 1
        judged = report.load_judged(path)
    regraded = graded_again(cfg, gs, raw)
    changed = sum(1 for x in regraded if x["verdict"] != finals[x["run_id"]].get("verdict"))
    took = sorted(x["run_id"] for x in regraded if report.from_second_look(x))
    print(f"{len(finals)} final runs; {len(todo)} judge questions, {len(first)} judged by {cfg.judge_model}; "
          f"{made} judged now, {looked} second looks by {cfg.second_model}; {changed} verdicts differ on regrading")
    dis = report.second_look(raw, judged, cfg.judge_model, cfg.second_model)
    if dis is not None:
        print(f"second-look disagreements: {', '.join(dis) or 'none'}")
    print(f"verdicts taken from the second look by {cfg.second_model}: {len(took)}" + (f" ({', '.join(took)})" if took else ""))
    left = len(todo) - len(first)
    again = sum(cfg.second_model not in judged.get(rid, {}) for rid in second_look_picks(cfg, qby, finals, first)[0])
    print(guard.judge_line(cfg, left, again, runner.JUDGE_PER_CALL))
    return stopped(r.guard)


def stopped(g: guard.Guard) -> int:
    if g.stopped:
        print(f"stopped: {g.stopped}; the same command goes on from here", file=sys.stderr)
    return 3 if g.stopped else 0


def cmd_regrade(a) -> int:
    cfg = runner.load_config(Path(a.config))
    gs = golden.load(cfg.golden)
    keep = {q["id"] for q in (gs.in_splits(a.splits.split(",") if a.splits else cfg.splits))}
    now = [r for r in graded_again(cfg, gs, runner.stored_runs(cfg)) if r["qid"] in keep]
    stored = {r["run_id"]: r for r in runner.read_runs(cfg.runs_path) if r.get("final")}
    return put(regrade.render(stored, now, gs.sha256), a.out)


def cmd_suspects(a) -> int:
    splits = a.splits.split(",") if a.splits else None
    try:
        sets = [gate_set(Path(p), splits)[0] for p in a.config]
    except (runner.EvalError, golden.GoldenError, KeyError) as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    return put("\n".join(["# Wrong under a trusted label, by question", "",
                          *suspects.table((s.name, s.baseline, s.labels, s.runs) for s in sets)]) + "\n", a.out)


def put(text: str, out: str | None) -> int:
    if out:
        Path(out).write_text(text)
    else:
        print(text, end="")
    return 0


def cmd_meaning(a) -> int:
    cfg = runner.load_config(Path(a.config))
    g = guard.Guard(cfg, print)
    if a.judge and refused(g):
        return 2
    caller = g.judged(judge.claude_caller(cfg.claude, runner.agent_env(cfg), cfg.model_ids)) if a.judge else None
    cache = Path(a.cache) if a.cache else cfg.results / "judge-cache"
    counts: dict[str, int] = {}
    for results, gold in a.set or [(str(cfg.results), str(cfg.golden))]:
        qby = golden.load(Path(gold)).by_id()
        for rec in sorted(multihop.finals(Path(results), set(qby), runner.stored_runs(cfg, Path(results))), key=lambda r: r["run_id"]):
            q = qby[rec["qid"]]
            if not multihop.graded_by_meaning(rec, q):
                continue
            j = judge.meaning(q, rec["answer"], cfg.judge_model, None if g.stopped else caller, cache)
            counts[j.verdict] = counts.get(j.verdict, 0) + 1
            said = "sealed" if golden.sealed(q) else (j.reading or j.error or "")
            print(f"{Path(results).name}\t{rec['run_id']}\t{j.verdict}\t{'cached' if j.cached else 'new'}\t{said}")
    print("hedged yes/no answers: " + (", ".join(f"{v} {n}" for v, n in sorted(counts.items())) or "none"))
    return stopped(g)


def cmd_report(a) -> int:
    cfg = runner.load_config(Path(a.config))
    gs = golden.load(cfg.golden)
    raw = runner.stored_runs(cfg)
    judged = report.load_judged(cfg.results / "judged.jsonl")
    splits = a.splits.split(",") if a.splits else cfg.splits
    text = report.render(raw, gs, judged, cfg.judge_model, local=not a.public,
                         second=report.second_look(raw, judged, cfg.judge_model, cfg.second_model), splits=splits,
                         second_model=cfg.second_model, pins_for=cfg.pins_for, of_run=cfg.of_run,
                         meaning=cfg.meaning())
    return put(text, a.out)


def gate_set(path: Path, splits: list[str] | None, cases: bool = False) -> tuple[gates.Set, dict]:
    cfg = runner.load_config(path)
    gs = golden.load(cfg.golden)
    chosen = gs.in_splits(splits if splits else cfg.splits)
    keep = {q["id"] for q in chosen}
    raw = [r for r in runner.stored_runs(cfg) if r.get("qid") in keep]
    runs = graded_again(cfg, gs, raw)
    present = sorted({r["arm"] for r in runs})
    name = cfg.sample.name if cfg.sample else gs.path.stem
    family = cfg.sample.family if cfg.sample else "unnamed"
    labels = {n: c.label for n, c in cfg.candidates.items()}
    s = gates.Set(name=name, family=family, runs=runs, subsets=gates.subsets(chosen, cfg.subsets, cfg.dirty is not None), baseline=cfg.baseline,
                  named=set(cfg.subsets),
                  frozen=cfg.frozen_arm(present), results=cfg.results, miss_logs=dict(cfg.miss_logs), labels=labels,
                  questions=[q["id"] for q in chosen], unanswerable=gates.unanswerable(chosen), cases=caserunner.stored_set(path, cfg, splits) if cases else None)
    return s, cfg.prices


def cmd_gates(a) -> int:
    splits = a.splits.split(",") if a.splits else None
    by: dict[str, list[gates.Set]] = {}
    prices: dict = {}
    try:
        for path in a.config:
            s, p = gate_set(Path(path), splits, cases=True)
            if s.name in {x.name for x in by.get(s.family, [])}:
                raise runner.EvalError(f"two configs name the set {s.name}: one gate report reads one run of a set; `suspects` reads several")
            by.setdefault(s.family, []).append(s)
            prices.update(p)
        costs = {s["family"]: s["cost"] for s in (json.loads(Path(f).read_text()) for f in a.score)}
    except (*caserunner.REFUSALS, OSError, ValueError) as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    return put(gates.render([gates.Family(sets, prices, costs.get(name)) for name, sets in sorted(by.items())]), a.out)


def add_selection(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", required=True, help="the eval's TOML (local: it names the project and the golden set)")
    p.add_argument("--arms", help="comma-separated arms (default: the config's)")
    p.add_argument("--models", help="comma-separated model aliases (default: the config's)")
    p.add_argument("--splits", help="comma-separated splits to run: tune, confirm, vault, unsplit (default: the config's, else every row)")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="The agent eval: hardware questions put to headless LLM agents, per arm and model.")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("golden", help="validate a golden set and print its counts and sha256")
    g.add_argument("file")
    g.set_defaults(func=cmd_golden)
    r = sub.add_parser("run", help="run the plan; --dry-run prints every command, the sandbox and the cost, and spends nothing")
    add_selection(r)
    r.add_argument("--pilot", action="store_true", help="only the questions marked pilot, one repeat unless --repeats")
    r.add_argument("--questions", help="comma-separated question ids")
    r.add_argument("--repeats", type=int)
    r.add_argument("--parallel", type=int)
    r.add_argument("--no-judge", action="store_true", help="leave judge questions unjudged (grade later)")
    r.add_argument("--dry-run", action="store_true")
    r.set_defaults(func=cmd_run)
    pr = sub.add_parser("probe", help="start each arm's sandbox with a probe instead of an agent: what it sees, no model call")
    add_selection(pr)
    pr.set_defaults(func=cmd_probe)
    gr = sub.add_parser("grade", help="regrade the stored answers against the golden set; --judge and --second-look call the judge")
    gr.add_argument("--config", required=True)
    gr.add_argument("--judge", action="store_true", help="judge every judge question not judged yet (spends)")
    gr.add_argument("--second-look", action="store_true", help="judge the sample and the flips again with the second model (spends)")
    gr.set_defaults(func=cmd_grade)
    rg = sub.add_parser("regrade", help="grade every stored run again by today's code and list what changed and why; free, writes nothing")
    rg.add_argument("--config", required=True)
    rg.add_argument("--splits", help="comma-separated splits (default: the config's, else every row)")
    rg.add_argument("--out")
    rg.set_defaults(func=cmd_regrade)
    su = sub.add_parser("suspects", help="the wrong answers under a trusted label by question, and how every arm did on it in every run")
    su.add_argument("--config", required=True, action="append", help="an eval's TOML; repeat it for more runs of a set, or more sets")
    su.add_argument("--splits", help="comma-separated splits (default: each config's, else every row)")
    su.add_argument("--out")
    su.set_defaults(func=cmd_suspects)
    mn = sub.add_parser("meaning", help="grade each hedged yes/no answer on its whole meaning; --judge calls the judge (spends)")
    mn.add_argument("--config", required=True, help="the eval's TOML: its claude, judge model and, without --set, its results")
    mn.add_argument("--set", nargs=2, action="append", metavar=("RESULTS", "GOLDEN"))
    mn.add_argument("--cache", help="the judgement cache (default: the config's results/judge-cache)")
    mn.add_argument("--judge", action="store_true", help="judge the answers not in the cache yet (spends)")
    mn.set_defaults(func=cmd_meaning)
    rp = sub.add_parser("report", help="print the tables: the local detail form, or --public for numbers and question ids only")
    rp.add_argument("--config", required=True)
    rp.add_argument("--public", action="store_true")
    rp.add_argument("--splits", help="comma-separated splits to report (default: the config's, else every row)")
    rp.add_argument("--out")
    rp.set_defaults(func=cmd_report)
    gt = sub.add_parser("gates", help="the gate report: every gate of the spec but D9, per family: red, passed, level or reported")
    gt.add_argument("--config", required=True, action="append", help="an eval's TOML; repeat it for every set of the families")
    gt.add_argument("--splits", help="comma-separated splits to score (default: each config's, else every row)")
    gt.add_argument("--score", action="append", default=[], help="a family's score (factstore/score.py --json), for D12; repeat it per family")
    gt.add_argument("--out")
    gt.set_defaults(func=cmd_gates)
    caserunner.add_parser(sub)
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
