from __future__ import annotations

import json

import jsonschema
import pytest

from bench import BASE, CHIP, OTHER, SENSOR, Bench, Q
from embarch_atlas.factstore import crosschecks, formats, rules

PIN = "use:app:pin:{}#{}".format
DEV = "dev:app:/i2c/qz310@48"
NODE = "node:app:/i2c/qz310@48"


@pytest.fixture
def b() -> Bench:
    return Bench()


def test_a_clean_design_raises_nothing_and_what_could_not_run_is_listed(b):
    found = b.run()
    assert [f for f in found if f["state"] != "not-run"] == []
    said = {f["rule"]: f["reason"] for f in found}
    assert said["mate-vs-rail"] == "nothing to judge: it needs a mated contact with a rail on both sides"
    judged = {"device-pin-vs-net", "signal-vs-pad", "bus-no-pull", "address-vs-strap", "device-vs-fitted", "bus-speed-vs-limit", "rail-vs-limit", "pin-not-connected"}
    assert not judged & set(said)
    assert set(rules.GENERIC) >= {r.rule for r in crosschecks.RULES}


def test_the_rules_cover_every_pair_of_planes():
    assert {r.pair for r in rules.RULES} >= {"design-schematic", "schematic-firmware", "design-firmware", "schematic-reference", "firmware-reference",
                                            "schematic-schematic", "firmware-firmware"}


def one(b: Bench, rule: str, pair: str, config: str = BASE) -> dict:
    [f] = [f for f in b.run() if f["state"] == "raised" and f["config"] == config]
    assert (f["rule"], f["pair"]) == (rule, pair)
    assert all(s["cites"] or "absent" in s for s in f["sides"]) and f["prov"] == "llm-verified"
    return f


# ---------------------------------------------------------------- labels and no-connects

def test_a_label_on_another_pin_than_its_net(b):
    b.use("PA4", function="gpio", label="led-en")
    f = one(b, "pin-label-vs-net", "schematic-firmware")
    assert f["sides"][1]["value"] == [b.pin("PA3")]


def test_a_label_naming_a_rail_or_reaching_its_net_through_a_resistor_is_silent(b):
    b.use("PA4", function="gpio", label="3v3")
    assert b.raised() == []
    b.part("R9", {"1": (None, "LED_EN"), "2": (None, "LAMP")}, value=Q("33 Ohm"))
    b.part("Q1", {"1": ("G", "LAMP"), "2": ("S", "GND"), "3": ("D", None)})
    b.use("PA3", function="gpio", label="lamp")
    assert b.raised() == []


def test_a_named_pin_on_a_pad_drawn_no_connect(b):
    b.edit("pad:kit:U1:5", no_connect=True)
    b.use("PA4", function="gpio", label="buzzer")
    assert one(b, "pin-not-connected", "schematic-firmware")["subject"] == [PIN("PA4", "function")]


@pytest.mark.parametrize("use", [{"function": "gpio", "label": "nc-4"}, {"function": "gpio"}, {"function": "analog", "label": "buzzer"}])
def test_an_unused_pin_parked_on_a_no_connect_is_silent(b, use):
    b.edit("pad:kit:U1:5", no_connect=True)
    b.use("PA4", **use)
    assert b.raised() == []


# ---------------------------------------------------------------- the bus

def swap(b: Bench) -> None:
    b.edit("pad:kit:U1:1", net="net:kit:SDA")
    b.edit("pad:kit:U1:2", net="net:kit:SCL")


def test_crossed_bus_lines(b):
    swap(b)
    found = [f for f in b.run() if f["state"] == "raised"]
    assert {f["rule"] for f in found} == {"signal-vs-pad"}
    assert sorted(f["subject"] for f in found) == [["part:kit:U2", PIN(p, "signal")] for p in ("PA0", "PA1")]


def test_a_bus_shared_with_a_pad_of_two_names_or_a_data_pad_named_from_a_controllers_view_is_silent(b):
    b.part("U3", {"1": ("SCL/SCK", "SCL"), "2": ("SDA/SDI/SDO", "SDA")})
    b.part("J1", {"1": (None, "SCL"), "2": (None, "SDA"), "3": (None, "GND")})
    assert b.raised() == []
    b.part("U1", {"8": ("PB0", "M_OUT"), "9": ("PB1", "M_IN")}, chip=f"chip:{CHIP}", type="type:mk77")
    b.part("U4", {"1": ("SDI", "M_IN"), "2": ("SDO", "M_OUT"), "3": ("RUN", None)})
    b.use("PB0", function="alternate", signal="SPI2_MISO")
    b.use("PB1", function="alternate", signal="SPI2_MOSI")
    assert b.raised() == []
    b.part("U5", {"1": ("SDO", "M_IN"), "2": ("SDI", "M_OUT"), "3": ("RUN", None)})
    assert b.raised() == []     # nothing says U5 is a target of the bus: its SDO may be its own output or the controller's


