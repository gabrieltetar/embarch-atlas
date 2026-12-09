from __future__ import annotations

import datetime as _dt
import hashlib
import json
from pathlib import Path
from typing import Callable

from . import platformlock as PL
from .common import read_json, write_json

LEDGER = Path("platforms") / "ledger.jsonl"
DECLARED = Path("platforms") / "declared.json"
PATCHES = Path("platforms") / "patches"
FIRM = ("commit", "lock", "workspace", "recorded", "declared")
FIRMNESS = {"commit": "firm", "lock": "firm", "workspace": "firm", "recorded": "firm", "declared": "firm",
            "recorded-partial": "partial", "by-date": "proposed", "none": None}

PatchReader = Callable[[dict], "bytes | None"]


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def firmness(basis: dict) -> str | None:
    return FIRMNESS.get(basis.get("kind") or "none")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def keep_patch(ad: Path, data: bytes) -> str:
    key = PL.west_sha256(data)
    f = ad / PATCHES / f"{key}.patch"
    if not f.is_file():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    return key


def kept_patch(ad: Path, key: str | None) -> bytes | None:
    f = ad / PATCHES / f"{key}.patch" if key else None
    return f.read_bytes() if f is not None and f.is_file() else None


def _stamp_rows(ad: Path) -> list[dict]:
    rows = []
    for sp in sorted((ad / "atlases").glob("*/atlas.json")) if (ad / "atlases").is_dir() else []:
        try:
            st = read_json(sp)
        except (OSError, ValueError):
            continue
        if st.get("platform") or not st.get("commit") or not st.get("west"):
            continue
        projects = []
        for w in st["west"]:
            if w.get("atlas_commit") or w.get("revision") == "HEAD":
                continue
            head = w.get("head")
            projects.append({"name": w["name"], "path": w.get("path") or w["name"], "url": None,
                             "revision": str(w.get("revision") or ""), "sha": head, "resolved": "recorded",
                             "status": "pinned" if head else "missing", "from": "stamp", "groups": [], "patches": []})
        basis = {"kind": "recorded-partial", "repo": Path(str((st.get("build") or {}).get("fw") or "fw")).name,
                 "commit": st["commit"], "from_stamp": st.get("id") or sp.parent.name}
        lock = {"version": PL.LOCK_VERSION, "basis": basis, "projects": sorted(projects, key=lambda p: p["name"]),
                "problems": []}
        rows.append({"fw_commit": st["commit"], "basis": "recorded-partial", "manifest_commit": None, "lock": lock,
                     "key": None, "lock_key": None, "target": st.get("target"), "at": st.get("created")})
    return rows


def ledger(ad: Path) -> list[dict]:
    f = ad / LEDGER
    if not f.is_file():
        rows = _stamp_rows(ad)
        if not rows:
            return []
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


def record(ad: Path, row: dict) -> None:
    ledger(ad)
    f = ad / LEDGER
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as out:
        out.write(json.dumps(row, sort_keys=True) + "\n")


def declarations(ad: Path) -> list[dict]:
    f = ad / DECLARED
    return list(read_json(f).get("declared") or []) if f.is_file() else []


def declare(ad: Path, fw: Path, rng: str, manifest: str, note: str | None = None) -> dict:
    ends = rng.split("..", 1) if ".." in rng else [rng]
    for e in ends:
        if e and not PL.rev_parse(fw, e):
            raise ValueError(f"{e} is not a commit of {fw}")
    entry = {"range": rng, "manifest": manifest, "at": now()}
    if note:
        entry["note"] = note
    rows = declarations(ad) + [entry]
    write_json(ad / DECLARED, {"declared": rows})
    return entry


