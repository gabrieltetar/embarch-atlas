"""geom: rung 3, nets traced from the drawn geometry of a synthetic vector schematic.

The fixture is drawn here with PyMuPDF in an Altium-like house style: wires as
stroked paths, pins as thin segments each spanned by an invisible (render mode 3)
`PI<ref>0<pin>` anchor, `CO<ref>` and `NL<net>` anchors, net labels whose text
bottom sits on the wire, a port flag, bar-style ground symbols (one with its name
hidden), a T-junction, a plain crossing that must not connect, a crossing with a
junction dot that must, and a net that spans two sheets through a port. The
outline (bookmarks) carries the truth netlist, so `smartpdf.parse` cross-checks.
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf
import pytest

from embarch_atlas import cli, geom, smartpdf as sp

COUR, HELV = pymupdf.Font("cour"), pymupdf.Font("helv")
FS = 5.0


@dataclass(frozen=True)
class House:
    """The colours and widths a synthetic export draws with."""
    wire: tuple = (0.0, 0.0, 0.502)
    wire_w: float = 0.72
    dot: tuple = (0.0, 0.0, 0.502)
    label: tuple = (0.502, 0.0, 0.0)
    power: tuple = (0.502, 0.0, 0.0)
    port_stroke: tuple = (0.502, 0.0, 0.0)
    port_fill: tuple = (1.0, 1.0, 0.502)


ALT = House()
OTHER = House(wire=(0.0, 0.4, 0.0), wire_w=1.0, dot=(0.0, 0.4, 0.0), label=(0.0, 0.0, 0.8), power=(0.6, 0.3, 0.0),
              port_stroke=(0.0, 0.3, 0.3), port_fill=(0.8, 1.0, 1.0))


class Sheet:
    def __init__(self, page, house: House, drop: set[str], bare: set[str]):
        self.page, self.h, self.drop, self.bare = page, house, drop, bare

    def wire(self, *pts):
        self.page.draw_polyline(pts, color=self.h.wire, width=self.h.wire_w)

    def dot(self, c):
        self.page.draw_circle(c, 1.5, color=self.h.dot, fill=self.h.dot, width=0.24)

    def pin(self, ref: str, num: str, hot, body):
        """A pin line from its hot end to the body, spanned exactly by its invisible anchor."""
        tok = sp.pin_token(ref, num)
        if tok not in self.bare:
            self.page.draw_line(hot, body, color=(0, 0, 0), width=0.72)
        if tok not in self.drop:
            self.anchor(tok, hot, body)

    def anchor(self, tok: str, a, b):
        """An invisible word whose box runs exactly from `a` to `b`."""
        L = math.dist(a, b)
        fs = L / pymupdf.get_text_length(tok, fontname="cour", fontsize=1)
        off = fs * (COUR.ascender + COUR.descender) / 2
        if a[1] == b[1]:
            self.page.insert_text((min(a[0], b[0]), a[1] + off), tok, fontname="cour", fontsize=fs, render_mode=3)
        else:
            self.page.insert_text((a[0] + off, max(a[1], b[1])), tok, fontname="cour", fontsize=fs,
                                  render_mode=3, rotate=90)

    def resistor(self, ref: str, a, vertical: bool = False):
        """Two-pin part: pin 1's hot end at `a`, 10 pt pins, a 20 pt body; returns pin 2's hot end."""
        x, y = a
        if vertical:
            self.pin(ref, "1", (x, y), (x, y + 10))
            self.page.draw_rect((x - 4, y + 10, x + 4, y + 30), color=(0, 0, 0), width=0.72)
            self.pin(ref, "2", (x, y + 40), (x, y + 30))
            self.designator(ref, (x + 6, y + 22))
            return (x, y + 40)
        self.pin(ref, "1", (x, y), (x + 10, y))
        self.page.draw_rect((x + 10, y - 4, x + 30, y + 4), color=(0, 0, 0), width=0.72)
        self.pin(ref, "2", (x + 40, y), (x + 30, y))
        self.designator(ref, (x + 14, y - 6))
        return (x + 40, y)

    def designator(self, ref: str, at):
        self.page.insert_text(at, "CO" + sp.enc(ref), fontname="cour", fontsize=3, render_mode=3)
        self.page.insert_text(at, ref, fontname="helv", fontsize=4)

    def label(self, name: str, at, anchor: bool = True):
        """Net label: the bottom of its text box on the wire, text starting at `at`."""
        base = (at[0], at[1] + HELV.descender * FS)
        if anchor:
            self.page.insert_text(base, "NL" + sp.enc(name), fontname="cour", fontsize=FS, render_mode=3)
        self.page.insert_text(base, name, fontname="helv", fontsize=FS, color=self.h.label)

    def vlabel(self, name: str, at):
        """A net label reading upward: the bottom of its glyphs (their right side) on a vertical wire."""
        base = (at[0] + HELV.descender * FS, at[1])
        self.page.insert_text(base, "NL" + sp.enc(name), fontname="cour", fontsize=FS, render_mode=3, rotate=90)
        self.page.insert_text(base, name, fontname="helv", fontsize=FS, color=self.h.label, rotate=90)

    def ground(self, at, name: str | None = "GND"):
        x, y = at
        c, w = self.h.power, 0.72
        self.page.draw_line((x, y), (x, y + 5), color=c, width=w)
        for i, half in enumerate((6, 4, 2)):
            self.page.draw_line((x - half, y + 5 + 2 * i), (x + half, y + 5 + 2 * i), color=c, width=w)
        if name:
            self.page.insert_text((x - 8, y + 17), name, fontname="helv", fontsize=FS, color=c)

    def port(self, name: str, left_mid):
        x, y = left_mid
        pts = [(x, y - 4), (x + 34, y - 4), (x + 40, y), (x + 34, y + 4), (x, y + 4)]
        self.page.draw_polyline(pts, color=self.h.port_stroke, fill=self.h.port_fill, width=0.24, closePath=True)
        self.page.insert_text((x + 3, y + 2), name, fontname="helv", fontsize=FS, color=self.h.port_stroke)

    def supply(self, at, name: str | None):
        x, y = at
        c, w = self.h.power, 0.72
        self.page.draw_line((x, y), (x, y - 5), color=c, width=w)
        self.page.draw_line((x - 6, y - 5), (x + 6, y - 5), color=c, width=w)
        if name:
            self.page.insert_text((x - 8, y - 8), name, fontname="helv", fontsize=FS, color=c)


def draw_main(S: Sheet, wires: bool = True, bridge: bool = False) -> None:
    pg = S.page
    pg.draw_rect((200, 100, 260, 180), color=(0, 0, 0), width=0.72)  # U1's body
    S.pin("U1", "1", (180, 120), (200, 120))
    S.pin("U1", "2", (180, 160), (200, 160))
    S.pin("U1", "3", (280, 120), (260, 120))
    S.pin("U1", "4", (280, 160), (260, 160))
    S.designator("U1", (205, 95))
    for num, at in (("1", (185, 117)), ("2", (185, 157)), ("3", (268, 117)), ("4", (268, 157))):
        pg.insert_text(at, num, fontname="helv", fontsize=4)  # pin numbers: black text, never labels
    S.resistor("R1", (60, 120))                      # R1-2 hot at (100, 120)
    S.resistor("R2", (340, 140), vertical=True)      # R2-1 (340, 140), R2-2 (340, 180)
    S.resistor("R3", (400, 120))                     # R3-1 (400, 120), R3-2 (440, 120)
    S.resistor("R4", (120, 220), vertical=True)      # R4-1 (120, 220), R4-2 (120, 260)
    S.resistor("R5", (20, 190))                      # R5-2 (60, 190)
    S.resistor("R6", (60, 300))                      # R6-1 (60, 300), R6-2 (100, 300)
    S.resistor("R7", (150, 320), vertical=True)      # R7-1 (150, 320)
    if not wires:
        return
    S.wire((180, 120), (100, 120))                   # SIG: U1-1 .. R1-2, named by a label
    S.label("SIG", (120, 120))
    S.label("LBLPIN", (60, 300))                     # a label right on R6-1's hot end, no wire
    S.wire((280, 120), (400, 120))                   # T-junction: U1-3, R3-1 and, by the T, R2-1
    S.wire((340, 120), (340, 140))
    S.dot((340, 120))                                # the dot a T gets drawn with (the T connects without it)
    S.wire((340, 180), (340, 200))                   # grounds: R2-2, U1-4, R4-2 (that one's name hidden)
    S.ground((340, 200))
    S.wire((280, 160), (300, 160), (300, 200))
    S.ground((300, 200))
    S.wire((120, 260), (120, 280))
    S.ground((120, 280), name=None)
    S.wire((440, 120), (480, 120))                   # R3-2 to the VOUT port, onto the middle of its edge
    S.port("VOUT", (480, 120))
    S.wire((180, 160), (120, 160), (120, 220))       # U1-2 .. R4-1, crossed below by ...
    S.wire((60, 190), (160, 190))                    # ... R5-2's wire, with no dot: must not connect
    S.label("XNET", (135, 190))
    S.wire((100, 300), (200, 300))                   # R6-2's wire crosses R7-1's, with a junction dot: connects
    S.wire((150, 280), (150, 320))
    S.dot((150, 300))
    S.label("DOTNET", (160, 300))
    if bridge:                                       # a wire the netlist does not have: SIG joined to XNET
        S.wire((100, 120), (100, 150), (60, 150), (60, 190))


def draw_aux(S: Sheet, wires: bool = True) -> None:
    S.resistor("C1", (100, 60), vertical=True)       # C1-1 (100, 60), C1-2 (100, 100)
    if wires:
        S.wire((100, 60), (100, 40), (160, 40))
        S.vlabel("VOUT", (100, 58))
        S.port("VOUT", (160, 40))
        S.wire((100, 100), (100, 120))
        S.ground((100, 120))


SHEETS = {
    "Main": {"page": 1, "components": {
        "U1": ["U1-1", "U1-2", "U1-3", "U1-4"], **{r: [f"{r}-1", f"{r}-2"] for r in
                                                  ("R1", "R2", "R3", "R4", "R5", "R6", "R7")}},
     "nets": {
        "SIG": {"pins": ["U1-1", "R1-2"], "labels": 1},
        "NetR1_1": {"pins": ["R1-1"]},
        "NetU1_2": {"pins": ["U1-2", "R4-1"]},
        "NetU1_3": {"pins": ["U1-3", "R2-1", "R3-1"]},
        "GND": {"pins": ["U1-4", "R2-2", "R4-2"]},
        "VOUT": {"pins": ["R3-2"], "ports": 1},
        "XNET": {"pins": ["R5-2"], "labels": 1},
        "NetR5_1": {"pins": ["R5-1"]},
        "LBLPIN": {"pins": ["R6-1"], "labels": 1},
        "DOTNET": {"pins": ["R6-2", "R7-1"], "labels": 1},
        "NetR7_2": {"pins": ["R7-2"]},
    }},
    "Aux": {"page": 2, "components": {"C1": ["C1-1", "C1-2"]}, "nets": {
        "VOUT": {"pins": ["C1-1"], "ports": 1, "labels": 1},
        "GND": {"pins": ["C1-2"]},
    }},
}


def toc(sheets: dict) -> list[list]:
    rows = [[1, "Schematic Prints", 1], [2, "Top.SchDoc(Top)", 1]]
    for name, S in sheets.items():
        pg = S["page"]
        rows.append([3, f"{name}.SchDoc({name})", pg])
        rows.append([4, "Components", pg])
        for ref, pins in S["components"].items():
            rows += [[5, ref, pg]] + [[6, p, pg] for p in pins]
        rows.append([4, "Nets", pg])
        for net, N in S["nets"].items():
            rows.append([5, net, pg])
            rows += [[6, "Pins", pg]] + [[7, p, pg] for p in N["pins"]]
            for kind, key in (("NetLabels", "labels"), ("Ports", "ports")):
                if N.get(key):
                    rows += [[6, kind, pg]] + [[7, net, pg] for _ in range(N[key])]
    return rows


def build(path: Path, house: House = ALT, *, sheets: dict | None = None, drop: set[str] = frozenset(),
          bare: set[str] = frozenset(), wires: bool = True, bridge: bool = False) -> Path:
    """`drop`: pin anchors not written; `bare`: pin lines not drawn (their anchors stay)."""
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=600, height=400)
    draw_main(Sheet(doc[0], house, set(drop), set(bare)), wires, bridge)
    draw_aux(Sheet(doc[1], house, set(drop), set(bare)), wires)
    doc.set_toc(toc(sheets or SHEETS))
    doc.save(path)
    doc.close()
    return path


@pytest.fixture()
def pdf(tmp_path) -> Path:
    return build(tmp_path / "board.pdf")


def outline_of(path: Path) -> dict:
    with pymupdf.open(path) as doc:
        return sp.read_outline(doc.get_toc(simple=True))


def net_of(T: dict, pid: str) -> dict:
    return next(n for n in T["nets"] if pid in n["pins"])


# ---------------------------------------------------------------- the trace

def test_anchors_are_render_mode_3_and_never_visible_words(pdf):
    with pymupdf.open(pdf) as doc:
        page = doc[0]
        kinds = {sp_["type"] for sp_ in page.get_texttrace() if sp_["chars"] and chr(sp_["chars"][0][0]) == "P"}
        anchors, words = sp.page_text_layer(page)
    assert 3 in kinds
    assert "PIU101" in anchors and "COU1" in anchors and "NLSIG" in anchors
    assert not any(w[4].startswith(("PI", "CO", "NL")) for w in words)
    x0, y0, x1, y1 = anchors["PIU101"][0]
    assert (round(x0), round(x1), round((y0 + y1) / 2)) == (180, 200, 120)  # the anchor spans its pin line


def test_trace_wires_junctions_labels_ports_power(pdf):
    tr = geom.trace(pdf, outline_of(pdf))
    assert tr["sheets"] == {"Main": 1, "Aux": 2}
    T = tr["pages"][1]
    assert T["traced"] and not T["unanchored"]
    # T-junction: the stub's end on the middle of the other wire connects
    assert net_of(T, "U1-3")["pins"] == ["R2-1", "R3-1", "U1-3"]
    # a crossing with no endpoint and no dot never connects
    assert net_of(T, "U1-2")["pins"] == ["R4-1", "U1-2"]
    assert net_of(T, "R5-2")["pins"] == ["R5-2"] and net_of(T, "R5-2")["labels"] == ["XNET"]
    # a junction dot on a crossing does
    assert net_of(T, "R6-2")["pins"] == ["R6-2", "R7-1"] and net_of(T, "R6-2")["labels"] == ["DOTNET"]
    # labels on a wire and on a pin end
    assert net_of(T, "U1-1")["labels"] == ["SIG"] and net_of(T, "R6-1")["labels"] == ["LBLPIN"]
    # three ground symbols, one with its name hidden, are one net by name
    g = net_of(T, "U1-4")
    assert g["pins"] == ["R2-2", "R4-2", "U1-4"] and g["power"] == ["GND"]
    assert T["counts"]["power_ports"] == 3 and T["counts"]["power_ports_inferred_name"] == 1
    # the port joins what touches the middle of its edge, and names it
    assert net_of(T, "R3-2")["ports"] == ["VOUT"] and T["counts"]["ports_connected"] == 1
    # pin numbers (black text) never become labels
    assert not any(n["labels"] and n["labels"][0].isdigit() for n in T["nets"])
    # the second sheet: a two-sheet net carries the same port name on both pages
    A = tr["pages"][2]
    assert net_of(A, "C1-1")["ports"] == ["VOUT"] and net_of(A, "C1-2")["power"] == ["GND"]
    assert net_of(A, "C1-1")["labels"] == ["VOUT"]  # a label reading upward, on a vertical wire


def quarter(page, start, corner, end, **style) -> None:
    """A quarter arc from `start` to `end`, both next to `corner` of the square around it."""
    k = 0.5523
    c1, c2 = ([p[i] + k * (corner[i] - p[i]) for i in (0, 1)] for p in (start, end))
    page.draw_bezier(start, c1, c2, end, **style)


HOP = 2.15


def hopping(S: Sheet, a, b, at: tuple[float, ...], *, arcs: int = 2, width: float | None = None, gap: float = HOP) -> None:
    """A straight wire from `a` to `b` that hops at each distance in `at`, the hops bulging to one side."""
    L = math.dist(a, b)
    u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)

    def P(t: float, off: float = 0.0):
        return (a[0] + u[0] * t + u[1] * off, a[1] + u[1] * t - u[0] * off)

    style = {"color": S.h.wire, "width": S.h.wire_w if width is None else width}
    start = 0.0
    for t in at:
        S.wire(P(start), P(t - gap))
        for side in (-1, 1)[:arcs]:
            quarter(S.page, P(t + side * HOP), P(t + side * HOP, HOP), P(t, HOP), **style)
        start = t + gap
    S.wire(P(start), P(L))


HOP_NETS = {"NetR61_2": ["R61-2", "R62-1"], "NetR63_2": ["R63-2", "R64-1"], "NetR65_2": ["R65-2", "R66-1"],
            **{f"Net{r}_{p}": [f"{r}-{p}"] for r, p in (("R61", 1), ("R62", 2), ("R63", 1), ("R64", 2), ("R65", 1), ("R66", 2))}}


def build_hops(path: Path, *, vertical: bool = False, at: tuple[float, ...] = (60, 80), junction: bool = False, **kw) -> Path:
    """R61 to R62 by a wire that hops over R63-R64's wire at 60 and R65-R66's at 80; `junction` ties R67 to it 3 pt
    before the first hop. `vertical` turns the whole drawing on its side."""
    doc = pymupdf.open()
    S = Sheet(doc.new_page(width=600, height=600), ALT, set(), set())
    turn = (lambda x, y: (y, x)) if vertical else (lambda x, y: (x, y))

    def part(ref: str, x: float, y: float, along: bool) -> None:
        S.resistor(ref, turn(x, y), vertical=along == vertical)

    part("R61", 100, 200, True)                          # R61-2 at x 140
    part("R62", 280, 200, True)
    hopping(S, turn(140, 200), turn(280, 200), at, **kw)
    for (top, bottom), x in ((("R63", "R64"), 200), (("R65", "R66"), 220)):
        part(top, x, 100, False)
        part(bottom, x, 260, False)
        S.wire(turn(x, 140), turn(x, 260))
    nets = copy.deepcopy(HOP_NETS)
    if junction:
        x = 140 + at[0] - HOP - 3
        part("R67", x, 240, False)
        S.wire(turn(x, 200), turn(x, 240))
        S.dot(turn(x, 200))
        nets["NetR61_2"].append("R67-1")
        nets["NetR67_2"] = ["R67-2"]
    refs = sorted({p.split("-")[0] for ps in nets.values() for p in ps})
    doc.set_toc(toc({"Hops": {"page": 1, "components": {r: [f"{r}-1", f"{r}-2"] for r in refs},
                              "nets": {n: {"pins": ps} for n, ps in nets.items()}}}))
    doc.save(path)
    doc.close()
    return path


@pytest.mark.parametrize("vertical", [False, True])
@pytest.mark.parametrize("junction", [False, True])
def test_a_wire_that_hops_over_others_is_one_wire_and_joins_none_of_them(tmp_path, vertical, junction):
    p = build_hops(tmp_path / "hops.pdf", vertical=vertical, junction=junction)
    T = geom.trace(p, outline_of(p))["pages"][1]
    assert net_of(T, "R61-2")["pins"] == ["R61-2", "R62-1"] + ["R67-1"] * junction
    assert net_of(T, "R63-2")["pins"] == ["R63-2", "R64-1"] and net_of(T, "R65-2")["pins"] == ["R65-2", "R66-1"]
    assert T["counts"]["wire_hops"] == 2
    nl, _ = sp.parse(p, "T")
    assert {n["crosscheck"] for n in nl["nets"].values()} == {"agree"} and disputed(nl) == []


@pytest.mark.parametrize("case,kw", [
    ("a bare gap of a hop's size", {"arcs": 0}), ("a bare gap of 7.2 pt", {"arcs": 0, "gap": 3.6}), ("one arc of the two", {"arcs": 1}),
    ("thin arcs", {"width": 0.24}), ("arcs that stop short of the wire", {"gap": 3.6})])
def test_only_two_arcs_in_the_wire_style_from_end_to_end_bridge_a_gap(tmp_path, case, kw):
    p = build_hops(tmp_path / "gap.pdf", **kw)
    T = geom.trace(p, outline_of(p))["pages"][1]
    assert net_of(T, "R61-2")["pins"] == ["R61-2"] and net_of(T, "R62-1")["pins"] == ["R62-1"]
    assert T["counts"]["wire_hops"] == 0


def test_a_circle_around_a_crossing_is_no_hop(tmp_path):
    # four arcs in the wire style, on two wires that cross plainly, each in one piece: nothing is joined
    p = build(tmp_path / "ring.pdf")
    doc = pymupdf.open(p)
    x, y, r = 120, 190, HOP
    ring = [(x - r, y), (x, y - r), (x + r, y), (x, y + r)]
    for a, b in zip(ring, ring[1:] + ring[:1]):
        quarter(doc[0], a, (a[0] + b[0] - x, a[1] + b[1] - y), b, color=ALT.wire, width=ALT.wire_w)
    doc.saveIncr()
    doc.close()
    T = geom.trace(p, outline_of(p))["pages"][1]
    assert T["counts"]["wire_hops"] == 0
    assert net_of(T, "U1-2")["pins"] == ["R4-1", "U1-2"] and net_of(T, "R5-2")["pins"] == ["R5-2"]


def build_unnamed(path: Path, *, joined: bool = False, mark: bool = False) -> Path:
    """C51-2 and C52-2 on named grounds, C53-2 by a short wire on a sideways ground symbol with no name. `joined` wires
    R51-1, on a net of its own, to C53-2; `mark` puts a no-connect marker on C54-2, the only pin of its net and right
    on another unnamed symbol."""
    doc = pymupdf.open()
    S = Sheet(doc.new_page(width=600, height=400), ALT, set(), set())

    def sideways(x: float, y: float) -> None:
        S.page.draw_line((x, y), (x + 5, y), color=ALT.power, width=0.72)
        for i, half in enumerate((6, 4, 2)):
            S.page.draw_line((x + 5 + 2 * i, y - half), (x + 5 + 2 * i, y + half), color=ALT.power, width=0.72)

    for ref, x in (("C51", 100), ("C52", 160)):
        S.resistor(ref, (x, 100), vertical=True)
        S.wire((x, 140), (x, 160))
        S.ground((x, 160))
    S.resistor("C53", (260, 100))
    S.wire((300, 100), (312, 100))
    sideways(312, 100)
    nets = {"GND": ["C51-2", "C52-2", "C53-2"], **{f"Net{r}_1": [f"{r}-1"] for r in ("C51", "C52", "C53")}}
    refs = ["C51", "C52", "C53"]
    if joined:
        S.resistor("R51", (300, 60), vertical=False)
        S.wire((300, 60), (300, 100))
        nets |= {"NetR51_1": ["R51-1"], "NetR51_2": ["R51-2"]}
        refs.append("R51")
    if mark:
        S.resistor("C54", (260, 200))
        sideways(300, 200)
        for d in (-2.9, 2.9):
            S.page.draw_line((297.1, 200 - d), (302.9, 200 + d), color=(1.0, 0.0, 0.0), width=0.24)
        nets |= {"NetC54_1": ["C54-1"], "NetC54_2": ["C54-2"]}
        refs.append("C54")
    doc.set_toc(toc({"Gnd": {"page": 1, "components": {r: [f"{r}-1", f"{r}-2"] for r in refs},
                             "nets": {n: {"pins": ps} for n, ps in nets.items()}}}))
    doc.save(path)
    doc.close()
    return path


def test_a_pad_on_an_unnamed_power_symbol_is_an_unknown_connection_and_no_split(tmp_path):
    p = build_unnamed(tmp_path / "g.pdf")
    T = geom.trace(p, outline_of(p))["pages"][1]
    assert net_of(T, "C53-2") == {"pins": ["C53-2"], "labels": [], "ports": [], "power": [], "power_unnamed": True}
    assert T["counts"]["power_ports_unnamed"] == 1
    nl, _ = sp.parse(p, "T")
    marks = {f"{r}-{n}": P["crosscheck"] for r, C in nl["components"].items() for n, P in C["pins"].items()}
    assert marks.pop("C53-2") == "geometry-missing" and set(marks.values()) == {"agree"}
    assert nl["nets"]["GND"]["crosscheck"] == "geometry-missing" and disputed(nl) == []
    assert not any(i.startswith("geometry disagrees") for i in nl["issues"])


def test_a_pin_of_another_net_on_the_unnamed_symbol_is_still_a_conflict(tmp_path):
    nl, _ = sp.parse(build_unnamed(tmp_path / "g.pdf", joined=True), "T")
    assert nl["components"]["C53"]["pins"]["2"]["crosscheck"] == nl["components"]["R51"]["pins"]["1"]["crosscheck"] == "disagree"
    assert disputed(nl) == ["C53-2"] and nl["nets"]["GND"]["crosscheck"] == "disagree"


def test_a_marker_on_a_pin_that_meets_an_unnamed_power_symbol_is_no_no_connect(tmp_path):
    nl, _ = sp.parse(build_unnamed(tmp_path / "g.pdf", mark=True), "T")
    assert not any("no_connect" in P for C in nl["components"].values() for P in C["pins"].values())
    assert any("no-connect marker on net NetC54_2" in i and i.endswith("connects to a power symbol with no name") for i in nl["issues"])


def test_hot_ends_and_pin_confidence(pdf):
    T = geom.trace(pdf, outline_of(pdf))["pages"][1]
    P = T["pins"]
    assert P["R2-1"]["at"] == [340.0, 140.0] and P["R2-2"]["at"] == [340.0, 180.0]  # vertical pins
    assert P["U1-3"]["at"] == [280.0, 120.0]
    assert P["U1-3"]["conf"] == "high" and P["U1-3"]["basis"] == ["anchor", "pin-line", "hot-touch"]
    # an unconnected pin: its hot end is the end away from the body, with less confidence
    assert P["R1-1"]["at"] == [60.0, 120.0] and P["R1-1"]["conf"] == "medium" and "hot-body" in P["R1-1"]["basis"]


def test_unanchored_pin_is_reported(tmp_path):
    p = build(tmp_path / "b.pdf", drop={"PIR301"})
    T = geom.trace(p, outline_of(p))["pages"][1]
    assert T["unanchored"] == ["R3-1"] and "R3-1" not in T["pins"] and T["counts"]["pins_unanchored"] == 1
    assert net_of(T, "U1-3")["pins"] == ["R2-1", "U1-3"]


def test_a_pin_with_no_pin_line_takes_the_wire_end_inside_its_anchor(tmp_path):
    p = build(tmp_path / "b.pdf", bare={"PIR301"})
    T = geom.trace(p, outline_of(p))["pages"][1]
    assert T["pins"]["R3-1"]["at"] == [400.0, 120.0] and T["pins"]["R3-1"]["conf"] == "medium"
    assert T["pins"]["R3-1"]["basis"] == ["anchor", "anchor-box-wire-end"]
    assert net_of(T, "U1-3")["pins"] == ["R2-1", "R3-1", "U1-3"]


def test_without_an_outline_pins_are_named_from_the_tokens(pdf):
    tr = geom.trace(pdf)
    assert tr["sheets"] == {"page1": 1, "page2": 2}
    T = tr["pages"][1]
    assert net_of(T, "U1-3")["pins"] == ["R2-1", "R3-1", "U1-3"]
    assert T["pins"]["U1-3"]["basis"][0] == "anchor-decoded"


def squashed(page, tok: str, at, height: float, width: float) -> None:
    """An anchor on a vertical pin as the EDA tool writes it: upright text, `height` tall and squashed to `width`."""
    x, bottom = at
    fs = height / (COUR.ascender - COUR.descender)
    m = pymupdf.Matrix(width / pymupdf.get_text_length(tok, fontname="cour", fontsize=fs), 1)
    p = pymupdf.Point(x - width / 2, bottom + COUR.descender * fs)
    page.insert_text(p, tok, fontname="cour", fontsize=fs, render_mode=3, morph=(p, m))


@pytest.mark.parametrize("tok", ["PIX110A3", "PIX1110A3", "PIX20011", "PIX10A3", "PIX2202200"])
def test_a_squashed_anchor_keeps_its_repeated_characters(tmp_path, tok):
    doc = pymupdf.open()
    squashed(doc.new_page(width=600, height=400), tok, (100, 200), 24, 1.2)
    doc.save(tmp_path / "a.pdf")
    doc.close()
    with pymupdf.open(tmp_path / "a.pdf") as doc:
        anchors, words = sp.page_text_layer(doc[0])
    assert set(anchors) == {tok} and words == []
    x0, _, x1, _ = anchors[tok][0]
    assert abs(x0 - 99.4) < 0.1 and abs(x1 - 100.6) < 0.1       # a restored last glyph is in the box too


def test_a_glyph_printed_twice_in_one_place_is_one_character():
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    squashed(page, "PIX110A3", (100, 200), 24, 1.2)
    xref = page.get_contents()[0]
    text = doc.xref_stream(xref)
    assert text.count(b"3131") == 1                 # the second 1 goes back over the first: fake bold
    doc.update_stream(xref, text.replace(b"3131", b"31>590<31"))
    assert set(sp.page_text_layer(doc[0])[0]) == {"PIX10A3"}


def test_a_squashed_pin_of_x11_is_not_read_as_the_same_pin_of_x1(tmp_path):
    doc = pymupdf.open()
    S = Sheet(doc.new_page(width=600, height=400), ALT, set(), set())
    for ref, x in (("X11", 100), ("X1", 300)):      # X11 first: its shortened word would be the first X1-A3 box
        S.page.draw_rect((x - 10, 124, x + 40, 160), color=(0, 0, 0), width=0.72)
        for pin, px in (("A3", x), ("A4", x + 30)):
            S.page.draw_line((px, 100), (px, 124), color=(0, 0, 0), width=0.72)
            squashed(S.page, sp.pin_token(ref, pin), (px, 124), 24, 1.2)
        S.wire((x, 100), (x, 80), (x + 30, 80), (x + 30, 100))
    parts = {r: [f"{r}-A3", f"{r}-A4"] for r in ("X11", "X1")}
    p = tmp_path / "x.pdf"
    doc.set_toc(toc({"Conn": {"page": 1, "components": parts, "nets": {f"LOOP{r[1:]}": {"pins": ps} for r, ps in parts.items()}}}))
    doc.save(p)
    doc.close()
    T = geom.trace(p, outline_of(p))["pages"][1]
    assert T["unanchored"] == []
    assert {k: v["at"] for k, v in T["pins"].items()} == {
        "X11-A3": [100.0, 100.0], "X11-A4": [130.0, 100.0], "X1-A3": [300.0, 100.0], "X1-A4": [330.0, 100.0]}
    nl, _ = sp.parse(p, "T")
    assert {n["crosscheck"] for n in nl["nets"].values()} == {"agree"}


# ---------------------------------------------------------------- the house style

def test_detection_on_the_default_style(pdf):
    tr = geom.trace(pdf, outline_of(pdf))
    assert all(v.startswith("detected") for v in tr["style_basis"].values()), tr["style_basis"]
    assert tr["style"]["wire_rgb"] == [0.0, 0.0, 0.502] and tr["style"]["wire_width"] == 0.72


def test_another_house_style_is_detected_not_assumed(tmp_path):
    p = build(tmp_path / "other.pdf", OTHER)
    ol = outline_of(p)
    # with the defaults alone, nothing in this drawing is a wire
    fixed = geom.trace(p, ol, detect=False)
    assert fixed["pages"][1]["counts"]["wire_segments"] == 0 and not fixed["pages"][1]["traced"]
    tr = geom.trace(p, ol)
    st = tr["style"]
    assert st["wire_rgb"] == list(OTHER.wire) and st["wire_width"] == OTHER.wire_w
    assert st["power_rgb"] == list(OTHER.power) and st["port_fill_rgb"] == list(OTHER.port_fill)
    assert [list(c) for c in st["label_rgbs"]] == [list(OTHER.label)]
    xc = geom.crosscheck(ol, tr)
    assert xc["counts"]["sheet_nets_disagree"] == 0 and xc["counts"]["sheet_nets_agree"] == 13
    # an explicit style is the other door
    style = replace(geom.ALTIUM, wire_rgb=OTHER.wire, wire_width=OTHER.wire_w)
    assert geom.trace(p, ol, style=style, detect=False)["pages"][1]["counts"]["wire_segments"] > 0


# ---------------------------------------------------------------- the cross-check in `schematic`

def test_schematic_crosscheck_agrees(pdf):
    nl, _bom = sp.parse(pdf, "T", "board.pdf")
    assert nl["method"] == "smartpdf-outline+geometry"
    g = nl["counts"]["geometry"]
    assert g["sheet_nets"] == g["sheet_nets_agree"] == 13 and g["false_pairs"] == g["missed_pairs"] == 0
    assert g["nets_agree"] == 11 and g["pins_agree"] == 20 and g["pin_conf_high"] >= 14
    assert all(N["crosscheck"] == "agree" for N in nl["nets"].values())
    assert all(P["crosscheck"] == "agree" for C in nl["components"].values() for P in C["pins"].values())
    # the two-sheet net rolls up both sheets
    assert nl["nets"]["VOUT"]["pins"] == ["C1-1", "R3-2"] and nl["nets"]["VOUT"]["crosscheck"] == "agree"
    assert not any(i.startswith("geometry") for i in nl["issues"])


def test_disagreements_are_issues_and_never_change_the_netlist(tmp_path):
    # the drawing has a wire the netlist lacks: SIG and XNET joined (false pairs)
    p = build(tmp_path / "bridge.pdf", bridge=True)
    nl, _ = sp.parse(p, "T")
    assert nl["method"] == "smartpdf-outline"
    assert nl["nets"]["SIG"]["pins"] == ["R1-2", "U1-1"] and nl["nets"]["XNET"]["pins"] == ["R5-2"]
    assert nl["nets"]["SIG"]["crosscheck"] == nl["nets"]["XNET"]["crosscheck"] == "disagree"
    assert nl["components"]["R5"]["pins"]["2"]["crosscheck"] == "disagree"
    assert nl["nets"]["GND"]["crosscheck"] == "agree"
    g = nl["counts"]["geometry"]
    assert g["false_pairs"] == 2 and g["missed_pairs"] == 0 and g["sheet_nets_disagree"] == 2
    iss = [i for i in nl["issues"] if i.startswith("geometry disagrees on net XNET")]
    assert len(iss) == 1 and "page 1" in iss[0] and "R1-2(100.0, 120.0) of SIG" in iss[0]
    # the netlist says a pin is on a net the drawing never reaches (a missed pair)
    sheets = copy.deepcopy(SHEETS)
    sheets["Main"]["nets"]["NetU1_2"]["pins"].append("R5-2")
    del sheets["Main"]["nets"]["XNET"]
    nl, _ = sp.parse(build(tmp_path / "split.pdf", sheets=sheets), "T")
    assert nl["nets"]["NetU1_2"]["crosscheck"] == "disagree" and nl["counts"]["geometry"]["missed_pairs"] == 2
    assert any("NetU1_2" in i and "split into" in i and "R5-2(60.0, 190.0)" in i for i in nl["issues"])


def disputed(nl: dict) -> list[str]:
    assert all(P.get("disputed", True) is True for C in nl["components"].values() for P in C["pins"].values())
    return [f"{ref}-{pin}" for ref, C in nl["components"].items() for pin, P in C["pins"].items() if "disputed" in P]


def test_a_dispute_marks_the_pins_it_is_about_and_not_their_whole_net(tmp_path, pdf):
    nl, _ = sp.parse(pdf, "T")
    assert disputed(nl) == [] and nl["counts"]["geometry"]["pins_disputed"] == 0
    # the netlist puts one pin on ground that the drawing wires to R4: every ground pin of the sheet reads
    # `disagree`, one is disputed, and R4-1, alone on its own net, is not
    sheets = copy.deepcopy(SHEETS)
    N = sheets["Main"]["nets"]
    N["GND"]["pins"].append("U1-2")
    N["NetU1_2"]["pins"].remove("U1-2")
    nl, _ = sp.parse(build(tmp_path / "ground.pdf", sheets=sheets), "T")
    assert [nl["components"][r]["pins"][p]["crosscheck"] for r, p in (("U1", "2"), ("U1", "4"), ("R2", "2"))] == ["disagree"] * 3
    assert disputed(nl) == ["U1-2"] and nl["counts"]["geometry"]["pins_disputed"] == 1
    # a net split one to one: nothing says which half is wrong
    sheets = copy.deepcopy(SHEETS)
    sheets["Main"]["nets"]["NetR7_2"]["pins"].append("R1-1")
    del sheets["Main"]["nets"]["NetR1_1"]
    nl, _ = sp.parse(build(tmp_path / "halves.pdf", sheets=sheets), "T")
    assert disputed(nl) == ["R1-1", "R7-2"]
    # two nets the drawing joins: the pins of the smaller one
    nl, _ = sp.parse(build(tmp_path / "bridge.pdf", bridge=True), "T")
    assert disputed(nl) == ["R5-2"]


def cross(nets: dict[str, list[str]], traced: list[list[str]], low: set[str] = frozenset(), stacks: tuple = ()) -> dict:
    """The cross-check of a one-page outline (net -> pins) and a trace given as groups of pins; the pins of each of
    `stacks` are drawn on one point."""
    pins = {p: {"at": [10.0 * i, 0.0], "conf": "low" if p in low else "high", "part": p.split("-")[0]}
            for i, p in enumerate(p for g in traced for p in g)}
    for stack in stacks:
        for p in stack:
            pins[p]["at"] = pins[stack[0]]["at"]
    T = {"traced": True, "unanchored": [], "pins": pins,
         "nets": [{"pins": g, "labels": [], "ports": [], "power": []} for g in traced]}
    return geom.crosscheck({"S": {"nets": {n: {"pins": ps} for n, ps in nets.items()}}}, {"sheets": {"S": 1}, "pages": {1: T}})


def test_the_disputed_pins_of_joined_nets_and_of_a_pin_with_no_position():
    a, b = ["R1-1", "R2-1"], ["R3-1", "R4-1"]
    assert cross({"A": a, "B": b}, [a + b])["disputed"] == a + b                    # a tie: both nets
    assert cross({"A": a + ["R5-1"], "B": b}, [a + ["R5-1"] + b])["disputed"] == b
    bad = cross({"A": a + ["R5-1"], "B": b}, [a, ["R5-1"] + b])
    assert bad["disputed"] == ["R5-1"] and bad["pins"]["R1-1"] == bad["pins"]["R3-1"] == "disagree"
    # the same wrong pin with low confidence is no evidence, against its own net or the one it was traced to
    low = cross({"A": a + ["R5-1"], "B": b}, [a, ["R5-1"] + b], low={"R5-1"})
    assert low["disputed"] == [] and low["issues"] == []
    assert low["pins"] == {**{p: "agree" for p in a + b}, "R5-1": "geometry-missing"}
    assert low["nets"] == {"A": "geometry-missing", "B": "agree"}


def test_pads_of_one_net_stacked_on_one_point_are_evidence_and_one_vote():
    q = ["Q1-5", "Q1-6", "Q1-7"]
    xc = cross({"DRN": q + ["R1-1"], "SRC": ["Q1-1"]}, [q + ["R1-1"], ["Q1-1"]], stacks=(q,))
    assert set(xc["pins"].values()) == set(xc["nets"].values()) == {"agree"} and xc["disputed"] == []
    # on two nets, or on none, the stack has no position to go by
    for nets in ({"DRN": q[:2] + ["R1-1"], "SRC": [q[2]]}, {"DRN": q[:2] + ["R1-1"]}):
        xc = cross(nets, [q + ["R1-1"]], stacks=(q,))
        assert {xc["pins"][p] for ps in nets.values() for p in ps if p != "R1-1"} == {"geometry-missing"}
        assert xc["disputed"] == [] and xc["issues"] == []
    # a stack is drawn once: against two other points it is the odd one, against a single one nothing says which is
    assert cross({"DRN": q + ["R1-1", "R2-1"]}, [q, ["R1-1", "R2-1"]], stacks=(q,))["disputed"] == q
    assert cross({"DRN": q + ["R1-1"]}, [q, ["R1-1"]], stacks=(q,))["disputed"] == q + ["R1-1"]


def test_a_net_the_trace_broke_into_many_pieces_disputes_no_pin_by_the_split_alone():
    pins = [f"C{i}-2" for i in range(1, 41)]
    cuts = [0, 5, 9, 13, 16, 19, 22, 24, 26, 28, 30, *range(31, 41)]                # 40 pins in groups of 5 to 1
    groups = [pins[i:j] for i, j in zip(cuts, cuts[1:])]
    xc = cross({"GND": pins}, groups)
    assert xc["disputed"] == [] and xc["nets"]["GND"] == "disagree"
    # a piece that also holds another net's pins is still weighed against that net, by its size there
    xc = cross({"GND": pins, "S1": ["R1-1", "R2-1"], "S2": ["R3-1"]}, [groups[0] + ["R3-1"], *groups[1:-1], groups[-1] + ["R1-1", "R2-1"]])
    assert xc["disputed"] == ["C40-2", "R3-1"]
    # once one group holds half of the net, the pins outside it are the odd ones
    assert cross({"GND": pins}, [pins[:20], *([p] for p in pins[20:])])["disputed"] == pins[20:]


def test_geometry_missing_is_not_a_disagreement(tmp_path):
    nl, _ = sp.parse(build(tmp_path / "noanchor.pdf", drop={"PIR301"}), "T")
    assert nl["nets"]["NetU1_3"]["crosscheck"] == "geometry-missing"
    assert nl["components"]["R3"]["pins"]["1"]["crosscheck"] == "geometry-missing"
    assert nl["components"]["U1"]["pins"]["3"]["crosscheck"] == "agree"
    assert nl["method"] == "smartpdf-outline+geometry"
    assert any("no anchor word" in i and "R3-1" in i for i in nl["issues"])
    # a print with no wires drawn is no evidence at all, never a disagreement
    nl, _ = sp.parse(build(tmp_path / "nowires.pdf", wires=False), "T")
    g = nl["counts"]["geometry"]
    assert g["pages_traced"] == 0 and g["sheet_nets_disagree"] == 0 and g["sheet_nets_geometry_missing"] == 13
    assert nl["method"] == "smartpdf-outline"


RAIL_SHEETS = {
    "Rails": {"page": 1, "components": {r: [f"{r}-1", f"{r}-2"] for r in ("R11", "R12", "R13")}, "nets": {
        "VRAW": {"pins": ["R11-1", "R12-1", "R13-1"]},
        "NetR11_2": {"pins": ["R11-2"]},
        "NetR12_2": {"pins": ["R12-2"]},
        "NetR13_2": {"pins": ["R13-2"]},
    }},
    "Load": {"page": 2, "components": {"C21": ["C21-1", "C21-2"]}, "nets": {
        "+VREG": {"pins": ["C21-1"]},
        "GND": {"pins": ["C21-2"]},
    }},
}


def build_rails(path: Path, *, raw_named: bool = True, sense_label: bool = False) -> Path:
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=600, height=400)
    S = Sheet(doc[0], ALT, set(), set())
    S.supply((100, 60), "VRAW" if raw_named else None)
    S.wire((100, 60), (100, 100), (140, 100))
    S.resistor("R11", (140, 100))
    for top in (60, 180):
        S.supply((300, top), "+VREG")
        S.wire((300, top), (300, top + 40), (340, top + 40))
        S.resistor("R12" if top == 60 else "R13", (340, top + 40))
    if sense_label:
        S.label("VSENSE", (310, 100))
    L = Sheet(doc[1], ALT, set(), set())
    L.resistor("C21", (100, 60), vertical=True)
    L.wire((100, 60), (100, 40))
    L.supply((100, 40), "+VREG")
    L.wire((100, 100), (100, 120))
    L.ground((100, 120))
    doc.set_toc(toc(RAIL_SHEETS))
    doc.save(path)
    doc.close()
    return path


def test_a_wire_group_drawn_on_another_power_port_takes_that_net(tmp_path):
    nl, _ = sp.parse(build_rails(tmp_path / "rails.pdf"), "T")
    for ref in ("R12", "R13"):
        P = nl["components"][ref]["pins"]["1"]
        assert (P["net"], P["outline_net"], P["crosscheck"]) == ("+VREG", "VRAW", "agree")
    assert disputed(nl) == []                        # `outline_net` says it
    assert nl["components"]["R11"]["pins"]["1"]["net"] == "VRAW"
    assert "outline_net" not in nl["components"]["R11"]["pins"]["1"]
    assert nl["nets"]["+VREG"]["pins"] == ["C21-1", "R12-1", "R13-1"]
    assert nl["nets"]["+VREG"]["sheets"] == ["Load", "Rails"]
    assert nl["nets"]["VRAW"]["pins"] == ["R11-1"] and nl["nets"]["VRAW"]["crosscheck"] == "agree"
    iss = [i for i in nl["issues"] if i.startswith("geometry power port +VREG")]
    assert len(iss) == 1 and "R12-1, R13-1" in iss[0] and "net VRAW" in iss[0] and "page 1" in iss[0]
    assert sp.classify_issue(iss[0], nl["sheets"])["kind"] == "geometry-power-port"
    assert not any(i.startswith("geometry disagrees") for i in nl["issues"])


@pytest.mark.parametrize("net,moved", [("VRAW", ["R12-1", "R12-3", "R13-1"]), ("VAUX", None)])
def test_stacked_pads_move_together_when_they_are_on_one_net_and_not_at_all_when_not(tmp_path, net, moved):
    p = build_rails(tmp_path / "rails.pdf")
    doc = pymupdf.open(p)
    Sheet(doc[0], ALT, set(), set()).pin("R12", "3", (340, 100), (350, 100))    # right on R12-1
    sheets = copy.deepcopy(RAIL_SHEETS)
    sheets["Rails"]["components"]["R12"].append("R12-3")
    sheets["Rails"]["nets"].setdefault(net, {"pins": []})["pins"].append("R12-3")
    doc.set_toc(toc(sheets))
    doc.saveIncr()
    doc.close()
    o = outline_of(p)
    tr = geom.trace(p, o)
    P = tr["pages"][1]["pins"]
    assert P["R12-1"]["at"] == P["R12-3"]["at"] and P["R12-1"]["conf"] == "high"
    assert [m["pins"] for m in geom.power_port_moves(o, tr)] == ([moved] if moved else [])
    pins = sp.parse(p, "T")[0]["components"]["R12"]["pins"]
    assert [pins[n]["net"] for n in "13"] == (["+VREG"] * 2 if net == "VRAW" else ["VRAW", "VAUX"])
    assert [pins[n]["crosscheck"] for n in "13"] == (["agree"] * 2 if net == "VRAW" else ["geometry-missing"] * 2)


def test_the_outline_stays_without_geometry_or_without_a_plain_power_port_conflict(tmp_path):
    nl, _ = sp.parse(build_rails(tmp_path / "rails.pdf"), "T", geometry=False)
    assert nl["components"]["R12"]["pins"]["1"]["net"] == "VRAW" and nl["nets"]["VRAW"]["pins"] == ["R11-1", "R12-1", "R13-1"]
    for case, kw in (("unnamed", {"raw_named": False}), ("labelled", {"sense_label": True})):
        nl, _ = sp.parse(build_rails(tmp_path / f"{case}.pdf", **kw), "T")
        assert nl["nets"]["VRAW"]["pins"] == ["R11-1", "R12-1", "R13-1"], case
        assert nl["nets"]["+VREG"]["pins"] == ["C21-1"], case
        assert "outline_net" not in nl["components"]["R12"]["pins"]["1"], case
        assert nl["nets"]["VRAW"]["crosscheck"] == "disagree", case
        assert not any(i.startswith("geometry power port") for i in nl["issues"]), case


def build_abutting(path: Path, *, vertical: bool = True, swapped: bool = False, bare: bool = False) -> Path:
    """C31: two collinear pins whose anchor boxes overlap at the body, so each grown box also takes in the end of the
    other pin's line. One pin is wired to supply VAUX; the other ends right on a ground symbol's stem, with no wire.
    C32 is wired to its own ground. `swapped` exchanges C31's pin numbers; `bare` leaves out its grounded pin's line and
    ground symbol."""
    railed, grounded = ("2", "1") if swapped else ("1", "2")
    doc = pymupdf.open()
    S = Sheet(doc.new_page(width=600, height=400), ALT, set(), set())

    def at(t: float, across: float = 0.0):
        return (200 + across, 100 + t) if vertical else (200 + t, 100 + across)

    S.supply(at(-20), "VAUX")
    S.wire(at(-20), at(0))
    S.page.draw_line(at(0), at(16), color=(0, 0, 0), width=0.72)
    S.page.draw_line(at(-5.5, 1.5), at(17.5, 1.5), color=(0, 0, 0), width=0.72)  # a longer stray in the box, no wire
    for t in (16, 18.5):                             # the plates
        S.page.draw_line(at(t, -5), at(t, 5), color=(0, 0, 0), width=0.72)
    if not bare:
        S.page.draw_line(at(18.5), at(34.5), color=(0, 0, 0), width=0.72)
        S.ground(at(34.5))
    S.anchor(sp.pin_token("C31", railed), at(-6), at(17.6))
    S.anchor(sp.pin_token("C31", grounded), at(17), at(40.5))
    S.resistor("C32", (400, 100), vertical=True)
    S.wire((400, 140), (400, 160))
    S.ground((400, 160))
    doc.set_toc(toc({"Bypass": {"page": 1, "components": {r: [f"{r}-1", f"{r}-2"] for r in ("C31", "C32")}, "nets": {
        "VAUX": {"pins": [f"C31-{railed}"]},
        "GND": {"pins": [f"C31-{grounded}", "C32-2"]},
        "NetC32_1": {"pins": ["C32-1"]},
    }}}))
    doc.save(path)
    doc.close()
    return path


@pytest.mark.parametrize("swapped", [False, True])
@pytest.mark.parametrize("vertical", [True, False])
def test_a_neighbours_wired_line_does_not_win_over_the_pins_own_line(tmp_path, vertical, swapped):
    p = build_abutting(tmp_path / "abut.pdf", vertical=vertical, swapped=swapped)
    railed, grounded = ("C31-2", "C31-1") if swapped else ("C31-1", "C31-2")
    o = outline_of(p)
    tr = geom.trace(p, o)
    T = tr["pages"][1]
    assert T["pins"][railed]["at"] == [200.0, 100.0]
    assert T["pins"][grounded]["at"] == ([200.0, 134.5] if vertical else [234.5, 100.0])
    assert T["pins"][grounded]["basis"] == ["anchor", "pin-line", "hot-touch"]
    assert net_of(T, railed)["pins"] == [railed] and net_of(T, railed)["power"] == ["VAUX"]
    assert net_of(T, grounded)["pins"] == sorted([grounded, "C32-2"]) and net_of(T, grounded)["power"] == ["GND"]
    assert geom.power_port_moves(o, tr) == []
    nl, _ = sp.parse(p, "T")
    assert nl["nets"]["GND"]["pins"] == sorted([grounded, "C32-2"]) and nl["nets"]["GND"]["crosscheck"] == "agree"


def test_a_pin_with_no_position_of_its_own_is_never_moved(tmp_path):
    # nothing is drawn at C31-2, so it takes C31-1's: both read at one point, on VAUX's wire
    p = build_abutting(tmp_path / "bare.pdf", bare=True)
    o = outline_of(p)
    tr = geom.trace(p, o)
    P = tr["pages"][1]["pins"]
    assert P["C31-1"]["at"] == P["C31-2"]["at"] and net_of(tr["pages"][1], "C31-2")["power"] == ["VAUX"]
    assert geom.power_port_moves(o, tr) == []
    nl, _ = sp.parse(p, "T")
    assert nl["nets"]["GND"]["pins"] == ["C31-2", "C32-2"] and nl["nets"]["GND"]["crosscheck"] == "geometry-missing"
    assert nl["components"]["C31"]["pins"]["2"]["crosscheck"] == "geometry-missing" and disputed(nl) == []


def test_a_low_confidence_pin_is_never_moved(tmp_path):
    p = build_rails(tmp_path / "rails.pdf")
    o = outline_of(p)
    tr = geom.trace(p, o)
    assert [m["pins"] for m in geom.power_port_moves(o, tr)] == [["R12-1", "R13-1"]]
    tr["pages"][1]["pins"]["R12-1"]["conf"] = "low"
    assert [m["pins"] for m in geom.power_port_moves(o, tr)] == [["R13-1"]]
    tr["pages"][1]["pins"]["R13-1"]["conf"] = "low"
    assert geom.power_port_moves(o, tr) == []


def build_open_pins(path: Path, *, marks: bool = True, rgb: tuple = (1.0, 0.0, 0.0)) -> Path:
    """U7: pins 1-3 open, pin 1 marked on its hot end, pin 2 on the end of its wire, pin 3 under a thick cross;
    pins 4 and 5 are wired to R41 and R42, a marker on pin 4 and one beside R42's body."""
    doc = pymupdf.open()
    S = Sheet(doc.new_page(width=600, height=400), ALT, set(), set())

    def cross(at, half: float = 2.9, width: float = 0.24):
        x, y = at
        S.page.draw_line((x - half, y - half), (x + half, y + half), color=rgb, width=width)
        S.page.draw_line((x - half, y + half), (x + half, y - half), color=rgb, width=width)

    S.page.draw_rect((200, 60, 260, 260), color=(0, 0, 0), width=0.72)
    for n, y in enumerate((80, 120, 160, 200, 240), 1):
        S.pin("U7", str(n), (280, y), (260, y))
    S.designator("U7", (205, 55))
    S.wire((280, 120), (310, 120), (310, 130))
    for ref, y in (("R41", 200), ("R42", 240)):
        S.wire((280, y), (360, y))
        S.resistor(ref, (360, y))
    if marks:
        cross((280, 80))
        cross((310, 130))
        cross((280, 160), half=8, width=2.0)
        cross((280, 200))
        cross((380, 225))
    doc.set_toc(toc({"Open": {"page": 1, "components": {"U7": [f"U7-{n}" for n in range(1, 6)], **{r: [f"{r}-1", f"{r}-2"] for r in ("R41", "R42")}},
                              "nets": {"NetU7_1": {"pins": ["U7-1"]}, "NetU7_2": {"pins": ["U7-2"]}, "NetR41_1": {"pins": ["U7-4", "R41-1"]},
                                       "NetR42_1": {"pins": ["U7-5", "R42-1"]}, "NetR41_2": {"pins": ["R41-2"]}, "NetR42_2": {"pins": ["R42-2"]}}}}))
    doc.save(path)
    doc.close()
    return path


