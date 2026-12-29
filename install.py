#!/usr/bin/env python3
"""Install the embarch-atlas command for this user: the repo's venv and the CLI shim.

The skills and hooks are not copied anywhere: they ship in the embarch-atlas plugin
(`plugin/`), installed per Claude login with `claude plugin install embarch-atlas@embarch`,
which `embarch setup` runs.

Usage:
  ./install.py                        install or refresh the venv and the shim
  ./install.py --check                report drift; exit 1 if anything is stale, missing or left over
  ./install.py --remove-skill-copies  delete the skill copies an earlier install.py left in the login's skills folder
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
SKILLS_SRC = REPO / "plugin" / "skills"
SHIM = Path.home() / ".local" / "bin" / "embarch-atlas"
VENV_BIN = REPO / ".venv" / "bin"
STAMP = ".embarch-atlas-install"
PLUGIN_INSTALL = "claude plugin install embarch-atlas@embarch"

SHIM_TEXT = f"""#!/usr/bin/env bash
# Installed by {REPO}/install.py -- re-run it rather than editing this file.
exec "{VENV_BIN / 'embarch-atlas'}" "$@"
"""


def login_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def skill_names() -> list[str]:
    return sorted(p.name for p in SKILLS_SRC.iterdir() if (p / "SKILL.md").is_file())


def skill_copies() -> list[Path]:
    base = login_dir() / "skills"
    return [base / n for n in skill_names() if (base / n / STAMP).is_file()]


def check() -> list[str]:
    problems = []
    if not (VENV_BIN / "embarch-atlas").exists():
        problems.append(f"venv entry point missing: {VENV_BIN / 'embarch-atlas'}")
    if not SHIM.exists() or SHIM.read_text() != SHIM_TEXT:
        problems.append(f"shim missing or edited: {SHIM}")
    for dst in skill_copies():
        problems.append(f"skill copy left by an earlier install, the plugin carries it now: {dst} "
                        f"(./install.py --remove-skill-copies once `{PLUGIN_INSTALL}` has run in this login)")
    return problems


def install() -> None:
    if not (VENV_BIN / "python").exists():
        subprocess.run(["uv", "venv", str(REPO / ".venv")], check=True)
    subprocess.run(["uv", "pip", "install", "-q", "-p", str(VENV_BIN / "python"), "-e", f"{REPO}[tokens,mcp,emulate]"],
                   check=True)
    SHIM.parent.mkdir(parents=True, exist_ok=True)
    SHIM.write_text(SHIM_TEXT)
    SHIM.chmod(0o755)
    print(f"installed {SHIM}")
    print(f"skills and hooks: the embarch-atlas plugin, `{PLUGIN_INSTALL}` in each Claude login")
    for dst in skill_copies():
        print(f"left in place: {dst}, an earlier install's skill copy (./install.py --remove-skill-copies)")


def remove_skill_copies() -> None:
    for dst in skill_copies():
        shutil.rmtree(dst)
        print(f"removed {dst}")
    base = login_dir() / "skills"
    for n in skill_names():
        if (base / n).exists() and not (base / n / STAMP).is_file():
            print(f"left alone: {base / n}, not installed by this script")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--remove-skill-copies", action="store_true")
    args = ap.parse_args()
    if args.check:
        problems = check()
        for p in problems:
            print(p)
        print("current" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    if args.remove_skill_copies:
        remove_skill_copies()
        return 0
    install()
    return 0


if __name__ == "__main__":
    sys.exit(main())
