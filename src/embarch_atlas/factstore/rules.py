from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from . import probe
from . import store as st

VERSION = "0.4.0"
BRIDGE = "bridge"
PIN_LABEL = "pin-label-vs-net"
BOM = "bom-vs-schematic"
STATED = "use-vs-stated"
GENERIC = (PIN_LABEL, BOM, STATED)
NAME = re.compile(r"[^A-Z0-9]")


def reader() -> dict:
    here = Path(__file__).resolve().parent
    code = st.digest(b"".join((here / name).read_bytes() for name in ("rules.py", "probe.py")))
    return {"name": "rules", "version": VERSION, "code": code, "planes": []}


def family(rule: str) -> str:
    return rule.partition(":")[0]


def side_of(fact: Mapping[str, Any]) -> str:
    return st.contract()["sides"][fact["plane"]]


def side(fact: Mapping[str, Any], value: Any) -> dict:
    return {"side": side_of(fact), "fact": fact["a"], "value": value, "cites": fact.get("cites") or []}


def absent_side(kind: str, found: Mapping[str, Any]) -> dict:
    row = {"side": st.contract()["sides"][st.contract()["kinds"][kind]["plane"]], "fact": found["fact"]["a"] if found.get("fact") else None,
           "value": None, "cites": [], "absent": {"kind": kind, "searched": sorted(found["searched"])}}
    if found.get("of"):
        row["absent"]["of"] = found["of"]
    return row


def pair_of(sides: Iterable[Mapping[str, Any]]) -> str:
    order = st.contract()["side_order"]
    return "-".join(sorted((s["side"] for s in sides), key=order.index))


def evaluation(rule: str, field: str | None, subject: Iterable[str], sides: list[dict], raised: bool, image: str | None,
               read: Iterable[Mapping[str, Any]]) -> dict:
    read = {st.fact_key(f): f for f in read}
    return {"rule": rule, "field": field, "pair": pair_of(sides), "subject": sorted(set(subject)), "sides": sides, "raised": raised,
            "image": image, "read": list(read.values())}


def not_run(rule: str, subject: Iterable[str], reason: str, image: str | None = None, field: str | None = None) -> dict:
    return {"rule": rule, "field": field, "subject": sorted(set(subject)), "reason": reason, "image": image}


def compare(cmp: str, a: Any, b: Any, tol: str | None = None) -> bool | None:
    if cmp == "same-text":
        return None if not isinstance(a, str) or not isinstance(b, str) else NAME.sub("", a.upper()) == NAME.sub("", b.upper())
    if cmp == "within":
        if not st.is_quantity(a) or not isinstance(b, dict):
            return None
        low, high = b.get("min"), b.get("max")
        if not (st.is_quantity(low) or st.is_quantity(high)) or any(st.is_quantity(x) and x["u"] != a["u"] for x in (low, high)):
            return None
        return (not st.is_quantity(low) or st.amount(a) >= st.amount(low)) and (not st.is_quantity(high) or st.amount(a) <= st.amount(high))
    if not st.is_quantity(a) or not st.is_quantity(b) or a["u"] != b["u"]:
        return None
    x, y = st.amount(a), st.amount(b)
    if cmp == "equals":
        return abs(x - y) <= abs(y) * Decimal(tol or "0")
    if cmp == "at-most":
        return x <= y
    if cmp == "at-least":
        return x >= y
    if cmp == "multiple-of":
        return y != 0 and x % y == 0
    return None


def pick(fact: Mapping[str, Any], field: str | None) -> Any:
    return fact.get("v") if field is None else probe.dig(fact, field)


def image_of(facts: Iterable[Mapping[str, Any]]) -> str | None:
    return next((f["scope"]["image"] for f in facts if (f.get("scope") or {}).get("image")), None)


def paired(store: st.Store, image: str | None, config: str) -> bool:
    return image is None or config in store.image(image)["pairing"]["configs"]


