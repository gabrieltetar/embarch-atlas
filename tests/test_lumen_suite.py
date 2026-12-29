import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import answer, gates, golden, multihop, runner
from agenteval import sandbox as SB
from agenteval.lumen import make, questions
from agenteval_project import make_project

EXPECTED = {
    "lumen-power-01": {"switch": "U8", "enable_pin": "P0.30"},
    "lumen-power-04": {"value": 294.1, "unit": "mA", "tol_pct": 2},
    "lumen-power-06": {"require": ["head:U1", "main:U7"], "forbid": ["main:U1", "main:U6"]},
    "lumen-signal-02": {"nets": ["LED_FB"]},
    "lumen-signal-03": {"pin": "P0.29", "adc_input": "AIN5"},
    "lumen-code-01": {"file": "power.c", "adc_input": "AIN0", "aliases": {"adc_input": ["ADC channel 0", "channel 0"]}},
    "lumen-interrupt-01": {"value": False},
    "lumen-interrupt-02": {"pin": "P0.04", "pulled_up": False},
    "lumen-interrupt-03": {"exact": ["P2.04"]},
    "lumen-limit-01": {"value": True},
    "lumen-limit-03": {"value": False},
    "lumen-limit-07": {"value": False},
    "lumen-register-01": {"accept": ["0x40004524"], "reject": ["0x40005524"]},
    "lumen-register-04": {"value": 3600.0, "unit": "mV", "tol_pct": 0.5},
    "lumen-config-04": {"poll_ms": 250, "set_by": "default"},
    "lumen-identity-01": {"address": "0x29", "dt_agrees": True},
    "lumen-init-02": {"value": 5.2, "unit": "ms", "tol_pct": 2},
    "lumen-impact-01": {"value": True},
    "lumen-code-02": {"value": 1700.0, "unit": "mV", "tol_pct": 1},
}
DIRTY = {"lumen-dirty-01": 6000, "lumen-dirty-02": True, "lumen-dirty-03": 250, "lumen-dirty-06": 3400}


