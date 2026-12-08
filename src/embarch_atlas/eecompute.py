"""Electrical rules that compute a number from records the atlas already holds and compare it with another source:
a regulator's set point with its claims and its consumers, a battery chain with its cell, a requirement's limit with
the part that senses it. An input that does not resolve writes a not-run row, never a pass."""
from __future__ import annotations

import collections
import re

from embarch_atlas.eerules import Ctx, live, other_nets, part_addr, pin_addr, supply_in
from embarch_atlas.join import _read_source, ohms
from embarch_atlas.mismatch import rail_volts
from embarch_atlas.roles import FB_PIN

CLAIM_DELTA = 0.10
SPAN_MIN = 0.10
TOLERANCE_DEFAULT = 0.01
TOL_CODE = {"B": 0.001, "C": 0.0025, "D": 0.005, "F": 0.01, "G": 0.02, "J": 0.05}
VOLT_IN_TEXT = re.compile(r"(?:about|approx\.?|~|≈|around|set)?\s*(\d+(?:\.\d+)?)\s*V\b", re.I)
PDF_IN_TEXT = re.compile(r"([A-Za-z0-9_.\- ]+?\.pdf)", re.I)
COMMENT = re.compile(r"/\*(.*?)\*/|//([^\n]*)", re.S)
EVENT_PIN = re.compile(r"^(INT\d*|N?IRQ\w*|DRDY\w*|DRY|EOC|ALERT\w*|N?ALRT|RDY|DATA_?READY)$", re.I)
EVENT_DESC = re.compile(r"interrupt|data[- ]ready|end of conversion|alert", re.I)
ACTION = re.compile(r"\b(deflat\w*|vent\w*|releas\w*|isolat\w*|cut (?:off )?power|shut ?off|power off|disconnect\w*)\b", re.I)
ACTOR = {"deflat": re.compile(r"valve|solenoid|vent", re.I), "vent": re.compile(r"valve|solenoid|vent", re.I),
         "releas": re.compile(r"valve|solenoid|relay|release", re.I),
         "isolat": re.compile(r"relay|switch|isolat|mosfet|fet\b|load switch", re.I),
         "cut": re.compile(r"relay|switch|mosfet|fet\b|load switch|fuse", re.I), "shut": re.compile(r"relay|switch|mosfet|load switch", re.I),
         "power": re.compile(r"relay|switch|mosfet|load switch", re.I), "disconnect": re.compile(r"relay|switch|mosfet|load switch", re.I)}
PRESSURE = {"psi": 51.7149, "mmhg": 1.0, "kpa": 7.50062, "pa": 0.00750062, "bar": 750.062, "mbar": 0.750062, "inh2o": 1.86832,
            "cmh2o": 0.735559}
QUANTITY_IN_TEXT = re.compile(r"(\d+(?:\.\d+)?)\s*(psi|mmHg|kPa|Pa|mbar|bar|inH2O|cmH2O)\b", re.I)
HISTORY_NOTE = re.compile(r"\b(POC|prototype \d|history|not a .* target|earlier|previous)\b", re.I)
CELL_SYMS = {"charge_v": re.compile(r"max(imum)? charge voltage|charge voltage", re.I),
             "cutoff_v": re.compile(r"cut-?off voltage", re.I),
             "charge_i": re.compile(r"max(imum)? charge current", re.I),
             "discharge_i": re.compile(r"^max(imum)? discharge current$|max(imum)? (peak )?discharge current", re.I)}
CHARGER_PROPS = {"charge_v": ("constant-charge-voltage-max-microvolt", 1e-6), "charge_i": ("constant-charge-current-max-microamp", 1e-3),
                 "discharge_i": ("battery-discharge-current-limit-milliamp", 1.0), "cutoff_v": ("battery-undervoltage-lockout-millivolt", 1e-3)}


def limits(C: Ctx, board: str, ref: str) -> list[tuple[str, dict]]:
    out = []
    for d in C.J.part_docs.get((board, ref), []):
        out += [(d, r) for r in C.J.docs.records(d, "limit")]
    return out


def for_mpn(recs: list[tuple[str, dict]], mpn: str | None) -> list[tuple[str, dict]]:
    m = (mpn or "").upper()
    keep = []
    for d, r in recs:
        cond = str(r.get("cond") or "")
        if r.get("group") == "other" or re.fullmatch(r"[A-Z0-9.\-]{4,}", cond.upper() or "-"):
            if cond and cond.upper().replace(".", "") not in m.replace(".", "") and not m.startswith(cond.upper()):
                continue
        keep.append((d, r))
    return keep


def num(r: dict, k: str) -> float | None:
    v = r.get(k)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def tol(C: Ctx, board: str, ref: str) -> tuple[float, bool]:
    row = (C.views[board].bom or {}).get(ref) or {}
    t = row.get("tolerance")
    m = re.search(r"([\d.]+)\s*%", str(t or ""))
    if m:
        return float(m[1]) / 100, True
    mpn = (C.views[board].parts[ref].mpn or "").upper()
    m = re.match(r"^(RC|ERJ|CRCW|CPF|ERA|RT|AC)\w*?(\d{4})?([BCDFGJ])", mpn)
    if m and m[3] in TOL_CODE:
        return TOL_CODE[m[3]], True
    return TOLERANCE_DEFAULT, False


