from __future__ import annotations

import collections
import hashlib
import json
import re
from pathlib import Path

from . import features, flow as flowmod, groupfile, story as storymod
from .common import read_json, write_json
from .prov import weakest

SCHEMA = 1
FILE = "organize.json"
ROUND_CAP = 7
CONNECTOR_REF = re.compile(r"^(J|P|CN|X|ANT|AE)\d+", re.I)
ENGINEER_PROV = storymod.ENGINEER
DEBUG_NET = re.compile(r"(SWD|SWCLK|SWDIO|SWO|JTAG|TCK|TMS|TDI|TDO|NRST|RESET|BOOT|DEBUG|DBG|PROG)", re.I)
TRANSPORT_PERIPH = re.compile(r"^(RADIO|BLE|BT|USB\w*|OTG\w*|ETH\w*|WIFI\w*|LORA\w*|CAN\d*|FDCAN\d*)$", re.I)
INTERFACE_ROLES = ("button", "indicator")


def path(atlas: Path) -> Path:
    return Path(atlas) / FILE


def read(atlas: Path | None) -> dict | None:
    if not atlas or not path(atlas).is_file():
        return None
    try:
        return read_json(path(atlas))
    except (OSError, ValueError):
        return None


def story_key(ad: Path) -> str | None:
    p = storymod.path(ad)
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12] if p.is_file() else None


