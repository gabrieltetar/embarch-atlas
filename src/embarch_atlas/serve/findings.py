"""The `findings` lookup: the store's mismatch ledger, by scope. A finding is a row like a fact's: its id, what the two sides state, both
cites, the weakest provenance under it, and whether what it rests on is still so."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

from ..factstore import formats, ordered, waivers
from ..factstore.rules import RULES
from ..factstore import store as st
from ..factstore.waivers import identity
from . import byhand, render
from .answer import Answer
from .view import Index

ORDER = ("raised", "lapsed", "fixed", "waived", "not-run")
SEVERITIES = ("error", "warning", "unscored", "info")
SIDE_CHARS = 48
COUNT_CHARS = 160      # of a side that counts what many parts state
PARTS_SHOWN = 6
NOTHING = re.compile(r"^(a side holds no fact|no fitted part of|the drawing was held against its own part data only)")     # as good as nothing to judge
CHIPS = f"{ordered.RULE}-other-chips"


def cite_of(store: st.Store, side: Mapping[str, Any], config: str) -> list[dict]:
    """A side's best cite. A value worked out from others is cited by the first of those."""
    cites = side.get("cites") or []
    fact = store.get(side["fact"], config) if side.get("fact") and not cites and "absent" not in side else None
    if fact:
        cites = next((f["cites"] for f in store.premise_closure(fact, config) if f.get("cites")), [])
    return sorted(cites, key=render.cite_rank)[:1]


def side_text(side: Mapping[str, Any], chars: int = SIDE_CHARS) -> str:
    if "absent" in side:
        return f"no {side['absent']['kind']} of {side['absent'].get('of') or side.get('fact') or 'the store'}, searched"
    x = side.get("value")
    return f"{side['fact']} = {render.short(', '.join(x) if isinstance(x, list) and all(isinstance(y, str) for y in x) else x, chars)}"


def finding_row(store: st.Store, g: Mapping[str, Any], held: list[dict], severity: str, also: list[str], active: set[str]) -> dict:
    """The row of one finding, in the shape of a fact so that it prints, goes stale and is recorded like one."""
    sides = g.get("sides") or []
    by = waivers.standing(store, g, held) if g["state"] == "raised" else None
    state = g["state"] if by is None else "lapsed" if by.lapsed else "waived"
    configs = {g["config"], *also}
    everywhere = configs == {c["id"] for c in store.manifest["hardware"]}
    v: dict[str, Any] = {state: g["rule"] + (f" ({severity})" if state in ("raised", "lapsed") else "")}
    v.update({k: side_text(s, COUNT_CHARS if counts(g) or g["rule"] == CHIPS else SIDE_CHARS) for k, s in zip(("a", "b"), sides)})
    why = g.get("reason")
    if state == "not-run" and sides:        # a value of 120 letters is cut short: what they would give comes first
        rests, _, outcome = why.partition("; if it holds, ")
        why = f"not judged, {outcome} if it holds: {rests}"
    parts = [ordered.tail(ordered.tail(x)) for x in g["subject"]] if sides and all(st.kind_of(x) in ("part", "bom") for x in g["subject"]) else []
    more = f" (+{len(parts) - PARTS_SHOWN})" if len(parts) > PARTS_SHOWN else ""
    v.update(parts=",".join(p.removesuffix(ordered.ORDERED) for p in parts[:PARTS_SHOWN]) + more if len(parts) > 1 and g["rule"] != CHIPS else None,
             why=why, of=None, about=",".join(g["subject"]) if not sides else None, by=",".join(g.get("fixed_by") or []),
             waiver=by and f"{by.waiver['by']} {by.waiver['on']}: {by.waiver['text']}", since=by and by.lapsed, config=None if everywhere else ",".join(sorted(configs)))
    row = {"a": identity(g), "key": g["key"], "kind": "finding", "v": v, "status": "not-run" if state == "not-run" else "held", "prov": g.get("prov"), "state": state,
           "cites": [c for s in sides for c in cite_of(store, s, g["config"])] if state != "not-run" else [], "scope": {"image": g.get("image"), "configs": None},
           "premises": sorted({*(s["fact"] for s in sides if s["fact"]), *(g.get("premises") or [])}), "severity": severity, "here": bool(active & configs)}
    sided = [{**s, "text": side_text(s), "cites": s.get("cites") or cite_of(store, s, g["config"])} for s in sides]
    row["finding"] = {"rule": g["rule"], "sides": sided, "configs": sorted(configs), "reason": g.get("reason"),
                      "fixed_by": g.get("fixed_by") or [], "waiver": by and {**by.waiver, "lapsed": by.lapsed}}
    searched = sorted({x for s in sides for x in (s.get("absent") or {}).get("searched", [])})
    return {**row, "absent": {"searched": searched}} if searched else row


