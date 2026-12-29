"""The `findings` lookup: the store's mismatch ledger, by scope."""
from __future__ import annotations

from typing import Any, Mapping

from . import render
from .answer import Answer
from .view import Index


def finding_row(ix: Index, g: Mapping[str, Any]) -> str:
    state = g.get("state")
    proposed = [p for p in g.get("premises") or [] if (ix.state.get(p) or {}).get("prov") == "proposed"]
    if state == "raised" and proposed:
        state = "not-run (rests on a proposed fact: " + proposed[0] + ")"
    sides = []
    for s in g.get("sides") or []:
        val = render.short(s.get("value"), 80)
        cite = "; ".join(render.cite_text(c) for c in sorted(s.get("cites") or [], key=render.cite_rank)[:1])
        sides.append(f"{s.get('side')}: {s.get('fact') or '-'} = {val} ({cite})")
    body = " vs ".join(sides) if sides else str(g.get("reason") or "")
    return " | ".join([str(g.get("rule")), str(state), body, str(g.get("prov") or "-"), str(g.get("config") or "-")])


def findings(ix: Index, scope: str | None = None, image: str | None = None) -> Answer:
    from .lookups import fw_guard, resolve      # lookups lists this one among its own
    a = Answer("findings", {"scope": scope}, image=image)
    if not fw_guard(ix, a):
        return a
    rows = [g for g in ix.state.findings if image in (None, g.get("image")) or g.get("image") is None]
    s = str(scope or "").strip()
    if s:
        targets = {f["a"] for f in resolve(ix, s)[:10]} if not s.startswith("bridge:") else set()
        low = s.lower()

        def hit(g: Mapping[str, Any]) -> bool:
            addrs = list(g.get("subject") or []) + [x.get("fact") for x in g.get("sides") or [] if x.get("fact")] + list(g.get("premises") or [])
            if any(x in targets or any(x.startswith(t + ":") or x.startswith(t + "#") for t in targets) for x in addrs):
                return True
            return low in str(g.get("rule", "")).lower() or low in str(g.get("key", "")).lower()
        rows = [g for g in rows if hit(g)]
    order = {"raised": 0, "fixed": 1, "not-run": 2}
    rows.sort(key=lambda g: (order.get(g.get("state"), 3), str(g.get("rule")), g["key"]))
    a.rows = [finding_row(ix, g) for g in rows]
    if not a.rows:
        what = f"for {s!r}" if s else ""
        a.absent.append(f"finding {what} searched in the store's mismatch ledger for {', '.join(ix.state.image_ids()) or 'the state'}, none")
    a.next = f'about("{s}")' if s else None
    return a