def test_a_device_given_another_pin_than_its_part_reaches(b):
    b.fact(f"prop:app:/i2c/qz310@48#int-gpios", node=NODE, name="int-gpios", value="<&gpioa 3 0>", refs=[b.pin("PA3")])
    f = one(b, "device-pin-vs-net", "schematic-firmware")
    assert f["sides"][0]["value"] == b.pin("PA3") and f["sides"][1]["value"] == [b.pin("PA2")]


def test_a_device_behind_a_part_the_atlas_cannot_cross_is_not_run(b):
    b.edit("pad:kit:U2:3", net="net:kit:RDY_FAR")
    b.fact("net:kit:RDY_FAR", name="RDY_FAR", named=True)
    b.part("U6", {"1": ("A", "RDY"), "2": ("B", "RDY_FAR"), "3": ("OE", None)})
    b.fact(f"prop:app:/i2c/qz310@48#int-gpios", node=NODE, name="int-gpios", value="<&gpioa 2 0>", refs=[b.pin("PA2")])
    assert b.raised() == [] and ("not-run", "prop:app:/i2c/qz310@48#int-gpios") in b.of("device-pin-vs-net")
    b.drop("part:kit:U6", "pad:kit:U6:1", "pad:kit:U6:2", "pad:kit:U6:3")
    b.part("R9", {"1": (None, "RDY"), "2": (None, "RDY_FAR")}, value=Q("100 Ohm"))
    assert b.raised() == [] and b.of("device-pin-vs-net") == []


# ---------------------------------------------------------------- pulls

def test_a_pull_against_the_resistor_on_its_net(b):
    b.part("R3", {"1": (None, "LED_EN"), "2": (None, "GND")}, value=Q("10 kOhm"))
    b.use("PA3", function="gpio", pull="up")
    assert one(b, "pull-vs-pull", "schematic-firmware")["sides"][1]["value"]["pull"] == "down"


@pytest.mark.parametrize("change", ["same way", "divider", "not fitted", "series", "analog"])
def test_a_pull_that_does_not_fight_is_silent(b, change):
    b.part("R3", {"1": (None, "LED_EN"), "2": (None, "GND")}, value=Q("10 kOhm" if change != "series" else "100 Ohm"), fitted=change != "not fitted")
    if change == "divider":
        b.part("R4", {"1": (None, "LED_EN"), "2": (None, "3V3")}, value=Q("10 kOhm"))
    b.use("PA3", function="analog" if change == "analog" else "gpio", pull="down" if change == "same way" else "up")
    assert b.raised() == []


def test_a_bus_line_nothing_pulls_up(b):
    b.edit("part:kit:R1", fitted=False)
    f = one(b, "bus-no-pull", "schematic-firmware")
    assert f["subject"] == [PIN("PA0", "signal")] and f["sides"][1]["absent"] == {"kind": "part", "of": "board:kit", "searched": ["src:doc:kit-sheet"]}
    assert "part:kit:R1" in f["premises"]


def test_a_bus_line_pulled_somewhere_else_is_silent_or_not_run(b):
    b.edit("part:kit:R1", fitted=False)
    line = ("not-run", PIN("PA0", "signal"))
    b.use("PA0", pull="up")
    assert b.of("bus-no-pull") == []
    b.use("PA0", pull="none")
    b.edit("tpin:qz310:scl", function="clock, internal pull-up")
    assert b.of("bus-no-pull") == [line]
    b.edit("tpin:qz310:scl", function="clock")
    b.part("J1", {"1": (None, "SCL"), "2": (None, "SDA"), "3": (None, "GND")})
    assert b.of("bus-no-pull") == [line]
    b.drop("part:kit:J1", *(f"pad:kit:J1:{n}" for n in "123"))
    b.coverage.clear()
    assert b.of("bus-no-pull") == [line]
    b.drop(PIN("PA0", "pull"))
    assert b.of("bus-no-pull") == [line] and b.raised() == []


