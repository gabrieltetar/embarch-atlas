from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import jsonschema

from embarch_atlas import organize, questions, storycli
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_variants
from test_confirmation import run
from test_contract import SCHEMAS
from test_floorplan import BOARD, schema_errors
from test_hearth import hearth, prints


def org(atlas: Path) -> dict:
    doc = organize.read(atlas)
    jsonschema.Draft202012Validator(read_json(SCHEMAS / "organize.schema.json")).validate(doc)
    return doc


def by_id(atlas: Path) -> dict[str, dict]:
    return {q["id"]: q for q in org(atlas)["questions"]}


def files(ad: Path) -> dict[str, bytes]:
    return {str(p.relative_to(ad)): p.read_bytes() for p in storycli._files(ad) if p.is_file()}


def test_the_two_orphans_raise_two_questions_named_after_their_nets(tmp_path):
    _ad, atlas, _g = hearth(tmp_path)
    qs = by_id(atlas)
    orphans = [q for q in qs.values() if q["gap"] == "G6" and q["id"].startswith("q:orphan:")]
    assert sorted(q["about"][0] for q in orphans) == ["grp:main:d4", "grp:main:j5"]
    assert all("d4" not in q["id"] and "j5" not in q["id"] for q in orphans)
    led = next(q for q in orphans if q["about"] == ["grp:main:d4"])
    assert led["options"][0]["recommended"] and "interface" in led["options"][0]["text"] and led["options"][-1]["text"] == questions.DONT_KNOW
    assert "in the devicetree and the call graph" in led["fact"]
    header = next(q for q in orphans if q["about"] == ["grp:main:j5"])
    assert any(o["text"] == questions.POINT for o in header["options"]) and "dormant" in header["options"][0]["text"]


def answer(ad: Path, *specs: str) -> int:
    return run(ad, "story", "answer", *specs)


def test_an_answer_on_the_led_creates_a_feature_its_tier_and_moves_it_into_the_interface_zone(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path)
    led = next(q for q in by_id(atlas).values() if q["about"] == ["grp:main:d4"])
    assert answer(ad, f"{led['id']}=1") == 0
    story = read_json(ad / "story.json")
    entry = story["answers"][led["key"]]
    assert entry["took_recommended"] and entry["prov"] == "engineer-confirmed" and entry["origin"] == "organizer"
    slug = entry["applied"][0].split(" ", 1)[1]
    assert story["tiers"][f"feat:{slug}"]["tier"] == "interface"
    g = pl1_fw.build(ad, atlas)
    assert not schema_errors(g)
    fp = prints(g)
    assert fp["grp:main:d4"]["parent"] == f"feat:{slug}"
    assert {z["id"]: z for z in g["map"]["zones"]}["interface"]["tiles"] == [f"feat:{slug}"]
    assert led["id"] not in by_id(atlas)
    capsys.readouterr()


def test_a_relayed_answer_keeps_who_said_it_and_is_declared_even_on_the_recommendation(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path)
    led = next(q for q in by_id(atlas).values() if q["about"] == ["grp:main:d4"])
    said = "the engineer, 2026-01-03, in review: the status LED"
    assert answer(ad, f"{led['id']}=1", "--basis", said, "--date", "2026-01-03") == 0
    story = read_json(ad / "story.json")
    entry = story["answers"][led["key"]]
    assert entry["took_recommended"] and entry["prov"] == "engineer-declared" and entry["basis"] == said
    assert entry["date"] == "2026-01-03"
    slug = entry["applied"][0].split(" ", 1)[1]
    tier = story["tiers"][f"feat:{slug}"]
    assert tier["prov"] == "engineer-declared" and tier["basis"].endswith(said) and tier["confirmed"] == "2026-01-03"
    assert answer(ad, "q:nothing=1", "--date", "3 Jan") == 2
    capsys.readouterr()


def test_a_typed_answer_is_declared_and_undo_restores_the_bytes(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path)
    before = files(ad)
    header = next(q for q in by_id(atlas).values() if q["about"] == ["grp:main:j5"])
    assert answer(ad, f"{header['id']}=a spare expansion header for test fixtures") == 0
    entry = read_json(ad / "story.json")["answers"][header["key"]]
    assert entry["prov"] == "engineer-declared" and not entry["took_recommended"] and entry["text"].startswith("a spare")
    other = next(q for q in by_id(atlas).values() if q["about"] == ["grp:main:d4"])
    assert answer(ad, f"{other['id']}=3") == 0
    assert read_json(ad / "story.json")["answers"][other["key"]]["prov"] == "engineer-declared"
    assert answer(ad, "--undo", other["id"]) == 0
    assert answer(ad, "--undo", header["id"]) == 0
    assert files(ad) == before
    capsys.readouterr()


