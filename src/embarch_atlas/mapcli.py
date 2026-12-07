from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from . import addresses, common, features, groupfile, roles
from .common import read_json, write_json, write_text

MENTIONS_PER_GROUP = 6
CARD_LINES = 10
WORKLIST_GROUPS = "groups-worklist"
WORKLIST_FEATURES = "features-worklist"

GROUP_ANSWER = {"groups": [{"id": "grp:<board>:<slug>", "name": "short name, the engineer's words",
                            "purpose": "one sentence: what this circuit does for the product",
                            "cites": [{"t": "doc", "doc": "sch:<board> or a doc id", "p": 1}]}]}
FEATURE_ANSWER = {"product": "the product's name",
                  "features": [{"id": "<slug>", "name": "...", "purpose": "one sentence", "kind": "product or commons",
                                "parent": None, "cites": [{"t": "doc", "doc": "<doc id>", "p": 1}],
                                "modules": ["code:<root>:<path>"], "dt": ["dt:<label>"], "requirements": ["req:<rid>"]}],
                  "homes": [{"group": "grp:<board>:<slug>", "home": "feat:<slug>", "serves": ["feat:<slug>"],
                             "basis": "a few words: why this group is drawn in that feature"}]}


def _ad(args) -> Path:
    return common.atlas_dir(getattr(args, "atlas_dir", None))


def _atlas(ad: Path, ref: str | None) -> Path | None:
    from .query import current_atlas
    return current_atlas(ad, ref)


def load_join_for(ad: Path, atlas: Path | None):
    from .join import Board, Docs, Join, load_boards, load_join
    if atlas is not None and (atlas / "atlas.json").is_file():
        stamp = read_json(atlas / "atlas.json")
        dt = read_json(atlas / "dt.json") if (atlas / "dt.json").is_file() else {"uses": [], "nodes": {}}
        iu = read_json(atlas / "in_use.json") if (atlas / "in_use.json").is_file() else {"peripherals": {}}
        J, _r, _s = load_join(ad, atlas, stamp, dt, iu, log=lambda *a: None)
        return J
    labels = sorted(p.parent.name for p in (ad / "boards").glob("*/netlist.json"))
    boards = load_boards(ad, labels, None)
    cfg = {}
    try:
        from .build import load_toml
        cfg = load_toml(ad).get("mcu") or {}
    except Exception as e:
        print(f"atlas.toml not read ({e}); the MCU is not known, so it is not treated as a hub", file=sys.stderr)
        cfg = {}
    return Join(ad, ad, boards, {"uses": [], "nodes": {}}, {}, Docs(ad), [], {}, [], cfg.get("part"), cfg.get("ref"))


def board_docs(ad: Path) -> dict[str, dict]:
    labels = sorted(p.parent.name for p in (Path(ad) / "boards").glob("*/netlist.json"))
    return {lab: groupfile.load(ad, lab) for lab in labels}


def requirement_ids(ad: Path) -> set[str]:
    from .mapq import requirement_records
    return {f"req:{r['rid']}" for r in requirement_records(ad) if r.get("rid")}


def _feature_ref(ad: Path, ref: str) -> str:
    fdoc = features.load(ad)
    f = features.find(fdoc, ref)
    if f is None:
        known = ", ".join(x["id"] for x in (fdoc or {}).get("features", [])[:12])
        raise ValueError(f"no feature {ref!r} in features.json (known: {known or 'none'}; `declare-feature {ref} --new` declares it)")
    return f["id"]


def _link_spec(spec: str) -> tuple[str, str]:
    kind, eq, target = spec.partition("=")
    if not eq or not kind or not target:
        raise ValueError(f"a link is KIND=ID, e.g. modules=code:fw:app/x (got {spec!r})")
    return kind, target


def _parse_cite(s: str) -> dict:
    doc, _, p = s.rpartition(":")
    if not doc or not p.isdigit():
        if s.startswith("sch:") and s.count(":") == 1:
            return {"t": "doc", "doc": s, "p": None}
        raise ValueError(f"a cite is <doc>:<page>, e.g. sch:main:4 or opa333@E:12 (got {s!r})")
    return {"t": "doc", "doc": doc, "p": int(p)}