def vref_record(C: Ctx, board: str, ref: str) -> tuple[str, dict] | None:
    cands = [(d, r) for d, r in limits(C, board, ref) if r.get("unit") == "V" and (
        str(r.get("sym") or "").upper().startswith(("VREF", "VFB")) or re.search(r"feedback voltage|reference voltage", str(r.get("param") or ""), re.I))]
    cands.sort(key=lambda x: (0 if "pwm" in str(x[1].get("cond") or "").lower() or "pwm" in x[1]["id"].lower() else 1,
                              0 if num(x[1], "typ") is not None and num(x[1], "max") is not None else 1))
    return cands[0] if cands else None


def supply_limits(C: Ctx, board: str, ref: str, pin_name: str) -> dict[str, tuple[float | None, float | None, str]]:
    want = re.sub(r"[^A-Z0-9]", "", pin_name.upper())
    out = {}
    for d, r in limits(C, board, ref):
        if r.get("unit") != "V":
            continue
        text = re.sub(r"[^A-Z0-9 ]", " ", f"{r.get('sym') or ''} {r.get('param') or ''}".upper())
        if want not in text.replace(" ", "") and want not in text.split():
            continue
        g = r.get("group")
        key = "abs" if g == "abs" else "rec" if g in ("recommended", "ec") else None
        if key and key not in out:
            out[key] = (num(r, "min"), num(r, "max"), r["id"])
    return out


def output_net(C: Ctx, V, ref: str) -> str | None:
    for n, net in V.parts[ref].pins.items():
        rec = C.record(V, ref, n) or {}
        name = (V.pin_name(ref, n) or "").upper()
        if rec.get("flow") == "source" or re.match(r"^V?OUT\d*$", name):
            return net
    return None


def follow(C: Ctx, V, net: str) -> list[tuple[object, str, str]]:
    out = [(V, r, n) for r, n in live(V, net)]
    seen = {(V.label, net)}
    for r, n in list(live(V, net)):
        if V.parts[r].kind != "connector":
            continue
        m = C.J.mate.get((V.label, f"{r}-{n}"))
        if m and m[0] in C.views and (m[0], C.views[m[0]].B.net(m[1])) not in seen:
            FV = C.views[m[0]]
            fnet = FV.B.net(m[1])
            seen.add((m[0], fnet))
            out += [(FV, x, y) for x, y in live(FV, fnet) if f"{x}-{y}" != m[1]]
    return out


def dts_comments(C: Ctx) -> list[tuple[str, int, str]]:
    stamp = C.stamp or {}
    files = sorted(set((stamp.get("build") or {}).get("from_worktree", {}).get("dts_inputs_in_worktree") or []))
    out = []
    for f in files:
        text = _read_source(stamp, C.J.ad, f) if stamp else None
        if not text:
            continue
        for m in COMMENT.finditer(text):
            body = " ".join((m[1] or m[2] or "").replace("*", " ").split())
            out.append((f, text.count("\n", 0, m.start()) + 1, body))
    return out