class Facts:
    def __init__(self, ad: Path, docs: dict[str, dict], fdoc: dict | None, chain: dict, pins: dict, calls: set[tuple[str, str]],
                 dt: dict, nets: dict, nodes: dict, roles_by_board: dict[str, dict] | None = None, mcu: str | None = None,
                 fl: dict | None = None):
        self.ad = Path(ad)
        self.docs = docs
        self.fdoc = fdoc or {"features": []}
        self.chain = chain
        self.pins = {r["port"]: r for r in pins.get("pins") or [] if r.get("port")}
        self.calls = calls
        self.dt = dt or {}
        self.dt_nodes = self.dt.get("nodes") or {}
        self.label_path = {lab: p for p, n in self.dt_nodes.items() for lab in n.get("labels") or []}
        self.nets = nets or {}
        self.nodes = nodes or {}
        self.roles = roles_by_board or {}
        self.mcu = mcu
        self.flow = fl or {}
        self.groups = {g["id"]: (b, g) for b, d in docs.items() for g in d["groups"]}
        self.galias = {a: g["id"] for b, d in docs.items() for g in d["groups"] for a in g.get("aliases") or []}
        self.feats = {f["id"]: f for f in self.fdoc["features"]}
        self.falias = {a: f["id"] for f in self.fdoc["features"] for a in f.get("aliases") or []}
        self.top = storymod_top(self.fdoc)
        self.periphs = {p["id"]: p for p in chain.get("peripherals") or []}
        from .portals import build as build_portals
        self.portals = {p["id"]: p for p in build_portals(self.ad, docs)}
        self.links = chain.get("groups") or {}

    def group_chain(self, gid: str) -> list[dict]:
        _b, g = self.groups[gid]
        return features.chain_of(self.links, g)

    def resolve(self, at: str, externals: set[str]) -> str | None:
        kind = at.split(":", 1)[0]
        if kind == "grp":
            return at if at in self.groups else self.galias.get(at)
        if kind == "feat":
            return at if at in self.feats else self.falias.get(at)
        if kind == "periph":
            return at if at in self.periphs or at in self.nodes else None
        if kind == "dt":
            key = at[3:]
            return at if key in self.label_path or key in self.dt_nodes else None
        if kind == "ext":
            return at if at in externals else None
        if kind == "portal":
            return at if at in self.portals else None
        return None

    def feature_groups(self, fid: str) -> list[str]:
        fam = {fid} | {f["id"] for f in self.fdoc["features"] if f.get("parent") == fid}
        return sorted(gid for gid, (_b, g) in self.groups.items() if g.get("home") and g["home"]["feature"] in fam)

    def stage_groups(self, at: str | None) -> list[str]:
        if not at:
            return []
        if at.startswith("grp:"):
            return [at]
        if at.startswith("feat:"):
            return self.feature_groups(at)
        if at.startswith("portal:") and at in self.portals:
            return list(self.portals[at]["groups"])
        return []

    def periph_modules(self, pid: str) -> set[str]:
        node = (self.nodes.get(pid) or {}).get("node") or (self.periphs.get(pid) or {}).get("node")
        mods = {e for e in self.nodes.get("_periph_drivers", {}).get(pid, set())}
        if node:
            from .graph import driver_names
            names = driver_names(self.dt)
            for p in self.dt_nodes:
                if p == node or p.startswith(node + "/"):
                    mods |= {m for m in (features.module_for_file(f, names) for f in features._node_files(self.dt, p)) if m}
            under = {f"dt:{lab}" for lab, p in self.label_path.items() if p == node or p.startswith(node + "/")}
            for links in self.links.values():
                for l in links:
                    if l["from"] in under and l["kind"] == "driver":
                        mods.add(l["to"])
        return mods

    def stage_modules(self, at: str | None) -> set[str]:
        if not at:
            return set()
        out: set[str] = set()
        if at.startswith("feat:"):
            fam = [at] + [x["id"] for x in self.fdoc["features"] if x.get("parent") == at]
            for fid in fam:
                out |= {l["id"] for l in (self.feats.get(fid) or {}).get("modules") or [] if not l.get("missing")}
        if at.startswith("periph:"):
            out |= self.periph_modules(at)
        for gid in self.stage_groups(at):
            out |= {l["to"] for l in self.group_chain(gid) if l["to"].startswith("code:") and l["kind"] in features.BASE_KINDS}
        if at.startswith("dt:"):
            for links in self.links.values():
                out |= {l["to"] for l in links if l["from"] == at and l["to"].startswith("code:")}
        return out

    def port_nets(self, gids: list[str]) -> dict[str, str]:
        out = {}
        for gid in gids:
            board, g = self.groups[gid]
            for p in g.get("ports") or []:
                if p.get("dir") != "power":
                    out[f"{board}:{p['net']}"] = gid
        return out

    def pin_links(self, gids: list[str]) -> list[tuple[str, str]]:
        out = []
        for gid in gids:
            for l in self.group_chain(gid):
                if l["kind"] == "pin":
                    out.append((l["from"], l["to"][4:]))
        return out

    def periph_of_pin(self, port: str) -> list[tuple[str, str]]:
        from .supply import periph_of_pin
        names = {p[7:] for p in self.periphs} | {i[7:] for i in self.nodes if isinstance(i, str) and i.startswith("periph:")}
        out = []
        for u in (self.pins.get(port) or {}).get("dt") or []:
            func = u.get("func") if u.get("kind") == "pinctrl" else None
            name = periph_of_pin(port, func, names)
            if name:
                out.append((f"periph:{name}", func or u.get("prop") or "gpio"))
        return out


def storymod_top(fdoc: dict | None) -> dict[str, str]:
    from .supply import _top
    return _top(fdoc)


def supply_hop(F: Facts, ga: list[str], gb: list[str]) -> dict | None:
    for s in F.chain.get("supplies") or []:
        makers = ([s["source"]] if s.get("source") else list(s.get("drivers") or [])) + list(s.get("pass_through") or [])
        for m in makers:
            if m not in ga:
                continue
            hit = next((g for g in s.get("consumers") or [] if g in gb and g != m and g not in (s.get("one_way") or [])), None)
            if hit:
                return {"kind": "supply", "basis": f"{m} drives {s['net'][4:]}, which {hit} takes", "via": [m, hit]}
    return None


