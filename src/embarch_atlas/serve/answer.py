from __future__ import annotations

import json
import re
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
CALL = re.compile(r"^(\w+)\((.*)\)$")
QUOTED = re.compile(r'"[^"]*"')
FALLBACK_TOOL = "about"
LABEL_TOOL = "label"
UNVERIFIED = "llm-unverified"
CODE_LAST = "codelast"
WRITE_KINDS = ("assign", "regop")
WRITE_OPS = ("set", "clear", "modify", "write", "toggle")
MEMBER = re.compile(r"^[A-Za-z_]\w*(?:\[[^\]]*\])*(?:\.|->)(.+)$")
CITE_SPLIT = re.compile(r"[\s,]+")
ROW, HOP = "row", "walk hop"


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
    footer: str
    mark: Callable[[Mapping[str, Any]], dict]
    config: str | None
    images: list[str]
    state_text: str
    unchecked: list[str]
    offered: list[str] | None = None
    rename: dict = field(default_factory=dict)
    switches: frozenset = frozenset()


CLAIM = "claim"
TIMES = "×"
WALK_ROWS = "every hop a row"


def label_counts(facts: list) -> str:
    counts: dict[str, int] = {}
    for f in facts:
        p = render.prov(f)
        counts[p] = counts.get(p, 0) + 1
    if not counts:
        return "none"
    order = sorted(counts, key=lambda p: (-render.rank(p), p))
    return ", ".join(f"{p} {TIMES}{counts[p]}" for p in order)


def walk_label(a: Answer) -> str | None:
    facts = [f for w in a.ran for f in w.rows if isinstance(f, Mapping)]
    weakest = render.weakest(facts)
    return f"{weakest} ({WALK_ROWS})" if weakest else None


def crossings(a: Answer) -> tuple[list[crossing.Crossing], list[crossing.Stop]]:
    crossed = {c.key: c for w in a.ran for c in w.crossed}
    stops = {(s.pad["a"], s.why, s.rec["a"] if s.rec else None): s for w in a.ran for s in w.stops}
    return list(crossed.values()), list(stops.values())


def label_foot(a: Answer, ctx: Context, facts: list, weakest: str) -> list[str]:
    if CLAIM not in ctx.switches:
        return [f"weakest: {weakest}"]
    foot = [f"rows: {label_counts(facts)}"]
    walked = walk_label(a)
    if walked:
        foot.append(f"walk: {walked}")
    return foot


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


def page_rows(a: Answer, ctx: Context, offset: int) -> tuple[int, list]:
    offset = max(0, int(offset or 0))
    return offset, a.rows[offset:offset + ctx.rows]


def write_key(f: Mapping[str, Any]) -> tuple | None:
    if not isinstance(f, Mapping) or f.get("kind") not in WRITE_KINDS:
        return None
    v = f.get("v") or {}
    if f["kind"] == "regop":
        if v.get("op") not in WRITE_OPS:
            return None
        what = v.get("field") or v.get("reg") or (f"{v.get('periph') or v.get('via') or ''}.{v.get('on')}" if v.get("on") else None)
        return (v.get("in"), "regop", str(what)) if what else None
    m = MEMBER.match(str(v.get("target") or ""))
    return (v.get("in"), "assign", m.group(1)) if m else None


def write_name(key: tuple) -> str:
    return key[2].rsplit(":", 1)[-1] if key[1] == "regop" else key[2]


def written(f: Mapping[str, Any]) -> tuple:
    v = f.get("v") or {}
    return (v.get("op"), render.short(v.get("value")), v.get("expr"))


def last_writes(a: Answer, ctx: Context, offset: int, page: list) -> dict[int, list[tuple[dict, str]]]:
    if CODE_LAST not in ctx.switches or a.tool != "code":
        return {}
    end = offset + len(page)
    groups: dict[tuple, list[int]] = {}
    for i, r in enumerate(a.rows):
        key = write_key(r)
        if key is not None:
            groups.setdefault(key, []).append(i)
    out: dict[int, list[tuple[dict, str]]] = {}
    for key, idx in groups.items():
        on_page = [i for i in idx if offset <= i < end]
        if not on_page or idx[-1] < end:
            continue
        first, last = a.rows[on_page[0]], a.rows[idx[-1]]
        if written(first) == written(last):
            continue
        seq = (first.get("v") or {}).get("seq")
        after = f"#{seq}" if seq is not None else "the row above"
        out.setdefault(on_page[0] - offset, []).append((last, f"last write to {write_name(key)}, after {after}"))
    return out


