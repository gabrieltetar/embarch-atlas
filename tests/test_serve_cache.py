from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.factstore import readers
from embarch_atlas.factstore import store as st
from embarch_atlas.serve import cache, server
from embarch_atlas.serve import stores as stores_mod

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "serve"
T6 = FIXTURES / "t6-calls.json"
BYHAND = FIXTURES / "byhand-calls.json"
CODE = ("code", {"symbol": "beacon_start", "image": "img:app"})
R7 = ("about", {"thing": "R7"})
BEACON = "app/src/beacon.c"
STALE = f"stale({BEACON})"
EDITED = "void beacon_start(void) { for (;;); }\n"
SAME_SIZE = "void beacon_stopp(void) {}\n"
ON = "on"


def built(repo: Path, stores: Path, folder: Path) -> dict:
    p = argparse.ArgumentParser()
    cache.add_arguments(p)
    return cache.build(p.parse_args(["--stores", str(stores), "--repo", str(repo), "--out", str(folder)]))


def held(repo: Path, stores: Path, folder: Path, **switches: str) -> server.Server:
    return sc.t6(repo, stores, **{cache.ENV: str(folder)}, **switches)


def text(s: server.Server, call: tuple[str, dict]) -> str:
    out, err = s.call(*call)
    assert not err
    return out


def forbid_rebuilding(monkeypatch) -> None:
    def refuse(*a, **k):
        raise AssertionError("the server rebuilt what the cache holds")
    monkeypatch.setattr(readers, "versions", refuse)
    monkeypatch.setattr(stores_mod, "load_all", refuse)


@pytest.fixture
def lantern(tmp_path):
    repo, stores = sc.make(tmp_path / "lantern")
    built(repo, stores, tmp_path / "held")
    return repo, stores, tmp_path / "held"


def test_round_one_t6_renders_byte_for_byte_with_the_cache_on_and_off(tmp_path, monkeypatch, capsys):
    golden = json.loads(T6.read_text())
    repo, stores = sc.make(tmp_path / "t6")
    built(repo, stores, tmp_path / "held")
    assert sc.before_stops(sc.render(sc.t6(repo, stores))) == golden["replies"]
    forbid_rebuilding(monkeypatch)
    assert sc.before_stops(sc.render(held(repo, stores, tmp_path / "held"))) == golden["replies"]
    assert "index cache" not in capsys.readouterr().err


def test_round_two_byhand_renders_byte_for_byte_with_the_cache_on_and_off(tmp_path, monkeypatch, capsys):
    golden = json.loads(BYHAND.read_text())
    plain = sc.make(tmp_path / "plain")
    kiln = sc.make(tmp_path / "kiln", sc.kiln_facts())
    built(*plain, tmp_path / "held")
    built(*kiln, tmp_path / "held")
    assert sc.before_stops(sc.render(sc.t6(*plain, ATLAS_BYHAND=ON))) == golden["replies"]
    assert sc.before_stops(sc.render(sc.t6(*kiln, ATLAS_BYHAND=ON), sc.KILN_CALLS)) == golden["kiln_replies"]
    forbid_rebuilding(monkeypatch)
    assert sc.before_stops(sc.render(held(*plain, tmp_path / "held", ATLAS_BYHAND=ON))) == golden["replies"]
    assert sc.before_stops(sc.render(held(*kiln, tmp_path / "held", ATLAS_BYHAND=ON), sc.KILN_CALLS)) == golden["kiln_replies"]
    assert "index cache" not in capsys.readouterr().err


def test_without_the_variable_the_server_holds_no_cache(lantern):
    repo, stores, _ = lantern
    s = sc.t6(repo, stores)
    assert s.held is None and s.fresh.held is None
    assert held(repo, stores, Path("/x")).held == Path("/x")


def test_an_unchanged_tree_is_compared_by_stat_alone(lantern, monkeypatch):
    repo, stores, folder = lantern
    hashed = []
    sha = cache.file_sha
    monkeypatch.setattr(cache, "file_sha", lambda p: hashed.append(str(p)) or sha(p))
    assert " | fresh" in text(held(repo, stores, folder), CODE)
    assert not [p for p in hashed if p.startswith(str(repo))]


def test_an_edit_after_the_cache_is_built_is_still_marked_stale(lantern, capsys):
    repo, stores, folder = lantern
    assert " | fresh" in text(held(repo, stores, folder), CODE)
    (repo / BEACON).write_text(EDITED)
    on, off = text(held(repo, stores, folder), CODE), text(sc.t6(repo, stores), CODE)
    assert STALE in on and on == off
    assert f"{BEACON} differs; checking the tree in memory" in capsys.readouterr().err


def test_a_same_size_edit_with_its_old_mtime_is_still_marked_stale(lantern, capsys):
    repo, stores, folder = lantern
    path = repo / BEACON
    was = path.stat()
    assert len(SAME_SIZE) == was.st_size
    path.write_text(SAME_SIZE)
    os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns))
    on, off = text(held(repo, stores, folder), CODE), text(sc.t6(repo, stores), CODE)
    assert STALE in on and on == off
    assert "differs; checking the tree in memory" in capsys.readouterr().err


def test_an_edit_while_the_server_runs_is_marked_stale(lantern):
    repo, stores, folder = lantern
    s = held(repo, stores, folder)
    assert " | fresh" in text(s, CODE)
    (repo / BEACON).write_text(EDITED)
    assert STALE in text(s, CODE)


def test_a_new_file_in_the_tree_sends_the_check_back_to_memory(lantern, capsys):
    repo, stores, folder = lantern
    (repo / "app/src/ember.c").write_text("int ember;\n")
    assert text(held(repo, stores, folder), CODE) == text(sc.t6(repo, stores), CODE)
    assert "app/src/ember.c appeared; checking the tree in memory" in capsys.readouterr().err


