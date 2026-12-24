from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from . import render
from .fresh import mark_text

ANSWERED = "answered"
IN_PART = "in part"
NOT_COVERED = "not covered"
SEP = " | "
CALL = re.compile(r"^(\w+)\((.*)\)$")
QUOTED = re.compile(r'"[^"]*"')
FALLBACK_TOOL = "about"
ROLE_WIDTH = 8


@dataclass
class Answer:
    tool: str
    args: dict
    rows: list = field(default_factory=list)
    absent: list[str] = field(default_factory=list)
    walks: list[str] = field(default_factory=list)
    end: str = ANSWERED
    next: str | None = None
    image: str | None = None
    extra: dict = field(default_factory=dict)

    def part(self, why: str) -> "Answer":
        if self.end == ANSWERED:
            self.end = f"{IN_PART}: {why}"
        return self

    def miss(self, why: str) -> "Answer":
        self.end = f"{NOT_COVERED}: {why}"
        return self

    @property
    def missed(self) -> bool:
        return self.end.startswith(IN_PART) or self.end.startswith(NOT_COVERED)


@dataclass
class Group:
    head: str
    cells: list = field(default_factory=list)

    def facts(self) -> list:
        return [c[1] for c in self.cells if isinstance(c[1], Mapping)]


@dataclass
class Context:
    rows: int
    footer: str
    mark: Callable[[Mapping[str, Any]], dict]
    config: str | None
    images: list[str]
    state_text: str
    unchecked: list[str]
    offered: list[str] | None = None
    rename: dict = field(default_factory=dict)


def next_call(text: str, ctx: Context) -> str | None:
    m = CALL.match(text or "")
    if not m:
        return None
    tool, rest = m.group(1), m.group(2)
    first = QUOTED.search(rest)
    for cand in (tool, FALLBACK_TOOL, "search"):
        name = ctx.rename.get(cand, cand)
        if ctx.offered is None or name in ctx.offered:
            if cand == tool:
                return f"{name}({rest})"
            return f"{name}({first.group(0)})" if first else None
    return None


def row_text(f: Mapping[str, Any], ctx: Context, show_image: bool, note: str | None = None) -> tuple[str, dict]:
    m = ctx.mark(f)
    shown = render.value(f) + (f" [{note}]" if note else "")
    cells = [f["a"], shown, render.cites(f), render.prov(f), mark_text(m)]
    if show_image and render.image_of(f):
        cells.append(render.image_of(f))
    return SEP.join(cells), m


def format(a: Answer, ctx: Context, offset: int = 0) -> str:
    offset = max(0, int(offset or 0))
    page = a.rows[offset:offset + ctx.rows]
    facts = [r for r in page if isinstance(r, Mapping)] + [f for r in page if isinstance(r, Group) for f in r.facts()]
    images = {render.image_of(f) for f in facts if render.image_of(f)}
    show_image = len(images) > 1 or (len(ctx.images) > 1 and bool(images) and a.image is None)
    out, stale = [], []
    for r in page:
        if isinstance(r, Mapping):
            text, m = row_text(r, ctx, show_image, a.extra.get(id(r)))
            out.append(text)
            if m.get("mark") == "stale":
                stale += m.get("files") or []
        elif isinstance(r, Group):
            out.append(r.head)
            for role, cell, *note in r.cells:
                if isinstance(cell, Mapping):
                    text, m = row_text(cell, ctx, show_image, note[0] if note else a.extra.get(id(cell)))
                    if m.get("mark") == "stale":
                        stale += m.get("files") or []
                else:
                    text = str(cell)
                out.append(f"  {role:<{ROLE_WIDTH}} {text}")
        else:
            out.append(str(r))
    left = len(a.rows) - offset - len(page)
    if left > 0:
        out.append(f"more: {left} rows, call again with offset={offset + len(page)}")
    if not a.rows and offset:
        out.append(f"more: none past offset={offset}")
    out += [f"absent: {x}" for x in a.absent]
    out += a.walks
    out.append(f"end: {a.end}" + (" (logged)" if a.missed else ""))
    weakest = render.weakest(facts) or "-"
    image = a.image or (ctx.images[0] if len(ctx.images) == 1 else (f"all {len(ctx.images)}" if ctx.images else "none"))
    foot = [f"weakest: {weakest}", "stale: " + (",".join(sorted(set(stale))) if stale else "none"),
            f"config {ctx.config or '-'}", f"image {image}", f"state {ctx.state_text}"]
    if ctx.unchecked:
        foot.append("unchecked: " + ",".join(ctx.unchecked))
    if ctx.footer == "verdict":
        foot.append(f"label this answer {weakest}; beyond these rows: llm-unverified")
    call = next_call(a.next, ctx) if a.next else None
    if call:
        foot.append(f"next: {call}")
    out.append("-- " + SEP.join(foot))
    return "\n".join(out)


def log_miss(path: Path | None, a: Answer, extra: Mapping[str, Any]) -> None:
    if path is None or not a.missed:
        return
    row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": a.tool, "args": a.args, "end": a.end, **extra}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    except OSError:
        pass