def cmd_declare_group(args) -> int:
    ad = _ad(args)
    try:
        doc = groupfile.load(ad, args.board)
        if not doc["groups"] and not (ad / "boards" / args.board / "netlist.json").is_file():
            raise ValueError(f"board {args.board!r} has no netlist.json")
        g = groupfile.find(doc, args.group)
        V = None
        if args.move or args.split or args.new or args.confirm:
            J = load_join_for(ad, _atlas(ad, getattr(args, "atlas", None)))
            V = roles.load_view(ad, J, args.board, log=lambda *a: None)
        if g is None and args.new:
            g = {"id": groupfile.gid(args.board, args.group), "aliases": [], "name": args.name or args.group.replace("-", " "),
                 "purpose": args.purpose, "status": "confirmed", "prov": "engineer-declared", "origin": "engineer-declared",
                 "drafted": None, "confirmed": groupfile.today(), "basis": ["declared by the engineer"], "cites": [],
                 "anchors": [], "members": [], "ports": [], "template": None, "instance": None, "home": None, "serves": []}
            if not groupfile.SLUG_RE.match(args.group):
                raise ValueError(f"{args.group!r} is not a slug")
            doc["groups"].append(g)
        if g is None:
            known = ", ".join(x["id"] for x in doc["groups"][:12])
            raise ValueError(f"no group {args.group!r} on board {args.board} (known: {known or 'none'}; --new declares one)")
        edited = False
        out: list[str] = []
        if args.drop:
            freed = groupfile.drop(doc, g)
            groupfile.save(ad, args.board, doc)
            print(f"{g['id']} dropped; its id stays reserved" + (f"; {', '.join(freed)} go back to the rules" if freed else ""))
            return 0
        if args.merge:
            out.append("merged " + ", ".join(groupfile.merge_into(doc, g, args.merge)))
            edited = True
        if args.move:
            out.append("moved " + ", ".join(groupfile.move(doc, g, args.move, V) or ["nothing"]))
            edited = True
        if args.split:
            if not args.into:
                raise ValueError("--split needs --into <slug>")
            item = groupfile.split(doc, g, args.split, args.into, V)
            out.append(f"split {', '.join(args.split)} into {item['id']}")
            edited = True
        if args.rename:
            out.append(f"renamed to {groupfile.rename(doc, g, args.rename)}")
            groupfile.hold_field(g, "id")
            edited = True
        if args.name:
            g["name"] = args.name
            groupfile.hold_field(g, "name")
            edited = True
        if args.purpose is not None:
            g["purpose"] = args.purpose
            groupfile.hold_field(g, "purpose")
            edited = True
        if args.cite:
            g["cites"] = list(g.get("cites") or []) + [_parse_cite(c) for c in args.cite]
            groupfile.hold_field(g, "cites")
            edited = True
        if args.home:
            groupfile.set_home(g, None if args.home == "none" else _feature_ref(ad, args.home))
            edited = True
        if args.serves:
            groupfile.add_serves(g, [_feature_ref(ad, f) for f in args.serves])
            edited = True
        if args.drop_serves:
            groupfile.drop_serves(g, args.drop_serves)
            edited = True
        if args.confirm:
            features.overlay({args.board: doc}, None, features.read_chains(_atlas(ad, getattr(args, "atlas", None))))
            groupfile.confirm(g, V=V, R=roles_doc(ad, args.board))
            features.strip({args.board: doc}, None)
            out.append("confirmed")
        if not (edited or args.confirm or args.new):
            raise ValueError("nothing to do: give --confirm or an edit")
        groupfile.save(ad, args.board, doc)
    except (ValueError, FileNotFoundError) as e:
        print(f"declare-group: {e}", file=sys.stderr)
        return 2
    print(f"{g['id']} [{g['prov']}, {g['status']}] {g['name']}" + (f": {'; '.join(out)}" if out else ""))
    print(f"-> {groupfile.path(ad, args.board)}  (a rebuild keeps it; `join` or `groups rules` re-derives the rule drafts)")
    return 0