def in_range(fw: Path, commit: str, rng: str) -> bool:
    if ".." not in rng:
        return PL.rev_parse(fw, rng) == commit
    lo, hi = rng.split("..", 1)
    hi_sha = PL.rev_parse(fw, hi or "HEAD")
    if not hi_sha:
        return False
    rc, _ = PL.git_read(fw, "merge-base", "--is-ancestor", commit, hi_sha)
    if rc:
        return False
    if lo:
        rc, _ = PL.git_read(fw, "merge-base", "--is-ancestor", commit, lo)
        return rc != 0
    return True


def _manifest_head(mrepo: Path) -> str | None:
    return PL.rev_parse(mrepo, "HEAD")


def _dirty(mrepo: Path, paths: list[str]) -> list[str]:
    rc, out = PL.git_read(mrepo, "diff-files", "--name-only", "-z", "--", *paths)
    rc2, out2 = PL.git_read(mrepo, "ls-files", "-z", "--others", "--exclude-standard", "--", *paths)
    names = {x.decode() for x in out.split(b"\0") if x} if rc == 0 else set()
    names |= {x.decode() for x in out2.split(b"\0") if x} if rc2 == 0 else set()
    return sorted(names)


def _by_date(fw: Path, commit: str, mrepo: Path) -> str | None:
    rc, out = PL.git_read(fw, "log", "-1", "--format=%at", commit)
    if rc:
        return None
    when = int(out.decode().strip())
    rc, out = PL.git_read(mrepo, "log", "--format=%H %at", "HEAD")
    if rc:
        return None
    for line in out.decode().splitlines():
        sha, at = line.split()
        if int(at) <= when:
            return sha
    return None


def resolve(ad: Path, fw: Path, commit: str, topdir: Path, clones: dict[str, Path], wcfg: dict,
            is_head: bool, edit: dict[str, str] | None = None) -> tuple[dict, PatchReader]:
    manifest_dir, mfile = PL.manifest_location(wcfg, fw, topdir)
    committed = committed_lock(fw, commit)
    if manifest_dir is not None:
        lock = PL.lock_at(fw, commit, topdir, clones, wcfg, edit=edit)
        if committed is not None and PL.lock_key(committed) != PL.lock_key(lock):
            lock["problems"].append({"kind": "lock-stale", "file": LOCK_FILE, "lock_key": PL.lock_key(committed),
                                     "manifest_key": PL.lock_key(lock)})
        return lock, lambda p: PL.show(fw, commit, p["file"])
    if committed is not None and not any(in_range(fw, commit, d["range"]) for d in declarations(ad)):
        return committed, lambda p: kept_patch(ad, p.get("sha256"))
    mpath = wcfg.get("manifest.path")
    mrepo = (topdir / mpath) if mpath else None
    fw_rel = PL._norm(str(fw.resolve().relative_to(topdir.resolve()))) if fw.resolve().is_relative_to(topdir.resolve()) else fw.name
    exclude = {fw_rel}
    base = {"repo": fw.name, "commit": commit, "manifest_repo": Path(mpath).name if mpath else None}
    rows = ledger(ad)
    from_store: PatchReader = lambda p: kept_patch(ad, p.get("sha256"))

    def recorded_lock(row: dict, kind: str) -> dict:
        lock = json.loads(json.dumps(row["lock"]))
        lock["basis"] = {**lock["basis"], "kind": kind, "recorded_as": row["basis"]}
        return lock

    def from_git(msha: str, kind: str) -> dict:
        return PL.lock_from(lambda rel: PL.show(mrepo, msha, rel), {**base, "kind": kind, "manifest_commit": msha},
                            "", mfile, topdir, clones, exclude, edit=edit)

    for d in reversed(declarations(ad)):
        if not in_range(fw, commit, d["range"]):
            continue
        msha = d["manifest"]
        full = PL.rev_parse(mrepo, msha) if mrepo and (mrepo / ".git").exists() else None
        if full:
            return from_git(full, "declared"), lambda p, s=full: PL.show(mrepo, s, p["file"]) or kept_patch(ad, p.get("sha256"))
        row = next((r for r in reversed(rows) if r.get("manifest_commit") and
                    (r["manifest_commit"].startswith(msha) or msha.startswith(r["manifest_commit"]))
                    and r["basis"] in FIRM), None)
        if row:
            lock = recorded_lock(row, "declared")
            lock["basis"]["manifest_commit"] = row["manifest_commit"]
            return lock, from_store
        return PL.none_lock(fw.name, commit, f"the declared manifest commit {msha} is in neither the manifest clone "
                                             "nor the platform ledger"), from_store
    if is_head and mrepo is not None and (mrepo / ".git").exists():
        head = _manifest_head(mrepo)
        lock = PL.lock_from(lambda rel: (mrepo / rel).read_bytes() if (mrepo / rel).is_file() else None,
                            {**base, "kind": "workspace", "manifest_commit": head, "checkout": mpath},
                            "", mfile, topdir, clones, exclude, edit=edit)
        if lock["basis"]["kind"] != "none":
            files = [lock["basis"]["file"]] + ([lock["basis"]["patches_file"]] if lock["basis"].get("patches_file") else [])
            lock["basis"]["dirty"] = _dirty(mrepo, files + [PL.PATCH_BASE])
            lock["basis"]["manifest_sha256"] = sha256((mrepo / lock["basis"]["file"]).read_bytes())
            pf = lock["basis"].get("patches_file")
            lock["basis"]["patches_sha256"] = sha256((mrepo / pf).read_bytes()) if pf and (mrepo / pf).is_file() else None
        return lock, lambda p: (mrepo / p["file"]).read_bytes() if (mrepo / p["file"]).is_file() else None
    for kind in ("recorded", "recorded-partial"):
        want = FIRM if kind == "recorded" else ("recorded-partial",)
        row = next((r for r in reversed(rows) if r["fw_commit"] == commit and r["basis"] in want), None)
        if row:
            return recorded_lock(row, kind), from_store
    if mrepo is not None and (mrepo / ".git").exists():
        msha = _by_date(fw, commit, mrepo)
        if msha:
            return from_git(msha, "by-date"), lambda p: PL.show(mrepo, msha, p["file"])
    return PL.none_lock(fw.name, commit, "the west manifest is in another repo and nothing pairs this commit with one of "
                                         "its commits (`embarch-atlas platform declare`)"), from_store


