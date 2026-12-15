from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

from . import common, ontology
from .addresses import CHANNEL

DB = "graph.db"
EXPORT = "claims.jsonl"
LOCK = "graph.db.lock"
SCHEMA_VERSION = 1
BUDGET_ROWS = 500_000
BUDGET_BYTES = 256 * 1024 * 1024
PASSIVE = re.compile(r"^(R|L|FB)\d+$")
CAPACITOR = re.compile(r"^C\d+" + CHANNEL + "$")
LIMIT_KINDS = ("limit", "timing", "pin", "register", "field", "strap", "quirk")
REC_PROV = {"llm-verified": "deterministic", "deterministic+crosschecked": "deterministic", "measured": "deterministic"}

TABLES = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE claims (id TEXT PRIMARY KEY, s TEXT NOT NULL, p TEXT NOT NULL, o TEXT, v TEXT, image TEXT, prov TEXT,
                     status TEXT, layer TEXT, src TEXT, premises TEXT, extra TEXT);
CREATE INDEX claims_s ON claims (s, p);
CREATE INDEX claims_o ON claims (o, p);
CREATE INDEX claims_p ON claims (p);
CREATE TABLE sources (claim TEXT NOT NULL, kind TEXT, path TEXT, line INTEGER, blob TEXT, doc TEXT, page TEXT);
CREATE INDEX sources_path ON sources (path);
CREATE TABLE edges (edge INTEGER PRIMARY KEY, kind TEXT, a TEXT, b TEXT, claim TEXT);
CREATE TABLE second_look (fact TEXT, verdict TEXT);
CREATE TABLE violations (id TEXT, rule TEXT, state TEXT, severity TEXT, subjects TEXT);
"""


def claim_id(s: str, p: str, o: str | None, v: Any = None, image: str | None = None) -> str:
    key = json.dumps([s, p, o, None if v is None else str(v), image], separators=(",", ":"))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


class Builder:
    def __init__(self):
        self.claims: dict[str, dict] = {}
        self.gaps: list[str] = []

    def add(self, s: str, p: str, o: str | None, v: Any = None, prov: str = "deterministic", status: str = "confirmed",
            src: dict | list | None = None, image: str | None = None, premises: Iterable[str] = (), extra: dict | None = None,
            layer: str = "pinned") -> str | None:
        try:
            ontology.check(p, s, o)
        except ontology.OutOfRange as e:
            self.gaps.append(str(e))
            return None
        cid = claim_id(s, p, o, v, image)
        c = self.claims.get(cid)
        srcs = [src] if isinstance(src, dict) else list(src or [])
        if c is None:
            c = self.claims[cid] = {"id": cid, "s": s, "p": p, "o": o, "v": None if v is None else str(v), "image": image,
                                    "prov": prov, "status": status, "layer": layer, "src": [], "premises": [], "extra": {}}
        for x in srcs:
            if x and x not in c["src"]:
                c["src"].append(x)
        for pid in premises:
            if pid and pid not in c["premises"]:
                c["premises"].append(pid)
        if extra:
            c["extra"].update(extra)
        return cid


def dt_addr(dt: dict, path: str) -> str:
    n = (dt.get("nodes") or {}).get(path) or {}
    labels = n.get("labels") or []
    return f"dt:{labels[0]}" if labels else f"dt:{path}"


def loc_src(loc: str | None) -> dict | None:
    if not loc or ":" not in loc:
        return None
    parts = loc.split(":")
    if len(parts) >= 3 and parts[-1].isdigit():
        return {"kind": "file", "path": f"{parts[0]}:{':'.join(parts[1:-1])}", "line": int(parts[-1])}
    return {"kind": "file", "path": loc}


def code_addr(f: str) -> str:
    proj, _, rel = f.partition(":")
    return f"code:{proj}:{rel}" if rel else f"code:fw:{f}"


def project_netlists(b: Builder, ad: Path) -> None:
    for nl_path in sorted(ad.glob("boards/*/netlist.json")):
        board = nl_path.parent.name
        try:
            nl = common.read_json(nl_path)
        except (OSError, ValueError):
            continue
        src = {"kind": "netlist", "path": f"boards/{board}/netlist.json", "blob": (nl.get("source") or {}).get("sha256")}
        for ref, c in (nl.get("components") or {}).items():
            hw = f"hw:{board}:{ref}"
            nets = set()
            for num, p in (c.get("pins") or {}).items():
                pad = f"pad:{board}:{ref}-{num}"
                b.add(hw, "has-pin", pad, src=src)
                if p.get("net"):
                    b.add(pad, "on-net", f"net:{board}:{p['net']}", src=src)
                    nets.add(p["net"])
            if PASSIVE.match(ref) and len(c.get("pins") or {}) == 2 and len(nets) == 2:
                for n in sorted(nets):
                    b.add(hw, "connects", f"net:{board}:{n}", v=c.get("value"), src=src)


def project_pins(b: Builder, ad: Path, atlas: Path) -> None:
    pj = _json(atlas / "pins.json") or {}
    mcu = pj.get("mcu") or {}
    ref = (mcu.get("key") or mcu.get("ref")) if isinstance(mcu, dict) else None
    for p in pj.get("pins") or []:
        port = p.get("port") or (p.get("name") or "").split("/")[0]
        if not port or not re.match(r"^P([A-Z]\d{1,2}|\d\.\d{1,2})$", port):
            continue
        board, _, r = (ref or "").partition(":")
        src = {"kind": "store", "path": f"atlases/{atlas.name}/pins.json"}
        if board and r:
            b.add(f"hw:{board}:{r}", "has-pin", f"pin:{port}", src=src)
            if p.get("net"):
                net = p["net"] if ":" in str(p["net"]) else f"{board}:{p['net']}"
                b.add(f"pin:{port}", "on-net", f"net:{net}", src=src)


def project_system(b: Builder, ad: Path) -> None:
    sj = _json(ad / "boards" / "system.json") or {}
    from .join import _end, _mapping
    for itf in sj.get("interfaces") or []:
        ends = [_end(itf.get("a")), _end(itf.get("b"))]
        if not all(ends):
            continue
        (ba, ra), (bb, rb) = ends
        prov = "engineer-declared" if str(itf.get("prov", "")).startswith("engineer") else "llm-unverified"
        src = {"kind": "store", "path": "boards/system.json"}
        b.add(f"hw:{ba}:{ra}", "mates", f"hw:{bb}:{rb}", prov=prov, src=src)
        nl = _json(ad / "boards" / ba / "netlist.json") or {}
        n = len(((nl.get("components") or {}).get(ra) or {}).get("pins") or {}) or None
        for pa, pb in sorted(_mapping(itf, n).items()):
            b.add(f"pad:{ba}:{ra}-{pa}", "mates", f"pad:{bb}:{rb}-{pb}", prov=prov, src=src)


def project_dt(b: Builder, atlas: Path) -> None:
    dt = _json(atlas / "dt.json") or {}
    nodes = dt.get("nodes") or {}
    image = "application"
    for path, n in sorted(nodes.items()):
        me = dt_addr(dt, path)
        if n.get("parent") and n["parent"] in nodes:
            b.add(dt_addr(dt, n["parent"]), "contains", me, image=image, src={"kind": "store", "path": f"atlases/{atlas.name}/dt.json"})
        for prop, pv in sorted((n.get("props") or {}).items()):
            val = pv.get("val") if isinstance(pv, dict) else pv
            loc = pv.get("loc") if isinstance(pv, dict) else None
            b.add(f"{me}#{prop}", "configures", me, v=json.dumps(val, sort_keys=True), image=image,
                  src=loc_src(loc) or {"kind": "binding-default"})
        for r in n.get("refs") or []:
            if r.get("node") in nodes:
                b.add(me, "requires", dt_addr(dt, r["node"]), v=r.get("prop"), image=image,
                      src={"kind": "store", "path": f"atlases/{atlas.name}/dt.json"})
        toks = [re.sub(r"[^a-z0-9]", "_", c.lower()) for c in n.get("compats") or []]
        for t in toks:
            for f in (dt.get("drivers") or {}).get(t, []):
                b.add(me, "binds", code_addr(f), image=image, src={"kind": "store", "path": f"atlases/{atlas.name}/dt.json"})
    for u in dt.get("uses") or []:
        if u.get("node") in nodes and u.get("pin"):
            b.add(f"{dt_addr(dt, u['node'])}#{u.get('prop')}", "uses-pin", f"pin:{u['pin']}", v=u.get("flags") or u.get("func"),
                  image=image, src=loc_src(u.get("loc")))
    for d in dt.get("devices") or []:
        if d.get("node") in nodes and d.get("bus") in nodes:
            b.add(dt_addr(dt, d["node"]), "on-bus", dt_addr(dt, d["bus"]), v=d.get("reg"), image=image, src=loc_src(d.get("loc")))


def project_kconfig(b: Builder, atlas: Path) -> None:
    kc = _json(atlas / "kconfig.json") or {}
    syms = kc.get("symbols") or {}
    keep = {s for s, e in syms.items() if e.get("asg") or any(str(a).startswith("fw:") for a in e.get("at") or [])}
    for s in sorted(keep):
        e = syms[s]
        asg = e.get("asg") or []
        src = loc_src(f"{asg[-1][0]}:{asg[-1][1]}") if asg else loc_src((e.get("at") or [None])[0])
        b.add(f"cfg:{s}", "configures", None, v=e.get("v"), image="application", src=src)
        names = set(re.findall(r"\b[A-Z][A-Z0-9_]+\b", str(e.get("dep") or "")))
        for n in sorted(names & set(syms)):
            b.add(f"cfg:{s}", "requires", f"cfg:{n}", image="application", src=src)


def project_records(b: Builder, ad: Path, atlas: Path | None) -> None:
    sl = {}
    if atlas is not None:
        for r in _jsonl(atlas / "second_look.jsonl"):
            if r.get("fact"):
                sl[r["fact"]] = r.get("verdict")
    for dj in sorted(ad.glob("docs/*/doc.json")):
        doc = _json(dj) or {}
        part = doc.get("part")
        parts = [part] if isinstance(part, str) else list(doc.get("parts") or [])
        for rf in sorted((dj.parent / "records").glob("*.jsonl")):
            for r in _jsonl(rf):
                if r.get("kind") not in LIMIT_KINDS or not r.get("id"):
                    continue
                prov = REC_PROV.get(r.get("prov"), r.get("prov") or "llm-unverified")
                if prov not in ("llm-unverified", "deterministic", "engineer-confirmed", "engineer-declared"):
                    prov = "llm-unverified"
                src = {"kind": "doc", "doc": r.get("doc") or dj.parent.name, "page": json.dumps(r.get("p")),
                       "path": f"docs/{dj.parent.name}/records/{rf.name}"}
                extra = {"record_prov": r.get("prov")}
                if r["id"] in sl:
                    extra["verdict"] = sl[r["id"]]
                for p in parts or [dj.parent.name.split("@")[0]]:
                    tgt = f"type:{p}"
                    if r["kind"] in ("register", "field"):
                        name = r.get("name") if r["kind"] == "register" else f"{r.get('reg', '').rsplit('.', 1)[-1]}.{r.get('name')}"
                        reg = f"reg:{p}.{name}"
                        b.add(tgt, "contains", reg, src=src, prov=prov)
                        tgt = reg
                    b.add(f"fact:{r['id']}", "documents", tgt, prov=prov, status="proposed" if prov == "llm-unverified" else "confirmed",
                          src=src, extra=extra)


EDGE_PROJECTION = {
    "call": lambda e: (e["a"], "calls", e["b"]),
    "device": lambda e: (e["a"], "calls", e["b"]),
    "bind": lambda e: (f"dt:{e['label']}" if e.get("label") else None, "represents", e["b"]),
    "bus": lambda e: ((e["a"], "on-bus", e["b"]) if str(e["b"]).startswith("periph:")
                     else (e["b"], "on-bus", f"dt:{e['label']}" if e.get("label") else None)),
    "gpio": lambda e: (f"dt:{e['node']}#{e['label']}" if e.get("node") and e.get("label") else None, "uses-pin", e["b"]),
    "periph": lambda e: ((e["b"], "binds", e["a"]) if str(e["b"]).startswith("periph:")
                        else (f"dt:{e['node']}" if e.get("node") else None, "uses-pin", e["b"])),
    "pinctrl": lambda e: (e["a"], "uses-pin", e["b"]),
    "net": lambda e: (e["a"], "on-net", f"net:{e['b'].split(':')[1]}:{e['label']}" if e.get("label") else None),
    "pad": lambda e: (e["b"], "has-pin", e["a"]),
    "mate": lambda e: (e["a"], "mates", e["b"]),
    "ext": lambda e: (e["b"], "mates", e["a"]),
}


def project_graph(b: Builder, atlas: Path) -> list[tuple[int, str, str, str, str | None]]:
    g = _json(atlas / "graph.json") or {}
    out = []
    for i, e in enumerate(g.get("edges") or []):
        f = EDGE_PROJECTION.get(str(e.get("kind")))
        cid = None
        if f:
            s, p, o = f(e)
            if s and o:
                prov = e.get("prov") if e.get("prov") in ("engineer-declared", "engineer-confirmed", "llm-unverified") else "deterministic"
                cid = b.add(s, p, o, prov=prov, src={"kind": "edge", "path": f"atlases/{atlas.name}/graph.json", "line": i})
        if cid is None:
            b.gaps.append(f"graph edge {i} ({e.get('kind')} {e.get('a')} -> {e.get('b')}) has no claim")
        out.append((i, str(e.get("kind")), str(e.get("a")), str(e.get("b")), cid))
    return out


def project_bounds(b: Builder, atlas: Path) -> None:
    from . import bounds
    rows = bounds.load(atlas)
    if not rows:
        return
    conf = {c["s"]: cid for cid, c in b.claims.items() if c["p"] == "configures" and c["s"].startswith("dt:")}
    docs = {c["s"]: cid for cid, c in b.claims.items() if c["p"] == "documents"}
    for r in rows:
        if r.get("verdict") not in ("inside", "outside"):
            continue
        fact = f"fact:{r['record']}"
        b.add(fact, "limits", r["property"], v=r["verdict"], src={"kind": "store", "path": f"atlases/{atlas.name}/{bounds.FILE}"},
              premises=[conf.get(r["property"]), docs.get(fact)],
              extra={"record_prov": r.get("prov"), "compare": r.get("compare"), "group": r.get("group"),
                     "mapping": r.get("mapping"), "via": r.get("via")})


def _json(p: Path) -> Any:
    try:
        return common.read_json(p)
    except (OSError, ValueError):
        return None


def _jsonl(p: Path) -> list[dict]:
    try:
        return list(common.read_jsonl(p)) if p.is_file() else []
    except (OSError, ValueError):
        return []


def project(ad: Path, atlas: Path | None) -> tuple[Builder, list, list[dict], list[dict]]:
    b = Builder()
    project_netlists(b, ad)
    project_system(b, ad)
    project_records(b, ad, atlas)
    edges: list = []
    sl: list[dict] = []
    viol: list[dict] = []
    if atlas is not None:
        project_pins(b, ad, atlas)
        project_dt(b, atlas)
        project_kconfig(b, atlas)
        from . import derive
        derive.run(b, ad, atlas)
        project_bounds(b, atlas)
        from . import codeload
        codeload.project(b, ad, atlas)
        edges = project_graph(b, atlas)
        sl = _jsonl(atlas / "second_look.jsonl")
        v = _json(atlas / "violations.json") or {}
        viol = list(v.get("violations") or [])
    return b, edges, sl, viol


def build(ad: Path, atlas: Path | None, out_dir: Path | None = None, budget_rows: int = BUDGET_ROWS,
          budget_bytes: int = BUDGET_BYTES) -> dict:
    ad = Path(ad)
    out_dir = Path(out_dir) if out_dir else (atlas if atlas is not None else ad)
    t0 = time.monotonic()
    b, edges, sl, viol = project(ad, atlas)
    with open(out_dir / LOCK, "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        tmp = out_dir / f"{DB}.tmp-{os.getpid()}"
        tmp.unlink(missing_ok=True)
        con = sqlite3.connect(tmp)
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.executescript(TABLES)
        con.execute("INSERT INTO meta VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
        con.execute("INSERT INTO meta VALUES ('atlas', ?)", (atlas.name if atlas is not None else "",))
        rows = []
        srows = []
        for cid in sorted(b.claims):
            c = b.claims[cid]
            rows.append((cid, c["s"], c["p"], c["o"], c["v"], c["image"], c["prov"], c["status"], c["layer"],
                         json.dumps(c["src"], sort_keys=True), json.dumps(c["premises"]), json.dumps(c["extra"], sort_keys=True)))
            for x in c["src"]:
                srows.append((cid, x.get("kind"), x.get("path"), x.get("line"), x.get("blob"), x.get("doc"), x.get("page")))
        con.executemany("INSERT INTO claims VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        con.executemany("INSERT INTO sources VALUES (?,?,?,?,?,?,?)", srows)
        con.executemany("INSERT INTO edges VALUES (?,?,?,?,?)", edges)
        con.executemany("INSERT INTO second_look VALUES (?,?)", [(r.get("fact"), r.get("verdict")) for r in sl])
        con.executemany("INSERT INTO violations VALUES (?,?,?,?,?)",
                        [(str(v.get("id") or v.get("key") or ""), v.get("rule"), v.get("state"), v.get("severity"),
                          json.dumps(v.get("subject") or [])) for v in viol])
        con.commit()
        con.close()
        size = tmp.stat().st_size
        if len(rows) > budget_rows or size > budget_bytes:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"claims index over budget: {len(rows)} claims, {size} bytes "
                               f"(budget {budget_rows} claims, {budget_bytes} bytes)")
        os.replace(tmp, out_dir / DB)
    export(out_dir / DB, out_dir / EXPORT)
    return {"claims": len(rows), "sources": len(srows), "edges": len(edges), "bytes": size, "gaps": b.gaps,
            "seconds": round(time.monotonic() - t0, 2), "db": str(out_dir / DB)}


def connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def export(db: Path, out: Path) -> None:
    con = connect(db)
    lines = []
    for r in con.execute("SELECT * FROM claims ORDER BY id"):
        d = {k: r[k] for k in r.keys()}
        for k in ("src", "premises", "extra"):
            d[k] = json.loads(d[k]) if d[k] else None
        lines.append(json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
    con.close()
    tmp = out.with_name(out.name + f".tmp-{os.getpid()}")
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    os.replace(tmp, out)


def db_path(atlas: Path) -> Path:
    return Path(atlas) / DB


def ensure(ad: Path, atlas: Path) -> Path:
    p = db_path(atlas)
    if not p.is_file():
        build(ad, atlas)
    return p


def counts(db: Path) -> dict[str, dict[str, int]]:
    con = connect(db)
    out = {}
    for col in ("p", "prov", "status"):
        out[col] = {r[0]: r[1] for r in con.execute(f"SELECT {col}, COUNT(*) FROM claims GROUP BY {col}")}
    out["verdict"] = {r[0]: r[1] for r in con.execute("SELECT verdict, COUNT(*) FROM second_look GROUP BY verdict")}
    out["violation_state"] = {r[0]: r[1] for r in con.execute("SELECT state, COUNT(*) FROM violations GROUP BY state")}
    con.close()
    return out


def cmd_claims(args) -> int:
    from .query import current_atlas
    ad = common.atlas_dir(args.atlas_dir)
    atlas = current_atlas(ad, args.atlas)
    if atlas is None:
        print("claims: no atlas")
        return 2
    try:
        r = build(ad, atlas)
    except RuntimeError as e:
        print(f"claims: {e}")
        return 1
    print(f"{atlas.name}: {r['claims']} claims, {r['sources']} sources, {r['edges']} drawing edges, {r['bytes']} bytes, "
          f"{r['seconds']} s -> {r['db']}")
    for g in r["gaps"][:20]:
        print(f"  gap: {g}")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("claims", help="rebuild the claims index (graph.db, claims.jsonl) from the stores; the stores stay the truth")
    p.add_argument("--atlas", help="atlas id (default: current)")
    p.set_defaults(func=cmd_claims)


RANK_MARK = {"fresh": 0, "unknown": 1, "stale": 2}


def freshness(con: sqlite3.Connection, cid: str, f, seen: set[str] | None = None) -> tuple[str, str | None]:
    seen = set() if seen is None else seen
    if cid in seen or f is None or not f.known:
        return ("unknown", None) if f is None or not f.known else ("fresh", None)
    seen.add(cid)
    row = con.execute("SELECT src, premises FROM claims WHERE id = ?", (cid,)).fetchone()
    if row is None:
        return "unknown", None
    worst: tuple[str, str | None] = ("fresh", None)
    for s in json.loads(row["src"] or "[]"):
        path = str(s.get("path") or "")
        if s.get("kind") == "file" and path.startswith("fw:") and s.get("line"):
            mk = f.loc_mark(path[3:], int(s["line"]))
            if RANK_MARK[mk[0]] > RANK_MARK[worst[0]]:
                worst = mk
        elif s.get("kind") == "tu" and path.startswith("fw:"):
            mk = tu_mark(f, path[3:])
            if RANK_MARK[mk[0]] > RANK_MARK[worst[0]]:
                worst = mk
    for pid in json.loads(row["premises"] or "[]"):
        mk = freshness(con, pid, f, seen)
        if RANK_MARK[mk[0]] > RANK_MARK[worst[0]]:
            worst = mk
    return worst


def tu_mark(f, rel: str) -> tuple[str, str | None]:
    if rel not in f.files:
        return "unknown", rel
    return ("stale", rel) if rel in f.changes() else ("fresh", None)


def fw_files(con: sqlite3.Connection, cid: str, seen: set[str] | None = None) -> set[str]:
    seen = set() if seen is None else seen
    if cid in seen:
        return set()
    seen.add(cid)
    row = con.execute("SELECT src, premises FROM claims WHERE id = ?", (cid,)).fetchone()
    if row is None:
        return set()
    out = {str(s["path"])[3:] for s in json.loads(row["src"] or "[]")
           if s.get("kind") in ("file", "tu") and str(s.get("path") or "").startswith("fw:")}
    for pid in json.loads(row["premises"] or "[]"):
        out |= fw_files(con, pid, seen)
    return out
