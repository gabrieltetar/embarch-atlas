from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import jsonschema

from embarch_atlas import organize, story as storymod
from embarch_atlas.common import read_json, write_json

from test_join import make_project, run_join

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"


def validate(doc: dict, name: str) -> None:
    jsonschema.Draft202012Validator(json.loads((SCHEMAS / f"{name}.schema.json").read_text())).validate(doc)


def stacked_project(tmp_path):
    ad, atlas = make_project(tmp_path)
    path = ad / "boards" / "M" / "netlist.json"
    nl = read_json(path)
    for ref, net in (("J7", "STACK_UP"), ("J8", "STACK_DOWN")):
        nl["components"][ref] = {"mpn": "SPRING-1", "value": None, "dni": False, "pins": {"1": {"net": net, "name": None}}}
        nl["nets"][net] = {"pins": [f"{ref}-1"]}
    write_json(path, nl)
    write_json(ad / "boards" / "system.json", {
        "interfaces": [{"id": "M:J1~S:J1", "kind": "board-to-board", "a": "M:J1", "b": "S:J1", "rule": "mirror",
                        "prov": "engineer-declared"}],
        "proposed": [{"id": "M~M:unit-to-unit", "kind": "unit-to-unit", "a": "M", "b": "M", "status": "proposed",
                      "prov": "deterministic", "pairs": [{"a": "M:J7-1", "a_net": "STACK_UP", "b": "M:J8-1", "b_net": "STACK_DOWN",
                                                         "relation": "renamed"}]}]})
    run_join(ad, atlas)
    return ad, atlas


def test_a_mated_pair_is_two_portals_on_the_floor_and_a_stacking_pair_reaches_another_module(tmp_path):
    ad, atlas = stacked_project(tmp_path)
    g = read_json(atlas / "graph.json")
    validate(g, "graph")
    ps = {p["id"]: p for p in g["portals"]}
    assert set(ps) == {"portal:M:J1", "portal:S:J1", "portal:M:J7", "portal:M:J8"}
    assert ps["portal:M:J1"]["mate"] == "portal:S:J1" and ps["portal:M:J1"]["label"] == "→ board S J1"
    assert ps["portal:M:J1"]["status"] == "confirmed" and ps["portal:M:J1"]["kind"] == "board"
    assert {"net": "net:M:BUS0_SCL", "far": "net:S:BUS0_SCL"} in ps["portal:M:J1"]["nets"]
    assert ps["portal:M:J7"]["label"] == "→ another module, board M J8" and ps["portal:M:J7"]["far"]["unit"] == "another"
    assert ps["portal:M:J7"]["mate"] == "portal:M:J8" and ps["portal:M:J7"]["status"] == "proposed"
    assert ps["portal:M:J7"]["confirm_cmd"] is None
    fps = {f["id"]: f for f in g["map"]["footprints"]}
    for pid in ps:
        assert fps[pid]["kind"] == "portal" and fps[pid]["parent"] is None and fps[pid]["mate"] == ps[pid]["mate"]
    assert ps["portal:M:J1"]["claims"] == ["grp:M:j1"] and ps["portal:M:J7"]["claims"] == ["grp:M:j7"]
    for pid, p in ps.items():
        for gid in p["claims"]:
            assert fps[gid]["parent"] == pid
    assert "portal:M:J1" in next(z for z in g["map"]["zones"] if z["id"] == "drawer")["tiles"]


def test_the_neighbour_table_walks_across_a_portal_to_its_mate(tmp_path):
    ad, atlas = stacked_project(tmp_path)
    near = read_json(atlas / "near.json")
    validate(near, "near")
    assert [p[0] for p in near["rows"]["portal:M:J1"]["across"]] == ["portal:S:J1"]
    assert [p[0] for p in near["rows"]["portal:M:J8"]["across"]] == ["portal:M:J7"]
    assert near["rows"]["portal:M:J7"]["kind"] == "portal"


def test_a_portal_is_a_chain_stage_that_hops_into_the_feature_holding_its_contacts():
    assert storymod.stage_problem("portal:M:J7") is None
    portal = {"id": "portal:M:J7", "label": "→ another module, board M J8", "groups": ["grp:M:j7"], "mate": "portal:M:J8"}
    F = SimpleNamespace(portals={"portal:M:J7": portal}, stage_groups=lambda at: {"feat:link": ["grp:M:j7", "grp:M:u5"]}.get(at, []))
    h = organize.hop(F, "portal:M:J7", "feat:link", "portal:M:J7", "feat:link", set(), "power")
    assert h["kind"] == "portal" and h["via"] == ["portal:M:J7", "grp:M:j7"]
    back = organize.hop(F, "feat:link", "portal:M:J7", "feat:link", "portal:M:J7", set(), "power")
    assert back["kind"] == "portal"
    assert organize.hop(F, "portal:M:J7", "feat:other", "portal:M:J7", "feat:other", set(), "power") is None
