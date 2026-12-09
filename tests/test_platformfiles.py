from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import tern_fixture as T
from embarch_atlas import build, buildq, codeq, platformfiles as PFS, usedfiles as UF
from embarch_atlas.common import read_json


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


@pytest.fixture
def built(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    t = T.make(tmp_path / "tern")
    subprocess.run(["git", "apply", "-"], cwd=t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    ad = t.fw / "embarch" / "atlas"
    out = build.run_build(ad, t.cfg(), t.fw_commits[2], log=lambda *a: None)
    return t, ad, out


def lookup(ad: Path, out: Path, symbol: str) -> str:
    src = buildq.pinned(SimpleNamespace(atlas=out, dir=ad))
    idx = codeq.for_source(src)
    return codeq.code_answer(idx, symbol) + "\nsrc: " + codeq.src_line(src, idx)


def test_an_older_atlas_prints_the_text_it_was_built_from_and_says_where_it_came_from(built):
    t, ad, out = built
    first = lookup(ad, out, "z_sched_4_5_0")
    assert "z_sched_4_5_0" in first and "git objects" not in first
    (t.zephyr / "kernel" / "sched.c").write_text("int z_sched_4_5_0(void) { return NEW_TEXT; }\n")
    again = lookup(ad, out, "z_sched_4_5_0")
    assert "return 0;" in again and "NEW_TEXT" not in again
    assert "1 platform files read from git objects" in again.splitlines()[-1]


def test_with_the_objects_gone_it_says_not_available_and_never_prints_the_new_text(built):
    t, ad, out = built
    (t.zephyr / "kernel" / "sched.c").write_text("int z_sched_4_5_0(void) { return NEW_TEXT; }\n")
    shutil.rmtree(t.zephyr / ".git")
    text = lookup(ad, out, "z_sched_4_5_0")
    assert "NEW_TEXT" not in text
    assert "not available" in text and f"embarch-atlas platform restore {out.name}" in text


def test_the_devicetree_package_comes_from_the_built_zephyr(built, tmp_path):
    t, ad, out = built
    st = read_json(out / "atlas.json")
    zb = Path(st["build"]["zephyr_base"])
    assert PFS.devicetree_base(ad, out, st, zb) == zb
    lib = zb / PFS.DT_PACKAGE / "edtlib.py"
    lib.write_text("EDTLIB = 'moved on'\n")
    base = PFS.devicetree_base(ad, out, st, zb)
    assert base != zb and (base / PFS.DT_PACKAGE / "edtlib.py").read_text() == "EDTLIB = 'v4.5.0'\n"
    shutil.rmtree(base)
    shutil.rmtree(t.zephyr / ".git")
    with pytest.raises(PFS.NotAvailable, match="platform restore"):
        PFS.devicetree_base(ad, out, st, zb)