def portal_hop(F: Facts, a: str, b: str, a_at: str) -> dict | None:
    p_at, other = (a, b) if a_at.startswith("portal:") else (b, a)
    p = F.portals.get(p_at)
    if not p:
        return None
    hit = sorted(set(p["groups"]) & set(F.stage_groups(other)))
    if hit:
        return {"kind": "portal", "basis": f"{p_at} ({p['label']}) holds the contacts of {hit[0]}, which {other} holds",
                "via": [p_at, hit[0]]}
    if other.startswith("portal:") and other == p.get("mate"):
        return {"kind": "portal", "basis": f"{p_at} mates with {other}", "via": [p_at, other]}
    return None


def origin_feature(F: Facts) -> str | None:
    if not getattr(F, "mcu", None):
        return None
    board, ref = F.mcu.split(":", 1)
    gid = next((g for g, (b, x) in F.groups.items() if b == board and any(m["ref"] == ref for m in x["members"])), None)
    home = (F.groups[gid][1].get("home") or {}).get("feature") if gid else None
    return F.top.get(home, home) if home else None


def shared_modules(F: Facts) -> set[str]:
    cached = getattr(F, "_shared_modules", None)
    if cached is not None:
        return cached
    origin = origin_feature(F)
    owners: dict[str, set[str]] = collections.defaultdict(set)
    for f in (getattr(F, "fdoc", None) or {}).get("features") or []:
        top = F.top.get(f["id"], f["id"])
        for link in f.get("modules") or []:
            if not link.get("missing"):
                owners[link["id"]].add(top)
    out = {m for m, tops in owners.items() if len(tops) > 1 or (origin is not None and origin in tops)}
    F._shared_modules = out
    return out


def hop_blocked(F: Facts, module: str) -> bool:
    return bool(flowmod.INFRA_MODULE.match(module)) or module in shared_modules(F)


def flow_hop(F: Facts, ma: set[str], mb: set[str]) -> dict | None:
    fl = getattr(F, "flow", None) or {}
    if not fl or not ma or not mb:
        return None
    product = {a["id"]: a for a in fl.get("activities") or [] if a.get("reach") == "product" and not hop_blocked(F, a["module"])}
    writes: dict[str, set[str]] = collections.defaultdict(set)
    reads: dict[str, set[str]] = collections.defaultdict(set)
    for aid, a in product.items():
        for s in a.get("steps") or []:
            if s.get("via") == "msg" and s.get("object"):
                (writes if s.get("op") == "write" else reads)[s["object"]].add(aid)
    for obj in sorted(writes):
        for w in sorted(writes[obj]):
            for r in sorted(reads.get(obj, ())):
                mw, mr = product[w]["module"], product[r]["module"]
                if w != r and mw != mr and (mw in ma and mr in mb or mw in mb and mr in ma):
                    return {"kind": "msg", "basis": f"{w} writes {obj}, {r} reads it; both are reached from a product entry",
                            "via": [w, r]}
    reach = fl.get("reach") or {}
    for c in fl.get("calls") or []:
        caller = (c.get("from") or [None])[0]
        if c.get("scope") != "exact" or not caller or hop_blocked(F, caller) or (reach.get(caller) or {}).get("class") != "product":
            continue
        for t in c.get("targets") or []:
            callee = (t.get("to") or [None])[0]
            if not callee or callee == caller or hop_blocked(F, callee) or (reach.get(callee) or {}).get("class") != "product":
                continue
            if caller in ma and callee in mb or caller in mb and callee in ma:
                return {"kind": "api", "basis": f"{c['from'][1]} calls {c['api'][4:]}.{c['slot']} on {t['dt'][3:]}, the one device it can name",
                        "via": [caller, callee]}
    return None


