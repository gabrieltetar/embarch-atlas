from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import treehash as TH

OLD = 1_600_000_000


def clone(t: T.Tern, dst: Path, rev: str) -> Path:
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(t.zephyr), str(dst)], check=True, env=T.git_env())
    T.git(dst, "checkout", "-q", "--detach", rev)
    return dst


def git_apply(repo: Path, text: str) -> None:
    subprocess.run(["git", "apply", "-"], cwd=repo, input=text.encode(), check=True, env=T.git_env())


def patch(path: str, text: str) -> dict:
    return {"path": path, "data": text.encode(), "apply": {"command": "git apply", "options": []}}


def age(repo: Path) -> None:
    for p in (repo / ".git").rglob("*"):
        if p.is_file() and not p.is_symlink():
            os.utime(p, (OLD, OLD))


def reference_tree(repo: Path, tmp: Path) -> str:
    copy = tmp / f"ref-{repo.name}"
    shutil.copytree(repo, copy, symlinks=True)
    T.git(copy, "add", "-A")
    return T.git(copy, "write-tree")


ADC = "zephyr/local/adc-settle.patch"
UART = "zephyr/upstream/uart-fix.patch"


@pytest.fixture(scope="module")
def tern(tmp_path_factory) -> T.Tern:
    return T.make(tmp_path_factory.mktemp("tern"))


def run(repo: Path, sha: str, patches: list[dict], tmp: Path) -> tuple[dict, dict, dict]:
    age(repo)
    before = T.git_listing(repo)
    exp = TH.expected_state(repo, sha, patches, scratch_root=tmp)
    ws = TH.workspace_state(repo)
    v = TH.verdict(exp, ws, sha, {q for p in patches for q in TH.touched_paths(p["data"], [])})
    assert T.git_listing(repo) == before
    return exp, ws, v


def test_patch_applied_is_exact_and_matches_git(tern, tmp_path):
    sha = tern.tags["v4.4.2"]
    repo = clone(tern, tmp_path / "patched", sha)
    git_apply(repo, T.ADC_SETTLE)
    exp, ws, v = run(repo, sha, [patch(ADC, T.ADC_SETTLE)], tmp_path)
    assert v == {"status": "exact", "kind": None, "paths": []}
    assert exp["applied"] == [ADC] and exp["carried"] == [] and exp["tree"] != exp["pristine_tree"]
    assert ws["tree"] == reference_tree(repo, tmp_path) == exp["tree"]
    assert exp["pristine_tree"] == T.git(repo, "rev-parse", f"{sha}^{{tree}}")


def test_a_stray_edit_is_named(tern, tmp_path):
    sha = tern.tags["v4.4.2"]
    repo = clone(tern, tmp_path / "stray", sha)
    git_apply(repo, T.ADC_SETTLE)
    (repo / "kernel" / "sched.c").write_text("int edited;\n")
    _, ws, v = run(repo, sha, [patch(ADC, T.ADC_SETTLE)], tmp_path)
    assert v["status"] == "differs" and v["kind"] == "stray edit" and v["paths"] == ["kernel/sched.c"]
    assert ws["edited"] == ["drivers/adc/adc_tern.c", "kernel/sched.c"]


def test_an_untracked_file_is_named(tern, tmp_path):
    sha = tern.tags["v4.4.2"]
    repo = clone(tern, tmp_path / "untracked", sha)
    git_apply(repo, T.ADC_SETTLE)
    (repo / "drivers" / "adc" / "new.c").write_text("int new;\n")
    (repo / "build").mkdir()
    (repo / "build" / "ignored.o").write_text("x")
    _, ws, v = run(repo, sha, [patch(ADC, T.ADC_SETTLE)], tmp_path)
    assert v["kind"] == "stray edit" and v["paths"] == ["drivers/adc/new.c"]
    assert ws["untracked"] == ["drivers/adc/new.c"] and ws["tree"] == reference_tree(repo, tmp_path)


