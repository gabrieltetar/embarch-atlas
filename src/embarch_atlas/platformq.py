from __future__ import annotations

import json
from pathlib import Path

from . import platformlock as PL
from .common import read_json
from .platformview import BINDINGS, counts, plural, zephyr_text

TIMELINE_LIMIT = 400
SHA8 = 8


def _git_lines(repo: Path, *argv: str) -> list[str]:
    rc, out = PL.git_read(repo, *argv)
    return out.decode().splitlines() if rc == 0 else []


def timeline(fw: Path, commit: str, stamp: dict, limit: int = TIMELINE_LIMIT) -> dict:
    plat = stamp.get("platform") or {}
    basis = plat.get("basis") or {}
    if basis.get("kind") != "commit":
        return {"firm": False, "runs": [], "why": f"the manifest is not a file of the firmware commit (basis "
                                                  f"{basis.get('kind') or 'none'}): a timeline would be proposed"}
    files = [f for f in (basis.get("file"), basis.get("patches_file")) if f]
    base = str(Path(basis.get("patches_file") or "zephyr/patches.yml").parent / "patches")
    history = [ln.split(" ", 2) for ln in _git_lines(fw, "log", "--first-parent", f"-{limit}", "--format=%H %as %s", commit)]
    touching = set(_git_lines(fw, "log", "--first-parent", f"-{limit}", "--format=%H", commit, "--", *files, base))
    top = Path((stamp.get("build") or {}).get("west_topdir") or ".")
    wcfg = {"manifest.path": str(fw.relative_to(top)) if fw.is_relative_to(top) else fw.name,
            "manifest.file": basis.get("file") or "west.yml"}
    clones = {x["name"]: top / x["path"] for x in plat.get("projects") or []}
    runs: list[dict] = []
    need = True
    for sha, date, *_ in history:
        if need:
            lock = PL.lock_at(fw, sha, top, clones, wcfg)
            k = PL.lock_key(lock)
            need = False
            if not runs or runs[-1]["lock_key"] != k:
                z = next((x for x in lock["projects"] if x["name"] == "zephyr"), None)
                runs.append({"lock_key": k, "zephyr": z["revision"] if z else "?",
                             "patches": sum(len(x["patches"]) for x in lock["projects"]), "newest": sha, "oldest": sha,
                             "date": date, "commits": 1})
                if sha in touching:
                    need = True
                continue
        runs[-1].update(oldest=sha, date=date, commits=runs[-1]["commits"] + 1)
        if sha in touching:
            need = True
    return {"firm": True, "runs": runs, "why": None}


def since(fw: Path, commit: str, stamp: dict) -> dict | None:
    t = timeline(fw, commit, stamp)
    if not t["runs"]:
        return None
    r = t["runs"][0]
    return {"commit": r["oldest"], "date": r["date"], "commits": r["commits"], "firm": t["firm"]}


def _used_line(projects: list[dict]) -> tuple[str, str]:
    used, unused = [], []
    for x in projects:
        if x["status"] in ("inactive",):
            continue
        if x.get("used"):
            c = x.get("counts") or {}
            used.append(f"{x['name']} {c.get('tu', 0)} TUs" + (" (headers only)" if not c.get("tu") and c.get("header") else ""))
        elif x.get("used") is False:
            unused.append(x["name"])
    return " · ".join(used), ", ".join(unused)


