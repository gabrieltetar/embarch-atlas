from __future__ import annotations

import json
import shutil
from pathlib import Path

import jsonschema
import pytest

from embarch_atlas import activity, cli, features, flow

import pl1_image

REPO = Path(__file__).resolve().parents[1]
ATLAS_ID = "pl1@a1b2c3d4e5f6"
CODE = {"t": "code", "root": "fw", "path": "apps/pl1/src/ph_logger.c", "line": 14}


def validate(doc: dict) -> None:
    jsonschema.Draft202012Validator(json.loads((REPO / "schemas" / "features.schema.json").read_text())).validate(doc)


@pytest.fixture
def pl1(tmp_path: Path) -> tuple[Path, Path]:
    ad = tmp_path / "atlas"
    atlas = ad / "atlases" / ATLAS_ID
    atlas.mkdir(parents=True)
    shutil.copy(pl1_image.FW.parent / "features.json", ad / "features.json")
    shutil.copy(pl1_image.FW / "flow.json", atlas / "flow.json")
    (atlas / "atlas.json").write_text(json.dumps({"id": ATLAS_ID, "build": {"fw": "/pl1/fw"}}))
    return ad, atlas


def test_the_fixture_has_twenty_activities_drafted_by_rule():
    acts = json.loads((pl1_image.FW / "flow.json").read_text())["activities"]
    assert len(acts) == 20
    kinds = {}
    for a in acts:
        kinds[a["kind"]] = kinds.get(a["kind"], 0) + 1
    assert kinds == {"thread": 4, "init": 3, "state": 5, "shell": 2, "callback": 2, "work": 2, "timer": 1, "isr": 1}
    assert all(a["sentence"].startswith(a["trigger"] + ": ") for a in acts)


def test_ingest_writes_proposed_claims_and_refuses_the_rest(pl1):
    ad, atlas = pl1
    answer = {"activities": [
        {"id": "act:ph-sample", "name": "Sample pH", "purpose": "Reads the probe, calibrates and queues a reading.",
         "requirements": ["req:PL-001"], "cites": [CODE]},
        {"id": "ph-sample-x", "name": "Nothing", "cites": [CODE]},
        {"id": "act:power-mon", "name": "Watch the charge"},
        {"id": "act:pl1-sm-sync", "name": "Sync", "cites": [CODE]},
        {"id": "act:pl1-sm-idle", "name": "Idle", "cites": [CODE], "feature": "mcu-core"}]}
    rep = activity.ingest(ad, atlas, answer, date="2026-12-05")
    assert sorted(rep["applied"]) == ["act:ph-sample", "act:pl1-sm-idle"]
    assert len(rep["refused"]) == 3 and any("no feature links" in r for r in rep["refused"])
    fdoc = features.load(ad)
    validate(fdoc)
    f, c = activity.claims(fdoc)["act:ph-sample"]
    assert f["id"] == "feat:ph-measurement"
    assert (c["name"], c["prov"], c["status"], c["requirements"][0]["prov"]) == ("Sample pH", "llm-unverified", "proposed", "llm-unverified")
    assert activity.confirm_cmd(c) == "embarch-atlas declare-activity ph-sample --confirm"
    assert activity.claims(fdoc)["act:pl1-sm-idle"][0]["id"] == "feat:mcu-core"


def test_a_confirmed_name_survives_a_rebuild_and_an_ingest(pl1):
    ad, atlas = pl1
    activity.ingest(ad, atlas, {"activities": [{"id": "act:ph-sample", "name": "Sample pH", "cites": [CODE]}]})
    assert cli.main(["--atlas-dir", str(ad), "declare-activity", "ph-sample", "--confirm", "--atlas", ATLAS_ID]) == 0
    rep = activity.ingest(ad, atlas, {"activities": [{"id": "act:ph-sample", "name": "Other", "cites": [CODE]}]})
    assert rep["kept"] and not rep["applied"]
    fdoc = features.load(ad)
    features.derive_links(fdoc, {}, {}, None)
    features.save(ad, fdoc)
    _f, c = activity.claims(features.load(ad))["act:ph-sample"]
    assert (c["name"], c["prov"], c["status"]) == ("Sample pH", "engineer-confirmed", "confirmed")
    assert activity.confirm_cmd(c) is None
    validate(features.load(ad))


