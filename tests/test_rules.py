from __future__ import annotations

import re
from pathlib import Path

import pytest

from embarch_atlas import check, cli, mismatch, rules
from embarch_atlas.common import read_json

import pl1_fw
from test_contract import SCHEMAS, load, validator

SRC = Path(__file__).resolve().parents[1] / "src" / "embarch_atlas"
EMIT = [re.compile(r'R\.cand\(\s*"([a-z0-9-]+)"'), re.compile(r'_check\("([a-z0-9-]+)"'), re.compile(r'_finding\("([a-z0-9-]+)"'),
        re.compile(r'"class": "([a-z0-9-]+)", "key"'), re.compile(r'"cls": "([a-z0-9-]+)", "key"'), re.compile(r'^CLS = "([a-z0-9-]+)"', re.M)]


def emitted_in_source() -> set[str]:
    out = set()
    for f in SRC.glob("*.py"):
        text = f.read_text()
        for rx in EMIT:
            out |= set(rx.findall(text))
    return out - {"variant"}


def test_every_class_a_detector_emits_in_source_is_registered():
    found = emitted_in_source()
    assert len(found) > 50
    assert sorted(c for c in found if rules.get(c) is None) == []


def test_every_class_a_pl1_build_emits_is_registered(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    from embarch_atlas import join
    join.run(ad, atlas, log=lambda *a: None)
    rep = read_json(atlas / "mismatches.json")
    org = read_json(atlas / "organize.json")
    graph = read_json(atlas / "graph.json")
    seen = {c["class"] for c in rep["candidates"]} | {c["class"] for c in org["checks"]} | {p["cls"] for p in graph["problems"]}
    assert seen and all(rules.get(c) for c in seen), sorted(c for c in seen if rules.get(c) is None)


def test_a_detector_that_emits_an_unregistered_rule_fails():
    with pytest.raises(rules.UnregisteredRule):
        mismatch.Report().cand("no-such-rule", "k", "s", [])
    from embarch_atlas import questions
    with pytest.raises(rules.UnregisteredRule):
        questions._check("no-such-rule", "k", [], "s")


def test_changing_a_rule_changes_the_version(monkeypatch):
    before = rules.version()
    row = dict(rules.TABLE["pull-conflict"], severity="error")
    monkeypatch.setitem(rules.TABLE, "pull-conflict", row)
    assert rules.version() != before and re.fullmatch(r"[0-9a-f]{12}", before)


def test_the_catalogue_validates_and_every_row_is_complete():
    cat = rules.catalogue()
    assert [f"{list(e.absolute_path)}: {e.message[:160]}" for e in validator("rules").iter_errors(cat)] == []
    for r in cat["rules"]:
        assert r["title"] and r["settle"] and r["needs"] and r["cls"] in rules.CLASSES and r["subject"]
    assert {r["state"] for r in cat["rules"]} == {"built", "proposed"}
    assert len(rules.built()) + len(rules.proposed()) >= 130 and len(rules.built()) >= 70
    assert cat["not_checkable"] and all(x["what"] and x["why"] for x in cat["not_checkable"])


def test_every_failing_doc_check_letter_is_in_the_catalogue():
    letters = {d["letter"] for d in rules.catalogue()["doc_checks"]}
    assert set(check.FAILING) <= letters and {"V", "A", "P"} <= letters


def test_coverage_rules_map_the_seven_reach_classes_and_honest_unknowns_stay_low():
    cov = [r for r in rules.built() if r.get("reach_classes")]
    assert {r["id"] for r in cov} >= {"driver-bench-only", "driver-unreached"}
    for r in cov:
        assert set(r["reach_classes"]) == set(rules.REACH)
        for unknown in ("possible", "start-not-traced"):
            assert r["reach_classes"][unknown] in ("info", "none")
        assert r["reach_classes"]["product"] == "none"


def test_hw_says_whether_the_rule_reads_the_netlist_or_the_bom():
    for r in rules.TABLE.values():
        assert r["hw"] == any(n in ("netlist", "bom") for n in r["needs"])
    assert not rules.get("state-starts-nothing")["hw"] and rules.get("pull-conflict")["hw"]


def test_no_built_rule_ships_above_its_migrated_word_except_the_designed_ones_unit_14_judges():
    for r in rules.built():
        assert r["severity"] in ("error", "warning", "info", "passed")
    assert rules.migrate("check") == "warning" and rules.migrate("pass") == "passed" and rules.migrate("unv") == "warning"
    assert rules.move("warning", 1) == "error" and rules.move("info", -1) == "info" and rules.move("error", 1) == "error"


def test_the_unwaivable_rules_say_so():
    for rid in ("second-look", "doc-check-failing", "periph-change-decided"):
        assert rules.get(rid)["waivable"] is False


def test_the_cli_prints_the_catalogue_and_explains_one_rule(capsys):
    assert cli.main(["rules"]) == 0
    out = capsys.readouterr().out
    assert "Not checkable from what the atlas reads" in out and "pull-conflict" in out and "[proposed]" in out
    assert cli.main(["rules", "driver-bench-only"]) == 0
    one = capsys.readouterr().out
    assert one.startswith("driver-bench-only  [firmware-coverage, built") and "by reach class: bench-only warning" in one
    assert cli.main(["rules", "nope"]) == 2
    assert cli.main(["rules", "--json", "--class", "supply"]) == 0
    assert '"cls": "supply"' in capsys.readouterr().out


def test_the_schema_file_lists_the_classes_the_registry_uses():
    assert set(load(SCHEMAS / "rules.schema.json")["$defs"]["cls"]["enum"]) == set(rules.CLASSES)
