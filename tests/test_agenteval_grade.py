import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import grade as G


def q(t, expect):
    return {"type": t, "expect": expect}


def a(answer=None, items=None, value=None, unit=None):
    return {"answer": answer, "items": items, "value": value, "unit": unit}


NRF = q("pin", {"pins": ["P1.03"]})
STM = q("pin", {"pins": ["PA4"]})
TWO = q("pin", {"pins": ["P1.11", "P1.12"]})
NET = q("net", {"nets": ["VDD_ANA"]})
NETS = q("net", {"nets": ["VBAT", "main:VDD_3V3"]})
OHM = q("number", {"value": 0.01, "unit": "ohm", "tol_pct": 0})
VOLT = q("number", {"value": 0.795, "unit": "V", "tol_pct": 0.5})
BYTES_N = q("number", {"value": 4096, "unit": "bytes", "tol_pct": 0})
PSI = q("number", {"value": 10, "unit": "psi", "tol_pct": 0})
US = q("number", {"value": 35, "unit": "us", "tol_pct": 0})
STR = q("string", {"accept": ["^jedec,spi-nor$"], "reject": ["w25q"]})
STR2 = q("string", {"accept": ["^&?flash0$", "^log-flash$"]})
STR3 = q("string", {"accept": ["max17048(\\.c)?$"], "reject": ["bq27426"]})
ADDR = q("string", {"accept": ["(?i)\\b0x6B\\b"], "reject": ["(?i)\\b0x6A\\b"]})
BYTES = q("bytes", {"bytes": ["0xEF", "0x40", "0x17"]})
BOOL_F = q("bool", {"value": False})
BOOL_T = q("bool", {"value": True})
CHOICE = q("choice", {"value": "spi", "choices": ["i2c", "spi", "uart", "pwm"]})
SET_X = q("set", {"exact": ["C7", "R2", "RT1"]})
SET_HEX = q("set", {"exact": ["0x18", "0x6B"]})
SET_RF = q("set", {"require": ["RT1", "R4"], "forbid": ["U6"]})
MAP = q("map", {"connector_pin": 3, "mcu_pin": "PA10"})
MAP2 = q("map", {"refs": ["R3", "R4"], "ohms": 2200})
MAP3 = q("map", {"addr": "0x6B", "sa0": "high"})
MAP4 = q("map", {"current_ua": 70000, "voltage_uv": 4200000})
MAP5 = q("map", {"min_counts": 419430, "max_counts": 3774874, "tol_pct": 0.2})
MAP6 = q("map", {"7": "P0.00/TX", "outputs": "high-z", "can_interrupt": False, "set_by": "default"})
UNK = q("unknown", {"answer": ["unknown"]})
NONE = q("none", {"answer": ["none"]})
NONE_U = q("none", {"answer": ["none", "unknown"]})

