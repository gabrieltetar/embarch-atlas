"""`embarch-atlas mcp`, the command a project's `.mcp.json` holds since atlas 0.x: it serves the six lookups on the project's stores."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import zephyr_states as z
from embarch_atlas import project, states
from embarch_atlas.serve import cache, tools

SRC = Path(__file__).resolve().parents[1] / "src"


def ask(fw: Path, args: list[str], *calls: tuple[str, dict]) -> list[dict]:
    msgs = [("initialize", {}), ("tools/list", {}), *(("tools/call", {"name": n, "arguments": a}) for n, a in calls)]
    text = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p}) + "\n" for i, (m, p) in enumerate(msgs))
    env = {**{k: v for k, v in os.environ.items() if k != cache.ENV}, "PYTHONPATH": str(SRC)}
    r = subprocess.run([sys.executable, "-m", "embarch_atlas.cli", *args], input=text, capture_output=True, text=True, cwd=fw, timeout=120, env=env)
    assert r.returncode == 0, r.stderr
    return [json.loads(x)["result"] for x in r.stdout.splitlines()] + [r.stderr]


def test_the_entry_of_a_projects_mcp_json_serves_the_six_lookups(tmp_path):
    k = z.make(tmp_path)
    ad, fw = k["atlas"], k["fw"]
    project.wire_mcp(fw)
    args = json.loads((fw / ".mcp.json").read_text())["mcpServers"]["embarch-atlas"]["args"]
    assert args[-1] == "mcp"
    _, listed, before, _ = ask(fw, args, ("about", {"thing": "U2"}))
    assert [t["name"] for t in listed["tools"]] == [d["name"] for d in tools.DEFINITIONS]
    assert "no fact store under" in before["content"][0]["text"]
    project.init(fw)
    assert project.NO_ATLAS_HEAD in (ad / project.STORE_MAP).read_text()

    store = states.load(ad, z.bench(k), fw)
    assert states.after_load(ad, store, fw) == "checked"
    text = (ad / project.STORE_MAP).read_text()
    assert text.startswith("# Hardware atlas map:") and project.NO_ATLAS_HEAD not in text
    _, _, after, said = ask(fw, args, ("about", {"thing": "U2"}))
    assert "part:top:U2" in after["content"][0]["text"] and "differs" not in said        # the index the load left is the one served
    assert (ad / "session" / "printed").is_dir()                                         # the label hook's record is written
