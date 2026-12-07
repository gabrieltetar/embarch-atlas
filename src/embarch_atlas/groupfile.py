from __future__ import annotations

import datetime
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import circuits, netalias, roles
from .common import read_json, read_owned_json, write_json

SCHEMA = 1
DRAFT_PROV = {"deterministic", "llm-unverified"}
ENGINEER_PROV = {"engineer-confirmed", "engineer-declared"}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
HELD_FIELDS = ("id", "name", "purpose", "cites")
FINGERPRINT = ("mpn", "value", "dni", "pins")
CARRY_SHARE = 0.5


def today() -> str:
    return datetime.date.today().isoformat()


def path(ad: Path, board: str) -> Path:
    from embarch_atlas import boardfiles
    return boardfiles.file(ad, board, "groups.json")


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


def is_held(g: dict) -> bool:
    return g["prov"] != "deterministic" or bool(g.get("fields")) or any(m["prov"] != "deterministic" for m in g["members"])


def held(doc: dict) -> dict[str, dict]:
    out = {}
    for g in doc["groups"]:
        if is_held(g):
            for m in g["members"]:
                out[m["ref"]] = g
    return out


def fingerprint(V: roles.BoardView, ref: str) -> dict | None:
    p = V.parts.get(ref)
    if p is None:
        return None
    pins = json.dumps(sorted((str(k), v) for k, v in p.pins.items()), separators=(",", ":"))
    return {"mpn": p.mpn, "value": p.value, "dni": bool(p.dni), "pins": hashlib.sha256(pins.encode()).hexdigest()[:12]}


def overlay_by(V: roles.BoardView | None, ref: str) -> str | None:
    if V is None:
        return None
    by = (V.B.comps.get(ref) or {}).get("by") or []
    return by[-1] if by else None


def hold_field(item: dict, field: str, prov: str = "engineer-declared") -> None:
    if item["prov"] in ENGINEER_PROV:
        return
    item.setdefault("fields", {})[field] = prov


def _role_of(R: dict | None, ref: str) -> dict | None:
    r = (R or {}).get(ref)
    if r is None:
        return None
    return r if isinstance(r, dict) else {"kind": r.kind, "of": r.of, "net": r.net, "text": r.text}


def recompute_status(g: dict, V: roles.BoardView | None = None, R: dict | None = None) -> bool:
    if g["prov"] not in ENGINEER_PROV or g["status"] not in ("confirmed", "confirmed-members-changed"):
        return False
    changed = False
    for m in g["members"]:
        m.pop("changed", None)
        if m.get("missing") or m["prov"] == "deterministic":
            changed = True
            continue
        diffs = []
        fp = m.get("fp")
        now = fingerprint(V, m["ref"]) if (V is not None and fp) else None
        if fp and now:
            diffs += [{"field": k, "was": fp.get(k), "now": now.get(k)} for k in FINGERPRINT if fp.get(k) != now.get(k)]
        held_role = m.get("role")
        cur = _role_of(R, m["ref"]) if R is not None else None
        if held_role and held_role.get("prov") in ENGINEER_PROV and held_role.get("from_rules") and cur is not None \
                and (cur.get("kind"), cur.get("of")) != (held_role.get("kind"), held_role.get("of")):
            diffs.append({"field": "role", "was": held_role.get("text"), "now": cur.get("text")})
        by = overlay_by(V, m["ref"])
        if by:
            diffs = [{**d, "by": by} if d["field"] in FINGERPRINT else d for d in diffs]
        if diffs:
            m["changed"] = diffs
            if any("by" not in d for d in diffs):
                changed = True
    g["status"] = "confirmed-members-changed" if changed else "confirmed"
    return changed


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


def _engineer_links(g: dict) -> bool:
    return bool((g.get("home") and g["home"]["prov"] != "deterministic")
                or any(x["prov"] != "deterministic" for x in g.get("serves") or []) or g.get("aliases"))


def _successor(old: dict, new: list[dict]) -> dict | None:
    mine = {m["ref"] for m in old["members"]}
    best, share = None, 0
    for item in new:
        k = len(mine & {m["ref"] for m in item["members"]})
        if k > share:
            best, share = item, k
    return best if best is not None and share >= CARRY_SHARE * len(mine) else None


