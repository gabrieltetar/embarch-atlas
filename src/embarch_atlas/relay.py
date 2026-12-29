"""What an engineer says and what a session proposes: drafts, answers, corrections, and the one list of what waits for him. An agent
relays, it never decides.

A draft is a claim or a bridge with its cites. It is no fact until an answer names it, and an answer carries who gave it, when and in which
words. An answer that changes what the atlas said is logged against the claim it changes, so each predicate has a correction rate.
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from . import boardfiles
from .factstore import bridges, formats, padlook, settled, vocab, waivers
from .factstore import store as st
from .factstore.hwimport import board_id

STATES = "states"
READ = "src:decl:declarations:answers.jsonl"        # a store's source for the answers it was built with
WAITS, NOT_TAKEN = "waits for a build", "not taken"
SHOWN = 12              # rows of one heading in the text
DRAFT_KEYS = ("claim", "bridge", "cites", "why", "by", "image", "config")


def newest(atlas_dir: Path) -> st.Store:
    """The store loaded last: what a session drafted against and an answer corrects."""
    return st.Store.load(_folders(atlas_dir)[0])


def current(atlas_dir: Path) -> list[st.Store]:
    """The store loaded last of each target, the newest first."""
    return [st.Store.load(p) for p in _folders(atlas_dir)]


def _folders(atlas_dir: Path) -> list[Path]:
    found = sorted((Path(atlas_dir) / STATES).glob("*/" + st.MANIFEST), key=lambda p: (p.stat().st_mtime_ns, p), reverse=True)
    if not found:
        raise formats.Refused(f"no store under {Path(atlas_dir) / STATES}")
    last: dict[str, Path] = {}
    for p in found:
        last.setdefault(p.parent.name.partition("@")[0], p.parent)
    return list(last.values())


def drawn(manifest: Mapping[str, Any]) -> str | None:
    """The configuration an answer speaks of: the board as drawn."""
    first = next(iter(manifest.get("hardware") or []), None)
    return first and (first.get("base") or first["id"])


def held(stores: list[st.Store], address: str) -> dict | None:
    """A fact of the board as drawn, or of an image, from the newest store that has it."""
    return next((f for s in stores if (f := s.get(address, drawn(s.manifest)))), None)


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
    made["id"] = formats.draft_id(made)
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
    answered = {i for a in formats.rows(atlas_dir, "answers") if a.get("kind") == "draft" for i in formats.listed(a["draft"])}
    return [d for d in formats.rows(atlas_dir, "worklist") if d["id"] not in answered]


def answer(atlas_dir: Path, row: Mapping[str, Any]) -> str:
    """Store an engineer's answer and return its id, with a correction for each claim it changes; one with no basis is refused. One that
    confirms facts keeps what they said, so that it never speaks for a later value."""
    row = dict(row)
    if "values" in row:
        raise formats.Refused("answers: values is what the store says of the facts, written here and never given")
    row.setdefault("id", "a-" + st.digest(st.canon(row))[:8])
    wrong = formats.errors("answers", row)
    if wrong:
        raise formats.Refused("answers: " + "; ".join(wrong))
    if any(a.get("id") == row["id"] for a in formats.rows(atlas_dir, "answers")):
        raise formats.Refused(f"answers: {row['id']} is there already")
    asked: list[dict | None] = [None]
    if row["kind"] == "draft":
        drafts = {d["id"]: d for d in open_drafts(atlas_dir)}
        for i in formats.listed(row["draft"]):
            if i not in drafts:
                raise formats.Refused(f"answers: {i} is no open draft")
            if drafts[i]["by"].strip().lower() == row["by"].strip().lower():
                raise formats.Refused(f"answers: {row['by']} drafted {i}, so another settles it")
        asked = [drafts[i] for i in formats.listed(row["draft"])]
    if row["kind"] == "confirm":
        stores = current(atlas_dir)
        facts = {a: held(stores, a) for a in formats.listed(row["fact"])}
        wrong = [f"{a}: {why}" for a, f in facts.items() if (why := settled.unconfirmable(f))]
        if wrong:
            raise formats.Refused("answers: " + "; ".join(wrong))
        row["values"] = {a: f["v"] for a, f in facts.items()}
    store = newest(atlas_dir) if row["kind"] in ("part", "draft") else None
    changed = [c for d in asked for c in corrections(store, row, d)] if store else []
    formats.write(atlas_dir, "answers", row)
    for c in changed:
        formats.write(atlas_dir, "corrections", {"answer": row["id"], "on": time.strftime("%Y-%m-%d", time.gmtime()), **c})
    return row["id"]


def waive(atlas_dir: Path, row: Mapping[str, Any]) -> str:
    """An engineer's waiver of a finding of a current store, by its key or its id."""
    stores = current(atlas_dir)
    raised = lambda s: any(row.get("finding") in (f["key"], waivers.identity(f)) and f["state"] == "raised" for f in s.findings)
    return waivers.waive(atlas_dir, next((s for s in stores if raised(s)), stores[0]), row)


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


