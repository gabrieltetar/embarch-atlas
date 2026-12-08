from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from . import common, features, flow, groupfile
from .common import write_json, write_text

WORKLIST = "activity-worklist"
SLUG_RE = re.compile(r"^act:[a-z0-9][a-z0-9-]*$")
ANSWER = {"activities": [{"id": "act:<slug>", "name": "short name, the engineer's words, at most 24 characters",
                          "purpose": "one sentence: what this activity does for the product, from what the image holds",
                          "requirements": ["req:<rid>"],
                          "cites": [{"t": "code", "root": "fw", "path": "<file>", "line": 1}]}]}
TASK = ("Name each firmware activity below for an engineer. An activity is one entry point (a thread, a work item, a "
        "callback, a state, a shell command root, an init) with the path the image allows from it: the steps, the "
        "devices it reaches through driver APIs, the queues and buses it writes. Write a short name of at most 24 "
        "characters (a longer one is refused; the rule's own short name is given to improve on) and one sentence "
        "saying what it does for the product, using only the steps, the feature's purpose and the requirement records "
        "given; never claim a timing that is not declared, and never say what the device does at run time. Link a "
        "requirement only when its record names what the steps do. Cite the entry point's code location (given), and "
        "a document page when you used one. Leave out an activity you cannot name from this evidence.")


def aid(ref: str) -> str:
    ref = ref.strip()
    return ref if ref.startswith("act:") else f"act:{ref}"


def claims(fdoc: dict | None) -> dict[str, tuple[dict, dict]]:
    out: dict[str, tuple[dict, dict]] = {}
    every = [(f, c) for f in (fdoc or {}).get("features") or [] for c in f.get("activities") or []]
    for f, c in every:
        out[c["id"]] = (f, c)
    for f, c in every:
        for a in c.get("aliases") or []:
            out.setdefault(a, (f, c))
    return out


def follow(ad: Path, atlas: Path | None) -> dict[str, list[str]]:
    from . import changes
    rep: dict[str, list[str]] = {"moved": [], "kept": []}
    p = changes.path(atlas) if atlas else None
    if p is None or not p.is_file():
        rep["kept"].append("no changes.json for this atlas: build it against a base first")
        return rep
    renames = ((common.read_json(p).get("activities") or {}).get("aliases")) or []
    fdoc = features.load(ad)
    if not fdoc:
        return rep
    cl = claims(fdoc)
    for r in renames:
        was, now = r["was"], r["now"]
        have = cl.get(was)
        if not have or have[1]["id"] == now:
            continue
        if now in cl and cl[now][1] is not have[1]:
            rep["kept"].append(f"{was} -> {now}: {now} has its own claim; merge them by hand")
            continue
        c = have[1]
        c["aliases"] = sorted(set(c.get("aliases") or []) | {c["id"]})
        c["id"] = now
        cl[now] = have
        rep["moved"].append(f"{was} -> {now} on {have[0]['id']}")
    if rep["moved"]:
        for f in fdoc["features"]:
            if "activities" in f:
                f["activities"] = sorted(f["activities"], key=lambda x: x["id"])
        features.save(ad, fdoc)
    return rep


def new_claim(act: str, prov: str, date: str | None = None) -> dict:
    date = date or groupfile.today()
    engineer = prov in groupfile.ENGINEER_PROV
    return {"id": act, "name": None, "purpose": None, "requirements": [], "cites": [],
            "status": "confirmed" if engineer else "proposed", "prov": prov,
            "origin": "engineer-declared" if engineer else prov, "drafted": None if engineer else date,
            "confirmed": date if engineer else None}


def confirm_cmd(c: dict) -> str | None:
    if c["prov"] in groupfile.DRAFT_PROV or any(r["prov"] in groupfile.DRAFT_PROV for r in c.get("requirements") or []):
        return f"embarch-atlas declare-activity {c['id'][4:]} --confirm"
    return None


def _code_cite(a: dict) -> dict | None:
    at = a.get("at")
    if not at:
        return None
    return {"t": "code", "root": at["root"], "path": at["path"], "line": at.get("line")}


def _requirement_text(ad: Path) -> dict[str, dict]:
    from .mapcheck import _requirements
    out = {}
    for d, r in _requirements(ad):
        if r.get("rid"):
            p = r.get("p")
            out[f"req:{r['rid']}"] = {"doc": d, "p": p[0] if isinstance(p, list) and p else p, "text": str(r.get("text") or "")[:300]}
    return out


