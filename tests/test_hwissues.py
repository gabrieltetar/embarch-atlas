from __future__ import annotations

from embarch_atlas import cli, hwissues
from embarch_atlas.common import read_json, write_json

from test_eerules import NL, edit, found, move, project


def issue(iid: str, subject: list[str], kind: str = "electrical", prov: str = "llm-unverified") -> dict:
    return {"id": iid, "title": f"title of {iid}", "board": "main", "source": {"file": f"issues/{iid[6:]}.md", "key": "00ff"},
            "found_on": "A", "kind": kind, "subject": subject, "violations": [], "reworks": [], "fixed_in": [], "prov": prov,
            "status": "proposed", "basis": None}


def test_an_issue_a_rule_raises_is_caught_and_one_no_rule_raises_is_found_by_an_engineer(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: (move(nl, "U1-8", "VDDA_ISO"), move(nl, "TP1-1", "VDDA_ISO")))
    out, refused = hwissues.ingest(ad, {"schema": 1, "issues": [
        issue("issue:EE-20", ["pad:main:U1-8"]), issue("issue:EE-21", ["hw:main:R8"]), issue("issue:EE-22", [], kind="silkscreen")]})
    assert refused == [] and len(out["issues"]) == 3
    found(ad, atlas)
    doc = read_json(atlas / "violations.json")
    st = {i["id"]: i["state"] for i in doc["issues"]}
    assert st == {"issue:EE-20": "caught", "issue:EE-21": "open", "issue:EE-22": "not-electrical"}
    rows = [v for v in doc["violations"] if v["rule"] == "issue-not-caught"]
    assert [(v["subject"], v["severity"]) for v in rows] == [(["issue:EE-21"], "info")]
    assert "found by an engineer, not by the atlas" in rows[0]["summary"]


def test_an_invented_refdes_is_refused_by_name_and_the_rest_kept(tmp_path):
    ad, _atlas = project(tmp_path)
    out, refused = hwissues.ingest(ad, {"schema": 1, "issues": [issue("issue:EE-30", ["hw:main:R999"]), issue("issue:EE-31", ["hw:main:R8"])]})
    assert [i["id"] for i in out["issues"]] == ["issue:EE-31"]
    assert len(refused) == 1 and "hw:main:R999" in refused[0]


def test_a_draft_never_overwrites_the_engineers_record_and_the_cli_lists_them(tmp_path, capsys):
    ad, _atlas = project(tmp_path)
    hwissues.ingest(ad, {"schema": 1, "issues": [issue("issue:EE-40", ["hw:main:R8"], prov="engineer-confirmed")]})
    _out, refused = hwissues.ingest(ad, {"schema": 1, "issues": [issue("issue:EE-40", ["hw:main:U2"])]})
    assert refused and hwissues.load(ad)["issues"][0]["subject"] == ["hw:main:R8"]
    p = tmp_path / "answer.json"
    write_json(p, {"schema": 1, "issues": [issue("issue:EE-41", ["hw:main:U2"])]})
    assert cli.main(["--atlas-dir", str(ad), "issues", "ingest", str(p)]) == 0
    assert cli.main(["--atlas-dir", str(ad), "issues", "list"]) == 0
    assert "issue:EE-41" in capsys.readouterr().out
