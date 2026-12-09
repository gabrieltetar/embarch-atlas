from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, cli, platform as PF, platformbasis as PB, platformroute as PR, usedfiles as UF, violation
from embarch_atlas.common import read_json


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


def toml(t: T.Tern, ad: Path) -> None:
    ad.mkdir(parents=True, exist_ok=True)
    (ad / "atlas.toml").write_text(f'[project]\nfw = "{t.fw}"\nwest_topdir = "{t.top}"\nwest = "{t.west}"\n\n'
                                   '[[targets]]\nname = "main"\nboard = "tern2_main"\napp = "app"\n', encoding="utf-8")


def amend_with_lock(fw: Path) -> str:
    T.git(fw, "add", "-f", PB.LOCK_FILE)
    T.git(fw, "commit", "-q", "--amend", "--no-edit", env=T.git_env(500))
    return T.git(fw, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def _stubs(monkeypatch, tmp_path):
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    monkeypatch.setattr(PR, "ROUTE_FILE", tmp_path / "no-route.json")


def test_a_written_and_committed_lock_is_the_basis_of_its_commit(tmp_path):
    s = T.make_separate(tmp_path)
    subprocess.run(["git", "apply", "-"], cwd=s.t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    ad = s.t.fw / "embarch" / "atlas"
    toml(s.t, ad)
    assert cli.main(["--atlas-dir", str(ad), "platform", "lock", "--write"]) == 0
    doc = json.loads((s.t.fw / PB.LOCK_FILE).read_text())
    assert doc["locked_from"]["kind"] == "workspace" and doc["locked_from"]["manifest_commit"] == s.m_commits[1]
    head = amend_with_lock(s.t.fw)
    out = build.run_build(ad, s.t.cfg(), head, log=lambda *a: None)
    p = read_json(out / "atlas.json")["platform"]
    assert p["basis"]["kind"] == "lock" and p["build"] == "exact" and p["lock_key"] == doc["lock_key"]


def test_a_lock_the_manifest_moved_past_is_stale(tmp_path):
    t = T.make(tmp_path)
    subprocess.run(["git", "apply", "-"], cwd=t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    ad = t.fw / "embarch" / "atlas"
    toml(t, ad)
    assert cli.main(["--atlas-dir", str(ad), "platform", "lock", "--write"]) == 0
    amend_with_lock(t.fw)
    moved = T.commit(t.fw, T.Clock(), "move the pin", {"west.yml": T.manifest_yml("v4.4.2", t.proto_sha)})
    out = build.run_build(ad, t.cfg(), moved, log=lambda *a: None)
    st = read_json(out / "atlas.json")
    assert st["platform"]["basis"]["kind"] == "commit"
    assert [p["kind"] for p in st["platform"]["problems"]] == ["lock-stale"]
    L = violation.Ledger(set())
    PF.emit(L, st)
    assert "platform-lock-stale" in {r["rule"] for r in L.rows.values()}