def worklist(ad: Path, atlas: Path | None, everything: bool = False) -> dict:
    fl = flow.read(atlas) or {"activities": [], "atlas": None}
    fdoc = features.load(ad)
    feats = {f["id"]: f for f in (fdoc or {}).get("features") or []}
    cl = claims(fdoc)
    reqs = _requirement_text(ad)
    items = []
    for a in fl["activities"]:
        have = cl.get(a["id"])
        if have and have[1]["prov"] in groupfile.ENGINEER_PROV and not everything:
            continue
        f = feats.get(a["feature"] or "")
        fr = [l["id"] for l in (f or {}).get("requirements") or []]
        own = a.get("module")
        items.append({"id": a["id"], "short": a.get("name") or a["id"][4:], "trigger": a["trigger"], "sentence": a["sentence"],
                      "reaches": sorted({m for m in a.get("modules") or [] if m and m != own}, key=_layer_key(fl)),
                      "thread": a["thread"],
                      "reach": a["reach"], "rate": a["rate"], "states": a["states"], "steps": a["steps"],
                      "sinks": a["sinks"], "entries": a["fns"], "cite": _code_cite(a),
                      "feature": {"id": f["id"], "name": f["name"], "purpose": f.get("purpose")} if f else None,
                      "requirements": [{"id": r, **reqs.get(r, {})} for r in fr],
                      "claim": {k: have[1].get(k) for k in ("name", "purpose", "prov")} if have else None})
    return {"atlas": fl.get("atlas"), "task": TASK, "answer": ANSWER, "activities": items,
            "note": None if fl["activities"] else "no flow.json in this atlas: `join` writes it from the build's ELF"}


def _layer_key(fl: dict):
    reach = fl.get("reach") or {}
    order = {"app": 0, "mw": 1, "drv": 2}
    return lambda m: (order.get((reach.get(m) or {}).get("layer"), 1), m)


def render_md(wl: dict) -> str:
    L = [f"# Activity worklist ({wl.get('atlas') or 'no atlas'})", "", wl["task"], "",
         "Answer: a JSON file of this shape, then `embarch-atlas activity ingest <file>`:", "",
         "```json", json.dumps(wl["answer"], indent=1), "```", ""]
    if wl.get("note"):
        L += [wl["note"], ""]
    for a in wl["activities"]:
        L.append(f"## {a['id']}")
        L.append(f"- short name (rule): {a.get('short') or a['id'][4:]}")
        L.append(f"- trigger: {a['trigger']}")
        L.append("- reaches (in no stated order): " + (" · ".join(m.split(':', 2)[-1] for m in a.get("reaches") or []) or "nothing outside its module"))
        L.append("- sink: " + (", ".join(a["sinks"]) or "none"))
        L.append(f"- rule sentence: {a['sentence']}")
        L.append(f"- feature: {a['feature']['id'] + ' (' + a['feature']['name'] + ')' if a['feature'] else 'none yet'}"
                 + (f": {a['feature']['purpose']}" if a["feature"] and a["feature"].get("purpose") else ""))
        L.append(f"- thread: {a['thread'] or 'not known'}; reach: {_reach_words(a['reach'])}"
                 + (f"; declares {a['rate']['value']} {a['rate']['unit']} ({a['rate']['on']})" if a["rate"] else ""))
        if a["states"]:
            L.append(f"- started by: {', '.join(a['states'])}")
        if a["cite"]:
            L.append(f"- code: {a['cite']['root']}:{a['cite']['path']}:{a['cite'].get('line')}")
        for r in a["requirements"]:
            L.append(f"- {r['id']} ({r.get('doc')} p{r.get('p')}): {r.get('text', '')}")
        if a["claim"]:
            L.append(f"- current name: {a['claim'].get('name')} ({a['claim'].get('prov')})")
        L.append("")
    return "\n".join(L)


def _cites(raw: Any) -> list[dict]:
    from .mapcli import _good_cites
    out = []
    for c in raw or []:
        if isinstance(c, dict) and c.get("t") == "code" and c.get("root") and c.get("path"):
            line = c.get("line")
            out.append({"t": "code", "root": str(c["root"]), "path": str(c["path"]),
                        "line": int(line) if isinstance(line, int) and line > 0 else None})
        else:
            out += _good_cites([c])
    return out


def _place(fdoc: dict, act: str, feature: str | None) -> dict | None:
    for f in fdoc["features"]:
        f["activities"] = [c for c in f.get("activities") or [] if c["id"] != act or f["id"] == feature]
    return features.find(fdoc, feature) if feature else None


