from __future__ import annotations

import collections
import re
from pathlib import Path
from typing import Any

from . import addresses, groupfile, roles
from .common import read_json, read_owned_json, write_json

SCHEMA = 1
TOP_MIN, TOP_MAX = 5, 12
LINK_KINDS = ("modules", "dt", "requirements", "externals")
KINDS = ("product", "commons")
DERIVED_KINDS = ("modules", "dt")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def path(ad: Path) -> Path:
    return Path(ad) / "features.json"


def load(ad: Path) -> dict | None:
    p = path(ad)
    if not p.is_file():
        return None
    doc = read_owned_json(p)
    doc.setdefault("features", [])
    return doc


def empty(product: str) -> dict:
    return {"schema": SCHEMA, "product": product, "features": []}


def save(ad: Path, doc: dict) -> Path:
    doc["features"] = sorted(doc["features"], key=lambda f: (f.get("parent") or "", f["id"]))
    write_json(path(ad), doc)
    return path(ad)


def fid(slug: str) -> str:
    return slug if slug.startswith("feat:") else f"feat:{slug}"


def find(doc: dict | None, ref: str) -> dict | None:
    if not doc:
        return None
    want = fid(ref)
    for f in doc["features"]:
        if f["id"] == want or want in (f.get("aliases") or []):
            return f
    low = ref.lower()
    hits = [f for f in doc["features"] if f["name"].lower() == low]
    return hits[0] if len(hits) == 1 else None


def warnings(doc: dict | None) -> list[dict]:
    if not doc:
        return []
    out = []
    top = [f for f in doc["features"] if not f.get("parent")]
    if not TOP_MIN <= len(top) <= TOP_MAX:
        out.append({"code": "feature-count", "entity": None,
                    "text": f"{len(top)} top-level features; the map reads best with {TOP_MIN} to {TOP_MAX}, commons included"})
    ids = {f["id"]: f for f in doc["features"]}
    for f in doc["features"]:
        p = ids.get(f.get("parent") or "")
        if p and p.get("parent"):
            out.append({"code": "sub-feature-depth", "entity": f["id"],
                        "text": f"{f['id']} sits two levels down; features take one sub-level"})
    return out


def module_for_file(file_ref: str, names: dict[str, str]) -> str | None:
    from .graph import module_of
    root, _, rel = file_ref.partition(":")
    m = module_of(root, rel, names)
    return m["id"] if m else None


REF_DEPTH = 2


