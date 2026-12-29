from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture
import factstore_cmsis_fixture as fx
from embarch_atlas.factstore import readers
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.readers import cmsis

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas" / "factstore"


@pytest.fixture()
def made(tmp_path):
    t = fx.make(tmp_path)
    return t, readers.build(t["roots"], t["request"], tmp_path / "store")


def fact(store: st.Store, address: str) -> dict:
    found = store.get(address)
    assert found is not None, address
    return found


def test_a_built_image_meets_the_contract_and_its_schemas(made):
    _, store = made
    assert st.check(store) == []
    validator = jsonschema.Draft202012Validator(json.loads((SCHEMAS / "fact.schema.json").read_text()))
    assert [e.message for f in store.facts for e in validator.iter_errors(f)] == []
    image = store.image("img:probe")
    assert image["built"] is True and image["identity"]["toolchain"] == fx.TOOLCHAIN
    assert image["identity"]["project"] == "lumen" and image["identity"]["configuration"] == "Debug"
    assert image["identity"]["defines"] == ["DEBUG", "LUMEN_BOARD=2"]
    assert image["outputs"] == ["src:out:deps", "src:out:elf", "src:out:listing", "src:out:makefile", "src:out:map"]
    assert store.cost["build"]["binding.cmsis"]["how"] == "measured"


def test_the_input_ledger_names_each_units_inputs_and_the_toolchain(made):
    _, store = made
    unit = store.sources["src:set:unit:Core/Src/main.c"]
    assert unit["members"] == ["src:file:fw:Core/Inc/device.h", "src:file:fw:Core/Inc/pads.h", "src:file:fw:Core/Src/main.c",
                               "src:tool:compiler"]
    assert store.sources["src:tool:compiler"]["label"] == fx.TOOLCHAIN
    assert store.sources["src:out:elf"]["from"] == "src:set:all"
    assert "src:file:fw:LUMEN_FLASH.ld" in store.sources["src:set:all"]["members"]


def test_a_second_build_in_another_folder_gives_the_same_bytes(made, tmp_path):
    t, store = made
    request = copy.deepcopy(t["request"])
    request["images"][0]["outputs"] = str(t["build_b"])
    again = readers.build(t["roots"], request, tmp_path / "again")
    assert again.manifest["content"] == store.manifest["content"]
    for name in st.contract()["fact_files"] + st.contract()["content_files"]:
        assert (tmp_path / "again" / name).read_bytes() == (tmp_path / "store" / name).read_bytes()


def test_the_code_plane_comes_from_the_elf_the_map_and_the_listing(made):
    _, store = made
    main = fact(store, "symb:probe:board_init")
    assert main["v"]["linked"] is True and main["v"]["unit"] == "unit:probe:Core/Src/main.c" and main["v"]["type"] == "function"
    dropped = fact(store, "symb:probe:unused_helper")
    assert dropped["v"]["linked"] is False and dropped["v"]["section"] == ".text.unused_helper" and "addr" not in dropped["v"]
    assert fact(store, "symb:probe:beacon")["v"]["type"] == "object"
    calls = {f["v"]["callee"]: f["v"].get("seq") for f in store.select(kind="call") if f["v"]["caller"] == "symb:probe:main"}
    assert calls == {"board_init": 1, "blink": 2}
    assert fact(store, "link:probe:FLASH")["v"]["size"] == 0x40000
    assert fact(store, "sym:probe:LUMEN_BOARD")["v"]["value"] == 2 and fact(store, "sym:probe:DEBUG")["v"]["value"] == 1
    assert fact(store, "const:probe:TICK_PRIORITY")["v"] == {"name": "TICK_PRIORITY", "value": 5, "from": "macro",
                                                             "expr": "(BEACON_RATE_HZ + 1U)"}
    assert fact(store, "const:probe:mode_alt")["v"] == {"name": "mode_alt", "value": 2, "from": "enum"}
    beacon = fact(store, "const:probe:beacon")["v"]
    assert beacon["from"] == "initializer" and beacon["value"] == [0x48000400, 3] and beacon["refs"] == ["pin:stm32l432:PB3"]


def test_comments_become_remarks_in_their_function_or_on_their_macro(made):
    _, store = made
    remarks = {f["v"]["text"]: f for f in store.select(kind="remark")}
    inside = remarks["the sense input stays analog for the comparator"]
    assert inside["v"]["in"] == "symb:probe:board_init" and inside["a"].startswith("remark:probe:Core/Src/main.c#board_init~")
    assert inside["cites"] == [{"src": "src:file:fw:Core/Src/main.c", "line": 8}]
    assert remarks["blink rate of the beacon pad"]["v"]["on"] == "BEACON_RATE_HZ"


