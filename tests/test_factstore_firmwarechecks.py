from __future__ import annotations

from fractions import Fraction
from types import SimpleNamespace

import pytest

from bench import CHIP, SENSOR, Bench, Q
from embarch_atlas.factstore import clockmath, firmwarechecks
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.readers import stm32cube, zephyr

SPEED = "use:app:periph:I2C1#speed"


@pytest.fixture
def b() -> Bench:
    return Bench()


def rows(b: Bench, rule: str) -> list[tuple[str, str]]:
    return [(f["state"], f.get("reason", "")) for f in b.run() if f["rule"] == rule]


def state(b: Bench, rule: str) -> str:
    """`ok` where the rule judged and raised nothing."""
    found = rows(b, rule)
    return found[0][0] if found else "ok"


# ---------------------------------------------------------------- the sums

def said(**given):
    return lambda member: (given[member.replace(".", "_")], given[member.replace(".", "_")] if isinstance(given[member.replace(".", "_")], int) else None) \
        if member.replace(".", "_") in given else (None, None)


TREE = {"SYSCLKSource": "RCC_SYSCLKSOURCE_PLLCLK", "PLL_PLLState": "RCC_PLL_ON", "PLL_PLLSource": "RCC_PLLSOURCE_HSI", "PLL_PLLN": 8}


@pytest.mark.parametrize("family,given,mhz", [
    ("STM32G0B1", {**TREE, "PLL_PLLM": "RCC_PLLM_DIV1", "PLL_PLLR": "RCC_PLLR_DIV2"}, 64),
    ("STM32F407", {**TREE, "PLL_PLLN": 168, "PLL_PLLM": 8, "PLL_PLLP": "RCC_PLLP_DIV2"}, 168),
    ("STM32G071", {"SYSCLKSource": "RCC_SYSCLKSOURCE_HSI", "HSIDiv": "RCC_HSI_DIV4"}, 4),
    ("STM32G0B1", {**TREE, "PLL_PLLM": 0, "PLL_PLLR": "RCC_PLLR_DIV2"}, None),              # a code of the register, no divider
    ("STM32U575", {**TREE, "PLL_PLLM": "RCC_PLLM_DIV1", "PLL_PLLR": "RCC_PLLR_DIV2"}, None),
    ("STM32G0B1", {"PLL_PLLState": "RCC_PLL_ON"}, None),
])
def test_sysclk_is_what_the_structures_give_or_nothing(family, given, mhz):
    got = clockmath.hal_sysclk(family, said(**given), {"HSI": 16000000}.get)
    assert got == (None if mhz is None else mhz * 1000000)


def test_an_i2c_timing_register_gives_its_fastest_clock():
    rate = clockmath.i2c_rate(0x10320309, Fraction(16000000))
    assert 400000 < rate < 400000 * firmwarechecks.I2C_EDGES and rate < clockmath.i2c_rate(0x10320309, Fraction(16000000), filtered=False)


def registers(**fields):
    return lambda register, name: fields.get(f"{register}_{name}", 0)


def test_a_kernel_clock_follows_the_registers_and_an_spi_master_divides_it():
    tree = clockmath.Registers(registers(D2CCIP1R_SPI123SEL=0, PLLCKSELR_PLLSRC=2, PLLCKSELR_DIVM1=5, CR_PLL1ON=1, PLLCFGR_DIVQ1EN=1,
                                         PLL1DIVR_DIVN1=159, PLL1DIVR_DIVQ1=3), {"HSE": 25000000}.get)
    assert tree.kernel("SPI1") == 200000000 and tree.kernel("SPI6") is None and "PLL1DIVR" in tree.used
    assert clockmath.spi_rate({"CFG1": 3 << 28, "CFG2": 1 << 22}, tree.kernel("SPI1")) == 12500000
    assert clockmath.spi_rate({"CFG1": 3 << 28, "CFG2": 0}, tree.kernel("SPI1")) is None      # a slave
    off = clockmath.Registers(registers(PLLCKSELR_PLLSRC=2, PLLCKSELR_DIVM1=5), {"HSE": 25000000}.get)
    assert off.kernel("SPI1") is None


