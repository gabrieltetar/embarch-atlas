from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from . import platformlock as PL
from . import treehash as TH

SCHEMA = 1
UPSTREAM_ZEPHYR = "zephyrproject-rtos/zephyr"
CONFIG_KEYS = ("manifest.path", "manifest.file", "zephyr.base", "manifest.group-filter")
IMAGE = "application"
MOVED = "moved during the build"
HASHED = ("pinned",)
STORE_ROUTE = "west-z"


def west_config(west: str, topdir: Path) -> dict:
    out = {}
    for k in CONFIG_KEYS:
        try:
            r = subprocess.run([west, "config", k], cwd=topdir, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0 and r.stdout.strip():
            out[k] = r.stdout.strip()
    return out


def clones_of(projects: list[dict]) -> dict[str, Path]:
    return {p["name"]: Path(p["abspath"]) for p in projects if p.get("cloned") and (Path(p["abspath"]) / ".git").exists()}


def _digest(rows) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def zephyr_name(lock: dict, topdir: Path, zb: Path | None) -> str | None:
    if zb is not None:
        for p in lock["projects"]:
            if (topdir / p["path"]).resolve() == zb.resolve():
                return p["name"]
    return "zephyr" if any(p["name"] == "zephyr" for p in lock["projects"]) else None


def parse_version(text: str) -> str | None:
    vals = dict(re.findall(r"^\s*(VERSION_MAJOR|VERSION_MINOR|PATCHLEVEL|EXTRAVERSION)\s*=\s*(\S*)\s*$", text, re.M))
    if "VERSION_MAJOR" not in vals:
        return None
    v = f"{vals['VERSION_MAJOR']}.{vals.get('VERSION_MINOR', '0')}.{vals.get('PATCHLEVEL', '0')}"
    return v + (f"-{vals['EXTRAVERSION']}" if vals.get("EXTRAVERSION") else "")


def zephyr_identity(p: dict | None, clone: Path | None, zb: Path | None) -> dict:
    version = describe = None
    if p and clone and p.get("sha"):
        data = PL.show(clone, p["sha"], "VERSION")
        version = parse_version(data.decode("utf-8", "replace")) if data else None
        if p.get("resolved") == "tag":
            describe = p["revision"]
        else:
            rc, out = PL.git_read(clone, "describe", "--tags", "--always", "--abbrev=12", p["sha"])
            describe = out.decode().strip() if rc == 0 else None
    elif zb is not None and (zb / "VERSION").is_file():
        version = parse_version((zb / "VERSION").read_text(encoding="utf-8", errors="replace"))
    url = (p or {}).get("url") or ""
    upstream = not url or url.rstrip("/").removesuffix(".git").endswith(UPSTREAM_ZEPHYR)
    fork = None if upstream else {"url": url, "revision": (p or {}).get("revision")}
    return {"project": (p or {}).get("name"), "version": version, "describe": describe, "fork": fork, "distribution": None}


def plan(ad: Path, fw_checkout: Path, commit: str, topdir: Path, west: str, projects: list[dict], zb: Path | None,
         scratch: Path | None = None, candidate=None) -> dict:
    from . import platformbasis as PB
    wcfg = west_config(west, topdir)
    clones = clones_of(projects)
    is_head = PL.rev_parse(fw_checkout, "HEAD") == commit
    if candidate is None:
        lock, reader = PB.resolve(ad, fw_checkout, commit, topdir, clones, wcfg, is_head)
    else:
        lock, reader = candidate.lock(ad, fw_checkout, commit, topdir, clones, wcfg, is_head)
    rows = []
    for lp in lock["projects"]:
        row = {"name": lp["name"], "path": lp["path"], "root": Path(lp["path"]).name, "revision": lp["revision"],
               "sha": lp.get("sha"), "lock_status": lp["status"], "patches": lp["patches"], "url": lp.get("url")}
        clone = PL.clone_of(lp["name"], lp["path"], clones, topdir)
        row["clone"] = str(clone) if clone else None
        if lp["status"] in HASHED and clone is not None and PL.rev_parse(clone, lp["sha"]):
            patches = [{**x, "data": reader(x) or b""} for x in lp["patches"]]
            for x in patches:
                if x["data"]:
                    PB.keep_patch(ad, x["data"])
            exp = TH.expected_state(clone, lp["sha"], patches, scratch_root=scratch)
            ws = TH.workspace_state(clone)
            listed = {q for x in patches for q in TH.touched_paths(x["data"], TH.apply_options(x["apply"]))}
            v = TH.verdict(exp, ws, lp["sha"], listed)
            if PB.firmness(lock["basis"]) == "partial" and v["status"] == "differs" and v["kind"] != "revision":
                v = {"status": "unverified", "kind": None, "paths": [],
                     "why": "the recorded pairing holds no patch list, so only the revision is checked"}
            row.update(expected=exp, workspace=ws, verdict=v, patch_data=patches)
        elif lp["status"] in ("missing",) + HASHED:
            ws = TH.workspace_state(clone) if clone is not None else None
            what = (lp.get("sha") or lp["revision"])[:12]
            row.update(expected=None, workspace=ws, lock_status="missing",
                       verdict={"status": "differs", "kind": "revision", "paths": [],
                                "why": f"{what} is not in {'the clone' if clone else 'any local clone'}"})
        rows.append(row)
    pinned = {r["name"] for r in rows}
    fw_real = fw_checkout.resolve()
    for wp in projects:
        ap = Path(wp["abspath"]).resolve()
        if (wp["name"] in pinned or ap == fw_real or not wp.get("cloned") or wp.get("revision") == "HEAD"
                or lock["basis"]["kind"] == "none"):
            continue
        try:
            rel = str(ap.relative_to(topdir.resolve()))
        except ValueError:
            rel = str(ap)
        rows.append({"name": wp["name"], "path": rel, "root": ap.name, "revision": wp.get("revision") or "", "sha": None,
                     "lock_status": "unpinned", "patches": [], "clone": str(ap)})
    zname = zephyr_name(lock, topdir, zb)
    zrow = next((r for r in lock["projects"] if r["name"] == zname), None)
    return {"lock": lock, "rows": rows, "config": wcfg, "reader": reader, "zephyr": zephyr_identity(
        zrow, PL.clone_of(zname, zrow["path"], clones, topdir) if zrow else None, zb)}


def failed_patches(p: dict) -> list[dict]:
    return [{"project": r["name"], **r["expected"]["failed"]} for r in p["rows"]
            if r.get("expected") and r["expected"].get("failed")]


def store_candidates(p: dict) -> list[dict]:
    return [r for r in p["rows"] if r["lock_status"] in HASHED and (r.get("verdict") or {}).get("status") == "differs"
            and (r.get("expected") or {}).get("tree") and r.get("clone")]


def store_of(fw: Path, cfg: dict) -> Path:
    from . import modstore as MS
    return MS.product_store(fw, (cfg.get("platform") or {}).get("cache"))


def _from_cache(p: dict, r: dict, store: Path, sha: str, ad: Path) -> None:
    from . import modstore as MS
    repo = MS.objects_repo(store, r["name"])
    patches = [{**x, "data": p["reader"](x) or b""} for x in r["patches"]]
    exp = TH.expected_state(repo, sha, patches, scratch_root=ad / ".work")
    if exp["tree"] is None:
        why = exp.get("unverified") or (f"patch {exp['failed']['patch']} does not apply" if exp.get("failed") else "no tree")
        raise MS.StoreError(f"{r['name']} at {sha[:12]} from the atlas's cache: {why}")
    r.update(sha=sha, lock_status="pinned", expected=exp, patch_data=patches, source=str(repo),
             verdict={"status": "differs", "kind": "revision", "paths": [],
                      "why": f"{r['revision']} is in no local clone; built from the atlas's cache"})
    lp = next(x for x in p["lock"]["projects"] if x["name"] == r["name"])
    lp.update(sha=sha, status="pinned", resolved="fetched")
    if (p.get("zephyr") or {}).get("project") == r["name"]:
        p["zephyr"] = zephyr_identity(lp, repo, None)


def route_through_store(p: dict, fw: Path, cfg: dict, ad: Path, log, fetch: bool = False,
                        hint: str = "") -> tuple[dict, str, list[dict]]:
    from . import modstore as MS
    from . import platformroute as PR
    cands = store_candidates(p)
    missing = [r for r in p["rows"] if r["lock_status"] == "missing" and r.get("url") and r.get("verdict")]
    if not cands and not missing:
        return {}, "in-place", []
    try:
        rec = PR.recorded()
    except PR.RouteMissing as e:
        log(f"warning: {e}; building in place, so the atlas is mixed")
        return {}, "in-place", []
    if rec["route"] != STORE_ROUTE:
        log(f"warning: the recorded route {rec['route']} is not one the atlas builds by; building in place")
        return {}, "in-place", []
    store = store_of(fw, cfg)
    fetched = []
    for r in missing:
        want = r.get("sha") or r["revision"]
        sha = MS.cached_commit(store, r["name"], want)
        if not sha and fetch:
            sha = MS.fetch(store, r["name"], r["url"], want)
            fetched.append({"project": r["name"], "revision": r["revision"], "sha": sha, "from": r["url"],
                            "into": f"objects/{r['name']}.git"})
            log(f"platform: fetched {r['name']} {r['revision']} ({sha[:12]}) from {r['url']} into the atlas's cache")
        if not sha:
            r["verdict"] = {**r["verdict"], "why": f"{want[:12]} is in no local clone; fetch it into the atlas's cache with: {hint}"}
            log(f"platform: {r['name']} {r['revision']} is in no local clone and fetching is off: {hint}")
            continue
        _from_cache(p, r, store, sha, ad)
        cands.append(r)
    swap = {}
    for r in cands:
        e = MS.materialize(store, r["name"], Path(r["path"]).name, Path(r.get("source") or r["clone"]), r["sha"],
                           r.get("patch_data") or [], scratch=ad / ".work")
        swap[r["name"]] = {**e, "store": store}
        log(f"platform: {r['name']} from the store, {e['entry']}" + ("" if e["made"] else " (already there)"))
    return swap, "store" if swap else "in-place", fetched


def swapped_base(p: dict, swap: dict, zb: Path | None) -> Path | None:
    name = (p.get("zephyr") or {}).get("project")
    return Path(swap[name]["path"]) if name in swap else zb


def swap_modules(mods: list[str], p: dict, swap: dict, topdir: Path) -> list[str]:
    if not swap:
        return mods
    by_path = {str((topdir / r["path"]).resolve()): str(swap[r["name"]]["path"]) for r in p["rows"] if r["name"] in swap}
    out = [by_path.get(str(Path(m).resolve()), m) for m in mods]
    zname = (p.get("zephyr") or {}).get("project")
    for name, e in swap.items():
        if name != zname and str(e["path"]) not in out and (Path(e["path"]) / "zephyr").is_dir():
            out.insert(len(out) - 1 if out else 0, str(e["path"]))
    return out


def build_version(p: dict) -> str | None:
    name = (p.get("zephyr") or {}).get("project")
    row = next((r for r in p["rows"] if r["name"] == name), None)
    src = (row or {}).get("source") or (row or {}).get("clone")
    if not row or not src or not row.get("sha"):
        return None
    rc, out = PL.git_read(Path(src), "describe", "--abbrev=12", "--always", row["sha"])
    return out.decode().strip() or None if rc == 0 else None


def _cache_value(zdir: Path, key: str) -> str | None:
    for d in (zdir, zdir.parent):
        cc = d / "CMakeCache.txt"
        if cc.is_file():
            for line in cc.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith(f"{key}:"):
                    return line.split("=", 1)[1]
    return None


def route_problems(zdir: Path, zb_build: Path | None, swap: dict, p: dict, topdir: Path) -> list[str]:
    import os
    out = []
    got = _cache_value(zdir, "ZEPHYR_BASE")
    if zb_build is not None and got is not None and os.path.realpath(got) != os.path.realpath(str(zb_build)):
        out.append(f"the build's cache names ZEPHYR_BASE {got}, the plan {zb_build}")
    zm = zdir / "zephyr_modules.txt"
    if swap and zm.is_file():
        listed = {os.path.realpath(x.split('":"')[1]) for x in zm.read_text(encoding="utf-8").splitlines() if '":"' in x}
        zname = (p.get("zephyr") or {}).get("project")
        for r in p["rows"]:
            if r["name"] not in swap or r["name"] == zname:
                continue
            if os.path.realpath(str((topdir / r["path"]))) in listed:
                out.append(f"the module list names the workspace's {r['name']}, the plan its store entry")
            elif os.path.realpath(str(swap[r["name"]]["path"])) not in listed:
                out.append(f"the module list lacks {r['name']}'s store entry")
    return out


def rehash(p: dict, swap: dict | None = None) -> dict[str, str]:
    from . import modstore as MS
    moved = {}
    for name, e in (swap or {}).items():
        if MS.verify(e["store"], name, e["tree"]):
            moved[name] = "store entry changed"
    for r in p["rows"]:
        if r["name"] in (swap or {}):
            continue
        if r.get("workspace") and r.get("clone"):
            now = TH.workspace_state(Path(r["clone"]))
            if now["tree"] != r["workspace"]["tree"]:
                moved[r["name"]] = now["tree"]
    return moved


def _patch_rows(r: dict) -> list[dict]:
    exp = r.get("expected") or {}
    carried = set(exp.get("carried") or [])
    applied = set(exp.get("applied") or [])
    out = []
    for x in r["patches"]:
        state = "carried" if x["path"] in carried else "applied" if x["path"] in applied else "not applied"
        row = {"path": x["path"], "sha256": x["sha256"], "class": x["class"], "state": state}
        if x.get("comments"):
            row["comments"] = x["comments"]
        out.append(row)
    return out


def project_status(r: dict, moved: dict[str, str]) -> tuple[str, dict | None]:
    if r["lock_status"] == "inactive":
        return "inactive", None
    if r["lock_status"] == "floating":
        return "floating", None
    if r["lock_status"] == "unpinned":
        return "unpinned", None
    if r["name"] in moved:
        return "mixed", {"kind": MOVED, "paths": [], "n_paths": 0}
    v = r.get("verdict")
    if v is None:
        return "missing", None
    if v["status"] == "exact":
        return "exact", None
    if v["status"] == "unverified":
        return "unverified", {"kind": "unverified", "why": v.get("why"), "paths": []}
    diff = {"kind": v["kind"], "paths": v.get("paths", []), "n_paths": v.get("n_paths", len(v.get("paths", [])))}
    if v.get("why"):
        diff["why"] = v["why"]
    return "mixed", diff


def stamp_object(p: dict, moved: dict[str, str], led: dict | None = None, swap: dict | None = None,
                 fetched: list[dict] | None = None) -> dict:
    swap = swap or {}
    lock = p["lock"]
    used, app_counts = None, {}
    if led:
        from . import usedfiles as UF
        used = UF.used_projects(led, UF.APP)
        app_counts = led["counts"].get(UF.APP, {})
    projects = []
    for r in p["rows"]:
        status, diff = project_status(r, moved)
        if r["name"] in swap and r["name"] not in moved:
            status, diff = "exact", None
        if led and status == "unpinned" and r["name"] in used:
            status, diff = "mixed", {"kind": "not pinned", "paths": [], "n_paths": 0,
                                     "why": "the build used it and the commit's manifest does not name it"}
        if led and status == "exact" and (led.get("mismatch") or {}).get(r["name"]):
            paths = led["mismatch"][r["name"]]
            status, diff = "mixed", {"kind": "stray edit", "paths": paths[:TH.MAX_PATHS], "n_paths": len(paths),
                                     "why": "a file the build read is not the lock's"}
        exp = r.get("expected") or {}
        ws = r.get("workspace") or {}
        built_tree = swap[r["name"]]["tree"] if r["name"] in swap else ws.get("tree")
        row = {"name": r["name"], "path": r["path"], "root": r["root"],
               "pinned": {"revision": r["revision"], "sha": r["sha"]}, "patches": _patch_rows(r),
               "expect_tree": exp.get("tree"), "built": {"tree": built_tree}, "status": status,
               "difference": diff}
        if used is not None:
            row["used"] = r["name"] in used
            if r["name"] in app_counts:
                row["counts"] = app_counts[r["name"]]
        projects.append(row)
    scope = [x for x in projects if x["status"] not in ("inactive", "unpinned") and (used is None or x.get("used"))]
    if lock["basis"]["kind"] == "none":
        build = "unverified"
    elif any(x["status"] in ("mixed", "missing") for x in scope):
        build = "mixed"
    elif any(x["status"] == "unverified" for x in scope):
        build = "unverified"
    else:
        build = "exact"
    from .platformbasis import firmness
    if build == "exact" and firmness(lock["basis"]) in ("proposed", "partial"):
        build = "unverified"
    differs = any(r.get("verdict", {}).get("status") == "differs" for r in p["rows"] if r["lock_status"] != "inactive")
    manifest = "unknown" if lock["basis"]["kind"] == "none" else "differs" if differs else "exact"
    key = _digest([[x["name"], x["built"]["tree"]] for x in scope]) if scope and lock["basis"]["kind"] != "none" else None
    obj = {
        "schema": SCHEMA, "key": key, "lock_key": PL.lock_key(lock), "build": build, "image": IMAGE,
        "basis": lock["basis"], "zephyr": p["zephyr"], "projects": projects, "problems": lock["problems"],
        "run": {"route": "store" if swap else "in-place", "manifest": manifest, "fetched": list(fetched or []), "evicted": [],
                "built": [{"name": r["name"], "from": "store" if r["name"] in swap else "workspace",
                           **({"entry": swap[r["name"]]["entry"]} if r["name"] in swap else {})}
                          for r in p["rows"] if r["lock_status"] != "inactive"],
                "workspace": [{"name": r["name"], "head": (r.get("workspace") or {}).get("head"),
                               "tree": (r.get("workspace") or {}).get("tree")} for r in p["rows"] if r.get("workspace")],
                "moved": sorted(moved)},
    }
    if led:
        obj["used"] = {"file": "used.jsonl.gz", "images": sorted(led["counts"]), "outside": led["outside"],
                       "unproven": led["unproven"], "notes": led["notes"]}
    return obj


def stable(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k != "run"}


def describe_difference(x: dict) -> str:
    d = x.get("difference") or {}
    kind = d.get("kind") or x["status"]
    if kind == MOVED:
        return "the workspace moved during the build"
    paths = d.get("paths") or []
    more = f" ({', '.join(paths[:3])}{', …' if d.get('n_paths', len(paths)) > 3 else ''})" if paths else ""
    return f"{kind}{more}" + (f": {d['why']}" if d.get("why") else "")


def mixed_lines(obj: dict) -> list[str]:
    out = []
    for x in obj.get("projects") or []:
        if x["status"] in ("mixed", "missing", "unverified") and x.get("used", True):
            out.append(f"{x['name']}: {describe_difference(x)}")
    return out


def summary_line(p: dict) -> str:
    lock = p["lock"]
    if lock["basis"]["kind"] == "none":
        return f"unknown ({lock['basis'].get('why')})"
    bad = []
    for r in p["rows"]:
        st, diff = project_status(r, {})
        if st in ("mixed", "missing", "unverified"):
            bad.append(f"{r['name']}: {describe_difference({'status': st, 'difference': diff})}")
    return "exact" if not bad else "differs: " + "; ".join(bad)


def emit_decoders(L, atlas) -> None:
    from .common import read_json
    f = Path(atlas) / "shell.json"
    try:
        dec = (read_json(f) if f.is_file() else {}).get("decoder") or {}
    except (OSError, ValueError):
        return
    if dec and not dec.get("proven"):
        L.emit("decode-unproven", ["sw:zephyr"], f"the shell tables were read with the {dec.get('table')} row "
               f"{dec.get('row')}, whose probe did not pass: {dec.get('why')}", variant=str(dec.get("table")),
               evidence=[{"src": "shell.json decoder", "says": str(dec.get("why"))}],
               settle="add a row for this layout to data/decode.toml, with a probe that passes")


def emit_toolchain(L, stamp: dict) -> None:
    from . import sdk as SDK
    b = stamp.get("build") or {}
    used, zb = (b.get("tools") or {}).get("ZEPHYR_SDK_INSTALL_DIR"), b.get("zephyr_base")
    if not stamp.get("platform") or not used or not zb or not Path(zb).is_dir():
        return
    wants = SDK.wanted(Path(zb))
    f = Path(used) / "sdk_version"
    have = f.read_text(encoding="utf-8").strip() if f.is_file() else Path(used).name
    w, h = SDK.version_tuple(wants), SDK.version_tuple(have)
    if w and h and w[:2] != h[:2]:
        L.emit("platform-toolchain", ["sw:zephyr"], f"the build used Zephyr SDK {'.'.join(map(str, h))}; the Zephyr it "
               f"built names {wants}", values={"used": ".".join(map(str, h)), "wants": wants},
               evidence=[{"src": "SDK_VERSION", "says": str(wants)}])


def emit(L, stamp: dict) -> None:
    obj = stamp.get("platform")
    if not obj:
        return
    ev = [{"src": "atlas.json platform", "says": f"build {obj['build']}, basis {obj['basis']['kind']}"}]
    kind = obj["basis"]["kind"]
    if kind in ("none", "by-date", "recorded-partial"):
        why = {"none": obj["basis"].get("why"),
               "by-date": f"the manifest commit {str(obj['basis'].get('manifest_commit'))[:12]} is proposed by date",
               "recorded-partial": "the pairing comes from an old stamp that recorded no patches"}[kind]
        L.emit("platform-unverified", ["sw:zephyr"], f"the platform is unverified: {why}",
               values={"basis": kind}, evidence=ev,
               settle="pair the commit with its manifest (`embarch-atlas platform declare`), then build again")
    for x in obj["projects"]:
        subj = [f"sw:{x['name']}"]
        if x.get("used") is False:
            continue
        if x["status"] in ("mixed", "missing"):
            d = x.get("difference") or {}
            L.emit("platform-mixed", subj, f"{x['name']} built from the workspace: {describe_difference(x)}; the commit pins "
                   f"{x['pinned']['revision']}" + (f" ({x['pinned']['sha'][:12]})" if x['pinned'].get('sha') else ""),
                   values={"kind": d.get("kind"), "paths": d.get("paths") or [], "pinned": x["pinned"]}, evidence=ev,
                   settle="bring the workspace to the commit's lock, or build the commit's own platform")
        elif x["status"] == "unverified":
            L.emit("platform-unverified", subj, f"{x['name']}: {describe_difference(x)}", values={"basis": obj["basis"]["kind"]},
                   evidence=ev)
        elif x["status"] == "floating":
            L.emit("platform-floating", subj, f"{x['name']} is pinned to the branch {x['pinned']['revision']}: the commit "
                   "does not say which commit of it", evidence=ev)
        for patch in x.get("patches") or []:
            if patch["state"] == "carried":
                L.emit("platform-patch-carried", subj, f"{patch['path']} is already in {x['pinned']['revision']}: drop it",
                       variant=patch["path"], evidence=ev)
    owner = {pt["path"]: x["name"] for x in obj["projects"] for pt in x.get("patches") or []}
    for prob in obj.get("problems") or []:
        if prob["kind"] == "lock-stale":
            L.emit("platform-lock-stale", ["sw:zephyr"], f"{prob['file']} in this commit says platform {prob['lock_key']}, "
                   f"the commit's manifest says {prob['manifest_key']}: the lock was not written again after the manifest "
                   "moved", evidence=ev, settle="embarch-atlas platform lock --write, then commit the lock")
        if prob["kind"] == "patch-hash":
            L.emit("platform-patch-hash", [f"sw:{owner.get(prob['patch'], 'zephyr')}"], f"{prob['patch']}: the patch list says sha256 {prob['listed'][:12]}, "
                   f"the file is {str(prob.get('file_sha256'))[:12]}", variant=prob["patch"], evidence=ev)


def workspace_against_head(ad: Path, cfg: dict) -> str:
    from .build import BuildError, _zephyr_base, find_west, resolve_commit, west_projects
    from .project import resolve_fw
    try:
        topdir = Path(cfg["west_topdir"]).resolve()
        west = find_west(cfg)
        projects = west_projects(west, topdir)
        cur = resolve_fw(Path(cfg["fw"]).resolve())
        p = plan(ad, cur, resolve_commit(cur, "HEAD"), topdir, west, projects, _zephyr_base(topdir, west))
    except (BuildError, OSError, KeyError, TypeError) as e:
        return f"not checked: {str(e).splitlines()[0][:200] if str(e) else type(e).__name__}"
    return summary_line(p)


def status_lines(ad: Path) -> list[str]:
    from .build import load_toml, target_config
    out = []
    for t in load_toml(ad).get("targets") or []:
        if not t.get("name") or t.get("no_board"):
            continue
        cfg = target_config(ad, t["name"])
        if not cfg.get("west_topdir") or not cfg.get("fw"):
            continue
        out.append(f"platform {t['name']}: the workspace against HEAD's lock: {workspace_against_head(ad, cfg)}")
    return out


PREVIEW_KEYS = ":preview"


def keep_last(ad: Path, fw: Path, checkout: Path, cfg: dict, atlas_id: str, obj: dict, swap: dict, log,
              preview: bool = False) -> list[dict]:
    import shutil
    from . import modstore as MS
    from .common import read_json
    from .platformbasis import now
    store = store_of(fw, cfg)
    if not swap and not (store / MS.INDEX).is_file():
        return []
    keep = int((cfg.get("platform") or {}).get("keep") or MS.KEEP)
    MS.remember(store, cfg["target"] + (PREVIEW_KEYS if preview else ""), obj.get("key"), [e["entry"] for e in swap.values()],
                atlas_id, now())
    evicted = MS.evict(store, keep)
    for atlas in sorted({x["last_used_by"] for x in evicted if x.get("last_used_by")} - {atlas_id, atlas_id.split("#", 1)[0]}):
        sp = ad / "atlases" / atlas / "atlas.json"
        if not sp.is_file():
            continue
        b = read_json(sp).get("build") or {}
        if b.get("dir") and (ad / b["dir"]).is_dir():
            shutil.rmtree(ad / b["dir"])
        wt = ad / b["worktree"] if b.get("worktree") else None
        if wt is not None and wt.exists():
            subprocess.run(["git", "-C", str(checkout), "worktree", "remove", "--force", str(wt)], capture_output=True)
    for x in evicted:
        log(f"platform: removed the store entry {x['entry']} (last used by {x.get('last_used_by')}); "
            f"`embarch-atlas platform restore {x.get('last_used_by')}` brings it back")
    return evicted
