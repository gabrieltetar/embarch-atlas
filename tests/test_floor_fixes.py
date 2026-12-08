from __future__ import annotations

from pathlib import Path

from embarch_atlas import floorplan, mapq
from embarch_atlas.common import read_json, write_json

import pl1_fw
from test_confirmation import run
from test_floorplan import BOARD, assert_layout_holds, make_atlas, run_graph, schema_errors


def prints(g: dict) -> dict[str, dict]:
    return {f["id"]: f for f in g["map"]["footprints"]}


def test_no_tile_is_taller_or_wider_than_its_content(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    g = pl1_fw.build(ad, atlas)
    assert not schema_errors(g)
    assert_layout_holds(g)
    fp = prints(g)
    for f in fp.values():
        if f["kind"] != "feature":
            continue
        kids = [c for c in fp.values() if c["parent"] == f["id"]]
        if not kids:
            continue
        bottom = max(c["y"] + c["h"] for c in kids) - f["y"]
        right = max(c["x"] + c["w"] for c in kids) - f["x"]
        assert f["h"] <= max(bottom + floorplan.FEATURE_PAD, floorplan.FEATURE_MIN_H) + floorplan.PITCH_SLACK, f["id"]
        assert f["w"] <= max(right + floorplan.FEATURE_PAD, floorplan.FEATURE_MIN_W_MAX) + floorplan.PITCH_SLACK, f["id"]


def test_peripheral_blocks_sit_in_the_tile_of_their_feature(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    g = pl1_fw.build(ad, atlas)
    fp = prints(g)
    assert fp["periph:RADIO"]["parent"] == "feat:ble-link" and fp["periph:RADIO"]["kind"] == "periph"
    assert fp["periph:SPI1"]["parent"] == "feat:log-storage" and fp["periph:SPI1"]["of"] == "periph:SPI1"
    assert fp["periph:ADC1"]["parent"] == "feat:mcu-core"
    assert fp["periph:RCC"]["parent"] == "feat:mcu-core" and "periph:IWDG" not in fp
    assert fp["map:idle"]["parent"] == "feat:mcu-core" and "periph:IWDG" in fp["map:idle"]["members"]
    tops = [f for f in g["features"] if not f["parent"]]
    for f in tops:
        fam = {f["id"], *f["children"]}
        has = any(gr["home"] and gr["home"]["feature"] in fam for gr in g["groups"]) or any(
            x["parent"] in fam for x in fp.values() if x["kind"] in ("periph", "periph-ref"))
        assert has, f["id"]


def add_feature(ad: Path, slug: str, **links: str) -> None:
    assert run(ad, "declare-feature", slug, "--new", "--name", slug.replace("-", " ").capitalize()) == 0
    for kind, target in links.items():
        assert run(ad, "declare-feature", slug, "--link", f"{kind}={target}") == 0


def test_a_feature_with_no_hardware_is_a_card_and_one_on_shared_peripherals_gets_a_reference(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    add_feature(ad, "fw-update", modules="code:fw:apps/pl1/src/ble_svc.c")
    add_feature(ad, "battery-gauge", dt="dt:vbat")
    g = pl1_fw.build(ad, atlas)
    capsys.readouterr()
    assert not schema_errors(g)
    fp = prints(g)
    card = fp["feat:fw-update"]
    assert card["card"] is True and [x["kind"] for x in fp.values() if x["parent"] == "feat:fw-update"] == ["strip"]
    head = card["head"]
    assert card["h"] <= head + floorplan.strip_h(head) + 2 * floorplan.FEATURE_PAD + floorplan.CARD_BODY
    ref = fp["ref:battery-gauge:ADC1"]
    assert ref["kind"] == "periph-ref" and ref["of"] == "periph:ADC1" and ref["parent"] == "feat:battery-gauge"
    assert fp["feat:battery-gauge"]["card"] is False


def test_the_drawer_splits_its_strips_and_an_empty_strip_is_a_chip(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    g = pl1_fw.build(ad, atlas)
    fp = prints(g)
    assert fp["map:no-home"]["chip"] is True and fp["map:no-home"]["h"] == floorplan.CHIP_H
    assert not fp["map:unassigned"].get("chip")
    M = mapq.MapData(ad, atlas)
    _src, text = mapq.feature_answer(M, None)
    assert f"used by no feature ({g['counts']['unassigned']})" in text
    assert f"no home, serves features ({g['counts']['no_home']})" in text
    assert f"parts in no group: {g['counts']['not_grouped']}" in text
    for gid in ("grp:main:d4", "grp:main:j5", "grp:main:swd"):
        run(ad, "declare-group", BOARD, gid.rsplit(":", 1)[1], "--home", "debug")
    g = pl1_fw.build(ad, atlas)
    fp = prints(g)
    strips = [f for f in fp.values() if f["parent"] is None and f["id"].startswith("map:") and not f["id"].startswith("map:not-grouped")]
    assert strips and all(f.get("chip") and f["h"] == floorplan.CHIP_H for f in strips)
    assert g["map"]["drawer"]["h"] <= max(floorplan.CHIP_H, fp[f"map:not-grouped:{BOARD}"]["h"])


def test_a_non_current_atlas_reads_the_layout_and_does_not_write_it(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    run_graph(ad, atlas)
    before = (ad / floorplan.LAYOUT_FILE).read_bytes()
    other = ad / "atlases" / "pl1@ffffffffffff"
    other.mkdir()
    write_json(ad / "current.json", {"commit": "f" * 40, "matches": [{"atlas": other.name}]})
    edit = read_json(ad / "boards" / BOARD / "groups.json")
    edit["groups"] = [x for x in edit["groups"] if x["id"] != "grp:main:d4"]
    write_json(ad / "boards" / BOARD / "groups.json", edit)
    g = run_graph(ad, atlas)
    assert not schema_errors(g)
    assert (ad / floorplan.LAYOUT_FILE).read_bytes() == before


def test_a_layout_of_the_first_engine_is_laid_afresh_once(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    run_graph(ad, atlas)
    kept = read_json(ad / floorplan.LAYOUT_FILE)
    kept["engine"] = 1
    write_json(ad / floorplan.LAYOUT_FILE, kept)
    assert run_graph(ad, atlas)["map"]["moved"]["mode"] == "all"
    assert run_graph(ad, atlas)["map"]["moved"]["mode"] == "none"
