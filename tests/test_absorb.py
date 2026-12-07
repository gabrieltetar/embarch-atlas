from __future__ import annotations

import pytest

import pl1_hardware
from embarch_atlas import absorb, cli, hw, overlay, rework
from test_floorplan import make_atlas


def project(tmp_path):
    ad, _atlas = make_atlas(tmp_path)
    pl1_hardware.install(ad, revision_b=True)
    return ad


def test_pl1_rev_b_absorbs_two_reworks_and_still_needs_the_third(tmp_path):
    ad = project(tmp_path)
    lines = absorb.refresh(ad, date="2026-12-07")
    assert lines == ["rw:main:chg-100ma on rev B: absorbed", "rw:main:temp-adc on rev B: absorbed",
                     "rw:main:led-dim on rev B: still-needed"]
    r = hw.rework(ad, "rw:main:chg-100ma")["revisions"]["B"]
    assert (r["state"], r["prov"], r["evidence"][0]["holds"]) == ("absorbed", "deterministic", "R8 is 10k in the later revision")
    before = (ad / "boards" / "main" / "reworks.json").read_bytes()
    absorb.refresh(ad, date="2026-12-08")
    assert (ad / "boards" / "main" / "reworks.json").read_bytes() == before


def test_the_identity_of_an_absorbed_rework_holds_in_both_directions(tmp_path):
    ad = project(tmp_path)
    r = hw.rework(ad, "rw:main:chg-100ma")
    with_r = hw.effective(ad, overlay.parse("main@A+chg-100ma"))["boards"]["main"]["netlist"]
    bare = hw.effective(ad, overlay.parse("main@A"))["boards"]["main"]["netlist"]
    b = hw.effective(ad, overlay.parse("main@B"))["boards"]["main"]["netlist"]
    assert overlay.fp_changes(overlay.fingerprint(with_r, r["ops"]), overlay.fingerprint(b, r["ops"])) == []
    assert [(c["target"], c["field"]) for c in overlay.fp_changes(overlay.fingerprint(bare, r["ops"]), overlay.fingerprint(b, r["ops"]))] == \
        [("part:R8", "mpn"), ("part:R8", "value")]


def test_a_bodge_part_renumbered_in_the_later_revision_is_still_matched(tmp_path):
    ad = project(tmp_path)
    a, _ = hw.base_board(ad, "main", "A")
    b, _ = hw.base_board(ad, "main", "B")
    fit = {"op": "fit", "ref": "R90", "new": {"mpn": None, "value": "100k", "pins": {"1": "CHG_PROG", "2": "GND"}}, "expect": {}}
    assert absorb.check(a, b, [fit])["state"] == "still-needed"
    b["components"]["R95"] = {"mpn": "RC0402-100k", "value": "100k", "dni": False, "pins": {"1": {"net": "CHG_PROG"}, "2": {"net": "GND"}}}
    res = absorb.check(a, b, [fit])
    assert res["state"] == "absorbed" and "R95" in res["evidence"][0]["holds"]


def test_a_later_revision_that_fixed_it_another_way_differs_and_a_mix_is_partly(tmp_path):
    ad = project(tmp_path)
    a, _ = hw.base_board(ad, "main", "A")
    b, _ = hw.base_board(ad, "main", "B")
    b["components"]["R8"]["value"] = "12k"
    b["components"]["R8"]["mpn"] = "RC0402-12k"
    ops = hw.rework(ad, "rw:main:chg-100ma")["ops"]
    assert absorb.check(a, b, ops)["state"] == "differs"
    mix = [{"op": "value", "ref": "R25", "value": "4.7k", "expect": {"value": "1k"}},
                     {"op": "dnp", "ref": "TP1", "expect": {}}]
    b["components"]["TP1"]["dni"] = True
    assert absorb.check(a, b, mix)["state"] == "partly"
    del b["components"]["R25"]
    assert absorb.check(a, b, mix[:1])["state"] == "gone"


def test_carrying_a_still_needed_rework_makes_a_rework_of_the_later_revision(tmp_path, capsys):
    ad = project(tmp_path)
    with pytest.raises(rework.ReworkError, match="absorbed on rev B"):
        absorb.carry(ad, "rw:main:chg-100ma", "B")
    assert cli.main(["--atlas-dir", str(ad), "declare-rework", "rw:main:led-dim", "--carry", "--to", "B"]) == 0
    new = hw.rework(ad, "rw:main:led-dim-b")
    assert (new["base"], new["status"], [o["op"] for o in new["ops"]]) == ("B", "confirmed", ["value", "note"])
    assert hw.rework_status(ad, new) == ("confirmed", [])
    assert hw.rework(ad, "rw:main:led-dim")["revisions"]["B"]["state"] == "carried"
    eff = hw.effective(ad, hw.resolve(ad, "main@B+led-dim-b")[0])
    assert eff["boards"]["main"]["netlist"]["components"]["R25"]["value"] == "4.7k"
