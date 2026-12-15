from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from embarch_atlas import cli, common, pinnames, smartpdf as sp
from test_smartpdf import add_popups, anchor, outline, visible

COLUMNS = (100, 112, 124, 136)
TOP = {"B1": "PB3", "B2": "PB4", "B3": "VDD", "B4": "PB5"}
BOTTOM = {"F1": "PA7", "F2": "PA8", "F3": "PA9", "F4": "PC1"}
ANCHOR_FS = 4.0
TOP_ANCHOR_END = 90.0
BOTTOM_ANCHOR_END = 230.0
NAME_GAP = 3.5
NAME_OVERLAP = 2.5
NAME_OFFSET = 1.5
NUMBER_OFFSET = 3.0


def rotated(page, x: float, y: float, word: str, **kw) -> None:
    page.insert_text((x, y), word, fontname=kw.pop("fontname", "helv"), fontsize=ANCHOR_FS, rotate=90, **kw)


def length(word: str, font: str = "helv") -> float:
    return pymupdf.get_text_length(word, fontname=font, fontsize=ANCHOR_FS)


def build_bga_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=300)
    for x, (top, tname), (bottom, bname) in zip(COLUMNS, TOP.items(), BOTTOM.items()):
        rotated(page, x, TOP_ANCHOR_END, sp.pin_token("U3", top), fontname="cour", render_mode=3)
        rotated(page, x - NUMBER_OFFSET, TOP_ANCHOR_END - 5, top)
        rotated(page, x + NAME_OFFSET, TOP_ANCHOR_END + NAME_GAP + length(tname), tname)
        token = sp.pin_token("U3", bottom)
        rotated(page, x, BOTTOM_ANCHOR_END, token, fontname="cour", render_mode=3)
        rotated(page, x - NUMBER_OFFSET, BOTTOM_ANCHOR_END - 5, bottom)
        rotated(page, x + NAME_OFFSET, BOTTOM_ANCHOR_END - length(token, "cour") + NAME_OVERLAP, bname)
    anchor(page, 110, 60, "COU3")
    visible(page, 110, 60, "U3")
    add_popups(doc, page, [((90, 65, 145, 235), {"Comment": "BGA-MCU-X", "Manufacturer Part Number 1": "BGA-MCU-X8",
                                                  "Component Kind": "Standard"})])
    pins = [f"U3-{b}" for b in (*TOP, *BOTTOM)]
    doc.set_toc(outline({"Mcu": {"page": 1, "components": {"U3": pins},
                                 "nets": {f"N_{p[3:]}": {"pins": [p]} for p in pins}}}))
    doc.save(path)
    doc.close()
    return path


@pytest.fixture()
def bga(tmp_path) -> Path:
    return build_bga_pdf(tmp_path / "bga.pdf")


def names(nl: dict) -> dict[str, tuple]:
    return {p: (v["name"], v.get("name_source")) for p, v in nl["components"]["U3"]["pins"].items()}


def test_a_bottom_ball_takes_its_own_name_not_the_top_balls_number(bga):
    nl, _ = sp.parse(bga, "T", "bga.pdf", geometry=False)
    got = names(nl)
    assert {b: got[b][0] for b in TOP} == TOP
    assert {b: got[b] for b in BOTTOM} == {b: (n, sp.TEXT_LAYER) for b, n in BOTTOM.items()}
    assert not set(n for n, _ in got.values()) & set(nl["components"]["U3"]["pins"])
    assert nl["counts"]["pins_named_from_text_layer"] == len(BOTTOM)


def test_the_recovery_reads_only_the_pads_own_half_and_never_a_ball_number():
    box = (98.0, 213.0, 101.0, 230.0)
    words = [(95.0, 75.0, 98.0, 85.0, "B1", None, (0.0, -1.0)),
             (95.0, 220.0, 98.0, 225.0, "F1", None, (0.0, -1.0)),
             (97.5, 205.0, 101.5, 215.0, "PA7", None, (0.0, -1.0)),
             (97.5, 93.0, 101.5, 101.0, "PB3", None, (0.0, -1.0))]
    region = (90.0, 65.0, 145.0, 235.0)
    assert sp.recover_pad_names([("F1", box)], words, region, {"B1"}) == ({"F1": "PA7"}, {})
    got, why = sp.recover_pad_names([("F1", box)], words[:2], region, {"B1"})
    assert got == {} and why["F1"].startswith("no word in its column")


def test_an_engineer_declared_name_corrects_a_printed_one_and_is_undone_by_removing_it(bga, tmp_path, capsys):
    adir = tmp_path / "atlas"
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(bga), "--board", "T"]) == 0
    with pytest.raises(ValueError, match="already named 'VDD'.*only an engineer-declared name corrects"):
        pinnames.declare(adir, "T", "U3", "B3", "VDDIO")
    e = pinnames.declare(adir, "T", "U3", "B3", "VDDIO", prov="engineer-declared", note="the symbol's library is wrong")
    assert e["prov"] == "engineer-declared"
    pin = common.read_json(adir / "boards" / "T" / "netlist.json")["components"]["U3"]["pins"]["B3"]
    assert (pin["name"], pin["name_source"]) == ("VDDIO", "overlay:engineer-declared")
    assert pin["replaced"] == {"name": "VDD", "name_source": "pdf-text"}
    e = pinnames.declare(adir, "T", "U3", "F2", "PA10", prov="engineer-declared")
    pin = common.read_json(adir / "boards" / "T" / "netlist.json")["components"]["U3"]["pins"]["F2"]
    assert pin["replaced"] == {"name": "PA8", "name_source": sp.TEXT_LAYER}
    with pytest.raises(ValueError, match="already named 'PA8'"):
        pinnames.declare(adir, "T", "U3", "F2", "PA11", prov="llm-unverified")
    assert "U3-B3/VDDIO" in (adir / "boards" / "T" / "nets.md").read_text()
    capsys.readouterr()
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(bga), "--board", "T"]) == 0
    nl = common.read_json(adir / "boards" / "T" / "netlist.json")
    assert names(nl)["B3"] == ("VDDIO", "overlay:engineer-declared") and nl["counts"]["pins_named_from_overlay"] == 2
    pinnames.apply(nl, {})
    assert names(nl)["B3"] == ("VDD", "pdf-text") and names(nl)["F2"] == ("PA8", sp.TEXT_LAYER)
    assert "replaced" not in nl["components"]["U3"]["pins"]["B3"]
