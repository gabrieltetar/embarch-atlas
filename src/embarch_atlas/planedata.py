"""The binding and product planes' data: what each member footprint holds there, which settings belong to which
feature, how far each requirement is traced into the firmware, the interface items and the modes.

Everything is computed per build from the files the join already reads and written only to `graph.json`; a product
file never receives any of it.
"""
from __future__ import annotations

import collections
import re

from embarch_atlas import addresses

FW_ROOT = "fw:"
SHORT_NAME_MAX = 24
NODE_CHIPS = 2
CHIP_H = 22.0
CHIP_PAD = 8.0
CHIP_W = 160.0
SYMBOL = re.compile(r"\b[A-Z][A-Z0-9_]+\b")
CLASS_WORD = re.compile(r"[^A-Za-z0-9]+")
TRACED, LINKED, NO_CODE = "traced", "linked", "no-code"
ENGINEER = ("engineer-confirmed", "engineer-declared")


def vendor_name(label: str) -> str:
    return re.sub(r"_(S|NS)$", "", re.sub(r"^GLOBAL_", "", str(label)))


def node_class(path: str) -> str:
    base = path.rstrip("/").rsplit("/", 1)[-1].split("@", 1)[0]
    return CLASS_WORD.sub(" ", base).strip().upper()


def block_full_name(label: str, node: str | None, dt_nodes: dict) -> str:
    n = dt_nodes.get(node) if node else None
    labels = (n or {}).get("labels") or []
    if not labels:
        return vendor_name(label)
    cls = node_class(node)
    return f"{labels[0]} · {cls}" if cls else labels[0]


def short_block_name(full: str) -> str:
    if len(full) <= SHORT_NAME_MAX:
        return full
    head = full.split(" · ", 1)[0]
    return head if len(head) <= SHORT_NAME_MAX else head[:SHORT_NAME_MAX - 1] + "…"


def block_name(label: str, node: str | None, dt_nodes: dict) -> tuple[str, str]:
    return short_block_name(block_full_name(label, node, dt_nodes)), vendor_name(label)


def _module_dir(mod: str) -> str | None:
    if not mod.startswith("code:"):
        return None
    root, _, path = mod[5:].partition(":")
    if not path or re.search(r"\.[ch]$", path):
        return None
    return f"{root}:{path.rstrip('/')}/"


def _module_owners(features: list[dict], top_of: dict) -> dict[str, set[str]]:
    out: dict[str, set[str]] = collections.defaultdict(set)
    for f in features:
        for link in f.get("modules") or []:
            if not link.get("missing"):
                out[link["id"]].add(top_of.get(f["id"], f["id"]))
    return out


def settings(kconfig: dict | None, features: list[dict], top_of: dict) -> tuple[list[dict], int]:
    syms = (kconfig or {}).get("symbols") or {}
    owners = _module_owners(features, top_of)
    dirs = {d: (m, tops) for m, tops in owners.items() if (d := _module_dir(m))}
    chosen = {s: e for s, e in syms.items() if e.get("asg") or (any(str(a).startswith(FW_ROOT) for a in e.get("at") or [])
                                                                  and e.get("v") not in (None, ""))}
    home: dict[str, tuple[str | None, str, str, list[str]]] = {}
    for sym, e in sorted(chosen.items()):
        hits = [(d, m, tops) for d, (m, tops) in dirs.items() for a in e.get("at") or [] if str(a).startswith(d)]
        tops = set().union(*(t for _d, _m, t in hits)) if hits else set()
        if tops:
            mods = sorted({m for _d, m, _t in hits})
            feat = next(iter(tops)) if len(tops) == 1 else None
            home[sym] = (feat, "1", f"defined under {', '.join(sorted({d.rstrip('/') for d, _m, _t in hits}))}, a module of "
                                    + (feat if feat else "two features"), mods)
    for sym, e in sorted(chosen.items()):
        if sym in home:
            continue
        named = [s for s in SYMBOL.findall(str(e.get("dep") or "")) if s in home and home[s][0]]
        tops = {home[s][0] for s in named}
        if tops:
            feat = next(iter(tops)) if len(tops) == 1 else None
            home[sym] = (feat, "2", f"depends on {', '.join(sorted(named))}", sorted({m for s in named for m in home[s][3]}))
    out = []
    for sym in sorted(home):
        feat, rule, basis, mods = home[sym]
        e = syms[sym]
        out.append({"id": f"cfg:{sym}", "name": sym, "feature": feat, "prov": "deterministic", "value": _value(e),
                    "gates": mods, "rule": f"rule {rule}: {basis}"})
    return out, len(chosen) - len(home)