def regulator_setpoint(C: Ctx) -> dict[tuple[str, str], tuple[float, float, float]]:
    name = "a regulator's computed output agrees with its claims and its consumers"
    C.R.check(name, "netlist, BOM values and tolerances, the reference record, consumers' supply records, devicetree comments")
    rails = {}
    comments = dts_comments(C)
    for lab, V in C.views.items():
        for ref, p in sorted(V.parts.items()):
            if p.kind != "ic" or p.dni:
                continue
            fb = next((n for n in p.pins if FB_PIN.match((V.pin_name(ref, n) or "").strip())), None)
            if fb is None:
                continue
            subj = [part_addr(V, ref)]
            vr = vref_record(C, lab, ref)
            out = output_net(C, V, ref)
            fbnet = p.pins.get(fb)
            if not vr or not out or not fbnet:
                C.R.not_run.append({"check": name, "why": f"{lab}:{ref} ({p.mpn}): " + (
                    "no feedback reference record" if not vr else "no output pin found")})
                continue
            rs = [r for r, _n in live(V, fbnet) if V.parts[r].kind == "resistor"]
            top = [r for r in rs if out in other_nets(V, r, fbnet)]
            bot = [r for r in rs if any(V.ground(o) for o in other_nets(V, r, fbnet))]
            inj = [r for r in rs if r not in top and r not in bot]
            if len(top) != 1 or len(bot) != 1 or len(inj) > 1:
                C.R.not_run.append({"check": name, "why": f"{lab}:{ref}: the feedback node is not a two-resistor divider with at most one branch"})
                continue
            C.R.check(name, "", 1, 0)
            C.R.seen("regulator-setpoint-vs-claim", subj)
            rt, rb = ohms(V.parts[top[0]].value), ohms(V.parts[bot[0]].value)
            vref = vr[1]
            typ = num(vref, "typ") or num(vref, "nom")
            lo, hi = num(vref, "min") or typ, num(vref, "max") or typ
            if not rt or not rb or typ is None:
                C.R.not_run.append({"check": name, "why": f"{lab}:{ref}: a divider value or the reference's typical value is absent"})
                continue
            tt, _ = tol(C, lab, top[0])
            tb, _ = tol(C, lab, bot[0])
            states = {"released": (None, None)}
            ri, ctl = None, None
            if inj:
                ri = ohms(V.parts[inj[0]].value)
                node = next(iter(other_nets(V, inj[0], fbnet)), None)
                series = [r for r, _n in live(V, node) if V.parts[r].kind == "resistor" and r != inj[0]
                          and not any(V.ground(o) for o in other_nets(V, r, node))]
                ctl = node
                if series:
                    ctl = next(iter(other_nets(V, series[0], node)), node)
                    ri = (ri or 0) + (ohms(V.parts[series[0]].value) or 0)
                hi_v = _control_high(C, V, ctl)
                states["control low"] = (0.0, ri)
                if hi_v is not None:
                    states["control high"] = (hi_v, ri)

            def vout(vref_v, rtop, rbot, vc, rinj):
                return vref_v + rtop * (vref_v / rbot + ((vref_v - vc) / rinj if vc is not None and rinj else 0))

            table = {}
            for s, (vc, rinj) in states.items():
                t = vout(typ, rt, rb, vc, rinj)
                a = vout(lo, rt * (1 - tt), rb * (1 + tb), vc, rinj)
                b = vout(hi, rt * (1 + tt), rb * (1 - tb), vc, rinj)
                table[s] = (round(min(a, b), 3), round(t, 3), round(max(a, b), 3))
            rails[(lab, out)] = table["released"]
            ev = [C.cite(V, ref), f"{vr[0]} {vref['id']} p{vref.get('p')}: {lo}/{typ}/{hi} V"] + [C.cite(V, r) for r in top + bot + inj]
            hw_reads = [f"hw:{lab}:{r}" for r in [ref] + top + bot + inj] + [f"doc:{vr[0]}"]
            text = "; ".join(f"{s}: {t[1]} V (worst {t[0]} to {t[2]})" for s, t in table.items())
            C.R.cand("regulator-setpoint-vs-claim", f"table:{lab}:{ref}", f"{lab}:{ref} sets {out} at {text}", ev, name, "info",
                     "the computed table, printed always", subject=subj, variant="table", values={"table": table, "out": out},
                     basis="records", reads=hw_reads)
            worst = max(t[2] for t in table.values())
            judged = set()
            for FV, cref, cn in follow(C, V, out):
                if cref == ref or FV.parts[cref].kind != "ic" or (FV.label, cref) in judged or not supply_in(C, FV, cref, cn):
                    continue
                judged.add((FV.label, cref))
                pname = FV.pin_name(cref, cn) or cn
                lim = supply_limits(C, FV.label, cref, pname)
                for key, sev, word in (("abs", "error", "absolute maximum"), ("rec", "warning", "recommended maximum")):
                    if key in lim and lim[key][1] is not None and worst > lim[key][1]:
                        C.R.cand("regulator-setpoint-vs-claim", f"{key}:{lab}:{ref}:{FV.label}:{cref}",
                                 f"{lab}:{ref} can set {out} to {worst} V worst case, above {FV.label}:{cref} {pname}'s {word} of {lim[key][1]} V",
                                 ev + [f"{lim[key][2]}"], name, sev, "the divider, or a consumer rated for the rail",
                                 subject=subj + [pin_addr(FV, cref, cn)], variant=key, values={"worst_v": worst, "limit_v": lim[key][1]},
                                 basis="records", reads=hw_reads + [f"hw:{FV.label}:{cref}"])
                        break
            claims = _claims(V, ref, top + bot + inj, out, comments)
            rest = table["released"][1]
            for where, v, quote in claims:
                if abs(rest - v) > CLAIM_DELTA * v:
                    C.R.cand("regulator-setpoint-vs-claim", f"claim:{lab}:{ref}",
                             f"{where} says {lab}:{ref}'s output is about {v} V; the divider sets {rest} V with the control released: \"{quote[:120]}\"",
                             ev + [where], name, "warning", "the comment or the divider: one of them describes another board",
                             subject=subj, variant="claim", values={"claim_v": v, "computed_v": rest}, basis="records",
                             reads=hw_reads + [f"fw:{where}"])
                    break
            vmax = _vout_max(C, lab, ref)
            asks = [(s, t) for s, t in table.items() if vmax is not None and t[1] > vmax]
            if asks:
                s, t = asks[0]
                C.R.cand("regulator-setpoint-vs-claim", f"over-max:{lab}:{ref}",
                         f"{lab}:{ref} is asked for {t[1]} V with the control at {s}, above its {vmax} V maximum output: it runs to its limit",
                         ev, name, "warning", "the control's range, or the divider", subject=subj, variant="over-max",
                         values={"asked_v": t[1], "max_v": vmax}, basis="records", reads=hw_reads)
    return rails


