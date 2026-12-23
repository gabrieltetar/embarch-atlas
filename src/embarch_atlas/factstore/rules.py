from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Callable, Iterable, Mapping

from . import probe
from . import store as st

BRIDGE = "bridge"
PIN_LABEL = "pin-label-vs-net"
BOM = "bom-vs-schematic"
NAME = re.compile(r"[^A-Z0-9]")


def side_of(fact: Mapping[str, Any]) -> str:
    return st.contract()["sides"][fact["plane"]]


def side(fact: Mapping[str, Any], value: Any) -> dict:
    return {"side": side_of(fact), "fact": fact["a"], "value": value, "cites": fact.get("cites") or []}


def evaluation(rule: str, pair: str, subject: Iterable[str], a: Mapping[str, Any], va: Any, b: Mapping[str, Any], vb: Any,
               raised: bool, image: str | None = None, premises: Iterable[Mapping[str, Any]] = ()) -> dict:
    return {"rule": rule, "pair": pair, "subject": sorted(set(subject)), "sides": [side(a, va), side(b, vb)], "raised": raised,
            "image": image, "prov": st.weakest(f["prov"] for f in (a, b, *premises) if f.get("prov")),
            "premises": sorted({f["a"] for f in premises})}


def not_run(rule: str, pair: str, subject: Iterable[str], reason: str, image: str | None = None) -> dict:
    return {"rule": rule, "pair": pair, "subject": sorted(set(subject)), "reason": reason, "image": image}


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


def bridge_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations, skipped = [], []
    for bridge in store.select(kind="bridge", held=True):
        v = bridge["v"]
        rule = f"{BRIDGE}:{bridge['a'].partition(':')[2]}"
        if st.rank(bridge["prov"]) == 0:
            skipped.append(not_run(rule, v["pair"], [bridge["a"]], "the bridge is proposed: no rule asserts from a proposed fact"))
            continue
        fitted = v.get("needs_fitted")
        if fitted and not any(p["v"].get("type") == fitted and p["v"].get("fitted") is not False
                              for p in store.select(kind="part", config=config, held=True)):
            skipped.append(not_run(rule, v["pair"], [bridge["a"]], f"no fitted part of {fitted} in {config}"))
            continue
        left, right = (probe.find(store, v[x], None, config) for x in ("a", "b"))
        if not left or not right:
            skipped.append(not_run(rule, v["pair"], [bridge["a"]], "a side holds no fact: " + ("a" if not left else "b")))
            continue
        for a in left:
            for b in right:
                image = (a.get("scope") or {}).get("image") or (b.get("scope") or {}).get("image")
                if image and config not in store.image(image)["pairing"]["configs"]:
                    continue
                va, vb = pick(a, v["a"].get("field")), pick(b, v["b"].get("field"))
                subject = [a["a"], b["a"]]
                if "proposed" in (a.get("prov"), b.get("prov")):
                    skipped.append(not_run(rule, v["pair"], subject, "a side is proposed", image))
                    continue
                verdict = compare(v["cmp"], va, vb, v.get("tol"))
                if verdict is None:
                    skipped.append(not_run(rule, v["pair"], subject, "the two values do not compare: " + v["cmp"], image))
                    continue
                evaluations.append(evaluation(rule, v["pair"], subject, a, va, b, vb, not verdict, image, [bridge]))
    return evaluations, skipped


def pin_label_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations, skipped = [], []
    nets: dict[str, list[dict]] = {}
    for pad in store.select(kind="pad", config=config, held=True):
        net = store.get(pad["v"].get("net") or "", config)
        if pad["v"].get("chip_pin") and net and net["v"].get("named"):
            nets.setdefault(NAME.sub("", net["v"]["name"].upper()), []).append(pad)
    for image in store.manifest["images"]:
        if config not in image["pairing"]["configs"]:
            continue
        for use in store.select(kind="use", image=image["id"], held=True):
            label = use["v"].get("label")
            if use["v"]["aspect"] != "pin" or not label:
                continue
            pads = nets.get(NAME.sub("", label.upper()))
            if not pads:
                continue
            if use["prov"] == "proposed":
                skipped.append(not_run(PIN_LABEL, "schematic-firmware", [use["v"]["subject"]], "the chip-use line is proposed", image["id"]))
                continue
            on = sorted({p["v"]["chip_pin"] for p in pads})
            evaluations.append(evaluation(PIN_LABEL, "schematic-firmware", [use["v"]["subject"], pads[0]["v"]["net"]], use,
                                          use["v"]["subject"], pads[0], on, use["v"]["subject"] not in on, image["id"]))
    return evaluations, skipped


def bom_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations, skipped = [], []
    parts = {f["a"].partition(":")[2]: f for f in store.select(kind="part", config=config, held=True)}
    boms = {f["a"].partition(":")[2]: f for f in store.select(kind="bom", config=config, held=True)}
    if not boms:
        return [], [not_run(BOM, "schematic-schematic", [], f"no bill of materials in {config}")]
    for ref in sorted(set(parts) & set(boms)):
        part, bom = parts[ref], boms[ref]
        for field in ("value", "mpn"):
            a, b = part["v"].get(field), bom["v"].get(field)
            if a is None or b is None:
                continue
            if "proposed" in (part["prov"], bom["prov"]):
                skipped.append(not_run(BOM, "schematic-schematic", [part["a"]], "a side is proposed"))
                continue
            evaluations.append(evaluation(BOM, "schematic-schematic", [part["a"]], part, a, bom, b, a != b))
    return evaluations, skipped


RULES: tuple[Callable[[st.Store, str], tuple[list[dict], list[dict]]], ...] = (bridge_rule, pin_label_rule, bom_rule)


def run(store: st.Store, rules: Iterable[Callable] = RULES) -> list[dict]:
    judged: dict[str, tuple[list[dict], list[dict]]] = {}
    for config in store.manifest["hardware"]:
        evaluations, skipped = [], []
        for rule in rules:
            e, s = rule(store, config["id"])
            evaluations += e
            skipped += s
        judged[config["id"]] = (evaluations, skipped)
    out: dict[str, dict] = {}
    for config in store.manifest["hardware"]:
        evaluations, skipped = judged[config["id"]]
        on_base = {(e["rule"], tuple(e["subject"])) for e in judged.get(config.get("base") or "", ([], []))[0] if e["raised"]}
        for e in evaluations:
            fixed = not e["raised"] and (e["rule"], tuple(e["subject"])) in on_base
            if not e["raised"] and not fixed:
                continue
            row = {k: e[k] for k in ("rule", "pair", "subject", "sides", "prov", "premises")}
            row.update(config=config["id"], state="raised" if e["raised"] else "fixed",
                       key=st.finding_key(e["rule"], config["id"], e["subject"]))
            if e["image"]:
                row["image"] = e["image"]
            if fixed:
                row["fixed_by"] = sorted(r for b in config["boards"] for r in b.get("reworks") or [])
            out[row["key"]] = row
        for s in skipped:
            row = {"rule": s["rule"], "pair": s["pair"], "subject": s["subject"], "config": config["id"], "state": "not-run",
                   "reason": s["reason"], "key": st.finding_key(s["rule"], config["id"], s["subject"])}
            if s["image"]:
                row["image"] = s["image"]
            out.setdefault(row["key"], row)
    return [out[k] for k in sorted(out)]
