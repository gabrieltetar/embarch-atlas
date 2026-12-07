from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from . import common, features, groupfile, organize, story as storymod
from .common import OwnedFileError, write_json, write_text

WORKLIST = "story-worklist"
ANSWER = {"purpose": {"text": "one sentence: what the product is for", "cites": [{"doc": "<doc id>", "p": 1}]},
          "inputs": [{"id": "ext:<slug>", "what": "what enters the product", "cites": [{"doc": "<doc id>", "p": 1}]}],
          "outputs": [{"id": "ext:<slug>", "what": "what leaves", "to": "who receives it", "cites": [{"doc": "<doc id>", "p": 1}]}],
          "chains": [{"id": "chain:<slug>", "name": "...", "kind": "signal, power or control", "primacy": "primary or support",
                      "stages": [{"at": "ext:..., feat:..., grp:<board>:<named slug>, periph:... or dt:...", "label": "a verb or noun"}],
                      "made_at": "the label of the stage after which the result only travels", "pivot": "the at of the MCU stage, or null",
                      "cites": [{"doc": "<doc id>", "p": 1}]}],
          "tiers": {"feat:<slug>": {"tier": "one of the eight", "also": [], "rejects": [{"tier": "<hinted tier>", "cite": {"doc": "<doc id>", "p": 1}}],
                                    "cites": [{"doc": "<doc id>", "p": 1}], "basis": "the deciding test in a few words"}}}


def _ad(args) -> Path:
    return common.atlas_dir(getattr(args, "atlas_dir", None))


def _atlas(ad: Path, ref: str | None) -> Path | None:
    from .query import current_atlas
    return current_atlas(ad, ref)


def _product(ad: Path) -> str:
    fdoc = features.load(ad)
    if fdoc and fdoc.get("product"):
        return fdoc["product"]
    from .mapcli import _product_name
    return _product_name(ad)


def context(ad: Path, atlas: Path | None) -> tuple[organize.Facts | None, set[str], dict[str, list[dict]], dict[str, str | None]]:
    if atlas is None:
        docs = {p.parent.name: groupfile.load(ad, p.parent.name) for p in sorted(Path(ad).glob("boards/*/netlist.json"))}
        fdoc = features.load(ad)
        F = organize.facts_from_graph(ad, docs, fdoc, features.read_chains(None), {"pins": []}, {"nodes": {}}, {})
    else:
        F = organize.facts_from_atlas(ad, atlas)
    known = set(F.feats) | set(F.falias) | set(F.groups) | set(F.galias) | set(F.periphs)
    known |= {i for i in F.nodes if isinstance(i, str) and i.startswith("periph:")}
    known |= {f"dt:{lab}" for lab in F.label_path}
    known |= set(F.portals)
    hints = {f["id"]: organize.hints(F, f["id"]) for f in F.fdoc["features"] if not f.get("parent")}
    homes = {}
    for a in known:
        homes[a] = organize.stage_feature(F, F.resolve(a, set()) if not a.startswith("ext:") else None)
    return F, known, hints, homes


def refresh(ad: Path, atlas: Path | None) -> dict | None:
    if atlas is None or not (atlas / "graph.json").is_file():
        return None
    F = organize.facts_from_atlas(ad, atlas)
    doc = organize.build(F, storymod.load(ad), atlas.name, organize.story_key(ad))
    organize.write(atlas, doc)
    return doc


def worklist(ad: Path, atlas: Path | None) -> dict:
    from .mapcli import _texts
    F, known, hints, _homes = context(ad, atlas)
    doc = storymod.load(ad) or storymod.empty(_product(ad))
    org = organize.read(atlas)
    reqs = [r for r in _requirements(ad)]
    feats = []
    for f in F.fdoc["features"]:
        if f.get("parent"):
            continue
        feats.append({"id": f["id"], "name": f["name"], "purpose": f.get("purpose"), "prov": f["prov"], "kind": f.get("kind"),
                      "groups": F.feature_groups(f["id"]),
                      "peripherals": [p["id"] for p in F.periphs.values() if any(x["id"] == f["id"] for x in p.get("features") or [])],
                      "hints": hints.get(f["id"], []),
                      "tier": (doc.get("tiers") or {}).get(f["id"])})
    open_claims = {k: v for k, v in (("purpose", doc.get("purpose")),) if not v or v.get("prov") in storymod.DRAFT}
    return {"task": "Draft the product story from the documents: one purpose sentence, what enters and leaves the product, "
                    "the chains from the physical world to each output (stages in order, made_at, pivot), and a tier for "
                    "every top-level feature by walking the eight tests in order. Cite a page for every claim; a claim you "
                    "cannot cite is left out and becomes a question to the engineer. Never draft dormant.",
            "product": doc.get("product"), "tests": [{"order": storymod.TIER_ORDER[t["id"]], "tier": t["id"], "test": t["test"]}
                                                      for t in storymod.VOCAB_TIERS],
            "features": feats, "requirements": reqs, "headings": _texts(ad)[:40],
            "stages_known": sorted(a for a in known if not storymod.stage_problem(a)),
            "chains_known": (org or {}).get("chains") or [],
            "story": {"purpose": doc.get("purpose"), "chains": doc.get("chains"), "tiers": doc.get("tiers")},
            "drafts_open": list(open_claims), "answer": ANSWER, "ingest": "embarch-atlas story ingest <answer.json>"}


