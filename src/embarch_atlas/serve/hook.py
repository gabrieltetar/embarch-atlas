from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

STATE = ".hook/denied.json"
MISS_LOG = "misses.jsonl"
TARGETS = (
    ("pdf", re.compile(r"(?i)[^\s'\"]*\.pdf\b"), "a schematic or datasheet PDF: `part`, `net` or `search` for the schematic, `doc` for a datasheet"),
    ("devicetree", re.compile(r"[^\s'\"]*zephyr\.dts\b"), "the compiled devicetree: `fw` with the node, label or property"),
    ("config", re.compile(r"(?:^|[\s'\"/=])\.config\b"), "the resolved configuration: `fw` with the CONFIG_ symbol"),
    ("elf", re.compile(r"(?i)[^\s'\"]*\.(?:elf|axf|out)\b"), "the ELF: `code` with the symbol"),
)


def texts(tool: str, inp: Mapping[str, Any]) -> list[str]:
    if tool == "Bash":
        return [str(inp.get("command") or "")]
    keys = ("file_path", "path", "pattern", "glob") if tool in ("Read", "Grep", "Glob") else ()
    return [str(inp[k]) for k in keys if inp.get(k)]


def target(tool: str, inp: Mapping[str, Any]) -> tuple[str, str, str] | None:
    for text in texts(tool, inp):
        for kind, rx, lookup in TARGETS:
            m = rx.search(text)
            if m:
                if tool == "Grep" and kind != "pdf" and text == str(inp.get("pattern") or ""):
                    continue
                return kind, m.group(0).strip(" '\"=/") or kind, lookup
    return None


def missed(stores: Path, miss_log: str) -> bool:
    p = stores / miss_log
    try:
        return p.is_file() and p.stat().st_size > 0
    except OSError:
        return False


def decide(event: Mapping[str, Any], stores: Path, miss_log: str = MISS_LOG) -> dict | None:
    tool = str(event.get("tool_name") or "")
    if tool.startswith("mcp__"):
        return None
    hit = target(tool, event.get("tool_input") or {})
    if hit is None or missed(stores, miss_log):
        return None
    kind, what, lookup = hit
    state_path = stores / STATE
    try:
        denied = json.loads(state_path.read_text()) if state_path.is_file() else {}
    except (OSError, ValueError):
        denied = {}
    if denied.get(kind):
        return None
    denied[kind] = what
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(denied, sort_keys=True))
    except OSError:
        return None
    reason = (f"{what} is {lookup.split(':', 1)[0]}; the atlas answers it from the fact store with {lookup.split(': ', 1)[1]}. "
              f"Ask the atlas first; the same read is allowed on the next try, and after any lookup that ends `in part` or `not covered`.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m embarch_atlas.serve.hook")
    p.add_argument("--stores", required=True, type=Path)
    p.add_argument("--miss-log", default=MISS_LOG)
    a = p.parse_args(argv)
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return 0
    out = decide(event, a.stores, a.miss_log)
    if out is not None:
        sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
