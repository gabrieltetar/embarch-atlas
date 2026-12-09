from __future__ import annotations

import importlib.util
import json
import stat
import sys
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import platformroute as PR

GATE = Path(__file__).resolve().parents[1] / "tools" / "platform_gate.py"

FAKE_CMAKE = r'''#!{python}
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
if "--build" in a:
    sys.exit(0)
b = Path(a[a.index("-B") + 1])
zb = os.environ["ZEPHYR_BASE"]
mods = next(x for x in a if x.startswith("-DZEPHYR_MODULES=")).split("=", 1)[1].split(";")
(b / "zephyr").mkdir(parents=True, exist_ok=True)
(b / "zephyr" / ".config").write_text("CONFIG_X=y\n")
(b / "CMakeCache.txt").write_text("ZEPHYR_BASE:PATH=%s\n" % zb)
(b / "zephyr_modules.txt").write_text("".join('"%s":"%s":"%s"\n' % (Path(m).name, m, m) for m in mods))
(b / "build_info.yml").write_text("cmake:\n  zephyr:\n    zephyr-base: '%s'\n" % zb)
(b / "compile_commands.json").write_text(json.dumps([{"directory": str(b), "file": zb + "/kernel/sched.c", "command": "cc"}]))
'''


def load_gate():
    spec = importlib.util.spec_from_file_location("platform_gate", GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_store_refuses_to_build_with_no_recorded_route(tmp_path):
    with pytest.raises(PR.RouteMissing, match="tools/platform_gate.py"):
        PR.recorded(tmp_path / "platform_route.json")


def test_a_route_file_with_no_passing_route_is_refused_by_name(tmp_path):
    f = tmp_path / "platform_route.json"
    f.write_text(json.dumps({"route": None, "routes": [{"route": "west-z", "passed": False, "why": "failed: modules"}]}))
    with pytest.raises(PR.RouteMissing, match="west-z: failed: modules"):
        PR.recorded(f)
    f.write_text(json.dumps({"route": "thin", "routes": [{"route": "thin", "passed": False}]}))
    with pytest.raises(PR.RouteMissing):
        PR.recorded(f)


def test_the_gate_end_to_end_with_a_stub_west_and_cmake_records_a_route_and_writes_nothing_in_the_clones(tmp_path):
    t = T.make(tmp_path / "tern")
    cm = t.west.parent / "cmake"
    cm.write_text(FAKE_CMAKE.replace("{python}", sys.executable))
    cm.chmod(cm.stat().st_mode | stat.S_IEXEC)
    before = T.git_listing(t.zephyr)
    gate = load_gate()
    record = tmp_path / "route.json"
    rc = gate.main(["--workspace", str(t.top), "--west", str(t.west), "--out", str(tmp_path / "gate"),
                    "--record", str(record), "--replace", "cmsis_6"])
    doc = json.loads(record.read_text())
    by = {r["route"]: r for r in doc["routes"]}
    assert rc == 0 and doc["route"] == "west-z" and doc["clones_untouched"] is True
    assert by["west-z"]["passed"] and by["cmake"]["passed"]
    assert not by["thin"]["passed"] and "cache_zephyr_base" in by["thin"]["why"]
    assert T.git_listing(t.zephyr) == before
    base = tmp_path / "gate" / "store" / "zephyr" / "zephyr"
    assert (base / "VERSION").is_file() and not (base / ".git").exists()
    assert (tmp_path / "gate" / "store" / "cmsis_6" / "cmsis_6" / "zephyr" / "module.yml").is_file()
    assert PR.recorded(record)["route"] == "west-z"
    call = t.calls()[0]
    assert call["argv"][:2] == ["-z", str(base)] and "ZEPHYR_BASE" not in call["env"]


def test_the_check_names_a_replaced_file_the_build_read(tmp_path):
    gate = load_gate()
    base, old, b = tmp_path / "store" / "zephyr", tmp_path / "ws" / "zephyr", tmp_path / "b"
    base.mkdir(parents=True)
    old.mkdir(parents=True)
    (b / "zephyr").mkdir(parents=True)
    (b / "zephyr" / ".config").write_text("")
    (b / "CMakeCache.txt").write_text(f"ZEPHYR_BASE:PATH={base}\n")
    (b / "zephyr_modules.txt").write_text("")
    (b / "build_info.yml").write_text(f"cmake:\n  zephyr:\n    zephyr-base: '{base}'\n")
    (b / "compile_commands.json").write_text(json.dumps([{"directory": str(b), "file": f"{old}/kernel/sched.c"}]))
    r = gate.check(b, 0, base, [], None, [old])
    assert not r["passed"] and r["checks"]["no_replaced_file"] is False and "kernel/sched.c" in r["why"]