def cmd_declare_feature(args) -> int:
    ad = _ad(args)
    try:
        fdoc = features.load(ad) or features.empty(args.product or _product_name(ad))
        if args.product:
            fdoc["product"] = args.product
        f = features.find(fdoc, args.feature)
        if f is not None and args.new:
            raise ValueError(f"{f['id']} already exists; --new declares a feature that does not")
        if f is None:
            if not args.new:
                known = ", ".join(x["id"] for x in fdoc["features"][:15])
                raise ValueError(f"no feature {args.feature!r} (known: {known or 'none'}; --new declares one)")
            f = features.new_feature(args.feature, args.name or args.feature.replace("-", " ").capitalize(), args.kind or "product",
                                     None if args.parent in (None, "none") else args.parent, purpose=args.purpose)
            fdoc["features"].append(f)
        docs = board_docs(ad)
        edited = bool(args.new)
        if args.rename:
            new = features.fid(args.rename)
            if not features.SLUG_RE.match(args.rename) or features.find(fdoc, new) not in (None, f):
                raise ValueError(f"{args.rename!r} is not a free slug")
            old = f["id"]
            f.setdefault("aliases", [])
            if old not in f["aliases"]:
                f["aliases"].append(old)
            f["id"] = new
            groupfile.hold_field(f, "id")
            for x in fdoc["features"]:
                if x.get("parent") == old:
                    x["parent"] = new
            for d in docs.values():
                for g in d["groups"]:
                    if g.get("home") and g["home"]["feature"] == old:
                        g["home"]["feature"] = new
                    for s in g.get("serves") or []:
                        if s["feature"] == old:
                            s["feature"] = new
            edited = True
        if args.name and not args.new:
            f["name"] = args.name
            groupfile.hold_field(f, "name")
            edited = True
        if args.purpose is not None and not args.new:
            f["purpose"] = args.purpose
            groupfile.hold_field(f, "purpose")
            edited = True
        if args.kind and not args.new:
            f["kind"] = args.kind
            groupfile.hold_field(f, "kind")
            edited = True
        if args.parent and not args.new:
            f["parent"] = None if args.parent == "none" else _feature_ref(ad, args.parent)
            groupfile.hold_field(f, "parent")
            edited = True
        if args.cite:
            f["cites"] = list(f.get("cites") or []) + [_parse_cite(c) for c in args.cite]
            groupfile.hold_field(f, "cites")
            edited = True
        if (args.bench_only or args.elsewhere) and not args.basis:
            raise ValueError("--bench-only and --elsewhere need --basis: who said it and where")
        if args.bench_only or args.elsewhere:
            covered = {"modules": sorted(l["id"] for l in f.get("modules") or [] if not l.get("missing"))}
            stamp = {"prov": "engineer-declared", "basis": args.basis, "date": args.date or groupfile.today(), "covered": covered}
            if args.bench_only:
                f["bench_only"] = stamp
            if args.elsewhere:
                f["elsewhere"] = [x for x in f.get("elsewhere") or [] if x.get("what") != args.elsewhere] + [{"what": args.elsewhere, **stamp}]
            edited = True
        if args.basis and not args.link and args.variant is None and not (args.bench_only or args.elsewhere):
            raise ValueError("--basis names the source of the links this call makes, or of its --variant; give --link or --variant, or --feature-basis for the feature itself")
        if args.variant is not None:
            f["variant"] = None if args.variant == "none" else {
                "text": args.variant, "prov": "engineer-declared",
                "basis": args.basis or "declared by the engineer", "confirmed": args.date or groupfile.today()}
            edited = True
        reqs = requirement_ids(ad) if any(_link_spec(x)[0] == "requirements" for x in args.link or []) else None
        for spec in args.link or []:
            kind, target = _link_spec(spec)
            features.link(f, kind, target, basis=args.basis, requirements=reqs)
            edited = True
        for line in args.feature_basis or []:
            if line not in f.setdefault("basis", []):
                f["basis"].append(line)
            edited = True
        for spec in args.unlink or []:
            kind, target = _link_spec(spec)
            features.unlink(f, kind, target)
            edited = True
        if args.confirm:
            features.overlay(docs, fdoc, features.read_chains(_atlas(ad, None)))
            features.confirm(f, docs)
            features.strip(docs, fdoc)
        if not (edited or args.confirm):
            raise ValueError("nothing to do: give --confirm or an edit")
        features.save(ad, fdoc)
        for lab, d in docs.items():
            groupfile.save(ad, lab, d)
    except (ValueError, FileNotFoundError) as e:
        print(f"declare-feature: {e}", file=sys.stderr)
        return 2
    print(f"{f['id']} [{f['prov']}, {f['status']}] {f['name']}")
    for w in features.warnings(fdoc):
        print(f"warning: {w['text']}")
    print(f"-> {features.path(ad)}")
    return 0


def _product_name(ad: Path) -> str:
    try:
        from .build import load_toml
        cfg = load_toml(ad)
        return (cfg.get("project") or {}).get("name") or Path(ad).resolve().parents[1].name
    except Exception:
        return "product"


def cmd_rules(args) -> int:
    from . import mapdata
    ad = _ad(args)
    atlas = _atlas(ad, getattr(args, "atlas", None))
    J = load_join_for(ad, atlas)
    if not J.boards:
        print("groups rules: no boards/<label>/netlist.json yet (run atlas-translate-docs on the schematics)", file=sys.stderr)
        return 2
    if atlas is not None:
        pins = read_json(atlas / "pins.json") if (atlas / "pins.json").is_file() else {"pins": []}
        stamp = read_json(atlas / "atlas.json")
        code = _code_from_graph(atlas)
        mapdata.run(ad, atlas, J, stamp, pins, code)
    else:
        docs, _hubs, _stats = mapdata.rule_pass(ad, J)
        for lab, d in docs.items():
            groupfile.save(ad, lab, d)
    return 0


def _code_from_graph(atlas: Path) -> dict | None:
    g = atlas / "graph.json"
    if not g.is_file():
        return None
    try:
        gj = read_json(g)
    except (OSError, ValueError):
        return None
    mods = {n["id"]: {"layer": n.get("layer"), "label": n.get("label"), "zephyr": n.get("zephyr")}
            for n in gj.get("nodes") or [] if n.get("kind") == "module"}
    calls = {(e["a"], e["b"]): e.get("weight", 1) for e in gj.get("edges") or [] if e.get("kind") == "call"}
    nodes = (read_json(atlas / "dt.json").get("nodes") or {}) if (atlas / "dt.json").is_file() else {}
    ords = {p: n.get("ordinal") for p, n in nodes.items()}
    devices = {(e["a"], ords.get(e.get("node"))): 1 for e in gj.get("edges") or [] if e.get("kind") == "device"
               and ords.get(e.get("node")) is not None}
    return {"modules": mods, "calls": calls, "devices": devices}


