from __future__ import annotations

import re
from collections import Counter
from pathlib import PurePosixPath
from typing import Iterable

ATLAS_SERVER = "embarch-atlas"
PDF_TOOLS = re.compile(r"(?<![\w-])(pdftotext|pdftoppm|pdfimages|pdftocairo|mutool|qpdf)(?![\w-])")
READERS = re.compile(r"(?<![\w-])(grep|egrep|fgrep|rg|cat|sed|awk|head|tail|less|more|jq|python3?|cut|sort|uniq|wc|diff|nl)(?![\w-])")
SHELL_LOOKUP = re.compile(r"(?:(?<![\w-])embarch-atlas|embarch_atlas\.cli)(?:\s+--?[\w-]+(?:[ =]\S+)?)*\s+q(?:\s|$)")
KINDS = ("pdf", "netlist", "config", "dts")


def file_kind(path: str) -> str | None:
    p = PurePosixPath(str(path).strip().strip("'\""))
    name = p.name.lower()
    if name.endswith(".pdf"):
        return "pdf"
    if name in ("netlist.json", "bom.json"):
        return "netlist"
    if name == ".config":
        return "config"
    if name == "zephyr.dts":
        return "dts"
    return None


def _shell_kinds(cmd: str) -> set[str]:
    kinds = set()
    if PDF_TOOLS.search(cmd):
        kinds.add("pdf")
    if READERS.search(cmd):
        for tok in re.split(r"[\s;|&<>()=]+", cmd):
            k = file_kind(tok)
            if k and k != "pdf":
                kinds.add(k)
    return kinds


def by_hand(tool: str, inp: dict) -> list[str]:
    inp = inp if isinstance(inp, dict) else {}
    if tool == "Read":
        k = file_kind(inp.get("file_path", ""))
        return [k] if k else []
    if tool == "Grep":
        k = file_kind(inp.get("path", "") or "") or file_kind(inp.get("glob", "") or "")
        return [k] if k and k != "pdf" else []
    if tool == "Bash":
        return sorted(_shell_kinds(str(inp.get("command", ""))))
    return []


def is_lookup(tool: str, inp: dict, server: str = ATLAS_SERVER) -> bool:
    if tool.startswith(f"mcp__{server}__"):
        return True
    if tool == "Bash":
        return bool(SHELL_LOOKUP.search(str((inp or {}).get("command", ""))))
    return False


def lookup_name(tool: str, inp: dict, server: str = ATLAS_SERVER) -> str:
    if tool.startswith(f"mcp__{server}__"):
        return tool[len(f"mcp__{server}__"):]
    m = re.search(r"\bq\s+([\w-]+)", str((inp or {}).get("command", "")))
    return f"q {m.group(1)}" if m else "q"


def tally(calls: Iterable[tuple[str, dict]], server: str = ATLAS_SERVER) -> dict:
    hand, looks = Counter(), Counter()
    for tool, inp in calls:
        if is_lookup(tool, inp, server):
            looks[lookup_name(tool, inp, server)] += 1
            continue
        for k in by_hand(tool, inp):
            hand[k] += 1
    return {"by_hand": hand, "lookups": looks}


def bypass_rate(by_hand_reads: int, lookups: int) -> float | None:
    total = by_hand_reads + lookups
    return None if total == 0 else by_hand_reads / total