# ---------------------------------------------------------------- what waits for the engineer

def waiting(atlas_dir: Path) -> dict[str, list[dict]]:
    """The one list. `answer` of a row is what `relay answer` or `relay waive` takes once the engineer spoke, without who, when and the
    words. What one answer can settle is one row."""
    ad, stores = Path(atlas_dir), current(atlas_dir)
    answers = unsettled(ad, stores)
    done = {x for r in answers if r["state"] == WAITS for x in r["left"]}
    done |= {d["claim"]["subject"] for d in formats.rows(ad, "worklist") if d["id"] in done and "claim" in d and d["claim"]["predicate"] == "on-net"}
    return {"drafts": _drafts(ad, stores), "pads": _pads(ad, stores, done), "values": _values(stores, done), "waivers": _lapsed(ad, stores),
            "answers": answers}


def _drafts(ad: Path, stores: list[st.Store]) -> list[dict]:
    stated = lambda d: "claim" in d and any(f["prov"] != "proposed" for s in stores if (f := stating(s, d["claim"], d["config"])))
    return [{**{k: d[k] for k in ("id", "claim", "bridge", "why", "by", "at", "cites", "config") if d.get(k) is not None},
             "answer": {"kind": "draft", "draft": d["id"]}} for d in open_drafts(ad) if not stated(d)]


def _facts(rows: Iterable[tuple[tuple, dict, dict]]) -> list[dict]:
    """The facts one answer can confirm together: those that share a cause, with what each says."""
    from .serve import render
    groups: dict[tuple, dict] = {}
    for cause, f, more in rows:
        g = groups.setdefault(cause, {"facts": [], "says": {}, **more, "cites": []})
        g["facts"].append(f["a"])
        g["says"][f["a"]] = render.value(f)
        g["cites"] += [c for c in f["cites"] if c not in g["cites"]]
    return [{**g, "answer": {"kind": "confirm", "fact": g["facts"]}} for g in groups.values()]


def _pads(ad: Path, stores: list[st.Store], done: set[str]) -> list[dict]:
    """The disputed pads of each board's latest revision that are still proposed, by the net they are on and why it is in doubt."""
    found = list(padlook.unsettled(ad))
    latest = {label: rev for label in {x[0] for x in found} for rev in boardfiles.revisions(ad, label)
              if boardfiles.file(ad, label, "netlist.json", rev).is_file()}

    def rows() -> Iterator[tuple[tuple, dict, dict]]:
        for label, rev, netlist, ref, number in found:
            a, pin = f"pad:{board_id(label)}:{st.esc(ref)}:{st.esc(number)}", netlist["components"][ref]["pins"][number]
            f = held(stores, a) if rev == latest[label] and a not in done else None
            if f is None or f["status"] != "held" or f["prov"] != "proposed":
                continue
            net, now = f["v"].get("net"), pin.get("net") and f"net:{board_id(label)}:{st.esc(pin['net'])}"
            why = "an engineer gave this net; the pad's name is a model's reading" if any(c["src"] == READ for c in f["cites"]) else \
                "the netlist changed since this store was built: load a build first" if net != now else \
                f"drawn on {pin['net']}, the PDF's own netlist says {pin['outline_net']}" if pin.get("outline_net") else \
                f"the PDF's own netlist says {pin.get('net')}, the drawing says otherwise"
            yield (label, net, why), f, {"net": net, "why": why}
    return _facts(rows())


def _values(stores: list[st.Store], done: set[str]) -> list[dict]:
    """The firmware values a reader inferred: an idiom with all that follows from it, else those one place in the source gives."""
    def rows() -> Iterator[tuple[tuple, dict, dict]]:
        for s in stores:
            follow = collections.Counter(p for f in s.by_kind.get("use", []) for p in f.get("premises") or [] if f["v"].get("how") == "idiom")
            for f in [*s.by_kind.get("idiom", []), *s.by_kind.get("use", [])]:
                if f.get("prov") != "proposed" or f["a"] in done or settled.unconfirmable(f):
                    continue
                if f["kind"] == "idiom":
                    yield (f["a"],), f, {"why": f"{follow[f['a']]} values follow from this idiom"}
                else:
                    yield (f["scope"]["image"], f["v"]["how"], st.canon(f["cites"][:1])), f, {"why": f"inferred from {f['v']['how']}"}
    return _facts(rows())


