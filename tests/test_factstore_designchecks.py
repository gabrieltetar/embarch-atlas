"""The rules over two places that state one thing in different terms: `ordercheck.py` and `chipchecks.py`, on the invented bench."""
from __future__ import annotations

import pytest

from bench import CHIP, SENSOR, SHEET_OF_SENSOR, SOURCE, Bench, Q

HOT = "chip:" + CHIP
NODE = "node:app:/i2c/qz310@48"


@pytest.fixture
def b() -> Bench:
    return Bench()


def rows(b: Bench, rule: str) -> list[dict]:
    """The rows of a rule, but for the one that says it had nothing to judge."""
    return [f for f in b.run() if f["rule"].startswith(rule) and f["subject"]]


def one(b: Bench, rule: str, state: str = "raised") -> dict:
    [f] = rows(b, rule)
    assert f["state"] == state, f
    return f


def said(f: dict) -> list:
    return [s["value"] for s in f["sides"]]


def order(b: Bench, **fitted: bool) -> None:
    for ref, yes in fitted.items():
        b.fact(f"bom:kit:{ref}@ordered", ref=ref, fitted=yes)


# ---------------------------------------------------------------- the order

def extra_chip(b: Bench) -> None:
    b.part("U3", {"1": ("EN", "BUZZ_EN"), "2": ("OUT", "BUZZ"), "3": ("VDD", "3V3"), "4": ("GND", "GND")})
    b.edit("pad:kit:U1:4", net="net:kit:BUZZ_EN")


def test_a_pin_set_up_for_a_part_the_order_leaves_out(b):
    extra_chip(b)
    order(b, U3=False)
    assert rows(b, "firmware-vs-ordered") == []
    b.use("PA3", direction="out")
    f = one(b, "firmware-vs-ordered")
    assert said(f)[1] == "not fitted" and said(f)[0].startswith("PA3 (BUZZ_EN) direction out") and "U3 alone" in f["reason"]


@pytest.mark.parametrize("change", ["parked", "shared", "ordered", "reworked"])
def test_a_part_left_out_of_the_order_is_no_fault_where_nothing_relies_on_it(b, change):
    extra_chip(b)
    order(b, U3=change == "ordered")
    b.use("PA3", direction="none" if change == "parked" else "out")
    if change == "shared":
        b.part("U4", {"1": ("EN", "BUZZ_EN"), "2": ("VDD", "3V3"), "3": ("GND", "GND")})
    if change == "reworked":
        b.edit("part:kit:U3", replaced={"fitted": True})
    assert [f for f in rows(b, "firmware-vs-ordered") if f["state"] == "raised"] == []


def test_a_device_whose_part_the_order_leaves_out(b):
    order(b, U2=False)
    assert one(b, "firmware-vs-ordered")["subject"] == ["part:kit:U2"]


def test_an_input_only_a_part_left_out_of_the_order_tied(b):
    b.edit("pad:kit:U2:6", net="net:kit:ADDR")
    b.part("R9", {"1": (None, "ADDR"), "2": (None, "GND")}, value=Q("10 kOhm"))
    order(b, R9=True)
    assert rows(b, "ordered-leaves-open") == []
    order(b, R9=False)
    f = one(b, "ordered-leaves-open")
    assert f["subject"] == ["pad:kit:U2:6"] and said(f) == ["tied low by R9 alone", "not fitted"] and "ADDR is left open" in f["reason"]
    b.part("R10", {"1": (None, "ADDR"), "2": (None, "3V3")}, value=Q("10 kOhm"))
    assert rows(b, "ordered-leaves-open") == []


def test_chips_only_the_sheet_has_beside_chips_only_the_order_has_are_one_finding(b):
    extra_chip(b)
    b.edit("part:kit:U3", mpn="BZ100")
    b.fact("pad:kit:U3:5", part="part:kit:U3", number="5", net="net:kit:BUZZ")
    for ref in ("U1", "U2", "R1", "R2"):
        order(b, **{ref: True})
    b.fact("bom:kit:U8@ordered", ref="U8", fitted=True, mpn="WQ900")
    b.coverage.append({"kind": "bom", "of": "board:kit", "sources": ["src:doc:kit-prd"]})
    f = one(b, "bom-vs-schematic:ordered-other-chips")
    assert said(f) == ["not ordered: U3 BZ100", "not drawn: U8 WQ900"] and "two designs" in f["reason"]
    assert not any(x["rule"].endswith("ordered-present") for x in b.run())