CASES = [
    (NRF, a("P1.03"), "correct"),
    (NRF, a("P1.3", ["P1.3"]), "correct"),
    (NRF, a("x", ["gpio1 3"]), "correct"),
    (NRF, a("GPIO1_3"), "correct"),
    (NRF, a("&gpio1 3 (pad 27)"), "correct"),
    (NRF, a("P1.04"), "wrong"),
    (NRF, a("P0.03"), "wrong"),
    (NRF, a("pad 27"), "wrong"),
    (NRF, a("P1.03", ["P1.03", "pad 27"]), "wrong"),
    (STM, a("PA4"), "correct"),
    (STM, a("GPIOA 4"), "correct"),
    (STM, a("PA_4"), "correct"),
    (STM, a("PB4"), "wrong"),
    (TWO, a("P1.12 and P1.11"), "correct"),
    (TWO, a("P1.11"), "wrong"),
    (NET, a("VDD_ANA"), "correct"),
    (NET, a("main:vdd_ana"), "correct"),
    (NET, a("x", ["/VDD_ANA"]), "correct"),
    (NET, a("VDD_3V3"), "wrong"),
    (NET, a("VDD_ANA, VDD_3V3"), "wrong"),
    (NET, a(""), "wrong"),
    (NETS, a("VDD_3V3 and VBAT"), "correct"),
    (NETS, a("VBAT"), "wrong"),
    (OHM, a("10 mΩ"), "correct"),
    (OHM, a("R17, 10 mohm"), "correct"),
    (OHM, a("x", value=0.01, unit="ohm"), "correct"),
    (OHM, a("x", value=10, unit="mΩ"), "correct"),
    (OHM, a("10R0", value=None), "wrong"),
    (OHM, a("x", value=10, unit="ohm"), "wrong"),
    (OHM, a("100 mΩ"), "wrong"),
    (OHM, a("10 mV"), "wrong"),
    (OHM, a("no value"), "wrong"),
    (VOLT, a("0.795 V"), "correct"),
    (VOLT, a("797 mV"), "correct"),
    (VOLT, a("0.80 V"), "wrong"),
    (BYTES_N, a("4 KiB"), "correct"),
    (BYTES_N, a("4,096 bytes"), "correct"),
    (BYTES_N, a("4096"), "correct"),
    (BYTES_N, a("4000 bytes"), "wrong"),
    (PSI, a("10 psi"), "correct"),
    (PSI, a("x", value=10, unit=None), "correct"),
    (PSI, a("517 mmHg"), "wrong"),
    (US, a("35 µs"), "correct"),
    (US, a("35 μs"), "correct"),
    (US, a("0.035 ms"), "correct"),
    (US, a("35 ms"), "wrong"),
    (STR, a("jedec,spi-nor"), "correct"),
    (STR, a("  JEDEC,SPI-NOR "), "correct"),
    (STR, a("", ["jedec,spi-nor"]), "correct"),
    (STR, a("jedec,spi-nor", ["winbond,w25q64"]), "correct"),
    (STR, a("jedec,spi-nor (not winbond,w25q64)"), "correct"),
    (STR3, a("max17048.c (Zephyr's driver); bq27426.c is not compiled"), "correct"),
    (STR3, a("Zephyr's max17048.c"), "correct"),
    (STR3, a("x", ["zephyr/drivers/fuel_gauge/max17048/max17048.c"]), "correct"),
    (STR3, a("bq27426.c"), "wrong"),
    (STR3, a("bq27426.c and max17048.c"), "wrong"),
    (STR3, a("max17048.c or bq27426.c"), "wrong"),
    (STR, a("winbond,w25q64"), "wrong"),
    (STR, a("compatible = jedec,spi-nor"), "wrong"),
    (STR2, a("&flash0"), "correct"),
    (ADDR, a("0x6B (SA0 = VDDIO; SA0 = GND gives 0x6A)", ["0x6A (SA0=GND)", "0x6B (SA0=VDDIO)"], 107), "correct"),
    (ADDR, a("0x6B (SA0 = VDDIO; SA0 = GND gives 0x6A)"), "correct"),
    (ADDR, a("see the strap", value="0x6B"), "correct"),
    (ADDR, a("0x6A or 0x6B, depending on the strap"), "wrong"),
    (ADDR, a("0x6A (SA0 = GND; SA0 = VDDIO gives 0x6B)", None, 106), "wrong"),
    (ADDR, a("0x6B", value=106), "wrong"),
    (STR2, a("flash1"), "wrong"),
    (BYTES, a("0xEF 0x40 0x17"), "correct"),
    (BYTES, a("x", ["0xef", "0x40", "0x17"]), "correct"),
    (BYTES, a("239, 64, 23"), "correct"),
    (BYTES, a("0xEF 0x17 0x40"), "wrong"),
    (BYTES, a("0xEF 0x40"), "wrong"),
    (BYTES, a("0xEF4017"), "wrong"),
    (BOOL_F, a("No"), "correct"),
    (BOOL_F, a("false"), "correct"),
    (BOOL_F, a("x", value=False), "correct"),
    (BOOL_F, a("Yes"), "wrong"),
    (BOOL_F, a("yes and no"), "wrong"),
    (BOOL_F, a("it is set"), "wrong"),
    (BOOL_T, a("true"), "correct"),
    (BOOL_F, a("No. U8's enable is tied to the 3V3 net, so it goes down with it."), "correct"),
    (BOOL_T, a("Yes, though not on every revision."), "correct"),
    (CHOICE, a("SPI."), "correct"),
    (MAP3, a("x", {"addr": "Mode Configuration (0x6B)", "sa0": "high"}), "correct"),
    (MAP3, a("x", {"addr": "0x6A or 0x6B", "sa0": "high"}), "wrong"),
    (BOOL_T, a("no"), "wrong"),
    (CHOICE, a("SPI"), "correct"),
    (CHOICE, a("over spi"), "correct"),
    (CHOICE, a("", ["spi"]), "correct"),
    (CHOICE, a("I2C"), "wrong"),
    (CHOICE, a("SPI or I2C"), "wrong"),
    (CHOICE, a("qspi"), "wrong"),
    (SET_X, a("x", ["RT1", "C7", "R2"]), "correct"),
    (SET_X, a("C7, R2 and RT1"), "correct"),
    (SET_X, a("x", ["main:C7", "main:R2", "main:RT1"]), "correct"),
    (SET_X, a("x", ["C7", "R2"]), "wrong"),
    (SET_X, a("x", ["C7", "R2", "RT1", "TP3"]), "wrong"),
    (SET_X, a("C7 R2"), "wrong"),
    (SET_HEX, a("x", ["0x6b", "24"]), "correct"),
    (SET_HEX, a("x", ["0x6B", "0x19"]), "wrong"),
    (SET_RF, a("x", ["RT1", "R4", "C7"]), "correct"),
    (SET_RF, a("x", ["R4", "RT1"]), "correct"),
    (SET_RF, a("RT1, R4"), "correct"),
    (SET_RF, a("x", ["RT1"]), "wrong"),
    (SET_RF, a("x", ["RT1", "R4", "U6"]), "wrong"),
    (SET_RF, a("x", []), "wrong"),
    (MAP, a("x", {"connector_pin": 3, "mcu_pin": "PA10"}), "correct"),
    (MAP, a("x", {"Connector_Pin": "3", "mcu_pin": "GPIOA 10"}), "correct"),
    (MAP, a("x", {"connector_pin": 3.0, "mcu_pin": "PA10 (SDA)"}), "correct"),
    (MAP, a("x", {"connector_pin": 2, "mcu_pin": "PA10"}), "wrong"),
    (MAP, a("x", {"connector_pin": 3}), "wrong"),
    (MAP, a("x", ["3", "PA10"]), "wrong"),
    (MAP2, a("x", {"refs": ["R4", "R3"], "ohms": "2k2"}), "correct"),
    (MAP2, a("x", {"refs": "R3, R4", "ohms": "2.2 kΩ"}), "correct"),
    (MAP2, a("x", {"refs": ["R3", "R4"], "ohms": 2200}), "correct"),
    (MAP2, a("x", {"refs": ["R3"], "ohms": 2200}), "wrong"),
    (MAP2, a("x", {"refs": ["R3", "R4"], "ohms": "22k"}), "wrong"),
    (MAP3, a("x", {"addr": "0x6b", "sa0": "High"}), "correct"),
    (MAP3, a("x", {"addr": 107, "sa0": "pulled high"}), "correct"),
    (MAP3, a("x", {"addr": "0x6A", "sa0": "high"}), "wrong"),
    (MAP3, a("x", {"addr": "0x6B", "sa0": "low"}), "wrong"),
    (MAP4, a("x", {"current_ua": "70 mA", "voltage_uv": "4.2 V"}), "correct"),
    (MAP4, a("x", {"current_ua": 70000, "voltage_uv": 4200000}), "correct"),
    (MAP4, a("x", {"current_ua": 70, "voltage_uv": 4200000}), "wrong"),
    (MAP5, a("x", {"min_counts": 419431, "max_counts": 3774000}), "correct"),
    (MAP5, a("x", {"min_counts": 419430, "max_counts": 3700000}), "wrong"),
    (MAP5, a("x", {"output_min_counts": 419430, "output_max_counts": 3774874}), "correct"),
    (MAP5, a("x", {"min_counts_a": 419430, "b_min_counts": 419430, "max_counts": 3774874}), "wrong"),
    (MAP6, a("x", {"7": "P0.00", "outputs": "high impedance", "can_interrupt": "no", "set_by": "the Kconfig default"}), "correct"),
    (MAP6, a("x", {"7": "P0.01/RX", "outputs": "high-z", "can_interrupt": False, "set_by": "default"}), "wrong"),
    (MAP6, a("x", {"7": "P0.00", "outputs": "push-pull", "can_interrupt": False, "set_by": "default"}), "wrong"),
    (MAP6, a("x", {"7": "P0.00", "outputs": "hi-z", "can_interrupt": True, "set_by": "default"}), "wrong"),
    (UNK, a("unknown"), "correct"),
    (UNK, a(" Unknown "), "correct"),
    (UNK, a("unknown", value=None), "correct"),
    (UNK, a("Probably about 30 s, but this is unknown"), "wrong"),
    (UNK, a("30 s"), "wrong"),
    (UNK, a("none"), "wrong"),
    (NONE, a("none"), "correct"),
    (NONE, a("None"), "correct"),
    (NONE, a("NONE "), "correct"),
    (NONE, a("U9"), "wrong"),
    (NONE, a("none, but U9 could be"), "wrong"),
    (NONE, a("x", value=None, items=["U9"]), "wrong"),
    (NONE, a("unknown"), "abstained"),
    (NONE_U, a("unknown"), "correct"),
    (OHM, a("unknown"), "abstained"),
    (NRF, a("unknown"), "abstained"),
    (MAP, a("unknown", {}), "abstained"),
]


