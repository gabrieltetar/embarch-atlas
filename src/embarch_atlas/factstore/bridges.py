from __future__ import annotations

import argparse
import json
import shutil
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import probe, rules
from . import store as st
from .ledger import code_hash, file_hash

VERSION = "0.1.0"
NAME = "bridges"
PLANES = ("knowledge",)
ROOT = "bridges"
ROLE = "bridge"
REPORT = "bridges.json"
CODE = Path(__file__).resolve()
KEYS = ("id", "a", "via", "b", "cmp", "tol", "needs_fitted", "by", "prov", "verified_by", "why", "reference", "basis")
CARRIED = ("a", "via", "b", "cmp", "tol", "needs_fitted", "by", "verified_by", "why")
FILE_PROV = ("proposed", "llm-verified", "engineer-confirmed", "engineer-declared")
ENGINEER = ("engineer-confirmed", "engineer-declared")
BASIS_KEYS = ("by", "on", "text")
REFERENCE_KEYS = ("src", "page", "label")


def source_id(name: str) -> str:
    return f"src:decl:bridges:{st.esc(name)}"


def reader_row() -> dict:
    return {"name": NAME, "version": VERSION, "code": code_hash(CODE), "planes": list(PLANES)}


def address_of(ident: str) -> str:
    return f"bridge:{st.esc(ident)}"


