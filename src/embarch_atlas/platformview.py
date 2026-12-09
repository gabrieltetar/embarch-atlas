from __future__ import annotations

import functools
import json
from pathlib import Path

import yaml

from .platformbasis import firmness

KEY8 = 8
ROLES = {"zephyr": "kernel", "mcuboot": "bootloader", "sdk-nrf": "distribution", "nrf": "distribution"}
BINDINGS = "bindings.json"
PROP_FIELDS = ("type", "required", "deprecated", "default", "enum", "const")


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "es" if word.endswith("ch") else "s")


def role_of(name: str) -> str:
    if name in ROLES:
        return ROLES[name]
    return "hal" if name.startswith("hal_") or name.startswith("hal-") else "lib"


def _active(obj: dict) -> list[dict]:
    return [x for x in obj.get("projects") or [] if x["status"] not in ("inactive", "unpinned")]


def counts(obj: dict) -> dict:
    act = _active(obj)
    patches = [p for x in act for p in x.get("patches") or [] if p.get("state") != "carried"]
    return {"projects": len(act), "used": sum(1 for x in act if x.get("used")),
            "patches": len(patches), "local": sum(1 for p in patches if p["class"] == "local"),
            "backports": sum(1 for p in patches if p["class"] == "backport")}


def zephyr_text(obj: dict) -> str:
    z = obj.get("zephyr") or {}
    text = f"Zephyr {z.get('version') or '?'}"
    if z.get("fork"):
        text += f" (fork at {z['fork'].get('revision')})"
    return text


def headline(obj: dict) -> str:
    c = counts(obj)
    parts = [zephyr_text(obj)]
    if c["patches"]:
        kinds = ", ".join(x for x in (f"{c['local']} local" if c["local"] else "",
                                      plural(c["backports"], "backport") if c["backports"] else "") if x)
        parts[0] += f" + {plural(c['patches'], 'patch')} ({kinds})"
    if any("used" in x for x in obj.get("projects") or []):
        parts.append(f"{c['used']} of {c['projects']} west projects used")
    kind = obj["basis"]["kind"]
    tail = f"build {obj['build']}"
    if kind not in ("commit", "lock"):
        f = firmness(obj["basis"])
        tail += f" (basis {kind}{', ' + f if f and f != 'firm' else ''})"
    parts.append(tail)
    since = obj.get("since")
    if since and since.get("firm"):
        parts.append(f"since {since['commit'][:7]} ({since['date']}, {plural(since['commits'], 'commit')})")
    return "Platform: " + " · ".join(parts)


def warning(obj: dict) -> str | None:
    if obj["build"] == "exact":
        return None
    if obj["basis"]["kind"] == "none":
        return f"> **Platform unverified:** {obj['basis'].get('why')}; nothing says which Zephyr this commit pins."
    bad = [x for x in _active(obj) if x["status"] in ("mixed", "missing", "unverified") and x.get("used", True)]
    what = "; ".join(short_difference(x) for x in bad[:4])
    if len(bad) > 4:
        what += f"; {len(bad) - 4} more"
    if obj["build"] == "mixed":
        return (f"> **Platform mixed:** {what}. What this atlas says about those projects may not be what the commit "
                "shipped with.")
    return f"> **Platform unverified:** {what or 'the basis is ' + obj['basis']['kind']}."


def short_difference(x: dict) -> str:
    d = x.get("difference") or {}
    kind = d.get("kind") or x["status"]
    paths = d.get("paths") or []
    where = f" in {', '.join(paths[:2])}{', …' if d.get('n_paths', len(paths)) > 2 else ''}" if paths and kind != "revision" else ""
    return f"{x['name']} differs by {kind}{where} (pinned {x['pinned']['revision']})"


def row(obj: dict) -> dict:
    c = counts(obj)
    z = obj.get("zephyr") or {}
    text = f"Zephyr {z.get('version') or '?'}" + (f" · +{c['patches']}" if c["patches"] else "") + f" · {obj['build']}"
    return {"kind": "platform", "text": text, "tone": obj["build"], "target": f"sw:{z.get('project') or 'zephyr'}"}


def graph_platform(obj: dict) -> dict:
    return {"key": obj.get("key"), "lock_key": obj.get("lock_key"), "build": obj["build"], "image": obj.get("image") or "application",
            "basis": {"kind": obj["basis"]["kind"], "firmness": firmness(obj["basis"]),
                      "manifest_commit": obj["basis"].get("manifest_commit")},
            "zephyr": {k: (obj.get("zephyr") or {}).get(k) for k in ("version", "describe", "fork", "distribution")},
            "since": obj.get("since"), "counts": counts(obj), "headline": headline(obj), "warning": warning(obj),
            "row": row(obj)}


def _reason(p: dict) -> tuple[str | None, str | None]:
    text = (p.get("comments") or "").strip()
    if not text:
        return None, None
    first = text.splitlines()[0].strip()
    drop = next((ln.strip() for ln in text.splitlines() if ln.strip().lower().startswith("drop")), None)
    return first, drop


