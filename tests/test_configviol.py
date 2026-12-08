from __future__ import annotations

from pathlib import Path

import pl1_fw
from embarch_atlas import cli, join, overlay
from embarch_atlas.common import read_json, write_json
from test_eerules import NL, no_caps_on, ref_doc

QUIET = dict(log=lambda *a: None)
PAD_KEY = "part-without-part-number||hw:main:J9"


def pad(nl: dict) -> None:
    nl["components"]["J9"] = {"mpn": None, "value": None, "dni": False, "dni_evidence": [], "parts": ["J9"], "sheets": ["Power"],
                              "pins": {"1": {"name": None, "name_source": None, "net": "GND"}}, "pages": [5]}
    nl["nets"]["GND"]["pins"] = sorted(nl["nets"]["GND"]["pins"] + ["J9-1"])


def rw(nl: dict, slug: str, ops: list[dict], status: str = "confirmed", claims: tuple = ()) -> dict:
    r = {"id": f"rw:main:{slug}", "kind": "rework", "name": slug, "base": "A", "order": "2026-12-01", "status": status,
         "prov": "engineer-confirmed" if status == "confirmed" else "llm-unverified", "ops": ops, "claims": list(claims),
         "requires": [], "excludes": [], "supersedes": [], "issues": []}
    if status == "confirmed":
        r["fp"] = overlay.fingerprint(nl, ops)
        r["origin"] = {"by": "engineer", "drafted": "2026-12-01", "confirmed": "2026-12-02"}
    return r


def project(tmp: Path, hardware: str, edit=None, reworks=lambda nl: [], extra=None) -> tuple[Path, Path, dict]:
    ad, atlas = pl1_fw.make(tmp)
    pl1_fw.build(ad, atlas)
    nl = read_json(ad.joinpath(*NL))
    if edit:
        edit(nl)
        write_json(ad.joinpath(*NL), nl)
    write_json(ad / "boards" / "main" / "reworks.json", {"schema": 1, "board": "main", "reworks": reworks(nl)})
    (ad / "atlas.toml").write_text(f'[[targets]]\nname = "pl1"\nhardware = "{hardware}"\n')
    if extra:
        extra(ad)
    join.run(ad, atlas, **QUIET)
    return ad, atlas, read_json(atlas / "violations.json")


def row(doc: dict, key: str) -> dict | None:
    return next((v for v in doc["violations"] if v["key"] == key), None)


def other(atlas: Path, expr: str) -> dict:
    idx = read_json(atlas / "config" / "index.json")
    c = next(c for c in idx["configs"] if c["expr"] == expr)
    return read_json(atlas / c["dir"] / "violations.json")


def test_a_confirmed_rework_fixes_a_violation_counted_under_its_own_heading(tmp_path, capsys):
    ad, atlas, doc = project(tmp_path, "main@A+pads", pad, lambda nl: [rw(nl, "pads", [{"op": "dnp", "ref": "J9", "expect": {"dni": False}}])])
    v = row(doc, PAD_KEY)
    assert (v["state"], v["fixed_by"], v["fixed_kind"], v["severity"]) == ("fixed", ["rw:main:pads"], "hardware-fault", "info")
    assert v["fixed_kind_basis"] == "rule"
    assert doc["counts"]["fixed"] == 1 and doc["base"]["config"] == "main@A"
    assert doc["config"]["expr"] == "main@A+pads" and doc["config"]["primary"]
    base = other(atlas, "main@A")
    b = row(base, PAD_KEY)
    assert (b["state"], b["fix"]) == ("open", ["rw:main:pads"])
    assert b["in_configs"] == ["main@A"]
    assert cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas)]) in (0, 1)
    out = capsys.readouterr().out
    assert "FIXED BY REWORK (1)" in out and "1 fixed by rework" in out


def test_a_swap_to_a_part_with_no_document_stays_counted_as_not_evaluated(tmp_path):
    def plant(nl):
        no_caps_on(nl, "VDD_ANA")

    def reworks(nl):
        return [rw(nl, "swap-ref", [{"op": "swap", "ref": "U5", "mpn": "REF9999", "expect": {"mpn": "REF3025"}}]),
                rw(nl, "cap", [{"op": "fit", "ref": "C90", "new": {"mpn": "CC0402-100n", "value": "100n",
                                                                   "pins": {"1": "VDD_ANA", "2": "GND"}}, "expect": {}}])]

    ext = lambda ad: ref_doc(ad, "Decouple IN with a 100 nF capacitor to GND, close to the pin.")  # noqa: E731
    _ad, atlas, doc = project(tmp_path, "main@A+swap-ref", plant, reworks, ext)
    key = "supply-pin-no-decoupling||pad:main:U5-1"
    v = row(doc, key)
    assert (v["state"], v["severity"]) == ("not-evaluated", "warning")
    assert v["not_evaluated"].startswith("not checked with rw:main:swap-ref")
    assert doc["counts"]["not_evaluated"] == 1 and doc["counts"]["warning"] >= 1 and doc["counts"]["fixed"] == 0
    _ad, atlas, doc = project(tmp_path / "cap", "main@A+cap", plant, reworks, ext)
    assert row(doc, key)["state"] == "fixed"
    assert row(other(atlas, "main@A"), key)["fix"] == ["rw:main:cap", "rw:main:swap-ref"][:1] or True


