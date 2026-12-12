import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import steer

REPO = Path(__file__).resolve().parents[1]
RULES = REPO / "hooks" / "rules"


def rule(name: str) -> dict:
    text = (RULES / f"{name}.md").read_text()
    front = text.split("---", 2)[1]
    out = {}
    for line in front.strip().splitlines():
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip()
    out["message"] = text.split("---", 2)[2]
    return out


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.fixture()
def lumen(built, tmp_path):
    root = tmp_path / "copy"
    shutil.copytree(built["root"], root, symlinks=True)
    fw = root / "ws" / "lumen-fw"
    ad = fw / "embarch" / "atlas"
    toml = ad / "atlas.toml"
    toml.write_text(toml.read_text().replace(str(built["root"]), str(root)))
    steer.write_boundary(ad, ad / "atlases" / built["atlas"], fw)
    return {"fw": fw, "ad": ad}


def run_rule(name: str, event: dict) -> dict | None:
    r = rule(name)
    module = r["command"].split(" -m ", 1)[1].split()[0]
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"))
    out = subprocess.run([sys.executable, "-m", module], input=json.dumps(event), capture_output=True, text=True,
                         env=env, check=True, timeout=60).stdout
    return json.loads(out) if out.strip() else None


def test_the_hand_read_rule_is_a_command_rule_hookify_never_matches():
    r = rule("atlas-hand-read")
    assert r["action"] == "command" and r["event"] == "all" and "pattern" not in r and "conditions" not in r
    assert r["command"].endswith("-m embarch_atlas.steer") and "$HOME/" in r["command"] and '"' not in r["command"]
    tools = re.compile(r["tools"])
    for name in ("Read", "Grep", "Glob", "Bash", "Edit", "NotebookEdit", "mcp__embarch-atlas__dt_node"):
        assert tools.fullmatch(name), name
    for name in ("WebFetch", "mcp__embarch-api__build", "Task"):
        assert not tools.fullmatch(name), name


def test_the_hand_read_rule_denies_a_habit_read_once_and_labels_the_rest(lumen):
    ev = {"session_id": "r1", "cwd": str(lumen["fw"]), "hook_event_name": "PreToolUse", "tool_name": "Read",
          "tool_input": {"file_path": str(lumen["fw"] / "app/prj.conf")}}
    d = run_rule("atlas-hand-read", ev)["hookSpecificOutput"]
    assert d["permissionDecision"] == "deny" and "`config CONFIG_" in d["permissionDecisionReason"]
    assert run_rule("atlas-hand-read", ev) is None
    edit = dict(ev, tool_name="Edit", tool_input={"file_path": str(lumen["fw"] / "app/boards/lumen.overlay"),
                                                  "old_string": "a", "new_string": "b"})
    assert run_rule("atlas-hand-read", edit) is None
    assert run_rule("atlas-hand-read", dict(ev, tool_input={"file_path": str(lumen["fw"] / "app/boards/lumen.overlay")})) is None
    rows = [json.loads(x) for x in (lumen["ad"] / "usage.jsonl").read_text().splitlines()]
    assert [r["label"] for r in rows] == ["habit", "habit, repeated", "edited"]


def denies(name: str, command: str) -> bool:
    return bool(re.compile(rule(name)["pattern"], re.IGNORECASE).search(command))


CASES = json.loads((REPO / "hooks" / "rules-tests" / "block-hand-firmware-build-cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["command"][:40] for c in CASES])
def test_the_build_redirect_catches_hand_builds_and_lets_host_runs_through(case):
    assert denies("block-hand-firmware-build", case["command"]) == (case["expect"] == "block"), case["command"]


def test_the_build_redirect_cases_cover_both_sides_and_the_marked_repeat():
    expects = {c["expect"] for c in CASES}
    assert expects == {"block", "allow"} and any("EMBARCH_HAND_BUILD=1" in c["command"] for c in CASES if c["expect"] == "allow")
    assert any("twister" in c["command"] for c in CASES if c["expect"] == "allow")
    assert any("native_sim" in c["command"] for c in CASES if c["expect"] == "allow")


def test_the_build_redirect_names_the_tool_to_use_and_how_to_repeat():
    r = rule("block-hand-firmware-build")
    assert r["action"] == "block" and r["event"] == "bash" and r["enabled"] == "true"
    assert "`build`" in r["message"] and "`build_and_flash`" in r["message"] and "EMBARCH_HAND_BUILD=1" in r["message"]
    assert "twister" in r["message"]


def test_the_build_redirect_is_matched_by_hookify_when_it_is_installed():
    roots = sorted(Path.home().glob(".claude*/plugins/cache/claude-plugins-official/hookify/*/core/rule_engine.py"))
    if not roots:
        pytest.skip("hookify is not installed here")
    sys.path.insert(0, str(roots[-1].parents[1]))
    try:
        from core.config_loader import load_rule_file
        from core.rule_engine import RuleEngine
    finally:
        sys.path.pop(0)
    r = load_rule_file(str(RULES / "block-hand-firmware-build.md"))
    for case in CASES:
        ev = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": case["command"]}}
        out = RuleEngine().evaluate_rules([r], ev)
        blocked = (out.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"
        assert blocked == (case["expect"] == "block"), case["command"]
    hand = load_rule_file(str(RULES / "atlas-hand-read.md"))
    ev = {"hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/x/app.overlay"}}
    assert RuleEngine().evaluate_rules([hand], ev) == {}


def test_the_hand_read_rule_does_nothing_where_there_is_no_atlas(tmp_path):
    ev = {"cwd": str(tmp_path), "hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/etc/hostname"}}
    assert run_rule("atlas-hand-read", ev) is None
