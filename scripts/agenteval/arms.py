from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

BASE_TOOLS = ("Read", "Grep", "Glob", "Bash")
SERVER = "embarch-atlas"
ORGANIZER_TOOLS = ("near", "product", "chain")
RULE_CONFIG_TOOLS = ("violations", "rule", "hardware", "connected")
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
    without: tuple[str, ...] = ()
    prompt_extra: tuple[str, ...] = ()
    preload: bool = False
    hook: bool = False


ARMS = {
    "A": Arm("A", "documents", False),
    "B": Arm("B", "atlas", True, without=ORGANIZER_TOOLS),
    "C": Arm("C", "neighbours", True, requires_tools=ORGANIZER_TOOLS, requires_files=("near.json",)),
    "C2": Arm("C2", "neighbours, named in the prompt", True, requires_tools=ORGANIZER_TOOLS,
               requires_files=("near.json",), prompt_extra=("neighbours.md",)),
    "C3": Arm("C3", "neighbours and the rule and configuration lookups, named in the prompt", True,
               requires_tools=ORGANIZER_TOOLS + RULE_CONFIG_TOOLS, requires_files=("near.json", "violations.json"),
               prompt_extra=("neighbours.md", "rules-configs.md")),
}
ARMS["D"] = Arm("D", "graph: walks inside the lookups, about and trace", True, requires_tools=("about", "trace"), preload=True,
                 hook=True)
TOOLS_CACHE: dict[tuple, tuple[list[str], str | None]] = {}


@dataclass
class Source:
    atlas_dir: Path
    atlas: str
    python: Path
    atlas_src: Path
    skill: Path


HOOK_MATCHER = "Read|Grep|Glob|Bash|mcp__embarch-atlas__.*"


def hook_settings(arm: Arm, src: Source, atlas_path: Path) -> str | None:
    if not (arm.hook and arm.atlas):
        return None
    cmd = (f"env PYTHONPATH={src.atlas_src} {src.python} -m embarch_atlas.steer --atlas-dir {atlas_path}")
    return json.dumps({"hooks": {"PreToolUse": [{"matcher": HOOK_MATCHER, "hooks": [{"type": "command", "command": cmd}]}]}})


def server_tools(src: Source) -> tuple[list[str], str | None]:
    key = (str(src.python), str(src.atlas_src), str(src.atlas_dir), src.atlas)
    if key not in TOOLS_CACHE:
        TOOLS_CACHE[key] = _list_tools(src)
    return TOOLS_CACHE[key]


def _list_tools(src: Source) -> tuple[list[str], str | None]:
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
    if arm.hook and arm.atlas and not (src.atlas_dir / "atlases" / src.atlas / "boundary.json").is_file():
        missing.append(f"atlas {src.atlas} has no boundary.json for the hand-read hook (run `embarch-atlas boundary`)")
    if arm.atlas:
        tools, err = server_tools(src)
        if err:
            missing.append(f"the atlas MCP server could not list its tools: {err}")
        for t in arm.requires_tools:
            if t not in tools and not err:
                missing.append(f"the atlas MCP server from {src.atlas_src} has no `{t}` tool")
    return missing


def left_out(arm: Arm, src: Source) -> list[str]:
    tools, _ = server_tools(src) if arm.without else ([], None)
    return [t for t in arm.without if t in tools]


def expected_tools(arm: Arm) -> tuple[list[str], list[str]]:
    present = [f"mcp__{SERVER}__{t}" for t in arm.requires_tools]
    absent = [f"mcp__{SERVER}__{t}" for t in arm.without]
    return present, absent


def mcp_config(arm: Arm, src: Source, atlas_path: Path) -> str:
    if not arm.atlas:
        return json.dumps({"mcpServers": {}})
    server = {"type": "stdio", "command": str(src.python),
              "args": ["-m", "embarch_atlas.cli", "--atlas-dir", str(atlas_path), "mcp", "--no-live", "--atlas", src.atlas,
                       *[x for t in left_out(arm, src) for x in ("--without", t)]],
              "env": {"PYTHONPATH": str(src.atlas_src)}, "alwaysLoad": True}
    return json.dumps({"mcpServers": {SERVER: server}})


def allowed_tools(arm: Arm) -> list[str]:
    return [*BASE_TOOLS, *([f"mcp__{SERVER}"] if arm.atlas else [])]
