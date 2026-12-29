from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture
import stm32cube_fixture as fx
from embarch_atlas.factstore import readers
from embarch_atlas.factstore import store as st

pytestmark = pytest.mark.skipif(not fx.available(), reason="needs a host gcc and readelf to make the invented image")
SCHEMAS = Path(__file__).resolve().parents[1] / "schemas" / "factstore"
IMG = "img:lampkit"
PA5, PC13, PB0, PA0 = (f"pin:kx100:{p}" for p in ("PA5", "PC13", "PB0", "PA0"))


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("lampkit")
    t = fx.make(root)
    store = readers.build(t["roots"], t["request"], root / "store")
    return t, store, root


def fact(store: st.Store, address: str) -> dict:
    found = store.get(address)
    assert found is not None, address
    return found


def use(store: st.Store, aspect: str, subject: str, setting: str) -> dict:
    return fact(store, f"use:lampkit:{aspect}:{subject.split(':', 2)[2]}#{setting}")


def test_the_store_meets_the_contract_and_its_schemas(made):
    _, store, _ = made
    assert st.check(store) == []
    def validator(name):
        return jsonschema.Draft202012Validator(json.loads((SCHEMAS / f"{name}.schema.json").read_text()))
    errors = [e.message for f in store.facts for e in validator("fact").iter_errors(f)]
    errors += [e.message for s in store.sources.values() for e in validator("source").iter_errors(s)]
    errors += [e.message for e in validator("store").iter_errors(store.manifest)]
    assert errors == []


def test_the_image_names_its_part_identity_and_outputs(made):
    _, store, _ = made
    image = store.image(IMG)
    assert image["built"] is True and image["chip"] == "chip:kx100" and image["part"] == "part:main:U1"
    identity = image["identity"]
    assert identity["toolchain"].startswith(fx.TOOLCHAIN) and identity["defines"] == ["KX100", "USE_HAL_DRIVER"]
    assert identity["configuration"] == "Debug" and identity["project"] == "Projects/lampkit/IDE"
    roles = {store.sources[o]["role"] for o in image["outputs"]}
    assert {"elf", "map", "compile-commands"} <= roles
    tool = store.sources["src:tool:arm-none-eabi-gcc"]
    assert tool["kind"] == "tool" and tool["label"].startswith(fx.TOOLCHAIN)
    assert "src:fw:fw:Src/main.c" in store.sources["src:set:lampkit:all"]["members"]


def test_a_pin_the_init_code_configures_is_read_through_the_elf(made):
    _, store, _ = made
    lamp = {s: use(store, "pin", PA5, s) for s in ("function", "direction", "drive", "pull", "speed")}
    assert {s: f["v"]["value"] for s, f in lamp.items()} == {"function": "gpio", "direction": "out", "drive": "push-pull", "pull": "none",
                                                               "speed": "low"}
    assert all(f["v"]["basis"] == "read" and f["prov"] == "deterministic" for f in lamp.values())
    assert any(store.sources[c["src"]]["kind"] == "output" for c in lamp["function"]["cites"])
    assert lamp["function"]["v"]["label"] == "LAMP"
    knob = use(store, "pin", PC13, "interrupt-edge")
    assert knob["v"]["value"] == "falling"


def test_a_pull_the_ioc_states_otherwise_is_a_use_vs_stated_finding(made):
    _, store, _ = made
    pull = use(store, "pin", PC13, "pull")
    assert pull["v"]["value"] == "up" and pull["v"]["stated"] == [{"by": "sym:lampkit:PC13.GPIO_PuPd", "value": "none"}]
    found = [f for f in store.findings if f["rule"] == "use-vs-stated" and f.get("field") == "pull"]
    assert len(found) == 1 and found[0]["state"] == "raised"


def test_a_pin_only_the_ioc_names_is_inferred_and_proposed(made):
    _, store, _ = made
    function = use(store, "pin", PB0, "function")
    assert function["v"]["basis"] == "inferred" and function["v"]["how"] == "ioc" and function["prov"] == "proposed"
    assert use(store, "pin", PB0, "pull")["v"]["value"] == "down"
    assert use(store, "pin", PB0, "drive")["status"] == "gap"


