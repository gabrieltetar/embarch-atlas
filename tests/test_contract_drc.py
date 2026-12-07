from __future__ import annotations

import json
import re

import jsonschema
import pytest

from embarch_atlas import graphpatch

import pl1_hardware as H
from test_contract import PL1, SCHEMAS, load, resolves, validator

NEW = ("violations", "waivers", "rules", "hardware", "config")
HW_FILES = {"revs": H.revs, "reworks": H.reworks, "variants": H.variants, "configs": H.configs, "units": H.units,
            "hw_issues": H.hw_issues}
LIVE = ("open", "lapsed", "not-evaluated", "would-fix", "exception-lapsed")


def defs_validator(schema: str, name: str) -> jsonschema.Draft202012Validator:
    s = load(SCHEMAS / f"{schema}.schema.json")
    return jsonschema.Draft202012Validator({"$schema": s["$schema"], "$defs": s["$defs"], "$ref": f"#/$defs/{name}"})


def errors(v: jsonschema.Draft202012Validator, doc) -> list[str]:
    return [f"{list(e.absolute_path)}: {e.message[:200]}" for e in v.iter_errors(doc)]


def test_the_new_schemas_are_valid_schemas():
    for name in NEW:
        jsonschema.Draft202012Validator.check_schema(load(SCHEMAS / f"{name}.schema.json"))


@pytest.mark.parametrize("name", sorted(HW_FILES))
def test_every_hardware_file_of_the_fixture_validates(name):
    assert errors(defs_validator("hardware", name), HW_FILES[name]()) == []


def test_the_violation_files_the_waivers_and_the_catalogue_validate():
    assert errors(validator("violations"), H.violations()) == []
    assert errors(validator("violations"), H.violations(primary=False)) == []
    assert errors(validator("waivers"), H.waivers()) == []
    assert errors(validator("rules"), H.rules_catalogue()) == []
    assert errors(defs_validator("config", "index"), H.index()) == []
    assert errors(defs_validator("config", "overlay"), H.overlay()) == []


def test_graph_v4_validates_and_schema_3_and_2_files_still_do():
    g = validator("graph")
    assert errors(g, H.graph_v4()) == []
    assert errors(g, H.graph_v4(H.NO_CHG)) == []
    assert errors(g, load(PL1 / "graph.v3.json")) == []
    for row in H.graph_v4()["violations"]["rows"]:
        assert errors(defs_validator("violations", "violation"), row) == []


def test_fixed_is_its_own_state_and_count_and_never_a_live_one():
    states = load(SCHEMAS / "violations.schema.json")["$defs"]["state"]["enum"]
    assert {"open", "waived", "fixed", "lapsed", "not-evaluated", "excepted"} <= set(states)
    v = H.violations()
    fixed = [x for x in v["violations"] if x["state"] == "fixed"]
    assert len(fixed) == v["counts"]["fixed"] == 1 and fixed[0]["fixed_by"] == ["rw:main:chg-100ma"]
    assert fixed[0]["fixed_kind"] in ("hardware-fault", "build-dependency")
    assert v["counts"]["error"] == sum(1 for x in v["violations"] if x["state"] in LIVE and x["severity"] == "error")
    g = H.graph_v4()
    assert g["violations"]["folds"]["fixed"] == [fixed[0]["id"]]
    assert next(f for f in g["map"]["footprints"] if f["id"] == "grp:main:charger")["viol"]["fixed"] == 1
    off = H.violations(primary=False)
    row = next(x for x in off["violations"] if x["key"] == H.CHARGE_KEY)
    assert row["state"] == "open" and row["fix"] == ["rw:main:chg-100ma"] and off["counts"]["fixed"] == 0


def test_a_key_is_the_rule_the_variant_and_the_sorted_subject():
    for x in H.violations()["violations"]:
        rule, variant, subject = x["key"].split("|")
        assert (rule, variant or None, subject.split(",")) == (x["rule"], x["variant"], sorted(x["subject"]))
    assert len({x["key"] for x in H.violations()["violations"]}) == len(H.violations()["violations"])


