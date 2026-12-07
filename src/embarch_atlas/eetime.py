"""`rc-time-vs-requirement`: an RC delay against the duration a requirement asks of the same function.

A node with one series resistor from a rail and one or more capacitors to ground, received by a logic input whose
threshold record exists, has a delay window over the resistor's and capacitors' tolerances and the rail's range
(`rctiming`). A requirement with a duration is the node's when it is linked to the feature that homes the group of a
part on the node: the function is tied by the group, never by a name.
"""
from __future__ import annotations

import re

from embarch_atlas import rctiming
from embarch_atlas.eecompute import _feature_parts
from embarch_atlas.eerules import Ctx, live, other_nets, part_addr

RULE = "rc-time-vs-requirement"
DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|secs?|seconds?)\b", re.I)
UNIT_S = {"ms": 1e-3, "millisecond": 1e-3, "milliseconds": 1e-3}
ASSUMED_R_TOL, ASSUMED_C_TOL = 0.05, 0.2
RAIL_VOLTS = re.compile(r"(\d+)V(\d+)?", re.I)
RAIL_SPREAD = 0.05
WIDE = 2.0
BIG_CERAMIC_F = 4.7e-6


def seconds(m: re.Match) -> float:
    return float(m[1]) * UNIT_S.get(m[2].lower(), 1.0)


def requirements_by_part(C: Ctx) -> dict[tuple[str, str], list[tuple[str, dict, float]]]:
    feats = _feature_parts(C)
    out: dict[tuple[str, str], list[tuple[str, dict, float]]] = {}
    for d, r in C.J.docs.all_records("requirement"):
        text = " ".join(str(x) for x in ([r.get("text")] + (r.get("q") if isinstance(r.get("q"), list) else [r.get("q")])) if x)
        m = DURATION.search(text)
        rid = r.get("rid") or r["id"]
        if not m:
            continue
        for fid, info in feats.items():
            if f"req:{rid}" in info["reqs"]:
                for part in info["parts"]:
                    out.setdefault(part, []).append((rid, r, seconds(m)))
    return out


def rail_range(a, board: str, comps: dict, rail: str) -> tuple[float, float, float, str]:
    try:
        lo, hi, nom, cites, _n = rctiming._rail_range(rctiming._regulators(a, board, comps, rail), rail)
        return lo, hi, nom, cites[0]
    except rctiming.Gap:
        m = RAIL_VOLTS.search(rail)
        if not m:
            raise
        v = float(m[1] + "." + (m[2] or "0"))
        return v * (1 - RAIL_SPREAD), v * (1 + RAIL_SPREAD), v, f"{rail} by its name, {RAIL_SPREAD:.0%} ASSUMED"