def _lapsed(ad: Path, stores: list[st.Store]) -> list[dict]:
    rows, out = formats.rows(ad, waivers.NAME), {}
    for s in stores if rows else []:
        for g in s.findings:
            by = waivers.standing(s, g, rows) if g["state"] == "raised" and g["key"] not in out else None
            if by and by.lapsed:
                out[g["key"]] = {"finding": waivers.identity(g), "key": g["key"], "since": by.lapsed,
                                 "waiver": {k: by.waiver[k] for k in ("id", "verdict", "by", "on", "text")}, "answer": {"finding": waivers.identity(g)}}
    return list(out.values())


def unsettled(ad: Path, stores: list[st.Store]) -> list[dict]:
    """The answers no store holds: those written since the last build, and those a build read and could not take, with why."""
    rows = formats.rows(ad, "answers")
    if not rows:
        return []
    drafts = {d["id"]: d for d in formats.rows(ad, "worklist")}
    read = [_read(ad, s) for s in stores]
    signed = [{c.get("key") for f in s.facts for c in f.get("cites") or [] if c["src"] == READ} for s in stores]
    signs = lambda f, row: f is not None and any(c["src"] == READ and c.get("key") == row["id"] for c in f.get("cites") or [])
    out = []
    for n, row in enumerate(rows):
        left, whys = [], set()
        for x in formats.listed(row["fact"] if row["kind"] == "confirm" else row["draft"] if row["kind"] == "draft" else row["id"]):
            if row["kind"] == "confirm":
                taken = any(signs(f, row) for s in stores for f in s.by_address.get(x, []))
            elif row["kind"] == "draft" and row["verdict"] == "refused":
                taken = any(n < k for k in read)
            elif row["kind"] == "draft":
                d = drafts.get(x) or {}
                taken = any(signs(stating(s, d["claim"], d["config"]), row) for s in stores) if "claim" in d else \
                    "bridge" in d and any((f := s.get(bridges.address_of(d["bridge"]["id"]))) and f.get("prov") == settled.SAID for s in stores)
            else:
                taken = any(row["id"] in k for k in signed)
            if taken:
                continue
            unread = [s for s, k in zip(stores, read) if n >= k and (not settled.of_firmware(x) or s.image(f"img:{x.split(':')[1]}"))]
            if not unread and any(x in formats.listed(r.get("fact")) for r in rows[n + 1:] if r["kind"] == "confirm"):
                continue        # he answered it again since
            left.append(x)
            whys.add(WAITS if unread else _why_not(stores, row, x))
        if left:
            state = WAITS if whys == {WAITS} else NOT_TAKEN
            out.append({**{k: row[k] for k in ("id", "kind", "by", "on", "text")}, "left": left, "state": state,
                        "why": None if state == WAITS else "; ".join(sorted(whys - {WAITS}))})
    return out


def _read(ad: Path, store: st.Store) -> int:
    """How many of the answers a store was built with. Rows are only ever added, so its version is a hash of the first of them."""
    version, seen, n = (store.sources.get(READ) or {}).get("version"), hashlib.sha256(), 0
    for line in formats.path(ad, "answers").read_bytes().splitlines(keepends=True) if version else []:
        seen.update(line)
        n += bool(line.strip())
        if seen.copy().hexdigest() == version:
            return n
    return 0


def _why_not(stores: list[st.Store], row: Mapping[str, Any], x: str) -> str:
    if row["kind"] == "confirm":
        f, was = held(stores, x), (row.get("values") or {}).get(x)
        if f is None:
            return "no store holds it any more"
        if was is not None and (moved := sorted(k for k in {*was, *f["v"]} if was.get(k) != f["v"].get(k))):
            return f"changed since: {', '.join(moved)}"
    said = [u["field"] for s in stores for u in st.read_json(s.root / st.IMPORT).get("unhomed") or [] if u.get("example") in (x, row["id"])]
    return said[0] if said else "the build did not take it: `declarations` in the store's import.json says why"


