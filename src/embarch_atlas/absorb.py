"""The absorb check: is a rework of one revision already in a later one? Deterministic, per operation.

For each operation it asks two questions of the later revision: does its result already hold, and does its pre-state
still hold? Nets are matched by their pins, never by their names, so a renamed net does not hide a fix, and a part a
rework fitted is matched by value and nets whatever its refdes.
"""
from __future__ import annotations

import datetime
from pathlib import Path

from embarch_atlas import boardfiles, hw, overlay

STATES = ("absorbed", "still-needed", "partly", "differs", "gone")


def _pins_of(nl: dict, net: str | None) -> set[str]:
    n = overlay.net_named(nl, net) if net else None
    return set((nl.get("nets") or {}).get(n, {}).get("pins") or []) if n else set()


def _net_of_pins(later: dict, pins: set[str]) -> str | None:
    best, k = None, 0
    for name, N in (later.get("nets") or {}).items():
        m = len(pins & set(N.get("pins") or []))
        if m > k:
            best, k = name, m
    return best


def _part(nl: dict, ref: str) -> dict | None:
    return (nl.get("components") or {}).get(ref)


def _fitted_match(later: dict, value, nets: set[str]) -> str | None:
    for ref, c in (later.get("components") or {}).items():
        if c.get("dni") or overlay.norm_value(c.get("value")) != overlay.norm_value(value):
            continue
        if {(P or {}).get("net") for P in (c.get("pins") or {}).values()} == nets:
            return ref
    return None


def op_state(base: dict, later: dict, op: dict) -> tuple[str, str]:
    """-> (absorbed, needed, gone or differs, what holds) for one operation of a rework of `base`, judged on `later`."""
    k = op["op"]
    exp = op.get("expect") or {}
    if k in ("value", "swap"):
        c = _part(later, op["ref"])
        if c is None:
            return "gone", f"{op['ref']} is not in the later revision"
        want = {f: op.get(f) for f in ("value", "mpn") if op.get(f) is not None}
        if all(overlay.norm_value(c.get(f)) == overlay.norm_value(v) for f, v in want.items()):
            return "absorbed", f"{op['ref']} is {c.get('value') or c.get('mpn')} in the later revision"
        pre = {f: exp.get(f) for f in ("value", "mpn") if exp.get(f) is not None}
        if pre and all(overlay.norm_value(c.get(f)) == overlay.norm_value(v) for f, v in pre.items()):
            return "needed", f"{op['ref']} is still {c.get('value') or c.get('mpn')}"
        return "differs", f"{op['ref']} is {c.get('value') or c.get('mpn')}, neither the rework's {want} nor its pre-state {pre}"
    if k == "dnp":
        c = _part(later, op["ref"])
        if c is None or c.get("dni"):
            return "absorbed", f"{op['ref']} is {'absent' if c is None else 'not fitted'} in the later revision"
        return "needed", f"{op['ref']} is still fitted"
    if k == "fit" and not op.get("new"):
        c = _part(later, op["ref"])
        if c is None:
            return "gone", f"{op['ref']} is not in the later revision"
        return ("absorbed", f"{op['ref']} is fitted") if not c.get("dni") else ("needed", f"{op['ref']} is still not fitted")
    if k == "fit":
        n = op["new"]
        nets = {_net_of_pins(later, _pins_of(base, net)) for net in n["pins"].values()}
        ref = _fitted_match(later, n.get("value"), nets)
        if ref:
            return "absorbed", f"{ref} ({n.get('value')}) joins the same nets in the later revision"
        return ("needed", f"no fitted {n.get('value')} on those nets") if _part(later, op["ref"]) is None else \
            ("differs", f"{op['ref']} exists in the later revision with other nets or value")
    if k == "cut":
        left = _pins_of(base, op["net"]) - set(op["isolate"])
        later_pins = {f"{r}-{p}" for r, c in (later.get("components") or {}).items() for p in (c.get("pins") or {})}
        left &= later_pins
        if not left:
            return "gone", f"no pin of {op['net']} beside the cut is in the later revision"
        iso_nets = {overlay.pin_net(later, p)[1] for p in op["isolate"]}
        left_nets = {overlay.pin_net(later, p)[1] for p in left}
        if not (iso_nets - {None}) & left_nets:
            return "absorbed", f"{', '.join(op['isolate'])} share no net with the rest of {op['net']}"
        if all(overlay.pin_net(later, p)[1] in left_nets for p in op["isolate"]):
            return "needed", f"{', '.join(op['isolate'])} are still on {op['net']}"
        return "differs", f"{op['net']} is split another way in the later revision"
    if k == "wire":
        nets = set()
        for j in op["join"]:
            ok, n = overlay.pin_net(later, j)
            if ok:
                nets.add(n)
            else:
                nets.add(_net_of_pins(later, _pins_of(base, j)))
        if None not in nets and len(nets) == 1:
            return "absorbed", f"{' and '.join(op['join'])} are one net in the later revision"
        pre = [p for p, want in exp.items() if "-" in p]
        if pre and all(overlay.pin_net(later, p)[0] and overlay.pin_net(later, p)[1] is None for p in pre):
            return "needed", f"{', '.join(pre)} still unconnected"
        if not pre and len(nets) > 1:
            return "needed", f"{' and '.join(op['join'])} are still apart"
        return "differs", f"{' and '.join(op['join'])} are joined another way"
    return "note", "a note: nothing to compare"


