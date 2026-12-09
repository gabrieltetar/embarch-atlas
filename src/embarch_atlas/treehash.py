from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from .platformlock import git_read, read_env

REGULAR, EXECUTABLE, SYMLINK, GITLINK, TREE = "100644", "100755", "120000", "160000", "40000"
DEFAULT_STRIP = 1
MAX_PATHS = 20

Flat = dict[str, tuple[str, str]]


def object_format(repo: Path) -> str:
    rc, out = git_read(repo, "rev-parse", "--show-object-format")
    return out.decode().strip() if rc == 0 and out.strip() else "sha1"


def _hasher(fmt: str):
    return hashlib.sha256 if fmt == "sha256" else hashlib.sha1


def object_id(kind: str, data: bytes, fmt: str = "sha1") -> str:
    return _hasher(fmt)(f"{kind} {len(data)}\0".encode() + data).hexdigest()


def blob_id(data: bytes, fmt: str = "sha1") -> str:
    return object_id("blob", data, fmt)


def tree_id(flat: Flat, fmt: str = "sha1") -> str:
    root: dict = {}
    for path, entry in flat.items():
        node = root
        parts = path.split("/")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = entry

    def write(node: dict) -> str:
        items = []
        for name, val in node.items():
            if isinstance(val, dict):
                items.append((name.encode() + b"/", TREE, write(val), name.encode()))
            else:
                items.append((name.encode(), val[0], val[1], name.encode()))
        items.sort(key=lambda x: x[0])
        body = b"".join(m.encode() + b" " + n + b"\0" + bytes.fromhex(s) for _, m, s, n in items)
        return object_id("tree", body, fmt)

    return write(root)


def _split_z(out: bytes) -> list[bytes]:
    return [x for x in out.split(b"\0") if x]


def pinned_flat(repo: Path, sha: str) -> Flat | None:
    rc, out = git_read(repo, "ls-tree", "-r", "-z", "--full-tree", sha)
    if rc:
        return None
    flat: Flat = {}
    for rec in _split_z(out):
        meta, path = rec.split(b"\t", 1)
        mode, _kind, oid = meta.decode().split()
        flat[path.decode()] = (mode, oid)
    return flat


def index_flat(repo: Path) -> tuple[Flat, list[str]]:
    rc, out = git_read(repo, "ls-files", "-s", "-z")
    flat: Flat = {}
    conflicted: list[str] = []
    for rec in _split_z(out) if rc == 0 else []:
        meta, path = rec.split(b"\t", 1)
        mode, oid, stage = meta.decode().split()
        p = path.decode()
        if stage != "0":
            conflicted.append(p)
            continue
        flat[p] = (mode, oid)
    return flat, sorted(set(conflicted))


def file_mode(st: os.stat_result) -> str:
    if stat.S_ISLNK(st.st_mode):
        return SYMLINK
    return EXECUTABLE if st.st_mode & stat.S_IXUSR else REGULAR


def hash_worktree_files(repo: Path, paths: list[str], fmt: str) -> dict[str, tuple[str, str] | None]:
    out: dict[str, tuple[str, str] | None] = {}
    regular: list[str] = []
    modes: dict[str, str] = {}
    for p in paths:
        f = repo / p
        try:
            st = f.lstat()
        except OSError:
            out[p] = None
            continue
        if stat.S_ISDIR(st.st_mode):
            continue
        m = file_mode(st)
        if m == SYMLINK:
            out[p] = (SYMLINK, blob_id(os.readlink(f).encode(), fmt))
        else:
            modes[p] = m
            regular.append(p)
    if regular:
        rc, res = git_read(repo, "hash-object", "--stdin-paths", data=("\n".join(regular) + "\n").encode())
        if rc:
            raise RuntimeError(f"git hash-object in {repo} failed")
        for p, oid in zip(regular, res.decode().split()):
            out[p] = (modes[p], oid)
    return out


