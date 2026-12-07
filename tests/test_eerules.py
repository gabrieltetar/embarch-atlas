from __future__ import annotations

import json
from pathlib import Path

from embarch_atlas import join
from embarch_atlas.common import read_json, write_json

import pl1_fw

BATCH_A = ("bom-part-mismatch", "supply-pin-unpowered", "supply-pin-no-decoupling", "power-input-through-resistor",
           "input-undriven", "diode-or-leakage", "net-not-crossing-mate", "netlist-issue")
NL = ("boards", "main", "netlist.json")
BOM = ("boards", "main", "bom.json")


def project(tmp_path: Path) -> tuple[Path, Path]:
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    return ad, atlas


def found(ad: Path, atlas: Path, rule: str | None = None) -> list[dict]:
    join.run(ad, atlas, log=lambda *a: None)
    rows = read_json(atlas / "violations.json")["violations"]
    return [v for v in rows if (v["rule"] == rule if rule else v["rule"] in BATCH_A)]


def edit(ad: Path, parts: tuple[str, ...], fn) -> None:
    p = ad.joinpath(*parts)
    doc = read_json(p)
    fn(doc)
    write_json(p, doc)


def part(nl: dict, ref: str, mpn: str | None, value: str | None, pins: dict[str, tuple[str | None, str | None]], dni: bool = False) -> None:
    nl["components"][ref] = {"mpn": mpn, "value": value, "dni": dni, "pages": [3], "parts": [ref], "sheets": ["Power"],
                             "pins": {n: {"name": nm, "net": net} for n, (nm, net) in pins.items()}}
    for n, (_nm, net) in pins.items():
        if net:
            nl["nets"].setdefault(net, {"auto": False, "crosscheck": "agree", "labels": 1, "pins": [], "ports": 0, "sheets": ["Power"]})
            nl["nets"][net]["pins"] = sorted(set(nl["nets"][net]["pins"]) | {f"{ref}-{n}"})


def move(nl: dict, key: str, net: str) -> None:
    ref, num = key.split("-")
    old = nl["components"][ref]["pins"][num]["net"]
    if old:
        nl["nets"][old]["pins"] = [p for p in nl["nets"][old]["pins"] if p != key]
    nl["components"][ref]["pins"][num]["net"] = net
    nl["nets"].setdefault(net, {"auto": False, "crosscheck": "agree", "labels": 1, "pins": [], "ports": 0, "sheets": ["Power"]})
    nl["nets"][net]["pins"] = sorted(set(nl["nets"][net]["pins"]) | {key})


def bom_row(bom: list, ref: str, mpn: str, desc: str) -> None:
    bom.append({"ref": ref, "mpn": mpn, "value": None, "dni": False, "description": desc, "tolerance": None, "voltage": None,
                "power": None, "datasheet_link": None, "comment": mpn, "manufacturer": None, "footprint": None, "in_bom": True, "pins": 2})


def test_stock_pl1_raises_none_of_the_batch(tmp_path):
    ad, atlas = project(tmp_path)
    assert found(ad, atlas) == []


def test_bom_part_mismatch_names_every_refdes_of_one_pair_and_skips_a_value(tmp_path):
    ad, atlas = project(tmp_path)

    def issues(nl):
        nl["issues"] = ["Q1: printed Comment DMG2301L-7 differs from its MPN parameter DMG2305UX",
                        "R8: printed Comment 2k differs from its MPN parameter RC0402-2k"]
    edit(ad, NL, issues)
    rows = found(ad, atlas, "bom-part-mismatch")
    assert [(v["subject"], v["severity"]) for v in rows] == [(["hw:main:Q1"], "error")]
    assert "DMG2301L-7" in rows[0]["summary"] and any("p" in e["says"] or "p" in e["src"] for e in rows[0]["evidence"])


def test_an_unpowered_reference_pin_and_one_with_its_test_point_only(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: (move(nl, "U1-8", "VDDA_ISO"), move(nl, "TP1-1", "VDDA_ISO")))
    rows = found(ad, atlas, "supply-pin-unpowered")
    assert [v["subject"] for v in rows] == [["pad:main:U1-8"]]
    assert rows[0]["severity"] == "warning" and rows[0]["basis"] == "pin-name" and "fallback" in rows[0]["severity_reason"]


