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


def test_the_hand_read_rule_does_nothing_where_there_is_no_atlas(tmp_path):
    ev = {"cwd": str(tmp_path), "hook_event_name": "PreToolUse", "tool_name": "Read", "tool_input": {"file_path": "/etc/hostname"}}
    assert run_rule("atlas-hand-read", ev) is None
