from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, bump, platform as PF, update, usedfiles as UF
from embarch_atlas.common import read_json
from embarch_atlas.dt import rel_bases
from embarch_atlas.kconfig import _rel


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


def apply_in(repo: Path, text: str) -> None:
    subprocess.run(["git", "apply", "-"], cwd=repo, input=text.encode(), check=True, env=T.git_env())


@pytest.fixture
def tern(tmp_path, monkeypatch) -> T.Tern:
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    monkeypatch.setenv("EMBARCH_ATLAS_CACHE", str(tmp_path / "cache"))
    t = T.make(tmp_path / "tern")
    apply_in(t.zephyr, T.ADC_SETTLE)
    return t


def ad_of(t: T.Tern) -> Path:
    return t.fw / "embarch" / "atlas"


def built(t: T.Tern, i: int, **kw) -> tuple[Path, dict]:
    out = build.run_build(ad_of(t), t.cfg(), t.fw_commits[i], log=lambda *a: None, **kw)
    return out, read_json(out / "atlas.json")


def code_addresses(out: Path, st: dict, ad: Path) -> list[str]:
    bases = rel_bases(st, ad)
    tus = json.loads((out / "build" / "compile_commands.json").read_text())
    return sorted(_rel(e["file"], "/", bases) for e in tus)


def test_an_old_commit_builds_exact_from_the_store_without_touching_the_clones(tern):
    before = {r: T.git_listing(r) for r in (tern.zephyr, tern.hal)}
    out, st = built(tern, 1)
    p = st["platform"]
    assert p["build"] == "exact" and p["run"]["route"] == "store" and p["run"]["manifest"] == "differs"
    froms = {b["name"]: b for b in p["run"]["built"]}
    assert froms["zephyr"]["from"] == "store" and froms["hal_tern"]["from"] == "store"
    assert froms["cmsis_6"]["from"] == "workspace"
    z = next(x for x in p["projects"] if x["name"] == "zephyr")
    assert z["status"] == "exact" and z["built"]["tree"] == z["expect_tree"]
    assert {r: T.git_listing(r) for r in (tern.zephyr, tern.hal)} == before
    call = tern.calls()[-1]
    entry = Path(st["build"]["zephyr_base"])
    assert call["argv"][:2] == ["-z", str(entry)] and entry.name == "zephyr" and call["cwd"] == str(tern.top)
    assert any(a.startswith("-DBUILD_VERSION=") for a in call["argv"])
    assert any(Path(m).name == "tern" and "store" in m for m in st["build"]["zephyr_modules"])
    assert (entry / "drivers" / "adc" / "adc_tern.c").read_text().count("ch += 1") == 1
    assert PF.parse_version((entry / "VERSION").read_text()) == "4.4.2" == p["zephyr"]["version"]


def test_a_stub_that_ignores_z_is_refused_and_the_reason_is_recorded(tern):
    tern.stub(ignore_z=True)
    ad = ad_of(tern)
    with pytest.raises(build.BuildError, match="built the wrong Zephyr"):
        built(tern, 1)
    assert not (ad / "atlases" / f"main@{tern.fw_commits[1][:12]}" / "atlas.json").exists()
    (ad / "atlas.toml").write_text(f'[project]\nfw = "{tern.fw}"\nwest_topdir = "{tern.top}"\nwest = "{tern.west}"\n\n'
                                   '[[targets]]\nname = "main"\nboard = "tern2_main"\napp = "app"\n', encoding="utf-8")
    assert update.run(ad, "main", tern.fw_commits[1], log=lambda *a: None) == 1
    st = bump.read_state(ad)["main"]
    assert st["result"] == "failed" and "built the wrong Zephyr" in st["reason"]


def test_one_commit_built_in_place_and_from_the_store_gives_one_stable_stamp_and_one_set_of_addresses(tern):
    T.git(tern.zephyr, "checkout", "-q", "--", ".")
    tern.checkout(tern.zephyr, tern.tags["v4.4.2"])
    apply_in(tern.zephyr, T.ADC_SETTLE)
    tern.checkout(tern.hal, tern.hal_shas[0])
    out1, first = built(tern, 1)
    assert first["platform"]["run"]["route"] == "in-place" and first["platform"]["build"] == "exact"
    codes1 = code_addresses(out1, first, ad_of(tern))
    T.git(tern.zephyr, "checkout", "-q", "--", ".")
    tern.checkout(tern.zephyr, tern.tags["v4.5.0"])
    tern.checkout(tern.hal, tern.hal_shas[1])
    out2, second = built(tern, 1, force=True)
    assert second["platform"]["run"]["route"] == "store"
    assert PF.stable(first["platform"]) == PF.stable(second["platform"])
    assert code_addresses(out2, second, ad_of(tern)) == codes1
    assert "zephyr:kernel/sched.c" in codes1 and "tern:src/hal_adc.c" in codes1


def test_with_no_recorded_route_the_build_stays_in_place_and_mixed(tern, monkeypatch, tmp_path):
    from embarch_atlas import platformroute as PR
    monkeypatch.setattr(PR, "ROUTE_FILE", tmp_path / "no-route.json")
    lines: list[str] = []
    out = build.run_build(ad_of(tern), tern.cfg(), tern.fw_commits[1], log=lines.append)
    p = read_json(out / "atlas.json")["platform"]
    assert p["run"]["route"] == "in-place" and p["build"] == "mixed"
    assert any("no recorded build route" in x for x in lines)