def ref_doc(ad: Path, rule_text: str | None) -> None:
    d = ad / "docs" / "ref3025@a"
    write_json(d / "doc.json", {"doc_id": "ref3025@a", "kind": "datasheet", "part": "REF3025", "file": "ref3025.pdf",
                                "path": "../src/ref3025.pdf", "sha256": "3" * 64, "pages": 4})
    (d / "records").mkdir(parents=True, exist_ok=True)
    pins = [("1", "IN", "power", "supply", "sink"), ("2", "OUT", "power", "supply", "source"), ("3", "GND", "power", "ground", None)]
    (d / "records" / "pin.jsonl").write_text("".join(json.dumps(
        {"id": f"ref3025.pin.{n}", "kind": "pin", "doc": "ref3025@a", "p": 1, "q": f"{p} {n}", "src": "table", "prov": "llm-verified",
         "pin": p, "name": n, "dir": dr, "type": t, **({"flow": f} if f else {})}) + "\n" for p, n, dr, t, f in pins))
    if rule_text:
        (d / "records" / "rule.jsonl").write_text(json.dumps(
            {"id": "ref3025.rule.decouple", "kind": "rule", "doc": "ref3025@a", "p": 2, "q": rule_text, "prov": "llm-verified"}) + "\n")


def no_caps_on(nl: dict, net: str) -> None:
    for key in list(nl["nets"][net]["pins"]):
        ref = key.split("-")[0]
        if ref.startswith("C") or ref.startswith("FB"):
            move(nl, key, f"FLOAT_{ref}")


def test_a_supply_pin_with_no_capacitor_is_raised_only_when_its_datasheet_asks(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: no_caps_on(nl, "VDD_ANA"))
    ref_doc(ad, None)
    assert found(ad, atlas, "supply-pin-no-decoupling") == []
    ref_doc(ad, "Decouple IN with a 100 nF capacitor to GND, close to the pin.")
    rows = found(ad, atlas, "supply-pin-no-decoupling")
    assert [(v["subject"], v["severity"], v["basis"]) for v in rows] == [(["pad:main:U5-1"], "warning", "records")]
    assert "100 nF" in rows[0]["summary"]


def test_a_power_input_on_a_divider_midpoint_is_raised_and_a_comparator_there_is_not(tmp_path):
    ad, atlas = project(tmp_path)

    def divider(nl):
        move(nl, "U7-1", "LDO_IN_MID")
        part(nl, "R90", "RC0402-47k", "47k", {"1": (None, "VBAT"), "2": (None, "LDO_IN_MID")})
        part(nl, "R91", "RC0402-100k", "100k", {"1": (None, "LDO_IN_MID"), "2": (None, "GND")})
    edit(ad, NL, divider)
    rows = found(ad, atlas, "power-input-through-resistor")
    assert [v["subject"] for v in rows] == [["pad:main:U7-1"]]
    assert rows[0]["severity"] == "warning" and "R90" in rows[0]["summary"] and "R91" in rows[0]["summary"]

    def comparator(nl):
        move(nl, "U7-1", "VBAT")
        move(nl, "U4-3", "LDO_IN_MID")
    edit(ad, NL, comparator)
    assert found(ad, atlas, "power-input-through-resistor") == []


def buffer(nl: dict, pull: bool = False) -> None:
    part(nl, "U20", "SN74LVC1G125", None, {"1": ("OE", "GND"), "2": ("A", "EXP_RX_EXT"), "3": ("GND", "GND"),
                                            "4": ("Y", "EXP_GPIO"), "5": ("VCC", "VDD_3V3")})
    move(nl, "J5-4", "EXP_RX_EXT")
    if pull:
        part(nl, "R92", "RC0402-100k", "100k", {"1": (None, "EXP_RX_EXT"), "2": (None, "VDD_3V3")})


def test_a_buffer_input_driven_only_from_an_unmated_connector_floats(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, buffer)
    rows = found(ad, atlas, "input-undriven")
    assert [(v["subject"], v["variant"]) for v in rows] == [(["pad:main:U20-2"], "b")]
    assert "J5" in rows[0]["summary"]
    edit(ad, NL, lambda nl: part(nl, "R92", "RC0402-100k", "100k", {"1": (None, "EXP_RX_EXT"), "2": (None, "VDD_3V3")}))
    assert found(ad, atlas, "input-undriven") == []


