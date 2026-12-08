from __future__ import annotations

from pathlib import Path

from embarch_atlas import features, planedata
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_image
import pl1_variants
from test_contract_v4 import errors


def built(tmp: Path, edit_features=None, flow: bool = True, story_edit=None) -> tuple[Path, Path, dict]:
    ad, atlas = pl1_fw.make(tmp)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad, story_edit)
    if edit_features:
        fdoc = features.load(ad)
        edit_features(fdoc)
        features.save(ad, fdoc)
    if flow:
        write_json(atlas / "flow.json", read_json(pl1_image.FW / "flow.json"))
    g = pl1_fw.build(ad, atlas)
    return ad, atlas, g


def fps(g: dict) -> dict[str, dict]:
    return {f["id"]: f for f in g["map"]["footprints"]}


def test_a_shared_peripheral_sits_at_the_origin_with_a_stand_in_in_every_feature_that_uses_it(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    fp = fps(g)
    origin = g["map"]["origin"]["tile"]
    assert fp["periph:ADC1"]["parent"] == origin
    users = sorted(f["id"] for f in g["features"] if not f["parent"] and any(p["id"] == "periph:ADC1" and p["scope"] == "shared"
                                                                              for p in f.get("peripherals") or []) and f["id"] != origin)
    refs = sorted(f["parent"] for f in fp.values() if f["kind"] == "periph-ref" and f["of"] == "periph:ADC1")
    assert len(users) >= 2 and refs == users


def test_a_block_shows_its_node_label_and_class_and_keeps_the_vendor_name_for_lookups(tmp_path):
    nodes = {"/soc/peripheral@50000000/i2c@c7000": {"labels": ["i2c21"]}}
    assert planedata.block_name("GLOBAL_UARTE21_S", "/soc/peripheral@50000000/i2c@c7000", nodes) == ("i2c21 · I2C", "UARTE21")
    assert planedata.block_name("TIMER2", None, nodes) == ("TIMER2", "TIMER2")
    _ad, _atlas, g = built(tmp_path)
    adc = fps(g)["periph:ADC1"]
    assert adc["name"] == "adc1 · ADC" and adc["vendor"] == "ADC1"
    assert errors(g) == []


def test_pins_and_nodes_sit_in_the_member_footprint_that_claims_them(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    blocks = g["map"]["blocks"]["bind"]
    assert "pin:PA0" in blocks["periph:ADC1"]["items"] and "pin:PA5" in blocks["periph:SPI1"]["items"]
    assert "pin:PB2" in blocks["periph:GPIOB"]["items"]
    assert blocks["periph:ADC1"]["count"].startswith("4 pins")
    fp = fps(g)
    for addr, p in g["map"]["pos"]["bind"].items():
        holder = fp[p["in"]]
        assert holder["kind"] in ("group", "periph") and p["x"] + p["w"] <= holder["w"] and p["y"] + p["h"] <= holder["h"], addr


def test_req_pl_006_is_no_code_and_a_requirement_whose_handler_calls_nothing_is_never_traced(tmp_path):
    def claims(fdoc: dict) -> None:
        ble = features.find(fdoc, "feat:ble-link")
        ble["activities"] = [{"id": "act:log-fetch", "name": "Fetch the log", "purpose": None, "requirements": ["req:PL-003"],
                              "prov": "engineer-confirmed", "basis": "engineer", "cite": None}]
        ph = features.find(fdoc, "feat:ph-measurement")
        ph["activities"] = [{"id": "act:ph-sample", "name": "Sample pH", "purpose": None, "requirements": ["req:PL-001"],
                             "prov": "engineer-confirmed", "basis": "engineer", "cite": None}]
    _ad, _atlas, g = built(tmp_path, claims)
    cover = {e["id"]: e["covered"] for e in g["entities"] if e["kind"] == "req"}
    assert cover["req:PL-006"]["code"] == "no-code" and cover["req:PL-006"]["circuit"]
    assert cover["req:PL-003"]["code"] == "no-code"
    assert cover["req:PL-001"]["code"] == "traced" and cover["req:PL-001"]["by"] == "act:ph-sample"
    assert cover["req:PL-002"]["code"] in ("linked", "no-code") and cover["req:PL-002"]["code"] != "traced"


def test_settings_land_by_rules_1_and_2_and_the_rest_are_a_count():
    feats = [{"id": "feat:a", "modules": [{"id": "code:fw:drivers/probe"}]}, {"id": "feat:b", "modules": [{"id": "code:fw:drivers/pump"}]},
             {"id": "feat:c", "modules": [{"id": "code:fw:lib/shared"}]}, {"id": "feat:d", "modules": [{"id": "code:fw:lib/shared"}]}]
    kc = {"symbols": {"PROBE": {"at": ["fw:drivers/probe/Kconfig:1"], "v": "y", "asg": [["fw:app/prj.conf", 1, "y"]]},
                      "PROBE_RATE_MS": {"at": ["fw:app/Kconfig:9"], "v": "100", "t": "int", "dep": "PROBE && GPIO"},
                      "PUMP_GAIN": {"at": ["fw:drivers/pump/Kconfig:2"], "v": "3", "t": "int"},
                      "SHARED_BUF": {"at": ["fw:lib/shared/Kconfig:1"], "v": "y"},
                      "LOG": {"at": ["zephyr:subsys/logging/Kconfig:1"], "v": "y", "asg": [["fw:app/prj.conf", 2, "y"]]},
                      "UNSET": {"at": ["zephyr:kernel/Kconfig:3"], "v": "n"}}}
    rows, rest = planedata.settings(kc, feats, {})
    by = {r["id"]: r for r in rows}
    assert by["cfg:PROBE"]["feature"] == "feat:a" and by["cfg:PROBE"]["rule"].startswith("rule 1")
    assert by["cfg:PROBE_RATE_MS"]["feature"] == "feat:a" and by["cfg:PROBE_RATE_MS"]["rule"].startswith("rule 2")
    assert by["cfg:PROBE_RATE_MS"]["value"] == 100 and by["cfg:PUMP_GAIN"]["feature"] == "feat:b"
    assert by["cfg:SHARED_BUF"]["feature"] is None
    assert "cfg:LOG" not in by and "cfg:UNSET" not in by and rest == 1


def test_an_external_of_a_feature_is_an_outside_tile_on_its_zone_face_and_stays_put(tmp_path):
    def ext(fdoc: dict) -> None:
        features.link(features.find(fdoc, "feat:debug"), "externals", "ext:bench-pc", basis="the debug probe's host")
    ad, atlas, g = built(tmp_path, ext)
    fp = fps(g)
    out = fp["ext:bench-pc"]
    assert out["kind"] == "outside" and out["outside"]["role"] == "external" and out["outside"]["feature"] == "feat:debug"
    assert out["outside"]["face"] == "s"
    tops = [f for f in fp.values() if f["parent"] is None and f["kind"] == "feature"]
    assert out["y"] >= max(f["y"] + f["h"] for f in tops) - 0.5
    assert out["x"] >= 0 and out["x"] + out["w"] <= g["map"]["w"] + 0.5 and out["y"] + out["h"] <= g["map"]["h"] + 0.5
    again = pl1_fw.build(ad, atlas)
    assert fps(again)["ext:bench-pc"] == out


def test_interface_items_and_modes_are_served(tmp_path):
    def mode(story: dict) -> None:
        story["modes"] = [{"id": "mode:logging", "name": "Logging", "requirements": ["req:PL-001"], "state": None,
                           "prov": "llm-unverified", "status": "proposed", "basis": "PRD 3.1", "cite": None}]
    _ad, _atlas, g = built(tmp_path, story_edit=mode)
    assert [i["id"] for i in g["ifc"]] == ["ifc:gatt:pl1_log_svc"] and g["ifc"][0]["own"] and g["ifc"][0]["handlers"] == ["log_fetch"]
    assert g["modes"] == [{"id": "mode:logging", "name": "Logging", "feature": None, "prov": "llm-unverified", "status": "proposed",
                           "state": None, "cite": None, "requirements": ["req:PL-001"]}]


def test_a_rebuild_writes_no_product_file(tmp_path):
    ad, atlas, _g = built(tmp_path)
    before = pl1_fw.root_bytes(ad)
    pl1_fw.build(ad, atlas)
    assert pl1_fw.root_bytes(ad) == before


def test_a_block_name_on_the_map_is_capped_at_24_characters_and_the_whole_name_is_kept():
    nodes = {"/soc/interrupt-controller@e000e100": {"labels": ["cpuapp_nvic"]}, "/soc/x@1": {"labels": ["a" * 30]}}
    assert planedata.block_name("NVIC", "/soc/interrupt-controller@e000e100", nodes) == ("cpuapp_nvic", "NVIC")
    assert planedata.block_full_name("NVIC", "/soc/interrupt-controller@e000e100", nodes) == "cpuapp_nvic · INTERRUPT CONTROLLER"
    short, _v = planedata.block_name("X", "/soc/x@1", nodes)
    assert len(short) == 24 and short.endswith("…")
    assert planedata.short_block_name("i2c21 · I2C") == "i2c21 · I2C"
