from __future__ import annotations

from embarch_atlas import ruleconfig
from embarch_atlas.common import read_json

from test_eerules import NL, edit, found, move, part, project


def planted(nl: dict) -> None:
    move(nl, "U1-8", "VDDA_ISO")
    move(nl, "TP1-1", "VDDA_ISO")
    move(nl, "U7-1", "LDO_IN_MID")
    part(nl, "R90", "RC0402-47k", "47k", {"1": (None, "VBAT"), "2": (None, "LDO_IN_MID")})
    part(nl, "R91", "RC0402-100k", "100k", {"1": (None, "LDO_IN_MID"), "2": (None, "GND")})
    move(nl, "U7-3", "LDO_EN_FLOAT")


def rows(atlas) -> dict:
    doc = read_json(atlas / "violations.json")
    return doc, {v["rule"]: v for v in doc["violations"]}


def test_a_project_file_turns_one_rule_off_raises_one_and_scopes_one(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, planted)
    found(ad, atlas)
    _doc, before = rows(atlas)
    assert {"supply-pin-unpowered", "power-input-through-resistor", "input-undriven"} <= set(before)
    (ad / "atlas.toml").write_text(
        '[rules]\nfail_on = "warning"\n\n[rules.severity]\n"supply-pin-unpowered" = "off"\n"power-input-through-resistor" = "error"\n\n'
        '[[rules.scope]]\nrule = "input-undriven"\nwhere = "hw:main:U7"\nseverity = "info"\nreason = "the enable floats on purpose in this test"\n')
    found(ad, atlas)
    doc, after = rows(atlas)
    assert "supply-pin-unpowered" not in after and doc["counts"]["hidden"] == 1
    assert after["power-input-through-resistor"]["severity"] == "error" and "atlas.toml" in after["power-input-through-resistor"]["severity_reason"]
    assert after["input-undriven"]["severity"] == "info" and "on purpose" in after["input-undriven"]["severity_reason"]
    off = next(r for r in doc["rules"] if r["id"] == "supply-pin-unpowered")
    assert off["hidden"] == 1 and off["configured"]["severity"] == "off"
    assert ruleconfig.changed_line(doc) == "1 rule off (1 hidden), 2 changed by atlas.toml"


def test_each_refusal_names_its_line(tmp_path):
    ad, _atlas = project(tmp_path)
    (ad / "atlas.toml").write_text(
        '[rules.severity]\n"pull-conflct" = "off"\n\n[[rules.scope]]\nrule = "pull-conflict"\nwhere = "feat:charging"\nseverity = "off"\n\n'
        '[rules.params."power-input-through-resistor"]\nwarn_ohms = 50\n')
    cfg = ruleconfig.load(ad)
    assert cfg.refused == ["atlas.toml:2: no rule 'pull-conflct': a typo would silence nothing in silence",
                           "atlas.toml:5: scope of pull-conflict on feat:charging has no reason: a scope a reviewer cannot read is refused",
                           "atlas.toml:10: power-input-through-resistor: no parameter 'warn_ohms' (known: error_ohm, warning_ohm)"]


def test_a_parameter_moves_a_rule_threshold(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, planted)
    (ad / "atlas.toml").write_text('[rules.params."power-input-through-resistor"]\nwarning_ohm = 60000\nerror_ohm = 90000\n')
    found(ad, atlas)
    _doc, after = rows(atlas)
    assert "power-input-through-resistor" not in after
