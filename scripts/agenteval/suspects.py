"""The wrong answers under a trusted label, by question, beside how every arm did on that question in every run read. Ids and counts
only: a question's or an answer's text never gets here."""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from .answer import CORRECT, WRONG
from .metrics import JUDGED

MISLEADS, SUSPECT_KEY, MIXED = "the atlas misleads", "suspect answer key", "mixed"
READINGS = {MISLEADS: "this arm wrong in every run, the arm without an atlas right in every run",
            SUSPECT_KEY: "every arm wrong in every run",
            MIXED: "neither"}


def reading(arm: str, by_arm: dict[str, list[str]], baseline: str) -> str:
    bare = by_arm.get(baseline) or []
    if bare and all(v == WRONG for vs in by_arm.values() for v in vs):
        return SUSPECT_KEY
    if bare and all(v == WRONG for v in by_arm[arm]) and all(v == CORRECT for v in bare):
        return MISLEADS
    return MIXED


def rows(sets: Iterable[tuple[str, str, dict[str, str], list[dict]]]) -> list[dict]:
    """`sets`: name, no-atlas arm, candidate labels and graded runs of each results folder. Two folders of one set are read together,
    and an arm is known by its label, for two folders may give one letter to two candidates."""
    verdicts: dict[tuple[str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    trusted: dict[tuple[str, str, str], int] = defaultdict(int)
    base: dict[str, str] = {}
    for name, baseline, labels, runs in sets:
        base.setdefault(name, baseline)
        for r in runs:
            if r.get("verdict") not in JUDGED:
                continue
            arm = labels.get(r["arm"], r["arm"])
            verdicts[(name, r["qid"])][arm].append(r["verdict"])
            trusted[(name, r["qid"], arm)] += bool((r.get("classes") or {}).get("wrong_trusted"))
    out = []
    for (name, qid, arm), n in trusted.items():
        if n:
            by = verdicts[(name, qid)]
            out.append({"set": name, "qid": qid, "arm": arm, "trusted": n, "reading": reading(arm, by, base[name]),
                        "arms": {a: (sum(v == CORRECT for v in vs), len(vs)) for a, vs in sorted(by.items())}})
    order = list(READINGS)
    return sorted(out, key=lambda r: (order.index(r["reading"]), r["set"], r["qid"], r["arm"]))


def table(sets: Iterable[tuple[str, str, dict[str, str], list[dict]]]) -> list[str]:
    found = rows(sets)
    if not found:
        return ["none"]
    out = ["| reading | set | question | arm | wrong under a trusted label | right of graded, every arm |", "|---|---|---|---|---:|---|"]
    out += [f"| {r['reading']} | {r['set']} | {r['qid']} | {r['arm']} | {r['trusted']} | "
            + ", ".join(f"{a} {ok}/{n}" for a, (ok, n) in r["arms"].items()) + " |" for r in found]
    return out + ["", "; ".join(f"**{k}**: {v}" for k, v in READINGS.items()) + "."]
