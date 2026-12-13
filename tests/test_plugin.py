import json
import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "plugin"
HOME_PATH = re.compile(r"/home/|\$HOME|\$\{HOME\}|~/|/mnt/|[A-Za-z]:\\\\Users")


def manifest() -> dict:
    return json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())


def frontmatter(path: Path) -> dict:
    head = path.read_text().split("---", 2)[1]
    out = {}
    for line in head.strip().splitlines():
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip()
    return out


def test_the_manifest_names_the_plugin_and_moves_with_the_package_version():
    m = manifest()
    version = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["version"]
    assert m["name"] == "embarch-atlas" and m["version"] == version
    assert m["description"] and m["license"] == "MIT"


def test_every_skill_folder_holds_a_skill_named_for_it():
    skills = sorted(p for p in (PLUGIN / "skills").iterdir() if p.is_dir())
    assert [p.name for p in skills] == ["atlas-build", "atlas-translate-docs", "atlas-update", "atlas-use"]
    for s in skills:
        front = frontmatter(s / "SKILL.md")
        assert front["name"] == s.name and front["description"], s.name
        assert "disable-model-invocation" not in front, s.name


def test_every_rule_has_cases_on_both_sides():
    rules = sorted((PLUGIN / "rules").glob("*.md"))
    assert rules
    for r in rules:
        cases = json.loads((PLUGIN / "rules-tests" / f"{r.stem}-cases.json").read_text())
        assert {c["expect"] for c in cases} == {"block", "allow"}, r.name
        assert frontmatter(r)["name"] == r.stem


def test_every_hook_command_is_found_on_path_and_has_a_timeout():
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    commands = [h for entries in hooks.values() for e in entries for h in e["hooks"]]
    assert commands
    for h in commands:
        assert h["type"] == "command" and h["timeout"] > 0
        assert not h["command"].startswith(("/", ".")), h["command"]


def test_nothing_the_plugin_ships_names_a_home_folder():
    for p in sorted(PLUGIN.rglob("*")):
        if p.is_file() and "rules-tests" not in p.parts:
            assert not HOME_PATH.search(p.read_text()), p.relative_to(REPO)