# ---------------------------------------------------------------- bus speed by the board

def bare(b: Bench) -> None:
    """The same board to a firmware that names no device."""
    b.drop(*(a for a, _ in list(b.rows) if a.startswith(("rep:", "dev:", "node:"))))


def test_a_bus_is_judged_by_the_parts_on_its_clock_net_without_a_named_device(b):
    bare(b)
    assert b.of("bus-speed-vs-limit") == [] and b.raised() == []
    b.edit(SPEED, quantity=Q("1 MHz"))
    [f] = [f for f in b.run() if f["state"] == "raised"]
    assert (f["rule"], f["pair"], f["subject"]) == ("bus-speed-vs-limit", "firmware-reference", ["part:kit:U2", SPEED])


def test_an_i2c_rate_a_little_over_its_mode_is_the_mode(b):
    bare(b)
    b.edit(SPEED, quantity=Q("476 kHz"), how="init-code")
    assert b.raised() == []
    b.edit(SPEED, how="devicetree-property")
    assert b.raised() == ["bus-speed-vs-limit"]


def test_a_bus_whose_speed_or_limit_is_missing_says_which(b):
    bare(b)
    b.drop("limit:qz310:scl")
    assert rows(b, "bus-speed-vs-limit") == [("not-run", "no limit or timing record of type:qz310 gives its clock's highest rate")]
    b.fact(SPEED, is_="gap", aspect="periph", subject=f"periph:{CHIP}:I2C1", setting="speed")
    assert "runs at is not held" in rows(b, "bus-speed-vs-limit")[0][1]


def test_a_part_of_two_buses_is_held_to_the_limit_of_the_one_it_is_on(b):
    bare(b)
    b.edit("limit:qz310:scl", param="SPI clock frequency SCLK")
    b.edit(SPEED, quantity=Q("1 MHz"))
    assert b.raised() == [] and rows(b, "bus-speed-vs-limit")[0][0] == "not-run"


# ---------------------------------------------------------------- oscillators

def oscillator(b: Bench, mode: str = "crystal", fitted: bool | None = True, text: str = "25MHz", rate: str = "25 MHz", **v) -> None:
    b.part("U1", {"8": ("OSC_IN", "XI"), "9": ("OSC_OUT", "XO"), "10": ("OSC32_IN", "LI"), "11": ("OSC32_OUT", "LO")}, chip=f"chip:{CHIP}", type="type:mk77")
    b.part("R8", {"1": (None, "XO"), "2": (None, "XD")}, text="0R_0402")
    b.part("C8", {"1": (None, "XI"), "2": (None, "GND")}, value=Q("12 pF"))
    if fitted is not None:
        b.part("Y1", {"1": (None, "XI"), "2": (None, "GND"), "3": (None, "XD")}, text=text, fitted=fitted)
    for setting, value in (("mode", {"value": mode}), ("frequency", {"quantity": Q(rate)})):
        b.fact(f"use:app:clock:HSE#{setting}", aspect="clock", subject=f"clk:{CHIP}:HSE", setting=setting, basis="read", how="init-code", **{**value, **v})


@pytest.mark.parametrize("given,want", [
    ({}, "ok"), ({"text": "16.000MHz"}, "raised"), ({"text": "ABC-12"}, "ok"), ({"fitted": False}, "raised"), ({"fitted": None}, "raised"),
    ({"mode": "bypass"}, "raised"),
])
def test_an_oscillator_against_what_is_on_its_pads(b, given, want):
    oscillator(b, **given)
    assert state(b, "clock-vs-crystal") == want


def test_a_missing_crystal_needs_a_board_read_in_full_and_nothing_unknown_on_the_pads(b):
    oscillator(b, fitted=None)
    b.part("U9", {"1": ("OUT", "XI"), "2": ("GND", "GND"), "3": ("VDD", "3V3")})
    assert "whether it is a crystal is not told" in rows(b, "clock-vs-crystal")[0][1]
    b.drop("part:kit:U9", "pad:kit:U9:1", "pad:kit:U9:2", "pad:kit:U9:3")
    b.coverage.clear()
    assert "every pad of the board was read" in rows(b, "clock-vs-crystal")[0][1]