LOCK_FILE = "embarch/platform.lock"


def committed_lock(fw: Path, commit: str) -> dict | None:
    data = PL.show(fw, commit, LOCK_FILE)
    if data is None:
        return None
    try:
        doc = json.loads(data)
    except ValueError:
        return None
    return {"version": PL.LOCK_VERSION, "basis": {"kind": "lock", "repo": fw.name, "commit": commit, "file": LOCK_FILE,
                                                "locked_from": doc.get("locked_from")},
            "projects": doc.get("projects") or [], "problems": []}


def write_lock(ad: Path, fw: Path, topdir: Path, clones: dict[str, Path], wcfg: dict) -> tuple[Path, dict]:
    head = PL.rev_parse(fw, "HEAD")
    lock, reader = resolve(ad, fw, head, topdir, clones, wcfg, True)
    if lock["basis"]["kind"] == "none":
        raise ValueError(f"nothing says which platform HEAD pins: {lock['basis'].get('why')}")
    for p in lock["projects"]:
        for x in p["patches"]:
            data = reader(x)
            if data:
                keep_patch(ad, data)
    doc = {"version": 1, "locked_from": {k: lock["basis"].get(k) for k in ("kind", "manifest_commit", "file")},
           "lock_key": PL.lock_key(lock), "projects": lock["projects"]}
    out = fw / LOCK_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return out, doc


def row_for(target: str, commit: str, lock: dict, key: str | None, lock_key: str | None) -> dict:
    return {"fw_commit": commit, "target": target, "basis": lock["basis"]["kind"],
            "manifest_commit": lock["basis"].get("manifest_commit"), "lock": lock, "key": key, "lock_key": lock_key,
            "at": now()}
