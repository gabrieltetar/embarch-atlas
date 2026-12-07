from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from embarch_atlas import cli, flowq, query

import pl1_image

ATLAS_ID = "pl1@a1b2c3d4e5f6"


@pytest.fixture
def pl1(tmp_path: Path) -> query.Atlas:
    ad = tmp_path / "atlas"
    atlas = ad / "atlases" / ATLAS_ID
    atlas.mkdir(parents=True)
    shutil.copy(pl1_image.FW.parent / "features.json", ad / "features.json")
    shutil.copy(pl1_image.FW / "flow.json", atlas / "flow.json")
    (atlas / "atlas.json").write_text(json.dumps({"id": ATLAS_ID, "target": "pl1", "build": {"fw": "/pl1/fw"}}))
    return query.Atlas(ad, ATLAS_ID)


def test_activity_with_no_name_lists_every_activity_under_its_feature(pl1):
    out = query.activity(pl1)
    lines = out.splitlines()
    assert len(lines) < 40
    assert "feat:ph-measurement pH measurement" in out and "no feature yet" in out
    assert any("act:ph-sample" in l and "declares 10000 ms" in l and "thr:ph_sample" in l for l in lines)
    assert any("act:shell-charger" in l and "reached from shell commands only" in l for l in lines)


def test_one_activity_reads_as_its_path(pl1):
    out = query.activity(pl1, "act:ph-sample")
    assert "rule sentence: thread ph_sample (prio 5)" in out
    assert "api adc_afe.read on ph_afe  [code:fw:drivers/adc_afe]" in out
    assert "declared, not measured" in out
    assert "started by st:pl1_sm:LOGGING (entry, rule reach)" in out
    assert "req:PL-001 (the feature's)" in out and "map: #atlas?focus=act:ph-sample&plane=code" in out
    assert "one of these devices" in query.activity(pl1, "logstore-flush")
    assert query.activity(pl1, "nothing-like-this").startswith("src: none")


def test_threads_is_the_runtime_roster(pl1):
    out = query.threads(pl1)
    assert out.index(" sysworkq ") < out.index(" ph_sample ") < out.index(" power_mon ")
    assert "feat:ph-measurement" in out and "state machine sm:pl1_sm" in out
    assert "starts nothing outside the machine: SYNC" in out
    assert "obj:msgq:ph_readings: ph_sample_thread ▸ logstore_flush" in out


def test_flow_finds_the_path_through_the_queue(pl1):
    out = query.flow(pl1, "act:ph-sample", "act:logstore-flush")
    assert "obj:msgq:ph_readings" in out and "hops" in out
    around = query.flow(pl1, "code:fw:drivers/charger")
    assert "reach: reached from shell commands only" in around
    assert query.flow(pl1, "no-such-node").startswith("src: none")


def test_the_lookups_run_from_the_cli_and_the_map_has_a_section(pl1, capsys):
    assert cli.main(["--atlas-dir", str(pl1.dir), "q", "activity", "ph-sample", "--atlas", ATLAS_ID]) == 0
    assert cli.main(["--atlas-dir", str(pl1.dir), "q", "flow", "ph-sample", "--to", "logstore-flush", "--atlas", ATLAS_ID]) == 0
    assert "obj:msgq:ph_readings" in capsys.readouterr().out
    L = flowq.map_section(pl1.dir, pl1.atlas)
    assert L[0] == "## What the firmware does"
    assert any("`act:ph-sample`" in l for l in L) and any("driver-bench-only 1" in l for l in L)
    assert flowq.map_section(pl1.dir, None) == []
    short = flowq.map_section(pl1.dir, pl1.atlas, compact=True)
    assert len(short) < len(L) and not any("`act:ph-sample`" in l for l in short)
    assert any(l.startswith("- **pH measurement** (`feat:ph-measurement`): ") and "declares 10000 ms" in l for l in short)
    assert any("driver-bench-only 1" in l for l in short)
    for name in ("activity", "threads", "flow"):
        assert name in query.TOOLS