def check(base: dict, later: dict, ops: list[dict]) -> dict:
    rows = [(i, *op_state(base, later, op)) for i, op in enumerate(ops) if op["op"] != "note"]
    kinds = {s for _i, s, _h in rows}
    if not rows:
        state = "still-needed"
    elif kinds == {"absorbed"}:
        state = "absorbed"
    elif kinds == {"needed"}:
        state = "still-needed"
    elif kinds == {"gone"}:
        state = "gone"
    elif "differs" in kinds:
        state = "differs"
    else:
        state = "partly"
    return {"state": state, "evidence": [{"op": i, "result": s, "holds": h} for i, s, h in rows]}


def later_revisions(ad: Path, label: str, rev: str) -> list[str]:
    rs = boardfiles.revisions(ad, label)
    return rs[rs.index(rev) + 1:] if rev in rs else []


def refresh(ad: Path, date: str | None = None) -> list[str]:
    """Recompute every rework's state on every later revision of its board; write only what changed."""
    from embarch_atlas import rework as rwmod
    lines = []
    for label in boardfiles.labels(ad):
        rws = hw.reworks(ad, label)
        changed = False
        for r in rws:
            later = later_revisions(ad, label, r.get("base"))
            if not later:
                continue
            base_nl, _ = hw.base_board(ad, label, r["base"])
            revs = r.setdefault("revisions", {})
            for rev in later:
                if (revs.get(rev) or {}).get("state") == "carried":
                    continue
                nl, _ = hw.base_board(ad, label, rev)
                res = check(base_nl, nl, r["ops"])
                cur = revs.get(rev) or {}
                if cur.get("state") != res["state"] or cur.get("evidence") != res["evidence"]:
                    revs[rev] = {"state": res["state"], "evidence": res["evidence"],
                                 "checked": date or datetime.date.today().isoformat(), "prov": "deterministic"}
                    changed = True
                lines.append(f"{r['id']} on rev {rev}: {res['state']}")
        if changed:
            rwmod.write_reworks(ad, label, rws)
    return lines


def carry(ad: Path, rid: str, to: str) -> dict:
    from embarch_atlas import rework as rwmod
    label, rws, r = rwmod._find(ad, rid)
    if to not in later_revisions(ad, label, r.get("base")):
        raise rwmod.ReworkError(f"rev {to} is not a later revision of board {label} than {r.get('base')}")
    base_nl, _ = hw.base_board(ad, label, r["base"])
    nl, _ = hw.base_board(ad, label, to)
    res = check(base_nl, nl, r["ops"])
    if res["state"] not in ("still-needed", "partly"):
        raise rwmod.ReworkError(f"{rid} is {res['state']} on rev {to}: nothing to carry")
    needed = {e["op"] for e in res["evidence"] if e["result"] == "needed"}
    ops = [op for i, op in enumerate(r["ops"]) if i in needed or op["op"] == "note"]
    slug = f"{rid.split(':')[2]}-{to.lower()}"
    new = {**{k: v for k, v in r.items() if k not in ("fp", "changed", "revisions", "supersedes", "basis")},
           "id": f"rw:{label}:{slug}", "base": to, "ops": ops, "supersedes": [],
           "status": r.get("status"), "fp": overlay.fingerprint(nl, ops), "revisions": {to: {"state": "applies"}}}
    if r.get("status") != "confirmed":
        new.pop("fp")
    r.setdefault("revisions", {})[to] = {"state": "carried", "evidence": res["evidence"], "checked": datetime.date.today().isoformat(),
                                        "prov": "engineer-declared"}
    rwmod.write_reworks(ad, label, [x for x in rws if x["id"] != new["id"]] + [new])
    return new
