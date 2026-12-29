from __future__ import annotations

import argparse
import fnmatch
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Mapping

from .. import bridges, clockmath, devparts, rules, settled
from .. import store as st
from ..hwimport import Hardware, hardware_configs, import_hardware
from ..ledger import Ledger, code_hash, file_hash
from ..reader import Versions

BINDINGS = {"zephyr": "zephyr", "nrf5": "nrf5_sdk", "stm32cube": "stm32cube", "cmsis": "cmsis"}
MODULE_API = ("NAME", "VERSION", "PLANES", "read", "source_versions")
REQUEST = "request.json"
IMPORT = st.IMPORT
EXCLUDE = ("embarch/",)
UNBUILT = "no build output was given for this image"
UNSAID = "the binding reader wrote no line for this slot of the frame"
PAIRING_TEXT = "the boards the target names in atlas.toml and every translated document of the project, today's editions"
GIT_ENV = {"GIT_ALLOW_PROTOCOL": "none"}
GLOB = re.compile(r"[*?\[]")
GLOBS = "globs"
SKIPPED_DIRS = (".git",)


@dataclass
class Context:
    ledger: Ledger
    roots: Mapping[str, Path]
    request: Mapping[str, Any]
    image: Mapping[str, Any]
    image_id: str
    slug: str
    hardware: Hardware | None
    configs: list[dict]
    folder: Path | None


def module(binding: str) -> ModuleType:
    if binding not in BINDINGS:
        raise ValueError(f"binding {binding!r} is not one of {', '.join(BINDINGS)}")
    return importlib.import_module(f"{__name__}.{BINDINGS[binding]}")


def git(path: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "--no-optional-locks", "-C", str(path), *args], capture_output=True, check=True,
                              env={**os.environ, **GIT_ENV})
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.decode(st.UTF8, "replace")


def tree_hash(path: Path, exclude: tuple[str, ...]) -> str:
    rows = sorted([str(p.relative_to(path)).replace("\\", "/"), file_hash(p)] for p in path.rglob("*") if p.is_file()
                  and not str(p.relative_to(path)).replace("\\", "/").startswith(exclude))
    return st.digest(st.canon(rows))


def state_root(name: str, path: Path, role: str, exclude: tuple[str, ...] = EXCLUDE, use_git: bool = True) -> dict:
    commit = (git(path, "rev-parse", "HEAD") or "").strip() if use_git else ""
    if not commit:
        return {"name": name, "role": role, "commit": None, "tree": tree_hash(path, exclude), "dirty": [], "untracked": []}
    dirty, untracked = [], []
    for entry in (git(path, "status", "--porcelain=v1", "-z", "--untracked-files=normal") or "").split("\0"):
        if len(entry) < 4:
            continue
        code, rel = entry[:2], entry[3:]
        if rel.startswith(exclude):
            continue
        version = file_hash(path / rel) or st.digest(f"{code} {rel}")
        (untracked if code == "??" else dirty).append({"path": rel, "version": version})
    return {"name": name, "role": role, "commit": commit, "dirty": dirty, "untracked": untracked}


def identity_of(image: Mapping[str, Any], binding: str) -> dict:
    keys = st.contract()["identity"]["common"] + st.contract()["identity"][binding]
    given = dict(image.get("identity") or {})
    base = {"image": image["name"], "binding": binding, "platform": image.get("platform"), "toolchain": image.get("toolchain"),
            "recipe": image.get("recipe") or {"by": "project", "steps": []}}
    return {k: given.get(k, base.get(k)) for k in keys}


def pairing(hw: Hardware | None, configs: list[dict]) -> dict:
    ids = [c["id"] for c in configs]
    return {"configs": ids, "default": ids[0] if ids else None, "documents": list(hw.documents) if hw else [], "prov": "deterministic",
            "basis": {"by": "importer", "text": PAIRING_TEXT, "src": hw.config_source if hw else None}}


def fill_slots(L: Ledger, store: st.Store, entry: Mapping[str, Any]) -> None:
    said: dict[tuple[str, str], set[str]] = {}
    for f in store.select(kind="use", image=entry["id"]):
        said.setdefault((str(f["v"].get("aspect")), str(f["v"].get("subject"))), set()).add(str(f["v"].get("setting")))
    for (aspect, subject), settings in sorted(st.slots(store, entry).items()):
        for setting in sorted(settings - said.get((aspect, subject), set())):
            v = {"aspect": aspect, "subject": subject, "setting": setting, "basis": "read", "how": "build-output"}
            L.gap(f"use:{entry['name']}:{aspect}:{subject.split(':', 2)[2]}#{setting}", v, UNSAID, entry.get("outputs") or [], image=entry["id"])


