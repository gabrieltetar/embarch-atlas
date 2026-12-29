"""What an engineer says and what a session proposes: drafts, answers, corrections. An agent relays, it never decides.

A draft is a claim or a bridge with its cites. It is no fact until an answer names it, and an answer carries who gave it, when and in which
words. An answer that changes what the atlas said is logged against the claim it changes, so each predicate has a correction rate.
"""
from __future__ import annotations

import collections
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from .factstore import bridges, formats, vocab, waivers
from .factstore import store as st
from .factstore.hwimport import board_id

STATES = "states"
DRAFT_KEYS = ("claim", "bridge", "cites", "why", "by", "image", "config")


def newest(atlas_dir: Path) -> st.Store:
    """The store loaded last: what a session drafted against and an answer corrects."""
    found = sorted((Path(atlas_dir) / STATES).glob("*/" + st.MANIFEST), key=lambda p: (p.stat().st_mtime_ns, p))
    if not found:
        raise formats.Refused(f"no store under {Path(atlas_dir) / STATES}")
    return st.Store.load(found[-1].parent)


def refuse(atlas_dir: Path, row: Mapping[str, Any], reasons: list[str]) -> formats.Refused:
    """Log a refused claim, and give the error to raise."""
    c = row.get("claim")
    if isinstance(c, Mapping):
        said = vocab.refused_row(str(row.get("by") or "a session"), str(c.get("subject")), str(c.get("predicate")), c.get("object"), reasons)
        formats.write(atlas_dir, "refused", said)
    return formats.Refused("worklist: " + "; ".join(reasons))


def stating(store: st.Store, claim: Mapping[str, str], config: str | None = None) -> dict | None:
    """The fact that states a claim."""
    s, p, o = (claim[k] for k in ("subject", "predicate", "object"))
    pool = [*store.by_address.get(s, []), *(f for kind in ("rel", *_of_subject()) for f in store.by_kind.get(kind, []))]
    return next((f for f in pool if f["status"] == "held" and store.visible(f, None, config) and vocab.Claim(s, p, o) in vocab.claims(f)), None)


def _of_subject() -> list[str]:
    """The kinds whose claims are of another address than their own."""
    return [k for k, x in st.contract()["kinds"].items() if x.get("subject")]