def chain(J, pins: dict, code: dict | None, board: str, group: dict, hubs: set[str]) -> list[dict]:
    from .graph import driver_names
    from .join import compat_matches
    dt = J.dt or {}
    names = driver_names(dt)
    nodes = dt.get("nodes") or {}
    by_port = {r["port"]: r for r in pins.get("pins") or [] if r.get("port")}
    ord_node = {n.get("ordinal"): p for p, n in nodes.items() if n.get("ordinal") is not None}
    users: dict[str, set[str]] = collections.defaultdict(set)
    for (src, ordn), _n in ((code or {}).get("devices") or {}).items():
        if ord_node.get(ordn):
            users[ord_node[ordn]].add(src)
    modules = (code or {}).get("modules") or {}
    callers: dict[str, set[str]] = collections.defaultdict(set)
    for (a, b), _n in ((code or {}).get("calls") or {}).items():
        if a != b and not (modules.get(a) or {}).get("zephyr", a.startswith("code:zephyr:")):
            callers[b].add(a)
    referrers: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for p, n in nodes.items():
        if n.get("okay", True):
            for r in n.get("refs") or []:
                referrers[r["node"]].append((p, r["prop"]))
    out: list[dict] = []
    seen = set()
    walked: set[str] = set()

    def add(a, b, kind, basis):
        if (a, b) not in seen and a and b:
            seen.add((a, b))
            out.append({"from": a, "to": b, "kind": kind, "prov": "deterministic", "basis": basis})

    def label_of(node_path: str | None, label: str | None = None) -> str:
        lab = label or ((nodes.get(node_path or "") or {}).get("labels") or [None])[0]
        return f"dt:{lab}" if lab else f"dt:{node_path}"

    def node_down(node_path: str, dt_id: str, files: list[str], depth: int = 0):
        for f in files:
            mid = module_for_file(f, names)
            if mid:
                add(dt_id, mid, "driver", f"{dt_id[3:]} is driven by {f}")
                for c in sorted(callers.get(mid, ())):
                    add(mid, c, "caller", f"{c} calls into {mid}")
        for u in sorted(users.get(node_path, ())):
            add(dt_id, u, "user", f"{u} uses the device of {dt_id[3:]}")
        if depth >= REF_DEPTH or node_path in walked:
            return
        walked.add(node_path)
        for cons, prop in sorted(referrers.get(node_path, ())):
            cid = label_of(cons)
            add(dt_id, cid, "ref", f"{cid[3:]}.{prop} names {dt_id[3:]}")
            node_down(cons, cid, _node_files(dt, cons), depth + 1)

    anchors = [a for a in group["anchors"] if a not in hubs]
    if not anchors and group["anchors"]:
        return []
    for p in group.get("ports") or []:
        if p.get("dir") == "power":
            continue
        net = p["net"]
        for port, via in _nearest_ports(J.mcu_ports_of(board, net)):
            add(f"net:{board}:{net}", f"pin:{port}", "pin", f"{net} reaches MCU pin {port}" + (f" via {', '.join(via)}" if via else ""))
            for u in (by_port.get(port) or {}).get("dt") or []:
                node = u.get("node") or u.get("owner")
                dt_id = label_of(node, u.get("label"))
                add(f"pin:{port}", dt_id, "dt", f"{u.get('label') or u.get('node')}.{u.get('prop')}" +
                    (f" {u['func']}" if u.get("func") else ""))
                files = ((u.get("driver") or {}).get("files") or [])
                if u.get("kind") == "pinctrl" or not files:
                    files = _node_files(dt, node)
                node_down(node, dt_id, files)
    B = J.boards.get(board)
    identities = (pins.get("i2c") or {}).get("identity") or []
    for ident in identities:
        part = (ident.get("part") or "")
        if part.startswith(f"{board}:") and part.split(":", 1)[1] in anchors:
            dt_id = label_of(ident.get("node"))
            add(f"hw:{part}", dt_id, "bind", f"I2C identity {ident.get('status')}")
            node_down(ident["node"], dt_id, _node_files(dt, ident["node"]))
    claimed_parts = {i.get("part") for i in identities if i.get("part") and i.get("node")}
    claimed_nodes = {i.get("node") for i in identities if i.get("part") and i.get("node")}
    for node_path, n in sorted(nodes.items()):
        if not n.get("okay", True) or node_path in claimed_nodes:
            continue
        compats = n.get("compats") or []
        for a in anchors:
            if f"{board}:{a}" in claimed_parts:
                continue
            mpn = B.mpn(a) if B else None
            if any(compat_matches(J, c, mpn) for c in compats) and _sole_part_of(J, compats, claimed_parts):
                dt_id = label_of(node_path)
                add(f"hw:{board}:{a}", dt_id, "bind", f"{dt_id[3:]} compatible matches {mpn}")
                node_down(node_path, dt_id, _node_files(dt, node_path))
    return out


def _part_hops(via: list[str]) -> int:
    return sum(1 for step in via if "->" not in step)


def _nearest_ports(ports: list[tuple[str, list]]) -> list[tuple[str, list]]:
    if not ports:
        return ports
    least = min(_part_hops(via) for _p, via in ports)
    return [(p, via) for p, via in ports if _part_hops(via) == least]


def _sole_part_of(J, compats: list[str], claimed_parts: set[str]) -> bool:
    from .join import compat_matches
    hits = 0
    for bname, B in (J.boards or {}).items():
        for ref in getattr(B, "comps", {}) or {}:
            if f"{bname}:{ref}" in claimed_parts:
                continue
            if any(compat_matches(J, c, B.mpn(ref)) for c in compats):
                hits += 1
                if hits > 1:
                    return False
    return hits == 1


def _node_files(dt: dict, node_path: str | None) -> list[str]:
    node = (dt.get("nodes") or {}).get(node_path or "") or {}
    files = []
    for c in node.get("compats") or []:
        tok = re.sub(r"[^a-z0-9]", "_", c.lower())
        for table in ("drivers", "drivers_not_built"):
            files += (dt.get(table) or {}).get(tok, [])
    if not files and node.get("parent"):
        parent = (dt.get("nodes") or {}).get(node["parent"]) or {}
        for c in parent.get("compats") or []:
            tok = re.sub(r"[^a-z0-9]", "_", c.lower())
            files += (dt.get("drivers") or {}).get(tok, [])
    return sorted(set(files))