def platform_answer(ad: Path, atlas: Path, project: str | None = None, show_timeline: bool = False) -> str:
    st = read_json(atlas / "atlas.json")
    p = st.get("platform")
    if not p:
        return (f"{atlas.name} was built before the atlas recorded its platform: `embarch-atlas build "
                f"{st.get('target')} {str(st.get('commit'))[:12]} --force` records it\n")
    if project:
        x = next((y for y in p["projects"] if y["name"] == project), None)
        if x is None:
            return f"no west project {project!r} in {atlas.name}'s platform: {', '.join(y['name'] for y in p['projects'])}\n"
        lines = [f"{x['name']} at {x['pinned']['revision']} ({str(x['pinned'].get('sha'))[:SHA8]}): {x['status']}"
                 + (f", {x['difference']['kind']}" if x.get("difference") else "")
                 + (f", used: {json.dumps(x.get('counts'))}" if x.get("used") else ", not used" if x.get("used") is False else ""),
                 f"path {x['path']}, code root `code:{x['root']}:`"]
        for pt in x.get("patches") or []:
            lines.append(f"  patch {pt['path']} ({pt['class']}, {pt['state']})"
                         + (f": {pt['comments'].splitlines()[0]}" if pt.get("comments") else ""))
        return "\n".join(lines) + "\n"
    z = p.get("zephyr") or {}
    c = counts(p)
    up = "upstream" if not z.get("fork") else f"fork at {z['fork'].get('revision')}"
    zrow = next((y for y in p["projects"] if y["name"] == z.get("project")), {})
    head = (f"{zephyr_text(p)} ({z.get('describe') or '?'}, {str((zrow.get('pinned') or {}).get('sha'))[:SHA8]}), {up}"
            + (f", + {plural(c['patches'], 'patch')}" if c["patches"] else "") + ".")
    b = p["basis"]
    head += f" build: {p['build']} (basis: {b['kind']}{' ' + b['file'] if b.get('file') else ''})."
    used, unused = _used_line(p["projects"])
    lines = [head]
    if used:
        lines.append(f"used: {used}")
    if unused:
        lines.append(f"not used: {unused}")
    for x in p["projects"]:
        if x["status"] in ("mixed", "missing", "unverified", "floating"):
            from .platformview import short_difference
            lines.append(f"{x['status']}: " + (short_difference(x) if x.get("difference") else x["name"]))
    fw = Path((st.get("build") or {}).get("fw_checkout") or (st.get("build") or {}).get("fw") or "")
    if fw.is_dir():
        t = timeline(fw, st["commit"], st)
        if not t["firm"]:
            lines.append(f"since: not known ({t['why']})")
        elif t["runs"]:
            r = t["runs"][0]
            lines.append(f"since {r['oldest'][:7]} {r['date']} ({plural(r['commits'], 'commit')})."
                         + (f" before: Zephyr {t['runs'][1]['zephyr']}, {plural(t['runs'][1]['patches'], 'patch')}."
                            if len(t["runs"]) > 1 else ""))
            if show_timeline:
                for run in t["runs"]:
                    lines.append(f"  {run['newest'][:7]}..{run['oldest'][:7]} {run['date']}: Zephyr {run['zephyr']}, "
                                 f"{plural(run['patches'], 'patch')}, {plural(run['commits'], 'commit')}")
    return "\n".join(lines) + "\n"


def binding_answer(atlas: Path, compatible: str) -> str:
    f = atlas / BINDINGS
    if not f.is_file():
        return f"{atlas.name} has no {BINDINGS}: `embarch-atlas join {atlas.name}` writes it\n"
    rows = [b for b in read_json(f).get("bindings") or [] if b.get("compatible") == compatible]
    if not rows:
        return f"no binding for {compatible!r} among the bindings {atlas.name} read\n"
    out = []
    for b in rows:
        out.append(f"{b['compatible']}: {b['file']} (blob {str(b.get('blob'))[:SHA8]})"
                   + ("" if b.get("available", True) else " — not available"))
        for name, spec in sorted((b.get("properties") or {}).items()):
            out.append(f"  {name}: " + ", ".join(f"{k}={v}" for k, v in spec.items()))
        child = (b.get("child_binding") or {}).get("properties") or {}
        for name, spec in sorted(child.items()):
            out.append(f"  child {name}: " + ", ".join(f"{k}={v}" for k, v in spec.items()))
        if b.get("include"):
            out.append(f"  include: {', '.join(b['include'])}")
    return "\n".join(out) + "\n"


def platform_vs(ad: Path, atlas: Path, other: Path) -> str:
    from .bindingdiff import platform_block, render_block
    block = platform_block(other, atlas)
    if block is None:
        return f"{other.name} or {atlas.name} was built before the atlas recorded its platform\n"
    lines = [x[2:] if x.startswith("- ") else x for x in render_block(block) if x and not x.startswith("## ")]
    return "\n".join(lines) + "\n"


def binding_vs(atlas: Path, other: Path, compatible: str) -> str:
    from .bindingdiff import diff_bindings
    a = read_json(other / BINDINGS) if (other / BINDINGS).is_file() else {}
    b = read_json(atlas / BINDINGS) if (atlas / BINDINGS).is_file() else {}
    rows = [r for r in diff_bindings(a, b) if r["compatible"] == compatible]
    head = binding_answer(atlas, compatible)
    if not rows:
        return head + f"vs {other.name}: no property difference\n"
    return head + f"vs {other.name}:\n" + "".join(
        f"  `{r['property']}` {r['change']}" + (f" to {r['to']}" if r.get("to") else "")
        + (f" ({r['from_type']} -> {r['to_type']})" if r["change"] == "retyped" else "")
        + (" (matched by name)" if r.get("inferred") else "") + "\n" for r in rows)
