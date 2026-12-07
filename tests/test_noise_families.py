"""The wrong-candidate families fixed before any rule severity rises, each on an invented Nordic variant.

Each test builds the variant that reproduced the wrong candidate and asserts that it is gone, and that the
check still ran on the same pin, so the fix is a reading, not a silence.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_join import _comp, _netlist, _use, make_project, run_join  # noqa: E402
from test_join_nordic import nordic_board, nordic_dt  # noqa: E402

from embarch_atlas import mismatch  # noqa: E402
from embarch_atlas.common import read_json, write_json  # noqa: E402

ADC = "/soc/peripheral@50000000/adc@d5000"
PWM = "/soc/peripheral@50000000/pwm@d4000"
LFXO = "/clocks/lfxo"
SOC_DTSI = "zephyr:dts/arm/nordic/nrf54l.dtsi:40"


def project(tmp_path, comps: dict, edit_dt, dts: str = "") -> tuple[Path, Path]:
    ad, atlas = make_project(tmp_path, with_docs=False)
    write_json(ad / "boards" / "M" / "netlist.json", _netlist("M", {**nordic_board()["components"], **comps}))
    stamp = read_json(atlas / "atlas.json")
    stamp["schematic_boards"] = ["M"]
    write_json(atlas / "atlas.json", stamp)
    dt = nordic_dt()
    dt["atlas"] = stamp["id"]
    edit_dt(dt)
    write_json(atlas / "dt.json", dt)
    write_json(atlas / "in_use.json", {"peripherals": {}})
    if dts:
        (ad.parents[1] / "board.dts").write_text(dts)
    run_join(ad, atlas)
    return ad, atlas


def cands(atlas: Path, cls: str) -> list[dict]:
    return [c for c in read_json(atlas / "mismatches.json")["candidates"] if c["class"] == cls]


def check(atlas: Path, name: str) -> dict:
    return next(c for c in read_json(atlas / "mismatches.json")["checks"] if c["check"] == name)


def mcu_with(pins: dict) -> dict:
    base = {1: ("P0.04", "LED_STATUS"), 2: ("P0.5/AIN2", "nKEY0"), 3: ("P1.02", "UART_TX"), 4: ("P1.03", "UART_RX"),
            5: ("P1.10", "TP_ONLY"), 6: ("VDD", "3V3"), 7: ("VSS", "GND")}
    base.update(pins)
    return _comp("MCU0-QFP32", pins=base)


def adc_node(dt: dict, loc: str) -> None:
    dt["nodes"][ADC] = {"labels": ["adc"], "compats": ["nordic,nrf-saadc"], "okay": True, "ordinal": 40, "regs": [[0xD5000, 0x1000]],
                        "parent": "/soc", "props": {}}
    dt["nodes"][ADC + "/channel@6"] = {"labels": [], "compats": [], "okay": True, "ordinal": 41, "regs": [[6, None]], "parent": ADC,
                                       "props": {"zephyr,input-positive": {"val": 6, "loc": loc}}}
    dt["nodes"]["/soc"] = {"labels": [], "compats": ["vendor,mcu-cpuapp"], "okay": True, "ordinal": 1, "regs": [], "parent": "/",
                           "props": {}}


def test_a_pin_an_adc_channel_samples_has_a_devicetree_use(tmp_path):
    comps = {"U1": mcu_with({8: ("P1.13/AIN6", "MOTOR_SENSE")}),
             "U5": _comp("DRV0-QFN", pins={1: ("IPROPI", "MOTOR_SENSE"), 2: ("GND", "GND")}),
             "R9": _comp(None, "10k", {1: (None, "MOTOR_SENSE"), 2: (None, "GND")})}
    dts = "\n" * 5 + "\t\tzephyr,input-positive = <NRF_SAADC_AIN6>;\n"
    _ad, atlas = project(tmp_path, comps, lambda dt: adc_node(dt, "fw:board.dts:6"), dts)
    pin = next(r for r in read_json(atlas / "pins.json")["pins"] if r["port"] == "P1.13")
    assert [(u["kind"], u["func"]) for u in pin["dt"]] == [("adc-channel", "AIN6")]
    assert not [c for c in cands(atlas, "connected-no-dt") if c["key"] == "P1.13"]
    assert check(atlas, "connected pin has a DT use")["passed"] >= 1


def test_an_adc_channel_whose_source_line_names_no_input_is_not_guessed(tmp_path):
    comps = {"U1": mcu_with({8: ("P1.13", "MOTOR_SENSE")}),
             "U5": _comp("DRV0-QFN", pins={1: ("IPROPI", "MOTOR_SENSE"), 2: ("GND", "GND")})}
    _ad, atlas = project(tmp_path, comps, lambda dt: adc_node(dt, "fw:board.dts:6"), "\n" * 5 + "\t\tzephyr,input-positive = <6>;\n")
    assert [c["key"] for c in cands(atlas, "connected-no-dt")] == ["P1.13"]


def lfxo(dt: dict, okay: bool = True) -> None:
    dt["nodes"][LFXO] = {"labels": ["lfxo"], "compats": ["nordic,nrf54l-lfxo"], "okay": okay, "ordinal": 50, "regs": [],
                         "parent": "/clocks", "props": {"status": {"val": "okay", "loc": SOC_DTSI}} if okay else {}}


def crystal() -> dict:
    return {"U1": mcu_with({8: ("P1.00/XL1", "NetC3_1"), 9: ("P1.01/XL2", "NetC2_1")}),
            "X1": _comp("XTAL-32K768", pins={1: (None, "NetC3_1"), 2: (None, "NetC2_1")}),
            "C2": _comp(None, "12pF", {1: (None, "NetC2_1"), 2: (None, "GND")}),
            "C3": _comp(None, "12pF", {1: (None, "NetC3_1"), 2: (None, "GND")})}


def test_crystal_pins_a_clock_node_drives_have_a_devicetree_use(tmp_path):
    _ad, atlas = project(tmp_path, crystal(), lfxo)
    pins = {r["port"]: r for r in read_json(atlas / "pins.json")["pins"] if r["port"]}
    assert [(u["kind"], u["node"]) for u in pins["P1.00"]["dt"]] == [("clock", LFXO)]
    assert [(u["kind"], u["node"]) for u in pins["P1.01"]["dt"]] == [("clock", LFXO)]
    assert not [c for c in cands(atlas, "connected-no-dt") if c["key"] in ("P1.00", "P1.01")]


def test_crystal_pins_with_the_clock_node_disabled_still_ask(tmp_path):
    _ad, atlas = project(tmp_path, crystal(), lambda dt: lfxo(dt, okay=False))
    assert sorted(c["key"] for c in cands(atlas, "connected-no-dt")) == ["P1.00", "P1.01"]


def pwm_pin(dt: dict, group: str = "group1", fun: int = 22) -> None:
    dt["nodes"][PWM] = {"labels": ["pwm21"], "compats": ["nordic,nrf-pwm"], "okay": True, "ordinal": 60, "regs": [[0xD4000, 0x1000]],
                        "parent": "/soc", "props": {}}
    dt["uses"].append(_use("P1.09", PWM, "pinctrl", "pinctrl-0", ["pwm21"], "nordic,nrf-pwm", func=group, af=f"NRF_FUN_{fun}"))


def series_only() -> dict:
    return {"U1": mcu_with({8: ("P1.09", "PUMP_PWM")}),
            "R8": _comp(None, "3.24k", {1: (None, "PUMP_FILTER"), 2: (None, "PUMP_PWM")}),
            "C16": _comp(None, "2.2uF", {1: (None, "PUMP_FILTER"), 2: (None, "GND")})}


def test_a_devicetree_pin_whose_net_holds_only_a_series_resistor_reaches_the_board(tmp_path):
    _ad, atlas = project(tmp_path, series_only(), pwm_pin)
    assert not cands(atlas, "dt-pin-not-connected")
    assert check(atlas, "DT pin reaches the board")["passed"] == check(atlas, "DT pin reaches the board")["ran"]


def test_a_pinctrl_group_label_is_never_compared_with_the_net_name(tmp_path):
    _ad, atlas = project(tmp_path, series_only(), pwm_pin)
    assert not cands(atlas, "pinctrl-func-vs-net-name")
    assert check(atlas, "pinctrl function vs net name")["passed"] >= 1


def test_the_pin_function_behind_a_group_label_is_still_compared(tmp_path):
    _ad, atlas = project(tmp_path, series_only(), lambda dt: pwm_pin(dt, fun=0))
    c = cands(atlas, "pinctrl-func-vs-net-name")
    assert [x["key"] for x in c] == ["P1.09"] and "UART_TX" in c[0]["summary"] and "'TX'" in c[0]["summary"]


def test_a_nordic_function_the_check_does_not_know_is_folded_not_compared():
    assert mismatch.pinctrl_signal({"func": "group1", "af": "NRF_FUN_55"}) is None
    assert mismatch.pinctrl_signal({"func": "group1", "af": "NRF_FUN_6"})[1:] == ("MISO", mismatch.SPI_IN_WORDS)
    assert mismatch.pinctrl_signal({"func": "usart1_tx_pa9", "af": "AF7"}) == ("usart1_tx_pa9", "tx", ("TX",))
