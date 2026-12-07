from __future__ import annotations

from pathlib import Path
from typing import Any

from . import common, interfaces
from .inventory import natural_key

ENGINEER_PROV = interfaces.ENGINEER_PROV


def _net_of(nl: dict[str, Any], pin_id: str) -> str | None:
    ref, _, num = pin_id.split(":", 1)[1].rpartition("-")
    return ((nl.get("components") or {}).get(ref, {}).get("pins") or {}).get(num, {}).get("net")


def _owners(group_docs: dict[str, dict | None]) -> dict[tuple[str, str], str]:
    out = {}
    for board, doc in group_docs.items():
        for g in (doc or {}).get("groups") or []:
            for m in g.get("members") or []:
                if not m.get("missing"):
                    out[(board, m["ref"])] = g["id"]
    return out


def _entries(sysj: dict) -> list[dict]:
    declared = [e for e in sysj.get("interfaces") or [] if e.get("kind", "board-to-board") in ("board-to-board", "unit-to-unit")]
    ids = {e.get("id") for e in declared}
    proposed = [e for e in sysj.get("proposed") or [] if e.get("kind") == "unit-to-unit" and e.get("id") not in ids]
    return declared + proposed


def _side(board: str, refs: list[str], far_board: str, far_refs: list[str], unit: str, mate: str, pid: str,
          nets: list[dict], e: dict, owners: dict) -> dict:
    far = f"board {far_board} {', '.join(far_refs)}"
    label = f"→ {far}" if unit == "same" else f"→ another module, {far}"
    prov = e.get("prov") or "deterministic"
    return {"id": pid, "board": board, "refs": refs, "kind": "board" if unit == "same" else "module", "mate": mate,
            "far": {"board": far_board, "refs": far_refs, "unit": unit}, "label": label, "nets": nets,
            "groups": sorted({owners[(board, r)] for r in refs if (board, r) in owners}),
            "interface": e.get("id"), "prov": prov,
            "status": "confirmed" if prov in ENGINEER_PROV else "proposed",
            "note": e.get("note") or None,
            "confirm_cmd": None if prov in ENGINEER_PROV or unit != "same" else
            f"embarch-atlas declare-interface {board}:{refs[0]} {far_board}:{far_refs[0]} --pin-map <contact:contact>"}


def build(ad: Path, group_docs: dict[str, dict | None]) -> list[dict]:
    path = Path(ad) / "boards" / "system.json"
    if not path.is_file():
        return []
    try:
        sysj = common.read_json(path)
        nls = interfaces.load_netlists(Path(ad))
    except (OSError, ValueError):
        return []
    owners = _owners(group_docs)
    out: list[dict] = []
    for e in _entries(sysj):
        if e.get("kind", "board-to-board") == "board-to-board":
            a, b = str(e.get("a") or ""), str(e.get("b") or "")
            if ":" not in a or ":" not in b:
                continue
            (la, ra), (lb, rb) = a.split(":", 1), b.split(":", 1)
            if la not in nls or lb not in nls:
                continue
            pairs = interfaces.interface_pairs(e, nls)
            nets_a = _crossing(pairs, nls, la, lb, flip=False)
            nets_b = _crossing(pairs, nls, la, lb, flip=True)
            pa, pb = f"portal:{la}:{ra}", f"portal:{lb}:{rb}"
            out.append(_side(la, [ra], lb, [rb], "same", pb, pa, nets_a, e, owners))
            out.append(_side(lb, [rb], la, [ra], "same", pa, pb, nets_b, e, owners))
        else:
            la, lb = str(e.get("a") or ""), str(e.get("b") or "")
            pairs = [(p["a"], p["b"]) for p in e.get("pairs") or [] if p.get("a") and p.get("b")]
            if not pairs or la not in nls or lb not in nls:
                continue
            refs_a = sorted({p.split(":", 1)[1].rpartition("-")[0] for p, _q in pairs}, key=natural_key)
            refs_b = sorted({q.split(":", 1)[1].rpartition("-")[0] for _p, q in pairs}, key=natural_key)
            pa, pb = f"portal:{la}:{refs_a[0]}", f"portal:{lb}:{refs_b[0]}"
            out.append(_side(la, refs_a, lb, refs_b, "another", pb, pa, _crossing(pairs, nls, la, lb, flip=False), e, owners))
            out.append(_side(lb, refs_b, la, refs_a, "another", pa, pb, _crossing(pairs, nls, la, lb, flip=True), e, owners))
    return out


def _crossing(pairs: list[tuple[str, str]], nls: dict, la: str, lb: str, flip: bool) -> list[dict]:
    seen, out = set(), []
    for p, q in pairs:
        here, there = (q, p) if flip else (p, q)
        hb, tb = (lb, la) if flip else (la, lb)
        n_here, n_there = _net_of(nls[hb], here), _net_of(nls[tb], there)
        if not n_here or (n_here, n_there) in seen:
            continue
        seen.add((n_here, n_there))
        out.append({"net": f"net:{hb}:{n_here}", "far": f"net:{tb}:{n_there}" if n_there else None})
    return sorted(out, key=lambda x: x["net"])


def claimed_groups(portals: list[dict], group_docs: dict[str, dict | None]) -> dict[str, str]:
    """Groups a portal stands in for: no home, no serves, every anchor one of the portal's connectors."""
    out = {}
    for p in portals:
        refs = set(p["refs"])
        for g in (group_docs.get(p["board"]) or {}).get("groups") or []:
            if g["id"] in p["groups"] and not g.get("home") and not g.get("serves") and set(g.get("anchors") or []) <= refs:
                out[g["id"]] = p["id"]
    return out
