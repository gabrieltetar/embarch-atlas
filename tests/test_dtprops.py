from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, bump, dtprops, platformroute as PR, update, usedfiles as UF, violation
from embarch_atlas.common import read_json


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


@pytest.fixture
def tern(tmp_path, monkeypatch) -> T.Tern:
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    monkeypatch.setattr(PR, "ROUTE_FILE", tmp_path / "no-route.json")
    return T.make(tmp_path / "tern")


def board(t: T.Tern) -> list[Path]:
    return [t.fw / "boards" / "tern" / "tern2_main" / "tern2_main.dts"]


def at(t: T.Tern, tag: str) -> Path:
    T.git(t.zephyr, "checkout", "-q", "--", ".")
    t.checkout(t.zephyr, t.tags[tag])
    return t.zephyr


def test_the_moved_property_is_undeclared_with_where_it_is_now(tern):
    got = dtprops.check(at(tern, "v4.5.0"), board(tern))
    assert got == [{"rule": "dt-property-undeclared", "node": "&adc", "property": "vref-settle-us", "compatible": "tern,saadc",
                    "file": "tern2_main.dts", "now_in": ["child-binding of tern,saadc"]}]
    assert dtprops.sentence(got[0]) == ("&adc sets `vref-settle-us`, which tern,saadc does not declare "
                                        "(now in child-binding of tern,saadc) (tern2_main.dts)")
    assert [f["rule"] for f in dtprops.check(at(tern, "v4.4.2"), board(tern))] == ["dt-property-deprecated"]
    assert dtprops.check(at(tern, "v4.3.0"), board(tern)) == []


def test_a_failed_build_is_explained_by_name_in_the_bump_state(tern):
    subprocess.run(["git", "apply", "-"], cwd=tern.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    tern.stub(fail=True)
    ad = tern.fw / "embarch" / "atlas"
    ad.mkdir(parents=True)
    (ad / "atlas.toml").write_text(f'[project]\nfw = "{tern.fw}"\nwest_topdir = "{tern.top}"\nwest = "{tern.west}"\n\n'
                                   '[[targets]]\nname = "main"\nboard = "tern2_main"\napp = "app"\n', encoding="utf-8")
    assert update.run(ad, "main", tern.fw_commits[2], log=lambda *a: None) == 1
    reason = bump.read_state(ad)["main"]["reason"]
    assert "explained: dt-property-undeclared: &adc sets `vref-settle-us`" in reason and "child-binding" in reason


def test_a_deprecated_property_warns_on_a_build_that_passes(tern):
    at(tern, "v4.4.2")
    subprocess.run(["git", "apply", "-"], cwd=tern.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    tern.checkout(tern.hal, tern.hal_shas[0])
    ad = tern.fw / "embarch" / "atlas"
    out = build.run_build(ad, tern.cfg(), tern.fw_commits[1], log=lambda *a: None)
    st = read_json(out / "atlas.json")
    L = violation.Ledger(set())
    dtprops.emit(L, st, ad)
    (row,) = L.rows.values()
    assert (row["rule"], row["severity"], row["subject"]) == ("dt-property-deprecated", "warning", ["dt:&adc"])
    assert row["values"]["property"] == "vref-settle-us"