def test_unchanged_inputs_ask_nothing_and_a_changed_page_reopens_exactly_one(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path)
    while True:
        shown = [q for q in org(atlas)["questions"] if q["in_round"]]
        if not shown:
            break
        assert answer(ad, *[f"{q['id']}={len(q['options'])}" for q in shown]) == 0
    pl1_fw.build(ad, atlas)
    assert org(atlas)["round"]["open"] == 0
    quirk = ad / "docs" / "pl1-prd@1.2" / "records" / "quirk.jsonl"
    rec = json.loads(quirk.read_text())
    rec["text"] = "Section 9 describes the display of the first prototype"
    quirk.write_text(json.dumps(rec) + "\n")
    pl1_fw.build(ad, atlas)
    reopened = [q for q in org(atlas)["questions"] if q["state"] in ("open", "reopened")]
    assert [q["gap"] for q in reopened] == ["G3"] and reopened[0]["state"] == "reopened"
    capsys.readouterr()


def busy_story(story):
    story["purpose"] = None
    c = story["chains"][0]
    c["made_at"] = None
    c["pivot"] = None
    c["stages"] = [s for s in c["stages"] if not s["at"].startswith("periph:")]
    story["tiers"] = {k: v for k, v in story["tiers"].items() if k in ("feat:ph-measurement", "feat:log-storage")}
    story["tiers"]["feat:log-storage"]["also"] = ["power"]
    story["outputs"][0]["to"] = None


def test_eleven_gaps_give_a_round_of_seven_in_the_stated_order(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad, busy_story)
    pl1_variants.mcu_in_core(ad)
    assert run(ad, "declare-feature", "fw-update", "--new", "--name", "Firmware update") == 0
    pl1_fw.build(ad, atlas, "B")
    o = org(atlas)
    gaps = {q["gap"] for q in o["questions"]}
    assert len(o["questions"]) >= 11 and {"G1", "G10", "G2", "G12", "G11", "G9", "G3", "G5", "G7", "G6", "G8"} <= gaps
    shown = [q for q in o["questions"] if q["in_round"]]
    assert len(shown) == 7 and o["round"]["shown"] == 7
    order = [questions.RANK.index(q["gap"]) for q in shown]
    assert order == sorted(order) and shown[0]["gap"] == "G1" and shown[1]["gap"] == "G10"
    g2 = [q for q in shown if q["gap"] == "G2"]
    assert g2 and g2[0]["about"][0] == "feat:charging"
    capsys.readouterr()


def test_a_b_a_keeps_an_answered_hop_answered(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path, state="B")
    hop = next(q for q in by_id(atlas).values() if q["gap"] == "G5")
    assert answer(ad, f"{hop['id']}=1") == 0
    pl1_fw.build(ad, atlas, "A")
    assert hop["id"] not in by_id(atlas)
    pl1_fw.build(ad, atlas, "B")
    assert by_id(atlas)[hop["id"]]["state"] == "answered"
    capsys.readouterr()


def test_a_feature_that_links_only_a_module_raises_g12(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path)
    assert run(ad, "declare-feature", "fw-update", "--new", "--name", "Firmware update") == 0
    assert run(ad, "declare-feature", "fw-update", "--link", "modules=code:fw:apps/pl1/src/ble_svc.c") == 0
    pl1_fw.build(ad, atlas)
    q = by_id(atlas)["q:hardware:feat:fw-update"]
    assert q["gap"] == "G12" and "found no hardware" in q["ask"] and any(o["text"] == questions.POINT for o in q["options"])
    capsys.readouterr()


def test_a_split_option_prints_commands_and_applies_nothing(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad)
    pl1_variants.mcu_in_core(ad)
    pl1_fw.build(ad, atlas)
    q = by_id(atlas)["q:origin"]
    before = (ad / "features.json").read_bytes()
    assert answer(ad, "q:origin=1") == 0
    out = capsys.readouterr().out
    assert "prints:" in out and "declare-feature mcu-platform" in out
    assert (ad / "features.json").read_bytes() == before
    assert read_json(ad / "story.json")["answers"][q["key"]]["intent"]