def test_an_external_clock_on_the_input_is_what_bypass_asks_for(b):
    oscillator(b, mode="bypass", fitted=None)
    b.part("U9", {"1": ("OUT", "XI"), "2": ("GND", "GND"), "3": ("VDD", "3V3")})
    assert state(b, "clock-vs-crystal") == "ok"


@pytest.mark.parametrize("fitted,want", [(True, "raised"), (False, "ok")])
def test_a_slow_clock_from_an_rc_with_its_crystal_fitted(b, fitted, want):
    oscillator(b)
    b.part("Y2", {"1": (None, "LI"), "2": (None, "LO")}, text="32.768kHz", fitted=fitted)
    b.fact("use:app:periph:RTC#clock", aspect="periph", subject=f"periph:{CHIP}:RTC", setting="clock", value=f"clk:{CHIP}:LSI", basis="read", how="init-code")
    assert state(b, "clock-vs-crystal") == want


def test_a_proposed_oscillator_is_never_raised(b):
    oscillator(b, fitted=False)
    b.rows[("use:app:clock:HSE#mode", None)]["prov"] = "proposed"
    assert rows(b, "clock-vs-crystal")[0][0] == "not-run" and "if it holds, the two disagree" in rows(b, "clock-vs-crystal")[0][1]


# ---------------------------------------------------------------- supply

def converter(b: Bench, mode: str | None, coil: bool | None = True, to: str = "DEC") -> None:
    b.part("U1", {"20": ("DCC", "SW"), "21": ("DEC4", "DEC")}, chip=f"chip:{CHIP}", type="type:mk77")
    if coil is not None:
        b.part("L1", {"1": (None, "SW"), "2": (None, "SW2")}, value=Q("10 uH"), fitted=coil)
        b.part("L2", {"1": (None, "SW2"), "2": (None, to)}, value=Q("15 nH"))
    b.fact("use:app:periph:POWER#mode", is_="held" if mode else "absent", aspect="periph", subject=f"periph:{CHIP}:POWER", setting="mode", basis="read",
           how="init-code", **({"value": mode} if mode else {}))


@pytest.mark.parametrize("mode,coil,to,want", [
    ("dc-dc", True, "DEC", "ok"), ("dc-dc", False, "DEC", "raised"), ("dc-dc", None, "DEC", "raised"), ("dc-dc", True, "GND", "raised"),
    ("ldo", True, "DEC", "raised"), (None, True, "DEC", "raised"), (None, None, "DEC", "ok"), ("ldo", True, "ELSEWHERE", "not-run"),
])
def test_the_converter_against_its_inductor(b, mode, coil, to, want):
    converter(b, mode, coil, to)
    assert state(b, "supply-vs-inductor") == want


@pytest.mark.parametrize("mode", [None, "ldo", "dc-dc"])
def test_an_inductor_drawn_to_ground_is_a_fault_whatever_the_firmware_does(b, mode):
    converter(b, mode, True, "GND")
    found = {g.get("field"): g for g in b.run() if g["rule"] == "supply-vs-inductor"}
    assert found["wiring"]["state"] == "raised" and found["wiring"].get("image") is None
    assert ("never turns" in found["wiring"]["reason"]) == (mode != "dc-dc")
    assert (found["mode"]["state"] if "mode" in found else "ok") == ("raised" if mode == "dc-dc" else "ok")


# ---------------------------------------------------------------- inputs

@pytest.mark.parametrize("text,asks", [
    ("chip enable; do not leave floating", True), ("must be tied high or low", True), ("comparator input; tie to ground when unused", True),
    ("Enable input. This pin must not be left unconnected.", True), ("enable; may be left floating if unused", False),
    ("reset; internal pull-up; do not drive above VDD", False), ("must be connected to GND in I2C mode", False), ("clock input", False),
])
def test_the_words_that_ask_for_a_level(text, asks):
    assert firmwarechecks.must_drive({"v": {"direction": "in", "function": text}}) is asks
    assert not firmwarechecks.must_drive({"v": {"direction": "out", "function": text}})