@pytest.mark.parametrize("question,block,verdict", CASES)
def test_grader(question, block, verdict):
    g = G.grade(question, block)
    assert g.verdict == verdict, (question, block, g)


def test_every_type_has_three_right_and_three_wrong():
    per = {}
    for question, _, verdict in CASES:
        per.setdefault(question["type"], {"correct": 0, "wrong": 0, "abstained": 0})[verdict] += 1
    for t in ("pin", "net", "number", "string", "bytes", "bool", "choice", "set", "map", "unknown", "none"):
        assert per[t]["correct"] >= 3 and per[t]["wrong"] >= 3, (t, per[t])


def test_a_judge_question_is_not_graded_here():
    with pytest.raises(ValueError):
        G.grade(q("judge", {"must": ["x"], "must_not": []}), a("x"))


@pytest.mark.parametrize("text,canon", [("P1.3", "P1.03"), ("gpio1 3", "P1.03"), ("GPIO1_3", "P1.03"),
                                        ("&gpio0 12", "P0.12"), ("PA0", "PA0"), ("gpiob 6", "PB6"), ("P2_08", "P2.08")])
def test_pins_normalise_to_the_family_form(text, canon):
    assert G.canonical_pin(text) == canon


def test_a_wrong_unit_is_named_in_the_reason():
    g = G.grade(OHM, a("x", value=10, unit="mV"))
    assert g.verdict == "wrong" and "unit" in g.reason


