#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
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

BUILD_TIMEOUT_S = 1800
SAMPLE = Path("samples") / "hello_world"
STRIP_ENV = ("ZEPHYR_BASE", "ZEPHYR_MODULES", "ZEPHYR_EXTRA_MODULES", "EXTRA_ZEPHYR_MODULES", "ZEPHYR_SDK_INSTALL_DIR",
             "ZEPHYR_TOOLCHAIN_VARIANT")
PLACEHOLDER = "gate_none"
TOOLCHAIN_MISSING = "platform-toolchain-missing"
EXIT_NO_ROUTE, EXIT_TOOLCHAIN = 1, 3
SDK_GLOB = "zephyr-sdk-*"
WEST_COMMANDS = "scripts/west-commands.yml"
FULL_RECORD = "platform_route.full.json"


def listing(gitdir: Path) -> list[tuple[str, int, int, str]]:
    out = []
    for p in sorted(gitdir.rglob("*")):
        if p.is_file() and not p.is_symlink():
            st = p.stat()
            out.append((str(p.relative_to(gitdir)), st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()))
    return out


def rev_dir(clone: Path, flag: str) -> Path:
    rc, out = PL.git_read(clone, "rev-parse", *flag.split())
    if rc:
        raise SystemExit(f"{clone} is not a git clone")
    return Path(out.decode().strip())


def common_dir(clone: Path) -> Path:
    return rev_dir(clone, "--path-format=absolute --git-common-dir")


def git_dir(clone: Path) -> Path:
    return rev_dir(clone, "--absolute-git-dir")


def materialize(clone: Path, sha: str, dst: Path, scratch: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    env = PL.read_env()
    env["GIT_INDEX_FILE"] = str(scratch / f"index-{dst.parent.name}-{dst.name}")
    gd = str(git_dir(clone))
    for argv in (["git", f"--git-dir={gd}", "read-tree", sha],
                 ["git", f"--git-dir={gd}", f"--work-tree={dst}", "checkout-index", "-a", "-f"]):
        r = subprocess.run(argv, env=env, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"{' '.join(argv[:3])}: {r.stderr.strip()}")
    Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)


def west_rows(west: str, topdir: Path) -> list[dict]:
    keys = ("name", "path", "abspath", "url")
    r = subprocess.run([west, "list", "-f", "\t".join("{" + k + "}" for k in keys)], cwd=topdir, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"west list failed: {r.stderr.strip()}")
    return [dict(zip(keys, line.split("\t"))) for line in r.stdout.splitlines() if line.count("\t") == len(keys) - 1]


def zephyr_base(west: str, topdir: Path) -> Path:
    r = subprocess.run([west, "config", "zephyr.base"], cwd=topdir, capture_output=True, text=True)
    return (topdir / (r.stdout.strip() or "zephyr")).resolve()


def version_tuple(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x) for x in m.groups(default="0")) if m else None


def installed_sdks(roots: list[Path]) -> list[tuple[tuple[int, ...], Path]]:
    out = []
    for root in roots:
        for d in sorted(root.glob(SDK_GLOB)) if root.is_dir() else []:
            f = d / "sdk_version"
            v = version_tuple(f.read_text(encoding="utf-8")) if f.is_file() else version_tuple(d.name)
            if v and d.is_dir():
                out.append((v, d.resolve()))
    return sorted(set(out))


def choose_sdk(wants: tuple[int, ...] | None, sdks: list[tuple[tuple[int, ...], Path]]) -> Path | None:
    if wants is None:
        return sdks[-1][1] if sdks else None
    same = [(v, d) for v, d in sdks if v[:2] == wants[:2]]
    exact = [d for v, d in same if v == wants]
    return exact[0] if exact else (same[-1][1] if same else None)


