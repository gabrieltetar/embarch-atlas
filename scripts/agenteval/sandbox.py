from __future__ import annotations

import glob
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SYSTEM_ROOTS = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc", "/dev", "/proc", "/sys",
                "/opt", "/tmp", "/var/tmp", "/run")
BUILD_FILES = {".config": ("zephyr/.config", ".config"), "zephyr.dts": ("zephyr/zephyr.dts", "zephyr.dts"),
               "compile_commands.json": ("compile_commands.json",)}
CONFIG_MASK_DIRS = ("projects", "skills", "agents", "commands", "rules")
CONFIG_MASK_FILES = ("CLAUDE.md",)
DEFAULT_ATLAS_REL = "embarch/atlas"
BUILD_PINNED = "build-pinned"
BENCH_AS = "build"
BENCH_RECORD = "embarch-build.json"
OVERLAY, COPY = "overlay", "copy"
UNSAFE_IN_OPTIONS = re.compile(r"[,:\\\s]")
PATH_TOKEN = re.compile(r"^(?:/|~/|\.\.?/|[\w.@+-]+/)[^\s'\"`|;&<>(){}$^,]*$")
GLOB_CHARS = re.compile(r"[*?\[]")
PATH_REWRITE = 2
NO_FETCH_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "agenteval-no-transport", "GIT_TERMINAL_PROMPT": "0"}
NO_GC = ("-c", "gc.auto=0", "-c", "maintenance.auto=false")
TREE_MODE, GITLINK_MODE = b"40000", b"160000"
SHOWN_MISSING = 5
WORKTREE_SHA = r"[0-9a-f]{7,40}"
PATH_END = r"(?![\w.-])"


class SandboxError(RuntimeError):
    pass