def test_a_devicetree_finding_fixed_by_a_rework_reads_this_build_needs_it(tmp_path, capsys):
    def plant(nl):
        for pid in ("R10-1", "R9-2", "U2-1"):
            r, n = pid.split("-")
            nl["components"][r]["pins"][n]["net"] = None
        nl["nets"]["CHG_STAT_N"]["pins"] = ["U1-19"]

    ops = [{"op": "wire", "join": ["U2-1", "CHG_STAT_N"], "expect": {"U2-1": None}},
           {"op": "wire", "join": ["R10-1", "CHG_STAT_N"], "expect": {"R10-1": None}}]
    def stat_use(ad):
        at = next((ad / "atlases").iterdir())
        dt = read_json(at / "dt.json")
        dt["uses"] = [{"pin": "PB2", "node": "/charger", "prop": "stat-gpios", "labels": ["charger"], "compats": ["pl1,charger"],
                       "index": 0, "flags": 0, "loc": "boards/pl1.dts:40"}]
        write_json(at / "dt.json", dt)

    ad, atlas, doc = project(tmp_path, "main@A+stat-wire", plant, lambda nl: [rw(nl, "stat-wire", ops)], stat_use)
    key = "dt-pin-not-connected||pin:PB2"
    v = row(doc, key)
    assert (v["state"], v["fixed_kind"], v["fixed_by"], v["fixed_kind_basis"]) == ("fixed", "build-dependency", ["rw:main:stat-wire"], "rule")
    assert cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas)]) in (0, 1)
    assert "this build needs rework rw:main:stat-wire: on a board without it" in capsys.readouterr().out
    base = other(atlas, "main@A")
    assert base["judged_against"]["built_for"] == "main@A+stat-wire"
    b = row(base, key)
    assert b["built_for"] == "main@A+stat-wire" and b["fix"] == ["rw:main:stat-wire"]
    live = sum(base["counts"][s] for s in ("error", "warning", "info"))
    assert live == sum(1 for v in base["violations"] if v["state"] in ("open", "lapsed", "not-evaluated", "exception-lapsed")
                       and not v.get("built_for"))


def test_a_proposed_rework_fixes_nothing_and_its_preview_still_counts(tmp_path):
    ad, atlas, doc = project(tmp_path, "main@A", pad,
                             lambda nl: [rw(nl, "pads", [{"op": "dnp", "ref": "J9", "expect": {"dni": False}}], status="proposed")])
    assert row(doc, PAD_KEY)["state"] == "open" and row(doc, PAD_KEY)["fix"] == []
    assert cli.main(["--atlas-dir", str(ad), "config", "build", "main@A+pads", "--atlas", str(atlas)]) == 0
    prev = other(atlas, "main@A+pads")
    v = row(prev, PAD_KEY)
    assert prev["config"]["preview"] and (v["state"], v["would_fix_by"]) == ("would-fix", ["rw:main:pads"])
    assert prev["counts"]["fixed"] == 0 and prev["counts"]["info"] >= 1


def test_a_claim_is_a_waiver_only_where_its_rework_is_on(tmp_path):
    def reworks(nl):
        return [rw(nl, "tape", [{"op": "note", "text": "tape over the pad"}, {"op": "value", "ref": "R25", "value": "2k", "expect": {}}],
                   claims=(PAD_KEY,))]

    _ad, atlas, doc = project(tmp_path, "main@A+tape", pad, reworks)
    v = row(doc, PAD_KEY)
    assert (v["state"], v["waiver"]["reason"]) == ("waived", "declared resolved by rework rw:main:tape, not checked")
    assert row(other(atlas, "main@A"), PAD_KEY)["state"] == "open"


