from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import common
from . import usedfiles as UF

WORKTREES = "worktrees"
BENCH_RECORD = "embarch-build.json"
SCRATCH_MARKERS = (".embarch-build-each",)
CLOCK_GRACE_S = 2.0
QUEUE_TTL_S = 600
TOOL_DEFINES = ("ZEPHYR_MODULES", "EXTRA_ZEPHYR_MODULES", "ZEPHYR_BASE", "BUILD_VERSION", "CMAKE_EXPORT_COMPILE_COMMANDS",
                "WEST_PYTHON", "PYTHON_PREFER", "APP_DIR", "SNIPPET")
_NOTED: set[str] = set()


class Refused(RuntimeError):
    pass


def worktree_id(fw: Path) -> str:
    real = os.path.realpath(str(fw))
    return f"{Path(real).name}-{hashlib.sha256(real.encode()).hexdigest()[:8]}"


def layer_root(ad: Path, fw: Path) -> Path:
    return Path(ad) / WORKTREES / worktree_id(fw)


def bench_record(bdir: Path) -> dict | None:
    p = Path(bdir) / BENCH_RECORD
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text())
    except ValueError:
        return {}


def image_dir(bdir: Path) -> Path:
    from .kconfig import image_dir as KD
    try:
        return KD(Path(bdir), ".config", None)
    except (FileNotFoundError, OSError, RuntimeError):
        return Path(bdir)


def zephyr_folder(bdir: Path) -> bool:
    zdir = image_dir(bdir)
    return (zdir / "CMakeCache.txt").is_file() and (zdir / "zephyr").is_dir()


def _rel(path: str, fw: Path) -> str:
    try:
        return os.path.relpath(os.path.realpath(path), os.path.realpath(str(fw)))
    except ValueError:
        return path


def identity(bdir: Path, fw: Path) -> dict[str, Any]:
    bdir = Path(bdir)
    zdir = image_dir(bdir)
    info = UF.build_info(zdir)
    cm = info.get("cmake") or {}
    board = cm.get("board") or {}
    lists = UF.config_lists(zdir)
    defs = UF.defines(bdir, zdir)
    cmd = str((info.get("west") or {}).get("command") or "")
    try:
        toks = shlex.split(cmd)
    except ValueError:
        toks = cmd.split()
    snippets = sorted({toks[i + 1] for i, t in enumerate(toks[:-1]) if t in ("-S", "--snippet")}
                      | {s for s in str(defs.get("SNIPPET", "")).split(";") if s})
    sysbuild = (bdir / "domains.yaml").is_file() or bool(cm.get("sysbuild"))
    app = (cm.get("application") or {}).get("source-dir")
    return {
        "board": board.get("name"), "qualifiers": board.get("qualifiers") or None, "revision": board.get("revision") or None,
        "app": _rel(app, fw) if app else None,
        "fragments": [_rel(f, fw) for f in lists["kconfig"] if not f.endswith("extra_kconfig_options.conf")],
        "devicetree": [_rel(f, fw) for f in lists["devicetree"]],
        "defines": {k: v for k, v in sorted(defs.items()) if k not in TOOL_DEFINES},
        "snippets": snippets, "sysbuild": sysbuild, "image": zdir.name if zdir != bdir else "application",
        "file_suffix": defs.get("FILE_SUFFIX"),
    }


