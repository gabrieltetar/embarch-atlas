from __future__ import annotations

import copy
from pathlib import Path

from embarch_atlas import graph, join, mapdata
from embarch_atlas.common import read_json, write_json

from test_floorplan import BOARD, make_atlas

ADC = "/soc/adc@50040000"
SPI = "/soc/spi@40013000"
I2C = "/soc/i2c@40005400"
RADIO = "/soc/radio@60000000"

NODES = {
    ADC: ("adc1", "st,stm32-adc", None),
    f"{ADC}/ph_afe": ("ph_afe", "pl1,ph-afe", ADC),
    f"{ADC}/isense": ("isense", "pl1,isense", ADC),
    f"{ADC}/vbat": ("vbat", "pl1,vbat-divider", ADC),
    SPI: ("spi1", "st,stm32-spi", None),
    f"{SPI}/flash@0": ("logflash", "jedec,spi-nor", SPI),
    RADIO: ("radio", "st,stm32wb-rf", None),
    "/soc/gpio@48000000": ("gpioa", "st,stm32-gpio", None),
    "/soc/gpio@48000400": ("gpiob", "st,stm32-gpio", None),
    I2C: ("i2c1", "st,stm32-i2c-v2", None),
    "/charger": ("charger", "pl1,charger", None),
    "/regulator-3v3": ("vdd_3v3", "regulator-fixed", None),
    "/clocks/clk-hse": ("clk_hse", "fixed-clock", None),
    "/clocks/clk-lse": ("clk_lse", "fixed-clock", None),
    "/soc/rcc@58000000": ("rcc", "st,stm32-rcc", None),
}
DRIVERS = {"st_stm32_adc": ["zephyr:drivers/adc/adc_stm32.c"], "pl1_ph_afe": ["fw:drivers/adc_afe/afe.c"],
           "pl1_isense": ["fw:drivers/isense/isense.c"], "pl1_charger": ["fw:drivers/charger/charger.c"],
           "st_stm32_spi": ["zephyr:drivers/spi/spi_ll_stm32.c"], "jedec_spi_nor": ["zephyr:drivers/flash/spi_nor.c"],
           "st_stm32wb_rf": ["zephyr:subsys/bluetooth/controller/hci_driver.c"],
           "st_stm32_gpio": ["zephyr:drivers/gpio/gpio_stm32.c"], "st_stm32_i2c_v2": ["zephyr:drivers/i2c/i2c_ll_stm32.c"],
           "st_stm32_rcc": ["zephyr:drivers/clock_control/clock_stm32.c"]}
APPS = ["code:fw:apps/pl1/src/ph_logger.c", "code:fw:apps/pl1/src/power_mgr.c", "code:fw:apps/pl1/src/ble_svc.c", "code:fw:lib/ph_cal", "code:fw:lib/logstore"]
DRIVER_MODULES = ["code:fw:drivers/adc_afe", "code:fw:drivers/isense", "code:fw:drivers/charger",
                  "code:zephyr:drivers/adc/adc_stm32", "code:zephyr:drivers/spi/spi_ll_stm32",
                  "code:zephyr:drivers/flash/spi_nor", "code:zephyr:subsys/bluetooth", "code:zephyr:drivers/gpio/gpio_stm32",
                  "code:zephyr:drivers/clock_control/clock_stm32"]
CALLS_A = [("code:fw:apps/pl1/src/ph_logger.c", "code:fw:lib/ph_cal"), ("code:fw:lib/ph_cal", "code:fw:drivers/adc_afe"),
           ("code:fw:apps/pl1/src/ph_logger.c", "code:fw:lib/logstore"), ("code:fw:lib/logstore", "code:zephyr:drivers/flash/spi_nor"),
           ("code:fw:apps/pl1/src/power_mgr.c", "code:fw:drivers/charger"), ("code:fw:apps/pl1/src/power_mgr.c", "code:fw:drivers/isense"),
           ("code:fw:apps/pl1/src/ble_svc.c", "code:fw:lib/logstore"), ("code:fw:apps/pl1/src/ble_svc.c", "code:zephyr:subsys/bluetooth")]

PINS_A = [
    ("PA0", "PH_ADC", 9, [("pinctrl", ADC, "adc1", "ADC1_IN5")]),
    ("PA1", "ICHG_SENSE", 10, [("pinctrl", ADC, "adc1", "ADC1_IN6"), ("io-channels", f"{ADC}/isense", "isense", None)]),
    ("PA2", "PH_TEMP_ADC", 11, [("pinctrl", ADC, "adc1", "ADC1_IN7")]),
    ("PA3", "VBAT_ADC", 12, [("pinctrl", ADC, "adc1", "ADC1_IN8"), ("io-channels", f"{ADC}/vbat", "vbat", None)]),
    ("PA4", "LOG_FLASH_NCS", 13, [("cs-gpios", SPI, "spi1", None)]),
    ("PA5", "LOG_SPI_SCK", 14, [("pinctrl", SPI, "spi1", "SPI1_SCK")]),
    ("PA6", "LOG_SPI_MISO", 15, [("pinctrl", SPI, "spi1", "SPI1_MISO")]),
    ("PA7", "LOG_SPI_MOSI", 16, [("pinctrl", SPI, "spi1", "SPI1_MOSI")]),
    ("PB2", "CHG_STAT_N", 19, [("stat-gpios", "/charger", "charger", None)]),
    ("PA8", "STAT_LED", 17, []),
    ("PA9", "EXP_I2C_SCL", 18, []),
    ("PA10", "EXP_I2C_SDA", 37, []),
    ("PB0", "EXP_GPIO", 30, []),
]
PERIPH_A = {"ADC1": ADC, "SPI1": SPI, "RADIO": RADIO, "GPIOA": "/soc/gpio@48000000", "GPIOB": "/soc/gpio@48000400",
            "RCC": "/soc/rcc@58000000", "IWDG": None}

