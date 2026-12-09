from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, cli, platform as PF, update, usedfiles as UF, violation
from embarch_atlas import modstore as MS
from embarch_atlas.common import read_json


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


def apply_in(repo: Path, text: str) -> None:
    subprocess.run(["git", "apply", "-"], cwd=repo, input=text.encode(), check=True, env=T.git_env())


@pytest.fixture
def tern(tmp_path, monkeypatch) -> T.Tern:
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    t = T.make(tmp_path / "tern")
    apply_in(t.zephyr, T.ADC_SETTLE)
    return t


def ad_of(t: T.Tern) -> Path:
    return t.fw / "embarch" / "atlas"


def cfg(t: T.Tern, **platform) -> dict:
    c = t.cfg()
    c["platform"] = {"cache": str(t.root / "cache"), **platform}
    return c


def remote_with_a_new_tag(t: T.Tern) -> tuple[Path, str]:
    remotes = t.root / "remotes"
    bare = remotes / "zephyr"
    subprocess.run(["git", "clone", "-q", "--bare", "--no-hardlinks", str(t.zephyr), str(bare)], check=True, env=T.git_env())
    work = t.root / "remote-work"
    subprocess.run(["git", "clone", "-q", str(bare), str(work)], check=True, env=T.git_env())
    T.git(work, "checkout", "-q", "v4.5.0")
    files = T.zephyr_files("v4.6.0", t.hal_shas[1], t.cmsis_sha)
    sha = T.commit(work, T.Clock(), "release v4.6.0", files)
    T.git(work, "tag", "v4.6.0", env=T.git_env(400))
    T.git(work, "push", "-q", "origin", "v4.6.0")
    manifest = ("manifest:\n  remotes:\n    - name: upstream\n      url-base: file://" + str(remotes) + "\n"
                "  projects:\n    - name: zephyr\n      remote: upstream\n      revision: v4.6.0\n"
                f"    - name: hal_tern\n      path: modules/hal/tern\n      url: https://example.invalid/hal_tern\n"
                f"      revision: {t.hal_shas[1]}\n"
                f"    - name: cmsis_6\n      path: modules/lib/cmsis_6\n      url: https://example.invalid/cmsis_6\n"
                f"      revision: {t.cmsis_sha}\n  self:\n    path: tern-fw\n")
    T.git(t.fw, "checkout", "-q", "main")
    commit = T.commit(t.fw, T.Clock(), "pin v4.6.0", {"west.yml": manifest})
    return bare, commit


def run(t: T.Tern, commit: str, lines: list | None = None, **kw) -> tuple[Path, dict]:
    out = build.run_build(ad_of(t), kw.pop("cfg", None) or cfg(t), commit, log=(lines.append if lines is not None else
                                                                                 lambda *a: None), **kw)
    return out, read_json(out / "atlas.json")


def test_a_revision_no_clone_has_is_fetched_into_the_cache_and_builds_exact(tern):
    _, commit = remote_with_a_new_tag(tern)
    before = T.git_listing(tern.zephyr)
    _, st = run(tern, commit, fetch=True)
    p = st["platform"]
    assert p["build"] == "exact" and p["run"]["route"] == "store" and p["zephyr"]["version"] == "4.6.0"
    (f,) = p["run"]["fetched"]
    assert f["project"] == "zephyr" and f["revision"] == "v4.6.0" and f["into"] == "objects/zephyr.git"
    assert T.git_listing(tern.zephyr) == before
    assert T.git(tern.zephyr, "tag", "-l", "v4.6.0") == ""


def test_with_fetching_off_the_atlas_is_mixed_and_says_the_command(tern):
    _, commit = remote_with_a_new_tag(tern)
    lines: list[str] = []
    _, st = run(tern, commit, lines, fetch=False)
    p = st["platform"]
    z = next(x for x in p["projects"] if x["name"] == "zephyr")
    hint = f"embarch-atlas build main {commit[:12]} --fetch"
    assert p["build"] == "mixed" and z["status"] == "mixed" and hint in z["difference"]["why"]
    assert any(hint in x for x in lines) and p["run"]["fetched"] == []
    L = violation.Ledger(set())
    PF.emit(L, st)
    assert any(hint in r["summary"] for r in L.rows.values())