def hop(F: Facts, a: str | None, b: str | None, a_at: str, b_at: str, outputs: set[str], kind: str | None = None) -> dict | None:
    if not a or not b:
        return None
    if a_at.startswith("portal:") or b_at.startswith("portal:"):
        return portal_hop(F, a, b, a_at)
    if a_at.startswith("ext:"):
        for gid in F.stage_groups(b):
            _board, g = F.groups[gid]
            for ref in g.get("anchors") or []:
                if CONNECTOR_REF.match(ref):
                    return {"kind": "connector", "basis": f"{ref} is a connector of {gid}"}
        return None
    if b_at.startswith("ext:"):
        if b in outputs:
            return {"kind": "declared", "basis": f"outputs[] names {b} as a receiver"}
        return None
    ga, gb = F.stage_groups(a), F.stage_groups(b)
    if kind == "power":
        if a.startswith("feat:") and F.top.get(b) == a or b.startswith("feat:") and F.top.get(a) == b:
            return {"kind": "contains", "basis": f"{a} holds {b}" if F.top.get(b) == a else f"{b} holds {a}"}
        return supply_hop(F, ga, gb)
    na, nb = F.port_nets(ga), F.port_nets(gb)
    for net in sorted(set(na) & set(nb)):
        if na[net] != nb[net]:
            return {"kind": "net", "basis": net.split(":", 1)[1], "via": [na[net], nb[net]]}
    for net in sorted(na):
        for mate in (F.nets.get(net) or {}).get("mates") or []:
            if mate in nb:
                return {"kind": "net", "basis": f"{net.split(':', 1)[1]} across the mated connector", "via": [na[net], nb[mate]]}
    for src, dst, groups in ((a, b, ga), (b, a, gb)):
        if not dst.startswith("periph:"):
            continue
        for net, port in F.pin_links(groups):
            for pid, func in F.periph_of_pin(port):
                if pid == dst:
                    return {"kind": "pin", "basis": f"{net.split(':')[-1]} reaches MCU pin {port} ({func})"}
    ma = {m for m in F.stage_modules(a) if not hop_blocked(F, m)}
    mb = {m for m in F.stage_modules(b) if not hop_blocked(F, m)}
    for x in sorted(ma):
        for y in sorted(mb):
            if x != y and ((x, y) in F.calls or (y, x) in F.calls):
                first, second = (x, y) if (x, y) in F.calls else (y, x)
                return {"kind": "caller", "basis": f"{first} calls {second}"}
    reach = collections.defaultdict(set)
    for (x, y) in F.calls:
        reach[x].add(y)
    for m in sorted(reach):
        down = set(reach[m]) | {z for y in reach[m] for z in reach.get(y, ())}
        hit_a, hit_b = sorted(down & ma), sorted(down & mb)
        if hit_a and hit_b and m not in ma | mb and not hop_blocked(F, m):
            return {"kind": "caller", "basis": f"{m} calls into {hit_a[0]} and {hit_b[0]}"}
    by_flow = flow_hop(F, ma, mb)
    if by_flow:
        return by_flow
    if a.startswith("feat:") and F.top.get(b) == a or b.startswith("feat:") and F.top.get(a) == b:
        return {"kind": "contains", "basis": f"{a} holds {b}" if F.top.get(b) == a else f"{b} holds {a}"}
    return None


def physical(F: Facts, source: str, stage: dict, resolved: str | None, power: bool = False) -> dict:
    m = stage.get("medium") or {}
    kind, why = m.get("kind"), ("the engineer names it" if m.get("prov") in ENGINEER_PROV else "drafted") if m.get("kind") else None
    if not kind:
        for gid in F.stage_groups(resolved):
            board, g = F.groups[gid]
            roles = F.roles.get(board) or {}
            if any(((mm.get("role") or roles.get(mm["ref"]) or {}).get("kind")) == "temperature-sense" for mm in g["members"]):
                kind, why = "thermal", f"a temperature-sense part in {gid}"
                break
    if not kind and power:
        for gid in F.stage_groups(resolved):
            _board, g = F.groups[gid]
            ref = next((r for r in g.get("anchors") or [] if CONNECTOR_REF.match(r)), None)
            if ref:
                kind, why = "electrical-contact", f"power enters through the connector {ref} of {gid}"
                break
    out = {"kind": "physical", "basis": f"{source} is the outside source; the quantity reaches {stage['at']} "
                                         + (f"{kind} ({why})" if kind else "by a medium no record names yet")}
    if kind:
        out["medium"] = kind
    return out


