from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import factstore_fixture
import factstore_translation as tl
import test_factstore_hwimport as hw
from embarch_atlas.factstore import readers
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.readers import cmsis
from embarch_atlas.factstore.readers import nrf5_sdk as nrf

HOST = {"gcc": shutil.which("gcc"), "c++": shutil.which("g++"), "readelf": shutil.which("readelf")}
needs_host = pytest.mark.skipif(not all(HOST.values()), reason="a host gcc, g++ and readelf stand in for the cross toolchain")

FAKE_SDK = """#include <stdint.h>
typedef struct { volatile uint32_t OUT; volatile uint32_t OUTSET; volatile uint32_t OUTCLR; volatile uint32_t DIR;
                 volatile uint32_t PIN_CNF[32]; } NRF_GPIO_Type;
typedef struct { struct { volatile uint32_t SCK; volatile uint32_t MOSI; } PSEL; volatile uint32_t ENABLE; } NRF_SPIM_Type;
#define NRF_P0_BASE 0x50000000UL
#define NRF_P1_BASE 0x50000300UL
#define NRF_SPIM0_BASE 0x40003000UL
#define NRF_P0 ((NRF_GPIO_Type*) NRF_P0_BASE)
#define NRF_P1 ((NRF_GPIO_Type*) NRF_P1_BASE)
#define NRF_SPIM0 ((NRF_SPIM_Type*) NRF_SPIM0_BASE)
typedef struct { volatile uint32_t CR1; volatile uint32_t PSC; } NRF_TIM2_Type;
typedef struct { volatile uint32_t APB1ENR1; volatile uint32_t CFGR; } NRF_RCC_Type;
typedef struct { volatile uint32_t CONFIG[8]; } NRF_GPIOTE_Type;
#define NRF_TIM2_BASE 0x40000000UL
#define NRF_RCC_BASE 0x40021000UL
#define NRF_GPIOTE_BASE 0x40006000UL
#define NRF_TIM2 ((NRF_TIM2_Type*) NRF_TIM2_BASE)
#define NRF_RCC ((NRF_RCC_Type*) NRF_RCC_BASE)
#define NRF_GPIOTE ((NRF_GPIOTE_Type*) NRF_GPIOTE_BASE)
typedef struct { volatile uint32_t TASKS_HFCLKSTART; volatile uint32_t LFCLKSRC; } NRF_CLOCK_Type;
typedef struct { volatile uint32_t ENABLE; } NRF_UARTX_Type;
#define NRF_CLOCK_BASE 0x40000000UL
#define NRF_UARTX_BASE 0x40005000UL
#define NRF_CLOCK ((NRF_CLOCK_Type*) NRF_CLOCK_BASE)
#define NRF_UARTX ((NRF_UARTX_Type*) NRF_UARTX_BASE)
"""
PINS = """#include "fake_sdk.h"
#define io_dir_out(port, pin) NRF_P##port->PIN_CNF[pin] = (1UL << 0) + (1UL << 1)
#define io_out(port, pin) io_dir_out(port, pin)
#define io_dir_in(port, pin) NRF_P##port->PIN_CNF[pin] = (0UL << 0) + (0UL << 1)
#define io_in(port, pin) io_dir_in(port, pin)
#define io_pullup(port, pin) NRF_P##port->PIN_CNF[pin] |= (3UL << 2)
#define io_set_(port, pin) NRF_P##port->OUTSET = (1U << pin)
#define io_set(port, pin) io_set_(port, pin)
#define SENSE_Port 0
#define SENSE_Pin 3
#define SWO_Port 1
#define SWO_Pin 2
"""
MAIN = """#include "pins.h"
#include "board.h"
#define KELP_GAIN 0x30
uint8_t kelp_cfg[] = { 0x10, KELP_GAIN + 0x02, 0x4A };
void clock_setup(void)
{
    NRF_RCC->APB1ENR1 = 1;
    NRF_RCC->CFGR = (uint32_t)(uintptr_t)&NRF_TIM2->PSC;
    NRF_GPIOTE->CONFIG[2] = 1 | (3 << 8) | (0 << 13) | (1 << 16);
    NRF_CLOCK->TASKS_HFCLKSTART = 1;
    NRF_CLOCK->LFCLKSRC = 2;
    NRF_UARTX->ENABLE = 4;
}
#include "sdk_config.h"
static void gpio_setup(void)
{
    io_out(SENSE_Port, SENSE_Pin);
    io_set(SENSE_Port, SENSE_Pin);
}
void valve_cfg(uint32_t pin)
{
    NRF_P1->PIN_CNF[pin] = 0;
}
void spi_setup(void)
{
    NRF_SPIM0->PSEL.SCK = (SWO_Port << 5) + SWO_Pin;
    NRF_SPIM0->ENABLE = 7;
}
int main(void)
{
    gpio_setup();
    spi_setup();
    valve_cfg(2);
    clock_setup();
    return SAMPLE_RATE_HZ + kelp_cfg[1];
}
"""
CONFIG = "#define SAMPLE_RATE_HZ 40\n#define KELP_LOG_ENABLED 1\n"
MAKEFILE = """TARGETS := kelp_target
OUTPUT_DIRECTORY := _build
SDK_ROOT := sdk
SRC_FILES += \\
  $(CURDIR)/main.c \\

INC_FOLDERS += \\
  $(CURDIR) \\
  $(SDK_ROOT) \\
  $(CURDIR)/HDR \\

CFLAGS += -DBOARD_KELP
CFLAGS += -O1
kelp_target: CFLAGS += -D__HEAP_SIZE=512
"""


