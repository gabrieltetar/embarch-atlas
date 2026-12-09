from __future__ import annotations

import json
import subprocess
from pathlib import Path

import jsonschema
import pytest

import tern_fixture as T
from embarch_atlas import build, platform as PF, platformroute as PR, violation
from embarch_atlas.common import read_json

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "platform.schema.json").read_text())


def apply_in(repo: Path, text: str) -> None:
    subprocess.run(["git", "apply", "-"], cwd=repo, input=text.encode(), check=True, env=T.git_env())


@pytest.fixture
def tern(tmp_path, monkeypatch) -> T.Tern:
    monkeypatch.setattr(PR, "ROUTE_FILE", tmp_path / "no-route.json")
    t = T.make(tmp_path)
    apply_in(t.zephyr, T.ADC_SETTLE)
    return t


def built(t: T.Tern, i: int, **kw) -> dict:
    ad = t.fw / "embarch" / "atlas"
    out = build.run_build(ad, t.cfg(), t.fw_commits[i], log=lambda *a: None, **kw)
    return read_json(out / "atlas.json")


def findings(stamp: dict) -> list[dict]:
    L = violation.Ledger(set())
    PF.emit(L, stamp)
    return list(L.rows.values())


def test_a_workspace_equal_to_the_lock_is_exact_and_west_gets_no_inherited_zephyr_base(tern, monkeypatch):
    monkeypatch.setenv("ZEPHYR_BASE", str(tern.root / "another-workspace" / "zephyr"))
    st = built(tern, 2)
    p = st["platform"]
    assert p["build"] == "exact" and p["run"]["manifest"] == "exact" and p["run"]["route"] == "in-place"
    assert p["basis"] == {"kind": "commit", "repo": "tern-fw", "commit": tern.fw_commits[2], "file": "west.yml",
                          "patches_file": "zephyr/patches.yml"}
    z = next(x for x in p["projects"] if x["name"] == "zephyr")
    assert z["status"] == "exact" and z["built"]["tree"] == z["expect_tree"]
    assert z["patches"] == [{"path": "zephyr/local/adc-settle.patch", "sha256": T.west_sha256(T.ADC_SETTLE),
                             "class": "local", "state": "applied"}]
    assert p["zephyr"] == {"project": "zephyr", "version": "4.5.0", "describe": "v4.5.0", "fork": None, "distribution": None}
    assert all(x["status"] == "exact" for x in p["projects"])
    assert "ZEPHYR_BASE" not in tern.calls()[-1]["env"]
    assert findings(st) == []
    jsonschema.validate(p, {**SCHEMA, "$ref": "#/$defs/stamp"})


def test_a_workspace_one_tag_ahead_is_mixed_with_one_row_of_the_right_kind(tern):
    tern.checkout(tern.hal, tern.hal_shas[0])
    st = built(tern, 1)
    p = st["platform"]
    assert p["build"] == "mixed" and p["run"]["manifest"] == "differs"
    bad = [x for x in p["projects"] if x["status"] != "exact"]
    assert [x["name"] for x in bad] == ["zephyr"] and bad[0]["difference"]["kind"] == "revision"
    rows = findings(st)
    assert [(r["rule"], r["subject"], r["severity"]) for r in rows] == [("platform-mixed", ["sw:zephyr"], "warning")]
    assert "revision" in rows[0]["summary"] and "v4.4.2" in rows[0]["summary"]


def test_a_build_that_edits_a_module_file_while_running_is_mixed_moved(tern):
    tern.stub(edit_during_build=[str(tern.hal / "src" / "hal_adc.c"), "int moved;\n"])
    st = built(tern, 2)
    p = st["platform"]
    hal = next(x for x in p["projects"] if x["name"] == "hal_tern")
    assert p["build"] == "mixed" and hal["status"] == "mixed" and hal["difference"]["kind"] == PF.MOVED
    assert p["run"]["moved"] == ["hal_tern"]
    assert PF.mixed_lines(p) == ["hal_tern: the workspace moved during the build"]


def test_no_basis_is_unverified(tern):
    tern.stub(config={"manifest.path": "elsewhere", "zephyr.base": "zephyr"})
    st = built(tern, 2)
    p = st["platform"]
    assert p["build"] == "unverified" and p["basis"]["kind"] == "none" and p["run"]["manifest"] == "unknown"
    assert p["key"] is None and p["lock_key"] is None
    assert [r["rule"] for r in findings(st)] == ["platform-unverified"]


def test_a_patch_that_does_not_apply_stops_the_build_by_name(tern):
    T.git(tern.fw, "checkout", "-q", "--detach", tern.fw_commits[2])
    (tern.fw / "zephyr" / "patches" / "zephyr" / "upstream").mkdir(parents=True)
    (tern.fw / "zephyr" / "patches" / "zephyr" / "upstream" / "uart-fix.patch").write_text(T.UART_FIX)
    (tern.fw / "zephyr" / "patches.yml").write_text(T.patches_yml([("zephyr/upstream/uart-fix.patch", T.UART_FIX, "backport")]))
    bad = T.commit(tern.fw, T.Clock(), "a patch for another base")
    ad = tern.fw / "embarch" / "atlas"
    with pytest.raises(build.BuildError, match="platform-patch-fails: zephyr: zephyr/upstream/uart-fix.patch"):
        build.run_build(ad, tern.cfg(), bad, log=lambda *a: None)
    assert not (ad / "atlases" / f"main@{bad[:12]}").exists()


def test_the_stable_part_is_the_same_for_two_builds_and_the_run_is_left_out(tern):
    first = built(tern, 2)["platform"]
    again = built(tern, 2, force=True)["platform"]
    assert PF.stable(first) == PF.stable(again)
    assert "run" not in PF.stable(first) and first["key"] and len(first["lock_key"]) == 12


def test_status_names_each_differing_project_and_its_kind(tern):
    ad = tern.fw / "embarch" / "atlas"
    ad.mkdir(parents=True)
    (ad / "atlas.toml").write_text(f'[project]\nfw = "{tern.fw}"\nwest_topdir = "{tern.top}"\nwest = "{tern.west}"\n\n'
                                   '[[targets]]\nname = "main"\nboard = "tern2_main"\napp = "app"\n', encoding="utf-8")
    assert PF.status_lines(ad) == ["platform main: the workspace against HEAD's lock: exact"]
    (tern.zephyr / "kernel" / "sched.c").write_text("int stray;\n")
    tern.checkout(tern.hal, tern.hal_shas[0])
    assert PF.status_lines(ad) == ["platform main: the workspace against HEAD's lock: differs: "
                                   "hal_tern: revision (src/hal_adc.c); zephyr: stray edit (kernel/sched.c)"]
