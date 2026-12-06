from __future__ import annotations

import pytest

from embarch_atlas import mapcli, query
from embarch_atlas.common import read_json

from test_join import make_project, run_join


@pytest.fixture
def atlas(tmp_path):
    ad, at = make_project(tmp_path)
    run_join(ad, at)
    mapcli.ingest_features(ad, {"product": "Demo", "features": [
        {"id": "sensing", "name": "Sensing", "purpose": "Reads the monitor.", "cites": ["sch:M:1"], "dt": ["dt:mon_a"]}],
        "homes": [{"group": "grp:M:u3", "home": "sensing"}]})
    return query.Atlas(ad), ad, at


def test_group_by_refdes_net_and_id(atlas):
    a, _ad, _at = atlas
    out = query.group(a, "M:R1")
    assert out.startswith("src: boards/M,S/groups.json")
    assert "grp:M:u3" in out and "chain (deterministic):" in out and "pin:PA1" in out
    assert "feature: feat:sensing (Sensing) (proposed, llm-unverified)" in out
    assert "confirm: embarch-atlas declare-group M u3 --confirm" in out and "map: #atlas?focus=grp:M:u3" in out
    by_net = query.group(a, "M:nMON_ALERT")
    assert "net:M:nMON_ALERT: in" in by_net and "grp:M:u3" in by_net
    assert query.group(a, "grp:S:u1").count("grp:S:u1 —") == 1
    assert query.group(a, "nothing-here").startswith("src: none")


def test_feature_lookup_and_list(atlas):
    a, _ad, _at = atlas
    one = query.feature(a, "Sensing")
    assert "feat:sensing — Sensing (proposed, llm-unverified)" in one
    assert "dt:mon_a (proposed, llm-unverified)" in one and "grp:M:u3" in one
    assert "confirm: embarch-atlas declare-feature sensing --confirm" in one
    allf = query.feature(a)
    assert "| feat:sensing Sensing" in allf and "used by no feature (" in allf and "no home, serves features (" in allf and "warning:" in allf


def test_why_climbs_from_a_part_to_its_feature(atlas):
    a, _ad, _at = atlas
    out = query.why(a, "M:R1")
    assert "role: pull-up of U3 on BUS0_SCL" in out
    assert "group: grp:M:u3" in out and "feature: feat:sensing" in out and "read by:" in out
    lone = query.why(a, "M:J3")
    assert "unassigned" in lone
    assert query.why(a, "dt:mon_a").count("feature: feat:sensing") == 1


def test_map_link_checks_every_id(atlas):
    a, _ad, at = atlas
    out = query.map_link(a, ["grp:M:u3", "M:R1", "hw:M:R404"], note="pull-up value")
    assert f"link: #atlas?focus=grp:M:u3&mark=hw:M:R1&atlas={at.name}&note=pull-up%20value" in out
    assert "left out: hw:M:R404" in out and "why grp:M:u3:" in out
    assert query.map_link(a, "hw:M:R404").startswith("src: none")


def test_mismatch_rows_carry_their_entity(atlas):
    a, _ad, at = atlas
    m = read_json(at / "mismatches.json")
    with_entity = [c for c in m["candidates"] if c.get("entity")]
    assert with_entity and all(c["entity"].startswith(("pin:", "hw:")) for c in with_entity)
    assert "map: #atlas?focus=" in query.mismatch_report(a)
    assert "(map: `#atlas?focus=" in (at / "checks.md").read_text()


def test_map_md_has_the_feature_table(atlas):
    _a, ad, at = atlas
    run_join(ad, at)
    text = (at / "MAP.md").read_text()
    assert "## Features and circuit groups" in text and "| Sensing (proposed) |" in text and "## What this product is for" in text
    assert "`feat:" not in text.split("## Features and circuit groups")[1].split("## Parts")[0]
