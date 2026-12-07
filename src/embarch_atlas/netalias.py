from __future__ import annotations

import re
from pathlib import Path

from .common import read_json, write_json

SCHEMA = 1
AUTO_NET = re.compile(r"^(Net[A-Za-z]*\d+_\d+|Net-\(.+\)|N\$?\d+|unconnected-\(.+\))$")
FILE = "net_aliases.json"


def path(ad: Path, board: str) -> Path:
    from embarch_atlas import boardfiles
    return boardfiles.file(ad, board, FILE)


def empty() -> dict:
    return {"schema": SCHEMA, "auto": {}, "aliases": {}}


def load(ad: Path, board: str) -> dict:
    p = path(ad, board)
    if not p.is_file():
        return empty()
    try:
        doc = read_json(p)
    except (OSError, ValueError):
        return empty()
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return empty()
    doc.setdefault("auto", {})
    doc.setdefault("aliases", {})
    return doc


def save(ad: Path, board: str, doc: dict) -> Path:
    doc["auto"] = {k: doc["auto"][k] for k in sorted(doc["auto"])}
    doc["aliases"] = {k: sorted(set(v)) for k, v in sorted(doc["aliases"].items()) if v}
    write_json(path(ad, board), doc)
    return path(ad, board)


def update(doc: dict, net_pins: dict[str, list[tuple[str, str]]]) -> list[tuple[str, str]]:
    now = {net: sorted(f"{r}-{n}" for r, n in pins) for net, pins in net_pins.items() if pins}
    renamed = []
    for old, pins in sorted(doc["auto"].items()):
        if old in now:
            continue
        mine = set(pins)
        best, share = None, 0
        for net, cur in now.items():
            k = len(mine & set(cur))
            if k > share or (k == share and best is not None and net < best):
                best, share = net, k
        if best and share * 2 > len(mine):
            doc["aliases"].setdefault(best, [])
            doc["aliases"][best] += [old] + doc["aliases"].pop(old, [])
            renamed.append((old, best))
    for net in list(doc["aliases"]):
        if net not in now:
            doc["aliases"].pop(net)
    doc["auto"] = {net: pins for net, pins in now.items() if AUTO_NET.match(net)}
    return renamed


def resolve(doc: dict, name: str, nets: set[str] | None = None) -> str | None:
    if nets is not None and name in nets:
        return name
    for net, olds in doc.get("aliases", {}).items():
        if name in olds:
            return net
    return name if nets is None else None
