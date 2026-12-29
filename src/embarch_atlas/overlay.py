"""Netlist overlays: the six operations and `note`, their `expect`, the configuration expression and the content key.

Pure functions over `netlist.json` and `bom.json` shapes. An operation whose `expect` does not hold is skipped and
reported, never applied on a guess. Everything an operation changes carries `by`, the overlay's id.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass

from embarch_atlas.smartpdf import is_auto_net, natural_key, split_pin_id

OPS = ("cut", "wire", "fit", "dnp", "swap", "value", "note")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
LABEL_RE = re.compile(r"^[A-Za-z0-9_]+$")
REV_RE = re.compile(r"^[A-Z0-9][A-Za-z0-9.]*$")
DEFAULT_ID = "default"


class ExprError(ValueError):
    pass


@dataclass(frozen=True)
class Expr:
    boards: tuple[tuple[str, str, tuple[str, ...]], ...]
    variant: str | None = None

    def board(self, label: str) -> tuple[str, tuple[str, ...]] | None:
        for lab, rev, rws in self.boards:
            if lab == label:
                return rev, rws
        return None

    def reworks(self) -> list[str]:
        return [f"rw:{lab}:{s}" for lab, _rev, rws in self.boards for s in rws]

    def base(self) -> "Expr":
        return Expr(tuple((lab, rev, ()) for lab, rev, _ in self.boards), self.variant)

    def with_reworks(self, label: str, slugs: list[str]) -> "Expr":
        return Expr(tuple((lab, rev, tuple(sorted(set(slugs))) if lab == label else rws) for lab, rev, rws in self.boards),
                    self.variant)

    def with_variant(self, variant: str | None) -> "Expr":
        return Expr(self.boards, variant)

    def with_rev(self, label: str, rev: str) -> "Expr":
        return Expr(tuple((lab, rev if lab == label else r, () if lab == label else rws) for lab, r, rws in self.boards),
                    self.variant)

    def __str__(self) -> str:
        return canon(self)


def parse(text: str, default_variant: str | None = None) -> Expr:
    t = (text or "").strip()
    if not t:
        raise ExprError("an empty configuration expression")
    body, _, var = t.partition("/")
    if var and not SLUG_RE.match(var):
        raise ExprError(f"variant {var!r} is not a slug ([a-z0-9][a-z0-9-]*)")
    boards = []
    for part in body.split(","):
        head, *rws = part.split("+")
        lab, at, rev = head.partition("@")
        if not at or not LABEL_RE.match(lab) or not REV_RE.match(rev):
            raise ExprError(f"{part!r} is not <board>@<rev>[+<rework>...]")
        for s in rws:
            if not SLUG_RE.match(s):
                raise ExprError(f"rework {s!r} in {part!r} is not a slug")
        boards.append((lab, rev, tuple(sorted(set(rws)))))
    labels = [b[0] for b in boards]
    if len(set(labels)) != len(labels):
        raise ExprError(f"{t!r} names a board twice")
    variant = var or None
    if variant and default_variant and f"var:{variant}" == default_variant:
        variant = None
    return Expr(tuple(sorted(boards)), variant)


def canon(e: Expr) -> str:
    s = ",".join(f"{lab}@{rev}" + "".join(f"+{r}" for r in rws) for lab, rev, rws in e.boards)
    return s + (f"/{e.variant}" if e.variant else "")


def norm_value(v) -> str:
    return "".join(str(v or "").split()).lower().replace("ω", "").replace("ohm", "")


def pin_net(nl: dict, pid: str) -> tuple[bool, str | None]:
    comps = nl.get("components") or {}
    ref, pin = split_pin_id(pid, comps)
    c = comps.get(ref)
    if not c:
        return False, None
    return True, ((c.get("pins") or {}).get(pin) or {}).get("net")


def net_named(nl: dict, name: str) -> str | None:
    nets = nl.get("nets") or {}
    if name in nets:
        return name
    for n, N in nets.items():
        if name in (N.get("aliases") or []):
            return n
    return None


def expect_fails(nl: dict, bom: list[dict], op: dict) -> str | None:
    comps = nl.get("components") or {}
    kind = op["op"]
    exp = op.get("expect") or {}
    if kind == "note":
        return None
    if kind == "cut":
        net = net_named(nl, op["net"])
        if net is None:
            return f"net {op['net']} is not on the board"
        for pid in op["isolate"]:
            ok, n = pin_net(nl, pid)
            if not ok:
                return f"pin {pid} is not on the board"
            if n != net:
                return f"pin {pid} is on {n or 'no net'}, not {op['net']}"
        for pid in exp.get("pins") or []:
            ok, n = pin_net(nl, pid)
            if not ok or n != net:
                return f"expected {pid} on {op['net']}"
        return None
    if kind == "wire":
        for j in op["join"]:
            ok, _n = pin_net(nl, j)
            if not ok and net_named(nl, j) is None:
                return f"{j} is neither a pin nor a net of the board"
        for k, want in exp.items():
            ok, n = pin_net(nl, k)
            if ok and n != (net_named(nl, want) if want else None):
                return f"pin {k} is on {n or 'no net'}, expected {want or 'no net'}"
        return None
    ref = op["ref"]
    c = comps.get(ref)
    if kind == "fit":
        if op.get("new"):
            if c is not None:
                return f"{ref} already exists; a new part needs a refdes unique across the board's revisions"
            for pin, net in (op["new"].get("pins") or {}).items():
                if net_named(nl, net) is None:
                    return f"net {net} for {ref}-{pin} is not on the board"
            return None
        if c is None:
            return f"{ref} is not on the board"
        return None if c.get("dni") else f"{ref} is already fitted"
    if c is None:
        return f"{ref} is not on the board"
    if kind == "dnp":
        return f"{ref} is already not fitted" if c.get("dni") else None
    for field in ("mpn", "value", "dni"):
        if field in exp:
            have = c.get(field)
            if field == "dni":
                if bool(have) != bool(exp[field]):
                    return f"{ref} dni is {bool(have)}, expected {bool(exp[field])}"
            elif norm_value(have) != norm_value(exp[field]):
                return f"{ref} {field} is {have!r}, expected {exp[field]!r}"
    return None


def _tag(obj: dict, by: str) -> None:
    tags = obj.setdefault("by", [])
    if by not in tags:
        tags.append(by)


def _bom_row(bom: list[dict], ref: str) -> dict | None:
    return next((r for r in bom if r.get("ref") == ref), None)


def _rebuild_net(nl: dict, name: str) -> None:
    pins = sorted((f"{r}-{p}" for r, c in (nl.get("components") or {}).items() for p, P in (c.get("pins") or {}).items()
                   if (P or {}).get("net") == name), key=natural_key)
    nets = nl.setdefault("nets", {})
    if pins:
        N = nets.setdefault(name, {"pins": [], "sheets": [], "labels": 0, "ports": 0, "auto": False, "aliases": []})
        N["pins"] = pins
        if len(pins) > 1:           # the sheet's no-connect marker says nothing of a pin the rework wires
            for pid in pins:
                r, p = split_pin_id(pid, nl["components"])
                nl["components"][r]["pins"][p].pop("no_connect", None)
    else:
        nets.pop(name, None)


def _auto_name(pins: list[str]) -> str:
    r, p = split_pin_id(sorted(pins, key=natural_key)[0])
    return f"Net{r}_{p}"


def _apply_one(nl: dict, bom: list[dict], op: dict, by: str) -> list[str]:
    comps = nl.setdefault("components", {})
    kind = op["op"]
    touched: list[str] = []
    if kind == "cut":
        net = net_named(nl, op["net"])
        iso = sorted(op["isolate"], key=natural_key)
        new = op.get("as") or (_auto_name(iso) if len(iso) > 1 else None)
        for pid in iso:
            ref, pin = split_pin_id(pid, comps)
            P = comps[ref]["pins"][pin]
            P["net"] = new
            _tag(P, by)
            touched.append(f"pin:{pid}")
        _rebuild_net(nl, net)
        if net in nl["nets"]:
            _tag(nl["nets"][net], by)
        if new:
            _rebuild_net(nl, new)
            nl["nets"][new]["auto"] = not op.get("as")
            _tag(nl["nets"][new], by)
        touched.append(f"net:{net}")
        return touched
    if kind == "wire":
        nets, pins = [], []
        for j in op["join"]:
            ok, n = pin_net(nl, j)
            if ok:
                pins.append(j)
                if n:
                    nets.append(n)
            else:
                nets.append(net_named(nl, j))
        nets = list(dict.fromkeys(n for n in nets if n))
        named = [n for n in nets if not (nl["nets"][n].get("auto") if "auto" in nl["nets"][n]
                                         else is_auto_net(n, nl["nets"][n].get("pins") or []))]
        name = op.get("as") or (named[0] if named else nets[0] if nets else _auto_name(pins))
        aliases = sorted({a for n in nets for a in [n, *(nl["nets"].get(n, {}).get("aliases") or [])]} - {name})
        for n in nets:
            for pid in list(nl["nets"].get(n, {}).get("pins") or []):
                r, p = split_pin_id(pid, comps)
                comps[r]["pins"][p]["net"] = name
        for pid in pins:
            r, p = split_pin_id(pid, comps)
            P = comps[r].setdefault("pins", {}).setdefault(p, {"name": None, "name_source": None, "net": None})
            P["net"] = name
            _tag(P, by)
            touched.append(f"pin:{pid}")
        for n in nets:
            if n != name:
                nl["nets"].pop(n, None)
        _rebuild_net(nl, name)
        N = nl["nets"][name]
        N["aliases"] = sorted(set(N.get("aliases") or []) | set(aliases))
        _tag(N, by)
        return touched + [f"net:{name}"]
    ref = op["ref"]
    if kind == "fit" and op.get("new"):
        n = op["new"]
        comps[ref] = {"mpn": n.get("mpn"), "value": n.get("value"), "dni": False, "dni_evidence": [], "parts": [ref],
                      "sheets": [], "pins": {p: {"name": None, "name_source": None, "net": net_named(nl, net)}
                                             for p, net in sorted(n["pins"].items(), key=lambda kv: natural_key(kv[0]))},
                      "pages": []}
        _tag(comps[ref], by)
        for net in {net_named(nl, x) for x in n["pins"].values()}:
            _rebuild_net(nl, net)
            _tag(nl["nets"][net], by)
        bom.append({"ref": ref, "mpn": n.get("mpn"), "value": n.get("value"), "dni": False, "description": None,
                    "tolerance": None, "voltage": None, "power": None, "datasheet_link": None, "comment": n.get("value"),
                    "manufacturer": None, "footprint": None, "in_bom": True, "pins": len(n["pins"]), "fit": "fitted", "by": [by]})
        return [f"part:{ref}"]
    c = comps[ref]
    row = _bom_row(bom, ref)
    if kind in ("fit", "dnp"):
        c["dni"] = kind == "dnp"
        if kind == "dnp":
            c["dni_evidence"] = sorted(set(c.get("dni_evidence") or []) | {f"overlay:{by}"})
        if row is not None:
            row["dni"] = c["dni"]
            row["fit"] = "not-fitted" if c["dni"] else "fitted"
            _tag(row, by)
    else:
        fields = {"mpn": op.get("mpn")} if kind == "swap" else {"value": op.get("value"), "mpn": op.get("mpn")}
        if kind == "swap" and op.get("value") is not None:
            fields["value"] = op["value"]
        for k, v in fields.items():
            if v is not None:
                c[k] = v
                if row is not None:
                    row[k] = v
        if row is not None:
            for k in ("tolerance", "voltage", "power"):
                if op.get(k) is not None:
                    row[k] = op[k]
            row["fit"] = "replaced"
            _tag(row, by)
        if kind == "swap" and op.get("pinmap"):
            old = c["pins"]
            c["pins"] = {new: old.get(was, {"name": None, "name_source": None, "net": None}) for new, was in op["pinmap"].items()}
            for net in {(P or {}).get("net") for P in old.values()} | {(P or {}).get("net") for P in c["pins"].values()}:
                if net:
                    _rebuild_net(nl, net)
    _tag(c, by)
    return [f"part:{ref}"]


def field_targets(op: dict) -> list[tuple[str, str]]:
    k = op["op"]
    if k in ("value", "swap"):
        return [(op["ref"], f) for f in ("value", "mpn") if op.get(f) is not None]
    if k in ("fit", "dnp"):
        return [(op["ref"], "dni")]
    if k == "cut":
        return [(p, "net") for p in op["isolate"]]
    return []


def apply(netlist: dict, bom: list[dict], overlays: list[tuple[str, list[dict]]]) -> dict:
    """Apply each (overlay id, ops) in order. -> {netlist, bom, applied[], skipped[], warnings[]}; with nothing to apply
    the base objects come back unchanged."""
    ops = [(by, i, op) for by, oplist in overlays for i, op in enumerate(oplist) if op.get("op") != "note"]
    if not ops:
        return {"netlist": netlist, "bom": bom, "applied": [], "skipped": [], "warnings": []}
    nl, bm = copy.deepcopy(netlist), copy.deepcopy(bom)
    applied, skipped, warnings = [], [], []
    setters: dict[tuple[str, str], str] = {}
    for by, i, op in ops:
        why = expect_fails(nl, bm, op)
        if why:
            skipped.append({"by": by, "op": i, "kind": op["op"], "why": why})
            continue
        for t in field_targets(op):
            if t in setters and setters[t] != by:
                warnings.append({"warning": "overlay-conflict", "target": f"{t[0]}.{t[1]}", "by": [setters[t], by],
                                 "says": f"{setters[t]} and {by} both set {t[0]} {t[1]}; {by} (the later) wins"})
            setters[t] = by
        applied.append({"by": by, "op": i, "kind": op["op"], "touched": _apply_one(nl, bm, op, by)})
    return {"netlist": nl, "bom": bm, "applied": applied, "skipped": skipped, "warnings": warnings}


def pins_hash(c: dict) -> str:
    m = {p: (P or {}).get("net") for p, P in sorted((c.get("pins") or {}).items(), key=lambda kv: natural_key(kv[0]))}
    return hashlib.sha256(json.dumps(m, sort_keys=True).encode()).hexdigest()[:16]


def net_hash(nl: dict, name: str) -> str | None:
    n = net_named(nl, name)
    if n is None:
        return None
    return hashlib.sha256(json.dumps(sorted(nl["nets"][n].get("pins") or [])).encode()).hexdigest()[:16]


def touched_targets(ops: list[dict]) -> tuple[list[str], list[str]]:
    parts, nets = set(), set()
    for op in ops:
        k = op["op"]
        if k in ("fit", "dnp", "swap", "value") and not (k == "fit" and op.get("new")):
            parts.add(op["ref"])
        if k == "cut":
            nets.add(op["net"])
            parts.update(split_pin_id(p)[0] for p in op["isolate"])
        if k == "wire":
            for j in op["join"]:
                if "-" in j:
                    parts.add(split_pin_id(j)[0])
                else:
                    nets.add(j)
    return sorted(parts, key=natural_key), sorted(nets)


def fingerprint(nl: dict, ops: list[dict]) -> dict:
    parts, nets = touched_targets(ops)
    comps = nl.get("components") or {}
    fp = {"parts": {}, "nets": {}}
    for r in parts:
        c = comps.get(r)
        if c is not None:
            fp["parts"][r] = {"mpn": c.get("mpn"), "value": c.get("value"), "dni": bool(c.get("dni")), "pins": pins_hash(c)}
    for n in nets:
        h = net_hash(nl, n)
        if h is not None:
            fp["nets"][n] = h
    return fp


def fp_changes(old: dict, now: dict) -> list[dict]:
    out = []
    for r, was in sorted((old.get("parts") or {}).items()):
        cur = (now.get("parts") or {}).get(r)
        if cur is None:
            out.append({"target": f"part:{r}", "field": "present", "was": True, "now": False})
            continue
        for f in ("mpn", "value", "dni", "pins"):
            if was.get(f) != cur.get(f):
                out.append({"target": f"part:{r}", "field": f, "was": was.get(f), "now": cur.get(f)})
    for n, was in sorted((old.get("nets") or {}).items()):
        cur = (now.get("nets") or {}).get(n)
        if cur != was:
            out.append({"target": f"net:{n}", "field": "pins", "was": was, "now": cur})
    return out


def canonical_board(nl: dict, bom: list[dict] | None = None) -> dict:
    parts = sorted([[r, c.get("mpn"), c.get("value"), bool(c.get("dni"))] for r, c in (nl.get("components") or {}).items()],
                   key=lambda x: natural_key(x[0]))
    groups: dict[str, list[str]] = {}
    for r, c in (nl.get("components") or {}).items():
        for p, P in (c.get("pins") or {}).items():
            n = (P or {}).get("net")
            if n:
                groups.setdefault(n, []).append(f"{r}-{p}")
    nets = sorted(sorted(v, key=natural_key) for v in groups.values())
    return {"parts": parts, "nets": nets}


def content_key(boards: dict[str, dict]) -> str:
    doc = {lab: canonical_board(b["netlist"]) for lab, b in sorted(boards.items())}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def describe(op: dict) -> str:
    k = op["op"]
    if k == "cut":
        return f"cut {', '.join(op['isolate'])} from {op['net']}" + (f" onto {op['as']}" if op.get("as") else "")
    if k == "wire":
        return f"wire {' to '.join(op['join'])}" + (f" as {op['as']}" if op.get("as") else "")
    if k == "fit":
        if op.get("new"):
            n = op["new"]
            return f"fit new {op['ref']} {n.get('value') or n.get('mpn') or ''} on " + \
                ", ".join(f"{p}: {net}" for p, net in sorted(n["pins"].items(), key=lambda kv: natural_key(kv[0])))
        return f"fit {op['ref']}"
    if k == "dnp":
        return f"do not fit {op['ref']}"
    if k == "swap":
        was = (op.get("expect") or {}).get("mpn")
        return f"swap {op['ref']} {was + ' -> ' if was else ''}{op['mpn']}"
    if k == "value":
        exp = op.get("expect") or {}
        s = f"value {op['ref']} {exp.get('value') + ' -> ' if exp.get('value') else ''}{op['value']}"
        if op.get("mpn"):
            s += f" ({exp.get('mpn') + ' -> ' if exp.get('mpn') else ''}{op['mpn']})"
        return s
    return f"note: {op['text']}"