def test_the_hook_never_fetches(tern, monkeypatch):
    _, commit = remote_with_a_new_tag(tern)
    ad = ad_of(tern)
    ad.mkdir(parents=True, exist_ok=True)
    (ad / "atlas.toml").write_text(f'[project]\nfw = "{tern.fw}"\nwest_topdir = "{tern.top}"\nwest = "{tern.west}"\n\n'
                                   f'[platform]\nfetch = true\ncache = "{tern.root / "cache"}"\n\n'
                                   '[[targets]]\nname = "main"\nboard = "tern2_main"\napp = "app"\n', encoding="utf-8")
    monkeypatch.setattr(update, "_join_and_queue", lambda *a, **k: 0)
    assert update.run(ad, "main", commit, log=lambda *a: None, via="hook") == 0
    p = read_json(ad / "atlases" / f"main@{commit[:12]}" / "atlas.json")["platform"]
    assert p["run"]["fetched"] == [] and p["build"] == "mixed"
    assert update.run(ad, "main", commit, log=lambda *a: None, fetch=True) == 0


def test_four_platforms_built_in_turn_leave_two_and_restore_brings_the_third_back(tern):
    (tern.zephyr / "kernel" / "sched.c").write_text("int stray;\n")
    T.git(tern.fw, "checkout", "-q", "main")
    T.git(tern.fw, "rm", "-q", "-r", "zephyr/patches.yml", "zephyr/patches")
    fourth = T.commit(tern.fw, T.Clock(), "v4.5.0 with no patches")
    commits = tern.fw_commits + [fourth]
    stamps = [run(tern, c)[1] for c in commits]
    assert [s["platform"]["run"]["route"] for s in stamps] == ["store"] * 4
    assert all(s["platform"]["build"] == "exact" for s in stamps)
    store = Path(tern.root / "cache")
    zentries = lambda s: next(b["entry"] for b in s["platform"]["run"]["built"] if b["name"] == "zephyr")
    on_disk = {k for k, v in MS.entries_of(store).items() if v.get("on_disk") and k.startswith("zephyr/")}
    assert on_disk == {zentries(stamps[2]), zentries(stamps[3])}
    gone = {x["entry"] for x in stamps[3]["platform"]["run"]["evicted"]}
    hal_b = next(b["entry"] for b in stamps[1]["platform"]["run"]["built"] if b["name"] == "hal_tern")
    assert gone == {zentries(stamps[1]), hal_b}
    third = stamps[1]
    assert not (ad_of(tern) / third["build"]["dir"]).exists()
    project, tree12 = zentries(third).split("/")
    meta = MS.read_meta(store, project, tree12)
    assert meta is not None and MS.verify(store, project, meta["tree"]) == [f"{zentries(third)}: not on disk"]
    (ad_of(tern) / "atlas.toml").write_text(
        f'[project]\nfw = "{tern.fw}"\nwest_topdir = "{tern.top}"\nwest = "{tern.west}"\n\n[platform]\n'
        f'cache = "{store}"\n\n[[targets]]\nname = "main"\nboard = "tern2_main"\napp = "app"\n', encoding="utf-8")
    assert cli.main(["--atlas-dir", str(ad_of(tern)), "platform", "restore", third["id"]]) == 0
    assert MS.verify(store, project, meta["tree"]) == []
    path = MS.restore(store, project, tree12)
    z = next(x for x in third["platform"]["projects"] if x["name"] == "zephyr")
    assert meta["tree"] == z["expect_tree"] == z["built"]["tree"] and path.name == "zephyr"


def test_a_missing_sdk_is_named_and_a_matching_one_is_used(tern, tmp_path):
    roots = tmp_path / "sdks"
    (roots / "zephyr-sdk-1.0.0").mkdir(parents=True)
    tern.stub(fail=True)
    with pytest.raises(build.BuildError, match="platform-toolchain-missing: .*wants Zephyr SDK 0.17.4"):
        run(tern, tern.fw_commits[0], cfg=cfg(tern, sdk_roots=[str(roots)]))
    (roots / "zephyr-sdk-0.17.4").mkdir()
    with pytest.raises(build.BuildError, match="west build failed"):
        run(tern, tern.fw_commits[0], cfg=cfg(tern, sdk_roots=[str(roots)]), force=True)
    assert tern.calls()[-1]["env"]["ZEPHYR_SDK_INSTALL_DIR"].endswith("zephyr-sdk-0.17.4")