def workspace_state(repo: Path) -> dict:
    fmt = object_format(repo)
    rc, head = git_read(repo, "rev-parse", "--verify", "-q", "HEAD")
    flat, conflicted = index_flat(repo)
    rc2, changed_raw = git_read(repo, "diff-files", "--name-only", "-z")
    changed = sorted({p.decode() for p in _split_z(changed_raw)} - set(conflicted)) if rc2 == 0 else []
    changed = [p for p in changed if flat.get(p, ("",))[0] != GITLINK]
    rc3, untracked_raw = git_read(repo, "ls-files", "-z", "--others", "--exclude-standard")
    untracked = sorted(p.decode() for p in _split_z(untracked_raw)) if rc3 == 0 else []
    for p in conflicted:
        flat.pop(p, None)
    hashed = hash_worktree_files(repo, changed + untracked + conflicted, fmt)
    edited = []
    for p, entry in hashed.items():
        before = flat.get(p)
        if entry is None:
            if before is not None:
                edited.append(p)
            flat.pop(p, None)
        else:
            if before != entry:
                edited.append(p)
            flat[p] = entry
    return {"head": head.decode().strip() if rc == 0 else None, "flat": flat, "tree": tree_id(flat, fmt),
            "edited": sorted(set(edited)), "untracked": untracked, "conflicted": conflicted, "format": fmt}


def _strip(path: str, n: int) -> str | None:
    if path == "/dev/null":
        return None
    parts = path.split("/")
    return "/".join(parts[n:]) if len(parts) > n else None


def _unquote(p: str) -> str:
    if len(p) >= 2 and p[0] == p[-1] == '"':
        return p[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1").decode("utf-8")
    return p


def strip_and_root(options: list[str]) -> tuple[int, str]:
    n, root = DEFAULT_STRIP, ""
    for o in options:
        if o.startswith("-p") and o[2:].isdigit():
            n = int(o[2:])
        elif o.startswith("--directory="):
            root = o.split("=", 1)[1].strip("/")
    return n, root


def touched_paths(data: bytes, options: list[str]) -> list[str]:
    n, root = strip_and_root(options)
    out: set[str] = set()
    for raw in data.decode("utf-8", "replace").splitlines():
        line = raw.rstrip("\r")
        cand: list[str | None] = []
        if line.startswith("diff --git "):
            rest = line[len("diff --git "):]
            if " b/" in rest:
                a, b = rest.split(" b/", 1)
                cand += [_strip(_unquote(a), n), _strip(_unquote("b/" + b), n)]
        elif line.startswith(("--- ", "+++ ")):
            p = _unquote(line[4:].split("\t")[0].strip())
            cand.append(_strip(p, n))
        elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            cand.append(line.split(" ", 2)[2].strip())
        for c in cand:
            if c:
                out.add(f"{root}/{c}" if root else c)
    return sorted(out)


def apply_options(apply: dict) -> list[str]:
    keep = []
    for o in apply.get("options") or []:
        if o.startswith(("-p", "--directory=", "--whitespace=", "--ignore-whitespace", "--ignore-space-change",
                         "--unidiff-zero", "-C", "--recount", "--exclude=", "--include=")):
            keep.append(o)
    return keep


class BlobReader:
    def __init__(self, repo: Path):
        self.repo = repo
        self.proc = subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, env=read_env())

    def read(self, oid: str) -> bytes:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(oid.encode() + b"\n")
        self.proc.stdin.flush()
        header = self.proc.stdout.readline().split()
        if len(header) < 3 or header[1] == b"missing":
            raise KeyError(oid)
        size = int(header[2])
        data = self.proc.stdout.read(size)
        self.proc.stdout.read(1)
        return data

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait()


def _materialize(scratch: Path, path: str, entry: tuple[str, str], blobs: BlobReader) -> None:
    mode, oid = entry
    f = scratch / path
    f.parent.mkdir(parents=True, exist_ok=True)
    if mode == GITLINK:
        return
    data = blobs.read(oid)
    if mode == SYMLINK:
        os.symlink(data.decode(), f)
        return
    f.write_bytes(data)
    if mode == EXECUTABLE:
        f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _git_apply(scratch: Path, options: list[str], patch: Path, *extra: str) -> subprocess.CompletedProcess:
    env = read_env()
    env["GIT_CEILING_DIRECTORIES"] = str(scratch.parent)
    return subprocess.run(["git", "apply", *extra, *options, str(patch)], cwd=scratch, capture_output=True, env=env)


