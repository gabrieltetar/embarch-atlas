"""Firmware states: one checked store a state and target, made from a finished build, or from a commit someone asks about.

A state is `<target>@<commit12>`, with `+<digest>` for a tree with edits, or `<target>@hardware` before any build. A commit is built in
a worktree of its own and then loaded like any finished build, so both ways give the same bytes. A dirty tree is never built here.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from .factstore import readers
from .factstore import store as st
from .load import CLOCK_GRACE_S, TOOL_DEFINES, Refused, zephyr_folder
from .serve import stores as stores_mod
from .serve.fresh import KEPT

STATES = "states"
KEEP = 8                    # stores: the newest, whatever their target
KEEP_SESSIONS_S = 30 * 24 * 3600         # what replies printed and what sessions did, since each file was last written
KEEP_CACHED = 3             # index and freshness entries beside them
HARDWARE = "hardware"
LOADED = "loaded.json"      # beside a store: the build it was made from
SIGNED = "signed.json"      # beside a store a signed report cites: whoever signs puts it there, and the store is never evicted
ANSWERS = "engineer/answers.jsonl"
SESSION = "session"
NO_BUILD = "no build of this target was loaded yet"
FIELDS = {"nrf5": ("dir", "make", "target_name"), "stm32cube": ("configuration", "ioc", "project_paths", "drives"),
          "cmsis": ("configuration",)}      # what a target of atlas.toml, or a build's record, says of an image for its reader
ROLES = {"zephyr": "platform", "platform": "sdk"}
HARDWARE_INPUTS = ("atlas.toml", "inventory", "boards", "docs", "cache/llm", ANSWERS)
NOT_READ = ("worklist.json", "carried.json")        # what `update` leaves beside a document for the translator
PLATFORMS = {"zephyr": "zephyr", "nrf5": "nRF5 SDK", "stm32cube": "STM32Cube", "cmsis": "CMSIS"}


class RefusedStore(ValueError):
    """A store its check refuses: it is never served, and its errors say why."""


# ---------------------------------------------------------------- what the project says

def config_of(ad: Path) -> dict:
    from .project import load_config
    return load_config(ad)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")


def target_row(cfg: Mapping[str, Any], name: str | None) -> dict:
    rows = cfg.get("targets") or []
    if name is None and len(rows) == 1:
        return rows[0]
    row = next((t for t in rows if t.get("name") == name), None)
    if row is None:
        raise Refused(f"name one target of atlas.toml ({', '.join(str(t.get('name')) for t in rows) or 'it has none'})"
                      + (f": {name!r} is not one" if name else ""))
    return row


def request_for(ad: Path, cfg: Mapping[str, Any], target: Mapping[str, Any], key: str, image: Mapping[str, Any]) -> dict:
    """What the readers are asked for. The documents are read where the project is configured, not in the tree that was built."""
    from .project import configured_fw
    binding = image["binding"]
    fw = configured_fw(ad, dict(cfg))
    platform = {"name": PLATFORMS[binding], "version": "unknown", "root": "fw", **(target.get("platform") or {}), **(image.get("platform") or {})}
    request = {"project": fw.name, "target": target["name"], "label": key, "roots": {"fw": "firmware"},
               "hardware": {"atlas": str(ad), "target": target["name"], "fw_path": str(fw), "fw_root": "fw" if binding == "nrf5" else "hw"},
               "images": [{"role": "application", "target": target["name"], **image, "name": slug(target["name"]), "platform": platform}]}
    if (Path(ad) / ANSWERS).is_file():
        request["hardware"]["declarations"] = str(Path(ad) / ANSWERS)
    return request


def excluded(fw: Path, bdir: Path) -> list[str]:
    """What the readers leave out of the tree: the atlas's folder, this build's, and any untracked folder that holds only builds."""
    counted = stores_mod.changed_files(fw, "HEAD")
    entries = (stores_mod.git(fw, "ls-files", "--others", "--exclude-standard", "--directory", "-z") or "").split("\0")
    out = {stores_mod.ATLAS_FOLDER, *(e for e in entries if e.endswith("/") and not any(n.startswith(e) for n in counted))}
    if bdir.is_relative_to(fw) and bdir != fw:
        out.add(bdir.relative_to(fw).as_posix() + "/")
    return sorted(out)


# ---------------------------------------------------------------- one finished build, by binding

def zephyr_target(cfg: Mapping[str, Any], ident: Mapping[str, Any], name: str | None) -> dict:
    """The target of atlas.toml a build is of, by board, application and the defines the target asks for."""
    spec = lambda *parts: "".join(p for p in parts if p)
    board, revision, soc = ident["board"], ident["revision"], ident["qualifiers"]
    names = {spec(board, r and "@" + r, q and "/" + q) for r in (None, revision) for q in (None, soc)}

    def asked(t: Mapping[str, Any]) -> dict[str, str]:
        return dict(a[2:].partition("=")[::2] for a in t.get("extra_args") or [] if a.startswith("-D"))
    fits = [t for t in cfg.get("targets") or [] if name in (None, t.get("name")) and t.get("board") in (None, *names)
            and t.get("app") in (None, ident["app"]) and all(ident["defines"].get(k.partition(":")[0]) == v for k, v in asked(t).items())]
    if not fits:
        raise Refused(f"no target of atlas.toml{f' named {name}' if name else ''} has board {spec(board, revision and '@' + revision)} "
                      f"and app {ident['app']}")
    return max(fits, key=lambda t: (len(asked(t)), t.get("board") is not None))


def zephyr_build(cfg: Mapping[str, Any], bdir: Path, zdir: Path, fw: Path, name: str | None) -> tuple[dict, dict, dict]:
    """The target, the image and the roots: Zephyr, and each module a devicetree input or a compiled file of the image comes from."""
    from .factstore.readers import zephyr as zr
    from .load import identity
    if not (zdir / zr.DTS_OUT).is_file():
        raise Refused(f"{bdir} holds no application image with a compiled devicetree")
    ident, meta = identity(bdir, fw), zr.build_meta(zdir)
    base = Path(meta.zephyr_base)
    if not meta.zephyr_base or not base.is_dir():
        raise Refused(f"the Zephyr tree this build used is gone: {meta.zephyr_base or 'not named'}")
    deps = zdir / zr.DTS_DEPS
    commands = zdir / zr.CC_OUT
    used = zr.make_deps(zr.read_text(deps)) if deps.is_file() else []
    used += [str(e.get("file")) for e in json.loads(zr.read_text(commands))] if commands.is_file() else []
    roots = {"zephyr": base}
    for module, path in meta.modules.items():
        if path and os.path.realpath(path) != os.path.realpath(fw) and module not in ("fw", "zephyr", zr.BUILD_ROOT) \
                and any(u.startswith(path.rstrip("/") + "/") for u in used):
            roots[module] = Path(path)
    return zephyr_target(cfg, ident, name), {"binding": "zephyr", "platform": {"root": "zephyr"}}, roots


def zephyr_identity(identity: dict, bdir: Path) -> dict:
    """The identity without what depends on who ran the build: the tool's own defines, the build folder, the order of the flags."""
    defines = {k: v for k, v in sorted(identity["defines"].items()) if k.partition(":")[0] not in TOOL_DEFINES}
    sysbuild = (bdir / "domains.yaml").is_file()
    board = identity["board"] + (f"@{identity['revision']}" if identity["revision"] else "")
    step = ["west build", *(["--sysbuild"] if sysbuild else []), "-b", board, *(x for s in identity["snippets"] for x in ("-S", s)),
            *(["--", *(f"-D{k}={v}" for k, v in defines.items())] if defines else [])]
    return {**identity, "defines": defines, "sysbuild": sysbuild, "recipe": {"by": "project", "steps": [" ".join(step)]}}


