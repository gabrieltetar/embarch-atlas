import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import golden

PL1 = Path(__file__).resolve().parent / "fixtures" / "pl1" / "golden.jsonl"


def _rows():
    return [json.loads(line) for line in PL1.read_text().splitlines() if line.strip()]


def _write(tmp_path, rows):
    p = tmp_path / "g.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return p


def test_pl1_set_validates_and_covers_every_kind_and_grader():
    gs = golden.load(PL1)
    assert len(gs.questions) == 12
    c = golden.counts(gs.questions)
    assert set(c["kind"]) == set(golden.KINDS)
    assert set(c["grader"]) == set(golden.TYPES)
    assert gs.warnings == []
    assert len(gs.sha256) == 64


def test_summary_prints_counts_by_kind_difficulty_grader_leak_and_bench():
    text = golden.summary(golden.load(PL1))
    for head in ("kind:", "difficulty:", "grader:", "leak:", "bench:", "no-leak subset: 6 questions; traps: 1"):
        assert head in text


def test_unknown_type_is_refused_with_its_line_number(tmp_path):
    rows = _rows()
    rows[3]["type"] = "regex"
    with pytest.raises(golden.GoldenError) as e:
        golden.load(_write(tmp_path, rows))
    assert any(p.startswith("line 4 (pl1-ds-01): type:") for p in e.value.problems), e.value.problems


def test_number_without_tolerance_is_refused_with_its_line_number(tmp_path):
    rows = _rows()
    del rows[2]["expect"]["tol_pct"]
    with pytest.raises(golden.GoldenError) as e:
        golden.load(_write(tmp_path, rows))
    assert any(p.startswith("line 3 (pl1-pv-01): expect:") and "tol_pct" in p for p in e.value.problems)


def test_other_row_problems_are_named(tmp_path):
    rows = _rows()
    rows[4]["expect"]["accept"] = ["("]
    rows[11]["expect"]["value"] = "can"
    rows[0]["cites"] = ["pl1-main-sch p7"]
    rows[1]["id"] = rows[0]["id"]
    rows[5]["colour"] = "red"
    p = _write(tmp_path, rows)
    p.write_text(p.read_text() + "not json\n")
    with pytest.raises(golden.GoldenError) as e:
        golden.load(p)
    text = "\n".join(e.value.problems)
    assert "line 5 (pl1-dk-01): expect: regex '(' does not compile" in text
    assert "line 12 (pl1-pn-02): expect: value is not one of choices" in text
    assert "line 1 (pl1-pn-01): cites: 'pl1-main-sch p7' names no verification method" in text
    assert "line 2 (pl1-pn-01): id already used on line 1" in text
    assert "line 6 (pl1-dk-02): row: Additional properties" in text
    assert "line 13: not JSON" in text


def test_an_absence_question_may_cite_without_a_method(tmp_path):
    gs = golden.load(PL1)
    assert gs.by_id()["pl1-un-01"]["cites"] == ["sources folder: no probe datasheet"]


def test_leak_subset_traps_and_coverage_come_from_the_marks():
    qs = golden.load(PL1).questions
    assert golden.leak_subset(qs) == ["pl1-su-01", "pl1-ds-01", "pl1-cp-01", "pl1-un-01", "pl1-un-02", "pl1-ci-01"]
    assert golden.traps(qs) == ["pl1-pv-01"]
    assert [q["id"] for q in qs if not golden.covered(q)] == ["pl1-un-01", "pl1-un-02"]


def test_warnings_for_a_set_without_traps_or_unknowns(tmp_path):
    rows = [r for r in _rows() if r["type"] not in ("unknown", "none") and r["leak"] != "repo-contradicts"]
    gs = golden.load(_write(tmp_path, rows))
    assert any("unknown or none" in w for w in gs.warnings)
    assert any("no trap" in w for w in gs.warnings)


NEEDS = [{"fact": "the flash's CS pin is on net LOG_FLASH_NCS", "source": "pl1-main-sch p7", "plane": "board"},
         {"fact": "LOG_FLASH_NCS reaches U1 pin 13, PA4", "source": "pl1-main-sch p2", "plane": "board"},
         {"fact": "the devicetree names PA4 as the chip select", "source": "boards/pl1/pl1.dts line 1", "plane": "binding"}]


def test_needs_and_split_load_and_are_counted(tmp_path):
    rows = _rows()
    rows[0]["needs"] = NEEDS
    rows[0]["split"] = "tune"
    rows[1]["needs"] = NEEDS[:1]
    rows[1]["split"] = "confirm"
    rows[2]["needs"] = []
    rows[2]["split"] = "vault"
    gs = golden.load(_write(tmp_path, rows))
    c = golden.counts(gs.questions)
    assert c["split"] == {"tune": 1, "confirm": 1, "vault": 1, "unsplit": 9}
    assert c["needs"] == {"a chain": 1, "one fact": 1, "empty": 1, "no need list": 9}
    assert c["plane"] == {"board": 3, "binding": 1}
    text = golden.summary(gs)
    assert "split: unsplit 9, confirm 1, tune 1, vault 1" in text and "plane: board 3, binding 1" in text


def test_a_malformed_need_or_split_is_refused_naming_its_row(tmp_path):
    rows = _rows()
    rows[0]["needs"] = [{"fact": "x", "source": "p1", "plane": "pcb"}]
    rows[1]["needs"] = [{"fact": "x", "plane": "board"}]
    rows[2]["needs"] = [{"fact": "x", "source": "p1", "plane": "board", "hop": 2}]
    rows[3]["needs"] = {"fact": "x"}
    rows[4]["split"] = "train"
    rows[5]["needs"] = [{"fact": "", "source": "p1", "plane": "code"}]
    with pytest.raises(golden.GoldenError) as e:
        golden.load(_write(tmp_path, rows))
    text = "\n".join(e.value.problems)
    assert "line 1 (pl1-pn-01): needs/0/plane: 'pcb' is not one of" in text
    assert "line 2 (pl1-su-01): needs/0: 'source' is a required property" in text
    assert "line 3 (pl1-pv-01): needs/0: Additional properties are not allowed ('hop'" in text
    assert "line 4 (pl1-ds-01): needs: {'fact': 'x'} is not of type 'array'" in text
    assert "line 5 (pl1-dk-01): split: 'train' is not one of ['tune', 'confirm', 'vault']" in text
    assert "line 6 (pl1-dk-02): needs/0/fact:" in text


def test_a_run_takes_only_the_splits_it_is_told(tmp_path):
    rows = _rows()
    for r, s in zip(rows, ["tune", "tune", "confirm", "vault"]):
        r["split"] = s
    gs = golden.load(_write(tmp_path, rows))
    assert [q["id"] for q in gs.in_splits(["tune"])] == ["pl1-pn-01", "pl1-su-01"]
    assert [q["id"] for q in gs.in_splits(["confirm", "vault"])] == ["pl1-pv-01", "pl1-ds-01"]
    assert len(gs.in_splits(["unsplit"])) == 8 and len(gs.in_splits(None)) == 12
    assert golden.sealed(gs.by_id()["pl1-pv-01"]) and not golden.sealed(gs.by_id()["pl1-pn-01"])
    with pytest.raises(golden.GoldenError) as e:
        gs.in_splits(["tune", "holdout"])
    assert "no split 'holdout'" in e.value.problems[0]
