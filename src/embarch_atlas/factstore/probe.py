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
    if "|" in path:
        return next((v for v in (dig(fact, p) for p in path.split("|")) if v is not None), None)
    cur: Any = fact
    for part in path.split("."):
        if isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def digs(fact: Mapping[str, Any], path: str) -> list:
    found: list = [fact]
    for part in path.split("."):
        step: list = []
        for cur in found:
            if part == "*":
                step += list(cur.values()) if isinstance(cur, dict) else list(cur) if isinstance(cur, list) else []
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
                step.append(cur[int(part)])
            elif isinstance(cur, dict) and part in cur:
                step.append(cur[part])
        found = step
    return found


def holds(fact: Mapping[str, Any], path: str, want: Any, env: Mapping[str, Any]) -> bool:
    if "*" not in path.split("."):
        return same(dig(fact, path), want, env)
    return any(same(value, want, env) for value in digs(fact, path))


def variables_in(want: Any) -> set[str]:
    if not isinstance(want, dict):
        return set()
    if "var" in want and isinstance(want["var"], str):
        return {want["var"]}
    return set().union(*(variables_in(want[k]) for k in ("has", "not", "gt", "lt") if k in want))


def variable_of(want: Any) -> str | None:
    found = sorted(variables_in(want))
    return found[0] if found else None


def variables_used(pattern: Mapping[str, Any]) -> set[str]:
    used = set().union(*(variables_in(w) for w in (pattern.get("where") or {}).values()))
    of = pattern.get("of")
    return used | ({of} if isinstance(of, str) and of.startswith("$") else set())


def number(x: Any, env: Mapping[str, Any]) -> Decimal | None:
    if isinstance(x, dict) and "var" in x:
        x = env.get(x["var"])
    if isinstance(x, dict) and "q" in x:
        x = st.quantity(x["q"])
    if st.is_quantity(x):
        return st.amount(x)
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return Decimal(str(x))
    return None


def same(value: Any, want: Any, env: Mapping[str, Any] | None = None) -> bool:
    env = env or {}
    if isinstance(want, dict) and "not" in want:
        return not variables_in(want) - set(env) and not same(value, want["not"], env)
    if isinstance(want, dict) and "exists" in want:
        return (value is not None) is bool(want["exists"])
    if isinstance(want, dict) and ("gt" in want or "lt" in want):
        mine = number(value, env)
        for key, ok in (("gt", lambda a, b: a > b), ("lt", lambda a, b: a < b)):
            if key in want:
                other = number(want[key], env)
                if mine is None or other is None or not ok(mine, other):
                    return False
        return True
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
        if isinstance(wanted, dict) and ("re" in wanted or "q" in wanted):
            return isinstance(value, list) and any(same(x, wanted, env) for x in value)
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
            if loose and (value is None or variables_in(want) - set(env)):
                continue
            if not holds(f, path, want, env):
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


