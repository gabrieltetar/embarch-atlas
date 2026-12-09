from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Callable

TABLE = Path(__file__).resolve().parent / "data" / "decode.toml"


def load(path: Path = TABLE) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def version_tuple(v: str | None) -> tuple[int, ...] | None:
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", v or "")
    return tuple(int(x) for x in m.groups(default="0")) if m else None


def in_range(version: str | None, spec: str) -> bool:
    v = version_tuple(version)
    if v is None:
        return False
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        m = re.match(r"(>=|<=|>|<|==)\s*(\S+)", part)
        if not m:
            return False
        w = version_tuple(m.group(2)) or ()
        ok = {">=": v >= w, "<=": v <= w, ">": v > w, "<": v < w, "==": v == w}[m.group(1)]
        if not ok:
            return False
    return True


def pick(kind: str, version: str | None, fork: str | None, probes: dict[str, Callable[[dict], bool]],
         table: dict | None = None) -> dict:
    rows = [r for r in (table or load()).get(kind) or [] if not r.get("fork") or r.get("fork") == fork]
    by_version = [r for r in rows if in_range(version, r.get("zephyr") or "")]
    for r in by_version + [r for r in rows if r not in by_version]:
        probe = probes.get(r.get("probe") or "")
        if probe is not None and probe(r):
            how = "its version range and its probe" if r in by_version else "its probe (the version range names another row)"
            return {"table": kind, "row": r["id"], "proven": True, "why": f"picked by {how}", "layout": r}
    fallback = (by_version or rows or [None])[0]
    if fallback is None:
        return {"table": kind, "row": None, "proven": False, "why": f"no {kind} row in the decode table", "layout": {}}
    return {"table": kind, "row": fallback["id"], "proven": False, "layout": fallback,
            "why": f"no row's probe passed; {fallback['id']} is the row for Zephyr {version or 'of unknown version'}"}
