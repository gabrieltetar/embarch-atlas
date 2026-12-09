from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema

from embarch_atlas import addresses, graphpatch

from test_contract import PL1, load, validator

PLATFORM = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "platform.schema.json").read_text())


def errors(doc: dict) -> list[str]:
    return [f"{list(e.absolute_path)}: {e.message[:200]}" for e in validator("graph").iter_errors(doc)]


def test_the_v4_fixture_carries_platform_and_sw_and_validates():
    g = load(PL1 / "graph.v4.json")
    assert errors(g) == [] and g["platform"]["build"] == "exact" and "zephyr" in g
    assert [s["id"] for s in g["sw"]] == sorted(s["id"] for s in g["sw"])
    assert all(addresses.well_formed(s["id"]) and addresses.plane_of(s["id"]) == "bind" for s in g["sw"])
    assert g["platform"]["row"]["target"] in {s["id"] for s in g["sw"]}
    assert all(n.get("sw") in {s["id"] for s in g["sw"]} for n in g["nodes"] if "sw" in n)
    assert {n["id"] for n in g["nodes"] if n.get("sw") == "sw:zephyr"} == {
        n["id"] for n in g["nodes"] if n["kind"] == "module" and n["id"].startswith("code:zephyr:")}


def test_a_graph_without_the_platform_still_validates_and_schema_3_still_does():
    g = load(PL1 / "graph.v4.json")
    bare = {k: v for k, v in g.items() if k not in ("platform", "sw")}
    assert errors(bare) == [] and errors(load(PL1 / "graph.v3.json")) == []


def test_the_platform_sections_patch_by_kind():
    g = load(PL1 / "graph.v4.json")
    assert graphpatch.kind_of("platform") == "dict" and graphpatch.kind_of("sw") == "list"
    moved = copy.deepcopy(g)
    moved["platform"]["build"] = "mixed"
    moved["sw"][-1]["status"] = "mixed"
    p = graphpatch.diff(g, moved)
    assert p["patch"]["platform"]["kind"] == "dict" and p["patch"]["sw"]["kind"] == "list"
    assert [x["id"] for x in p["patch"]["sw"]["put"]] == ["sw:zephyr"]


def test_a_malformed_platform_is_refused():
    g = load(PL1 / "graph.v4.json")
    bad = copy.deepcopy(g)
    bad["platform"]["headline"] = "Zephyr 4.4.2\nsecond line"
    bad["sw"][0]["id"] = "sw:has space"
    assert len(errors(bad)) == 2


def test_the_diff_block_shape():
    block = {"moved": True, "from": "5a1c0e9b7d24", "to": "e77b10c4aa01",
             "projects": [{"name": "zephyr", "from": "v4.4.2", "to": "v4.5.0", "used": True, "used_files_changed": 41}],
             "patches": {"added": [], "dropped": ["zephyr/upstream/uart-fix.patch"], "refreshed": []},
             "used_changed": {"n": 41, "of": 1530, "by_dir": [["drivers/adc", 6]]},
             "bindings": [{"compatible": "tern,saadc", "property": "vref-settle-us", "change": "moved", "to": "child-binding"}],
             "findings": {"platform": ["V3"], "firmware": [], "both": [], "unattributed": []}, "isolated": False}
    jsonschema.validate(block, {**PLATFORM, "$ref": "#/$defs/diff"})