def counts(g: Mapping[str, Any]) -> bool:
    """Whether a finding counts the differences of a whole ordered list, whose rows are listed under it."""
    return g["rule"] in (ordered.RULE, f"{ordered.RULE}-{ordered.FORM}") and g["state"] == "raised"


def listed(store: st.Store, g: Mapping[str, Any], targets: set[str]) -> list[str]:
    """The differences a counting finding stands for, those of the parts asked for when it was found by one of them."""
    b = ordered.Board(store, g["config"], g["subject"][0].partition(":")[2])
    out, found = [], b.differences()
    forms = g["rule"].endswith(ordered.FORM)
    for d in [d for d in found if d.kind == ordered.FORM] if forms else ordered.folded([d for d in found if d.kind != ordered.FORM]):
        about = {f["a"] for f in [*d.parts, *d.drawn, *d.lines]}
        if targets and not targets & about:
            continue
        refs = ",".join(d.refs[:PARTS_SHOWN]) + (f" (+{len(d.refs) - PARTS_SHOWN})" if len(d.refs) > PARTS_SHOWN else "")
        sides = [f"{f['a']} = {render.short(x, SIDE_CHARS)}" for f, x in ((next(iter(d.drawn), None), d.a), (next(iter(d.lines), None), d.b)) if f]
        cite = "; ".join(render.cite_text(c) for c in render.cites_shown(d.lines[0])) if d.lines else "-"
        out.append(f"  {refs}: {ordered.KINDS[d.kind]} | {' | '.join(sides)} | {cite}")
    return out


def merged(rows: list[Mapping[str, Any]], active: str | None) -> list[tuple[Mapping[str, Any], list[str]]]:
    """One row for a finding that stands alike in several configurations, the active one's, with the names of the others."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for g in sorted(rows, key=lambda g: (g["config"] != active, g["key"])):
        groups.setdefault(st.canon([g["rule"], g.get("image"), g["subject"], g["state"], g.get("sides"), g.get("reason")]), []).append(g)
    return [(x[0], [g["config"] for g in x[1:]]) for x in groups.values()]


def on_a_thing(scope: str) -> bool:
    """Whether a scope is the whole store or something of the design, and no finding's id, bridge or rule: what nobody compared is told with those."""
    return not scope.startswith(("finding:", "bridge:")) and scope.lower().partition(":")[0] not in {byhand.IDLE, *(r.rule for r in RULES)}