def enable(b: Bench, net: str | None) -> None:
    b.part("U2", {"7": ("EN", net)}, type=SENSOR)
    b.fact("tpin:qz310:en", of=SENSOR, name="EN", numbers=["7"], direction="in", function="enable; do not leave floating")


@pytest.mark.parametrize("net,use,want", [
    (None, {}, "raised"), ("GND", {}, "ok"), ("LED_EN", {"function": "gpio", "direction": "out"}, "ok"),
    ("LED_EN", {"function": "gpio", "direction": "in", "pull": "up"}, "ok"), ("LED_EN", {"function": "gpio", "direction": "in", "pull": "none"}, "not-run"),
    ("LED_EN", {}, "not-run"),
])
def test_an_input_that_needs_a_level(b, net, use, want):
    enable(b, net)
    b.use("PA3", **use)
    assert state(b, "input-undriven") == want


def test_an_input_on_a_chip_pin_no_firmware_sets_up_is_raised_with_its_search(b):
    enable(b, "LED_EN")
    b.use("PA3", is_="absent", function=None)
    [f] = [f for f in b.run() if f["state"] == "raised"]
    assert (f["rule"], f["pair"]) == ("input-undriven", "firmware-reference") and f["sides"][0].get("absent", f["sides"][1].get("absent"))["searched"]
    b.part("R7", {"1": (None, "LED_EN"), "2": (None, "GND")}, value=Q("100 kOhm"))
    assert b.raised() == []


# ---------------------------------------------------------------- names in a header

def header(b: Bench, name: str, port: int, pin: int, expr: str | None = None) -> None:
    b.fact(f"periph:{CHIP}:GPIOA", chip=f"chip:{CHIP}", name="GPIOA", base="0x50000000")
    b.fact(f"const:app:{name}_PORT", name=f"{name}_PORT", value=port)
    b.fact(f"const:app:{name}_PIN", name=f"{name}_PIN", value=pin, **({"expr": expr} if expr else {}))


@pytest.mark.parametrize("pin,expr,want", [(1 << 4, "GPIO_PIN_4", ["pin-label-vs-net"]), (1 << 3, "GPIO_PIN_3", []), (4, None, []), (1 << 4, None, ["pin-label-vs-net"])])
def test_a_port_and_pin_define_against_the_net_of_its_name(b, pin, expr, want):
    header(b, "LED_EN", 0x50000000, pin, expr)
    for name in ("PA3", "PA4"):
        b.use(name, function="gpio")
    assert b.raised() == want


def test_a_define_of_a_pin_the_firmware_never_sets_up_says_nothing(b):
    header(b, "LED_EN", 0x50000000, 1 << 4)
    assert b.raised() == []


def test_a_constant_that_holds_a_pin_is_read_before_a_proposed_label(b):
    b.use("PA4", function="gpio", label="led_en")
    b.rows[("use:app:pin:PA4#function", None)]["prov"] = "proposed"
    b.fact("const:app:led_en", name="led_en", value=[0x50000000, 4], refs=[b.pin("PA4")])
    assert b.raised() == ["pin-label-vs-net"]


# ---------------------------------------------------------------- the readers' own terms

def cube(family: str = "stm32g0b1", **members) -> stm32cube.Image:
    e = stm32cube.Image.__new__(stm32cube.Image)
    e.chip_name, e.calls = family, {}
    e.L = SimpleNamespace(facts={"g": {"kind": "gate", "status": "held", "v": {"periph": "periph:x:SPI1", "field": "field:x:RCC:APBENR2:SPI1EN"}}})
    e._periphs = {"SPI1": "periph:x:SPI1"}
    unit = object()
    e.clock_init = {("SystemClock_Config", "s"): {k.replace("__", "."): [(str(v), v if isinstance(v, int) else None, {"d:" + k}, unit)] for k, v in members.items()}}
    e.evaluate = lambda text, unit: {"HSI_VALUE": 16000000}.get(text)
    e.used_macros = lambda text, unit: {"m:" + text}
    return e