def row_text(f: Mapping[str, Any], ctx: Context, show_image: bool, note: str | None = None) -> tuple[str, dict]:
    m = ctx.mark(f)
    shown = render.value(f) + (f" [{note}]" if note else "")
    cells = [f["a"], shown, render.cites(f), render.prov(f), mark_text(m)]
    if show_image and render.image_of(f):
        cells.append(render.image_of(f))
    return SEP.join(cells), m


def format(a: Answer, ctx: Context, offset: int = 0) -> str:
    offset, page = page_rows(a, ctx, offset)
    lasts = last_writes(a, ctx, offset, page)
    facts = [r for r in page if isinstance(r, Mapping)] + [f for rows in lasts.values() for f, _ in rows]
    images = {render.image_of(f) for f in facts if render.image_of(f)}
    show_image = len(images) > 1 or (len(ctx.images) > 1 and bool(images) and a.image is None)
    out, stale = [], []
    for n, r in enumerate(page):
        if isinstance(r, Mapping):
            text, m = row_text(r, ctx, show_image, a.extra.get(id(r)))
            out.append(text)
            if m.get("mark") == "stale":
                stale += m.get("files") or []
        else:
            out.append(str(r))
        for f, note in lasts.get(n, []):
            text, m = row_text(f, ctx, show_image, note)
            out.append(text)
            if m.get("mark") == "stale":
                stale += m.get("files") or []
    left = len(a.rows) - offset - len(page)
    if left > 0:
        out.append(f"more: {left} rows, call again with offset={offset + len(page)}")
    if not a.rows and offset:
        out.append(f"more: none past offset={offset}")
    out += [f"absent: {x}" for x in a.absent]
    out += a.notes
    out += a.walks
    crossed, stops = crossings(a)
    out += crossing.lines(crossed, stops)
    used = [f for c in crossed for f in c.facts()]
    for f in used:
        m = ctx.mark(f)
        if m.get("mark") == "stale":
            stale += m.get("files") or []
    out.append(f"end: {a.end}" + (" (logged)" if a.missed else ""))
    weakest = render.weakest(facts + used) or "-"
    image = a.image or (ctx.images[0] if len(ctx.images) == 1 else (f"all {len(ctx.images)}" if ctx.images else "none"))
    foot = label_foot(a, ctx, facts, weakest) + ["stale: " + (",".join(sorted(set(stale))) if stale else "none"),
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


@dataclass
class Printed:
    label: str | None
    how: str


def printed(a: Answer, ctx: Context, offset: int, get: Callable[[str], Mapping[str, Any] | None]) -> list[tuple[str, str | None, str]]:
    offset, page = page_rows(a, ctx, offset)
    shown = [r for r in page if isinstance(r, Mapping)] + [f for rows in last_writes(a, ctx, offset, page).values() for f, _ in rows]
    out = [(f["a"], f.get("prov"), ROW) for f in shown]
    for w in a.ran:
        walk = render.weakest(w.rows)
        for hop in w.path:
            out.append((hop, render.weakest_of([walk, (get(hop) or {}).get("prov")]), HOP))
        for c in w.crossed:
            out += [(x, render.weakest_of([walk, (get(x) or {}).get("prov")]), HOP) for x in c.addresses()]
        for s in w.stops:
            out += [(f["a"], render.weakest_of([walk, f.get("prov")]), HOP) for f in (s.part, s.rec) if s.rec]
    return out


def record(store: dict[str, Printed], items: list[tuple[str, str | None, str]]) -> None:
    for address, label, how in items:
        old = store.get(address)
        if old is None or (old.how == HOP and how == ROW):
            store[address] = Printed(label, how)
        elif old.how == how and old.label is not None and (label is None or render.weakest_of([old.label, label]) != old.label):
            store[address] = Printed(label, how)


def cite_list(raw: Any) -> list[str]:
    items = raw if isinstance(raw, list) else CITE_SPLIT.split(str(raw or ""))
    out: list[str] = []
    for x in items:
        c = str(x).strip().strip("`").strip()
        if c and c not in out:
            out.append(c)
    return out


def label_reply(store: Mapping[str, Printed], raw: Any) -> str:
    cites = cite_list(raw)
    if not cites:
        return f"label: {UNVERIFIED}\nno address was cited"
    held = [c for c in cites if c in store]
    missing = [c for c in cites if c not in store]
    labels = [store[c].label for c in held]
    label = UNVERIFIED if missing or None in labels else render.weakest_of(labels)
    out = [f"label: {label}"]
    if missing:
        out.append("not printed in this session: " + ", ".join(missing))
    out += [SEP.join([c, store[c].label or "no stored label", store[c].how]) for c in held]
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