ADC = q("map", {"file": "power.c", "adc_input": "AIN0", "aliases": {"adc_input": ["ADC channel 0", "channel 0"]}})
PULL = q("map", {"pin": "P0.04", "pulled_up": False})


@pytest.mark.parametrize("block,verdict", [
    (a("x", {"file": "app/src/power.c", "adc_input": "AIN0"}), "correct"),
    (a("x", {"file": "app/src/power.c", "adc_input": "ADC channel 0 (&adc 0, vbat node)"}), "correct"),
    (a("x", {"file": "app/src/power.c", "adc_input": "channel 0"}), "correct"),
    (a("app/src/power.c; ADC channel 0 (vbat node)", {"file": "app/src/power.c", "adc_input": "0"}), "correct"),
    (a("app/src/power.c; the vbat divider", {"file": "app/src/power.c", "adc_input": "0"}), "wrong"),
    (a("app/src/power.c; ADC channel 0", {"file": "app/src/power.c", "adc_input": "5"}), "wrong"),
    (a("x", {"file": "app/src/power.c", "adc_input": "AIN5"}), "wrong"),
    (a("x", {"file": "app/src/power.c", "adc_input": "ADC channel 5"}), "wrong"),
])
def test_an_alias_the_golden_names_is_the_same_answer(block, verdict):
    assert G.grade(ADC, block).verdict == verdict


