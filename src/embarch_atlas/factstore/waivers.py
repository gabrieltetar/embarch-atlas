"""An engineer's reason to accept a finding of a store, and how far a finding is to be believed.

A waiver holds for one finding in one configuration while the facts it covered keep their values. An agent relays it: a waiver names who
said it, when and in which words, and none is written without. One that says the finding itself is wrong has an id that begins `wrong-`.
"""
from __future__ import annotations

import functools
import tomllib
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple

from . import formats
from . import store as st

NAME = "waivers"
WRONG = "wrong-"
SCORES = Path(__file__).resolve().parent / "data" / "severity.toml"


class Standing(NamedTuple):
    waiver: dict
    lapsed: str | None      # what changed since, or None where it holds


def covered(store: st.Store, finding: Mapping[str, Any]) -> dict[str, str]:
    """What a finding rests on in its configuration: each fact and the hash of its value."""
    facts = [store.get(a, finding["config"]) for a in [*(s["fact"] for s in finding.get("sides") or [] if s["fact"]), *(finding.get("premises") or [])]]
    return {st.fact_key(f): st.digest(st.canon(f["v"])) for f in facts if f is not None}


def standing(store: st.Store, finding: Mapping[str, Any], waivers: Iterable[Mapping[str, Any]]) -> Standing | None:
    """The last waiver of a finding, and whether it still holds."""
    mine = [w for w in waivers if w["finding"] == finding["key"]]
    if not mine:
        return None
    w, now = mine[-1], covered(store, finding)
    changed = sorted(k for k, x in w["covers"].items() if now.get(k, _value(store, k)) != x)
    sides = {s["fact"] for s in finding["sides"] if s["fact"]}
    new = sorted(k for k in now if k.partition("|")[0] in sides and k not in w["covers"])
    why = [k.partition("|")[0] + " changed" for k in changed] + [k.partition("|")[0] + " is new to it" for k in new]
    return Standing(dict(w), ", ".join(why) or None)


def _value(store: st.Store, key: str) -> str | None:
    return next((st.digest(st.canon(f["v"])) for f in store.by_address.get(key.partition("|")[0], []) if st.fact_key(f) == key), None)


def waive(atlas_dir: Path, store: st.Store, row: Mapping[str, Any]) -> str:
    """Store an engineer's waiver of a raised finding with what it covers, and return its id. `wrong` in the row says the finding is false."""
    row = dict(row)
    wrong, asked = row.pop("wrong", False), {k: row.get(k) for k in ("by", "on", "text")}
    if not all(isinstance(x, str) and x.strip() for x in asked.values()):
        raise formats.Refused("waivers: an agent never decides one: by, on and text say who did, when and in which words")
    finding = next((f for f in store.findings if f["key"] == row.get("finding") and f["state"] == "raised"), None)
    if finding is None:
        raise formats.Refused(f"waivers: {row.get('finding')} is no finding raised now")
    held = standing(store, finding, formats.rows(atlas_dir, NAME))
    if held and not held.lapsed:
        raise formats.Refused(f"waivers: {held.waiver['id']} already covers it")
    row["covers"] = covered(store, finding)
    row.setdefault("id", "w-" + st.digest(st.canon(row))[:8])
    if wrong and not row["id"].startswith(WRONG):
        row["id"] = WRONG + row["id"]
    formats.write(atlas_dir, NAME, row)
    return row["id"]


# ---------------------------------------------------------------- severity

@functools.lru_cache(maxsize=1)
def scores() -> dict[str, Any]:
    return tomllib.loads(SCORES.read_text(encoding=st.UTF8))


def _family(rule: str) -> str:
    """A rule without the field it names; each bridge is a rule of its own."""
    return rule if rule.startswith("bridge:") else rule.partition(":")[0]


def severity(rule: str, waivers: Iterable[Mapping[str, Any]]) -> str:
    """By how often the rule was right: the cases it caught on the scored set and the findings engineers accepted, against those they
    judged wrong. Too few to tell is `unscored`, never a guess."""
    family = _family(rule)
    judged = [w["id"].startswith(WRONG) for w in {w["finding"]: w for w in waivers}.values() if _family(w["finding"].partition("|")[0]) == family]
    right, wrong = scores().get("caught", {}).get(family, 0) + judged.count(False), judged.count(True)
    s = scores()
    if right + wrong < s["least"]:
        return "unscored"
    return next(level for level in ("error", "warning", "info") if right >= s["share"][level] * (right + wrong))