def toolchain(root: Path) -> Path:
    bin_dir = root / "toolchain" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, target in (("gcc", HOST["gcc"]), ("c++", HOST["c++"]), ("readelf", HOST["readelf"])):
        (bin_dir / f"{nrf.PREFIX}-{name}").symlink_to(target)
    return bin_dir


def build_outputs(fw: Path, bin_dir: Path) -> None:
    image = fw / "kelp"
    out = image / "_out" / "kelp_target"
    out.mkdir(parents=True, exist_ok=True)
    flags = ["-std=c99", "-DBOARD_KELP", "-O1", "-D__HEAP_SIZE=512", f"-I{image}", "-Isdk", f"-I{image}/HDR"]
    subprocess.run([str(bin_dir / f"{nrf.PREFIX}-gcc"), "-MP", "-MD", "-c", "-o", str(out / "main.c.o"), str(image / "main.c"), *flags],
                   cwd=image, check=True)
    subprocess.run([str(bin_dir / f"{nrf.PREFIX}-gcc"), str(out / "main.c.o"), f"-Wl,-Map={image / '_out' / 'kelp_target.map'}",
                    "-o", str(image / "_out" / "kelp_target.out")], cwd=image, check=True)


def project(root: Path, clocks: bool = False) -> dict:
    t = tl.make(root)
    if clocks:
        clock_silicon(t)
    netlist = t["atlas"] / "boards" / "Top" / "netlist.json"
    data = json.loads(netlist.read_text())
    pins = data["components"]["U1"]["pins"]
    pins["1"]["name"], pins["2"]["name"], pins["5"]["name"] = "P0.03", "P0.05", "P1.02"
    pins["5"].pop("name_source", None)
    netlist.write_text(json.dumps(data, indent=1, sort_keys=True))
    image = t["fw"] / "kelp"
    (image / "sdk").mkdir(parents=True)
    (image / "sdk" / "fake_sdk.h").write_text(FAKE_SDK)
    (image / "pins.h").write_text(PINS)
    (image / "main.c").write_text(MAIN)
    (image / "sdk_config.h").write_text(CONFIG)
    (image / "Makefile").write_text(MAKEFILE)
    (image / "hdr").mkdir()
    (image / "hdr" / "board.h").write_text("#define KELP_LED_Pin 7\n")
    (image / "HDR").symlink_to("hdr")
    bin_dir = toolchain(root)
    build_outputs(t["fw"], bin_dir)
    request = json.loads(json.dumps(t["request"]))
    request["state"] = {"exclude": ["embarch/", "kelp/_out/"]}
    request["images"] = [{"name": "kelp", "binding": "nrf5", "role": "application", "target": "probe", "dir": "kelp",
                          "outputs": "kelp/_out", "make": {"OUTPUT_DIRECTORY": "_out", "GNU_INSTALL_ROOT": f"{bin_dir}/"},
                          "platform": {"name": "nRF5 SDK", "root": "fw"}, "recipe": {"by": "project", "steps": ["make kelp_target"]}}]
    roots = dict(t["roots"])
    roots["toolchain"] = bin_dir
    return {**t, "request": request, "roots": roots, "bin": bin_dir, "image": image}