def clean_env(west: str, sdk: Path | None) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    wbin = Path(west).resolve().parent if os.sep in west else None
    if wbin:
        env["PATH"] = str(wbin) + os.pathsep + env.get("PATH", "")
    if sdk is not None:
        env["ZEPHYR_SDK_INSTALL_DIR"] = str(sdk)
        env["ZEPHYR_TOOLCHAIN_VARIANT"] = "zephyr"
    return env


def run(cmd: list[str], cwd: Path, env: dict, log: Path) -> int:
    with open(log, "w", encoding="utf-8") as f:
        f.write(f"cwd {cwd}\n" + " ".join(cmd) + "\n")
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


def check(bdir: Path, rc: int, base: Path, mods: list[str], topdir: Path | None, replaced: list[Path],
          kept: list[Path] = ()) -> dict:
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
    roots = UF.Roots([(str(r), "replaced") for r in replaced] + [(str(k), "kept") for k in kept] + [(str(base), "store")])
    leaked = []
    for role, paths in UF.inputs(app, None).items():
        for p in paths:
            owner, _ = roots.classify(p)
            if owner == "replaced":
                leaked.append(f"{role} {p}")
    checks["no_replaced_file"] = not leaked
    bad = [k for k, v in checks.items() if v is not True]
    why = None if not bad else "failed: " + ", ".join(bad) + (f" (first replaced file read: {sorted(leaked)[0]})" if leaked else "")
    return {"passed": not bad, "checks": checks, "why": why}


def thin_workspace(root: Path, base: Path, sha: str, url: str | None) -> Path:
    if root.exists():
        shutil.rmtree(root)
    (root / ".west").mkdir(parents=True)
    (root / "manifest").mkdir()
    (root / "manifest" / "west.yml").write_text(
        "manifest:\n  projects:\n    - name: zephyr\n      path: zephyr\n"
        f"      url: {url or 'https://github.com/zephyrproject-rtos/zephyr'}\n      revision: {sha}\n"
        f"      west-commands: {WEST_COMMANDS}\n  self:\n    path: manifest\n", encoding="utf-8")
    (root / ".west" / "config").write_text("[manifest]\npath = manifest\nfile = west.yml\n\n[zephyr]\nbase = zephyr\n",
                                           encoding="utf-8")
    os.symlink(base, root / "zephyr")
    return root


def placeholder_module(root: Path) -> Path:
    d = root / PLACEHOLDER
    (d / "zephyr").mkdir(parents=True, exist_ok=True)
    (d / "zephyr" / "module.yml").write_text(f"name: {PLACEHOLDER}\n", encoding="utf-8")
    return d


def pinned_modules(zclone: Path, sha: str, names: list[str]) -> dict[str, dict]:
    data = PL.show(zclone, sha, "west.yml")
    if data is None:
        raise SystemExit(f"--module: {sha[:12]} has no west.yml, so it pins no module")
    problems: list[dict] = []
    projects, _, _ = PL.resolve_manifest(data, lambda *a: None, problems)
    by = {p["name"]: p for p in projects}
    missing = [n for n in names if n not in by]
    if missing:
        raise SystemExit(f"--module {', '.join(missing)}: not in {sha[:12]}'s west.yml")
    return {n: by[n] for n in names}


def public_record(doc: dict) -> dict:
    tc = doc.get("toolchain") or {}
    chosen = version_tuple(Path(tc["chosen"]).name) if tc.get("chosen") else None
    mods = [m for m in doc.get("modules") or [] if not m.get("placeholder")]
    routes = []
    for r in doc.get("routes") or []:
        bad = [k for k, v in (r.get("checks") or {}).items() if v is not True]
        routes.append({"route": r["route"], "passed": bool(r.get("passed")), "checks": r.get("checks") or {},
                       "why": ("failed: " + ", ".join(bad)) if bad else None})
    out = {"schema": doc["schema"], "recorded_by": doc["recorded_by"], "at": doc["at"], "board": doc["board"],
           "sample": doc["sample"], "zephyr": {"sha": doc["zephyr"]["sha"], "version": doc["zephyr"].get("version")},
           "west": doc.get("west"),
           "modules": {"mode": "pinned" if mods else "none", "names": [m["name"] for m in mods],
                       "shas": [m["sha"] for m in mods]},
           "toolchain": {"wants": tc.get("wants"), "chosen": ".".join(map(str, chosen)) if chosen else None,
                         "missing": tc.get("missing")},
           "clones_untouched": doc.get("clones_untouched"), "routes": routes, "route": doc.get("route")}
    if doc.get("why"):
        out["why"] = TOOLCHAIN_MISSING if tc.get("missing") else "no route"
    return out