def test_dormant_in_use_shows_in_the_build_that_uses_the_pins_only(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path, state="A")
    header = next(q for q in by_id(atlas).values() if q["about"] == ["grp:main:j5"])
    assert answer(ad, f"{header['id']}=1") == 0
    pl1_fw.build(ad, atlas, "A")
    assert not [c for c in org(atlas)["checks"] if c["class"] == "dormant-in-use"]
    pl1_fw.build(ad, atlas, "B")
    assert [c["class"] for c in org(atlas)["checks"] if "connector" in c["key"]] == ["dormant-in-use"]
    pl1_fw.build(ad, atlas, "A")
    assert not [c for c in org(atlas)["checks"] if c["class"] == "dormant-in-use"]
    capsys.readouterr()


def test_the_mcp_tools_relay_the_round(tmp_path):
    from embarch_atlas.mcp_server import build_server
    ad, atlas, _g = hearth(tmp_path)
    write_json(ad / "current.json", {"commit": "x", "matches": [{"atlas": atlas.name}]})
    server = build_server(ad, live=False)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"story_questions", "story_answer"} <= names


def test_record_pages_given_as_lists_and_quirks_outside_product_documents(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad)
    quirk = ad / "docs" / "pl1-prd@1.2" / "records" / "quirk.jsonl"
    rec = json.loads(quirk.read_text())
    rec["p"] = [9, 10]
    quirk.write_text(json.dumps(rec) + "\n")
    sheet = ad / "docs" / "opa333@E" / "records"
    sheet.mkdir(parents=True)
    write_json(ad / "docs" / "opa333@E" / "doc.json", {"doc_id": "opa333@E", "kind": "datasheet", "title": "OPA333"})
    (sheet / "quirk.jsonl").write_text(json.dumps({"kind": "quirk", "id": "opa333.quirk.rev", "doc": "opa333@E", "p": [3],
                                                   "class": "provenance", "text": "figure from an earlier revision"}) + "\n")
    pl1_fw.build(ad, atlas)
    g3 = [q for q in org(atlas)["questions"] if q["gap"] == "G3"]
    assert [q["id"] for q in g3] == ["q:stale:pl1-prd@1.2:9"]
    capsys.readouterr()


def test_only_a_quirk_saying_a_section_describes_an_earlier_build_is_stale(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad)
    quirk = ad / "docs" / "pl1-prd@1.2" / "records" / "quirk.jsonl"
    first = json.loads(quirk.read_text())
    first["p"] = [9, 10]
    second = dict(first, id="pl1-prd.quirk.logger-photo", p=[9, 10], text="The photo on p.9 describes the first prototype's case")
    noise = [dict(first, id=f"pl1-prd.quirk.n{k}", p=[2], **{"class": cls}, text=text) for k, (cls, text) in enumerate([
        ("doc-artefact", "Printed page labels run one behind the PDF pages"),
        ("provenance", "The page has no title, version or date; nothing ties it to a hardware revision"),
        ("doc-artefact", "Section 9.2 (prototype display timing) is in the printed contents but not in the PDF outline")])]
    quirk.write_text("".join(json.dumps(r) + "\n" for r in [first, second] + noise))
    pl1_fw.build(ad, atlas)
    g3 = [q for q in org(atlas)["questions"] if q["gap"] == "G3"]
    assert [q["id"] for q in g3] == ["q:stale:pl1-prd@1.2:9"]
    assert "earlier build" in g3[0]["fact"] and "first prototype" in g3[0]["fact"] and "p.9-10" in g3[0]["ask"]
    assert answer(ad, "q:stale:pl1-prd@1.2:9=1") == 0
    history = read_json(ad / "story.json")["history"]
    assert sorted((h["doc"], h["p"]) for h in history) == [("pl1-prd@1.2", 9), ("pl1-prd@1.2", 10)]
    pl1_fw.build(ad, atlas)
    assert not [q for q in org(atlas)["questions"] if q["gap"] == "G3"]
    capsys.readouterr()


def test_with_no_features_yet_groups_raise_no_orphan_question_and_home_is_the_floor(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_variants.no_features(ad)
    g = pl1_fw.build(ad, atlas)
    assert not [q for q in org(atlas)["questions"] if q["id"].startswith("q:orphan:")]
    home = g["map"]["home"]
    assert home["w"] >= g["map"]["w"] - 2 * 46 - 10 and home["h"] >= g["map"]["drawer"]["h"]
    capsys.readouterr()