def test_a_tracked_file_matching_gitignore_stays_in_both_trees(tern, tmp_path):
    sha = tern.tags["v4.3.0"]
    repo = clone(tern, tmp_path / "ignored", sha)
    exp, ws, v = run(repo, sha, [], tmp_path)
    assert v["status"] == "exact"
    assert "subsys/logging/Kconfig.swo" in ws["flat"] and "subsys/logging/Kconfig.swo" in exp["flat"]
    assert ws["tree"] == T.git(repo, "rev-parse", f"{sha}^{{tree}}") == reference_tree(repo, tmp_path)


def test_a_backport_the_base_already_carries_is_skipped_as_west_skips_it(tern, tmp_path):
    repo = clone(tern, tmp_path / "carried", tern.tags["v4.4.2"])
    git_apply(repo, T.UART_FIX)
    T.git(repo, "commit", "-q", "-am", "upstream carries the fix", env=T.git_env(99))
    sha = T.git(repo, "rev-parse", "HEAD")
    git_apply(repo, T.ADC_SETTLE)
    exp, _, v = run(repo, sha, [patch(UART, T.UART_FIX), patch(ADC, T.ADC_SETTLE)], tmp_path)
    assert exp["carried"] == [UART] and exp["applied"] == [ADC] and exp["failed"] is None
    assert v["status"] == "exact"


def test_a_clone_holding_the_patched_blob_loose_and_packed_is_not_written(tern, tmp_path):
    sha = tern.tags["v4.4.2"]
    repo = clone(tern, tmp_path / "packed", sha)
    git_apply(repo, T.ADC_SETTLE)
    oid = T.git(repo, "hash-object", "-w", "drivers/adc/adc_tern.c")
    loose = repo / ".git" / "objects" / oid[:2] / oid[2:]
    kept = tmp_path / "loose-copy"
    shutil.copy2(loose, kept)
    T.git(repo, "stash", "-q")
    T.git(repo, "checkout", "-q", "-b", "holder")
    git_apply(repo, T.ADC_SETTLE)
    T.git(repo, "commit", "-q", "-am", "holds the patched blob", env=T.git_env(98))
    T.git(repo, "repack", "-q", "-a", "-d")
    loose.parent.mkdir(exist_ok=True)
    shutil.copy2(kept, loose)
    T.git(repo, "checkout", "-q", "--detach", sha)
    T.git(repo, "stash", "pop", "-q")
    assert loose.is_file() and list((repo / ".git" / "objects" / "pack").glob("*.pack"))
    exp, ws, v = run(repo, sha, [patch(ADC, T.ADC_SETTLE)], tmp_path)
    assert v["status"] == "exact" and ws["flat"]["drivers/adc/adc_tern.c"][1] == oid


def test_a_patch_that_does_not_apply_fails_by_name(tern, tmp_path):
    sha = tern.tags["v4.5.0"]
    repo = clone(tern, tmp_path / "fails", sha)
    exp, _, v = run(repo, sha, [patch(UART, T.UART_FIX)], tmp_path)
    assert exp["failed"]["patch"] == UART and exp["tree"] is None
    assert v["status"] == "unverified" and UART in v["why"]


def test_a_revision_difference_is_named(tern, tmp_path):
    repo = clone(tern, tmp_path / "ahead", tern.tags["v4.5.0"])
    _, _, v = run(repo, tern.tags["v4.4.2"], [], tmp_path)
    assert v["status"] == "differs" and v["kind"] == "revision"


def test_patches_not_applied_is_a_patch_set_difference(tern, tmp_path):
    sha = tern.tags["v4.4.2"]
    repo = clone(tern, tmp_path / "bare", sha)
    _, _, v = run(repo, sha, [patch(ADC, T.ADC_SETTLE)], tmp_path)
    assert v["kind"] == "patch set" and v["paths"] == ["drivers/adc/adc_tern.c"]


def test_touched_paths_honour_strip_and_directory():
    text = T.ADC_SETTLE.encode()
    assert TH.touched_paths(text, []) == ["drivers/adc/adc_tern.c"]
    assert TH.touched_paths(text, ["-p2"]) == ["adc/adc_tern.c"]
    assert TH.touched_paths(text, ["--directory=sub"]) == ["sub/drivers/adc/adc_tern.c"]
    assert TH.apply_options({"options": ["-p2", "--3way", "--whitespace=fix"]}) == ["-p2", "--whitespace=fix"]
