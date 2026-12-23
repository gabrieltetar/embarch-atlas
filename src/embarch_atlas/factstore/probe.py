from __future__ import annotations

import fnmatch
import re
from decimal import Decimal
from typing import Any, Mapping

from . import store as st

RESULTS = ("held", "held-proposed", "gap", "missing", "outside", "no-probe")


def dig(fact: Mapping[str, Any], path: str) -> Any:
    cur: Any = fact
    for part in path.split("."):
        if isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur




def same(value: Any, want: Any) -> bool:
    if isinstance(want, dict) and "q" in want:
        if not st.is_quantity(value):
            return False
        target = st.quantity(want["q"])
        if value["u"] != target["u"]:
            return False
        a, b = st.amount(value), st.amount(target)
        return abs(a - b) <= abs(b) * Decimal(str(want.get("tol", "0")))
    if isinstance(want, dict) and "re" in want:
        return isinstance(value, str) and re.search(want["re"], value) is not None
    if isinstance(want, dict) and "ci" in want:
        return isinstance(value, str) and value.casefold() == str(want["ci"]).casefold()
    if isinstance(want, dict) and "in" in want:
        return value in want["in"]
    if isinstance(want, dict) and "has" in want:
        return isinstance(value, list) and want["has"] in value
    return value == want


def cited(store: st.Store, fact: Mapping[str, Any], want: Mapping[str, Any]) -> bool:
    for cite in fact.get("cites") or []:
        source = store.sources.get(cite["src"]) or {}
        if "path" in want and not fnmatch.fnmatchcase(str(source.get("path", "")), want["path"]):
            continue
        if "page" in want and cite.get("page") != want["page"]:
            continue
        if "line" in want and not (cite.get("line", -1) <= want["line"] <= cite.get("end", cite.get("line", -1))):
            continue
        return True
    return False


def find(store: st.Store, pattern: Mapping[str, Any], image: str | None = None, config: str | None = None,
         gaps: bool = False) -> list[dict]:
    out = []
    for f in store.facts:
        if "kind" in pattern and f["kind"] != pattern["kind"]:
            continue
        if "a" in pattern and not fnmatch.fnmatchcase(f["a"], pattern["a"]):
            continue
        if not store.visible(f, image, config):
            continue
        if f["status"] == "gap":
            if gaps and "a" in pattern:
                out.append(f)
            continue
        if all(same(dig(f, path), want) for path, want in (pattern.get("where") or {}).items()) \
                and ("cite" not in pattern or cited(store, f, pattern["cite"])):
            out.append(f)
    return out


def evaluate(store: st.Store, probe: Mapping[str, Any], image: str | None = None, config: str | None = None) -> dict:
    if probe.get("outside"):
        return {"result": "outside", "facts": [], "prov": None, "reason": probe["outside"]}
    best = None
    if any(h["status"] == "held" for pattern in probe.get("none") or [] for h in find(store, pattern, image, config)):
        return {"result": "missing", "facts": [], "prov": None, "reason": "the store holds what the need says is absent"}
    for patterns in probe.get("any") or [probe.get("all") or []]:
        facts, gap, missing = [], 0, 0
        for pattern in patterns:
            hits = find(store, pattern, image, config, gaps=True)
            held = [h for h in hits if h["status"] == "held"]
            if held:
                facts += held
            elif hits:
                gap += 1
            else:
                missing += 1
        prov = st.weakest(f["prov"] for f in facts)
        if not patterns or missing:
            result = "missing"
        elif gap:
            result = "gap"
        else:
            result = "held-proposed" if prov == "proposed" else "held"
        row = {"result": result, "facts": sorted(st.fact_key(f) for f in facts), "prov": prov}
        if best is None or RESULTS.index(result) < RESULTS.index(best["result"]):
            best = row
    return best or {"result": "missing", "facts": [], "prov": None}
