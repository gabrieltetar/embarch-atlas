import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_eval
from agenteval import answer, guard, runner
from agenteval_sample import QUESTIONS, make_cube, write_config


@pytest.fixture
def t(tmp_path, monkeypatch):
    t = make_cube(tmp_path)
    right = {"answer": "unknown", "confidence": "low"}
    plan = {"by_q": {answer.question_text(q): {"A": {"answer": right, "cost": 0.4}} for q in QUESTIONS}, "count": str(tmp_path / "calls.txt")}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(tmp_path / "plan.json"))
    monkeypatch.setenv("STUB_WEEK_LOG", str(tmp_path / "week.txt"))
    return t


def calls(t):
    p = t["base"] / "calls.txt"
    return len(p.read_text().splitlines()) if p.exists() else 0


def run(t, *more, **ev):
    return agent_eval.main(["run", "--config", str(write_config(t, **ev)), "--no-judge", *more])


def test_the_budget_stop_holds_across_restarts_and_a_higher_one_goes_on_from_there(t, capsys):
    assert len(QUESTIONS) == 3
    assert run(t, budget_usd=0.5, stop_usd=1.0) == 3 and calls(t) == 2
    out = capsys.readouterr().out
    assert "stopping: budget: $0.80 spent or reserved, and a call that may cost $0.5 would pass the stop at $1" in out
    assert run(t, budget_usd=0.5, stop_usd=1.0) == 3 and calls(t) == 2
    assert run(t, budget_usd=0.5, stop_usd=2.0) == 0 and calls(t) == 3
    assert guard.spent(t["results"]) == pytest.approx(1.2)
    assert run(t, budget_usd=0.5, stop_usd=2.0) == 0 and calls(t) == 3


def test_the_week_is_read_once_at_the_start_and_stops_the_run_at_the_limit(t, monkeypatch, capsys):
    monkeypatch.setenv("STUB_WEEK", "85")
    assert run(t) == 3 and calls(t) == 0 and "weekly usage 85%, the stop is 85%" in capsys.readouterr().out
    monkeypatch.setenv("STUB_WEEK", "84")
    (t["base"] / "week.txt").unlink()
    assert run(t) == 0 and calls(t) == 3
    assert (t["base"] / "week.txt").read_text().splitlines() == [f"--check --login {t['base'] / 'login'}"]


def test_a_week_that_cannot_be_read_stops_the_run(t, monkeypatch, capsys):
    monkeypatch.setenv("STUB_WEEK", "unreadable")
    assert run(t) == 3 and calls(t) == 0 and "the login's weekly usage could not be read" in capsys.readouterr().out


def test_the_week_is_read_again_after_a_few_minutes(t, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(guard.time, "monotonic", lambda: now[0])
    g = guard.Guard(runner.load_config(write_config(t)))
    g.check_week()
    now[0] = guard.USAGE_EVERY_S - 1
    g.check_week()
    assert len((t["base"] / "week.txt").read_text().splitlines()) == 1
    now[0], _ = guard.USAGE_EVERY_S + 1, monkeypatch.setenv("STUB_WEEK", "90")
    with pytest.raises(guard.Stopped):
        g.open("x", 0.1)
    with pytest.raises(guard.Stopped):
        g.open("y", 0.1)
    assert len((t["base"] / "week.txt").read_text().splitlines()) == 2


def test_a_call_that_never_said_its_cost_counts_at_its_cap(t):
    g = guard.Guard(runner.load_config(write_config(t)))
    g.close(g.open("a", 2.0), 0.25)
    g.close(g.open("b", 2.0), None)
    g.open("c", 2.0)
    assert guard.spent(t["results"]) == pytest.approx(4.25)


def test_a_paid_command_without_a_guard_is_refused(t, capsys):
    p = write_config(t)
    p.write_text("\n".join(x for x in p.read_text().splitlines() if not x.startswith(("stop_usd", "usage_check"))))
    assert agent_eval.main(["run", "--config", str(p)]) == 2 and calls(t) == 0
    out = capsys.readouterr().out
    assert "no stop_usd in [eval]" in out and "no usage_check in [eval]" in out
    for argv in (["grade", "--judge"], ["meaning", "--judge"]):
        assert agent_eval.main([argv[0], "--config", str(p), *argv[1:]]) == 2


def test_the_dry_run_estimates_the_runs_left_from_stored_averages(t, capsys):
    assert run(t, "--questions", "cube-01") == 0
    capsys.readouterr()
    assert run(t, "--dry-run") == 0 and calls(t) == 1
    out = capsys.readouterr().out
    assert "estimated cost of the 2 runs left: A sonnet 2 x $0.400 = $0.80 (mean of 1 stored runs)" in out
    assert "total about $0.80" in out and "$0.40 spent so far" in out
    other = t["base"] / "results-2"
    assert run(t, "--dry-run", results=other, cost_from=[t["results"]]) == 0
    assert "A sonnet 3 x $0.400 = $1.20 (mean of 1 stored runs)" in capsys.readouterr().out