def _texts(ad: Path) -> list[dict]:
    out = []
    docs = Path(ad) / "docs"
    for d in sorted(p for p in docs.glob("*") if p.is_dir()):
        for f in sorted((d / "records").glob("*.jsonl")):
            try:
                for r in common.read_jsonl(f):
                    if r.get("kind") == "requirement":
                        p = r.get("p")
                        out.append({"src": "requirement", "doc": d.name, "id": r.get("id"), "rid": r.get("rid"),
                                    "p": p[0] if isinstance(p, list) and p else p, "text": str(r.get("text") or "")})
            except ValueError:
                continue
        meta = d / "doc.json"
        kind = (read_json(meta).get("kind") if meta.is_file() else None) or ""
        if kind in ("prd", "design", "spec", "requirements"):
            for s in sorted((d / "s").glob("*.md")) + [d / "card.md"]:
                if s.is_file():
                    for line in s.read_text(errors="replace").splitlines():
                        if len(line.strip()) > 24 and not line.startswith(("|", "<!--")):
                            out.append({"src": "design", "doc": d.name, "file": f"s/{s.name}" if s.parent.name == "s" else s.name,
                                        "text": line.strip()[:300]})
    return out


def _mentions(texts: list[dict], words: list[str]) -> list[dict]:
    pats = [re.compile(rf"(?<![A-Za-z0-9_]){re.escape(w)}(?![A-Za-z0-9_])", re.I) for w in words if w and len(w) >= 3]
    hits = []
    for t in texts:
        if any(p.search(t["text"]) for p in pats):
            hits.append(t)
        if len(hits) >= MENTIONS_PER_GROUP:
            break
    return hits


def _card_head(ad: Path, docs: list[str]) -> list[dict]:
    out = []
    for d in docs[:2]:
        card = Path(ad) / "docs" / d / "card.md"
        if card.is_file():
            lines = [l for l in card.read_text(errors="replace").splitlines() if l.strip()][:CARD_LINES]
            out.append({"doc": d, "card": "\n".join(lines)})
        else:
            out.append({"doc": d, "card": None})
    return out


def story_brief(ad: Path) -> dict | None:
    from . import story as storymod
    try:
        doc = storymod.load(ad)
    except common.OwnedFileError:
        return None
    if not doc:
        return None

    def held(c):
        return bool(c) and c.get("prov") in groupfile.ENGINEER_PROV
    purpose = doc.get("purpose")
    return {"purpose": purpose["text"] if held(purpose) else None,
            "chains": [{"id": c["id"], "name": c["name"], "stages": [s["label"] + " (" + s["at"] + ")" for s in c["stages"]],
                        "made_at": c.get("made_at")} for c in doc.get("chains") or [] if held(c)],
            "tiers": {f: t["tier"] for f, t in (doc.get("tiers") or {}).items() if held(t)},
            "note": "the engineer-confirmed product story: write names and purposes toward the core it names"}


def groups_worklist(ad: Path, atlas: Path | None, board: str | None = None, everything: bool = False) -> dict:
    J = load_join_for(ad, atlas)
    texts = _texts(ad)
    chains = features.read_chains(atlas)
    docs = board_docs(ad)
    features.overlay(docs, None, chains)
    out_groups = []
    for lab, doc in docs.items():
        if board and lab != board:
            continue
        V = roles.load_view(ad, J, lab)
        rdoc = roles_doc(ad, lab) or roles.board_roles(V)
        for g in doc["groups"]:
            if not everything and g["prov"] in groupfile.ENGINEER_PROV and g["status"] == "confirmed":
                continue
            refs = [m["ref"] for m in g["members"] if m["ref"] in V.parts]
            anchors = []
            for a in g["anchors"]:
                if a not in V.parts:
                    continue
                docs = J.part_docs.get((lab, a), [])
                anchors.append({"ref": a, "mpn": V.parts[a].mpn, "value": V.parts[a].value, "docs": docs,
                                "cards": _card_head(ad, docs)})
            members = []
            for m in g["members"]:
                r = m["ref"]
                p = V.parts.get(r)
                role = (m.get("role") or rdoc.get(r) or {}).get("text")
                members.append({"ref": r, "mpn": p.mpn if p else None, "value": p.value if p else None, "role": role,
                                "missing": bool(m.get("missing"))})
            nets = [p["net"] for p in g.get("ports") or []]
            words = refs + nets + [a["mpn"] for a in anchors if a["mpn"]]
            sheet = V.parts[g["anchors"][0]].sheet if g["anchors"] and g["anchors"][0] in V.parts else None
            out_groups.append({"id": g["id"], "board": lab, "name": g["name"], "purpose": g.get("purpose"), "prov": g["prov"],
                               "status": g["status"], "sheet": sheet, "basis": g.get("basis") or [], "anchors": anchors,
                               "members": members, "ports": g.get("ports") or [],
                               "chain": [f"{l['from']} -> {l['to']} ({l['kind']})" for l in chains.get("groups", {}).get(g["id"], [])][:12],
                               "mentions": _mentions(texts, words)})
    return {"kind": WORKLIST_GROUPS, "atlas": atlas.name if atlas else None,
            "task": ("Per sheet, read these candidate groups. For each, give a short name in the engineer's words and one "
                     "sentence of purpose, each with at least one cite (a schematic page `sch:<board>` and page, or a "
                     "datasheet page). Leave out a group you cannot name from the evidence. Merges, splits and moves are the "
                     "engineer's, by `declare-group`; say them in the session, not in the answer."),
            "answer": GROUP_ANSWER, "ingest": "embarch-atlas groups ingest <answer.json>", "groups": out_groups,
            "story": story_brief(ad)}