def waiting_text(found: Mapping[str, list[dict]]) -> str:
    from .serve import render
    cited = lambda r: "; ".join(render.cite_text(c) for c in r["cites"][:2])
    lines = {
        "drafts": ("drafts, `relay answer` with kind draft, one or a list, and verdict confirmed or refused",
                   lambda r: f"{r['id']} {_claim(r)} | {r['why']} | {cited(r)}"),
        "pads": ("disputed pads, `relay answer` with kind confirm and fact, one or a list; for another net, draft `on-net` first",
                 lambda r: f"{r['net'] or 'no net'}: {' '.join(r['facts'])} | {r['why']} | {cited(r)}"),
        "values": ("inferred firmware values, `relay answer` with kind confirm and fact, one or a list",
                   lambda r: "; ".join(f"{a} {x}" for a, x in r["says"].items()) + f" | {r['why']} | {cited(r)}"),
        "waivers": ("lapsed waivers, `relay waive` with finding and verdict accepted or wrong",
                    lambda r: f"{r['finding']} {r['key']} | {r['since']} | {r['waiver']['by']} {r['waiver']['on']}: {r['waiver']['text']}"),
        "answers": ("answers no store holds yet",
                    lambda r: f"{r['id']} {' '.join(r['left'])} | {r['why'] and f'{NOT_TAKEN}: ' + r['why'] or 'answered, ' + WAITS} | {r['by']} {r['on']}")}
    out = []
    for name, (head, line) in lines.items():
        rows = found[name]
        if rows:
            out += [f"{len(rows)} {head}:", *(f"  {line(r)}" for r in rows[:SHOWN])]
            out += [f"  {len(rows) - SHOWN} more: relay open --json"] if len(rows) > SHOWN else []
    return "\n".join([*out, "each takes by, on and text: who said it, when and in which words. Never answer for the engineer."] if out else
                     ["nothing waits for the engineer"])


def _claim(d: Mapping[str, Any]) -> str:
    return " ".join(d["claim"][k] for k in ("subject", "predicate", "object")) if d.get("claim") else "bridge " + st.canon(d["bridge"])


def card(atlas_dir: Path, action: str, row: Mapping[str, Any]) -> str:
    """What the engineer is shown before his answer is stored: who, the verdict, the words, and what each id stands for. It reads the
    files by line and loads no store, since a hook has seconds."""
    ad = Path(atlas_dir)
    verdict = row.get("verdict") or ("accepted" if action == "waive" else str(row.get("kind")))
    if action == "waive":
        about = _scanned(ad, {str(row.get("finding"))}, findings=True)
    elif row.get("kind") == "draft":
        drafts = {d["id"]: f"{_claim(d)}, drafted by {d['by']}" for d in formats.rows(ad, "worklist")}
        about = {str(i): drafts.get(i, "no such draft") for i in formats.listed(row.get("draft"))}
    elif row.get("kind") == "confirm":
        about = _scanned(ad, {str(a) for a in formats.listed(row.get("fact"))})
    else:
        about = {k: st.canon(x) for k, x in row.items() if k not in ("id", "kind", "by", "on", "text")}
    return "\n".join([f"Store this as the engineer's own answer? {verdict}, by {row.get('by')}, {row.get('on')}: \"{row.get('text')}\"",
                      *(f"- {a}: {x}" for a, x in about.items())])


def _scanned(ad: Path, wanted: set[str], findings: bool = False) -> dict[str, str]:
    from .serve import render
    out: dict[str, str] = {}
    for root in _folders(ad):
        if findings:
            out.update({w: f"{g['key']}, {g['state']}" for g in st.read_jsonl(root / st.FINDINGS) for w in wanted & {g["key"], waivers.identity(g)}
                        if w not in out})
            continue
        at = drawn(st.read_json(root / st.MANIFEST))
        for path in [root / name for name in st.contract()["fact_files"] if (root / name).is_file()]:
            for line in path.read_text(encoding=st.UTF8).splitlines():      # canonical JSON: the address comes first
                a = line[6:line.find('"', 6)]
                if a in wanted and a not in out:
                    f = json.loads(line)
                    if not f["scope"]["configs"] or at in f["scope"]["configs"]:
                        out[a] = f"{render.value(f)} ({render.prov(f)})"
    return {**dict.fromkeys(sorted(wanted), "not in a current store"), **out}


# ---------------------------------------------------------------- the verb

def cmd_relay(args) -> int:
    from .common import atlas_dir
    ad = atlas_dir(args.atlas_dir)
    try:
        if args.action == "open":
            found = waiting(ad)
            print(json.dumps(found, indent=1, ensure_ascii=False) if args.json else waiting_text(found))
        elif args.action == "rates":
            print("\n".join(f"{p}: {wrong} of {n}" for p, (wrong, n) in correction_rates(ad).items() if wrong) or "no correction")
        else:
            row = json.loads(args.row or sys.stdin.read())
            print({"draft": draft, "answer": answer, "waive": waive}[args.action](ad, row))
    except (formats.Refused, ValueError) as e:
        print(f"relay: {e}", file=sys.stderr)
        return 1
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("relay", help="a session's drafts, an engineer's answers and waivers with who said it, when and in which words, and "
                                     "`open`: the one list of what waits for him")
    p.add_argument("action", choices=("draft", "answer", "waive", "open", "rates"))
    p.add_argument("row", nargs="?", help="draft, answer, waive: the row as JSON; left out, read from stdin")
    p.add_argument("--json", action="store_true", help="open: the whole list, as the Atlas tab reads it")
    p.set_defaults(func=cmd_relay)