@pytest.fixture()
def made(tmp_path):
    p = project(tmp_path)
    nrf._CACHE.clear()
    return p, readers.build(p["roots"], p["request"], tmp_path / "store")


def held(store: st.Store, address: str) -> dict:
    f = store.get(address)
    assert f is not None, address
    return f


def test_the_constant_evaluator_reads_c_integer_expressions():
    assert nrf.c_value("((1UL) << (0UL)) + ((1UL) << (1UL))") == 3
    assert nrf.c_value("~((1UL) << (1UL))") == 0xFFFFFFFD
    assert nrf.c_value("(uint32_t)0x1F & 7") == 7
    assert nrf.c_value("KELP + 1", {"KELP": 4}) == 5
    assert nrf.try_value("pin_number") is None
    assert nrf.try_value("1 << 4294967295") is None


def test_the_makefile_reader_keeps_target_flags_and_command_line_values():
    make = nrf.parse_makefile(MAKEFILE, {"CURDIR": "/x/kelp", "OUTPUT_DIRECTORY": "_out"})
    assert make.get("OUTPUT_DIRECTORY") == "_out"
    assert make.get("SRC_FILES").split() == ["/x/kelp/main.c"]
    assert make.get("CFLAGS", "kelp_target").split() == ["-DBOARD_KELP", "-O1", "-D__HEAP_SIZE=512"]
    assert make.get("CFLAGS").split() == ["-DBOARD_KELP", "-O1"]


@needs_host
def test_a_store_from_an_invented_project_meets_the_contract(made):
    _, store = made
    assert st.check(store) == []
    image = store.image("img:kelp")
    assert image["built"] is True and image["identity"]["target"] == "kelp_target"
    assert image["identity"]["defines"] == ["-DBOARD_KELP", "-D__HEAP_SIZE=512"]
    assert {r["kind"] for r in store.manifest["coverage"] if r["of"] == "img:kelp"} >= {"sym", "unit", "symb"}


@needs_host
def test_a_statically_resolved_register_write_is_a_read_line_with_its_label(made):
    _, store = made
    function = held(store, "use:kelp:pin:P0.03#function")
    assert function["v"]["value"] == "gpio" and function["v"]["basis"] == "read" and function["prov"] == "deterministic"
    assert function["v"]["label"] == "SENSE"
    assert {c["src"] for c in function["cites"]} == {"src:fw:kelp/main.c", "src:out:kelp:pp:kelp/main.c"}
    assert held(store, "use:kelp:pin:P0.03#direction")["v"]["value"] == "out"
    assert held(store, "use:kelp:pin:P0.03#drive")["v"]["value"] == "push-pull"
    assert held(store, "use:kelp:pin:P0.03#initial-level")["v"]["value"] == "high"
    sck = held(store, "use:kelp:pin:P1.02#signal")
    assert sck["v"]["value"] == "SPIM0.SCK"


@needs_host
def test_a_project_function_with_a_pin_argument_goes_through_a_proposed_idiom(made):
    _, store = made
    line = held(store, "use:kelp:pin:P1.02#direction")
    assert line["v"]["basis"] == "inferred" and line["v"]["how"] == "idiom" and line["prov"] == "proposed"
    assert line["premises"] == ["idiom:kelp:valve_cfg"]
    assert held(store, "idiom:kelp:valve_cfg")["prov"] == "proposed"


@needs_host
def test_the_slot_frame_holds_absences_and_not_applicable_pins(made):
    _, store = made
    assert held(store, "use:kelp:pin:P0.05#direction")["status"] == "absent"
    vdd = held(store, "use:kelp:pin:VDD#pull")
    assert vdd["status"] == "na" and vdd["premises"] == ["pin:stm32l432:VDD"]


