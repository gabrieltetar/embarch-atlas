#!/usr/bin/env python3
"""Install embarch-atlas for this user: the venv, the `embarch-atlas` command, and the Claude Code plugin with the skills and the hooks.

The plugin is copied to ~/.local/share/embarch-atlas, a marketplace of one, and installed from there with `claude plugin`: what a
session loads changes when someone installs, never because this checkout moved. The skill copies atlas 0.x left are removed. The
MCP server needs no step here: a project's `.mcp.json` starts `embarch-atlas mcp` (`embarch-atlas init <fw>` writes it).

The plugin goes to one Claude login: the folder CLAUDE_CONFIG_DIR names, else ~/.claude. Run it once for each login.

Usage:
  ./install.py                  install or refresh
  ./install.py --check          report drift; exit 1 if anything is stale, missing or left over
  ./install.py --remove-plugin  take the skills and hooks out of the login: the first step back to atlas 0.x, whose own
                                install.py knows nothing of them
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
PLUGIN_SRC = REPO / "plugin"
SHARE = Path.home() / ".local" / "share" / "embarch-atlas"
SHIM = Path.home() / ".local" / "bin" / "embarch-atlas"
VENV_BIN = REPO / ".venv" / "bin"
STAMP = ".embarch-atlas-install"        # atlas 0.x left it in each skill it copied, with the copy's hash
NAME = "embarch-atlas"
MARKET = "embarch-atlas-local"
PLUGIN = f"{NAME}@{MARKET}"

SHIM_TEXT = f"""#!/usr/bin/env bash
# Installed by {REPO}/install.py -- re-run it rather than editing this file.
exec "{VENV_BIN / 'embarch-atlas'}" "$@"
"""
MARKET_TEXT = json.dumps({"name": MARKET, "owner": {"name": "Gabriel Tetar"},
                          "plugins": [{"name": NAME, "source": "./plugin", "description": "EmbArch's hardware atlas, as this machine installed it."}]},
                         indent=2) + "\n"


def tree_hash(root: Path) -> str:
    """As atlas 0.x computed the stamp of a skill copy."""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != STAMP and "__pycache__" not in p.parts:
            h.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def old_copies() -> list[Path]:
    """The skills atlas 0.x copied: it always wrote to ~/.claude, whatever the login."""
    logins = {Path.home() / ".claude", Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")}
    return sorted(p.parent for login in logins for p in (login / "skills").glob(f"atlas-*/{STAMP}"))


def edited(copy: Path) -> bool:
    return (copy / STAMP).read_text().strip() != tree_hash(copy)


def claude(*args: str) -> str:
    """The output of a `claude plugin` command; RuntimeError with its last line when it fails or there is no `claude`."""
    try:
        r = subprocess.run(["claude", "plugin", *args], capture_output=True, text=True, timeout=180)
    except FileNotFoundError:
        raise RuntimeError("no `claude` on PATH, so no skills and no hooks: install Claude Code and run this again") from None
    if r.returncode:
        said = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(f"claude plugin {' '.join(args)}: {said[-1] if said else r.returncode}")
    return r.stdout


def installed() -> list[dict]:
    return [p for p in json.loads(claude("list", "--json")) if p["id"].partition("@")[0] == NAME]


def loaded_from(plugin: dict) -> Path:
    """The folder a session reads the plugin from: the marketplace's own, or a copy in the login's cache."""
    return Path(plugin.get("readFromFolder") or plugin.get("installPath") or "")


def plugin_problems() -> list[str]:
    try:
        rows = installed()
    except (RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        return [f"plugin not checked: {e}"]
    if not rows:
        return ["plugin not installed: no skills and no hooks"]
    out = []
    if len(rows) > 1:
        out.append(f"plugin installed twice, so each hook runs twice: {', '.join(p['id'] for p in rows)} (claude plugin uninstall one)")
    for p in rows:
        if not p.get("enabled", True):
            out.append(f"plugin disabled: {p['id']}")
        elif not loaded_from(p).is_dir() or tree_hash(loaded_from(p)) != tree_hash(PLUGIN_SRC):
            out.append(f"plugin stale (its source changed since install, or the copy was edited): {p['id']}")
    return out


def check() -> list[str]:
    problems = []
    if not (VENV_BIN / "embarch-atlas").exists():
        problems.append(f"venv entry point missing: {VENV_BIN / 'embarch-atlas'}")
    if not SHIM.exists() or SHIM.read_text() != SHIM_TEXT:
        problems.append(f"shim missing or edited: {SHIM}")
    problems += plugin_problems()
    problems += [f"skill copy of atlas 0.x left{', edited by hand' if edited(p) else ''}: {p}" for p in old_copies()]
    return problems


def install_plugin() -> None:
    rows = installed()
    others = [p["id"] for p in rows if p["id"] != PLUGIN]
    if others:
        print(f"plugin: {', '.join(others)} is installed already and left as it is")
        return
    if rows:
        claude("uninstall", PLUGIN)
    if SHARE.exists():
        shutil.rmtree(SHARE)
    shutil.copytree(PLUGIN_SRC, SHARE / "plugin", ignore=shutil.ignore_patterns("__pycache__"))
    (SHARE / ".claude-plugin").mkdir()
    (SHARE / ".claude-plugin" / "marketplace.json").write_text(MARKET_TEXT)
    claude("marketplace", "add", str(SHARE))
    claude("install", PLUGIN)
    print(f"installed {PLUGIN}: the skills and the hooks")


def install() -> int:
    if not (VENV_BIN / "python").exists():
        subprocess.run(["uv", "venv", str(REPO / ".venv")], check=True)
    subprocess.run(["uv", "pip", "install", "-q", "-p", str(VENV_BIN / "python"), "-e", f"{REPO}[tokens,mcp,emulate]"],
                   check=True)
    SHIM.parent.mkdir(parents=True, exist_ok=True)
    SHIM.write_text(SHIM_TEXT)
    SHIM.chmod(0o755)
    print(f"installed {SHIM}")
    try:
        install_plugin()
    except RuntimeError as e:
        print(f"plugin not installed: {e}", file=sys.stderr)
        return 1
    for copy in old_copies():           # only now: a failed plugin install leaves the old skills in place
        if edited(copy):
            print(f"left in place: {copy}, atlas 0.x's skill edited by hand; delete it yourself")
            continue
        shutil.rmtree(copy)
        print(f"removed {copy}, atlas 0.x's copy of the skill")
    return 0


def remove_plugin() -> int:
    try:
        ids = [p["id"] for p in installed()]
        for i in ids:
            claude("uninstall", i)
            print(f"removed {i}")
        if any(m.get("name") == MARKET for m in json.loads(claude("marketplace", "list", "--json"))):
            claude("marketplace", "remove", MARKET)
    except RuntimeError as e:
        print(f"plugin not removed: {e}", file=sys.stderr)
        return 1
    if SHARE.exists():
        shutil.rmtree(SHARE)
    print("no skills and no hooks of atlas 1.0 are left in this login")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--remove-plugin", action="store_true")
    args = ap.parse_args()
    if args.check:
        problems = check()
        for p in problems:
            print(p)
        print("current" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    return remove_plugin() if args.remove_plugin else install()


if __name__ == "__main__":
    sys.exit(main())
