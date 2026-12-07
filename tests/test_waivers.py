from __future__ import annotations

from embarch_atlas import cli, query, waivers
from embarch_atlas.common import read_json

from test_contract import validator
from test_eerules import NL, edit, found, move, project


def planted(nl: dict) -> None:
    move(nl, "U1-8", "VDDA_ISO")
    move(nl, "TP1-1", "VDDA_ISO")


def row(atlas, rule: str) -> dict:
    return next(v for v in read_json(atlas / "violations.json")["violations"] if v["rule"] == rule)


def waived(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, planted)
    found(ad, atlas)
    assert cli.main(["--atlas-dir", str(ad), "waive", "supply-pin-unpowered", "pad:main:U1-8", "--atlas", str(atlas),
                     "--reason", "the analog supply is fed by the plug-in board", "--basis", "the engineer, in session"]) == 0
    return ad, atlas


def test_a_waived_violation_leaves_the_counts_and_the_file_validates(tmp_path):
    ad, atlas = waived(tmp_path)
    v = row(atlas, "supply-pin-unpowered")
    doc = read_json(atlas / "violations.json")
    assert v["state"] == "waived" and v["waiver"]["reason"].startswith("the analog supply") and doc["counts"]["waived"] == 1
    assert not any(x["rule"] == "supply-pin-unpowered" and x["state"] == "open" for x in doc["violations"])
    assert [e.message for e in validator("waivers").iter_errors(waivers.load(ad))] == []
    found(ad, atlas)
    assert row(atlas, "supply-pin-unpowered")["state"] == "waived"


def test_a_change_in_what_it_covered_lapses_it_and_names_the_part(tmp_path):
    ad, atlas = waived(tmp_path)
    edit(ad, NL, lambda nl: nl["components"]["U1"].update({"mpn": "STM32WB55CEU6"}))
    found(ad, atlas)
    v = row(atlas, "supply-pin-unpowered")
    assert v["state"] == "lapsed" and "hw:main:U1" in v["waiver"]["lapsed"]
    assert read_json(atlas / "violations.json")["counts"]["lapsed"] == 1


def test_a_change_one_hop_away_lapses_a_rule_with_no_declared_reads(tmp_path):
    ad, atlas = waived(tmp_path)
    edit(ad, NL, lambda nl: move(nl, "TP2-1", "VDDA_ISO"))
    found(ad, atlas)
    assert row(atlas, "supply-pin-unpowered")["state"] == "lapsed"


def test_a_waiver_given_at_warning_lapses_at_error_and_one_given_in_bring_up_lapses_in_production(tmp_path):
    ad, atlas = waived(tmp_path)
    (ad / "atlas.toml").write_text('[rules.severity]\n"supply-pin-unpowered" = "error"\n')
    found(ad, atlas)
    v = row(atlas, "supply-pin-unpowered")
    assert v["state"] == "lapsed" and "raised from warning to error" in v["waiver"]["lapsed"]
    (ad / "atlas.toml").write_text('[[targets]]\nname = "pl1"\nkind = "production"\n')
    found(ad, atlas)
    v = row(atlas, "supply-pin-unpowered")
    assert v["state"] == "lapsed" and "production" in v["waiver"]["lapsed"]


def test_refusals_unwaivable_no_reason_no_violation_twice_and_an_agent_with_no_basis(tmp_path):
    ad, atlas = waived(tmp_path)
    assert waivers.waive(ad, atlas, "second-look", "doc:x", "r", "b")[1].startswith("refused: second-look is not waivable")
    assert waivers.waive(ad, atlas, "supply-pin-unpowered", "pad:main:U1-9", "r", "b")[1].startswith("refused: no open")
    assert waivers.waive(ad, atlas, "supply-no-source", "net:main:VDDA_ISO", None, "b")[1] == "refused: a waiver needs a reason"
    a = query.Atlas(ad, str(atlas))
    assert "refused: an LLM agent only relays" in query.waive(a, "supply-no-source", "net:main:VDDA_ISO", "the plug-in board feeds it")
    assert "waived" in query.waive(a, "supply-no-source", "net:main:VDDA_ISO", "the plug-in board feeds it", "the engineer, in chat")


def test_list_drop_and_renew(tmp_path, capsys):
    ad, atlas = waived(tmp_path)
    assert cli.main(["--atlas-dir", str(ad), "waive", "--list", "--atlas", str(atlas)]) == 0
    assert "[waived]" in capsys.readouterr().out
    wid = waivers.load(ad)["waivers"][0]["id"]
    assert cli.main(["--atlas-dir", str(ad), "waive", "--renew", wid, "--atlas", str(atlas)]) == 2
    assert cli.main(["--atlas-dir", str(ad), "waive", "--drop", wid]) == 0
    assert waivers.load(ad)["waivers"] == []


def test_prune_drops_a_waiver_no_configuration_raises_and_keeps_the_rest(tmp_path, capsys):
    ad, atlas = waived(tmp_path)
    assert cli.main(["--atlas-dir", str(ad), "waive", "--prune", "--atlas", str(atlas)]) == 0
    assert len(waivers.load(ad)["waivers"]) == 1 and "0 unused waiver(s) pruned, 1 kept" in capsys.readouterr().out
    edit(ad, NL, lambda nl: (move(nl, "U1-8", "VDD_ANA"), move(nl, "TP1-1", "VDD_ANA")))
    found(ad, atlas)
    assert cli.main(["--atlas-dir", str(ad), "waive", "--prune", "--atlas", str(atlas)]) == 0
    assert waivers.load(ad)["waivers"] == [] and "pruned wv:" in capsys.readouterr().out


def test_rewording_a_finding_lapses_nothing_and_a_changed_value_does(tmp_path):
    ad, atlas = project(tmp_path)
    v = {"rule": "requirement-limit-vs-part-range", "variant": None, "subject": ["req:PL-002"], "summary": "asks 500 mA",
         "values": {"limit_ma": 500}}
    fp = waivers.fingerprint(waivers.covered(ad, atlas, v))
    assert waivers.fingerprint(waivers.covered(ad, atlas, {**v, "summary": "the requirement asks for 500 mA"})) == fp
    assert waivers.fingerprint(waivers.covered(ad, atlas, {**v, "values": {"limit_ma": 600}})) != fp