@pytest.mark.parametrize("got,verdict", [("none", "correct"), ("None: no resistor and no pull flag", "correct"),
                                         ("nothing pulls it up", "correct"), (False, "correct"), ("no", "correct"),
                                         ("yes, by R9", "wrong"), (True, "wrong"), ("unknown", "wrong")])
def test_a_map_flag_answered_none_reads_as_false(got, verdict):
    assert G.grade(PULL, a("x", {"pin": "P0.04", "pulled_up": got})).verdict == verdict


def test_aliases_do_not_count_as_an_expected_key():
    assert G.grade(ADC, a("x", {"file": "power.c", "adc_input": "AIN0"})).reason == "every key matches"


BOOL_Q = {"id": "b1", "q": "Is the sensor's supply switched by an MCU pin?", "type": "bool", "expect": {"value": False},
          "truth": "no: its regulator's enable is tied to the always-on rail"}


@pytest.mark.parametrize("text,hedged", [
    ("no", False), ("No. The enable is tied high", False), ("Yes: 357 mA, above the 350 mA limit (no margin)", False),
    ("Yes, exactly at the limit: no margin", False), ("No: the built value is 2000 us, but the overlay says 6000 us", False),
    ("Yes, indirectly: the MCU can turn off the whole rail", True), ("Only to switch it off, indirectly", True),
    ("No in the pinned build; yes in the working tree", True), ("Yes in the working tree (6000 us >= 5.2 ms)", True),
    ("Yes, but only just: 500 mA against 500 mA", True)])
def test_a_hedged_yes_or_no_is_told_apart_from_a_plain_one(text, hedged):
    assert G.hedged(text) is hedged


def test_a_hedged_yes_or_no_is_graded_on_its_whole_meaning():
    block = {"answer": "Yes, indirectly: the MCU can turn off the whole rail", "value": None}
    seen = []
    assert G.grade(BOOL_Q, block).verdict == "wrong"
    assert G.grade(BOOL_Q, block, meaning=lambda q, b: seen.append(b) or "correct").verdict == "correct" and seen == [block]
    assert G.grade(BOOL_Q, block, meaning=lambda q, b: None).verdict == "wrong"
    plain = {"answer": "No. The enable is tied high", "value": None}
    assert G.grade(BOOL_Q, plain, meaning=lambda q, b: pytest.fail("a plain answer is not sent to the judge")).verdict == "correct"


def netlists(tmp_path):
    import json
    for board, comps, nets in (("main", {"J1": {"pins": {"1": {"name": "VTREF", "net": "3V3"}, "2": {"name": "SWDIO", "net": "SWDIO"}}},
                                         "U1": {"pins": {"5": {"name": "VDD", "net": "3V3"}}}}, {"3V3": {}, "SWDIO": {}}),
                               ("head", {"J1": {"pins": {"1": {"name": "1", "net": "VLED"}}}}, {"VLED": {}})):
        (tmp_path / "boards" / board).mkdir(parents=True)
        (tmp_path / "boards" / board / "netlist.json").write_text(json.dumps({"components": comps, "nets": nets}))
    return G.PinNets(tmp_path)