def ingest(ad: Path, atlas: Path | None, answer: dict, date: str | None = None) -> dict[str, list[str]]:
    rep: dict[str, list[str]] = {"applied": [], "kept": [], "refused": []}
    fdoc = features.load(ad)
    if not fdoc:
        rep["refused"].append("no features.json: features come first (`features worklist`, `declare-feature --new`)")
        return rep
    fl = flow.read(atlas)
    built = {a["id"]: a for a in (fl or {}).get("activities") or []}
    cl = claims(fdoc)
    for e in answer.get("activities") or []:
        act = aid(str(e.get("id") or ""))
        if not SLUG_RE.match(act):
            rep["refused"].append(f"{act}: not an activity id")
            continue
        if act not in built:
            rep["refused"].append(f"{act}: not in this build's flow.json")
            continue
        cites = _cites(e.get("cites"))
        if not cites:
            rep["refused"].append(f"{act}: no cite")
            continue
        if not (e.get("name") or e.get("purpose")):
            rep["refused"].append(f"{act}: neither name nor purpose")
            continue
        if e.get("name") and len(str(e["name"])) > flow.SHORT_NAME_MAX:
            rep["refused"].append(f"{act}: the name {str(e['name'])!r} is {len(str(e['name']))} characters; at most {flow.SHORT_NAME_MAX}")
            continue
        have = cl.get(act)
        if have and have[1]["prov"] in groupfile.ENGINEER_PROV:
            rep["kept"].append(f"{act}: confirmed by the engineer, left as it is")
            continue
        fid = have[0]["id"] if have else built[act]["feature"]
        if e.get("feature") and features.find(fdoc, e["feature"]):
            fid = features.find(fdoc, e["feature"])["id"]
        if not fid:
            rep["refused"].append(f"{act}: no feature links {built[act]['module']}; link it first "
                                  "(`declare-feature <feature> --link modules=<module>`) or give `feature`")
            continue
        f = _place(fdoc, act, fid)
        c = have[1] if have else new_claim(act, "llm-unverified", date)
        c.update({"name": e.get("name") or c.get("name"), "purpose": e.get("purpose") or c.get("purpose"),
                  "cites": c.get("cites", []) + [x for x in cites if x not in c.get("cites", [])],
                  "prov": "llm-unverified", "origin": "llm-unverified", "status": "proposed",
                  "drafted": date or groupfile.today(), "confirmed": None})
        keep = [r for r in c.get("requirements") or [] if r["prov"] in groupfile.ENGINEER_PROV]
        for r in e.get("requirements") or []:
            rid = r if str(r).startswith("req:") else f"req:{r}"
            if all(k["id"] != rid for k in keep):
                keep.append({"id": rid, "prov": "llm-unverified", "basis": "drafted by an LLM", "cite": None})
        c["requirements"] = keep
        if all(x["id"] != act for x in f.get("activities") or []):
            f.setdefault("activities", []).append(c)
        rep["applied"].append(act)
    for f in fdoc["features"]:
        if "activities" in f:
            f["activities"] = sorted(f["activities"], key=lambda c: c["id"])
    features.save(ad, fdoc)
    return rep


def declare(ad: Path, atlas: Path | None, ref: str, name: str | None = None, purpose: str | None = None,
            req: list[str] | None = None, unreq: list[str] | None = None, feature: str | None = None,
            confirm: bool = False, cite: list[str] | None = None, date: str | None = None) -> tuple[dict | None, str]:
    from .mapcli import _parse_cite
    fdoc = features.load(ad)
    if not fdoc:
        return None, "no features.json: features come first (`declare-feature <slug> --new`)"
    act = aid(ref)
    built = {a["id"]: a for a in (flow.read(atlas) or {}).get("activities") or []}
    have = claims(fdoc).get(act)
    if have is None and act not in built:
        return None, f"{act} is not in this build and has no claim"
    fid = (features.find(fdoc, feature) or {}).get("id") if feature else (have[0]["id"] if have else built[act]["feature"])
    if feature and not fid:
        return None, f"no feature {feature}"
    if not fid:
        return None, f"{act}: no feature links its module; give --feature"
    edit = bool(name or purpose is not None or req or unreq or feature or cite)
    c = have[1] if have else new_claim(act, "engineer-declared", date)
    f = _place(fdoc, act, fid)
    if name:
        c["name"] = name
    if purpose is not None:
        c["purpose"] = purpose
    for r in req or []:
        rid = r if r.startswith("req:") else f"req:{r}"
        c["requirements"] = [x for x in c.get("requirements") or [] if x["id"] != rid]
        c["requirements"].append({"id": rid, "prov": "engineer-declared", "basis": None, "cite": None})
    for r in unreq or []:
        rid = r if r.startswith("req:") else f"req:{r}"
        c["requirements"] = [x for x in c.get("requirements") or [] if x["id"] != rid]
    for s in cite or []:
        c.setdefault("cites", []).append(_parse_cite(s))
    if confirm or (edit and c["prov"] in groupfile.DRAFT_PROV):
        if c["prov"] in groupfile.DRAFT_PROV:
            c["prov"] = "engineer-confirmed"
        if confirm:
            for r in c.get("requirements") or []:
                if r["prov"] in groupfile.DRAFT_PROV:
                    r["prov"] = "engineer-confirmed"
        c["status"] = "confirmed"
        c["confirmed"] = date or groupfile.today()
    if all(x["id"] != act for x in f.get("activities") or []):
        f.setdefault("activities", []).append(c)
    f["activities"] = sorted(f["activities"], key=lambda x: x["id"])
    features.save(ad, fdoc)
    return c, f"{act} on {fid}: {c.get('name') or '(no name)'} ({c['prov']})"