def test_every_id_the_fixture_names_resolves():
    nl = load(PL1 / "boards" / "main" / "netlist.json")
    rw = H.reworks()["reworks"]
    ids = {r["id"] for r in rw}
    slugs = {r["id"].split(":")[2] for r in rw}
    for r in rw:
        for op in r["ops"]:
            if op.get("ref"):
                assert op["ref"] in nl["components"]
            for p in op.get("isolate") or []:
                assert p.split("-")[0] in nl["components"]
    for v in H.variants()["variants"]:
        for op in v["boards"]["main"]["ops"]:
            assert op.get("ref") is None or op["ref"] in nl["components"]
    for expr in [c["expr"] for c in H.configs()["configs"]] + [u["config"] for u in H.units()["units"]]:
        board, _, rest = expr.partition("@")
        rev, *on = rest.split("+")
        assert board == "main" and rev in {r["rev"] for r in H.revs()["revs"]} and set(on) <= slugs
    graph = load(PL1 / "graph.v3.json")
    for i in H.hw_issues()["issues"]:
        assert set(i["reworks"]) <= ids and all(resolves(graph, s) for s in i["subject"])
        assert set(i["violations"]) <= {x["key"] for x in H.violations()["violations"]}
    for x in H.violations()["violations"]:
        assert all(resolves(graph, s) for s in x["subject"]), x["subject"]
    assert {w["key"] for w in H.waivers()["waivers"]} <= {x["key"] for x in H.violations()["violations"]}
    names = {c["id"] for c in H.index()["configs"]}
    assert H.index()["primary"] in names


def test_rev_b_carries_the_three_changes_and_nothing_else():
    a, b = load(PL1 / "boards" / "main" / "netlist.json"), H.rev_b_netlist()
    assert b["components"]["R8"]["value"] == "10k" and "TP11" in b["components"] and "TP11" not in a["components"]
    assert "11" not in b["components"]["U1"]["pins"] and b["components"]["U1"]["pins"][H.TEMP_PIN_B]["net"] == "PH_TEMP_ADC"
    same = [r for r in a["components"] if r not in ("R8", "U1") and a["components"][r] != b["components"].get(r)]
    assert same == []
    assert any(row["ref"] == "TP11" for row in H.rev_b_bom())


def test_every_graph_section_has_a_patch_kind_and_an_unlisted_one_fails():
    for g in (load(PL1 / "graph.v2.json"), load(PL1 / "graph.v3.json"), H.graph_v4()):
        assert set(g) <= set(graphpatch.SECTION_KIND), sorted(set(g) - set(graphpatch.SECTION_KIND))
    with pytest.raises(graphpatch.UnknownSection):
        graphpatch.diff({"atlas": "a"}, {"atlas": "a", "brand-new": 1})


def test_a_built_pl1_graph_has_a_patch_kind_for_every_section(tmp_path):
    from test_floorplan import make_atlas, run_graph
    ad, atlas = make_atlas(tmp_path)
    g = run_graph(ad, atlas)
    assert set(g) <= set(graphpatch.SECTION_KIND), sorted(set(g) - set(graphpatch.SECTION_KIND))


def test_applying_the_overlay_to_the_primary_gives_the_full_graph_byte_for_byte():
    primary, full = H.graph_v4(H.PRIMARY), H.graph_v4(H.NO_CHG)
    ov = H.overlay()
    got = graphpatch.apply(primary, {"order": ov["order"], "patch": ov["patch"]})
    assert json.dumps(got, ensure_ascii=False) == json.dumps(full, ensure_ascii=False)
    assert set(ov["patch"]) <= {"violations", "hardware", "map"}
    assert graphpatch.apply(primary, graphpatch.diff(primary, primary)) == primary


def test_a_dict_section_patches_by_key_a_list_by_id_and_anything_else_whole():
    base = {"nodes": [{"id": "a", "v": 1}, {"id": "b", "v": 2}], "nets": {"x": 1, "y": 2}, "edges": [{"from": 1}], "schema": 3}
    full = {"schema": 4, "nodes": [{"id": "b", "v": 3}, {"id": "c", "v": 4}], "nets": {"y": 2, "z": 3}, "edges": [{"from": 2}]}
    d = graphpatch.diff(base, full)
    assert d["patch"]["nodes"] == {"kind": "list", "put": [{"id": "b", "v": 3}, {"id": "c", "v": 4}], "order": ["b", "c"]}
    assert d["patch"]["nets"] == {"kind": "dict", "set": {"z": 3}, "del": ["x"], "order": ["y", "z"]}
    assert d["patch"]["edges"] == {"kind": "replace", "value": [{"from": 2}]}
    assert json.dumps(graphpatch.apply(base, d)) == json.dumps(full)


def test_the_dotted_port_variant_spells_every_mcu_port_the_nordic_way():
    names = [p["name"] for p in H.dotted_netlist()["components"]["U1"]["pins"].values()]
    assert "P0.02" in names and "P1.02" in names
    assert not [n for n in names if re.fullmatch(r"P[ABC]\d+", n or "")]