def test_no_pin_is_absent_when_the_builds_sources_are_somewhere_else(tmp_path, monkeypatch):
    """The compile commands name a folder this computer does not have: nothing was read, so nothing is known to be unset."""
    from embarch_atlas.factstore.readers import stm32cube
    monkeypatch.setattr(stm32cube.Image, "place", lambda self, text, base=None: None)
    t = fx.make(tmp_path)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    pins = [f for f in store.select(kind="use") if f["v"].get("aspect") == "pin"]
    assert pins and not [f for f in pins if f["status"] == "absent"]
    assert any("outside the given trees" in f["gap"]["reason"] for f in pins if f["status"] == "gap")


def test_a_pin_no_code_touches_is_absent_with_its_search(made):
    _, store, _ = made
    for setting in ("function", "direction", "drive", "pull"):
        line = use(store, "pin", PA0, setting)
        assert line["status"] == "absent" and line["absent"]["searched"]


def test_interrupts_peripherals_and_devices(made):
    _, store, _ = made
    assert use(store, "irq", "irq:kx100:EXTI4_15", "priority")["v"]["value"] == 2
    enabled = use(store, "irq", "irq:kx100:EXTI4_15", "enabled")
    assert enabled["v"]["value"] is True and enabled["v"]["stated"] == [{"by": "sym:lampkit:NVIC.EXTI4_15_IRQn", "value": True}]
    prescaler = use(store, "periph", "periph:kx100:TMR2", "prescaler")
    assert prescaler["v"]["value"] == 15999 and use(store, "periph", "periph:kx100:TMR2", "parameter.Period")["v"]["value"] == 999
    assert use(store, "periph", "periph:kx100:TMR2", "parameter.Prescaler")["v"]["stated"] == [{"by": "sym:lampkit:TMR2.Prescaler", "value": 15999}]
    assert use(store, "periph", "periph:kx100:GPIOA", "enabled")["v"]["value"] is True
    assert use(store, "periph", "periph:kx100:TMR2", "clock")["status"] == "gap"
    assert fact(store, "dev:lampkit:htmr2")["v"] == {"name": "htmr2", "driver": "HAL TMR", "bus": "periph:kx100:TMR2"}
    assert not [f for f in store.findings if f["rule"] == "use-vs-stated" and f["state"] == "raised" and f.get("field") != "pull"]


def test_the_code_plane_holds_register_writes_assignments_calls_and_guards(made):
    _, store, _ = made
    enable = fact(store, "regop:lampkit:lamp_init>RCC.ENR")
    assert enable["v"]["op"] == "set" and enable["v"]["value"] == 1 and enable["v"]["field"] == "field:kx100:RCC:ENR:GPIOAEN"
    assert enable["v"]["expr"] == "__HAL_RCC_GPIOA_CLK_ENABLE()" and enable["v"]["reg"] == "reg:kx100:RCC:ENR"
    psc = fact(store, "regop:lampkit:HAL_TMR_Init>TMR.PSC")
    assert psc["v"]["via"] == "htmr->Instance" and psc["v"]["type"] == "TMR" and "periph" not in psc["v"]
    mode = fact(store, "assign:lampkit:lamp_init>s.Mode")
    assert mode["v"]["value"] == 1 and mode["v"]["expr"] == "GPIO_MODE_OUTPUT_PP"
    call = fact(store, "call:lampkit:knob_init>HAL_NVIC_SetPriority")
    assert call["v"]["args"] == ["EXTI4_15_IRQn", "2", "0"]
    guard = fact(store, "guard:lampkit:main>return")
    assert guard["v"]["cond"] == "HAL_TMR_Init(&htmr2) != 0" and guard["v"]["value"] == "1"
    assert fact(store, "call:lampkit:main>HAL_TMR_Init")["v"]["seq"] < guard["v"]["seq"]


def test_constants_remarks_symbols_units_and_links(made):
    _, store, _ = made
    tick = fact(store, "const:lampkit:TICK_PRESCALER")
    assert tick["v"]["value"] == 15999 and tick["v"]["expr"] == "(16000U - 1U)"
    assert fact(store, "const:lampkit:LAMP_PORT")["v"]["refs"] == ["periph:kx100:GPIOA"]
    remarks = [f for f in store.select(kind="remark") if "2 Hz" in f["v"]["text"]]
    assert remarks and remarks[0]["v"]["quantities"] == [st.quantity("2 Hz")] and remarks[0]["v"]["in"] == "symb:lampkit:lamp_init"
    tick_note = [f for f in store.select(kind="remark") if f["v"].get("on") == "TICK_PRESCALER"]
    assert tick_note and tick_note[0]["v"]["quantities"] == [st.quantity("16 MHz")]
    spare = fact(store, "symb:lampkit:spare_helper")
    assert spare["v"]["linked"] is False and "addr" not in spare["v"] and spare["v"]["section"] == ".text.spare_helper"
    assert fact(store, "symb:lampkit:lamp_init")["v"]["unit"] == "unit:lampkit:Projects/lampkit/Src/main.c"
    assert fact(store, "unit:lampkit:Drivers/KX_HAL/Src/kx_hal_tmr.c")["v"]["linked"] is True
    assert fact(store, "link:lampkit:.text")["v"]["what"] == "section"
    covered = {(r["kind"], r["of"]) for r in store.manifest["coverage"]}
    assert {("symb", IMG), ("unit", IMG), ("sym", IMG), ("link", IMG)} <= covered


