"""The notes of a schematic's sheets, read by script. Every sheet here is drawn by the test."""
from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from embarch_atlas import sheetnotes
from test_smartpdf import anchor, visible

BLUE = (0, 0, 1)


def put(page, x: float, y: float, *lines: str, size: float = 6.5, step: float = 7.2, **kw) -> None:
    for i, t in enumerate(lines):
        visible(page, x, y + i * step, t, size, **kw)


def frame(page, title: str) -> None:
    put(page, 500, 380, "17 HARBOUR ROAD KELP TOWN", size=6)
    put(page, 500, 390, title, size=8)


def chip(ref: str, page: int, pads: int = 8) -> dict:
    return {"mpn": "QX7781", "value": None, "pages": [page], "parts": [ref], "pins": {str(n): {"name": f"IN{n}", "net": "V_KELP"} for n in range(1, pads + 1)}}


@pytest.fixture
def sheets(tmp_path) -> tuple[Path, dict, list, dict]:
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=600, height=400)
    one, two, three = doc[0], doc[1], doc[2]
    for p, title in ((one, "Kelp Pump Drive Sheet"), (two, "Tide Sensor Front Sheet"), (three, "Harbour Mains Input Sheet")):
        frame(p, title)
    put(one, 100, 60, "The pump is limited to about 3.1 A by the", "resistor on the LIM pin.")
    put(one, 100, 82, "Switching frequency is 600 kHz.")
    put(one, 240, 60, "Tie nPUMP_EN low for bench use")            # level with the first note, a column further
    put(one, 100, 150, "R4", size=4, color=BLUE)
    put(one, 100, 156, "Fit only on the 24 V build.")
    put(one, 100, 200, "22UF 16V 10%")
    put(one, 100, 220, "RES THICK FILM 10K")
    put(one, 100, 240, "2 of 3")
    anchor(one, 100, 260, "PIU10 is hidden text of the tool")
    put(two, 40, 40, "Probe cable is two metres long")
    logo, table = (pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, n, n), False) for n in (20, 21))
    logo.clear_with(9), table.clear_with(99)
    one.insert_image((520, 300, 590, 370), pixmap=logo)
    xref = one.get_images()[0][0]
    for p in (two, three):
        p.insert_image((520, 300, 590, 370), xref=xref)
    two.insert_image((200, 200, 400, 350), pixmap=table)
    path = tmp_path / "kelp.pdf"
    doc.save(path)
    nl = {"board": "Top", "source": {"file": "kelp.pdf", "sha256": "0" * 64}, "nets": {"nPUMP_EN": {}, "V_KELP": {}},
          "components": {"U1": chip("U1", 1), "U2": chip("U2", 1), "U3": chip("U3", 2),
                         "R4": {"mpn": None, "value": "0R", "pages": [1], "pins": {"1": {}, "2": {}}}}}
    pins = {"U1-1": {"part": "U1", "at": [120, 110]}, "U1-2": {"part": "U1", "at": [160, 140]}, "U2-1": {"part": "U2", "at": [300, 40]}, "U2-2": {"part": "U2", "at": [340, 70]}}
    return path, nl, [{"ref": "R4", "description": "RES THICK FILM 10K"}], {"pages": {"1": {"pins": pins}}}


def texts(doc: dict, page: int) -> dict[str, dict]:
    return {n["text"]: n for n in doc["pages"][str(page)]["notes"]}


def test_every_sheet_is_read_and_a_note_is_kept_as_printed(sheets):
    doc = sheetnotes.read(*sheets)
    assert list(doc["pages"]) == ["1", "2", "3"]
    assert set(texts(doc, 1)) == {"The pump is limited to about 3.1 A by the resistor on the LIM pin.", "Switching frequency is 600 kHz.",
                                  "Tie nPUMP_EN low for bench use", "Fit only on the 24 V build."}
    assert set(texts(doc, 2)) == {"Probe cable is two metres long"} and texts(doc, 3) == {}


def test_a_note_stands_beside_a_chip_and_the_notes_of_one_column_beside_the_same(sheets):
    one = texts(sheetnotes.read(*sheets), 1)
    assert [one[t]["parts"] for t in one if t.startswith(("The pump", "Switching"))] == [["U1"], ["U1"]]
    enable = one["Tie nPUMP_EN low for bench use"]
    assert enable["parts"] == ["U2"] and enable["nets"] == ["nPUMP_EN"]


def test_a_note_far_from_every_chip_is_beside_none(sheets):
    assert texts(sheetnotes.read(*sheets), 2)["Probe cable is two metres long"]["parts"] == []


def test_a_pasted_picture_is_counted_and_a_logo_is_not(sheets):
    assert [p["pictures"] for p in sheetnotes.read(*sheets)["pages"].values()] == [0, 1, 0]


