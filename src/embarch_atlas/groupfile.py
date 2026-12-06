from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any

from . import circuits, roles
from .common import read_json, read_owned_json, write_json

SCHEMA = 1
DRAFT_PROV = {"deterministic", "llm-unverified"}
ENGINEER_PROV = {"engineer-confirmed", "engineer-declared"}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def today() -> str:
    return datetime.date.today().isoformat()


def path(ad: Path, board: str) -> Path:
    return Path(ad) / "boards" / board / "groups.json"


def empty(board: str) -> dict:
    return {"schema": SCHEMA, "board": board, "revision": None, "merged": None, "groups": []}


def load(ad: Path, board: str) -> dict:
    p = path(ad, board)
    if not p.is_file():
        return empty(board)
    doc = read_owned_json(p)
    doc.setdefault("groups", [])
    return doc


def save(ad: Path, board: str, doc: dict) -> Path:
    p = path(ad, board)
    doc["groups"] = sorted(doc["groups"], key=lambda g: roles._natural(g["id"]))
    write_json(p, doc)
    return p


def gid(board: str, slug: str) -> str:
    return f"grp:{board}:{slug}"


def slug_of(group_id: str) -> str:
    return group_id.rsplit(":", 1)[-1]


def find(doc: dict, ref: str) -> dict | None:
    board = doc["board"]
    want = ref if ref.startswith("grp:") else gid(board, ref)
    for g in doc["groups"]:
        if g["id"] == want or want in (g.get("aliases") or []):
            return g
    return None


def owner_of(doc: dict, part: str) -> dict | None:
    for g in doc["groups"]:
        if any(m["ref"] == part for m in g["members"]):
            return g
    return None


def held(doc: dict) -> dict[str, dict]:
    out = {}
    for g in doc["groups"]:
        if g["prov"] != "deterministic":
            for m in g["members"]:
                out[m["ref"]] = g
    return out


def _cites(V: roles.BoardView, anchors: list[str]) -> list[dict]:
    out = []
    for r in anchors[:1]:
        p = V.parts[r]
        if p.page:
            out.append({"t": "doc", "doc": f"sch:{V.label}", "p": p.page, "sec": p.sheet})
    return out


def draft_item(V: roles.BoardView, d: circuits.Draft, date: str) -> dict:
    return {
        "id": gid(V.label, d.key), "aliases": [], "name": d.name, "purpose": None,
        "status": "proposed", "prov": "deterministic", "origin": "deterministic", "drafted": date, "confirmed": None,
        "basis": list(d.basis), "cites": _cites(V, d.anchors), "anchors": list(d.anchors),
        "members": [{"ref": r, "prov": "deterministic", "basis": why if why != "anchor" else None}
                    for r, why in sorted(d.members.items(), key=lambda kv: (kv[0] not in d.anchors, roles._natural(kv[0])))],
        "ports": [dict(p) for p in d.ports], "template": d.template, "instance": d.instance, "home": None, "serves": [],
    }


def item_ports(V: roles.BoardView, g: dict, group_of: dict[str, str]) -> list[dict]:
    present = [m["ref"] for m in g["members"] if not m.get("missing") and m["ref"] in V.parts]
    d = circuits.Draft(slug_of(g["id"]), None, [a for a in g["anchors"] if a in present],
                       {r: "" for r in present})
    ports, _internal = circuits.ports(V, d, group_of)
    return ports


def internal_nets(V: roles.BoardView, g: dict, group_of: dict[str, str]) -> list[str]:
    present = [m["ref"] for m in g["members"] if not m.get("missing") and m["ref"] in V.parts]
    d = circuits.Draft(slug_of(g["id"]), None, [a for a in g["anchors"] if a in present], {r: "" for r in present})
    return circuits.ports(V, d, group_of)[1]


def _flip(g: dict) -> None:
    if g["status"] == "confirmed":
        g["status"] = "confirmed-members-changed"


