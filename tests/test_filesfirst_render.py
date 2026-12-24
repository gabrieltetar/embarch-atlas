from __future__ import annotations

import re
from pathlib import Path

import factstore_fixture as bw
import filesfirst_fixture as kx

from embarch_atlas.factstore import store as st
from embarch_atlas.filesfirst import render as rd
from embarch_atlas.filesfirst import walks as wk
from embarch_atlas.filesfirst.view import View

BRINEWATCH = bw.STORES / bw.STORE_NAME


def brinewatch() -> View:
    return View([st.Store.load(BRINEWATCH)])


def kelp(tmp_path: Path) -> View:
    return View([kx.write_store(tmp_path / "stores" / kx.LABEL)])


def test_a_second_render_writes_the_same_bytes(tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
    for out in (first, second):
        view = brinewatch()
        rd.write(rd.render(view), out, rd.stamp(view))
    a = {p.relative_to(first): p.read_bytes() for p in sorted(first.rglob("*")) if p.is_file()}
    b = {p.relative_to(second): p.read_bytes() for p in sorted(second.rglob("*")) if p.is_file()}
    assert a == b
    assert len(a) > 40


def test_every_fact_has_one_home_and_every_home_is_indexed():
    view = brinewatch()
    files = rd.render(view)
    things = {p: t for p, t in files.items() if p.startswith("things/")}
    for f in view.facts:
        path = rd.home(view, f)
        assert path in things, f["a"]
        assert any(line.startswith(f["a"] + " | ") for line in things[path].splitlines()), f["a"]
    indexed = [line.split(" | ")[0] for line in files[rd.INDEX].splitlines()]
    assert sorted(p for p in indexed if p.startswith("things/")) == sorted(things)


def test_a_pin_file_holds_its_pad_net_far_parts_and_chip_use_with_what_set_it(tmp_path):
    view = kelp(tmp_path)
    text = rd.render(view)[f"things/pin/{kx.CHIP}/PA3.txt"]
    lines = text.splitlines()
    assert lines[0] == f"thing pin:{kx.CHIP}:PA3"
    assert f"chain: pin:{kx.CHIP}:PA3 > pad:{kx.BOARD}:U1:9 > net:{kx.BOARD}:PUMP_EN" in lines
    assert any(line.startswith(f"part:{kx.BOARD}:R5 | ") and "10 kOhm" in line for line in lines)
    assert any(line.startswith(f"part:{kx.BOARD}:Q2 | ") for line in lines)
    use = next(line for line in lines if line.startswith(f"use:{kx.IMAGE}:pin:PA3#function | "))
    assert "value=gpio" in use and f"set by {kx.PUMP_C}" in use and use.endswith(" | deterministic")
    gap = next(line for line in lines if line.startswith(f"use:{kx.IMAGE}:pin:PA3#pull | "))
    assert "gap: the pull is computed at run time" in gap
    assert lines[-1] == (f"-- weakest: llm-verified | config {kx.CONFIG} | image img:{kx.IMAGE} | state {kx.LABEL} | stale: STALE.txt")


def test_a_fact_is_printed_once_per_file(tmp_path):
    view = kelp(tmp_path)
    for path, text in rd.render(view).items():
        if path.startswith("things/"):
            rows = [line.split(" | ")[0] for line in text.splitlines() if re.match(r"^[a-z]+:", line) and " | " in line]
            assert len(rows) == len(set(rows)), path


def test_a_function_file_lists_its_statements_in_source_order(tmp_path):
    view = kelp(tmp_path)
    lines = rd.render(view)[f"things/func/{kx.IMAGE}/pump_on.txt"].splitlines()
    order = [line.split(" | ")[0] for line in lines[1:4]]
    assert order == [f"symb:{kx.IMAGE}:pump_on", f"assign:{kx.IMAGE}:pump_on>state", f"call:{kx.IMAGE}:pump_on>gpio_pin_set"]


def test_findings_absent_and_index_files(tmp_path):
    view = kelp(tmp_path)
    files = rd.render(view)
    findings = files[rd.FINDINGS].splitlines()
    assert findings[0] == "findings: 1 raised"
    assert any(line.startswith("side firmware | use:pump:pin:PA3#function | gpio | app/src/pump.c:3") for line in findings)
    absent = files[rd.ABSENT]
    assert f"part of board:{kx.BOARD} | searched in full | deck-schematic.pdf" in absent
    assert f"use:{kx.IMAGE}:pin:PA7#function | absent: searched in full {kx.PUMP_C}, none" in absent
    index = files[rd.INDEX]
    assert re.search(rf"^things/part/{kx.BOARD}/U1.txt \| part:{kx.BOARD}:U1 \| .*STM32L010F4P6", index, re.M)


def test_walk_files_from_each_start(tmp_path):
    view = kelp(tmp_path)
    files = rd.render(view)
    assert f"walks/power/{kx.BOARD}:VDD_PUMP.txt" in files
    power = files[f"walks/power/{kx.BOARD}:VDD_PUMP.txt"]
    assert f"chain: net:{kx.BOARD}:VDD_PUMP > part:{kx.BOARD}:R5 > net:{kx.BOARD}:PUMP_EN" not in power
    irq = files[f"walks/irq/{kx.CHIP}:USART2.txt"]
    assert f"use:{kx.IMAGE}:irq:USART2#enabled | value=false" in irq


def test_a_series_part_carries_the_power_walk_to_the_next_net():
    view = brinewatch()
    w = wk.power(view, "net:hull:3V3")
    assert w.facts and w.facts[0]["a"] == "net:hull:3V3"
    assert all(" > " in c for c in w.chain)


def test_rail_names_start_a_power_walk():
    rails = ["3V3", "+5V", "V_MAIN", "VDD_IO", "V3P3"]
    plain = ["GND", "PUMP_EN", "VALVE_CTRL", "AGND", "SDA"]
    def net(name):
        return {"a": f"net:deck:{name}", "v": {"name": name, "named": True}}
    assert all(wk.is_rail(None, net(n)) for n in rails)
    assert not any(wk.is_rail(None, net(n)) for n in plain)


def test_quantities_are_printed_with_a_prefix():
    from embarch_atlas.filesfirst.lines import quantity_text
    assert quantity_text(st.quantity("22uF")) == "22 uF"
    assert quantity_text(st.quantity("0.1uF")) == "100 nF"
    assert quantity_text(st.quantity("2.2kOhm")) == "2.2 kOhm"
    assert quantity_text(st.quantity("25degC")) == "25 degC"
    assert quantity_text({"n": "3", "u": "1"}) == "3"


def test_hardware_only_drops_the_firmware_planes(tmp_path):
    view = rd.hardware_only(kelp(tmp_path))
    files = rd.render(view)
    assert not [p for p in files if p.startswith("things/func/")]
    assert f"things/part/{kx.BOARD}/U1.txt" in files