@needs_host
def test_a_label_on_another_pins_net_is_raised_by_the_rule(made):
    _, store = made
    raised = [f for f in store.findings if f["rule"] == "pin-label-vs-net" and f["state"] == "raised"]
    assert [f["subject"] for f in raised] == [["use:kelp:pin:P1.02#function"]]


@needs_host
def test_config_macros_are_symbols_and_project_macros_are_constants(made):
    _, store = made
    assert held(store, "sym:kelp:SAMPLE_RATE_HZ")["v"] == {"name": "SAMPLE_RATE_HZ", "value": 40, "origin": "kelp/sdk_config.h"}
    board = held(store, "sym:kelp:BOARD_KELP")
    assert board["v"]["origin"] == "kelp/Makefile" and board["cites"][0]["line"] == 12
    assert held(store, "const:kelp:SENSE_Pin")["v"]["value"] == 3
    regop = held(store, "regop:kelp:spi_setup>SPIM0.PSEL_SCK")
    assert regop["v"]["value"] == 34 and regop["v"]["in"] == "symb:kelp:spi_setup"
    assert held(store, "call:kelp:main>valve_cfg")["v"]["args"] == ["2"]


@needs_host
def test_an_edit_stales_the_pin_it_changes_and_keeps_the_rest_fresh(made, tmp_path):
    p, store = made
    main = p["image"] / "main.c"
    main.write_text(main.read_text().replace("io_out(SENSE_Port, SENSE_Pin);", "io_in(SENSE_Port, SENSE_Pin);"))
    seen = readers.versions(store, p["roots"])
    marks = st.marks(store, seen["versions"], seen["unseen"], seen["new"])
    assert marks["use:kelp:pin:P0.03#direction|*"]["mark"] == "stale"
    assert "kelp/main.c" in marks["use:kelp:pin:P0.03#direction|*"]["files"]
    assert marks["use:kelp:pin:P1.02#signal|*"]["mark"] == "fresh"
    assert marks["sym:kelp:SAMPLE_RATE_HZ|*"]["mark"] == "fresh"
    rebuilt = readers.update(store, p["roots"], tmp_path / "updated")
    assert held(rebuilt, "use:kelp:pin:P0.03#direction")["v"]["value"] == "in" and st.check(rebuilt) == []


@needs_host
def test_a_second_build_in_another_folder_gives_the_same_bytes(made, tmp_path):
    p, store = made
    fw = tmp_path / "second" / "fw"
    shutil.copytree(p["fw"], fw, symlinks=True)
    shutil.rmtree(fw / "kelp" / "_out")
    build_outputs(fw, p["bin"])
    roots = {**p["roots"], "fw": fw}
    nrf._CACHE.clear()
    again = readers.build(roots, p["request"], tmp_path / "second" / "store")
    assert st.check(again) == []
    assert again.manifest["content"] == store.manifest["content"]
    for name in st.contract()["fact_files"] + st.contract()["content_files"]:
        assert (tmp_path / "second" / "store" / name).read_bytes() == (tmp_path / "store" / name).read_bytes()


@needs_host
def test_an_address_operand_resolves_to_the_register_it_names(made):
    _, store = made
    regop = held(store, "regop:kelp:clock_setup>RCC.CFGR")
    assert regop["v"]["value"] == 0x40000028 and regop["v"]["refs"] == ["reg:stm32l432:TIM2:PSC"]
    assert regop["v"]["on"] == "NRF_RCC->CFGR" and regop["premises"] == ["reg:stm32l432:TIM2:PSC"]


@needs_host
def test_a_value_inside_one_field_names_that_field(made):
    _, store = made
    regop = held(store, "regop:kelp:clock_setup>RCC.APB1ENR1")
    assert regop["v"]["field"] == "field:stm32l432:RCC:APB1ENR1:TIM2EN" and regop["v"]["value"] == 1


