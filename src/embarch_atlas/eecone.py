"""Rules on the supply tree and on a regulator's enable cone: a bus nothing on the board can drive, and a wake or
power-off path that the rail it controls defeats."""
from __future__ import annotations

import collections
import re

from embarch_atlas.eerules import Ctx, OUT_NAME, LOGIC_IN_NAME, direction, live, other_nets, part_addr, supply_in

ENABLE_PIN = re.compile(r"^(N?EN\w*|ENABLE|N?SHDN|N?SHUTDOWN|ON|N?ON|CE|EN/\w+|N?PWRON)$", re.I)
CONE_DEPTH = 14
QUOTE = 160


def bus_no_onboard_source(C: Ctx) -> None:
    name = "a power bus with a consumer has a source on the board"
    C.R.check(name, "chain.json supplies (on-board flag, pass-through switches), connectors and mates, declared power feeds")
    feeds = {}
    sp = C.J.ad / "boards" / "system.json"
    if sp.is_file():
        from embarch_atlas.common import read_json
        for f in read_json(sp).get("power_feeds") or []:
            feeds[f"net:{f.get('board')}:{f.get('net')}"] = f
    for net, s in sorted(C.supplies.items()):
        if s.get("onboard") is not False or not s.get("consumers"):
            continue
        _k, board, nm = net.split(":", 2)
        V = C.views.get(board)
        if V is None:
            continue
        conns = [r for r, _n in V.on_net(nm) if V.parts[r].kind == "connector"]
        through = s.get("pass_through") or []
        if not through and len(conns) < 2:
            continue
        subj = sorted(s.get("nets") or [net])
        C.R.check(name, "", 1, 0)
        C.R.seen("bus-no-onboard-source", subj)
        declared = feeds.get(net) or next((feeds[n] for n in subj if n in feeds), None)
        sev = "error" if declared and declared.get("from") in ("bus",) else "warning"
        quote = f"; the declared answer \"{(declared.get('basis') or '')[:QUOTE]}\" says otherwise: withdraw or confirm it" if sev == "error" else ""
        C.R.cand("bus-no-onboard-source", net,
                 f"{nm} has {len(s['consumers'])} consumer group(s) and nothing on the board puts energy on it: it can only arrive through "
                 f"{', '.join(through + conns) or 'its connectors'}{quote}",
                 [f"chain.json supply {net}: {s.get('basis', '')[:200]}"] + [C.cite(V, r) for r in conns[:2]], name, sev,
                 "a source onto the bus (a one-way switch from an on-board rail), or the engineer's word that it is input-only",
                 subject=subj, values={"pass_through": through, "connectors": conns}, basis="netlist")


def regulators(C: Ctx) -> list[tuple[object, str, list[str], list[str], str | None]]:
    out = []
    by_part = collections.defaultdict(set)
    for net, s in C.supplies.items():
        if s.get("source") and s.get("source_pin"):
            _k, board, nm = net.split(":", 2)
            by_part[(board, s["source_pin"].split("-")[0])].add(nm)
    for (board, ref), rails in sorted(by_part.items()):
        V = C.views.get(board)
        if V is None or ref not in V.parts:
            continue
        ens = [n for n in V.parts[ref].pins if ENABLE_PIN.match((V.pin_name(ref, n) or "").strip())]
        vin = next((V.parts[ref].pins[n] for n in V.parts[ref].pins
                    if re.match(r"^(P?VIN\d*|IN\d*|VCC|VBAT)$", (V.pin_name(ref, n) or ""), re.I)), None)
        if ens:
            out.append((V, ref, ens, sorted(rails), vin))
    return out