def expected_state(repo: Path, sha: str, patches: list[dict], scratch_root: Path | None = None,
                   keep_contents: bool = False) -> dict:
    fmt = object_format(repo)
    pristine = pinned_flat(repo, sha)
    if pristine is None:
        return {"tree": None, "pristine_tree": None, "flat": None, "applied": [], "carried": [], "failed": None,
                "unverified": f"commit {sha[:12]} is not in the clone", "touched": [], "format": fmt}
    flat = dict(pristine)
    out = {"tree": None, "pristine_tree": tree_id(pristine, fmt), "flat": None, "applied": [], "carried": [],
           "failed": None, "unverified": None, "touched": [], "format": fmt, "contents": {}}
    if not patches:
        out.update(tree=out["pristine_tree"], flat=flat)
        return out
    unknown = [p for p in patches if p["apply"].get("unknown")]
    if unknown:
        out["unverified"] = f"patch {unknown[0]['path']} is applied with `{unknown[0]['apply']['command']}`, which the atlas does not run"
        return out
    work = Path(tempfile.mkdtemp(prefix="embarch-atlas-tree-", dir=scratch_root))
    scratch = work / "tree"
    scratch.mkdir()
    blobs = BlobReader(repo)
    touched: set[str] = set()
    have: set[str] = set()
    try:
        for i, p in enumerate(patches):
            opts = apply_options(p["apply"])
            paths = touched_paths(p["data"], opts)
            for path in paths:
                if path not in have and path in flat:
                    _materialize(scratch, path, flat[path], blobs)
                have.add(path)
            pf = work / f"patch-{i}"
            pf.write_bytes(p["data"])
            if _git_apply(scratch, opts, pf, "--reverse", "--check").returncode == 0:
                out["carried"].append(p["path"])
                continue
            r = _git_apply(scratch, opts, pf)
            if r.returncode:
                out["failed"] = {"patch": p["path"], "why": r.stderr.decode("utf-8", "replace").strip()[:400]}
                return out
            out["applied"].append(p["path"])
            touched.update(paths)
        for path in sorted(touched):
            f = scratch / path
            try:
                st = f.lstat()
            except OSError:
                flat.pop(path, None)
                continue
            if stat.S_ISDIR(st.st_mode):
                continue
            m = file_mode(st)
            data = os.readlink(f).encode() if m == SYMLINK else f.read_bytes()
            flat[path] = (m, blob_id(data, fmt))
            if keep_contents:
                out["contents"][path] = data
    finally:
        blobs.close()
        shutil.rmtree(work, ignore_errors=True)
    out.update(tree=tree_id(flat, fmt), flat=flat, touched=sorted(touched))
    return out


def differing(a: Flat, b: Flat) -> list[str]:
    return sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))


def verdict(expected: dict, ws: dict, pinned_sha: str | None, listed_paths: set[str] | None = None) -> dict:
    if expected.get("tree") is None:
        return {"status": "unverified", "kind": None, "paths": [], "why": expected.get("unverified") or
                (f"patch {expected['failed']['patch']} does not apply" if expected.get("failed") else "no expected tree")}
    if ws["tree"] == expected["tree"]:
        return {"status": "exact", "kind": None, "paths": []}
    paths = differing(expected["flat"], ws["flat"])
    if pinned_sha and ws.get("head") != pinned_sha:
        kind = "revision"
    elif ws["tree"] == expected.get("pristine_tree"):
        kind = "patch set"
    elif listed_paths is not None and set(paths) <= listed_paths:
        kind = "patch set"
    else:
        kind = "stray edit"
    return {"status": "differs", "kind": kind, "paths": paths[:MAX_PATHS], "n_paths": len(paths)}
