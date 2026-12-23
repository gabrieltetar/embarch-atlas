from __future__ import annotations

import fnmatch
import re
from decimal import Decimal
from typing import Any, Iterator, Mapping

from . import store as st

RESULTS = ("held", "held-proposed", "gap", "missing", "outside", "no-probe")
GLOB = re.compile(r"[*?\[]")
VARIABLE = re.compile(r"^\$[a-z][a-z0-9_]*$")
PATTERN_KEYS = {"kind", "a", "of", "where", "cite", "bind", "status", "field"}
LIMIT = 256


def is_glob(address: str) -> bool:
    return GLOB.search(address) is not None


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


def variable_of(want: Any) -> str | None:
    if isinstance(want, dict) and "var" in want:
        return want["var"]
    if isinstance(want, dict) and isinstance(want.get("has"), dict) and "var" in want["has"]:
        return want["has"]["var"]
    return None


def variables_used(pattern: Mapping[str, Any]) -> set[str]:
    return {v for v in (variable_of(w) for w in (pattern.get("where") or {}).values()) if v}


def same(value: Any, want: Any, env: Mapping[str, Any] | None = None) -> bool:
    env = env or {}
    if isinstance(want, dict) and "var" in want:
        return want["var"] in env and value == env[want["var"]]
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
        wanted = want["has"]
        if isinstance(wanted, dict) and "var" in wanted:
            return isinstance(value, list) and wanted["var"] in env and env[wanted["var"]] in value
        if isinstance(wanted, dict) and "re" in wanted:
            return isinstance(value, list) and any(isinstance(x, str) and re.search(wanted["re"], x) for x in value)
        return isinstance(value, list) and wanted in value
    return value == want


def cited(store: st.Store, fact: Mapping[str, Any], want: Mapping[str, Any]) -> bool:
    for cite in fact.get("cites") or []:
        source = store.sources.get(cite["src"]) or {}
        paths = [str(source.get("path", ""))] + [str((store.sources.get(x) or {}).get("path", "")) for x in source.get("in") or []]
        if "path" in want and not any(fnmatch.fnmatchcase(p, want["path"]) for p in paths):
            continue
        if "page" in want and cite.get("page") != want["page"]:
            continue
        if "key" in want and not fnmatch.fnmatchcase(str(cite.get("key", "")), want["key"]):
            continue
        if "line" in want and not (cite.get("line", -1) <= want["line"] <= cite.get("end", cite.get("line", -1))):
            continue
        return True
    return False


def pool(store: st.Store, pattern: Mapping[str, Any]) -> list[dict]:
    address = pattern.get("a")
    if isinstance(address, str) and not is_glob(address):
        return [f for f in store.by_address.get(address, []) if f["kind"] == pattern.get("kind", f["kind"])]
    return store.by_kind.get(pattern.get("kind"), [])


def match(store: st.Store, pattern: Mapping[str, Any], env: Mapping[str, Any], image: str | None, config: str | None,
          status: str | None = None) -> Iterator[tuple[dict, dict]]:
    status = status or pattern.get("status", "held")
    loose = status != "held"
    address = pattern.get("a")
    for f in pool(store, pattern):
        if f["status"] != status or not store.visible(f, image, config):
            continue
        if isinstance(address, str) and not fnmatch.fnmatchcase(f["a"], address):
            continue
        ok = True
        for path, want in (pattern.get("where") or {}).items():
            value = dig(f, path)
            if loose and (value is None or (variable_of(want) and variable_of(want) not in env)):
                continue
            if not same(value, want, env):
                ok = False
                break
        if not ok or ("cite" in pattern and not loose and not cited(store, f, pattern["cite"])):
            continue
        bound = dict(env)
        for var, path in (pattern.get("bind") or {}).items():
            value = dig(f, path)
            if value is None or (var in bound and bound[var] != value):
                ok = False
                break
            bound[var] = value
        if ok:
            yield f, bound


def solve(store: st.Store, patterns: list[Mapping[str, Any]], image: str | None = None, config: str | None = None,
          env: Mapping[str, Any] | None = None, limit: int = LIMIT) -> list[tuple[dict, list[dict]]]:
    out: list[tuple[dict, list[dict]]] = []

    def step(n: int, bound: Mapping[str, Any], facts: list[dict]) -> None:
        if len(out) >= limit:
            return
        if n == len(patterns):
            out.append((dict(bound), list(facts)))
            return
        for f, e in match(store, patterns[n], bound, image, config):
            step(n + 1, e, facts + [f])

    step(0, env or {}, [])
    return out


def scope_of(store: st.Store, pattern: Mapping[str, Any], image: str | None) -> str | None:
    if pattern.get("of"):
        return pattern["of"]
    plane = (st.contract()["kinds"].get(pattern.get("kind")) or {}).get("plane")
    if plane in ("binding", "code"):
        return image
    levels = str(pattern.get("a") or "").split(":")
    if len(levels) > 2 and not is_glob(levels[1]) and plane in ("board", "silicon"):
        return ("board:" if plane == "board" else "chip:") + levels[1]
    return None


