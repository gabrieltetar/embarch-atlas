from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import filesfirst_fixture as kx
import pytest

from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.readers import versions
from embarch_atlas.filesfirst import mapgen, miss, render as rd, session
from embarch_atlas.filesfirst.view import View

GIT = {"GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_NAME": "fixture",
       "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}


def layout(tmp_path: Path, label: str = kx.LABEL) -> tuple[Path, Path]:
    stores = tmp_path / "atlas" / "stores"
    kx.write_store(stores / label, label)
    return stores, kx.write_tree(tmp_path / "repo")


def git_repo(repo: Path) -> str:
    env = {**os.environ, **GIT}
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "fixture"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def test_the_quick_check_agrees_with_the_store_marks_on_a_clean_tree(tmp_path):
    stores, repo = layout(tmp_path)
    store = st.Store.load(stores / kx.LABEL)
    roots = session.roots_for(store, repo, {})
    assert roots["hw"] == repo
    seen = versions(store, roots)
    assert not seen["unseen"]
    assert session.quick_marks(store, seen, []) == st.marks(store, seen["versions"], [], seen["new"])


def test_a_clean_tree_preloads_with_nothing_stale(tmp_path):
    from embarch_atlas.factstore import readers
    plain = readers.file_hash
    stores, repo = layout(tmp_path)
    out = tmp_path / "atlas" / "files"
    result = session.preload(stores, repo, out, None, {})
    assert readers.file_hash is plain
    assert result["stale"] == 0 and result["how"] == "rendered"
    stale = (out / rd.STALE).read_text()
    assert "stale: none" in stale and "freshness unknown: 0 facts" in stale
    assert not (out / f"things/func/{kx.IMAGE}/pump_on.txt").read_text().splitlines()[0].count("STALE")


def test_an_edited_file_marks_its_facts_stale_on_the_first_line_and_in_stale_txt(tmp_path):
    stores, repo = layout(tmp_path)
    (repo / kx.PUMP_C).write_text(kx.PUMP_TEXT + "/* edited */\n")
    out = tmp_path / "atlas" / "files"
    result = session.preload(stores, repo, out, None, {})
    assert result["stale"] > 0
    func = (out / f"things/func/{kx.IMAGE}/pump_on.txt").read_text().splitlines()
    assert func[0] == f"thing symb:{kx.IMAGE}:pump_on | STALE: 3 facts, changed {kx.PUMP_C}"
    assert all(line.endswith(f" | stale({kx.PUMP_C})") for line in func[1:4])
    assert func[-1].endswith("| stale: 3 stale facts here, see STALE.txt")
    stale = (out / rd.STALE).read_text()
    assert f"tree: changed files {kx.PUMP_C}" in stale
    assert f"call:{kx.IMAGE}:pump_on>gpio_pin_set | changed {kx.PUMP_C} | things/func/{kx.IMAGE}/pump_on.txt" in stale
    part = (out / f"things/part/{kx.BOARD}/U1.txt").read_text().splitlines()[0]
    assert "STALE" not in part


def test_a_prerendered_state_is_linked_when_nothing_is_stale(tmp_path):
    stores, repo = layout(tmp_path)
    rendered = tmp_path / "atlas" / "rendered"
    rows = session.prerender(stores, rendered)
    assert [r["label"] for r in rows] == [kx.LABEL]
    out = tmp_path / "atlas" / "files"
    result = session.preload(stores, repo, out, rendered, {})
    assert result["how"] == "pre-rendered"
    assert out.is_symlink() and os.readlink(out) == f"rendered/{kx.LABEL}"
    assert "stale: none" in (out / rd.STALE).read_text()
    (repo / kx.PUMP_C).write_text("edited\n")
    result = session.preload(stores, repo, out, rendered, {})
    assert result["how"] == "rendered" and not out.is_symlink()


def test_the_store_at_head_is_picked_among_several_states(tmp_path):
    stores = tmp_path / "atlas" / "stores"
    repo = kx.write_tree(tmp_path / "repo")
    head = git_repo(repo)
    kx.write_store(stores / "old", "0123456789ab")
    kx.write_store(stores / "now", head[:12])
    picked, info = session.select(stores, repo)
    assert [p.name for p in picked] == ["now"] and info["picked"] == "at HEAD"
    result = session.preload(stores, repo, tmp_path / "atlas" / "files", None, {})
    assert result["label"] == head[:12]


def test_no_store_at_head_keeps_the_hardware_and_says_so(tmp_path):
    stores = tmp_path / "atlas" / "stores"
    repo = kx.write_tree(tmp_path / "repo")
    git_repo(repo)
    kx.write_store(stores / "old", "0123456789ab")
    kx.write_store(stores / "older", "ba9876543210")
    out = tmp_path / "atlas" / "files"
    result = session.preload(stores, repo, out, None, {})
    assert result["state"] == "no store at HEAD"
    assert "no store at" in (out / rd.STALE).read_text()
    assert not list((out / "things").glob("func/*/*.txt"))
    assert (out / f"things/part/{kx.BOARD}/U1.txt").is_file()


def test_one_state_whose_label_git_cannot_resolve_is_served_and_said_so(tmp_path):
    stores = tmp_path / "atlas" / "stores"
    repo = kx.write_tree(tmp_path / "repo")
    head = git_repo(repo)
    kx.write_store(stores / "one", "v9.9.9")
    out = tmp_path / "atlas" / "files"
    result = session.preload(stores, repo, out, None, {})
    assert result["label"] == "v9.9.9" and result["stale"] == 0
    assert f"store: every store holds the one state v9.9.9 and its label could not be resolved to HEAD {head}" in (out / rd.STALE).read_text()


def test_the_firmware_root_is_found_under_the_image_target(tmp_path):
    stores, _ = layout(tmp_path)
    store = st.Store.load(stores / kx.LABEL)
    store.manifest["images"][0]["target"] = "examples/pump/ide"
    repo = tmp_path / "mono"
    kx.write_tree(repo / "examples" / "pump")
    assert session.fw_root(store, repo) == repo / "examples" / "pump"
    assert session.roots_for(store, repo, {"hal": Path("drivers/hal")})["hal"] == repo / "drivers" / "hal"


def test_miss_logs_the_question_and_names_the_nearest_files(tmp_path):
    stores, repo = layout(tmp_path)
    out = tmp_path / "atlas" / "files"
    session.preload(stores, repo, out, None, {})
    log = tmp_path / "atlas" / "misses.jsonl"
    text = miss.answer(out, log, "PUMP_EN pull-down value", "grep PUMP_EN")
    lines = text.splitlines()
    assert lines[0] == "logged: PUMP_EN pull-down value"
    assert lines[2].startswith(f"things/net/{kx.BOARD}/PUMP_EN.txt | net:{kx.BOARD}:PUMP_EN")
    row = json.loads(log.read_text().splitlines()[0])
    assert row["what"] == "PUMP_EN pull-down value" and row["tried"] == "grep PUMP_EN"
    assert row["nearest"][0] == f"things/net/{kx.BOARD}/PUMP_EN.txt"
    none = miss.answer(out, log, "zorblax", "")
    assert "end: not covered: the atlas holds nothing on 'zorblax'" in none
    assert len(log.read_text().splitlines()) == 2


def test_the_miss_server_offers_one_tool(tmp_path):
    pytest.importorskip("mcp")
    server = miss.build_server(tmp_path, tmp_path / "misses.jsonl")
    tools = server._tool_manager.list_tools()
    assert [t.name for t in tools] == ["miss"]
    assert tools[0].description.startswith("Log something you looked for in the atlas files and did not find")


def test_the_map_names_the_folder_boards_chip_and_images(tmp_path):
    stores, _ = layout(tmp_path)
    text = mapgen.map_text(stores)
    assert "`embarch/atlas/files/`" in text
    assert f"boards {kx.BOARD} (rev A)" in text and f"`chip:{kx.CHIP}`" in text and f"images {kx.IMAGE} (zephyr)" in text
    assert kx.LABEL not in text
    assert len(text.encode()) < 2400
