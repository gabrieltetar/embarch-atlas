"""The ref census for work in flight (DESIGN.md "Work in flight"): every local branch and remote-tracking ref of the
firmware repository, each given exactly one state against the atlas's commit and the trunk. Local refs only: no fetch,
no forge, no network; read-only git plumbing (`for-each-ref`, `merge-base`, `diff`, `rev-list`)."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_EXCLUDE = ["backup/*", "*backup*", "*pre-rebase*", "*-pre-*", "wip/*", "tmp/*"]
DORMANT_DAYS = 60
MAX_REFS = 12
TRUNK_NAMES = ("origin/main", "origin/master", "main", "master")
STATES = ("built", "landed-unbuilt", "landed", "skipped", "duplicate", "dormant", "in-flight")
SEP = "\x1f"


class GitError(RuntimeError):
    pass


def git(fw: Path, *args: str, ok: tuple[int, ...] = (0,)) -> str:
    try:
        r = subprocess.run(["git", "-C", str(fw), *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GitError(f"git {args[0]}: {e}") from e
    if r.returncode not in ok:
        raise GitError(f"git {' '.join(args[:3])}: {r.stderr.strip()[:200]}")
    return r.stdout


def is_repo(fw: Path) -> bool:
    try:
        return git(fw, "rev-parse", "--is-inside-work-tree").strip() == "true"
    except GitError:
        return False


def has_commit(fw: Path, sha: str | None) -> bool:
    if not sha:
        return False
    try:
        git(fw, "cat-file", "-e", f"{sha}^{{commit}}")
        return True
    except GitError:
        return False


def is_ancestor(fw: Path, a: str, b: str) -> bool:
    try:
        r = subprocess.run(["git", "-C", str(fw), "merge-base", "--is-ancestor", a, b], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GitError(f"git merge-base: {e}") from e
    if r.returncode not in (0, 1):
        raise GitError(f"git merge-base --is-ancestor: {r.stderr.decode(errors='replace').strip()[:200]}")
    return r.returncode == 0


def merge_base(fw: Path, a: str, b: str) -> str | None:
    out = git(fw, "merge-base", a, b, ok=(0, 1)).strip()
    return out or None


def names(fw: Path, a: str, b: str) -> list[str]:
    out = git(fw, "diff", "--name-only", "--no-renames", "-z", a, b)
    return [p for p in out.split("\0") if p]


def raw(fw: Path, a: str, b: str) -> list[tuple[str, str, str]]:
    out = git(fw, "diff", "--raw", "--no-abbrev", "--no-renames", "-z", a, b)
    toks = [t for t in out.split("\0")]
    res = []
    k = 0
    while k + 1 < len(toks):
        head = toks[k]
        if not head.startswith(":"):
            k += 1
            continue
        parts = head[1:].split()
        res.append((parts[4][0], toks[k + 1], parts[3]))
        k += 2
    return res


def counts(fw: Path, a: str, b: str) -> tuple[int, int]:
    left, right = git(fw, "rev-list", "--left-right", "--count", f"{a}...{b}").split()
    return int(left), int(right)


@dataclass
class Ref:
    full: str
    name: str
    tip: str
    date: int
    gone: bool
    subject: str
    local: bool
    branch: str
    state: str = ""
    reason: str = ""
    pattern: str = ""
    of: str = ""
    aliases: list[str] = field(default_factory=list)
    base: str = ""
    ahead: int = 0
    behind: int = 0
    stack_on: str | None = None
    sig: tuple = ()

    @property
    def day(self) -> str:
        return datetime.fromtimestamp(self.date, tz=timezone.utc).strftime("%Y-%m-%d")


def settings(cfg: dict | None) -> dict:
    f = (cfg or {}).get("flight") or {}
    return {"trunk": f.get("trunk"), "exclude": list(f.get("exclude") or DEFAULT_EXCLUDE),
            "dormant_days": int(f.get("dormant_days", DORMANT_DAYS)), "max_refs": int(f.get("max_refs", MAX_REFS))}


def list_refs(fw: Path) -> list[Ref]:
    fmt = SEP.join(["%(refname)", "%(objectname)", "%(committerdate:unix)", "%(upstream:track)", "%(symref)",
                    "%(contents:subject)"])
    out = []
    for line in git(fw, "for-each-ref", f"--format={fmt}", "refs/heads", "refs/remotes").splitlines():
        full, tip, date, track, symref, subject = (line.split(SEP) + [""] * 6)[:6]
        if symref or full.endswith("/HEAD"):
            continue
        local = full.startswith("refs/heads/")
        name = full[len("refs/heads/"):] if local else full[len("refs/remotes/"):]
        branch = name if local else name.split("/", 1)[-1]
        out.append(Ref(full, name, tip, int(date or 0), track.strip() == "[gone]", subject, local, branch))
    return out


def trunk_of(fw: Path, refs: list[Ref], conf: dict) -> Ref | None:
    by = {r.name: r for r in refs}
    if conf.get("trunk"):
        return by.get(conf["trunk"])
    head = git(fw, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", ok=(0, 1)).strip()
    if head.startswith("refs/remotes/") and head[len("refs/remotes/"):] in by:
        return by[head[len("refs/remotes/"):]]
    for n in TRUNK_NAMES:
        if n in by:
            return by[n]
    return None


def refs_key(commit: str, trunk_tip: str | None, conf: dict, refs: list[Ref]) -> str:
    blob = json.dumps([commit, trunk_tip, conf["exclude"], conf["dormant_days"], conf["max_refs"], conf.get("trunk"),
                       sorted((r.name, r.tip) for r in refs)])
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()


def current_key(fw: Path, commit: str, cfg: dict | None) -> str:
    conf = settings(cfg)
    refs = list_refs(fw)
    t = trunk_of(fw, refs, conf)
    return refs_key(commit, t.tip if t else None, conf, refs)


def _merged(fw: Path, into: str) -> set[str]:
    return set(git(fw, "for-each-ref", f"--merged={into}", "--format=%(refname)", "refs/heads", "refs/remotes").split())


def _commit_date(fw: Path, sha: str) -> int:
    return int(git(fw, "show", "-s", "--format=%ct", sha).strip() or 0)


def _excluded(r: Ref, patterns: list[str]) -> str | None:
    for p in patterns:
        if fnmatch.fnmatch(r.branch, p) or fnmatch.fnmatch(r.name, p):
            return p
    return None


def _winner(a: Ref, b: Ref) -> tuple[Ref, Ref]:
    if a.local != b.local:
        return (a, b) if a.local else (b, a)
    if a.date != b.date:
        return (a, b) if a.date > b.date else (b, a)
    return (a, b) if a.name < b.name else (b, a)


def census(fw: Path, commit: str, cfg: dict | None = None) -> dict:
    conf = settings(cfg)
    refs = list_refs(fw)
    trunk = trunk_of(fw, refs, conf)
    key = refs_key(commit, trunk.tip if trunk else None, conf, refs)
    in_c = _merged(fw, commit)
    on_trunk = True
    commit_ref = None
    ahead_t = behind_t = 0
    in_t: set[str] = set()
    if trunk:
        in_t = _merged(fw, trunk.tip)
        behind_t, ahead_t = counts(fw, commit, trunk.tip)
        on_trunk = behind_t == 0
        if not on_trunk:
            holding = [r for r in refs if r.tip == commit or (r.full not in in_c and is_ancestor(fw, commit, r.tip))]
            holding.sort(key=lambda r: (r.tip != commit, not r.local, r.name))
            commit_ref = holding[0].name if holding else None
    c_date = _commit_date(fw, commit)
    cutoff = c_date - conf["dormant_days"] * 86400
    rest = []
    for r in refs:
        if r.full in in_c:
            r.state = "built"
        elif trunk and ahead_t and (r is trunk or r.full in in_t):
            r.state = "landed-unbuilt"
            r.of = trunk.name
        else:
            rest.append(r)
    diff_t: dict[str, set[str]] = {}
    for r in rest:
        if not trunk:
            continue
        mb = merge_base(fw, r.tip, trunk.tip)
        if not mb:
            continue
        changed = set(names(fw, mb, r.tip))
        if changed and not (changed & set(names(fw, trunk.tip, r.tip))):
            r.state, r.reason = "landed", "content is on the trunk"
    left = []
    for r in rest:
        if r.state:
            continue
        p = _excluded(r, conf["exclude"])
        if p:
            r.state, r.reason, r.pattern = "skipped", f"name matches {p}", p
        else:
            left.append(r)
    for r in left:
        r.base = merge_base(fw, commit, r.tip) or commit
        r.sig = tuple(sorted((p, blob) for _s, p, blob in raw(fw, r.base, r.tip)))
    left.sort(key=lambda r: (not r.local, -r.date, r.name))
    kept: list[Ref] = []
    for r in left:
        twin = next((k for k in kept if k.tip == r.tip or (r.sig and k.sig == r.sig)), None)
        if twin is None:
            kept.append(r)
            continue
        win, lose = _winner(twin, r)
        if win is r:
            kept[kept.index(twin)] = r
        lose.state, lose.of = "duplicate", win.name
        lose.reason = "same tip as " + win.name if lose.tip == win.tip else "same content as " + win.name
    dups = [x for x in left if x.state == "duplicate"]
    by_name = {x.name: x for x in dups}
    for d in dups:
        while d.of in by_name:
            d.of = by_name[d.of].of
    for r in kept:
        r.aliases = sorted(d.name for d in dups if d.of == r.name)
        if r.date < cutoff:
            r.state, r.reason = "dormant", f"last commit more than {conf['dormant_days']} days before the atlas's commit"
        else:
            r.state = "in-flight"
    flying = [r for r in kept if r.state == "in-flight"]
    for r in flying:
        r.behind, r.ahead = counts(fw, commit, r.tip)
    tips = {r.full: r for r in flying}
    for r in flying:
        inside = [tips[f] for f in _merged(fw, r.tip) if f in tips and tips[f] is not r and tips[f].tip != r.tip]
        if inside:
            parent = max(inside, key=lambda x: (x.ahead, x.date, x.name))
            r.stack_on = parent.name
    if trunk and ahead_t:
        trunk.base = merge_base(fw, commit, trunk.tip) or commit
        trunk.behind, trunk.ahead = behind_t, ahead_t
        trunk.aliases = sorted(r.name for r in refs if r is not trunk and r.state == "landed-unbuilt" and r.tip == trunk.tip)
    return {"conf": conf, "key": key, "refs": refs, "trunk": trunk, "on_trunk": on_trunk, "commit_ref": commit_ref,
            "trunk_ahead": ahead_t, "trunk_behind": behind_t, "commit_date": c_date}


def slugs(names_: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    used: set[str] = set()
    for n in names_:
        base = re.sub(r"[^a-z0-9._-]+", "-", n.lower().replace("/", "-")).strip("-.") or "ref"
        s, k = base, 2
        while s in used:
            s, k = f"{base}-{k}", k + 1
        used.add(s)
        out[n] = s
    return out
