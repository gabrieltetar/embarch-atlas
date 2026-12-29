"""`embarch-atlas <verb>`: the deterministic half of every atlas skill.

Each module that owns verbs exposes `register(subparsers)`; this file only lists
them, so modules can be written in parallel without touching each other.
"""
from __future__ import annotations

import argparse
import importlib
import sys

from .unbuilt import NotBuilt

# Module name -> registers its own verbs. Order is the order in `--help`.
MODULES = [
    "project",
    "inventory",
    "smartpdf",
    "cad",
    "boarddiff",
    "pinnames",
    "interfaces",
    "missing",
    "pdftext",
    "pdfpages",
    "fetchtext",
    "strain",
    "check",
    "render",
    "regparse",
    "freeze",
    "standard",
    "columns",
    "svd",
    "vote",
    "rm",
    "build",
    "platformcli",
    "join",
    "claims",
    "load",
    "states",
    "relay",
    "steer",
    "gaps",
    "bounds",
    "cases",
    "graph",
    "flight",
    "card",
    "placement",
    "activity",
    "codecheck",
    "secondlook",
    "diff",
    "update",
    "bump",
    "live",
    "mapcli",
    "storycli",
    "query",
    "rules",
    "hwissues",
    "drc",
    "waivers",
    "rework",
    "configs",
    "refs",
    "mcp_server",
    "serve",
]


# Hook verbs skip the parser: a hook runs on every call, and only its own module is loaded.
HOOK_VERBS = {"hand-read-hook": "steer", "label-hook": "labelhook"}


def main(argv: list[str] | None = None) -> int:
    try:
        return run(argv)
    except NotBuilt as e:
        print(e, file=sys.stderr)
        return 1


def run(argv: list[str] | None = None) -> int:
    args_in = sys.argv[1:] if argv is None else list(argv)
    if args_in and args_in[0] in HOOK_VERBS:
        return importlib.import_module(f"embarch_atlas.{HOOK_VERBS[args_in[0]]}").main(args_in[1:])
    parser = argparse.ArgumentParser(prog="embarch-atlas", description=__doc__.splitlines()[0])
    parser.add_argument("--atlas-dir", help="the project's atlas dir (default: <git toplevel>/embarch/atlas)")
    sub = parser.add_subparsers(dest="verb", required=True)
    groups: dict[str, argparse._SubParsersAction] = {}
    for name in MODULES:
        try:
            mod = importlib.import_module(f"embarch_atlas.{name}")
        except ModuleNotFoundError as e:
            if e.name == f"embarch_atlas.{name}":
                continue  # not written yet
            raise
        mod.register(sub, groups)
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