def ic_key(ident: dict) -> str:
    return "ic-" + hashlib.sha256(json.dumps(ident, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def _finished(rec: dict | None) -> float | None:
    return UF.epoch_of((rec or {}).get("finished_at"))


def check_folder(bdir: Path, fw: Path) -> tuple[dict, Path]:
    bdir = Path(bdir)
    if not bdir.is_dir():
        raise Refused(f"{bdir} is not a folder")
    if any(m in bdir.resolve().parts for m in SCRATCH_MARKERS):
        raise Refused(f"{bdir} is a scratch clone's build, not this working tree's")
    rec = bench_record(bdir)
    if rec is None:
        raise Refused(f"{bdir} was not built by the EmbArch build tool (no {BENCH_RECORD}): the atlas loads bench builds only")
    if rec.get("success") is False:
        raise Refused(f"{bdir}: its last build failed")
    fin = _finished(rec)
    zdir = image_dir(bdir)
    dts = zdir / "zephyr" / "zephyr.dts"
    if fin is None:
        raise Refused(f"{bdir}: {BENCH_RECORD} has no finish time")
    if dts.is_file() and dts.stat().st_mtime > fin + CLOCK_GRACE_S:
        raise Refused(f"{bdir}: the compiled devicetree is newer than the build's finish marker (a build is running or stopped half-way)")
    app = (UF.build_info(zdir).get("cmake") or {}).get("application", {}).get("source-dir")
    if app and not os.path.realpath(app).startswith(os.path.realpath(str(fw)) + os.sep) and os.path.realpath(app) != os.path.realpath(str(fw)):
        raise Refused(f"{bdir} was built from {app}, not from this working tree ({fw})")
    return rec, zdir


def fingerprint(bdir: Path, zdir: Path, rec: dict, ident: dict) -> str:
    h = hashlib.sha256(ic_key(ident).encode())
    h.update(str(rec.get("finished_at")).encode())
    for f in (zdir / "zephyr" / "zephyr.dts", zdir / "zephyr" / ".config"):
        h.update(f.read_bytes() if f.is_file() else b"-")
    return h.hexdigest()[:16]


def default_extract(ad: Path, bdir: Path) -> tuple[dict | None, dict | None, list[str]]:
    from . import buildq, query
    a = query.Atlas(ad)
    src = buildq.named(a, str(bdir))
    notes = []
    src.load_dt()
    if src.dt is None:
        notes.append(f"devicetree not loaded: {src.dt_why}")
    src.load_kconfig()
    if src.kconfig is None:
        notes.append(f"configuration not loaded: {src.kconfig_why}")
    return src.dt, src.kconfig, notes


def product_identity(ad: Path, atlas: Path | None) -> dict | None:
    if atlas is None:
        return None
    try:
        return (common.read_json(Path(atlas) / "atlas.json").get("build") or {}).get("identity")
    except (OSError, ValueError):
        return None


def load(ad: Path, bdir: Path, fw: Path | None = None, atlas: Path | None = None,
         extract: Callable[[Path, Path], tuple[dict | None, dict | None, list[str]]] | None = None) -> dict:
    ad, bdir = Path(ad), Path(bdir)
    if fw is None:
        from . import project
        fw = project.fw_dir(ad, project.load_config(ad))
    if atlas is None:
        from .query import current_atlas
        atlas = current_atlas(ad)
    rec, zdir = check_folder(bdir, fw)
    ident = identity(bdir, fw)
    ic = ic_key(ident)
    root = layer_root(ad, fw) / "builds" / ic
    root.mkdir(parents=True, exist_ok=True)
    fp = fingerprint(bdir, zdir, rec, ident)
    with open(root / ".lock", "a+") as lk:
        try:
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"state": "running", "ic": ic, "dir": str(root)}
        done = _json(root / "loaded.json")
        if done and done.get("fingerprint") == fp:
            return {"state": "loaded already", "ic": ic, "dir": str(root)}
        failed = _json(root / "failed.json")
        if failed and failed.get("fingerprint") == fp:
            return {"state": "failed before", "ic": ic, "why": failed.get("why"), "dir": str(root)}
        stages: dict[str, float] = {}
        try:
            t0 = time.monotonic()
            dt, kc, notes = (extract or default_extract)(ad, bdir)
            stages["devicetree and configuration"] = round(time.monotonic() - t0, 3)
            if dt is None and kc is None:
                raise RuntimeError("; ".join(notes) or "nothing loaded")
            t1 = time.monotonic()
            rows = UF.fw_ledger(bdir, None, fw)
            stages["ledger"] = round(time.monotonic() - t1, 3)
        except Exception as e:
            common.write_json(root / "failed.json", {"fingerprint": fp, "why": str(e)[-500:], "at": time.time()})
            return {"state": "failed", "ic": ic, "why": str(e), "dir": str(root)}
        tmp = root / f"stage-{os.getpid()}"
        if tmp.exists():
            shutil.rmtree(tmp)
        (tmp / "build").mkdir(parents=True)
        if dt is not None:
            common.write_json(tmp / "dt.json", dt)
        if kc is not None:
            common.write_json(tmp / "kconfig.json", kc)
        UF.write(tmp / UF.FW_FILE, rows)
        for f in (".config", "zephyr.dts"):
            src = zdir / "zephyr" / f
            if src.is_file():
                shutil.copy2(src, tmp / "build" / f)
        product = product_identity(ad, atlas)
        stamp = {"id": f"{(atlas.name if atlas else 'atlas')}+{ic}", "layer": "build", "image_configuration": ic,
                 "identity": ident, "product": product is not None and product == ident, "build_dir": str(bdir),
                 "finished_at": rec.get("finished_at"), "board": ident["board"], "app": ident["app"],
                 "pinned": atlas.name if atlas else None, "notes": notes}
        common.write_json(tmp / "atlas.json", stamp)
        for name in ("dt.json", "kconfig.json", UF.FW_FILE, "atlas.json"):
            if (tmp / name).exists():
                os.replace(tmp / name, root / name)
        (root / "build").mkdir(exist_ok=True)
        for f in (tmp / "build").iterdir():
            os.replace(f, root / "build" / f.name)
        shutil.rmtree(tmp, ignore_errors=True)
        (root / "failed.json").unlink(missing_ok=True)
        common.write_json(root / "loaded.json", {"fingerprint": fp, "stages": stages, "at": time.time(), "notes": notes})
        return {"state": "loaded", "ic": ic, "product": stamp["product"], "stages": stages, "dir": str(root), "notes": notes}


def _json(p: Path) -> Any:
    try:
        return common.read_json(p)
    except (OSError, ValueError):
        return None


def product_layer(ad: Path, atlas: Path | None, fw: Path) -> Path | None:
    builds = layer_root(ad, fw) / "builds"
    if not builds.is_dir() or atlas is None:
        return None
    best = None
    for d in sorted(builds.iterdir()):
        st = _json(d / "atlas.json")
        if not st or not st.get("product") or st.get("pinned") != atlas.name or not (d / "loaded.json").is_file():
            continue
        t = float(st.get("finished_at") or 0) if isinstance(st.get("finished_at"), (int, float)) else 0.0
        if best is None or t > best[0]:
            best = (t, d)
    return best[1] if best else None


def candidates(ad: Path, fw: Path) -> list[Path]:
    out = []
    roots = [fw]
    try:
        from . import project
        bench = (project.load_config(ad).get("bench") or {}).get("build_dirs") or []
        roots += [Path(os.path.expanduser(str(b))) for b in bench]
    except (FileNotFoundError, OSError, ValueError):
        pass
    for r in roots:
        if not r.is_dir():
            continue
        for d in sorted(r.iterdir()):
            if not d.is_dir():
                continue
            if (d / "CMakeCache.txt").is_file() or (d / "domains.yaml").is_file() or (d / BENCH_RECORD).is_file():
                out.append(d)
    return out


def spawn_load(ad: Path, bdir: Path, fw: Path) -> None:
    subprocess.Popen([sys.executable, "-m", "embarch_atlas.cli", "--atlas-dir", str(ad), "load", "--build-dir", str(bdir)],
                     cwd=str(fw), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, env={**os.environ, "EMBARCH_ATLAS_FW": str(fw)})


def pull(ad: Path, atlas: Path | None, fw: Path, spawn: Callable[[Path, Path, Path], None] | None = None) -> list[str]:
    notes = []
    root = layer_root(ad, fw)
    for d in candidates(ad, fw):
        rec = bench_record(d)
        if rec is None:
            key = str(d.resolve())
            if key not in _NOTED:
                _NOTED.add(key)
                notes.append(f"{d} was not built by the EmbArch build tool, so the atlas does not load it: build with "
                             "embarch-api's `build` tool")
            continue
        try:
            rec, zdir = check_folder(d, fw)
        except Refused:
            continue
        ident = identity(d, fw)
        ic = ic_key(ident)
        fp = fingerprint(d, zdir, rec, ident)
        lroot = root / "builds" / ic
        if (_json(lroot / "loaded.json") or {}).get("fingerprint") == fp:
            continue
        if (_json(lroot / "failed.json") or {}).get("fingerprint") == fp:
            continue
        root.mkdir(parents=True, exist_ok=True)
        with open(root / "queue.lock", "a+") as lk:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            q = _json(root / "queued.json") or {}
            seen = q.get(fp)
            if seen and time.time() - float(seen) < QUEUE_TTL_S:
                continue
            q[fp] = time.time()
            common.write_json(root / "queued.json", q)
            (spawn or spawn_load)(ad, d, fw)
            notes.append(f"a bench build of this working tree ({d.name}) is loading into the atlas; ask again in a minute")
    return notes


def cmd_load(args) -> int:
    from . import project
    ad = common.atlas_dir(args.atlas_dir)
    fw = project.fw_dir(ad, project.load_config(ad))
    from . import states
    try:
        r = load(ad, Path(args.build_dir), fw) if zephyr_folder(Path(args.build_dir)) else {}
        store = states.load(ad, Path(args.build_dir), fw)
    except Refused as e:
        print(f"load: refused: {e}")
        states.not_loaded(ad, fw, str(e))
        return 2
    except (OSError, ValueError, LookupError) as e:
        print(f"load: failed: {type(e).__name__}: {e}")
        states.not_loaded(ad, fw, f"{type(e).__name__}: {e}")
        return 1
    print(json.dumps({**r, "store": store.name, "check": states.after_load(ad, store, fw),
                      "old_boards": states.st.read_json(store / states.LOADED).get("old_boards") or []}, indent=1))
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("load", help="make the fact store of a finished build of the working tree (and, for Zephyr, the 0.x "
                                    "layer); builds of the EmbArch build tool only, idempotent, one at a time")
    p.add_argument("--build-dir", required=True)
    p.set_defaults(func=cmd_load)


def answering_layer(ad: Path, atlas: Path | None) -> Path | None:
    if atlas is None:
        return None
    from . import project
    try:
        fw = project.fw_dir(ad, project.load_config(ad))
    except (FileNotFoundError, OSError, ValueError):
        return None
    layer = product_layer(ad, atlas, fw)
    if layer is None:
        return None
    st = _json(layer / "atlas.json") or {}
    pinned = _json(Path(atlas) / "atlas.json") or {}
    built = UF.epoch_of(st.get("finished_at"))
    created = UF.epoch_of(pinned.get("created"))
    if built is None or (created is not None and built <= created):
        return None
    return layer


def layer_label(atlas: Path, layer: Path) -> str:
    st = _json(layer / "atlas.json") or {}
    t = UF.epoch_of(st.get("finished_at"))
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)) if t else "unknown time"
    return f"atlas {Path(atlas).name} + bench build of the working tree ({st.get('image_configuration')}, finished {when})"