def cone(C: Ctx, V, ref: str, en_net: str) -> list[dict]:
    paths = []
    start = (V.label, en_net)
    todo = collections.deque([(V, en_net, [], [], 0)])
    seen = {start}
    while todo:
        W, net, hops, active, depth = todo.popleft()
        if depth > CONE_DEPTH:
            continue
        for r, n in W.on_net(net):
            p = W.parts[r]
            if (W is V and r == ref) or (p.dni and p.kind != "connector") or p.kind == "testpoint":
                continue
            here = hops + [f"{W.label}:{r}"]

            def go(nxt, act=active):
                key = (W.label, nxt)
                if nxt and key not in seen and not W.ground(nxt) and not W.rail(nxt):
                    seen.add(key)
                    todo.append((W, nxt, here, act, depth + 1))

            if W.is_mcu(r):
                paths.append({"origin": "mcu", "at": f"{W.label}:{r}-{n}", "hops": here, "active": active})
            elif p.kind == "connector":
                m = C.J.mate.get((W.label, f"{r}-{n}"))
                if m and m[0] in C.views:
                    FW = C.views[m[0]]
                    fnet = FW.B.net(m[1])
                    if fnet and (m[0], fnet) not in seen:
                        seen.add((m[0], fnet))
                        todo.append((FW, fnet, here, active, depth + 1))
                else:
                    paths.append({"origin": "connector", "at": f"{W.label}:{r}", "hops": here, "active": active})
            elif p.kind == "switch":
                paths.append({"origin": "button", "at": f"{W.label}:{r}", "hops": here, "active": active})
            elif p.kind in ("resistor", "ferrite", "inductor"):
                for o in other_nets(W, r, net):
                    if W.rail(o):
                        paths.append({"origin": "rail", "at": f"{W.label}:{o}", "hops": here, "active": active, "via": p.kind})
                    else:
                        go(o)
            elif p.kind in ("diode", "led") and len(p.pins) != 2:
                for o in other_nets(W, r, net):
                    if W.rail(o):
                        paths.append({"origin": "rail", "at": f"{W.label}:{o}", "hops": here, "active": active, "via": "diode"})
                    else:
                        go(o)
            elif p.kind in ("diode", "led"):
                from embarch_atlas.eerules import _diode_ends
                k, a = _diode_ends(W, r)
                if k == net and a:
                    if W.rail(a):
                        paths.append({"origin": "rail", "at": f"{W.label}:{a}", "hops": here, "active": active, "via": "diode"})
                    else:
                        go(a)
            elif p.kind == "transistor":
                for o in other_nets(W, r, net):
                    if W.rail(o):
                        paths.append({"origin": "rail", "at": f"{W.label}:{o}", "hops": here, "active": active, "via": "switch"})
                    else:
                        go(o)
            elif p.kind == "ic":
                d, _b = direction(C, W, r, n)
                name = (W.pin_name(r, n) or "").strip()
                if d in ("out", "io") or OUT_NAME.match(name):
                    sup = sorted({W.parts[r].pins[x] for x in W.parts[r].pins if W.parts[r].pins.get(x) and supply_in(C, W, r, x)})
                    ins = [x for x in W.parts[r].pins if x != n and (direction(C, W, r, x)[0] == "in"
                                                                      or LOGIC_IN_NAME.match((W.pin_name(r, x) or "").strip()))]
                    if not ins:
                        paths.append({"origin": "ic-output", "at": f"{W.label}:{r}-{n}", "hops": here, "active": active})
                        continue
                    act = active + [{"part": f"{W.label}:{r}", "board": W.label, "ref": r, "supply": sup}]
                    for x in ins:
                        go(W.parts[r].pins.get(x), act)
    return paths


def enable_path(C: Ctx) -> None:
    name = "a wake path does not cross a part powered by the rail it wakes, and a power-off can hold"
    C.R.check(name, "chain.json supplies, the netlist around each regulator's enable pin, pin records or pin names")
    for V, ref, ens, rails, vin in regulators(C):
        for en in ens:
            en_net = V.parts[ref].pins.get(en)
            if not en_net or V.rail(en_net):
                continue
            paths = cone(C, V, ref, en_net)
            reg = part_addr(V, ref)
            C.R.check(name, "", 1, 0)
            C.R.seen("enable-path-power-domain", [reg], "a")
            flagged = set()
            for p in paths:
                if p["origin"] not in ("connector", "button"):
                    continue
                for a in p["active"]:
                    if set(a["supply"]) & set(rails) and a["part"] not in flagged:
                        flagged.add(a["part"])
                        W = C.views[a["board"]]
                        C.R.cand("enable-path-power-domain", f"a:{V.label}:{ref}:{a['part']}",
                                 f"the wake path from {p['at']} to {V.label}:{ref}'s enable ({en_net}) crosses {a['part']}, which takes its power "
                                 f"from {', '.join(sorted(set(a['supply']) & set(rails)))}, the rail {ref} makes: with the rail off, this path "
                                 f"cannot turn it on ({' > '.join(p['hops'][-6:])})",
                                 [C.cite(W, a["ref"]), C.cite(V, ref)], name, "error",
                                 "power the part on the wake path from an always-on rail, or tap the wake signal before it",
                                 subject=[f"hw:{a['part']}", reg], variant="a", marks=[f"hw:{h}" for h in p["hops"]], basis="netlist")
            mcu = [p for p in paths if p["origin"] == "mcu"]
            fed = {f"{V.label}:{vin}"} | {n[4:] for n, s in C.supplies.items()
                                           if any(f.get("net") == f"net:{V.label}:{vin}" for f in s.get("fed_from") or [])}
            back = [p for p in paths if p["origin"] == "rail" and vin and p["at"] in fed and (p["active"] or len(p["hops"]) >= 2)]
            C.R.seen("enable-path-power-domain", [reg], "b")
            if mcu and back:
                b = back[0]
                C.R.cand("enable-path-power-domain", f"b:{V.label}:{ref}",
                         f"{V.label}:{ref}'s enable cone holds an MCU pin ({mcu[0]['at']}) that turns {', '.join(rails)} off, and a turn-on input fed "
                         f"from {vin}, the regulator's own input ({' > '.join(b['hops'][-6:])}): while {vin} is present the rail restarts. "
                         f"Is power-off meant to work then?", [C.cite(V, ref)], name, "warning",
                         "an answer: power-off with the input present is, or is not, required",
                         subject=[reg], variant="b", marks=[f"hw:{h}" for h in b["hops"]], basis="netlist")


def run(J, R) -> None:
    C = Ctx(J, R)
    if not C.views:
        return
    bus_no_onboard_source(C)
    enable_path(C)
