from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, platformroute as PR, usedfiles as UF
from embarch_atlas.common import read_json


def apply_in(repo: Path, text: str) -> None:
    subprocess.run(["git", "apply", "-"], cwd=repo, input=text.encode(), check=True, env=T.git_env())


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


@pytest.fixture
def tern(tmp_path, monkeypatch) -> T.Tern:
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    monkeypatch.setattr(PR, "ROUTE_FILE", tmp_path / "no-route.json")
    t = T.make(tmp_path)
    apply_in(t.zephyr, T.ADC_SETTLE)
    return t


def built(t: T.Tern, i: int = 2, **kw) -> tuple[Path, dict]:
    ad = t.fw / "embarch" / "atlas"
    out = build.run_build(ad, t.cfg(), t.fw_commits[i], log=lambda *a: None, **kw)
    return out, read_json(out / "atlas.json")


def test_the_ledger_names_every_platform_file_the_build_read_with_its_blob(tern):
    out, st = built(tern)
    rows = UF.read(out / UF.FILE)
    got = {(r["project"], r["path"], r["role"]) for r in rows}
    assert {("zephyr", "kernel/sched.c", "tu"), ("hal_tern", "src/hal_adc.c", "tu"),
            ("zephyr", "include/zephyr/kernel.h", "header"), ("zephyr", "Kconfig", "kconfig"),
            ("zephyr", "dts/bindings/adc/tern,saadc.yaml", "binding")} <= got
    sched = next(r for r in rows if r["path"] == "kernel/sched.c")
    assert sched["blob"] == T.git(tern.zephyr, "rev-parse", f"{tern.tags['v4.5.0']}:kernel/sched.c")
    p = st["platform"]
    used = {x["name"]: x.get("used") for x in p["projects"]}
    assert used == {"cmsis_6": False, "hal_tern": True, "tern-proto": False, "zephyr": True}
    z = next(x for x in p["projects"] if x["name"] == "zephyr")
    assert z["counts"] == {"tu": 1, "header": 1, "dts": 1, "binding": 1, "kconfig": 1}
    assert p["build"] == "exact" and p["used"]["images"] == ["application"]
    assert (out / UF.FILE).read_bytes() == built(tern, force=True)[0].joinpath(UF.FILE).read_bytes()


def test_a_binding_planted_in_the_main_checkout_is_named(tern):
    planted = tern.fw / "dts" / "bindings" / "tern,planted.yaml"
    planted.parent.mkdir(parents=True)
    planted.write_text("compatible: tern,planted\n")
    tern.stub(extra_bindings=[str(planted)])
    with pytest.raises(build.BuildError, match=r"binding .*tern,planted\.yaml"):
        built(tern)


def test_a_kconfig_source_from_the_main_checkout_is_named(tern):
    tern.stub(extra_kconfig=[str(tern.fw / "zephyr" / "Kconfig")])
    with pytest.raises(build.BuildError, match=r"kconfig .*tern-fw/zephyr/Kconfig"):
        built(tern)


def test_an_unused_project_moving_leaves_the_key_unchanged(tern):
    _, first = built(tern)
    (tern.proto / "src" / "proto.c").write_text("int proto(void) { return 9; }\n")
    _, again = built(tern, force=True)
    p = again["platform"]
    proto = next(x for x in p["projects"] if x["name"] == "tern-proto")
    assert proto["status"] == "mixed" and proto["used"] is False
    assert p["build"] == "exact" and p["key"] == first["platform"]["key"]
    (tern.hal / "src" / "hal_adc.c").write_text("int hal_adc(void) { return 7; }\n")
    _, third = built(tern, force=True)
    assert third["platform"]["build"] == "mixed" and third["platform"]["key"] != first["platform"]["key"]


def test_a_used_file_whose_blob_differs_from_the_lock_turns_exact_into_mixed(tern):
    T.git(tern.zephyr, "update-index", "--assume-unchanged", "kernel/sched.c")
    (tern.zephyr / "kernel" / "sched.c").write_text("int hidden_edit;\n")
    _, st = built(tern)
    z = next(x for x in st["platform"]["projects"] if x["name"] == "zephyr")
    assert z["status"] == "mixed" and z["difference"]["paths"] == ["kernel/sched.c"]
    assert st["platform"]["build"] == "mixed" and st["platform"]["run"]["manifest"] == "exact"


def test_paths_through_a_link_classify_as_the_real_path_does(tmp_path):
    top = tmp_path / "ws"
    (top / "zephyr" / "kernel").mkdir(parents=True)
    (top / "zephyr" / "kernel" / "sched.c").write_text("x")
    os.symlink(top, tmp_path / "ws-link")
    roots = UF.Roots([(str(top / "zephyr"), "zephyr")])
    assert roots.classify(str(tmp_path / "ws-link" / "zephyr" / "kernel" / "sched.c")) == ("zephyr", "kernel/sched.c")
    linked = UF.Roots([(str(tmp_path / "ws-link" / "zephyr"), "zephyr")])
    assert linked.classify(str(top / "zephyr" / "kernel" / "sched.c")) == ("zephyr", "kernel/sched.c")


def test_the_firmware_module_must_be_the_worktree(tmp_path):
    fw, ad = tmp_path / "fw", tmp_path / "fw" / "embarch" / "atlas"
    wt, bdir = ad / ".work" / "abc" / "fw", ad / ".work" / "build"
    (wt / "zephyr").mkdir(parents=True)
    (wt / "zephyr" / "module.yml").write_text("name: fw\n")
    bdir.mkdir(parents=True)
    (bdir / "build_info.yml").write_text(f"cmake:\n  application:\n    source-dir: '{wt}/app'\n")
    (bdir / "compile_commands.json").write_text(json.dumps([]))
    (bdir / "zephyr_modules.txt").write_text('"hal":"/elsewhere/hal":"/elsewhere/hal"\n')
    with pytest.raises(build.BuildError, match="firmware repo's module"):
        build.verify_from_worktree(bdir, fw, wt, ad)
