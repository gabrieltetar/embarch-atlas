from __future__ import annotations

import functools
import json
import re
import tomllib
from pathlib import Path
from typing import Any

from . import common

DATA = Path(__file__).resolve().parent / "data" / "ontology.toml"
SCHEMA = Path(__file__).resolve().parents[2] / "schemas" / "ontology.schema.json"
LITERAL = "literal"
DTPROP = re.compile(r"^dt:[^#\s]+#[\w,#.+-]+$")


class OutOfRange(ValueError):
    pass


@functools.lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    with open(DATA, "rb") as f:
        return tomllib.load(f)


def predicates() -> dict[str, dict]:
    return {p["name"]: p for p in load()["predicates"]}


def inverses() -> dict[str, str]:
    return {p["inverse"]: p["name"] for p in load()["predicates"] if p["inverse"] != p["name"]}


def walks() -> dict[str, dict]:
    return {w["name"]: w for w in load()["walks"]}


def class_of(address: str | None) -> str | None:
    if not isinstance(address, str) or ":" not in address:
        return None
    if DTPROP.match(address):
        return "dtprop"
    kind = address.split(":", 1)[0]
    return kind if kind in load()["classes"] else None


def check(predicate: str, subject: str, obj: str | None) -> None:
    p = predicates().get(predicate)
    if p is None:
        raise OutOfRange(f"{predicate!r} is not a predicate of the ontology")
    sc = class_of(subject)
    if sc not in p["domain"]:
        raise OutOfRange(f"{subject} ({sc or 'no class'}) is outside the domain of {predicate} ({', '.join(p['domain'])})")
    if obj is None:
        return
    oc = class_of(obj)
    if oc is None and LITERAL in p.get("range", []):
        return
    if oc not in p["range"]:
        raise OutOfRange(f"{obj} ({oc or 'no class'}) is outside the range of {predicate} ({', '.join(p['range'])})")


def edge_predicate(kind: str) -> str | None:
    return load()["edge_kinds"].get(kind)


def store_counts(atlas_dir: Path, atlas: Path | None) -> dict[str, int]:
    out: dict[str, int] = {}

    def add(pred: str, n: int) -> None:
        if n:
            out[pred] = out.get(pred, 0) + n
    for nl in sorted(Path(atlas_dir).glob("boards/*/netlist.json")):
        try:
            d = common.read_json(nl)
        except (OSError, ValueError):
            continue
        comps = d.get("components") or {}
        add("has-pin", sum(len(c.get("pins") or {}) for c in comps.values()))
        add("on-net", sum(1 for c in comps.values() for p in (c.get("pins") or {}).values() if p.get("net")))
    sysj = Path(atlas_dir) / "boards" / "system.json"
    if sysj.is_file():
        try:
            add("mates", len(common.read_json(sysj).get("interfaces") or []))
        except (OSError, ValueError):
            pass
    for rf in sorted(Path(atlas_dir).glob("docs/*/records/*.jsonl")):
        try:
            rows = list(common.read_jsonl(rf))
        except (OSError, ValueError):
            continue
        add("documents", len(rows))
        add("contains", sum(1 for r in rows if r.get("kind") in ("register", "field")))
    if atlas is not None:
        dt = _json(atlas / "dt.json") or {}
        add("uses-pin", len(dt.get("uses") or []))
        add("configures", sum(len(n.get("props") or {}) for n in (dt.get("nodes") or {}).values()))
        add("binds", sum(len(v) for v in (dt.get("drivers") or {}).values()))
        add("on-bus", len(dt.get("devices") or []))
        kc = _json(atlas / "kconfig.json") or {}
        add("configures", len(kc.get("symbols") or {}))
        g = _json(atlas / "graph.json") or {}
        for e in g.get("edges") or []:
            p = edge_predicate(str(e.get("kind")))
            if p in ("calls",):
                add(p, 1)
    return out


def _json(p: Path) -> Any:
    try:
        return common.read_json(p)
    except (OSError, ValueError):
        return None


def boundary(atlas_dir: Path, atlas: Path | None, counts: dict[str, int]) -> list[str]:
    populated = sorted(p for p, n in counts.items() if n)
    empty = sorted(p for p in predicates() if not counts.get(p))
    docs = sorted(d.name for d in Path(atlas_dir).glob("docs/*") if (d / "records").is_dir())
    boards = sorted(b.parent.name for b in Path(atlas_dir).glob("boards/*/netlist.json"))
    return [f"covered: {len(populated)} predicates hold relations ({', '.join(populated)})",
            f"not populated here: {', '.join(empty) or 'none'}",
            f"sources: boards {', '.join(boards) or 'none'}; {len(docs)} documents with records"
            + (f"; the build of {atlas.name}" if atlas is not None else "; no build")]


def answer(atlas_dir: Path, atlas: Path | None, counts: dict[str, int] | None = None) -> str:
    o = load()
    counts = store_counts(atlas_dir, atlas) if counts is None else counts
    lines = [f"Ontology v{o['version']}: {len(o['classes'])} classes, {len(o['predicates'])} predicates, {len(o['walks'])} walks.", "",
             "Classes (address kind: what it names, plane):"]
    for k, c in o["classes"].items():
        lines.append(f"  {k}: {c['name']}, {c['plane']} ({c['address']})")
    lines += ["", "Predicates (subject -> object; inverse; read or derived; relations in this atlas):"]
    fam = None
    for p in o["predicates"]:
        if p["family"] != fam:
            fam = p["family"]
            lines.append(f" {fam}:")
        lines.append(f"  {p['name']}: {'|'.join(p['domain'])} -> {'|'.join(p['range'])}; inverse {p['inverse']}; "
                     f"{'derived' if p['derived'] else 'read'}; {counts.get(p['name'], 0)}")
    lines += ["", "Walks (name: the question; from):"]
    for w in o["walks"]:
        lines.append(f"  {w['name']}: {w['question']}; from {', '.join(w['start'])}")
    lines += ["", "Coverage boundary:"] + [f"  {x}" for x in boundary(atlas_dir, atlas, counts)]
    return "\n".join(lines) + "\n"


def validate() -> list[str]:
    import jsonschema
    schema = json.loads(SCHEMA.read_text())
    v = jsonschema.Draft202012Validator(schema)
    errs = [e.message for e in v.iter_errors(load())]
    classes = set(load()["classes"])
    for p in load()["predicates"]:
        for c in p["domain"] + p["range"]:
            if c not in classes and c != LITERAL:
                errs.append(f"{p['name']}: class {c} is not declared")
    names = set(predicates()) | set(inverses())
    for w in load()["walks"]:
        for step in w["path"]:
            if step.rstrip("?") not in names:
                errs.append(f"walk {w['name']}: {step} is not a predicate or an inverse")
    for k, p in load()["edge_kinds"].items():
        if p not in predicates():
            errs.append(f"edge kind {k}: {p} is not a predicate")
    return errs