def bridge_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations, skipped = [], []
    for bridge in store.select(kind="bridge", held=True):
        v = bridge["v"]
        rule = f"{BRIDGE}:{bridge['a'].partition(':')[2]}"
        field = v["a"].get("field")
        if st.rank(bridge["prov"]) == 0:
            skipped.append(not_run(rule, [bridge["a"]], "the bridge is proposed: no rule asserts from a proposed fact", field=field))
            continue
        context = [bridge]
        fitted = v.get("needs_fitted")
        if fitted:
            parts = [p for p in store.select(kind="part", config=config, held=True)
                     if p["v"].get("type") == fitted and p["v"].get("fitted") is not False]
            if not parts:
                skipped.append(not_run(rule, [bridge["a"]], f"no fitted part of {fitted} in {config}", field=field))
                continue
            context += parts + store.by_address.get(fitted, [])
        left = [v["a"], *(v.get("via") or [])]
        if v["cmp"] == "exists":
            solutions = probe.solve(store, left, None, config)
            if not solutions:
                skipped.append(not_run(rule, [bridge["a"]], "a side holds no fact: a", field=field))
            for env, facts in solutions:
                image = image_of(facts)
                if not paired(store, image, config):
                    continue
                a = facts[0]
                bound = [f["a"] for f in facts] + [bridge["a"]]
                found = probe.absence(store, v["b"], env, image, config)
                if found["state"] == "uncovered":
                    skipped.append(not_run(rule, bound, "nothing says the search for side b was complete", image, field))
                elif found["state"] == "refuted":
                    b = found["fact"]
                    evaluations.append(evaluation(rule, field, bound, [side(a, pick(a, field)), side(b, pick(b, v["b"].get("field")))],
                                                  False, image, [*context, *facts, b]))
                else:
                    read = [*context, *facts] + ([found["fact"]] if found["fact"] else [])
                    evaluations.append(evaluation(rule, field, bound, [side(a, pick(a, field)), absent_side(v["b"]["kind"], found)],
                                                  True, image, read))
            continue
        solutions = probe.solve(store, [*left, v["b"]], None, config)
        if not solutions:
            missing = "a" if not probe.solve(store, [v["a"]], None, config) else "b"
            skipped.append(not_run(rule, [bridge["a"]], "a side holds no fact: " + missing, field=field))
        for env, facts in solutions:
            a, b = facts[0], facts[-1]
            image = image_of(facts)
            if not paired(store, image, config):
                continue
            va, vb = pick(a, field), pick(b, v["b"].get("field"))
            subject = [a["a"], b["a"]]
            verdict = compare(v["cmp"], va, vb, v.get("tol"))
            if verdict is None:
                skipped.append(not_run(rule, subject, "the two values do not compare: " + v["cmp"], image, field))
                continue
            evaluations.append(evaluation(rule, field, subject, [side(a, va), side(b, vb)], not verdict, image, [*context, *facts]))
    return evaluations, skipped


def pin_label_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations: list[dict] = []
    for image in store.manifest["images"]:
        if config not in image["pairing"]["configs"] or not image.get("built"):
            continue
        nets: dict[str, list[tuple[dict, dict]]] = {}
        for pad in store.select(kind="pad", config=config, held=True):
            net = store.get(pad["v"].get("net") or "", config)
            if pad["v"].get("part") == image.get("part") and pad["v"].get("chip_pin") and net and net["status"] == "held" and net["v"].get("named"):
                nets.setdefault(NAME.sub("", net["v"]["name"].upper()), []).append((pad, net))
        part = store.by_address.get(image.get("part") or "", [])
        for use in store.select(kind="use", image=image["id"], held=True):
            label = use["v"].get("label")
            found = nets.get(NAME.sub("", label.upper())) if use["v"]["aspect"] == "pin" and label else None
            if not found:
                continue
            on = sorted({pad["v"]["chip_pin"] for pad, _ in found})
            read = [use, *part] + [f for pair in found for f in pair]
            evaluations.append(evaluation(PIN_LABEL, "pin", [use["a"]], [side(use, use["v"]["subject"]), side(found[0][0], on)],
                                          use["v"]["subject"] not in on, image["id"], read))
    return evaluations, []


def bom_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations, skipped = [], []
    parts = {f["a"].partition(":")[2]: f for f in store.select(kind="part", config=config, held=True)}
    boms = {f["a"].partition(":")[2]: f for f in store.select(kind="bom", config=config, held=True)}
    if not boms:
        return [], [not_run(BOM, [], f"no bill of materials in {config}")]
    for ref in sorted(set(parts) & set(boms)):
        part, bom = parts[ref], boms[ref]
        for field in ("value", "mpn"):
            a, b = part["v"].get(field), bom["v"].get(field)
            if a is None or b is None:
                continue
            evaluations.append(evaluation(f"{BOM}:{field}", field, [part["a"]], [side(part, a), side(bom, b)], a != b, None, [part, bom]))
    boards = {b["board"] for b in store.config(config)["boards"]}
    for kind, have, lack in (("part", boms, parts), ("bom", parts, boms)):
        for ref in sorted(set(have) - set(lack)):
            fact = have[ref]
            if ref.partition(":")[0] not in boards & {r.partition(":")[0] for r in lack} or fact["v"].get("fitted") is False:
                continue
            address = f"{kind}:{ref}"
            found = probe.absence(store, {"kind": kind, "a": address}, {}, None, config)
            if found["state"] != "absent":
                skipped.append(not_run(f"{BOM}:present", [fact["a"]], f"nothing says every {kind} of the board was read", field="present"))
                continue
            read = [fact] + ([found["fact"]] if found["fact"] else [])
            sides = [side(fact, fact["v"].get("mpn") or fact["v"].get("text") or ref), absent_side(kind, found)]
            evaluations.append(evaluation(f"{BOM}:present", "present", [fact["a"]], sides, True, None, read))
    return evaluations, skipped


