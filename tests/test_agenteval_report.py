import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import golden, report, runner
from agenteval_plan import RIGHT, WRONG_A, StubJudge, golden_copy, make_config, write_plan
from agenteval_project import make_project

GOLDEN_REPORT = Path(__file__).resolve().parent / "golden" / "agenteval_report_public.md"


@pytest.fixture(scope="module")
def stub_run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("stubrun")
    t = make_project(tmp)
    g = golden_copy(tmp)
    results = tmp / "results"
    old = os.environ.get("AGENTEVAL_STUB_PLAN")
    os.environ["AGENTEVAL_STUB_PLAN"] = str(write_plan(tmp, g, results))
    try:
        cfg = make_config(t, g, results)
        gs = golden.load(g)
        assert runner.Runner(cfg, gs, cfg.arms, cfg.models, 1, gs.questions, judge_caller=StubJudge(),
                             log=lambda *_: None).run() == 0
    finally:
        if old is None:
            os.environ.pop("AGENTEVAL_STUB_PLAN", None)
        else:
            os.environ["AGENTEVAL_STUB_PLAN"] = old
    return runner.read_runs(results / "runs.jsonl"), gs, g


def test_the_pl1_stub_run_gives_the_golden_public_report(stub_run):
    raw, gs, _ = stub_run
    text = report.render(raw, gs)
    if os.environ.get("AGENTEVAL_WRITE_GOLDEN"):
        GOLDEN_REPORT.write_text(text)
    assert text == GOLDEN_REPORT.read_text()


def test_the_public_form_holds_no_question_text_and_no_answer(stub_run):
    raw, gs, _ = stub_run
    public = report.render(raw, gs)
    local = report.render(raw, gs, local=True)
    for q in gs.questions:
        assert q["q"] not in public and q["truth"] not in public
    for b in list(RIGHT.values()) + list(WRONG_A.values()):
        if len(b["answer"]) > 4 and b["answer"] not in ("unknown", "none"):
            assert b["answer"] not in public
    assert "about 30 s" in local and "never publish" in local and "about 30 s" not in public
    assert "pl1-un-01" in public


def test_headline_numbers_from_the_stub_run(stub_run):
    raw, gs, _ = stub_run
    runs = report.regrade(runner.final_records(raw), gs, {}, "sonnet")
    a = report.headline([r for r in runs if r["arm"] == "A"])
    b = report.headline([r for r in runs if r["arm"] == "B"])
    assert (a["correct"], a["wrong"], a["invalid"], a["valid"]) == (8, 3, 1, 11)
    assert (b["correct"], b["valid"]) == (12, 12) and b["correct_pct"] == 100
    assert a["wrong_confident"] == 3 and b["wrong_trusted"] == 0
    assert b["bypass"] == 0 and a["bypass"] == 1
    assert b["usd"] == pytest.approx(1.2) and b["usd_per_correct"] == pytest.approx(0.1)
    counts, broken = report.paired(runs, "A", "B")
    assert counts == {"both right": 8, "fixed": 3} and broken == []


def rec(qid, arm, verdict_block, rep=1, cost=0.1, secs=10, lookups=0, by_hand=0, model="sonnet", leak="none"):
    return {"run_id": f"{qid}.{arm}.{model}.r{rep}", "qid": qid, "arm": arm, "model_alias": model, "repeat": rep,
            "attempt": 1, "final": True, "status": "valid", "cause": None, "verdict": None, "answer": verdict_block,
            "golden_sha256": "x", "judge": None,
            "metrics": {"cost_usd": cost, "duration_ms": secs * 1000, "lookups": lookups, "by_hand": by_hand,
                        "tool_calls": {"Read": by_hand, "mcp__embarch-atlas__pin_trace": lookups},
                        "tokens": {"input": 10, "output": 20, "cache_write": 30, "cache_read": 40},
                        "labels_seen": ["deterministic"] if lookups else [], "model": f"claude-{model}-5-5"}}


