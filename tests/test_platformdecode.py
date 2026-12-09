from __future__ import annotations

import struct
from pathlib import Path

import test_shellcmds as TS
from embarch_atlas import platform as PF, platformdecode as PD, shellcmds, violation
from embarch_atlas.common import write_json


class OldImg(TS.Img):
    def cmd_entry(self, is_dynamic: int, target: int, sec: str = ".rodata") -> int:
        return self.put(sec, struct.pack("<BxxxI", is_dynamic, target))

    def static_set(self, name, entries):
        blobs = [self.entry_bytes(**e) for e in entries] + [b"\0" * TS.ENTRY]
        arr = self.put(".rodata", b"".join(blobs))
        self.syms.append((f"shell_{name}", arr, len(blobs) * TS.ENTRY, 1, ".rodata"))
        return self.cmd_entry(0, arr)

    def dynamic_set(self, getter, at):
        self.syms.append((getter, at | 1, 8, 2, ".text"))
        return self.cmd_entry(1, at | 1)

    def root(self, name, help_, sub=0, mand=1, opt=0):
        st = self.put(".rodata", self.entry_bytes(name, help_, sub, 0, mand, opt))
        self.syms.append((f"_shell_{name}", st, TS.ENTRY, 1, ".rodata"))
        ra = self.cmd_entry(0, st, "shell_root_cmds_area")
        self.syms.append((f"shell_cmd_{name}", ra, 2 * TS.P, 1, "shell_root_cmds_area"))


def old_elf(path: Path) -> None:
    real = TS.Img
    TS.Img = OldImg
    try:
        TS.build_elf(path)
    finally:
        TS.Img = real


def shape(rec: dict) -> dict:
    def walk(c):
        return {"help": c["help"], "subs": [walk(s) | {"name": s["name"]} for s in c.get("subcommands") or []],
                "dynamic": (c.get("dynamic") or {}).get("getter")}
    return {n: walk(c) for n, c in rec["commands"].items()}


def test_each_shell_layout_picks_its_row_by_probe_with_the_version_withheld(tmp_path):
    new, old = tmp_path / "new.elf", tmp_path / "old.elf"
    TS.build_elf(new)
    old_elf(old)
    a = shellcmds.inventory(new, None, {"SHELL": "y"})
    b = shellcmds.inventory(old, None, {"SHELL": "y"})
    assert a["decoder"]["row"] == "union-pointer" and a["decoder"]["proven"]
    assert b["decoder"]["row"] == "bool-then-union" and b["decoder"]["proven"]
    assert shape(a) == shape(b) and sorted(b["commands"]) == ["device", "echo", "i2c", "kernel"]
    assert b["commands"]["device"]["subcommands"][1]["dynamic"]["getter"] == "shell_device_name_get"


def test_a_version_naming_the_other_row_is_overruled_by_the_probe(tmp_path):
    old = tmp_path / "old.elf"
    old_elf(old)
    rec = shellcmds.inventory(old, None, {"SHELL": "y"}, version="4.5.0")
    assert rec["decoder"]["row"] == "bool-then-union" and rec["decoder"]["proven"]
    assert "another row" in rec["decoder"]["why"]


def test_no_probe_passing_is_decode_unproven_and_named(tmp_path):
    picked = PD.pick("shell", "4.5.0", None, {"union-pointer": lambda r: False, "bool-then-union": lambda r: False})
    assert picked["row"] == "union-pointer" and not picked["proven"]
    atlas = tmp_path / "atlas"
    write_json(atlas / "shell.json", {"decoder": {k: v for k, v in picked.items() if k != "layout"}})
    L = violation.Ledger(set())
    PF.emit_decoders(L, atlas)
    (row,) = L.rows.values()
    assert row["rule"] == "decode-unproven" and row["severity"] == "info" and "union-pointer" in row["summary"]
    assert "decode-unproven" in shellcmds.answer({"shell": False, "decoder": picked}, None)[0]


def test_version_ranges():
    assert PD.in_range("4.3.0", ">=4.3") and PD.in_range("4.2.99", "<4.3") and not PD.in_range(None, ">=4.3")
    assert PD.in_range("4.4.2", ">=4.0,<4.5") and not PD.in_range("4.5.0", ">=4.0,<4.5")