def test_declare_activity_links_requirements_and_moves_the_claim(pl1, capsys):
    ad, atlas = pl1
    run = lambda *a: cli.main(["--atlas-dir", str(ad), "declare-activity", *a, "--atlas", ATLAS_ID])
    assert run("act:log-fetch", "--name", "Serve the log", "--req", "PL-003") == 0
    _f, c = activity.claims(features.load(ad))["act:log-fetch"]
    assert (c["prov"], c["status"], c["requirements"]) == ("engineer-declared", "confirmed",
                                                            [{"id": "req:PL-003", "prov": "engineer-declared", "basis": None, "cite": None}])
    assert run("log-fetch", "--feature", "log-storage") == 0
    assert activity.claims(features.load(ad))["act:log-fetch"][0]["id"] == "feat:log-storage"
    assert run("act:nothing-here") == 1
    assert run("pl1-sm-sync", "--name", "Sync") == 1
    validate(features.load(ad))


def test_an_activity_whose_entry_is_gone_is_absent_per_atlas_not_in_the_product_file(pl1):
    ad, atlas = pl1
    activity.declare(ad, atlas, "act:ph-sample", name="Sample pH")
    fdoc = features.load(ad)
    fdoc["features"][0].setdefault("activities", []).append(activity.new_claim("act:old-sampler", "engineer-declared"))
    fl = pl1_image.flow_of_fixture(fdoc)
    assert fl["absent_claims"] == ["act:old-sampler"]
    assert "missing" not in json.dumps(fdoc["features"][0]["activities"])


def test_the_worklist_carries_the_evidence(pl1):
    ad, atlas = pl1
    wl = activity.worklist(ad, atlas)
    a = next(x for x in wl["activities"] if x["id"] == "act:ph-sample")
    assert a["cite"] == {"t": "code", "root": "fw", "path": "apps/pl1/src/ph_logger.c", "line": a["cite"]["line"]}
    assert a["feature"]["id"] == "feat:ph-measurement" and a["requirements"][0]["id"] == "req:PL-001"
    assert "declares" not in a["sentence"] or a["rate"]["value"] == 10000
    assert "act:ph-sample" in activity.render_md(wl)
    assert len(wl["activities"]) == 20
    assert cli.main(["--atlas-dir", str(ad), "activity", "worklist", "--atlas", ATLAS_ID]) == 0
    assert (ad / "activity-worklist.md").is_file()


def test_the_worklist_prints_each_short_name_its_reaches_and_its_sink(pl1):
    ad, atlas = pl1
    wl = activity.worklist(ad, atlas)
    ph = next(a for a in wl["activities"] if a["id"] == "act:ph-sample")
    assert ph["short"] and len(ph["short"]) <= flow.SHORT_NAME_MAX
    assert ph["reaches"][0] == "code:fw:lib/ph_cal" and ph["reaches"][-1].startswith("code:zephyr:drivers/")
    md = activity.render_md(wl)
    assert "- short name (rule): " in md and "- reaches (in no stated order): " in md and "- sink: " in md
    assert "at most 24" in wl["task"] and "at most 24" in wl["answer"]["activities"][0]["name"]