def _requirements(ad: Path) -> list[dict]:
    from .mapq import requirement_records
    return [{"rid": r.get("rid"), "text": r.get("text"), "doc": r.get("_doc"), "p": r.get("p")} for r in requirement_records(ad)]


def render_md(wl: dict) -> str:
    L = [f"# {WORKLIST}", "", wl["task"], "", f"Product: {wl['product']}", "", "## The eight tests, in order", ""]
    L += [f"{t['order']}. `{t['tier']}`: {t['test']}" for t in wl["tests"]]
    L += ["", "## Top-level features", ""]
    for f in wl["features"]:
        hint = "; ".join(f"{h['tier']} ({h['rule']})" for h in f["hints"]) or "none"
        L.append(f"- `{f['id']}` {f['name']}: {len(f['groups'])} groups, peripherals {', '.join(f['peripherals']) or 'none'}; rule hints: {hint}")
    L += ["", "## Requirements", ""] + [f"- {r['rid']} ({r['doc']} p{r['p']}): {r['text']}" for r in wl["requirements"]]
    L += ["", "## Answer", "", "```json", json.dumps(wl["answer"], indent=1), "```", "", wl["ingest"], ""]
    return "\n".join(L)


def cmd_worklist(args) -> int:
    ad = _ad(args)
    try:
        wl = worklist(ad, _atlas(ad, getattr(args, "atlas", None)))
    except OwnedFileError as e:
        print(f"story worklist: {e}", file=sys.stderr)
        return 2
    base = Path(args.out) if getattr(args, "out", None) else ad / WORKLIST
    write_json(base.with_suffix(".json"), wl)
    write_text(base.with_suffix(".md"), render_md(wl))
    print(f"-> {base.with_suffix('.json')}, {base.with_suffix('.md')}")
    return 0


def cmd_ingest(args) -> int:
    ad = _ad(args)
    atlas = _atlas(ad, getattr(args, "atlas", None))
    try:
        answer = json.loads(Path(args.file).read_text())
        doc = storymod.load(ad) or storymod.empty(_product(ad))
        _F, known, hints, homes = context(ad, atlas)
        rep = storymod.ingest(ad, doc, answer, hints, known, homes, groupfile.today())
    except (OSError, ValueError) as e:
        print(f"story ingest: {e}", file=sys.stderr)
        return 2
    core_refused = any(r.startswith("the story has a primary chain and no core") for r in rep["refused"])
    if not core_refused:
        storymod.save(ad, doc)
        refresh(ad, atlas)
    for k, v in rep.items():
        if v:
            print(f"{k}: {len(v)}" + ("" if k == "applied" else "\n  " + "\n  ".join(v)))
    print("nothing written: " + rep["refused"][-1] if core_refused else
          "proposed claims are drawn as drafts until `embarch-atlas story confirm`")
    return 0 if not rep["refused"] else 1


def cmd_confirm(args) -> int:
    ad = _ad(args)
    try:
        doc = storymod.load(ad)
    except OwnedFileError as e:
        print(f"story confirm: {e}", file=sys.stderr)
        return 2
    if not doc:
        print("story confirm: no story.json yet (`embarch-atlas story worklist`, then `story ingest`)", file=sys.stderr)
        return 2
    done = storymod.confirm(doc, groupfile.today())
    storymod.save(ad, doc)
    refresh(ad, _atlas(ad, getattr(args, "atlas", None)))
    print(f"confirmed {len(done)}: {', '.join(done) or 'nothing was a draft'}")
    return 0


