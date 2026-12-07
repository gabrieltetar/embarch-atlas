from __future__ import annotations

from pathlib import Path

import jsonschema

import pl1_fw
import pl1_hardware
from embarch_atlas import configs, graph4, join
from embarch_atlas.common import read_json, write_json
from test_configviol import PAD_KEY, pad, rw
from test_eerules import NL

REPO = Path(__file__).resolve().parents[1]
QUIET = dict(log=lambda *a: None)
HW_PREFIX = ("hw:", "pad:", "pin:", "net:", "grp:", "feat:")


def errors(g: dict) -> list[str]:
    v = jsonschema.Draft202012Validator(read_json(REPO / "schemas" / "graph.schema.json"))
    return [f"{list(e.absolute_path)[:6]}: {e.message[:160]}" for e in v.iter_errors(g)][:10]


def declared(tmp_path: Path) -> tuple[Path, Path]:
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    pl1_hardware.install(ad)
    nl = read_json(ad.joinpath(*NL))
    pad(nl)
    write_json(ad.joinpath(*NL), nl)
    doc = read_json(ad / "boards" / "main" / "reworks.json")
    doc["reworks"].append(rw(nl, "pads", [{"op": "dnp", "ref": "J9", "expect": {"dni": False}}]))
    write_json(ad / "boards" / "main" / "reworks.json", doc)
    (ad / "atlas.toml").write_text('[[targets]]\nname = "pl1"\nhardware = "main@A+chg-100ma+led-dim+pads"\n')
    join.run(ad, atlas, **QUIET)
    return ad, atlas


def test_an_atlas_with_no_configuration_draws_schema_4_with_its_panel(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    join.run(ad, atlas, **QUIET)
    g, v = read_json(atlas / "graph.json"), read_json(atlas / "violations.json")
    assert g["schema"] == 4 and g["build_kind"] == "bring-up" and "hardware" not in g
    assert not errors(g)
    assert g["violations"]["counts"] == v["counts"]
    assert sum(x["n"] for x in g["violations"]["groups"]) == v["counts"]["error"] + v["counts"]["warning"] + v["counts"]["info"]
    assert {x["id"] for x in g["map"]["lenses"]} >= {"violations", "firmware-coverage", "fixed"}
    assert {r["id"] for r in g["rules"]} == {x["rule"] for x in v["violations"]}


def test_every_hardware_violation_resolves_to_something_drawn(tmp_path):
    _ad, atlas = declared(tmp_path)
    g = read_json(atlas / "graph.json")
    seen = graph4.drawn(g)
    for v in g["violations"]["rows"]:
        if any(s.startswith(HW_PREFIX) for s in v["subject"]):
            assert v["focus"].split("focus=", 1)[1] in seen, (v["key"], v["focus"])


def test_the_primary_marks_the_fixed_row_and_serves_the_configuration_bar(tmp_path):
    _ad, atlas = declared(tmp_path)
    g = read_json(atlas / "graph.json")
    assert not errors(g)
    fixed = [r for r in g["violations"]["rows"] if r["state"] == "fixed"]
    assert [r["key"] for r in fixed] == [PAD_KEY] and g["violations"]["folds"]["fixed"] == [fixed[0]["id"]]
    assert g["violations"]["counts"]["fixed"] == 1
    holder = [f for f in g["map"]["footprints"] if (f.get("viol") or {}).get("fixed")]
    assert holder and all(f["viol"]["fixed"] == 1 for f in holder)
    lenses = {x["id"]: x for x in g["map"]["lenses"]}
    assert lenses["fixed"]["marks"] == ["hw:main:J9"] and lenses["reworks"]["on"] is True
    hwbar = g["hardware"]
    assert hwbar["current"]["primary"] is True and hwbar["current"]["expr"] == "main@A+chg-100ma+led-dim+pads"
    on = {r["id"]: r["on"] for r in hwbar["reworks"]}
    assert on == {"rw:main:chg-100ma": True, "rw:main:temp-adc": False, "rw:main:led-dim": True, "rw:main:pads": True}
    pads = next(r for r in hwbar["reworks"] if r["id"] == "rw:main:pads")
    assert pads["fixes"] == [PAD_KEY] and pads["ops"] == [{"text": "do not fit J9"}]
    files = {c["expr"]: c["file"] for c in hwbar["configs"]}
    idx = read_json(atlas / "config" / "index.json")
    assert all(files[c["expr"]] == f"{c['dir']}/overlay.json" for c in idx["configs"])
    marks = {m["id"]: m for m in g["map"]["marks"]}
    assert marks["rw:main:chg-100ma#0"]["kind"] == "value" and marks["rw:main:chg-100ma#0"]["state"] == "on"
    assert marks["rw:main:temp-adc#1"]["kind"] == "wire" and marks["rw:main:temp-adc#1"]["state"] == "off"
    assert len(marks["rw:main:temp-adc#1"]["pts"]) == 2
    assert marks["rw:main:chg-100ma#0"]["pts"] and marks["rw:main:chg-100ma#0"]["at"] == "hw:main:R8"


def test_each_configuration_draws_its_own_panel_and_bar(tmp_path):
    _ad, atlas = declared(tmp_path)
    off, _v = configs.config_graph(atlas, "main@A+chg-100ma+led-dim")
    assert not errors(off)
    row = next(r for r in off["violations"]["rows"] if r["key"] == PAD_KEY)
    assert row["state"] == "open" and row["fix"] == ["rw:main:pads"]
    assert off["hardware"]["current"]["built_for"] == "main@A+chg-100ma+led-dim+pads"
    assert {r["id"]: r["on"] for r in off["hardware"]["reworks"]}["rw:main:pads"] is False
    base, _v = configs.config_graph(atlas, "main@A")
    assert not any(r["on"] for r in base["hardware"]["reworks"])
    assert all(m["state"] == "off" for m in base["map"]["marks"])