@needs_host
def test_an_initialized_array_holds_the_values_the_elf_holds(made):
    _, store = made
    cfg = held(store, "const:kelp:kelp_cfg")
    assert cfg["v"]["value"] == [0x10, 0x32, 0x4A] and cfg["v"]["from"] == ".data"
    assert cfg["cites"][0] == {"src": "src:out:kelp:elf", "key": "kelp_cfg"}


@needs_host
def test_a_gpiote_channel_is_the_pins_signal(made):
    _, store = made
    assert held(store, "use:kelp:pin:P0.03#signal")["v"]["value"] == "GPIOTE.IN2"
    assert held(store, "use:kelp:pin:P0.03#interrupt-edge")["v"]["value"] == "rising"


@needs_host
def test_a_build_folder_borrowed_from_another_tree_is_read_through_a_build_root(made, tmp_path):
    p, store = made
    fw = tmp_path / "borrow" / "fw"
    shutil.copytree(p["fw"], fw, symlinks=True)
    shutil.rmtree(fw / "kelp" / "_out")
    roots = {**p["roots"], "fw": fw, f"{nrf.BUILD_ROOT}kelp": p["image"] / "_out"}
    nrf._CACHE.clear()
    again = readers.build(roots, p["request"], tmp_path / "borrow" / "store")
    assert st.check(again) == [] and "src:fw:kelp/main.c" in again.sources
    assert again.manifest["files"] == store.manifest["files"]


@needs_host
def test_a_header_reached_through_a_linked_folder_is_named_by_its_own_path(made):
    _, store = made
    assert "src:fw:kelp/hdr/board.h" in store.sources and "src:fw:kelp/HDR/board.h" not in store.sources
    assert held(store, "const:kelp:KELP_LED_Pin")["cites"][0]["src"] == "src:fw:kelp/hdr/board.h"


@needs_host
def test_a_config_edit_stales_its_symbol_and_names_the_config_file(made):
    p, store = made
    config = p["image"] / "sdk_config.h"
    config.write_text(config.read_text().replace("SAMPLE_RATE_HZ 40", "SAMPLE_RATE_HZ 41"))
    seen = readers.versions(store, p["roots"])
    marks = st.marks(store, seen["versions"], seen["unseen"], seen["new"])
    assert marks["sym:kelp:SAMPLE_RATE_HZ|*"]["mark"] == "stale" and "kelp/sdk_config.h" in marks["sym:kelp:SAMPLE_RATE_HZ|*"]["files"]
    assert marks["sym:kelp:KELP_LOG_ENABLED|*"]["mark"] == "fresh"


@needs_host
def test_an_edit_to_one_statement_keeps_the_rest_of_its_function_fresh(made):
    p, store = made
    main = p["image"] / "main.c"
    main.write_text(main.read_text().replace("io_out(SENSE_Port, SENSE_Pin);", "io_in(SENSE_Port, SENSE_Pin);"))
    seen = readers.versions(store, p["roots"])
    marks = st.marks(store, seen["versions"], seen["unseen"], seen["new"])
    assert marks["regop:kelp:gpio_setup>P0.PIN_CNF3|*"]["mark"] == "stale"
    assert marks["regop:kelp:gpio_setup>P0.OUTSET|*"]["mark"] == "fresh"
    assert marks["symb:kelp:gpio_setup|*"]["mark"] == "fresh"


