"""Hardware configurations: which ones the project's declarations give, and each board fact held once per version.

A configuration is a revision and a set of reworks per board, and a variant. The first is the target's own, the one named
`hwc:<target>` every board at its latest revision with no rework. A board is drawn once per revision; a rework or a variant
draws it again through `overlay.apply`, and only the facts that come out different are written again, on the premise of the
rework. A fact every configuration shares has no scope.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from .. import boardfiles, hw, overlay
from ..overlay import Expr
from . import store as st
from .ledger import Ledger

if TYPE_CHECKING:
    from .hwimport import Importer

DEFAULT_VARIANT = "default"
SLUG = re.compile(r"[^a-z0-9]+")
FIELDS = {"mpn": ("mpn",), "value": ("text", "value"), "dni": ("fitted",)}      # an overlay's field -> a declaration's
Rows = dict[str, dict]


@dataclass(frozen=True)
class Config:
    id: str
    expr: Expr
    declared: tuple[tuple[str, str], ...] = ()      # (board label, id) of the reworks the declarations file states


class Sheet(Ledger):
    """The board facts of one drawing, held apart from the ledger under it: every other fact goes through to that one."""

    def __init__(self, under: Ledger, quiet: bool = False):
        super().__init__()
        self.under, self.quiet, self.sources = under, quiet, under.sources
        if not quiet:
            self.unhomed, self.records, self.coverage, self.refused = under.unhomed, under.records, under.coverage, under.refused

    def fact(self, address: str, *args: Any, **kw: Any) -> dict:
        board = st.contract()["kinds"][st.kind_of(address)]["plane"] == "board"
        return super().fact(address, *args, **kw) if board else self.under.fact(address, *args, **kw)

    def get(self, address: str) -> dict | None:
        return super().get(address) or self.under.get(address)

    def rows(self) -> Rows:
        return {f["a"]: f for f in self.facts.values()}


def rw_address(rid: str) -> str:
    from .hwimport import board_id
    _, label, slug = rid.split(":", 2)
    return f"rw:{board_id(label)}:{st.esc(slug)}"


def plan(imp: "Importer") -> list[Config]:
    """The target's configuration, then the bare one, each declared revision, rework and variant, each named configuration and unit."""
    ad, revs = imp.atlas, imp.revs
    bare = Expr(tuple(sorted((label, r[-1], ()) for label, r in revs.items())))
    wanted: list[tuple[Expr, tuple[tuple[str, str], ...]]] = []

    def add(e: Expr | None, declared: tuple[tuple[str, str], ...] = ()) -> None:
        if e is not None and (e, declared) not in wanted:
            wanted.append((e, declared))

    def sound(e: Expr, file: str, key: str) -> Expr | None:
        e = Expr(tuple(b for b in e.boards if b[0] in revs), e.variant)
        bad = hw.refusals(ad, e) + [f"board {label} has no netlist of revision {rev}" for label, rev, _ in e.boards if rev not in revs[label]]
        bad += [f"{r} is {imp.rework_state[r]}" for r in e.reworks() if imp.rework_state.get(r) not in ("confirmed", None)]
        if bad:
            imp.leave("board", file, key, "configuration (it does not hold)", "; ".join(bad))
            return None
        return e

    def named(text: str, file: str, key: str) -> Expr | None:
        try:
            return sound(hw.resolve(ad, text, imp.target)[0], file, key)
        except hw.ConfigError as err:
            imp.leave("board", file, key, "configuration (it does not hold)", str(err))
            return None

    primary = hw.target_hardware(ad, imp.target)
    if primary:
        add(named(primary, imp.config_file, "hardware"))
    elif hw.declared(ad):
        imp.L.unhome("board", imp.config_file, "targets.hardware (none named: the default is every board at its latest revision, bare)")
    add(bare)
    for label, held in sorted(revs.items()):
        for rev in reversed(held[:-1]):
            add(bare.with_rev(label, rev))
        for r in hw.reworks(ad, label):
            if imp.rework_state[r["id"]] == "confirmed":
                on, todo = set(), [r["id"]]
                while todo:
                    rid = todo.pop()
                    if rid not in on:
                        on.add(rid)
                        todo += (hw.rework(ad, rid) or {}).get("requires") or []
                e = bare.with_rev(label, r["base"]).with_reworks(label, [x.split(":", 2)[2] for x in on])
                add(sound(e, f"boards/{label}/{boardfiles.REWORKS}", f"{r['id']}.configuration"))
    for v in hw.variants_doc(ad).get("variants") or []:
        if v["id"] != hw.default_variant(ad) and v.get("status") != "proposed":
            add(bare.with_variant(v["id"].partition(":")[2]))
    for file, key, rows in ((hw.CONFIGS, "expr", hw.configs(ad)), (hw.UNITS, "config", hw.units(ad))):
        for row in rows:
            add(named(row[key], f"boards/{file}", row["id"]))
    for label, row in imp.declared:
        add(bare.with_rev(label, str(row["revision"])), ((label, row["id"]),))
    for e, _ in list(wanted):
        add(e.base())
    ids: dict[str, Config] = {}
    for e, declared in wanted:
        words = [str(imp.target or DEFAULT_VARIANT)]
        for label, rev, reworks in e.boards:
            on = [*reworks, *(i for lab, i in declared if lab == label)]
            if rev != revs[label][-1] or on:
                words += [label, *([rev] if rev != revs[label][-1] else []), *on]
        name = free = "hwc:" + SLUG.sub("-", "-".join([*words, *([e.variant] if e.variant else [])]).lower()).strip("-")
        n = 2
        while free in ids:
            free, n = f"{name}-{n}", n + 1
        ids[free] = Config(free, e, declared)
    return list(ids.values())


