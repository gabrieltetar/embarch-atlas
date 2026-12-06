from __future__ import annotations

import sys
from pathlib import Path

from embarch_atlas import floorplan
from embarch_atlas.common import read_json, write_json

sys.path.insert(0, str(Path(__file__).parent))
from test_floorplan import BOARD, assert_layout_holds, make_atlas, run_graph, schema_errors  # noqa: E402


def fw_pins(rows: list[tuple[str, str, int, list[tuple[str, str, str | None]]]]) -> dict:
    out = []
    for port, net, pin, uses in rows:
        out.append({"port": port, "net": net, "key": f"{BOARD}:U1-{pin}", "num": str(pin), "io": True, "rail": False, "far": [],
                    "dt": [{"kind": kind, "label": label, "prop": "pinctrl-0" if kind == "pinctrl" else "gpios", "func": func}
                           for kind, label, func in uses]})
    return {"pins": out}


FW_A = fw_pins([("PA0", "PH_ADC", 9, [("pinctrl", "adc1", "ADC1_IN5")]),
                ("PA4", "LOG_FLASH_NCS", 13, [("gpio", "spi1", None)])])
FW_B = fw_pins([("PA0", "PH_ADC", 9, [("pinctrl", "adc1", "ADC1_IN5"), ("gpio", "ph_afe", None)]),
                ("PA4", "LOG_FLASH_NCS", 13, [("gpio", "spi1", None)]),
                ("PA8", "STAT_LED", 17, [("gpio", "led_status_with_a_long_label", None)]),
                ("PA9", "EXP_I2C_SCL", 18, [("pinctrl", "i2c1", "I2C1_SCL")])])


def placed(g: dict) -> tuple:
    return g["map"]["footprints"], g["map"]["pos"]["sch"]


def test_firmware_text_sizes_no_hardware_footprint(tmp_path):
    ad_a, atlas_a = make_atlas(tmp_path / "a")
    ad_b, atlas_b = make_atlas(tmp_path / "b")
    a = run_graph(ad_a, atlas_a, pins=FW_A)
    b = run_graph(ad_b, atlas_b, pins=FW_B)
    assert any(n.get("fw") for n in b["nets"].values())
    assert {k: n.get("fw", {}).get("text") for k, n in a["nets"].items()} != {k: n.get("fw", {}).get("text") for k, n in b["nets"].items()}
    assert placed(a) == placed(b)
    again = run_graph(ad_a, atlas_a, pins=FW_B)
    assert placed(again) == placed(a)
    back = run_graph(ad_a, atlas_a, pins=FW_A)
    assert placed(back) == placed(a)


def test_the_firmware_slot_keeps_the_widest_text_any_build_gave(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    run_graph(ad, atlas, pins=FW_B)
    wide = read_json(ad / floorplan.LAYOUT_FILE)["fw_slots"]
    run_graph(ad, atlas, pins=FW_A)
    kept = read_json(ad / floorplan.LAYOUT_FILE)["fw_slots"]
    assert kept == wide and f"{BOARD}:STAT_LED" in kept and kept[f"{BOARD}:STAT_LED"] > 0


def test_extents_round_up_to_the_module(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    run_graph(ad, atlas)
    ext = read_json(ad / floorplan.LAYOUT_FILE)["ext"]
    solid = {i: e for i, e in ext.items() if e[3] - e[1] != 2 * floorplan.TEST_POINT_RADIUS}
    assert solid and all(v % floorplan.EXTENT_MODULE == 0 for e in solid.values() for v in e)


def set_value(ad: Path, ref: str, value: str) -> None:
    path = ad / "boards" / BOARD / "netlist.json"
    nl = read_json(path)
    nl["components"][ref]["value"] = value
    write_json(path, nl)


def test_a_value_change_moves_no_sibling(tmp_path):
    for ref in ("R1", "C20"):
        ad, atlas = make_atlas(tmp_path / ref)
        first = run_graph(ad, atlas)
        group = first["map"]["pos"]["sch"][f"hw:{BOARD}:{ref}"]["in"]
        set_value(ad, ref, "4.7uF 50V X7R 10% 1206 long value")
        second = run_graph(ad, atlas)
        assert not schema_errors(second)
        assert_layout_holds(second)
        was, now = first["map"]["pos"]["sch"], second["map"]["pos"]["sch"]
        siblings = [i for i, at in was.items() if at["in"] == group and i != f"hw:{BOARD}:{ref}"]
        assert siblings and all(now[i] == was[i] for i in siblings), ref