def _value(e: dict):
    v, t = e.get("v"), e.get("t")
    if t in ("int", "hex") and isinstance(v, str):
        try:
            return int(v, 0)
        except ValueError:
            return v
    return v


def requirement_cover(req: dict, features: dict[str, dict], children: dict[str, list[str]], homed: set[str],
                      acts: dict[str, dict], calls_nothing: set[str], shared: set[str] = frozenset()) -> dict:
    fids = [f for f in req.get("features") or [] if f in features]
    fam = {x for f in fids for x in [f, *children.get(f, [])]}
    circuit = bool(fam & homed)
    drafted = any(link["id"] == req["id"] and link.get("prov") not in ENGINEER
                  for f in fids for link in features[f].get("requirements") or [])
    mods = {link["id"] for f in fam for link in features[f].get("modules") or [] if not link.get("missing") and link["id"] not in shared}

    def doing(a: dict | None) -> bool:
        return bool(a) and a.get("reach") == "product" and a["id"] not in calls_nothing and bool(a.get("calls_out") or a.get("sinks"))

    claims = [c for f in fam for c in features[f].get("activities") or [] if req["id"] in (c.get("requirements") or [])]
    for c in claims:
        if c.get("prov") in ENGINEER and doing(acts.get(c["id"])):
            return {"circuit": circuit, "code": TRACED, "drafted": drafted, "by": c["id"]}
    drafted = drafted or any(c.get("prov") not in ENGINEER for c in claims)
    own = [a for a in acts.values() if a.get("feature") in fam]
    if not mods or (claims and not any(doing(acts.get(c["id"])) for c in claims)) or (own and not any(doing(a) for a in own)):
        return {"circuit": circuit, "code": NO_CODE, "drafted": drafted, "by": None}
    return {"circuit": circuit, "code": LINKED, "drafted": drafted, "by": None}


def shared_modules(features: list[dict], top_of: dict, origin: str | None) -> set[str]:
    owners = _module_owners(features, top_of)
    return {m for m, tops in owners.items() if len(tops) > 1 or (origin is not None and origin in tops)}


def ifc_items(fl: dict | None, fmods: dict[str, str]) -> tuple[list[dict], int]:
    items = (fl or {}).get("ifc") or []
    by_feat = collections.Counter(fmods.get(i.get("module") or "") for i in items)
    out, rest = [], 0
    for i in items:
        handlers = i.get("handlers") or []
        own = str(i.get("module") or "").startswith("code:" + FW_ROOT) or any(str(h[0] or "").startswith("code:" + FW_ROOT)
                                                                              for h in handlers)
        feat = fmods.get(i.get("module") or "")
        if not own and by_feat[feat] != 1:
            rest += 1
            continue
        if not addresses.well_formed(i["id"]):
            rest += 1
            continue
        out.append({"id": i["id"], "name": i.get("name") or i["id"].rsplit(":", 1)[-1], "feature": feat, "prov": "deterministic",
                    "kind": i.get("kind") or "table", "own": own,
                    "handlers": [h[1] for h in handlers if str(h[0] or "").startswith("code:" + FW_ROOT)] or [h[1] for h in handlers],
                    "ext": i.get("ext")})
    return out, rest


def modes(story: dict | None) -> list[dict]:
    out = []
    for m in (story or {}).get("modes") or []:
        out.append({"id": m["id"], "name": m["name"], "feature": None, "prov": m.get("prov") or "llm-unverified",
                    "status": m.get("status") or "proposed", "state": m.get("state"), "cite": m.get("cite"),
                    "requirements": list(m.get("requirements") or [])})
    return out


def chips(holder: dict, ids: list[str]) -> dict[str, dict]:
    out = {}
    w = round(max(min(holder["w"] - 2 * CHIP_PAD, CHIP_W), 1.0), 1)
    for k, i in enumerate(ids[:NODE_CHIPS]):
        y = CHIP_PAD + k * (CHIP_H + 4)
        if y + CHIP_H > holder["h"]:
            break
        out[i] = {"in": holder["id"], "x": CHIP_PAD, "y": y, "w": w, "h": CHIP_H}
    return out