def marked(nl: dict) -> list[str]:
    assert all(P.get("no_connect", True) is True for C in nl["components"].values() for P in C["pins"].values())
    return [f"{ref}-{pin}" for ref, C in nl["components"].items() for pin, P in C["pins"].items() if "no_connect" in P]


def test_a_no_connect_marker_on_a_pin_left_open_is_read_and_one_on_a_wired_pin_is_an_issue(tmp_path):
    p = build_open_pins(tmp_path / "open.pdf")
    nl, _ = sp.parse(p, "T")
    assert marked(nl) == ["U7-1", "U7-2"] and nl["counts"]["geometry"]["pins_no_connect"] == 2
    iss = [i for i in nl["issues"] if "no-connect" in i]
    assert iss == ["geometry no-connect marker on net NetR41_1, sheet Open page 1: the marker at (280.0, 200.0) is on U7-4, "
                   "which connects to R41-1"]
    assert sp.classify_issue(iss[0], nl["sheets"]) == {"kind": "no-connect-on-net", "net": "NetR41_1", "sheet": "Open", "page": "1"}
    assert nl["nets"]["NetR41_1"]["crosscheck"] == "agree" and disputed(nl) == []
    seen = geom.trace(p, outline_of(p))["pages"][1]
    # every pin of U7 is on one side, so the marker, not the body, says which end of the open pin is the hot one
    assert seen["pins"]["U7-1"]["at"] == [280.0, 80.0] and seen["pins"]["U7-1"]["basis"][-1] == "hot-marker"
    assert [(m["on"], m["pins"]) for m in seen["no_connects"]] == [("pin", ["U7-1"]), ("pin", ["U7-4"]), ("wire", ["U7-2"]), (None, [])]