def other_build(cfg: Mapping[str, Any], bdir: Path, fw: Path, rec: Mapping[str, Any], name: str | None) -> tuple[dict, dict, dict]:
    """nRF5 SDK, STM32Cube and bare CMSIS: the folder does not say what it is, so the target of atlas.toml does, or the record."""
    row = target_row(cfg, name)
    said = {k: v for k, v in {**row, **rec}.items() if k in ("binding", "toolchain", "platform", *(x for f in FIELDS.values() for x in f))}
    binding = said.get("binding")
    if binding not in FIELDS or row.get("binding", binding) != binding:
        raise Refused(f"{bdir} is no Zephyr build: its record or target {row['name']} of atlas.toml says which `binding` it is, one of "
                      f"{', '.join(FIELDS)}, and they agree")
    if rec.get("source_dir") and os.path.realpath(rec["source_dir"]) != os.path.realpath(fw):
        raise Refused(f"{bdir} was built from {rec['source_dir']}, not from this working tree ({fw})")
    fields = {k: said[k] for k in FIELDS[binding] if k in said}
    platform = dict(said.get("platform") or {})
    roots = {"platform": Path(platform.pop("path"))} if platform.get("path") else {}
    image = {"binding": binding, "platform": {**platform, **({"root": "platform"} if roots else {})}}
    if row.get("build"):
        image["recipe"] = {"by": "project", "steps": [command_text(row["build"])]}
    if binding == "nrf5":
        make = {"OUTPUT_DIRECTORY": os.path.relpath(bdir, fw / fields.get("dir", ".")), **(fields.get("make") or {})}
        fields.update(dir=fields.get("dir", "."), make=make)
    if said.get("toolchain"):
        roots["toolchain"] = Path(said["toolchain"])
    return row, {**image, **({"stm32cube": fields} if binding == "stm32cube" else fields)}, roots