def roles_doc(ad: Path, lab: str) -> dict:
    p = roles.roles_path(ad, lab)
    try:
        return (read_json(p).get("roles") or {}) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def features_worklist(ad: Path, atlas: Path | None) -> dict:
    texts = _texts(ad)
    chains = features.read_chains(atlas)
    fdoc = features.load(ad)
    docs = board_docs(ad)
    features.overlay(docs, fdoc, chains)
    groups = []
    for lab, doc in docs.items():
        for g in doc["groups"]:
            targets = sorted(features.chain_targets(chains.get("groups", {}).get(g["id"], [])))
            groups.append({"id": g["id"], "name": g["name"], "purpose": g.get("purpose"), "prov": g["prov"],
                           "home": (g.get("home") or {}).get("feature"), "serves": [s["feature"] for s in g.get("serves") or []],
                           "anchors": g["anchors"], "reaches": targets})
    headings = []
    for d in sorted(p for p in (Path(ad) / "docs").glob("*") if p.is_dir()):
        meta = d / "doc.json"
        kind = (read_json(meta).get("kind") if meta.is_file() else None) or ""
        if kind in ("prd", "design", "spec", "requirements") and (d / "toc.json").is_file():
            try:
                rows = read_json(d / "toc.json")
            except (OSError, ValueError):
                rows = []
            for r in (rows if isinstance(rows, list) else rows.get("rows") or [])[:80]:
                headings.append({"doc": d.name, "sec": r.get("id"), "title": r.get("title"), "p": r.get("page") or r.get("pages")})
    return {"kind": WORKLIST_FEATURES, "atlas": atlas.name if atlas else None,
            "task": (f"Cut the product into {features.TOP_MIN} to {features.TOP_MAX} top-level features, commons (power tree, MCU "
                     "core, debug) included, one sub-level at most. Each feature: a name, one sentence of purpose, its kind, a "
                     "cite to the design text or requirement it comes from, the modules, devicetree nodes and requirements that "
                     "belong to it. Then give each group a home feature and the features it also serves; a group you cannot "
                     "place stays out of `homes` and is drawn as unassigned."),
            "answer": FEATURE_ANSWER, "ingest": "embarch-atlas features ingest <answer.json>", "story": story_brief(ad),
            "existing": (fdoc or {}).get("features") or [], "requirements": [t for t in texts if t["src"] == "requirement"],
            "headings": headings, "modules": chains.get("modules") or [], "dt": chains.get("dt") or [], "groups": groups,
            "warnings": features.warnings(fdoc)}


def render_worklist_md(wl: dict) -> str:
    L = [f"# {wl['kind']} ({wl.get('atlas') or 'no atlas'})", "", wl["task"], "",
         f"Answer as JSON in this shape, then run `{wl['ingest']}`:", "", "```json",
         json.dumps(wl["answer"], indent=1), "```", ""]
    if wl["kind"] == WORKLIST_GROUPS:
        for g in wl["groups"]:
            L += [f"## {g['id']} — {g['name']} [{g['prov']}]", "", f"sheet {g['sheet']}; basis: {'; '.join(g['basis'])}"]
            for a in g["anchors"]:
                L.append(f"- anchor {a['ref']} {a['mpn'] or a['value'] or ''} docs: {', '.join(a['docs']) or 'none translated'}")
            L.append("- members: " + "; ".join(f"{m['ref']} {m['role'] or ''}".strip() for m in g["members"]))
            L.append("- ports: " + ", ".join(f"{p['net']} ({p['dir'] or '?'})" for p in g["ports"]))
            if g["chain"]:
                L.append("- chain: " + "; ".join(g["chain"]))
            for t in g["mentions"]:
                L.append(f"- mentioned: {t['doc']} {t.get('rid') or t.get('file') or ''} p{t.get('p') or '?'}: {t['text'][:200]}")
            L.append("")
    else:
        L += ["## Groups", ""] + [f"- {g['id']} {g['name']} home={g['home']} reaches {', '.join(g['reaches'][:6])}" for g in wl["groups"]]
        L += ["", "## Requirements", ""] + [f"- {t.get('rid') or t.get('id')} ({t['doc']} p{t.get('p')}): {t['text'][:200]}"
                                            for t in wl["requirements"]]
        L += ["", "## Headings", ""] + [f"- {h['doc']} {h['sec']} {h['title']}" for h in wl["headings"]]
        L += ["", "## Modules", ""] + [f"- {m['id']} ({m.get('layer')})" for m in wl["modules"]]
        if wl["warnings"]:
            L += ["", "## Warnings", ""] + [f"- {w['text']}" for w in wl["warnings"]]
    return "\n".join(L).rstrip() + "\n"