def test_a_second_build_in_another_tree_gives_the_same_bytes(made, tmp_path):
    t, store, root = made
    b = fx.make(root, "b")
    again = readers.build(b["roots"], b["request"], root / "store-b")
    assert st.check(again) == []
    assert again.manifest["content"] == store.manifest["content"]
    for name in st.contract()["fact_files"] + st.contract()["content_files"]:
        assert (root / "store-b" / name).read_bytes() == (root / "store" / name).read_bytes()


def test_an_edit_to_one_macro_stales_only_what_rests_on_it(made, tmp_path):
    t, store, root = made
    c = fx.make(root, "c")
    path = c["tree"]["fw"] / "Inc" / "main.h"
    path.write_text(path.read_text().replace("(16000U - 1U)", "(8000U - 1U)"))
    seen = readers.versions(store, c["roots"])
    assert seen["unseen"] == []
    marks = st.marks(store, seen["versions"])
    stale = {k.split("|")[0] for k, m in marks.items() if m["mark"] == "stale"}
    assert "const:lampkit:TICK_PRESCALER" in stale and "use:lampkit:periph:TMR2#prescaler" in stale
    assert "use:lampkit:pin:PA5#function" not in stale and "assign:lampkit:lamp_init>s.Mode" not in stale
    assert "use:lampkit:periph:TMR2#parameter.Period" not in stale
    assert marks["const:lampkit:TICK_PRESCALER|*"]["files"] == ["Inc/main.h"]


def test_an_unchanged_tree_updates_to_the_same_store(made):
    t, store, root = made
    same = readers.update(store, t["roots"], root / "same")
    assert same.manifest["content"] == store.manifest["content"]


def test_the_binding_reads_a_tool_version_from_the_store():
    from embarch_atlas.factstore.readers import stm32cube
    tool = {"id": "src:tool:cc", "kind": "tool", "version": "a" * 64}
    assert stm32cube.source_versions([tool], {}, {}) == {"src:tool:cc": "a" * 64}
    version = lambda text, role, name: stm32cube.Text(text).version(role, name)
    assert version("#define X 1\n#define Y 2\n", "macro", "X") != version("#define X 2\n", "macro", "X")
    assert version("int f(void)\n{\n  return 1;\n}\n// tail\n", "initializer", "f") == \
        version("int f(void)\n{\n  return 1;\n}\n// another tail\n", "initializer", "f")


def test_an_always_inline_core_register_write_is_a_call_and_a_register_write(made):
    _, store, _ = made
    call = fact(store, "call:lampkit:main>__set_CONTROL")
    assert call["v"]["args"] == ["MODE_USER | STACK_SPLIT"]
    write = fact(store, "regop:lampkit:main>core.CONTROL")
    assert write["v"]["on"] == "CONTROL" and write["v"]["op"] == "write" and write["v"]["value"] == 3
    assert write["v"]["expr"] == "MODE_USER | STACK_SPLIT"


def test_a_register_written_with_an_array_address_resolves_it_through_the_symbol_table(made):
    _, store, _ = made
    pool = fact(store, "symb:lampkit:stack_pool")
    write = fact(store, "regop:lampkit:main>core.PSP")
    assert write["v"]["value"] == int(pool["v"]["addr"], 16) + 0x40
    assert write["v"]["refs"] == ["symb:lampkit:stack_pool"] and "stack_pool" in write["v"]["expr"]


def test_a_read_modify_write_names_the_field_it_clears_and_the_value_it_sets(made):
    _, store, _ = made
    drive = fact(store, "regop:lampkit:main>RCC.CR")
    assert drive["v"]["op"] == "modify" and drive["v"]["value"] == 0 and drive["v"]["field"] == "field:kx100:RCC:CR:DRV"
    assert drive["v"]["expr"] == "__HAL_RCC_DRIVE_CONFIG(RCC_DRIVE_LOW)"