def test_register_writes_are_read_statically_through_the_project_macros(made):
    _, store = made
    regops = {f["a"]: f["v"] for f in store.select(kind="regop")}
    mode = regops["regop:probe:board_init>GPIOB.MODER"]
    assert mode["on"] == "GPIOB->MODER" and mode["type"] == "GPIO_TypeDef" and mode["op"] == "modify"
    assert mode["reg"] == "reg:stm32l432:GPIOB:MODER" and mode["field"] == "field:stm32l432:GPIOB:MODER:MODE3" and mode["value"] == 1
    assert "idiom:probe:pad_mode" in mode["refs"] and "pin:stm32l432:PB3" in mode["refs"]
    enable = regops["regop:probe:board_init>RCC.AHB2ENR"]
    assert enable["op"] == "set" and enable["field"] == "field:stm32l432:RCC:AHB2ENR:GPIOAEN"
    assert regops["regop:probe:blink>GPIOB.ODR"]["op"] == "write"
    seqs = sorted(v["seq"] for v in regops.values() if v["in"] == "symb:probe:board_init")
    assert seqs == sorted(set(seqs))


def test_an_own_pin_macro_is_a_proposed_idiom_and_its_lines_are_inferred(made):
    _, store = made
    idiom = fact(store, "idiom:probe:pad_mode")
    assert idiom["prov"] == "proposed"
    assert idiom["v"]["args"] == [{"name": "port", "means": "port"}, {"name": "n", "means": "pin"}, {"name": "mode", "means": "MODER"},
                                  {"name": "pull", "means": "PUPDR"}]
    function = fact(store, "use:probe:pin:PB3#function")
    assert function["v"]["value"] == "gpio" and function["v"]["basis"] == "inferred" and function["v"]["how"] == "idiom"
    assert function["prov"] == "proposed" and function["v"]["label"] == "beacon" and "idiom:probe:pad_mode" in function["premises"]
    assert fact(store, "use:probe:pin:PB3#direction")["v"]["value"] == "out"
    assert fact(store, "use:probe:pin:PB3#pull")["v"]["value"] == "up"
    assert fact(store, "use:probe:pin:PB3#initial-level")["v"]["value"] == "high"
    assert fact(store, "use:probe:pin:PA0#function")["v"]["value"] == "analog"
    assert fact(store, "use:probe:pin:PA0#drive")["v"]["value"] == "none"


def test_every_pin_slot_is_a_line_a_gap_or_not_applicable(made):
    _, store = made
    assert fact(store, "use:probe:pin:PB3#drive")["status"] == "gap"
    assert fact(store, "use:probe:pin:PC14#function")["status"] == "gap"
    supply = fact(store, "use:probe:pin:VDD#pull")
    assert supply["status"] == "na" and supply["premises"] == ["pin:stm32l432:VDD"]
    image = store.image("img:probe")
    assert {k[1] for k in st.slots(store, image) if k[0] == "pin"} >= {"pin:stm32l432:PA0", "pin:stm32l432:PB3", "pin:stm32l432:VDD"}


def test_peripheral_and_interrupt_lines_and_the_handler_read_from_the_vector_table(made):
    _, store = made
    assert fact(store, "use:probe:periph:GPIOA#enabled")["v"]["value"] is True
    assert fact(store, "use:probe:periph:GPIOA#clock")["status"] == "gap"
    assert fact(store, "use:probe:irq:TIM2#enabled")["v"]["value"] is True
    assert fact(store, "use:probe:irq:TIM2#priority")["v"]["value"] == 5
    handler = fact(store, "use:probe:irq:TIM2#handler")
    assert handler["v"]["value"] == "TIM2_IRQHandler" and handler["v"]["basis"] == "read" and handler["prov"] == "deterministic"
    assert handler["cites"] == [{"src": "src:out:elf", "key": ".isr_vector+0xb0"}]


def test_an_edit_stales_the_facts_of_its_unit_and_leaves_the_other_unit_fresh(made, tmp_path):
    t, store = made
    path = t["fw"] / "Core" / "Src" / "blink.c"
    path.write_text(path.read_text().replace("ODR = 0", "ODR = 1"))
    seen = readers.versions(store, t["roots"])
    assert seen["unseen"] == []
    marks = st.marks(store, seen["versions"], seen["unseen"], seen["new"])
    assert marks["regop:probe:blink>GPIOB.ODR|*"] == {"mark": "stale", "files": ["Core/Src/blink.c"]}
    assert marks["use:probe:pin:PB3#function|*"]["mark"] == "fresh"
    assert marks["symb:probe:board_init|*"]["mark"] == "fresh"
    assert marks["idiom:probe:pad_mode|*"]["mark"] == "fresh"


def test_a_header_edit_stales_every_unit_that_read_it(made):
    t, store = made
    path = t["fw"] / "Core" / "Inc" / "pads.h"
    path.write_text(path.read_text().replace("4u", "8u"))
    marks = st.marks(store, readers.versions(store, t["roots"])["versions"])
    assert marks["const:probe:BEACON_RATE_HZ|*"]["mark"] == "stale"
    assert marks["regop:probe:blink>GPIOB.ODR|*"]["mark"] == "stale"
    assert marks["use:probe:pin:PB3#function|*"]["files"] == ["Core/Inc/pads.h"]