def cmd_worklist(args, which: str) -> int:
    ad = _ad(args)
    atlas = _atlas(ad, getattr(args, "atlas", None))
    wl = groups_worklist(ad, atlas, args.board, args.all) if which == "groups" else features_worklist(ad, atlas)
    base = Path(args.out) if args.out else ad / (WORKLIST_GROUPS if which == "groups" else WORKLIST_FEATURES)
    write_json(base.with_suffix(".json"), wl)
    write_text(base.with_suffix(".md"), render_worklist_md(wl))
    n = len(wl["groups"]) if which == "groups" else len(wl["requirements"])
    print(f"{base.with_suffix('.md')}  ({n} {'groups' if which == 'groups' else 'requirements'}; answer shape in the file)")
    return 0


def _good_cites(raw: Any) -> list[dict]:
    out = []
    for c in raw or []:
        if isinstance(c, str):
            try:
                c = _parse_cite(c)
            except ValueError:
                continue
        if isinstance(c, dict) and c.get("doc"):
            p = c.get("p")
            out.append({"t": "doc", "doc": str(c["doc"]), "p": int(p) if isinstance(p, int) or (isinstance(p, str) and p.isdigit()) else None})
    return out


def _entries(answer: Any, key: str, rep: dict) -> list[dict]:
    if not isinstance(answer, dict) or not isinstance(answer.get(key, []), list):
        rep["refused"].append(f"the answer is a JSON object with a {key!r} list; nothing was read")
        return []
    out = []
    for e in answer.get(key) or []:
        if isinstance(e, dict):
            out.append(e)
        else:
            rep["refused"].append(f"{str(e)[:40]!r}: an entry is a JSON object")
    return out


def ingest_groups(ad: Path, answer: dict) -> dict[str, list[str]]:
    rep: dict[str, list[str]] = {"applied": [], "kept": [], "refused": []}
    docs = board_docs(ad)
    for e in _entries(answer, "groups", rep):
        gid = str(e.get("id") or "")
        board = gid.split(":")[1] if gid.count(":") == 2 else None
        doc = docs.get(board or "")
        g = groupfile.find(doc, gid) if doc else None
        cites = _good_cites(e.get("cites"))
        if g is None:
            rep["refused"].append(f"{gid}: no such group")
            continue
        if not cites:
            rep["refused"].append(f"{gid}: no cite")
            continue
        if not (e.get("name") or e.get("purpose")):
            rep["refused"].append(f"{gid}: neither name nor purpose")
            continue
        if groupfile.apply_draft(g, e.get("name"), e.get("purpose"), cites):
            rep["applied"].append(g["id"])
        else:
            rep["kept"].append(f"{g['id']}: confirmed by the engineer, left as it is")
    for lab, d in docs.items():
        groupfile.save(ad, lab, d)
    return rep


