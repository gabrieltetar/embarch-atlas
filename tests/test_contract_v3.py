from __future__ import annotations

import copy
import json

import jsonschema
import pytest

from embarch_atlas import story as storymod

import pl1_variants
from test_contract import PL1, SCHEMAS, load, resolves, validator
from test_floorplan import assert_layout_holds, make_atlas, run_graph, schema_errors

NEW = ("story", "organize", "near", "changes")


@pytest.fixture(scope="module")
def v3() -> dict:
    return load(PL1 / "graph.v3.json")


@pytest.fixture(scope="module")
def story() -> dict:
    return load(PL1 / "story.json")


def errors(name: str, doc: dict) -> list[str]:
    return [f"{list(e.absolute_path)}: {e.message[:160]}" for e in validator(name).iter_errors(doc)]


def test_the_new_schemas_are_valid_schemas():
    for name in NEW:
        jsonschema.Draft202012Validator.check_schema(load(SCHEMAS / f"{name}.schema.json"))


def test_the_fixture_story_and_graph_v3_validate(story, v3):
    assert not errors("story", story)
    assert not errors("graph", v3)
    assert v3["schema"] == 3 and not errors("graph", load(PL1 / "graph.v2.json"))


def test_a_story_cite_needs_its_document_key(story):
    bad = copy.deepcopy(story)
    del bad["purpose"]["cites"][0]["key"]
    assert errors("story", bad)
    assert {c["key"] for t in story["tiers"].values() for c in t["cites"]} == set(story["source"]["docs"].values())


def test_tiers_take_top_level_feature_ids_only(story):
    bad = copy.deepcopy(story)
    bad["tiers"]["grp:main:d4"] = copy.deepcopy(story["tiers"]["feat:debug"])
    assert errors("story", bad)
    features = {f["id"]: f for f in load(PL1 / "features.json")["features"]}
    assert all(not features[f]["parent"] for f in story["tiers"])
    assert "grp:main:d4" not in json.dumps(story["tiers"]) and "grp:main:j5" not in json.dumps(story)


def test_a_drafted_tier_cannot_claim_confirmation(story):
    bad = copy.deepcopy(story)
    bad["tiers"]["feat:ph-measurement"]["status"] = "confirmed"
    assert errors("story", bad)


def story_ids(story: dict) -> list[str]:
    out = [s["at"] for c in story["chains"] for s in c["stages"]] + list(story["tiers"])
    out += story["source"]["features"] + story["source"]["groups"]
    return out


def test_every_id_the_story_names_resolves(story, v3):
    externals = {e["id"] for e in story["inputs"] + story["outputs"]}
    for a in story_ids(story):
        assert a in externals or resolves(v3, a), a
    chain = story["chains"][0]
    labels = [s["label"] for s in chain["stages"]]
    assert chain["made_at"] in labels and chain["pivot"] in [s["at"] for s in chain["stages"]]
    assert {t["tier"] for f, t in story["tiers"].items() if f in ("feat:ph-measurement", "feat:log-storage")} == {"core"}
    assert story["tiers"]["feat:ble-link"]["tier"] == "transport" and story["tiers"]["feat:ble-link"]["also"] == []


def test_a_designator_slug_group_or_a_module_path_fails_the_stage_check(story):
    assert not [p for p in (storymod.stage_problem(s["at"]) for c in story["chains"] for s in c["stages"]) if p]
    assert storymod.stage_problem("grp:main:u5") and storymod.stage_problem("grp:main:rt1")
    assert storymod.stage_problem("code:fw:lib/ph_cal")
    bad = copy.deepcopy(story)
    bad["chains"][0]["stages"][2]["at"] = "code:fw:lib/ph_cal"
    assert errors("story", bad)


def v3_ids(g: dict) -> list[str]:
    m = g["map"]
    out = [i for z in m["zones"] for i in z["tiles"]]
    out += [m["origin"]["entity"], m["origin"]["tile"]] + [x for f in m["origin"]["faces"] for x in (f["periph"], f["to"], f["block"])]
    out += [c["at"] for ch in m["chains"] for c in ch["chips"] if not c["at"].startswith("ext:")]
    out += [c["in"] for ch in m["chains"] for c in ch["chips"] if c["in"]]
    out += [i for p in m["panel"] for i in p["ids"] if not i.startswith("map:")]
    out += [p["id"] for f in g["features"] for p in f["peripherals"]]
    out += [e[k] for gr in g["groups"] for e in gr["enables"] for k in ("to", "net") if e[k]]
    out += [s["at"] for c in g["story"]["chains"] for s in c["stages"] if not s["at"].startswith("ext:")]
    for key, row in g["near"].items():
        if key not in ("product", "origin"):
            out.append(key)
        for move in ("up", "down", "above", "below", "next", "prev", "beside", "flags"):
            out += [p[0] for p in row[move]]
        out += [row[d][0] for d in ("w", "e", "n", "s") if row[d]]
    return out


def test_every_id_graph_v3_adds_resolves(v3):
    prints = {f["id"] for f in v3["map"]["footprints"]}
    missing = sorted({i for i in v3_ids(v3) if not resolves(v3, i) and i not in prints})
    assert not missing


def test_graph_v3_geometry_holds_and_is_non_negative(v3):
    prints = {f["id"]: f for f in v3["map"]["footprints"]}
    for f in prints.values():
        assert f["x"] >= 0 and f["y"] >= 0, f["id"]
        if f["parent"]:
            p = prints[f["parent"]]
            assert p["x"] <= f["x"] and f["x"] + f["w"] <= p["x"] + p["w"] + 0.1 and p["y"] <= f["y"] and f["y"] + f["h"] <= p["y"] + p["h"] + 0.1, f["id"]
    home, core, origin = v3["map"]["home"], v3["map"]["core"], v3["map"]["origin"]
    for f in prints.values():
        if f["parent"] is None and f["kind"] == "feature":
            assert home["x"] <= f["x"] and f["x"] + f["w"] <= home["x"] + home["w"] and f["y"] + f["h"] <= home["y"] + home["h"], f["id"]
    cx, cy = home["x"] + home["w"] / 2, home["y"] + home["h"] / 2
    assert core["x"] <= cx <= core["x"] + core["w"] and core["y"] <= cy <= core["y"] + core["h"]
    tile = prints[origin["tile"]]
    assert (origin["x"], origin["y"]) == (tile["x"], tile["y"])
    west = prints["feat:ph-measurement"]
    assert west["x"] + west["w"] <= origin["x"] and prints["feat:ble-link"]["x"] >= origin["x"] + tile["w"]


def test_every_top_level_feature_has_hardware_in_v3(v3):
    groups = {gr["home"]["feature"] for gr in v3["groups"] if gr["home"]}
    for f in v3["features"]:
        if not f["parent"]:
            family = {f["id"], *f["children"]}
            assert family & groups or f["peripherals"] or f["id"] == v3["map"]["origin"]["tile"], f["id"]


def test_the_variants_build_and_validate(tmp_path):
    for name, variant in (("no-groups", pl1_variants.no_groups), ("no-features", pl1_variants.no_features),
                          ("mcu-in-core", pl1_variants.mcu_in_core), ("second-mcu", pl1_variants.second_mcu)):
        ad, atlas = make_atlas(tmp_path / name)
        variant(ad)
        g = run_graph(ad, atlas)
        assert not schema_errors(g), name
        assert_layout_holds(g)
