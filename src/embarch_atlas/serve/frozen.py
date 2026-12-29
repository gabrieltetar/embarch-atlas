from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from ..factstore import store as st

DATA = Path(__file__).resolve().parent / "data" / "frozen53.json"
SURFACE = "frozen53"
KINDS = set(st.contract()["kinds"])
BOARD_CHARS = 8


@functools.lru_cache(maxsize=1)
def definitions() -> list[dict]:
    return json.loads(DATA.read_text(encoding="utf-8"))["tools"]


def names() -> list[str]:
    return [t["name"] for t in definitions()]


def board_of(text: str | None, board: str | None) -> tuple[str | None, str]:
    t = str(text or "")
    if t.lower().startswith("hw:"):
        t = t[len("hw:"):]
    head, sep, rest = t.partition(":")
    if sep and rest and head.isalnum() and len(head) <= BOARD_CHARS and head.lower() not in KINDS:
        return board or head.lower(), rest
    return board, t


def via_of(via: str | None) -> str | None:
    v = str(via or "").lower()
    return {"power": "power", "signal": "signal", "net": "signal", "clock": "clock", "interrupt": "irq", "irq": "irq",
            "bus": "bus", "i2c": "bus", "spi": "bus"}.get(v)


def glob_of(pattern: str) -> str:
    p = str(pattern or "")
    return p if any(c in p for c in "*?[") else f"*{p}*"


def register_name(target: str, field: str | None) -> str:
    t = str(target or "")
    head, sep, rest = t.partition(".")
    if sep and head and head[0].islower():
        t = f"{head} {rest}"
    return f"{t}.{field}" if field else t


def connected_args(args: Mapping[str, Any]) -> dict:
    return {"net": args.get("pin_a"), "board": args.get("board")}


ALIASES: dict[str, Callable[[Mapping[str, Any]], tuple[str, dict]]] = {
    "parts": lambda a: ("part", {"refs": a.get("refs"), "board": a.get("board")}),
    "net_trace": lambda a: ("net", dict(zip(("board", "net"), board_of(a.get("net_or_pin"), a.get("board"))))),
    "pin_trace": lambda a: ("pin", {"pin": board_of(a.get("pin_or_net"), a.get("board"))[1]}),
    "net_find": lambda a: ("net", {"net": glob_of(a.get("pattern")), "board": a.get("board")}),
    "find_fact": lambda a: ("doc", {"part": a.get("part"), "query": a.get("query_text"), "kind": a.get("kind")}),
    "schematic_text": lambda a: ("search", {"text": a.get("pattern"), "plane": "board"}),
    "dt_node": lambda a: ("fw", {"name": a.get("node") or "/"}),
    "find_text": lambda a: ("doc", {"part": a.get("doc"), "query": a.get("pattern")}),
    "mismatch_report": lambda a: ("findings", {"scope": a.get("scope")}),
    "part_card": lambda a: ("about", {"thing": a.get("part")}),
    "doc_section": lambda a: ("doc", {"part": a.get("doc"), "query": (f"p{a['page']}" if a.get("page") is not None else a.get("section"))}),
    "code": lambda a: ("code", {"symbol": a.get("symbol")}),
    "group": lambda a: ("about", {"thing": a.get("query_text")}),
    "config": lambda a: ("fw", {"name": a.get("symbols") or a.get("symbol")}),
    "about": lambda a: ("about", {"thing": a.get("thing")}),
    "feature": lambda a: ("search", {"text": a.get("name") or "", "plane": "product"}),
    "violations": lambda a: ("findings", {"scope": a.get("entity") or a.get("rule")}),
    "register": lambda a: ("register", {"name": register_name(a.get("target"), a.get("field"))}),
    "card": lambda a: ("about", {"thing": a.get("address")}),
    "binding": lambda a: ("fw", {"name": a.get("compatible")}),
    "trace": lambda a: ("about", {"thing": a.get("start"), "via": via_of(a.get("via"))}),
    "hardware": lambda a: ("about", {"thing": a.get("ident") or ""}),
    "connected": lambda a: ("net", connected_args(a)),
}

INSTEAD = {
    "doc_toc": "find_fact", "applies": "find_fact", "transitions": "find_fact", "footprint": "code", "stacks": "code", "states": "code",
    "threads": "code", "unit": "code", "shell_commands": "code", "decode": "register", "rc_timing": "parts", "why": "mismatch_report",
    "rule": "violations", "waive": "violations", "map_link": "about", "near": "about", "flight": "about", "chain": "about",
    "story_questions": "about", "story_answer": "about", "activity": "about", "rework": "about", "ontology": "about", "flow": "trace",
    "product": "feature", "platform": "config",
}

OFFSET_KEY = "offset"
RENAME = {"part": "parts", "net": "net_trace", "pin": "pin_trace", "fw": "dt_node", "doc": "find_fact", "search": "schematic_text",
          "findings": "mismatch_report"}


def translate(name: str, args: Mapping[str, Any]) -> tuple[str | None, dict, str | None]:
    if name in ALIASES:
        lookup, mapped = ALIASES[name](args)
        return lookup, {k: v for k, v in mapped.items() if v is not None}, None
    return None, {}, INSTEAD.get(name, "about")