# ---------------------------------------------------------------- the chip's own limits

@pytest.mark.parametrize("expr,state", [("ADC_CLOCK_ASYNC_DIV1", "raised"), ("ADC_CLOCK_ASYNC_DIV2", None), ("ADC_CLOCK_SYNC_PCLK_DIV4", None),
                                        ("ADC_CLOCK_OTHER", "not-run")])
def test_a_peripheral_clock_through_its_prescaler(b, expr, state):
    b.fact(f"limit:{CHIP}:fadc", of=HOT, param="ADC clock frequency (fADC)", max=Q("20 MHz"))
    b.fact("sym:app:RCC.ADCFreq_Value", name="RCC.ADCFreq_Value", value=36000000, origin="ioc")
    b.fact("sym:app:RCC.APBFreq_Value", name="RCC.APBFreq_Value", value=36000000, origin="ioc")
    assert rows(b, "peripheral-clock-vs-limit") == []                 # a clock tree lists clocks nobody uses
    b.fact("sym:app:ADC1.Resolution", name="ADC1.Resolution", value="12", origin="ioc")
    b.fact("assign:app:adc_init>hadc.Init.ClockPrescaler", **{"in": "symb:app:adc_init"}, target="hadc.Init.ClockPrescaler", value=0, expr=expr)
    found = rows(b, "peripheral-clock-vs-limit")
    assert [f["state"] for f in found] == ([state] if state else [])


def divider(b: Bench, time: int, ohms: str = "90 kOhm") -> None:
    b.edit("pad:kit:U1:5", net="net:kit:SENSE", chip_pin=b.pin("PA4"))
    b.fact("net:kit:SENSE", name="SENSE", named=True)
    b.part("R5", {"1": (None, "SENSE"), "2": (None, "3V3")}, value=Q(ohms))
    b.part("R6", {"1": (None, "SENSE"), "2": (None, "GND")}, value=Q(ohms))
    for cycles, most in (("2.5", "300 Ohm"), ("90.5", "15 kOhm")):
        b.fact(f"limit:{CHIP}:rain-{cycles[0:3:2]}-{len(cycles)}", of=HOT, param="Maximum external input impedance (RAIN)", max=Q(most), conditions=f"12 bits, {cycles} sampling cycles")
    b.fact("prop:app:/adc#pinctrl-0", node="node:app:/adc", name="pinctrl-0", value="&adc1_in4_pa4", refs=["node:app:/pinctrl/adc1_in4_pa4"])
    b.fact("prop:app:/adc/channel@4#reg", node="node:app:/adc/channel@4", name="reg", value=4)
    b.fact("prop:app:/adc/channel@4#zephyr,resolution", node="node:app:/adc/channel@4", name="zephyr,resolution", value=12)
    b.fact("prop:app:/adc/channel@4#zephyr,acquisition-time", node="node:app:/adc/channel@4", name="zephyr,acquisition-time", value=time)


def test_a_sampling_time_too_short_for_the_resistors_that_feed_the_pin(b):
    divider(b, 0)
    f = one(b, "sampling-vs-source")
    assert said(f) == ["2.5 cycles, a source of up to 300 Ohm", "45000 Ohm source"]


def test_a_source_a_slower_adc_clock_might_allow_is_shown_and_not_judged(b):
    divider(b, 0x3FFF)
    f = one(b, "sampling-vs-source", "not-run")
    assert f["reason"].endswith("if it holds, the two disagree") and len(f["sides"]) == 2


