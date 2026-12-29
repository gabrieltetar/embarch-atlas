"""install.py with stand-ins for `uv` and `claude`: the venv and command, the plugin, what atlas 0.x left, and the way back."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
STAMP = ".embarch-atlas-install"
PLUGIN = "embarch-atlas@embarch-atlas-local"
FAKE_UV = """#!/bin/sh
if [ "$1" = venv ]; then mkdir -p "$2/bin" && : > "$2/bin/python"; fi
if [ "$1" = pip ]; then
  while [ $# -gt 0 ]; do
    if [ "$1" = -p ]; then : > "$(dirname "$2")/embarch-atlas"; fi
    shift
  done
fi
"""
# `claude plugin` as measured on Claude Code 2.1.358: a plugin of a folder marketplace is read from that folder.
FAKE_CLAUDE = """#!{python}
import json, os, sys
from pathlib import Path
login = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
at = login / "fake.json"
s = json.loads(at.read_text()) if at.is_file() else {{"markets": {{}}, "plugins": []}}
a = sys.argv[2:]
if a[0] == "list":
    print(json.dumps([{{"id": i, "enabled": True, "readFromFolder": s["markets"].get(i.split("@")[1], "/gone") + "/plugin"}} for i in s["plugins"]]))
elif a[:2] == ["marketplace", "list"]:
    print(json.dumps([{{"name": n}} for n in s["markets"]]))
elif a[:2] == ["marketplace", "add"]:
    s["markets"][json.loads((Path(a[2]) / ".claude-plugin" / "marketplace.json").read_text())["name"]] = a[2]
elif a[:2] == ["marketplace", "remove"]:
    del s["markets"][a[2]]
elif a[0] == "install" and a[1].split("@")[1] in s["markets"]:
    s["plugins"].append(a[1])
elif a[0] == "uninstall" and a[1] in s["plugins"]:
    s["plugins"].remove(a[1])
else:
    sys.exit("no such plugin")
login.mkdir(parents=True, exist_ok=True)
at.write_text(json.dumps(s))
"""


@pytest.fixture()
def scratch(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copy(REPO / "install.py", repo / "install.py")
    shutil.copytree(REPO / "plugin", repo / "plugin")
    home, bin_dir = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    bin_dir.mkdir()
    for name, text in (("uv", FAKE_UV), ("claude", FAKE_CLAUDE.format(python=sys.executable))):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin", "CLAUDE_CONFIG_DIR": str(home / ".claude-a")}
    return {"repo": repo, "home": home, "login": home / ".claude-a", "env": env, "bin": bin_dir,
            "share": home / ".local" / "share" / "embarch-atlas"}


def run(s: dict, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(s["repo"] / "install.py"), *args], capture_output=True, text=True,
                          env=env or s["env"], timeout=60)


def plugins(login: Path) -> list[str]:
    return json.loads((login / "fake.json").read_text())["plugins"]


def old_copy(s: dict, login: Path, name: str, hand_edited: bool = False) -> Path:
    """A skill as atlas 0.x's install.py copied it, with its stamp."""
    dst = login / "skills" / name
    dst.mkdir(parents=True)
    (dst / "SKILL.md").write_text("---\nname: x\ndescription: y\n---\n")
    code = f"import install; from pathlib import Path; print(install.tree_hash(Path({str(dst)!r})))"
    stamp = subprocess.run([sys.executable, "-c", code], cwd=s["repo"], capture_output=True, text=True, check=True, env=s["env"]).stdout
    (dst / STAMP).write_text(stamp)
    if hand_edited:
        (dst / "SKILL.md").write_text("mine\n")
    return dst


def test_install_sets_up_the_venv_the_command_and_the_plugin(scratch):
    r = run(scratch)
    assert r.returncode == 0, r.stderr
    shim = scratch["home"] / ".local" / "bin" / "embarch-atlas"
    assert str(scratch["repo"] / ".venv" / "bin" / "embarch-atlas") in shim.read_text() and os.access(shim, os.X_OK)
    assert plugins(scratch["login"]) == [PLUGIN]
    assert (scratch["share"] / "plugin" / "hooks" / "hooks.json").is_file()
    assert not (scratch["home"] / ".claude").exists() and not (scratch["login"] / "skills").exists()
    c = run(scratch, "--check")
    assert c.returncode == 0 and c.stdout.strip() == "current", c.stdout


def test_a_changed_source_is_drift_until_the_next_install(scratch):
    run(scratch)
    skill = scratch["repo"] / "plugin" / "skills" / "atlas-use" / "SKILL.md"
    skill.write_text(skill.read_text() + "more\n")
    c = run(scratch, "--check")
    assert c.returncode == 1 and "plugin stale" in c.stdout
    assert run(scratch).returncode == 0
    assert run(scratch, "--check").returncode == 0 and plugins(scratch["login"]) == [PLUGIN]
    (scratch["share"] / "plugin" / "hooks" / "hooks.json").write_text("{}")
    assert "plugin stale" in run(scratch, "--check").stdout


def test_installing_over_atlas_0x_takes_its_skill_copies_out_and_leaves_an_edited_one(scratch):
    mine = scratch["home"] / ".claude"          # where 0.x writes, whatever the login
    gone = [old_copy(scratch, mine, "atlas-use"), old_copy(scratch, scratch["login"], "atlas-build")]
    kept = old_copy(scratch, mine, "atlas-update", hand_edited=True)
    other = mine / "skills" / "atlas-of-mine"
    other.mkdir()
    r = run(scratch)
    assert r.returncode == 0 and not any(p.exists() for p in gone)
    assert (kept / "SKILL.md").read_text() == "mine\n" and other.is_dir()
    c = run(scratch, "--check")
    assert c.returncode == 1 and "1 problem(s)" in c.stdout and f"edited by hand: {kept}" in c.stdout


def test_a_failed_plugin_install_leaves_the_old_skills(scratch):
    (scratch["bin"] / "claude").unlink()
    kept = old_copy(scratch, scratch["login"], "atlas-use")
    r = run(scratch)
    assert r.returncode == 1 and "no `claude` on PATH" in r.stderr
    assert kept.is_dir() and "plugin not checked" in run(scratch, "--check").stdout


def test_a_plugin_from_another_marketplace_is_not_doubled(scratch):
    scratch["login"].mkdir()
    elsewhere = scratch["home"] / "suite"
    shutil.copytree(scratch["repo"] / "plugin", elsewhere / "plugin")
    (scratch["login"] / "fake.json").write_text(json.dumps({"markets": {"embarch": str(elsewhere)}, "plugins": ["embarch-atlas@embarch"]}))
    r = run(scratch)
    assert r.returncode == 0 and "left as it is" in r.stdout and plugins(scratch["login"]) == ["embarch-atlas@embarch"]
    assert run(scratch, "--check").returncode == 0


def test_the_way_back_takes_the_skills_and_hooks_out_and_1_0_installs_again(scratch):
    run(scratch)
    r = run(scratch, "--remove-plugin")
    assert r.returncode == 0, r.stderr
    left = json.loads((scratch["login"] / "fake.json").read_text())
    assert left == {"markets": {}, "plugins": []} and not scratch["share"].exists()
    assert run(scratch, "--remove-plugin").returncode == 0          # a second time finds nothing
    assert "plugin not installed" in run(scratch, "--check").stdout
    assert run(scratch).returncode == 0 and run(scratch, "--check").returncode == 0


def test_without_claude_config_dir_the_login_is_the_default_folder(scratch):
    env = {k: v for k, v in scratch["env"].items() if k != "CLAUDE_CONFIG_DIR"}
    assert run(scratch, env=env).returncode == 0
    assert plugins(scratch["home"] / ".claude") == [PLUGIN]


def test_check_on_a_fresh_home_names_what_is_missing(scratch):
    c = run(scratch, "--check")
    assert c.returncode == 1
    assert "venv entry point missing" in c.stdout and "shim missing" in c.stdout and "plugin not installed" in c.stdout
