"""The reply to a lookup as one object, `schemas/factstore/reply.schema.json`. The text an agent reads is printed from it (`answer.py`);
`serve --data` sends it too."""
from __future__ import annotations

import functools
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from ..factstore import readers
from ..factstore import store as st
from . import answer as ans
from . import printed, render, walks
from .view import addresses

ROW_CITE = ("src", *printed.CITE_KEYS)
WAIVER_KEYS = ("id", "verdict", "by", "on", "text", "lapsed")


@dataclass
class Context:
    rows: int
    get: Callable[[str], Mapping[str, Any] | None]
    mark: Callable[[Mapping[str, Any]], dict]
    store_of: Callable[[Mapping[str, Any]], st.Store]
    roots: Callable[[st.Store], Mapping[str, Path]]
    unchecked: Callable[[list[dict]], list[dict]]
    configs: list[str]
    images: list[str]
    state: dict


def reply(a: ans.Answer, ctx: Context | None, offset: Any = 0) -> tuple[dict, list[dict]]:
    """What a lookup answers, and the entries of its printed record. With no context there is no store: only the end says something."""
    offset = max(0, int(offset or 0))
    page = a.rows[offset:offset + ctx.rows] if ctx else []
    state, _, why = a.end.partition(": ")
    out = {"tool": a.tool, "args": a.args, "total": len(a.rows), "offset": offset,
           "images": sorted({render.image_of(f) for f in a.rows if isinstance(f, Mapping)} - {None, ""}),
           "rows": [row(f, ctx, *a.extra.get(id(f), ())) for f in page], "walks": [walk(w, ctx) for w in a.walks], "absent": a.absent,
           "notes": a.notes, "end": {"state": state, "why": why or None}, "next": a.next, "foot": None}
    if ctx is None:
        return out, []
    crossed = [f for w in a.ran for c in w.crossed for f in c.facts()]
    out["foot"] = foot = {
        "weakest": render.weakest_of([*(r.get("prov") for r in out["rows"]), render.weakest(crossed)]), "stale": [], "unchecked": [],
        "config": ctx.configs[0] if len(ctx.configs) == 1 else None, "configs": ctx.configs,
        "image": a.image or (ctx.images[0] if len(ctx.images) == 1 else None), "images": ctx.images, "state": ctx.state}
    entries = printed.entries(ans.lines(out, page), ctx.get, ctx.mark, ctx.store_of)
    foot.update(stale=sorted({p for e in entries for p in e["files"]}), unchecked=ctx.unchecked(entries))
    return out, entries


def row(f: Mapping[str, Any] | str, ctx: Context, note: str = "", noted: str | None = None) -> dict:
    """A fact's row. Text another fact adds to it takes the row's provenance down to its own."""
    if not isinstance(f, Mapping):
        return {"text": str(f), "names": named(str(f), ctx)}
    value, mark = render.value(f) + (f" [{note}]" if note else ""), ctx.mark(f)
    kind = mark.get("mark") or "unknown"
    out = {"a": f["a"], "kind": f["kind"], "value": value, "prov": render.weakest_of([f.get("prov"), noted]), "status": f.get("status"),
           "mark": kind, "files": list(mark.get("files") or []) if kind == "stale" else [], "image": render.image_of(f) or None,
           "names": [x for x in named(value, ctx) if x != f["a"]], "cites": cites(f, ctx), "searched": render.searched(f)}
    return {**out, **finding(f, ctx)} if f.get("finding") else out


def named(text: str, ctx: Context) -> list[str]:
    return [x for x in addresses(text) if ctx.get(x)]


def finding(f: Mapping[str, Any], ctx: Context) -> dict:
    g = f["finding"]
    said = g["waiver"] and {k: g["waiver"].get(k) for k in WAIVER_KEYS}
    sides = [{"side": s["side"], "fact": s["fact"], "text": s["text"], "absent": "absent" in s,
              "cites": cites({**s, "store": ctx.store_of(f)}, ctx)} for s in g["sides"]]
    return {"key": f["key"], "state": f["state"], "severity": f["severity"], **g, "sides": sides, "waiver": said or None}


def cites(f: Mapping[str, Any], ctx: Context) -> list[dict]:
    """The cites a row prints, each with its file where the roots of the store name one."""
    store = f.get("store") or ctx.store_of(f)
    return [{**{k: c[k] for k in ROW_CITE if c.get(k) is not None}, "text": render.cite_text(c), "file": file_of(c, store, ctx.roots(store))}
            for c in render.cites_shown(f)]


def file_of(c: Mapping[str, Any], store: st.Store, roots: Mapping[str, Path]) -> str | None:
    source = store.sources.get(c["src"]) or {}
    path = readers.resolve(source, roots) if source.get("path") and source["kind"] in ("file", "document", "translation", "declaration") else None
    return str(path) if path else None


def walk(w: walks.Walk | walks.Relations, ctx: Context) -> dict:
    cited = functools.partial(cites, ctx=ctx)
    return {**w.data(), "edges": w.drawn(), "crossed": [c.data(cited) for c in w.crossed], "stops": [s.data(cited) for s in w.stops]}