def _control_high(C: Ctx, V, net: str | None) -> float | None:
    for r, n in live(V, net):
        if V.is_mcu(r):
            for m, nn in V.parts[r].pins.items():
                v = rail_volts(nn) if nn and re.match(r"^(VDD\w*|VCC\w*)$", (V.pin_name(r, m) or ""), re.I) else None
                if v:
                    return v
    return None


def _vout_max(C: Ctx, board: str, ref: str) -> float | None:
    for _d, r in limits(C, board, ref):
        if r.get("unit") == "V" and r.get("group") in ("recommended", "ec") and re.match(r"^V?OUT", str(r.get("sym") or r.get("id").split(".")[-1]), re.I):
            if num(r, "max") is not None:
                return num(r, "max")
    return None


def _claims(V, ref: str, divider: list[str], out: str, comments: list) -> list[tuple[str, float, str]]:
    names = [ref] + divider
    found = []
    for f, line, body in comments:
        if not any(re.search(rf"(?<![A-Za-z0-9]){re.escape(n)}(?![0-9])", body) for n in names):
            continue
        for m in VOLT_IN_TEXT.finditer(body):
            found.append((f"fw:{f}:{line}", float(m[1]), body))
            break
    return found


def battery_chain(C: Ctx) -> None:
    name = "the protector, the charger and the firmware stay inside the cell's limits"
    C.R.check(name, "the cell's limit records, the protector's variant row and sense resistor, the charger node's properties")
    cell = {}
    cells = {d for d, r in C.J.docs.all_records("limit") if str(r.get("unit") or "").lower() == "mah"}
    for d, r in C.J.docs.all_records("limit"):
        if d not in cells:
            continue
        text = f"{r.get('sym') or ''} {r.get('param') or ''} {str(r.get('id') or '').rsplit('.', 1)[-1].replace('_', ' ')}"
        for k, rx in CELL_SYMS.items():
            if k not in cell and rx.search(text):
                v = num(r, "max") if k != "cutoff_v" else (num(r, "min") or num(r, "nom") or num(r, "typ"))
                if v is not None:
                    cell[k] = (v * (1e-3 if str(r.get("unit")).lower() == "mv" else 1.0), r["id"], d)
    if not cell:
        return
    lines = []
    for lab, V in C.views.items():
        for ref, p in sorted(V.parts.items()):
            if p.kind != "ic" or p.dni:
                continue
            rows = {str(r.get("sym") or "").upper(): (d, r) for d, r in for_mpn(limits(C, lab, ref), p.mpn) if r.get("group") == "other"}
            if not ({"OVP", "UVP"} & set(rows)):
                continue
            rs = _sense(C, V, ref)
            subj = [part_addr(V, ref)]
            if "OVP" in rows and "charge_v" in cell:
                lines.append(("ovp", subj, num(rows["OVP"][1], "nom"), cell["charge_v"][0], ">", "over-voltage threshold", "maximum charge voltage", "V",
                              [rows["OVP"][1]["id"], cell["charge_v"][1]], V, ref))
            if "UVP" in rows and "cutoff_v" in cell:
                lines.append(("uvp", subj, num(rows["UVP"][1], "nom"), cell["cutoff_v"][0], "<", "under-voltage threshold", "cut-off voltage", "V",
                              [rows["UVP"][1]["id"], cell["cutoff_v"][1]], V, ref))
            for sym, k, word in (("OCC", "charge_i", "charge"), ("OCD", "discharge_i", "discharge")):
                if sym in rows and k in cell and rs:
                    trip = abs(num(rows[sym][1], "nom") or 0) * 1e-3 / ohms(V.parts[rs].value) * 1e3
                    lines.append((f"{word}-trip", subj + [part_addr(V, rs)], round(trip, 1), cell[k][0], ">", f"{word} trip current "
                                  f"({abs(num(rows[sym][1], 'nom'))} mV across {rs} {V.parts[rs].value})", f"maximum {word} current", "mA",
                                  [rows[sym][1]["id"], cell[k][1]], V, ref))
    for path, n in sorted((C.J.dt.get("nodes") or {}).items()):
        if "charger" not in path:
            continue
        props = {k: v.get("val") for k, v in (n.get("props") or {}).items()}
        label = (n.get("labels") or [path.rsplit("/", 1)[-1]])[0]
        for k, (prop, scale) in CHARGER_PROPS.items():
            if prop in props and k in cell and isinstance(props[prop], (int, float)):
                v = props[prop] * scale
                op = "<" if k == "cutoff_v" else ">"
                lines.append((f"charger-{prop}", [f"dt:{label}"], round(v, 3), cell[k][0], op, f"{label}.{prop}", CELL_WORD[k],
                              "V" if k.endswith("_v") else "mA", [cell[k][1]], None, None))
    for variant, subj, v, lim, op, what, against, unit, ids, V, ref in lines:
        if v is None:
            continue
        C.R.check(name, "", 1, 0)
        C.R.seen("battery-chain", subj, variant)
        bad = v > lim if op == ">" else v < lim
        if not bad:
            C.R.checks[name]["passed"] += 1
            continue
        sev = "error" if variant.startswith("charger-constant") else "warning"
        C.R.cand("battery-chain", f"{variant}:{','.join(subj)}",
                 f"the {what} is {v} {unit}, {'above' if op == '>' else 'under'} the cell's {against} of {lim} {unit}",
                 ([C.cite(V, ref)] if V else []) + ids, name, sev, "the protector variant, the sense resistor or the charger property, against the cell",
                 subject=subj, variant=variant, values={"value": v, "cell": lim, "unit": unit}, basis="records")