def ingest_features(ad: Path, answer: dict) -> dict[str, list[str]]:
    rep: dict[str, list[str]] = {"applied": [], "kept": [], "refused": [], "homes": []}
    entries = _entries(answer, "features", rep)
    homes = _entries(answer, "homes", rep) if isinstance(answer, dict) else []
    if not isinstance(answer, dict):
        return rep
    fdoc = features.load(ad) or features.empty(answer.get("product") or _product_name(ad))
    docs = board_docs(ad)
    reqs = requirement_ids(ad)
    for e in entries:
        slug = str(e.get("id") or "").removeprefix("feat:")
        cites = _good_cites(e.get("cites"))
        if not features.SLUG_RE.match(slug) or not e.get("name"):
            rep["refused"].append(f"{slug or '?'}: needs a slug id and a name")
            continue
        if not cites:
            rep["refused"].append(f"{slug}: no cite")
            continue
        if e.get("kind") not in (None, *features.KINDS):
            rep["refused"].append(f"{slug}: kind is product or commons (got {e.get('kind')!r})")
            continue
        bad = []
        for kind in features.LINK_KINDS:
            for t in e.get(kind) or []:
                try:
                    tid = addresses.link_target(kind, str(t))
                except ValueError as err:
                    bad.append(str(err))
                    continue
                if kind == "requirements" and tid not in reqs:
                    bad.append(f"{tid}: no requirement record of this atlas has that id")
        if bad:
            rep["refused"].append(f"{slug}: " + "; ".join(bad[:3]))
            continue
        f = features.find(fdoc, slug)
        if f is None:
            f = features.new_feature(slug, e["name"], e.get("kind") or "product",
                                     (e.get("parent") or "").removeprefix("feat:") or None, prov="llm-unverified",
                                     purpose=e.get("purpose"), cites=cites)
            fdoc["features"].append(f)
            rep["applied"].append(f["id"])
        elif features.apply_draft(f, e.get("name"), e.get("purpose"), cites):
            if e.get("kind") in ("product", "commons"):
                f["kind"] = e["kind"]
            rep["applied"].append(f["id"])
        else:
            rep["kept"].append(f"{f['id']}: confirmed by the engineer, left as it is")
        for spot in e.get("elsewhere") or []:
            where = _elsewhere(spot)
            if where is None:
                rep["refused"].append(f"{f['id']}: elsewhere needs a target and a code cite")
                continue
            kept = [x for x in f.get("elsewhere") or [] if x["target"] != where["target"] or x["prov"] in groupfile.ENGINEER_PROV]
            if any(x["target"] == where["target"] for x in kept):
                continue
            f["elsewhere"] = kept + [where]
        for kind in ("modules", "dt", "requirements", "externals"):
            for t in e.get(kind) or []:
                have = {l["id"]: l for l in f.get(kind) or []}
                prefix = {"modules": "code:", "dt": "dt:", "requirements": "req:", "externals": "ext:"}[kind]
                tid = t if str(t).startswith(prefix) else prefix + str(t)
                if tid in have and have[tid]["prov"] in groupfile.ENGINEER_PROV:
                    continue
                features.link(f, kind, tid, prov="llm-unverified", basis="drafted by an LLM")
    for h in homes:
        gid = str(h.get("group") or "")
        board = gid.split(":")[1] if gid.count(":") == 2 else None
        g = groupfile.find(docs.get(board or ""), gid) if docs.get(board or "") else None
        if g is None:
            rep["refused"].append(f"{gid}: no such group")
            continue
        home = h.get("home")
        why = str(h.get("basis") or "").strip() or "drafted by an LLM"
        if home and features.find(fdoc, home) and (not g.get("home") or g["home"]["prov"] in groupfile.DRAFT_PROV):
            g["home"] = {"feature": features.find(fdoc, home)["id"], "prov": "llm-unverified", "basis": why}
            rep["homes"].append(g["id"])
        for s in h.get("serves") or []:
            f = features.find(fdoc, s)
            if f and all(x["feature"] != f["id"] or x["prov"] in groupfile.DRAFT_PROV for x in g.get("serves") or []):
                g["serves"] = [x for x in g.get("serves") or [] if x["feature"] != f["id"]]
                g["serves"].append({"feature": f["id"], "prov": "llm-unverified", "basis": why})
    features.save(ad, fdoc)
    for lab, d in docs.items():
        groupfile.save(ad, lab, d)
    rep["warnings"] = [w["text"] for w in features.warnings(fdoc)]
    return rep


def _elsewhere(spot: dict) -> dict | None:
    target = str(spot.get("target") or "").strip()
    cites = [{"t": "code", "root": str(c["root"]), "path": str(c["path"]),
              "line": c.get("line") if isinstance(c.get("line"), int) else None}
             for c in spot.get("cites") or [] if isinstance(c, dict) and c.get("t") == "code" and c.get("root") and c.get("path")]
    if not target or not cites:
        return None
    return {"target": target, "board": spot.get("board") or None, "commit": spot.get("commit") or None,
            "what": str(spot.get("what") or "").strip() or None, "cites": cites, "prov": "llm-unverified",
            "basis": str(spot.get("basis") or "").strip() or "drafted by an LLM"}


def cmd_ingest(args, which: str) -> int:
    ad = _ad(args)
    try:
        answer = json.loads(Path(args.file).read_text())
    except (OSError, ValueError) as e:
        print(f"{which} ingest: {e}", file=sys.stderr)
        return 2
    rep = ingest_groups(ad, answer) if which == "groups" else ingest_features(ad, answer)
    for k, v in rep.items():
        if v:
            print(f"{k}: {len(v)}" + ("" if k in ("applied", "homes") else "\n  " + "\n  ".join(v)))
    print("proposed items are drawn dashed and tagged proposed until `declare-group`/`declare-feature --confirm`")
    return 0 if not rep["refused"] else 1


