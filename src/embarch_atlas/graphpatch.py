"""A configuration's graph.json served as a patch of the primary's, one patch per top-level section.

A section that is a dict is patched by key, a list whose items each carry a unique `id` is patched by id, and any
other section that differs is replaced whole. Applying `diff(primary, full)` to the primary gives `full` with the
same keys in the same order, so the two serialise to the same bytes.
"""
from __future__ import annotations

import json
from typing import Any

SECTION_KIND = {
    "schema": "replace", "atlas": "replace", "target": "replace", "board": "replace", "app": "replace",
    "commit": "replace", "created": "replace", "fw": "replace", "zephyr": "replace", "product": "dict",
    "vocab": "dict", "layout": "dict", "clusters": "list", "clusters_use": "replace", "nodes": "list",
    "edges": "replace", "nets": "dict", "problems": "list", "info": "dict", "checks": "replace",
    "summary": "replace", "docs": "dict", "code_note": "replace", "counts": "dict", "boards": "replace",
    "groups": "list", "features": "list", "entities": "list", "planes": "list", "map": "dict", "why": "dict",
    "trails": "list", "story": "dict", "changes": "replace", "near": "dict", "portals": "list",
    "violations": "dict", "rules": "list", "hardware": "dict", "build_kind": "replace",
    "activities": "list", "threads": "list", "machines": "list", "objects": "list", "apis": "list", "cards": "list",
    "settings": "list", "ifc": "list", "modes": "list", "sample": "dict", "platform": "dict", "sw": "list", "walks": "dict",
}


class UnknownSection(ValueError):
    pass


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, ensure_ascii=False) == json.dumps(b, ensure_ascii=False)


def _ids(items: Any) -> list[str] | None:
    if not isinstance(items, list) or not all(isinstance(x, dict) and isinstance(x.get("id"), str) for x in items):
        return None
    ids = [x["id"] for x in items]
    return ids if len(set(ids)) == len(ids) else None


def kind_of(section: str) -> str:
    if section not in SECTION_KIND:
        raise UnknownSection(f"graph.json section {section!r} has no patch kind in graphpatch.SECTION_KIND")
    return SECTION_KIND[section]


def section_patch(section: str, base: Any, full: Any) -> dict:
    kind = kind_of(section)
    if kind == "dict" and isinstance(base, dict) and isinstance(full, dict):
        return {"kind": "dict", "set": {k: v for k, v in full.items() if k not in base or not _same(base[k], v)},
                "del": [k for k in base if k not in full], "order": list(full)}
    if kind == "list" and _ids(base) is not None and _ids(full) is not None:
        old = {x["id"]: x for x in base}
        return {"kind": "list", "put": [x for x in full if x["id"] not in old or not _same(old[x["id"]], x)],
                "order": [x["id"] for x in full]}
    return {"kind": "replace", "value": full}


def diff(base: dict, full: dict) -> dict:
    """The patch that turns `base` into `full`: {"order": the top-level keys of full, "patch": {section: patch}}."""
    patch = {}
    for k, v in full.items():
        kind_of(k)
        if k in base and _same(base[k], v):
            continue
        patch[k] = section_patch(k, base.get(k), v) if k in base else {"kind": "replace", "value": v}
    return {"order": list(full), "patch": patch}


def apply_section(base: Any, p: dict) -> Any:
    if p["kind"] == "replace":
        return p["value"]
    if p["kind"] == "dict":
        merged = {k: v for k, v in base.items() if k not in set(p.get("del") or [])}
        merged.update(p.get("set") or {})
        return {k: merged[k] for k in p["order"]}
    put = {x["id"]: x for x in p.get("put") or []}
    old = {x["id"]: x for x in base}
    return [put[i] if i in put else old[i] for i in p["order"]]


def apply(base: dict, d: dict) -> dict:
    out = {}
    for k in d["order"]:
        out[k] = apply_section(base.get(k), d["patch"][k]) if k in d["patch"] else base[k]
    return out