BASE_KINDS = ("pin", "dt", "driver", "caller", "user", "ref", "bind")


def chain_targets(links: list[dict]) -> set[str]:
    return {l["to"] for l in links if l["to"].startswith(("dt:", "code:")) and l["kind"] in BASE_KINDS}


def _engineer_home(g: dict) -> dict | None:
    h = g.get("home")
    return h if h and h["prov"] != "deterministic" else None


def assign(groups_by_board: dict[str, dict], fdoc: dict | None, chains: dict[str, list[dict]]) -> tuple[dict, dict[str, Any]]:
    report = {"homed": [], "serves": [], "unassigned": []}
    derived: dict[str, dict] = {"homes": {}, "serves": {}}
    declared: dict[str, set[str]] = collections.defaultdict(set)
    for f in (fdoc or {}).get("features") or []:
        for k in ("modules", "dt"):
            for l in f.get(k) or []:
                if l["prov"] != "deterministic" and not l.get("missing") and not l.get("unresolved"):
                    declared[l["id"]].add(f["id"])
    for board, doc in sorted(groups_by_board.items()):
        for g in doc["groups"]:
            hits: dict[str, list[str]] = collections.defaultdict(list)
            for t in sorted(chain_targets(chain_of(chains, g))):
                for feat in declared.get(t, ()):
                    hits[feat].append(t)
            home = _engineer_home(g)
            engineer_serves = {s["feature"] for s in g.get("serves") or [] if s["prov"] != "deterministic"}
            if home is None and len(hits) == 1:
                feat, via = next(iter(hits.items()))
                home = {"feature": feat, "prov": "deterministic", "basis": f"its chain reaches {', '.join(via[:3])}"}
                derived["homes"][g["id"]] = home
                report["homed"].append(g["id"])
            serves = []
            for feat, via in sorted(hits.items()):
                if feat != (home or {}).get("feature") and feat not in engineer_serves and (home or len(hits) > 1):
                    serves.append({"feature": feat, "prov": "deterministic", "basis": f"its chain reaches {', '.join(via[:3])}"})
            if serves:
                derived["serves"][g["id"]] = serves
                report["serves"].append(g["id"])
            if not home and not serves and not engineer_serves:
                report["unassigned"].append(g["id"])
    return derived, report


def chain_of(chains: dict[str, list[dict]], g: dict) -> list[dict]:
    for i in [g["id"]] + list(g.get("aliases") or []):
        if i in chains:
            return chains[i]
    return []


def derive_links(fdoc: dict | None, groups_by_board: dict[str, dict], chains: dict[str, list[dict]],
                 derived_homes: dict[str, dict] | None = None) -> dict[str, dict[str, list[dict]]]:
    out: dict[str, dict[str, list[dict]]] = {}
    if not fdoc:
        return out
    homes: dict[str, list[dict]] = collections.defaultdict(list)
    for doc in groups_by_board.values():
        for g in doc["groups"]:
            h = _engineer_home(g) or (derived_homes or {}).get(g["id"])
            if h:
                homes[h["feature"]].append(g)
    for f in fdoc["features"]:
        mine: dict[str, list[dict]] = {}
        for k in ("modules", "dt"):
            have = {l["id"] for l in f.get(k) or [] if l["prov"] != "deterministic"}
            want: dict[str, str] = {}
            for g in sorted(homes.get(f["id"], []), key=lambda g: g["id"]):
                for l in chain_of(chains, g):
                    t = l["to"]
                    if l["kind"] not in BASE_KINDS:
                        continue
                    if (k == "dt" and t.startswith("dt:")) or (k == "modules" and t.startswith("code:")):
                        want.setdefault(t, f"chain of {g['id']}: {l['basis']}")
            links = [{"id": t, "prov": "deterministic", "basis": why, "cite": None} for t, why in sorted(want.items()) if t not in have]
            if links:
                mine[k] = links
        if mine:
            out[f["id"]] = mine
    return out


