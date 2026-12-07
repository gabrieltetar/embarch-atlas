from __future__ import annotations

import shutil

from embarch_atlas import cli, drc, query
from embarch_atlas.common import read_json

from test_eerules import NL, edit, found, move, part, project


def planted(nl: dict) -> None:
    move(nl, "U1-8", "VDDA_ISO")
    move(nl, "TP1-1", "VDDA_ISO")


def test_the_report_orders_by_severity_counts_info_and_exits_by_fail_on(tmp_path, capsys):
    ad, atlas = project(tmp_path)
    edit(ad, NL, planted)
    found(ad, atlas)
    code = cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas)])
    out = capsys.readouterr().out
    assert out.startswith(f"Rule check: {read_json(atlas / 'atlas.json')['id']}, hardware configuration default (bring-up build)")
    assert drc.SENTENCE in out and "WARNING (" in out and "supply-pin-unpowered (1)" in out and "INFO (" in out
    assert code == 0
    assert cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas), "--fail-on", "warning"]) == 1
    capsys.readouterr()
    v = next(x for x in read_json(atlas / "violations.json")["violations"] if x["rule"] == "supply-pin-unpowered")
    assert cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas), v["id"]]) == 0
    one = capsys.readouterr().out
    assert one.startswith("warning  supply-pin-unpowered  pad:main:U1-8") and "key       supply-pin-unpowered||pad:main:U1-8" in one


def test_new_against_a_base_lists_exactly_the_planted_difference(tmp_path, capsys):
    ad, atlas = project(tmp_path)
    found(ad, atlas)
    base = atlas.parent / "pl1@base00000000"
    shutil.copytree(atlas, base)
    edit(ad, NL, planted)
    found(ad, atlas)
    cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas), "--new", "--base", str(base), "--json"])
    rows = __import__("json").loads(capsys.readouterr().out)["violations"]
    assert sorted(r["key"] for r in rows) == ["supply-no-source||net:main:VDDA_ISO", "supply-pin-unpowered||pad:main:U1-8"]


def test_more_than_ten_rows_of_one_rule_collapse_and_the_count_stays_exact():
    rows = [{"id": f"V{i}", "rule": "pad-without-name", "cls": "electrical", "severity": "warning", "state": "open", "key": f"k{i}",
             "entity": f"pad:main:U2-{i}", "subject": [f"pad:main:U2-{i}"], "marks": [], "summary": "no name", "tier": None}
            for i in range(12)]
    doc = {"atlas": "x", "config": {"expr": "default"}, "build_kind": "bring-up", "rules": [], "not_run": [], "violations": rows,
           "counts": {"error": 0, "warning": 12, "info": 0, "fixed": 0, "waived": 0, "lapsed": 0, "excepted": 0, "not_evaluated": 0, "hidden": 0}}
    out = drc.render(doc)
    assert "pad-without-name (12)" in out and "pad-without-name: 12 findings, likely one cause" in out and "V3 " not in out


def test_the_lookups_why_and_map_carry_the_rule_check(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, planted)
    found(ad, atlas)
    a = query.Atlas(ad, atlas) if hasattr(query, "Atlas") else None
    text = query.violations(a, rule="supply-pin-unpowered")
    assert "supply-pin-unpowered [open] pad:main:U1-8" in text and drc.SENTENCE in text
    assert "passes when: a supply pin's net has a source" in query.rule(a, "supply-pin-unpowered")
    md = (atlas / "MAP.md").read_text()
    assert "## Rule check" in md and "Full list: `embarch-atlas drc`" in md