def clock_silicon(t: dict) -> None:
    hw.clocked(t, enables=False)
    svd = t["atlas"] / "docs" / "stm32l432-svd"
    peripherals = json.loads((svd / "peripherals.json").read_text())
    peripherals["peripherals"]["UARTX"] = {"base": "0x40005000", "derived_from": None, "desc": "uart", "group": "UARTX", "irqs": [],
                                           "registers": 1, "size": "0x1000", "slice": "s/UARTX.md"}
    tl.put(svd / "peripherals.json", peripherals)
    regs = [json.loads(x) for x in (svd / "records" / "register.jsonl").read_text().splitlines()]
    fields = [json.loads(x) for x in (svd / "records" / "field.jsonl").read_text().splitlines()]
    reg = lambda name, addr, **x: tl.record("stm32l432-svd", "register", f"stm32l432.reg.{name}", "deterministic", None, addr=addr,
                                            name=name.split(".")[1], reset="0x00000000", width=32, src="svd", note=None, q=None, **x)
    regs += [reg("CLOCK.TASKS_HFCLKSTART", "0x40000000", desc="Start HFXO crystal oscillator"), reg("UARTX.ENABLE", "0x40005500")]
    fields += [tl.record("stm32l432-svd", "field", "stm32l432.reg.UARTX.ENABLE.ENABLE", "deterministic", None, reg="stm32l432.reg.UARTX.ENABLE",
                         name="ENABLE", bits=[3, 0], enum={"0": "Disabled: Disable UARTX", "4": "Enabled: Enable UARTX"}, desc="enable",
                         src="svd", note=None, q=None)]
    tl.lines(svd / "records" / "register.jsonl", regs)
    tl.lines(svd / "records" / "field.jsonl", fields)


@pytest.fixture()
def clocked_store(tmp_path):
    p = project(tmp_path, clocks=True)
    nrf._CACHE.clear()
    return p, readers.build(p["roots"], p["request"], tmp_path / "store")


@needs_host
def test_a_clock_source_write_names_the_source_clock_and_its_frequency(clocked_store):
    _, store = clocked_store
    assert st.check(store) == []
    lf = held(store, "use:kelp:clock:LFCLK#source")
    assert lf["v"]["value"] == "clk:stm32l432:LFSYNT" and lf["v"]["basis"] == "read" and lf["prov"] == "deterministic"
    assert held(store, "use:kelp:clock:LFCLK#frequency")["v"]["quantity"] == st.quantity("32.768 kHz")
    assert held(store, "use:kelp:clock:HFCLK#source")["v"]["value"] == "clk:stm32l432:HFXO"
    assert held(store, "use:kelp:clock:HFCLK#frequency")["v"]["quantity"] == st.quantity("64 MHz")


@needs_host
def test_the_clocks_are_read_when_the_caller_names_no_folder_of_documents(clocked_store, tmp_path):
    p, store = clocked_store
    nrf._CACHE.clear()
    bare = readers.build({k: v for k, v in p["roots"].items() if k != "atlas"}, p["request"], tmp_path / "bare")
    assert {f["a"] for f in bare.facts} == {f["a"] for f in store.facts}


def test_a_debug_section_listed_from_address_zero_names_no_object(tmp_path):
    text = """
Memory Configuration

Linker script and memory map

 .text          0x0000000000009ce0      0x9d8 /tools/libshore.a(unwind.o)
 .debug_info    0x0000000000009000     0x2000 _out/kelp.c.o
 .debug_str     0x0000000000009f30      0x112 _out/kelp.c.o
 .comment       0x0000000000009f31       0x7e _out/kelp.c.o
"""
    path = tmp_path / "kelp.map"
    path.write_text(text)
    placed = cmsis.LinkMap(path)
    assert placed.at(0x9f88).obj == "/tools/libshore.a(unwind.o)" and placed.at(0x9100) is None


@needs_host
def test_an_enable_write_is_a_peripheral_line_and_its_clock_is_not_applicable_on_the_no_gate_trait(clocked_store):
    _, store = clocked_store
    assert held(store, "use:kelp:periph:UARTX#enabled")["v"]["value"] is True
    clock = held(store, "use:kelp:periph:UARTX#clock")
    assert clock["status"] == "na" and clock["premises"] == ["trait:stm32l432:no-peripheral-clock-gate"]


@needs_host
def test_the_check_names_every_kind_a_source_held_and_the_store_lost(made):
    _, store = made
    assert factstore_fixture.watched(store) >= {"const", "sym", "unit", "symb", "link"}


def import_record(folder: Path) -> dict:
    path = folder / st.IMPORT
    return json.loads(path.read_text()) if path.is_file() else {}


def covered(store: st.Store) -> set[str]:
    return {r["kind"] for r in store.manifest["coverage"] if r["of"] == "img:kelp"}


