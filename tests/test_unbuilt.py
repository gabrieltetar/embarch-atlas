from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from embarch_atlas import cli

HOOKS = json.loads((Path(__file__).resolve().parents[1] / "plugin" / "hooks" / "hooks.json").read_text())["hooks"]


@pytest.mark.parametrize("argv", [["states"], ["states", "check"], ["relay", "draft"], ["relay", "answer"], ["relay", "rates"], ["label-hook"]])
def test_a_stub_says_it_is_not_built_and_fails_without_blocking(argv, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO('{"hook_event_name": "Stop"}'))
    assert cli.main(argv) == 1      # 2 would block the call or the end of the turn
    out = capsys.readouterr()
    assert "not built yet" in out.err and out.out == ""


def test_the_label_hook_runs_after_an_atlas_call_and_at_the_end_of_a_turn():
    [after], [stop] = HOOKS["PostToolUse"], HOOKS["Stop"]
    assert after["matcher"] == "mcp__embarch-atlas__.*" and "matcher" not in stop
    assert after["hooks"][0]["command"] == stop["hooks"][0]["command"] == "embarch-atlas label-hook"


def test_findings_has_a_file_of_its_own_and_stays_a_lookup():
    from embarch_atlas.serve import findings, lookups
    assert lookups.LOOKUPS["findings"] is findings.findings
    assert findings.findings.__module__ == "embarch_atlas.serve.findings"