def cmd_declare(args) -> int:
    ad = _ad(args)
    atlas = _atlas(ad, getattr(args, "atlas", None))
    date = getattr(args, "date", None) or groupfile.today()
    basis = getattr(args, "basis", None) or "declared by the engineer"
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ValueError(f"--date is YYYY-MM-DD, not {date!r}")
        doc = storymod.load(ad) or storymod.empty(args.product or _product(ad))
        _F, known, _hints, _homes = context(ad, atlas)
        if args.product:
            doc["product"] = args.product
        cites = storymod.keyed(ad, args.cite or [])
        if args.purpose:
            doc["purpose"] = {"text": args.purpose, **storymod.declared(date, basis), "cites": cites}
        for spec in args.tier or []:
            fid, _, tier = spec.partition("=")
            fid = features.fid(fid)
            if fid not in known or tier not in storymod.TIERS:
                raise ValueError(f"--tier is FEATURE=TIER with a top-level feature this atlas holds and one of {', '.join(storymod.TIERS)}")
            doc["tiers"][fid] = {"tier": tier, "decided_by": storymod.TIER_ORDER[tier], "also": [], "rejects": [],
                                 **storymod.declared(date, basis), "cites": cites}
        for spec, key in [(s, "made_at") for s in args.made_at or []] + [(s, "pivot") for s in args.pivot or []]:
            cid, _, value = spec.partition("=")
            cid = cid if cid.startswith("chain:") else f"chain:{cid}"
            c = next((x for x in doc["chains"] if x["id"] == cid), None)
            if c is None:
                raise ValueError(f"no chain {cid} in story.json")
            ok = [s["label"] for s in c["stages"]] if key == "made_at" else [s["at"] for s in c["stages"]]
            if value not in ok:
                raise ValueError(f"{key} must name one of {', '.join(ok)}")
            c[key] = value
            if c["prov"] in storymod.DRAFT:
                d = storymod.declared(date, basis or f"{key} declared by the engineer")
                c.setdefault("held", {})[key] = {"value": value, "prov": d["prov"], "basis": d.get("basis"), "confirmed": d.get("confirmed")}
                c.pop("basis", None)
        for spec, key, role in [(s, "inputs", "source") for s in getattr(args, "source", None) or []] + \
                [(s, "outputs", "sink") for s in getattr(args, "sink", None) or []]:
            eid, _, what = spec.partition("=")
            if not eid.startswith("ext:") or not what:
                raise ValueError(f"--{role} is ext:<slug>=<what it is>, not {spec!r}")
            item = {"id": eid, "what": what, "role": role, "to": None, "prov": "engineer-declared", "cites": cites,
                    "basis": basis, "confirmed": date}
            if role == "sink":
                item["combines"] = getattr(args, "combines", None)
            doc[key] = [x for x in doc[key] if x["id"] != eid] + [item]
        for eid in getattr(args, "drop_external", None) or []:
            held = [x for x in doc["inputs"] + doc["outputs"] if x["id"] == eid and x["prov"] in storymod.ENGINEER]
            if held:
                raise ValueError(f"{eid} is the engineer's: --source or --sink rewrites it, --drop-external removes drafts only")
            if any(s["at"] == eid for c in doc["chains"] for s in c["stages"]):
                raise ValueError(f"{eid} is a stage of a chain: change the chain first")
            doc["inputs"] = [x for x in doc["inputs"] if x["id"] != eid]
            doc["outputs"] = [x for x in doc["outputs"] if x["id"] != eid]
        for spec in getattr(args, "medium", None) or []:
            cid, _, rest = spec.partition("=")
            cid = cid if cid.startswith("chain:") else f"chain:{cid}"
            where, _, kind = rest.rpartition(":")
            c = next((x for x in doc["chains"] if x["id"] == cid), None)
            st = next((s for s in (c or {}).get("stages") or [] if where in (s["at"], s["label"])), None)
            if st is None or kind not in storymod.MEDIA:
                raise ValueError(f"--medium is CHAIN=STAGE:KIND with a stage of the chain and one of {', '.join(storymod.MEDIA)}")
            st["medium"] = {"kind": kind, "prov": "engineer-declared", "basis": basis}
        for spec in args.history or []:
            d, _, page = spec.rpartition(":") if ":" in spec and spec.rsplit(":", 1)[1].isdigit() else (spec, "", "")
            doc["history"] = [h for h in doc["history"] if (h["doc"], h.get("p")) != (d, int(page) if page else None)]
            doc["history"].append({"doc": d, "p": int(page) if page else None, "sec": None, "answer": None})
        if not (args.product or args.purpose or args.tier or args.made_at or args.pivot or args.history or getattr(args, "source", None)
                or getattr(args, "sink", None) or getattr(args, "medium", None) or getattr(args, "drop_external", None)):
            raise ValueError("nothing to do: give --purpose, --tier, --made-at, --pivot, --history, --source, --sink, --medium, "
                             "--drop-external or --product")
        storymod.save(ad, doc)
    except (OSError, ValueError) as e:
        print(f"declare-story: {e}", file=sys.stderr)
        return 2
    refresh(ad, atlas)
    print(f"-> {storymod.path(ad)}")
    return 0