def make_image(L: Ledger, roots: Mapping[str, Path], request: Mapping[str, Any], image: Mapping[str, Any], hw: Hardware | None,
               configs: list[dict]) -> dict:
    binding, slug = image["binding"], image["name"]
    entry = {"id": f"img:{slug}", "name": slug, "role": image.get("role") or "application", "binding": binding,
             "platform": image.get("platform"), "chip": hw.chip if hw else image.get("chip"), "part": hw.part if hw else image.get("part"),
             "target": image.get("target") or request.get("target"), "pairing": pairing(hw, configs)}
    folder = image.get("outputs")
    if folder is None:
        entry.update(identity=identity_of(image, binding), built=False, outputs=[], unbuilt=image.get("unbuilt") or UNBUILT)
    else:
        mod = module(binding)
        ctx = Context(L, roots, request, image, entry["id"], slug, hw, configs, Path(folder))
        with L.timed(f"binding.{binding}", image=entry["id"]):
            got = mod.read(ctx, image)
        entry.update(got)
        entry.setdefault("identity", identity_of(image, binding))
        settled.confirm_image(L, entry, hw.confirms if hw else ())
        L.reader(f"binding.{binding}", mod.VERSION, code_hash(Path(mod.__file__), Path(clockmath.__file__), *devparts.CODE), mod.PLANES)
        if entry.get("built") and entry["pairing"].get("default"):
            read = st.Store({"images": [entry], "hardware": configs}, list(L.sources.values()), L.fact_rows())
            devparts.write(L, read, entry, [s for s in hw.settled if "claim" in s.draft] if hw else ())
            fill_slots(L, read, entry)
    entry["ic"] = st.image_config_id(entry["identity"])
    return entry


def assemble(L: Ledger, roots: Mapping[str, Path], request: Mapping[str, Any]) -> tuple[dict, list[dict], list[dict]]:
    hw_request = request.get("hardware")
    hw = None
    if hw_request:
        fw = str(hw_request.get("fw_root", "fw"))
        hw = import_hardware(L, {**hw_request, "fw_path": str(roots[fw]) if fw in roots else hw_request.get("fw_path")})
        L.account = hw.account
        roots = {"atlas": Path(hw_request["atlas"]), **{s["name"]: Path(s["atlas"]) for s in hw_request.get("shared") or []}, **roots}
    configs = hardware_configs(request, hw)
    images = [make_image(L, roots, request, i, hw, configs) for i in request.get("images") or []]
    exclude = tuple((request.get("state") or {}).get("exclude") or EXCLUDE)
    no_git = set((request.get("state") or {}).get("no_git") or ())
    state_roots = [state_root(name, Path(roots[name]), role, exclude, name not in no_git)
                   for name, role in sorted((request.get("roots") or {}).items())]
    manifest = {"project": request.get("project"), "target": request.get("target"),
                "state": {"id": st.state_id(state_roots, [i["ic"] for i in images]), "label": request.get("label"), "roots": state_roots},
                "images": images, "hardware": configs, "readers": L.reader_rows() + [rules.reader()], "coverage": L.coverage_rows(),
                "read": L.read_rows()}
    if hw:
        settle_bridges(L, manifest, [s for s in hw.settled if s.confirmed and "bridge" in s.draft])
    return manifest, list(L.sources.values()), L.fact_rows()


def settle_bridges(L: Ledger, manifest: dict, said: list[settled.Settled]) -> None:
    """The bridges an engineer confirmed, each with his basis, checked against the store they join."""
    for n, s in enumerate(said, 1):
        basis = {k: s.basis[k] for k in bridges.BASIS_KEYS}
        row = {**s.draft["bridge"], "by": s.draft["by"], "prov": settled.SAID, "basis": basis}
        manifest["readers"] = [r for r in manifest["readers"] if r["name"] != bridges.NAME] + [bridges.reader_row()]
        made, refused = bridges.admitted([(n, row)], st.Store(manifest, list(L.sources.values()), L.fact_rows()), s.basis["src"])
        L.facts.update({st.fact_key(f): f for f in made})
        for r in refused:
            L.unhome("declarations", L.sources[s.basis["src"]]["path"], f"draft bridge ({'; '.join(r['reasons'])})", s.draft["id"])