def draft(atlas_dir: Path, row: Mapping[str, Any]) -> str:
    """Add a session's claim or bridge to the worklist and return its id; one with no cite or outside the vocabulary is refused."""
    store = newest(atlas_dir)
    made = {"image": None, "config": None, **{k: row[k] for k in row if k in DRAFT_KEYS}, "state": store.manifest["state"]["id"]}
    made["id"] = "dr-" + st.digest(st.canon({k: made.get(k) for k in ("claim", "bridge", "config", "image", "state")}))[:12]
    made["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    unknown = sorted(set(row) - set(DRAFT_KEYS))
    reasons = [f"{k} is not a key of a draft" for k in unknown] or ([] if row.get("cites") else ["it has no cite"]) or formats.errors("worklist", made)
    if not reasons:
        reasons = [f"cite {c['src']} is not a source of the store" for c in made["cites"] if c["src"] not in store.sources]
        if "claim" in made:
            c = made["claim"]
            reasons += [f"the store holds no {c[k]}" for k in ("subject", "object") if c[k] not in store.by_address]
            held = stating(store, c, made["config"])
            if held and held["prov"] != "proposed":
                reasons.append(f"{held['a']} states it already ({held['prov']})")
        else:
            reasons += bridges.row_errors({"by": made.get("by"), "prov": "proposed", **made["bridge"]}, store)
    if reasons:
        raise refuse(atlas_dir, row, reasons)
    if not any(d["id"] == made["id"] for d in formats.rows(atlas_dir, "worklist")):
        formats.write(atlas_dir, "worklist", made)
    return made["id"]


def open_drafts(atlas_dir: Path) -> list[dict]:
    """The drafts no answer has settled."""
    settled = {a["draft"] for a in formats.rows(atlas_dir, "answers") if a.get("kind") == "draft"}
    return [d for d in formats.rows(atlas_dir, "worklist") if d["id"] not in settled]


def answer(atlas_dir: Path, row: Mapping[str, Any]) -> str:
    """Store an engineer's answer and return its id, with a correction for each claim it changes; one with no basis is refused."""
    row = dict(row)
    row.setdefault("id", "a-" + st.digest(st.canon(row))[:8])
    wrong = formats.errors("answers", row)
    if wrong:
        raise formats.Refused("answers: " + "; ".join(wrong))
    if any(a.get("id") == row["id"] for a in formats.rows(atlas_dir, "answers")):
        raise formats.Refused(f"answers: {row['id']} is there already")
    asked = next((d for d in open_drafts(atlas_dir) if d["id"] == row.get("draft")), None)
    if row["kind"] == "draft" and asked is None:
        raise formats.Refused(f"answers: {row['draft']} is no open draft")
    changed = corrections(newest(atlas_dir), row, asked) if row["kind"] in ("part", "draft") else []
    formats.write(atlas_dir, "answers", row)
    for c in changed:
        formats.write(atlas_dir, "corrections", {"answer": row["id"], "on": time.strftime("%Y-%m-%d", time.gmtime()), **c})
    return row["id"]


def corrections(store: st.Store, row: Mapping[str, Any], asked: Mapping[str, Any] | None) -> list[dict]:
    """What an answer changes of what the store states: a part's field, the one value of a predicate, or a proposed claim it refuses."""
    out = lambda f, predicate, was, now: {"predicate": predicate, "fact": f["a"], "was": was, "now": now, "prov": f["prov"]}
    if row["kind"] == "part":
        label, _, ref = row["part"].partition(":")
        f = next((f for f in store.by_address.get(f"part:{board_id(label)}:{st.esc(ref)}", []) if f["status"] == "held"), None)
        field = row["field"]        # a value is declared as the sheet's text, which the store keeps beside the quantity
        was = f and (f["v"].get("text") if field == "value" else f["v"].get(field))
        return [out(f, f"part.{field}", was, row["value"])] if f and was is not None and was != row["value"] else []
    c = asked.get("claim")
    if not c:
        return []
    if row["verdict"] == "refused":
        f = stating(store, c, asked["config"])
        return [out(f, c["predicate"], c["object"], None)] if f else []
    return [out(f, c["predicate"], r.value, c["object"]) for f in store.by_address.get(c["subject"], [])
            if f["status"] == "held" and store.visible(f, None, asked["config"]) for r in vocab.relations(f["kind"], f["v"])
            if r.spec.predicate == c["predicate"] and not r.spec.is_list and r.value != c["object"]]


def correction_rates(atlas_dir: Path) -> dict[str, tuple[int, int]]:
    """For each predicate, how many of its claims were corrected and how many the current store states."""
    stated: collections.Counter[str] = collections.Counter()
    names = vocab.field_names()
    for f in newest(atlas_dir).facts:
        if f["status"] == "held":
            stated.update(c.predicate for c in vocab.claims(f))
            stated.update(n for k, x in f["v"].items() if x is not None and (n := f"{f['kind']}.{k}") in names)
    wrong = collections.Counter(p for p, _ in {(c["predicate"], c["fact"]) for c in formats.rows(atlas_dir, "corrections")})
    return {p: (wrong[p], stated[p]) for p in sorted({*stated, *wrong})}


# ---------------------------------------------------------------- the verb

def cmd_relay(args) -> int:
    from .common import atlas_dir
    ad = atlas_dir(args.atlas_dir)
    try:
        if args.action == "open":
            print("\n".join(f"{d['id']} {st.canon(d.get('claim') or d['bridge'])} | {d['why']}" for d in open_drafts(ad)) or "no open draft")
        elif args.action == "rates":
            print("\n".join(f"{p}: {wrong} of {n}" for p, (wrong, n) in correction_rates(ad).items() if wrong) or "no correction")
        else:
            row = json.loads(args.row or sys.stdin.read())
            print({"draft": draft, "answer": answer, "waive": lambda a, r: waivers.waive(a, newest(a), r)}[args.action](ad, row))
    except (formats.Refused, ValueError) as e:
        print(f"relay: {e}", file=sys.stderr)
        return 1
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("relay", help="a session's drafts, and an engineer's answers and waivers with who said it, when and in which words")
    p.add_argument("action", choices=("draft", "answer", "waive", "open", "rates"))
    p.add_argument("row", nargs="?", help="draft, answer, waive: the row as JSON; left out, read from stdin")
    p.set_defaults(func=cmd_relay)
