from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema
import pytest

from embarch_atlas import join, roles

sys.path.insert(0, str(Path(__file__).parent))
from pl1_board import copy_pl1, fixture_json, pl1_view  # noqa: E402

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
AGREEMENT_FLOOR = 0.8


@pytest.fixture(scope="module")
def pl1(tmp_path_factory):
    ad = copy_pl1(tmp_path_factory.mktemp("pl1"))
    V = pl1_view(ad)
    return ad, V, roles.board_roles(V)


def test_farads_reads_the_bom_spellings():
    assert roles.farads("4u7") == pytest.approx(4.7e-6)
    assert roles.farads("0.1µF") == pytest.approx(1e-7)
    assert roles.farads("10μF") == pytest.approx(1e-5)
    assert roles.farads("6pF") == pytest.approx(6e-12)
    assert roles.farads("100n") == pytest.approx(1e-7)
    assert roles.farads("DNP") is None


@pytest.mark.parametrize("ref,kind,of,net", [
    ("R17", "shunt", "U4", None),
    ("R18", "series", "U4", "ISENSE_INP"),
    ("R21", "feedback", "U4", None),
    ("R4", "feedback", "U8", "PH_GAIN_FB"),
    ("R2", "pull-up", "U3", "PH_GUARD"),
    ("C28", "load-cap", "Y1", "HSE_IN"),
    ("D2", "esd", "J1", "VBUS"),
    ("D3", "indicator", "U2", "CHG_STAT_N"),
    ("R25", "current-limit", "D4", "STAT_LED_A"),
    ("L3", "matching", "ANT1", None),
    ("C31", "matching", "ANT1", "RF_FILT"),
    ("R16", "pull-up", "U1", "NRST"),
    ("R22", "pull-up", "J5", "EXP_I2C_SCL"),
    ("C13", "bulk", "U7", "VDD_3V3"),
    ("C2", "decoupling", "U3", "VDD_ANA"),
    ("R14", "divider", None, "VBAT_ADC"),
    ("R7", "divider", "RT1", "PH_TEMP_ADC"),
    ("F1", "protection", "J1", "VBUS"),
    ("TP1", "test-point", None, "PH_BUF"),
])
def test_rules_on_the_pl1_board(pl1, ref, kind, of, net):
    _ad, _V, R = pl1
    r = R[ref]
    assert r["kind"] == kind, r
    if of is not None:
        assert r["of"] == of, r
    if net is not None:
        assert r["net"] == net, r
    assert r["prov"] == "deterministic" and r["text"] and r["cite"]["doc"] == "sch:main"


def test_only_named_anchors_get_a_role_and_unknown_stays_unknown(pl1):
    _ad, V, R = pl1
    for ref in ("U1", "U4", "J1", "ANT1", "Q1"):
        assert ref not in R
    assert R["Y1"]["kind"] == "clock" and V.parts[R["Y1"]["of"]].kind == "ic"
    assert R["RT1"]["kind"] == "temperature-sense" and V.parts[R["RT1"]["of"]].kind == "ic"
    assert all(V.parts[ref].kind in ("crystal", "thermistor", "switch") for ref in R if V.parts[ref].kind in roles.ANCHOR)
    assert set(roles.unknown(V, R)) == {r for r, p in V.parts.items() if p.kind not in roles.ANCHOR} - set(R)


def test_rules_agree_with_the_fixture_reference(pl1):
    _ad, _V, R = pl1
    want = fixture_json("boards", "main", "roles.json")["roles"]
    agree = sum(1 for ref, w in want.items() if ref in R and R[ref]["kind"] == w["kind"] and R[ref]["of"] == w["of"])
    assert agree / len(want) >= AGREEMENT_FLOOR


