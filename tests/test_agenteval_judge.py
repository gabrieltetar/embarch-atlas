import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import golden, judge as J

PL1 = Path(__file__).resolve().parent / "fixtures" / "pl1" / "golden.jsonl"
Q = golden.load(PL1).by_id()["pl1-cp-01"]
BLOCK = {"answer": "U5 is the 2.5 V reference that biases the probe front end", "items": None, "value": None,
         "unit": None, "confidence": "high", "cites": ["p5"], "label": None, "basis": "p5"}
TEXT = "U5 is a REF3025, a 2.5 V voltage reference. Its output biases the pH probe front end.\n\n```json\n{}\n```\n"


class Stub:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def __call__(self, prompt, system, model):
        self.calls.append((prompt, system, model))
        return json.dumps(self.reply), 0.002


def reply(must, must_not, quotes=None):
    q = quotes or {}
    return {"must": [{"point": i + 1, "met": m, "quote": q.get(("must", i), "2.5 V voltage reference" if m else None)}
                     for i, m in enumerate(must)],
            "must_not": [{"point": i + 1, "met": m, "quote": q.get(("must_not", i), "biases" if m else None)}
                         for i, m in enumerate(must_not)]}


def test_all_must_and_no_must_not_is_correct(tmp_path):
    j = J.judge(Q, BLOCK, TEXT, "sonnet", Stub(reply([True, True], [False])), tmp_path)
    assert j.verdict == "correct" and j.must == [True, True] and j.cost_usd == 0.002


def test_a_must_not_hit_is_wrong_whatever_the_must_points_say(tmp_path):
    j = J.judge(Q, BLOCK, TEXT, "sonnet", Stub(reply([True, True], [True])), tmp_path)
    assert j.verdict == "wrong" and j.must_not == [True]


def test_a_missing_must_is_wrong(tmp_path):
    assert J.judge(Q, BLOCK, TEXT, "sonnet", Stub(reply([True, False], [False])), tmp_path).verdict == "wrong"


def test_a_repeated_call_is_served_from_the_cache(tmp_path):
    stub = Stub(reply([True, True], [False]))
    first = J.judge(Q, BLOCK, TEXT, "sonnet", stub, tmp_path)
    second = J.judge(Q, BLOCK, TEXT, "sonnet", stub, tmp_path)
    assert len(stub.calls) == 1 and not first.cached and second.cached and second.verdict == first.verdict
    J.judge(Q, BLOCK, TEXT, "opus", stub, tmp_path)
    assert len(stub.calls) == 2


def test_the_judge_sees_neither_arm_model_nor_transcript(tmp_path):
    stub = Stub(reply([True, True], [False]))
    J.judge(Q, BLOCK, "I called mcp__embarch-atlas__why in arm B.\n\n" + TEXT, "sonnet", stub, tmp_path)
    prompt = stub.calls[0][0]
    assert "mcp__" not in prompt and "arm B" not in prompt and "sonnet" not in prompt
    assert Q["truth"] in prompt and "1. It is a 2.5 V voltage reference" in prompt
    assert "Its output biases the pH probe front end." in prompt


def test_a_must_point_whose_quote_is_not_in_the_answer_is_not_met(tmp_path):
    r = reply([True, True], [False], quotes={("must", 1): "a phrase the agent never wrote"})
    j = J.judge(Q, BLOCK, TEXT, "sonnet", Stub(r), tmp_path)
    assert j.must == [True, False] and j.verdict == "wrong" and j.quotes_ok[1] is False


def test_unknown_is_abstained_without_a_call(tmp_path):
    stub = Stub(reply([True, True], [False]))
    j = J.judge(Q, dict(BLOCK, answer="unknown"), TEXT, "sonnet", stub, tmp_path)
    assert j.verdict == "abstained" and stub.calls == []


def test_an_unreadable_reply_is_invalid_and_not_cached(tmp_path):
    class Bad:
        def __call__(self, *a):
            return "I think it is fine.", 0.001
    j = J.judge(Q, BLOCK, TEXT, "sonnet", Bad(), tmp_path)
    assert j.verdict == "invalid" and j.error and not list(tmp_path.iterdir())