# ---------------------------------------------------------------- address, level, outputs, fitting

def test_an_address_its_strap_does_not_select(b):
    b.edit(DEV, address="0x49")
    f = one(b, "address-vs-strap", "schematic-firmware")
    assert f["sides"][1]["value"] == "tied low: 0x48" and {c["src"] for c in f["sides"][1]["cites"]} == {"src:doc:kit-sheet", "src:doc:qz310-datasheet"}


def test_a_strap_through_a_resistor_an_8_bit_address_and_a_driven_strap(b):
    b.edit("strap:qz310:low", selects={"value": "0x90"})
    assert b.raised() == []
    b.edit("pad:kit:U2:6", net="net:kit:SEL")
    b.fact("net:kit:SEL", name="SEL", named=True)
    b.part("R5", {"1": (None, "SEL"), "2": (None, "3V3")}, value=Q("10 kOhm"))
    b.edit(DEV, address="0x49")
    assert b.raised() == [] and b.of("address-vs-strap") == []
    b.edit("pad:kit:U1:5", net="net:kit:SEL")
    b.edit(DEV, address="0x48")
    assert b.raised() == [] and b.of("address-vs-strap") == [("not-run", DEV)]


def test_an_active_level_the_datasheet_contradicts(b):
    b.use("PA2", **{"active-level": "high"})
    assert one(b, "active-level-vs-datasheet", "schematic-firmware")["sides"][1]["value"] == "active low"
    b.use("PA2", **{"active-level": "low"})
    assert b.raised() == []


def test_an_active_level_past_a_transistor_is_silent(b):
    b.edit("pad:kit:U1:3", net="net:kit:RDY_INV")
    b.fact("net:kit:RDY_INV", name="RDY_INV", named=True)
    b.part("Q1", {"1": ("G", "RDY"), "2": ("S", "GND"), "3": ("D", "RDY_INV")})
    b.use("PA2", **{"active-level": "high"})
    assert b.raised() == []


def test_two_outputs_on_one_net(b):
    b.fact("rel:kit:int", subject="part:kit:U2", predicate="drives", object="net:kit:RDY")
    b.use("PA2", function="gpio", direction="out", pull="none")
    assert b.raised() == [] and b.of("output-vs-output") == [("not-run", PIN("PA2", "direction"))]
    b.use("PA2", drive="push-pull")
    one(b, "output-vs-output", "schematic-firmware")
    b.use("PA2", drive="open-drain")
    assert b.raised() == []
    b.use("PA2", drive="push-pull")
    b.fact("rel:kit:en", subject="net:kit:LED_EN", predicate="enables", object="part:kit:U2")
    assert b.raised() == []


def test_a_driver_for_a_part_left_off_the_board_but_not_in_a_variant_that_drops_it(b):
    b.derive("part:kit:U2", rework=False, fitted=False)
    assert b.raised(OTHER) == []
    b.edit("part:kit:U2", fitted=False)
    one(b, "device-vs-fitted", "schematic-firmware")


def test_a_contact_with_ground_on_one_side_and_a_supply_on_the_other(b):
    b.part("J1", {"1": (None, "GND"), "2": (None, "3V3"), "3": (None, "RDY")})
    b.part("J2", {"1": (None, "DGND"), "2": (None, "VDD_3V3"), "3": (None, "GND")})
    for n in "123":
        b.fact(f"mate:kit:J1:{n}", pad=f"pad:kit:J1:{n}", to=f"pad:kit:J2:{n}")
    assert b.raised() == []
    b.edit("mate:kit:J1:1", to="pad:kit:J2:2")
    assert one(b, "mate-vs-rail", "schematic-schematic")["subject"] == ["mate:kit:J1:1"]


# ---------------------------------------------------------------- the design

def test_a_temperature_the_fitted_part_does_not_reach(b):
    b.fact("req:R-1", text="The unit shall operate from \u221240 to +105 °C.")
    f = one(b, "requirement-vs-part", "design-schematic")
    assert f["sides"][0]["value"] == {"min": Q("-40 degC"), "max": Q("105 degC")} and f["subject"] == ["req:R-1", SENSOR]
    b.edit("part:kit:U2", fitted=False)
    assert "requirement-vs-part" not in b.raised()


@pytest.mark.parametrize("text", ["The unit operates from -20 to 60 °C.", "Storage while not operating: -60 to 120 °C.", "It operates 10 to 200 days.",
                                  "While operating, the probe measures -60 to 200 °C."])
