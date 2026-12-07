"""Hardware configurations: the engineer's files under `boards/`, the primary configuration of a target, and
`effective(ad, expr)`, the netlist and BOM of every board in one configuration.

A configuration is one revision and a set of reworks per board, plus one variant. The variant's operations apply
first, then each rework that is on in its record's order (`order`, then the id), whatever the expression's order.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from embarch_atlas import boardfiles, overlay
from embarch_atlas.common import read_json, write_json
from embarch_atlas.overlay import Expr, ExprError

VARIANTS = "variants.json"
CONFIGS = "configs.json"
UNITS = "units.json"
CACHE = "cache"


class ConfigError(ValueError):
    pass


def _doc(p: Path, default: dict) -> dict:
    return read_json(p) if p.is_file() else default


def reworks_doc(ad: Path, label: str) -> dict:
    return _doc(Path(ad) / "boards" / label / boardfiles.REWORKS, {"schema": 1, "board": label, "reworks": []})


def reworks(ad: Path, label: str | None = None) -> list[dict]:
    labels = [label] if label else boardfiles.labels(ad)
    return [r for lab in labels for r in reworks_doc(ad, lab).get("reworks") or []]


def rework(ad: Path, rid: str) -> dict | None:
    parts = rid.split(":")
    if len(parts) != 3:
        return None
    return next((r for r in reworks(ad, parts[1]) if r["id"] == rid), None)


def variants_doc(ad: Path) -> dict:
    return _doc(Path(ad) / "boards" / VARIANTS, {"schema": 1, "default": "var:standard", "variants": []})


def variant(ad: Path, vid: str | None) -> dict | None:
    if not vid:
        return None
    vid = vid if vid.startswith("var:") else f"var:{vid}"
    return next((v for v in variants_doc(ad).get("variants") or [] if v["id"] == vid), None)


def configs(ad: Path) -> list[dict]:
    return _doc(Path(ad) / "boards" / CONFIGS, {"schema": 1, "configs": []}).get("configs") or []


def units(ad: Path) -> list[dict]:
    return _doc(Path(ad) / "boards" / UNITS, {"schema": 1, "units": []}).get("units") or []


def default_variant(ad: Path) -> str | None:
    d = variants_doc(ad)
    return d.get("default") if d.get("variants") else None


def declared(ad: Path) -> bool:
    """True once the atlas declares anything beyond one bare revision per board."""
    if any(not boardfiles.is_flat(ad, lab) for lab in boardfiles.labels(ad)):
        return True
    return bool(reworks(ad) or variants_doc(ad).get("variants") or configs(ad) or units(ad))


def bare(ad: Path, labels: list[str] | None = None) -> Expr:
    labs = labels or boardfiles.labels(ad)
    return Expr(tuple(sorted((lab, boardfiles.latest(ad, lab) or boardfiles.DEFAULT_REV, ()) for lab in labs)), None)


def target_hardware(ad: Path, target: str | None) -> str | None:
    try:
        from embarch_atlas.build import load_toml
        cfg = load_toml(Path(ad))
    except (OSError, ValueError, ImportError):
        return None
    for t in cfg.get("targets") or []:
        if target is None or t.get("name") == target:
            return t.get("hardware")
    return None


def choices(ad: Path) -> list[str]:
    out = [c["id"] for c in configs(ad)]
    for lab in boardfiles.labels(ad):
        for rev in boardfiles.revisions(ad, lab):
            out.append(f"{lab}@{rev}")
            out += [f"{lab}@{rev}+{r['id'].split(':')[2]}" for r in reworks(ad, lab) if r.get("base") == rev]
    return out


def resolve(ad: Path, text: str | None, target: str | None = None) -> tuple[Expr, dict]:
    """A configuration id, a unit, an expression, or None for the target's primary -> (Expr, {id, name, why})."""
    if text in (None, "", overlay.DEFAULT_ID, "primary"):
        hw = target_hardware(ad, target)
        if hw:
            e, info = resolve(ad, hw, target)
            return e, {**info, "why": "primary"}
        if declared(ad) and len(choices(ad)) > 1:
            raise ConfigError(f"target {target or '?'} names no hardware configuration and this product has several: "
                              f"set [[targets]] hardware = one of {', '.join(choices(ad)[:12])}")
        return bare(ad), {"id": overlay.DEFAULT_ID, "name": None, "why": "primary"}
    if text.startswith("cfg:"):
        c = next((c for c in configs(ad) if c["id"] == text), None)
        if c is None:
            raise ConfigError(f"no named configuration {text} in boards/{CONFIGS}")
        e, _ = resolve(ad, c["expr"], target)
        return e, {"id": c["id"], "name": c.get("name"), "why": "named"}
    if text.startswith("unit:"):
        u = next((u for u in units(ad) if u["id"] == text or u.get("hardware_id") == text), None)
        if u is None:
            raise ConfigError(f"no unit {text} in boards/{UNITS}")
        e, _ = resolve(ad, u["config"], target)
        return e, {"id": u["id"], "name": u.get("name"), "why": "unit"}
    try:
        e = complete(ad, overlay.parse(text, default_variant(ad)))
    except ExprError as err:
        raise ConfigError(str(err)) from err
    named = next((c for c in configs(ad) if _same(ad, c["expr"], e)), None)
    return e, {"id": named["id"] if named else overlay.canon(e), "name": named.get("name") if named else None, "why": "asked"}


