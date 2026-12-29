"""`names`: every name `about` answers, a row a fact, so that a chat can tell what in a text the atlas knows without asking it."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import render
from .lookups import resolve
from .view import Index, names_of

def rows(ix: Index) -> list[list]:
    """`[address, [names], cite]`. A name is listed at a fact only where `about` finds that fact by it: a register's name may read as a
    pad's, and a short one as an address."""
    found: dict[str, set[str]] = {}

    def finds(name: str, address: str) -> bool:
        if name not in found:
            found[name] = {f["a"] for f in resolve(ix, name)}
        return address in found[name]

    out = []
    for a, facts in sorted(ix.state.by_address.items()):
        names = sorted({n for f in facts for n in names_of(f) if n != a and finds(n, a)})
        cites = next((c for f in facts if (c := render.cites_shown(f))), [])
        out.append([a, names, render.cite_text(cites[0]) if cites else None])
    return out


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="one JSON array, a row a line: [address, [names], cite]")
    p.add_argument("--stores", type=Path, help="a folder of fact stores (default: the project's)")
    p.add_argument("--repo", type=Path, default=Path("."), help="the working tree whose state picks the store (default: the current one)")


def run(a: argparse.Namespace) -> int:
    from ..common import atlas_dir
    from . import cache, server, stores
    repo = Path((stores.git(a.repo, "rev-parse", "--show-toplevel") or str(a.repo)).strip())
    folder = a.stores or atlas_dir(a.atlas_dir, repo) / "states"
    s = server.Server(folder, repo, miss_log=None, held=os.environ.get(cache.ENV) or cache.beside(folder))
    _, ix = s.view()
    if ix is None:
        print(f"names: {s.unusable()}", file=sys.stderr)
        return 1
    held = rows(ix)
    if a.json:
        print("[" + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in held) + "]")
    else:
        print("\n".join(" | ".join([x, ", ".join(names), cite or "-"]) for x, names, cite in held))
    return 0