def register(sub, groups) -> None:
    d = sub.add_parser("declare-group", help="confirm, rename, name, merge, split or move parts of a circuit group "
                       "(boards/<board>/groups.json, engineer-owned)")
    d.add_argument("board")
    d.add_argument("group", help="a group id (grp:<board>:<slug>), its slug, or an alias")
    d.add_argument("--confirm", action="store_true", help="make the group and its proposed members and ports engineer-confirmed")
    d.add_argument("--new", action="store_true", help="declare a new group with this slug")
    d.add_argument("--drop", action="store_true", help="remove the group (an emptied one, typically); its id is never reused")
    d.add_argument("--name")
    d.add_argument("--purpose")
    d.add_argument("--rename", metavar="SLUG", help="a new slug; the old id stays as an alias")
    d.add_argument("--merge", nargs="+", metavar="GROUP", help="merge these groups into this one")
    d.add_argument("--split", nargs="+", metavar="REF", help="move these parts into a new group (with --into)")
    d.add_argument("--into", metavar="SLUG")
    d.add_argument("--move", nargs="+", metavar="REF", help="move these parts into this group")
    d.add_argument("--home", metavar="FEATURE", help="the feature it is drawn in (`none` clears it)")
    d.add_argument("--serves", nargs="+", metavar="FEATURE")
    d.add_argument("--drop-serves", nargs="+", metavar="FEATURE", dest="drop_serves")
    d.add_argument("--cite", nargs="+", metavar="DOC:PAGE")
    d.add_argument("--atlas", help="atlas id for --move/--split checks (default: current)")
    d.set_defaults(func=cmd_declare_group)
    f = sub.add_parser("declare-feature", help="declare, confirm, rename or link a feature (features.json, engineer-owned)")
    f.add_argument("feature", help="a feature id (feat:<slug>), its slug, an alias or its name")
    f.add_argument("--confirm", action="store_true", help="make it and the links that name it engineer-confirmed")
    f.add_argument("--new", action="store_true")
    f.add_argument("--name")
    f.add_argument("--purpose")
    f.add_argument("--kind", choices=["product", "commons"])
    f.add_argument("--parent", help="a parent feature (one sub-level), or `none`")
    f.add_argument("--rename", metavar="SLUG")
    f.add_argument("--link", nargs="+", metavar="KIND=ID", help="modules=code:fw:app/x, dt=dt:label, requirements=req:R1, externals=ext:J1")
    f.add_argument("--unlink", nargs="+", metavar="KIND=ID")
    f.add_argument("--basis", metavar="TEXT", help="who says so and when, kept on every link this call makes and on --variant")
    f.add_argument("--feature-basis", nargs="+", metavar="TEXT", dest="feature_basis",
                   help="lines added to the feature's own basis: the engineer's words, or a reading that says it is one")
    f.add_argument("--cite", nargs="+", metavar="DOC:PAGE")
    f.add_argument("--product", help="the product's name (the map's root crumb)")
    f.add_argument("--variant", metavar="TEXT", help="the feature is fitted on some builds only, and on which (`none` clears it)")
    f.add_argument("--bench-only", dest="bench_only", action="store_true",
                   help="the feature is driven from the bench by design; needs --basis (who said it and where)")
    f.add_argument("--elsewhere", metavar="WHAT", help="the feature is implemented outside this firmware (a phone app, a second MCU); needs --basis")
    f.add_argument("--date", help="with --variant: the day it was said, YYYY-MM-DD (default: today)")
    f.set_defaults(func=cmd_declare_feature)
    g = common.verb_group(sub, groups, "groups", "circuit groups: the rule pass, the LLM naming worklist and its ingest")
    p = g.add_parser("rules", help="re-derive roles.json and the rule drafts in groups.json (join runs this too)")
    p.add_argument("--atlas")
    p.set_defaults(func=cmd_rules)
    p = g.add_parser("worklist", help="write groups-worklist.json/.md: the groups an LLM names in a session")
    p.add_argument("--board")
    p.add_argument("--all", action="store_true", help="include groups the engineer already confirmed")
    p.add_argument("--out", help="base path (default: <atlas dir>/groups-worklist)")
    p.add_argument("--atlas")
    p.set_defaults(func=lambda a: cmd_worklist(a, "groups"))
    p = g.add_parser("ingest", help="read an LLM's names and purposes, with cites, as proposed (llm-unverified) items")
    p.add_argument("file")
    p.set_defaults(func=lambda a: cmd_ingest(a, "groups"))
    h = common.verb_group(sub, groups, "features", "features: the LLM draft worklist and its ingest")
    p = h.add_parser("worklist", help="write features-worklist.json/.md: requirements, headings, modules and the chain")
    p.add_argument("--out")
    p.add_argument("--atlas")
    p.set_defaults(func=lambda a: cmd_worklist(a, "features"))
    p = h.add_parser("ingest", help="read an LLM's features and group homes, with cites, as proposed items")
    p.add_argument("file")
    p.set_defaults(func=lambda a: cmd_ingest(a, "features"))