def complete(ad: Path, e: Expr) -> Expr:
    """An expression that leaves a board out takes that board at its latest revision, bare."""
    have = {lab for lab, _r, _w in e.boards}
    extra = [(lab, boardfiles.latest(ad, lab) or boardfiles.DEFAULT_REV, ()) for lab in boardfiles.labels(ad) if lab not in have]
    return Expr(tuple(sorted(list(e.boards) + extra)), e.variant) if extra else e


def _same(ad: Path, text: str, e: Expr) -> bool:
    try:
        return complete(ad, overlay.parse(text, default_variant(ad))) == e
    except ExprError:
        return False


def refusals(ad: Path, e: Expr) -> list[str]:
    out = []
    labs = set(boardfiles.labels(ad))
    for lab, rev, rws in e.boards:
        if lab not in labs:
            out.append(f"board {lab} has no netlist")
            continue
        if rev not in boardfiles.revisions(ad, lab):
            out.append(f"board {lab} has no revision {rev} (revisions: {', '.join(boardfiles.revisions(ad, lab))})")
        on = {f"rw:{lab}:{s}" for s in rws}
        for s in rws:
            r = rework(ad, f"rw:{lab}:{s}")
            if r is None:
                out.append(f"rw:{lab}:{s} is not in boards/{lab}/{boardfiles.REWORKS}")
                continue
            if r.get("base") != rev and (r.get("revisions") or {}).get(rev, {}).get("state") != "carried":
                out.append(f"{r['id']} is a rework of rev {r.get('base')}, not rev {rev}")
            for q in r.get("requires") or []:
                if q not in on:
                    out.append(f"{r['id']} requires {q}, which is off")
            for q in r.get("excludes") or []:
                if q in on:
                    out.append(f"{r['id']} excludes {q}, which is on")
            for q in r.get("supersedes") or []:
                if q in on:
                    out.append(f"{r['id']} supersedes {q}: switch one of them off")
    if e.variant and variant(ad, e.variant) is None:
        out.append(f"var:{e.variant} is not in boards/{VARIANTS}")
    return out


def preview(ad: Path, e: Expr) -> bool:
    return any((rework(ad, rid) or {}).get("status") == "proposed" for rid in e.reworks())


def ordered_reworks(ad: Path, label: str, slugs: tuple[str, ...]) -> list[dict]:
    rs = [rework(ad, f"rw:{label}:{s}") for s in slugs]
    return sorted((r for r in rs if r), key=lambda r: (r.get("order") or "", r["id"]))


def overlays_for(ad: Path, e: Expr, label: str) -> list[tuple[str, list[dict]]]:
    b = e.board(label)
    if b is None:
        return []
    out = []
    v = variant(ad, e.variant or default_variant(ad))
    if v:
        out.append((v["id"], ((v.get("boards") or {}).get(label) or {}).get("ops") or []))
    for kind in ("rework", "setting"):
        for r in ordered_reworks(ad, label, b[1]):
            if r.get("kind", "rework") == kind:
                out.append((r["id"], r["ops"]))
    return out


def base_board(ad: Path, label: str, rev: str) -> tuple[dict, list[dict]]:
    d = boardfiles.rev_dir(ad, label, rev)
    nl = read_json(d / "netlist.json")
    bom = read_json(d / "bom.json") if (d / "bom.json").is_file() else []
    return nl, bom


def effective(ad: Path, e: Expr) -> dict:
    bad = refusals(ad, e)
    if bad:
        raise ConfigError("; ".join(bad))
    boards, applied, skipped, warnings = {}, [], [], []
    for lab, rev, _rws in e.boards:
        nl, bom = base_board(ad, lab, rev)
        res = overlay.apply(nl, bom, overlays_for(ad, e, lab))
        if res["applied"] or res["skipped"]:
            res["netlist"]["effective"] = {"base": rev, "expr": overlay.canon(e)}
        boards[lab] = {"netlist": res["netlist"], "bom": res["bom"], "rev": rev}
        applied += [{"board": lab, **a} for a in res["applied"]]
        skipped += [{"board": lab, **s} for s in res["skipped"]]
        warnings += [{"board": lab, **w} for w in res["warnings"]]
    key = overlay.content_key(boards)
    for b in boards.values():
        if "effective" in b["netlist"]:
            b["netlist"]["effective"]["key"] = key
    return {"expr": overlay.canon(e), "key": key, "boards": boards, "applied": applied, "skipped": skipped,
            "warnings": warnings, "preview": preview(ad, e)}


