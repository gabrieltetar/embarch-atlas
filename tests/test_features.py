from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from embarch_atlas import cli, features, groupfile, mapcli, mapdata
from embarch_atlas.common import read_json
from embarch_atlas.join import load_join

from test_graph import _code
from test_join import make_project, run_join

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"


def validate(doc: dict, name: str) -> None:
    jsonschema.Draft202012Validator(json.loads((SCHEMAS / f"{name}.schema.json").read_text())).validate(doc)


def rebuild(ad: Path, atlas: Path) -> dict:
    stamp = read_json(atlas / "atlas.json")
    J, _r, _s = load_join(ad, atlas, stamp, read_json(atlas / "dt.json"), read_json(atlas / "in_use.json"), log=lambda *a: None)
    return mapdata.run(ad, atlas, J, stamp, read_json(atlas / "pins.json"), _code(ad, atlas), log=lambda *a: None)


@pytest.fixture
def project(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    return ad, atlas


def test_join_writes_roles_groups_and_the_chain(project):
    ad, atlas = project
    for b in ("M", "S"):
        validate(read_json(ad / "boards" / b / "roles.json"), "roles")
        validate(read_json(ad / "boards" / b / "groups.json"), "groups")
    chain = read_json(atlas / "chain.json")
    links = chain["groups"]["grp:M:u3"]
    kinds = {(l["from"], l["to"], l["kind"]) for l in links}
    assert ("net:M:nMON_ALERT", "pin:PA1", "pin") in kinds
    assert ("pin:PA1", "dt:mon_a", "dt") in kinds
    assert any(l["kind"] == "driver" and l["to"] == "code:fw:drivers" for l in links)
    assert all(l["prov"] == "deterministic" and l["basis"] for l in links)
    assert any("via S:J1" in l["basis"] for l in chain["groups"]["grp:S:u1"])


def test_the_chain_climbs_to_a_node_that_names_the_node_it_reached(project):
    ad, atlas = project
    dt = read_json(atlas / "dt.json")
    mon = next(p for p, n in dt["nodes"].items() if "mon_a" in n["labels"])
    base = {"compats": [], "okay": True, "status": "okay", "binding": True, "ordinal": None, "regs": [], "irqs": [],
            "parent": "/", "bus": [], "on_bus": [], "props": {}}
    dt["nodes"]["/ctl"] = {**base, "labels": ["ctl0"], "refs": [{"prop": "sensor", "node": mon}]}
    dt["nodes"]["/top"] = {**base, "labels": ["top0"], "refs": [{"prop": "ctl", "node": "/ctl"}]}
    dt["nodes"]["/far"] = {**base, "labels": ["far0"], "refs": [{"prop": "top", "node": "/top"}]}
    dt["nodes"]["/off"] = {**base, "labels": ["off0"], "okay": False, "refs": [{"prop": "sensor", "node": mon}]}
    (atlas / "dt.json").write_text(json.dumps(dt))
    rebuild(ad, atlas)
    links = {(l["from"], l["to"]): l for l in read_json(atlas / "chain.json")["groups"]["grp:M:u3"]}
    assert links[("dt:mon_a", "dt:ctl0")]["kind"] == "ref" and "ctl0.sensor names mon_a" in links[("dt:mon_a", "dt:ctl0")]["basis"]
    assert ("dt:ctl0", "dt:top0") in links
    assert not any(b in ("dt:far0", "dt:off0") for _a, b in links)


def test_the_graph_takes_read_by_rungs_from_the_chain(project):
    ad, atlas = project
    g = read_json(atlas / "graph.json")
    drivers = [l for l in read_json(atlas / "chain.json")["groups"]["grp:M:u3"] if l["kind"] == "driver"]
    rungs = [r for r in g["why"]["grp:M:u3"] if r["rung"] == "read-by" and not r["empty"]]
    assert drivers and any(r["basis"] == drivers[0]["basis"] or r["target"] == drivers[0]["to"] for r in rungs)


def test_a_declared_module_homes_the_groups_its_chain_reaches(project):
    ad, atlas = project
    fdoc = features.empty("demo")
    f = features.new_feature("sensing", "Sensing")
    features.link(f, "dt", "dt:mon_a")
    fdoc["features"].append(f)
    features.save(ad, fdoc)
    rep = rebuild(ad, atlas)
    assert groupfile.find(groupfile.load(ad, "M"), "u3")["home"] is None
    chain = read_json(atlas / "chain.json")
    home = chain["homes"]["grp:M:u3"]
    assert (home["feature"], home["prov"]) == ("feat:sensing", "deterministic") and "dt:mon_a" in home["basis"]
    fdoc = features.load(ad)
    validate(fdoc, "features")
    assert not fdoc["features"][0]["modules"]
    mods = {l["id"]: l for l in chain["links"]["feat:sensing"]["modules"]}
    assert mods["code:fw:drivers"]["prov"] == "deterministic"
    assert "grp:M:j3" in rep["assign"]["unassigned"]
    assert features.warnings(fdoc)[0]["code"] == "feature-count"


def test_feature_draft_ingest_then_confirm(project, capsys):
    ad, atlas = project
    rebuild(ad, atlas)
    answer = {"product": "Demo sensor", "features": [
        {"id": "sensing", "name": "Sensing", "purpose": "Reads the monitor.", "kind": "product",
         "cites": [{"t": "doc", "doc": "prd@A", "p": 2}], "dt": ["dt:mon_a"], "requirements": ["req:R1"]},
        {"id": "mcu-core", "name": "MCU core", "kind": "commons", "cites": ["sch:M:1"]},
        {"id": "nocite", "name": "No cite"}],
        "homes": [{"group": "grp:M:u1", "home": "mcu-core"}, {"group": "grp:M:j3", "home": "mcu-core", "serves": ["sensing"],
                                                                 "basis": "the debug header"}]}
    p = ad / "answer.json"
    p.write_text(json.dumps(answer))
    records = ad / "docs" / "prd@A" / "records"
    records.mkdir(parents=True, exist_ok=True)
    (records / "requirement.jsonl").write_text(json.dumps({"kind": "requirement", "id": "prd@A:R1", "rid": "R1",
                                                           "text": "Read the monitor", "p": 2, "doc": "prd@A"}) + "\n")
    assert cli.main(["--atlas-dir", str(ad), "features", "ingest", str(p)]) == 1
    fdoc = features.load(ad)
    validate(fdoc, "features")
    s = features.find(fdoc, "sensing")
    assert (s["prov"], s["status"], s["requirements"][0]["prov"]) == ("llm-unverified", "proposed", "llm-unverified")
    assert features.find(fdoc, "nocite") is None
    M = groupfile.load(ad, "M")
    assert groupfile.find(M, "j3")["home"] == {"feature": "feat:mcu-core", "prov": "llm-unverified", "basis": "the debug header"}
    assert groupfile.find(M, "u1")["home"]["basis"] == "drafted by an LLM"
    assert cli.main(["--atlas-dir", str(ad), "declare-feature", "mcu-core", "--confirm"]) == 0
    M = groupfile.load(ad, "M")
    assert groupfile.find(M, "j3")["home"]["prov"] == "engineer-confirmed"
    assert groupfile.find(M, "j3")["serves"][0]["prov"] == "llm-unverified"
    assert features.find(features.load(ad), "mcu-core")["status"] == "confirmed"
    validate(groupfile.load(ad, "M"), "groups")
    rebuild(ad, atlas)
    M = groupfile.load(ad, "M")
    assert groupfile.find(M, "j3")["home"]["feature"] == "feat:mcu-core"


def test_declare_feature_new_link_and_rename(project, capsys):
    ad, _atlas = project
    run = lambda *a: cli.main(["--atlas-dir", str(ad), *a])
    assert run("declare-feature", "power-tree", "--new", "--kind", "commons", "--name", "Power tree") == 0
    assert run("declare-feature", "power-tree", "--link", "modules=code:zephyr:drivers/regulator") == 0
    assert run("declare-group", "M", "u2", "--home", "power-tree") == 0
    assert run("declare-feature", "power-tree", "--rename", "power") == 0
    fdoc = features.load(ad)
    f = features.find(fdoc, "power-tree")
    assert f["id"] == "feat:power" and f["aliases"] == ["feat:power-tree"] and f["modules"][0]["prov"] == "engineer-declared"
    assert groupfile.find(groupfile.load(ad, "M"), "u2")["home"]["feature"] == "feat:power"
    validate(fdoc, "features")
    assert features.confirm_cmd(f) is None


def test_declare_feature_records_the_engineers_words_and_a_reading(project, capsys):
    ad, _atlas = project
    run = lambda *a: cli.main(["--atlas-dir", str(ad), *a])
    said = 'the engineer, 2026-12-07: "closed loop, I guess"'
    reading = "reading (the session's, not the engineer's words): the loop that fills it also empties it"
    assert run("declare-feature", "pump", "--new", "--name", "Pump") == 0
    assert run("declare-feature", "pump", "--link", "modules=code:zephyr:drivers/regulator", "--basis", said,
               "--feature-basis", said, reading) == 0
    assert run("declare-feature", "pump", "--feature-basis", said) == 0
    fdoc = features.load(ad)
    f = features.find(fdoc, "pump")
    link = next(l for l in f["modules"] if l["id"] == "code:zephyr:drivers/regulator")
    assert link["prov"] == "engineer-declared" and link["basis"] == said
    assert f["basis"] == [said, reading]
    validate(fdoc, "features")
    assert run("declare-feature", "pump", "--basis", said) == 2
    assert "--basis names the source of the links this call makes" in capsys.readouterr().err


def test_features_worklist(project):
    ad, atlas = project
    rebuild(ad, atlas)
    wl = mapcli.features_worklist(ad, atlas)
    assert any(g["id"] == "grp:M:u3" and "dt:mon_a" in g["reaches"] for g in wl["groups"])
    assert wl["answer"]["homes"] and str(features.TOP_MIN) in wl["task"]


def test_groups_rules_runs_with_and_without_an_atlas(project, tmp_path, capsys):
    ad, atlas = project
    (atlas / "chain.json").unlink()
    assert cli.main(["--atlas-dir", str(ad), "groups", "rules"]) == 0
    assert (atlas / "chain.json").is_file()
    from pl1_board import copy_pl1
    bare = copy_pl1(tmp_path / "bare")
    assert cli.main(["--atlas-dir", str(bare), "groups", "rules"]) == 0
    validate(read_json(bare / "boards" / "main" / "groups.json"), "groups")
    validate(read_json(bare / "boards" / "main" / "roles.json"), "roles")


def _bind_fixture(identities: list[dict]):
    from types import SimpleNamespace
    from embarch_atlas.join import Board
    comps = {r: {"mpn": "ABC701XYZ", "pins": {}} for r in ("U1", "U2", "U3")}
    comps["U9"] = {"mpn": "QRS2201", "pins": {}}
    node = {"compats": [], "okay": True, "labels": [], "refs": [], "parent": "/"}
    dt = {"nodes": {"/i2c/mon@40": {**node, "compats": ["acme,abc701"], "labels": ["mon_in"]},
                    "/i2c/mon@41": {**node, "compats": ["acme,abc701"], "labels": ["mon_out"]},
                    "/spare-mon": {**node, "compats": ["acme,abc701"], "labels": ["mon_spare"]},
                    "/gauge": {**node, "compats": ["acme,qrs2201"], "labels": ["gauge0"]}},
          "drivers": {}, "drivers_not_built": {}}
    J = SimpleNamespace(dt=dt, boards={"M": Board("M", {"components": comps, "nets": {}})}, bindings={},
                        mcu_ports_of=lambda board, net: [])
    return J, {"pins": [], "i2c": {"identity": identities}}


def test_an_identified_part_takes_no_bind_by_compatible_and_a_repeated_part_takes_none():
    J, pins = _bind_fixture([{"part": "M:U1", "node": "/i2c/mon@40", "status": "identified"},
                             {"part": "M:U2", "node": "/i2c/mon@41", "status": "identified"}])
    binds = lambda g: {(l["from"], l["to"]) for l in features.chain(J, pins, None, "M", g, set()) if l["kind"] == "bind"}
    assert binds({"anchors": ["U1"], "ports": []}) == {("hw:M:U1", "dt:mon_in")}
    assert binds({"anchors": ["U2"], "ports": []}) == {("hw:M:U2", "dt:mon_out")}
    assert binds({"anchors": ["U3"], "ports": []}) == {("hw:M:U3", "dt:mon_spare")}
    assert binds({"anchors": ["U9"], "ports": []}) == {("hw:M:U9", "dt:gauge0")}
    J, pins = _bind_fixture([])
    assert binds({"anchors": ["U1"], "ports": []}) == set()
    assert binds({"anchors": ["U9"], "ports": []}) == {("hw:M:U9", "dt:gauge0")}


def test_a_net_on_an_mcu_pin_takes_no_second_pin_through_a_resistor():
    J, pins = _bind_fixture([])
    J.mcu_ports_of = lambda board, net: {"LAMP_EN": [("PC0", []), ("PC8", ["M:R4(10k)"])],
                                         "FAR": [("PA1", ["M:J1-2->S:J1-2", "S:R2(33)"]), ("PA2", ["M:R7(0)", "M:Q2(FET stage)"])]}.get(net, [])
    pin_links = lambda net: {l["to"] for l in features.chain(J, pins, None, "M", {"anchors": ["U9"], "ports": [{"net": net, "dir": "out"}]}, set())
                             if l["kind"] == "pin"}
    assert pin_links("LAMP_EN") == {"pin:PC0"}
    assert pin_links("FAR") == {"pin:PA1"}


def test_a_feature_driven_by_another_app_and_a_variant_reach_the_graph(project, capsys):
    ad, atlas = project
    rebuild(ad, atlas)
    answer = {"features": [
        {"id": "screen", "name": "Status screen", "kind": "product", "cites": [{"t": "doc", "doc": "prd@A", "p": 3}],
         "elsewhere": [{"target": "apps/bench_test", "board": "devkit_x1", "commit": "0123456789ab", "what": "the panel driver and its node",
                        "cites": [{"t": "code", "root": "fw", "path": "apps/bench_test/boards/devkit_x1.overlay", "line": 12}],
                        "basis": "found by reading the repository"},
                       {"target": "apps/no_cite"}]},
        {"id": "radio", "name": "Radio", "kind": "product", "cites": [{"t": "doc", "doc": "prd@A", "p": 4}]}]}
    p = ad / "answer.json"
    p.write_text(json.dumps(answer))
    cli.main(["--atlas-dir", str(ad), "features", "ingest", str(p)])
    assert "elsewhere needs a target and a code cite" in capsys.readouterr().out
    assert cli.main(["--atlas-dir", str(ad), "declare-feature", "radio", "--variant", "fitted on the long-range build only",
                     "--basis", "the engineer, in review", "--date", "2026-01-05"]) == 0
    fdoc = features.load(ad)
    validate(fdoc, "features")
    screen = features.find(fdoc, "screen")
    assert [(e["target"], e["board"], e["prov"]) for e in screen["elsewhere"]] == [("apps/bench_test", "devkit_x1", "llm-unverified")]
    assert features.find(fdoc, "radio")["variant"] == {"text": "fitted on the long-range build only", "prov": "engineer-declared",
                                                      "basis": "the engineer, in review", "confirmed": "2026-01-05"}
    run_join(ad, atlas)
    g = read_json(atlas / "graph.json")
    validate(g, "graph")
    gf = {f["id"]: f for f in g["features"]}
    assert gf["feat:screen"]["elsewhere"][0]["target"] == "apps/bench_test"
    assert gf["feat:radio"]["variant"]["text"] == "fitted on the long-range build only"
