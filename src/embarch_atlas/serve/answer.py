"""An answer, and the text of a reply: rows, a page of them, the walks, one of three end states, the footer. `data.py` makes the reply."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from . import crossing, render, walks
from .fresh import mark_text

ANSWERED = "answered"
IN_PART = "in part"
NOT_COVERED = "not covered"
SEP = " | "
CHANGED_SHOWN = 3
ROOTS_SHOWN = 2
CONFIGS_SHOWN = 2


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
    walks: list[walks.Walk | walks.Relations] = field(default_factory=list)
    end: str = ANSWERED
    next: str | None = None
    image: str | None = None
    extra: dict = field(default_factory=dict)       # by row id: text other facts add to a row, and the weakest provenance of those
    notes: list[str] = field(default_factory=list)

    def part(self, why: str) -> "Answer":
        if self.end == ANSWERED:
            self.end = f"{IN_PART}: {why}"
        return self

    def miss(self, why: str) -> "Answer":
        self.end = f"{NOT_COVERED}: {why}"
        return self

    @property
    def ran(self) -> list[walks.Walk]:
        """The walks whose facts are rows of this answer."""
        return [w for w in self.walks if not w.under]

    @property
    def missed(self) -> bool:
        return self.end.startswith(IN_PART) or self.end.startswith(NOT_COVERED)


def crossings(a: Answer) -> tuple[list[crossing.Crossing], list[crossing.Stop]]:
    crossed = {c.key: c for w in a.ran for c in w.crossed}
    stops = {(s.pad["a"], s.why, s.rec["a"] if s.rec else None): s for w in a.ran for s in w.stops}
    return list(crossed.values()), list(stops.values())


def uncrossed(a: Answer) -> list[dict]:
    """Each side of a part this answer stopped at for want of a pairing record: the label takes no path across it for the atlas's."""
    out = {(s.part["a"], s.side[0]): {"part": s.part["a"], "side": s.side} for s in crossings(a)[1] if s.side}
    return [out[k] for k in sorted(out)]


def lines(reply: Mapping[str, Any], page: list = ()) -> list[Line]:
    """Everything a reply prints above its footer. `page`: the facts its rows are of, for the record."""
    rows, total, offset, foot, end = reply["rows"], reply["total"], reply["offset"], reply["foot"], reply["end"]
    images = {r["image"] for r in rows if r.get("image")}
    show_image = len(images) > 1 or bool(images) and len(foot["images"]) > 1 and foot["image"] is None
    facts = [f if isinstance(f, Mapping) else None for f in page] or [None] * len(rows)
    out = [Line(row_text(r, show_image), f, r.get("prov")) for r, f in zip(rows, facts, strict=True)]
    left = total - offset - len(rows)
    if left > 0:
        out.append(Line(f"more: {left} rows, call again with offset={offset + len(rows)}"))
        if len(reply["images"]) > 1:
            out.append(Line(f"images: {', '.join(reply['images'])}; name one with image="))
    if not total and offset:
        out.append(Line(f"more: none past offset={offset}"))
    ran = [w for w in reply["walks"] if not w["under"]]
    walked = render.weakest_of(w["weakest"] for w in ran)
    out += [Line(f"absent: {x}") for x in reply["absent"]] + [Line(x) for x in reply["notes"]]
    out += [Line(x, prov=w["weakest"]) for w in reply["walks"] if (x := walks.line(w, end["why"] or ""))]
    out += [Line(x, prov=walked) for x in crossing.lines(ran)]
    return [*out, Line(f"end: {end['state']}" + (f": {end['why']}" if end["why"] else "") + (" (logged)" if end["state"] != ANSWERED else ""), prov=walked)]


def text(reply: Mapping[str, Any], record: str) -> str:
    return "\n".join([*(x.text for x in lines(reply)), footer(reply, record)])


def row_text(r: Mapping[str, Any], show_image: bool) -> str:
    if "text" in r:
        return r["text"]
    cells = [r["a"], r["value"], render.cited(r), r["prov"] or r["status"] or "-", mark_text(r)]
    return SEP.join([*cells, r["image"]] if show_image and r["image"] else cells)


def footer(reply: Mapping[str, Any], record: str) -> str:
    foot = reply["foot"]
    if foot is None:
        return f"-- {record}"
    image = foot["image"] or (f"all {len(foot['images'])}" if foot["images"] else "none")
    cells = [f"weakest: {foot['weakest'] or '-'}", "stale: " + (",".join(foot["stale"]) or "none"), f"config {configs_text(foot['configs'])}",
             f"image {image}", f"state {state_text(foot['state'])}"]
    if said := unchecked_text(foot["unchecked"]):
        cells.append(f"unchecked: {said}")
    if reply["next"]:
        cells.append(f"next: {reply['next']}")
    return "-- " + SEP.join([*cells, record])        # last: the label hook takes the last id of the last line, and `next` repeats the caller's words


def configs_text(held: list[str]) -> str:
    return f"all {len(held)}" if len(held) > CONFIGS_SHOWN else ", ".join(held) or "-"


def state_text(state: Mapping[str, Any]) -> str:
    head, changed = (state["commit"] or "no HEAD")[:7], state["changed"]
    if not state["matched"]:
        return f"{head}: no store at this commit; hardware from {state['label']}"
    shown = f"{len(changed)} changed: " + ", ".join(changed[:CHANGED_SHOWN]) if changed else "clean"
    return f"{head}, {shown}{missing(state['not_covered'])}"


def missing(targets: list[str]) -> str:
    """The targets a state does not cover: without them named, a name only they hold reads as one that does not exist."""
    return f"; not covered: {', '.join(targets)}" if targets else ""


def unchecked_text(roots: list[Mapping[str, Any]]) -> str:
    """The roots whose files could not be compared, when what the reply printed rests on one: how many, and the two most of it rests on."""
    failed = next((r["root"] for r in roots if r["root"].startswith("all: ")), None)
    here = [r["root"] for r in roots if r["facts"]][:ROOTS_SHOWN]
    return failed or (f"{len(roots)} roots, here {', '.join(here)}" if here else "")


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
