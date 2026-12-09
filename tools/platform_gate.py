#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

import yaml

from embarch_atlas import platformlock as PL
from embarch_atlas import platformroute as PR
from embarch_atlas import usedfiles as UF
from embarch_atlas.build import is_zephyr_module

BUILD_TIMEOUT_S = 1800
SAMPLE = Path("samples") / "hello_world"
STRIP_ENV = ("ZEPHYR_BASE", "ZEPHYR_MODULES", "ZEPHYR_EXTRA_MODULES", "EXTRA_ZEPHYR_MODULES")


def listing(gitdir: Path) -> list[tuple[str, int, int, str]]:
    out = []
    for p in sorted(gitdir.rglob("*")):
        if p.is_file() and not p.is_symlink():
            st = p.stat()
            out.append((str(p.relative_to(gitdir)), st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()))
    return out


def common_dir(clone: Path) -> Path:
    rc, out = PL.git_read(clone, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if rc:
        raise SystemExit(f"{clone} is not a git clone")
    return Path(out.decode().strip())


def git_dir(clone: Path) -> Path:
    rc, out = PL.git_read(clone, "rev-parse", "--absolute-git-dir")
    if rc:
        raise SystemExit(f"{clone} is not a git clone")
    return Path(out.decode().strip())


def materialize(clone: Path, sha: str, dst: Path, scratch: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    env = PL.read_env()
    env["GIT_INDEX_FILE"] = str(scratch / f"index-{dst.name}")
    gd = str(git_dir(clone))
    for argv in (["git", f"--git-dir={gd}", "read-tree", sha],
                 ["git", f"--git-dir={gd}", f"--work-tree={dst}", "checkout-index", "-a", "-f"]):
        r = subprocess.run(argv, env=env, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"{' '.join(argv[:3])}: {r.stderr.strip()}")
    Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)


def west_rows(west: str, topdir: Path) -> list[dict]:
    r = subprocess.run([west, "list", "-f", "{name}\t{path}\t{abspath}"], cwd=topdir, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"west list failed: {r.stderr.strip()}")
    return [dict(zip(("name", "path", "abspath"), line.split("\t"))) for line in r.stdout.splitlines() if line.count("\t") == 2]


def zephyr_base(west: str, topdir: Path) -> Path:
    r = subprocess.run([west, "config", "zephyr.base"], cwd=topdir, capture_output=True, text=True)
    zb = r.stdout.strip() or "zephyr"
    return (topdir / zb).resolve()


def clean_env(west: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    wbin = Path(west).resolve().parent if os.sep in west else None
    if wbin:
        env["PATH"] = str(wbin) + os.pathsep + env.get("PATH", "")
    return env


def run(cmd: list[str], cwd: Path, env: dict, log: Path) -> int:
    with open(log, "w", encoding="utf-8") as f:
        f.write(" ".join(cmd) + "\n")
        f.flush()
        try:
            return subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=BUILD_TIMEOUT_S).returncode
        except subprocess.TimeoutExpired:
            return 124


def cache_value(bdir: Path, key: str) -> str | None:
    cc = bdir / "CMakeCache.txt"
    if not cc.is_file():
        return None
    for line in cc.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(f"{key}:"):
            return line.split("=", 1)[1]
    return None


def same(a: str | Path | None, b: str | Path | None) -> bool:
    return a is not None and b is not None and os.path.realpath(str(a)) == os.path.realpath(str(b))


def check(bdir: Path, rc: int, base: Path, mods: list[str], topdir: Path | None, replaced: list[Path]) -> dict:
    checks: dict[str, bool | str] = {"built": rc == 0, "plain_tree": not (base / ".git").exists()}
    if rc:
        return {"passed": False, "checks": checks, "why": f"the build failed ({rc})"}
    images = UF.image_dirs(bdir) or [bdir]
    app = images[0] if len(images) == 1 else next((i for i in images if (i / "zephyr" / "zephyr.elf").is_file()), images[0])
    checks["cache_zephyr_base"] = same(cache_value(app, "ZEPHYR_BASE"), base)
    zm = app / "zephyr_modules.txt"
    got = []
    if zm.is_file():
        for line in zm.read_text(encoding="utf-8").splitlines():
            parts = [x.strip('"') for x in line.split('":"')]
            if len(parts) >= 2:
                got.append(os.path.realpath(parts[1]))
    checks["modules"] = sorted(got) == sorted(os.path.realpath(m) for m in mods)
    bi = app / "build_info.yml"
    info = yaml.safe_load(bi.read_text(encoding="utf-8")) if bi.is_file() else {}
    zb_info = (((info or {}).get("cmake") or {}).get("zephyr") or {}).get("zephyr-base")
    west_top = ((info or {}).get("west") or {}).get("topdir")
    checks["build_info_zephyr_base"] = same(zb_info, base)
    checks["build_info_workspace"] = (west_top is None) if topdir is None else same(west_top, topdir)
    roots = UF.Roots([(str(r), "replaced") for r in replaced] + [(str(base), "store")])
    leaked = []
    for role, paths in UF.inputs(app, None).items():
        for p in paths:
            owner, _ = roots.classify(p)
            if owner == "replaced":
                leaked.append(f"{role} {p}")
    checks["no_replaced_file"] = not leaked
    bad = [k for k, v in checks.items() if v is not True]
    why = None if not bad else "failed: " + ", ".join(bad) + (f" (first replaced file read: {leaked[0]})" if leaked else "")
    return {"passed": not bad, "checks": checks, "why": why}


def thin_workspace(root: Path, base: Path) -> Path:
    if root.exists():
        shutil.rmtree(root)
    (root / ".west").mkdir(parents=True)
    (root / "manifest").mkdir()
    (root / "manifest" / "west.yml").write_text("manifest:\n  projects: []\n  self:\n    path: manifest\n", encoding="utf-8")
    (root / ".west" / "config").write_text("[manifest]\npath = manifest\nfile = west.yml\n\n[zephyr]\nbase = zephyr\n",
                                           encoding="utf-8")
    os.symlink(base, root / "zephyr")
    return root


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The platform gate: does a Zephyr build accept Zephyr and modules from plain "
                                             "trees outside the west workspace? Writes nothing in the clones.")
    ap.add_argument("--workspace", required=True, help="the real west workspace (read only)")
    ap.add_argument("--west", help="the west executable (default: <workspace>/venv/bin/west, else PATH)")
    ap.add_argument("--revision", help="the Zephyr commit or tag to build (default: the clone's HEAD)")
    ap.add_argument("--board", default="native_sim")
    ap.add_argument("--replace", action="append", default=[], help="a module project also taken from a plain tree")
    ap.add_argument("--out", default=str(Path.home() / ".cache" / "embarch-atlas" / "platform-gate"))
    ap.add_argument("--record", default=str(PR.ROUTE_FILE), help="where the result is written")
    a = ap.parse_args(argv)
    topdir = Path(a.workspace).resolve()
    west = a.west or next((str(c) for c in (topdir / "venv" / "bin" / "west", topdir / ".venv" / "bin" / "west")
                           if c.is_file()), shutil.which("west") or "")
    if not west:
        raise SystemExit("west not found: pass --west")
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    zclone = zephyr_base(west, topdir)
    rows = west_rows(west, topdir)
    replaced = {"zephyr": zclone}
    for name in a.replace:
        row = next((r for r in rows if r["name"] == name), None)
        if row is None:
            raise SystemExit(f"--replace {name}: no such west project")
        replaced[name] = Path(row["abspath"]).resolve()
    before = {n: listing(common_dir(c)) for n, c in replaced.items()}
    before_wt = {n: listing(git_dir(c)) for n, c in replaced.items()}
    sha = PL.rev_parse(zclone, a.revision or "HEAD")
    if not sha:
        raise SystemExit(f"{a.revision} is not a commit in {zclone}")
    store = out / "store"
    base = store / "zephyr" / zclone.name
    materialize(zclone, sha, base, out)
    stored_mods = []
    for name, clone in replaced.items():
        if name == "zephyr":
            continue
        head = PL.rev_parse(clone, "HEAD")
        dst = store / name / clone.name
        materialize(clone, head, dst, out)
        stored_mods.append(str(dst))
    mods = [str(Path(r["abspath"]).resolve()) for r in rows
            if Path(r["abspath"]).resolve() not in replaced.values() and is_zephyr_module(Path(r["abspath"]))]
    mods += stored_mods
    mlist = "-DZEPHYR_MODULES=" + ";".join(mods)
    env = clean_env(west)
    results = []
    b1 = out / "build-west-z"
    rc = run([west, "-z", str(base), "build", "-d", str(b1), "-b", a.board, "-s", str(base / SAMPLE), "-p", "always",
              "--", mlist], topdir, env, out / "west-z.log")
    results.append({"route": "west-z", **check(b1, rc, base, mods, topdir, list(replaced.values()))})
    thin = thin_workspace(out / "thin", base)
    b2 = thin / "build"
    rc = run([west, "build", "-d", str(b2), "-b", a.board, "-s", str(thin / "zephyr" / SAMPLE), "-p", "always", "--", mlist],
             thin, env, out / "thin.log")
    results.append({"route": "thin", **check(b2, rc, base, mods, thin, list(replaced.values()))})
    b3 = out / "build-cmake"
    if b3.exists():
        shutil.rmtree(b3)
    env3 = {**env, "ZEPHYR_BASE": str(base)}
    rc = run(["cmake", "-GNinja", "-S", str(base / SAMPLE), "-B", str(b3), f"-DBOARD={a.board}", mlist], out, env3,
             out / "cmake-configure.log")
    if rc == 0:
        rc = run(["cmake", "--build", str(b3)], out, env3, out / "cmake-build.log")
    results.append({"route": "cmake", **check(b3, rc, base, mods, None, list(replaced.values()))})
    after = {n: listing(common_dir(c)) for n, c in replaced.items()}
    after_wt = {n: listing(git_dir(c)) for n, c in replaced.items()}
    untouched = before == after and before_wt == after_wt
    passed = [r["route"] for r in results if r["passed"]]
    rv = subprocess.run([west, "--version"], capture_output=True, text=True).stdout.strip()
    version = PL.show(zclone, sha, "VERSION")
    doc = {"schema": 1, "recorded_by": "tools/platform_gate.py", "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "board": a.board, "sample": str(SAMPLE), "zephyr": {"sha": sha, "version_file": version.decode() if version else None},
           "west": rv, "replaced": sorted(replaced), "clones_untouched": untouched, "routes": results,
           "route": passed[0] if passed and untouched else None}
    Path(a.record).parent.mkdir(parents=True, exist_ok=True)
    Path(a.record).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for r in results:
        print(f"{r['route']:7} {'PASS' if r['passed'] else 'FAIL'}  {r['why'] or ''}")
    print(f"clones untouched: {untouched}")
    print(f"recorded route: {doc['route']} -> {a.record}")
    return 0 if doc["route"] else 1


if __name__ == "__main__":
    sys.exit(main())
