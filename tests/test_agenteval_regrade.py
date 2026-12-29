import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_eval
from agenteval import gates, judge, suspects
from agenteval_sample import QUESTIONS, candidate_toml, make_cube, write_config
from test_agenteval_harness import RIGHT, ROW, block, canned_family, stub_plan


@pytest.fixture
def stored(tmp_path, monkeypatch, capsys):
    """Runs of an older harness: no computed label on the record, a trusted label the agent wrote."""
    t = make_cube(tmp_path)
    cfgp = write_config(t, arms=("A", "lean"), extra=candidate_toml(t))
    said = {**RIGHT, "cube-01": block({"answer": "PB7", "items": ["PB7"]}, label="deterministic")}
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(
        t, {"A": lambda q: {"answer": RIGHT[q]}, "lean": lambda q: {"answer": said[q], "tools": [ROW]}}, markers={"lean": "# Candidate map"})))
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    runs = t["results"] / "runs.jsonl"
    rows = [json.loads(x) for x in runs.read_text().splitlines()]
    for r in rows:
        r.pop("label")
        if r["run_id"] == "cube-01.lean.sonnet.r1":
            r["classes"]["wrong_trusted"] = True
    runs.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(judge, "claude_caller", lambda *a: lambda *b: pytest.fail("a judge was called"))
    capsys.readouterr()
    return t, cfgp


def test_a_regrade_lists_each_changed_verdict_and_trusted_label_and_calls_no_one(stored, capsys):
    t, cfgp = stored
    rows = [json.loads(x) for x in t["golden"].read_text().splitlines()]
    row = next(r for r in rows if r["id"] == "cube-02")
    row["expect"]["value"] = 9000
    t["golden"].write_text("".join(json.dumps(r) + "\n" for r in rows))
    before = {p: p.read_bytes() for p in t["results"].glob("*.jsonl")}
    assert agent_eval.main(["regrade", "--config", str(cfgp)]) == 0
    out = capsys.readouterr().out
    assert "6 final runs, 2 verdicts and 1 trusted labels changed" in out
    assert "| cube-01.lean.sonnet.r1 | deterministic (written by the agent) | llm-unverified |" in out
    assert "| lean | sonnet | 1 | 0 |" in out
    if row.get("split") in ("confirm", "vault"):
        assert "correct to wrong 2" in out and "cube-02" not in out
    else:
        assert "| cube-02.A.sonnet.r1 | correct | wrong | the grader:" in out and "the golden set changed since the run" in out
    assert {p: p.read_bytes() for p in t["results"].glob("*.jsonl")} == before


def test_a_free_grade_says_what_the_judge_would_cost(stored, capsys):
    assert agent_eval.main(["grade", "--config", str(stored[1])]) == 0
    assert "judge calls left: 0 for --judge, about $0.00; 0 for --second-look on what is judged so far" in capsys.readouterr().out


def test_a_regrade_of_a_run_whose_stream_is_gone_says_so_and_leaves_d6_unchecked(stored, capsys):
    t, cfgp = stored
    (t["results"] / "runs" / "cube-01.lean.sonnet.r1" / "a1" / "stream.jsonl").unlink()
    assert agent_eval.main(["regrade", "--config", str(cfgp)]) == 0
    assert "1 runs have no stream left" in capsys.readouterr().out
    assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
    assert "1 runs have no stream and no stored computed label" in capsys.readouterr().out


def run(qid, arm, verdict, trusted=False):
    return {"qid": qid, "arm": arm, "verdict": verdict, "classes": {"wrong_trusted": trusted}, "answer": {"answer": "secret text"}}