CELL_WORD = {"charge_v": "maximum charge voltage", "charge_i": "maximum charge current", "discharge_i": "maximum discharge current",
             "cutoff_v": "cut-off voltage"}


def _sense(C: Ctx, V, ref: str) -> str | None:
    for n, net in V.parts[ref].pins.items():
        name = (V.pin_name(ref, n) or "").upper()
        if re.match(r"^(CS|V-|VM|SRP|SRN|ISENSE|SENSE)$", name):
            for r, _m in live(V, net):
                if V.parts[r].kind == "resistor" and (ohms(V.parts[r].value) or 9) < 1:
                    return r
    return None


def event_output_unrouted(C: Ctx) -> None:
    name = "an interrupt or data-ready output is routed"
    C.R.check(name, "pin records (dir out, interrupt or data-ready) or pin names, the netlist")
    for lab, V in C.views.items():
        for ref, p in sorted(V.parts.items()):
            if p.kind != "ic" or p.dni or V.is_mcu(ref):
                continue
            for n, net in sorted(p.pins.items()):
                rec = C.record(V, ref, n) or {}
                pname = (V.pin_name(ref, n) or "").strip()
                ev_pin = EVENT_PIN.match(pname) or (EVENT_DESC.search(str(rec.get("desc") or "")) and str(rec.get("dir") or "").lower() in ("out", "io"))
                if not ev_pin:
                    continue
                subj = [pin_addr(V, ref, n)]
                C.R.check(name, "", 1, 0)
                C.R.seen("event-output-unrouted", subj)
                others = [x for x in V.B.net_pins(net) if not x.startswith(f"{ref}-")] if net else []
                if others or (net and (V.ground(net) or V.rail(net))):
                    C.R.checks[name]["passed"] += 1
                    continue
                C.R.cand("event-output-unrouted", f"{lab}:{ref}-{n}",
                         f"{lab}:{ref} pin {n} ({pname}) is an event output on {net or 'no net'}, which reaches nothing: the firmware can only poll the part",
                         [C.cite(V, ref)] + ([f"pin record {rec['id']}"] if rec.get("id") else []), name, "info",
                         "route it to an MCU pin that can interrupt, or say the firmware polls on purpose",
                         subject=subj, basis="records" if rec else "pin-name")


def board_file_cites_stale(C: Ctx) -> None:
    name = "a board file cites the current documents"
    C.R.check(name, "the firmware repo's devicetree comments, atlas.toml board documents, the inventory")
    try:
        from embarch_atlas.build import load_toml
        cfg = load_toml(C.J.ad)
    except (OSError, ValueError, KeyError, ImportError):
        return
    current = {str(b.get("pdf") or "").lower() for b in cfg.get("boards") or [] if b.get("pdf")}
    if not current:
        return
    known = set(current)
    inv = C.J.ad / "inventory" / "manifest.json"
    if inv.is_file():
        from embarch_atlas.common import read_json
        for x in read_json(inv).get("documents") or []:
            if (x.get("kind") or "") == "schematic":
                known.add(str(x.get("file") or "").lower())
    for f, line, body in dts_comments(C):
        for m in PDF_IN_TEXT.finditer(body):
            cited = m[1].strip().split()[-1].strip("()")
            pdf = cited.lower()
            if pdf not in known:
                continue
            C.R.check(name, "", 1, 0)
            C.R.seen("board-file-cites-stale", [f"src:fw:{f}"])
            if pdf in current:
                C.R.checks[name]["passed"] += 1
                continue
            C.R.cand("board-file-cites-stale", f"fw:{f}:{pdf}",
                     f"fw:{f}:{line} cites {cited}, a schematic the atlas no longer reads for this board (it reads {', '.join(sorted(current))}): "
                     f"what the comment says may describe another revision",
                     [f"fw:{f}:{line}", "atlas.toml [[boards]] pdf"], name, "warning",
                     "check the file against the current schematic, then update its header", subject=[f"src:fw:{f}"],
                     values={"cites": cited}, basis="declared")