def test_an_edit_git_status_does_not_show_is_still_marked_stale(lantern, capsys):
    repo, stores, folder = lantern
    sc.git(repo, "update-index", "--assume-unchanged", BEACON)
    (repo / BEACON).write_text(EDITED)
    assert sc.git(repo, "status", "--porcelain") == ""
    on, off = text(held(repo, stores, folder), CODE), text(sc.t6(repo, stores), CODE)
    assert STALE in on and on == off
    assert f"{BEACON} differs; checking the tree in memory" in capsys.readouterr().err


def test_a_changed_store_is_never_served_from_the_cache(lantern, capsys):
    repo, stores, folder = lantern
    root = stores / fx.STORE_NAME
    s = st.Store.load(root)
    facts = [dict(f, v={**f["v"], "text": "470R 5%"}) if f["a"] == "part:hull:R7" else f for f in s.facts]
    st.write(root, s.manifest, list(s.sources.values()), facts, s.findings, s.cost, s.build)
    on, off = text(held(repo, stores, folder), R7), text(sc.t6(repo, stores), R7)
    assert "470R 5%" in on and on == off
    assert "no view entry" in capsys.readouterr().err


def test_a_store_file_changed_under_an_unchanged_manifest_is_refused_with_the_cache_on_and_off(lantern, capsys):
    repo, stores, folder = lantern
    board = stores / fx.STORE_NAME / "facts" / "board.jsonl"
    board.write_text(board.read_text().replace("330R 1%", "390R 2%"))
    on, off = text(held(repo, stores, folder), R7), text(sc.t6(repo, stores), R7)
    assert on == off and "end: not covered" in on and "390R" not in on and "330R" not in on
    assert "is not served: the manifest's file hashes do not match the files" in capsys.readouterr().err


def test_a_view_built_twice_has_the_same_bytes(tmp_path):
    repo, stores = sc.make(tmp_path / "quay", sc.kiln_facts())
    entries = []
    for seed in ("1", "2"):
        out = tmp_path / f"held-{seed}"
        subprocess.run([sys.executable, "-m", "embarch_atlas.serve.cache", "--stores", str(stores), "--repo", str(repo), "--out", str(out)],
                       check=True, capture_output=True, env={**os.environ, "PYTHONHASHSEED": seed})
        entries.append({p.relative_to(out).as_posix(): p.read_bytes() for p in out.rglob("*") if p.is_file()})
    assert len(entries[0]) == 2 and entries[0] == entries[1]


def test_a_moved_store_folder_is_served_from_the_cache(tmp_path, monkeypatch):
    repo, stores = sc.make(tmp_path / "harbour")
    built(repo, stores, tmp_path / "held")
    before = sc.render(sc.t6(repo, stores))
    moved = tmp_path / "moved-stores"
    stores.rename(moved)
    forbid_rebuilding(monkeypatch)
    after = sc.render(held(repo, moved, tmp_path / "held"))
    assert [r.replace(str(moved), str(stores)) for r in after] == before


def test_the_tracer_keys_a_file_a_listing_and_a_program_outside_the_roots(tmp_path):
    root, far = tmp_path / "root", tmp_path / "far"
    root.mkdir()
    far.mkdir()
    (far / "lens.txt").write_text("amber\n")
    with cache.Tracer([str(root)]) as t:
        (far / "lens.txt").read_text()
        (far / "wick.txt").exists()
        os.listdir(far)
        (root / "inside.txt").exists()
        subprocess.run([sys.executable, "-c", "0"], check=True)
    rec = t.record()
    assert set(rec["paths"]) >= {str(far / "lens.txt"), str(far / "wick.txt")}
    assert str(root / "inside.txt") not in rec["paths"]
    assert str(far) in rec["dirs"]
    assert [sys.executable, None, os.path.normpath(sys.executable)] in [e[:3] for e in rec["exes"]]
    assert cache.outside_difference(rec) is None
    (far / "wick.txt").write_text("")
    assert cache.outside_difference(rec) == f"{far / 'wick.txt'} differs"
    (far / "wick.txt").unlink()
    (far / "lens.txt").write_text("umber\n")
    assert cache.outside_difference(rec) == f"{far / 'lens.txt'} differs"


def test_the_tracer_leaves_os_as_it_was(tmp_path):
    saved = {name: getattr(os, name) for name in cache.STAT_FUNCS}
    with cache.Tracer([str(tmp_path)]):
        assert os.stat is not saved["stat"]
    assert {name: getattr(os, name) for name in cache.STAT_FUNCS} == saved


def test_a_tree_entry_matches_a_copy_with_new_times_by_content_only(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        (d / "deck").mkdir(parents=True)
        (d / "deck" / "rope.c").write_text("int rope;\n")
    was = cache.tree(a, os.path.realpath(a))
    assert cache.tree_difference(str(b), was, cache.tree(b)) is None
    (b / "deck" / "rope.c").write_text("int ripe;\n")
    assert cache.tree_difference(str(b), was, cache.tree(b)) == f"{b / 'deck' / 'rope.c'} differs"


def test_the_build_command_says_a_server_started_now_would_use_its_entries(lantern, capsys):
    repo, stores, folder = lantern
    p = argparse.ArgumentParser()
    cache.add_arguments(p)
    a = p.parse_args(["--stores", str(stores), "--repo", str(repo), "--out", str(folder), "--verify"])
    assert cache.verify(a)["view_hit"] and cache.verify(a)["fresh_hits"] == [True]
    (repo / BEACON).write_text(EDITED)
    assert cache.verify(a)["fresh_hits"] == [False]