def stated_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations: list[dict] = []
    for image in store.manifest["images"]:
        if config not in image["pairing"]["configs"]:
            continue
        for use in store.select(kind="use", image=image["id"], held=True):
            value = use["v"].get("quantity", use["v"].get("value"))
            for row in use["v"].get("stated") or []:
                by = store.get(row["by"], config)
                if by is None or by["status"] != "held":
                    continue
                evaluations.append(evaluation(STATED, use["v"]["setting"], [use["a"], by["a"]], [side(use, value), side(by, row["value"])],
                                              row["value"] != value, image["id"], [use, by]))
    return evaluations, []


RULES: tuple[Callable[[st.Store, str], tuple[list[dict], list[dict]]], ...] = (bridge_rule, pin_label_rule, bom_rule, stated_rule)


def identity(e: Mapping[str, Any]) -> tuple:
    return (e["rule"], tuple(e["subject"]))


def net_pads(store: st.Store, config: str) -> dict[str, str]:
    """The pad that names each net in a finding's key: its first one, in the configuration the reworks start from, so neither a
    rename of the net nor a rework moves the key. A net the base lacks takes its first pad in the configuration itself."""
    chain = [config]
    while (store.config(chain[-1]) or {}).get("base") not in (None, *chain):
        chain.append(store.config(chain[-1])["base"])
    out: dict[str, str] = {}
    for one in reversed(chain):
        first: dict[str, str] = {}
        for pad in store.select(kind="pad", config=one, held=True):
            if pad["v"].get("net"):
                first[pad["v"]["net"]] = min(pad["a"], first.get(pad["v"]["net"], pad["a"]))
        out = {**first, **out}
    return out


def merged(evaluations: Iterable[dict]) -> list[dict]:
    out: dict[tuple, dict] = {}
    for e in evaluations:
        held = out.get(identity(e))
        if held is None:
            out[identity(e)] = dict(e, read=list(e["read"]))
            continue
        if (held["raised"], held["sides"]) != (e["raised"], e["sides"]):
            raise ValueError(f"two different evaluations of {e['rule']} share the subject {', '.join(e['subject'])}")
        seen = {st.fact_key(f) for f in held["read"]}
        held["read"] += [f for f in e["read"] if st.fact_key(f) not in seen]
    return list(out.values())


def reworks(store: st.Store, e: Mapping[str, Any], config: str) -> list[str]:
    seen = {}
    for fact in e["read"]:
        for f in [fact, *store.premise_closure(fact, config)]:
            if f["kind"] == "rw" and f["status"] == "held" and f["v"].get("confirmed") is True:
                seen[f["a"]] = f
    return sorted(seen)


def run(store: st.Store, rules: Iterable[Callable] = RULES) -> list[dict]:
    judged: dict[str, tuple[list[dict], list[dict]]] = {}
    for config in store.manifest["hardware"]:
        evaluations, skipped = [], []
        named = net_pads(store, config["id"])
        for rule in rules:
            e, s = rule(store, config["id"])
            for row in [*e, *s]:
                row["subject"] = sorted({named.get(a, a) for a in row["subject"]})
            for row in e:
                weak = sorted(f["a"] for f in row["read"] if f.get("prov") == "proposed")
                if weak:
                    s.append(not_run(row["rule"], row["subject"], "rests on a proposed fact: " + ", ".join(weak), row["image"], row["field"]))
                else:
                    evaluations.append(row)
            skipped += s
        judged[config["id"]] = (merged(evaluations), skipped)
    out: dict[str, dict] = {}
    for config in store.manifest["hardware"]:
        evaluations, skipped = judged[config["id"]]
        on_base = {identity(e) for e in judged.get(config.get("base") or "", ([], []))[0] if e["raised"]}
        for e in evaluations:
            fixed_by = reworks(store, e, config["id"]) if not e["raised"] and identity(e) in on_base else []
            if not e["raised"] and not fixed_by:
                continue
            sides = {s["fact"] for s in e["sides"]}
            row = {"rule": e["rule"], "pair": e["pair"], "subject": e["subject"], "sides": e["sides"], "config": config["id"],
                   "state": "raised" if e["raised"] else "fixed", "prov": st.weakest(f["prov"] for f in e["read"] if f.get("prov")),
                   "premises": sorted({f["a"] for f in e["read"]} - sides),
                   "key": st.finding_key(e["rule"], config["id"], e["subject"])}
            for name in ("image", "field"):
                if e[name]:
                    row[name] = e[name]
            if fixed_by:
                row["fixed_by"] = fixed_by
            if row["key"] in out:
                raise ValueError(f"two evaluations share the finding key {row['key']}")
            out[row["key"]] = row
        for s in skipped:
            row = {"rule": s["rule"], "subject": s["subject"], "config": config["id"], "state": "not-run",
                   "reason": s["reason"], "key": st.finding_key(s["rule"], config["id"], s["subject"])}
            for name in ("image", "field"):
                if s[name]:
                    row[name] = s[name]
            out.setdefault(row["key"], row)
    return [out[k] for k in sorted(out)]
