from __future__ import annotations

from pathlib import Path

import pytest

from embarch_atlas import card, mapcheck, placement
from embarch_atlas.common import read_json

import pl1_cards

CSV = Path(__file__).resolve().parent / "fixtures" / "pl1" / "placement" / "pl1-main-pnp.csv"


def test_a_centroid_export_gives_each_part_its_side_and_place():
    parts, warn = placement.parse(CSV.read_text())
    assert parts["TP1"] == {"side": "bottom", "x_mm": 12.0, "y_mm": 8.0, "rot": 0.0}
    assert parts["C2"]["side"] == "top" and parts["U3"]["rot"] == 180.0 and not warn


def test_kicad_pos_and_mils_are_read():
    pos = "### Footprint positions\n## Unit = mm, Angle = deg.\n# Ref Val Package PosX PosY Rot Side\nTP1 TP TP100 12.0 -8.0 0.0 bottom\nC2 100n C0402 12.2 -8.1 90.0 top\n"
    parts, _w = placement.parse(pos)
    assert parts["TP1"]["side"] == "bottom" and parts["C2"]["y_mm"] == -8.1
    mils = "Designator,Layer,Mid X (mil),Mid Y (mil),Rotation\nTP1,B,1000,500,0\n"
    parts, _w = placement.parse(mils)
    assert parts["TP1"] == {"side": "bottom", "x_mm": 25.4, "y_mm": 12.7, "rot": 0.0}
    with pytest.raises(ValueError):
        placement.parse("just,some,text\n1,2,3\n")


def test_the_card_says_the_side_and_the_physical_neighbours(tmp_path):
    ad, atlas = pl1_cards.card_atlas(tmp_path)
    doc = placement.ingest(ad, "main", CSV)
    assert doc["not_in_netlist"] == ["FID1"] and "TP2" in doc["not_placed"]
    c = card.build(ad, atlas, "hw:main:TP1")
    pl = c["probe"]["placement"]
    assert pl["side"] == "bottom" and [n["part"] for n in pl["nearby"]] == ["hw:main:R1", "hw:main:C1", "hw:main:U3"]
    assert pl["nearby"][0]["mm"] == 1.1
    text = card.render(c)
    assert "Side: bottom; nearby on the board, same side: R1 (1.1 mm), C1 (1.6 mm), U3 (3.0 mm)" in text
    assert "board-inset" in c["svg_view"]["tokens"] and ">bottom</text>" in c["svg"]
    assert card.build(ad, atlas, "hw:main:TP2")["probe"]["placement"]["note"] == "TP2 is not in the placement file"


def test_a_designator_in_one_file_only_is_an_info_finding(tmp_path):
    ad, atlas = pl1_cards.card_atlas(tmp_path)
    placement.ingest(ad, "main", CSV)
    out = mapcheck.run(ad, atlas)
    f = next(x for x in out["findings"] if x["class"] == "placement-netlist-differ")
    assert f["severity"] == "info" and "FID1" in f["evidence"][0] and "in the netlist, not in pl1-main-pnp.csv: ANT1" in f["evidence"][1]


def test_atlas_toml_names_the_file_and_an_unchanged_file_is_not_read_again(tmp_path):
    ad, atlas = pl1_cards.card_atlas(tmp_path)
    src = ad.parents[1] / "embarch" / "hardware"
    src.mkdir(parents=True, exist_ok=True)
    (src / "main-pnp.csv").write_text(CSV.read_text())
    (ad / "atlas.toml").write_text('[project]\nsources = "embarch/hardware"\n\n[[boards]]\nlabel = "main"\npdf = "main.pdf"\nplacement = "main-pnp.csv"\n')
    assert [d["board"] for d in placement.refresh(ad, log=lambda *a: None)] == ["main"]
    assert read_json(ad / "boards" / "main" / "placement.json")["parts"]["TP1"]["side"] == "bottom"
    assert placement.refresh(ad, log=lambda *a: None) == []