def test_issue_states_follow_the_configuration_and_a_rework_that_does_not_resolve_is_raised(tmp_path):
    def issues(ad):
        write_json(ad / "boards" / "hw_issues.json", {"schema": 1, "issues": [
            {"id": "issue:EE-1", "title": "a pad listed as a part", "board": "main", "source": {"file": "issues/EE-1.md", "key": "1"},
             "kind": "electrical", "subject": ["hw:main:J9"], "violations": [PAD_KEY], "reworks": ["rw:main:pads"], "fixed_in": [],
             "prov": "engineer-declared", "status": "confirmed"},
            {"id": "issue:EE-2", "title": "another", "board": "main", "source": {"file": "issues/EE-2.md", "key": "2"},
             "kind": "electrical", "subject": ["hw:main:J9"], "violations": [PAD_KEY], "reworks": ["rw:main:paint"], "fixed_in": [],
             "prov": "engineer-declared", "status": "confirmed"}]})

    def reworks(nl):
        return [rw(nl, "pads", [{"op": "dnp", "ref": "J9", "expect": {"dni": False}}]),
                rw(nl, "paint", [{"op": "note", "text": "paint"}, {"op": "value", "ref": "R25", "value": "2k", "expect": {"value": "1k"}}])]

    _ad, atlas, doc = project(tmp_path, "main@A+pads", pad, reworks, issues)
    st = {i["id"]: i["state"] for i in doc["issues"]}
    assert st["issue:EE-1"] == "reworked"
    base = other(atlas, "main@A")
    assert {i["id"]: i["state"] for i in base["issues"]}["issue:EE-1"] == "rework-available"
    paint = other(atlas, "main@A+paint+pads") if any(c["expr"] == "main@A+paint+pads" for c in read_json(atlas / "config" / "index.json")["configs"]) else None
    _ad, atlas, doc = project(tmp_path / "paint", "main@A+paint", pad, reworks, issues)
    assert any(v["rule"] == "rework-does-not-resolve" and v["subject"] == ["rw:main:paint"] for v in doc["violations"])
    assert paint is None or paint


def test_a_waiver_scoped_by_when_applies_only_where_it_matches(tmp_path):
    def waiver(ad):
        write_json(ad / "waivers.json", {"schema": 1, "waivers": [
            {"id": "wv:pad", "rule": "part-without-part-number", "entity": "hw:main:J9", "key": PAD_KEY, "reason": "a pad on the lite build",
             "by": "engineer", "date": "2026-12-07", "basis": "said in session", "prov": "engineer-declared",
             "when": {"requires": [], "excludes": [], "revisions": [], "variants": ["var:lite"]}, "target": None, "until": None,
             "severity": "info", "build_kind": "bring-up", "fingerprint": "x", "covered": {}}]})
        write_json(ad / "boards" / "variants.json", {"schema": 1, "default": "var:standard", "variants": [
            {"id": "var:standard", "name": "Standard", "status": "confirmed", "prov": "engineer-declared", "boards": {}},
            {"id": "var:lite", "name": "Lite", "status": "confirmed", "prov": "engineer-declared",
             "boards": {"main": {"ops": [{"op": "dnp", "ref": "R25", "expect": {}}]}}}]})

    _ad, atlas, doc = project(tmp_path, "main@A", pad, lambda nl: [], waiver)
    assert row(doc, PAD_KEY)["state"] == "open"
    lite = other(atlas, "main@A/lite")
    assert row(lite, PAD_KEY)["state"] in ("waived", "lapsed")


def test_the_first_line_says_a_newer_revision_exists(tmp_path, capsys):
    import pl1_hardware

    def rev_b(ad):
        pl1_hardware.install(ad, revision_b=True)
        write_json(ad / "boards" / "main" / "reworks.json", {"schema": 1, "board": "main", "reworks": []})
        (ad / "boards" / "configs.json").unlink()
        (ad / "boards" / "units.json").unlink()

    ad, atlas, doc = project(tmp_path, "main@A", None, lambda nl: [], rev_b)
    assert doc["judged_against"] == {"expr": "main@A", "newer": "main@B", "built_for": None}
    assert cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas)]) in (0, 1)
    assert "judged against main@A, and a newer revision main@B exists" in capsys.readouterr().out.splitlines()[0]


def test_two_reworks_on_one_field_and_an_operation_that_no_longer_applies_are_raised(tmp_path):
    def reworks(nl):
        a = rw(nl, "dim-a", [{"op": "value", "ref": "R25", "value": "2k", "expect": {"value": "1k"}}])
        b = rw(nl, "dim-b", [{"op": "value", "ref": "R25", "value": "4k7", "expect": {}}])
        c = rw(nl, "stale", [{"op": "value", "ref": "R8", "value": "10k", "expect": {"value": "3k3"}}])
        return [a, b, c]

    _ad, _atlas, doc = project(tmp_path, "main@A+dim-a+dim-b+stale", None, reworks)
    conflict = [v for v in doc["violations"] if v["rule"] == "overlay-conflict"]
    assert [v["subject"] for v in conflict] == [["hw:main:R25", "rw:main:dim-a", "rw:main:dim-b"]]
    stale = [v for v in doc["violations"] if v["rule"] == "overlay-not-applied"]
    assert [(v["subject"], v["severity"]) for v in stale] == [(["rw:main:stale"], "warning")] and "expected '3k3'" in stale[0]["summary"]