def test_an_array_the_linker_dropped_from_its_own_section_is_an_unlinked_symbol(made):
    _, store, _ = made
    spare = fact(store, "symb:lampkit:spare_table")
    assert spare["v"]["linked"] is False and spare["v"]["section"] == ".spareSection" and spare["v"]["size"] == 16
    assert "addr" not in spare["v"] and spare["v"]["unit"] == "unit:lampkit:Projects/lampkit/Src/main.c"


def test_an_ioc_edit_stales_its_key_and_leaves_what_the_elf_holds_fresh(made):
    t, store, root = made
    d = fx.make(root, "d")
    path = d["tree"]["fw"] / "lampkit.ioc"
    path.write_text(path.read_text().replace("TMR2.Prescaler=15999", "TMR2.Prescaler=7999"))
    seen = readers.versions(store, d["roots"])
    marks = st.marks(store, seen["versions"])
    stale = {k.split("|")[0] for k, m in marks.items() if m["mark"] != "fresh"}
    assert stale == {"sym:lampkit:TMR2.Prescaler", "use:lampkit:periph:TMR2#parameter.Prescaler"}


def test_an_update_through_the_build_root_equals_a_rebuild_of_the_edited_tree(made):
    t, store, root = made
    e = fx.make(root, "e")
    path = e["tree"]["fw"] / "Src" / "main.c"
    path.write_text(path.read_text().replace("HAL_NVIC_SetPriority(EXTI4_15_IRQn, 2, 0)", "HAL_NVIC_SetPriority(EXTI4_15_IRQn, 3, 0)"))
    fx.build(e["tree"], root / "e" / "out")
    seen = readers.versions(store, e["roots"])
    marks = st.marks(store, seen["versions"])
    assert marks["use:lampkit:irq:EXTI4_15#priority|*"]["mark"] == "stale"
    assert marks["use:lampkit:irq:EXTI4_15#enabled|*"]["mark"] == "fresh"
    updated = readers.update(store, e["roots"], root / "e-updated")
    rebuilt = readers.build(e["roots"], e["request"], root / "e-rebuilt")
    assert updated.manifest["content"] == rebuilt.manifest["content"]
    assert fact(rebuilt, "use:lampkit:irq:EXTI4_15#priority")["v"]["value"] == 3


def test_a_peripheral_whose_gate_bit_the_project_sets_is_enabled_against_that_gate(made):
    _, store, _ = made
    assert fact(store, "gate:kx100:GPIOC")["v"]["field"] == "field:kx100:RCC:ENR:GPIOCEN"
    enabled = use(store, "periph", "periph:kx100:GPIOC", "enabled")
    assert enabled["status"] == "held" and enabled["v"]["value"] is True and enabled["v"]["basis"] == "read"
    assert enabled["premises"] == ["gate:kx100:GPIOC"]
    assert any(c["src"] == "src:out:lampkit:lampkit.elf" for c in enabled["cites"])


def test_the_check_names_every_kind_a_source_held_and_the_store_lost(made):
    _, store, _ = made
    assert factstore_fixture.watched(store) >= {"sym", "unit", "symb", "link"}


def test_a_define_of_the_compile_commands_is_a_symbol(made):
    _, store, _ = made
    assert fact(store, "sym:lampkit:USE_HAL_DRIVER")["v"] == {"name": "USE_HAL_DRIVER", "value": 1, "origin": "define"}


def test_without_a_link_map_the_regions_are_not_covered(made):
    _, _, root = made
    g = fx.make(root, "g")
    next(g["folder"].glob("*.map")).unlink()
    store = readers.build(g["roots"], g["request"], root / "store-g")
    assert st.check(store) == []
    assert ("link", IMG) not in {(r["kind"], r["of"]) for r in store.manifest["coverage"]}
    withheld = json.loads((root / "store-g" / st.IMPORT).read_text())["withheld"]
    assert any(r["kind"] == "link" and "no link map" in r["reason"] for r in withheld)


def test_a_check_parses_each_source_file_once(made, monkeypatch):
    from embarch_atlas.factstore.readers import stm32cube
    t, store, _ = made
    whole, parsed = stm32cube.Text, []
    monkeypatch.setattr(stm32cube, "Text", lambda text, *a: parsed.append(text) or whole(text, *a))
    seen = readers.versions(store, t["roots"])
    assert not readers.moved(store, seen) and parsed and len(parsed) == len(set(parsed))
