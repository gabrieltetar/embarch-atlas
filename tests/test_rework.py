from __future__ import annotations

import pytest

import pl1_hardware
from embarch_atlas import cli, hw, rework
from embarch_atlas.common import read_json, write_json
from test_floorplan import make_atlas


def project(tmp_path, revision_b: bool = False):
    ad, _atlas = make_atlas(tmp_path)
    pl1_hardware.install(ad, revision_b=revision_b)
    return ad


def answer(tmp_path, reworks: list[dict]):
    p = tmp_path / "answer.json"
    write_json(p, {"schema": 1, "board": "main", "reworks": reworks})
    return p


def test_ingest_refuses_an_invented_refdes_by_name_and_keeps_the_rest(tmp_path):
    ad = project(tmp_path)
    p = answer(tmp_path, [{"id": "rw:main:bodge", "name": "Bodge", "base": "A",
                           "ops": [{"op": "value", "ref": "R8", "value": "8k2", "expect": {"value": "2k"}},
                                   {"op": "dnp", "ref": "R777", "expect": {}}]},
                          {"id": "rw:main:ghost", "name": "Ghost", "base": "A", "ops": [{"op": "dnp", "ref": "Q99", "expect": {}}]}])
    written, refused = rework.ingest(ad, p)
    assert written == ["rw:main:bodge"]
    assert any("R777 is not on the board" in r for r in refused)
    assert any(r.startswith("rw:main:ghost") and "nothing written" in r for r in refused)
    r = hw.rework(ad, "rw:main:bodge")
    assert (r["status"], r["prov"], [o["op"] for o in r["ops"]]) == ("proposed", "llm-unverified", ["value"])


def test_a_draft_never_overwrites_a_confirmed_rework(tmp_path):
    ad = project(tmp_path)
    p = answer(tmp_path, [{"id": "rw:main:chg-100ma", "name": "Other", "base": "A",
                           "ops": [{"op": "value", "ref": "R8", "value": "1k", "expect": {"value": "2k"}}]}])
    written, refused = rework.ingest(ad, p)
    assert not written and "a draft never overwrites it" in refused[0]
    assert hw.rework(ad, "rw:main:chg-100ma")["ops"][0]["value"] == "10k"


def test_a_claim_on_a_rule_that_cannot_be_waived_is_refused(tmp_path):
    ad = project(tmp_path)
    p = answer(tmp_path, [{"id": "rw:main:tape", "name": "Tape", "base": "A", "claims": ["second-look||doc:x", "net-single-member||net:main:EXP_GPIO"],
                           "ops": [{"op": "note", "text": "kapton over the antenna"}, {"op": "value", "ref": "R25", "value": "2k", "expect": {}}]}])
    written, refused = rework.ingest(ad, p)
    assert written == ["rw:main:tape"]
    assert any("second-look cannot be waived" in r for r in refused)
    assert hw.rework(ad, "rw:main:tape")["claims"] == ["net-single-member||net:main:EXP_GPIO"]


def test_confirming_prints_the_card_with_each_claim_as_silences_not_checked(tmp_path, capsys):
    ad = project(tmp_path)
    doc = read_json(ad / "boards" / "main" / "reworks.json")
    doc["reworks"][1]["claims"] = ["net-single-member||net:main:EXP_GPIO"]
    write_json(ad / "boards" / "main" / "reworks.json", doc)
    with pytest.raises(rework.ReworkError, match="--basis"):
        rework.confirm(ad, "rw:main:temp-adc", "")
    assert cli.main(["--atlas-dir", str(ad), "declare-rework", "rw:main:temp-adc", "--confirm", "--basis", "said in session", "--date", "2026-12-07"]) == 0
    out = capsys.readouterr().out
    assert "cut U1-11 from PH_TEMP_ADC" in out and "wire U1-6 to PH_TEMP_ADC" in out
    assert "claims net-single-member||net:main:EXP_GPIO: silences, not checked" in out
    r = hw.rework(ad, "rw:main:temp-adc")
    assert (r["status"], r["prov"], r["basis"], r["origin"]["confirmed"]) == ("confirmed", "engineer-confirmed", "said in session", "2026-12-07")
    assert set(r["fp"]["parts"]) == {"U1"} and set(r["fp"]["nets"]) == {"PH_TEMP_ADC"}
    assert hw.rework_status(ad, r) == ("confirmed", [])