def manifest(imp: "Importer", configs: list[Config]) -> list[dict]:
    from .hwimport import board_id
    default = hw.default_variant(imp.atlas)
    by = {(c.expr, c.declared): c.id for c in configs}
    out = []
    for c in configs:
        boards = [{"board": board_id(label), "revision": rev,
                   "reworks": sorted(rw_address(f"rw:{label}:{s}") for s in [*on, *(i for lab, i in c.declared if lab == label)])}
                  for label, rev, on in c.expr.boards]
        boards.sort(key=lambda b: b["board"])
        variant = c.expr.variant or (default or DEFAULT_VARIANT).removeprefix("var:")
        row = {"id": c.id, "boards": boards, "variant": variant, "key": st.hardware_key(boards, variant)}
        if any(b["reworks"] for b in boards):
            row["base"] = by[(c.expr.base(), ())]
        out.append(row)
    return out


def draw(imp: "Importer", configs: list[Config]) -> dict[str, Rows]:
    """The board facts of every configuration, by its id. A fact two of them share is one object where nothing changed it."""
    bare = {(label, rev): imp.draw(label, rev, *hw.base_board(imp.atlas, label, rev))
            for label, revs in sorted(imp.revs.items()) for rev in reversed(revs)}
    versions: dict[tuple, Rows] = {}
    out = {}
    for c in configs:
        rows: Rows = {}
        for label, rev, _ in c.expr.boards:
            overlays = hw.overlays_for(imp.atlas, c.expr, label)
            overlays += [(f"rw:{label}:{r['id']}", r["ops"]) for lab, r in imp.declared if (lab, r["id"]) in c.declared and lab == label]
            key = (label, rev, tuple(i for i, _ in overlays))
            if key not in versions:
                versions[key] = changed(imp, label, rev, overlays, bare[(label, rev)])
            rows.update(versions[key])
        out[c.id] = rows
    drawn = next((c for c in configs if c.expr == configs[0].expr.base() and not c.declared), configs[0])
    imp.settle_fields(out[drawn.id], drawn.id)      # a fact the other configurations share is the same object
    for c in configs:
        base = {a: f for label, rev, _ in c.expr.boards for a, f in bare[(label, rev)].items()}
        out[c.id].update(imp.derived(out[c.id], base))
    return out


