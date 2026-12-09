from __future__ import annotations

import collections
import re
from pathlib import Path

from .common import read_json

BY_DIR_SHOWN = 5
DIR_DEPTH = 2


def _flag(spec: dict, key: str) -> bool:
    return bool(spec.get(key))


def diff_properties(compatible: str, a: dict, b: dict, a_child: dict, b_child: dict) -> list[dict]:
    rows = []
    for name in sorted(set(a) | set(b)):
        pa, pb = a.get(name), b.get(name)
        if pa is not None and pb is None:
            if name in b_child:
                rows.append({"compatible": compatible, "property": name, "change": "moved", "to": "child-binding",
                             "inferred": True})
            else:
                rows.append({"compatible": compatible, "property": name, "change": "removed"})
            continue
        if pa is None and pb is not None:
            if name in a_child:
                rows.append({"compatible": compatible, "property": name, "change": "moved", "to": "binding",
                             "inferred": True})
            else:
                rows.append({"compatible": compatible, "property": name, "change": "added"})
            continue
        rows += _spec_changes(compatible, name, pa, pb)
    for name in sorted(set(a_child) & set(b_child)):
        rows += _spec_changes(compatible, f"child {name}", a_child[name], b_child[name])
    for name in sorted(set(b_child) - set(a_child) - set(a)):
        rows.append({"compatible": compatible, "property": f"child {name}", "change": "added"})
    for name in sorted(set(a_child) - set(b_child) - set(b)):
        rows.append({"compatible": compatible, "property": f"child {name}", "change": "removed"})
    return rows


def _spec_changes(compatible: str, name: str, pa: dict, pb: dict) -> list[dict]:
    out = []
    if pa.get("type") != pb.get("type"):
        out.append({"compatible": compatible, "property": name, "change": "retyped", "from_type": pa.get("type"),
                    "to_type": pb.get("type")})
    if _flag(pa, "required") != _flag(pb, "required"):
        out.append({"compatible": compatible, "property": name,
                    "change": "now required" if _flag(pb, "required") else "no longer required"})
    if not _flag(pa, "deprecated") and _flag(pb, "deprecated"):
        out.append({"compatible": compatible, "property": name, "change": "now deprecated"})
    return out


def diff_bindings(a: dict, b: dict) -> list[dict]:
    def by(doc: dict) -> dict:
        return {x["compatible"]: x for x in doc.get("bindings") or [] if x.get("compatible")}
    ba, bb = by(a), by(b)
    rows = []
    for comp in sorted(set(ba) & set(bb)):
        x, y = ba[comp], bb[comp]
        if x.get("blob") == y.get("blob"):
            continue
        rows += diff_properties(comp, x.get("properties") or {}, y.get("properties") or {},
                                (x.get("child_binding") or {}).get("properties") or {},
                                (y.get("child_binding") or {}).get("properties") or {})
    return rows


def _ledger(atlas: Path) -> dict[tuple[str, str], str | None]:
    from . import usedfiles as UF
    return {(r["project"], r["path"]): r.get("blob") for r in UF.read(atlas / UF.FILE) if r.get("image") == UF.APP}


def _project_label(x: dict | None) -> str | None:
    if x is None:
        return None
    rev, sha = x["pinned"]["revision"], x["pinned"].get("sha")
    return sha[:8] if sha and re.fullmatch(r"[0-9a-f]{7,40}", rev) else rev


def _findings(A: Path, B: Path, moved_roots: set[str]) -> dict[str, list[str]]:
    from . import violation
    from .platformpreview import finding_line
    bins: dict[str, list[str]] = {"platform": [], "firmware": [], "both": [], "unattributed": []}
    va, vb = violation.load(A), violation.load(B)
    if va is None or vb is None:
        return bins
    ka = {v["key"]: v for v in va.get("violations") or []}
    kb = {v["key"]: v for v in vb.get("violations") or []}
    for key in sorted(set(ka) ^ set(kb)):
        v = kb.get(key) or ka[key]
        addrs = set(v.get("subject") or []) | set(v.get("marks") or []) | set(v.get("reads") or [])
        plat = v.get("cls") == "platform" or any(a.startswith("sw:") for a in addrs) or any(
            a.startswith(f"code:{r}:") for a in addrs for r in moved_roots)
        fw = any(a.startswith("code:fw:") for a in addrs)
        side = "both" if plat and fw else "platform" if plat else "firmware" if fw else "unattributed"
        bins[side].append(finding_line(v, "+" if key in kb else "-"))
    return bins