CUBE = {"OscillatorType": "RCC_OSCILLATORTYPE_HSI", "PLL__PLLState": "RCC_PLL_ON", "PLL__PLLSource": "RCC_PLLSOURCE_HSI", "PLL__PLLM": "RCC_PLLM_DIV1",
        "PLL__PLLN": 8, "PLL__PLLR": "RCC_PLLR_DIV2", "SYSCLKSource": "RCC_SYSCLKSOURCE_PLLCLK", "AHBCLKDivider": "RCC_SYSCLK_DIV1", "APB1CLKDivider": "RCC_HCLK_DIV2"}


def test_a_hal_spi_master_runs_at_its_bus_clock_over_its_prescaler():
    handle = {"init": {"BaudRatePrescaler": [("SPI_BAUDRATEPRESCALER_16", 24, {"d:p"}, None)]}}
    deps: set[str] = set()
    assert cube(**CUBE).spi_rate(handle, "SPI1", deps) == (2000000, "")
    assert {"d:p", "m:HSI_VALUE", "d:PLL__PLLN", "d:APB1CLKDivider"} <= deps
    e = cube(**CUBE)
    e.clock_init[("low_power", "s")] = {"APB1CLKDivider": [("RCC_HCLK_DIV4", 1, {"d:q"}, None)]}
    assert e.spi_rate(handle, "SPI1", set()) == (None, stm32cube.NO_RATE), "two places set the bus clock two ways"
    assert cube("stm32h743", **CUBE).spi_rate(handle, "SPI1", set())[0] is None


def test_an_oscillator_structure_speaks_only_for_the_oscillators_it_names():
    e = cube(**CUBE, LSEState="RCC_LSE_ON", HSIState="RCC_HSI_ON")
    assert e.clock_said("LSEState")[0] is None and e.clock_said("HSIState")[0] == "RCC_HSI_ON"


def test_the_devicetree_says_which_oscillator_runs_and_how_an_nrf_is_supplied():
    e = zephyr.Reader.__new__(zephyr.Reader)
    chip = f"chip:{CHIP}"
    clk = lambda name: {"kind": "clk", "a": f"clk:{CHIP}:{name}", "v": {"name": name, "chip": chip}}
    e.chip, e.slug = chip, "app"
    e.L = SimpleNamespace(facts={n: clk(n) for n in ("HSE", "LSE", "LFCLK", "LFXO")}, get=lambda a: {
        "v": {"value": True}, "cites": [{"src": "s", "key": "k"}], "deps": ["s"]} if a.endswith("K32SRC_XTAL") else None)
    node = lambda name, **props: SimpleNamespace(name=name, props={k.replace("_", "-"): v for k, v in props.items()})
    e.nodes = {"/clocks/clk-hse": node("clk-hse", compatible="st,stm32-hse-clock", clock_frequency=8000000, hse_bypass=True),
               "/clocks/clk-lse": node("clk-lse", compatible="st,stm32-lse-clock", status="disabled"),
               "/reg": node("regulator", compatible="nordic,nrf5x-regulator", regulator_initial_mode=1)}
    e.periph_names = {"POWER": f"periph:{CHIP}:POWER"}
    e.okay = lambda p: "status" not in e.nodes[p].props
    e.strings = lambda p, prop: [x] if isinstance(x := e.nodes[p].props.get(prop), str) else []
    e.ints = lambda p, prop: [x] if type(x := e.nodes[p].props.get(prop)) is int else []
    e.dt_slice, e.pkey = lambda p, prop: f"slice:{p}:{prop}", lambda p, prop: {"src": "dts", "key": f"{p}:{prop}"}
    e.candidates = {}
    e.read_clocks()
    got = {(s.rpartition(":")[2], setting): row[0]["value"] or row[0]["quantity"] for (_, s, setting), row in e.candidates.items()}
    assert got == {("HSE", "enabled"): True, ("HSE", "mode"): "bypass", ("HSE", "frequency"): st.quantity("8 MHz"), ("POWER", "mode"): "dc-dc",
                   ("LFCLK", "source"): f"clk:{CHIP}:LFXO", ("LFCLK", "mode"): "crystal"}
