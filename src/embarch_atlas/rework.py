"""The rework, variant and configuration verbs: `rework ingest`, `rework draft`, `declare-rework`, `declare-variant`,
`declare-config`. Drafts come from an LLM agent's answer file or from a netlist difference; only the engineer confirms.
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

import jsonschema

from embarch_atlas import boardfiles, hw, overlay, rules
from embarch_atlas.common import atlas_dir, read_json, write_json
from embarch_atlas.smartpdf import natural_key, split_pin_id

SCHEMA_FILE = Path(__file__).resolve().parents[2] / "schemas" / "hardware.schema.json"
DRAFT_PROV = ("llm-unverified", "deterministic")


class ReworkError(ValueError):
    pass


def today() -> str:
    return datetime.date.today().isoformat()


def _validator(defn: str) -> jsonschema.Draft202012Validator:
    s = read_json(SCHEMA_FILE)
    return jsonschema.Draft202012Validator({**s["$defs"][defn], "$defs": s["$defs"]})


def schema_errors(doc: dict, defn: str) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message[:200]}" for e in _validator(defn).iter_errors(doc)]


def write_reworks(ad: Path, label: str, rws: list[dict]) -> None:
    doc = {"schema": 1, "board": label, "reworks": sorted(rws, key=lambda r: (r.get("order") or "", r["id"]))}
    bad = schema_errors(doc, "reworks")
    if bad:
        raise ReworkError("; ".join(bad))
    write_json(Path(ad) / "boards" / label / boardfiles.REWORKS, doc)


def claim_refusals(claims: list[str]) -> list[str]:
    out = []
    for k in claims or []:
        rid = k.split("|")[0]
        try:
            r = rules.require(rid)
        except KeyError:
            out.append(f"claim {k}: no rule {rid}")
            continue
        if not r.get("waivable", True):
            out.append(f"claim {k}: rule {rid} cannot be waived, so no rework can claim it")
    return out


def op_refusals(ad: Path, label: str, rev: str, ops: list[dict]) -> list[tuple[int, str]]:
    """Each operation's `expect` checked on the base revision after the rework's earlier operations."""
    nl, bom = hw.base_board(ad, label, rev)
    res = overlay.apply(nl, bom, [("draft", ops)])
    return [(s["op"], s["why"]) for s in res["skipped"]]


def fill_draft(r: dict, label: str, prov: str) -> dict:
    d = {"kind": "rework", "status": "proposed", "prov": prov, "order": today(),
         "origin": {"by": "rule" if prov == "deterministic" else "llm", "drafted": today(), "confirmed": None},
         "cites": [], "issues": [], "claims": [], "requires": [], "excludes": [], "supersedes": [], **r}
    d["status"], d["prov"] = "proposed", d["prov"] if d["prov"] in DRAFT_PROV else prov
    d.pop("fp", None)
    if not d.get("id", "").startswith(("rw:", "set:")):
        d["id"] = f"rw:{label}:{d.get('id') or 'draft'}"
    return d


def ingest(ad: Path, path: Path, prov: str = "llm-unverified") -> tuple[list[str], list[str]]:
    """Validate an answer file of drafted reworks and write the ones that resolve. -> (written ids, refusals)."""
    doc = read_json(path)
    label = doc.get("board")
    if label not in boardfiles.labels(ad):
        raise ReworkError(f"{path}: board {label!r} has no netlist")
    have = {r["id"]: r for r in hw.reworks(ad, label)}
    written, refused = [], []
    for raw in doc.get("reworks") or []:
        r = fill_draft(raw, label, prov)
        bad = schema_errors({"schema": 1, "board": label, "reworks": [r]}, "reworks")
        if bad:
            refused.append(f"{r['id']}: {'; '.join(bad)}")
            continue
        if r.get("base") not in boardfiles.revisions(ad, label):
            refused.append(f"{r['id']}: board {label} has no revision {r.get('base')!r}")
            continue
        old = have.get(r["id"])
        if old and old.get("status") != "proposed":
            refused.append(f"{r['id']}: already {old['status']} by the engineer; a draft never overwrites it")
            continue
        bad_ops = op_refusals(ad, label, r["base"], r["ops"])
        for i, why in bad_ops:
            refused.append(f"{r['id']} op {i} ({r['ops'][i]['op']}): {why}")
        kept = [op for i, op in enumerate(r["ops"]) if i not in {j for j, _ in bad_ops}]
        bad_claims = claim_refusals(r.get("claims") or [])
        refused += [f"{r['id']}: {c}" for c in bad_claims]
        r["claims"] = [k for k in r.get("claims") or [] if not any(c.startswith(f"claim {k}:") for c in bad_claims)]
        if not kept:
            refused.append(f"{r['id']}: no operation resolves; nothing written")
            continue
        r["ops"] = kept
        have[r["id"]] = r
        written.append(r["id"])
    write_reworks(ad, label, list(have.values()))
    return written, refused


def _label_of(rid: str) -> str:
    parts = rid.split(":")
    if len(parts) != 3 or parts[0] not in ("rw", "set"):
        raise ReworkError(f"{rid}: a rework id is rw:<board>:<slug>")
    return parts[1]


def _find(ad: Path, rid: str) -> tuple[str, list[dict], dict]:
    label = _label_of(rid)
    rws = hw.reworks(ad, label)
    r = next((x for x in rws if x["id"] == rid), None)
    if r is None:
        raise ReworkError(f"no rework {rid} in boards/{label}/{boardfiles.REWORKS}")
    return label, rws, r


def units_carrying(ad: Path, rid: str) -> list[str]:
    out = []
    slug = rid.split(":")[2]
    for u in hw.units(ad):
        try:
            e, _ = hw.resolve(ad, u["config"])
        except hw.ConfigError:
            continue
        if rid in e.reworks() or slug in (e.board(rid.split(":")[1]) or ("", ()))[1]:
            out.append(u["id"])
    return out


def stale_items(ad: Path, label: str, r: dict) -> list[str]:
    from embarch_atlas import groupfile
    parts, nets = overlay.touched_targets(r["ops"])
    out = []
    try:
        gdoc = groupfile.load(ad, label)
    except (OSError, ValueError):
        gdoc = {}
    for g in gdoc.get("groups") or []:
        text = " ".join(str(g.get(k) or "") for k in ("purpose", "name"))
        hit = [p for p in parts if any(t == p for t in text.replace(",", " ").replace(".", " ").split())]
        if hit and g.get("status") in ("confirmed", "confirmed-members-changed"):
            out.append(f"{g['id']}: its confirmed purpose names {', '.join(hit)}")
    return out


def card(ad: Path, rid: str, with_on: dict | None = None) -> str:
    label, _rws, r = _find(ad, rid)
    src = ", ".join(c.get("doc", "") for c in r.get("cites") or []) or "none"
    L = [f"{rid}  {r['name']}      base: {label} rev {r.get('base')}      source: {src}      {r.get('status')} ({r.get('prov')})"]
    for op in r["ops"]:
        L.append(f"  {overlay.describe(op)}")
    if with_on:
        L.append(f"with it on:   fixes  {', '.join(with_on.get('fixes') or []) or 'nothing'}")
        L.append(f"              introduces {', '.join(with_on.get('introduces') or []) or 'nothing'}")
    else:
        L.append("with it on:   not computed yet: `embarch-atlas join` computes each rework switched on and off")
    for k in r.get("claims") or []:
        L.append(f"  claims {k}: silences, not checked")
    st = stale_items(ad, label, r)
    L.append(f"makes stale:  {len(st)} item(s)")
    L += [f"  {s}" for s in st]
    L.append(f"units that carry it:  {', '.join(units_carrying(ad, rid)) or 'none declared'}")
    if r.get("status") == "proposed":
        L.append(f"confirm: embarch-atlas declare-rework {rid} --confirm --basis \"<who, where>\"")
    return "\n".join(L)


def confirm(ad: Path, rid: str, basis: str, date: str | None = None) -> dict:
    if not (basis or "").strip():
        raise ReworkError("--confirm needs --basis: who confirmed it and where")
    label, rws, r = _find(ad, rid)
    bad = op_refusals(ad, label, r["base"], r["ops"])
    if bad:
        raise ReworkError("; ".join(f"op {i}: {w}" for i, w in bad))
    bad_claims = claim_refusals(r.get("claims") or [])
    if bad_claims:
        raise ReworkError("; ".join(bad_claims))
    nl, _bom = hw.base_board(ad, label, r["base"])
    r.update({"status": "confirmed", "prov": "engineer-confirmed", "basis": basis.strip(), "fp": overlay.fingerprint(nl, r["ops"])})
    r.setdefault("origin", {"by": "engineer", "drafted": date or today(), "confirmed": None})
    r["origin"]["confirmed"] = date or today()
    r.setdefault("revisions", {})[r["base"]] = {"state": "applies"}
    r.pop("changed", None)
    write_reworks(ad, label, rws)
    return r


def drop(ad: Path, rid: str) -> None:
    label, rws, r = _find(ad, rid)
    if r.get("status") != "proposed":
        raise ReworkError(f"{rid} is {r['status']}: --edit returns it to proposed first, then --drop")
    write_reworks(ad, label, [x for x in rws if x["id"] != rid])


def edit(ad: Path, rid: str) -> None:
    label, rws, r = _find(ad, rid)
    r["status"], r["prov"] = "proposed", "engineer-declared"
    r.pop("fp", None)
    write_reworks(ad, label, rws)


def _net_in(a_nl: dict, b_nl: dict, b_net: str | None, exclude: set[str]) -> str | None:
    if not b_net:
        return None
    if b_net in (a_nl.get("nets") or {}):
        return b_net
    pins = set((b_nl.get("nets") or {}).get(b_net, {}).get("pins") or []) - exclude
    best, n = None, 0
    for name, N in (a_nl.get("nets") or {}).items():
        k = len(pins & set(N.get("pins") or []))
        if k > n:
            best, n = name, k
    return best


def diff_ops(a_nl: dict, b_nl: dict) -> list[tuple[str, dict]]:
    """(the part an operation touches, the operation) for each difference that turns netlist A into B."""
    from embarch_atlas import boarddiff
    d = boarddiff.diff_netlists(a_nl, b_nl)
    ac, bc = a_nl.get("components") or {}, b_nl.get("components") or {}
    ops: list[tuple[str, dict]] = []
    for ref in d["parts_pdf_only"]:
        if not ac[ref].get("dni"):
            ops.append((ref, {"op": "dnp", "ref": ref, "expect": {"dni": False}}))
    moves, net_for = pin_moves(a_nl, b_nl)
    fits = []
    for ref in d["parts_cad_only"]:
        c = bc[ref]
        if c.get("dni"):
            continue
        mine = {f"{ref}-{p}" for p in c.get("pins") or {}}
        pins = {p: net_for.get((P or {}).get("net")) or _net_in(a_nl, b_nl, (P or {}).get("net"), mine)
                for p, P in (c.get("pins") or {}).items()}
        pins = {p: n for p, n in pins.items() if n}
        if pins:
            fits.append((ref, {"op": "fit", "ref": ref, "new": {"mpn": c.get("mpn"), "value": c.get("value"), "pins": pins}, "expect": {}}))
    for ref in sorted(set(ac) & set(bc), key=natural_key):
        a, b = ac[ref], bc[ref]
        if bool(a.get("dni")) != bool(b.get("dni")):
            ops.append((ref, {"op": "dnp" if b.get("dni") else "fit", "ref": ref, "expect": {"dni": bool(a.get("dni"))}}))
    changed: dict[str, dict] = {}
    for c in d["parts_changed"]:
        changed.setdefault(c["ref"], {})[c["field"]] = (c["pdf"], c["cad"])
    for ref, f in sorted(changed.items(), key=lambda kv: natural_key(kv[0])):
        if "value" in f:
            op = {"op": "value", "ref": ref, "value": f["value"][1], "expect": {"value": f["value"][0]}}
            if "mpn" in f:
                op["mpn"], op["expect"]["mpn"] = f["mpn"][1], f["mpn"][0]
        else:
            op = {"op": "swap", "ref": ref, "mpn": f["mpn"][1], "expect": {"mpn": f["mpn"][0]}}
        ops.append((ref, op))
    return ops + moves + fits


def _groups(nl: dict, common: set[str]) -> dict[str, frozenset[str]]:
    by_net: dict[str, set[str]] = {}
    for r, c in (nl.get("components") or {}).items():
        for p, P in (c.get("pins") or {}).items():
            pid, n = f"{r}-{p}", (P or {}).get("net")
            if pid in common and n:
                by_net.setdefault(n, set()).add(pid)
    return {pid: frozenset(v) for v in by_net.values() for pid in v}


def pin_moves(a_nl: dict, b_nl: dict) -> list[tuple[str, dict]]:
    """Cuts and wires that turn A's connectivity into B's on the pins both hold. Each net of A is matched to the net of B
    it shares most pins with; a pin whose B net is not its A net's match moved. Nets are compared as pin sets, so an
    auto-named net that only changed its name is no operation."""
    ac, bc = a_nl.get("components") or {}, b_nl.get("components") or {}
    shared = set(ac) & set(bc)
    common = {f"{r}-{p}" for r in shared for p in (ac[r].get("pins") or {})} | \
             {f"{r}-{p}" for r in shared for p in (bc[r].get("pins") or {})}
    ga, gb = _groups(a_nl, common), _groups(b_nl, common)
    match = {}
    for g in set(ga.values()):
        cands = {gb[q] for q in g if q in gb}
        match[g] = max(cands, key=lambda h: (len(g & h), sorted(h)), default=None)
    owner = {}
    for g, h in match.items():
        if h is not None and (h not in owner or len(g & h) > len(owner[h] & h)):
            owner[h] = g
    moved = sorted((p for p in common if gb.get(p) != (match.get(ga[p]) if p in ga else None)), key=natural_key)
    ops: list[tuple[str, dict]] = []
    net_for: dict[str, str] = {}
    for h, g in owner.items():
        anchor = next((q for q in sorted(g, key=natural_key) if q not in moved or q in h), None)
        b_net = overlay.pin_net(b_nl, next(iter(sorted(h))))[1]
        if anchor and b_net:
            net_for[b_net] = overlay.pin_net(a_nl, anchor)[1]
    for p in moved:
        if p in ga and len(ga[p]) > 1:
            a_net = overlay.pin_net(a_nl, p)[1]
            ops.append((split_pin_id(p, ac)[0], {"op": "cut", "net": a_net, "isolate": [p], "expect": {"net": a_net, "pins": [p]}}))
    done: set[str] = set()
    for p in moved:
        h = gb.get(p)
        if h is None or p in done:
            continue
        g = owner.get(h)
        if g is not None:
            anchor = next(q for q in sorted(g, key=natural_key) if q not in moved or q in h)
            ops.append((split_pin_id(p, ac)[0], {"op": "wire", "join": [p, overlay.pin_net(a_nl, anchor)[1]], "expect": {}}))
            done.add(p)
        else:
            grp = sorted((h & set(moved)) - done, key=natural_key)
            done |= set(grp)
            b_net = overlay.pin_net(b_nl, p)[1]
            name = b_net if b_net not in (a_nl.get("nets") or {}) else f"{b_net}_B"
            net_for[b_net] = name
            ops.append((split_pin_id(p, ac)[0], {"op": "wire", "join": grp if len(grp) > 1 else grp * 2, "as": name, "expect": {}}))
    return ops, net_for


def draft_from_netlists(ad: Path, label: str, base_rev: str, a_nl: dict, b_nl: dict, source: str) -> list[dict]:
    from embarch_atlas import groupfile
    try:
        groups = groupfile.load(ad, label).get("groups") or []
    except (OSError, ValueError):
        groups = []
    home = {}
    for g in groups:
        for m in g.get("members") or []:
            ref = m.get("ref") if isinstance(m, dict) else str(m).rsplit(":", 1)[-1]
            if ref:
                home.setdefault(ref, g)
    by_group: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    for ref, op in diff_ops(a_nl, b_nl):
        g = home.get(ref)
        gid = g["id"].split(":")[-1] if g else f"{ref.lower()}"
        names[gid] = (g.get("name") if g else None) or f"{ref} as drawn in {source}"
        by_group.setdefault(gid, []).append(op)
    out = []
    for gid, ops in sorted(by_group.items()):
        slug = "".join(ch if ch.isalnum() else "-" for ch in gid.lower()).strip("-") or "draft"
        out.append({"id": f"rw:{label}:{slug}", "kind": "rework", "name": names[gid], "base": base_rev, "order": today(),
                    "status": "proposed", "prov": "deterministic", "origin": {"by": "rule", "drafted": today(), "confirmed": None},
                    "cites": [{"doc": source}], "issues": [], "ops": ops, "claims": [], "requires": [], "excludes": [], "supersedes": []})
    return out


def second_pdf_question(label: str, base_rev: str, title_block_rev: str | None, n_values: int, n_pins: int) -> str:
    rec = 2 if title_block_rev and title_block_rev != base_rev else 1
    opts = [f"A rework of rev {base_rev} boards (same PCB, changed by hand). The differences become a proposed rework.",
            f"A new revision (a new PCB). It becomes rev {title_block_rev if title_block_rev and title_block_rev != base_rev else '<next>'}.",
            "A variant (same PCB, populated differently). The differences become a proposed variant."]
    L = [f"A second schematic for board `{label}` differs from rev {base_rev} by {n_values} value(s) and {n_pins} moved pin(s). What is it?"]
    for i, o in enumerate(opts, 1):
        L.append(f"{i}. {o}{' (recommended, from the title block)' if i == rec else ''}")
    return "\n".join(L)


def declare_variant(ad: Path, slug: str, name: str, board_ops: dict[str, list[dict]], basis: str | None, default: bool = False) -> dict:
    doc = hw.variants_doc(ad)
    vid = f"var:{slug}"
    v = {"id": vid, "name": name, "status": "confirmed", "prov": "engineer-declared", "source": "declared",
         "boards": {lab: {"ops": ops} for lab, ops in sorted(board_ops.items())}}
    for lab, ops in board_ops.items():
        if lab not in boardfiles.labels(ad):
            raise ReworkError(f"board {lab} has no netlist")
        bad = op_refusals(ad, lab, boardfiles.latest(ad, lab), ops)
        if bad:
            raise ReworkError("; ".join(f"{lab} op {i}: {w}" for i, w in bad))
    doc["variants"] = [x for x in doc.get("variants") or [] if x["id"] != vid] + [v]
    if default or not doc.get("default") or len(doc["variants"]) == 1:
        doc["default"] = vid if default or len(doc["variants"]) == 1 else doc["default"]
    bad = schema_errors(doc, "variants")
    if bad:
        raise ReworkError("; ".join(bad))
    write_json(Path(ad) / "boards" / hw.VARIANTS, doc)
    return v


def declare_config(ad: Path, slug: str, expr: str, name: str, basis: str | None) -> dict:
    e, _ = hw.resolve(ad, expr)
    bad = hw.refusals(ad, e)
    if bad:
        raise ReworkError("; ".join(bad))
    if any((hw.rework(ad, r) or {}).get("status") == "proposed" for r in e.reworks()):
        raise ReworkError(f"{expr} holds a proposed rework: a named configuration lists confirmed reworks only")
    doc = {"schema": 1, "configs": [c for c in hw.configs(ad) if c["id"] != f"cfg:{slug}"]}
    c = {"id": f"cfg:{slug}", "name": name, "expr": overlay.canon(e), "prov": "engineer-declared", "basis": basis}
    doc["configs"].append(c)
    bad = schema_errors(doc, "configs")
    if bad:
        raise ReworkError("; ".join(bad))
    write_json(Path(ad) / "boards" / hw.CONFIGS, doc)
    return c


def cmd_rework(args) -> int:
    ad = atlas_dir(args.atlas_dir)
    try:
        if args.action == "ingest":
            written, refused = ingest(ad, Path(args.file))
            for r in refused:
                print(f"refused: {r}")
            print(f"{len(written)} rework draft(s) written: {', '.join(written) or 'none'}")
            return 0 if written or not refused else 2
        if args.action == "card":
            print(card(ad, args.file))
            return 0
        if args.action == "draft":
            label = args.board
            if args.from_diff:
                a, b = args.from_diff
                a_nl, _ = hw.base_board(ad, label, a)
                b_nl, _ = hw.base_board(ad, label, b)
                base_rev, src = a, f"rev:{label}:{b}"
            elif args.from_pdf:
                from embarch_atlas import smartpdf
                base_rev = args.rev or boardfiles.latest(ad, label)
                a_nl, _ = hw.base_board(ad, label, base_rev)
                b_nl, _bom, _geo = smartpdf.parse_all(Path(args.from_pdf), label, Path(args.from_pdf).name, False)
                src = Path(args.from_pdf).name
                from embarch_atlas import boarddiff
                d = boarddiff.diff_netlists(a_nl, b_nl)
                print(second_pdf_question(label, base_rev, args.title_block_rev, len(d["parts_changed"]),
                                          len({o["isolate"][0] for _r, o in pin_moves(a_nl, b_nl)[0] if o["op"] == "cut"})))
            else:
                print("rework draft: give --from-diff A B or --from-pdf FILE", file=sys.stderr)
                return 2
            drafts = draft_from_netlists(ad, label, base_rev, a_nl, b_nl, src)
            out = {"schema": 1, "board": label, "reworks": drafts}
            if args.out:
                write_json(Path(args.out), out)
                print(f"{len(drafts)} draft(s) -> {args.out}; review, then `embarch-atlas rework ingest {args.out}`")
            else:
                print(json.dumps(out, indent=1))
            return 0
    except (ReworkError, hw.ConfigError, boardfiles.RevisionError, FileNotFoundError) as e:
        print(f"rework: {e}", file=sys.stderr)
        return 2
    return 2


def cmd_declare_rework(args) -> int:
    ad = atlas_dir(args.atlas_dir)
    try:
        if args.confirm:
            print(card(ad, args.id))
            confirm(ad, args.id, args.basis or "", args.date)
            print(f"{args.id}: confirmed")
        elif args.drop:
            drop(ad, args.id)
            print(f"{args.id}: dropped")
        elif args.edit:
            edit(ad, args.id)
            print(f"{args.id}: back to proposed")
        elif args.carry:
            from embarch_atlas import absorb
            r = absorb.carry(ad, args.id, args.to)
            print(f"{args.id}: carried to rev {args.to} as {r['id']}")
        else:
            print(card(ad, args.id))
        return 0
    except (ReworkError, hw.ConfigError, boardfiles.RevisionError) as e:
        print(f"declare-rework: {e}", file=sys.stderr)
        return 2


def cmd_declare_variant(args) -> int:
    ad = atlas_dir(args.atlas_dir)
    ops: dict[str, list[dict]] = {}
    for item in args.dnp or []:
        lab, _, ref = item.partition(":")
        ops.setdefault(lab, []).append({"op": "dnp", "ref": ref, "expect": {"dni": False}})
    for item in args.fit or []:
        lab, _, ref = item.partition(":")
        ops.setdefault(lab, []).append({"op": "fit", "ref": ref, "expect": {"dni": True}})
    try:
        v = declare_variant(ad, args.slug, args.name or args.slug, ops, args.basis, args.default)
    except (ReworkError, hw.ConfigError) as e:
        print(f"declare-variant: {e}", file=sys.stderr)
        return 2
    print(f"{v['id']}: {sum(len(b['ops']) for b in v['boards'].values())} operation(s)")
    return 0


def cmd_declare_config(args) -> int:
    ad = atlas_dir(args.atlas_dir)
    try:
        c = declare_config(ad, args.slug, args.expr, args.name or args.slug, args.basis)
    except (ReworkError, hw.ConfigError) as e:
        print(f"declare-config: {e}", file=sys.stderr)
        return 2
    print(f"{c['id']} = {c['expr']}")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("rework", help="ingest drafted reworks, draft them from a netlist difference, print a rework's card")
    p.add_argument("action", choices=["ingest", "draft", "card"])
    p.add_argument("file", nargs="?", help="ingest: the answer file; card: the rework id")
    p.add_argument("--board")
    p.add_argument("--from-diff", nargs=2, metavar=("A", "B"))
    p.add_argument("--from-pdf", metavar="FILE")
    p.add_argument("--rev", help="--from-pdf: the revision the PDF is compared with (default: the latest)")
    p.add_argument("--title-block-rev", help="--from-pdf: the revision letter in the PDF's title block")
    p.add_argument("--out", help="draft: write the answer file here instead of printing it")
    p.set_defaults(func=cmd_rework)
    d = sub.add_parser("declare-rework", help="confirm, drop, edit or carry a rework; with no flag, print its card")
    d.add_argument("id")
    d.add_argument("--confirm", action="store_true")
    d.add_argument("--drop", action="store_true")
    d.add_argument("--edit", action="store_true")
    d.add_argument("--carry", action="store_true")
    d.add_argument("--to", help="--carry: the later revision")
    d.add_argument("--basis")
    d.add_argument("--date")
    d.set_defaults(func=cmd_declare_rework)
    v = sub.add_parser("declare-variant", help="a product-wide assembly variant: parts not fitted or fitted")
    v.add_argument("slug")
    v.add_argument("--name")
    v.add_argument("--dnp", nargs="+", metavar="BOARD:REF")
    v.add_argument("--fit", nargs="+", metavar="BOARD:REF")
    v.add_argument("--default", action="store_true")
    v.add_argument("--basis")
    v.set_defaults(func=cmd_declare_variant)
    c = sub.add_parser("declare-config", help="name a hardware configuration expression")
    c.add_argument("slug")
    c.add_argument("--expr", required=True)
    c.add_argument("--name")
    c.add_argument("--basis")
    c.set_defaults(func=cmd_declare_config)
