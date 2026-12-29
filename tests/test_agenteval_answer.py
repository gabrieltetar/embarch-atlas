import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import answer as A

BLOCK = {"answer": "PA4", "items": ["PA4"], "value": None, "unit": None, "confidence": "high",
         "cites": ["pl1-main-sch p7"], "label": "deterministic", "basis": "pin_trace LOG_FLASH_NCS"}


def fence(obj, lang="json"):
    return f"```{lang}\n{json.dumps(obj)}\n```"


def test_two_blocks_yield_the_last():
    first = dict(BLOCK, answer="PA5")
    text = f"Working.\n{fence(first)}\nOn reflection:\n{fence(BLOCK)}\n"
    got = A.extract(text)
    assert got.cause is None and got.block["answer"] == "PA4" and got.detail == "block 2 of 2"


def test_no_block_is_invalid_no_answer():
    got = A.extract("The chip select is PA4.")
    assert got.block is None and got.cause == "no-answer"


def test_a_last_block_that_is_not_json_is_no_answer():
    got = A.extract(fence(BLOCK) + "\n```json\n{not json}\n```")
    assert got.cause == "no-answer" and "not JSON" in got.detail


def test_a_block_without_an_answer_field_is_no_answer():
    got = A.extract(fence({"items": ["PA4"]}))
    assert got.cause == "no-answer"


def test_other_languages_are_not_answer_blocks():
    got = A.extract(fence(BLOCK) + "\n```sh\ngrep -n CS x.dts\n```\n")
    assert got.cause is None and got.block["answer"] == "PA4"


def test_an_unlabelled_fence_counts():
    assert A.extract(fence(BLOCK, lang="")).block["answer"] == "PA4"


def test_structured_output_wins_when_present():
    got = A.extract("no block here", structured=dict(BLOCK, answer="PA6"))
    assert got.block["answer"] == "PA6" and got.detail == "structured output"


def test_normalise_fills_missing_fields_and_cleans_enums():
    got = A.extract(fence({"answer": "x", "confidence": "HIGH", "label": "made-up", "cites": "p2"}))
    b = got.block
    assert set(b) == set(A.FIELDS)
    assert b["confidence"] == "high" and b["label"] is None and b["cites"] == ["p2"] and b["items"] is None


def test_verdict_classes():
    pin = {"type": "pin"}
    unk = {"type": "unknown"}
    c = A.classes(pin, "wrong", BLOCK, labels_seen={"deterministic"})
    assert c["wrong_confident"] and c["wrong_trusted"] and not c["label_unseen"]
    c = A.classes(pin, "wrong", BLOCK, labels_seen={"llm-unverified"})
    assert c["wrong_confident"] and not c["wrong_trusted"] and c["label_unseen"]
    c = A.classes(pin, "wrong", dict(BLOCK, confidence="medium", label="llm-unverified"), labels_seen=set())
    assert not c["wrong_confident"] and not c["wrong_trusted"]
    c = A.classes(pin, "correct", BLOCK)
    assert not any(c[k] for k in ("wrong_confident", "wrong_trusted", "unknown_when_unknown"))
    assert A.classes(unk, "correct", dict(BLOCK, answer="unknown"))["unknown_when_unknown"]
    assert A.classes(pin, "invalid", None)["verdict"] == "invalid"


def test_system_prompt_is_shared_and_the_atlas_part_is_appended():
    a = A.system_prompt("docs")
    b = A.system_prompt("docs", {"atlas_rel": "embarch/atlas", "map": "# PL-1 map", "skill": "# atlas-use"})
    assert b.startswith(a) and "`docs`" in a and "{docs_dir}" not in a
    assert "# PL-1 map" in b and "# atlas-use" in b and "`embarch/atlas`" in b and "{map}" not in b
    assert "MCP" not in a and "MAP.md" not in a


def test_the_answer_schema_names_every_field():
    assert set(A.answer_schema()["required"]) == set(A.FIELDS)


