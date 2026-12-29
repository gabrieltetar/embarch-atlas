from __future__ import annotations

import copy
import json

import pytest

import pl1_hardware
from embarch_atlas import hw, overlay
from embarch_atlas.common import read_json, write_json
from test_floorplan import make_atlas

PRIMARY = pl1_hardware.PRIMARY


def base(tmp_path):
    ad, _atlas = make_atlas(tmp_path)
    pl1_hardware.install(ad)
    return ad


def nl_bom(ad):
    return read_json(ad / "boards" / "main" / "netlist.json"), read_json(ad / "boards" / "main" / "bom.json")


def dumps(x) -> str:
    return json.dumps(x, sort_keys=True)


def test_the_expression_grammar_and_its_canonical_form():
    e = overlay.parse("main@A+temp-adc+chg-100ma/lite")
    assert overlay.canon(e) == "main@A+chg-100ma+temp-adc/lite"
    assert overlay.parse(overlay.canon(e)) == e
    assert overlay.canon(overlay.parse("main@A/standard", "var:standard")) == "main@A"
    assert overlay.canon(overlay.parse("sensor@B,main@A+x")) == "main@A+x,sensor@B"
    assert overlay.canon(e.base()) == "main@A/lite"
    assert e.reworks() == ["rw:main:chg-100ma", "rw:main:temp-adc"]
    for bad in ("", "main", "main@a", "main@A+Bad", "main@A/Lite", "main@A,main@B"):
        with pytest.raises(overlay.ExprError):
            overlay.parse(bad)


def test_no_overlay_gives_the_base_objects_and_the_same_bytes_twice(tmp_path):
    ad = base(tmp_path)
    nl, bom = nl_bom(ad)
    res = overlay.apply(nl, bom, [])
    assert res["netlist"] is nl and res["bom"] is bom
    e = hw.resolve(ad, "main@A")[0]
    one, two = hw.effective(ad, e), hw.effective(ad, e)
    assert dumps(one) == dumps(two)
    assert dumps(one["boards"]["main"]["netlist"]) == dumps(nl)


def test_a_value_rework_names_itself_on_the_part_and_the_bom_row(tmp_path):
    ad = base(tmp_path)
    eff = hw.effective(ad, hw.resolve(ad, "main@A+chg-100ma")[0])
    r8 = eff["boards"]["main"]["netlist"]["components"]["R8"]
    assert (r8["value"], r8["mpn"], r8["by"]) == ("10k", "RC0402-10k", ["rw:main:chg-100ma"])
    row = next(r for r in eff["boards"]["main"]["bom"] if r["ref"] == "R8")
    assert (row["value"], row["fit"], row["by"]) == ("10k", "replaced", ["rw:main:chg-100ma"])
    assert eff["boards"]["main"]["netlist"]["effective"]["expr"] == "main@A+chg-100ma"
    assert eff["key"] != hw.effective(ad, hw.resolve(ad, "main@A")[0])["key"]
    assert not eff["preview"]


def test_a_cut_then_a_wire_of_the_same_pins_gives_the_base_connectivity(tmp_path):
    ad = base(tmp_path)
    nl, bom = nl_bom(ad)
    ops = [{"op": "cut", "net": "PH_TEMP_ADC", "isolate": ["U1-11"], "expect": {}},
           {"op": "wire", "join": ["U1-11", "PH_TEMP_ADC"], "expect": {"U1-11": None}}]
    res = overlay.apply(nl, bom, [("rw:main:x", ops)])
    assert [a["kind"] for a in res["applied"]] == ["cut", "wire"] and not res["skipped"]
    assert overlay.content_key({"main": {"netlist": res["netlist"]}}) == overlay.content_key({"main": {"netlist": nl}})
    cut = overlay.apply(nl, bom, [("rw:main:x", ops[:1])])["netlist"]
    assert cut["components"]["U1"]["pins"]["11"]["net"] is None
    assert "U1-11" not in cut["nets"]["PH_TEMP_ADC"]["pins"]
    assert overlay.content_key({"main": {"netlist": cut}}) != overlay.content_key({"main": {"netlist": nl}})


