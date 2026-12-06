import argparse
import asyncio

import pytest

pytest.importorskip("mcp")

from embarch_atlas import live, mcp_server
from embarch_atlas.common import write_json

LIVE_TOOLS = {"reg_read", "reg_read_clear", "reg_read_bank", "shell", "shell_run", "core_state", "live_stacks"}


@pytest.fixture()
def core_answers(monkeypatch):
    calls = []

    def fake_call_api(settings, args, timeout):
        calls.append(list(args))
        return {"success": True}

    monkeypatch.setattr(live, "call_api", fake_call_api)
    return calls


def _atlas(tmp_path):
    ad = tmp_path / "fw" / "embarch" / "atlas"
    write_json(ad / "atlases" / "pl1@000000000001" / "atlas.json", {"id": "pl1@000000000001", "commit": "0" * 40})
    return ad


def _names(server):
    return {t.name for t in asyncio.run(server.list_tools())}


def test_no_live_lists_no_live_tool_and_never_asks_core(tmp_path, core_answers):
    args = argparse.Namespace(atlas_dir=str(_atlas(tmp_path)), atlas=None, no_live=True)
    names = _names(mcp_server.server_for(args))
    assert not names & LIVE_TOOLS and "reg_read" not in names
    assert "pin_trace" in names and "why" in names
    assert core_answers == []


def test_without_the_flag_an_answering_core_lists_the_live_tools(tmp_path, core_answers):
    args = argparse.Namespace(atlas_dir=str(_atlas(tmp_path)), atlas=None, no_live=False)
    names = _names(mcp_server.server_for(args))
    assert "reg_read" in names
    assert core_answers == [["status"]]


def test_the_flag_parses_on_the_mcp_verb(tmp_path, core_answers, monkeypatch):
    from embarch_atlas import cli
    seen = []
    monkeypatch.setattr(mcp_server, "_cmd_mcp", lambda args: seen.append(args) or 0)
    assert cli.main(["--atlas-dir", str(_atlas(tmp_path)), "mcp", "--no-live"]) == 0
    assert seen[0].no_live is True and core_answers == []


def test_without_leaves_named_lookups_out_and_refuses_an_unknown_one(tmp_path, core_answers):
    args = argparse.Namespace(atlas_dir=str(_atlas(tmp_path)), atlas=None, no_live=True, without=["near", "chain"])
    names = _names(mcp_server.server_for(args))
    assert "near" not in names and "chain" not in names and "product" in names and "pin_trace" in names
    args.without = ["no_such_lookup"]
    with pytest.raises(SystemExit, match="no_such_lookup"):
        mcp_server.server_for(args)
