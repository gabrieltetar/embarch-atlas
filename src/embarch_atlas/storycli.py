from __future__ import annotations

import json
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
    date = groupfile.today()
    try:
        doc = storymod.load(ad) or storymod.empty(args.product or _product(ad))
        _F, known, _hints, _homes = context(ad, atlas)
        if args.product:
            doc["product"] = args.product
        cites = storymod.keyed(ad, args.cite or [])
        if args.purpose:
            doc["purpose"] = {"text": args.purpose, **storymod.declared(date, "declared by the engineer"), "cites": cites}
        for spec in args.tier or []:
            fid, _, tier = spec.partition("=")
            fid = features.fid(fid)
            if fid not in known or tier not in storymod.TIERS:
                raise ValueError(f"--tier is FEATURE=TIER with a top-level feature this atlas holds and one of {', '.join(storymod.TIERS)}")
            doc["tiers"][fid] = {"tier": tier, "decided_by": storymod.TIER_ORDER[tier], "also": [], "rejects": [],
                                 **storymod.declared(date, "declared by the engineer"), "cites": cites}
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
                c.update(storymod.declared(date, f"{key} declared by the engineer"))
                c.pop("basis", None)
        for spec in args.history or []:
            d, _, page = spec.rpartition(":") if ":" in spec and spec.rsplit(":", 1)[1].isdigit() else (spec, "", "")
            doc["history"] = [h for h in doc["history"] if (h["doc"], h.get("p")) != (d, int(page) if page else None)]
            doc["history"].append({"doc": d, "p": int(page) if page else None, "sec": None, "answer": None})
        if not (args.product or args.purpose or args.tier or args.made_at or args.pivot or args.history):
            raise ValueError("nothing to do: give --purpose, --tier, --made-at, --pivot, --history or --product")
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
    d = sub.add_parser("declare-story", help="write story claims as the engineer: purpose, tiers, made_at, pivot, history")
    d.add_argument("--product")
    d.add_argument("--purpose")
    d.add_argument("--tier", nargs="+", metavar="FEATURE=TIER")
    d.add_argument("--made-at", nargs="+", dest="made_at", metavar="CHAIN=LABEL")
    d.add_argument("--pivot", nargs="+", metavar="CHAIN=AT")
    d.add_argument("--history", nargs="+", metavar="DOC[:PAGE]", help="a document section that describes an earlier design")
    d.add_argument("--cite", nargs="+", metavar="DOC:PAGE")
    d.add_argument("--atlas")
    d.set_defaults(func=cmd_declare)