def stale_driver_in_repo(C: Ctx) -> None:
    name = "the repository's drivers name parts on the board"
    C.R.check(name, "dt.json drivers and drivers not built, every board's part numbers")
    dt = C.J.dt or {}
    built = dt.get("drivers") or {}
    mpns = " ".join((V.parts[r].mpn or "").upper() for V in C.views.values() for r in V.parts if not V.parts[r].dni)
    for compat, files in sorted((dt.get("drivers_not_built") or {}).items()):
        own = [f for f in files if f.startswith("fw:")]
        if not own or compat in built:
            continue
        token = compat.split("_", 1)[-1].upper()
        if not re.search(r"[A-Z]", token) or not re.search(r"\d", token):
            continue
        fam = re.match(r"^([A-Z]+\d+)", token)
        C.R.check(name, "", 1, 0)
        subj = [f"code:{own[0].rsplit('/', 1)[0]}"]
        C.R.seen("stale-driver-in-repo", subj)
        if token in mpns or (fam and fam[1] in mpns):
            C.R.checks[name]["passed"] += 1
            continue
        parts = own[0].split(":", 1)[-1].split("/")
        sub = parts[1] if len(parts) > 2 and parts[0] == "drivers" else None
        peers = sorted(c for c, fs in built.items() if sub and any(f"/{sub}/" in x for x in fs))
        C.R.cand("stale-driver-in-repo", own[0],
                 f"{own[0].rsplit('/', 1)[0]} drives {token}, which no board fits" + (
                     f"; the build compiles {', '.join(peers)} for the same role" if peers else ""),
                 [f"dt.json drivers_not_built {compat}"] + [f"built: {p}" for p in peers[:2]], name, "info",
                 "remove the stale driver and its configuration, or declare the second source", subject=subj, basis="build")


def requirement_limits(C: Ctx) -> None:
    name = "a limit the product must detect is inside the sensing part's range"
    C.R.check(name, "requirement records, features.json links, groups' parts, the parts' range records")
    feats = _feature_parts(C)
    for d, r in C.J.docs.all_records("requirement"):
        text = f"{r.get('text') or ''} {r.get('q') or ''}"
        m = QUANTITY_IN_TEXT.search(text)
        rid = r.get("rid") or r["id"]
        owners = [f for f, info in feats.items() if f"req:{rid}" in info["reqs"]]
        if not m or not owners:
            continue
        value = float(m[1]) * PRESSURE[m[2].lower()]
        for fid in owners:
            for board, ref in feats[fid]["parts"]:
                p = C.views[board].parts[ref]
                for doc, lr in for_mpn(limits(C, board, ref), p.mpn):
                    if lr.get("group") not in ("recommended", "ec") or "range" not in str(lr.get("param") or "").lower():
                        continue
                    unit = str(lr.get("unit") or _unit_in(lr) or "").lower()
                    if unit not in PRESSURE or num(lr, "max") is None:
                        continue
                    top = num(lr, "max") * PRESSURE[unit]
                    subj = [f"req:{rid}", part_addr(C.views[board], ref)]
                    C.R.check(name, "", 1, 0)
                    C.R.seen("requirement-limit-vs-part-range", subj)
                    if value <= top:
                        C.R.checks[name]["passed"] += 1
                        continue
                    hist = bool(HISTORY_NOTE.search(str(r.get("note") or "")))
                    C.R.cand("requirement-limit-vs-part-range", f"{rid}:{board}:{ref}",
                             f"{rid} asks for {m[1]} {m[2]} ({value:.0f} mmHg), above {board}:{ref} ({p.mpn})'s range of {num(lr, 'max')} {lr.get('unit') or unit}"
                             + (": the requirement's section is declared history" if hist else ""),
                             [f"{d} {r['id']} p{r.get('p')}", f"{doc} {lr['id']} p{lr.get('p')}"], name, "info" if hist else "warning",
                             "the requirement, or a sensor whose range covers it", subject=subj,
                             values={"asked_mmhg": round(value, 1), "range_mmhg": round(top, 1)}, basis="records")


def _unit_in(r: dict) -> str | None:
    m = re.search(r"\b(psi|mmHg|kPa|Pa|mbar|bar)\b", str(r.get("q") or ""), re.I)
    return m[1] if m else None


def _feature_parts(C: Ctx) -> dict[str, dict]:
    from embarch_atlas.common import read_json
    out = collections.defaultdict(lambda: {"reqs": set(), "parts": []})
    fp = C.J.ad / "features.json"
    if fp.is_file():
        for f in read_json(fp).get("features") or []:
            out[f["id"]]["reqs"] |= {l["id"] for l in f.get("requirements") or []}
    for lab in C.views:
        gp = C.J.ad / "boards" / lab / "groups.json"
        if not gp.is_file():
            continue
        for g in read_json(gp).get("groups") or []:
            fid = (g.get("home") or {}).get("feature")
            if fid:
                out[fid]["parts"] += [(lab, m["ref"]) for m in g.get("members") or [] if m.get("ref") in C.views[lab].parts]
    return out