def platform_block(A: Path, B: Path, cross: dict | None = None) -> dict | None:
    sa, sb = read_json(A / "atlas.json"), read_json(B / "atlas.json")
    pa, pb = sa.get("platform"), sb.get("platform")
    if not pa or not pb:
        return None
    xa = {x["name"]: x for x in pa.get("projects") or []}
    xb = {x["name"]: x for x in pb.get("projects") or []}
    la, lb = _ledger(A), _ledger(B)
    projects, moved_roots = [], set()
    for name in sorted(set(xa) | set(xb)):
        a, b = xa.get(name), xb.get(name)
        if a and b and (a["pinned"], a.get("expect_tree"), a.get("built")) == (b["pinned"], b.get("expect_tree"), b.get("built")):
            continue
        changed = sum(1 for (p, path), blob in lb.items() if p == name and la.get((p, path)) != blob)
        projects.append({"name": name, "from": _project_label(a), "to": _project_label(b),
                         "used": (b or a or {}).get("used"), "used_files_changed": changed})
        moved_roots.add((b or a)["root"])
    pa_p = {p["path"]: p for x in pa.get("projects") or [] for p in x.get("patches") or []}
    pb_p = {p["path"]: p for x in pb.get("projects") or [] for p in x.get("patches") or []}
    patches = {"added": sorted(set(pb_p) - set(pa_p)), "dropped": sorted(set(pa_p) - set(pb_p)),
               "refreshed": sorted(p for p in set(pa_p) & set(pb_p) if pa_p[p]["sha256"] != pb_p[p]["sha256"])}
    changed_files = [(p, path) for (p, path), blob in lb.items() if la.get((p, path)) != blob]
    dirs = collections.Counter(f"{p}:{'/'.join(path.split('/')[:DIR_DEPTH])}" for p, path in changed_files)
    ba = read_json(A / "bindings.json") if (A / "bindings.json").is_file() else {}
    bb = read_json(B / "bindings.json") if (B / "bindings.json").is_file() else {}
    isolated = bool(cross and cross.get("isolated"))
    out = {"moved": pa.get("key") != pb.get("key"), "from": pa.get("key"), "to": pb.get("key"),
           "projects": projects, "patches": patches,
           "used_changed": {"n": len(changed_files), "of": len(lb),
                            "by_dir": [[d, n] for d, n in sorted(dirs.items(), key=lambda x: (-x[1], x[0]))[:BY_DIR_SHOWN]]},
           "bindings": diff_bindings(ba, bb), "findings": cross["bins"] if isolated else _findings(A, B, moved_roots),
           "isolated": isolated}
    if cross is not None:
        out["isolate"] = {k: cross.get(k) for k in ("atlas", "platform_of", "key12", "dir", "findings_from", "why")}
    return out


def render_block(p: dict | None) -> list[str]:
    if not p:
        return []
    if not p["moved"] and not p["projects"] and not any(p["patches"].values()) and not p["bindings"]:
        return ["## Platform", "", f"- platform unchanged: {p['from']}", ""]
    L = ["## Platform", "", f"- platform moved: {p['from']} -> {p['to']}"]
    for x in p["projects"]:
        used = "" if x.get("used") is None else f" · {x['used_files_changed']} files this image reads changed" if x["used"] else " · not used"
        L.append(f"- {x['name']}: {x['from'] or '-'} -> {x['to'] or '-'}{used}")
    for k in ("added", "dropped", "refreshed"):
        if p["patches"][k]:
            L.append(f"- patches {k}: {', '.join(p['patches'][k])}")
    for b in p["bindings"]:
        L.append(f"- binding {b['compatible']}: `{b['property']}` {b['change']}" + (f" to {b['to']}" if b.get("to") else "")
                 + (" (matched by name)" if b.get("inferred") else ""))
    f = p["findings"]
    iso = p.get("isolate") or {}
    if p.get("isolated"):
        L.append(f"- findings, measured by building {iso['atlas']}'s commit on the platform of {iso['platform_of']} "
                 f"({iso['dir']}, {iso['findings_from']}): {len(f['platform'])} changed with the platform, "
                 f"{len(f['firmware'])} with the firmware")
        for side in ("platform", "firmware"):
            L += [f"  - {side}: {x}" for x in f[side]]
    elif any(f.values()):
        L.append(f"- findings: {len(f['platform'])} changed with the platform, {len(f['firmware'])} with the firmware, "
                 f"{len(f['both'])} with both, {len(f['unattributed'])} not attributed")
    if iso and not p.get("isolated"):
        L.append(f"- isolate: not measured: {iso.get('why')}")
    L.append("")
    return L