def refresh_missing(fdoc: dict | None, known: set[str] | None, requirements: set[str] | None = None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not fdoc:
        return out
    for f in fdoc["features"]:
        gone = []
        for k in LINK_KINDS:
            for l in f.get(k) or []:
                if l["prov"] == "deterministic" and k in DERIVED_KINDS:
                    continue
                l.pop("missing", None)
                if not addresses.well_formed(l["id"]):
                    l["unresolved"] = True
                    continue
                l.pop("unresolved", None)
                if k in ("modules", "dt") and known is not None:
                    pool = known
                elif k == "requirements" and requirements is not None:
                    pool = requirements
                else:
                    continue
                if l["id"] not in pool:
                    gone.append(l["id"])
                    l["missing"] = True
        if gone:
            out[f["id"]] = sorted(set(gone))
    return out


def overlay(groups_by_board: dict[str, dict], fdoc: dict | None, chain: dict | None) -> None:
    if not chain or chain.get("present") is False:
        return
    homes, serves = chain.get("homes") or {}, chain.get("serves") or {}
    for doc in groups_by_board.values():
        for g in doc["groups"]:
            if not _engineer_home(g):
                g["home"] = None
                for i in [g["id"]] + list(g.get("aliases") or []):
                    if i in homes:
                        g["home"] = dict(homes[i])
                        break
            g["serves"] = [x for x in g.get("serves") or [] if x["prov"] != "deterministic"]
            have = {x["feature"] for x in g["serves"]} | {(g.get("home") or {}).get("feature")}
            for i in [g["id"]] + list(g.get("aliases") or []):
                for x in serves.get(i) or []:
                    if x["feature"] not in have:
                        g["serves"].append(dict(x))
                        have.add(x["feature"])
    if not fdoc:
        return
    links, missing = chain.get("links") or {}, chain.get("missing") or {}
    for f in fdoc["features"]:
        gone = set(missing.get(f["id"]) or [])
        for k in LINK_KINDS:
            f[k] = [l for l in f.get(k) or [] if l["prov"] != "deterministic" or k not in DERIVED_KINDS]
            for l in f[k]:
                if l["id"] in gone:
                    l["missing"] = True
            have = {l["id"] for l in f[k]}
            f[k] += [dict(l) for l in (links.get(f["id"]) or {}).get(k) or [] if l["id"] not in have]


def strip(groups_by_board: dict[str, dict], fdoc: dict | None) -> None:
    for doc in groups_by_board.values():
        for g in doc["groups"]:
            if g.get("home") and g["home"]["prov"] == "deterministic":
                g["home"] = None
            g["serves"] = [x for x in g.get("serves") or [] if x["prov"] != "deterministic"]
    for f in (fdoc or {}).get("features") or []:
        for k in LINK_KINDS:
            f[k] = [l for l in f.get(k) or [] if l["prov"] != "deterministic" or k not in DERIVED_KINDS]
            for l in f[k]:
                l.pop("missing", None)


def confirm(f: dict, groups_by_board: dict[str, dict], date: str | None = None) -> None:
    date = date or groupfile.today()
    for k in LINK_KINDS:
        f[k] = [l for l in f.get(k) or [] if not l.get("missing")]
        for l in f[k]:
            if l["prov"] in groupfile.DRAFT_PROV:
                l["prov"] = "engineer-confirmed"
    for doc in groups_by_board.values():
        for g in doc["groups"]:
            if g.get("home") and g["home"]["feature"] == f["id"] and g["home"]["prov"] in groupfile.DRAFT_PROV:
                g["home"]["prov"] = "engineer-confirmed"
            for s in g.get("serves") or []:
                if s["feature"] == f["id"] and s["prov"] in groupfile.DRAFT_PROV:
                    s["prov"] = "engineer-confirmed"
    if f["prov"] not in groupfile.ENGINEER_PROV:
        f["prov"] = "engineer-confirmed"
    f.pop("fields", None)
    f["confirmed"] = date
    f["status"] = "confirmed"


def new_feature(slug: str, name: str, kind: str = "product", parent: str | None = None, prov: str = "engineer-declared",
                purpose: str | None = None, cites: list | None = None, date: str | None = None) -> dict:
    if not SLUG_RE.match(slug):
        raise ValueError(f"{slug!r} is not a slug ([a-z0-9][a-z0-9-]*)")
    if kind not in KINDS:
        raise ValueError(f"kind is product or commons (got {kind!r})")
    date = date or groupfile.today()
    engineer = prov in groupfile.ENGINEER_PROV
    return {"id": fid(slug), "aliases": [], "name": name, "purpose": purpose, "kind": kind,
            "parent": fid(parent) if parent else None, "status": "confirmed" if engineer else "proposed", "prov": prov,
            "origin": "engineer-declared" if engineer else prov, "drafted": None if engineer else date,
            "confirmed": date if engineer else None, "basis": [], "cites": list(cites or []),
            "modules": [], "dt": [], "requirements": [], "externals": []}


def link(f: dict, kind: str, target: str, prov: str = "engineer-declared", basis: str | None = None,
         cite: dict | None = None, requirements: set[str] | None = None) -> str:
    target = addresses.link_target(kind, target)
    if kind == "requirements" and requirements is not None and target not in requirements:
        raise ValueError(f"{target}: no requirement record of this atlas has that id")
    f[kind] = [l for l in f.get(kind) or [] if l["id"] != target]
    f[kind].append({"id": target, "prov": prov, "basis": basis, "cite": cite})
    return target


def unlink(f: dict, kind: str, target: str) -> None:
    if kind not in LINK_KINDS:
        raise ValueError(f"link kind is one of {', '.join(LINK_KINDS)} (got {kind!r})")
    before = len(f.get(kind) or [])
    f[kind] = [l for l in f.get(kind) or [] if l["id"] != target and l["id"].split(":", 1)[-1] != target]
    if len(f[kind]) == before:
        raise ValueError(f"{f['id']} has no {kind} link {target!r}")


def apply_draft(f: dict, name: str | None, purpose: str | None, cites: list[dict], date: str | None = None) -> bool:
    if f["prov"] in groupfile.ENGINEER_PROV:
        return False
    if name:
        f["name"] = name
    if purpose is not None:
        f["purpose"] = purpose
    f["cites"] = list(f.get("cites") or []) + [c for c in cites if c not in (f.get("cites") or [])]
    f["prov"] = "llm-unverified"
    f["origin"] = "llm-unverified"
    f["drafted"] = date or groupfile.today()
    f["status"] = "proposed"
    f["confirmed"] = None
    return True


def confirm_cmd(f: dict, groups_by_board: dict[str, dict] | None = None) -> str | None:
    homes = [g for d in (groups_by_board or {}).values() for g in d["groups"]
             if (g.get("home") and g["home"]["feature"] == f["id"] and g["home"]["prov"] in groupfile.DRAFT_PROV)
             or any(x["feature"] == f["id"] and x["prov"] in groupfile.DRAFT_PROV for x in g.get("serves") or [])]
    if f["prov"] in groupfile.DRAFT_PROV or f.get("fields") or homes \
            or any(l["prov"] in groupfile.DRAFT_PROV and not l.get("missing") for k in LINK_KINDS for l in f.get(k) or []):
        return f"embarch-atlas declare-feature {f['id'][5:]} --confirm"
    return None


def chain_path(atlas: Path) -> Path:
    return Path(atlas) / "chain.json"


def write_chains(atlas: Path, stamp_id: str, chains: dict[str, list[dict]], modules: list[dict], dt_labels: list[str],
                 derived: dict | None = None) -> Path:
    p = chain_path(atlas)
    derived = derived or {}
    doc = {"atlas": stamp_id, "groups": {k: chains[k] for k in sorted(chains, key=roles._natural)},
           "modules": modules, "dt": dt_labels}
    for key in ("homes", "serves", "links", "missing"):
        doc[key] = {k: derived.get(key, {})[k] for k in sorted(derived.get(key, {}))}
    for key in ("supplies", "peripherals"):
        doc[key] = list(derived.get(key) or [])
    write_json(p, doc)
    return p


EMPTY_CHAIN = {"groups": {}, "modules": [], "dt": [], "homes": {}, "serves": {}, "links": {}, "missing": {}, "supplies": [],
               "peripherals": []}


def read_chains(atlas: Path | None) -> dict:
    if not atlas or not chain_path(atlas).is_file():
        return {**EMPTY_CHAIN, "present": False}
    try:
        return {**EMPTY_CHAIN, **read_json(chain_path(atlas)), "present": True}
    except (OSError, ValueError):
        return {**EMPTY_CHAIN, "present": False}
