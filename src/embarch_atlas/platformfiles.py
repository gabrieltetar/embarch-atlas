from __future__ import annotations

import collections
import hashlib
from pathlib import Path

from . import usedfiles as UF
from .platformlock import git_read
from .treehash import blob_id

DT_PACKAGE = "scripts/dts/python-devicetree/src/devicetree"
DT_SRC = Path("scripts") / "dts" / "python-devicetree" / "src"


class NotAvailable(LookupError):
    pass


def restore_command(atlas: Path) -> str:
    return f"embarch-atlas platform restore {atlas.name}"


def _project_roots(stamp: dict) -> dict[str, str]:
    b = stamp.get("build") or {}
    plat = stamp.get("platform") or {}
    roots: dict[str, str] = {}
    zname = (plat.get("zephyr") or {}).get("project")
    if zname and b.get("zephyr_base"):
        roots[zname] = b["zephyr_base"]
    by_root = {x.get("root"): x["name"] for x in plat.get("projects") or []}
    for m in b.get("zephyr_modules") or []:
        name = by_root.get(Path(m).name)
        if name and name not in roots:
            roots[name] = m
    top = b.get("west_topdir")
    for x in plat.get("projects") or []:
        if top:
            roots.setdefault(x["name"], str(Path(top) / x["path"]))
    return roots


def object_sources(stamp: dict, store: Path | None, project: str) -> list[Path]:
    out = []
    plat = stamp.get("platform") or {}
    top = (stamp.get("build") or {}).get("west_topdir")
    row = next((x for x in plat.get("projects") or [] if x["name"] == project), None)
    if top and row and (Path(top) / row["path"] / ".git").exists():
        out.append(Path(top) / row["path"])
    if store is not None and (store / "objects" / f"{project}.git" / "HEAD").is_file():
        out.append(store / "objects" / f"{project}.git")
    return out


def blob(sources: list[Path], oid: str) -> bytes | None:
    for repo in sources:
        rc, out = git_read(repo, "cat-file", "blob", oid)
        if rc == 0:
            return out
    return None


class Resolver:
    def __init__(self, atlas: Path, stamp: dict, store: Path | None):
        self.atlas, self.stamp, self.store = atlas, stamp, store
        self.blobs = {(r["project"], r["path"]): r["blob"] for r in UF.read(atlas / UF.FILE) if r.get("blob")}
        self.roots = UF.Roots([(p, n) for n, p in _project_roots(stamp).items()])
        self.sources: dict[str, list[Path]] = {}
        self.served: dict[str, set[str]] = collections.defaultdict(set)
        self.restore = restore_command(atlas)

    def read(self, path: str) -> bytes | None:
        owner, rel = self.roots.classify(path)
        want = self.blobs.get((owner, rel)) if owner else None
        if want is None:
            return Path(path).read_bytes()
        try:
            data = Path(path).read_bytes()
        except OSError:
            data = None
        if data is not None and blob_id(data) == want:
            self.served["as built"].add(f"{owner}:{rel}")
            return data
        if owner not in self.sources:
            self.sources[owner] = object_sources(self.stamp, self.store, owner)
        got = blob(self.sources[owner], want)
        if got is not None:
            self.served["from git objects"].add(f"{owner}:{rel}")
            return got
        self.served["not available"].add(f"{owner}:{rel}")
        return None

    def note(self) -> str:
        parts = []
        objs, gone = self.served["from git objects"], sorted(self.served["not available"])
        if objs:
            parts.append(f"{len(objs)} platform files read from git objects, the workspace's copy having moved on "
                         "since the build")
        if gone:
            parts.append(f"{len(gone)} platform files not available ({', '.join(gone[:3])}"
                         f"{', …' if len(gone) > 3 else ''}): {restore_command(self.atlas)}")
        return "; ".join(parts)


def resolver_for(ad: Path, atlas: Path, stamp: dict) -> Resolver | None:
    if not stamp.get("platform") or not (atlas / UF.FILE).is_file():
        return None
    from .build import load_toml
    from .modstore import product_store
    b = stamp.get("build") or {}
    fw = b.get("fw")
    store = product_store(Path(fw), ((load_toml(ad).get("platform") or {}).get("cache"))) if fw else None
    return Resolver(atlas, stamp, store)


def devicetree_base(ad: Path, atlas: Path, stamp: dict, zb: Path) -> Path:
    plat = stamp.get("platform") or {}
    z = (plat.get("zephyr") or {}).get("project")
    row = next((x for x in plat.get("projects") or [] if x["name"] == z), None)
    if not row or not (row.get("pinned") or {}).get("sha"):
        return zb
    from .build import load_toml
    from .modstore import product_store
    fw = (stamp.get("build") or {}).get("fw")
    store = product_store(Path(fw), (load_toml(ad).get("platform") or {}).get("cache")) if fw else None
    sources = object_sources(stamp, store, z)
    sha = row["pinned"]["sha"]
    listing = None
    for repo in sources:
        rc, out = git_read(repo, "ls-tree", "-r", "-z", sha, "--", DT_PACKAGE)
        if rc == 0 and out:
            listing = [rec.split(b"\t", 1) for rec in out.split(b"\0") if rec]
            break
    if not listing:
        raise NotAvailable(f"the devicetree package of the Zephyr {atlas.name} was built with cannot be checked: no clone "
                           f"or cache holds {sha[:12]}: {restore_command(atlas)}")
    files = [(meta.decode().split()[2], path.decode()) for meta, path in listing]
    if all((zb / p).is_file() and blob_id((zb / p).read_bytes()) == oid for oid, p in files):
        return zb
    key = hashlib.sha256("".join(oid for oid, _ in sorted(files, key=lambda x: x[1])).encode()).hexdigest()[:12]
    base = ad / "cache" / "dtpkg" / key
    if not all((base / p).is_file() for _, p in files):
        for oid, p in files:
            data = blob(sources, oid)
            if data is None:
                raise NotAvailable(f"the devicetree package of the Zephyr {atlas.name} was built with is not available "
                                   f"({p}): {restore_command(atlas)}")
            (base / p).parent.mkdir(parents=True, exist_ok=True)
            (base / p).write_bytes(data)
    return base
