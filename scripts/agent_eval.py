#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import golden, judge, runner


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
    qs = gs.pilot() if getattr(a, "pilot", False) else gs.questions
    if getattr(a, "questions", None):
        want = set(a.questions.split(","))
        qs = [q for q in gs.questions if q["id"] in want]
    arms = a.arms.split(",") if getattr(a, "arms", None) else cfg.arms
    models = a.models.split(",") if getattr(a, "models", None) else cfg.models
    repeats = a.repeats if getattr(a, "repeats", None) else (1 if getattr(a, "pilot", False) else cfg.repeats)
    caller = judge.claude_caller(cfg.claude.split()[0], runner.agent_env(cfg)) if judging else None
    return runner.Runner(cfg, gs, arms, models, repeats, qs, judge_caller=caller, judging=judging)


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


def add_selection(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", required=True, help="the eval's TOML (local: it names the project and the golden set)")
    p.add_argument("--arms", help="comma-separated arms (default: the config's)")
    p.add_argument("--models", help="comma-separated model aliases (default: the config's)")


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
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