def test_the_ids_hold_when_the_sheet_is_read_again(sheets):
    a, b = sheetnotes.read(*sheets), sheetnotes.read(*sheets)
    ids = [n["id"] for p in a["pages"].values() for n in p["notes"]]
    assert a == b and len(set(ids)) == len(ids)


@pytest.mark.parametrize("text", ["4.7UF 25V 10% 0603", "PA[0..15] PB[0..15] PC[0..15]", "1 of 2", "OUT A 1", "0.5pF 250V NP0", "100R R33 DNF"])
def test_what_a_symbol_prints_is_no_note(text):
    assert not sheetnotes.says_something(text, set(), set())


@pytest.mark.parametrize("text", ["Fc = 574 Hz", "7-bit I2C address: 0x46", "VREF is 0.5 V", "Always-On 3.3 V Rail", "DO NOT FIT", "Do not use", "NOT FITTED", "I2C addr 0x46", "Addr: 0x46", "VOUT=3.3V",
                                  "Vout=5V, Iout=2A", "Set to 5V", "Max 3A", "2. 3.1 A max", "最大电流不得超过三安培", "Output current limit is 5 A."])
def test_a_short_note_with_a_figure_is_one(text):
    assert sheetnotes.says_something(text, set(), set())


def drawn(tmp_path, pages: int, draw, nl=None) -> dict:
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page(width=600, height=400)
    draw(doc)
    doc.save(tmp_path / "x.pdf")
    return sheetnotes.read(tmp_path / "x.pdf", nl or {"components": {}, "nets": {}}, [], None)


def test_notes_at_one_place_of_every_sheet_are_not_the_title_block(tmp_path):
    def draw(doc):
        for i, last in enumerate(("0.8 A", "0.9 A", "1.2 A", "3.1 A")):
            put(doc[i], 40, 40, "Never exceed the pump limit", f"of {last} on this sheet")
            put(doc[i], 40, 200, "All resistors are 1% unless noted")
    doc = drawn(tmp_path, 4, draw)
    assert [len(p["notes"]) for p in doc["pages"].values()] == [2] * 4 and "Never exceed the pump limit of 3.1 A on this sheet" in texts(doc, 4)


@pytest.mark.parametrize("rotate, turn", [(90, 0), (0, 90)])
def test_a_note_set_on_its_side_is_read_whole(tmp_path, rotate, turn):
    def draw(doc):
        for i, t in enumerate(("Never run this pump above", "3.1 A")):
            doc[0].insert_text((200 + i * 7.2 * (turn > 0), 200 + i * 7.2 * (turn == 0)), t, fontname="helv", fontsize=6.5, rotate=turn)
        doc[0].set_rotation(rotate)
    assert set(texts(drawn(tmp_path, 1, draw), 1)) == {"Never run this pump above 3.1 A"}


def test_a_table_pasted_on_two_sheets_is_no_logo_and_a_sheet_without_text_says_so(tmp_path):
    def draw(doc):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 9, 9), False)
        pix.clear_with(9)
        for i in (0, 1):
            doc[i].insert_image((100, 100, 400, 300), pixmap=pix)
    pages = drawn(tmp_path, 2, draw)["pages"].values()
    assert [(p["pictures"], p["text"]) for p in pages] == [(1, False)] * 2 and all(sheetnotes.unread(p) for p in pages)


def test_hidden_text_beside_a_note_is_not_in_it(tmp_path):
    def draw(doc):
        put(doc[0], 100, 100, "Keep this trace short")
        anchor(doc[0], 166, 100, "PIU109")
    assert set(texts(drawn(tmp_path, 1, draw), 1)) == {"Keep this trace short"}


def test_each_symbol_of_a_chip_is_a_place_of_it(tmp_path):
    parts = {"U1": {**chip("U1", 1), "parts": ["U1A", "U1B"]}, "U2": chip("U2", 1)}
    def draw(doc):
        for x, name in ((60, "U1A"), (400, "U1B"), (290, "U2")):
            put(doc[0], x, 100, name)
        put(doc[0], 400, 115, "Leave this gate unused here")
    assert texts(drawn(tmp_path, 1, draw, {"components": parts, "nets": {}}), 1)["Leave this gate unused here"]["parts"] == ["U1"]


def test_parts_named_in_a_list_a_range_or_by_a_pin_are_named():
    nl = {"components": dict.fromkeys(("R1", "R2", "R3", "R4", "R5", "U1", "U2")), "nets": {}}
    assert sheetnotes.named("Place R1,R2 near U1-3 and U2; see R3-R5", nl)[0] == ["R1", "R2", "R3", "R4", "R5", "U1", "U2"]


def test_a_hidden_line_over_visible_text_is_no_line(tmp_path):
    def draw(doc):
        put(doc[0], 100, 100, "Keep this trace short")
        anchor(doc[0], 101, 100, "PIU1090PIU1091PIU1092", 6)
    assert set(texts(drawn(tmp_path, 1, draw), 1)) == {"Keep this trace short"}