def test_roles_file_validates_against_the_contract(pl1):
    ad, V, R = pl1
    path = roles.write(ad, V, R)
    doc = json.loads(path.read_text())
    schema = json.loads((SCHEMAS / "roles.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(doc)
    assert doc["source"]["rules"] == roles.RULES_VERSION and len(doc["source"]["netlist_sha256"]) == 64
    assert set(r["kind"] for r in doc["roles"].values()) <= set(roles.KINDS)


def _tiny(comps: dict) -> roles.BoardView:
    nets: dict[str, list[str]] = {}
    for ref, c in comps.items():
        for num, p in c["pins"].items():
            if p["net"]:
                nets.setdefault(p["net"], []).append(f"{ref}-{num}")
    nl = {"board": "T", "components": comps, "nets": {n: {"pins": p} for n, p in nets.items()}, "sheets": {}}
    J = join.Join(Path("/nonexistent"), Path("/nonexistent"), {"T": join.Board("T", nl)}, {"uses": [], "nodes": {}}, {},
                  join.Docs(Path("/nonexistent")), [], {}, [], None, "T:U1")
    return roles.BoardView(J, "T", {}, {})


def _c(value, pins, mpn=None, sheet="S"):
    return {"mpn": mpn, "value": value, "pages": [1], "sheets": [sheet],
            "pins": {str(k): {"name": n, "net": net} for k, (n, net) in pins.items()}}


def test_a_signal_token_keeps_an_enable_net_off_the_rails():
    V = _tiny({
        "U1": _c(None, {1: ("VDD", "3V3"), 2: ("P0", "5V_EN"), 3: ("GND", "GND")}, "MCU0"),
        "U2": _c(None, {1: ("VIN", "VBATT"), 2: ("EN", "5V_EN"), 3: ("VOUT", "5V"), 4: ("GND", "GND")}, "BOOST1"),
        "R1": _c("100k", {1: (None, "5V_EN"), 2: (None, "GND")}),
        "C1": _c("1u", {1: (None, "VBATT"), 2: (None, "GND")}),
    })
    assert V.signal("5V_EN") and V.rail("VBATT") and V.rail("5V")
    R = roles.board_roles(V)
    assert (R["R1"]["kind"], R["R1"]["of"]) == ("pull-down", "U2")
    assert (R["C1"]["kind"], R["C1"]["of"]) == ("decoupling", "U2")


def test_setting_resistor_strap_and_switch_inductor():
    V = _tiny({
        "U1": _c(None, {1: ("VDD", "3V3"), 2: ("GND", "GND")}, "MCU0"),
        "U2": _c(None, {1: ("VIN", "VBAT"), 2: ("PROG", "CHG_PROG"), 3: ("SW", "SW_NODE"), 4: ("VOUT", "5V"),
                        5: ("ADDR", "ADDR_SEL"), 6: ("GND", "GND")}, "CHG1"),
        "R1": _c("2k", {1: (None, "CHG_PROG"), 2: (None, "GND")}),
        "R2": _c("10k", {1: (None, "ADDR_SEL"), 2: (None, "3V3")}),
        "L1": _c("2.2u", {1: (None, "SW_NODE"), 2: (None, "5V")}),
    })
    R = roles.board_roles(V)
    assert (R["R1"]["kind"], R["R1"]["of"], R["R1"]["text"]) == ("setting", "U2", "setting resistor of U2 on CHG_PROG")
    assert (R["R2"]["kind"], R["R2"]["of"]) == ("strap", "U2")
    assert (R["L1"]["kind"], R["L1"]["of"]) == ("power-inductor", "U2") and R["L1"]["text"].startswith("power inductor")


def test_named_pin_capacitors_and_a_button_get_their_own_kinds():
    V = _tiny({
        "U1": _c(None, {1: ("VDD", "3V3"), 2: ("NRST", "NRESET"), 3: ("P1", "BTN_N"), 4: ("GND", "GND")}, "MCU0"),
        "U2": _c(None, {1: ("VIN", "VBAT"), 2: ("SS", "SS_NODE"), 3: ("CT", "CT_NODE"), 4: ("COMP", "COMP_NODE"),
                        5: ("VOUT", "3V3"), 6: ("GND", "GND")}, "REG1"),
        "C1": _c("10n", {1: (None, "SS_NODE"), 2: (None, "GND")}),
        "C2": _c("10n", {1: (None, "CT_NODE"), 2: (None, "GND")}),
        "C3": _c("1n", {1: (None, "COMP_NODE"), 2: (None, "GND")}),
        "C4": _c("100n", {1: (None, "NRESET"), 2: (None, "GND")}),
        "SW1": _c(None, {1: (None, "BTN_N"), 2: (None, "GND")}),
    })
    R = roles.board_roles(V)
    assert [R[r]["kind"] for r in ("C1", "C2", "C3", "C4")] == ["soft-start", "timing", "compensation", "reset"]
    assert R["C1"]["text"] == "soft-start capacitor of U2 on SS_NODE"
    assert (R["SW1"]["kind"], R["SW1"]["net"], R["SW1"]["of"]) == ("button", "BTN_N", None)
    assert set(r["kind"] for r in R.values()) <= set(roles.KINDS)
