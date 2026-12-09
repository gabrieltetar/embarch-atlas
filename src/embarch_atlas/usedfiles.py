from __future__ import annotations

import gzip
import io
import json
import os
import subprocess
from pathlib import Path

from .treehash import blob_id

FILE = "used.jsonl.gz"
ROLES = ("tu", "header", "dts", "binding", "kconfig")
FW, BUILD, MAIN, REPLACED = "fw", "build", "main-checkout", "replaced"
APP = "application"
EDT_SNIPPET = ("import json, pickle, sys\nsys.path.insert(0, sys.argv[2])\n"
               "edt = pickle.load(open(sys.argv[1], 'rb'))\n"
               "print(json.dumps(sorted({n.binding_path for n in edt.nodes if getattr(n, 'binding_path', None)})))\n")
EDT_TIMEOUT_S = 120


def real(p: str | Path) -> str:
    return os.path.realpath(str(p))


def image_dirs(bdir: Path) -> list[Path]:
    if (bdir / "zephyr" / ".config").is_file():
        return [bdir]
    return sorted(p.parent.parent for p in bdir.glob("*/zephyr/.config"))


def edt_binding_paths(zdir: Path, zephyr_base: Path | None, python: str | None) -> list[str] | None:
    pk = zdir / "zephyr" / "edt.pickle"
    if not pk.is_file() or zephyr_base is None:
        return None
    src = zephyr_base / "scripts" / "dts" / "python-devicetree" / "src"
    try:
        r = subprocess.run([python or "python3", "-c", EDT_SNIPPET, str(pk), str(src)], capture_output=True, text=True,
                           timeout=EDT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode:
        return None
    try:
        return [str(x) for x in json.loads(r.stdout)]
    except ValueError:
        return None


def inputs(zdir: Path, bindings: list[str] | None) -> dict[str, set[str]]:
    from .codeq import read_ninja_deps
    out: dict[str, set[str]] = {r: set() for r in ROLES}
    cc = zdir / "compile_commands.json"
    if cc.is_file():
        for e in json.loads(cc.read_text(encoding="utf-8")):
            f = e.get("file") or ""
            if f:
                out["tu"].add(f if os.path.isabs(f) else os.path.join(e.get("directory") or str(zdir), f))
    deps = read_ninja_deps(zdir / ".ninja_deps") or {}
    for ins in deps.values():
        for f in ins:
            out["header"].add(f if os.path.isabs(f) else str(zdir / f))
    out["header"] -= out["tu"]
    d = zdir / "zephyr" / "zephyr.dts.d"
    if d.is_file():
        out["dts"] = {t for t in d.read_text(encoding="utf-8").replace("\\\n", " ").split() if t.startswith("/")}
    k = zdir / "zephyr" / "kconfig" / "sources.txt"
    if k.is_file():
        out["kconfig"] = {x.strip() for x in k.read_text(encoding="utf-8").splitlines() if x.strip().startswith("/")}
    out["binding"] = set(bindings or [])
    return out


class Roots:
    def __init__(self, roots: list[tuple[str, str]]):
        self.roots = sorted(((real(p).rstrip("/") + "/", owner) for p, owner in roots), key=lambda x: -len(x[0]))

    def classify(self, path: str) -> tuple[str | None, str]:
        rp = real(path)
        for root, owner in self.roots:
            if (rp + "/").startswith(root) or rp == root.rstrip("/"):
                return owner, os.path.relpath(rp, root)
        return None, rp


def _blob(path: str) -> str | None:
    try:
        p = Path(path)
        if p.is_symlink():
            return blob_id(os.readlink(p).encode())
        return blob_id(p.read_bytes())
    except OSError:
        return None


def collect(images: list[tuple[str, Path]], roots: Roots, expected: dict[str, dict], bindings: dict[str, list[str] | None],
            main_roots: list[str]) -> dict:
    rows: dict[tuple, dict] = {}
    leaks: list[str] = []
    counts: dict[str, dict[str, dict[str, int]]] = {}
    mismatch: dict[str, list[str]] = {}
    unproven: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    replaced: list[str] = []
    outside = 0
    notes: list[str] = []
    for image, zdir in images:
        b = bindings.get(image)
        if b is None:
            notes.append(f"{image}: binding paths not read from edt.pickle")
        for role, paths in inputs(zdir, b).items():
            for path in sorted(paths):
                owner, rel = roots.classify(path)
                if owner == MAIN:
                    leaks.append(f"{role} {path}")
                    continue
                if owner == REPLACED:
                    replaced.append(f"{role} {path}")
                    continue
                if owner is None:
                    outside += 1
                    continue
                c = counts.setdefault(image, {}).setdefault(owner, {r: 0 for r in ROLES})
                c[role] += 1
                if owner in (FW, BUILD):
                    continue
                blob = _blob(path)
                rows[(image, owner, rel, role)] = {"image": image, "project": owner, "path": rel, "blob": blob, "role": role}
                if (owner, rel) in seen:
                    continue
                seen.add((owner, rel))
                flat = (expected.get(owner) or {}).get("flat")
                if flat is None:
                    continue
                want = flat.get(rel)
                if want is None:
                    unproven[owner] = unproven.get(owner, 0) + 1
                elif blob != want[1]:
                    mismatch.setdefault(owner, []).append(rel)
    return {"rows": [rows[k] for k in sorted(rows)], "leaks": sorted(set(leaks)), "replaced": sorted(set(replaced)),
            "counts": counts,
            "mismatch": {k: sorted(v) for k, v in mismatch.items()}, "unproven": unproven, "outside": outside,
            "notes": notes, "main_roots": main_roots}


def used_projects(led: dict, image: str) -> set[str]:
    return {k for k in (led["counts"].get(image) or {}) if k not in (FW, BUILD)}


def write(path: Path, rows: list[dict]) -> None:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as g:
        for r in rows:
            g.write((json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n").encode())
    path.write_bytes(buf.getvalue())


def read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def ledger_for_build(bdir: Path, app: str | None, plan: dict, topdir: Path, wt: Path, fw_roots: list[Path], ad: Path,
                     zephyr_base: Path | None, python: str | None, replaced: dict[str, Path] | None = None) -> dict:
    replaced = replaced or {}
    from .kconfig import image_dir
    app_dir = image_dir(bdir, "edt.pickle", app)
    imgs = image_dirs(bdir) or [app_dir]
    named = [(APP if Path(z).resolve() == Path(app_dir).resolve() else Path(z).name, z) for z in imgs]
    roots = [(str(topdir / r["path"]), REPLACED if r["name"] in replaced else r["name"]) for r in plan["rows"]]
    roots += [(str(path), name) for name, path in replaced.items()]
    roots += [(str(wt), FW), (str(bdir), BUILD)]
    roots += [(str(r), MAIN) for r in fw_roots]
    expected = {r["name"]: r.get("expected") or {} for r in plan["rows"]}
    bindings = {name: edt_binding_paths(z, zephyr_base, python) for name, z in named}
    return collect(named, Roots(roots), expected, bindings, [str(r) for r in fw_roots])