def pivot_of(F: Facts, chain: dict, resolved: list[str | None]) -> str | None:
    if chain.get("pivot"):
        return chain["pivot"]
    mcu_group = None
    if F.mcu:
        board, ref = F.mcu.split(":", 1)
        mcu_group = next((gid for gid, (b, g) in F.groups.items() if b == board and any(m["ref"] == ref for m in g["members"])), None)
    mcu_feat = ((F.groups.get(mcu_group) or (None, {}))[1].get("home") or {}).get("feature") if mcu_group else None
    for s, r in zip(chain["stages"], resolved):
        if s["at"].startswith("periph:") or (r and r in (mcu_group, mcu_feat)):
            return s["at"]
    return None


def stage_feature(F: Facts, at: str | None) -> str | None:
    if not at:
        return None
    if at.startswith("feat:"):
        return F.top.get(at, at)
    if at.startswith("grp:"):
        _b, g = F.groups[at]
        h = g.get("home")
        return F.top.get(h["feature"]) if h and h["feature"] in F.top else None
    if at.startswith("periph:"):
        p = F.periphs.get(at) or {}
        if p.get("scope") == "dedicated" and p.get("features"):
            return p["features"][0]["id"]
    return None


def chains_view(F: Facts, story: dict | None) -> list[dict]:
    if not story:
        return []
    externals = {e["id"] for e in story.get("inputs") or []} | {e["id"] for e in story.get("outputs") or []}
    for f in F.fdoc["features"]:
        externals |= {l["id"] for l in f.get("externals") or []}
    outputs = {e["id"] for e in story.get("outputs") or []}
    out = []
    for c in story.get("chains") or []:
        resolved = [F.resolve(s["at"], externals) for s in c["stages"]]
        stages = []
        source = c["stages"][0]["at"] if c["stages"][0]["at"].startswith("ext:") else None
        for k, s in enumerate(c["stages"]):
            if k == 1 and source and not s["at"].startswith("ext:"):
                h = physical(F, source, s, resolved[k], c.get("kind") == "power")
            else:
                h = hop(F, resolved[k - 1], resolved[k], c["stages"][k - 1]["at"], s["at"], outputs, c.get("kind")) if k else None
            stages.append({"at": s["at"], "label": s["label"], "resolved": resolved[k], "missing": resolved[k] is None,
                           "home": stage_feature(F, resolved[k]), "hop": h})
        pivot = pivot_of(F, c, resolved)
        pk = next((k for k, s in enumerate(c["stages"]) if s["at"] == pivot), None)
        side: dict[str, str | None] = {}
        for k, s in enumerate(stages):
            f = s["home"]
            if not f or (pivot and s["at"] == pivot):
                continue
            where = None if pk is None else ("west" if k < pk else "east")
            if f not in side or where == "west":
                side[f] = where
        ats = [s["resolved"] or s["at"] for s in stages]
        out.append({"id": c["id"], "pivot": pivot, "made_at": c.get("made_at"),
                    "loop": bool(c.get("loop")) or len(set(ats)) < len(ats) or (len(ats) > 2 and ats[0] == ats[-1]),
                    "side": dict(sorted(side.items())), "stages": stages})
    return out


def core_set(F: Facts, story: dict | None, views: list[dict]) -> set[str]:
    out = {f for f, t in (story or {}).get("tiers", {}).items() if t.get("tier") == "core"}
    for c, v in zip((story or {}).get("chains") or [], views):
        if c.get("primacy") != "primary" or not c.get("made_at"):
            continue
        labels = [s["label"] for s in c["stages"]]
        if c["made_at"] not in labels:
            continue
        cut = labels.index(c["made_at"])
        out |= {s["home"] for s in v["stages"][:cut + 1] if s["home"]}
    return out