def register(sub, groups) -> None:
    g = common.verb_group(sub, groups, "story", "story: the product story (story.json), its worklist, ingest and confirm")
    p = g.add_parser("worklist", help="write story-worklist.json/.md: what an LLM reads to draft the product story")
    p.add_argument("--atlas")
    p.add_argument("--out")
    p.set_defaults(func=cmd_worklist)
    p = g.add_parser("ingest", help="read an LLM's story draft (every claim cited) as proposed claims")
    p.add_argument("file")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_ingest)
    p = g.add_parser("confirm", help="confirm every drafted claim of the story (purpose, chains, tiers, inputs, outputs)")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_confirm)
    register_round(g)
    d = sub.add_parser("declare-story", help="write story claims as the engineer: purpose, tiers, made_at, pivot, history")
    d.add_argument("--product")
    d.add_argument("--purpose")
    d.add_argument("--tier", nargs="+", metavar="FEATURE=TIER")
    d.add_argument("--made-at", nargs="+", dest="made_at", metavar="CHAIN=LABEL")
    d.add_argument("--pivot", nargs="+", metavar="CHAIN=AT")
    d.add_argument("--history", nargs="+", metavar="DOC[:PAGE]", help="a document section that describes an earlier design")
    d.add_argument("--cite", nargs="+", metavar="DOC:PAGE")
    d.add_argument("--source", nargs="+", metavar="EXT=WHAT", help="an outside source: the measured site a chain starts at")
    d.add_argument("--sink", nargs="+", metavar="EXT=WHAT", help="an outside sink: where a chain's result is consumed or combined")
    d.add_argument("--combines", help="with --sink: what the chains meeting there are combined into")
    d.add_argument("--medium", nargs="+", metavar="CHAIN=STAGE:KIND", help="the physical hop into a stage from an outside source")
    d.add_argument("--drop-external", nargs="+", dest="drop_external", metavar="EXT", help="remove a drafted input or output")
    d.add_argument("--basis", help="who said it and where, when the engineer's own words are the source (default: declared by the engineer)")
    d.add_argument("--date", help="the day the engineer said it, YYYY-MM-DD (default: today)")
    d.add_argument("--atlas")
    d.set_defaults(func=cmd_declare)


UNDO = "story-undo.json"


def _round(ad: Path, atlas: Path | None) -> list[dict]:
    org = refresh(ad, atlas) or organize.read(atlas) or {}
    return [q for q in org.get("questions") or [] if q["in_round"]]


def render_round(qs: list[dict], total_open: int) -> str:
    L = []
    for k, q in enumerate(qs):
        L.append(f"Q{k + 1} of {len(qs)} · {q['gap']} · {q['id']}" + (f"   [changes: {', '.join(q.get('changes') or [])}]" if q.get("changes") else ""))
        L.append(f" {q['ask']}")
        if q.get("fact"):
            L.append(f"   {q['fact']}")
        for o in q["options"]:
            L.append(f"   {o['n']}  {o['text']}" + (f"   (recommended: {o['why']})" if o["recommended"] and o.get("why") else
                                                    ("   (recommended)" if o["recommended"] else "")))
        L.append("")
    more = total_open - len(qs)
    L.append(("answer with `embarch-atlas story answer Q1=<n> Q2=\"a sentence\"`" if qs else "no open question")
             + (f"; {more} more wait for the next round" if more > 0 else ""))
    return "\n".join(L) + "\n"


