"""The record of what one reply printed, contract format `printed`: the label is computed from it, so it is read off the printed lines."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..factstore import formats
from ..factstore import store as st
from . import render
from .answer import Line
from .view import addresses

ROW, HOP = "row", "hop"
PLACES = ("page", "line", "key")
CITE_KEYS = (*PLACES, "end", "label")
NONE = "no record"


def cite_rows(cites: Iterable[Mapping[str, Any]], store: st.Store | None) -> list[dict]:
    out = []
    for c in cites:
        if any(c.get(k) is not None for k in PLACES):
            path = (store.sources.get(c["src"]) or {}).get("path") if store else None
            out.append({"src": c["src"], **({"path": path} if path else {}), **{k: c[k] for k in CITE_KEYS if c.get(k) is not None}})
    return out


def entries(lines: list[Line], get: Callable[[str], Mapping[str, Any] | None], mark: Callable[[Mapping[str, Any]], dict],
            store_of: Callable[[Mapping[str, Any]], st.Store | None]) -> list[dict]:
    """One entry an address. A row has its own provenance. An address a line only names has the weaker of its own and that line's: a
    walk's weakest row, or the row whose value names it."""
    out: dict[str, dict] = {}

    def entry(a: str, how: str, f: Mapping[str, Any] | None, prov: str | None, cites: Iterable[Mapping[str, Any]]) -> dict:
        m = mark(f) if f else {}
        kind = m.get("mark") or "unknown"
        return {"a": a, "how": how, "prov": prov, "mark": kind, "files": list(m.get("files") or []) if kind == "stale" else [],
                "cites": cite_rows(cites, store_of(f) if f else None)}

    for x in lines:
        if x.fact:
            out[x.fact["a"]] = entry(x.fact["a"], ROW, x.fact, x.prov, render.cites_shown(x.fact))
    for x in lines:
        for a in addresses(x.text):
            f = get(a)
            if a in out and out[a]["how"] == ROW or f is None and not st.address_form(st.kind_of(a)).match(a):
                continue
            here = [c for c in render.cites_shown(f) if render.cite_text(c) in x.text] if f and not x.fact else []
            new = entry(a, HOP, f, render.weakest_of([x.prov, (f or {}).get("prov")]), here)
            old = out.get(a)
            if old:
                new["prov"] = render.weakest_of([old["prov"], new["prov"]])
                new["cites"] = old["cites"] or new["cites"]
            out[a] = new
    return list(out.values())


def write(root: Path, tool: str, state: str | None, image: str | None, config: str | None, printed: list[dict],
          uncrossed: list[dict] | None = None) -> str:
    """Store the record and return its id. A reply is never lost for its record: with none, the footer says so and no label rests on it."""
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tool": tool, "state": state, "image": image, "config": config,
           "printed": printed, **({"uncrossed": uncrossed} if uncrossed else {})}
    rid = "pr-" + st.digest(st.canon(row))[:12]
    try:
        formats.write(root, "printed", {"id": rid, **row}, id=rid)
    except (OSError, formats.Refused) as e:
        return f"{NONE} ({type(e).__name__})"
    return rid
