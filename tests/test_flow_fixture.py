from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import jsonschema
import pytest

from embarch_atlas import flowread, graph

sys.path.insert(0, str(Path(__file__).parent))
import pl1_fw  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
FW = pl1_fw.FW
DUMPS = pl1_fw.DUMPS


def test_flow_schema_is_a_valid_schema():
    jsonschema.Draft202012Validator.check_schema(json.loads((REPO / "schemas" / "flow.schema.json").read_text()))


def test_the_invented_firmware_has_no_comments():
    for p in sorted(FW.rglob("*.[ch]")):
        text = p.read_text(encoding="utf-8")
        assert "//" not in text and "/*" not in text, p


def test_the_dumps_belong_to_one_image():
    image = flowread.Image.from_dump(json.loads((DUMPS / "rodata.json").read_text()))
    shell = json.loads((DUMPS / "shell.json").read_text())
    assert shell["elf"]["sha256"] == image.sha16
    assert image.p == 4 and image.end == "<"
    assert image.section_at(image.sections[0]["addr"]) == "rom_start"
    assert {s["name"] for s in image.sections} >= {"initlevel", "device_area", "static_thread_data_area", "k_msgq_area",
                                                     "pl1_sm_state_area", "shell_root_cmds_area", "datas"}


def test_symbols_and_disassembly_parse():
    syms = graph.parse_nm((DUMPS / "symbols.txt").read_text())
    by = {s["name"]: s for s in syms}
    assert by["ph_sample_thread"]["file"] == "/pl1/fw/apps/pl1/src/ph_logger.c"
    assert by["__device_dts_ord_12"]["size"] == 20
    fns = flowread.parse_disasm((DUMPS / "disasm.txt").read_text())
    body = fns[by["ph_sample_thread"]["addr"] & ~1]
    assert body["indirect"] == 1 and body["sites"] and body["words"]


def test_the_debug_information_parses():
    dw = flowread.Dwarf.parse(flowread.open_text(DUMPS / "info.txt.gz"))
    assert dw.cus == len(pl1_fw.sources())
    assert [n for n, _o, _t in dw.members(dw.structs["smf_state"])] == ["entry", "run", "exit"]
    assert dw.member_offset("k_work_delayable", "work.handler") == 4
    assert dw.member_offset("zbus_observer", "callback") == 8
    names = {dw.name(o) for _pc, o in dw.inlines}
    assert {"adc_afe_read", "z_impl_flash_write", "isense_read", "charger_get_status"} <= names


def test_the_dumps_rebuild_from_the_sources():
    bin_dir = pl1_fw.toolchain()
    if bin_dir is None:
        pytest.skip("no arm-zephyr-eabi toolchain on this machine")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        elf = pl1_fw.build(Path(tmp), bin_dir)
        nm = pl1_fw.tool_text(bin_dir, "nm", ["-l", "--defined-only", "-S"], elf)
    key = lambda text: sorted((s["name"], s["size"], s["file"]) for s in graph.parse_nm(text)
                              if not re.match(r"^\$|^__aeabi|^__udiv|^__div", s["name"]))
    assert key(nm) == key((DUMPS / "symbols.txt").read_text())