def test_cost_tokens_and_agreement_on_canned_records():
    gs = golden.load(Path(__file__).resolve().parent / "fixtures" / "pl1" / "golden.jsonl")
    right = {"answer": "PA4", "items": ["PA4"], "confidence": "high", "label": "deterministic"}
    wrong = {"answer": "PA5", "items": ["PA5"], "confidence": "high", "label": "deterministic"}
    raw = [rec("pl1-pn-01", "A", right, 1, 0.30, 40, by_hand=3), rec("pl1-pn-01", "A", wrong, 2, 0.50, 60, by_hand=1),
           rec("pl1-pn-01", "B", right, 1, 0.10, 10, lookups=2), rec("pl1-pn-01", "B", right, 2, 0.20, 20, lookups=1, by_hand=1)]
    runs = report.regrade({r["run_id"]: r for r in raw}, gs, {}, "sonnet")
    a = report.headline([r for r in runs if r["arm"] == "A"])
    b = report.headline([r for r in runs if r["arm"] == "B"])
    assert a["usd"] == pytest.approx(0.8) and a["usd_per_correct"] == pytest.approx(0.8) and a["secs_per_correct"] == 100
    assert b["usd_per_correct"] == pytest.approx(0.15) and b["med_usd"] == pytest.approx(0.15) and b["med_secs"] == 15
    assert b["med_tokens"] == 100 and b["bypass"] == pytest.approx(0.25) and b["wrong_trusted"] == 0
    assert a["wrong_trusted"] == 0 and a["wrong_confident"] == 1
    assert report.agreement(runs) == {("A", "sonnet"): (0, 1), ("B", "sonnet"): (1, 1)}
    counts, broken = report.paired(runs, "A", "B")
    assert counts == {"both right": 1, "fixed": 1} and broken == []
    text = report.render(raw, gs)
    assert "| A | sonnet | 0.80 | 100 | 1 | 0.800 | 100 |" in text
    assert "below 90 %: more repeats needed" in text


def test_a_corrected_truth_is_regraded_from_the_stored_answers(stub_run, tmp_path):
    raw, gs, g = stub_run
    rows = [json.loads(line) for line in Path(g).read_text().splitlines()]
    for r in rows:
        if r["id"] == "pl1-pn-01":
            r["expect"]["pins"] = ["PA5"]
    fixed = tmp_path / "golden-v2.jsonl"
    fixed.write_text("".join(json.dumps(r) + "\n" for r in rows))
    gs2 = golden.load(fixed)
    text = report.render(raw, gs2)
    assert gs2.sha256 != gs.sha256 and "regraded from the stored answers" in text
    runs = report.regrade(runner.final_records(raw), gs2, {}, "sonnet")
    assert {r["verdict"] for r in runs if r["qid"] == "pl1-pn-01"} == {"wrong"}


def test_judgements_from_the_grade_step_and_the_second_look_are_merged(stub_run):
    raw, gs, _ = stub_run
    raw = [dict(r, judge=None, verdict="unjudged") if r["qid"] == "pl1-cp-01" else r for r in raw]
    rid = "pl1-cp-01.B.sonnet.r1"
    judged = {rid: {"sonnet": {"verdict": "correct", "must": [True, True], "must_not": [False]},
                    "opus": {"verdict": "wrong", "must": [True, False], "must_not": [False]}}}
    runs = report.regrade(runner.final_records(raw), gs, judged, "sonnet")
    assert [r["verdict"] for r in runs if r["run_id"] == rid] == ["correct"]
    assert [r["verdict"] for r in runs if r["run_id"] == "pl1-cp-01.A.sonnet.r1"] == ["unjudged"]
    assert report.second_look(raw, judged, "sonnet", "opus") == [rid]
    bad = [dict(r, judge={"verdict": "invalid", "must": [False, False], "must_not": [False]}) if r["run_id"] == rid else r for r in raw]
    assert [r["verdict"] for r in report.regrade(runner.final_records(bad), gs, judged, "sonnet") if r["run_id"] == rid] == ["correct"]
    assert f"| {rid} | pl1-cp-01 |" in report.render(raw, gs, judged, second=[rid])