@pytest.mark.parametrize("change", ["low", "held"])
def test_a_low_source_or_a_capacitor_on_the_pin_is_no_fault(b, change):
    divider(b, 0x3FFF if change == "low" else 0, "10 kOhm")
    if change == "held":
        b.part("C5", {"1": (None, "SENSE"), "2": (None, "GND")}, value=Q("100 nF"))
    assert rows(b, "sampling-vs-source") == []


@pytest.mark.parametrize("value,raised", [("720 mA", True), ("700 mA", False), ("1250 mA", False)])
def test_a_devicetree_value_between_two_steps_of_the_register(b, value, raised):
    b.fact("limit:qz310:charge.step", of=SENSOR, param="Charge current setting step", typ=Q("50 mA"))
    b.fact("limit:qz310:drive.step", of=SENSOR, param="Drive voltage setting step", typ=Q("7 mV"))
    b.fact("prop:app:/i2c/qz310@48#charge-current-microamp", node=NODE, name="charge-current-microamp", value=1, quantity=Q(value))
    assert [f["state"] for f in rows(b, "value-vs-step")] == (["raised"] if raised else [])


def test_a_constant_named_after_the_ordered_part_is_held_against_its_familys_datasheet(b):
    b.edit("type:qz310", mpn=["QZ310TR", "QZ312TR"])
    b.edit("part:kit:U2", mpn="QZ312TR")
    b.fact("treg:qz310:STATUS", of=SENSOR, name="STATUS", address="0x07")
    b.fact("sym:app:QZ312_REG_STATUS", name="QZ312_REG_STATUS", value=8, origin="macro")
    assert [f["state"] for f in rows(b, "register-vs-datasheet")] == ["raised"]


# ---------------------------------------------------------------- one build

@pytest.mark.parametrize("text,raised", [("RESET_N to 0", True), ("RESET_N to 1", False), ("RESET_N is driven high", False), ("see note 0", False)])
def test_a_comment_that_names_the_other_level_than_its_line_writes(b, text, raised):
    at = [{"src": SOURCE, "line": 7}]
    b.fact("call:app:setup>nrf_gpio_pin_set", caller="symb:app:setup", callee="nrf_gpio_pin_set", args=["RESET_N"])["cites"] = at
    b.fact("remark:app:board.c#setup~0123abcd", text=text)["cites"] = at
    assert [f["state"] for f in rows(b, "comment-vs-level")] == (["raised"] if raised else [])


def test_an_object_given_its_own_section_that_the_linker_dropped(b):
    b.fact("symb:app:guard", name="guard", type="object", section=".fenced_area", size=24, linked=False)
    b.fact("symb:app:table", name="table", type="object", section=".rodata.table", size=24, linked=False)
    f = one(b, "placed-and-discarded")
    assert f["subject"] == ["symb:app:guard"] and said(f)[0] == "placed in .fenced_area, 24 B"


# ---------------------------------------------------------------- the board

def test_a_supply_pin_that_reaches_only_a_test_point(b):
    b.fact("pad:kit:U1:8", part="part:kit:U1", number="8", name="VBAT", net="net:kit:VBAT_SENSE")
    b.part("TP1", {"1": (None, "VBAT_SENSE")})
    f = one(b, "supply-unconnected")
    assert f["subject"] == ["pad:kit:U1:8"] and "TP1" in said(f)[0]
    b.part("C8", {"1": (None, "VBAT_SENSE"), "2": (None, "GND")}, value=Q("100 nF"))
    assert rows(b, "supply-unconnected") == []


def test_parts_on_a_bus_with_no_datasheet_are_one_row_beside_the_rate(b):
    for ref in ("U5", "U6"):
        b.part(ref, {"1": ("SCL", "SCL"), "2": ("SDA", "SDA"), "3": ("A0", "GND"), "4": ("VDD", "3V3"), "5": ("GND", "GND"), "6": ("A1", "GND")}, mpn="WQ900")
    f = one(b, "bus-speed-vs-limit", "not-run")
    assert "no datasheet in the atlas of WQ900 (U5,U6)" in f["reason"] and "I2C1 400000 Hz" in f["reason"]
    assert SHEET_OF_SENSOR not in str(f)