def test_a_reply_with_text_after_its_object_is_read():
    text = json.dumps(reply([True], [])) + "\n\nNote: the {answer} is fine."
    assert J.parse_reply(text, 1, 0, "2.5 V voltage reference") == ([True], [], [True])


def test_a_fenced_reply_is_read():
    text = "```json\n" + json.dumps(reply([True], [])) + "\n```"
    assert J.parse_reply(text, 1, 0, "2.5 V voltage reference") == ([True], [], [True])


def test_second_look_takes_every_tenth_and_every_flip():
    runs = []
    for i in range(20):
        for rep in (1, 2):
            pts = [True, False] if (i == 3 and rep == 2) else [True, True]
            runs.append({"run_id": f"q{i}.B.sonnet.r{rep}", "qid": f"q{i}", "arm": "B", "model_alias": "sonnet",
                         "judge": {"must": pts, "must_not": [False]}})
    ids = J.second_look_ids(runs)
    assert {"q3.B.sonnet.r1", "q3.B.sonnet.r2"} <= set(ids)
    assert len(ids) in (5, 6)


def test_second_look_takes_every_run_wrong_under_a_trusted_label():
    runs = [{"run_id": f"q{i}.B.sonnet.r1", "qid": f"q{i}", "arm": "B", "model_alias": "sonnet",
             "judge": {"must": [True], "must_not": [False]}} for i in range(20)]
    sampled = set(J.second_look_ids(runs))
    left = sorted({r["run_id"] for r in runs} - sampled)
    flagged = [dict(r, wrong_trusted=r["run_id"] in left[:3]) for r in runs]
    assert set(J.second_look_ids(flagged)) == sampled | set(left[:3])


def test_disagreements_are_listed_by_run():
    a = {"r1": J.Judgement("correct", [True], [False]), "r2": J.Judgement("wrong", [False], [False])}
    b = {"r1": J.Judgement("correct", [True], [False]), "r2": J.Judgement("correct", [True], [False])}
    assert J.disagreements(a, b) == ["r2"]


def test_final_paragraph_is_the_one_before_the_block():
    assert J.final_paragraph("a\n\nb\n\nlast one\n\n```json\n{}\n```\n") == "last one"


BOOL_Q = {"id": "b1", "q": "Is the sensor's supply switched by an MCU pin?", "type": "bool", "expect": {"value": False},
          "truth": "no: its regulator's enable is tied to the always-on rail", "fresh": "edited"}
HEDGED = {"answer": "Yes, indirectly: the MCU can turn off the whole rail", "value": None, "basis": "PWR_HOLD"}


def test_a_hedged_answer_is_judged_once_on_its_whole_meaning(tmp_path):
    stub = Stub({"asserts": "only by switching off the whole system", "matches": True, "quote": "Yes, indirectly"})
    j = J.meaning(BOOL_Q, HEDGED, "sonnet", stub, tmp_path)
    assert j.verdict == "correct" and j.reading == "only by switching off the whole system" and not j.cached
    prompt, system, model = stub.calls[0]
    assert "## Ground truth\n\nno. no: its regulator" in prompt and "uncommitted edit" in prompt and "whole meaning" in system
    again = J.meaning(BOOL_Q, HEDGED, "sonnet", None, tmp_path)
    assert again.verdict == "correct" and again.cached and len(stub.calls) == 1
    grade = J.meaning_grader("sonnet", None, tmp_path)
    assert grade(BOOL_Q, HEDGED) == "correct"


def test_a_meaning_reply_without_a_true_quote_or_a_flag_is_not_a_verdict(tmp_path):
    assert J.meaning(BOOL_Q, HEDGED, "sonnet", Stub({"matches": False, "quote": "not in it"}), tmp_path).verdict == "invalid"
    assert J.meaning(BOOL_Q, HEDGED, "sonnet", Stub({"asserts": "x", "quote": "Yes"}), tmp_path).verdict == "invalid"
    assert J.meaning(BOOL_Q, HEDGED, "sonnet", None, tmp_path).verdict == "unjudged"
    assert J.meaning_grader("sonnet", None, tmp_path)(BOOL_Q, HEDGED) is None