@needs_host
def test_constants_are_not_covered_and_the_store_says_which_macros_it_left(made, tmp_path):
    _, store = made
    assert "const" not in covered(store)
    left = {r["reason"]: r["records"] for r in import_record(tmp_path / "store")["withheld"] if r["kind"] == "const"}
    assert left["macros that take arguments"] >= 7 and "macros of the SDK and the toolchain" in left


@needs_host
def test_a_unit_that_does_not_preprocess_is_named_and_withholds_what_it_could_hold(tmp_path):
    p = project(tmp_path)
    (p["image"] / "broken.c").write_text('#include "gone.h"\n')
    makefile = p["image"] / "Makefile"
    makefile.write_text(makefile.read_text().replace("  $(CURDIR)/main.c \\\n", "  $(CURDIR)/main.c \\\n  $(CURDIR)/broken.c \\\n"))
    nrf._CACHE.clear()
    store = readers.build(p["roots"], p["request"], tmp_path / "store")
    assert st.check(store) == [] and "sym" not in covered(store)
    said = import_record(tmp_path / "store")
    assert any("did not preprocess" in r["reason"] for r in said["withheld"] if r["kind"] == "sym")
    assert "kelp/broken.c" in json.dumps(said["unhomed"])
    pins = [f for f in store.select(kind="use") if f["v"].get("aspect") == "pin"]
    assert not [f for f in pins if f["status"] == "absent"], "a source nobody read may configure the pin"
    assert any("kelp/broken.c" in f["gap"]["reason"] for f in pins if f["status"] == "gap")
    assert held(store, "unit:kelp:kelp%2Fbroken.c" if store.get("unit:kelp:kelp%2Fbroken.c") else "unit:kelp:kelp/broken.c")["v"]["linked"] is False


@needs_host
def test_without_a_link_map_a_unit_is_a_gap_not_a_guess(tmp_path):
    p = project(tmp_path)
    (p["image"] / "_out" / "kelp_target.map").unlink()
    nrf._CACHE.clear()
    store = readers.build(p["roots"], p["request"], tmp_path / "store")
    units = store.select(kind="unit")
    assert st.check(store) == [] and units and {f["status"] for f in units} == {"gap"} and "link" not in covered(store)


@needs_host
def test_a_symbol_names_the_unit_it_is_made_from(made):
    _, store = made
    symbol = held(store, "symb:kelp:spi_setup")
    assert held(store, symbol["v"]["unit"])["v"]["path"] == "kelp/main.c"


@needs_host
def test_one_check_analyses_an_image_once_however_many_slices_it_has(made, monkeypatch):
    p, store = made
    ran, whole = [], nrf.analyse
    monkeypatch.setattr(nrf, "analyse", lambda img: ran.append(img.name if hasattr(img, "name") else 1) or whole(img))
    made_from = nrf.load_image
    loads = []
    monkeypatch.setattr(nrf, "load_image", lambda *a, **kw: loads.append(1) or made_from(*a, **kw))
    nrf._CACHE.clear()
    seen = readers.versions(store, p["roots"])
    assert len(ran) == 1 and len(loads) == 1 and not readers.moved(store, seen)


@needs_host
def test_a_check_reads_the_make_settings_the_store_was_built_with(made):
    p, store = made
    nrf._CACHE.clear()
    slices = [s for s in store.sources.values() if s["kind"] in ("slice", "tool")]
    roots = {k: v for k, v in p["roots"].items() if k != "toolchain"}
    got = nrf.source_versions(slices, roots, p["request"])         # the toolchain is named in the stored request alone
    assert slices and got == {s["id"]: s["version"] for s in slices}
    without = json.loads(json.dumps(p["request"]))
    without["images"][0]["make"].pop("GNU_INSTALL_ROOT")
    nrf._CACHE.clear()
    assert nrf.source_versions(slices, roots, without) == {}        # no compiler: nothing is said, not another reading


@needs_host
def test_two_targets_of_one_folder_each_keep_their_analysis(made):
    p, _ = made
    images = []
    for target in ("kelp_target", "other_target"):
        img = nrf.load_image(Path(p["roots"]["fw"]), "kelp", nrf.image_spec(p["request"]["images"][0]), p["roots"])
        img.target = target
        images.append(img)
    nrf._CACHE.clear()
    first = [nrf.cached_analysis(i) for i in images]
    assert first[0] is not first[1] and [nrf.cached_analysis(i) is a for i, a in zip(images, first)] == [True, True]


