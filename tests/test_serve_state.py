"""Which store a running server answers from, and what it says when none is usable."""
from __future__ import annotations

import argparse
import json

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.serve import cache, server
from embarch_atlas.serve import stores as stores_mod

ASK = ("fw", {"name": "BEACON_PERIOD_MS"})


@pytest.fixture
def hull(tmp_path):
    return sc.make(tmp_path)


def commit(repo, text: str) -> str:
    (repo / "app/src/beacon.c").write_text(text)
    sc.git(repo, "commit", "-qam", "edit")
    return sc.git(repo, "rev-parse", "HEAD").strip()


def test_a_running_server_answers_for_the_commit_it_is_on_now(hull):
    repo, stores = hull
    s = server.Server(stores, repo)
    assert "end: answered" in s.call(*ASK)[0]
    head = commit(repo, "int other;\n")
    out = s.call(*ASK)[0]
    assert f"end: not covered: no store at {head[:12]}: build " in out and "with the EmbArch build tool to load this state" in out
    hardware = s.call("about", {"thing": "R7"})[0]
    assert "part:hull:R7 | " in hardware and f"state {head[:7]}: no store at this commit" in hardware
    sc.git(repo, "checkout", "-q", "HEAD~1")
    assert "end: answered" in s.call(*ASK)[0]


def test_an_index_is_built_once_for_a_store_however_often_the_tree_is_edited(hull, monkeypatch):
    repo, stores = hull
    s = server.Server(stores, repo)
    s.call(*ASK)
    monkeypatch.setattr(server, "Index", None)
    for n in range(3):
        (repo / "app/src/beacon.c").write_text(f"int edit_{n};\n")
        assert "1 changed: app/src/beacon.c" in s.call("code", {"symbol": "beacon_start"})[0]


def break_facts(stores) -> None:
    board = stores / fx.STORE_NAME / "facts" / "board.jsonl"
    board.write_text(board.read_text().replace("330R 1%", "390R 2%"))


def test_a_store_its_check_refuses_ends_not_covered_with_the_reason(hull):
    repo, stores = hull
    break_facts(stores)
    s = server.Server(stores, repo)
    for tool, args in (("about", {"thing": "R7"}), ASK):
        out, err = s.call(tool, args)
        assert not err and f"end: not covered: the check refuses the store {fx.STORE_NAME}: the manifest's file hashes do not match" in out
        assert "390R" not in out and "330R" not in out and sc.RECORD.search(out.splitlines()[-1])
    logged = [json.loads(x) for x in (stores / server.MISS_LOG).read_text().splitlines()]
    assert "the check refuses" in logged[0]["end"]


def test_with_no_store_the_answer_says_why_the_last_load_failed(hull, tmp_path):
    empty = tmp_path / "bare" / "states"
    empty.mkdir(parents=True)
    s = server.Server(empty, hull[0])
    assert s.call(*ASK)[0].startswith(f"end: not covered: no fact store under {empty} (logged)\n")
    stores_mod.failure_of(empty).write_text(json.dumps({"state": "x", "why": "the build has no ELF"}))
    assert ": the last load failed: the build has no ELF (logged)\n" in s.call(*ASK)[0]


def test_a_server_starts_from_what_a_load_left_beside_the_stores(hull, monkeypatch):
    repo, stores = hull
    monkeypatch.delenv(cache.ENV, raising=False)

    def started() -> server.Server:
        p = argparse.ArgumentParser()
        server.add_arguments(p)
        return server.from_args(p.parse_args(["--stores", str(stores), "--repo", str(repo)]))
    first = started()
    assert first.held is None
    want = first.call(*ASK)[0]
    cache.build(cache.parser().parse_args(["--stores", str(stores), "--repo", str(repo), "--out", str(stores / cache.HELD_DIR)]))
    monkeypatch.setattr(server, "Index", None)
    s = started()
    assert s.held == stores / cache.HELD_DIR and sc.RECORD.sub("", s.call(*ASK)[0]) == sc.RECORD.sub("", want)
