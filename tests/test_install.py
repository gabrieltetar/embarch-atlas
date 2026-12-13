import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
STAMP = ".embarch-atlas-install"
FAKE_UV = """#!/bin/sh
if [ "$1" = venv ]; then mkdir -p "$2/bin" && : > "$2/bin/python"; fi
if [ "$1" = pip ]; then
  while [ $# -gt 0 ]; do
    if [ "$1" = -p ]; then : > "$(dirname "$2")/embarch-atlas"; fi
    shift
  done
fi
echo "$*" >> "$UV_LOG"
"""


@pytest.fixture()
def scratch(tmp_path):
    repo = tmp_path / "repo"
    (repo / "plugin").mkdir(parents=True)
    shutil.copy(REPO / "install.py", repo / "install.py")
    shutil.copytree(REPO / "plugin" / "skills", repo / "plugin" / "skills")
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(FAKE_UV)
    (bin_dir / "uv").chmod(0o755)
    env = {"HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}", "CLAUDE_CONFIG_DIR": str(home / ".claude-a"),
           "UV_LOG": str(tmp_path / "uv.log")}
    return {"repo": repo, "home": home, "login": home / ".claude-a", "env": env}


def run(s: dict, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(s["repo"] / "install.py"), *args], capture_output=True, text=True,
                          env=env or s["env"], timeout=60)


def plant_copy(dst: Path, stamped: bool) -> None:
    dst.mkdir(parents=True)
    (dst / "SKILL.md").write_text("---\nname: x\ndescription: y\n---\n")
    if stamped:
        (dst / STAMP).write_text("0" * 64 + "\n")


def test_install_writes_the_venv_and_the_shim_and_copies_no_skill(scratch):
    r = run(scratch)
    assert r.returncode == 0, r.stderr
    shim = scratch["home"] / ".local" / "bin" / "embarch-atlas"
    assert str(scratch["repo"] / ".venv" / "bin" / "embarch-atlas") in shim.read_text()
    assert not (scratch["login"] / "skills").exists() and not (scratch["home"] / ".claude").exists()
    assert "claude plugin install embarch-atlas@embarch" in r.stdout
    c = run(scratch, "--check")
    assert c.returncode == 0 and c.stdout.strip() == "current", c.stdout


def test_check_reports_an_earlier_skill_copy_in_the_login_named_by_claude_config_dir(scratch):
    assert run(scratch).returncode == 0
    plant_copy(scratch["login"] / "skills" / "atlas-use", stamped=True)
    plant_copy(scratch["home"] / ".claude" / "skills" / "atlas-build", stamped=True)
    c = run(scratch, "--check")
    assert c.returncode == 1 and "1 problem(s)" in c.stdout
    assert str(scratch["login"] / "skills" / "atlas-use") in c.stdout and "atlas-build" not in c.stdout


def test_removing_skill_copies_takes_only_the_stamped_ones(scratch):
    assert run(scratch).returncode == 0
    skills = scratch["login"] / "skills"
    plant_copy(skills / "atlas-use", stamped=True)
    plant_copy(skills / "atlas-build", stamped=False)
    plant_copy(skills / "my-own-skill", stamped=False)
    r = run(scratch, "--remove-skill-copies")
    assert r.returncode == 0
    assert not (skills / "atlas-use").exists() and (skills / "atlas-build" / "SKILL.md").is_file()
    assert (skills / "my-own-skill" / "SKILL.md").is_file()
    assert "left alone" in r.stdout and "atlas-build" in r.stdout
    assert run(scratch, "--check").returncode == 0


def test_without_claude_config_dir_the_login_is_the_default_folder(scratch):
    env = {k: v for k, v in scratch["env"].items() if k != "CLAUDE_CONFIG_DIR"}
    assert run(scratch, env=env).returncode == 0
    plant_copy(scratch["home"] / ".claude" / "skills" / "atlas-update", stamped=True)
    c = run(scratch, "--check", env=env)
    assert c.returncode == 1 and str(scratch["home"] / ".claude" / "skills" / "atlas-update") in c.stdout


def test_check_on_a_fresh_home_names_what_is_missing(scratch):
    c = run(scratch, "--check")
    assert c.returncode == 1
    assert "venv entry point missing" in c.stdout and "shim missing" in c.stdout