def merge(doc: dict, V: roles.BoardView, res: dict, netlist_sha: str, date: str | None = None,
          R: dict | None = None, nets: dict | None = None) -> dict:
    date = date or today()
    report: dict[str, Any] = {"rewritten": 0, "appended": [], "missing": [], "empty": [], "kept": 0, "carried": [],
                              "dropped_links": []}
    hold = held(doc)
    old_det = {g["id"]: g for g in doc["groups"] if not is_held(g)}
    kept = [g for g in doc["groups"] if is_held(g)]
    taken = {g["id"] for g in kept} | {a for g in kept for a in g.get("aliases") or []} | set(doc.get("dropped") or [])
    present = set(V.parts)
    for g in kept:
        for m in g["members"]:
            if m["ref"] not in present and not m.get("missing"):
                m["missing"] = True
                report["missing"].append(m["ref"])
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
    fresh = {g["id"] for g in new}
    for oid, old in sorted(old_det.items()):
        if oid in fresh or not _engineer_links(old):
            continue
        heir = _successor(old, [g for g in new if g["id"] not in old_det])
        if heir is None:
            report["dropped_links"].append(oid)
            continue
        if old.get("home") and old["home"]["prov"] != "deterministic" and not (heir.get("home") and heir["home"]["prov"] != "deterministic"):
            heir["home"] = old["home"]
        for x in old.get("serves") or []:
            if x["prov"] != "deterministic" and all(y["feature"] != x["feature"] for y in heir["serves"]):
                heir["serves"].append(x)
        heir["aliases"] = sorted(set(heir.get("aliases") or []) | set(old.get("aliases") or []) | {oid})
        report["carried"].append((oid, heir["id"]))
    doc["groups"] = kept + new
    group_of = {m["ref"]: g["id"] for g in doc["groups"] for m in g["members"] if not m.get("missing")}
    for g in kept:
        if nets is not None:
            for p in g.get("ports") or []:
                if p["prov"] != "deterministic":
                    p["net"] = netalias.resolve(nets, p["net"]) or p["net"]
        engineer_ports = {p["net"] for p in g.get("ports") or [] if p["prov"] != "deterministic"}
        g["ports"] = [p for p in g.get("ports") or [] if p["prov"] != "deterministic"] + \
            [p for p in item_ports(V, g, group_of) if p["net"] not in engineer_ports]
        g["ports"].sort(key=lambda p: roles._natural(p["net"]))
        if not any(m["ref"] in present and not m.get("missing") for m in g["members"]):
            report["empty"].append(g["id"])
        recompute_status(g, V, R)
    report["kept"] = len(kept)
    doc["merged"] = {"netlist_sha256": netlist_sha, "rules": roles.RULES_VERSION, "date": date}
    return report


def confirm(g: dict, date: str | None = None, V: roles.BoardView | None = None, R: dict | None = None) -> None:
    date = date or today()
    if not any(not m.get("missing") for m in g["members"]):
        raise ValueError(f"{g['id']} has no member on this board any more: `--drop` removes it, `--confirm` would keep an empty group")
    g["members"] = [m for m in g["members"] if not m.get("missing")]
    for m in g["members"]:
        if m["prov"] in DRAFT_PROV:
            m["prov"] = "engineer-confirmed"
        m.pop("changed", None)
        if m.get("role"):
            if m["role"]["prov"] in DRAFT_PROV:
                m["role"]["prov"] = "engineer-confirmed"
        elif R is not None and _role_of(R, m["ref"]):
            r = _role_of(R, m["ref"])
            m["role"] = {"kind": r.get("kind"), "of": r.get("of"), "net": r.get("net"), "text": r.get("text"),
                         "prov": "engineer-confirmed", "basis": "the rule's role, confirmed with the group",
                         "cite": r.get("cite"), "from_rules": True}
        if V is not None:
            fp = fingerprint(V, m["ref"])
            if fp:
                m["fp"] = fp
    for p in g.get("ports") or []:
        if p["prov"] in DRAFT_PROV:
            p["prov"] = "engineer-confirmed"
    if g.get("home") and g["home"]["prov"] in DRAFT_PROV:
        g["home"] = {**g["home"], "prov": "engineer-confirmed"}
    for x in g.get("serves") or []:
        if x["prov"] in DRAFT_PROV:
            x["prov"] = "engineer-confirmed"
    if g["prov"] not in ENGINEER_PROV:
        g["prov"] = "engineer-confirmed"
    g.pop("fields", None)
    g["confirmed"] = date
    g["status"] = "confirmed"


def _take(doc: dict, part: str) -> dict | None:
    for g in doc["groups"]:
        for m in list(g["members"]):
            if m["ref"] == part:
                g["members"].remove(m)
                if part in g["anchors"]:
                    g["anchors"].remove(part)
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


def drop(doc: dict, g: dict) -> list[str]:
    doc["groups"].remove(g)
    gone = [g["id"]] + list(g.get("aliases") or [])
    doc["dropped"] = sorted(set(doc.get("dropped") or []) | set(gone))
    return [m["ref"] for m in g["members"] if not m.get("missing")]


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


def has_drafts(g: dict) -> bool:
    return bool(g["prov"] in DRAFT_PROV or g.get("fields") or g["status"] == "confirmed-members-changed"
                or any(m["prov"] in DRAFT_PROV or m.get("missing") or m.get("changed") for m in g["members"])
                or any(p["prov"] in DRAFT_PROV for p in g.get("ports") or [])
                or (g.get("home") and g["home"]["prov"] in DRAFT_PROV)
                or any(x["prov"] in DRAFT_PROV for x in g.get("serves") or []))


def confirm_cmd(g: dict, board: str) -> str | None:
    if not any(not m.get("missing") for m in g["members"]):
        return None
    if has_drafts(g):
        return f"embarch-atlas declare-group {board} {slug_of(g['id'])} --confirm"
    return None
