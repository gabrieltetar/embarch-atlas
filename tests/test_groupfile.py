from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema
import pytest

from embarch_atlas import circuits, cli, groupfile, mapcli, roles

sys.path.insert(0, str(Path(__file__).parent))
from pl1_board import BOARD, copy_pl1, pl1_view  # noqa: E402

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
DATE = "2026-12-05"


def validate(doc: dict, name: str = "groups") -> None:
    schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(doc)


def rule_pass(ad: Path, doc: dict | None = None, view=None) -> tuple[dict, dict]:
    V = view or pl1_view(ad)
    R = roles.board_roles(V)
    res = circuits.candidate_groups(V, R)
    doc = doc if doc is not None else groupfile.load(ad, BOARD)
    rep = groupfile.merge(doc, V, res, "0" * 64, DATE)
    return doc, rep


@pytest.fixture
def ad(tmp_path):
    return copy_pl1(tmp_path)


def test_first_pass_writes_rule_drafts_that_validate(ad):
    doc, rep = rule_pass(ad)
    validate(doc)
    assert rep["rewritten"] == len(doc["groups"]) and rep["kept"] == 0
    g = groupfile.find(doc, "u4")
    assert g["id"] == "grp:main:u4" and g["prov"] == "deterministic" and g["status"] == "proposed"
    assert g["origin"] == "deterministic" and g["home"] is None and g["cites"][0]["doc"] == "sch:main"
    assert {m["ref"] for m in g["members"]} >= {"U4", "R17", "TP4"}
    assert doc["merged"]["rules"] == roles.RULES_VERSION


def test_a_rebuild_never_overwrites_a_confirmed_group(ad):
    doc, _ = rule_pass(ad)
    g = groupfile.find(doc, "u4")
    groupfile.rename(doc, g, "charge-sense")
    g["name"] = "Charge-current sense amplifier"
    groupfile.confirm(g, DATE)
    groupfile.save(ad, BOARD, doc)
    doc2, rep = rule_pass(ad)
    validate(doc2)
    g2 = groupfile.find(doc2, "grp:main:u4")
    assert g2["id"] == "grp:main:charge-sense" and g2["name"] == "Charge-current sense amplifier"
    assert g2["status"] == "confirmed" and all(m["prov"] == "engineer-confirmed" for m in g2["members"])
    assert not any(x["id"] == "grp:main:u4" for x in doc2["groups"])
    assert rep["kept"] == 1


def test_a_new_part_flips_confirmed_to_members_changed_and_a_removed_one_is_missing(ad):
    doc, _ = rule_pass(ad)
    g = groupfile.find(doc, "u4")
    groupfile.confirm(g, DATE)
    g["members"] = [m for m in g["members"] if m["ref"] != "R21"]
    g["members"].append({"ref": "R999", "prov": "engineer-confirmed", "basis": None})
    groupfile.save(ad, BOARD, doc)
    doc2, rep = rule_pass(ad)
    g2 = groupfile.find(doc2, "u4")
    by = {m["ref"]: m for m in g2["members"]}
    assert by["R21"]["prov"] == "deterministic" and "R21" in rep["appended"]
    assert by["R999"]["missing"] is True and "R999" in rep["missing"]
    assert g2["status"] == "confirmed-members-changed"
    validate(doc2)
    groupfile.confirm(g2, DATE)
    assert "R999" not in {m["ref"] for m in g2["members"]} and g2["status"] == "confirmed"


def test_held_parts_never_move_and_a_rule_group_keeps_its_home(ad):
    doc, _ = rule_pass(ad)
    u4 = groupfile.find(doc, "u4")
    groupfile.move(doc, u4, ["C34"])
    groupfile._own(u4, DATE)
    groupfile.set_home(groupfile.find(doc, "u6"), "log-storage", prov="deterministic")
    groupfile.save(ad, BOARD, doc)
    doc2, _ = rule_pass(ad)
    assert "C34" in {m["ref"] for m in groupfile.find(doc2, "u4")["members"]}
    assert "C34" not in {m["ref"] for m in groupfile.find(doc2, "u6")["members"]}
    assert groupfile.find(doc2, "u6")["home"]["feature"] == "feat:log-storage"