STATES = {
    "A": {"pins": PINS_A, "calls": CALLS_A, "i2c": False, "periph": PERIPH_A},
    "B": {"pins": [p if p[0] not in ("PA9", "PA10") else
                   (p[0], p[1], p[2], [("pinctrl", I2C, "i2c1", f"I2C1_{'SCL' if p[0] == 'PA9' else 'SDA'}")]) for p in PINS_A],
          "calls": [c for c in CALLS_A if c != ("code:fw:apps/pl1/src/ble_svc.c", "code:fw:lib/logstore")], "i2c": True,
          "periph": {**PERIPH_A, "I2C1": I2C}},
    "C": {"pins": [p if not p[1].startswith("LOG_") else (p[0], p[1], p[2], []) for p in PINS_A], "calls": CALLS_A,
          "i2c": False, "periph": PERIPH_A},
}


def firmware(state: str) -> tuple[dict, dict, dict, dict]:
    s = STATES[state]
    nodes = {}
    for k, (path, (label, compat, parent)) in enumerate(sorted(NODES.items())):
        okay = s["i2c"] if path == I2C else True
        nodes[path] = {"labels": [label], "compats": [compat], "okay": okay, "status": "okay" if okay else "disabled",
                       "parent": parent or "/", "ordinal": k + 1, "refs": []}
    dt = {"uses": [], "nodes": nodes, "drivers": copy.deepcopy(DRIVERS), "drivers_not_built": {}}
    in_use = {"peripherals": {name: {"node": node, "dt_okay": bool(node), "instantiated": bool(node),
                                     "touched_by_code": True, "compatible": NODES[node][1] if node else None}
                              for name, node in s["periph"].items()}}
    rows = []
    for port, net, num, uses in s["pins"]:
        rows.append({"port": port, "net": net, "key": f"{BOARD}:U1-{num}", "num": str(num), "io": True, "rail": False,
                     "far": [], "dt": [{"kind": "pinctrl" if prop == "pinctrl" else "gpio", "node": node, "owner": node,
                                        "label": label, "prop": "pinctrl-0" if prop == "pinctrl" else prop, "func": func,
                                        "driver": {"files": []}} for prop, node, label, func in uses]})
    pins = {"pins": rows, "i2c": {"identity": []}}
    mods = {m: {"id": m, "layer": "app" if "/app/" in m or "/lib/" in m else "drv", "label": m.split(":", 2)[2],
                "zephyr": m.startswith("code:zephyr:"), "path": m.split(":", 2)[2] + "/", "root": m.split(":")[1],
                "functions": [], "files": []} for m in APPS + DRIVER_MODULES}
    code = {"modules": mods, "calls": {c: 1 for c in s["calls"]}, "devices": {}, "note": None}
    return dt, in_use, pins, code


def make(tmp: Path, state: str = "A", with_map_files: bool = True) -> tuple[Path, Path]:
    ad, atlas = make_atlas(tmp, with_map_files)
    write_state(atlas, state)
    return ad, atlas


def write_state(atlas: Path, state: str) -> None:
    dt, in_use, pins, _code = firmware(state)
    write_json(atlas / "dt.json", dt)
    write_json(atlas / "in_use.json", in_use)
    write_json(atlas / "pins.json", pins)


def load(ad: Path, atlas: Path, state: str):
    dt, in_use, pins, code = firmware(state)
    stamp = read_json(atlas / "atlas.json")
    J, _r, _s = join.load_join(ad, atlas, stamp, dt, in_use, log=lambda *a: None)
    return J, stamp, pins, code


def map_step(ad: Path, atlas: Path, state: str = "A") -> dict:
    write_state(atlas, state)
    J, stamp, pins, code = load(ad, atlas, state)
    return mapdata.run(ad, atlas, J, stamp, pins, code, log=lambda *a: None)


SHUNT = {"class": "dt-vs-bom", "severity": "check", "key": "dt-vs-bom:code:fw:drivers/isense,dt:isense,hw:main:R17",
         "summary": "Devicetree shunt 20 mΩ, BOM R17 10 mΩ",
         "evidence": [f"{ADC}/isense shunt-resistor-micro-ohms = <20000> @ fw:boards/pl1/pl1.dts:88", "schematic/BOM R17 10 mΩ"]}


def build(ad: Path, atlas: Path, state: str = "A", relayout: bool = False, report: dict | None = None) -> dict:
    map_step(ad, atlas, state)
    J, stamp, pins, code = load(ad, atlas, state)
    return graph.run(ad, atlas, J, stamp, pins, report or {"candidates": [], "checks": []}, log=lambda *a: None, code=code,
                     relayout=relayout)


def root_bytes(ad: Path) -> dict[str, bytes]:
    out = {}
    for p in sorted([ad / "features.json", ad / "story.json", *(ad / "boards").glob("*/groups.json")]):
        if p.is_file():
            out[str(p.relative_to(ad))] = p.read_bytes()
    return out
