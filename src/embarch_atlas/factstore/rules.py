from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from . import crosschecks, firmwarechecks, ordered, probe
from . import store as st
from .circuit import fitted, plain, view
from .evaluation import absent_side, evaluation, named, not_run, pair_of, side, side_of  # noqa: F401  (part of this module's surface)

VERSION = "0.9.0"
BRIDGE = "bridge"
PIN_LABEL = "pin-label-vs-net"
BOM = "bom-vs-schematic"
STATED = "use-vs-stated"
GENERIC = (PIN_LABEL, BOM, STATED, *(r.rule for r in crosschecks.RULES))
CODE = ("rules.py", "crosschecks.py", "circuit.py", "straps.py", "evaluation.py", "probe.py", "ordered.py", "firmwarechecks.py", "ordercheck.py",
        "chipchecks.py")


def reader() -> dict:
    here = Path(__file__).resolve().parent
    code = st.digest(b"".join((here / name).read_bytes() for name in CODE))
    return {"name": "rules", "version": VERSION, "code": code, "planes": []}


def family(rule: str) -> str:
    return rule.partition(":")[0]


def compare(cmp: str, a: Any, b: Any, tol: str | None = None) -> bool | None:
    if cmp == "same-text":
        return None if not isinstance(a, str) or not isinstance(b, str) else plain(a) == plain(b)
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


@named(BRIDGE, None, "a bridge between the two sides")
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
        wanted = v.get("needs_fitted")
        if wanted:
            parts = [p for p in store.select(kind="part", config=config, held=True)
                     if p["v"].get("type") == wanted and fitted(p)]
            if not parts:
                skipped.append(not_run(rule, [bridge["a"]], f"no fitted part of {wanted} in {config}", field=field))
                continue
            context += parts + store.by_address.get(wanted, [])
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


@named(PIN_LABEL, "schematic-firmware", "a pin the firmware labels with the name of a net")
def pin_label_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    """A pin's label against the chip pins the net of that name reaches. A rail's name says no pin."""
    evaluations: list[dict] = []
    c = view(store, config)
    for image, uses in crosschecks.images(c):
        nets: dict[str, dict[str, tuple[dict, dict]]] = {}
        for pads in c.pads_for.values():
            for pad in pads:
                net = c.net(pad["v"].get("net"))
                if pad["v"]["part"] == image["part"] and net and net["v"].get("named") and not c.is_rail(net["a"]):
                    nets.setdefault(plain(net["v"]["name"]), {})[pad["a"]] = (pad, net)
        header = firmwarechecks.header_labels(c, image, uses)
        named_by = {(r.pin, plain(r.label)) for r in header}
        stated = [(use, [], use["v"]["subject"], use["v"]["label"]) for use in uses.values() if use["v"].get("label") and use["status"] == "held"
                  and use["v"]["aspect"] == "pin" and (use["v"]["subject"], plain(use["v"]["label"])) not in named_by]
        for use, also, pin, label in [*stated, *((r.fact, r.also, r.pin, r.label) for r in header)]:
            found = [x for _, x in sorted(nets.get(plain(label), {}).items())]
            if not found:
                continue
            reach = [c.reach(net["a"]) for _, net in found]
            near = [p for r in reach for p in r.pads if p["v"]["part"] == image["part"] and p["v"].get("chip_pin")]
            on = sorted({p["v"]["chip_pin"] for p in near})
            read = [use, *also, c.facts[image["part"]], *(f for pair in found for f in pair), *near, *(x for r in reach for x in r.through)]
            evaluations.append(evaluation(PIN_LABEL, "pin", [use["a"]], [side(use, pin), side(found[0][0], on)],
                                          pin not in on, image["id"], read))
    return evaluations, []


