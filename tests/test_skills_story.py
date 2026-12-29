from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from embarch_atlas import cli, mapcli

import pl1_fw
import pl1_variants
from test_confirmation import run
from test_story import answer_file

SKILLS = Path(__file__).resolve().parents[1] / "plugin" / "skills"


def test_the_skills_carry_the_story_step_and_the_relay_rule():
    build = (SKILLS / "atlas-build" / "SKILL.md").read_text()
    story = (SKILLS / "atlas-build" / "reference" / "map-and-story.md").read_text()
    update = (SKILLS / "atlas-update" / "SKILL.md").read_text()
    assert "reference/map-and-story.md" in build and "never answer one for them" in build
    for verb in ("story worklist", "story ingest", "story ask", "story answer", "story confirm"):
        assert verb in story, verb
    assert "You relay a question; you never answer one" in story
    assert "never answer a story question" in update


def test_the_working_skills_stay_short_and_name_only_files_and_verbs_that_exist():
    for name in ("atlas-build", "atlas-update", "atlas-translate-docs", "atlas-use"):
        text = (SKILLS / name / "SKILL.md").read_text()
        assert len(text.splitlines()) < 80, name
        for ref in re.findall(r"`(reference/[a-z-]+\.md)`", text):
            assert (SKILLS / name / ref).is_file(), ref
        for verb in set(re.findall(r"embarch-atlas ([a-z][a-z-]+)", text)) - {"repo"}:
            with pytest.raises(SystemExit) as e:
                cli.main([verb, "--help"])
            assert e.value.code == 0, verb


def test_the_use_skill_relays_the_engineer_and_writes_no_label():
    text = (SKILLS / "atlas-use" / "SKILL.md").read_text()
    for said in ("relay open", "relay draft", "relay answer", "Never answer for the engineer", "Write no trust label"):
        assert said in text, said


def test_a_dry_run_of_the_story_step_on_the_fixture(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_variants.with_docs(ad)
    pl1_fw.build(ad, atlas)
    assert run(ad, "story", "worklist") == 0
    wl = json.loads((ad / "story-worklist.json").read_text())
    assert wl["features"] and wl["answer"]["chains"]
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0
    capsys.readouterr()
    assert run(ad, "story", "ask") == 0
    out = capsys.readouterr().out
    assert out.startswith("Q1 of ") and "I don't know yet" in out and "story answer" in out
    shown = sum(1 for line in out.splitlines() if line.startswith("Q") and " of " in line.split("·")[0])
    assert 1 <= shown <= 7
    assert run(ad, "story", "answer", "Q1=1") == 0
    assert run(ad, "story", "confirm") == 0
    capsys.readouterr()
    brief = mapcli.groups_worklist(ad, atlas)["story"]
    assert brief["purpose"].startswith("Logs the pH") and brief["tiers"]["feat:ph-measurement"] == "core"
    assert mapcli.features_worklist(ad, atlas)["story"]["chains"][0]["made_at"] == "store"