def requirement_action(C: Ctx) -> None:
    name = "a required action has a part that performs it"
    C.R.check(name, "shall requirements, features.json links, the feature's parts and their descriptions")
    feats = _feature_parts(C)
    for d, r in C.J.docs.all_records("requirement"):
        if str(r.get("modality") or "").lower() != "shall":
            continue
        text = f"{r.get('text') or ''} {r.get('q') or ''}"
        m = ACTION.search(text)
        rid = r.get("rid") or r["id"]
        owners = [f for f, info in feats.items() if f"req:{rid}" in info["reqs"]]
        if not m or not owners:
            continue
        word = m[1].lower()
        rx = next((v for k, v in ACTOR.items() if word.startswith(k)), None)
        if rx is None:
            continue
        for fid in owners:
            parts = feats[fid]["parts"]
            subj = [f"req:{rid}"]
            C.R.check(name, "", 1, 0)
            C.R.seen("requirement-action-no-part", subj)
            hit = [f"{b}:{x}" for b, x in parts if rx.search(f"{C.views[b].parts[x].desc} {C.views[b].parts[x].mpn or ''}")]
            if hit:
                C.R.checks[name]["passed"] += 1
                continue
            C.R.cand("requirement-action-no-part", f"{rid}:{fid}",
                     f"{rid} requires {m[1]} (\"{text.strip()[:120]}\"), and {fid} holds no part that can perform it "
                     f"({len(parts)} parts searched)", [f"{d} {r['id']} p{r.get('p')}"], name, "warning",
                     "the part that performs it, or the engineer's declared mechanism with its basis", subject=subj,
                     marks=subj + [fid], basis="records")


def part_without_part_number(C: Ctx) -> None:
    name = "a fitted part has a part number or a value"
    C.R.check(name, "netlist, BOM")
    for lab, V in C.views.items():
        for ref, p in sorted(V.parts.items()):
            if p.kind in ("testpoint", "nettie"):
                continue
            C.R.seen("part-without-part-number", [part_addr(V, ref)])
            if p.dni:
                continue
            C.R.check(name, "", 1, 0)
            if p.mpn or p.value:
                C.R.checks[name]["passed"] += 1
                continue
            C.R.cand("part-without-part-number", f"{lab}:{ref}", f"{lab}:{ref} is fitted and has no part number and no value",
                     [C.cite(V, ref)], name, "info", "mark it not fitted, or declare it a mechanical item",
                     subject=[part_addr(V, ref)], basis="bom-line")


def supply_rail_range(C: Ctx, rails: dict) -> None:
    name = "each supply pin's rail is inside the part's supply range"
    C.R.check(name, "the computed rails, rail net names, the parts' supply records")
    for lab, V in C.views.items():
        for ref, p in sorted(V.parts.items()):
            if p.kind != "ic" or p.dni:
                continue
            for n, net in sorted(p.pins.items()):
                if not net or not supply_in(C, V, ref, n):
                    continue
                pname = V.pin_name(ref, n) or n
                lim = supply_limits(C, lab, ref, pname)
                if not lim:
                    continue
                comp = rails.get((lab, net))
                v, how = (comp[2], "computed worst case") if comp else (rail_volts(net), "the net's name")
                if v is None:
                    continue
                subj = [pin_addr(V, ref, n)]
                C.R.check(name, "", 1, 0)
                C.R.seen("supply-rail-vs-part-range", subj)
                bad = None
                if "abs" in lim and lim["abs"][1] is not None and v > lim["abs"][1]:
                    bad = ("error", "absolute maximum", lim["abs"])
                elif "rec" in lim and lim["rec"][1] is not None and v > lim["rec"][1] * 1.0001:
                    bad = ("warning", "recommended maximum", lim["rec"])
                if not bad:
                    C.R.checks[name]["passed"] += 1
                    continue
                sev = bad[0] if comp else "info"
                C.R.cand("supply-rail-vs-part-range", f"{lab}:{ref}-{n}",
                         f"{lab}:{ref} {pname} sits on {net} at {v} V ({how}), above its {bad[1]} of {bad[2][1]} V",
                         [C.cite(V, ref), bad[2][2]], name, sev, "the rail, or a part rated for it", subject=subj,
                         values={"rail_v": v, "limit_v": bad[2][1]}, basis="records")


def run(J, R, stamp: dict | None = None, pins: dict | None = None) -> None:
    C = Ctx(J, R)
    C.stamp = stamp
    if not C.views:
        return
    event_pin_cannot_interrupt(C, pins)
    driver_variant(C)
    rails = regulator_setpoint(C)
    battery_chain(C)
    event_output_unrouted(C)
    board_file_cites_stale(C)
    stale_driver_in_repo(C)
    requirement_limits(C)
    requirement_action(C)
    part_without_part_number(C)
    supply_rail_range(C, rails)
    from embarch_atlas import eenote, eetime
    eetime.run(C)
    eenote.run(C)


