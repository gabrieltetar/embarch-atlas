"""What a rule returns: an evaluation of two cited sides, or the reason it could not run."""
from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping

from . import store as st


def side_of(fact: Mapping[str, Any]) -> str:
    return st.contract()["sides"][fact["plane"]]


def side(fact: Mapping[str, Any], value: Any, cites: Iterable[dict] = ()) -> dict:
    """One side: the fact that states it, what it states, and where. `cites` are those of a second fact the value was read with."""
    mine = list(fact.get("cites") or [])
    return {"side": side_of(fact), "fact": fact["a"], "value": value, "cites": mine + [c for c in cites if c not in mine]}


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


def named(rule: str, pair: str | None, needs: str) -> Callable:
    """What the engine lists a rule under when it judged nothing: its name, and what the store would have to hold."""
    def wrap(fn: Callable) -> Callable:
        fn.rule, fn.pair, fn.needs = rule, pair, needs
        return fn
    return wrap
