from __future__ import annotations

import json
from pathlib import Path

from embarch_atlas import cli
from embarch_atlas.unbuilt import verb

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "plugin" / "hooks" / "hooks.json").read_text())["hooks"]


def test_a_stub_says_it_is_not_built_and_fails_without_blocking(capsys, monkeypatch):
    monkeypatch.setattr("embarch_atlas.relay.cmd_relay", verb("relay", "P0"))
    assert cli.main(["relay", "open"]) == 1      # 2 would block the call or the end of the turn
    out = capsys.readouterr()
    assert "not built yet" in out.err and out.out == ""


def test_the_label_hook_runs_after_an_atlas_call_and_at_the_end_of_a_turn():
    [after], [stop] = HOOKS["PostToolUse"], HOOKS["Stop"]
    assert after["matcher"] == "mcp__embarch-atlas__.*" and "matcher" not in stop
    assert after["hooks"][0]["command"] == stop["hooks"][0]["command"] == "embarch-atlas label-hook || true"     # 0.x has no such verb


def test_findings_has_a_file_of_its_own_and_stays_a_lookup():
    from embarch_atlas.serve import findings, lookups
    assert lookups.LOOKUPS["findings"] is findings.findings
    assert findings.findings.__module__ == "embarch_atlas.serve.findings"