def hints(F: Facts, fid: str) -> list[dict]:
    out = []
    gids = F.feature_groups(fid)
    nets = [p["net"] for gid in gids for p in F.groups[gid][1].get("ports") or []]
    anchors = [(F.groups[gid][0], a) for gid in gids for a in F.groups[gid][1].get("anchors") or []]
    if gids and anchors and all(CONNECTOR_REF.match(a) or a.upper().startswith("TP") for _b, a in anchors) \
            and nets and all(DEBUG_NET.search(n) or n.upper() in ("GND", "VDD_3V3", "3V3", "VCC") for n in nets):
        out.append({"tier": "service", "test": 2, "rule": "its groups are debug or programming headers and test points only"})
    f = F.feats.get(fid) or {}
    reach = [p for p in F.periphs.values() for x in p.get("features") or [] if x["id"] == fid]
    if any(TRANSPORT_PERIPH.match(p["id"][7:]) for p in reach) or f.get("externals"):
        why = "it reaches " + ", ".join(p["id"] for p in reach if TRANSPORT_PERIPH.match(p["id"][7:])) if reach else "it names an external system"
        out.append({"tier": "transport", "test": 4, "rule": why})
    for gid in gids:
        board, g = F.groups[gid]
        roles = F.roles.get(board) or {}
        kinds = {((m.get("role") or roles.get(m["ref"]) or {}).get("kind")) for m in g["members"]}
        if kinds & set(INTERFACE_ROLES) and any(l["kind"] == "pin" for l in F.group_chain(gid)):
            out.append({"tier": "interface", "test": 5, "rule": f"{gid} holds a button or an indicator on an MCU pin"})
            break
    if any(s["source"] in gids and s["scope"] == "shared" for s in F.chain.get("supplies") or []):
        out.append({"tier": "power", "test": 7, "rule": "a group of it sources a shared supply"})
    if F.mcu:
        board, ref = F.mcu.split(":", 1)
        if any(F.groups[gid][0] == board and any(m["ref"] == ref for m in F.groups[gid][1]["members"]) for gid in gids):
            out.append({"tier": "platform", "test": 8, "rule": "it holds the MCU's group"})
    return out


def unused_groups(F: Facts) -> list[str]:
    out = []
    for gid in sorted(F.groups):
        links = F.group_chain(gid)
        pins = [l for l in links if l["kind"] == "pin"]
        if pins and not any(l["kind"] in ("dt", "bind") for l in links):
            out.append(gid)
    return out


def unused_features(F: Facts, idle: set[str]) -> list[str]:
    out = []
    for f in F.fdoc["features"]:
        if f.get("parent"):
            continue
        gids = F.feature_groups(f["id"])
        reaches = any(not l.get("missing") for k in ("modules", "dt") for l in f.get(k) or [])
        if gids and all(g in idle for g in gids) and not reaches:
            out.append(f["id"])
    return out


def build(F: Facts, story: dict | None, atlas_id: str, key: str | None) -> dict:
    views = chains_view(F, story)
    idle = unused_groups(F)
    idle_f = unused_features(F, set(idle))
    tiers = {}
    for f in F.fdoc["features"]:
        if f.get("parent"):
            continue
        t = ((story or {}).get("tiers") or {}).get(f["id"])
        tiers[f["id"]] = {"tier": t["tier"] if t else None, "hints": hints(F, f["id"]), "unused": f["id"] in idle_f}
    from . import questions
    core = core_set(F, story, views)
    from .story import fanins
    doc = {"schema": SCHEMA, "atlas": atlas_id, "story_key": key, "chains": views, "fanin": fanins(story),
           "tiers": dict(sorted(tiers.items())),
           "unused": sorted(idle + idle_f), "checks": [], "questions": [],
           "round": {"cap": ROUND_CAP, "open": 0, "shown": 0}, "core": sorted(core)}
    from . import flight as flightmod
    doc["questions"] = questions.detect(F, story, doc, origin_hint(F, core), F.ad, flightmod.load(F.ad / "atlases" / atlas_id))
    doc["checks"] = questions.checks(F, story, doc) + questions.coverage(F, story, doc, F.ad)
    if getattr(F, "flow", None):
        doc["fw_marks"] = questions.fw_marks(F, story, doc["questions"])
    open_q = [q for q in doc["questions"] if q["state"] in ("open", "reopened")]
    doc["round"] = {"cap": ROUND_CAP, "open": len(open_q), "shown": sum(1 for q in open_q if q["in_round"])}
    return doc