def scope_named(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if st.COVER_OF.match(value) and value != "*":
        return value
    plane = (st.contract()["kinds"].get(st.kind_of(value)) or {}).get("plane")
    levels = value.split(":")
    if len(levels) < 2:
        return None
    return {"board": "board:", "silicon": "chip:", "binding": "img:", "code": "img:"}.get(plane, "") + levels[1] if plane in (
        "board", "silicon", "binding", "code") else None


def scope_of(store: st.Store, pattern: Mapping[str, Any], image: str | None, env: Mapping[str, Any] | None = None) -> str | None:
    of = pattern.get("of")
    if isinstance(of, str) and of.startswith("$"):
        return scope_named((env or {}).get(of))
    if of:
        return of
    plane = (st.contract()["kinds"].get(pattern.get("kind")) or {}).get("plane")
    if plane in ("binding", "code"):
        return image
    levels = str(pattern.get("a") or "").split(":")
    if len(levels) > 2 and not is_glob(levels[1]) and plane in ("board", "silicon"):
        return ("board:" if plane == "board" else "chip:") + levels[1]
    return None


def seen_from(store: st.Store, pattern: Mapping[str, Any], image: str | None, env: Mapping[str, Any]) -> str | None:
    scope = scope_of(store, pattern, image, env)
    return scope if isinstance(scope, str) and scope.startswith("img:") else image


def absence(store: st.Store, pattern: Any, env: Mapping[str, Any], image: str | None, config: str | None) -> dict:
    if isinstance(pattern, list):
        return absent_join(store, pattern, env, image, config)
    image = seen_from(store, pattern, image, env)
    held = next(match(store, pattern, env, image, config, "held"), None)
    if held:
        return {"state": "refuted", "fact": held[0], "searched": []}
    record = next(match(store, pattern, env, image, config, "absent"), None)
    if record:
        return {"state": "absent", "fact": record[0], "searched": list(record[0]["absent"]["searched"])}
    row = store.covered(pattern.get("kind"), scope_of(store, pattern, image, env))
    if row:
        return {"state": "absent", "fact": None, "searched": list(row["sources"]), "kind": row["kind"], "of": row["of"]}
    return {"state": "uncovered", "fact": None, "searched": []}


def absent_join(store: st.Store, patterns: list[Mapping[str, Any]], env: Mapping[str, Any], image: str | None, config: str | None) -> dict:
    image = seen_from(store, patterns[0], image, env)
    found = solve(store, patterns, image, config, env, 1)
    if found:
        return {"state": "refuted", "fact": found[0][1][-1], "searched": []}
    rows = [store.covered(p.get("kind"), scope_of(store, p, image, env)) for p in patterns]
    if not all(rows):
        return {"state": "uncovered", "fact": None, "searched": []}
    return {"state": "absent", "fact": None, "searched": sorted({s for r in rows for s in r["sources"]}), "kind": rows[-1]["kind"],
            "of": rows[-1]["of"]}


def strength(facts: list[dict]) -> tuple[int, int]:
    order = st.contract()["provenance"]
    return min((st.rank(f["prov"]), order.index(f["prov"])) for f in facts) if facts else (9, 9)


def failure(store: st.Store, patterns: list[Mapping[str, Any]], image: str | None, config: str | None, env: Mapping[str, Any]) -> str:
    for n in range(len(patterns)):
        before = solve(store, patterns[:n], image, config, env) if n else [(dict(env), [])]
        if not solve(store, patterns[:n + 1], image, config, env):
            return "gap" if any(next(match(store, patterns[n], e, image, config, "gap"), None) for e, _ in before) else "missing"
    return "missing"


def groups_of(side: Mapping[str, Any]) -> list[tuple[list, list]]:
    shared = list(side.get("none") or [])
    if side.get("any"):
        return [(g, shared) if isinstance(g, list) else (list(g.get("all") or []), list(g.get("none") or []) + shared) for g in side["any"]]
    return [(list(side.get("all") or []), shared)]


def judged(store: st.Store, row: dict, nones: list, image: str | None, config: str | None) -> dict:
    row["absent"] = []
    for pattern in nones:
        found = absence(store, pattern, row["env"], image, config)
        if found["state"] == "refuted":
            row.update(result="missing", reason="the store holds what the need says is absent")
            break
        if found["state"] == "uncovered" and RESULTS.index(row["result"]) < RESULTS.index("gap"):
            row.update(result="gap", reason="nothing in the store says the search for the absence was complete")
        row["absent"].append(found)
    return row


def candidates(store: st.Store, side: Mapping[str, Any], image: str | None = None, config: str | None = None,
               env: Mapping[str, Any] | None = None) -> list[dict]:
    env = dict(env or {})
    rows = []
    for patterns, nones in groups_of(side):
        if not patterns and not nones:
            rows.append({"result": "missing", "facts": [], "prov": None, "env": env, "absent": []})
            continue
        solutions = solve(store, patterns, image, config, env) if patterns else [(env, [])]
        if not solutions:
            rows.append({"result": failure(store, patterns, image, config, env), "facts": [], "prov": None, "env": env, "absent": []})
        for bound, facts in solutions:
            prov = st.weakest(f["prov"] for f in facts)
            rows.append(judged(store, {"result": "held-proposed" if prov == "proposed" else "held", "facts": facts, "prov": prov,
                                       "env": bound}, nones, image, config))
    return sorted(rows, key=lambda r: (RESULTS.index(r["result"]), tuple(-x for x in strength(r["facts"]))))


def shown(row: Mapping[str, Any]) -> dict:
    out = {"result": row["result"], "facts": sorted(st.fact_key(f) for f in row["facts"]), "prov": row["prov"],
           "absent": [a for a in row["absent"] if a["state"] == "absent"]}
    if row.get("reason"):
        out["reason"] = row["reason"]
    return out


def outside(side: Mapping[str, Any]) -> dict:
    return {"result": "outside", "facts": [], "prov": None, "reason": side["outside"]["reason"], "absent": []}


def evaluate(store: st.Store, probe: Mapping[str, Any], image: str | None = None, config: str | None = None,
             env: Mapping[str, Any] | None = None) -> dict:
    if probe.get("outside"):
        return outside(probe)
    return shown(candidates(store, probe, image, config, env)[0])


def bound_in(side: Mapping[str, Any]) -> set[str]:
    return {v for patterns, _ in groups_of(side) for p in patterns if isinstance(p, dict) for v in p.get("bind") or {}}


def free_in(side: Mapping[str, Any]) -> set[str]:
    free: set[str] = set()
    for patterns, nones in groups_of(side):
        bound: set[str] = set()
        for p in patterns:
            free |= variables_used(p) - bound
            bound |= set(p.get("bind") or {})
        for entry in nones:
            local = set(bound)
            for p in entry if isinstance(entry, list) else [entry]:
                free |= variables_used(p) - local
                local |= set(p.get("bind") or {})
    return free


def evaluate_sides(store: st.Store, probe: Mapping[str, Any], image: str | None = None, config: str | None = None) -> list[dict]:
    first, second = probe["sides"]
    if first.get("outside") or second.get("outside") or not free_in(second) & bound_in(first):
        return [outside(s) if s.get("outside") else evaluate(store, s, image, config) for s in (first, second)]
    best = None
    for row in candidates(store, first, image, config)[:LIMIT]:
        other = candidates(store, second, image, config, row["env"])[0]
        key = (max(RESULTS.index(row["result"]), RESULTS.index(other["result"])), RESULTS.index(row["result"]) + RESULTS.index(other["result"]))
        if best is None or key < best[0]:
            best = (key, row, other)
    return [shown(best[1]), shown(best[2])]


MATCHERS = {"q", "tol", "re", "ci", "in", "has", "var", "not", "exists", "gt", "lt"}


def pattern_errors(pattern: Any, bound: set[str], minted: bool = False) -> list[str]:
    c = st.contract()
    if not isinstance(pattern, dict) or pattern.get("kind") not in c["kinds"]:
        return ["a pattern names a kind of the contract"]
    out = [f"pattern key {k} is not in the probe format" for k in sorted(set(pattern) - PATTERN_KEYS)]
    kind = c["kinds"][pattern["kind"]]
    address = pattern.get("a")
    if address is not None and kind.get("minted") and not minted:
        out.append(f"a {pattern['kind']} id is minted by its reader: match its fields, not its address")
    if isinstance(address, str) and kind.get("ordinal") and st.ORDINAL.search(address):
        out.append("an ordinal address moves with the code above it: match its fields")
    if pattern.get("status", "held") not in ("held", "absent"):
        out.append("a pattern asks for a held fact or an absence")
    of = pattern.get("of")
    if isinstance(of, str) and not of.startswith("$") and not st.COVER_OF.match(of):
        out.append("of names img:<image>, board:<board>, chip:<chip> or a variable bound to one of their facts")
    for path, want in (pattern.get("where") or {}).items():
        if isinstance(want, dict) and set(want) - MATCHERS:
            out.append(f"{path}: {sorted(set(want) - MATCHERS)[0]} is not a matcher of the probe format")
    out += [f"variable {v} is used before a pattern binds it" for v in sorted(variables_used(pattern) - bound)]
    out += [f"{v} is not a variable name" for v in pattern.get("bind") or {} if not VARIABLE.match(v)]
    out += [f"{v} is bound from {p}: a path with * names no one value" for v, p in (pattern.get("bind") or {}).items() if "*" in str(p).split(".")]
    return out


def side_errors(side: Mapping[str, Any], outer: set[str]) -> list[str]:
    out = []
    if "outside" in side:
        reason = (side["outside"] or {}).get("reason") if isinstance(side["outside"], dict) else None
        if reason not in st.contract()["outside"] or not side["outside"].get("text"):
            out.append("outside gives one reason of the contract's list and a sentence")
        return out
    if not (side.get("all") or side.get("any") or side.get("none")):
        return ["a probe names what the store must hold or must not hold"]
    for patterns, nones in groups_of(side):
        if not patterns and not nones:
            out.append("a probe names what the store must hold or must not hold")
        bound = set(outer)
        for pattern in patterns:
            out += pattern_errors(pattern, bound)
            bound |= set((pattern.get("bind") or {})) if isinstance(pattern, dict) else set()
        for entry in nones:
            local = set(bound)
            for pattern in entry if isinstance(entry, list) else [entry]:
                out += pattern_errors(pattern, local)
                local |= set((pattern.get("bind") or {})) if isinstance(pattern, dict) else set()
    return out


def lint(probe: Mapping[str, Any]) -> list[str]:
    if "sides" not in probe:
        return side_errors(probe, set())
    sides = probe["sides"]
    if not isinstance(sides, list) or len(sides) != 2:
        return ["a case probe has two sides"]
    first = side_errors(sides[0], set())
    return first + side_errors(sides[1], set() if "outside" in sides[0] else bound_in(sides[0]))
