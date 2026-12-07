"""Waivers (`waivers.json` at the atlas root): the engineer's acceptance of one violation, with a reason, a basis, the
severity and build kind it was given at, and a fingerprint of the facts it covered, so it lapses when they change."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

from embarch_atlas import hw, rules, violation
from embarch_atlas.common import read_json, write_json

FILE = "waivers.json"
LEVELS = ("info", "warning", "error")
CLI_BASIS = "the engineer, at the terminal"


def path(ad: Path) -> Path:
    return Path(ad) / FILE


def load(ad: Path) -> dict:
    p = path(ad)
    return read_json(p) if p.is_file() else {"schema": 1, "waivers": []}


def _netlist(ad: Path, board: str) -> dict:
    p = Path(ad) / "boards" / board / "netlist.json"
    return read_json(p) if p.is_file() else {}


def _part(nl: dict, ref: str) -> dict | None:
    c = (nl.get("components") or {}).get(ref)
    if c is None:
        return None
    return {"mpn": c.get("mpn"), "value": c.get("value"), "dni": bool(c.get("dni")),
            "pins": {n: p.get("net") for n, p in sorted((c.get("pins") or {}).items())}}


def _net(nl: dict, net: str | None) -> list[str]:
    return sorted(((nl.get("nets") or {}).get(net) or {}).get("pins") or []) if net else []


def covered(ad: Path, atlas: Path, v: dict) -> dict:
    out: dict = {}
    for s in v["subject"]:
        kind, _, rest = s.partition(":")
        if kind in ("hw", "pad", "net"):
            board, _, key = rest.partition(":")
            nl = _netlist(ad, board)
            if kind == "net":
                out[s] = {"pins": _net(nl, key)}
                for pin in out[s]["pins"]:
                    out[f"hw:{board}:{pin.rsplit('-', 1)[0]}"] = _part(nl, pin.rsplit("-", 1)[0])
                continue
            ref = key.rsplit("-", 1)[0] if kind == "pad" else key
            part = _part(nl, ref)
            out[f"hw:{board}:{ref}"] = part
            nets = [part["pins"].get(key.rsplit("-", 1)[1])] if kind == "pad" and part else list((part or {}).get("pins", {}).values())
            for net in nets:
                if net and not re.match(r"^(A|D|P)?GND\w*$", net, re.I):
                    out[f"net:{board}:{net}"] = {"pins": _net(nl, net)}
        elif kind == "code":
            fl = Path(atlas) / "flow.json"
            reach = (read_json(fl).get("reach") or {}) if fl.is_file() else {}
            out[f"reach:{rest}"] = {k: (r or {}).get("class") for k, r in sorted(reach.items()) if k == s or k.startswith(s + "/")}
        elif kind == "feat":
            fp = Path(ad) / "features.json"
            f = next((x for x in (read_json(fp).get("features") or []) if x["id"] == s), {}) if fp.is_file() else {}
            out[f"links:{s}"] = {k: sorted(l["id"] for l in f.get(k) or []) for k in ("modules", "dt", "requirements")}
        else:
            out[f"says:{s}"] = {"rule": v["rule"], "variant": v.get("variant")}
    out["values"] = v.get("values") or {}
    return out


def fingerprint(cov: dict) -> str:
    return hashlib.sha256(json.dumps(cov, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def changes(was: dict, now: dict) -> list[dict]:
    out = []
    for k in sorted(set(was) | set(now)):
        if was.get(k) != now.get(k):
            out.append({"field": k, "was": json.dumps(was.get(k), sort_keys=True)[:120], "now": json.dumps(now.get(k), sort_keys=True)[:120]})
    return out


def apply(doc: dict, ad: Path, atlas: Path) -> dict:
    ws = {w["key"]: w for w in load(ad)["waivers"]}
    if not ws:
        return doc
    expr = _expr(ad, doc)
    for v in doc["violations"]:
        w = ws.get(v["key"])
        if not w or v["state"] not in ("open", "lapsed"):
            continue
        if w.get("when") and expr is not None and not hw.matches(w["when"], expr, ad):
            continue
        now = covered(ad, atlas, v)
        info = {"id": w["id"], "reason": w["reason"], "date": w["date"], "by": w["by"], "lapsed": None, "changed": []}
        why = None
        if LEVELS.index(v["severity"]) > LEVELS.index(w["severity"]):
            why = f"raised from {w['severity']} to {v['severity']}"
        elif w["build_kind"] == "bring-up" and doc.get("build_kind") == "production":
            why = "given on a bring-up build; this build is production"
        elif fingerprint(now) != w["fingerprint"]:
            info["changed"] = changes(w["covered"], now)
            why = "what it covered changed: " + ", ".join(c["field"] for c in info["changed"][:4])
        if why:
            info["lapsed"] = why
            v["state"] = "lapsed"
        else:
            v["state"] = "waived"
        v["waiver"] = info
    return violation.recount(doc)


def _expr(ad: Path, doc: dict):
    from embarch_atlas import overlay
    text = (doc.get("config") or {}).get("expr")
    if not text or text == overlay.DEFAULT_ID:
        return hw.bare(ad) if hw.declared(ad) else None
    try:
        return overlay.parse(text, hw.default_variant(ad))
    except overlay.ExprError:
        return None


def _date(d: str | None) -> str:
    return d or datetime.date.today().isoformat()


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", s.lower()).strip("-")[:60] or "x"


def waive(ad: Path, atlas: Path, rule: str, entity: str, reason: str | None, basis: str | None, date: str | None = None,
          when: dict | None = None, via_mcp: bool = False) -> tuple[dict | None, str]:
    r = rules.get(rule)
    if r is None:
        return None, f"refused: no rule {rule!r}"
    if not r["waivable"]:
        return None, f"refused: {rule} is not waivable ({r['settle'] if r.get('settle') else 'settle it'})"
    if not reason:
        return None, "refused: a waiver needs a reason"
    if via_mcp and not basis:
        return None, "refused: an LLM agent only relays a waiver: give the basis (who said it and where)"
    doc = violation.load(atlas)
    if doc is None:
        return None, "refused: no violations.json in this atlas (run `embarch-atlas join`)"
    v = next((x for x in doc["violations"] if x["rule"] == r["id"] and x["state"] in ("open", "lapsed")
              and (entity == x["entity"] or entity in x["subject"])), None)
    if v is None:
        return None, f"refused: no open {rule} violation on {entity} in {atlas.name}"
    cur = load(ad)
    if any(w["key"] == v["key"] for w in cur["waivers"]):
        return None, f"refused: {v['key']} already has a waiver (`waive --renew` or `waive --drop`)"
    cov = covered(ad, atlas, v)
    w = {"id": f"wv:{r['id']}:{_slug(v['subject'][0].split(':', 1)[-1])}", "rule": r["id"], "entity": v["entity"], "key": v["key"],
         "reason": reason, "by": "engineer", "date": _date(date), "basis": basis or f"{CLI_BASIS}, {_date(date)}",
         "prov": "engineer-declared", "when": when, "target": None, "until": None, "severity": v["severity"],
         "build_kind": doc.get("build_kind") or "bring-up", "fingerprint": fingerprint(cov), "covered": cov}
    cur["waivers"].append(w)
    write_json(path(ad), cur)
    violation.write(atlas, apply(doc, ad, atlas))
    return w, f"{w['id']}: {v['severity']} {v['rule']} on {v['entity']} waived ({reason})"


def used_keys(atlas: Path) -> set[str]:
    """The violation keys raised in the primary or in any computed configuration: a waiver on none of them is unused."""
    docs = [violation.load(atlas)] + [read_json(p) for p in sorted(Path(atlas).glob("config/*/violations.json"))]
    return {v["key"] for d in docs if d for v in d.get("violations") or [] if v["state"] not in ("fixed", "not-evaluated")}


def cmd_waive(args) -> int:
    from embarch_atlas.build import resolve_atlas, resolve_atlas_dir
    from embarch_atlas.query import current_atlas
    ad = resolve_atlas_dir(args)
    atlas = resolve_atlas(ad, args.atlas) if args.atlas else current_atlas(ad, None)
    cur = load(ad)
    if args.list:
        doc = violation.load(atlas) if atlas else None
        states = {v["key"]: v["state"] for v in (doc or {}).get("violations") or []}
        for w in cur["waivers"]:
            st = states.get(w["key"], "unused")
            if (args.lapsed and st != "lapsed") or (args.unused and st != "unused"):
                continue
            print(f"{w['id']}  [{st}]  {w['rule']} {w['entity']}  at {w['severity']}, {w['build_kind']}  \"{w['reason']}\"  ({w['basis']})")
        return 0
    if args.prune:
        used = used_keys(atlas) if atlas else set()
        gone = [w for w in cur["waivers"] if w["key"] not in used]
        write_json(path(ad), {"schema": 1, "waivers": [w for w in cur["waivers"] if w["key"] in used]})
        for w in gone:
            print(f"pruned {w['id']}: no violation of {w['rule']} on {w['entity']} in any computed configuration")
        print(f"{len(gone)} unused waiver(s) pruned, {len(cur['waivers']) - len(gone)} kept")
        return 0
    if args.drop:
        keep = [w for w in cur["waivers"] if w["id"] != args.drop]
        if len(keep) == len(cur["waivers"]):
            print(f"waive: no waiver {args.drop}", file=sys.stderr)
            return 2
        write_json(path(ad), {"schema": 1, "waivers": keep})
        print(f"{args.drop} dropped; the next join counts its violation again")
        return 0
    if args.renew:
        w = next((x for x in cur["waivers"] if x["id"] == args.renew), None)
        if w is None or not args.reason:
            print("waive --renew: name a waiver and give --reason again: what it covered changed", file=sys.stderr)
            return 2
        cur["waivers"] = [x for x in cur["waivers"] if x["id"] != args.renew]
        write_json(path(ad), cur)
        _w, msg = waive(ad, atlas, w["rule"], w["entity"], args.reason, args.basis or w["basis"], args.date, w.get("when"))
        print(msg)
        return 0 if _w else 2
    if not (args.rule and args.entity):
        print("waive: give <rule> <entity> --reason TEXT, or --list, --drop, --renew", file=sys.stderr)
        return 2
    when = {k: v for k, v in (("requires", args.when_requires), ("revisions", args.when_revision), ("variants", args.when_variant)) if v} or None
    w, msg = waive(ad, atlas, args.rule, args.entity, args.reason, args.basis, args.date, when)
    print(msg, file=sys.stdout if w else sys.stderr)
    return 0 if w else 2


def register(sub, groups) -> None:
    p = sub.add_parser("waive", help="accept one violation with a reason; it lapses when what it covered changes")
    p.add_argument("rule", nargs="?")
    p.add_argument("entity", nargs="?")
    p.add_argument("--reason")
    p.add_argument("--basis", help="who said it and where")
    p.add_argument("--date")
    p.add_argument("--atlas")
    p.add_argument("--when-requires", nargs="+", dest="when_requires", metavar="RW")
    p.add_argument("--when-revision", nargs="+", dest="when_revision", metavar="REV")
    p.add_argument("--when-variant", nargs="+", dest="when_variant", metavar="VAR")
    p.add_argument("--list", action="store_true")
    p.add_argument("--lapsed", action="store_true")
    p.add_argument("--unused", action="store_true")
    p.add_argument("--drop", metavar="ID")
    p.add_argument("--prune", action="store_true", help="drop every waiver no computed configuration raises")
    p.add_argument("--renew", metavar="ID")
    p.set_defaults(func=cmd_waive)