def test_a_wire_to_a_pin_the_sheet_marks_no_connect_takes_the_mark_off(tmp_path):
    nl, bom = nl_bom(base(tmp_path))
    nl["components"]["U1"]["pins"]["11"].update(net="NetU1_11", no_connect=True)
    nl["nets"]["PH_TEMP_ADC"]["pins"].remove("U1-11")
    nl["nets"]["NetU1_11"] = {"pins": ["U1-11"], "sheets": [], "labels": 0, "ports": 0, "auto": True, "aliases": []}
    res = overlay.apply(nl, bom, [("rw:main:x", [{"op": "wire", "join": ["U1-11", "PH_TEMP_ADC"], "expect": {}}])])
    assert not res["skipped"]
    wired = res["netlist"]["components"]["U1"]["pins"]["11"]
    assert wired["net"] == "PH_TEMP_ADC" and "no_connect" not in wired


def test_the_proposed_temperature_rework_moves_the_probe_to_another_pin(tmp_path):
    ad = base(tmp_path)
    eff = hw.effective(ad, hw.resolve(ad, "main@A+temp-adc")[0])
    nl = eff["boards"]["main"]["netlist"]
    assert nl["components"]["U1"]["pins"]["6"]["net"] == "PH_TEMP_ADC"
    assert nl["components"]["U1"]["pins"]["11"]["net"] is None
    assert nl["nets"]["PH_TEMP_ADC"]["by"] == ["rw:main:temp-adc"]
    assert eff["preview"]


def test_an_operation_whose_expect_fails_is_skipped_and_reported(tmp_path):
    ad = base(tmp_path)
    nl, bom = nl_bom(ad)
    ops = [{"op": "value", "ref": "R8", "value": "10k", "expect": {"value": "3k3"}},
           {"op": "dnp", "ref": "R99", "expect": {}},
           {"op": "cut", "net": "PH_TEMP_ADC", "isolate": ["U1-12"], "expect": {}},
           {"op": "fit", "ref": "R8", "new": {"mpn": None, "value": "1k", "pins": {"1": "GND", "2": "GND"}}, "expect": {}},
           {"op": "dnp", "ref": "R25", "expect": {}}]
    res = overlay.apply(nl, bom, [("rw:main:x", ops)])
    assert [s["op"] for s in res["skipped"]] == [0, 1, 2, 3]
    assert "expected '3k3'" in res["skipped"][0]["why"] and "R99 is not on the board" in res["skipped"][1]["why"]
    assert [a["op"] for a in res["applied"]] == [4]
    assert res["netlist"]["components"]["R8"]["value"] == "2k"


def test_two_overlays_setting_one_field_warn_and_the_later_wins(tmp_path):
    ad = base(tmp_path)
    nl, bom = nl_bom(ad)
    a = [{"op": "value", "ref": "R25", "value": "2k", "expect": {}}]
    b = [{"op": "value", "ref": "R25", "value": "4k7", "expect": {}}]
    res = overlay.apply(nl, bom, [("rw:main:a", a), ("rw:main:b", b)])
    assert res["netlist"]["components"]["R25"]["value"] == "4k7"
    assert [w["warning"] for w in res["warnings"]] == ["overlay-conflict"]


def test_a_new_part_joins_its_nets_and_the_bom(tmp_path):
    ad = base(tmp_path)
    nl, bom = nl_bom(ad)
    op = {"op": "fit", "ref": "R90", "new": {"mpn": "RC0402-100k", "value": "100k", "pins": {"1": "CHG_PROG", "2": "GND"}}, "expect": {}}
    res = overlay.apply(nl, bom, [("rw:main:bodge", [op])])
    assert "R90-1" in res["netlist"]["nets"]["CHG_PROG"]["pins"]
    assert next(r for r in res["bom"] if r["ref"] == "R90")["fit"] == "fitted"


def test_the_variant_applies_first_and_a_not_fitted_part_reads_so(tmp_path):
    ad = base(tmp_path)
    eff = hw.effective(ad, hw.resolve(ad, "main@A/lite")[0])
    c = eff["boards"]["main"]["netlist"]["components"]
    assert all(c[r]["dni"] for r in ("U6", "C34", "R26", "R27", "R28"))
    assert c["U6"]["dni_evidence"] == ["overlay:var:lite"]
    assert hw.resolve(ad, "main@A/standard")[0] == hw.resolve(ad, "main@A")[0]