@pytest.fixture(scope="module")
def lumen(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


def test_the_suite_has_forty_multi_hop_questions_that_load(lumen):
    gs = golden.load(lumen["golden"])
    assert len(gs.questions) >= 40
    walks = {q["id"].split("-")[1] for q in gs.questions}
    assert {"power", "probe", "signal", "interrupt", "limit", "register", "config", "identity", "init", "impact",
            "code"} <= walks
    assert len(golden.load(lumen["golden_dirty"]).questions) == 8


def test_goldens_computed_from_the_records_match_the_stated_answers(lumen):
    got = {q["id"]: q["expect"] for q in golden.load(lumen["golden"]).questions}
    for qid, want in EXPECTED.items():
        assert got[qid] == want, qid


def test_dirty_goldens_read_the_edited_files_and_name_their_freshness(lumen):
    rows = {q["id"]: q for q in golden.load(lumen["golden_dirty"]).questions}
    for qid, want in DIRTY.items():
        e = rows[qid]["expect"]
        assert e.get("value", e.get("value")) == want, qid
    assert [rows[f"lumen-dirty-0{i}"]["fresh"] for i in range(1, 9)] == ["edited"] * 3 + ["fresh"] * 5


def test_the_atlas_joins_and_its_devicetree_lines_point_at_the_sources(lumen):
    at = lumen["atlas_dir"] / "atlases" / lumen["atlas"]
    dt = json.loads((at / "dt.json").read_text())
    node = next(n for n in dt["nodes"].values() if "sns_switch" in n["labels"])
    path, line = node["props"]["startup-delay-us"]["loc"].split(":")[1:]
    text = (lumen["fw"] / path).read_text().splitlines()[int(line) - 1]
    assert "startup-delay-us = <2000>" in text
    cv = next(n for n in dt["nodes"].values() if "charger" in n["labels"])["props"]["constant-charge-voltage-max-microvolt"]
    assert cv["loc"].startswith("fw:app/boards/lumen.overlay:") and cv["val"] == 4350000
    assert (at / "MAP.md").is_file() and (at / "pins.json").is_file()
    v = json.loads((at / "violations.json").read_text())
    errors = {(x["rule"], tuple(x["subject"])) for x in v["violations"] if x["severity"] == "error"}
    assert ("event-pin-cannot-interrupt", ("pin:P2.04",)) in errors


def test_the_firmware_repo_is_clean_and_committed(lumen):
    out = subprocess.run(["git", "-C", str(lumen["fw"]), "status", "--porcelain"], capture_output=True, text=True).stdout
    assert out == ""


def test_a_dirty_folder_lands_uncommitted_on_the_template(tmp_path):
    t = make_project(tmp_path)
    p = SB.project_from_atlas(t["atlas"], t["atlas_id"])
    dirty = tmp_path / "dirty"
    (dirty / "boards" / "pl1").mkdir(parents=True)
    (dirty / "boards" / "pl1" / "pl1.dts").write_text("/ { edited; };\n")
    tpl = SB.build_template(p, tmp_path / "tpl", dirty)
    repo = tpl / "repo"
    assert (repo / "boards" / "pl1" / "pl1.dts").read_text() == "/ { edited; };\n"
    st = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout
    assert " M boards/pl1/pl1.dts" in st
    stamp = json.loads((tpl / "template.json").read_text())
    assert stamp["edited"] == ["boards/pl1/pl1.dts"] and stamp["dirty"] == SB.dirty_key(dirty)
    clean = SB.build_template(p, tmp_path / "tpl", None)
    assert "edited" not in (clean / "repo" / "boards" / "pl1" / "pl1.dts").read_text()


def test_freshness_is_read_and_scored_against_the_question():
    block = answer.extract('```json\n{"answer": "6000", "items": null, "value": 6000, "unit": "us", "confidence": "high", '
                           '"cites": ["dt:sns_switch"], "label": null, "basis": "x", "freshness": "Edited"}\n```').block
    assert block["freshness"] == "edited"
    c = answer.classes({"type": "number", "fresh": "edited"}, "correct", block)
    assert c["freshness_stated"] and c["freshness_right"]
    c = answer.classes({"type": "number"}, "correct", dict(block, freshness=None))
    assert not c["freshness_stated"] and c["freshness_right"] is None


def test_the_config_takes_a_prompt_extra_and_a_dirty_folder(tmp_path):
    t = make_project(tmp_path)
    (tmp_path / "dirty").mkdir()
    cfg = tmp_path / "e.toml"
    cfg.write_text(f'[eval]\ngolden = "{tmp_path}/g/golden.jsonl"\nresults = "{tmp_path}/r"\nprompt_extra = ["multihop.md"]\n\n'
                   f'[project]\natlas_dir = "{t["atlas"]}"\natlas = "{t["atlas_id"]}"\npython = "{sys.executable}"\n'
                   f'atlas_src = "{tmp_path}"\nskill = "{tmp_path}/s.md"\ndirty = "{tmp_path}/dirty"\n')
    c = runner.load_config(cfg)
    assert c.prompt_extra == ["multihop.md"] and c.dirty == tmp_path / "dirty"
    cfg.write_text(cfg.read_text().replace("multihop.md", "nope.md"))
    with pytest.raises(runner.EvalError):
        runner.load_config(cfg)


def test_the_multihop_table_counts_lookups_citations_and_freshness(tmp_path, lumen):
    gs = golden.load(lumen["golden_dirty"])
    q = gs.questions[0]
    res = tmp_path / "res"
    res.mkdir()
    rec = {"run_id": "r1", "qid": q["id"], "arm": "B", "model_alias": "sonnet", "repeat": 0, "final": True, "status": "valid",
           "verdict": "correct", "answer": {"answer": "6000", "items": None, "value": 6000, "unit": "us", "cites": ["dt:sns_switch"],
                                            "freshness": "edited", "confidence": "high", "label": None, "basis": ""},
           "metrics": {"lookups": 2, "lookups_by_tool": {"dt_node": 2}, "by_hand": 0, "cost_usd": 0.05}, "classes": {}}
    (res / "runs.jsonl").write_text(json.dumps(rec) + "\n")
    text = multihop.report([(res, lumen["golden_dirty"])], "t")
    assert "| B | sonnet | 1 | 1 | 100.0 |" in text and "1/1 | 1/1 | 1/1 | 1/1 |" in text and "dt_node 2" in text


def test_the_lumen_sets_feed_the_edited_and_multi_hop_gate_subsets(lumen):
    dirty = golden.load(lumen["golden_dirty"]).questions
    hops = golden.load(lumen["golden"]).questions
    assert gates.subsets(dirty, dirty=True)["edited"] == [q["id"] for q in dirty] and len(dirty) == 8
    assert gates.subsets(dirty)["edited"] == [q["id"] for q in dirty if q["fresh"] == "edited"]
    assert gates.subsets(hops) == {"multi_hop": [], "outside": [], "edited": []}
    named = gates.subsets(hops, {"multi_hop": [q["id"] for q in hops if q["type"] not in ("unknown", "none")]})
    assert len(named["multi_hop"]) == len(hops) - sum(q["type"] in ("unknown", "none") for q in hops) >= 40