def test_the_toolchain_version_is_read_from_a_build_root_when_one_is_given(made):
    t, store = made
    tool = store.sources["src:tool:compiler"]
    assert cmsis.source_version(tool, {"build": t["build_a"]}) == tool["version"]
    assert cmsis.source_version(tool, {}) == tool["version"]
    (t["build_a"] / "makefile").write_text("# Toolchain: Another GNU Arm (9.9)\n")
    assert cmsis.source_version(tool, {"build": t["build_a"]}) == st.digest("Another GNU Arm (9.9)")


def test_an_unchanged_tree_updates_to_the_same_store(made, tmp_path):
    t, store = made
    same = readers.update(store, t["roots"], tmp_path / "same")
    assert same.manifest["content"] == store.manifest["content"]


def test_the_static_reader_pieces():
    assert cmsis.demangle("_ZN4Lamp5setupEv") == "Lamp::setup"
    assert cmsis.demangle("_Z4tickv") == "tick"
    assert cmsis.demangle("plain") is None
    code, comments = cmsis.strip_code('int a; // note\nchar *s = "x;y"; /* b */\n')
    assert "note" not in code and ";y" not in code and [c[1] for c in comments] == [" note", " b "]
    assert cmsis.split_top("a, f(b, c), d") == ["a", "f(b, c)", "d"]
    assert cmsis.reg_ops("if (x) GPIOA->BSRR = 1U") == [("write", "GPIOA->BSRR", ["1U"])]
    assert cmsis.reg_ops("while(!(RCC->CR & 2))")[0] == ("read", "RCC->CR", [])
    assert cmsis.gpio_kind("AFSEL12") == ("AFR", 12) and cmsis.gpio_kind("CR1") == (None, None)


def test_assignments_to_globals_local_aggregates_and_bit_building_are_assign_facts(made):
    _, store = made
    assigns = {f["v"]["target"]: f for f in store.select(kind="assign") if f["v"]["in"] == "symb:probe:cadence_setup"}
    assert assigns["cadence.Prescaler"]["v"]["value"] == 47
    assert assigns["cadence.Period"]["v"]["value"] == 9 and assigns["cadence.Period"]["v"]["expr"] == "10-1"
    assert assigns["frame"]["v"]["value"] == ["level", 10, 4]
    assert assigns["frame[0]"]["v"]["expr"] == "|= 0x80" and assigns["frame[0]"]["v"]["value"] == 128
    assert "scratch" not in assigns
    assert fact(store, "const:probe:steps")["v"]["value"] == [4, 2] and store.get("const:probe:frame") is None
    seqs = [f["v"]["seq"] for f in store.select(kind="assign") + store.select(kind="guard") if f["v"]["in"] == "symb:probe:cadence_setup"]
    assert len(seqs) == len(set(seqs))


def test_a_conditional_return_is_a_guard(made):
    _, store = made
    guard = fact(store, "guard:probe:cadence_setup>return")
    assert guard["v"] == {"in": "symb:probe:cadence_setup", "cond": "!level", "then": "return", "value": "LUMEN_BUSY",
                          "seq": guard["v"]["seq"]}
    assert guard["cites"] == [{"src": "src:file:fw:Core/Src/blink.c", "line": 17}]


def test_an_exti_line_select_refers_to_the_pin_it_selects(made):
    _, store = made
    regop = fact(store, "regop:probe:board_init>SYSCFG.EXTICR1")
    assert regop["v"]["field"] == "field:stm32l432:SYSCFG:EXTICR1:EXTI3" and regop["v"]["value"] == 1
    assert "pin:stm32l432:PB3" in regop["v"]["refs"]


def test_clock_lines_come_from_oscillator_enable_bits_a_source_field_and_the_value_macro(made):
    _, store = made
    hse = fact(store, "use:probe:clock:HSE#enabled")
    assert hse["v"]["value"] is True and hse["prov"] == "proposed" and "clk:stm32l432:HSE" in hse["premises"]
    frequency = fact(store, "use:probe:clock:HSE#frequency")
    assert frequency["v"]["quantity"] == st.quantity("8 MHz") and frequency["v"]["how"] == "macro"
    assert fact(store, "use:probe:clock:HSE#source")["status"] == "na"
    assert fact(store, "use:probe:clock:PLL#source")["v"]["value"] == "clk:stm32l432:HSE"
    assert fact(store, "use:probe:clock:PLL#enabled")["v"]["value"] is True
    assert fact(store, "use:probe:clock:PLL#frequency")["status"] == "gap"


def test_a_peripheral_enable_line_rests_on_its_gate(made):
    _, store = made
    line = fact(store, "use:probe:periph:GPIOA#enabled")
    assert line["v"]["value"] is True and "gate:stm32l432:GPIOA" in line["premises"]


def test_the_check_names_every_kind_a_source_held_and_the_store_lost(made):
    _, store = made
    assert factstore_fixture.watched(store) >= {"const", "sym", "unit", "symb", "link", "remark", "idiom"}
