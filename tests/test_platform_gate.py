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


def gate_fixture(tmp_path: Path, sdks: tuple[str, ...] = ("1.0.0",)) -> tuple[T.Tern, Path]:
    t = T.make(tmp_path / "tern")
    cm = t.west.parent / "cmake"
    cm.write_text(FAKE_CMAKE.replace("{python}", sys.executable))
    cm.chmod(cm.stat().st_mode | stat.S_IEXEC)
    (t.fw / "embarch" / "atlas").mkdir(parents=True)
    root = tmp_path / "sdks"
    for v in sdks:
        (root / f"zephyr-sdk-{v}").mkdir(parents=True)
        (root / f"zephyr-sdk-{v}" / "sdk_version").write_text(v + "\n")
    return t, root


def run_gate(t: T.Tern, tmp_path: Path, sdk_root: Path, *extra: str) -> tuple[int, dict]:
    record = tmp_path / "route.json"
    rc = load_gate().main(["--workspace", str(t.top), "--west", str(t.west), "--out", str(tmp_path / "gate"),
                           "--record", str(record), "--sdk-root", str(sdk_root), "--revision", "v4.4.2", *extra])
    return rc, json.loads(record.read_text())


def full_record(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "gate" / "platform_route.full.json").read_text())


def strings(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)
    elif isinstance(x, str):
        yield x


def test_the_gate_end_to_end_with_a_stub_west_and_cmake_records_a_route_and_writes_nothing_in_the_clones(tmp_path):
    t, sdks = gate_fixture(tmp_path)
    before = T.git_listing(t.zephyr)
    rc, doc = run_gate(t, tmp_path, sdks)
    by = {r["route"]: r for r in doc["routes"]}
    assert rc == 0 and doc["route"] == "west-z" and doc["clones_untouched"] is True, doc
    assert all(by[r]["passed"] for r in ("west-z", "thin", "cmake")), doc
    assert doc["zephyr"]["version"] == "4.4.2" and doc["modules"] == {"mode": "none", "names": [], "shas": []}
    assert doc["toolchain"] == {"wants": "1.0.1", "chosen": "1.0.0", "missing": None}
    full = full_record(tmp_path)
    assert full["modules"] == [{"name": "gate_none", "placeholder": True}]
    assert full["toolchain"]["chosen"].endswith("zephyr-sdk-1.0.0") and full["routes"][0]["cwd"] == str(t.top)
    assert T.git_listing(t.zephyr) == before
    base = tmp_path / "gate" / "store" / "zephyr" / "zephyr"
    assert (base / "VERSION").is_file() and not (base / ".git").exists()
    assert PR.recorded(tmp_path / "route.json")["route"] == "west-z"
    first = t.calls()[0]
    app = t.fw / "embarch" / "atlas" / ".work" / "platform-gate" / "hello_world"
    assert first["argv"][:2] == ["-z", str(base)] and first["cwd"] == str(t.top) and str(app) in first["argv"]
    assert "ZEPHYR_BASE" not in first["env"] and first["env"]["ZEPHYR_SDK_INSTALL_DIR"].endswith("zephyr-sdk-1.0.0")
    thin = tmp_path / "gate" / "thin"
    assert "west-commands: scripts/west-commands.yml" in (thin / "manifest" / "west.yml").read_text()
    assert t.calls()[1]["cwd"] == str(thin)


def test_a_module_comes_from_the_revisions_own_pin_as_a_plain_tree(tmp_path):
    t, sdks = gate_fixture(tmp_path)
    t.checkout(t.hal, t.hal_shas[1])
    rc, doc = run_gate(t, tmp_path, sdks, "--module", "hal_tern")
    assert rc == 0 and doc["route"] == "west-z", doc
    assert doc["modules"] == {"mode": "pinned", "names": ["hal_tern"], "shas": [t.hal_shas[0]]}
    (mod,) = full_record(tmp_path)["modules"]
    assert mod["name"] == "hal_tern" and mod["sha"] == t.hal_shas[0]
    assert (Path(mod["path"]) / "src" / "hal_adc.c").read_text() == "int hal_adc(void) { return 1; }\n"
    mods = next(x for x in t.calls()[0]["argv"] if x.startswith("-DZEPHYR_MODULES="))
    assert mods == "-DZEPHYR_MODULES=" + mod["path"]


def test_a_missing_sdk_is_named_and_no_route_is_built(tmp_path):
    t, sdks = gate_fixture(tmp_path, sdks=("0.17.4",))
    rc, doc = run_gate(t, tmp_path, sdks)
    assert rc == 3 and doc["routes"] == [] and doc["route"] is None
    assert doc["toolchain"]["missing"] == "platform-toolchain-missing" and doc["why"] == "platform-toolchain-missing"
    assert "1.0.1" in full_record(tmp_path)["why"]
    assert t.calls() == []


def test_the_committed_record_holds_no_path_and_the_full_one_stays_in_the_cache(tmp_path):
    t, sdks = gate_fixture(tmp_path)
    rc, doc = run_gate(t, tmp_path, sdks, "--module", "hal_tern")
    assert rc == 0
    for s in strings(doc):
        assert not s.startswith(("/", "~")) and str(tmp_path) not in s and "zephyr-sdk-" not in s, s
    assert str(tmp_path) in json.dumps(full_record(tmp_path))
    assert set(doc) == {"schema", "recorded_by", "at", "board", "sample", "zephyr", "west", "modules", "toolchain",
                        "clones_untouched", "routes", "route"}
    assert set(doc["routes"][0]) == {"route", "passed", "checks", "why"}


def test_west_build_outside_a_workspace_is_what_the_app_copy_avoids(tmp_path):
    t, sdks = gate_fixture(tmp_path)
    rc, doc = run_gate(t, tmp_path, sdks, "--app-root", str(t.top / "tern-fw" / "embarch" / "atlas" / ".work"))
    assert rc == 0
    with pytest.raises(SystemExit, match="app-root"):
        run_gate(t, tmp_path, sdks, "--app-root", str(tmp_path / "outside"))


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
