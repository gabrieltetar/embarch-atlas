"""An answer and the text it prints: rows, a page of them, the walks, one of three end states, the footer."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from . import crossing, render
from .fresh import mark_text

ANSWERED = "answered"
IN_PART = "in part"
NOT_COVERED = "not covered"
SEP = " | "


@dataclass
class Line:
    """A printed line: the fact it is the row of, or the provenance an address it only names takes from it."""
    text: str
    fact: Mapping[str, Any] | None = None
    prov: str | None = None


@dataclass
class Answer:
    tool: str
    args: dict
    rows: list = field(default_factory=list)
    absent: list[str] = field(default_factory=list)
    walks: list[Line] = field(default_factory=list)
    end: str = ANSWERED
    next: str | None = None
    image: str | None = None
    extra: dict = field(default_factory=dict)       # by row id: text other facts add to a row, and the weakest provenance of those
    ran: list = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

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
class Context:
    rows: int
    mark: Callable[[Mapping[str, Any]], dict]
    config: str | None
    images: list[str]
    state_text: str


def crossings(a: Answer) -> tuple[list[crossing.Crossing], list[crossing.Stop]]:
    crossed = {c.key: c for w in a.ran for c in w.crossed}
    stops = {(s.pad["a"], s.why, s.rec["a"] if s.rec else None): s for w in a.ran for s in w.stops}
    return list(crossed.values()), list(stops.values())


def uncrossed(a: Answer) -> list[dict]:
    """Each side of a part this answer stopped at for want of a pairing record: the label takes no path across it for the atlas's."""
    out = {(s.part["a"], s.side[0]): {"part": s.part["a"], "side": s.side} for s in crossings(a)[1] if s.side}
    return [out[k] for k in sorted(out)]


def row(f: Mapping[str, Any], ctx: Context, show_image: bool, note: str = "", noted: str | None = None) -> Line:
    """A fact's line. Text another fact adds to it takes the line's provenance down to its own."""
    shown = render.value(f) + (f" [{note}]" if note else "")
    prov = render.weakest_of([f.get("prov"), noted])
    cells = [f["a"], shown, render.cites(f), prov or render.prov(f), mark_text(ctx.mark(f))]
    if show_image and render.image_of(f):
        cells.append(render.image_of(f))
    return Line(SEP.join(cells), f, prov)


def lines(a: Answer, ctx: Context, offset: int = 0) -> list[Line]:
    """Everything an answer prints above its footer."""
    offset = max(0, int(offset or 0))
    page = a.rows[offset:offset + ctx.rows]
    images = {render.image_of(r) for r in page if isinstance(r, Mapping) and render.image_of(r)}
    show_image = len(images) > 1 or (len(ctx.images) > 1 and bool(images) and a.image is None)
    out = [row(r, ctx, show_image, *a.extra.get(id(r), ())) if isinstance(r, Mapping) else Line(str(r)) for r in page]
    left = len(a.rows) - offset - len(page)
    if left > 0:
        out.append(Line(f"more: {left} rows, call again with offset={offset + len(page)}"))
        held = {render.image_of(r) for r in a.rows if isinstance(r, Mapping)} - {None, ""}
        if len(held) > 1:
            out.append(Line(f"images: {', '.join(sorted(held))}; name one with image="))
    if not a.rows and offset:
        out.append(Line(f"more: none past offset={offset}"))
    walked = render.weakest(f for w in a.ran for f in w.rows)
    out += [Line(f"absent: {x}") for x in a.absent] + [Line(x) for x in a.notes]
    out += a.walks + [Line(x, prov=walked) for x in crossing.lines(*crossings(a))]
    return out + [Line(f"end: {a.end}" + (" (logged)" if a.missed else ""), prov=walked)]


def footer(a: Answer, ctx: Context, printed: list[Line], stale: set[str], unchecked: str, record: str) -> str:
    used = [f for c in crossings(a)[0] for f in c.facts()]
    image = a.image or (ctx.images[0] if len(ctx.images) == 1 else (f"all {len(ctx.images)}" if ctx.images else "none"))
    foot = [f"weakest: {render.weakest_of([x.prov for x in printed if x.fact] + [render.weakest(used)]) or '-'}", "stale: " + (",".join(sorted(stale)) or "none"),
            f"config {ctx.config or '-'}", f"image {image}", f"state {ctx.state_text}"]
    if unchecked:
        foot.append(f"unchecked: {unchecked}")
    if a.next:
        foot.append(f"next: {a.next}")
    return "-- " + SEP.join([*foot, record])        # last: the label hook takes the last id of the last line, and `next` repeats the caller's words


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