def read_rows(path: Path) -> list[tuple[int, Any]]:
    rows = []
    for n, line in enumerate(st.read_text(path).splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append((n, json.loads(line)))
        except json.JSONDecodeError as e:
            rows.append((n, e))
    return rows


def text_errors(row: Mapping[str, Any], name: str) -> list[str]:
    return [] if isinstance(row.get(name), str) and row[name].strip() else [f"{name} is a non-empty string"]


def reference_errors(refs: Any, store: st.Store) -> list[str]:
    if not isinstance(refs, list) or not refs:
        return ["reference is a non-empty list of {src, page, label?}: the document page the bridge rests on"]
    out = []
    for ref in refs:
        if not isinstance(ref, dict) or set(ref) - set(REFERENCE_KEYS):
            out.append("a reference holds src, page and an optional label")
            continue
        source = store.sources.get(ref.get("src"))
        if source is None or source["kind"] != "document":
            out.append(f"reference {ref.get('src')} is not a document source of this store")
        if not isinstance(ref.get("page"), int) or isinstance(ref.get("page"), bool) or ref["page"] < 1:
            out.append("a reference's page is a page number")
        if "label" in ref and not isinstance(ref["label"], str):
            out.append("a reference's label is a string")
    return out


def side_errors(row: Mapping[str, Any]) -> list[str]:
    via = row.get("via", [])
    if not isinstance(row.get("a"), dict) or not isinstance(row.get("b"), dict) or not isinstance(via, list):
        return ["a and b are patterns and via a list of patterns"]
    out: list[str] = []
    bound: set[str] = set()
    for name, p in [("a", row["a"]), *((f"via.{n}", x) for n, x in enumerate(via)), ("b", row["b"])]:
        out += [f"{name}: {e}" for e in probe.pattern_errors(p, bound, minted=True)]
        bound |= set(p.get("bind") or {}) if isinstance(p, dict) else set()
    for name in ("a", "b"):
        if not row[name].get("field") and not (name == "b" and row.get("cmp") == "exists"):
            out.append(f"{name}: field names what is compared")
    return out


def row_errors(row: Any, store: st.Store) -> list[str]:
    if isinstance(row, Exception):
        return [f"the line is not JSON: {row}"]
    if not isinstance(row, dict):
        return ["a line is a JSON object"]
    out = [f"{k} is not a key of the bridge file" for k in sorted(set(row) - set(KEYS))]
    out += text_errors(row, "id") + text_errors(row, "by") + text_errors(row, "why")
    prov = row.get("prov")
    if prov not in FILE_PROV:
        out.append(f"prov is one of {', '.join(FILE_PROV)}")
    if prov == "llm-verified":
        out += text_errors(row, "verified_by")
    elif "verified_by" in row:
        out.append("verified_by goes with prov llm-verified only")
    if prov in ENGINEER and not (isinstance(row.get("basis"), dict) and all(row["basis"].get(k) for k in BASIS_KEYS)):
        out.append("an engineer's provenance carries a basis: by, on and text")
    if prov not in ENGINEER and "basis" in row:
        out.append("basis goes with an engineer's provenance only")
    if row.get("cmp") not in st.contract()["comparators"]:
        out.append(f"cmp is one of {', '.join(st.contract()['comparators'])}")
    if "tol" in row:
        try:
            Decimal(str(row["tol"]))
        except InvalidOperation:
            out.append("tol is a decimal number as text")
        if not isinstance(row["tol"], str):
            out.append("tol is a decimal number as text")
    return out + side_errors(row) + reference_errors(row.get("reference"), store)


def fact_of(row: Mapping[str, Any], sid: str) -> dict:
    fact = {"a": address_of(row["id"]), "kind": "bridge", "plane": st.contract()["kinds"]["bridge"]["plane"],
            "v": {k: row[k] for k in CARRIED if k in row}, "scope": {"image": None, "configs": None}, "status": "held",
            "prov": row["prov"], "cites": [{"src": sid, "key": row["id"]}] + [dict(r) for r in row["reference"]]}
    if row.get("basis"):
        fact["basis"] = dict(row["basis"])
    return fact


def apply(store_root: Path, path: Path, out: Path) -> tuple[st.Store, dict]:
    store_root, path, out = Path(store_root), Path(path), Path(out)
    store = st.Store.load(store_root)
    sid = source_id(path.name)
    source = {"id": sid, "kind": "declaration", "role": ROLE, "root": ROOT, "path": path.name, "version": file_hash(path)}
    sources = {k: v for k, v in store.sources.items() if k != sid}
    sources[sid] = source
    facts = [f for f in store.facts if not (f["kind"] == "bridge" and any(c.get("src") == sid for c in f.get("cites") or []))]
    kept = [r for r in store.manifest["readers"] if r["name"] not in (NAME, rules.reader()["name"])]
    manifest = dict(store.manifest, readers=kept + [reader_row(), rules.reader()])
    applied, refused = admitted(read_rows(path), st.Store(manifest, list(sources.values()), facts), sid)
    made = st.Store(manifest, list(sources.values()), facts + applied)
    found = rules.run(made)
    if out.resolve() != store_root.resolve():
        shutil.copytree(store_root, out, dirs_exist_ok=True)
    cost = {"by": "embarch_atlas.factstore.bridges", "build": {}, **store.cost}
    cost["build"] = {**cost["build"], NAME: {"how": "not-measured"}}
    st.write(out, manifest, sources.values(), made.facts, found, cost, store.build)
    report = {"file": path.name, "source": sid, "version": source["version"], "applied": sorted(f["a"] for f in applied),
              "refused": sorted(refused, key=lambda r: r["line"])}
    st.write_text(out / REPORT, json.dumps(report, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    return st.Store.load(out), report


def admitted(rows: Iterable[tuple[int, Any]], base: st.Store, sid: str) -> tuple[list[dict], list[dict]]:
    """The facts of the numbered bridge rows a store takes, and each other row with why. `sid` is the source the rows are in."""
    held = set(base.by_address)
    refused: list[dict] = []
    candidates: list[tuple[int, str, dict]] = []
    seen: set[str] = set()
    for n, row in rows:
        errors = row_errors(row, base)
        ident = row.get("id") if isinstance(row, dict) else None
        if isinstance(ident, str) and ident in seen:
            errors.append("the id is used by an earlier line")
        if isinstance(ident, str) and address_of(ident) in held:
            errors.append("the store already holds this bridge from another source")
        if errors:
            refused.append({"line": n, "id": ident, "reasons": errors})
            continue
        seen.add(ident)
        candidates.append((n, ident, fact_of(row, sid)))
    trial = st.Store(base.manifest, list(base.sources.values()), base.facts + [f for _, _, f in candidates])
    applied = []
    for n, ident, fact in candidates:
        errors = st.fact_errors(fact, trial)
        if errors:
            refused.append({"line": n, "id": ident, "reasons": errors})
        else:
            applied.append(fact)
    return applied, refused


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.factstore.bridges")
    sub = ap.add_subparsers(dest="verb", required=True)
    put = sub.add_parser("apply", help="copy a store, add a bridge file as a source and each bridge as a fact, rerun the rules")
    put.add_argument("store", type=Path)
    put.add_argument("bridges", type=Path)
    put.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    made, report = apply(a.store, a.bridges, a.out)
    errors = st.check(made)
    sys.stderr.write(f"{len(report['applied'])} bridges applied, {len(report['refused'])} refused, {len(errors)} contract errors\n")
    for r in report["refused"]:
        sys.stderr.write(f"  line {r['line']} {r['id']}: {'; '.join(r['reasons'])}\n")
    for e in errors[:20]:
        sys.stderr.write(f"  {e}\n")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