def changed(imp: "Importer", label: str, rev: str, overlays: list[tuple[str, list[dict]]], bare: Rows) -> Rows:
    """A board drawn with its overlays applied: the bare drawing's own fact wherever they changed nothing."""
    netlist, bom = hw.base_board(imp.atlas, label, rev)
    got = overlay.apply(netlist, bom, overlays)
    for x in got["skipped"]:
        imp.once("board", f"boards/{label}", "overlay operation (what it expects of the board does not hold: not applied)",
                 f"{x['by']} {x['kind']}: {x['why']}")
    for x in got["warnings"]:
        imp.once("board", f"boards/{label}", f"overlay ({x['warning']})", x["says"])
    if not got["applied"]:
        return bare
    ops = dict(overlays)
    done = [ops[x["by"]][x["op"]] for x in got["applied"] if not (x["kind"] == "fit" and ops[x["by"]][x["op"]].get("new"))]
    fields = {(ref, f) for op in done for ref, k in overlay.field_targets(op) for f in FIELDS.get(k, ())}
    everyone = sorted({x["by"] for x in got["applied"]})
    out = {}
    for a, row in imp.draw(label, rev, got["netlist"], got["bom"], quiet=True, fields=fields, bare=netlist).items():
        held = bare.get(a)
        if held is not None and held["v"] == row["v"]:
            out[a] = held
            continue
        by = tags(a, got["netlist"]) or everyone
        rests = [imp.overlay_of[i] for i in by]
        new = {k: x for k, x in row.items() if k not in ("basis", "imported")}
        drawn = held["cites"] if held is not None else []
        new["cites"] = drawn + [{"src": r["src"], "key": r["key"]} for r in rests]
        new["deps"] = sorted({*(row.get("deps") or []), *(r["src"] for r in rests)})
        new["prov"] = st.weakest([row["prov"], "deterministic", *(r["prov"] for r in rests)])
        premises = sorted(r["rw"] for r in rests if r["rw"])
        if premises:
            new["premises"] = premises
        if held is not None and held.get("imported"):
            new["imported"] = held["imported"]
        out[a] = new
    return out


def tags(address: str, netlist: Mapping[str, Any]) -> list[str]:
    """The overlays that touched what an address names, as `overlay.apply` marked it."""
    kind, _, *names = address.split(":")
    names = [st.unesc(x) for x in names]
    if kind == "net":
        return (netlist["nets"].get(names[0]) or {}).get("by") or []
    comp = netlist["components"].get(names[0]) if names else None
    if comp is None:
        return []
    pin = (comp.get("pins") or {}).get(names[1]) or {} if kind == "pad" else {}
    return pin.get("by") or comp.get("by") or []


def scope(L: Ledger, by_config: Mapping[str, Rows]) -> dict[str, Rows]:
    """Write every version of a fact once, scoped to its configurations, with no scope where all of them share it."""
    everyone, held = set(by_config), {c: {} for c in by_config}
    for address in sorted({a for rows in by_config.values() for a in rows}):
        versions: dict[str, tuple[dict, list[str]]] = {}
        seen: dict[int, str] = {}
        for c, rows in by_config.items():
            row = rows.get(address)
            if row is not None:
                key = seen.setdefault(id(row), "") or st.canon(row)
                seen[id(row)] = key
                versions.setdefault(key, (row, []))[1].append(c)
        for row, configs in versions.values():
            fact = {**row, "scope": {"image": None, "configs": None if set(configs) == everyone else sorted(configs)}}
            if L.get(address) is not None:
                raise ValueError(f"fact {address} is written twice")
            L.facts[st.fact_key(fact)] = fact
            for c in configs:
                held[c][address] = fact
    return held