def test_resheeting_or_renaming_an_auto_net_changes_no_content_key(tmp_path):
    ad = base(tmp_path)
    nl, _bom = nl_bom(ad)
    other = copy.deepcopy(nl)
    for s in other["sheets"].values():
        s["page"] += 10
    for c in other["components"].values():
        c["sheets"] = ["elsewhere"]
        c["pages"] = [99]
    other["method"] = "altium-schdoc"
    other["issues"] = ["a line a re-extraction printed"]
    assert overlay.content_key({"main": {"netlist": other}}) == overlay.content_key({"main": {"netlist": nl}})
    other["components"]["R8"]["value"] = "10k"
    assert overlay.content_key({"main": {"netlist": other}}) != overlay.content_key({"main": {"netlist": nl}})


def test_names_resolve_and_a_broken_configuration_is_refused_by_name(tmp_path):
    ad = base(tmp_path)
    e, info = hw.resolve(ad, "cfg:a-lab")
    assert overlay.canon(e) == PRIMARY and info["id"] == "cfg:a-lab"
    assert hw.resolve(ad, PRIMARY)[1]["id"] == "cfg:a-lab"
    assert overlay.canon(hw.resolve(ad, "unit:bench-1")[0]) == "main@A+chg-100ma"
    with pytest.raises(hw.ConfigError, match="names no hardware configuration"):
        hw.resolve(ad, None)
    (ad / "atlas.toml").write_text(f'[[targets]]\nname = "pl1"\nhardware = "cfg:a-lab"\n')
    assert overlay.canon(hw.resolve(ad, None, "pl1")[0]) == PRIMARY
    doc = read_json(ad / "boards" / "main" / "reworks.json")
    doc["reworks"][2]["requires"] = ["rw:main:temp-adc"]
    write_json(ad / "boards" / "main" / "reworks.json", doc)
    with pytest.raises(hw.ConfigError, match="requires rw:main:temp-adc"):
        hw.effective(ad, hw.resolve(ad, PRIMARY)[0])
    with pytest.raises(hw.ConfigError, match="not in boards/main/reworks.json"):
        hw.effective(ad, overlay.parse("main@A+nope"))
    with pytest.raises(hw.ConfigError, match="no revision B"):
        hw.effective(ad, overlay.parse("main@B"))


def test_a_confirmed_rework_reads_base_changed_when_what_it_touched_differs(tmp_path):
    ad = base(tmp_path)
    nl, _bom = nl_bom(ad)
    doc = read_json(ad / "boards" / "main" / "reworks.json")
    r = doc["reworks"][0]
    r["fp"] = overlay.fingerprint(nl, r["ops"])
    assert hw.rework_status(ad, r) == ("confirmed", [])
    nl["components"]["R8"]["pins"]["2"]["net"] = "AGND"
    write_json(ad / "boards" / "main" / "netlist.json", nl)
    st, changed = hw.rework_status(ad, r)
    assert st == "confirmed-base-changed"
    assert [(c["target"], c["field"]) for c in changed] == [("part:R8", "pins")]


def test_matches_reads_requires_excludes_revisions_and_variants(tmp_path):
    ad = base(tmp_path)
    e = overlay.parse("main@A+chg-100ma/lite")
    assert hw.matches(None, e)
    assert hw.matches({"requires": ["rw:main:chg-100ma"]}, e)
    assert not hw.matches({"excludes": ["rw:main:chg-100ma"]}, e)
    assert hw.matches({"revisions": ["rev:main:A"]}, e) and not hw.matches({"revisions": ["rev:main:B"]}, e)
    assert hw.matches({"variants": ["var:lite"]}, e, ad) and not hw.matches({"variants": ["var:standard"]}, e, ad)
    assert hw.matches({"variants": ["var:standard"]}, overlay.parse("main@A"), ad)


def test_the_effective_files_are_materialised_under_their_key(tmp_path):
    ad = base(tmp_path)
    eff = hw.effective(ad, hw.resolve(ad, "main@A+chg-100ma")[0])
    out = hw.materialise(ad, eff)
    assert out == ad / "cache" / "effective" / eff["key"][:12]
    assert read_json(out / "main" / "netlist.json")["components"]["R8"]["value"] == "10k"
    assert [a["kind"] for a in read_json(out / "main" / "applied.json")["applied"]] == ["value"]
    t = hw.touched(ad, "rw:main:temp-adc")
    assert t["changes"] == ["hw:main:U1"] and t["nets"] == ["net:main:PH_TEMP_ADC"]