def test_an_enable_with_no_driver_at_all_is_rule_a(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: move(nl, "U7-3", "LDO_EN_FLOAT"))
    rows = found(ad, atlas, "input-undriven")
    assert [(v["subject"], v["variant"], v["severity"]) for v in rows] == [(["pad:main:U7-3"], "a", "warning")]


def test_a_test_point_or_a_not_fitted_part_never_drives(tmp_path):
    ad, atlas = project(tmp_path)

    def tp_and_dni(nl):
        move(nl, "U7-3", "LDO_EN_FLOAT")
        move(nl, "TP2-1", "LDO_EN_FLOAT")
        part(nl, "R93", "RC0402-10k", "10k", {"1": (None, "LDO_EN_FLOAT"), "2": (None, "VBAT")}, dni=True)
    edit(ad, NL, tp_and_dni)
    assert [v["variant"] for v in found(ad, atlas, "input-undriven")] == ["a"]


def or_diodes(nl: dict, bleeder: str | None) -> None:
    part(nl, "D10", "1N5819HW", None, {"1": ("K", "VIN_OR"), "2": ("A", "VUSB_FILT")})
    part(nl, "D11", "1N5819HW", None, {"1": ("K", "VIN_OR"), "2": ("A", "EXP_VIN")})
    part(nl, "R94", "RC0402-100", "100", {"1": (None, "VUSB_FILT"), "2": (None, "GND")})
    part(nl, "U21", "TPS3840", None, {"1": ("SENSE", "EXP_VIN"), "2": ("GND", "GND"), "3": ("VDD", "VDD_3V3")})
    if bleeder:
        part(nl, "R95", f"RC0402-{bleeder}", bleeder, {"1": (None, "EXP_VIN"), "2": (None, "GND")})


def schottky_bom(bom: list) -> None:
    for ref in ("D10", "D11"):
        bom_row(bom, ref, "1N5819HW", "1mA@40V 40V Schottky Barrier Diode SOD-323")


def test_or_diodes_leaking_into_an_unloaded_monitor_net(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: or_diodes(nl, None))
    edit(ad, BOM, schottky_bom)
    rows = found(ad, atlas, "diode-or-leakage")
    assert [v["subject"] for v in rows] == [["hw:main:D11"]] and "U21-1" in rows[0]["summary"]
    assert "multimeter" in rows[0]["settle"]


def test_a_10k_bleeder_is_still_raised_and_a_100_ohm_one_is_not(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: or_diodes(nl, "10k"))
    edit(ad, BOM, schottky_bom)
    assert [v["subject"] for v in found(ad, atlas, "diode-or-leakage")] == [["hw:main:D11"]]
    edit(ad, NL, lambda nl: or_diodes(nl, "100"))
    assert found(ad, atlas, "diode-or-leakage") == []


def test_a_named_net_driven_on_one_board_and_used_on_the_other_must_cross_the_connector(tmp_path):
    from test_join import make_project, run_join
    ad, atlas = make_project(tmp_path, with_docs=False)
    write_json(ad / "boards" / "system.json", {"interfaces": [
        {"id": "M:J1~S:J1", "kind": "board-to-board", "a": "M:J1", "b": "S:J1", "rule": "mirror", "prov": "engineer-declared"}]})

    def m(nl):
        part(nl, "U9", "LOGIC-BUF1", None, {"1": ("A", "AUX_OUT"), "2": ("Y", "SEL_LINE"), "3": ("VCC", "3V3"), "4": ("GND", "GND")})

    def s(nl):
        part(nl, "U9", "LOGIC-BUF1", None, {"1": ("A", "SEL_LINE"), "2": ("Y", "SNS_SEL"), "3": ("VCC", "3V3"), "4": ("GND", "GND")})
    edit(ad, ("boards", "M", "netlist.json"), m)
    edit(ad, ("boards", "S", "netlist.json"), s)
    run_join(ad, atlas)
    rows = [v for v in read_json(atlas / "violations.json")["violations"] if v["rule"] == "net-not-crossing-mate"]
    assert [v["subject"] for v in rows] == [["net:M:SEL_LINE", "net:S:SEL_LINE"]]
    assert "driven on M and used on S" in rows[0]["summary"]