@named(BOM, "schematic-schematic", "a bill of materials")
def bom_rule(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    """The sheet against the bill of materials: value and part number where both fit the part, and a line only one of them has. A part
    with neither a value nor a number, such as a test point or a fiducial, is not bought. The list the board is ordered from is compared in
    `ordered.py`."""
    evaluations, skipped = [], []
    parts = {f["a"].partition(":")[2]: f for f in store.select(kind="part", config=config, held=True)}
    boms = {f["a"].partition(":")[2]: f for f in store.select(kind="bom", config=config, held=True)
            if not f["a"].endswith(ordered.ORDERED)}
    judged, unjudged = ordered.compare(store, config)
    if not boms:
        return judged, unjudged or ([] if judged else [not_run(BOM, [], f"no bill of materials in {config}")])
    for ref in sorted(set(parts) & set(boms)):
        part, bom = parts[ref], boms[ref]
        for field in ("value", "mpn"):
            a, b = part["v"].get(field), bom["v"].get(field)
            if a is None or b is None or not (fitted(part) and fitted(bom)) or field in (part["v"].get("replaced") or {}):
                continue        # a field the engineer declared is not the sheet's
            differs = plain(a) != plain(b) if field == "mpn" else a != b
            evaluations.append(evaluation(f"{BOM}:{field}", field, [part["a"]], [side(part, a), side(bom, b)], differs, None, [part, bom]))
    boards, unread = {b["board"] for b in store.config(config)["boards"]}, set()
    ordered_for = {f["a"].split(":")[1] for f in store.select(kind="bom", config=config, held=True) if f["a"].endswith(ordered.ORDERED)}
    for kind, have, lack in (("part", boms, parts), ("bom", parts, boms)):
        for ref in sorted(set(have) - set(lack)):
            fact = have[ref]
            if kind == "bom" and ref.partition(":")[0] in ordered_for:
                continue        # what is not ordered is read off that list, not off the drawing's own
            if ref.partition(":")[0] not in boards & {r.partition(":")[0] for r in lack} or not fitted(fact) \
                    or not (fact["v"].get("mpn") or fact["v"].get("value") or fact["v"].get("text")):
                continue
            address = f"{kind}:{ref}"
            found = probe.absence(store, {"kind": kind, "a": address}, {}, None, config)
            if found["state"] != "absent":
                unread.add((kind, "board:" + ref.partition(":")[0]))
                continue
            read = [fact] + ([found["fact"]] if found["fact"] else [])
            sides = [side(fact, fact["v"].get("mpn") or fact["v"].get("text") or ref), absent_side(kind, found)]
            evaluations.append(evaluation(f"{BOM}:present", "present", [fact["a"]], sides, True, None, read))
    skipped += [not_run(f"{BOM}:present", [board], f"nothing says every {kind} of the board was read", field="present") for kind, board in sorted(unread)]
    return evaluations + judged, skipped + unjudged


@named(STATED, "firmware-firmware", "a value the firmware states twice")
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


RULES: tuple[Callable[[st.Store, str], tuple[list[dict], list[dict]]], ...] = (bridge_rule, pin_label_rule, bom_rule, stated_rule,
                                                                                                    *crosschecks.RULES)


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
    """One evaluation a rule and subject: a raised one before a passing one, the first by its sides among equals, with what all of them
    read. A generic rule is silent where a bridge raises on two facts it read: one fault, one row."""
    evaluations = list(evaluations)
    bridged = [{s["fact"] for s in e["sides"]} for e in evaluations if e["raised"] and family(e["rule"]) == BRIDGE]
    out: dict[tuple, dict] = {}
    if len({identity(e) for e in evaluations}) < len(evaluations):
        evaluations.sort(key=lambda e: (not e["raised"], st.canon(e["sides"])))
    for e in evaluations:
        read = {f["a"] for f in e["read"]} if bridged and e["raised"] and family(e["rule"]) != BRIDGE else None
        if read is not None and any(facts <= read for facts in bridged):
            continue
        held = out.setdefault(identity(e), dict(e, read=[]))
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


def resolved(store: st.Store, e: Mapping[str, Any], config: str) -> dict:
    """A fault of the base that this configuration has no longer anything to judge: what it read then, as it stands here."""
    now = {f["a"]: here for f in e["read"] if (here := store.get(f["a"], config)) is not None}
    sides = [side(now[s["fact"]], now[s["fact"]]["v"]) if s["fact"] in now and "absent" not in s else s for s in e["sides"]]
    return dict(e, raised=False, sides=sides, read=[now.get(f["a"], f) for f in e["read"]])


def run(store: st.Store, rules: Iterable[Callable] = RULES) -> list[dict]:
    try:
        return ledger(store, rules)
    finally:
        store.__dict__.pop("_circuits", None)       # a store is pickled for the next server, and its circuits are not part of it


def ledger(store: st.Store, rules: Iterable[Callable]) -> list[dict]:
    judged: dict[str, tuple[list[dict], list[dict]]] = {}
    for config in store.manifest["hardware"]:
        evaluations, skipped = [], []
        first = net_pads(store, config["id"])
        for rule in rules:
            e, s = rule(store, config["id"])
            if not e and not s:
                s = [not_run(rule.rule, [], "nothing to judge: it needs " + rule.needs)]
            for row in [*e, *s]:
                row["subject"] = sorted({first.get(a, a) for a in row["subject"]})
            for row in e:
                weak = sorted(f["a"] for f in row["read"] if f.get("prov") == "proposed")
                derived = {f["a"] for f in row["read"] if f.get("premises")}    # cited by the facts it was worked out from
                bare = [x["fact"] for x in row["sides"] if not x["cites"] and "absent" not in x and x["fact"] not in derived]
                if weak or bare:
                    why = "rests on a proposed fact: " + ", ".join(weak) if weak else "a side has no cite: " + ", ".join(bare)
                    why += "; if it holds, the two disagree" if row["raised"] else "; if it holds, the two agree"
                    s.append({**not_run(row["rule"], row["subject"], why, row["image"], row["field"]), "sides": row["sides"], "raised": row["raised"]})
                else:
                    evaluations.append(row)
            skipped += s
        judged[config["id"]] = (merged(evaluations), skipped)
    out: dict[str, dict] = {}
    for config in store.manifest["hardware"]:
        evaluations, skipped = judged[config["id"]]
        on_base = {identity(e): e for e in judged.get(config.get("base") or "", ([], []))[0] if e["raised"]}
        known = {identity(e) for e in [*evaluations, *skipped]}
        for e in [*evaluations, *(resolved(store, e, config["id"]) for k, e in on_base.items() if k not in known)]:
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
            elif e.get("reason"):
                row["reason"] = e["reason"]
            if row["key"] in out:
                raise ValueError(f"two evaluations share the finding key {row['key']}")
            out[row["key"]] = row
        for s in sorted(skipped, key=lambda s: not s.get("raised")):
            row = {"rule": s["rule"], "subject": s["subject"], "config": config["id"], "state": "not-run",
                   "reason": s["reason"], "key": st.finding_key(s["rule"], config["id"], s["subject"])}
            for name in ("image", "field", "sides"):
                if s.get(name):
                    row[name] = s[name]
            out.setdefault(row["key"], row)
    return [out[k] for k in sorted(out)]