def command_text(command: str | list[str]) -> str:
    return command if isinstance(command, str) else shlex.join(command)


def finished_build(bdir: Path, fw: Path, cfg: Mapping[str, Any], rec: Mapping[str, Any], zdir: Path,
                   name: str | None) -> tuple[dict, dict, dict]:
    """The target of atlas.toml, the image to ask the readers for and the roots they read, from a finished build's folder and record."""
    name = name or rec.get("target")
    if zephyr_folder(bdir):
        return zephyr_build(cfg, bdir, zdir, fw, name)
    return other_build(cfg, bdir, fw, rec, name or target_leaving(cfg, bdir, fw))


def target_leaving(cfg: Mapping[str, Any], bdir: Path, fw: Path) -> str | None:
    """The one target of atlas.toml whose `outputs` is this folder: the build tool knows folders, not targets."""
    names = [t["name"] for t in cfg.get("targets") or [] if t.get("outputs") and (fw / t["outputs"]).resolve() == Path(bdir).resolve()]
    return names[0] if len(names) == 1 else None


def keep_build(binding: str, zdir: Path, out: Path) -> None:
    """The files of the build the freshness check reads: the next build writes over the folder."""
    if binding == "nrf5":
        shutil.copytree(zdir, out / KEPT, ignore=shutil.ignore_patterns("*.o", "*.hex", "*.bin"))
    if binding != "zephyr":
        return
    from .factstore.readers import zephyr as zr
    for rel in (zr.CACHE, zr.INFO_OUT, zr.MODULES, zr.DTS_OUT, zr.DTS_DEPS, zr.KCONFIG_SOURCES):
        if (zdir / rel).is_file():
            (out / KEPT / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(zdir / rel, out / KEPT / rel)


# ---------------------------------------------------------------- making a store

def root_of(atlas_dir: Path) -> Path:
    return Path(atlas_dir) / STATES


def folder(atlas_dir: Path, state: str) -> Path:
    """Where the store of a firmware state lies."""
    return root_of(atlas_dir) / state


def settle(out: Path, bdir: Path) -> None:
    """Write the manifest again with each identity settled, so that two ways of making one build give one store."""
    store = st.Store(json.loads(st.read_text(out / st.MANIFEST)), [], [])
    manifest = store.manifest
    for image in manifest["images"]:
        if image["binding"] == "zephyr" and image["built"]:
            image["identity"] = zephyr_identity(image["identity"], bdir)
        image["ic"] = st.image_config_id(image["identity"])
    manifest["state"]["id"] = st.state_id(manifest["state"]["roots"], [i["ic"] for i in manifest["images"]])
    manifest["content"] = st.content_of(manifest["files"], manifest)
    st.write_text(out / st.MANIFEST, json.dumps(manifest, sort_keys=True, indent=1, ensure_ascii=False) + "\n")


def edited_since(store: st.Store, fw: Path, when: float) -> list[str]:
    """The firmware files the build read, and the tree's edits, that changed after it: its outputs are not theirs."""
    names = {s["path"] for s in store.sources.values() if s["kind"] == "file" and s.get("root") == "fw"}
    out = []
    for name in sorted(names | set(stores_mod.changed_files(fw, "HEAD"))):
        path = fw / name
        while not os.path.lexists(path):        # deleted: the folder it was in says when
            path = path.parent
        if path.lstat().st_mtime > when + CLOCK_GRACE_S:
            out.append(name)
    return out


def place(ad: Path, state: str, make: Callable[[Path], None]) -> Path:
    """Make a store beside the others and move it into place whole."""
    out, tmp = folder(ad, state), root_of(ad) / f".new-{state}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        make(tmp)
        if out.exists():
            old = root_of(ad) / f".old-{state}"
            shutil.rmtree(old, ignore_errors=True)
            out.rename(old)
            tmp.rename(out)
            shutil.rmtree(old)
        else:
            tmp.rename(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def hardware_key(ad: Path) -> str:
    """The boards' and documents' translations, the ordered lists and the code that reads them, by content."""
    from .bomfile import files
    from .project import configured_fw
    from .serve.cache import code_key, file_sha
    cfg = config_of(ad)
    sheets = files(configured_fw(ad, cfg) / ((cfg.get("project") or {}).get("sources") or "embarch/hardware"))     # read as they are, not translated
    rows = [[p.name, file_sha(p)] for p in sheets]
    for name in HARDWARE_INPUTS:
        top = Path(ad) / name
        rows += [[p.relative_to(ad).as_posix(), file_sha(p)] for p in (sorted(top.rglob("*")) if top.is_dir() else [top]) if p.is_file() and p.name not in NOT_READ]
    return st.digest(st.canon([code_key(), rows]))


def made_from(bdir: Path, rec: Mapping[str, Any], state: str, hardware: str) -> str:
    """The build and the hardware side a store comes from: the same again is not loaded twice."""
    return st.digest(st.canon([state, str(bdir), dict(rec), hardware]))


@contextlib.contextmanager
def one_at_a_time(ad: Path) -> Iterator[None]:
    """One load or update of an atlas at a time: the next one waits for its turn."""
    root_of(ad).mkdir(parents=True, exist_ok=True)
    with open(root_of(ad) / ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def boards_of(ad: Path) -> list[str]:
    from . import boardfiles
    return boardfiles.labels(ad)


def renew_boards(ad: Path, cfg: Mapping[str, Any]) -> list[str]:
    """Translate again each board an older translator made; what is still an older one's is returned, and said."""
    from . import translate
    rows = translate.boards(ad, cfg, drawings=False)
    for row in rows:
        if row.state != translate.SAME:
            log(row.line())
    return [row.line() for row in rows if row.state in translate.BEHIND]


def load(atlas_dir: Path, build_dir: Path, fw: Path | None = None, target: str | None = None) -> Path:
    """Make the store of a finished build and return its folder; the same build gives the same bytes.

    `fw` is the tree it was built from: the checkout this process works on, unless given."""
    from . import project
    from .load import check_folder
    ad, bdir = Path(atlas_dir).resolve(), Path(build_dir).resolve()
    cfg = config_of(ad)
    fw = Path(fw or project.fw_dir(ad, cfg)).resolve()
    rec, zdir = check_folder(bdir, fw)
    row, image, roots = finished_build(bdir, fw, cfg, rec, zdir, target)
    key = stores_mod.tree_key(fw)
    if key is None:
        raise Refused(f"{fw} has no commit: a firmware state is a commit, and the edits on it")
    state = f"{slug(row['name'])}@{key}"
    with one_at_a_time(ad):
        old_boards, hardware = renew_boards(ad, cfg), hardware_key(ad)
        source = made_from(bdir, rec, state, hardware)
        if st.read_json(folder(ad, state) / LOADED).get("made_from") == source:
            return folder(ad, state)

        def make(out: Path) -> None:
            request = request_for(ad, cfg, row, key, {**image, "outputs": str(zdir)})
            request["roots"].update({name: ROLES.get(name, "module") for name in roots if name != "toolchain"})
            request["state"] = {"exclude": excluded(fw, bdir)}
            request["toolchain"] = str(roots["toolchain"]) if "toolchain" in roots else None
            builds = {f"build.{slug(row['name'])}": bdir} if image["binding"] == "nrf5" else {}
            store = readers.build({"fw": fw, **roots, **builds}, request, out)
            late = edited_since(store, fw, float(rec.get("started_at") or rec["finished_at"]))
            if late:
                raise Refused(f"{', '.join(late[:3])}{' and more' if len(late) > 3 else ''} changed after this build started or ended: build again")
            settle(out, bdir)
            keep_build(image["binding"], zdir, out)
            st.write_text(out / LOADED, json.dumps({"target": row["name"], "build_dir": str(bdir), "finished_at": rec["finished_at"],
                                                    "fw": str(fw), "made_from": source, "hardware": hardware,
                                                    "old_boards": old_boards}, indent=1, sort_keys=True) + "\n")
        out = place(ad, state, make)
        shutil.rmtree(folder(ad, f"{slug(row['name'])}@{HARDWARE}"), ignore_errors=True)
    return out


def hardware(atlas_dir: Path, target: str | None = None) -> Path:
    """The store of a target with no build yet: its boards and documents, and an image that says it is not built."""
    from . import project
    ad = Path(atlas_dir).resolve()
    cfg = config_of(ad)
    row = target_row(cfg, target)
    fw = project.fw_dir(ad, cfg).resolve()
    request = request_for(ad, cfg, row, HARDWARE, {"binding": row.get("binding", "zephyr"), "unbuilt": NO_BUILD})
    with one_at_a_time(ad):
        loaded = {"target": row["name"], "old_boards": renew_boards(ad, cfg), "hardware": hardware_key(ad)}

        def make(out: Path) -> None:
            readers.build({"fw": fw}, request, out)
            settle(out, fw)
            st.write_text(out / LOADED, json.dumps(loaded, indent=1, sort_keys=True) + "\n")
        return place(ad, f"{slug(row['name'])}@{HARDWARE}", make)


def build(atlas_dir: Path, commit: str, target: str | None = None) -> Path:
    """Build one commit in a tree of its own, then load it; never a dirty tree."""
    from . import build as B
    from .common import no_build, read_json
    ad = Path(atlas_dir).resolve()
    row = target_row(config_of(ad), target)
    if row.get("binding", "zephyr") != "zephyr":
        return declared_build(ad, row, commit)
    cfg = B.target_config(ad, row["name"])
    atlas = B.run_build(ad, cfg, commit, log=log)
    stamp = read_json(atlas / "atlas.json")
    if no_build(stamp):
        raise Refused(f"target {row['name']} has no board yet, so there is nothing to build")
    if not (ad / stamp["build"]["dir"]).is_dir():
        atlas = B.run_build(ad, cfg, commit, force=True, log=log)       # built once, and its folder was removed since
        stamp = read_json(atlas / "atlas.json")
    return load(ad, record(ad / stamp["build"]["dir"]), ad / stamp["build"]["worktree"], row["name"])


def declared_build(ad: Path, row: Mapping[str, Any], commit: str) -> Path:
    """Run the build command a target of another binding declares, `build` leaving `outputs`, both from the repository's top."""
    from . import build as B
    from . import project
    from .load import bench_record
    if not row.get("build") or not row.get("outputs"):
        raise Refused(f"target {row['name']} declares no `build` command and `outputs` folder in atlas.toml: build it with the EmbArch "
                      "build tool, which loads it")
    if row["binding"] == "stm32cube" and (row.get("platform") or {}).get("path"):
        raise Refused(f"target {row['name']} has its HAL outside the repository, and the STM32Cube reader names files by where the two lie: "
                      "a commit built elsewhere would not give the same store. Build it with the EmbArch build tool, which loads it")
    cfg = config_of(ad)
    name, repo = project.configured_fw(ad, cfg).name, project.fw_dir(ad, cfg)
    full = B.resolve_commit(repo, commit)
    tree, command = ad / ".work" / full[:12] / name, command_text(row["build"])
    if (bench_record(tree / row["outputs"]) or {}).get("command") != command:
        tree = B.ensure_worktree(repo, ad, full, name)
        done = subprocess.run(shlex.split(command), cwd=tree, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if done.returncode or not (tree / row["outputs"]).is_dir():
            last = "\n".join((done.stdout + done.stderr).splitlines()[-20:])
            raise B.BuildError(f"`{command}` at {full[:12]} ended with {done.returncode} and "
                               f"{'left' if (tree / row['outputs']).is_dir() else 'no'} {row['outputs']}:\n{last}")
    return load(ad, record(tree / row["outputs"], command), tree, row["name"])


def record(bdir: Path, command: str | None = None) -> Path:
    """Leave the record the EmbArch build tool leaves, unless this folder has one of the same command."""
    from .load import BENCH_RECORD, bench_record
    held = bench_record(bdir)
    if held is None or held.get("command") != command:
        (bdir / BENCH_RECORD).write_text(json.dumps({"success": True, "finished_at": time.time(), "command": command}) + "\n")
    return bdir


def log(text: str) -> None:
    sys.stderr.write(f"{text}\n")


# ---------------------------------------------------------------- picking, checking, evicting

def pick(atlas_dir: Path, repo: Path) -> Path | None:
    """The store that answers for the repository as it is now, or None; of several targets', the one loaded last."""
    p = stores_mod.pick(stores_mod.load_manifests(root_of(atlas_dir)), Path(repo))
    return folder(atlas_dir, p.names[0]) if p is not None and p.matched else None


def checked(store: Path) -> st.Store:
    """The store, if its check passes; raises RefusedStore otherwise."""
    from .serve.cache import refusal
    reason = refusal(Path(store), lambda: st.Store.load(store))
    if reason is not None:
        raise RefusedStore(reason)
    return st.Store.load(store)


def checkouts(repo: Path) -> list[Path]:
    rows = (stores_mod.git(repo, "worktree", "list", "--porcelain", "-z") or "").split("\0")
    return [Path(r[len("worktree "):]) for r in rows if r.startswith("worktree ")] or [Path(repo)]


def evict(atlas_dir: Path, keep: int = KEEP, repo: Path | None = None) -> list[Path]:
    """Remove the stores beyond the `keep` loaded last and return them. One a checkout of the repository answers from stays, and a signed one."""
    from . import project
    ad = Path(atlas_dir)
    repo = Path(repo or project.fw_dir(ad, config_of(ad)))
    held = stores_mod.load_manifests(root_of(ad))
    used = {n for p in (stores_mod.pick(held, tree) for tree in checkouts(repo) if tree.is_dir()) if p is not None for n in p.names}
    order = sorted(held, key=lambda n: ((held[n].root / st.MANIFEST).stat().st_mtime_ns, n), reverse=True)
    gone = [held[n].root for n in order[keep:] if n not in used and not (held[n].root / SIGNED).is_file()]
    for path in gone:
        shutil.rmtree(path)
    return gone


def forget_sessions(atlas_dir: Path, older_than: float = KEEP_SESSIONS_S) -> int:
    """Remove the session files not written to for a month: every reply leaves one, and only its own session reads it."""
    gone = 0
    for path in (Path(atlas_dir) / SESSION).rglob("*"):
        try:
            if path.is_file() and path.stat().st_mtime < time.time() - older_than:
                path.unlink()
                gone += 1
        except FileNotFoundError:       # another load removed it
            continue
    return gone


def not_loaded(ad: Path, fw: Path, why: str) -> None:
    """Leave the reason beside the stores: a session that asks for this state is told it, not to build again."""
    stores_mod.failure_of(root_of(ad)).parent.mkdir(parents=True, exist_ok=True)
    stores_mod.failure_of(root_of(ad)).write_text(json.dumps({"state": stores_mod.tree_key(fw), "why": why}) + "\n")


def after_load(ad: Path, store: Path, repo: Path) -> str:
    """Check the new store, evict old ones, and leave the next server its index: what a load does so that a start does not."""
    from .serve import cache
    try:
        checked(store)
        said = "checked"
    except RefusedStore as e:
        said = f"refused by its check, so its state is not covered: {e}"
    evict(ad, KEEP, repo)
    forget_sessions(ad)
    stores_mod.failure_of(root_of(ad)).unlink(missing_ok=True)
    held = root_of(ad) / cache.HELD_DIR
    try:
        cache.build(cache.parser().parse_args(["--stores", str(root_of(ad)), "--repo", str(repo), "--out", str(held)]))
    except (OSError, ValueError, SystemExit) as e:
        log(f"no index was left for the next server: {e}")
    loaded = stores_mod.load_manifests(root_of(ad))
    cache.prune(held, KEEP_CACHED, max(KEEP, len(loaded)) * 2, max(1, len(stores_mod.by_target(loaded))))
    if said == "checked":
        write_map(ad)
    from . import steer
    steer.write_boundary(store, repo)
    return said


def write_map(ad: Path) -> None:
    """The small map a session loads, of the stores as they are now."""
    from . import common, project
    from .serve import maps
    common.write_text(Path(ad) / project.STORE_MAP, maps.render(stores_mod.load_all(root_of(ad)), "small"))


# ---------------------------------------------------------------- the verb

def cmd_states(args) -> int:
    from . import project
    from .build import BuildError
    from .common import atlas_dir
    ad = atlas_dir(args.atlas_dir)
    try:
        repo = project.fw_dir(ad, config_of(ad))
        if args.action in ("build", HARDWARE):
            store = build(ad, args.name or "HEAD", args.target) if args.action == "build" else hardware(ad, args.target or args.name)
            print(f"{store.name}: {after_load(ad, store, repo)}")
        elif args.action == "evict":
            print("\n".join(f"evicted {p.name}" for p in evict(ad, KEEP, repo)) or "nothing to evict")
        elif args.action == "pick":
            p = stores_mod.pick(stores_mod.load_manifests(root_of(ad)), repo)
            print("\n".join(p.names) if p and p.matched else f"not covered: {p.why if p else 'no store is loaded'}")
        else:
            refused = 0
            for name, root in stores_mod.store_dirs(root_of(ad)).items():
                said = ""
                if args.action == "check":
                    try:
                        said = f": {len(checked(root).facts)} facts, passes"
                    except RefusedStore as e:
                        said, refused = f": refused: {e}", 1
                print(name + said)
            return refused
    except (Refused, BuildError, FileNotFoundError) as e:
        print(f"states: {e}", file=sys.stderr)
        return 1
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("states", help="the firmware states the atlas holds a store of: list, pick, check, evict; `build` makes one of a "
                                      "commit, `hardware` one of a target with no build yet")
    p.add_argument("action", nargs="?", choices=("list", "pick", "check", "evict", "build", HARDWARE), default="list")
    p.add_argument("name", nargs="?", help="build: the commit (default HEAD)")
    p.add_argument("--target", help="a target of atlas.toml, when it has several")
    p.set_defaults(func=cmd_states)
