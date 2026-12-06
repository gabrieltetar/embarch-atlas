#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import golden


def cmd_golden(a) -> int:
    try:
        gs = golden.load(Path(a.file))
    except golden.GoldenError as e:
        for p in e.problems:
            print(p, file=sys.stderr)
        print(f"{len(e.problems)} problem(s); the set is refused", file=sys.stderr)
        return 1
    print(golden.summary(gs), end="")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="The agent eval: hardware questions put to headless LLM agents, per arm and model.")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("golden", help="validate a golden set and print its counts and sha256")
    g.add_argument("file")
    g.set_defaults(func=cmd_golden)
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