def merge(doc: dict, V: roles.BoardView, res: dict, netlist_sha: str, date: str | None = None) -> dict:
    date = date or today()
    report: dict[str, Any] = {"rewritten": 0, "appended": [], "missing": [], "empty": [], "kept": 0}
    hold = held(doc)
    old_det = {g["id"]: g for g in doc["groups"] if g["prov"] == "deterministic"}
    kept = [g for g in doc["groups"] if g["prov"] != "deterministic"]
    taken = {g["id"] for g in kept} | {a for g in kept for a in g.get("aliases") or []}
    present = set(V.parts)
    for g in kept:
        for m in g["members"]:
            if m["ref"] not in present and not m.get("missing"):
                m["missing"] = True
                report["missing"].append(m["ref"])
                _flip(g)
            elif m["ref"] in present and m.get("missing"):
                m.pop("missing", None)
    new: list[dict] = []
    for d in res["groups"]:
        free = [r for r in d.members if r not in hold]
        held_anchor = next((hold[a] for a in d.anchors if a in hold), None)
        if held_anchor is not None:
            for r in sorted(free, key=roles._natural):
                if r in hold:
                    continue
                held_anchor["members"].append({"ref": r, "prov": "deterministic", "basis": d.members[r] or None})
                hold[r] = held_anchor
                report["appended"].append(r)
                _flip(held_anchor)
            continue
        if not free:
            continue
        item = draft_item(V, d, date)
        item["members"] = [m for m in item["members"] if m["ref"] in free]
        item["anchors"] = [a for a in item["anchors"] if a in free]
        sid = item["id"]
        n = 2
        while sid in taken:
            sid = f"{item['id']}-{n}"
            n += 1
        item["id"] = sid
        prev = old_det.get(sid)
        if prev:
            item["home"], item["serves"], item["aliases"] = prev.get("home"), prev.get("serves") or [], prev.get("aliases") or []
            item["drafted"] = prev.get("drafted") or date
        taken.add(sid)
        new.append(item)
    report["rewritten"] = len(new)
    doc["groups"] = kept + new
    group_of = {m["ref"]: g["id"] for g in doc["groups"] for m in g["members"] if not m.get("missing")}
    for g in kept:
        engineer_ports = {p["net"] for p in g.get("ports") or [] if p["prov"] != "deterministic"}
        g["ports"] = [p for p in g.get("ports") or [] if p["prov"] != "deterministic"] + \
            [p for p in item_ports(V, g, group_of) if p["net"] not in engineer_ports]
        g["ports"].sort(key=lambda p: roles._natural(p["net"]))
        if not any(m["ref"] in present and not m.get("missing") for m in g["members"]):
            report["empty"].append(g["id"])
    report["kept"] = len(kept)
    doc["merged"] = {"netlist_sha256": netlist_sha, "rules": roles.RULES_VERSION, "date": date}
    return report


def confirm(g: dict, date: str | None = None) -> None:
    date = date or today()
    g["members"] = [m for m in g["members"] if not m.get("missing")]
    for m in g["members"]:
        if m["prov"] in DRAFT_PROV:
            m["prov"] = "engineer-confirmed"
        if m.get("role") and m["role"]["prov"] in DRAFT_PROV:
            m["role"]["prov"] = "engineer-confirmed"
    for p in g.get("ports") or []:
        if p["prov"] in DRAFT_PROV:
            p["prov"] = "engineer-confirmed"
    _own(g, date)
    g["status"] = "confirmed"


def _own(g: dict, date: str | None = None) -> None:
    date = date or today()
    if g["prov"] not in ENGINEER_PROV:
        g["prov"] = "engineer-confirmed"
    if g.get("confirmed") is None or g["status"] == "proposed":
        g["confirmed"] = date
    if g["status"] == "proposed":
        g["status"] = "confirmed"


def _take(doc: dict, part: str) -> dict | None:
    for g in doc["groups"]:
        for m in list(g["members"]):
            if m["ref"] == part:
                g["members"].remove(m)
                if part in g["anchors"]:
                    g["anchors"].remove(part)
                if g["prov"] in ENGINEER_PROV:
                    _flip(g)
                return m
    return None


def move(doc: dict, g: dict, parts: list[str], V: roles.BoardView | None = None) -> list[str]:
    moved = []
    for part in parts:
        if V is not None and part not in V.parts:
            raise ValueError(f"{part} is not a part on board {doc['board']}")
        if any(m["ref"] == part for m in g["members"]):
            continue
        old = _take(doc, part)
        entry = {"ref": part, "prov": "engineer-declared", "basis": "moved by the engineer"}
        if old and old.get("role"):
            entry["role"] = old["role"]
        g["members"].append(entry)
        if V is not None and V.parts[part].kind in roles.ANCHOR and part not in g["anchors"]:
            g["anchors"].append(part)
        moved.append(part)
    return moved


