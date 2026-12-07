from __future__ import annotations

import json
from pathlib import Path

import pytest

from embarch_atlas import join, rules, violation
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_hardware
from test_contract import validator


def joined(tmp_path: Path, edit=None) -> tuple[Path, Path, dict]:
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    if edit:
        edit(ad)
    join.run(ad, atlas, log=lambda *a: None)
    return ad, atlas, read_json(atlas / violation.FILE)


def rejoin(ad: Path, atlas: Path) -> dict:
    join.run(ad, atlas, log=lambda *a: None)
    return read_json(atlas / violation.FILE)


def keys(doc: dict) -> list[str]:
    return [v["key"] for v in doc["violations"]]


def test_join_writes_a_ledger_that_validates_with_unique_keys(tmp_path):
    _ad, _atlas, doc = joined(tmp_path)
    assert [f"{list(e.absolute_path)}: {e.message[:160]}" for e in validator("violations").iter_errors(doc)] == []
    assert doc["violations"] and len(set(keys(doc))) == len(keys(doc))
    assert doc["rules_version"] == rules.version()
    for v in doc["violations"]:
        rule, variant, subject = v["key"].split("|")
        assert rule == v["rule"] and subject == ",".join(v["subject"]) and v["severity"] in ("error", "warning", "info")
    assert [v["id"] for v in doc["violations"]] == [f"V{i}" for i in range(1, len(doc["violations"]) + 1)]
    sev = [v["severity"] for v in doc["violations"]]
    assert sev == sorted(sev, key=("error", "warning", "info").index)


def test_the_dotted_port_variant_keeps_one_key_per_fault_and_spells_its_pins_dotted(tmp_path):
    _ad, _atlas, doc = joined(tmp_path, lambda ad: write_json(ad / "boards" / "main" / "netlist.json", pl1_hardware.dotted_netlist()))
    assert len(set(keys(doc))) == len(keys(doc))
    pins = [s for v in doc["violations"] for s in v["subject"] if s.startswith("pin:")]
    assert pins and all("." in p for p in pins)
    assert not [v for v in doc["violations"] if v["subject"][0].startswith("key:")]


def test_the_engine_twice_on_one_input_gives_the_same_bytes(tmp_path):
    ad, atlas, _doc = joined(tmp_path)
    first = (atlas / violation.FILE).read_bytes()
    rejoin(ad, atlas)
    assert (atlas / violation.FILE).read_bytes() == first


def test_rehoming_a_group_and_renaming_a_feature_change_no_key(tmp_path):
    ad, atlas, before = joined(tmp_path)
    gp = ad / "boards" / "main" / "groups.json"
    g = read_json(gp)
    moved = next(x for x in g["groups"] if x.get("home"))
    other = next(f["id"] for f in read_json(ad / "features.json")["features"] if f["id"] != moved["home"]["feature"])
    moved["home"] = {"feature": other, "prov": "engineer-declared", "basis": "test"}
    write_json(gp, g)
    after_rehome = rejoin(ad, atlas)
    from embarch_atlas import cli
    fid = next(f["id"] for f in read_json(ad / "features.json")["features"] if f.get("parent") is None)
    assert cli.main(["--atlas-dir", str(ad), "declare-feature", fid[5:], "--rename", "renamed-one"]) == 0
    after_rename = rejoin(ad, atlas)
    gone = lambda a, b: sorted(set(keys(a)) - set(keys(b)))
    assert gone(before, after_rehome) == []
    assert gone(after_rehome, after_rename) == []
    assert fid not in json.dumps([k for k in keys(after_rename) if "renamed-one" in k])


def test_a_member_added_to_an_auto_named_net_changes_no_other_key(tmp_path):
    def auto(ad: Path, extra: bool = False) -> None:
        p = ad / "boards" / "main" / "netlist.json"
        nl = read_json(p)
        nl["components"]["R99"] = {"mpn": "RC0402-10k", "value": "10k", "dni": False, "pages": [3], "parts": ["R99"], "sheets": ["Power"],
                                   "pins": {"1": {"name": None, "net": "NetR99_1"}, "2": {"name": None, "net": "GND"}}}
        nl["nets"]["NetR99_1"] = {"auto": True, "crosscheck": "agree", "labels": 0, "pins": ["R99-1"], "ports": 0, "sheets": ["Power"]}
        nl["nets"]["GND"]["pins"] = sorted(nl["nets"]["GND"]["pins"] + ["R99-2"])
        if extra:
            nl["components"]["C99"] = {"mpn": "CC0402-100n", "value": "100n", "dni": False, "pages": [3], "parts": ["C99"], "sheets": ["Power"],
                                       "pins": {"1": {"name": None, "net": "NetR99_1"}, "2": {"name": None, "net": "GND"}}}
            nl["nets"]["NetR99_1"]["pins"].append("C99-1")
            nl["nets"]["GND"]["pins"] = sorted(nl["nets"]["GND"]["pins"] + ["C99-2"])
        write_json(p, nl)
    ad, atlas, before = joined(tmp_path, auto)
    auto(ad, extra=True)
    after = rejoin(ad, atlas)
    touched = ("R99", "C99", "NetR99_1")
    assert sorted(k for k in set(keys(before)) - set(keys(after)) if not any(t in k for t in touched)) == []


