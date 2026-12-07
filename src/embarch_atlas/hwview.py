"""An atlas-shaped folder for one hardware configuration, so every reader reads the effective netlist unchanged.

`boards/<label>/netlist.json` and `bom.json` are the configuration's effective files; every other entry is the atlas's
own. For the primary the engineer's files are links, so the join's writes land where they always did. For any other
configuration they are copies, so nothing it writes leaves the view.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from embarch_atlas import boardfiles, hw
from embarch_atlas.common import write_json

OWN = ("boards", "atlases", "cache")
EFFECTIVE = ("netlist.json", "bom.json")
MARK = "view.json"


def _place(src: Path, dst: Path, link: bool) -> None:
    if dst.is_symlink() or dst.exists():
        if dst.is_dir() and not dst.is_symlink():
            shutil.rmtree(dst)
        else:
            dst.unlink()
    if link or src.is_dir():
        os.symlink(src.resolve(), dst)
    else:
        shutil.copyfile(src, dst)


def make(ad: Path, eff: dict, dest: Path, primary: bool, atlases: Path | None = None) -> Path:
    ad = Path(ad).resolve()
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for p in sorted(ad.iterdir()):
        if p.name not in OWN:
            _place(p, dest / p.name, primary)
    boards = dest / "boards"
    boards.mkdir()
    real = ad / "boards"
    for p in sorted(real.iterdir()) if real.is_dir() else []:
        if p.is_file():
            _place(p, boards / p.name, primary)
    for lab, b in eff["boards"].items():
        out = boards / lab
        out.mkdir()
        rev = b.get("rev") or (b["netlist"].get("effective") or {}).get("base")
        src = boardfiles.rev_dir(ad, lab, rev if rev in boardfiles.revisions(ad, lab) else None)
        for p in sorted(src.iterdir()):
            if p.name not in EFFECTIVE and p.is_file():
                _place(p, out / p.name, primary)
        for name in (boardfiles.REWORKS,):
            if (real / lab / name).is_file() and not (out / name).exists():
                _place(real / lab / name, out / name, primary)
        if primary:
            for name in ("groups.json", "roles.json", "net_aliases.json", "pin_names.json", "placement.json"):
                if not (out / name).exists():
                    os.symlink((src / name).resolve(), out / name)
        if "effective" in b["netlist"]:
            write_json(out / "netlist.json", b["netlist"])
            write_json(out / "bom.json", b["bom"])
        else:
            for name in EFFECTIVE:
                if (src / name).is_file():
                    shutil.copyfile(src / name, out / name)
    if atlases is not None:
        os.symlink(atlases.resolve(), dest / "atlases")
    write_json(dest / MARK, {"atlas_dir": str(ad), "expr": eff["expr"], "key": eff["key"], "primary": primary})
    return dest


def primary_dir(ad: Path) -> Path:
    return Path(ad) / hw.CACHE / "view" / "primary"


def config_dir(ad: Path, key: str) -> Path:
    return Path(ad) / hw.CACHE / "view" / key[:12]


def sync_back(view: Path, ad: Path) -> list[str]:
    """Copy into the atlas every file the join created in the primary's view that is not one of the view's own."""
    ad = Path(ad).resolve()
    out = []
    for root, _dirs, files in os.walk(view, followlinks=False):
        for name in sorted(files):
            p = Path(root) / name
            if p.is_symlink():
                continue
            rel = p.relative_to(view)
            if rel.name == MARK and len(rel.parts) == 1:
                continue
            if rel.parts[0] == "boards" and len(rel.parts) == 3:
                if rel.name in EFFECTIVE:
                    continue
                target = boardfiles.rev_dir(ad, rel.parts[1]) / rel.name
            else:
                target = ad / rel
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, target)
                out.append(str(target.relative_to(ad)))
    return sorted(out)
