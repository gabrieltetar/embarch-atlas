from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from .answer import Answer
from .stores import State
from .view import Index, names_of, text_of, walk_strings

INDEX_DIR = ".index"
SCHEMA = (
    "CREATE TABLE facts (a TEXT, kind TEXT, plane TEXT, status TEXT, prov TEXT, v TEXT, cites TEXT, image TEXT, names TEXT, text TEXT)",
    "CREATE TABLE findings (key TEXT, rule TEXT, state TEXT, config TEXT, image TEXT, pair TEXT, prov TEXT, subject TEXT, sides TEXT, "
    "premises TEXT, reason TEXT)",
    "CREATE TABLE edges (src TEXT, predicate TEXT, dst TEXT)",
    "CREATE INDEX facts_a ON facts (a)",
    "CREATE INDEX facts_kind ON facts (kind)",
    "CREATE INDEX edges_src ON edges (src)",
    "CREATE INDEX edges_dst ON edges (dst)",
)
READ_ONLY = re.compile(r"^\s*(with|select|explain|values)\b", re.I)
CELL_CHARS = 200
WRITE_ACTIONS = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE, sqlite3.SQLITE_CREATE_TABLE,
                 sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA,
                 sqlite3.SQLITE_ALTER_TABLE, sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_CREATE_VIEW, sqlite3.SQLITE_TRANSACTION}


def folder(stores: Path, override: Path | None = None) -> Path:
    for cand in [override, Path(stores) / INDEX_DIR, Path(tempfile.gettempdir()) / "embarch-atlas-serve-index"]:
        if cand is None:
            continue
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".probe"
            probe.write_text("")
            probe.unlink()
            return cand
        except OSError:
            continue
    raise OSError("no writable folder for the index")


def build(state: State, path: Path) -> Path:
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    for stmt in SCHEMA:
        con.execute(stmt)
    known = state.by_address
    facts, edges = [], []
    for f in state.facts:
        facts.append((f["a"], f["kind"], f["plane"], f["status"], f.get("prov"), json.dumps(f.get("v") or {}, ensure_ascii=False),
                      json.dumps(f.get("cites") or [], ensure_ascii=False), (f.get("scope") or {}).get("image"),
                      " ".join(sorted(names_of(f))), text_of(f)))
        for p, s in walk_strings(f.get("v") or {}):
            if s in known and s != f["a"]:
                edges.append((f["a"], p, s))
        for p in f.get("premises") or []:
            edges.append((f["a"], "premises", p))
    con.executemany("INSERT INTO facts VALUES (?,?,?,?,?,?,?,?,?,?)", facts)
    con.executemany("INSERT INTO edges VALUES (?,?,?)", edges)
    con.executemany("INSERT INTO findings VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
        (g["key"], g.get("rule"), g.get("state"), g.get("config"), g.get("image"), g.get("pair"), g.get("prov"),
         json.dumps(g.get("subject") or []), json.dumps(g.get("sides") or [], ensure_ascii=False), json.dumps(g.get("premises") or []),
         g.get("reason")) for g in state.findings])
    con.commit()
    con.close()
    os.replace(tmp, path)
    return path


class Sql:
    def __init__(self, stores: Path, override: Path | None = None):
        self.stores = Path(stores)
        self.override = override
        self.paths: dict[str, Path] = {}

    def path(self, state: State) -> Path:
        key = state.content()
        if key not in self.paths:
            p = folder(self.stores, self.override) / f"{key[:24]}.sqlite"
            if not p.is_file():
                build(state, p)
            self.paths[key] = p
        return self.paths[key]

    def run(self, state: State, sql: str, limit: int) -> tuple[list[str], list[tuple]]:
        con = sqlite3.connect(f"file:{self.path(state)}?mode=ro", uri=True)
        con.set_authorizer(lambda action, *rest: sqlite3.SQLITE_DENY if action in WRITE_ACTIONS else sqlite3.SQLITE_OK)
        try:
            cur = con.execute(sql)
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(limit)
        finally:
            con.close()
        return cols, rows


def cell(x: Any) -> str:
    s = " ".join(str(x).split()) if x is not None else "null"
    return s if len(s) <= CELL_CHARS else s[:CELL_CHARS - 3] + "..."


def query(ix: Index, sql_runner: Sql, sql: str = "", cap: int = 2000) -> Answer:
    a = Answer("query", {"sql": sql})
    text = str(sql or "").strip().rstrip(";")
    if not text:
        return a.miss("no SQL was given")
    if not READ_ONLY.match(text) or ";" in text:
        return a.miss("only one read-only statement (SELECT, WITH, VALUES or EXPLAIN) is served")
    try:
        cols, rows = sql_runner.run(ix.state, text, cap)
    except sqlite3.Error as e:
        a.rows.append("tables: facts(a, kind, plane, status, prov, v, cites, image, names, text), "
                      "findings(key, rule, state, config, image, pair, prov, subject, sides, premises, reason), edges(src, predicate, dst)")
        return a.miss(f"the SQL failed: {e}")
    a.rows.append(" | ".join(cols))
    a.rows += [" | ".join(cell(x) for x in r) for r in rows]
    if not rows:
        a.absent.append("rows: the query matched none")
    a.next = None
    return a
