from __future__ import annotations

import collections
import hashlib
import math
import re
from dataclasses import dataclass, field

from .roles import ANCHOR, BoardView, _natural, _pin_flow, _supply_pin

HUB_SIGNAL_NETS = 30
PRIVATE_MAX_ANCHORS = 3
SATELLITE_PASSES = 3
KIND_RANK = {"ic": 0, "transistor": 1, "connector": 2, "crystal": 3}

OUT_PIN = re.compile(r"^N?(V?OUT\w*|TX\w*|INT\w*|IRQ\w*|ALE?RT\w*|DRDY\w*|RDY\w*|EOC|SDO|SO|DO|DOUT\w*|MISO|PG|PGOOD|PWRGD|STAT\w*|FAULT\w*|FLT\w*|CHG|DONE|ACOK)$", re.I)
IN_PIN = re.compile(r"^N?(IN\d*|RX\w*|EN\w*|CE|CS\w*|SS|SCK|SCLK|CLK\w*|SDI|SI|DI|DIN\w*|MOSI|RE?SE?T\w*|RST\w*|SHDN\w*|PWM\w*|SEL\w*|STBY|SLEEP|WAKE\w*|MODE\w*|CTRL\w*|ON|OFF)$", re.I)
BIDIR_PIN = re.compile(r"^(GPIO\w*|IO\d*|SDA\w*|D[+-]|DP|DM|USB_D[PM]|CC\d|SBU\d)$", re.I)
DIR_WORDS = {"in": "in", "input": "in", "out": "out", "output": "out", "io": "bidir", "inout": "bidir", "bidir": "bidir",
             "i/o": "bidir", "od": "out", "open-drain": "out"}


@dataclass
class Draft:
    key: str
    sheet: str | None
    anchors: list[str]
    members: dict[str, str] = field(default_factory=dict)
    basis: list[str] = field(default_factory=list)
    ports: list[dict] = field(default_factory=list)
    internal: list[str] = field(default_factory=list)
    template: str | None = None
    instance: str | None = None
    name: str = ""


class _UF:
    def __init__(self, items):
        self.p = {i: i for i in items}

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            lo, hi = sorted((ra, rb), key=_natural)
            self.p[hi] = lo


def hubs(V: BoardView) -> set[str]:
    out = set()
    mated = {k[1].rsplit("-", 1)[0] for k in V.J.mate if k[0] == V.label}
    for ref, p in V.parts.items():
        if p.kind not in ANCHOR:
            continue
        sig = {n for n in p.pins.values() if V.signal(n)}
        if V.is_mcu(ref) or ref in mated or len(sig) >= HUB_SIGNAL_NETS:
            out.add(ref)
    return out


def net_clusters(V: BoardView) -> list[set[str]]:
    nets = sorted(n for n in V.net_pins if V.signal(n))
    uf = _UF(nets)
    for ref, p in V.parts.items():
        if p.kind in ANCHOR or p.kind == "testpoint":
            continue
        sig = sorted({n for n in p.pins.values() if V.signal(n)}, key=_natural)
        if len(p.pins) == 2 and len(sig) == 2 or (p.kind == "led" and len(sig) > 1):
            for n in sig[1:]:
                uf.union(sig[0], n)
    comp: dict[str, set[str]] = collections.defaultdict(set)
    for n in nets:
        comp[uf.find(n)].add(n)
    return [comp[k] for k in sorted(comp, key=_natural)]


def primary(V: BoardView, anchors: list[str]) -> str:
    return sorted(anchors, key=lambda r: (KIND_RANK.get(V.parts[r].kind, 9), -len(V.parts[r].pins), _natural(r)))[0]