def default_app_root(rows: list[dict]) -> Path | None:
    for r in rows:
        ad = Path(r["abspath"]) / "embarch" / "atlas"
        if ad.is_dir():
            return ad / ".work"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The platform gate: does a Zephyr build accept Zephyr and modules from plain "
                                             "trees outside the west workspace? Writes nothing in the clones.")
    ap.add_argument("--workspace", required=True, help="the real west workspace (read only)")
    ap.add_argument("--west", help="the west executable (default: <workspace>/venv/bin/west, else PATH)")
    ap.add_argument("--revision", help="the Zephyr commit or tag to build (default: the clone's HEAD)")
    ap.add_argument("--board", default="native_sim")
    ap.add_argument("--module", action="append", default=[], help="a module the revision's own west.yml pins, taken from "
                    "a plain tree at that pin (default: none; a placeholder module keeps west from adding the workspace's)")
    ap.add_argument("--app-root", help="a directory inside the workspace where the gate may copy hello_world for the "
                    "west -z route (default: the first project's embarch/atlas/.work)")
    ap.add_argument("--sdk-root", action="append", help="where Zephyr SDKs are installed (default: ~ and /opt)")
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
    by_name = {r["name"]: r for r in rows}
    sha = PL.rev_parse(zclone, a.revision or "HEAD")
    if not sha:
        raise SystemExit(f"{a.revision} is not a commit in {zclone}")
    pins = pinned_modules(zclone, sha, a.module) if a.module else {}
    clones = {"zephyr": zclone}
    for name in pins:
        if name not in by_name:
            raise SystemExit(f"--module {name}: the workspace has no clone of it")
        clones[name] = Path(by_name[name]["abspath"]).resolve()
        if not PL.rev_parse(clones[name], pins[name]["revision"]):
            raise SystemExit(f"--module {name}: {pins[name]['revision']} is not in {clones[name]}")
    before = {n: (listing(common_dir(c)), listing(git_dir(c))) for n, c in clones.items()}
    store = out / "store"
    base = store / "zephyr" / zclone.name
    materialize(zclone, sha, base, out)
    mods, used_modules = [], []
    for name, p in pins.items():
        msha = PL.rev_parse(clones[name], p["revision"])
        dst = store / name / clones[name].name
        materialize(clones[name], msha, dst, out)
        mods.append(str(dst))
        used_modules.append({"name": name, "sha": msha, "path": str(dst)})
    if not mods:
        mods.append(str(placeholder_module(out / "placeholder")))
    wants_text = (base / "SDK_VERSION").read_text(encoding="utf-8").strip() if (base / "SDK_VERSION").is_file() else None
    sdks = installed_sdks([Path(x).expanduser() for x in (a.sdk_root or ["~", "/opt"])])
    sdk = choose_sdk(version_tuple(wants_text) if wants_text else None, sdks)
    doc = {"schema": 1, "recorded_by": "tools/platform_gate.py",
           "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "board": a.board, "sample": str(SAMPLE),
           "zephyr": {"sha": sha, "version": None},
           "modules": used_modules or [{"name": PLACEHOLDER, "placeholder": True}],
           "toolchain": {"wants": wants_text, "installed": [str(d) for _, d in sdks], "chosen": str(sdk) if sdk else None},
           "west": subprocess.run([west, "--version"], capture_output=True, text=True).stdout.strip(), "routes": [],
           "route": None}
    vf = PL.show(zclone, sha, "VERSION")
    if vf:
        from embarch_atlas.platform import parse_version
        doc["zephyr"]["version"] = parse_version(vf.decode())
    results = doc["routes"]
    if wants_text and sdk is None:
        doc["toolchain"]["missing"] = TOOLCHAIN_MISSING
        doc["why"] = f"{TOOLCHAIN_MISSING}: the tree wants Zephyr SDK {wants_text}; installed: " + (
            ", ".join(str(d) for _, d in sdks) or "none")
    else:
        mlist = "-DZEPHYR_MODULES=" + ";".join(mods)
        env = clean_env(west, sdk)
        replaced = [Path(r["abspath"]).resolve() for r in rows]
        app_root = Path(a.app_root).resolve() if a.app_root else default_app_root(rows)
        if app_root is None or not app_root.is_relative_to(topdir):
            raise SystemExit("--app-root: name a directory inside the workspace where the gate may write "
                             "(an atlas's embarch/atlas/.work)")
        app = app_root / "platform-gate" / SAMPLE.name
        if app.exists():
            shutil.rmtree(app)
        shutil.copytree(base / SAMPLE, app)
        b1 = out / "build-west-z"
        cmd = [west, "-z", str(base), "build", "-d", str(b1), "-b", a.board, "-s", str(app), "-p", "always", "--", mlist]
        rc = run(cmd, topdir, env, out / "west-z.log")
        results.append({"route": "west-z", "cwd": str(topdir), "source": str(app),
                        **check(b1, rc, base, mods, topdir, replaced, [app])})
        thin = thin_workspace(out / "thin", base, sha, by_name.get("zephyr", {}).get("url"))
        b2 = thin / "build"
        cmd = [west, "build", "-d", str(b2), "-b", a.board, "-s", str(thin / "zephyr" / SAMPLE), "-p", "always", "--", mlist]
        rc = run(cmd, thin, env, out / "thin.log")
        results.append({"route": "thin", "cwd": str(thin), "source": str(thin / "zephyr" / SAMPLE),
                        **check(b2, rc, base, mods, thin, replaced)})
        b3 = out / "build-cmake"
        if b3.exists():
            shutil.rmtree(b3)
        env3 = {**env, "ZEPHYR_BASE": str(base)}
        rc = run(["cmake", "-GNinja", "-S", str(base / SAMPLE), "-B", str(b3), f"-DBOARD={a.board}", mlist], out, env3,
                 out / "cmake-configure.log")
        if rc == 0:
            rc = run(["cmake", "--build", str(b3)], out, env3, out / "cmake-build.log")
        results.append({"route": "cmake", "cwd": str(out), "source": str(base / SAMPLE),
                        **check(b3, rc, base, mods, None, replaced)})
    after = {n: (listing(common_dir(c)), listing(git_dir(c))) for n, c in clones.items()}
    doc["clones_untouched"] = before == after
    passed = [r["route"] for r in results if r["passed"]]
    doc["route"] = passed[0] if passed and doc["clones_untouched"] else None
    (out / FULL_RECORD).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    Path(a.record).parent.mkdir(parents=True, exist_ok=True)
    Path(a.record).write_text(json.dumps(public_record(doc), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if doc.get("why"):
        print(doc["why"])
    for r in results:
        print(f"{r['route']:7} {'PASS' if r['passed'] else 'FAIL'}  {r['why'] or ''}")
    print(f"modules: {', '.join(m['name'] for m in doc['modules'])}; SDK: {doc['toolchain']['chosen'] or 'none chosen'}")
    print(f"clones untouched: {doc['clones_untouched']}")
    print(f"recorded route: {doc['route']} -> {a.record} (the full record, with paths: {out / FULL_RECORD})")
    if doc["toolchain"].get("missing"):
        return EXIT_TOOLCHAIN
    return 0 if doc["route"] else EXIT_NO_ROUTE


if __name__ == "__main__":
    sys.exit(main())