@dataclass
class Project:
    fw: Path
    commit: str
    atlas_dir: Path | None
    atlas_rel: str = DEFAULT_ATLAS_REL
    docs: list[Path] = field(default_factory=list)
    build_dir: Path | None = None
    ro: list[Path] = field(default_factory=list)
    hide: list[Path] = field(default_factory=list)
    outputs: list[tuple[Path, str]] | None = None
    source: Path | None = None
    aliases: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def clone(self) -> Path:
        return self.source or self.fw

    def expected_outputs(self) -> list[str]:
        if self.outputs is not None:
            return [dest for _, dest in self.outputs]
        return [f"{BUILD_PINNED}/{name}" for name, cands in BUILD_FILES.items()
                if self.build_dir and any((self.build_dir / rel).is_file() for rel in cands)]

    @property
    def atlas_mount(self) -> Path:
        return self.fw / self.atlas_rel


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def git(*args: str, cwd: Path | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=git_env())
    if r.returncode:
        raise SandboxError(f"git {args[0]} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def clone_git(fw: Path, *args: str, data: bytes | None = None) -> bytes:
    r = subprocess.run(["git", *NO_GC, "-C", str(fw), *args], input=data, capture_output=True,
                       env={**git_env(), **NO_FETCH_ENV})
    if r.returncode:
        raise SandboxError(f"git {args[0]} in {fw} failed: {r.stderr.decode(errors='replace').strip()[:300]}")
    return r.stdout


def is_partial_clone(fw: Path) -> bool:
    r = subprocess.run(["git", "-C", str(fw), "config", "--get-regexp", r"^(remote\..*\.promisor|extensions\.partialclone)$"],
                       capture_output=True, text=True, env=git_env())
    for line in r.stdout.splitlines():
        key, _, value = line.partition(" ")
        if (key.lower() == "extensions.partialclone" and value) or value.strip().lower() in ("true", "yes", "on", "1"):
            return True
    return False


def sparse_cone(fw: Path) -> list[str] | None:
    def flag(key: str) -> bool:
        r = subprocess.run(["git", "-C", str(fw), "config", "--type=bool", "--get", key], capture_output=True, text=True,
                           env=git_env())
        return r.stdout.strip() == "true"
    if not flag("core.sparseCheckout"):
        return None
    if not flag("core.sparseCheckoutCone"):
        raise SandboxError(f"{fw} is a sparse checkout without cone mode; the template holds a cone only")
    return [line.strip().strip("/") for line in clone_git(fw, "sparse-checkout", "list").decode().splitlines() if line.strip()]


def in_cone(path: str, cone: list[str] | None) -> bool:
    if cone is None:
        return True
    parent = posixpath.dirname(path)
    if not parent:
        return True
    return any(path.startswith(c + "/") or c.startswith(parent + "/") for c in cone)


def _tree_entries(data: bytes) -> list[tuple[bytes, str, str]]:
    out, i = [], 0
    while i < len(data):
        sp = data.index(b" ", i)
        nul = data.index(b"\0", sp)
        out.append((data[i:sp], data[sp + 1:nul].decode("utf-8", "surrogateescape"), data[nul + 1:nul + 21].hex()))
        i = nul + 21
    return out


def cone_objects(fw: Path, commit: str, cone: list[str] | None) -> tuple[list[str], list[str], list[str]]:
    listed = clone_git(fw, "rev-list", "--objects", "--no-walk", "--missing=print", commit).decode().splitlines()
    missing = {line[1:].strip() for line in listed if line.startswith("?")}
    root = clone_git(fw, "rev-parse", "--verify", f"{commit}^{{tree}}").decode().strip()
    trees, blobs, lacking = [], [], []
    proc = subprocess.Popen(["git", *NO_GC, "-C", str(fw), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env={**git_env(), **NO_FETCH_ENV})
    try:
        seen: dict[str, bytes] = {}
        todo = [(root, "")]
        while todo:
            oid, path = todo.pop()
            if oid in missing:
                lacking.append(path or "/")
                continue
            if oid not in seen:
                proc.stdin.write(oid.encode() + b"\n")
                proc.stdin.flush()
                head = proc.stdout.readline().split()
                if len(head) != 3 or head[1] != b"tree":
                    raise SandboxError(f"git cat-file in {fw}: {oid} at {path or '/'} is not a tree")
                seen[oid] = proc.stdout.read(int(head[2]))
                proc.stdout.read(1)
                trees.append(oid)
            for mode, name, child in _tree_entries(seen[oid]):
                sub = f"{path}/{name}" if path else name
                if mode == TREE_MODE:
                    todo.append((child, sub))
                elif mode != GITLINK_MODE and in_cone(sub, cone):
                    if child in missing:
                        lacking.append(sub)
                    else:
                        blobs.append(child)
    finally:
        proc.stdin.close()
        proc.wait()
    return trees, sorted(set(blobs)), sorted(lacking)


CONE_OBJECTS: dict[tuple, tuple[list[str], list[str], list[str]]] = {}


def partial_clone_objects(fw: Path, commit: str) -> tuple[list[str] | None, list[str], list[str], list[str]]:
    cone = sparse_cone(fw)
    key = (str(fw), commit, tuple(cone) if cone is not None else None)
    if key not in CONE_OBJECTS:
        CONE_OBJECTS[key] = cone_objects(fw, commit, cone)
    return (cone, *CONE_OBJECTS[key])


def lacking_text(fw: Path, commit: str, lacking: list[str]) -> str:
    return (f"{fw} is a partial clone that lacks {len(lacking)} object(s) the template needs at {commit[:12]} "
            f"(first: {', '.join(lacking[:SHOWN_MISSING])}); the harness reads its local objects only and never fetches. "
            f"Fix: make the clone hold them once, outside the eval (a clone of {commit[:12]} without a blob filter), "
            f"and point [sample] fw at it")


def template_problem(project: Project) -> str | None:
    if not is_partial_clone(project.clone):
        return None
    try:
        _, _, _, lacking = partial_clone_objects(project.clone, project.commit)
    except SandboxError as e:
        return str(e)
    return lacking_text(project.clone, project.commit, lacking) if lacking else None


def local_checkout(project: Project, repo: Path) -> dict:
    fw, commit = project.clone, project.commit
    cone, trees, blobs, lacking = partial_clone_objects(fw, commit)
    if lacking:
        raise SandboxError(lacking_text(fw, commit, lacking))
    pack = clone_git(fw, "pack-objects", "--stdout", "-q", data=("\n".join([commit, *trees, *blobs]) + "\n").encode())
    git("init", "-q", str(repo))
    r = subprocess.run(["git", "-C", str(repo), "index-pack", "--stdin"], input=pack, capture_output=True, env=git_env())
    if r.returncode:
        raise SandboxError(f"git index-pack in the template failed: {r.stderr.decode(errors='replace').strip()[:300]}")
    git("-C", str(repo), "update-ref", "--no-deref", "HEAD", commit)
    (repo / ".git" / "shallow").write_text(commit + "\n")
    if cone is not None:
        git("-C", str(repo), "sparse-checkout", "set", "--cone", *cone)
    git("-C", str(repo), "read-tree", "-mu", "HEAD")
    return {"source": "local objects", "cone": cone, "trees": len(trees), "blobs": len(blobs), "pack_bytes": len(pack)}


def sibling_worktrees(fw: Path, keep_under: Path | None = None) -> list[Path]:
    out = []
    for line in git("-C", str(fw), "worktree", "list", "--porcelain").splitlines():
        if not line.startswith("worktree "):
            continue
        p = Path(line[len("worktree "):])
        if p.resolve() == fw.resolve() or (keep_under and is_under(p, keep_under)):
            continue
        out.append(p)
    return out


def is_under(path: Path | str, root: Path | str) -> bool:
    p, r = os.path.normpath(str(path)), os.path.normpath(str(root))
    return p == r or p.startswith(r.rstrip("/") + "/")


def project_from_atlas(atlas_dir: Path, atlas_id: str, mount_at: Path | None = None,
                       hide: list[Path] | None = None, ro: list[Path] | None = None) -> Project:
    atlas_dir = Path(atlas_dir)
    cfg = tomllib.loads((atlas_dir / "atlas.toml").read_text())["project"]
    fw = Path(cfg["fw"])
    meta = json.loads((atlas_dir / "atlases" / atlas_id / "atlas.json").read_text())
    mount = Path(mount_at) if mount_at else fw / DEFAULT_ATLAS_REL
    if not is_under(mount, fw):
        raise SandboxError(f"the atlas must appear under the firmware repo, not at {mount}")
    docs = [fw / cfg["sources"]] if cfg.get("sources") else []
    roots = [Path(cfg["west_topdir"])] if cfg.get("west_topdir") else []
    p = Project(fw=fw, commit=meta["commit"], atlas_dir=atlas_dir, atlas_rel=os.path.relpath(mount, fw),
                docs=docs, build_dir=atlas_dir / "atlases" / atlas_id / "build", ro=roots + list(ro or []))
    p.hide = sibling_worktrees(fw, keep_under=mount) + list(hide or [])
    return p


def project_from_sample(fw: Path, commit: str, docs: list[Path], outputs: list[tuple[Path, str]],
                        atlas_rel: str = DEFAULT_ATLAS_REL, atlas_dir: Path | None = None,
                        hide: list[Path] | None = None, ro: list[Path] | None = None) -> Project:
    fw = Path(fw)
    keep = fw / atlas_rel
    p = Project(fw=fw, commit=commit, atlas_dir=Path(atlas_dir) if atlas_dir else None, atlas_rel=atlas_rel,
                docs=list(docs), build_dir=None, ro=list(ro or []), outputs=list(outputs))
    p.hide = sibling_worktrees(fw, keep_under=keep) + list(hide or [])
    return p


def carve(hide: list[Path], keep: list[Path]) -> list[Path]:
    out: list[Path] = []
    for h in hide:
        h = Path(h)
        inside = [Path(k) for k in keep if is_under(k, h)]
        if not inside:
            out.append(h)
            continue
        if any(os.path.normpath(str(k)) == os.path.normpath(str(h)) for k in inside):
            continue
        try:
            children = sorted(h.iterdir())
        except OSError:
            continue
        out += carve(children, inside)
    return out


def real_files(root: Path) -> list[Path]:
    root = Path(root)
    if root.is_symlink():
        return []
    if root.is_file():
        return [root]
    out = []
    for d, _, names in os.walk(root, followlinks=False):
        out += [Path(d) / n for n in names if not (Path(d) / n).is_symlink() and (Path(d) / n).is_file()]
    return sorted(out)


def outputs_key(outputs: list[tuple[Path, str]] | None) -> str | None:
    if outputs is None:
        return None
    import hashlib
    h = hashlib.sha256()
    for src, dest in outputs:
        h.update(f"{dest}\0{src}\0".encode())
        if Path(src).is_symlink():
            h.update(f"link\0{os.readlink(src)}\0".encode())
            continue
        for f in real_files(Path(src)):
            st = f.stat()
            h.update(f"{f}\0{st.st_size}\0{st.st_mtime_ns}\0".encode())
    return h.hexdigest()


def _clear(target: Path) -> None:
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)


def place_outputs(outputs: list[tuple[Path, str]], repo: Path) -> dict[str, str]:
    placed = {}
    for src, dest in outputs:
        target = repo / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        if Path(src).is_symlink():
            _clear(target)
            os.symlink(os.readlink(src), target)
        elif Path(src).is_dir():
            if target.exists() and not target.is_dir():
                target.unlink()
            shutil.copytree(src, target, symlinks=True, dirs_exist_ok=True)
        else:
            if target.is_dir():
                shutil.rmtree(target)
            shutil.copy2(src, target)
        placed[dest] = str(src)
    return placed


def rewrite_rules(project: Project) -> list[tuple[bytes, re.Pattern, str]]:
    fw = os.path.normpath(str(project.fw))
    rules = []
    for src, dest in sorted([*(project.outputs or []), *project.aliases], key=lambda o: -len(str(o[0]))):
        s, d = os.path.normpath(str(src)), os.path.normpath(os.path.join(fw, dest))
        if s != d:
            rules.append((s.encode(), re.compile(re.escape(s) + PATH_END), d))
    work = os.path.join(fw, project.atlas_rel, ".work")
    rules.append((work.encode(), re.compile(re.escape(work) + "/" + WORKTREE_SHA + "/" + re.escape(Path(fw).name) + PATH_END), fw))
    return rules


def rewrite_placed(repo: Path, project: Project) -> dict[str, list[str]]:
    """Each output whose paths were rewritten: its hash before and after, for `arms.PLACED_BOUNDARY`."""
    import hashlib
    rules = rewrite_rules(project)
    done = {}
    for _, dest in project.outputs or []:
        for f in real_files(repo / dest):
            data = f.read_bytes()
            if b"\0" in data or not any(lit in data for lit, _, _ in rules):
                continue
            text = data.decode("utf-8", "surrogateescape")
            new = text
            for _, rx, repl in rules:
                new = rx.sub(lambda _m, r=repl: r, new)
            if new == text:
                continue
            st = f.stat()
            if not os.access(f, os.W_OK):
                os.chmod(f, st.st_mode | 0o200)
            changed = new.encode("utf-8", "surrogateescape")
            f.write_bytes(changed)
            os.chmod(f, st.st_mode)
            os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
            done[f.relative_to(repo).as_posix()] = [hashlib.sha256(x).hexdigest() for x in (data, changed)]
    return done


def dirty_key(dirty: Path | None) -> str:
    import hashlib
    h = hashlib.sha256()
    for f in sorted(p for p in Path(dirty).rglob("*") if p.is_file()) if dirty else []:
        h.update(f.relative_to(dirty).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def place_bench(bench: Path, dest: Path) -> float:
    import time
    shutil.copytree(bench, dest, symlinks=True)
    t = time.time()
    for f in sorted(p for p in Path(dest).rglob("*") if p.is_file()):
        os.utime(f, (t, t))
    rec = Path(dest) / BENCH_RECORD
    data = json.loads(rec.read_text()) if rec.is_file() else {}
    rec.write_text(json.dumps({**data, "finished_at": int(t) + 1}, indent=1) + "\n")
    os.utime(rec, (t, t))
    return t


def build_template(project: Project, dest: Path, dirty: Path | None = None, bench: Path | None = None) -> Path:
    dest = Path(dest)
    stamp = dest / "template.json"
    want = dirty_key(dirty) if dirty else None
    want_bench = dirty_key(bench) if bench else None
    want_outputs = outputs_key(project.outputs)
    want_rewrite = PATH_REWRITE if project.outputs is not None else None
    want_source = str(project.source) if project.source else None
    want_aliases = [[str(a), d] for a, d in project.aliases] or None
    partial = is_partial_clone(project.clone)
    if stamp.exists():
        got = json.loads(stamp.read_text())
        if (got.get("commit") == project.commit and got.get("dirty") == want and got.get("bench") == want_bench
                and got.get("outputs") == want_outputs and got.get("rewrite") == want_rewrite
                and bool(got.get("local")) == partial and got.get("source") == want_source
                and got.get("aliases") == want_aliases):
            return dest
    if dest.exists():
        shutil.rmtree(dest)
    repo = dest / "repo"
    repo.mkdir(parents=True)
    local = None
    if partial:
        local = local_checkout(project, repo)
    else:
        git("init", "-q", str(repo))
        git("-C", str(repo), "fetch", "-q", "--depth=1", str(project.clone), project.commit)
        git("-C", str(repo), "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", "FETCH_HEAD")
        (repo / ".git" / "FETCH_HEAD").unlink(missing_ok=True)
    head = git("-C", str(repo), "rev-parse", "HEAD").strip()
    if head != project.commit:
        raise SandboxError(f"template HEAD {head} is not the pinned commit {project.commit}")
    edited = []
    for f in sorted(p for p in Path(dirty).rglob("*") if p.is_file()) if dirty else []:
        rel = f.relative_to(dirty)
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, repo / rel)
        edited.append(rel.as_posix())
    copied = {}
    rewritten = None
    if project.outputs is not None:
        copied = place_outputs(project.outputs, repo)
        rewritten = rewrite_placed(repo, project)
    else:
        bp = repo / BUILD_PINNED
        bp.mkdir(exist_ok=True)
        for name, candidates in BUILD_FILES.items():
            for rel in candidates:
                src = (project.build_dir / rel) if project.build_dir else None
                if src and src.is_file():
                    shutil.copy2(src, bp / name)
                    copied[name] = rel
                    break
    placed = None
    if bench:
        placed = place_bench(Path(bench), repo / BENCH_AS)
    stamp.write_text(json.dumps({"commit": project.commit, "fw": str(project.fw), "build_pinned": copied,
                                 "dirty": want, "edited": edited, "bench": want_bench,
                                 "bench_placed_at": placed, "outputs": want_outputs, "rewrite": want_rewrite,
                                 "rewritten": rewritten, "local": local,
                                 **({"source": want_source} if want_source else {}),
                                 **({"aliases": want_aliases} if want_aliases else {})}, indent=1))
    return dest


@dataclass
class Plan:
    project: Project
    template: Path
    run_dir: Path
    with_atlas: bool
    mode: str = OVERLAY
    hide_dirs: list[Path] = field(default_factory=list)
    hide_files: list[Path] = field(default_factory=list)
    needed: list[Path] = field(default_factory=list)
    mask_tmp: bool = True
    notes: list[str] = field(default_factory=list)
    shield_ro: list[Path] = field(default_factory=list)

    @property
    def cwd(self) -> Path:
        return self.project.fw if self.mode == OVERLAY else self.run_dir / "copy" / "repo"

    @property
    def atlas_path(self) -> Path:
        return self.cwd / self.project.atlas_rel

    def docs_inside(self) -> list[Path]:
        return [d for d in self.project.docs if is_under(d, self.project.fw)]

    def docs_outside(self) -> list[Path]:
        return [d for d in self.project.docs if not is_under(d, self.project.fw)]

    def allowed_roots(self) -> list[str]:
        roots = [str(self.cwd), *map(str, self.project.docs), *map(str, self.project.ro), *SYSTEM_ROOTS]
        return roots

    def forbidden_roots(self) -> list[str]:
        out = [*map(str, self.hide_dirs), *map(str, self.hide_files)]
        atlas = [str(self.project.atlas_dir)] if self.project.atlas_dir else []
        if not self.with_atlas:
            out.append(str(self.project.atlas_mount))
            out += atlas
        if self.mode == COPY:
            out += [str(self.project.fw), *atlas]
            out = [r for r in out if not is_under(self.cwd, r)]
        return out


def config_masks(config_dirs: list[Path]) -> tuple[list[Path], list[Path]]:
    dirs, files = [], []
    for c in config_dirs:
        dirs += [c / d for d in CONFIG_MASK_DIRS]
        files += [c / f for f in CONFIG_MASK_FILES]
    return dirs, files


def login_dirs(home: Path | None = None) -> list[Path]:
    home = home or Path.home()
    return [Path(p) for p in sorted(glob.glob(str(home / ".claude*"))) if Path(p).is_dir()]


def make_plan(project: Project, template: Path, run_dir: Path, with_atlas: bool, config_dirs: list[Path],
              needed: list[Path] | None = None, mode: str = OVERLAY, shield_ro: list[Path] | None = None) -> Plan:
    cdirs, cfiles = config_masks(config_dirs)
    hide_dirs, hide_files = [], list(cfiles)
    for h in project.hide:
        (hide_files if Path(h).is_file() else hide_dirs).append(Path(h))
    hide_dirs += cdirs
    if with_atlas and project.atlas_dir is None:
        raise SandboxError("the arm mounts an atlas folder but the project names none")
    atlas = [project.atlas_dir] if project.atlas_dir else []
    plan = Plan(project, Path(template), Path(run_dir), with_atlas, mode, hide_dirs, hide_files,
                [project.fw, *project.docs, *atlas, *(needed or [])], shield_ro=list(shield_ro or []))
    for h in plan.hide_dirs + plan.hide_files:
        for n in plan.needed:
            if is_under(n, h):
                raise SandboxError(f"hidden path {h} would hide {n}, which the run needs")
    for r in project.ro:
        for p in (plan.template, plan.run_dir):
            if is_under(p, r):
                raise SandboxError(f"{p} is under the read-only root {r}; the run could not write its layer")
    for r in plan.shield_ro:
        for p in (plan.template, plan.run_dir):
            if is_under(p, r):
                raise SandboxError(f"{p} is under {r}, which the candidate's server is given read-only; the run could not write its layer")
    if plan.shield_ro and mode == COPY:
        plan.notes.append("copy mode: the paths the candidate's server is given outside its store and the repository are not read-only")
    under_tmp = [p for p in [project.fw, plan.template, plan.run_dir, *project.docs, *atlas] if is_under(p, "/tmp")]
    if under_tmp:
        plan.mask_tmp = False
        plan.notes.append("/tmp is not masked: a path the run needs is under it")
    if mode == OVERLAY:
        for p in [project.fw, plan.template, plan.run_dir, *atlas, *project.docs]:
            if UNSAFE_IN_OPTIONS.search(str(p)):
                raise SandboxError(f"{p} holds a comma, colon, backslash or space, which an overlay option cannot carry")
    return plan


def _q(p: Path | str) -> str:
    return shlex.quote(str(p))


def prepare(plan: Plan) -> None:
    r = plan.run_dir
    for d in ("upper/repo", "work/repo", "upper/atlas", "work/atlas", "tmp", "stage"):
        (r / d).mkdir(parents=True, exist_ok=True)
    (r / "empty").write_text("")
    if plan.mode == COPY:
        copy_view(plan)


def script(plan: Plan) -> str:
    p, r, fw = plan.project, plan.run_dir, plan.project.fw
    lines = ["set -e"]
    for root in p.ro:
        if Path(root).is_dir():
            lines.append(f"mount --bind {_q(root)} {_q(root)} && mount -o remount,bind,ro {_q(root)}")
    for named in plan.shield_ro:
        lines.append(f"if [ -e {_q(named)} ]; then mount --bind {_q(named)} {_q(named)} && mount -o remount,bind,ro {_q(named)}; fi")
    stages = []
    for i, d in enumerate(plan.docs_inside()):
        st = r / "stage" / f"docs{i}"
        st.mkdir(parents=True, exist_ok=True)
        lines.append(f"mount --bind {_q(d)} {_q(st)}")
        stages.append((st, d))
    if plan.with_atlas:
        st = r / "stage" / "atlas"
        st.mkdir(parents=True, exist_ok=True)
        lines.append(f"mount --bind {_q(p.atlas_dir)} {_q(st)}")
    lines.append(f"mount -t overlay overlay -o lowerdir={plan.template / 'repo'},upperdir={r / 'upper/repo'},"
                 f"workdir={r / 'work/repo'} {_q(fw)}")
    for st, d in stages:
        lines.append(f"mkdir -p {_q(d)} && mount --bind {_q(st)} {_q(d)} && mount -o remount,bind,ro {_q(d)}")
    for d in plan.docs_outside():
        lines.append(f"mount --bind {_q(d)} {_q(d)} && mount -o remount,bind,ro {_q(d)}")
    if plan.with_atlas:
        lines.append(f"mkdir -p {_q(p.atlas_mount)} && mount -t overlay overlay -o lowerdir={r / 'stage/atlas'},"
                     f"upperdir={r / 'upper/atlas'},workdir={r / 'work/atlas'} {_q(p.atlas_mount)}")
    if plan.mask_tmp:
        lines.append(f"mount --bind {_q(r / 'tmp')} /tmp")
    for f in plan.hide_files:
        lines.append(f"if [ -f {_q(f)} ]; then mount --bind {_q(r / 'empty')} {_q(f)}; fi")
    for d in plan.hide_dirs:
        lines.append(f"if [ -d {_q(d)} ]; then mount -t tmpfs -o size=1m,mode=755 tmpfs {_q(d)}; fi")
    lines.append(f'exec unshare --user --map-user={os.getuid()} --map-group={os.getgid()} -- env -C {_q(plan.cwd)} "$@"')
    return "\n".join(lines) + "\n"


def shielded_command(argv: list[str], roots: list[Path], scratch: Path) -> list[str]:
    if UNSAFE_IN_OPTIONS.search(str(scratch)):
        raise SandboxError(f"{scratch} holds a comma, colon, backslash or space, which an overlay option cannot carry")
    roots = sorted({Path(r) for r in roots if Path(r).is_dir()}, key=lambda p: len(p.parts))
    lines = ["set -e"]
    for i, root in enumerate(roots):
        for d in ("stage", "upper", "work"):
            (scratch / f"{d}{i}").mkdir(parents=True, exist_ok=True)
        lines.append(f"mount --bind {_q(root)} {_q(scratch / f'stage{i}')}")
    for i, root in enumerate(roots):
        lines.append(f"mount -t overlay overlay -o lowerdir={scratch / f'stage{i}'},upperdir={scratch / f'upper{i}'},"
                     f"workdir={scratch / f'work{i}'} {_q(root)}")
    lines.append('exec "$@"')
    return ["unshare", "--user", "--map-root-user", "--mount", "--propagation", "private", "sh", "-c", "\n".join(lines),
            "sh", *argv]


def command(plan: Plan, argv: list[str]) -> list[str]:
    if plan.mode == COPY:
        return ["env", "-C", str(plan.cwd), *argv]
    return ["unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork", "--kill-child", "--mount-proc",
            "--propagation", "private", "sh", "-c", script(plan), "sh", *argv]


def copy_view(plan: Plan) -> None:
    p = plan.project
    root = plan.run_dir / "copy" / "repo"
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(plan.template / "repo", root, symlinks=True)
    for d in plan.docs_inside():
        shutil.copytree(d, root / os.path.relpath(d, p.fw), symlinks=True, dirs_exist_ok=True)
    if plan.with_atlas:
        dst = root / p.atlas_rel
        shutil.copytree(p.atlas_dir, dst, symlinks=True, dirs_exist_ok=True)
        toml = dst / "atlas.toml"
        if toml.exists():
            text = toml.read_text()
            new = re.sub(r'(?m)^(fw\s*=\s*)"[^"]*"', lambda m: f'{m.group(1)}"{root}"', text, count=1)
            toml.write_text(new)


def overlay_works(base: Path) -> tuple[bool, str]:
    t = Path(tempfile.mkdtemp(prefix="overlay-probe-", dir=base))
    for d in ("lower", "upper", "work", "target"):
        (t / d).mkdir(parents=True)
    (t / "lower" / "f").write_text("lower")
    sh = (f"mount -t overlay overlay -o lowerdir={t / 'lower'},upperdir={t / 'upper'},workdir={t / 'work'} "
          f"{_q(t / 'target')} && echo x > {_q(t / 'target' / 'g')} && cat {_q(t / 'target' / 'f')}")
    try:
        r = subprocess.run(["unshare", "--user", "--map-root-user", "--mount", "sh", "-c", sh],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        remove(t)
        return False, str(e)
    ok = r.returncode == 0 and r.stdout.strip() == "lower" and (t / "upper" / "g").exists()
    remove(t)
    return ok, (r.stderr.strip() or "ok")[:300]


FILE_TOOLS = ("Read", "Write", "Edit", "NotebookEdit")
LIST, EXEC, REF, READ = "list", "exec", "ref", "read"
OP_RANK = {LIST: 0, EXEC: 1, REF: 2, READ: 3}
ESCAPE_RULE = "lookup"
LISTING_COMMANDS = frozenset(("ls", "find", "tree", "du", "df", "stat", "cd", "pushd", "popd", "pwd", "test", "[", "[[",
                              "realpath", "readlink", "dirname", "basename", "which", "type", "whereis", "echo", "printf",
                              "true", "false", ":"))
FIND_ACTIONS = frozenset(("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"))
SHELL_KEYWORDS = frozenset(("if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}", "time", "esac"))
PREFIX_COMMANDS = frozenset(("env", "nohup", "exec", "nice", "stdbuf", "builtin", "command", "timeout"))
SHELL_PUNCT = frozenset(";&|()\n")
PIPE_TOKENS = ("|", "|&")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
REDIRECT = re.compile(r"^(?:[0-9]*[<>]+[&|]?|&>>?)$")
PREFIX_SKIP = re.compile(r"^(?:-.*|[0-9.]+[smhd]?)$")


def _expand(token: str, cwd: str, home: str, loose: bool) -> str | None:
    t = str(token).strip().strip("'\"")
    if loose:
        t = re.sub(r"^[0-9]*[<>]+&?", "", t)
        if "=" in t and not t.startswith(("/", "~", ".")):
            t = t.split("=", 1)[1]
    t = t.replace("${HOME}", home).replace("$HOME", home)
    if t == "~" or t.startswith("~/"):
        t = home + t[1:]
    if not t or (loose and not (PATH_TOKEN.match(t) or t in (".", ".."))):
        return None
    g = GLOB_CHARS.search(t)
    if g:
        t = t[:g.start()] or "/"
    if t.startswith("/"):
        top = "/" + t.lstrip("/").split("/", 1)[0]
        if loose and top != "/" and not os.path.isdir(top):
            return None
        return os.path.normpath(t)
    return os.path.normpath(os.path.join(cwd, t))


def _strings(obj) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def _candidates(name: str, inp: dict, cwd: str) -> tuple[list[str], bool]:
    if name in FILE_TOOLS:
        return [inp.get("file_path") or inp.get("notebook_path") or ""], False
    if name in ("Grep", "Glob"):
        out = [inp.get("path") or cwd]
        if name == "Glob" and str(inp.get("pattern", "")).startswith("/"):
            out.append(inp["pattern"])
        return out, False
    return [s for s in _strings(inp) if s.startswith(("/", "~/"))], False


def _shell_tokens(cmd: str) -> list[str]:
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        return list(lex)
    except ValueError:
        return cmd.split()


def _within(ctx: str | None, op: str) -> str:
    return op if ctx is None or OP_RANK[op] >= OP_RANK[ctx] else ctx


@dataclass
class _Command:
    pos: str = "start"
    op: str = READ
    word: str | None = None
    first: int = 0
    redirect: bool = False


def _substitution(prev: str, c: _Command) -> str | None:
    if not prev.endswith("$"):
        return None
    if c.pos in ("start", "prefix"):
        return REF if ASSIGNMENT.match(prev) else EXEC
    return c.op if c.pos == "args" else READ


def _bash_touches(cmd: str, cur: str, home: str) -> tuple[list[tuple[str, str]], str]:
    out: list[list[str]] = []
    toks = _shell_tokens(cmd)
    ctx: str | None = None
    c = _Command()
    frames: list[tuple[str | None, _Command]] = []
    pipe, tick, here, prev = 0, False, False, ""

    def add(path: str | None, op: str) -> None:
        if path:
            out.append([path, READ if here else _within(ctx, op)])

    i = 0
    while i < len(toks):
        t = toks[i]
        i += 1
        if t and set(t) <= SHELL_PUNCT:
            for ch in t:
                if ch == "(":
                    frames.append((ctx, c))
                    sub = _substitution(prev, c)
                    ctx = ctx if sub is None else _within(ctx, sub)
                    c = _Command(first=len(out))
                elif ch == ")" and frames:
                    ctx, c = frames.pop()
            seps = t.replace("(", "").replace(")", "")
            if seps:
                c = _Command(first=len(out))
                if seps not in PIPE_TOKENS:
                    pipe = len(out)
            prev = t
            continue
        here = tick or "`" in t
        if t.count("`") % 2:
            tick = not tick
        prev = t
        if c.redirect:
            c.redirect = False
            add(_expand(t, cur, home, True), READ)
            continue
        if REDIRECT.match(t):
            c.redirect = True
            continue
        if c.pos in ("start", "prefix"):
            if t in SHELL_KEYWORDS:
                c.pos = "start"
                continue
            if t == "for":
                c.pos = "forvar"
                continue
            if c.pos == "prefix" and PREFIX_SKIP.match(t):
                add(_expand(t, cur, home, True), READ)
                continue
            if ASSIGNMENT.match(t):
                add(_expand(t, cur, home, True), REF)
                continue
            if t in PREFIX_COMMANDS:
                c.pos = "prefix"
                continue
            word = os.path.basename(t)
            c.pos, c.word, c.first = "args", word, len(out)
            c.op = LIST if word in LISTING_COMMANDS else READ
            if word in ("cd", "pushd"):
                has_arg = i < len(toks) and not set(toks[i]) <= SHELL_PUNCT
                nxt = toks[i] if has_arg else "~"
                if nxt != "-":
                    target = _expand(nxt, cur, home, False)
                    if target:
                        add(target, LIST)
                        cur = target
                if has_arg:
                    prev = toks[i]
                    i += 1
                continue
            if word == "xargs":
                for k in range(pipe, len(out)):
                    out[k][1] = READ
            add(_expand(t, cur, home, True), EXEC)
            continue
        if c.pos == "forvar":
            c.pos = "forin"
            continue
        if c.pos == "forin":
            c.pos = "forlist" if t == "in" else "start"
            continue
        if c.pos == "forlist":
            add(_expand(t, cur, home, True), READ)
            continue
        if c.word == "find" and t in FIND_ACTIONS:
            c.op = READ
            for k in range(c.first, len(out)):
                out[k][1] = READ
            continue
        add(_expand(t, cur, home, True), c.op)
    return [(p, op) for p, op in out], cur


def touches(tool_uses, cwd: Path | str, home: Path | str | None = None) -> list[tuple[str, str]]:
    cwd, home = str(cwd), str(home or Path.home())
    shell_cwd = cwd
    out: list[tuple[str, str]] = []
    for tu in tool_uses:
        inp = tu.input if isinstance(tu.input, dict) else {}
        if tu.name == "Bash":
            found, shell_cwd = _bash_touches(str(inp.get("command", "")), shell_cwd, home)
            out += found
            continue
        cands, loose = _candidates(tu.name, inp, cwd)
        op = LIST if tu.name == "Glob" else READ
        for c in cands:
            p = _expand(c, cwd, home, loose)
            if p:
                out.append((p, op))
    return out


def touched_paths(tool_uses, cwd: Path | str, home: Path | str | None = None) -> list[str]:
    return [p for p, _ in touches(tool_uses, cwd, home)]


def _executable_file(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def looked_up(path: str, ops: set[str]) -> bool:
    if not ops or READ in ops:
        return False
    return REF not in ops or _executable_file(path)


def split_lookups(paths: list[str], found: list[tuple[str, str]], guarded: list[str] | tuple = ()) -> tuple[list[str], list[str]]:
    ops: dict[str, set[str]] = {}
    for p, op in found:
        ops.setdefault(p, set()).add(op)
    reads, lookups = set(), set()
    for p in paths:
        near = any(is_under(p, g) or is_under(g, p) for g in guarded)
        (lookups if looked_up(p, ops.get(p, set())) and not near else reads).add(p)
    return sorted(reads), sorted(lookups)


def masked_roots(plan: Plan) -> list[str]:
    if plan.mode != OVERLAY:
        return []
    p = plan.project
    out = [*map(str, plan.hide_dirs), *map(str, plan.hide_files)]
    if not plan.with_atlas:
        for root in [p.atlas_mount, *([p.atlas_dir] if p.atlas_dir else [])]:
            if is_under(root, p.fw) and not (plan.template / "repo" / os.path.relpath(root, p.fw)).exists():
                out.append(str(root))
    return out


def unmasked_forbidden(plan: Plan) -> list[str]:
    masked = masked_roots(plan)
    return [f for f in plan.forbidden_roots() if not any(is_under(f, m) for m in masked)]


def sort_touches(found: list[tuple[str, str]], plan: Plan) -> tuple[list[str], list[str], list[str]]:
    masked, allowed, forbidden = masked_roots(plan), plan.allowed_roots(), plan.forbidden_roots()
    escapes, hidden, outside = set(), set(), set()
    for p, _ in found:
        if any(is_under(p, m) for m in masked):
            hidden.add(p)
        elif any(is_under(p, f) for f in forbidden):
            escapes.add(p)
        elif not any(is_under(p, a) for a in allowed) and os.path.lexists(p):
            outside.add(p)
    reads, lookups = split_lookups(sorted(outside), found, unmasked_forbidden(plan))
    return sorted(escapes | set(reads)), sorted(hidden), lookups


def audit(paths: list[str], allowed: list[str], forbidden: list[str]) -> list[str]:
    escapes = []
    for p in paths:
        if any(is_under(p, f) for f in forbidden):
            escapes.append(p)
        elif not any(is_under(p, a) for a in allowed) and os.path.lexists(p):
            escapes.append(p)
    return sorted(set(escapes))


def mtimes(paths: list[Path]) -> dict[str, float]:
    out = {}
    for root in paths:
        root = Path(root)
        if not root.exists():
            continue
        out[str(root)] = root.stat().st_mtime
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for n in dirnames + filenames:
                f = Path(dirpath) / n
                try:
                    out[str(f)] = f.lstat().st_mtime
                except OSError:
                    pass
    return out


def remove(path: Path) -> None:
    path = Path(path)
    if not path.exists():
        return
    for root, dirs, _ in os.walk(path):
        for d in dirs:
            p = os.path.join(root, d)
            if not os.path.islink(p):
                os.chmod(p, 0o700)
    shutil.rmtree(path)


def upper_files(run_dir: Path) -> list[str]:
    out = []
    for layer in ("upper/repo", "upper/atlas", "tmp"):
        root = Path(run_dir) / layer
        if root.exists():
            out += [f"{layer}/{p.relative_to(root)}" for p in sorted(root.rglob("*")) if p.is_file()]
    return out