def test_a_temperature_that_fits_or_is_no_operating_range_is_silent(b, text):
    b.fact("req:R-1", text=text)
    assert b.raised() == []


def feature(b: Bench) -> None:
    b.fact("grp:kit:lamp", name="lamp", members=["part:kit:Q1"])
    b.fact("feat:lamp", name="Lamp", requirements=["req:R-7"], groups=["grp:kit:lamp"], prov="engineer-declared")
    b.part("Q1", {"1": ("G", "LED_EN"), "2": ("S", "GND"), "3": ("D", None)})


def test_a_feature_with_no_part_and_one_with_no_code(b):
    feature(b)
    b.use("PA3", is_="absent", function=None)
    f = one(b, "feature-no-code", "design-firmware")
    assert f["sides"][1]["fact"] == PIN("PA3", "function") and f["sides"][1]["absent"]["searched"] == ["src:fw:board.dts"]
    b.edit("part:kit:Q1", fitted=False)
    assert b.raised() == ["feature-vs-fitted"]


def test_a_feature_the_code_may_drive_is_silent_or_not_run(b):
    feature(b)
    assert b.raised() == [] and b.of("feature-no-code") == [("not-run", "feat:lamp")]
    b.use("PA3", function="gpio")
    assert b.raised() == [] and b.of("feature-no-code") == []
    b.use("PA3", is_="absent", function=None)
    b.rows[("feat:lamp", None)]["prov"] = "proposed"
    assert b.raised() == [] and b.of("feature-no-code") == [("not-run", "feat:lamp")]


def test_a_feature_that_asks_nothing_of_the_code_is_silent(b):
    feature(b)
    b.use("PA3", is_="absent", function=None)
    b.edit("net:kit:LED_EN", name="SWDIO")
    assert b.raised() == [] and b.of("feature-no-code") == [("not-run", "feat:lamp")]
    b.edit("net:kit:LED_EN", name="VBAT_SENSE")
    b.edit("feat:lamp", requirements=[])
    assert b.raised() == []


def test_a_variant_without_a_features_parts_is_a_design_of_its_own(b):
    feature(b)
    b.use("PA3", function="gpio")
    b.derive("part:kit:Q1", rework=False, fitted=False)
    assert b.raised(OTHER) == []


# ---------------------------------------------------------------- the reference

def test_a_bus_faster_than_its_slowest_reader(b):
    b.edit("use:app:periph:I2C1#speed", quantity=Q("1 MHz"))
    f = one(b, "bus-speed-vs-limit", "firmware-reference")
    assert f["sides"][1]["value"] == {"max": Q("400 kHz")}
    b.fact("limit:qz310:scl-fast", of=SENSOR, param="SCL clock frequency, fast mode plus", max=Q("1 MHz"))
    assert b.raised() == []
    b.rows[("limit:qz310:scl-fast", None)]["prov"] = "proposed"
    assert b.raised() == [] and b.of("bus-speed-vs-limit")[0][0] == "not-run"


def test_a_spi_device_with_its_own_limit(b):
    b.fact("limit:qz310:sck", of=SENSOR, param="SCK frequency", max=Q("8 MHz"))
    b.edit("dev:app:/i2c/qz310@48", bus=f"periph:{CHIP}:SPI1")
    b.fact("prop:app:/i2c/qz310@48#spi-max-frequency", node=NODE, name="spi-max-frequency", value=8000000)
    assert b.raised() == []
    b.edit("prop:app:/i2c/qz310@48#spi-max-frequency", value=10000000)
    one(b, "bus-speed-vs-limit", "firmware-reference")


def test_a_clock_outside_the_chips_range(b):
    b.fact("limit:mk77:hclk", of=f"chip:{CHIP}", param="fHCLK", max=Q("64 MHz"), clock=f"clk:{CHIP}:HCLK")
    b.fact("use:app:clock:HCLK#frequency", aspect="clock", subject=f"clk:{CHIP}:HCLK", setting="frequency", quantity=Q("64 MHz"), basis="read", how="registers")
    assert b.raised() == []
    b.edit("use:app:clock:HCLK#frequency", quantity=Q("80 MHz"))
    one(b, "clock-vs-limit", "firmware-reference")


@pytest.mark.parametrize("param,bound,raises", [("Supply voltage", "3 V", True), ("High-level input voltage", "3 V", False), ("Supply voltage", "3.6 V", False)])
def test_a_rail_outside_the_supply_range(b, param, bound, raises):
    b.edit("limit:qz310:vdd", param=param, max=Q(bound))
    assert b.raised() == (["rail-vs-limit"] if raises else [])


