import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import golden, handreads, multihop
from agenteval.lumen import make


@pytest.fixture(scope="module")
def lumen(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.mark.parametrize("name,inp,kind", [
    ("Read", {"file_path": "app/boards/lumen.overlay"}, "hand_hw"),
    ("Read", {"file_path": "app/prj.conf"}, "hand_other"),
    ("Bash", {"command": "grep -n startup app/boards/lumen.overlay"}, "hand_hw"),
    ("Bash", {"command": "git diff app/boards/lumen.overlay"}, "hand_hw"),
    ("Bash", {"command": "git status --short"}, "other"),
    ("Bash", {"command": "pdftotext embarch/hardware/lsw801-datasheet.pdf - | grep tON"}, "hand_hw"),
    ("Bash", {"command": "cat app/src/main.c"}, "hand_other"),
    ("Grep", {"pattern": "SNS_EN", "path": "."}, "hand_hw"),
    ("Grep", {"pattern": "blink", "path": "app/src"}, "hand_other"),
    ("mcp__embarch-atlas__dt_node", {"node": "sns_switch"}, "atlas"),
    ("Bash", {"command": "embarch-atlas q dt-node sns_switch"}, "atlas"),
    ("Read", {"file_path": "tests/drivers/x.overlay"}, "hand_other"),
])
def test_calls_are_classified_as_the_bypass_audit_did(lumen, name, inp, kind):
    words = handreads.words_of(lumen["atlas_dir"])
    assert handreads.classify(name, inp, words)[0] == kind


def test_the_no_hint_dirty_set_keeps_the_answers_and_drops_the_hint(lumen):
    hint = {q["id"].replace("lumen-dirty-", ""): q for q in golden.load(lumen["golden_dirty"]).questions}
    plain = {q["id"].replace("lumen-dirtyq-", ""): q for q in golden.load(lumen["golden_dirty_nohint"]).questions}
    assert set(hint) == set(plain)
    for k in hint:
        assert plain[k]["expect"] == hint[k]["expect"] and plain[k]["fresh"] == hint[k]["fresh"]
        assert "working tree" not in plain[k]["q"]


def test_the_table_counts_hand_hardware_reads_from_the_streams(tmp_path, lumen):
    q = golden.load(lumen["golden_dirty_nohint"]).questions[0]
    res = tmp_path / "res"
    run = res / "runs" / "r1" / "a1"
    run.mkdir(parents=True)
    events = [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "app/boards/lumen.overlay"}},
        {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "git diff app/boards/lumen.overlay"}},
        {"type": "tool_use", "id": "t3", "name": "Read", "input": {"file_path": "app/prj.conf"}}]}}]
    (run / "stream.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    rec = {"run_id": "r1", "attempt": 1, "qid": q["id"], "arm": "B", "model_alias": "sonnet", "repeat": 0, "final": True,
           "status": "valid", "verdict": "correct",
           "answer": {"answer": "6000", "items": None, "value": 6000, "unit": "us", "cites": [], "freshness": "edited",
                      "confidence": "high", "label": None, "basis": ""},
           "metrics": {"lookups": 0, "lookups_by_tool": {}, "by_hand": 2, "cost_usd": 0.05}, "classes": {}}
    (res / "runs.jsonl").write_text(json.dumps(rec) + "\n")
    text = multihop.report([(res, lumen["golden_dirty_nohint"])], "t", lumen["atlas_dir"])
    assert "| 1/1 | 2.0 | 0.05 |" in text
