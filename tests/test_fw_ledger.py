import calendar
import json
import os
from pathlib import Path

from embarch_atlas import usedfiles as UF
from embarch_atlas.treehash import blob_id


def canned_build(tmp: Path, define: str = "90000", sysbuild: bool = False) -> tuple[Path, Path, Path]:
    fw = tmp / "fw"
    for rel, text in {"app/src/main.c": "int main(void) { return 0; }\n", "app/prj.conf": "CONFIG_GPIO=y\n",
                      "app/debug.conf": "CONFIG_LOG=y\n", "boards/lumen/lumen.dts": "/ { };\n",
                      "app/boards/lumen.overlay": "&i2c1 { status = \"okay\"; };\n", "app/Kconfig": "config X\n\tbool\n",
                      "app/src/lumen.h": "#pragma once\n", "boards/lumen/lumen_defconfig": "CONFIG_SOC=y\n"}.items():
        (fw / rel).parent.mkdir(parents=True, exist_ok=True)
        (fw / rel).write_text(text)
    bdir = tmp / "build"
    z = bdir / "app" if sysbuild else bdir
    (z / "zephyr" / "kconfig").mkdir(parents=True)
    (z / "zephyr" / "misc" / "generated").mkdir(parents=True)
    (z / "compile_commands.json").write_text(json.dumps([{"directory": str(z), "file": str(fw / "app/src/main.c")}]))
    (z / "zephyr" / "zephyr.dts.d").write_text(f"zephyr.dts: {fw}/boards/lumen/lumen.dts \\\n {fw}/app/boards/lumen.overlay\n")
    (z / "zephyr" / "kconfig" / "sources.txt").write_text(f"{fw}/app/Kconfig\n/zephyr/Kconfig\n")
    (z / "zephyr" / "misc" / "generated" / "extra_kconfig_options.conf").write_text("CONFIG_APP_RAMP_MS=" + define + "\n")
    (z / "build_info.yml").write_text(
        "cmake:\n  board:\n    name: lumen\n    qualifiers: lmc5240\n    revision: A\n"
        f"  devicetree:\n    files:\n      - '{fw}/boards/lumen/lumen.dts'\n    user-files:\n      - '{fw}/app/boards/lumen.overlay'\n"
        f"  kconfig:\n    files:\n      - '{fw}/boards/lumen/lumen_defconfig'\n      - '{fw}/app/prj.conf'\n"
        f"    user-files:\n      - '{fw}/app/prj.conf'\n    extra-user-files:\n      - '{fw}/app/debug.conf'\n"
        f"west:\n  command: 'west build -b lumen@A app -- -DFILE_SUFFIX=debug -DCONFIG_APP_RAMP_MS={define}'\n")
    for f in UF.FINISH_FILES:
        (z / f).write_text("x\n")
    if sysbuild:
        (bdir / "domains.yaml").write_text("default: app\n")
    (bdir / "embarch-build.json").write_text(json.dumps({"success": True, "finished_at": "2026-12-09T10:00:00Z"}))
    old = calendar.timegm((2026, 12, 9, 9, 0, 0))
    for p in fw.rglob("*"):
        if p.is_file():
            os.utime(p, (old, old))
    return fw, bdir, z


def rows_by(rows, **kw):
    return [r for r in rows if all(r.get(k) == v for k, v in kw.items())]


def test_the_fragment_list_comes_from_build_info_with_blob_ids(tmp_path):
    fw, bdir, _ = canned_build(tmp_path)
    rows = UF.fw_ledger(bdir, "app", fw)
    conf = rows_by(rows, role="conf", project="fw")
    assert {r["path"] for r in conf} == {"boards/lumen/lumen_defconfig", "app/prj.conf", "app/debug.conf"}
    prj = rows_by(rows, role="conf", path="app/prj.conf")[0]
    assert prj["blob"] == blob_id(b"CONFIG_GPIO=y\n") and prj["after_build"] is False
    assert {r["path"] for r in rows_by(rows, role="dts")} == {"boards/lumen/lumen.dts", "app/boards/lumen.overlay"}
    assert rows_by(rows, role="tu")[0]["path"] == "app/src/main.c"
    assert rows_by(rows, role="kconfig")[0]["path"] == "app/Kconfig"


def test_a_file_touched_after_the_finish_marker_is_flagged_edited_since_build(tmp_path):
    fw, bdir, _ = canned_build(tmp_path)
    (fw / "app/boards/lumen.overlay").write_text("&i2c1 { status = \"disabled\"; };\n")
    rows = UF.fw_ledger(bdir, "app", fw)
    ov = rows_by(rows, role="dts", path="app/boards/lumen.overlay")[0]
    assert ov["after_build"] is True
    assert rows_by(rows, role="dts", path="boards/lumen/lumen.dts")[0]["after_build"] is False


def test_command_line_values_are_define_rows(tmp_path):
    fw, bdir, _ = canned_build(tmp_path)
    rows = UF.fw_ledger(bdir, "app", fw)
    d = {r["path"]: r["value"] for r in rows_by(rows, role="define")}
    assert d["FILE_SUFFIX"] == "debug" and d["CONFIG_APP_RAMP_MS"] == "90000"
    other = UF.fw_ledger(canned_build(tmp_path / "b", define="45000")[1], "app", tmp_path / "b" / "fw")
    a = rows_by(rows, role="define", path="CONFIG_APP_RAMP_MS")[0]["blob"]
    b = rows_by(other, role="define", path="CONFIG_APP_RAMP_MS")[0]["blob"]
    assert a != b


def test_the_lists_themselves_are_rows_so_a_new_file_moves_them(tmp_path):
    fw, bdir, z = canned_build(tmp_path)
    rows = UF.fw_ledger(bdir, "app", fw)
    lst = rows_by(rows, role="list", path="devicetree")[0]
    assert lst["files"] == ["fw:boards/lumen/lumen.dts", "fw:app/boards/lumen.overlay"]
    info = (z / "build_info.yml").read_text().replace("    user-files:\n      - '" + str(fw) + "/app/boards/lumen.overlay'\n",
                                                       "    user-files:\n      - '" + str(fw) + "/app/boards/lumen.overlay'\n"
                                                       "      - '" + str(fw) + "/app/extra.overlay'\n", 1)
    (z / "build_info.yml").write_text(info)
    assert rows_by(UF.fw_ledger(bdir, "app", fw), role="list", path="devicetree")[0]["blob"] != lst["blob"]


def test_a_sysbuild_folder_names_the_application_image(tmp_path):
    fw, bdir, _ = canned_build(tmp_path, sysbuild=True)
    rows = UF.fw_ledger(bdir, "app", fw)
    assert {r["image"] for r in rows} == {UF.APP}
    t, src = UF.finish_time(bdir)
    assert src == "embarch-build.json" and t is not None


def test_the_ledger_round_trips_and_is_byte_stable(tmp_path):
    fw, bdir, _ = canned_build(tmp_path)
    rows = UF.fw_ledger(bdir, "app", fw)
    UF.write(tmp_path / "a.gz", rows)
    UF.write(tmp_path / "b.gz", rows)
    assert (tmp_path / "a.gz").read_bytes() == (tmp_path / "b.gz").read_bytes()
    assert UF.read(tmp_path / "a.gz") == rows