def _atlas(ad: Path, ref: str | None) -> Path | None:
    from .query import current_atlas
    return current_atlas(ad, ref)


def cmd_worklist(args) -> int:
    ad = common.atlas_dir(getattr(args, "atlas_dir", None))
    wl = worklist(ad, _atlas(ad, args.atlas), args.all)
    base = Path(args.out) if args.out else ad / WORKLIST
    write_json(base.with_suffix(".json"), wl)
    write_text(base.with_suffix(".md"), render_md(wl))
    print(f"{base.with_suffix('.md')}  ({len(wl['activities'])} activities; answer shape in the file)")
    return 0


def cmd_ingest(args) -> int:
    ad = common.atlas_dir(getattr(args, "atlas_dir", None))
    try:
        answer = json.loads(Path(args.file).read_text())
    except (OSError, ValueError) as e:
        print(f"activity ingest: {e}", file=sys.stderr)
        return 2
    rep = ingest(ad, _atlas(ad, args.atlas), answer)
    for k, v in rep.items():
        if v:
            print(f"{k}: {len(v)}" + ("" if k == "applied" else "\n  " + "\n  ".join(v)))
    print("proposed names are tagged proposed until `declare-activity <slug> --confirm`")
    return 0 if not rep["refused"] else 1


def cmd_follow(args) -> int:
    ad = common.atlas_dir(getattr(args, "atlas_dir", None))
    rep = follow(ad, _atlas(ad, args.atlas))
    for line in rep["moved"]:
        print(f"moved: {line}")
    for line in rep["kept"]:
        print(f"kept: {line}")
    if not rep["moved"] and not rep["kept"]:
        print("no renamed activity has a claim to move")
    return 0


def cmd_declare(args) -> int:
    ad = common.atlas_dir(getattr(args, "atlas_dir", None))
    try:
        c, msg = declare(ad, _atlas(ad, args.atlas), args.activity, args.name, args.purpose, args.req, args.unreq,
                         args.feature, args.confirm, args.cite)
    except ValueError as e:
        print(f"declare-activity: {e}", file=sys.stderr)
        return 2
    print(msg if c else f"declare-activity: {msg}", file=sys.stdout if c else sys.stderr)
    return 0 if c else 1


def register(sub, groups) -> None:
    d = sub.add_parser("declare-activity", help="name, confirm or link a firmware activity (a claim in features.json)")
    d.add_argument("activity", help="an activity id (act:<slug>) or its slug")
    d.add_argument("--name")
    d.add_argument("--purpose")
    d.add_argument("--req", nargs="+", metavar="REQ", help="link requirements (req:<rid> or <rid>)")
    d.add_argument("--unreq", nargs="+", metavar="REQ", help="drop requirement links")
    d.add_argument("--feature", help="the feature the claim is stored on (default: the one linking its module)")
    d.add_argument("--confirm", action="store_true", help="make the claim and its proposed requirement links engineer-confirmed")
    d.add_argument("--cite", nargs="+", metavar="DOC:PAGE")
    d.add_argument("--atlas")
    d.set_defaults(func=cmd_declare)
    g = common.verb_group(sub, groups, "activity", "firmware activities: the naming worklist and its ingest")
    p = g.add_parser("worklist", help="write activity-worklist.json/.md: the activities an LLM names in a session")
    p.add_argument("--all", action="store_true", help="include activities the engineer already named")
    p.add_argument("--out", help="base path (default: <atlas dir>/activity-worklist)")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_worklist)
    p = g.add_parser("ingest", help="read an LLM's activity names, with cites, as proposed (llm-unverified) claims")
    p.add_argument("file")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_ingest)
    p = g.add_parser("follow", help="move each claim of a renamed activity (changes.json) to its new id, keeping the old one as an alias")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_follow)


def _reach_words(cls: str | None) -> str:
    from .flow import reach_words
    return reach_words(cls)
