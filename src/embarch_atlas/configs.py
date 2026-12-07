"""The configuration driver: after the primary's join, the star of other configurations, each joined on its own view
with the firmware passes reused, written as a patch of the primary's `graph.json` and its own `violations.json`.

The star: the primary, every named configuration, every unit's, the primary with each confirmed rework switched, the
primary with each other variant, the base of each of these, and each revision bare. Deduplicated by content key, capped
at `[hardware] max_configs` (24), named and unit configurations first; a proposed rework's preview is computed only on
request (`config build`).
"""
from __future__ import annotations

import functools
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

from embarch_atlas import boardfiles, graph4, graphpatch, hw, hwview, overlay, rules
from embarch_atlas.common import read_json, write_json
from embarch_atlas.overlay import Expr

MAX_DEFAULT = 24
PRIORITY = ("primary", "base-primary", "named", "unit", "switch", "base", "variant", "revision", "asked")
SEED_SKIP = ("config", "inputs", "build", "graph.json", "violations.json")


def max_configs(ad: Path) -> int:
    try:
        from embarch_atlas.build import load_toml
        return int(((load_toml(Path(ad)).get("hardware") or {}).get("max_configs")) or MAX_DEFAULT)
    except (OSError, ValueError, TypeError):
        return MAX_DEFAULT


def star(ad: Path, primary: Expr, info: dict) -> list[dict]:
    out: list[dict] = [{"expr": primary, "why": "primary", "id": info["id"], "name": info.get("name")}]
    b = hw.base(primary)
    if b:
        out.append({"expr": b, "why": "base-primary", "id": None, "name": None})
    for c in hw.configs(ad):
        try:
            out.append({"expr": hw.resolve(ad, c["id"])[0], "why": "named", "id": c["id"], "name": c.get("name")})
        except hw.ConfigError:
            continue
    for u in hw.units(ad):
        try:
            out.append({"expr": hw.resolve(ad, u["id"])[0], "why": "unit", "id": u["id"], "name": u.get("name")})
        except hw.ConfigError:
            continue
    for lab, rev, rws in primary.boards:
        for r in hw.reworks(ad, lab):
            slug = r["id"].split(":")[2]
            if r.get("base") != rev or r.get("status") == "proposed":
                continue
            on = set(rws) ^ {slug}
            out.append({"expr": primary.with_reworks(lab, sorted(on)), "why": "switch", "id": None, "name": None})
    for v in hw.variants_doc(ad).get("variants") or []:
        slug = v["id"].split(":", 1)[1]
        e = primary.with_variant(None if v["id"] == hw.default_variant(ad) else slug)
        out.append({"expr": e, "why": "variant", "id": None, "name": None})
    for item in list(out):
        bb = hw.base(item["expr"])
        if bb:
            out.append({"expr": bb, "why": "base", "id": None, "name": None})
    for lab in boardfiles.labels(ad):
        for rev in boardfiles.revisions(ad, lab):
            e = Expr(tuple(sorted((x, rev if x == lab else r, ()) for x, r, _ in primary.base().boards)), primary.variant)
            out.append({"expr": e, "why": "revision", "id": None, "name": None})
    return out


def plan(ad: Path, primary: Expr, info: dict, cap: int | None = None) -> tuple[list[dict], list[str]]:
    seen_expr, seen_key, rows, refused = set(), {}, [], []
    for item in sorted(star(ad, primary, info), key=lambda x: PRIORITY.index(x["why"])):
        expr = overlay.canon(item["expr"])
        if expr in seen_expr:
            continue
        seen_expr.add(expr)
        bad = hw.refusals(ad, item["expr"])
        if bad:
            refused.append(f"{expr}: {'; '.join(bad)}")
            continue
        eff = hw.effective(ad, item["expr"])
        if eff["key"] in seen_key:
            continue
        seen_key[eff["key"]] = expr
        named = next((c for c in hw.configs(ad) if c["expr"] == expr), None)
        cid = item["id"] or (named["id"] if named else expr)
        rows.append({**item, "eff": eff, "id": cid, "name": item["name"] or (named.get("name") if named else None),
                     "why": "base" if item["why"] == "base-primary" else item["why"]})
    cap = cap or max_configs(ad)
    keep, skipped = rows[:cap], [overlay.canon(r["expr"]) for r in rows[cap:]]
    return keep, skipped + [f"refused {r}" for r in refused]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "-"