def test_no_marker_or_another_styles_marker_leaves_the_field_out(tmp_path):
    for case, kw in (("none", {"marks": False}), ("blue", {"rgb": (0.0, 0.0, 1.0)})):
        nl, _ = sp.parse(build_open_pins(tmp_path / f"{case}.pdf", **kw), "T")
        assert marked(nl) == [] and not any("no-connect" in i for i in nl["issues"]), case
    nl, _ = sp.parse(build_open_pins(tmp_path / "off.pdf"), "T", geometry=False)
    assert marked(nl) == []


def test_a_no_connect_marker_needs_a_pin_with_a_position_and_no_net_to_other_pins(tmp_path):
    p = build_open_pins(tmp_path / "open.pdf")
    nl, _ = sp.parse(p, "T")
    tr = geom.trace(p, outline_of(p))
    assert geom.no_connects(nl, tr)[0] == ["U7-1", "U7-2"]
    tr["pages"][1]["pins"]["U7-1"]["conf"] = "low"
    assert geom.no_connects(nl, tr)[0] == ["U7-2"] and len(geom.no_connects(nl, tr)[1]) == 1
    nl["nets"]["NetU7_2"]["pins"].append("J9-3")          # the netlist joins it on another sheet
    pins, issues = geom.no_connects(nl, tr)
    assert pins == [] and any("is on U7-2's wire, which connects to J9-3" in i for i in issues)


def test_cli_writes_geometry_json_deterministically(pdf, tmp_path):
    adir = tmp_path / "atlas"
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(pdf), "--board", "T"]) == 0
    out = adir / "boards" / "T"
    first = {f: (out / f).read_bytes() for f in ("netlist.json", "geometry.json")}
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(pdf), "--board", "T"]) == 0
    assert first == {f: (out / f).read_bytes() for f in first}
    geo = json.loads(first["geometry.json"])
    assert geo["board"] == "T" and geo["crosscheck"]["counts"]["sheet_nets_agree"] == 13
    assert geo["pages"]["1"]["pins"]["U1-1"]["conf"] == "high"
    assert cli.main(["--atlas-dir", str(adir), "schematic", str(pdf), "--board", "T", "--no-geometry"]) == 0
    assert not (out / "geometry.json").exists()
    nl = json.loads((out / "netlist.json").read_text())
    assert nl["method"] == "smartpdf-outline" and "geometry" not in nl["counts"]
