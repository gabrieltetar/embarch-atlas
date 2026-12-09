from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Callable

import yaml

LOCK_VERSION = 1
MANIFEST_FILES = ("west.yml", "west.yaml")
PATCH_YAML = "zephyr/patches.yml"
PATCH_BASE = "zephyr/patches"
DEFAULT_REVISION = "master"
IMPORT_DEPTH = 8
FULL_SHA = re.compile(r"[0-9a-f]{40}")
SHORT_SHA = re.compile(r"[0-9a-f]{7,39}")
APPLY_COMMANDS = ("git apply", "git am")
GIT_SCOPED = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
              "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX")

Importer = Callable[[str | None, str | None, str], "str | None"]
Reader = Callable[[str], "bytes | None"]


class LockError(RuntimeError):
    pass


def read_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in GIT_SCOPED}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git_read(repo: Path, *argv: str, data: bytes | None = None) -> tuple[int, bytes]:
    r = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, input=data, env=read_env())
    return r.returncode, r.stdout


def show(repo: Path, rev: str, path: str) -> bytes | None:
    rc, out = git_read(repo, "show", f"{rev}:{path}")
    return out if rc == 0 else None


def rev_parse(repo: Path, rev: str) -> str | None:
    rc, out = git_read(repo, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")
    return out.decode().strip() or None if rc == 0 else None


def has_ref(repo: Path, pattern: str) -> bool:
    rc, out = git_read(repo, "for-each-ref", "--count=1", "--format=%(refname)", pattern)
    return rc == 0 and bool(out.strip())


def resolve_revision(repo: Path | None, rev: str) -> tuple[str | None, str]:
    if repo is None or not (repo / ".git").exists():
        return None, "uncloned"
    if FULL_SHA.fullmatch(rev) or SHORT_SHA.fullmatch(rev):
        sha = rev_parse(repo, rev)
        return (sha, "sha") if sha else (None, "missing")
    if rev.startswith("refs/tags/"):
        sha = rev_parse(repo, rev)
        return (sha, "tag") if sha else (None, "missing")
    sha = rev_parse(repo, f"refs/tags/{rev}")
    if sha:
        return sha, "tag"
    if has_ref(repo, f"refs/heads/{rev}") or has_ref(repo, f"refs/remotes/*/{rev}") or rev.startswith("refs/heads/"):
        return None, "branch"
    return None, "missing"


def west_sha256(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _url(p: dict, remotes: dict[str, str], default_remote: str | None) -> str | None:
    if p.get("url"):
        return str(p["url"])
    base = remotes.get(p.get("remote") or default_remote or "")
    return f"{base.rstrip('/')}/{p.get('repo-path') or p['name']}" if base else None


def _import_spec(raw) -> dict | None:
    if raw in (None, False):
        return None
    if raw is True:
        return {"file": "west.yml"}
    if isinstance(raw, str):
        return {"file": raw}
    if isinstance(raw, dict):
        return {"file": raw.get("file") or "west.yml", **{k: raw[k] for k in
                ("name-allowlist", "name-blocklist", "path-allowlist", "path-blocklist", "path-prefix") if k in raw}}
    return None


def _listed(v) -> list[str]:
    if v is None:
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def _passes(p: dict, spec: dict) -> bool:
    if spec.get("name-allowlist") is not None and p["name"] not in _listed(spec["name-allowlist"]):
        return False
    if spec.get("path-allowlist") is not None and not any(fnmatch.fnmatch(p["path"], g) for g in _listed(spec["path-allowlist"])):
        return False
    if p["name"] in _listed(spec.get("name-blocklist")):
        return False
    return not any(fnmatch.fnmatch(p["path"], g) for g in _listed(spec.get("path-blocklist")))


def _manifest(text: str | bytes) -> dict:
    data = yaml.safe_load(text) or {}
    m = data.get("manifest") if isinstance(data, dict) else None
    if not isinstance(m, dict):
        raise LockError("not a west manifest: no `manifest:` mapping")
    return m


def resolve_manifest(text: str | bytes, importer: Importer, problems: list[dict], *, origin: str = "manifest",
                     prefix: str = "", depth: int = 0, edit: dict[str, str] | None = None) -> tuple[list[dict], list[str], dict]:
    m = _manifest(text)
    remotes = {str(r["name"]): str(r.get("url-base") or "") for r in m.get("remotes") or [] if r.get("name")}
    defaults = m.get("defaults") or {}
    default_rev = str(defaults.get("revision") or DEFAULT_REVISION)
    projects: list[dict] = []
    gfilter = [str(g) for g in m.get("group-filter") or []]
    self_ = m.get("self") or {}
    for raw in m.get("projects") or []:
        name = str(raw["name"])
        p = {"name": name, "path": prefix + str(raw.get("path") or name), "url": _url(raw, remotes, defaults.get("remote")),
             "revision": str((edit or {}).get(name) or raw.get("revision") or default_rev),
             "groups": sorted(_listed(raw.get("groups"))), "from": origin}
        spec = _import_spec(raw.get("import"))
        if spec:
            p["import"] = spec
        projects.append(p)
    imports: list[tuple[dict | None, dict]] = []
    if _import_spec(self_.get("import")):
        imports.append((None, _import_spec(self_["import"])))
    imports += [(p, p["import"]) for p in projects if p.get("import")]
    if depth >= IMPORT_DEPTH:
        if imports:
            problems.append({"kind": "import-depth", "origin": origin})
        return projects, gfilter, self_
    for owner, spec in imports:
        who = owner["name"] if owner else "self"
        sub = importer(owner["name"] if owner else None, owner["revision"] if owner else None, spec["file"])
        if sub is None:
            problems.append({"kind": "import-unresolved", "project": who, "file": spec["file"]})
            continue
        pp = str(spec.get("path-prefix") or "").strip("/")
        try:
            inner, ig, _ = resolve_manifest(sub, importer, problems, origin=f"import:{who}",
                                            prefix=prefix + (pp + "/" if pp else ""), depth=depth + 1, edit=edit)
        except (LockError, yaml.YAMLError) as e:
            problems.append({"kind": "import-unreadable", "project": who, "file": spec["file"], "why": str(e)[:200]})
            continue
        gfilter = ig + gfilter
        known = {p["name"] for p in projects}
        projects += [p for p in inner if p["name"] not in known and _passes(p, spec)]
    return projects, gfilter, self_


def active(groups: list[str], gfilter: list[str]) -> bool:
    if not groups:
        return True
    off: set[str] = set()
    for f in gfilter:
        if f.startswith("-"):
            off.add(f[1:])
        elif f.startswith("+"):
            off.discard(f[1:])
    return not all(g in off for g in groups)


def apply_spec(command: str) -> dict:
    words = shlex.split(command or "")
    for known in APPLY_COMMANDS:
        head = known.split()
        if words[:len(head)] == head:
            return {"command": known, "options": words[len(head):]}
    return {"command": command or "", "options": [], "unknown": True}


def patch_class(entry: dict) -> str:
    if entry.get("merge-status") is True or "/upstream/" in "/" + str(entry.get("path") or ""):
        return "backport"
    return "local"


def module_name_at(repo: Path | None, sha: str | None) -> str | None:
    if repo is None or not sha:
        return None
    for f in ("zephyr/module.yml", "zephyr/module.yaml"):
        data = show(repo, sha, f)
        if data is not None:
            try:
                y = yaml.safe_load(data) or {}
            except yaml.YAMLError:
                return None
            return str(y["name"]) if isinstance(y, dict) and y.get("name") else None
    return None


def _norm(p: str) -> str:
    return os.path.normpath(str(p)).strip("/")


def assign_patches(entries: list[dict], projects: list[dict], clones: dict[str, Path]) -> dict[str, str | None]:
    by_path = {_norm(p["path"]): p["name"] for p in projects}
    by_name = {p["name"]: p["name"] for p in projects}
    names: dict[str, str] = {}
    out: dict[str, str | None] = {}
    for e in entries:
        mod = str(e.get("module") or "")
        hit = by_path.get(_norm(mod)) or by_name.get(mod)
        if not hit:
            if not names:
                for p in projects:
                    n = module_name_at(clones.get(p["name"]), p.get("sha"))
                    if n:
                        names.setdefault(n, p["name"])
            hit = names.get(mod)
        out[mod] = hit
    return out


def read_patches(reader: Reader, manifest_dir: str, problems: list[dict]) -> tuple[str | None, list[dict]]:
    yml_path = _norm(f"{manifest_dir}/{PATCH_YAML}") if manifest_dir not in ("", ".") else PATCH_YAML
    base = _norm(f"{manifest_dir}/{PATCH_BASE}") if manifest_dir not in ("", ".") else PATCH_BASE
    raw = reader(yml_path)
    if raw is None:
        return None, []
    try:
        y = yaml.safe_load(raw) or {}
    except yaml.YAMLError as e:
        problems.append({"kind": "patches-unreadable", "file": yml_path, "why": str(e)[:200]})
        return yml_path, []
    out = []
    for i, e in enumerate(y.get("patches") or []):
        rel = str(e.get("path") or "")
        file = _norm(f"{base}/{rel}")
        data = reader(file)
        listed = str(e.get("sha256sum") or "") or None
        got = west_sha256(data) if data is not None else None
        row = {"index": i, "path": rel, "file": file, "module": str(e.get("module") or ""), "listed_sha256": listed,
               "sha256": got, "class": patch_class(e), "apply": apply_spec(str(e.get("apply-command") or "git apply"))}
        for k in ("merge-status", "upstreamable", "merge-pr", "merge-commit"):
            if k in e:
                row[k.replace("-", "_")] = e[k] if isinstance(e[k], (bool, int)) else str(e[k])
        if e.get("comments"):
            row["comments"] = str(e["comments"]).strip()
        if data is None:
            problems.append({"kind": "patch-missing", "patch": rel, "file": file})
        elif listed and listed != got:
            problems.append({"kind": "patch-hash", "patch": rel, "listed": listed, "file_sha256": got})
        if row["apply"].get("unknown"):
            problems.append({"kind": "patch-command", "patch": rel, "command": row["apply"]["command"]})
        out.append(row)
    return yml_path, out


def manifest_location(workspace: dict, fw: Path, topdir: Path) -> tuple[str | None, str]:
    mpath = workspace.get("manifest.path")
    mfile = workspace.get("manifest.file") or MANIFEST_FILES[0]
    if not mpath:
        return None, mfile
    mdir = (topdir / mpath).resolve()
    fwr = fw.resolve()
    if mdir == fwr:
        return "", mfile
    try:
        return str(mdir.relative_to(fwr)), mfile
    except ValueError:
        return None, mfile


def clone_of(name: str, path: str, clones: dict[str, Path], topdir: Path) -> Path | None:
    c = clones.get(name)
    if c is not None:
        return c
    cand = topdir / path
    return cand if (cand / ".git").exists() else None


def none_lock(repo: str, commit: str, why: str) -> dict:
    return {"version": LOCK_VERSION, "basis": {"kind": "none", "why": why, "repo": repo, "commit": commit},
            "projects": [], "problems": []}


def lock_at(fw: Path, commit: str, topdir: Path, clones: dict[str, Path], workspace: dict,
            edit: dict[str, str] | None = None) -> dict:
    manifest_dir, mfile = manifest_location(workspace, fw, topdir)
    if manifest_dir is None:
        return none_lock(fw.name, commit, "the west manifest is not a file of the firmware repo")
    return lock_from(lambda rel: show(fw, commit, rel), {"kind": "commit", "repo": fw.name, "commit": commit},
                     manifest_dir, mfile, topdir, clones, set(), edit=edit)


def lock_from(reader: Reader, basis: dict, manifest_dir: str, mfile: str, topdir: Path, clones: dict[str, Path],
              exclude_paths: set[str], self_default: str | None = None, edit: dict[str, str] | None = None) -> dict:
    problems: list[dict] = []
    repo, commit = basis["repo"], basis["commit"]
    mrel = _norm(f"{manifest_dir}/{mfile}") if manifest_dir else mfile
    text = reader(mrel)
    where = basis.get("manifest_commit") or commit
    if text is None:
        return none_lock(repo, commit, f"{mrel} is not in {where[:12] if where else 'the manifest checkout'}")
    resolved: dict[str, tuple[str | None, str]] = {}
    projects_seen: list[dict] = []

    def importer(project: str | None, revision: str | None, file: str) -> str | None:
        if project is None:
            data = reader(_norm(f"{manifest_dir}/{file}") if manifest_dir else file)
            return data.decode() if data is not None else None
        p = next((x for x in projects_seen if x["name"] == project), None)
        c = clone_of(project, p["path"] if p else project, clones, topdir)
        if project not in resolved:
            resolved[project] = resolve_revision(c, revision or DEFAULT_REVISION)
        sha = resolved[project][0]
        if c is None or not sha:
            return None
        data = show(c, sha, file)
        return data.decode() if data is not None else None

    try:
        top_projects = _manifest(text).get("projects") or []
        projects_seen = [{"name": str(p["name"]), "path": str(p.get("path") or p["name"])} for p in top_projects]
        projects, gfilter, self_ = resolve_manifest(text, importer, problems, edit=edit)
    except (LockError, yaml.YAMLError, KeyError) as e:
        return none_lock(repo, commit, f"{mrel} at {str(where)[:12]} is unreadable: {str(e)[:200]}")
    skip = {_norm(str(self_.get("path") or self_default or repo))} | {_norm(x) for x in exclude_paths}
    out = []
    for p in projects:
        if _norm(p["path"]) in skip:
            continue
        c = clone_of(p["name"], p["path"], clones, topdir)
        sha, how = resolved.get(p["name"]) or resolve_revision(c, p["revision"])
        status = {"sha": "pinned", "tag": "pinned", "branch": "floating", "missing": "missing", "uncloned": "missing"}[how]
        if not active(p["groups"], gfilter):
            status = "inactive"
        out.append({"name": p["name"], "path": p["path"], "url": p["url"], "revision": p["revision"], "sha": sha,
                    "resolved": how, "status": status, "from": p["from"], "groups": p["groups"], "patches": []})
    pfile, entries = read_patches(reader, manifest_dir, problems)
    owners = assign_patches(entries, out, {r["name"]: c for r in out if (c := clone_of(r["name"], r["path"], clones, topdir))})
    by_name = {r["name"]: r for r in out}
    for e in entries:
        owner = owners.get(e["module"])
        if owner is None:
            problems.append({"kind": "patch-module", "patch": e["path"], "module": e["module"]})
            continue
        by_name[owner]["patches"].append(e)
    out.sort(key=lambda r: r["name"])
    return {"version": LOCK_VERSION, "basis": {**basis, "file": mrel, "patches_file": pfile},
            "projects": out, "problems": problems}


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def lock_digest(lock: dict) -> str | None:
    if lock["basis"]["kind"] == "none":
        return None
    rows = [[p["name"], p.get("sha") or f"unresolved:{p['revision']}", [x.get("sha256") for x in p["patches"]]]
            for p in lock["projects"] if p["status"] != "inactive"]
    return _digest(rows)


def lock_key(lock: dict) -> str | None:
    d = lock_digest(lock)
    return d[:12] if d else None


def dumps(lock: dict) -> str:
    return json.dumps(lock, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def patch_data(fw: Path, commit: str, patch: dict) -> bytes | None:
    return show(fw, commit, patch["file"])
