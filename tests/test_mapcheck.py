from __future__ import annotations

import json
import sys
from pathlib import Path

from embarch_atlas import groupfile, mapcheck, mapcli
from embarch_atlas.common import read_json

sys.path.insert(0, str(Path(__file__).parent))
from test_join import make_project, run_join  # noqa: E402


def classes(rep: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for f in rep["findings"]:
        out.setdefault(f["class"], []).append(f)
    return out


def test_without_features_only_grouping_runs(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    rep = mapcheck.run(ad)
    assert {c["check"] for c in rep["checks"]} == {mapcheck.CHECKS["part-not-grouped"][0]}
    assert any("no features yet" in n["why"] for n in rep["not_run"])
    assert all(f["severity"] == "info" for f in rep["findings"])


def test_coverage_findings(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    doc = groupfile.load(ad, "M")
    doc["groups"] = [g for g in doc["groups"] if g["id"] != "grp:M:j2"]
    groupfile.save(ad, "M", doc)
    (ad / "docs" / "prd@A" / "records").mkdir(parents=True)
    (ad / "docs" / "prd@A" / "records" / "requirement.jsonl").write_text(
        json.dumps({"id": "prd.req.R7", "kind": "requirement", "rid": "R7", "text": "shall log", "fw_relevant": True, "p": 3}) + "\n"
        + json.dumps({"id": "prd.req.R9", "kind": "requirement", "rid": "R9", "text": "shall key", "fw_relevant": True, "p": 4}) + "\n")
    mapcli.ingest_features(ad, {"features": [
        {"id": "sensing", "name": "Sensing", "kind": "product", "cites": ["sch:M:1"]},
        {"id": "keys", "name": "Keys", "kind": "product", "cites": ["sch:M:1"], "requirements": ["req:R9"]},
        {"id": "aux", "name": "Aux out", "kind": "product", "cites": ["sch:M:1"], "modules": ["code:fw:lib/led"]}],
        "homes": [{"group": "grp:M:u3", "home": "sensing"}, {"group": "grp:S:u1", "home": "aux"}]})
    rep = classes(mapcheck.run(ad))
    assert {f["key"] for f in rep["part-not-grouped"]} == {"M:J2"}
    assert "grp:M:j1" in {f["key"] for f in rep["group-unassigned"]}
    assert [f["key"] for f in rep["feature-no-module"]] == ["feat:sensing"]
    assert [f["key"] for f in rep["feature-no-circuit"]] == ["feat:keys"]
    assert [f["key"] for f in rep["requirement-no-feature"]] == ["req:R7"]
    assert all(f["settle"] for fs in rep.values() for f in fs)


def test_a_signal_net_between_two_product_features_is_flagged(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    mapcli.ingest_features(ad, {"features": [
        {"id": "sensing", "name": "Sensing", "cites": ["sch:M:1"]}, {"id": "logic", "name": "Logic", "cites": ["sch:M:1"]}],
        "homes": [{"group": "grp:M:u3", "home": "sensing"}, {"group": "grp:M:u1", "home": "logic"}]})
    rep = classes(mapcheck.run(ad))
    crossing = {f["key"] for f in rep.get("link-crosses-features", [])}
    assert "net:M:nMON_ALERT" in crossing
    assert not any(k.endswith(":3V3") or k.endswith(":GND") for k in crossing)


def test_the_join_report_carries_the_coverage_checks(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    m = read_json(atlas / "mismatches.json")
    assert any(c["check"] == mapcheck.CHECKS["part-not-grouped"][0] for c in m["checks"])
    assert any(n["check"] == mapcheck.CHECKS["group-unassigned"][0] for n in m["not_run"])