def window(C: Ctx, a, lab: str, net: str) -> dict | None:
    V = C.views[lab]
    parts = live(V, net)
    rs = [(r, n) for r, n in parts if V.parts[r].kind == "resistor"]
    cs = [(r, n) for r, n in parts if V.parts[r].kind == "capacitor"]
    rx = [(r, n) for r, n in parts if V.parts[r].kind in ("ic",)]
    if len(rs) != 1 or not cs or not rx:
        return None
    if not all(any(V.ground(o) for o in other_nets(V, r, net)) for r, _n in cs):
        return None
    rref = rs[0][0]
    far = [o for o in other_nets(V, rref, net) if o and not V.ground(o)]
    if len(far) != 1:
        return None
    rail = far[0]
    r_nom = rctiming.parse_resistance(V.parts[rref].value)
    caps = [(r, rctiming.parse_capacitance(V.parts[r].value)) for r, _n in cs]
    if r_nom is None or any(c is None for _r, c in caps):
        raise rctiming.Gap(f"{rref} or a capacitor on {net} has no value the atlas can read")
    bom = {r: (V.bom.get(r) or {}) for r in [rref] + [r for r, _c in caps]}
    r_tol = rctiming.tolerance_fraction(bom[rref].get("tolerance"), r_nom, lambda u: 1.0) or ASSUMED_R_TOL
    c_lo = sum(c * (1 - (rctiming.tolerance_fraction(bom[r].get("tolerance"), c, rctiming._cap_scale) or ASSUMED_C_TOL)) for r, c in caps)
    c_hi = sum(c * (1 + (rctiming.tolerance_fraction(bom[r].get("tolerance"), c, rctiming._cap_scale) or ASSUMED_C_TOL)) for r, c in caps)
    comps = V.B.nl.get("components") or {}
    vlo, vhi, nom, rail_cite = rail_range(a, lab, comps, rail)
    gate, gpin = rx[0]
    thr, thr_cite = rctiming._threshold(a, lab, gate, gpin, V.pin_name(gate, gpin), "VIH", nom)
    tmin, tmax, notes = rctiming.times(r_nom, r_tol, c_lo, c_hi, vlo, vhi, thr, True)
    derate = [r for r, c in caps if c >= BIG_CERAMIC_F]
    return {"tmin": tmin, "tmax": tmax, "rref": rref, "caps": [r for r, _c in caps], "gate": f"{gate}-{gpin}", "rail": rail,
            "cites": [C.cite(V, rref), rail_cite, thr_cite], "derate": derate, "notes": notes}


def run(C: Ctx) -> None:
    from embarch_atlas.query import Atlas
    name = "an RC delay clears the duration its requirement asks"
    C.R.check(name, "netlist, BOM values and tolerances, the receiving pin's threshold record, the rail, requirement records "
                    "linked to the feature homing the node's group")
    reqs = requirements_by_part(C)
    if not reqs:
        return
    a = Atlas(C.J.ad, C.J.atlas.name)
    for lab, V in C.views.items():
        nets = sorted({n for ref in V.parts for n in V.parts[ref].pins.values() if n and not V.ground(n)})
        for net in nets:
            if not any(V.parts[r].kind == "capacitor" for r, _n in live(V, net)):
                continue
            owners = {rq[0]: rq for r, _n in live(V, net) for rq in reqs.get((lab, r), [])}
            if not owners:
                continue
            try:
                w = window(C, a, lab, net)
            except rctiming.Gap as e:
                C.R.not_run.append({"check": name, "why": f"{lab}:{net}: {e}"})
                continue
            if w is None:
                continue
            subj = sorted(part_addr(V, r) for r in [w["rref"]] + w["caps"])
            for rid, rec, want in sorted(owners.values(), key=lambda x: x[0]):
                C.R.check(name, "", 1, 0)
                C.R.seen(RULE, subj + [f"req:{rid}"])
                outside = want > WIDE * w["tmax"] or want < w["tmin"] / WIDE
                C.R.checks[name]["passed"] += 0 if outside else 1
                fig = (f"{lab}:{w['rref']} with {', '.join(w['caps'])} on {net} reach {w['gate']}'s threshold in "
                       f"{rctiming.fmt_time(w['tmin'])} to {rctiming.fmt_time(w['tmax'])}"
                       + (" (a ceramic of 4.7 µF or more derates under bias: shorter)" if w["derate"] else ""))
                C.R.cand(RULE, f"{lab}:{net}:{rid}", f"{fig}; {rid} asks for {rctiming.fmt_time(want)}",
                         w["cites"] + [f"{rec.get('doc')} {rec.get('id')} p{rec.get('p')}"], name,
                         "warning" if outside else "info", "the network's values against the requirement, or the requirement's "
                         "reading (a minimum, a typical or a firmware action)", subject=subj + [f"req:{rid}"],
                         marks=[part_addr(V, r) for r in [w["rref"]] + w["caps"]],
                         values={"t_min_s": round(w["tmin"], 4), "t_max_s": round(w["tmax"], 4), "required_s": want},
                         basis="records")
