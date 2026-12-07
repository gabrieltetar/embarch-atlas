"""Recorded hardware issues (`boards/hw_issues.json`): what an engineer wrote down, drafted by an LLM agent from an
exported issue and confirmed by the engineer, matched to the rule check's violations by subject."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from embarch_atlas.common import read_json, write_json

FILE = "hw_issues.json"
NOT_ELECTRICAL = ("mechanical", "silkscreen", "layout", "process")
RULE = "issue-not-caught"


def path(ad: Path) -> Path:
    return Path(ad) / "boards" / FILE


def load(ad: Path) -> dict:
    p = path(ad)
    return read_json(p) if p.is_file() else {"schema": 1, "issues": []}


def validator():
    import jsonschema
    s = json.loads((Path(__file__).resolve().parents[2] / "schemas" / "hardware.schema.json").read_text())
    return jsonschema.Draft202012Validator({"$schema": s["$schema"], "$defs": s["$defs"], "$ref": "#/$defs/hw_issues"})


def resolves(ad: Path, address: str) -> bool:
    kind, _, rest = address.partition(":")
    if kind in ("hw", "pad", "net"):
        board, _, key = rest.partition(":")
        p = Path(ad) / "boards" / board / "netlist.json"
        if not p.is_file():
            return False
        nl = read_json(p)
        if kind == "hw":
            return key in (nl.get("components") or {})
        if kind == "pad":
            ref, _, pin = key.rpartition("-")
            return pin in ((nl.get("components") or {}).get(ref) or {}).get("pins", {})
        return key in (nl.get("nets") or {})
    if kind == "pin":
        return True
    return kind in ("dt", "code", "feat", "grp", "req", "periph")


def ingest(ad: Path, doc: dict) -> tuple[dict, list[str]]:
    errs = [f"{list(e.absolute_path)}: {e.message[:160]}" for e in validator().iter_errors(doc)]
    if errs:
        return load(ad), [f"refused: the answer file does not validate: {e}" for e in errs]
    cur = load(ad)
    by = {i["id"]: i for i in cur["issues"]}
    refused = []
    for i in doc["issues"]:
        bad = [s for s in i.get("subject") or [] if not resolves(ad, s)]
        if bad:
            refused.append(f"{i['id']}: refused, the subject names what the netlist does not hold: {', '.join(bad)}")
            continue
        old = by.get(i["id"])
        if old and old.get("prov", "").startswith("engineer") and not i.get("prov", "").startswith("engineer"):
            refused.append(f"{i['id']}: kept the engineer's record; a draft never overwrites it")
            continue
        by[i["id"]] = i
    out = {"schema": 1, "issues": [by[k] for k in sorted(by)]}
    write_json(path(ad), out)
    return out, refused


def states(issues: list[dict], rows: list[dict]) -> list[dict]:
    out = []
    for i in issues:
        if i.get("kind") in NOT_ELECTRICAL:
            out.append({"id": i["id"], "state": "not-electrical", "violations": []})
            continue
        subj = set(i.get("subject") or [])
        hit = sorted({v["key"] for v in rows if v["rule"] != RULE and (v["key"] in set(i.get("violations") or [])
                                                                          or subj & set(v.get("subject") or []))})
        out.append({"id": i["id"], "state": "caught" if hit else "open", "violations": hit})
    return out


def emit(L, issues: list[dict], rows: list[dict]) -> list[dict]:
    st = states(issues, rows)
    by = {i["id"]: i for i in issues}
    for s in st:
        if s["state"] != "open":
            continue
        i = by[s["id"]]
        L.emit(RULE, [i["id"]], f"{i['id']} ({i['title']}) is an electrical issue an engineer found, and no rule raises it: found by an "
                                f"engineer, not by the atlas", severity="info", marks=list(i.get("subject") or []) or [i["id"]],
               evidence=[{"src": "hw_issues.json", "says": f"{i['id']} from {i['source']['file']}"}],
               settle="the rule that would have caught it, or the issue's subject corrected", source="issues")
    return st


def cmd_issues(args) -> int:
    from embarch_atlas.build import resolve_atlas_dir
    ad = resolve_atlas_dir(args)
    if args.issues_verb == "ingest":
        try:
            doc = read_json(Path(args.file))
        except (OSError, ValueError) as e:
            print(f"issues ingest: {e}", file=sys.stderr)
            return 2
        out, refused = ingest(ad, doc)
        for r in refused:
            print(r)
        print(f"{len(out['issues'])} issue(s) -> {path(ad)}")
        return 2 if refused and len(refused) == len(doc.get("issues") or [1]) else 0
    for i in load(ad)["issues"]:
        print(f"{i['id']}  [{i['kind']}, {i['prov']}, {i['status']}]  {i['title']}  subject: {', '.join(i.get('subject') or []) or '-'}")
    return 0


def register(sub, groups) -> None:
    from embarch_atlas import common
    g = common.verb_group(sub, groups, "issues", "recorded hardware issues: what the engineers found, matched to the rule check")
    p = g.add_parser("ingest", help="merge an answer file of drafted issues into boards/hw_issues.json (refuses what does not resolve)")
    p.add_argument("file")
    p.set_defaults(func=cmd_issues)
    p = g.add_parser("list", help="every recorded issue")
    p.set_defaults(func=cmd_issues)