def graph_sw(obj: dict) -> list[dict]:
    out = []
    zname = (obj.get("zephyr") or {}).get("project")
    for x in obj.get("projects") or []:
        patches = []
        for p in x.get("patches") or []:
            reason, drop = _reason(p)
            patches.append({"path": p["path"], "class": p["class"], "state": p["state"], "reason": reason, "drop_when": drop})
        e = {"id": f"sw:{x['name']}", "name": x["name"], "root": x["root"],
             "version": (obj.get("zephyr") or {}).get("version") if x["name"] == zname else None,
             "sha": x["pinned"].get("sha"), "revision": x["pinned"]["revision"], "patches": patches, "status": x["status"],
             "used": x.get("used"), "role": "kernel" if x["name"] == zname else role_of(x["name"]), "code_root": x["root"]}
        if x.get("counts"):
            e["counts"] = x["counts"]
        out.append(e)
    return sorted(out, key=lambda e: e["id"])


def link_modules(nodes: list[dict], sw: list[dict]) -> None:
    roots = {e["code_root"]: e["id"] for e in sw}
    for n in nodes:
        if n.get("kind") != "module":
            continue
        parts = str(n.get("id") or "").split(":")
        if len(parts) >= 3 and parts[0] == "code" and parts[1] in roots:
            n["sw"] = roots[parts[1]]


def map_lines(stamp: dict) -> list[str]:
    obj = stamp.get("platform")
    if not obj:
        return []
    w = warning(obj)
    return [headline(obj)] + ([w] if w else [])


@functools.lru_cache(maxsize=64)
def _mark(path: str, mtime: float) -> str:
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8")).get("platform")
    except (OSError, ValueError):
        return ""
    if not obj:
        return ""
    return f"· platform {(obj.get('key') or 'none')[:KEY8]} {obj['build']}"


def mark(atlas: Path | None) -> str:
    if atlas is None:
        return ""
    st = atlas / "atlas.json"
    try:
        return _mark(str(st), st.stat().st_mtime)
    except OSError:
        return ""


def parse_binding(text: str) -> dict:
    try:
        y = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return {}
    if not isinstance(y, dict):
        return {}

    def props(d) -> dict:
        out = {}
        for name, spec in sorted((d or {}).items()):
            spec = spec if isinstance(spec, dict) else {}
            out[str(name)] = {k: spec[k] for k in PROP_FIELDS if k in spec}
        return out
    inc = y.get("include")
    includes = [inc] if isinstance(inc, str) else [i if isinstance(i, str) else (i or {}).get("name") for i in inc or []]
    child = y.get("child-binding") if isinstance(y.get("child-binding"), dict) else None
    return {"compatible": y.get("compatible"), "properties": props(y.get("properties")),
            "child_binding": {"properties": props(child.get("properties"))} if child else None,
            "bus": y.get("bus"), "on_bus": y.get("on-bus"), "include": [i for i in includes if i]}


def bindings_doc(atlas: Path, stamp: dict, ad: Path) -> dict:
    from . import usedfiles as UF
    from .platformfiles import resolver_for
    rows = [r for r in UF.read(atlas / UF.FILE) if r["role"] == "binding" and r.get("image") == UF.APP]
    if not rows:
        return {"schema": 1, "bindings": []}
    res = resolver_for(ad, atlas, stamp)
    from .platformfiles import _project_roots
    roots = _project_roots(stamp)
    out = []
    for r in rows:
        base = roots.get(r["project"])
        data = res.read(str(Path(base) / r["path"])) if res is not None and base else None
        b = parse_binding(data.decode("utf-8", "replace")) if data else {}
        out.append({"compatible": b.get("compatible"), "file": f"{r['project']}:{r['path']}", "project": r["project"],
                    "blob": r["blob"], "available": data is not None, "properties": b.get("properties") or {},
                    "child_binding": b.get("child_binding"), "bus": b.get("bus"), "on_bus": b.get("on_bus"),
                    "include": b.get("include") or []})
    return {"schema": 1, "bindings": sorted(out, key=lambda x: (str(x["compatible"]), x["file"]))}


TIMELINE_RUNS = 12


def graph_timeline(stamp: dict) -> list[dict]:
    from .platformq import timeline
    b = stamp.get("build") or {}
    fw = Path(b.get("fw_checkout") or b.get("fw") or "")
    if not stamp.get("commit") or not fw.is_dir():
        return []
    t = timeline(fw, stamp["commit"], stamp)
    return [{"zephyr": r["zephyr"], "newest": r["newest"], "oldest": r["oldest"], "date": r["date"], "commits": r["commits"],
             "patches": r["patches"], "current": i == 0} for i, r in enumerate(t["runs"][:TIMELINE_RUNS])]
