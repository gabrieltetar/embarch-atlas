"""The reader of ordered lists: header, references, quantity, fitted, and part numbers kept exact."""
from __future__ import annotations

from decimal import Decimal

import pytest

import bom_synth as bs
from embarch_atlas import bomfile


def test_a_workbook_as_buyers_make_it_is_read_line_by_line(tmp_path):
    rows = [["Order list, demo board Rev C"], [],
            [*bs.HEAD, None, "Total parts", 9, "Quantity", 40],
            bs.line("C3, C13, C35", "CAP-0402", description="Condensateur céramique 100nF 16V", library="CAP_100n_0402"),
            bs.line("C141.1, C141.2", "CAP-0603", qty="2"),
            bs.line("R1-R4", 885012207098, qty=4),
            bs.line("R9", bs.Raw('s="1"|<v>1234567</v>'), fitted="Not Fitted"),
            bs.line("L1", bs.Raw("|<v>8.85012207098E+11</v>"), qty=3),
            ["Total", 13], [None, 1, "Fitted", "Bare board", "Acme", "PCB-1"]]
    old, legend = [bs.HEAD, bs.line("C3", "CAP-0402")], [["Colour", "Meaning"], ["red", "changed"]]
    sheets = bomfile.read(bs.workbook(tmp_path / "list.xlsx", {"Rev C": rows, "Rev B": old, "Legend": legend}))
    assert [(s.name, len(s.lines), s.revision, s.why) for s in sheets] == [("Rev C", 5, "C", None), ("Rev B", 1, "B", None), ("Legend", 0, None, "no part list")]
    s = sheets[0]
    assert [(x.row, x.refs, x.qty, x.fitted, x.mpn) for x in s.lines] == [
        (4, ["C3", "C13", "C35"], 3, True, "CAP-0402"), (5, ["C141.1", "C141.2"], 2, True, "CAP-0603"),
        (6, ["R1", "R2", "R3", "R4"], 4, True, "885012207098"), (7, ["R9"], 1, False, "01234567"), (8, ["L1"], 3, True, "885012207098")]
    assert s.lines[0].library == "CAP_100n_0402" and s.lines[0].maker == "Acme" and s.at(s.lines[0]) == {"key": "Rev C row 4"}
    assert [x.row for x in s.miscounted()] == [8] and s.loose == [10]


@pytest.mark.parametrize("head,cells,want", [
    (["Reference", "Qty", "MPN", "DNP"], ["R1", "1", "A1", ""], True), (["Reference", "Qty", "MPN", "DNP"], ["R1", "1", "A1", "x"], False),
    (["RefDes", "Qty", "Part Number", "Populate"], ["R1", "1", "A1", "No"], False), (["RefDes", "Qty", "Part Number", "Populate"], ["R1", "1", "A1", "1"], True),
    (["Ref Des", "Qty.", "Mfr. Part No.", "Do Not Fit"], ["R1", "1", "A1", "DNF"], False), (["Repère", "Quantité", "Réf fabricant", "Monté"], ["R1", "1", "A1", "non monté"], False),
    (["Designator", "Qty", "Manufacturer's Part Number", "Value"], ["R1", "1", "A1", "DNP"], False), (["Designator", "Qty", "MPN", "Value"], ["R1", "0", "A1", "10k"], False)])
def test_header_words_and_what_fitted_is_written_as(tmp_path, head, cells, want):
    [s] = bomfile.read(bs.table(tmp_path / "b.csv", [head, cells]))
    assert [(x.refs, x.mpn, x.fitted) for x in s.lines] == [(["R1"], "A1", want)]


@pytest.mark.parametrize("text,qty,refs,odd", [
    ("C1-C4", None, ["C1", "C2", "C3", "C4"], []), ("R7 to R9; R12", 4, ["R7", "R8", "R9", "R12"], []), ("C1-4", 4, ["C1", "C2", "C3", "C4"], []),
    ("J1-2", 1, ["J1-2"], []), ("C5.1-C5.3", 3, ["C5.1", "C5.2", "C5.3"], []), ("C5.1 – C7.1", 3, ["C5.1", "C6.1", "C7.1"], []),
    ("R01-R03", 3, ["R01", "R02", "R03"], []), ("C4-C1", None, [], ["C4-C1"]), ("U1/U2 ANT", None, ["U1", "U2"], ["ANT"]), ("C1,C1", None, ["C1"], [])])
def test_references_and_ranges(text, qty, refs, odd):
    assert bomfile.references(text, qty if qty is None else Decimal(qty)) == (refs, odd)


def test_a_csv_keeps_its_delimiter_its_encoding_and_its_numbers(tmp_path):
    rows = [["Repère", "Qté", "MPN", "Désignation"], ["R1, R2", "2", '="00123"', "Résistance 4,7 kOhm"], ["R3", "1", "8.85E+11", "a\nb"], ["R4", "1", "1E5", ""]]
    [s] = bomfile.read(bs.table(tmp_path / "b.csv", rows, ";", "cp1252"))
    assert [(x.row, x.refs, x.mpn) for x in s.lines] == [(2, ["R1", "R2"], "00123"), (3, ["R3"], None), (5, ["R4"], "1E5")]
    assert s.lines[0].description == "Résistance 4,7 kOhm" and "rounded" in s.lines[1].remarks[0] and s.at(s.lines[1]) == {"line": 3}


def test_quantities_for_several_boards_are_no_miscount(tmp_path):
    [s] = bomfile.read(bs.table(tmp_path / "b.csv", [["Ref", "Qty", "MPN"], ["R1,R2", "20", "A"], ["C1", "10", "B"]]))
    assert s.boards == 10 and s.miscounted() == []


def test_a_wrapped_cell_and_a_not_fitted_section(tmp_path):
    rows = [["Ref", "Qty", "MPN"], ["R1,R2", "4", "A"], ["R3,R4", "", ""], ["Not fitted", "", ""], ["C1", "1", "B"]]
    [s] = bomfile.read(bs.table(tmp_path / "b.csv", rows))
    assert [(x.refs, x.fitted) for x in s.lines] == [(["R1", "R2", "R3", "R4"], True), (["C1"], False)]


def test_a_placement_file_and_a_broken_one_are_no_part_list(tmp_path):
    [s] = bomfile.read(bs.table(tmp_path / "p.csv", [["Designator", "MPN", "Mid X", "Mid Y", "Layer"], ["R1", "A", "1", "2", "Top"]]))
    assert s.why == "no part list"
    (tmp_path / "x.xlsx").write_bytes(b"not a zip")
    with pytest.raises(bomfile.Unreadable):
        bomfile.read(tmp_path / "x.xlsx")


@pytest.mark.parametrize("name,rev", [("Kelp Top Rev2", "2"), ("kelp v1.4.C Release", "C"), ("kelp_V2.0b", "B"), ("kelp v1.4", None), ("rev-b kelp", "B"), ("kelp", None),
                                      ("LV1T34 notes", None)])
def test_the_revision_a_file_name_gives(name, rev):
    assert bomfile.revision_in(name) == rev
