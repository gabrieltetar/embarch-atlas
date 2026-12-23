"""smartpdf: a synthetic Altium-style Smart PDF, built here with PyMuPDF.

The fixture has what the real exports carry: an outline with per-sheet
Components/Nets/Ports, invisible (render mode 3) anchor words, link annotations
calling ShowCompProps_<GUID>() and the document-level JavaScript defining them,
a multi-part symbol, a DNI parameter, a drawn not-fitted part, and a 1-pin test
point sitting inside an IC's body.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pymupdf
import pytest

from embarch_atlas import cli, smartpdf as sp

FS = 4.0  # anchor font size


def pdf_str(s: str) -> str:
    return "(" + s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def anchor(page, x: float, y: float, word: str, fs: float = FS) -> tuple[float, float]:
    """Invisible Courier anchor; returns its right end x."""
    page.insert_text((x, y), word, fontname="cour", fontsize=fs, render_mode=3)
    return x + pymupdf.get_text_length(word, fontname="cour", fontsize=fs)


def visible(page, x: float, y: float, word: str, fs: float = FS, color=(0, 0, 0)) -> None:
    page.insert_text((x, y), word, fontname="helv", fontsize=fs, color=color)


def add_popups(doc, page, entries: list[tuple[tuple, dict[str, str]]]) -> None:
    """Link annotations (rect in top-down page coords) whose JS calls ShowCompProps_<n>(), plus the name tree."""
    H = page.rect.height
    cat = doc.pdf_catalog()
    names = []
    annots = []
    for i, (rect, props) in enumerate(entries):
        fn = f"ShowCompProps_{page.number:02d}{i:04X}ABCDEF"
        args = ",".join('"' + f"{k}: {v}".replace('"', '\\"') + '"' for k, v in props.items())
        body = f'function {fn}(){{var sChoice = app.popUpMenu({args}); if (sChoice) {{app.alert(sChoice);}}}}'
        jx = doc.get_new_xref()
        doc.update_object(jx, f"<< /S /JavaScript /JS {pdf_str(body)} >>")
        names.append((fn, jx))
        ax = doc.get_new_xref()
        x0, y0, x1, y1 = rect
        doc.update_object(ax, f"<< /Type /Annot /Subtype /Link /Rect [{x0} {H - y1} {x1} {H - y0}] /Border [0 0 0] "
                              f"/A << /S /JavaScript /JS {pdf_str(fn + '();')} >> >>")
        annots.append(ax)
    t, v = doc.xref_get_key(page.xref, "Annots")
    old = v.strip("[] ") if t == "array" else ""
    doc.xref_set_key(page.xref, "Annots", "[" + old + " " + " ".join(f"{a} 0 R" for a in annots) + "]")
    t, v = doc.xref_get_key(cat, "Names")
    if t == "xref":
        tree = int(doc.xref_get_key(int(v.split()[0]), "JavaScript")[1].split()[0])
        arr = doc.xref_get_key(tree, "Names")[1].strip("[] ")
    else:
        tree, arr = doc.get_new_xref(), ""
        nx = doc.get_new_xref()
        doc.update_object(nx, f"<< /JavaScript {tree} 0 R >>")
        doc.xref_set_key(cat, "Names", f"{nx} 0 R")
    arr += " " + " ".join(f"{pdf_str(n)} {x} 0 R" for n, x in names)
    doc.update_object(tree, f"<< /Names [{arr}] >>")


def outline(sheets: dict[str, dict]) -> list[list]:
    """{sheet: {page, components {ref: [pin ids]}, nets {net: {pins, labels, ports}}, ports}} -> set_toc rows."""
    toc = [[1, 'Schematic Prints("All Documents",Physical)', 1], [2, "Top.SchDoc(Top)", 1]]
    for name, S in sheets.items():
        pg = S["page"]
        toc.append([3, f"{name}.SchDoc({name})", pg])
        toc.append([4, "Components", pg])
        for ref, pins in S["components"].items():
            toc.append([5, ref, pg])
            toc += [[6, p, pg] for p in pins]
        toc.append([4, "Nets", pg])
        for net, N in S["nets"].items():
            toc.append([5, net, pg])
            if N.get("pins"):
                toc.append([6, "Pins", pg])
                toc += [[7, p, pg] for p in N["pins"]]
            if N.get("labels"):
                toc.append([6, "NetLabels", pg])
                toc += [[7, net, pg] for _ in range(N["labels"])]
            if N.get("port_names"):  # ports named apart from the net they sit on
                toc.append([6, "Ports", pg])
                toc += [[7, p, pg] for p in N["port_names"]]
            elif N.get("ports"):
                toc.append([6, "Ports", pg])
                toc += [[7, net, pg] for _ in range(N["ports"])]
        if S.get("ports"):
            toc.append([4, "Ports", pg])
            toc += [[5, p, pg] for p in S["ports"]]
    toc += [[3, "Nets", 1], [4, "VOUT", 1]]  # the top sheet's own section: sheet-entry nets, no pins
    return toc


SHEETS = {
    "Main": {"page": 1, "components": {
        "U1": ["U1-1", "U1-2", "U1-3", "U1-4"],
        "R1": ["R1-1", "R1-2"],
        "R2": ["R2-1", "R2-2"],
        "R3": ["R3-1", "R3-2"],
        "TP1": ["TP1-1"],
        "U2A": ["U2-1", "U2-2", "U2-5"],
        "U2B": ["U2-3", "U2-4"],
    }, "nets": {
        "SIG_IN": {"pins": ["U1-1", "R1-1"], "labels": 1},
        "NetR1_2": {"pins": ["R1-2", "U1-2"]},
        "VOUT": {"pins": ["U1-3", "U2-1"], "ports": 1},
        "GND": {"pins": ["U1-4", "U2-5", "R2-2", "R3-2"]},
        "LOCAL": {"pins": ["TP1-1", "R2-1"], "labels": 1},
        "NetU2_2": {"pins": ["U2-2"]},
        "GATE_OUT": {"pins": ["U2-3", "U2-4", "R3-1"], "labels": 1},
    }, "ports": ["VOUT"]},
    "Aux": {"page": 2, "components": {"C1": ["C1-1", "C1-2"]}, "nets": {
        "VOUT": {"pins": ["C1-1"], "ports": 1},
        "LOCAL": {"pins": ["C1-2"], "labels": 1},
    }, "ports": ["VOUT"]},
}


def draw_ic(page) -> list[tuple[tuple, dict]]:
    """U1 body (200,100)-(260,180), its link rectangle spanning the pins: 1,2 on the left, 3,4 on the right."""
    pops = []
    for pin, y, name in (("1", 120, "IN"), ("2", 140, "EN")):
        x1 = anchor(page, 180, y, f"PIU10{pin}")
        visible(page, x1 + 1.5, y, name)
        visible(page, 185, y - 5, pin)  # the pin number, above the pin line
    for pin, y, name in (("3", 120, "OUT"), ("4", 140, "GND")):
        x0 = 262
        anchor(page, x0, y, f"PIU10{pin}")
        w = pymupdf.get_text_length(name, fontname="helv", fontsize=FS)
        visible(page, x0 - 1.5 - w, y, name)
        visible(page, 268, y - 5, pin)
    anchor(page, 205, 95, "COU1")
    visible(page, 205, 95, "U1")
    visible(page, 205, 175, "IC4X-Q")  # the printed comment inside the body: never a pin name
    pops.append(((178, 100, 284, 180), {"Comment": "IC4X-Q", "Component Kind": "Standard",
                                       "Description": "Test IC, 4 pins", "Manufacturer Part Number 1": "IC4X-Q100",
                                       "Manufacturer 1": "Acme", "ComponentLink1Description": "Datasheet",
                                       "ComponentLink1URL": "https://example.com/ic4x.pdf"}))
    # TP1: a 1-pin test point whose pin lies inside U1's body rectangle, with no popup of its own
    anchor(page, 230, 160, "PITP101")
    anchor(page, 230, 155, "COTP1")
    return pops


def draw_two_pin(page, ref: str, x: float, y: float, props: dict | None, grey: bool = False, cross: bool = False):
    anchor(page, x, y, f"PI{ref}01")
    anchor(page, x + 30, y, f"PI{ref}02")
    anchor(page, x + 10, y - 6, f"CO{ref}")
    visible(page, x + 10, y - 6, ref, color=(0.749, 0.745, 0.737) if grey else (0, 0, 0))
    rect = (x - 2, y - 8, x + 42, y + 3)
    if cross:
        page.draw_line((rect[0] + 1, rect[1] + 1), (rect[2] - 1, rect[3] - 1), color=(1, 0, 0), width=2.16)
        page.draw_line((rect[0] + 1, rect[3] - 1), (rect[2] - 1, rect[1] + 1), color=(1, 0, 0), width=2.16)
    return [(rect, props)] if props is not None else []


def build_pdf(path: Path, with_nets: bool = True, with_popups: bool = True) -> Path:
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    doc.new_page(width=600, height=400)
    p1, p2 = doc[0], doc[1]
    pops = draw_ic(p1)
    pops += draw_two_pin(p1, "R1", 60, 250, {"Comment": "RES-10K", "Component Kind": "Standard",
                                             "Manufacturer Part Number 1": "RES10K0402", "Value": "10k\\u03A9"})
    pops += draw_two_pin(p1, "R2", 60, 300, {"Component Kind": "Standard", "Manufacturer Part Number 1": "RES1K0402",
                                             "Value": "DNI", "Resistance": "1kR"})
    pops += draw_two_pin(p1, "R3", 160, 300, {"Component Kind": "Standard", "Manufacturer Part Number 1": "RES0R0402",
                                              "Value": "0R"}, grey=True, cross=True)
    # multi-part symbol: U2A (pins 1, 2, 5) and U2B (pins 3, 4), one body each
    for i, (sref, pins, x) in enumerate((("U2A", ("1", "2", "5"), 350), ("U2B", ("3", "4"), 450))):
        for j, pin in enumerate(pins):
            xe = anchor(p1, x, 120 + 12 * j, f"PIU20{pin}")
            visible(p1, xe + 1.5, 120 + 12 * j, f"P{pin}")
        anchor(p1, x + 5, 108, f"CO{sref}")
        pops.append(((x - 2, 110, x + 40, 160), {"Comment": "GATE01", "Manufacturer Part Number": "GATE01X",
                                                 "Component Kind": "Standard"}))
    for pin, y in (("1", 60), ("2", 80)):
        anchor(p2, 100, y, f"PIC10{pin}")
    if with_popups:
        add_popups(doc, p1, pops)
    if with_nets:
        doc.set_toc(outline(SHEETS))
    else:
        doc.set_toc([[1, "Schematic Prints", 1], [2, "Main.SchDoc(Main)", 1], [2, "Aux.SchDoc(Aux)", 2]])
    doc.set_metadata({"creator": "Altium Designer"})
    doc.save(path)
    doc.close()
    return path


@pytest.fixture()
def pdf(tmp_path) -> Path:
    return build_pdf(tmp_path / "board.pdf")


# ---------------------------------------------------------------- pure helpers

def test_encoding_and_splits():
    assert sp.enc("TP_X-1") == "TP0X01"
    assert sp.pin_token("U1", "12") == "PIU1012"
    assert sp.pin_token("U1", "01") == sp.pin_token("U10", "1")  # the ambiguity the outline resolves
    assert sp.physical_ref("U4A", "U4-3") == ("U4", "3")
    assert sp.physical_ref("R5", "R5-2") == ("R5", "2")
    assert sp.split_pin_id("TP_X-1", {"TP_X"}) == ("TP_X", "1")
    assert sp.sheet_name("Power.SchDoc(Power Stage)") == "Power Stage"
    assert sp.is_auto_net("NetR1_2", ["R1-2", "U1-2"])
    assert sp.is_auto_net("NetTP_A_1", ["TP_A-1"])
    assert not sp.is_auto_net("NetworkEnable", ["U1-2"])
    assert sp.natural_key("C2") < sp.natural_key("C10") < sp.natural_key("R1")


def test_js_parsing():
    js = 'function F(){var s = app.popUpMenu("Value: 10k\\u03A9","Comment: A (B)","Pin Info: ","Header"); if (s) {}}'
    props = sp.parse_props(js)
    assert props == {"Value": "10kΩ", "Comment": "A (B)", "Pin Info": ""}
    s = sp.summarize_props({"Value": "DNI", "Resistance": "4.7kR", "MPN": "N/A", "Manufacturer Part Number": "X12-3456",
                            "Component Kind": "Standard (No BOM)"})
    assert s["mpn"] == "X12-3456" and s["value"] == "4.7kR" and s["dni_evidence"] == ["parameter Value=DNI"]
    assert s["in_bom"] is False
    assert sp.datasheet_link({"ComponentLink1URL": "https://a/x", "ComponentLink2URL": "https://b/y",
                              "ComponentLink2Description": "Datasheet"}) == "https://b/y"


def test_resolve_ambiguous_tokens():
    parts = {"U1": [("U1", "01"), ("U1", "2")], "U10": [("U10", "1"), ("U10", "2")]}
    anchors = {"PIU1001": [(100, 10, 110, 12), (300, 10, 310, 12)],  # shared by U1-01 and U10-1
               "PIU102": [(100, 20, 110, 22)], "PIU1002": [(300, 20, 310, 22)]}
    boxes, issues = sp.resolve_pin_boxes(parts, anchors)
    assert boxes[("U1", "01")][0] == 100 and boxes[("U10", "1")][0] == 300
    assert not issues


def test_pin_count_rule_rejects_ic_popup_on_one_pin_part():
    # X's pins sit in two rectangles; X takes the one holding all four, and the second one (which also
    # holds the 1-pin pad P's only pin) must not fall to P.
    parts = {"X": [("X", "1"), ("X", "2"), ("X", "3"), ("X", "4")], "P": [("P", "1")]}
    pin_boxes = {("X", "1"): (10, 10, 12, 12), ("X", "2"): (10, 20, 12, 22), ("X", "3"): (50, 10, 52, 12),
                 ("X", "4"): (50, 20, 52, 22), ("P", "1"): (30, 15, 32, 17)}
    popups = [((0, 0, 60, 30), {"Manufacturer Part Number 1": "BIGIC"}),
              ((5, 5, 35, 25), {"Manufacturer Part Number 1": "BIGIC"})]
    got = sp.match_popups(parts, pin_boxes, {}, popups)
    assert got == {"X": 0}
    assert not sp.plausible(1, Counter({"X": 2, "P": 1}), "P")
    assert sp.plausible(2, Counter({"X": 2, "P": 1}), "P")
    # the designator fallback: no pin inside any rectangle, designator anchor inside a free one
    got = sp.match_popups({"Q": [("Q", "1"), ("Q", "2")]}, {}, {"Q": (70, 70, 74, 72)},
                          [((60, 60, 90, 90), {"MPN": "FET1"})])
    assert got == {"Q": 0}


# ---------------------------------------------------------------- the whole parse

def test_parse_synthetic_board(pdf):
    nl, bom = sp.parse(pdf, "T", "board.pdf")
    assert nl["board"] == "T" and nl["method"] == "smartpdf-outline"
    assert nl["source"] == {"file": "board.pdf", "sha256": nl["source"]["sha256"]} and len(nl["source"]["sha256"]) == 64
    assert nl["sheets"] == {"Top": {"page": 1, "parent": None}, "Main": {"page": 1, "parent": "Top"},
                            "Aux": {"page": 2, "parent": "Top"}}
    C = nl["components"]
    assert set(C) == {"U1", "R1", "R2", "R3", "TP1", "U2", "C1"}
    # multi-part fold
    assert C["U2"]["parts"] == ["U2A", "U2B"] and list(C["U2"]["pins"]) == ["1", "2", "3", "4", "5"]
    assert C["U2"]["mpn"] == "GATE01X"
    # every pin on its net
    assert C["U1"]["pins"]["1"]["net"] == "SIG_IN" and C["U1"]["pins"]["2"]["net"] == "NetR1_2"
    assert C["C1"]["pins"]["1"]["net"] == "VOUT"
    assert nl["counts"]["pins"] == nl["counts"]["pins_on_net"] == 18
    # pin names from the word past the anchor's body end; never the pin number or the printed comment
    assert {p: v["name"] for p, v in C["U1"]["pins"].items()} == {"1": "IN", "2": "EN", "3": "OUT", "4": "GND"}
    assert C["U2"]["pins"]["3"]["name"] == "P3"
    assert C["R1"]["pins"]["1"]["name"] is None  # 2-pin parts get no names
    # parameters
    assert C["U1"]["mpn"] == "IC4X-Q100" and C["R1"]["value"] == "10kΩ"
    assert C["TP1"]["mpn"] is None  # the pin-count rule: not U1's popup
    # DNI: a parameter, and a drawn cross + grey designator
    assert C["R2"]["dni"] and C["R2"]["dni_evidence"] == ["parameter Value=DNI"] and C["R2"]["value"] == "1kR"
    assert C["R3"]["dni"] and C["R3"]["dni_evidence"] == ["drawn-cross", "drawn-grey"]
    assert not C["U1"]["dni"] and "dni_evidence" not in C["U1"]
    # nets: merged across sheets by name, with counts; auto names detected
    N = nl["nets"]
    assert N["VOUT"]["pins"] == ["C1-1", "U1-3", "U2-1"] and N["VOUT"]["ports"] == 2
    assert N["VOUT"]["sheets"] == ["Aux", "Main", "Top"]
    assert N["NetR1_2"]["auto"] and not N["SIG_IN"]["auto"]
    assert any("LOCAL" in i and "net label" in i for i in nl["issues"])
    # bom.json: DESIGN.md's keys on every row
    keys = {"ref", "mpn", "value", "dni", "description", "datasheet_link"}
    assert all(keys <= set(e) for e in bom) and [e["ref"] for e in bom] == ["C1", "R1", "R2", "R3", "TP1", "U1", "U2"]
    u1 = next(e for e in bom if e["ref"] == "U1")
    assert u1["datasheet_link"] == "https://example.com/ic4x.pdf" and u1["description"] == "Test IC, 4 pins"
    assert nl["counts"]["popups_matched"] == 6 and nl["counts"]["parts"] == 7 and nl["counts"]["symbol_parts"] == 8


def test_cli_writes_board_files_deterministically(pdf, tmp_path):
    adir = tmp_path / "atlas"
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(pdf), "--board", "T"]) == 0
    out = adir / "boards" / "T"
    first = {f: (out / f).read_bytes() for f in ("netlist.json", "bom.json", "nets.md", "parts.md")}
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(pdf), "--board", "T"]) == 0
    assert first == {f: (out / f).read_bytes() for f in first}
    nets = (out / "nets.md").read_text()
    assert "T:SIG_IN T:R1-1 T:U1-1/IN" in nets and "T:~NetR1_2 T:R1-2 T:U1-2/EN" in nets
    parts = (out / "parts.md").read_text()
    assert "T:U1 IC4X-Q100 p1 | 1/IN=SIG_IN 2/EN=~NetR1_2 3/OUT=VOUT 4/GND=GND" in parts
    assert "T:R2 RES1K0402 1kR DNI p1" in parts
    json.loads((out / "netlist.json").read_text())


def test_no_net_bookmarks_is_refused(tmp_path, capsys):
    pdf = build_pdf(tmp_path / "plain.pdf", with_nets=False)
    with pytest.raises(sp.NoNetInfo):
        sp.parse(pdf, "T")
    rc = cli.main(["--atlas-dir", str(tmp_path / "atlas"), "schematic", str(pdf), "--board", "T"])
    err = capsys.readouterr().err
    assert rc != 0
    assert "not built yet" in err and "net information" in err and "component parameters" in err
    assert not (tmp_path / "atlas" / "boards" / "T" / "netlist.json").exists()


def test_without_popups_the_netlist_still_reads(tmp_path):
    nl, bom = sp.parse(build_pdf(tmp_path / "nopop.pdf", with_popups=False), "T")
    assert nl["counts"]["pins_on_net"] == 18 and nl["counts"]["parts_with_mpn"] == 0
    assert any("component parameters" in i for i in nl["issues"])


# ---------------------------------------------------------------- nets joined through an off-sheet port

PORT_SHEETS = {
    "Power": {"page": 1, "components": {"U1": ["U1-1", "U1-2"], "R1": ["R1-1", "R1-2"], "U2": ["U2-1"]}, "nets": {
        "RAIL_A": {"pins": ["U1-1", "R1-1"], "port_names": ["RAIL"]},
        "GND": {"pins": ["U1-2", "R1-2"]},
        "NetU2_1": {"pins": ["U2-1"], "port_names": ["STRAY"]},
    }, "ports": ["RAIL"]},
    "Load": {"page": 2, "components": {"C1": ["C1-1", "C1-2"], "TP1": ["TP1-1"]}, "nets": {
        "NetC1_1": {"pins": ["C1-1"], "port_names": ["RAIL"]},
        "GND": {"pins": ["C1-2"]},
        "NetTP1_1": {"pins": ["TP1-1"]},
    }, "ports": ["RAIL"]},
}


def build_port_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    doc.new_page(width=600, height=400)
    doc.set_toc(outline(PORT_SHEETS))
    doc.save(path)
    doc.close()
    return path


def test_nets_meeting_through_a_port_are_one_net(tmp_path):
    nl, _ = sp.parse(build_port_pdf(tmp_path / "p.pdf"), "T", "p.pdf", geometry=False)
    N = nl["nets"]
    # RAIL_A (Power) and NetC1_1 (Load, auto-named) meet at port RAIL: one net, both sheets' pins, the named one wins
    assert "NetC1_1" not in N
    assert N["RAIL_A"]["pins"] == ["C1-1", "R1-1", "U1-1"] and N["RAIL_A"]["sheets"] == ["Load", "Power"]
    assert N["RAIL_A"]["aliases"] == ["NetC1_1"]
    assert nl["components"]["C1"]["pins"]["1"]["net"] == "RAIL_A" == nl["components"]["R1"]["pins"]["1"]["net"]
    # a same-name join is unchanged, and no net without a join grows an alias
    assert N["GND"]["pins"] == ["C1-2", "R1-2", "U1-2"] and "aliases" not in N["GND"]
    assert "aliases" not in N["NetTP1_1"]
    # a port with no partner on another sheet is an issue; the joined RAIL is not
    assert any(i.startswith("port STRAY on sheet Power") for i in nl["issues"])
    assert not any("port RAIL" in i for i in nl["issues"])


def test_net_trace_sees_both_sheets_of_a_joined_net(tmp_path):
    from embarch_atlas import query
    from embarch_atlas.common import write_json
    pdf = build_port_pdf(tmp_path / "p.pdf")
    adir = tmp_path / "atlas"
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(pdf), "--board", "T", "--no-geometry"]) == 0
    at = adir / "atlases" / "core@000000000002"
    write_json(at / "atlas.json", {"id": "core@000000000002", "commit": "0" * 40, "schematic_boards": ["T"]})
    write_json(adir / "current.json", {"matches": [{"atlas": "core@000000000002"}]})
    out = query.net_trace(query.Atlas(adir), "T:RAIL_A")
    assert "(3 pins)" in out and "T:U1-1" in out and "T:R1-1" in out  # the Power sheet's pins
    assert "caps (1): C1" in out  # the Load sheet's pin, folded as a decoupling cap


def test_issues_md_is_written_with_net_sheet_page():
    nl = {"board": "T", "source": {"file": "t.pdf"},
          "sheets": {"Power": {"page": 2, "parent": None}, "Main": {"page": 1, "parent": None}},
          "issues": ["geometry disagrees on net VX, sheet Main page 1: joined with U1-3",
                     "port P1 on sheet Power (net VY, VZ) has no partner on another sheet",
                     "net VW reaches sheet(s) Main, Power only through a net label (no port): joined by name",
                     "Main: anchor X is shared by pins 1-2; no position for 1-2",
                     "U2: printed Comment A differs from its MPN parameter B"]}
    text = sp.render_issues_md(nl)
    assert "T: geometry-disagrees net=VX sheet=Main page=1 | geometry disagrees" in text
    assert "T: port-no-partner net=VY,VZ sheet=Power page=2 |" in text
    assert "T: label-only-join net=VW sheet=Main, Power page=1,2 |" in text
    assert "T: pin-anchor-shared net=- sheet=Main page=1 |" in text
    assert "T: other net=- sheet=- page=- | U2:" in text


def test_cli_writes_issues_md_and_prints_path(pdf, tmp_path, capsys):
    adir = tmp_path / "atlas"
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(pdf), "--board", "T"]) == 0
    out = adir / "boards" / "T"
    nl = json.loads((out / "netlist.json").read_text())
    text = (out / "issues.md").read_text()
    assert text.startswith("# Extraction issues, board T")
    assert all(f"| {i}" in text for i in nl["issues"])
    assert str(out / "issues.md") in capsys.readouterr().out


# ---------------------------------------------------------------- nets under a bus entry, and a flat pin list

BUS_TOC = [
    [1, "Prints", 1],
    [2, "Shell.SchDoc(Shell)", 1],
    [3, "Logic.SchDoc(Logic)", 1],
    [4, "Components", 1],
    [5, "U4", 1], [6, "U4-1", 1], [6, "U4-2", 1], [6, "U4-3", 1],
    [5, "J2", 1], [6, "J2-1", 1], [6, "J2-2", 1],
    [4, "Nets", 1],
    [5, "QX[0..1]", 1],
    [6, "QX0", 1],
    [7, "Pins", 1], [8, "U4-1", 1], [8, "J2-1", 1],
    [7, "NetLabels", 1], [8, "QX", 1], [8, "QX", 1],
    [7, "Ports", 1], [8, "QX0", 1],
    [6, "QX1", 1],
    [7, "Pins", 1], [8, "U4-2", 1], [8, "J2-2", 1],
    [6, "NetLabels", 1], [7, "QX", 1],
    [6, "Ports", 1], [7, "QX[0..1]", 1],
    [5, "GND", 1], [6, "Pins", 1], [7, "U4-3", 1],
    [3, "Nets", 1],
    [4, "QX[0..1]", 1], [5, "QX0", 1], [5, "QX1", 1],
    [1, "Assembly Drawings", 2],
    [2, "Board View", 2],
    [3, "Components", 2],
    [4, "U4", 2], [5, "U4-1", 2], [5, "U4-2", 2], [5, "U4-3", 2],
    [4, "J2", 2], [5, "J2-1", 2], [5, "J2-2", 2],
    [3, "Nets", 2],
    [4, "QX0", 2], [5, "J2-1", 2], [5, "U4-1", 2], [5, "U4-2", 2],
    [4, "GND", 2], [5, "U4-3", 2],
]


def build_bus_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    doc.new_page(width=600, height=400)
    doc.set_toc(BUS_TOC)
    doc.save(path)
    doc.close()
    return path


def test_bus_members_are_nets_of_the_sheet():
    sheets = sp.read_outline(BUS_TOC)
    nets = sheets["Logic"]["nets"]
    assert nets["QX0"] == {"pins": ["U4-1", "J2-1"], "labels": 2, "ports": 1, "port_names": ["QX0"]}
    assert nets["QX1"] == {"pins": ["U4-2", "J2-2"], "labels": 0, "ports": 0, "port_names": []}
    assert nets["QX[0..1]"] == {"pins": [], "labels": 1, "ports": 1, "port_names": ["QX[0..1]"]}
    assert set(sheets["Shell"]["nets"]) == {"QX[0..1]", "QX0", "QX1"}
    assert not sheets["Shell"]["nets"]["QX0"]["pins"] and not sheets["Shell"]["unread_pins"]
    assert not sheets["Logic"]["unread_pins"]


def test_a_flat_pin_list_is_reported_and_never_changes_the_netlist(tmp_path):
    sheets = sp.read_outline(BUS_TOC)
    assert sheets["Board View"]["unread_pins"] == {"QX0": ["J2-1", "U4-1", "U4-2"], "GND": ["U4-3"]}
    assert not sheets["Board View"]["nets"]["QX0"]["pins"]
    nl, _ = sp.parse(build_bus_pdf(tmp_path / "bus.pdf"), "T", "bus.pdf", geometry=False)
    C, N = nl["components"], nl["nets"]
    assert N["QX0"]["pins"] == ["J2-1", "U4-1"] and N["QX1"]["pins"] == ["J2-2", "U4-2"]
    assert C["U4"]["pins"]["2"]["net"] == "QX1" and C["J2"]["pins"]["1"]["net"] == "QX0"
    assert nl["counts"]["pins_on_net"] == nl["counts"]["pins"] == 5
    unread = [i for i in nl["issues"] if "listed flat" in i]
    assert unread == ["Board View: 4 pin(s) listed flat under 2 net(s), with no Pins group, are not read into the "
                      "netlist (the layout's view of each net, as on a PCB assembly page; the sheets' Pins groups "
                      "are the netlist)"]
    assert "T: net-pins-unread net=- sheet=Board View page=2 | Board View: 4 pin(s)" in sp.render_issues_md(nl)


# ---------------------------------------------------------------- popups matched by printed designators

PRINTED_SHEETS = {
    "Front": {"page": 1, "components": {
        "U5": ["U5-1", "U5-2", "U5-3", "U5-4"],
        "K2": ["K2-1", "K2-2"],
        "R7": ["R7-1", "R7-2"],
        "R8": ["R8-1", "R8-2"],
        "C4": ["C4-1", "C4-2"],
        "Y1": ["Y1-1", "Y1-2"],
        "TP3": ["TP3-1"],
    }, "nets": {
        "VLINE": {"pins": ["U5-1", "K2-1", "R7-1", "R8-1", "C4-1"]},
        "GND": {"pins": ["U5-2", "K2-2", "R7-2", "R8-2", "C4-2", "TP3-1"]},
        "TICK_A": {"pins": ["U5-3", "Y1-1"]},
        "TICK_B": {"pins": ["U5-4", "Y1-2"]},
    }},
}


LABEL_FS = 6.0


def build_printed_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    visible(page, 205, 99, "U5", LABEL_FS)
    visible(page, 202, 166, "K2", LABEL_FS)
    visible(page, 62, 247, "R7", LABEL_FS)
    visible(page, 62, 255, "1K", LABEL_FS)
    visible(page, 62, 270, "R8", LABEL_FS)
    visible(page, 62, 278, "47K", LABEL_FS)
    visible(page, 330, 300, "C4", LABEL_FS)
    visible(page, 402, 248, "Y1", LABEL_FS, (0.749, 0.745, 0.737))
    visible(page, 405, 259, "DNF", LABEL_FS, (1, 0, 0))
    visible(page, 500, 350, "TP3", LABEL_FS)
    pops = [
        ((200, 100, 300, 200), {"Comment": "PRT-9000X", "Value": "PRT-9000X", "Manufacturer": "Nobody Inc",
                                "Manufacturer_Part_Number": "PRT-9000X-TR", "Pin Info": ""}),
        ((180, 150, 192, 175), {"Comment": "Capacitor", "Value": "220nF", "Manufacturer_Part_Number": "CAP220N"}),
        ((60, 260, 92, 265), {"Comment": "Resistor", "Value": "1K", "Manufacturer_Part_Number": "RES1K"}),
        ((60, 282, 92, 286), {"Comment": "Resistor", "Value": "47K", "Manufacturer_Part_Number": "RES47K"}),
        ((328, 302, 341, 327), {"Comment": "Capacitor", "Value": "100nF", "Manufacturer_Part_Number": "CAP100N"}),
        ((400, 250, 430, 262), {"Comment": "XTAL", "Value": "32K768", "Manufacturer_Part_Number": "XT32K"}),
        ((520, 40, 540, 50), {"Comment": "Spare", "Value": "Spare"}),
    ]
    add_popups(doc, page, pops)
    doc.set_toc(outline(PRINTED_SHEETS)[:-2])
    doc.save(path)
    doc.close()
    return path


def test_least_total_pairs_beats_the_nearest_first_pick():
    assert sp.least_total_pairs([[15.3, 37.3], [2.7, 14.3]]) == [(0, 0), (1, 1)]
    assert sp.least_total_pairs([[1.0, 2.0], [1.5, 99.0]], 40.0) == [(0, 1), (1, 0)]
    assert sp.least_total_pairs([[1.0, 50.0]], 40.0) == [(0, 0)]
    assert sp.least_total_pairs([[50.0]], 40.0) == []
    assert sp.least_total_pairs([[1.0], [2.0]]) == [(0, 0)]
    assert sp.least_total_pairs([[5.0, 1.0, 9.0]]) == [(0, 1)]
    assert sp.least_total_pairs([]) == []


def test_popups_without_anchors_or_designator_go_to_the_printed_designator(tmp_path):
    nl, bom = sp.parse(build_printed_pdf(tmp_path / "printed.pdf"), "T", "printed.pdf", geometry=False)
    C = nl["components"]
    assert (C["U5"]["mpn"], C["U5"]["value"]) == ("PRT-9000X-TR", "PRT-9000X")
    assert (C["K2"]["mpn"], C["K2"]["value"]) == ("CAP220N", "220nF")
    assert (C["R7"]["value"], C["R8"]["value"]) == ("1K", "47K")
    assert C["C4"]["value"] == "100nF" and not C["C4"]["dni"]
    assert C["Y1"]["value"] == "32K768" and C["Y1"]["dni"]
    assert C["Y1"]["dni_evidence"] == ["drawn-grey", "printed DNF"]
    assert C["TP3"]["mpn"] is None and C["TP3"]["value"] is None
    assert next(e for e in bom if e["ref"] == "U5")["manufacturer"] == "Nobody Inc"
    c = nl["counts"]
    assert (c["popups_on_pages"], c["popups_matched"], c["parts_with_mpn"], c["parts_dni"]) == (7, 6, 6, 1)
    assert [i for i in nl["issues"] if "popup" in i] == [
        "Front: 1 of 7 popup(s) on page 1 matched no part; parts with no popup, so no value, MPN or DNI parameter: TP3",
        "Front: popup for K2 is matched by its printed designator, which sits as near another popup's rectangle "
        "(0.0 pt) as its own (13.7 pt)",
        "Front: popup for R8 is matched by its printed designator, which sits as near another popup's rectangle "
        "(2.7 pt) as its own (14.3 pt)"]
    md = sp.render_issues_md(nl)
    assert "T: popup-unmatched net=- sheet=Front page=1 | Front: 1 of 7 popup(s)" in md
    assert "T: popup-ambiguous net=- sheet=Front page=1 | Front: popup for K2 " in md
    assert "T: popup-ambiguous net=- sheet=Front page=1 | Front: popup for R8 " in md