def test_a_check_with_nothing_compared_reads_not_run_never_a_pass(tmp_path):
    _ad, _atlas, doc = joined(tmp_path)
    rows = [r for r in doc["not_run"] if "nothing to compare" in r["why"]]
    assert rows and all(r["rule"] for r in rows)
    rep = read_json(_atlas / "mismatches.json")
    assert len(rows) == len(rep["checks_with_nothing_to_check"])


def test_the_pin_checks_record_what_they_evaluated(tmp_path):
    _ad, _atlas, doc = joined(tmp_path)
    ev = doc["evaluated"]
    assert ev.get("connected-no-dt") and all(k.startswith("connected-no-dt||pin:") for k in ev["connected-no-dt"])
    for v in doc["violations"]:
        if v["rule"] in ev:
            assert v["key"] in ev[v["rule"]]


def test_a_fallback_drops_one_level_and_a_repeated_key_merges():
    L = violation.Ledger({"main"})
    a = L.emit("supply-pin-unpowered", ["pin:main:U1-12"], "no source", severity="error", basis="pin-name", evidence=["schematic one"])
    assert a["severity"] == "warning" and "fallback" in a["severity_reason"]
    b = L.emit("supply-pin-unpowered", ["pin:main:U1-12"], "no source", severity="error", evidence=["schematic two"])
    assert b is a and a["severity"] == "error" and len(a["evidence"]) == 2
    assert L.emit("polarity-resolved", ["pin:PA9"], "consistent", severity="pass") is None
    assert "polarity-resolved||pin:PA9" in L.evaluated["polarity-resolved"]
    with pytest.raises(rules.UnregisteredRule):
        L.emit("no-such-rule", ["hw:main:R1"], "x")


def test_a_subject_is_the_address_the_detector_key_names():
    b = {"main"}
    s = violation.subject_of
    assert s({"class": "pull-conflict", "key": "PA9"}, b) == ["pin:PA9"]
    assert s({"class": "pull-conflict", "key": "P0.09"}, b) == ["pin:P0.09"]
    assert s({"class": "pad-without-name", "key": "main:U2-15"}, b) == ["pad:main:U2-15"]
    assert s({"class": "symbol-vs-datasheet", "key": "main:U1"}, b) == ["hw:main:U1"]
    assert s({"class": "periph-no-purpose", "key": "periph:TIM2"}, b) == ["periph:TIM2"]
    assert s({"class": "group-no-driver", "key": "group-no-driver:grp:main:x", "about": ["grp:main:x"]}, b) == ["grp:main:x"]
    assert s({"class": "reg-mask-vs-field", "key": "CHG_CTRL_MASK"}, b) == ["const:CHG_CTRL_MASK"]
    assert s({"class": "feature-no-module", "key": "feat:new-name"}, b, {"feat:new-name": "feat:old-name"}) == ["feat:old-name"]


def test_doc_check_failing_warns_only_for_a_record_the_atlas_uses(tmp_path):
    ad, atlas = tmp_path / "ad", tmp_path / "ad" / "atlases" / "x@000000000000"
    for name, ids in (("used@a", ["used.pin.1"]), ("idle@a", ["idle.pin.1"])):
        write_json(ad / "docs" / name / "checks.json", {"records": [{"id": i, "status": "failed", "issues": ["A: quote not on page"]} for i in ids]
                                                       + [{"id": f"{name}.ok", "status": "ok"}]})
    atlas.mkdir(parents=True)
    (atlas / "second_look_queue.jsonl").write_text(json.dumps({"id": "used.pin.1"}) + "\n")
    L = violation.Ledger(set())
    violation.doc_check_rollup(L, ad, atlas)
    got = {v["subject"][0]: v["severity"] for v in L.rows.values()}
    assert got == {"doc:used@a": "warning", "doc:idle@a": "info"}
    assert all(v["waive_cmd"] is None for v in L.rows.values())