def test_the_second_look_wins_a_disagreement_and_each_such_run_says_so(stub_run):
    raw, gs, _ = stub_run
    rid, same = "pl1-cp-01.B.sonnet.r1", "pl1-cp-01.A.sonnet.r1"
    judged = {rid: {"opus": {"verdict": "wrong", "must": [True, False], "must_not": [False]}},
              same: {"opus": {"verdict": "correct", "must": [True, True], "must_not": [False]}}}
    finals = runner.final_records(raw)
    assert finals[rid]["judge"]["verdict"] == finals[same]["judge"]["verdict"] == "correct"
    runs = {r["run_id"]: r for r in report.regrade(finals, gs, judged, "sonnet", "opus")}
    assert runs[rid]["verdict"] == "wrong" and runs[rid]["judge"]["verdict"] == "wrong"
    assert runs[rid]["verdict_from"] == "second look, opus" and runs[rid]["first_judge"]["verdict"] == "correct"
    assert runs[same]["verdict"] == "correct" and runs[same]["verdict_from"] == "judge, sonnet" and "first_judge" not in runs[same]
    assert "verdict_from" not in runs["pl1-pn-01.B.sonnet.r1"]
    assert [r["verdict"] for r in report.regrade(finals, gs, judged, "sonnet") if r["run_id"] == rid] == ["correct"]
    broken = {rid: {"opus": {"verdict": "invalid", "must": [False, False], "must_not": [False]}}}
    assert [r["verdict"] for r in report.regrade(finals, gs, broken, "sonnet", "opus") if r["run_id"] == rid] == ["correct"]
    second = report.second_look(raw, judged, "sonnet", "opus")
    assert second == [rid]
    text = report.render(raw, gs, judged, "sonnet", second=second, second_model="opus")
    assert "| B | sonnet | 12 | 12 | 11 | 91.7 |" in text and "| B | sonnet | 1.20 | 24 | 11 | 0.109 |" in text
    assert ("1 judge verdicts here are the second look's (opus), where it and the first judge (sonnet) disagree; "
            "each is listed under \"Judge second look: disagreements\".") in text
    assert "| run | question | judge sonnet | second look opus | verdict used |" in text
    assert f"| {rid} | pl1-cp-01 | correct | wrong | wrong (second look, opus) |" in text
    local = report.render(raw, gs, judged, "sonnet", local=True, second=second, second_model="opus")
    assert f"| {rid} | wrong (second look, opus) |" in local


def test_a_regrade_reads_a_pin_item_from_the_arm_s_netlist_as_the_run_did(stub_run, tmp_path):
    raw, gs, _ = stub_run
    q = next(x for x in gs.questions if x["type"] == "net" and len(x["expect"]["nets"]) == 1)
    net = q["expect"]["nets"][0]
    folder = tmp_path / "boards" / "main"
    folder.mkdir(parents=True)
    (folder / "netlist.json").write_text(json.dumps({"components": {"U9": {"pins": {"1": {"name": "VCC", "net": net}}}}, "nets": {net: {}}}))
    r = next(x for x in raw if x["qid"] == q["id"] and x["arm"] == "B" and x["status"] == "valid")
    r = dict(r, answer=dict(r["answer"], answer=net, items=["main:U9-1"]))
    pins = report.grade_mod.PinNets(tmp_path)
    one = {r["run_id"]: r}
    assert [x["verdict"] for x in report.regrade(one, gs, {}, "sonnet")] == ["wrong"]
    assert [x["verdict"] for x in report.regrade(one, gs, {}, "sonnet", pins_for=lambda arm: pins)] == ["correct"]