def test_an_llm_name_is_proposed_and_holds_the_group(ad):
    doc, _ = rule_pass(ad)
    groupfile.save(ad, BOARD, doc)
    rep = mapcli.ingest_groups(ad, {"groups": [
        {"id": "grp:main:u5", "name": "2.5 V reference", "purpose": "Biases the pH front end.",
         "cites": [{"t": "doc", "doc": "sch:main", "p": 3}]},
        {"id": "grp:main:u7", "name": "No cite"},
        {"id": "grp:main:nope", "name": "x", "cites": ["sch:main:1"]}]})
    assert rep["applied"] == ["grp:main:u5"] and len(rep["refused"]) == 2
    doc2, _ = rule_pass(ad)
    g = groupfile.find(doc2, "u5")
    assert (g["prov"], g["origin"], g["status"], g["name"]) == ("llm-unverified", "llm-unverified", "proposed", "2.5 V reference")
    validate(doc2)


def run_cli(ad: Path, *argv: str) -> int:
    return cli.main(["--atlas-dir", str(ad), *argv])


def test_declare_group_verbs(ad, capsys):
    doc, _ = rule_pass(ad)
    groupfile.save(ad, BOARD, doc)
    assert run_cli(ad, "declare-group", BOARD, "u3", "--split", "U8", "R3", "R4", "R5", "C3", "--into", "gain-stage") == 0
    assert run_cli(ad, "declare-group", BOARD, "u3", "--home", "ph-measurement") == 2
    assert run_cli(ad, "declare-feature", "ph-measurement", "--new", "--name", "pH measurement") == 0
    assert run_cli(ad, "declare-feature", "ble-link", "--new", "--name", "BLE link") == 0
    assert run_cli(ad, "declare-group", BOARD, "u3", "--rename", "probe-buffer", "--name", "Probe input buffer",
                   "--home", "ph-measurement", "--confirm") == 0
    assert run_cli(ad, "declare-group", BOARD, "y1", "--serves", "ble-link") == 0
    assert run_cli(ad, "declare-group", BOARD, "j5", "--merge", "u6") == 0
    assert run_cli(ad, "declare-group", BOARD, "nope", "--confirm") == 2
    doc = groupfile.load(ad, BOARD)
    validate(doc)
    pb = groupfile.find(doc, "grp:main:u3")
    assert pb["id"] == "grp:main:probe-buffer" and pb["status"] == "confirmed" and pb["home"]["feature"] == "feat:ph-measurement"
    gs = groupfile.find(doc, "gain-stage")
    assert set(gs["anchors"]) == {"U8"} and gs["prov"] == "engineer-declared"
    assert groupfile.find(doc, "u6")["id"] == "grp:main:j5"
    assert groupfile.find(doc, "y1")["serves"][0]["feature"] == "feat:ble-link"
    doc2, _ = rule_pass(ad, groupfile.load(ad, BOARD))
    assert set(groupfile.find(doc2, "gain-stage")["anchors"]) == {"U8"}
    assert groupfile.confirm_cmd(groupfile.find(doc2, "u5"), BOARD) == "embarch-atlas declare-group main u5 --confirm"


def test_groups_worklist_lists_what_the_llm_names(ad, capsys):
    doc, _ = rule_pass(ad)
    groupfile.save(ad, BOARD, doc)
    assert run_cli(ad, "groups", "worklist") == 0
    wl = json.loads((ad / "groups-worklist.json").read_text())
    g = next(x for x in wl["groups"] if x["id"] == "grp:main:u4")
    assert g["sheet"] == "Charging" and any(m["role"] and m["role"].startswith("shunt") for m in g["members"])
    assert wl["answer"]["groups"][0]["cites"] and "groups ingest" in wl["ingest"]
    assert (ad / "groups-worklist.md").read_text().startswith("# groups-worklist")


def test_the_rule_pass_on_the_fixture_file_keeps_every_drafted_and_confirmed_group(tmp_path):
    ad = copy_pl1(tmp_path, with_files=True)
    before = {g["id"]: g for g in groupfile.load(ad, BOARD)["groups"] if g["prov"] != "deterministic"}
    doc, rep = rule_pass(ad)
    validate(doc)
    after = {g["id"]: g for g in doc["groups"]}
    for gid, g in before.items():
        a = after[gid]
        assert (a["name"], a["prov"], a["purpose"], a["home"]) == (g["name"], g["prov"], g["purpose"], g["home"])
        assert {m["ref"] for m in g["members"]} <= {m["ref"] for m in a["members"]}
    held = {m["ref"] for g in before.values() for m in g["members"]}
    for g in doc["groups"]:
        if g["prov"] == "deterministic":
            assert not held & {m["ref"] for m in g["members"]}
    seen = [m["ref"] for g in doc["groups"] for m in g["members"]]
    assert len(seen) == len(set(seen))