def findings(ix: Index, scope: str | None = None, image: str | None = None) -> Answer:
    from .lookups import fw_guard, resolve, walk_under      # lookups lists this one among its own
    a = Answer("findings", {"scope": scope}, image=image)
    if not fw_guard(ix, a):
        return a
    active = ix.state.config(image)
    rows = [g for g in ix.state.findings if image in (None, g.get("image")) or g.get("image") is None]
    held = formats.rows(atlas_of(ix.state.primary), waivers.NAME) if ix.state.primary.root is not None else []
    waived = {w["finding"] for w in held}       # a waiver holds for one configuration, so a finding with one stands alone
    found = [(g, []) for g in rows if g["key"] in waived] + merged([g for g in rows if g["key"] not in waived], active)
    s, targets = str(scope or "").strip(), set()
    if s:
        targets = {f["a"] for f in resolve(ix, s)[:10]} if not s.startswith("bridge:") else set()
        low = s.lower()
        numbered = targets and low[-1:].isdigit() and re.compile(rf"(?<![a-z0-9]){re.escape(low)}(?!\d)")      # R7 asked for is not R70 or CR7

        def hit(g: Mapping[str, Any]) -> bool:
            if low in {r.rule for r in RULES}:
                return g["rule"].partition(":")[0] == low
            addrs = list(g.get("subject") or []) + [x.get("fact") for x in g.get("sides") or [] if x.get("fact")] + list(g.get("premises") or [])
            if any(x in targets or any(x.startswith(t + ":") or x.startswith(t + "#") for t in targets) for x in addrs):
                return True
            key = str(g.get("key", "")).lower()
            return low in str(g.get("rule", "")).lower() or bool(numbered.search(key) if numbered else low in key) or low == identity(g)
        found = [(g, also) for g, also in found if g["state"] == byhand.IDLE and not g.get("sides")] if low == byhand.IDLE else \
            [(g, also) for g, also in found if hit(g)]
    made = [finding_row(ix.state.store_of(g), g, held, waivers.severity(g["rule"], held), also, set(ix.state.configs(image))) for g, also in found]
    rule = lambda r: next(iter(r["v"].values()))
    alike = Counter((r["state"], rule(r)) for r in made)      # a rule that raised little comes before one that raised a page
    made.sort(key=lambda r: (ORDER.index(r["state"]), not r["here"], SEVERITIES.index(r["severity"]), alike[r["state"], rule(r)], rule(r), r["a"]))
    idle = [r for r in made if r["state"] == "not-run" and not r["premises"] and (not r["v"]["about"] or not s and NOTHING.search(r["v"]["why"]))]
    if s.lower() == byhand.IDLE:
        idle = []
    rules = {r.rule for r in RULES}
    a.rows = [r for r in made if r not in idle] if len(idle) > 1 else list(made)
    if len(idle) > 1:
        n = len({r["v"]["not-run"] for r in idle} - {r["finding"]["rule"] for r in a.rows})
        a.notes.append(f'{n} of {len(rules)} checks had nothing to compare and say nothing either way: findings("{byhand.IDLE}") tells what each lacks')
    unjudged = sum(1 for r in made if r["state"] == "not-run" and "b" in r["v"])
    if unjudged:
        a.notes.append(f"{unjudged} not-run row(s) show two values the atlas could not judge: check them yourself, they are not passes")
    a.notes += sorted({f"for the engineer: {g['reason']}" for g, _ in found if g["rule"] == ordered.RULE and g["state"] == "not-run"})
    seen = set()
    for g, _ in found:
        if counts(g) and (g["rule"], *g["subject"]) not in seen:
            seen.add((g["rule"], *g["subject"]))
            if s:
                parts = {x for x in targets if st.kind_of(x) in ("part", "bom")}
                a.rows += listed(ix.state.store_of(g), g, parts)
            else:
                a.notes.append(f'the differences {identity(g)} counts, one by one: findings("{identity(g)}")')
    if on_a_thing(s):
        texts, notes = byhand.contradictions(ix, s, targets)
        last = next((i for i, r in enumerate(a.rows) if isinstance(r, Mapping) and r["state"] == "not-run"), len(a.rows))
        a.rows[last:last] = texts + (byhand.sheet_notes(ix, targets) if s else [])          # before what could not be judged
        a.notes += notes + byhand.left_to_read(ix, s, targets, any(r["state"] == "raised" for r in made))
    if not s:
        a.notes += [f"an old translation, read before trusting its pads: {line}" for line in old_boards(ix.state.primary)]
    first = next((x["fact"] for g, _ in found if g["state"] != "not-run" for x in g["sides"] if x["fact"]), None)
    fact = s and first and ix.state.get(first)
    if fact:
        under = walk_under(ix, Answer("findings", {}, rows=[fact]), image)
        a.walks = under.walks
    if not made:
        what = f"for {s!r}" if s else ""
        a.absent.append(f"finding {what} searched in the store's mismatch ledger for {', '.join(ix.state.image_ids()) or 'the state'}, none")
    then = s if targets else first if s else None        # a rule or a finding's id is no thing `about` holds
    a.next = f'about("{then}")' if then else None
    return a


def old_boards(store: st.Store) -> list[str]:
    """The boards whose drawing or translator changed and that no script could translate again when the store was made."""
    from ..states import LOADED      # states reads the server's stores
    held = Path(store.root) / LOADED if store.root is not None else None
    return st.read_json(held).get("old_boards") or [] if held and held.is_file() else []


def atlas_of(store: st.Store) -> Path:
    """The atlas folder the stores folder lies in: the server writes its records there too."""
    return Path(store.root).parent.parent
