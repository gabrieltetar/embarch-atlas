from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, cli, platformbasis as PB, usedfiles as UF
from embarch_atlas.common import read_json, write_json


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


def apply_in(repo: Path, text: str) -> None:
    subprocess.run(["git", "apply", "-"], cwd=repo, input=text.encode(), check=True, env=T.git_env())


@pytest.fixture
def sep(tmp_path, monkeypatch) -> T.Separate:
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    s = T.make_separate(tmp_path)
    apply_in(s.t.zephyr, T.ADC_SETTLE)
    return s


def ad_of(s: T.Separate) -> Path:
    return s.t.fw / "embarch" / "atlas"


def built(s: T.Separate, commit: str) -> dict:
    out = build.run_build(ad_of(s), s.t.cfg(), commit, force=True, log=lambda *a: None)
    return read_json(out / "atlas.json")["platform"]


def on_v442(s: T.Separate) -> None:
    T.git(s.t.zephyr, "checkout", "-q", "--", ".")
    s.t.checkout(s.t.zephyr, s.t.tags["v4.4.2"])
    apply_in(s.t.zephyr, T.ADC_SETTLE)
    s.t.checkout(s.t.hal, s.t.hal_shas[0])


def rewrite_and_prune(repo: Path, old: list[str]) -> None:
    n1 = T.git(repo, "commit-tree", f"{old[0]}^{{tree}}", "-m", "rewritten one", env=T.git_env(300))
    n2 = T.git(repo, "commit-tree", f"{old[1]}^{{tree}}", "-p", n1, "-m", "rewritten two", env=T.git_env(301))
    T.git(repo, "update-ref", "refs/heads/main", n2)
    T.git(repo, "reset", "-q", "--hard", n2)
    T.git(repo, "reflog", "expire", "--expire=now", "--all")
    T.git(repo, "gc", "-q", "--prune=now")
    r = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", old[0]], capture_output=True)
    assert r.returncode != 0


def test_head_is_built_on_the_manifest_checkout_and_recorded(sep):
    p = built(sep, sep.f_commits[1])
    b = p["basis"]
    assert b["kind"] == "workspace" and b["manifest_commit"] == sep.m_commits[1] and b["checkout"] == "tern-manifest"
    assert b["dirty"] == [] and b["file"] == "west.yml" and len(b["manifest_sha256"]) == 64
    assert p["build"] == "exact" and "tern-fw" not in {x["name"] for x in p["projects"]}
    rows = PB.ledger(ad_of(sep))
    assert [(r["fw_commit"], r["basis"], r["manifest_commit"]) for r in rows] == [
        (sep.f_commits[1], "workspace", sep.m_commits[1])]
    assert PB.kept_patch(ad_of(sep), T.west_sha256(T.ADC_SETTLE)) == T.ADC_SETTLE.encode()


def test_a_dirty_manifest_checkout_is_named_in_the_stamp(sep):
    (sep.manifest / "west.yml").write_text((sep.manifest / "west.yml").read_text() + "\n")
    b = built(sep, sep.f_commits[1])["basis"]
    assert b["kind"] == "workspace" and b["dirty"] == ["west.yml"]


def test_by_date_is_proposed_and_never_exact(sep):
    on_v442(sep)
    p = built(sep, sep.f_commits[0])
    assert p["basis"]["kind"] == "by-date" and p["basis"]["manifest_commit"] == sep.m_commits[0]
    assert all(x["status"] == "exact" for x in p["projects"] if x.get("used"))
    assert p["build"] == "unverified"


def test_a_declaration_wins_and_survives_a_rewritten_manifest_history(sep):
    on_v442(sep)
    ad = ad_of(sep)
    assert cli.main(["--atlas-dir", str(ad), "platform", "declare", sep.f_commits[0], "--manifest", sep.m_commits[0]]) == 0
    p = built(sep, sep.f_commits[0])
    assert p["basis"]["kind"] == "declared" and p["build"] == "exact"
    rewrite_and_prune(sep.manifest, sep.m_commits)
    p = built(sep, sep.f_commits[0])
    z = next(x for x in p["projects"] if x["name"] == "zephyr")
    assert p["basis"]["kind"] == "declared" and p["basis"]["manifest_commit"] == sep.m_commits[0]
    assert p["build"] == "exact" and [x["state"] for x in z["patches"]] == ["applied"]
    (ad / PB.DECLARED).unlink()
    p = built(sep, sep.f_commits[0])
    assert p["basis"]["kind"] == "recorded" and p["basis"]["recorded_as"] == "declared" and p["build"] == "exact"


def test_a_row_back_filled_from_an_old_stamp_reads_unverified(sep):
    on_v442(sep)
    ad = ad_of(sep)
    west = [{"name": "zephyr", "path": "zephyr", "revision": "v4.4.2", "sha": "x", "head": sep.t.tags["v4.4.2"]},
            {"name": "hal_tern", "path": "modules/hal/tern", "revision": "h", "sha": "x", "head": sep.t.hal_shas[0]},
            {"name": "tern-fw", "path": "tern-fw", "revision": "main", "sha": None, "head": sep.f_commits[0],
             "atlas_commit": True}]
    write_json(ad / "atlases" / f"old@{sep.f_commits[0][:12]}" / "atlas.json",
               {"id": f"old@{sep.f_commits[0][:12]}", "target": "old", "commit": sep.f_commits[0], "west": west})
    p = built(sep, sep.f_commits[0])
    assert p["basis"]["kind"] == "recorded-partial" and p["build"] == "unverified"
    rows = [json.loads(x) for x in (ad / PB.LEDGER).read_text().splitlines()]
    assert rows[0]["basis"] == "recorded-partial" and rows[0]["lock"]["projects"][0]["sha"] in sep.t.hal_shas + list(sep.t.tags.values())


def test_declare_refuses_a_commit_the_firmware_repo_lacks(sep):
    with pytest.raises(ValueError, match="not a commit"):
        PB.declare(ad_of(sep), sep.t.fw, "0" * 40, sep.m_commits[0])
    assert PB.in_range(sep.t.fw, sep.f_commits[0], f"{sep.f_commits[0]}^..{sep.f_commits[1]}")
    assert not PB.in_range(sep.t.fw, sep.f_commits[0], f"{sep.f_commits[0]}..{sep.f_commits[1]}")