IRQ_PROP = re.compile(r"(^|-)(irq|int\d*|interrupt|drdy|alert|alrt|wake)(-|$)|^gpios$", re.I)


def event_pin_cannot_interrupt(C: Ctx, pins: dict | None) -> None:
    name = "an event signal lands on a pin that can interrupt"
    dt = C.J.dt or {}
    if (dt.get("pin_decoder") or "") != "nordic" or not pins:
        return
    C.R.check(name, "the devicetree's GPIO controllers and their GPIOTE links, pin uses, far-end event outputs")
    nodes = dt.get("nodes") or {}
    no_edge = {port for path, port in (dt.get("gpio_controllers") or {}).items()
               if not any(r.get("prop") == "gpiote-instance" for r in (nodes.get(path) or {}).get("refs") or [])}
    if not no_edge:
        return
    for row in pins.get("pins") or []:
        port = row.get("port")
        if not port or port.split(".")[0][1:] not in no_edge:
            continue
        uses = [u for u in row.get("dt") or [] if IRQ_PROP.search(str(u.get("prop") or ""))
                and (u.get("prop") != "gpios" or "gpio-keys" in str(u.get("compat") or "") or "button" in str(u.get("node") or ""))]
        events = [f for f in row.get("far") or [] if f.get("kind") == "part-pin" and EVENT_PIN.match(str(f.get("pin_name") or "").strip())]
        if not uses and not events:
            continue
        subj = [f"pin:{port}"]
        C.R.check(name, "", 1, 0)
        C.R.seen("event-pin-cannot-interrupt", subj)
        armed = any(u.get("irq_armed") for u in uses)
        what = (f"{uses[0]['label']}.{uses[0]['prop']}" if uses else f"{events[0]['board']}:{events[0]['pin']} {events[0].get('pin_name')}")
        sev = "error" if armed else "warning"
        C.R.cand("event-pin-cannot-interrupt", port,
                 f"{port} carries an event signal ({what}) on port {port.split('.')[0][1:]}, whose GPIO controller has no GPIOTE link in the "
                 f"devicetree, so by the devicetree the pin has nothing to raise an edge interrupt with; the build " + ("arms an interrupt on it" if armed else "can only poll it"),
                 [f"DT {u['label']}.{u['prop']} @ {u.get('loc')}" for u in uses[:2]] + [f"net {row.get('net')}"], name, sev,
                 "move the signal to a port with GPIOTE, or declare the poll and its period", subject=subj,
                 variant="poll" if not armed else "armed", basis="build")


FAMILY = re.compile(r"^([A-Z]+)(\d[A-Z0-9]*)$")


def driver_variant(C: Ctx) -> None:
    name = "the driver's compatible names the fitted part's variant"
    C.R.check(name, "the devicetree's okay nodes and compatibles, every board's part numbers")
    fitted = [(lab, r, (V.parts[r].mpn or "").upper()) for lab, V in C.views.items() for r in V.parts if not V.parts[r].dni and V.parts[r].mpn]
    mcu = (C.views[C.J.mcu[0]].parts[C.J.mcu[1]].mpn or "").upper() if C.J.mcu and C.J.mcu[0] in C.views else ""
    for path, n in sorted(((C.J.dt or {}).get("nodes") or {}).items()):
        if not n.get("okay", True) or not n.get("on_bus"):
            continue
        for compat in n.get("compats") or []:
            token = re.sub(r"[^A-Z0-9]", "", compat.split(",", 1)[-1].upper())
            m = FAMILY.match(token)
            if not m or len(m[1]) < 3 or "XX" in token or not re.search(r"\d{3}", token) or (mcu and mcu.startswith(m[1])):
                continue
            fam = m[1]
            same = [(lab, r, mpn) for lab, r, mpn in fitted if mpn.startswith(fam) and FAMILY.match(re.sub(r"[^A-Z0-9]", "", mpn))]
            if not same:
                continue
            label = (n.get("labels") or [path.rsplit("/", 1)[-1]])[0]
            subj = [f"dt:{label}"]
            C.R.check(name, "", 1, 0)
            C.R.seen("driver-variant-vs-fitted-part", subj, "compatible")
            if any(re.sub(r"[^A-Z0-9]", "", mpn).startswith(token) or token.startswith(re.sub(r"[^A-Z0-9]", "", mpn)[:len(token)])
                   for _l, _r, mpn in same):
                C.R.checks[name]["passed"] += 1
                continue
            lab, ref, mpn = same[0]
            V = C.views[lab]
            C.R.cand("driver-variant-vs-fitted-part", f"compatible:{label}",
                     f"{label} binds {compat}, a {token} driver, and the board fits {lab}:{ref} {mpn} of the same family: "
                     f"a driver written for another variant scales every reading by that variant's range and transfer function",
                     [f"devicetree {path}: compatible {compat}", C.cite(V, ref)], name, "warning",
                     "the driver for the fitted variant, or the fitted part the driver names", subject=subj + [part_addr(V, ref)],
                     variant="compatible", values={"compatible": compat, "fitted": mpn}, basis="build")