def build(roots: Mapping[str, Path], request: Mapping[str, Any], out: Path, ledger: Ledger | None = None) -> st.Store:
    L = ledger or Ledger()
    manifest, sources, facts = assemble(L, roots, request)
    with L.timed("rules"):
        found = rules.run(st.Store(manifest, sources, facts))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    record = L.build_record()
    with L.timed("globs"):
        record[GLOBS] = glob_matches([s for s in sources if s["kind"] == "set"], roots, request)
    st.write(out, manifest, sources, facts, found, L.cost, record)
    st.write_text(out / REQUEST, json.dumps(request, sort_keys=True, indent=1, ensure_ascii=False, default=str) + "\n")
    imported = {"unhomed": L.unhomed_rows(), "documents": L.hashes, "account": L.account, "withheld": L.withheld}
    if any(imported.values()):
        st.write_text(out / IMPORT, json.dumps(imported, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    else:
        (out / IMPORT).unlink(missing_ok=True)
    if L.refused:
        st.write_text(out / st.REFUSED, st.lines(L.refused_rows()))
    else:
        (out / st.REFUSED).unlink(missing_ok=True)
    return st.Store.load(out)


def resolve(source: Mapping[str, Any], roots: Mapping[str, Path]) -> Path | None:
    path = Path(str(source.get("path", "")))
    if path.is_absolute():
        return path
    root = source.get("root")
    return Path(roots[root]) / path if root in roots else None


def versions(store: st.Store, roots: Mapping[str, Path]) -> Versions:
    found: dict[str, str | None] = {}
    unseen: list[str] = []
    bindings = sorted({i["binding"] for i in store.manifest.get("images") or [] if i.get("built")})
    made = [s for s in store.sources.values() if s["kind"] in ("slice", "tool")]
    for binding in bindings:
        got = module(binding).source_versions([s for s in made if found.get(s["id"]) is None], roots, stored_request(store))
        found.update({sid: v for sid, v in got.items() if v})
    for s in sorted(store.sources.values(), key=lambda s: s["id"]):
        if s["kind"] in ("file", "document", "translation", "declaration"):
            path = resolve(s, roots)
            found[s["id"]] = file_hash(path) if path is not None else None
        if s["kind"] not in ("set", "output") and found.get(s["id"]) is None:
            unseen.append(s["id"])
    found.update(set_versions(store, found))
    for s in store.sources.values():
        if s["kind"] == "output":
            found[s["id"]] = st.output_version(s["role"], s["path"], found.get(s["from"]) or store.sources[s["from"]]["version"])
    return {"versions": {k: v for k, v in sorted(found.items()) if v is not None}, "new": new_files(store, roots),
            "unseen": sorted(unseen)}


def set_versions(store: st.Store, found: Mapping[str, str | None]) -> dict[str, str]:
    done: dict[str, str] = {}

    def version_of(sid: str, inside: frozenset[str]) -> str:
        if sid not in done:
            members = {}
            for m in store.sources[sid].get("members") or []:
                if m not in store.sources:
                    continue
                nested = store.sources[m]["kind"] == "set" and m not in inside
                members[m] = {"version": version_of(m, inside | {sid}) if nested else found.get(m) or store.sources[m]["version"]}
            done[sid] = st.set_version(members, store.sources[sid])
        return done[sid]

    for s in sorted(store.sources.values(), key=lambda s: s["id"]):
        if s["kind"] == "set":
            version_of(s["id"], frozenset())
    return done


def literal_prefix(pattern: str) -> tuple[str, bool]:
    m = GLOB.search(pattern)
    if m is None:
        return pattern, False
    return pattern[:m.start()].rpartition("/")[0], True


def walked(root: Path, prefix: str, skip: set[str], exclude: tuple[str, ...]) -> list[str]:
    start = root / prefix if prefix else root
    out: list[str] = []
    seen: set[str] = set()
    for top, dirs, files in os.walk(start, followlinks=True):
        real = os.path.realpath(top)
        if real in seen or real in skip:
            dirs[:] = []
            continue
        seen.add(real)
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS)
        for name in sorted(files):
            rel = Path(top, name).relative_to(root).as_posix()
            if not rel.startswith(exclude):
                out.append(rel)
    return out


def stored_request(store: st.Store) -> dict:
    held = Path(store.root) / REQUEST if store.root is not None else None
    return json.loads(st.read_text(held)) if held is not None and held.is_file() else {}


def output_folders(request: Mapping[str, Any], roots: Mapping[str, Path]) -> list[Path]:
    named = [str(i["outputs"]) for i in request.get("images") or [] if i.get("outputs") is not None]
    return [Path(roots[x]) if x in roots else Path(x) for x in named]


def glob_matches(sets: list[Mapping[str, Any]], roots: Mapping[str, Path], request: Mapping[str, Any]) -> dict[str, list[str]]:
    exclude = tuple((request.get("state") or {}).get("exclude") or EXCLUDE)
    real = {name: os.path.realpath(path) for name, path in roots.items()}
    builds = {os.path.realpath(p) for p in output_folders(request, roots)}
    listed: dict[tuple[str, str], list[str]] = {}
    out: dict[str, list[str]] = {}
    for pattern in sorted({p for s in sets for p in s.get("roots") or []}):
        name, _, inside = pattern.partition(":")
        if name not in roots:
            continue
        prefix, globbed = literal_prefix(inside)
        if not globbed:
            out[pattern] = [inside] if (Path(roots[name]) / inside).is_file() else []
            continue
        skip = {p for p in real.values() if p != real[name]} | (builds - {real[name]})
        files = listed.setdefault((name, prefix), walked(Path(roots[name]), prefix, skip, exclude))
        out[pattern] = [rel for rel in files if fnmatch.fnmatchcase(f"{name}:{rel}", pattern)]
    return out


def new_files(store: st.Store, roots: Mapping[str, Path]) -> list[dict[str, str]]:
    then = store.build.get(GLOBS) or {}
    sets = [s for s in store.sources.values() if s["kind"] == "set" and any(p in then for p in s.get("roots") or [])]
    found: set[tuple[str, str]] = set()
    for pattern, files in glob_matches(sets, roots, stored_request(store)).items():
        if pattern in then:
            found |= {(pattern.partition(":")[0], rel) for rel in set(files) - set(then[pattern])}
    return [{"root": name, "path": rel} for name, rel in sorted(found)]


def moved(store: st.Store, seen: Versions) -> bool:
    return bool(seen["new"] or seen["unseen"]) or any(store.sources[k]["version"] != v for k, v in seen["versions"].items())


def as_json(request: Mapping[str, Any]) -> dict:
    return json.loads(json.dumps(request, sort_keys=True, ensure_ascii=False, default=str))


def update(store: st.Store, roots: Mapping[str, Path], out: Path, request: Mapping[str, Any] | None = None) -> st.Store:
    L = Ledger(phase="update")
    with L.timed("versions"):
        seen = versions(store, roots)
    out = Path(out)
    held = Path(store.root) / REQUEST
    before = json.loads(st.read_text(held)) if held.is_file() else None
    if request is None:
        request = before
    if not moved(store, seen) and (request is None or as_json(request) == before):
        if out.resolve() != Path(store.root).resolve():
            shutil.copytree(store.root, out, dirs_exist_ok=True)
        cost = {"by": L.cost["by"], "build": {}, **store.cost, "update": L.cost["update"]}
        st.write_text(out / st.COST, json.dumps(cost, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
        return st.Store.load(out)
    if request is None:
        raise FileNotFoundError(held)
    return build(roots, request, out, L)


def parse_roots(items: list[str]) -> dict[str, Path]:
    return {name: Path(path) for name, _, path in (x.partition("=") for x in items)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.factstore.readers")
    ap.add_argument("verb", choices=("build", "versions", "update"))
    ap.add_argument("--root", action="append", default=[], help="name=path, one per root and per translation folder")
    ap.add_argument("--request", type=Path)
    ap.add_argument("--store", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    roots = parse_roots(a.root)
    if a.verb == "build":
        made = build(roots, json.loads(st.read_text(a.request)), a.out)
    elif a.verb == "versions":
        sys.stdout.write(json.dumps(versions(st.Store.load(a.store), roots), indent=1, sort_keys=True) + "\n")
        return 0
    else:
        made = update(st.Store.load(a.store), roots, a.out, json.loads(st.read_text(a.request)) if a.request else None)
    errors = st.check(made)
    sys.stderr.write(f"{len(made.facts)} facts, {len(made.sources)} sources, {len(errors)} contract errors\n")
    for e in errors[:20]:
        sys.stderr.write(f"  {e}\n")
    return 1 if errors else 0
