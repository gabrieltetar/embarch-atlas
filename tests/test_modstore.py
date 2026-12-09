from __future__ import annotations

import multiprocessing
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import modstore as MS
from embarch_atlas import treehash as TH

ADC = {"path": "zephyr/local/adc-settle.patch", "data": T.ADC_SETTLE.encode(), "apply": {"command": "git apply", "options": []}}


@pytest.fixture
def tern(tmp_path) -> T.Tern:
    return T.make(tmp_path / "tern")


def clone_of(t: T.Tern, src: Path, dst: Path) -> Path:
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(src), str(dst)], check=True, env=T.git_env())
    return dst


def tree_of(d: Path) -> str:
    flat = {}
    for root, _dirs, files in os.walk(d):
        for name in files:
            f = Path(root) / name
            st = f.lstat()
            data = os.readlink(f).encode() if f.is_symlink() else f.read_bytes()
            flat[f.relative_to(d).as_posix()] = (TH.file_mode(st), TH.blob_id(data))
    return TH.tree_id(flat)


def test_an_entry_is_the_expected_tree_under_the_projects_own_directory_name(tern, tmp_path):
    store = tmp_path / "store"
    before = T.git_listing(tern.zephyr)
    e = MS.materialize(store, "zephyr", "zephyr", tern.zephyr, tern.tags["v4.4.2"], [ADC], scratch=tmp_path)
    assert T.git_listing(tern.zephyr) == before
    exp = TH.expected_state(tern.zephyr, tern.tags["v4.4.2"], [ADC])
    assert e["tree"] == exp["tree"] == tree_of(e["path"]) and e["path"].name == "zephyr"
    assert e["path"] == store / "zephyr" / e["tree"][:12] / "zephyr" and not (e["path"] / ".git").exists()
    assert "\tch += 1;" in (e["path"] / "drivers" / "adc" / "adc_tern.c").read_text()
    assert MS.verify(store, "zephyr", e["tree"]) == []
    h = MS.materialize(store, "hal_tern", "tern", tern.hal, tern.hal_shas[0], [], scratch=tmp_path)
    assert h["path"].name == "tern" and h["tree"] == T.git(tern.hal, "rev-parse", f"{tern.hal_shas[0]}^{{tree}}")
    again = MS.materialize(store, "zephyr", "zephyr", tern.zephyr, tern.tags["v4.4.2"], [ADC], scratch=tmp_path)
    assert again["made"] is False and again["path"] == e["path"]


def _one(args):
    store, clone, sha = args
    e = MS.materialize(Path(store), "zephyr", "zephyr", Path(clone), sha, [ADC])
    return str(e["path"])


def test_two_processes_asked_for_one_entry_leave_one_whole_entry(tern, tmp_path):
    store = tmp_path / "store"
    ctx = multiprocessing.get_context("fork")
    with ctx.Pool(2) as pool:
        paths = pool.map(_one, [(str(store), str(tern.zephyr), tern.tags["v4.4.2"])] * 2)
    assert len(set(paths)) == 1
    tree = Path(paths[0]).parent.name
    assert sorted(p.name for p in (store / "zephyr").iterdir()) == sorted([tree, tree + MS.META])
    assert MS.verify(store, "zephyr", tree) == []


def test_with_the_clone_gone_verify_passes_and_restore_names_the_missing_objects(tern, tmp_path):
    store = tmp_path / "store"
    clone = clone_of(tern, tern.zephyr, tmp_path / "clone")
    e = MS.materialize(store, "zephyr", "zephyr", clone, tern.tags["v4.4.2"], [ADC], scratch=tmp_path)
    shutil.rmtree(clone)
    assert MS.verify(store, "zephyr", e["tree"]) == []
    (e["path"] / "kernel" / "sched.c").write_text("edited\n")
    assert MS.verify(store, "zephyr", e["tree"]) == ["kernel/sched.c: differs from the tree"]
    MS.remove(store, "zephyr", e["tree"])
    assert MS.verify(store, "zephyr", e["tree"]) == [f"zephyr/{e['tree'][:12]}: not on disk"]
    with pytest.raises(MS.StoreError, match=r"objects are in neither the atlas's object store nor a clone given") as err:
        MS.restore(store, "zephyr", e["tree"])
    files = len(TH.pinned_flat(tern.zephyr, tern.tags["v4.4.2"]))
    assert f": {files - 1} objects" in str(err.value) and ".gitignore (" in str(err.value)
    path = MS.restore(store, "zephyr", e["tree"], clone=tern.zephyr)
    assert path == e["path"] and MS.verify(store, "zephyr", e["tree"]) == []
    assert MS.product_store(tern.fw, None).name == "store"