@needs_host
def test_a_toolchain_in_another_folder_gives_the_same_bytes(made, tmp_path):
    p, _ = made
    store = readers.build(p["roots"], p["request"], tmp_path / "one")
    other = toolchain(tmp_path / "elsewhere")
    request = json.loads(json.dumps(p["request"]))
    request["images"][0]["make"]["GNU_INSTALL_ROOT"] = f"{other}/"
    nrf._CACHE.clear()
    again = readers.build({**p["roots"], "toolchain": other}, request, tmp_path / "two")
    assert again.manifest["content"] == store.manifest["content"]


@needs_host
def test_a_label_the_linker_defines_is_a_symbol(made):
    _, store = made
    assert held(store, "symb:kelp:_edata")["v"]["type"] == "symbol"


@needs_host
def test_a_bus_rate_and_the_converter_are_read_from_their_registers(tmp_path, monkeypatch):
    sdk = FAKE_SDK.replace("volatile uint32_t MOSI; } PSEL; volatile uint32_t ENABLE; } NRF_SPIM_Type;",
                           "volatile uint32_t MOSI; } PSEL; volatile uint32_t ENABLE; volatile uint32_t FREQUENCY; } NRF_SPIM_Type;\n"
                           "typedef struct { volatile uint32_t DCDCEN; } NRF_POWER_Type;\n#define NRF_POWER ((NRF_POWER_Type*) 0x40000000UL)")
    monkeypatch.setitem(globals(), "FAKE_SDK", sdk)
    monkeypatch.setitem(globals(), "MAIN", MAIN.replace("    NRF_SPIM0->ENABLE = 7;", "    NRF_SPIM0->ENABLE = 7;\n    NRF_SPIM0->FREQUENCY = 0x40000000;\n"
                                                        "    NRF_POWER->DCDCEN = 1;"))
    silicon = clock_silicon

    def powered(t: dict) -> None:
        silicon(t)
        svd = t["atlas"] / "docs" / "stm32l432-svd"
        peripherals = json.loads((svd / "peripherals.json").read_text())
        for name, base in (("SPIM0", "0x40003000"), ("POWER", "0x40000000")):
            peripherals["peripherals"][name] = {"base": base, "derived_from": None, "desc": name, "group": name, "irqs": [], "registers": 1, "size": "0x1000",
                                                "slice": f"s/{name}.md"}
        tl.put(svd / "peripherals.json", peripherals)
        for what, extra in (("register", [("SPIM0.FREQUENCY", "0x40003524"), ("POWER.DCDCEN", "0x40000578")]), ("field", [("SPIM0.FREQUENCY.FREQUENCY", None)])):
            path = svd / "records" / f"{what}.jsonl"
            found = [json.loads(x) for x in path.read_text().splitlines()]
            for name, at in extra:
                v = dict(addr=at, name=name.split(".")[1], reset="0x00000000", width=32, desc=name) if at else dict(
                    reg="stm32l432.reg.SPIM0.FREQUENCY", name="FREQUENCY", bits=[31, 0], enum={"1073741824": "M4: 4 Mbps", "536870912": "M2: 2 Mbps"}, desc="rate")
                found.append(tl.record("stm32l432-svd", what, f"stm32l432.reg.{name}", "deterministic", None, src="svd", note=None, q=None, **v))
            tl.lines(path, found)
    monkeypatch.setitem(globals(), "clock_silicon", powered)
    p = project(tmp_path, clocks=True)
    nrf._CACHE.clear()
    store = readers.build(p["roots"], p["request"], tmp_path / "store")
    assert st.check(store) == []
    speed, mode = held(store, "use:kelp:periph:SPIM0#speed"), held(store, "use:kelp:periph:POWER#mode")
    assert speed["v"]["quantity"] == st.quantity("4 MHz") and speed["prov"] == "deterministic" and mode["v"]["value"] == "dc-dc"