def cmd_ask(args) -> int:
    ad = _ad(args)
    atlas = _atlas(ad, getattr(args, "atlas", None))
    try:
        org = refresh(ad, atlas) or organize.read(atlas)
    except OwnedFileError as e:
        print(f"story ask: {e}", file=sys.stderr)
        return 2
    if org is None:
        print("story ask: no built atlas yet (`join` writes organize.json)", file=sys.stderr)
        return 2
    qs = [q for q in org["questions"] if q["in_round"]]
    print(render_round(qs, org["round"]["open"]), end="")
    return 0


def _bindings(ad: Path) -> Path:
    return Path(ad) / "boards" / "bindings.json"


def _files(ad: Path) -> list[Path]:
    return [storymod.path(ad), features.path(ad), _bindings(ad), Path(ad) / "boards" / "system.json"] + sorted(Path(ad).glob("boards/*/groups.json"))


def _snapshot(ad: Path) -> dict[str, str | None]:
    return {str(p.relative_to(ad)): (p.read_text() if p.is_file() else None) for p in _files(ad)}


def apply(ad: Path, doc: dict, q: dict, opt: dict | None, text: str | None, date: str, said: str | None = None) -> dict:
    took = bool(opt and opt["recommended"])
    prov = "engineer-confirmed" if took and not said else "engineer-declared"
    basis = f"answer {q['id']}, {date}" + (f": {said}" if said else "")
    fdoc = features.load(ad) or features.empty(doc.get("product") or "product")
    docs = {p.parent.name: groupfile.load(ad, p.parent.name) for p in sorted(Path(ad).glob("boards/*/netlist.json"))}
    applied, intent, flight_ans = [], None, None
    claim = {"prov": prov, "status": "confirmed", "origin": "organizer", "drafted": None, "confirmed": date, "basis": basis}
    if opt and opt.get("prints"):
        intent = "; ".join(opt["prints"])
    for act in (opt or {}).get("applies") or []:
        verb, _, rest = act.partition(" ")
        if verb == "new":
            if not features.find(fdoc, rest):
                fdoc["features"].append(features.new_feature(rest, rest.replace("-", " ").capitalize(), prov=prov, date=date))
        elif verb == "home":
            gid, _, slug = rest.partition("=")
            for d in docs.values():
                g = groupfile.find(d, gid)
                if g:
                    groupfile.set_home(g, features.fid(slug), prov=prov)
                    g["home"]["basis"] = basis
        elif verb == "tier":
            fid, _, tier = rest.partition("=")
            doc["tiers"][fid] = {"tier": tier, "decided_by": storymod.TIER_ORDER[tier], "also": [], "rejects": [], **claim, "cites": []}
        elif verb in ("made_at", "pivot"):
            cid, _, value = rest.partition("=")
            for c in doc["chains"]:
                if c["id"] == cid:
                    c[verb] = value
                    if c["prov"] in storymod.DRAFT:
                        c.setdefault("held", {})[verb] = {"value": value, "prov": prov, "basis": basis, "confirmed": date}
        elif verb == "link":
            fid, _, spec = rest.partition(" ")
            kind, _, target = spec.partition("=")
            f = features.find(fdoc, fid)
            if f:
                features.link(f, {"dt": "dt", "modules": "modules"}.get(kind, kind), target, prov=prov, basis=basis)
        elif verb == "change":
            node, _, status = rest.partition("=")
            b = common.read_json(_bindings(ad)) if _bindings(ad).is_file() else {}
            b.setdefault("dt_change", {})[node] = {"status": status, "overlay": f"&{node} {{ status = \"{status}\"; }};", "basis": basis}
            write_json(_bindings(ad), b)
        elif verb == "intent":
            node, _, why = rest.partition("=")
            b = common.read_json(_bindings(ad)) if _bindings(ad).is_file() else {}
            b.setdefault("dt_intent", {})[node] = f"{why} ({basis})"
            write_json(_bindings(ad), b)
        elif verb in ("feed", "bus", "offboard"):
            net, _, gid = rest.partition("=")
            gid = {"feed": gid, "bus": "bus", "offboard": "off-board"}[verb]
            _, board, name = net.split(":", 2)
            sysp = Path(ad) / "boards" / "system.json"
            sysdoc = common.read_json(sysp) if sysp.is_file() else {}
            feeds = [f for f in sysdoc.get("power_feeds") or [] if not (f.get("net") == name and (f.get("board") or board) == board)]
            feeds.append({"board": board, "net": name, "from": gid, "prov": prov, "basis": basis})
            sysdoc["power_feeds"] = feeds
            write_json(sysp, sysdoc)
        elif verb == "flight":
            ref, _, rest2 = rest.partition(" ")
            tip, _, ev = rest2.partition(" ")
            flight_ans = {"ref": ref, "tip": tip or None, "evidence": ev or "text"}
        elif verb == "history":
            d, _, page = rest.rpartition(":")
            doc["history"].append({"doc": d, "p": int(page) if page.isdigit() else None, "sec": None, "answer": q["id"]})
        applied.append(act)
    if q["gap"] == "G1" and text:
        doc["purpose"] = {"text": text, **claim, "prov": "engineer-declared", "cites": []}
        applied.append("purpose")
    features.save(ad, fdoc)
    for lab, d in docs.items():
        groupfile.save(ad, lab, d)
    rec = next((o["n"] for o in q["options"] if o["recommended"]), None)
    extra = {"state": "in-flight", "flight": flight_ans} if flight_ans else {}
    return {**extra, "question": q["id"], "gap": q["gap"], "choice": opt["n"] if opt else None, "text": text, "recommended": rec,
            "basis": said,
            "took_recommended": took, "prov": prov if not text or opt else "engineer-declared", "origin": "organizer",
            "date": date, "applied": applied, "intent": intent, "revisit": (opt or {}).get("revisit"),
            "dont_know": bool(opt and opt["text"] == "I don't know yet")}