def origin_hint(F: Facts, core: set[str]) -> dict | None:
    if not F.mcu:
        return None
    board, ref = F.mcu.split(":", 1)
    gid = next((g for g, (b, x) in F.groups.items() if b == board and any(m["ref"] == ref for m in x["members"])), None)
    if not gid:
        return {"rung": 3, "entity": f"hw:{F.mcu}", "reason": "no circuit group holds the MCU yet"}
    home = F.groups[gid][1].get("home")
    top = F.top.get(home["feature"]) if home else None
    if not top:
        return {"rung": 3, "entity": f"hw:{F.mcu}", "reason": "the MCU's group has no feature yet"}
    if top in core:
        return {"rung": 2, "entity": gid, "reason": f"the MCU's group is homed in {top}, a core feature"}
    return {"rung": 1, "entity": gid, "reason": f"the MCU's group is homed in {top}"}


def claim_status(ad: Path, claim: dict | None) -> str | None:
    if not claim:
        return None
    if claim.get("prov") in groupfile.ENGINEER_PROV:
        for c in claim.get("cites") or []:
            if c.get("key") and storymod.doc_key(ad, c["doc"]) not in (None, c["key"]):
                return "confirmed-source-changed"
    return claim.get("status")


def write(atlas: Path, doc: dict) -> Path:
    write_json(path(atlas), doc)
    return path(atlas)


def facts_from_atlas(ad: Path, atlas: Path, graph: dict | None = None) -> Facts:
    fl = flowmod.read(atlas)
    graph = graph if graph is not None else (read_json(atlas / "graph.json") if (atlas / "graph.json").is_file() else {})
    docs = {p.parent.name: groupfile.load(ad, p.parent.name) for p in sorted(Path(ad).glob("boards/*/netlist.json"))}
    fdoc = features.load(ad)
    chain = features.read_chains(atlas)
    features.overlay(docs, fdoc, chain)
    pins = read_json(atlas / "pins.json") if (atlas / "pins.json").is_file() else {"pins": []}
    dt = read_json(atlas / "dt.json") if (atlas / "dt.json").is_file() else {"nodes": {}}
    return facts_from_graph(ad, docs, fdoc, chain, pins, dt, graph, fl)


def facts_from_graph(ad: Path, docs: dict, fdoc: dict | None, chain: dict, pins: dict, dt: dict, graph: dict,
                     fl: dict | None = None) -> Facts:
    from . import roles as rolesmod
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    drivers: dict[str, set[str]] = collections.defaultdict(set)
    calls = set()
    for e in graph.get("edges") or []:
        if e["kind"] == "periph":
            drivers[e["b"]].add(e["a"])
        elif e["kind"] == "call":
            calls.add((e["a"], e["b"]))
    nodes["_periph_drivers"] = drivers
    mcu = (pins.get("mcu") or {}).get("key") or next((n["id"][3:] for n in graph.get("nodes") or [] if n.get("mcu")), None)
    roles_by_board = {}
    for b in docs:
        p = rolesmod.roles_path(ad, b)
        try:
            roles_by_board[b] = (read_json(p).get("roles") or {}) if p.is_file() else {}
        except (OSError, ValueError):
            roles_by_board[b] = {}
    return Facts(ad, docs, fdoc, chain, pins, calls, dt, graph.get("nets") or {}, nodes, roles_by_board, mcu, fl)


def dumps(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True)


def weakest_of(claims: list[dict]) -> str | None:
    return weakest(*(c.get("prov") for c in claims if c))
