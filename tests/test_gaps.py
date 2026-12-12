import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import cases, fresh, gaps, query


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.fixture()
def lumen(built, tmp_path, monkeypatch):
    root = tmp_path / "copy"
    shutil.copytree(built["root"], root, symlinks=True)
    fw = root / "ws" / "lumen-fw"
    ad = fw / "embarch" / "atlas"
    toml = ad / "atlas.toml"
    toml.write_text(toml.read_text().replace(str(built["root"]), str(root)))
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(fw))
    fresh._CACHE.clear()
    return {"fw": fw, "ad": ad, "atlas": built["atlas"]}


def a(l):
    return query.Atlas(l["ad"], l["atlas"])


def test_a_question_outside_the_boundary_is_not_covered_and_logs_one_gap(lumen):
    out = query.about(a(lumen), "REAR_RED_LED")
    assert out.startswith("src: none") and "end: not covered" in out and "logged as a coverage gap" in out
    g = gaps.read(lumen["ad"])
    assert len(g) == 1 and g[0]["tool"] == "about" and g[0]["query"] == "REAR_RED_LED" and g[0]["type"] == "name-not-resolved"


def test_an_answer_with_a_missing_hop_is_answered_in_part(lumen):
    out = query.trace(a(lumen), "U7", "interrupt")
    assert "end:" not in out
    part = query.trace(a(lumen), "head:D1", "interrupt")
    assert "end: answered in part (" in part and "no interrupt or alert pin by name" in part
    assert gaps.read(lumen["ad"])[-1]["type"] == "no-path"


def test_a_plain_answer_has_no_end_line_and_logs_nothing(lumen):
    out = query.dt_node(a(lumen), "sns_switch")
    assert "end:" not in out and gaps.read(lumen["ad"]) == []


def test_gaps_rank_by_recurrence(lumen):
    for _ in range(3):
        query.about(a(lumen), "REAR_RED_LED")
    query.dt_node(a(lumen), "rear_led")
    rows = gaps.ranked(lumen["ad"])
    assert rows[0][0] == 3 and rows[0][3] == "rear_red_led" and rows[1][0] == 1


def test_the_runner_replays_the_invented_cases(lumen, tmp_path):
    d = tmp_path / "cases"
    d.mkdir()
    (d / "lumen-001.md").write_text("---\nid: lumen-001\nquestion: Which MCU pin enables the ambient light sensor's supply?\n"
                                    "derivable: yes\nwalk: power\nstart: head:U1\nexpect: main:U8 | pin:P0.30\n---\n")
    (d / "lumen-002.md").write_text("---\nid: lumen-002\nquestion: Can the IMU interrupt?\nderivable: yes\nwalk: interrupt\n"
                                    "start: U7\nexpect: CANNOT raise an edge interrupt\n---\n")
    (d / "lumen-003.md").write_text("---\nid: lumen-003\nquestion: Why does the light flicker?\nderivable: no\n---\n")
    (d / "lumen-004.md").write_text("---\nid: lumen-004\nquestion: Which test point is on the IMU supply?\nderivable: yes\n"
                                    "walk: probe\nstart: U7\nexpect: main:TP9\n---\n")
    rows = {r["id"]: r for r in cases.run(lumen["ad"], lumen["ad"] / "atlases" / lumen["atlas"], d)}
    assert rows["lumen-001"]["state"] == "answers" and rows["lumen-002"]["state"] == "answers"
    assert rows["lumen-003"]["state"] == "not replayed"
    assert rows["lumen-004"]["state"] == "fails" and rows["lumen-004"]["missing"] == ["main:TP9"]


def test_a_lookup_is_not_marked_in_part_by_the_walk_printed_under_it(lumen):
    out = query.card(a(lumen), "main:R12")
    assert "walk power from hw:main:R12" in out and "no supply pin found" in out
    assert "end:" not in out and gaps.read(lumen["ad"]) == []


def test_about_walks_a_part_by_its_kind_and_resolves_the_mcu(lumen):
    assert "walk impact:" in query.about(a(lumen), "main:R12")
    out = query.about(a(lumen), "main:U1")
    assert not out.startswith("src: none") and "walk power:" in out


def test_the_gaps_verb_prints_the_ranked_gaps(lumen, capsys):
    import argparse
    query.about(a(lumen), "REAR_RED_LED")
    gaps.cmd_gaps(argparse.Namespace(atlas_dir=str(lumen["ad"]), limit=5))
    out = capsys.readouterr().out
    assert "name-not-resolved" in out and "rear_red_led" in out