def test_drop_edit_and_the_units_that_carry_a_rework(tmp_path):
    ad = project(tmp_path)
    with pytest.raises(rework.ReworkError, match="--edit"):
        rework.drop(ad, "rw:main:chg-100ma")
    rework.edit(ad, "rw:main:chg-100ma")
    assert hw.rework(ad, "rw:main:chg-100ma")["status"] == "proposed"
    rework.drop(ad, "rw:main:temp-adc")
    assert hw.rework(ad, "rw:main:temp-adc") is None
    assert rework.units_carrying(ad, "rw:main:chg-100ma") == ["unit:bench-1"]


def test_the_difference_of_revisions_a_and_b_drafts_the_two_reworks_and_the_test_point(tmp_path):
    ad = project(tmp_path, revision_b=True)
    a_nl, _ = hw.base_board(ad, "main", "A")
    b_nl, _ = hw.base_board(ad, "main", "B")
    drafts = {d["id"]: d for d in rework.draft_from_netlists(ad, "main", "A", a_nl, b_nl, "rev:main:B")}
    assert sorted(drafts) == ["rw:main:charger", "rw:main:mcu-core", "rw:main:tp11"]
    assert drafts["rw:main:charger"]["ops"] == [{"op": "value", "ref": "R8", "value": "10k", "mpn": "RC0402-10k",
                                                 "expect": {"value": "2k", "mpn": "RC0402-2k"}}]
    assert [o["op"] for o in drafts["rw:main:mcu-core"]["ops"]] == ["cut", "wire"]
    assert drafts["rw:main:tp11"]["ops"][0]["new"]["pins"] == {"1": "CHG_PROG"}
    p = answer(tmp_path, list(drafts.values()))
    written, refused = rework.ingest(ad, p, prov="deterministic")
    assert sorted(written) == sorted(drafts) and not refused
    eff = hw.effective(ad, hw.resolve(ad, "main@A+charger+mcu-core+tp11")[0])
    assert eff["key"] == hw.effective(ad, hw.resolve(ad, "main@B")[0])["key"]


def test_the_question_for_a_second_pdf_recommends_from_the_title_block():
    q = rework.second_pdf_question("main", "A", "A", 1, 1)
    assert "1. A rework of rev A boards" in q and q.splitlines()[1].endswith("(recommended, from the title block)")
    q = rework.second_pdf_question("main", "A", "B", 1, 1)
    assert q.splitlines()[2].endswith("(recommended, from the title block)")


def test_a_named_configuration_lists_confirmed_reworks_only_and_a_variant_is_declared(tmp_path):
    ad = project(tmp_path)
    with pytest.raises(rework.ReworkError, match="proposed rework"):
        rework.declare_config(ad, "draft", "main@A+temp-adc", "draft", None)
    c = rework.declare_config(ad, "lab2", "main@A+led-dim+chg-100ma", "Lab 2", "said in session")
    assert c["expr"] == "main@A+chg-100ma+led-dim"
    v = rework.declare_variant(ad, "no-radio", "No radio", {"main": [{"op": "dnp", "ref": "ANT1", "expect": {"dni": False}}]}, None)
    assert v["id"] == "var:no-radio" and hw.variants_doc(ad)["default"] == "var:standard"
    with pytest.raises(rework.ReworkError, match="R404 is not on the board"):
        rework.declare_variant(ad, "bad", "Bad", {"main": [{"op": "dnp", "ref": "R404", "expect": {}}]}, None)
