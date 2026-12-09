from __future__ import annotations

import copy
import shutil
from pathlib import Path

from . import platformlock as PL
from .common import read_json, write_json

DIR = "platform"
INDEX = "index.json"
PLATFORM = "platform.json"
OVERLAY = "overlay.json"
VIOLATIONS = "violations.json"
CLASS = "platform"
SCHEMA = 1
SEED_SKIP = ("config", "inputs", "build", "graph.json", "violations.json", "dt.json", "in_use.json", "bindings.json",
             "MAP.md", "changes.json")
FROM_JOIN = "join"
FROM_RULES = "platform rules"
ROWS_SHOWN = 12


class PreviewError(RuntimeError):
    pass


class Stop(Exception):
    pass


def parse_sets(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items or []:
        name, sep, rev = item.partition("=")
        if not sep or not name.strip() or not rev.strip():
            raise PreviewError(f"--set {item!r}: give <west project>=<revision>")
        out[name.strip()] = rev.strip()
    return out


def now() -> str:
    from .platformbasis import now as _now
    return _now()


class Candidate:
    def __init__(self, ad: Path, primary: Path, edit: dict[str, str] | None = None,
                 fixed: tuple[dict, object] | None = None, label: str | None = None, build: bool = True):
        if not edit and fixed is None:
            raise PreviewError("a preview needs --set <west project>=<revision>")
        self.ad, self.primary, self.edit, self.fixed, self.build = ad, primary, dict(edit or {}), fixed, build
        self.label = label or " ".join(f"{k}={v}" for k, v in sorted(self.edit.items()))
        self.key: str | None = None
        self.key12: str | None = None
        self.scratch: Path | None = None
        self.report: dict = {}

    @property
    def suffix(self) -> str:
        return f"-p{self.key12}"

    def user(self, atlas_id: str) -> str:
        return f"{atlas_id}#{DIR}/{self.key12}"

    def lock(self, ad: Path, fw: Path, commit: str, topdir: Path, clones: dict[str, Path], wcfg: dict, is_head: bool):
        from . import platformbasis as PB
        if self.fixed is not None:
            lock, reader = self.fixed
            lock = copy.deepcopy(lock)
            lock["basis"] = {**lock["basis"], "candidate": {"label": self.label}}
            return lock, reader
        lock, reader = PB.resolve(ad, fw, commit, topdir, clones, wcfg, is_head, edit=self.edit)
        if lock["basis"]["kind"] == "none":
            raise PreviewError(f"nothing says which platform {commit[:12]} pins: {lock['basis'].get('why')}")
        rows = {p["name"]: p for p in lock["projects"]}
        for name, rev in self.edit.items():
            p = rows.get(name)
            if p is None:
                raise PreviewError(f"{name} is not a west project of {commit[:12]}'s platform "
                                   f"({', '.join(sorted(rows)) or 'none'})")
            if p["revision"] == rev:
                continue
            sha, how = PL.resolve_revision(PL.clone_of(name, p["path"], clones, topdir), rev)
            p.update(revision=rev, sha=sha, resolved=how,
                     status={"sha": "pinned", "tag": "pinned", "branch": "floating"}.get(how, "missing"))
            lock["problems"].append({"kind": "candidate-imports", "project": name,
                                     "why": f"basis {lock['basis']['kind']} holds no manifest to read again: the projects "
                                            f"{name} imports keep the commit's revisions"})
        lock["basis"] = {**lock["basis"], "candidate": {"label": self.label, "set": dict(self.edit)}}
        return lock, reader

    def place(self, pplan: dict) -> Path:
        self.key = PL.lock_digest(pplan["lock"])
        self.key12 = self.key[:12]
        self.scratch = Path(self.ad) / ".work" / f"{DIR}-{self.primary.name}-{self.key12}"
        if self.scratch.exists():
            shutil.rmtree(self.scratch)
        return self.scratch

    def before(self, pplan: dict, zb_build: Path | None, wt: Path, defs: list[str], cfg: dict) -> None:
        self.report = prebuild(self.ad, self.primary, pplan, zb_build, wt, defs, cfg)
        if not self.build:
            raise Stop()


def candidate_bindings(doc: dict, zname: str | None, zb: Path | None) -> tuple[dict, list[str]]:
    from . import dtprops, treehash as TH
    from .platformview import parse_binding
    if zb is None:
        return {"schema": 1, "bindings": []}, sorted({str(b.get("compatible")) for b in doc.get("bindings") or []})
    by = dtprops.Bindings(zb)
    rows, missing = [], []
    for b in doc.get("bindings") or []:
        comp = b.get("compatible")
        project, _, path = str(b.get("file") or "").partition(":")
        f = zb / path if project == zname and path else None
        if f is None or not f.is_file():
            f = by.path_of.get(str(comp))
        if f is None or not f.is_file():
            missing.append(str(comp))
            continue
        data = f.read_bytes()
        p = parse_binding(data.decode("utf-8", "replace"))
        rows.append({"compatible": comp, "file": f"{zname}:{f.relative_to(zb)}", "project": zname, "blob": TH.blob_id(data),
                     "available": True, "properties": p.get("properties") or {}, "child_binding": p.get("child_binding"),
                     "include": p.get("include") or []})
    return {"schema": 1, "bindings": rows}, sorted(set(missing))


def prebuild(ad: Path, primary: Path, pplan: dict, zb_build: Path | None, wt: Path, defs: list[str], cfg: dict) -> dict:
    from . import bindingdiff as BD, dtprops
    from .platformview import BINDINGS, bindings_doc
    stamp = read_json(primary / "atlas.json")
    doc = read_json(primary / BINDINGS) if (primary / BINDINGS).is_file() else bindings_doc(primary, stamp, ad)
    zname = (pplan.get("zephyr") or {}).get("project")
    cand, missing = candidate_bindings(doc, zname, zb_build)
    props = dtprops.check(zb_build, dtprops.board_files(wt, defs[0] if defs else None, cfg.get("app"))) if zb_build else []
    return {"bindings": BD.diff_bindings(doc, cand), "bindings_missing": missing, "properties": props}


def finding_line(v: dict, sign: str = "") -> str:
    subj = ", ".join(sorted(v.get("subject") or []))
    return f"{sign}{v['rule']} {subj}" + (f" [{v['variant']}]" if v.get("variant") else "")


def rule_findings(ad: Path, atlas: Path, stamp: dict, config: dict) -> dict:
    from . import dtprops, platform as PF, violation
    L = violation.Ledger(set())
    PF.emit(L, stamp)
    PF.emit_decoders(L, atlas)
    PF.emit_toolchain(L, stamp)
    dtprops.emit(L, stamp, ad, atlas)
    return violation.finish(L, stamp.get("id") or atlas.name, config=config)


def changed(base: dict, doc: dict) -> dict:
    ka = {v["key"]: v for v in base.get("violations") or []}
    kb = {v["key"]: v for v in doc.get("violations") or []}
    return {"added": [f"{kb[k]['severity']} {finding_line(kb[k])}" for k in sorted(set(kb) - set(ka))],
            "removed": [f"{ka[k]['severity']} {finding_line(ka[k])}" for k in sorted(set(ka) - set(kb))]}


def config_ref(c: Candidate) -> dict:
    return {"id": f"{DIR}:{c.key12}", "expr": c.label, "name": f"platform preview {c.label}", "key": c.key,
            "primary": False, "preview": True}


def seed(primary: Path, dest: Path) -> None:
    for p in sorted(primary.iterdir()):
        if p.is_file() and p.name not in SEED_SKIP and not (dest / p.name).exists():
            shutil.copyfile(p, dest / p.name)


def plain_view(ad: Path, dest: Path) -> Path:
    import os
    from . import hwview
    ad = Path(ad).resolve()
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for p in sorted(ad.iterdir()):
        if p.name in hwview.OWN or p.name.startswith("."):
            continue
        if p.is_dir():
            os.symlink(p, dest / p.name)
        else:
            shutil.copyfile(p, dest / p.name)
    if (ad / "boards").is_dir():
        shutil.copytree(ad / "boards", dest / "boards")
    write_json(dest / hwview.MARK, {"atlas_dir": str(ad), "expr": None, "key": None, "primary": False})
    return dest


def join_scratch(ad: Path, primary: Path, scratch: Path, config: dict, key12: str) -> tuple[dict, dict]:
    from . import hw, hwview, join
    seed(primary, scratch)
    stamp = read_json(primary / "atlas.json")
    quiet = lambda *a: None
    where = hwview.config_dir(ad, "p" + key12[:11])
    if hw.declared(ad):
        e, _info = hw.resolve(ad, None, stamp.get("target"))
        view = hwview.make(ad, hw.effective(ad, e), where, False)
    else:
        view = plain_view(ad, where)
    place = view / "atlases" / primary.name
    shutil.copytree(scratch, place)
    try:
        join._run(view, place, None, None, None, None, quiet, None, None, None, config=config, light=True)
        return read_json(place / "graph.json"), read_json(place / "violations.json")
    finally:
        shutil.rmtree(view, ignore_errors=True)


def merged(primary_doc: dict, doc: dict) -> dict:
    from . import rules, violation
    keep = [v for v in primary_doc.get("violations") or [] if (rules.get(v["rule"]) or {}).get("cls") != CLASS]
    out = copy.deepcopy(primary_doc)
    out["config"] = doc["config"]
    out["violations"] = keep + copy.deepcopy(doc["violations"])
    out["rules"] = [r for r in primary_doc.get("rules") or [] if r.get("cls") != CLASS] + copy.deepcopy(doc.get("rules") or [])
    return violation.recount(out)


def findings(ad: Path, primary: Path, scratch: Path, c: Candidate, log) -> dict:
    from . import violation
    pst, sst = read_json(primary / "atlas.json"), read_json(scratch / "atlas.json")
    cfg = config_ref(c)
    joined = (primary / "graph.json").is_file() and (primary / "violations.json").is_file()
    note = None
    if joined:
        try:
            g, v = join_scratch(ad, primary, scratch, cfg, c.key12)
            return {"from": FROM_JOIN, "doc": v, "base": violation.load(primary), "graph": g, "tab": v, "note": None}
        except (Exception, SystemExit) as e:
            note = f"the join of the preview failed ({type(e).__name__}: {str(e)[:200]}); the platform rules only"
            log(f"platform preview: {note}")
    doc = rule_findings(ad, scratch, sst, cfg)
    base = rule_findings(ad, primary, pst, read_json(primary / "violations.json")["config"] if joined
                         else {**cfg, "id": "primary", "expr": "primary", "name": None, "primary": True, "preview": False})
    return {"from": FROM_RULES, "doc": doc, "base": base, "graph": None,
            "tab": merged(violation.load(primary), doc) if joined else doc, "note": note}


def preview_graph(primary_graph: dict, found: dict, stamp: dict, c: Candidate) -> dict:
    from . import graph4, platformview as PV
    g = copy.deepcopy(found["graph"]) if found["graph"] is not None else graph4.upgrade(copy.deepcopy(primary_graph), found["tab"])
    pp = primary_graph.get("platform") or {}
    gp = PV.graph_platform(stamp["platform"])
    gp["timeline"] = pp.get("timeline") or []
    if "previews" in pp:
        gp["previews"] = pp["previews"]
    gp["preview"] = {"key12": c.key12, "label": c.label}
    g["platform"] = gp
    g["sw"] = PV.graph_sw(stamp["platform"])
    return g


def counts_of(doc: dict | None) -> dict:
    c = (doc or {}).get("counts") or {}
    return {k: int(c.get(k) or 0) for k in ("error", "warning", "info")}


def index_of(atlas: Path) -> dict:
    f = atlas / DIR / INDEX
    return read_json(f) if f.is_file() else {"schema": SCHEMA, "atlas": atlas.name, "previews": []}


def run(ad: Path, cfg: dict, atlas: Path, edit: dict[str, str] | None = None, fixed: tuple[dict, object] | None = None,
        label: str | None = None, build: bool = True, fetch: bool | None = None, log=print) -> dict:
    from .build import BuildError, run_build
    from .platformview import headline
    stamp = read_json(atlas / "atlas.json")
    if not stamp.get("platform"):
        raise PreviewError(f"{atlas.name} has no platform object: build it again before previewing another platform")
    c = Candidate(ad, atlas, edit=edit, fixed=fixed, label=label, build=build)
    built, why = None, None
    try:
        built = run_build(ad, cfg, stamp["commit"], log=log, fetch=fetch, candidate=c)
    except Stop:
        why = "not built (--no-build)"
    except BuildError as e:
        why = str(e)
    if c.key12 is None:
        raise PreviewError(why or "no candidate platform")
    out = atlas / DIR / c.key12
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    doc = {"schema": SCHEMA, "atlas": atlas.name, "commit": stamp["commit"], "key": c.key, "key12": c.key12,
           "label": c.label, "set": c.edit or None, "cross": fixed is not None, "at": now(),
           "before_build": c.report, "built": built is not None, "why": why, "scratch": str(c.scratch.relative_to(ad)),
           "platform": None, "headline": None, "findings_from": None, "findings": None, "counts": None, "overlay": None,
           "note": None}
    if built is not None:
        from .platform import stable
        bst = read_json(built / "atlas.json")
        found = findings(ad, atlas, built, c, log)
        doc.update(platform=stable(bst["platform"]), headline=headline(bst["platform"]), findings_from=found["from"],
                   findings=changed(found["base"], found["doc"]), counts=counts_of(found["tab"]), note=found["note"])
        write_json(out / VIOLATIONS, found["tab"])
        if (atlas / "graph.json").is_file():
            from . import graphpatch
            pg = read_json(atlas / "graph.json")
            full = preview_graph(pg, found, bst, c)
            write_json(out / OVERLAY, {"schema": 1, "atlas": atlas.name, "config": config_ref(c), "vs": "primary",
                                       **graphpatch.diff(pg, full)})
            doc["overlay"] = f"{DIR}/{c.key12}/{OVERLAY}"
    write_json(out / PLATFORM, doc)
    idx = index_of(atlas)
    row = {"key12": c.key12, "label": c.label, "set": c.edit or None, "cross": fixed is not None, "built": doc["built"],
           "why": (why or "")[:300] or None, "headline": doc["headline"], "counts": doc["counts"],
           "added": len((doc["findings"] or {}).get("added") or []), "removed": len((doc["findings"] or {}).get("removed") or []),
           "findings_from": doc["findings_from"], "file": doc["overlay"], "stale": False, "at": doc["at"]}
    idx["previews"] = [r for r in idx["previews"] if r["key12"] != c.key12] + [row]
    write_json(atlas / DIR / INDEX, idx)
    refresh_graph(atlas)
    return {**doc, "dir": out, "scratch_path": built}


def timeline_item(stamp: dict, row: dict) -> dict | None:
    if row.get("cross") or not row.get("built") or not row.get("set"):
        return None
    z = (stamp.get("platform") or {}).get("zephyr") or {}
    rev = (row["set"] or {}).get(z.get("project") or "zephyr") or row["label"]
    return {"zephyr": rev, "newest": stamp["commit"], "oldest": stamp["commit"], "date": str(row["at"])[:10], "commits": 0,
            "patches": 0, "current": False, "candidate": True, "preview": row["key12"]}


def decorate(gp: dict, atlas: Path, stamp: dict, after_join: bool = False) -> dict:
    idx = index_of(atlas)
    if not idx["previews"]:
        return gp
    if after_join:
        for r in idx["previews"]:
            r["stale"] = bool(r.get("file"))
        write_json(atlas / DIR / INDEX, idx)
    gp["previews"] = [{k: r.get(k) for k in ("key12", "label", "set", "cross", "built", "why", "headline", "counts", "added",
                                             "removed", "findings_from", "file", "stale", "at")}
                      for r in sorted(idx["previews"], key=lambda r: r["at"], reverse=True)]
    runs = [x for x in gp.get("timeline") or [] if not x.get("candidate")]
    gp["timeline"] = [t for r in gp["previews"] if (t := timeline_item(stamp, r))] + runs
    return gp


def refresh_graph(atlas: Path) -> None:
    f = atlas / "graph.json"
    if not f.is_file():
        return
    g = read_json(f)
    if not g.get("platform"):
        return
    g["platform"] = decorate(g["platform"], atlas, read_json(atlas / "atlas.json"))
    write_json(f, g)


def recorded_lock(ad: Path, atlas: Path) -> tuple[dict, object]:
    from . import platformbasis as PB
    st = read_json(atlas / "atlas.json")
    plat = st.get("platform") or {}
    rows = [r for r in PB.ledger(ad) if r.get("fw_commit") == st.get("commit") and r.get("lock")
            and (r.get("lock_key") == plat.get("lock_key") or r.get("key") == plat.get("key"))]
    if not rows:
        raise PreviewError(f"the platform ledger holds no lock for {atlas.name}: its platform cannot be rebuilt "
                           "(build it again to record one)")
    return rows[-1]["lock"], lambda p: PB.kept_patch(ad, p.get("sha256"))


def measured(va: dict, vb: dict, vx: dict) -> dict[str, list[str]]:
    ka = {v["key"]: v for v in va.get("violations") or []}
    kb = {v["key"]: v for v in vb.get("violations") or []}
    kx = {v["key"] for v in vx.get("violations") or []}
    bins: dict[str, list[str]] = {"platform": [], "firmware": [], "both": [], "unattributed": []}
    for key in sorted(set(ka) ^ set(kb)):
        v = kb.get(key) or ka[key]
        side = "firmware" if (key in kx) == (key in kb) else "platform"
        bins[side].append(finding_line(v, "+" if key in kb else "-"))
    return bins


def isolate(ad: Path, cfg: dict, A: Path, B: Path, fetch: bool | None = None, log=print) -> dict:
    from . import violation
    lock = recorded_lock(ad, A)
    res = run(ad, cfg, B, fixed=lock, label=f"platform of {A.name}", fetch=fetch, log=log)
    base = {"atlas": B.name, "platform_of": A.name, "key12": res["key12"], "dir": f"{DIR}/{res['key12']}"}
    if not res["built"]:
        return {**base, "isolated": False, "why": res["why"], "bins": None, "findings_from": None}
    X = res["scratch_path"]
    if res["findings_from"] == FROM_JOIN and violation.load(A) is not None:
        docs = [violation.load(A), violation.load(B), read_json(res["dir"] / VIOLATIONS)]
        source = FROM_JOIN
    else:
        cref = {"id": "isolate", "expr": "isolate", "name": None, "key": res["key"], "primary": False, "preview": True}
        docs = [rule_findings(ad, p, read_json(p / "atlas.json"), cref) for p in (A, B, X)]
        source = FROM_RULES
    return {**base, "isolated": True, "why": None, "bins": measured(*docs), "findings_from": source}


def render(doc: dict) -> list[str]:
    from .dtprops import sentence
    L = [f"platform preview of {doc['atlas']} on {doc['label']} (platform {doc['key12']})"]
    bb = doc.get("before_build") or {}
    if bb:
        L.append("before building:")
        for b in bb.get("bindings") or []:
            L.append(f"  binding {b['compatible']}: `{b['property']}` {b['change']}" + (f" to {b['to']}" if b.get("to") else "")
                     + (" (matched by name)" if b.get("inferred") else ""))
        for comp in bb.get("bindings_missing") or []:
            L.append(f"  binding {comp}: not found in the candidate's dts/bindings")
        for f in bb.get("properties") or []:
            L.append(f"  {f['rule']}: {sentence(f)}")
        if not any(bb.get(k) for k in ("bindings", "bindings_missing", "properties")):
            L.append("  no binding the image reads changed; no property the board sets is deprecated or undeclared")
    if not doc["built"]:
        L.append(f"build: {doc['why']}")
    else:
        L.append(f"build: {doc['headline']}")
        f = doc["findings"] or {}
        L.append(f"findings ({doc['findings_from']}), against the atlas as built: {len(f.get('added') or [])} new, "
                 f"{len(f.get('removed') or [])} gone" + (f"; {doc['note']}" if doc.get("note") else ""))
        for k, sign in (("added", "+"), ("removed", "-")):
            rows = f.get(k) or []
            L += [f"  {sign} {x}" for x in rows[:ROWS_SHOWN]]
            if len(rows) > ROWS_SHOWN:
                L.append(f"  … {len(rows) - ROWS_SHOWN} more")
    L.append(f"wrote {doc['atlas']}/{DIR}/{doc['key12']}/" + (" (overlay.json: the tab's preview configuration)"
                                                              if doc.get("overlay") else ""))
    return L


def cmd_preview(args) -> int:
    import sys
    from .build import resolve_atlas, resolve_atlas_dir, target_config
    from .query import current_atlas
    ad = resolve_atlas_dir(args)
    ref = args.atlas or args.target
    atlas = resolve_atlas(ad, ref) if ref else current_atlas(ad, None)
    if atlas is None:
        print("platform preview: no atlas to preview against (build one first)", file=sys.stderr)
        return 2
    cfg = target_config(ad, read_json(atlas / "atlas.json")["target"])
    try:
        doc = run(ad, cfg, atlas, edit=parse_sets(args.set), build=not args.no_build, fetch=True if args.fetch else None)
    except PreviewError as e:
        print(f"platform preview: {e}", file=sys.stderr)
        return 2
    print("\n".join(render(doc)))
    return 0 if doc["built"] or args.no_build else 1


def register(ps) -> None:
    p = ps.add_parser("preview", help="build the atlas's commit on a candidate platform (`--set zephyr=v4.5.0`) from the "
                                      "store, without moving the workspace: binding differences and undeclared properties "
                                      "before building, then the findings that differ")
    p.add_argument("target", nargs="?")
    p.add_argument("--set", action="append", default=[], metavar="PROJECT=REVISION",
                   help="a west project of the commit's platform and the revision to try (repeatable)")
    p.add_argument("--atlas", help="the atlas to preview against (default: the target's current one)")
    p.add_argument("--no-build", action="store_true", help="stop after the checks made before building")
    p.add_argument("--fetch", action="store_true", help="fetch a revision no local clone has into the atlas's own cache")
    p.set_defaults(func=cmd_preview)