def slug(ref: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", ref.lower()).strip("-")
    return s or "x"


def draft_name(V: BoardView, anchors: list[str]) -> str:
    def one(r):
        p = V.parts[r]
        what = p.mpn or p.value or p.kind
        return f"{what} ({r})"
    ordered = sorted(anchors, key=lambda r: (KIND_RANK.get(V.parts[r].kind, 9), _natural(r)))
    head = " + ".join(one(r) for r in ordered[:3]) + (f" + {len(ordered) - 3} more" if len(ordered) > 3 else "")
    sheet = V.parts[ordered[0]].sheet
    return f"{_sheet_title(sheet)} · {head}" if sheet else head


def _sheet_title(sheet: str | None) -> str:
    return (sheet or "").strip().strip('"').strip()


def led_anchors(V: BoardView, roles: dict[str, dict], hub: set[str]) -> list[str]:
    out = []
    for r, p in V.parts.items():
        if p.kind != "led":
            continue
        of = (roles.get(r) or {}).get("of")
        if not of or of in hub or of not in V.parts or V.parts[of].sheet != p.sheet:
            out.append(r)
    return out


def candidate_groups(V: BoardView, roles: dict[str, dict]) -> dict:
    hub = hubs(V)
    anchors = sorted([r for r, p in V.parts.items() if p.kind in ANCHOR] + led_anchors(V, roles, hub), key=_natural)
    uf = _UF(anchors)
    joined_by: dict[str, list[str]] = collections.defaultdict(list)
    for comp in net_clusters(V):
        touch = sorted({r for n in comp for r, _ in V.anchors_on(n)}, key=_natural)
        if not touch or any(r in hub for r in touch):
            continue
        sheets = {V.parts[r].sheet for r in touch}
        if len(touch) < 2 or len(touch) > PRIVATE_MAX_ANCHORS or len(sheets) != 1:
            continue
        for r in touch[1:]:
            uf.union(touch[0], r)
        joined_by[touch[0]].append(f"private net {', '.join(sorted(comp, key=_natural)[:3])} joins {', '.join(touch)}")
    sets: dict[str, list[str]] = collections.defaultdict(list)
    for r in anchors:
        sets[uf.find(r)].append(r)
    drafts: dict[str, Draft] = {}
    group_of: dict[str, str] = {}
    for root, members in sets.items():
        prim = primary(V, members)
        key = slug(prim)
        sheet = V.parts[prim].sheet
        d = Draft(key, sheet, sorted(members, key=_natural))
        d.basis.append(f"sheet {_sheet_title(sheet) or '(none)'}")
        d.basis.append(f"anchor {prim}" if len(members) == 1 else f"anchors {', '.join(d.anchors)}")
        for r in members:
            d.basis += joined_by.get(r, [])
            d.members[r] = "anchor"
            group_of[r] = key
        drafts[key] = d
    _attach_satellites(V, roles, drafts, group_of)
    _attach_test_points(V, roles, drafts, group_of)
    for d in drafts.values():
        d.name = draft_name(V, d.anchors)
        d.ports, d.internal = ports(V, d, group_of)
    _templates(V, roles, drafts)
    not_grouped = sorted((r for r in V.parts if r not in group_of), key=_natural)
    return {"groups": [drafts[k] for k in sorted(drafts, key=_natural)], "group_of": group_of, "not_grouped": not_grouped,
            "anchors": set(anchors), "hubs": hub}


def _same_sheet(V: BoardView, a: str, b: str) -> bool:
    return V.parts[a].sheet == V.parts[b].sheet


def _attach_satellites(V: BoardView, roles: dict[str, dict], drafts: dict[str, Draft], group_of: dict[str, str]) -> None:
    pending = sorted((r for r, p in V.parts.items() if r not in group_of and p.kind != "testpoint"), key=_natural)
    for ref in list(pending):
        role = roles.get(ref) or {}
        of = role.get("of")
        if of and of in group_of and _same_sheet(V, ref, of):
            group_of[ref] = group_of[of]
            drafts[group_of[of]].members[ref] = f"role: {role['kind']} of {of}"
            pending.remove(ref)
    for _ in range(SATELLITE_PASSES):
        moved = False
        for ref in list(pending):
            pick = _by_shared_nets(V, ref, group_of)
            if pick:
                key, why = pick
                group_of[ref] = key
                drafts[key].members[ref] = why
                pending.remove(ref)
                moved = True
        if not moved:
            break
    for ref in list(pending):
        pick = _by_rail(V, ref, roles, group_of)
        if pick:
            key, why = pick
            group_of[ref] = key
            drafts[key].members[ref] = why
            pending.remove(ref)


def _by_shared_nets(V: BoardView, ref: str, group_of: dict[str, str]) -> tuple[str, str] | None:
    score: collections.Counter = collections.Counter()
    via: dict[str, set[str]] = collections.defaultdict(set)
    for net in V.parts[ref].pins.values():
        if not V.signal(net):
            continue
        for r, _ in V.on_net(net, ref):
            if r in group_of and _same_sheet(V, ref, r) and V.parts[r].kind != "testpoint":
                key = group_of[r]
                if net not in via[key]:
                    score[key] += 1
                    via[key].add(net)
    if not score:
        return None
    best = max(score.values())
    tied = sorted(k for k, v in score.items() if v == best)
    if len(tied) > 1:
        tied = _nearest_groups(V, ref, tied, group_of)
    if len(tied) != 1:
        return None
    key = tied[0]
    return key, f"shares {', '.join(sorted(via[key], key=_natural)[:3])}"


def _nearest_groups(V: BoardView, ref: str, keys: list[str], group_of: dict[str, str]) -> list[str]:
    dist = []
    for k in keys:
        ds = [V.distance(ref, r) for r, g in group_of.items() if g == k]
        dist.append((min(ds) if ds else math.inf, k))
    dist.sort()
    if dist and dist[0][0] < math.inf and (len(dist) == 1 or dist[0][0] < dist[1][0]):
        return [dist[0][1]]
    return keys


def _by_rail(V: BoardView, ref: str, roles: dict[str, dict], group_of: dict[str, str]) -> tuple[str, str] | None:
    keys = set()
    rails = [n for n in V.parts[ref].pins.values() if V.rail(n)]
    if not rails:
        return None
    for supply_only in (True, False):
        for net in rails:
            for r, n in V.anchors_on(net, ref):
                if r in group_of and _same_sheet(V, ref, r) and V.parts[r].kind in ("ic", "transistor") \
                        and (not supply_only or _supply_pin(V, r, n)):
                    keys.add(group_of[r])
        if keys:
            break
    if len(keys) == 1:
        key = next(iter(keys))
        return key, f"every IC on {', '.join(rails)} on this sheet is in this group"
    return None


def _attach_test_points(V: BoardView, roles: dict[str, dict], drafts: dict[str, Draft], group_of: dict[str, str]) -> None:
    hub = hubs(V)
    for ref in sorted((r for r, p in V.parts.items() if p.kind == "testpoint"), key=_natural):
        nets = [n for n in V.parts[ref].pins.values() if n]
        if not nets or V.ground(nets[0]):
            continue
        net = nets[0]
        owners: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
        for r, n in V.on_net(net, ref):
            if r in group_of and V.parts[r].kind != "testpoint":
                owners[group_of[r]].append((r, n))
        if not owners:
            continue
        pick = None
        why = ""
        if len(owners) == 1:
            pick = next(iter(owners))
            why = f"test point on {net}, held by this group only"
        else:
            src = [k for k, pins in owners.items() if any(_drives(V, r, n) for r, n in pins)]
            plain = [k for k in owners if not any(a in hub for a in drafts[k].anchors)]
            if len(src) == 1:
                pick, why = src[0], f"test point on {net}, driven from this group"
            elif len(plain) == 1:
                pick, why = plain[0], f"test point on {net}, the one group besides the MCU or a hub"
            else:
                same = [k for k in owners if drafts[k].sheet == V.parts[ref].sheet]
                if len(same) == 1:
                    pick, why = same[0], f"test point on {net}, the one group on its sheet"
        if pick:
            group_of[ref] = pick
            drafts[pick].members[ref] = why


def _drives(V: BoardView, ref: str, num: str) -> bool:
    if V.parts[ref].kind not in ANCHOR:
        return False
    if _pin_flow(V, ref, num) == "source":
        return True
    return pin_dir(V, ref, num) == "out"


def pin_dir(V: BoardView, ref: str, num: str) -> str | None:
    rec = V.pin_record(ref, num)
    if rec:
        r = rec[1]
        d = str(r.get("dir") or "").lower()
        if d in DIR_WORDS:
            return DIR_WORDS[d]
        if str(r.get("type") or "").lower() in ("od", "open-drain"):
            return "out"
    name = (V.pin_name(ref, num) or "").strip()
    if not name or V.parts[ref].kind not in ("ic",):
        return None
    if BIDIR_PIN.match(name):
        return "bidir"
    if OUT_PIN.match(name):
        return "out"
    if IN_PIN.match(name):
        return "in"
    return None


def ports(V: BoardView, d: Draft, group_of: dict[str, str]) -> tuple[list[dict], list[str]]:
    mine = set(d.members)
    nets: set[str] = set()
    for r in mine:
        nets |= {n for n in V.parts[r].pins.values() if n}
    out, internal = [], []
    for net in sorted(nets, key=_natural):
        if V.ground(net):
            continue
        outside = [(r, n) for r, n in V.on_net(net) if r not in mine and V.parts[r].kind != "testpoint"]
        mated = any((V.label, f"{r}-{n}") in V.J.mate for r, n in V.on_net(net) if r in mine)
        if V.rail(net):
            if any(V.parts[r].kind in ("ic", "transistor", "connector") for r, _ in V.on_net(net) if r in mine):
                out.append({"net": net, "dir": "power", "prov": "deterministic"})
            elif outside:
                out.append({"net": net, "dir": "power", "prov": "deterministic"})
            else:
                internal.append(net)
            continue
        if not outside and not mated:
            internal.append(net)
            continue
        dirs = {pin_dir(V, r, n) for r, n in V.on_net(net) if r in mine and V.parts[r].kind in ANCHOR}
        if not dirs:
            for r, n in V.on_net(net):
                if r in mine and V.parts[r].kind not in ANCHOR and len(V.parts[r].pins) == 2:
                    far = next(x for k, x in V.parts[r].pins.items() if k != n)
                    dirs |= {pin_dir(V, a, m) for a, m in V.on_net(far, r) if a in mine and V.parts[a].kind in ANCHOR}
        dirs.discard(None)
        dirv = None if not dirs else (next(iter(dirs)) if len(dirs) == 1 else "bidir")
        out.append({"net": net, "dir": dirv, "prov": "deterministic"})
    return out, internal


def _templates(V: BoardView, roles: dict[str, dict], drafts: dict[str, Draft]) -> None:
    sig: dict[tuple, list[str]] = collections.defaultdict(list)
    for k, d in drafts.items():
        mpns = tuple(sorted((V.parts[r].mpn or V.parts[r].value or V.parts[r].kind) for r in d.anchors))
        kinds = tuple(sorted((roles.get(r) or {}).get("kind", "-") for r in d.members if r not in d.anchors
                             and V.parts[r].kind != "testpoint"))
        if not kinds and len(d.anchors) == 1 and V.parts[d.anchors[0]].kind == "connector":
            continue
        sig[(mpns, kinds)].append(k)
    for (mpns, _kinds), keys in sig.items():
        if len(keys) < 2:
            continue
        tpl = f"tpl:{slug(mpns[0])}-{hashlib.sha256(repr((mpns, _kinds)).encode()).hexdigest()[:6]}"
        keys = sorted(keys, key=_natural)
        for i, k in enumerate(keys, 1):
            drafts[k].template = tpl
            drafts[k].instance = f"{i} of {len(keys)}"
            drafts[k].basis.append(f"repeats {', '.join(x for x in keys if x != k)}: same anchors and member roles")


def stats(V: BoardView, roles: dict[str, dict], res: dict) -> dict:
    parts = [r for r in V.parts]
    tps = [r for r in parts if V.parts[r].kind == "testpoint"]
    grouped = [r for r in parts if r in res["group_of"]]
    per_sheet = collections.Counter(d.sheet for d in res["groups"])
    sizes = [len(d.members) for d in res["groups"]]
    small = [r for r, p in V.parts.items() if p.kind not in ANCHOR and r not in res["anchors"]]
    return {
        "parts": len(parts), "grouped": len(grouped), "grouped_share": round(len(grouped) / max(1, len(parts)), 3),
        "test_points": len(tps), "test_points_grouped": sum(1 for r in tps if r in res["group_of"]),
        "groups": len(res["groups"]), "sheets": len({V.parts[r].sheet for r in parts}),
        "groups_per_sheet": dict(sorted(collections.Counter(per_sheet.values()).items())),
        "singletons": sum(1 for s in sizes if s == 1), "largest": max(sizes) if sizes else 0,
        "merged": sum(1 for d in res["groups"] if len(d.anchors) > 1),
        "templates": len({d.template for d in res["groups"] if d.template}),
        "roles_unknown_share": round(sum(1 for r in small if r not in roles) / max(1, len(small)), 3),
    }
