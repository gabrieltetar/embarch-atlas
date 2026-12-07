"""Where a board's files live, per revision. The only module that knows the layout.

A board with one revision and no `revs.json` keeps today's flat `boards/<label>/`. Declaring a second revision moves
the flat files once into `boards/<label>/rev-<rev>/`, writes `revs.json`, and carries the engineer's `groups.json` and
`pin_names.json` forward into the new revision's folder, so a confirmed group whose member differs there reads
was -> now on that member.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from embarch_atlas.common import read_json, write_json

REVS = "revs.json"
DEFAULT_REV = "A"
CARRIED = ("groups.json", "pin_names.json")
REV_DIR_PREFIX = "rev-"
REWORKS = "reworks.json"
BOARD_LEVEL = (REVS, REWORKS)


class RevisionError(ValueError):
    pass


def boards_root(ad: Path) -> Path:
    return Path(ad) / "boards"


def declared_rev(ad: Path, label: str) -> str | None:
    try:
        from embarch_atlas.build import load_toml
        cfg = load_toml(Path(ad))
    except (OSError, ValueError, ImportError):
        return None
    revs = [b.get("rev") for b in cfg.get("boards") or [] if b.get("label") == label and b.get("rev")]
    return str(revs[-1]) if revs else None


def revs_doc(ad: Path, label: str) -> dict | None:
    p = boards_root(ad) / label / REVS
    return read_json(p) if p.is_file() else None


def revisions(ad: Path, label: str) -> list[str]:
    doc = revs_doc(ad, label)
    if doc:
        return [r["rev"] for r in doc.get("revs") or []]
    if (boards_root(ad) / label / "netlist.json").is_file():
        return [declared_rev(ad, label) or DEFAULT_REV]
    return []


def is_flat(ad: Path, label: str) -> bool:
    return revs_doc(ad, label) is None


def latest(ad: Path, label: str) -> str | None:
    rs = revisions(ad, label)
    return rs[-1] if rs else None


def rev_dir(ad: Path, label: str, rev: str | None = None) -> Path:
    base = boards_root(ad) / label
    if is_flat(ad, label):
        if rev is not None and rev not in revisions(ad, label) and (base / "netlist.json").is_file():
            raise RevisionError(f"board {label!r} has one revision ({revisions(ad, label)[0]}), not {rev!r}")
        return base
    rs = revisions(ad, label)
    rev = rev or rs[-1]
    if rev not in rs:
        raise RevisionError(f"board {label!r} has no revision {rev!r} (revisions: {', '.join(rs)})")
    return base / f"{REV_DIR_PREFIX}{rev}"


def file(ad: Path, label: str, name: str, rev: str | None = None) -> Path:
    return rev_dir(ad, label, rev) / name


def labels(ad: Path) -> list[str]:
    root = boards_root(ad)
    if not root.is_dir():
        return []
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        if (d / "netlist.json").is_file() or (d / REVS).is_file():
            out.append(d.name)
    return out


def sha256_of(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def add_revision(ad: Path, label: str, rev: str, source: dict, after: str | None = None,
                 title_block_rev: str | None = None, declared: dict | None = None) -> Path:
    """Declare revision `rev` of `label`: the one-time move of a flat board into `rev-<old>/`, then a folder for `rev`
    holding the previous revision's carried engineer files. Returns the new revision's folder."""
    base = boards_root(ad) / label
    if not base.is_dir():
        raise RevisionError(f"board {label!r} has no folder under boards/ (run `schematic` for its first revision)")
    if not rev or not rev[0].isalnum():
        raise RevisionError(f"revision {rev!r} must start with a letter or digit")
    doc = revs_doc(ad, label)
    if doc is None:
        old = declared_rev(ad, label) or DEFAULT_REV
        if old == rev:
            raise RevisionError(f"board {label!r} is already revision {rev!r}")
        old_dir = base / f"{REV_DIR_PREFIX}{old}"
        old_dir.mkdir()
        for p in sorted(base.iterdir()):
            if p != old_dir and p.name not in BOARD_LEVEL:
                shutil.move(str(p), str(old_dir / p.name))
        nl = old_dir / "netlist.json"
        src = (read_json(nl).get("source") or {}) if nl.is_file() else {}
        doc = {"schema": 1, "board": label, "revs": [
            {"rev": old, "source": {"file": src.get("file") or "", "sha256": src.get("sha256") or ""}, "after": None,
             "title_block_rev": None, "declared": None}]}
    revs = [r["rev"] for r in doc["revs"]]
    if rev in revs:
        raise RevisionError(f"board {label!r} already has revision {rev!r}")
    prev = after or revs[-1]
    if prev not in revs:
        raise RevisionError(f"board {label!r} has no revision {prev!r} to follow")
    new_dir = base / f"{REV_DIR_PREFIX}{rev}"
    new_dir.mkdir(parents=True, exist_ok=True)
    for name in CARRIED:
        p = base / f"{REV_DIR_PREFIX}{prev}" / name
        if p.is_file() and not (new_dir / name).exists():
            shutil.copyfile(p, new_dir / name)
    doc["revs"].append({"rev": rev, "source": {"file": source.get("file") or "", "sha256": source.get("sha256") or ""},
                        "after": prev, "title_block_rev": title_block_rev, "declared": declared})
    write_json(base / REVS, doc)
    return new_dir


def revision_record(ad: Path, label: str, rev: str | None) -> dict:
    d = rev_dir(ad, label, rev)
    return {"rev": rev or latest(ad, label), "base_sha256": sha256_of(d / "netlist.json")}
