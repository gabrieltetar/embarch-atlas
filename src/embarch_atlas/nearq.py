from __future__ import annotations

import collections
import json
from pathlib import Path

from . import near as nearmod
from .common import read_json

CAP = 4
MAX_HOPS = 8
PATH_MOVES = ("up", "down", "above", "below", "next", "prev")
ORDER = ("up", "down", "above", "below", "next", "prev", "beside", "flags")


def load(atlas: Path | None) -> dict | None:
    p = nearmod.path(atlas) if atlas else None
    if not p or not p.is_file():
        return None
    try:
        return read_json(p)
    except (OSError, ValueError):
        return None


def find(rows: dict, query: str) -> str | None:
    q = query.strip()
    if q in rows:
        return q
    low = q.lower()
    for prefix in ("grp:", "hw:", "feat:", "net:", "periph:", "pin:", "dt:", "code:", "req:", "act:", "thr:", "sm:", "st:", "obj:",
                   "api:", "cfg:", "ifc:", "mode:"):
        hits = [a for a in rows if a.startswith(prefix) and a.rsplit(":", 1)[-1].lower() == low]
        if len(hits) == 1:
            return hits[0]
    hits = [a for a, r in rows.items() if r["label"].lower() == low]
    return hits[0] if len(hits) == 1 else None


def pointer(p: list, words: int = 3) -> str:
    if p[0] is None:
        return f"{p[2]} {p[1]}"
    parts = str(p[1]).split()
    if parts and parts[0].lower() == p[0].rsplit(":", 1)[-1].lower():
        parts = parts[1:]
    label = " ".join(parts[:words])
    return f"{p[0]} {label}" + (f" {p[2]}" if p[2] else "")


def render_row(rows: dict, a: str, moves: tuple[str, ...] = ORDER, cap: int = CAP) -> list[str]:
    r = rows[a]
    at = r["at"]
    where = " / ".join(x for x in (at.get("tier"), rows.get(at.get("feature") or "", {}).get("label")) if x)
    head = f"{a}  {r['label']}" + (f" {r['mark']}" if r["mark"] else "") + f"   [{r['kind']} · {at.get('plane') or '-'}" + \
        (f" · {where}" if where else "") + (f" · {at['stage']}" if at.get("stage") else "") + "]"
    out = [head]
    seen: set[str] = set()
    for m in moves:
        items = [p for p in r[m] if not (m == "beside" and p[0] in seen)]
        seen |= {p[0] for p in r[m]}
        if not items and m not in ("up", "down"):
            continue
        shown = " · ".join(pointer(p) for p in items[:cap]) or "-"
        more = f" · +{len(items) - cap}" if len(items) > cap else ""
        out.append(f" {m:<7} {shown}{more}")
    short = a.rsplit(":", 1)[-1]
    reads = [f"why {short}"]
    if a.startswith("grp:"):
        reads.insert(0, f"group {short}")
    if a.startswith("feat:"):
        reads.insert(0, f"feature {short}")
    out.append(f" {'read':<7} " + " · ".join(reads + [f"map #atlas?focus={a}"]))
    return out


def path_to(rows: dict, a: str, b: str) -> list[tuple[str, str, list]] | None:
    prev: dict[str, tuple[str, str, list] | None] = {a: None}
    todo = collections.deque([(a, 0)])
    while todo:
        cur, d = todo.popleft()
        if cur == b:
            break
        if d >= MAX_HOPS or cur not in rows:
            continue
        for m in PATH_MOVES:
            if m == "below" and not cur.startswith("req:"):
                continue
            if m in ("next", "prev") and not rows[cur]["at"].get("stage"):
                continue
            for p in rows[cur][m]:
                nxt = p[0]
                if nxt is None or nxt in prev or nxt == "product" or nxt.startswith(("q:", "check:", "prob:")):
                    continue
                if m in ("next", "prev") and not (rows.get(nxt) or {}).get("at", {}).get("stage"):
                    continue
                prev[nxt] = (cur, m, p)
                todo.append((nxt, d + 1))
    if b not in prev:
        return None
    steps = []
    cur = b
    while prev[cur] is not None:
        frm, m, p = prev[cur]
        steps.append((frm, m, p))
        cur = frm
    return list(reversed(steps))


def crosses_open_hop(rows: dict, a: str, b: str) -> bool:
    return any(m in ("next", "prev") and p[2] in ("?", nearmod.BREAK_MARK) for _f, m, p in path_to(rows, a, b) or [])


def render_path(rows: dict, a: str, b: str) -> str:
    steps = path_to(rows, a, b)
    if steps is None:
        return (f"no path from {a} to {b} within {MAX_HOPS} hops (containment up to the feature and down, the planes up, "
                f"a requirement down to its features, the chain from stage to stage)\n")
    r = rows[a]
    line = [f"{a} {r['label']}" + (f" {r['mark']}" if r["mark"] else "")]
    for k, (frm, m, p) in enumerate(steps):
        if m in ("next", "prev") and p[2] == nearmod.BREAK_MARK:
            line.append(f"\n {nearmod.BREAK_MARK} break: no link the atlas reads closes the hop from {frm} to {p[0]} "
                        f"(path ends; {len(steps) - k} hops short of {b})")
            return "  ".join(line) + "\n"
        line.append(f"─{m}→ {p[0]} {p[1]}" + (f" {p[2]}" if p[2] else ""))
    return "  ".join(line) + "\n"


def matrix(rows: dict, graph_panel: list[dict] | None = None) -> list[str]:
    tops = [p[0] for p in rows.get("product", {}).get("down") or []]
    by_tier = collections.defaultdict(list)
    for t in tops:
        by_tier[rows[t]["at"].get("tier") or "no tier yet"].append(t)
    out = ["| feature | circuits | binding | code | requirements |", "|---|---|---|---|---|"]
    seen = []
    for tier in list(dict.fromkeys([rows[t]["at"].get("tier") or "no tier yet" for t in tops])):
        out.append(f"| **{tier.upper()}** | | | | |")
        for t in by_tier[tier]:
            seen.append(t)
            r = rows[t]
            groups = [p for p in r["down"] if p[0].startswith(("grp:", "feat:", "periph:"))]
            above = r["above"]
            bind = [p for p in above if p[0].startswith(("dt:", "pin:"))]
            code = [p for p in above if p[0].startswith("code:")]
            reqs = [p for p in above if p[0].startswith("req:")]
            drafted = sum(1 for p in groups + above if p[2] == "?")
            out.append(f"| {r['label']}{' ?' if r['mark'] == '?' else ''} | {len(groups)} | {len(bind)} | {len(code)} | {len(reqs)} |"
                       + (f" {drafted} drafted" if drafted else ""))
    return out


def full_matrix(rows: dict) -> list[str]:
    tops = [p[0] for p in rows.get("product", {}).get("down") or []]
    out = ["feature | circuits (sch) | binding | code | requirements"]
    for t in tops:
        r = rows[t]
        cells = []
        for pick in (lambda p: p[0].startswith(("grp:", "feat:", "periph:")), lambda p: p[0].startswith(("dt:", "pin:")),
                     lambda p: p[0].startswith("code:"), lambda p: p[0].startswith("req:")):
            items = list({p[0]: p for p in (r["above"] + r["down"]) if pick(p)}.values())
            cells.append(f"{len(items)} {pointer(items[0])}" if items else "-")
        out.append(f"{r['label']}{' ' + r['mark'] if r['mark'] else ''} | " + " | ".join(cells))
    return out


def tokens(text: str) -> int:
    return (len(text) + 3) // 4


def dumps(doc) -> str:
    return json.dumps(doc, sort_keys=True)
