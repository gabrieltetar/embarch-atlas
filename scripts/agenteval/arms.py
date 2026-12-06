from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

BASE_TOOLS = ("Read", "Grep", "Glob", "Bash")
SERVER = "embarch-atlas"
NEAR_IN_SKILL = re.compile(r"(?<![\w-])near(?![\w-])")
LIST_TOOLS = ("import asyncio, sys\nfrom pathlib import Path\nfrom embarch_atlas.mcp_server import build_server\n"
              "s = build_server(Path(sys.argv[1]), sys.argv[2] or None, live=False)\n"
              "print('\\n'.join(sorted(t.name for t in asyncio.run(s.list_tools()))))\n")


@dataclass(frozen=True)
class Arm:
    name: str
    label: str
    atlas: bool
    requires_tools: tuple[str, ...] = ()
    requires_files: tuple[str, ...] = ()
    requires_skill_word: bool = False


ARMS = {
    "A": Arm("A", "documents", False),
    "B": Arm("B", "atlas", True),
    "C": Arm("C", "neighbours", True, requires_tools=("near",), requires_files=("near.json",), requires_skill_word=True),
}


@dataclass
class Source:
    atlas_dir: Path
    atlas: str
    python: Path
    atlas_src: Path
    skill: Path


def server_tools(src: Source) -> tuple[list[str], str | None]:
    env = {**os.environ, "PYTHONPATH": str(src.atlas_src)}
    try:
        r = subprocess.run([str(src.python), "-c", LIST_TOOLS, str(src.atlas_dir), src.atlas], capture_output=True,
                           text=True, timeout=120, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return [], str(e)
    if r.returncode:
        return [], (r.stderr.strip().splitlines() or ["the server did not start"])[-1][:200]
    return r.stdout.split(), None


def readiness(arm: Arm, src: Source) -> list[str]:
    missing = []
    if arm.atlas:
        if not (src.atlas_dir / "atlases" / src.atlas / "MAP.md").is_file():
            missing.append(f"no MAP.md in atlas {src.atlas}")
        if not src.skill.is_file():
            missing.append(f"no skill text at {src.skill}")
    for f in arm.requires_files:
        if not (src.atlas_dir / "atlases" / src.atlas / f).is_file():
            missing.append(f"atlas {src.atlas} has no {f} (rebuild it with the organizer's join)")
    if arm.requires_tools:
        tools, err = server_tools(src)
        if err:
            missing.append(f"the atlas MCP server could not list its tools: {err}")
        for t in arm.requires_tools:
            if t not in tools:
                missing.append(f"the atlas MCP server from {src.atlas_src} has no `{t}` tool")
    if arm.requires_skill_word and src.skill.is_file() and not NEAR_IN_SKILL.search(src.skill.read_text()):
        missing.append("the atlas-use skill text does not mention `near`")
    return missing


def mcp_config(arm: Arm, src: Source, atlas_path: Path) -> str:
    if not arm.atlas:
        return json.dumps({"mcpServers": {}})
    server = {"type": "stdio", "command": str(src.python),
              "args": ["-m", "embarch_atlas.cli", "--atlas-dir", str(atlas_path), "mcp", "--no-live", "--atlas", src.atlas],
              "env": {"PYTHONPATH": str(src.atlas_src)}, "alwaysLoad": True}
    return json.dumps({"mcpServers": {SERVER: server}})


def allowed_tools(arm: Arm) -> list[str]:
    return [*BASE_TOOLS, *([f"mcp__{SERVER}"] if arm.atlas else [])]