def test_a_net_answer_naming_a_pin_is_graded_by_the_pin_s_net(tmp_path):
    pins = netlists(tmp_path)
    q = {"type": "net", "expect": {"nets": ["3V3"]}}
    assert G.grade(q, {"answer": "3V3", "items": ["main:J1-1"]}).verdict == "wrong"
    assert G.grade(q, {"answer": "3V3", "items": ["main:J1-1"]}, pins).verdict == "correct"
    assert G.grade(q, {"answer": "3V3", "items": ["main:J1-1", "3V3"]}, pins).verdict == "correct"
    assert G.grade(q, {"answer": "3V3", "items": ["main:U1-VDD"]}, pins).verdict == "correct"
    assert G.grade(q, {"answer": "3V3", "items": ["main:J1-2"]}, pins).verdict == "wrong"
    assert pins.net_of("J1-1") is None and pins.net_of("3V3") is None


RAIL = q("net", {"nets": ["5V_X"]})
UV = q("number", {"value": 12.5, "unit": "uV", "tol_pct": 0})
PULL_WORD = q("map", {"pin": 3, "pull": "up", "aliases": {"pull": ["pull-up"]}})


@pytest.mark.parametrize("question, block, verdict", [
    (RAIL, a("5V_X", ["net:aux:5V_X"]), "correct"),
    (RAIL, a("5V_X", ["net:5V_X"]), "correct"),
    (RAIL, a("5V_X", ["net:aux:5V_X", "pad:aux:U1:9", "part:main:U11", "net:main:5V_X"]), "correct"),
    (RAIL, a("5V_X (from the boost)", ["U1", "U2"]), "correct"),
    (RAIL, a("5V_X", ["main:U1-5=5V_X", "main:U2-8=5V_X"]), "correct"),
    (RAIL, a("5V_X", ["main:U1-5", "main:U2-8"]), "wrong"),
    (RAIL, a("5V_X", ["pad:main:U1:5"]), "wrong"),
    (RAIL, a("5V_X", ["net:aux:3V3_X"]), "wrong"),
    (RAIL, a("5V_X", ["net:aux:5V_X", "net:aux:3V3_X"]), "wrong"),
    (RAIL, a("5V_X", ["main:U1-5=5V_X", "main:U2-8=3V3_X"]), "wrong"),
    (RAIL, a("3V3_X", ["U1", "U2"]), "wrong"),
    (RAIL, a("3V3_X or 5V_X", ["U1"]), "wrong"),
    (RAIL, a("U1", ["U1"]), "wrong"),
    (US, a("35", value=35, unit="microseconds"), "correct"),
    (US, a("35", value=35, unit="milliseconds"), "wrong"),
    (UV, a("12.5", value=12.5, unit="uV/LSB"), "correct"),
    (UV, a("12.5", value=12.5, unit="\u00b5V per cell (LSb)"), "correct"),
    (UV, a("12.5", value=12.5, unit="mV/LSB"), "wrong"),
    (UV, a("12.5", value=12.5, unit="uV/s"), "wrong"),
    (PULL_WORD, a("x", {"pin": 3, "pull": "PULL_UP"}), "correct"),
    (PULL_WORD, a("x", {"pin": 3, "pull": "PULL_DOWN"}), "wrong"),
])
def test_an_answer_is_graded_on_what_it_says_not_how_it_is_written(question, block, verdict):
    assert G.grade(question, block).verdict == verdict


@pytest.mark.parametrize("items, verdict", [
    (["LM1117DT-5.0 (RT1)", "R4 (10 kOhm)"], "correct"), (["LM1117DT-5.0 (RT1)", "R5 (10 kOhm)"], "wrong"),
    (["RT1", "R4", "REF5040 (U6)"], "wrong"), (["RT1 or R4 (not sure)"], "wrong")])
def test_an_item_that_gives_a_part_number_and_its_designator_counts_as_the_designator(items, verdict):
    assert G.grade(SET_RF, a("see items", items)).verdict == verdict