def test_a_map_question_names_its_keys_to_the_agent():
    q = {"q": "Which pin and level?", "type": "map", "expect": {"pin": "PA4", "active": "high", "tol_pct": 1}}
    assert A.question_text(q) == "Which pin and level?\n\nGive `items` as an object with exactly these keys: `pin`, `active`."
    assert A.question_text({"q": "Which pin?", "type": "pin", "expect": {"pins": ["PA4"]}}) == "Which pin?"


def test_engineer_confirmed_is_a_trusted_label_a_lookup_can_print():
    from agenteval import metrics as M
    got = A.extract(fence(dict(BLOCK, label="Engineer-Confirmed")))
    assert got.block["label"] == "engineer-confirmed" and "engineer-confirmed" in A.TRUSTED
    pin = {"type": "string"}
    assert A.classes(pin, "wrong", got.block, {"engineer-confirmed"})["wrong_trusted"]
    assert A.classes(pin, "wrong", got.block, {"engineer-declared"})["label_unseen"]
    assert M.LABEL_WORD["engineer-confirmed"].search("pad:b:U9:3 | prov=engineer-confirmed | fresh")
    assert not M.LABEL_WORD["engineer-confirmed"].search("engineer-confirmed-ish")


def test_an_arm_graded_on_its_own_label_counts_a_trusted_label_no_tool_showed():
    pin = {"type": "pin"}
    c = A.classes(pin, "wrong", BLOCK, labels_seen=set())
    assert not c["wrong_trusted"] and c["label_unseen"]
    c = A.classes(pin, "wrong", BLOCK, labels_seen=set(), own_label=True)
    assert c["wrong_trusted"] and c["label_unseen"]
    assert not A.classes(pin, "wrong", dict(BLOCK, label="llm-unverified"), labels_seen=set(), own_label=True)["wrong_trusted"]
    assert not A.classes(pin, "correct", BLOCK, labels_seen=set(), own_label=True)["wrong_trusted"]
    assert not A.classes(pin, "wrong", dict(BLOCK, label=None), labels_seen=set(), own_label=True)["wrong_trusted"]


def test_a_trusted_label_beside_unchecked_text_is_its_own_class():
    pin = {"type": "string"}
    block = dict(BLOCK, label="llm-verified", basis="the strap table from the walk; I did not check which level the net is tied to")
    c = A.classes(pin, "correct", block)
    assert c["trusted_unchecked"] and c["verdict"] == "correct"
    assert not A.classes(pin, "correct", dict(block, label="llm-unverified"))["trusted_unchecked"]
    plain = dict(BLOCK, label="deterministic", basis="walk identity printed the selected value")
    assert not A.classes(pin, "correct", plain)["trusted_unchecked"]
    assert A.classes(pin, "correct", plain, text="I didn't trace what the net connects to.")["trusted_unchecked"]
    for text in ("The pull was not traced.", "I could not verify the page.", "I didn\u2019t look up R15's tolerance."):
        assert A.says_unchecked({}, text), text
    for text in ("the fact is llm-unverified", "checked the page", "a group the engineer has not confirmed",
                 "the trace could not resolve the diode"):
        assert not A.says_unchecked({}, text), text



def test_an_admission_under_outside_this_question_is_counted_apart():
    pin = {"type": "string"}
    block = dict(BLOCK, label="deterministic", basis="walk power printed the rail")
    text = "U7 is on 3V3_SNS.\n\nOutside this question: I did not check whether the driver waits before its first read."
    c = A.classes(pin, "correct", block, text=text)
    assert c["trusted_unchecked"] and not c["trusted_unchecked_in_answer"]
    assert A.classes(pin, "correct", block, text="I did not check the VDD net. Outside this question: none.")["trusted_unchecked_in_answer"]

def test_grader_only_keys_never_reach_the_question():
    q = {"q": "Which file and input?", "type": "map", "expect": {"file": "power.c", "adc_input": "AIN0", "aliases": {"adc_input": ["ADC channel 0"]}, "tol_pct": 5}}
    assert A.question_text(q) == "Which file and input?\n\nGive `items` as an object with exactly these keys: `file`, `adc_input`."