def rename(doc: dict, g: dict, slug: str) -> str:
    if not SLUG_RE.match(slug):
        raise ValueError(f"{slug!r} is not a slug ([a-z0-9][a-z0-9-]*)")
    new = gid(doc["board"], slug)
    if new == g["id"]:
        return new
    if find(doc, new) not in (None, g):
        raise ValueError(f"{new} is already a group or an alias on board {doc['board']}")
    g.setdefault("aliases", [])
    if g["id"] not in g["aliases"]:
        g["aliases"].append(g["id"])
    g["aliases"] = [a for a in g["aliases"] if a != new]
    g["id"] = new
    return new


def merge_into(doc: dict, g: dict, others: list[str]) -> list[str]:
    done = []
    for o in others:
        x = find(doc, o)
        if x is None or x is g:
            raise ValueError(f"no other group {o} on board {doc['board']}")
        for m in x["members"]:
            m = dict(m)
            if m["prov"] in DRAFT_PROV:
                m["prov"] = "engineer-declared"
                m["basis"] = f"merged from {x['id']}"
            g["members"].append(m)
        g["anchors"] += [a for a in x["anchors"] if a not in g["anchors"]]
        g.setdefault("aliases", [])
        for a in [x["id"]] + (x.get("aliases") or []):
            if a not in g["aliases"] and a != g["id"]:
                g["aliases"].append(a)
        for s in x.get("serves") or []:
            if all(s["feature"] != t["feature"] for t in g.get("serves") or []):
                g.setdefault("serves", []).append(s)
        doc["groups"].remove(x)
        done.append(x["id"])
    return done


def split(doc: dict, g: dict, parts: list[str], slug: str, V: roles.BoardView | None = None, date: str | None = None) -> dict:
    date = date or today()
    if not SLUG_RE.match(slug):
        raise ValueError(f"{slug!r} is not a slug ([a-z0-9][a-z0-9-]*)")
    new_id = gid(doc["board"], slug)
    if find(doc, new_id) is not None:
        raise ValueError(f"{new_id} is already a group or an alias on board {doc['board']}")
    mine = {m["ref"] for m in g["members"]}
    missing = [p for p in parts if p not in mine]
    if missing:
        raise ValueError(f"{', '.join(missing)} not in {g['id']}")
    item = {"id": new_id, "aliases": [], "name": slug.replace("-", " "), "purpose": None, "status": "confirmed",
            "prov": "engineer-declared", "origin": "engineer-declared", "drafted": None, "confirmed": date,
            "basis": [f"split from {g['id']} by the engineer"], "cites": list(g.get("cites") or []), "anchors": [],
            "members": [], "ports": [], "template": None, "instance": None, "home": g.get("home"), "serves": []}
    doc["groups"].append(item)
    move(doc, item, parts, V)
    for m in item["members"]:
        m["basis"] = f"split from {g['id']}"
    return item


def set_home(g: dict, feature: str | None, prov: str = "engineer-declared") -> None:
    g["home"] = None if feature in (None, "none") else {"feature": _feat(feature), "prov": prov, "basis": None}


def add_serves(g: dict, features: list[str], prov: str = "engineer-declared") -> None:
    g.setdefault("serves", [])
    for f in features:
        fid = _feat(f)
        g["serves"] = [s for s in g["serves"] if s["feature"] != fid]
        g["serves"].append({"feature": fid, "prov": prov, "basis": None})


def drop_serves(g: dict, features: list[str]) -> None:
    gone = {_feat(f) for f in features}
    g["serves"] = [s for s in g.get("serves") or [] if s["feature"] not in gone]


def _feat(f: str) -> str:
    return f if f.startswith("feat:") else f"feat:{f}"


def apply_draft(g: dict, name: str | None, purpose: str | None, cites: list[dict], date: str | None = None) -> bool:
    if g["prov"] in ENGINEER_PROV:
        return False
    if name:
        g["name"] = name
    if purpose is not None:
        g["purpose"] = purpose
    g["cites"] = list(g.get("cites") or []) + [c for c in cites if c not in (g.get("cites") or [])]
    g["prov"] = "llm-unverified"
    g["origin"] = "llm-unverified"
    g["drafted"] = date or today()
    g["status"] = "proposed"
    g["confirmed"] = None
    return True


def confirm_cmd(g: dict, board: str) -> str | None:
    if g["prov"] in DRAFT_PROV or any(m["prov"] in DRAFT_PROV or m.get("missing") for m in g["members"]) \
            or g["status"] == "confirmed-members-changed":
        return f"embarch-atlas declare-group {board} {slug_of(g['id'])} --confirm"
    return None