def answer(ad: Path, atlas: Path | None, specs: list[str], date: str, said: str | None = None) -> list[str]:
    org = refresh(ad, atlas) or organize.read(atlas) or {}
    qs = org.get("questions") or []
    shown = [q for q in qs if q["in_round"]]
    doc = storymod.load(ad) or storymod.empty(_product(ad))
    undo = common.read_json(Path(ad) / UNDO) if (Path(ad) / UNDO).is_file() else {}
    out = []
    for spec in specs:
        ref, _, value = spec.partition("=")
        q = shown[int(ref[1:]) - 1] if re.fullmatch(r"Q\d+", ref) and int(ref[1:]) <= len(shown) else next((x for x in qs if x["id"] == ref), None)
        if q is None:
            raise ValueError(f"{ref}: no such question in this round (`story ask` lists it)")
        value = value.strip().strip('"')
        opt = next((o for o in q["options"] if str(o["n"]) == value), None)
        text = None if opt else value
        if opt is None and not value:
            raise ValueError(f"{ref}: give an option number or a sentence")
        undo[q["id"]] = _snapshot(ad)
        doc = storymod.load(ad) or doc
        entry = apply(ad, doc, q, opt, text, date, said)
        doc["answers"][q["key"]] = entry
        storymod.save(ad, doc)
        out.append(f"{q['id']}: {opt['text'] if opt else repr(text)} [{entry['prov']}]" + (f"\n  prints: {entry['intent']}" if entry["intent"] else ""))
    write_json(Path(ad) / UNDO, undo)
    refresh(ad, atlas)
    return out


def undo(ad: Path, atlas: Path | None, qid: str) -> None:
    p = Path(ad) / UNDO
    store = common.read_json(p) if p.is_file() else {}
    if qid not in store:
        raise ValueError(f"no answer to undo for {qid}")
    for rel, text in store.pop(qid).items():
        f = Path(ad) / rel
        if text is None:
            if f.is_file():
                f.unlink()
        else:
            f.write_text(text)
    write_json(p, store)
    refresh(ad, atlas)


def cmd_answer(args) -> int:
    ad = _ad(args)
    atlas = _atlas(ad, getattr(args, "atlas", None))
    try:
        if args.undo:
            undo(ad, atlas, args.undo)
            print(f"{args.undo}: undone; the files are as they were before the answer")
            return 0
        date = getattr(args, "date", None) or groupfile.today()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ValueError(f"--date is YYYY-MM-DD, not {date!r}")
        lines = answer(ad, atlas, args.answers or [], date, getattr(args, "basis", None))
    except (OSError, ValueError) as e:
        print(f"story answer: {e}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


def register_round(g) -> None:
    p = g.add_parser("ask", help="print the open questions of this round (at most seven), each with its options")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_ask)
    p = g.add_parser("answer", help="record the engineer's answers: Q1=2 Q3=\"a sentence\", or --undo <question id>")
    p.add_argument("answers", nargs="*")
    p.add_argument("--undo", metavar="QUESTION")
    p.add_argument("--basis", help="who answered and where, when the engineer's words are relayed: the answer is engineer-declared")
    p.add_argument("--date", help="the day the engineer answered, YYYY-MM-DD (default: today)")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_answer)
