from __future__ import annotations

from pathlib import Path

from test_eerules import found, project

RULE = "schematic-note-vs-fitted"


def schematic(ad: Path, notes: list[tuple[int, tuple[float, float], str]]) -> None:
    import pymupdf
    src = ad.parent / "hardware"
    src.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=1200, height=800)
    for page, at, text in notes:
        doc[page - 1].insert_text(at, text, fontsize=8)
    doc.save(src / "pl1-main-schematic.pdf")
    (ad / "atlas.toml").write_text('[project]\nsources = "embarch/hardware"\n')


def test_an_led_current_note_beside_its_resistor_that_disagrees_warns(tmp_path):
    ad, atlas = project(tmp_path)
    schematic(ad, [(2, (775, 140), "(3.3 - 2) / 470 = 2.8mA")])
    rows = found(ad, atlas, RULE)
    assert [(v["subject"], v["severity"]) for v in rows] == [(["hw:main:R25"], "warning")]
    assert rows[0]["values"] == {"note_ohms": 470.0, "fitted_ohms": 1000.0, "note_ma": 2.8, "fitted_ma": 1.3}


def test_a_note_that_agrees_or_sits_far_from_any_led_resistor_raises_nothing(tmp_path):
    ad, atlas = project(tmp_path)
    schematic(ad, [(2, (775, 140), "(3.3 - 2) / 1k = 1.3mA"), (2, (100, 700), "(3.3 - 2) / 60 = 5mA")])
    assert found(ad, atlas, RULE) == []


def test_a_note_that_names_its_resistor_is_compared_wherever_it_sits(tmp_path):
    ad, atlas = project(tmp_path)
    schematic(ad, [(1, (50, 50), "R8 = 4.7k for a 213 mA charge current")])
    rows = found(ad, atlas, RULE)
    assert [(v["subject"], v["values"]["note_ohms"], v["values"]["fitted_ohms"]) for v in rows] == [(["hw:main:R8"], 4700.0, 2000.0)]