def absence(store: st.Store, pattern: Mapping[str, Any], env: Mapping[str, Any], image: str | None, config: str | None) -> dict:
    held = next(match(store, pattern, env, image, config, "held"), None)
    if held:
        return {"state": "refuted", "fact": held[0], "searched": []}
    record = next(match(store, pattern, env, image, config, "absent"), None)
    if record:
        return {"state": "absent", "fact": record[0], "searched": list(record[0]["absent"]["searched"])}
    row = store.covered(pattern.get("kind"), scope_of(store, pattern, image))
    if row:
        return {"state": "absent", "fact": None, "searched": list(row["sources"]), "kind": row["kind"], "of": row["of"]}
    return {"state": "uncovered", "fact": None, "searched": []}


def positive(store: st.Store, patterns: list[Mapping[str, Any]], image: str | None, config: str | None) -> dict:
    solutions = solve(store, patterns, image, config)
    if solutions:
        order = st.contract()["provenance"]
        strength = lambda s: min((st.rank(f["prov"]), order.index(f["prov"])) for f in s[1]) if s[1] else (9, 9)
        env, facts = max(solutions, key=strength)
        prov = st.weakest(f["prov"] for f in facts)
        return {"result": "held-proposed" if prov == "proposed" else "held", "facts": facts, "prov": prov, "env": env}
    for n in range(len(patterns)):
        before = solve(store, patterns[:n], image, config) or ([({}, [])] if n == 0 else [])
        if not solve(store, patterns[:n + 1], image, config):
            gap = any(next(match(store, patterns[n], env, image, config, "gap"), None) for env, _ in before)
            return {"result": "gap" if gap else "missing", "facts": [], "prov": None, "env": {}}
    return {"result": "missing", "facts": [], "prov": None, "env": {}}


def evaluate(store: st.Store, probe: Mapping[str, Any], image: str | None = None, config: str | None = None) -> dict:
    if probe.get("outside"):
        return {"result": "outside", "facts": [], "prov": None, "reason": probe["outside"]["reason"], "absent": []}
    groups = probe.get("any") or ([probe["all"]] if probe.get("all") else [[]])
    best = None
    for patterns in groups:
        row = positive(store, patterns, image, config) if patterns else {"result": "held", "facts": [], "prov": None, "env": {}}
        row["absent"] = []
        if not patterns and not probe.get("none"):
            row["result"] = "missing"
        for pattern in probe.get("none") or []:
            found = absence(store, pattern, row["env"], image, config)
            if found["state"] == "refuted":
                row.update(result="missing", reason="the store holds what the need says is absent")
                break
            if found["state"] == "uncovered" and RESULTS.index(row["result"]) < RESULTS.index("gap"):
                row.update(result="gap", reason="nothing in the store says the search for the absence was complete")
            row["absent"].append(found)
        if best is None or RESULTS.index(row["result"]) < RESULTS.index(best["result"]):
            best = row
    out = {"result": best["result"], "facts": sorted(st.fact_key(f) for f in best["facts"]), "prov": best["prov"],
           "absent": [a for a in best["absent"] if a["state"] == "absent"]}
    if best.get("reason"):
        out["reason"] = best["reason"]
    return out


def pattern_errors(pattern: Any, bound: set[str]) -> list[str]:
    c = st.contract()
    if not isinstance(pattern, dict) or pattern.get("kind") not in c["kinds"]:
        return ["a pattern names a kind of the contract"]
    out = [f"pattern key {k} is not in the probe format" for k in sorted(set(pattern) - PATTERN_KEYS)]
    kind = c["kinds"][pattern["kind"]]
    address = pattern.get("a")
    if address is not None and kind.get("minted"):
        out.append(f"a {pattern['kind']} id is minted by its reader: match its fields, not its address")
    if isinstance(address, str) and kind.get("ordinal") and st.ORDINAL.search(address):
        out.append("an ordinal address moves with the code above it: match its fields")
    if pattern.get("status", "held") not in ("held", "absent"):
        out.append("a pattern asks for a held fact or an absence")
    out += [f"variable {v} is used before a pattern binds it" for v in sorted(variables_used(pattern) - bound)]
    out += [f"{v} is not a variable name" for v in pattern.get("bind") or {} if not VARIABLE.match(v)]
    return out


def lint(probe: Mapping[str, Any]) -> list[str]:
    out = []
    if "outside" in probe:
        reason = (probe["outside"] or {}).get("reason") if isinstance(probe["outside"], dict) else None
        if reason not in st.contract()["outside"] or not probe["outside"].get("text"):
            out.append("outside gives one reason of the contract's list and a sentence")
        return out
    for side in probe.get("sides") or [probe]:
        for group in side.get("any") or [side.get("all") or []]:
            bound: set[str] = set()
            for pattern in group:
                out += pattern_errors(pattern, bound)
                bound |= set((pattern.get("bind") or {})) if isinstance(pattern, dict) else set()
            for pattern in side.get("none") or []:
                out += pattern_errors(pattern, bound)
        if not (side.get("all") or side.get("any") or side.get("none")):
            out.append("a probe names what the store must hold or must not hold")
    return out