@functools.lru_cache(maxsize=1)
def code_key() -> str:
    h = hashlib.sha256()
    for p in sorted(Path(__file__).resolve().parent.glob("*.py")):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()[:16]


def result_key(ad: Path, atlas: Path, eff: dict) -> str:
    parts = {"key": eff["key"], "rules": rules.version(), "code": code_key(), "expr": eff["expr"]}
    for name in ("atlas.json", "dt.json", "in_use.json", "flow.json"):
        parts[f"atlas/{name}"] = _sha(atlas / name)
    for p in sorted(Path(ad).glob("*.json")) + sorted(Path(ad).glob("*.toml")) + sorted((Path(ad) / "boards").glob("*.json")):
        parts[str(p.relative_to(ad))] = _sha(p)
    for lab in boardfiles.labels(ad):
        rev = (eff["boards"].get(lab) or {}).get("rev")
        d = boardfiles.rev_dir(ad, lab, rev) if lab in eff["boards"] else None
        for p in sorted(d.glob("*.json")) if d else []:
            if p.name not in hwview.EFFECTIVE:
                parts[f"boards/{lab}/{p.name}"] = _sha(p)
    inp = atlas / "inputs.json"
    if inp.is_file():
        rec = read_json(inp)
        parts["docs"] = json.dumps([rec.get("docs"), rec.get("sources")], sort_keys=True)
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def seed(atlas: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for p in sorted(atlas.iterdir()):
        if p.name in SEED_SKIP:
            continue
        if p.is_file():
            shutil.copyfile(p, dest / p.name)


def join_config(ad: Path, atlas: Path, row: dict, code: dict, log=print) -> tuple[dict, dict, float]:
    """Join one configuration on its own view. -> (its full graph, its violations, seconds)."""
    from embarch_atlas import join
    t0 = time.time()
    eff = row["eff"]
    rk = result_key(ad, atlas, eff)
    cache = Path(ad) / hw.CACHE / "config" / rk[:16]
    if (cache / "graph.json").is_file() and (cache / "violations.json").is_file():
        return read_json(cache / "graph.json"), read_json(cache / "violations.json"), time.time() - t0
    view = hwview.make(ad, eff, hwview.config_dir(ad, eff["key"]), False)
    scratch = view / "atlases" / atlas.name
    seed(atlas, scratch)
    config = {"id": row["id"], "expr": eff["expr"], "name": row.get("name"), "key": eff["key"], "primary": False,
              "preview": eff["preview"]}
    join._run(view, scratch, None, None, None, None, lambda *a: None, None, None, None, config=config, code=code, light=True)
    g, v = read_json(scratch / "graph.json"), read_json(scratch / "violations.json")
    cache.mkdir(parents=True, exist_ok=True)
    write_json(cache / "graph.json", g)
    write_json(cache / "violations.json", v)
    shutil.rmtree(view, ignore_errors=True)
    return g, v, time.time() - t0


GEOMETRY = ("w", "h", "home", "origin", "zones", "lanes", "levels")
BOX = ("x", "y", "w", "h", "head")


def pin_layout(primary: dict, g: dict) -> dict:
    """Every address the primary draws keeps the primary's place in this configuration; a part only this configuration
    has keeps its offset inside its group's box. The layout is the primary's, so nothing moves on a switch."""
    pm, m = primary.get("map") or {}, g.get("map") or {}
    if not pm or not m:
        return g
    for k in GEOMETRY:
        if k in pm:
            m[k] = pm[k]
    pfp = {f["id"]: f for f in pm.get("footprints") or []}
    own = {f["id"]: dict(f) for f in m.get("footprints") or []}
    for f in m.get("footprints") or []:
        if f["id"] in pfp:
            for k in BOX:
                if k in pfp[f["id"]]:
                    f[k] = pfp[f["id"]][k]
    plinks = {x["id"]: x for x in pm.get("links") or []}
    m["links"] = [plinks.get(x["id"], x) for x in m.get("links") or []]
    psch = (pm.get("pos") or {}).get("sch") or {}
    sch = (m.get("pos") or {}).get("sch") or {}
    for i in list(sch):
        if i in psch:
            sch[i] = psch[i]
    boxes = {f["id"]: f for f in m.get("footprints") or []}
    pnodes = {n["id"]: n for n in primary.get("nodes") or [] if "x" in n}
    for n in g.get("nodes") or []:
        if "x" not in n:
            continue
        if n["id"] in pnodes:
            n["x"], n["y"] = pnodes[n["id"]]["x"], pnodes[n["id"]]["y"]
        elif n["id"] in sch and sch[n["id"]].get("in") in boxes:
            at, box, was = sch[n["id"]], boxes[sch[n["id"]]["in"]], own.get(sch[n["id"]]["in"])
            if was:
                n["x"], n["y"] = round(box["x"] + n["x"] - was["x"], 1), round(box["y"] + n["y"] - was["y"], 1)
            else:
                n["x"], n["y"] = round(box["x"] + at["x"], 1), round(box["y"] + at["y"], 1)
    m["moved"] = {"ids": [], "mode": "none", "reason": None}
    return g


VARY_FIELDS = ("value", "mpn", "dni")


def varies(rows: list[dict], graphs: dict[str, dict], primary_expr: str) -> dict[str, list[list[str]]]:
    """Per entity the configurations in which its node differs from the primary's: [who, what, cite]. A single-switch
    configuration names its rework; any other names itself."""
    base = {n["id"]: n for n in graphs[primary_expr].get("nodes") or []}
    out: dict[str, list[list[str]]] = {}
    pe = next(r["expr"] for r in rows if r["eff"]["expr"] == primary_expr)
    for row in rows:
        expr = row["eff"]["expr"]
        if expr == primary_expr:
            continue
        flip = sorted(set(row["expr"].reworks()) ^ set(pe.reworks()))
        who = flip[0] if row["why"] == "switch" and len(flip) == 1 else row["id"]
        nodes = {n["id"]: n for n in graphs[expr].get("nodes") or []}
        for i in sorted(set(base) | set(nodes)):
            a, b = base.get(i), nodes.get(i)
            if a is None or b is None:
                what = "absent" if b is None else "only here"
            else:
                diffs = [f"{f} {a.get(f)} -> {b.get(f)}" for f in VARY_FIELDS if a.get(f) != b.get(f)]
                if not diffs:
                    continue
                what = "; ".join(diffs)
            out.setdefault(i, []).append([who, what, ""])
    return out


def decorate(g: dict, vary: dict[str, list[list[str]]]) -> dict:
    for i, row in (g.get("near") or {}).items():
        if isinstance(row, dict) and i in vary:
            row["varies"] = vary[i]
    return g


def config_ref(row: dict) -> dict:
    eff = row["eff"]
    return {"id": row["id"], "expr": eff["expr"], "name": row.get("name"), "key": eff["key"], "primary": row["why"] == "primary",
            "preview": eff["preview"]}


def write_files(atlas: Path, row: dict, primary_graph: dict, full: dict, viol: dict, primary_expr: str,
                with_full: bool = False) -> str:
    key12 = row["eff"]["key"][:12]
    out = atlas / "config" / key12
    p = graphpatch.diff(primary_graph, full)
    if with_full:
        write_json(out / "graph.full.json", full)
    write_json(out / "overlay.json", {"schema": 1, "atlas": atlas.name, "config": config_ref(row), "vs": primary_expr, **p})
    write_json(out / "violations.json", viol)
    return f"config/{key12}"


def after_primary(ad: Path, atlas: Path, primary: Expr, eff: dict, config: dict, code: dict, log=print,
                  asked: list[str] | None = None, full: bool = False) -> dict:
    """Compute the star and write `config/index.json`, each configuration's `overlay.json` and `violations.json`."""
    from embarch_atlas import violation
    info = {"id": config["id"], "name": config.get("name")}
    rows, skipped = plan(ad, primary, info)
    for text in asked or []:
        e, inf = hw.resolve(ad, text)
        if overlay.canon(e) not in {r["eff"]["expr"] for r in rows}:
            rows.append({"expr": e, "why": "asked", "id": inf["id"], "name": inf.get("name"), "eff": hw.effective(ad, e)})
    if rows and rows[0]["why"] == "primary":
        rows[0]["eff"] = eff
    primary_graph = read_json(atlas / "graph.json")
    results: dict[str, tuple[dict, dict]] = {}
    costs = []
    for row in rows:
        if row["why"] == "primary":
            results[row["eff"]["key"]] = (primary_graph, read_json(atlas / "violations.json"))
            continue
        g, v, sec = join_config(ad, atlas, row, code, log)
        results[row["eff"]["key"]] = (pin_layout(primary_graph, g), v)
        costs.append(sec)
    by_expr = {r["eff"]["expr"]: r for r in rows}
    compared = violation.compare_all(ad, rows, results, by_expr, primary_expr=eff["expr"])
    compared[eff["key"]]["skipped"] = list(skipped)
    index_rows = []
    for row in rows:
        b = hw.base(row["expr"])
        index_rows.append({"id": row["id"], "expr": row["eff"]["expr"], "name": row.get("name"), "key": row["eff"]["key"],
                           "dir": f"config/{row['eff']['key'][:12]}", "base": overlay.canon(b) if b else None, "why": row["why"]})
    index = {"schema": 1, "atlas": atlas.name, "primary": config["id"], "configs": index_rows, "skipped": skipped}
    docs = {r["eff"]["expr"]: compared[r["eff"]["key"]] for r in rows}
    vary = varies(rows, {r["eff"]["expr"]: results[r["eff"]["key"]][0] for r in rows}, eff["expr"])
    graphs = {}
    for row in rows:
        k = row["eff"]["key"]
        bar = graph4.hardware_bar(ad, row["expr"], config_ref(row), index, docs, eff["expr"])
        graphs[k] = decorate(graph4.upgrade(results[k][0], compared[k], bar), vary)
    primary_graph = graphs[eff["key"]]
    write_json(atlas / "graph.json", primary_graph)
    write_json(atlas / "violations.json", compared[eff["key"]])
    for row in rows:
        write_files(atlas, row, primary_graph, graphs[row["eff"]["key"]], compared[row["eff"]["key"]], eff["expr"], full)
    write_json(atlas / "config" / "index.json", index)
    if log:
        n = len(costs)
        log(f"join: {len(rows)} hardware configuration(s), {n} computed beside the primary"
            + (f" in {sum(costs):.1f} s ({sum(costs) / n:.2f} s each)" if n else "")
            + (f"; skipped past the cap of {max_configs(ad)}: {', '.join(skipped)}" if skipped else ""))
    return index


def load_index(atlas: Path) -> dict | None:
    p = Path(atlas) / "config" / "index.json"
    return read_json(p) if p.is_file() else None


def config_graph(atlas: Path, ident: str) -> tuple[dict, dict] | None:
    """A computed configuration's full graph and violations, by id, expression or key12."""
    idx = load_index(atlas)
    if not idx:
        return None
    row = next((c for c in idx["configs"] if ident in (c["id"], c["expr"], c["key"][:12], c["key"])), None)
    if row is None:
        return None
    primary = read_json(Path(atlas) / "graph.json")
    ov = read_json(Path(atlas) / row["dir"] / "overlay.json")
    return graphpatch.apply(primary, ov), read_json(Path(atlas) / row["dir"] / "violations.json")


def diff(ad: Path, atlas: Path, a: str, b: str) -> list[str]:
    ea, eb = hw.resolve(ad, a)[0], hw.resolve(ad, b)[0]
    fa, fb = hw.effective(ad, ea), hw.effective(ad, eb)
    L = [f"config diff {fa['expr']} -> {fb['expr']}" + ("  (the same hardware: one content key)" if fa["key"] == fb["key"] else "")]
    from embarch_atlas import boarddiff
    for lab in sorted(set(fa["boards"]) | set(fb["boards"])):
        if lab not in fa["boards"] or lab not in fb["boards"]:
            L.append(f"  board {lab}: only in {'b' if lab in fb['boards'] else 'a'}")
            continue
        d = boarddiff.diff_netlists(fa["boards"][lab]["netlist"], fb["boards"][lab]["netlist"])
        na, nb = fa["boards"][lab]["netlist"]["components"], fb["boards"][lab]["netlist"]["components"]
        L += [f"  {lab}: part {r} only in {fa['expr']}" for r in d["parts_pdf_only"]]
        L += [f"  {lab}: part {r} only in {fb['expr']}" for r in d["parts_cad_only"]]
        L += [f"  {lab}: {c['ref']} {c['field']} {c['pdf']} -> {c['cad']}" for c in d["parts_changed"]]
        L += [f"  {lab}: {r} {'not fitted' if nb[r].get('dni') else 'fitted'}" for r in sorted(set(na) & set(nb))
              if bool(na[r].get("dni")) != bool(nb[r].get("dni"))]
        L += [f"  {lab}: {p['pin']} {p['pdf']} -> {p['cad']}" for p in d["pin_nets"]]
        L += [f"  {lab}: {p} leaves its net" for p in d["pins_pdf_only"]]
        L += [f"  {lab}: {p} joins a net" for p in d["pins_cad_only"]]
    va, vb = config_graph(atlas, fa["expr"]) or config_graph(atlas, a), config_graph(atlas, fb["expr"]) or config_graph(atlas, b)
    if va and vb:
        ka = {x["key"]: x for x in va[1]["violations"] if x["state"] not in ("fixed",)}
        kb = {x["key"]: x for x in vb[1]["violations"] if x["state"] not in ("fixed",)}
        L += [f"  violation only in {fa['expr']}: {k} ({ka[k]['severity']})" for k in sorted(set(ka) - set(kb))]
        L += [f"  violation only in {fb['expr']}: {k} ({kb[k]['severity']})" for k in sorted(set(kb) - set(ka))]
    else:
        L.append("  violations: one side is not computed (`embarch-atlas config build`)")
    return L


def cmd_config(args) -> int:
    from embarch_atlas.build import resolve_atlas, resolve_atlas_dir
    from embarch_atlas.query import current_atlas
    ad = resolve_atlas_dir(args)
    atlas = resolve_atlas(ad, args.atlas) if args.atlas else current_atlas(ad, None)
    try:
        if args.action == "build":
            from embarch_atlas import join
            join.run(ad, atlas, log=print, asked=list(args.expr or []), full_configs=args.full)
            return 0
        if args.action == "diff":
            if len(args.expr or []) != 2:
                print("config diff: give two configurations", file=sys.stderr)
                return 2
            print("\n".join(diff(ad, atlas, args.expr[0], args.expr[1])))
            return 0
        idx = load_index(atlas)
        if not idx:
            print(f"{atlas.name}: no configuration computed (one hardware configuration, or no join since it was declared)")
            return 0
        for c in idx["configs"]:
            v = read_json(atlas / c["dir"] / "violations.json")["counts"]
            print(f"{c['id']:28} {c['expr']:36} {c['why']:9} live {v['error']}e {v['warning']}w {v['info']}i  fixed {v['fixed']}")
        for s in idx["skipped"]:
            print(f"skipped: {s}")
        return 0
    except hw.ConfigError as e:
        print(f"config: {e}", file=sys.stderr)
        return 2


def register(sub, groups) -> None:
    p = sub.add_parser("config", help="the computed hardware configurations: list, build one on request, diff two")
    p.add_argument("action", nargs="?", choices=["list", "build", "diff"], default="list")
    p.add_argument("expr", nargs="*", help="build: configurations to compute beside the star; diff: the two to compare")
    p.add_argument("--atlas", help="atlas id or dir (default: the current target's)")
    p.add_argument("--full", action="store_true", help="build: also write each configuration's whole graph.full.json")
    p.set_defaults(func=cmd_config)
