from __future__ import annotations

import json
from pathlib import Path

from embarch_atlas.common import read_json, write_json
from test_eecompute import doc
from test_eerules import NL, edit, found, part, project

RULE = "rc-time-vs-requirement"


def hold_network(ad: Path, cap: str, seconds: float) -> None:
    def nl(n):
        part(n, "R70", "RC0402-470k", "470k", {"1": (None, "VDD_3V3"), "2": (None, "RST_HOLD")})
        part(n, "C70", "CC0603-4u7", cap, {"1": (None, "RST_HOLD"), "2": (None, "GND")})
        part(n, "U9", "PL1GATE1", None, {"1": ("A", "RST_HOLD"), "2": ("GND", "GND"), "3": ("Y", "RST_OUT"), "4": ("VCC", "VDD_3V3")})
    edit(ad, NL, nl)
    doc(ad, "pl1gate1@a", "PL1GATE1", limit=[{"id": "vih", "sym": "VIH", "param": "high-level input voltage", "min": 2.0, "unit": "V",
                                              "cond": "VCC = 3.3 V"}])

    def groups(g):
        g["groups"].append({"id": "grp:main:reset-hold", "name": "Reset hold", "purpose": "holds the reset line",
                            "status": "confirmed", "prov": "engineer-confirmed", "anchors": ["U9"], "ports": [], "internal_nets": [],
                            "home": {"feature": "feat:power-tree", "prov": "engineer-confirmed", "basis": None},
                            "members": [{"ref": r, "prov": "engineer-confirmed", "basis": None} for r in ("U9", "R70", "C70")]})
    edit(ad, ("boards", "main", "groups.json"), groups)

    def feats(f):
        next(x for x in f["features"] if x["id"] == "feat:power-tree")["requirements"] = [
            {"id": "req:PL-009", "prov": "engineer-declared", "basis": None, "cite": None}]
    edit(ad, ("features.json",), feats)
    rec = ad / "docs" / "pl1-prd@1.2" / "records" / "requirement.jsonl"
    rec.write_text(rec.read_text() + json.dumps({"kind": "requirement", "id": "pl1-prd@1.2:PL-009", "rid": "PL-009",
                                                 "text": f"Hold the button {seconds:g} s to reset the logger", "p": 9,
                                                 "doc": "pl1-prd@1.2"}) + "\n")


def test_stock_pl1_raises_no_rc_finding(tmp_path):
    ad, atlas = project(tmp_path)
    assert found(ad, atlas, RULE) == []


def test_a_hold_time_far_from_its_requirement_warns_with_the_window(tmp_path):
    ad, atlas = project(tmp_path)
    hold_network(ad, "4u7", 8)
    rows = found(ad, atlas, RULE)
    assert len(rows) == 1
    v = rows[0]
    assert (v["severity"], v["subject"]) == ("warning", ["hw:main:C70", "hw:main:R70", "req:PL-009"])
    assert 1.0 < v["values"]["t_min_s"] < v["values"]["t_max_s"] < 3.5 and v["values"]["required_s"] == 8
    assert "derates under bias" in v["summary"]


def test_a_hold_time_near_its_requirement_is_info_with_the_figure(tmp_path):
    ad, atlas = project(tmp_path)
    hold_network(ad, "4u7", 2)
    rows = found(ad, atlas, RULE)
    assert [(v["severity"], v["values"]["required_s"]) for v in rows] == [("info", 2)]


def test_a_node_with_no_threshold_record_is_not_run_never_a_pass(tmp_path):
    ad, atlas = project(tmp_path)
    hold_network(ad, "4u7", 8)
    (ad / "docs" / "pl1gate1@a" / "records" / "limit.jsonl").unlink()
    assert found(ad, atlas, RULE) == []
    nr = read_json(atlas / "violations.json")["not_run"]
    assert any("RST_HOLD" in n["why"] and "VIH" in n["why"] for n in nr)