def test_a_part_with_two_supplies_is_judged_by_the_row_of_the_pad(b):
    b.edit("limit:qz310:vdd", max=Q("2 V"))
    b.part("U2", {"7": ("VDDIO", "3V3")}, type=SENSOR)
    b.fact("rel:kit:u2-io", subject="net:kit:3V3", predicate="powers", object="pad:kit:U2:7")
    assert b.raised() == []
    b.edit("limit:qz310:vdd", param="Supply voltage VDD")
    assert one(b, "rail-vs-limit", "schematic-reference")["subject"] == ["pad:kit:U2:4"]


def test_a_register_address_the_datasheet_contradicts(b):
    b.fact("treg:qz310:ctrl", of=SENSOR, name="CTRL", address="0x20", reset="0x0F")
    b.fact("const:app:drv.h#QZ310_REG_CTRL", name="QZ310_REG_CTRL", value=0x21, **{"from": "macro"})
    one(b, "register-vs-datasheet", "firmware-reference")


@pytest.mark.parametrize("name,value", [("QZ310_REG_CTRL", 0x20), ("QZ310_REG_CTRL", 0xA0), ("QZ310_CTRL", 0x0F), ("QZ310_REG_CTRL_MASK", 0x07),
                                        ("QZ311_REG_CTRL", 0x21)])
def test_a_constant_that_is_no_other_address_is_silent(b, name, value):
    b.fact("treg:qz310:ctrl", of=SENSOR, name="CTRL", address="0x20", reset="0x0F")
    b.fact("const:app:drv.h#" + name, name=name, value=value, **{"from": "macro"})
    assert b.raised() == []


# ---------------------------------------------------------------- the ledger

def test_a_confirmed_rework_reads_fixed_and_a_variants_own_drawing_does_not(b):
    b.edit("part:kit:R1", fitted=False)
    b.derive("part:kit:R1", fitted=True)
    assert b.of("bus-no-pull") == [("raised", PIN("PA0", "signal"))] and b.of("bus-no-pull", OTHER) == [("fixed", PIN("PA0", "signal"))]
    b.derive("part:kit:R1", rework=False, fitted=True)
    assert b.of("bus-no-pull", OTHER) == []


def test_a_fault_whose_part_a_rework_took_off_reads_fixed(b):
    b.edit(DEV, address="0x49")
    b.derive("part:kit:U2", fitted=False)
    [f] = [f for f in b.run() if f["state"] == "fixed" and f["config"] == OTHER]
    assert f["rule"] == "address-vs-strap" and f["fixed_by"] == ["rw:kit:swap"] and len(f["sides"]) == 2


def test_no_rule_asserts_from_a_proposed_fact(b):
    b.edit(DEV, address="0x49")
    b.rows[("strap:qz310:low", None)]["prov"] = "proposed"
    [f] = [f for f in b.run() if f["rule"] == "address-vs-strap"]
    assert f["state"] == "not-run" and f["reason"] == "rests on a proposed fact: strap:qz310:low; if it holds, the two disagree"


def test_a_side_with_no_cite_is_not_run(b):
    b.edit(DEV, address="0x49")
    b.rows[(DEV, None)]["cites"] = []
    [f] = [f for f in b.run() if f["rule"] == "address-vs-strap"]
    assert f["state"] == "not-run" and f["reason"] == f"a side has no cite: {DEV}; if it holds, the two disagree"


def test_one_fault_is_one_row_where_a_bridge_states_it_too(b):
    b.edit("use:app:periph:I2C1#speed", quantity=Q("1 MHz"))
    b.fact("bridge:speed", prov="engineer-confirmed", a={"kind": "use", "a": "use:app:periph:I2C1#speed", "field": "v.quantity"}, cmp="at-most",
           b={"kind": "limit", "a": "limit:qz310:scl", "field": "v.max"})
    assert b.raised() == ["bridge:speed"]


def test_every_row_meets_the_finding_schema(b):
    swap(b)
    feature(b)
    b.edit("part:kit:R1", fitted=False)
    b.edit(DEV, address="0x49")
    schema = json.loads((formats.SCHEMAS / "finding.schema.json").read_text())
    found = b.run()
    assert len([f for f in found if f["state"] == "raised"]) >= 3
    for f in found:
        jsonschema.validate(f, schema)