def test_an_ingested_name_over_24_characters_is_refused_and_a_drafted_one_is_shown_with_its_tag(pl1):
    from embarch_atlas import flowq
    ad, atlas = pl1
    long = "Sample the probe and queue a calibrated reading"
    rep = activity.ingest(ad, atlas, {"activities": [{"id": "act:ph-sample", "name": long, "purpose": "x", "cites": [CODE]},
                                                     {"id": "act:power-mon", "name": "Battery current watch", "purpose": "y",
                                                      "cites": [CODE]}]})
    assert any(r.startswith("act:ph-sample: the name") and "at most 24" in r for r in rep["refused"])
    assert rep["applied"] == ["act:power-mon"]
    claim = activity.claims(features.load(ad))["act:power-mon"][1]
    assert claim["prov"] == "llm-unverified" and claim["status"] == "proposed"
    _src, text = flowq.activity_answer(ad, atlas, "act:power-mon")
    assert "Battery current watch" in text and "(proposed, llm-unverified)" in text


def test_a_claim_follows_its_activity_renamed_by_a_rebuild_and_keeps_the_old_id_as_an_alias(pl1):
    from embarch_atlas import changes, flowq
    ad, atlas = pl1
    activity.declare(ad, atlas, "act:ph-sample", name="Sample pH")
    fl = json.loads((atlas / "flow.json").read_text())
    for a in fl["activities"]:
        if a["id"] == "act:ph-sample":
            a["id"] = "act:ph-sampler"
    (atlas / "flow.json").write_text(json.dumps(fl))
    named = lambda: next(c for f in features.load(ad)["features"] for c in f.get("activities") or [] if c["name"] == "Sample pH")
    assert activity.follow(ad, atlas)["kept"] and named()["id"] == "act:ph-sample"
    acts, _thrs = changes.flow_changes(fl, json.loads((pl1_image.FW / "flow.json").read_text()))
    (atlas / "changes.json").write_text(json.dumps({"activities": acts}))
    _src, text = flowq.activity_answer(ad, atlas, "act:ph-sample")
    assert "is now act:ph-sampler" not in text
    assert activity.follow(ad, atlas) == {"moved": ["act:ph-sample -> act:ph-sampler on feat:ph-measurement"], "kept": []}
    fdoc = features.load(ad)
    validate(fdoc)
    c = next(c for f in fdoc["features"] for c in f.get("activities") or [] if c["name"] == "Sample pH")
    assert c["id"] == "act:ph-sampler" and c["aliases"] == ["act:ph-sample"]
    assert activity.follow(ad, atlas) == {"moved": [], "kept": []}
    assert activity.claims(fdoc)["act:ph-sample"][1] is activity.claims(fdoc)["act:ph-sampler"][1]
    src, text = flowq.activity_answer(ad, atlas, "act:ph-sample")
    assert text.startswith("act:ph-sampler  Sample pH")
    next(f for f in fdoc["features"] if f["id"] == "feat:ph-measurement")["activities"].append(
        dict(activity.new_claim("act:gone", "engineer-declared"), aliases=["act:ph-sample"]))
    assert "act:gone" not in pl1_image.flow_of_fixture(fdoc)["absent_claims"]
    assert cli.main(["--atlas-dir", str(ad), "activity", "follow", "--atlas", ATLAS_ID]) == 0


def test_a_lookup_of_a_renamed_activity_says_how_to_move_its_claim(pl1):
    from embarch_atlas import changes, flowq
    ad, atlas = pl1
    activity.declare(ad, atlas, "act:ph-sample", name="Sample pH")
    fl = json.loads((atlas / "flow.json").read_text())
    for a in fl["activities"]:
        if a["id"] == "act:ph-sample":
            a["id"] = "act:ph-sampler"
    fdoc = features.load(ad)
    fl["absent_claims"] = ["act:ph-sample"]
    (atlas / "flow.json").write_text(json.dumps(fl))
    acts, _thrs = changes.flow_changes(fl, json.loads((pl1_image.FW / "flow.json").read_text()))
    (atlas / "changes.json").write_text(json.dumps({"activities": acts}))
    _src, text = flowq.activity_answer(ad, atlas, "act:ph-sample")
    assert "is now act:ph-sampler" in text and "activity follow" in text
    assert fdoc == features.load(ad)