def materialise(ad: Path, eff: dict) -> Path:
    out = Path(ad) / CACHE / "effective" / eff["key"][:12]
    for lab, b in eff["boards"].items():
        write_json(out / lab / "netlist.json", b["netlist"])
        write_json(out / lab / "bom.json", b["bom"])
        write_json(out / lab / "applied.json", {"expr": eff["expr"], "key": eff["key"],
                                                "applied": [a for a in eff["applied"] if a["board"] == lab],
                                                "skipped": [s for s in eff["skipped"] if s["board"] == lab],
                                                "warnings": [w for w in eff["warnings"] if w["board"] == lab]})
    return out


def base(e: Expr) -> Expr | None:
    b = e.base()
    return None if b == e else b


def touched(ad: Path, rid: str) -> dict:
    r = rework(ad, rid) or {}
    adds, removes, changes, nets = [], [], [], set()
    lab = rid.split(":")[1] if rid.count(":") == 2 else ""
    for op in r.get("ops") or []:
        k = op["op"]
        if k == "fit":
            adds.append(f"hw:{lab}:{op['ref']}")
            nets.update((op.get("new") or {}).get("pins", {}).values())
        elif k == "dnp":
            removes.append(f"hw:{lab}:{op['ref']}")
        elif k in ("swap", "value"):
            changes.append(f"hw:{lab}:{op['ref']}")
        elif k == "cut":
            nets.add(op["net"])
            changes += [f"hw:{lab}:{p.rsplit('-', 1)[0]}" for p in op["isolate"]]
        elif k == "wire":
            for j in op["join"]:
                if "-" in j:
                    changes.append(f"hw:{lab}:{j.rsplit('-', 1)[0]}")
                else:
                    nets.add(j)
    return {"id": rid, "title": r.get("name"), "adds": sorted(set(adds)), "removes": sorted(set(removes)),
            "changes": sorted(set(changes)), "nets": sorted(f"net:{lab}:{n}" for n in nets), "cite": (r.get("cites") or [None])[0]}


def touched_addresses(ad: Path, rid: str) -> set[str]:
    t = touched(ad, rid)
    return set(t["adds"]) | set(t["removes"]) | set(t["changes"]) | set(t["nets"])


def matches(when: dict | None, e: Expr, ad: Path | None = None) -> bool:
    if not when:
        return True
    on = set(e.reworks())
    if any(r not in on for r in when.get("requires") or []):
        return False
    if any(r in on for r in when.get("excludes") or []):
        return False
    revs = when.get("revisions") or []
    if revs and not any(f"rev:{lab}:{rev}" in revs or rev in revs for lab, rev, _ in e.boards):
        return False
    vs = when.get("variants") or []
    if vs:
        v = f"var:{e.variant}" if e.variant else (default_variant(ad) if ad else None)
        if v not in vs:
            return False
    return True


def rework_status(ad: Path, r: dict) -> tuple[str, list[dict]]:
    """A confirmed rework's status recomputed from its fingerprint against its base revision."""
    if r.get("status") == "proposed" or not r.get("fp"):
        return r.get("status") or "proposed", []
    lab = r["id"].split(":")[1]
    try:
        nl, _bom = base_board(ad, lab, r["base"])
    except (OSError, boardfiles.RevisionError):
        return "confirmed-base-changed", [{"target": f"rev:{lab}:{r.get('base')}", "field": "present", "was": True, "now": False}]
    ch = overlay.fp_changes(r["fp"], overlay.fingerprint(nl, r["ops"]))
    return ("confirmed-base-changed" if ch else "confirmed"), ch


def hardware_record(ad: Path, e: Expr, eff: dict | None = None) -> dict:
    boards = {}
    for lab, rev, rws in e.boards:
        rec = boardfiles.revision_record(ad, lab, rev)
        boards[lab] = {"rev": rev, "base_sha256": rec["base_sha256"],
                       "overlays": [{"id": r["id"], "fp": _fp_digest(r)} for r in ordered_reworks(ad, lab, rws)]}
    return {"expr": overlay.canon(e), "key": (eff or {}).get("key"), "boards": boards,
            "variant": f"var:{e.variant}" if e.variant else default_variant(ad)}


def _fp_digest(r: dict) -> str:
    return hashlib.sha256(json.dumps(r.get("fp") or {}, sort_keys=True).encode()).hexdigest()[:16]