def test_wrong_answers_under_a_trusted_label_split_into_a_misleading_atlas_and_a_suspect_key():
    first = [run("q1", "A", "correct"), run("q1", "x", "wrong", True), run("q2", "A", "wrong"), run("q2", "x", "wrong", True),
             run("q3", "A", "correct"), run("q3", "x", "wrong", True), run("q4", "x", "wrong", True), run("q5", "x", "correct")]
    second = [run("q1", "A", "correct"), run("q1", "y", "wrong"), run("q2", "A", "wrong"), run("q2", "y", "wrong"), run("q3", "y", "correct")]
    sets = [("tune", "A", {"x": "lamp"}, first), ("tune", "A", {"y": "lamp"}, second)]
    got = {(r["qid"], r["arm"]): (r["reading"], r["arms"]) for r in suspects.rows(sets)}
    assert got == {("q1", "lamp"): (suspects.MISLEADS, {"A": (2, 2), "lamp": (0, 2)}),
                   ("q2", "lamp"): (suspects.SUSPECT_KEY, {"A": (0, 2), "lamp": (0, 2)}),
                   ("q3", "lamp"): (suspects.MIXED, {"A": (1, 1), "lamp": (1, 2)}),
                   ("q4", "lamp"): (suspects.MIXED, {"lamp": (0, 1)})}
    assert "secret text" not in "\n".join(suspects.table(sets))


def test_the_suspects_command_reads_several_runs_of_a_set_and_the_gates_refuse_them(stored, capsys):
    t, cfgp = stored
    assert agent_eval.main(["suspects", "--config", str(cfgp), "--config", str(cfgp)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# Wrong under a trusted label, by question") and not any(q["q"] in out for q in QUESTIONS)
    assert agent_eval.main(["gates", "--config", str(cfgp), "--config", str(cfgp)]) == 2
    assert "two configs name the set pl1-cube" in capsys.readouterr().err


def scaled(tokens=1.0, cost=1.0):
    f = canned_family()
    for (_, _, arm, _, _), r in f.idx.items():
        if arm == "lean":
            r["metrics"] = {**r["metrics"], "tokens": {"input": 50000 * tokens}, "cost_usd": 0.2 * cost}
            r["verdict"] = f.idx[(*[k for k, v in f.idx.items() if v is r][0][:2], "A", r["model_alias"], r["repeat"])]["verdict"]
    return {r.gate: r for r in gates.gate_rows(f, "lean")}


@pytest.mark.parametrize("tokens, status", [(0.99, "passed"), (1.0, "level"), (1.04, "level"), (1.045, "red"), (1.06, "red")])
def test_d1_is_level_inside_each_models_own_spread(tokens, status):
    row = scaled(tokens=tokens)["D1"]
    assert row.status == status
    if tokens == 1.045:
        assert [(c.who, c.ok or c.level) for c in row.checks] == [("sonnet", True), ("opus", False)]


@pytest.mark.parametrize("cost, sonnet, opus, status", [(0.7, True, True, "passed"), (0.8, False, True, "red"), (1.01, False, False, "red")])
def test_d2_asks_thirty_percent_of_sonnet_and_no_more_dollars_of_opus(cost, sonnet, opus, status):
    row = scaled(cost=cost)["D2"]
    assert [(c.who, c.ok, c.level) for c in row.checks] == [("sonnet", sonnet, False), ("opus", opus, False)] and row.status == status


@pytest.mark.parametrize("model, lost, status", [("sonnet", 0, "passed"), ("sonnet", 3, "level"), ("sonnet", 4, "red"), ("opus", 1, "red")])
def test_d3_is_level_within_the_points_of_each_model(model, lost, status):
    f = canned_family()
    keys = f.qkeys(inside=True)
    for (s, q, arm, m, rep), r in f.idx.items():
        if arm == "lean":
            r["verdict"] = f.idx[(s, q, "A", m, rep)]["verdict"]
    mine = [r for r in f.runs("lean", model, keys) if r["verdict"] == "correct"]
    for r in mine[:lost]:
        r["verdict"] = "wrong"
    assert len(f.pairs("lean", model, "A", model, keys)) == 78
    assert {r.gate: r.status for r in gates.gate_rows(f, "lean")}["D3"] == status


def test_d12_reports_the_scores_cost_and_never_gates_it():
    cost = {"build": {"tokens": 1200, "seconds": 9.5}, "update": {"tokens": None, "seconds": None}}
    f = gates.Family(canned_family().sets, cost=cost)
    row = {r.gate: r for r in gates.gate_rows(f, "lean")}["D12"]
    assert row.status == "reported" and row.note.startswith("build: 1200 tokens, 9.5 s; update: not measured; dollars are not recorded")
