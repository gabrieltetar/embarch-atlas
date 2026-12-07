from __future__ import annotations

from pathlib import Path

from embarch_atlas import eecone, join, mismatch
from embarch_atlas.common import read_json, write_json

from test_eerules import NL, edit, move, part, project


def ctx(ad: Path, atlas: Path, supplies: dict) -> eecone.Ctx:
    stamp = read_json(atlas / "atlas.json")
    J, _r, _s = join.load_join(ad, atlas, stamp, read_json(atlas / "dt.json"), read_json(atlas / "in_use.json"), log=lambda *a: None)
    C = eecone.Ctx(J, mismatch.Report())
    C.supplies = supplies
    return C


def cands(C: eecone.Ctx, rule: str) -> list[dict]:
    return [c for c in C.R.candidates if c["class"] == rule]


def link_bus(nl: dict) -> None:
    part(nl, "U50", "BSW0-4", None, {"1": ("A", "LINK_BUS"), "2": ("B", "EXP_PWR_A"), "3": ("EN", "VDD_3V3"), "4": ("GND", "GND")})
    part(nl, "U51", "BSW0-4", None, {"1": ("A", "LINK_BUS"), "2": ("B", "EXP_PWR_B"), "3": ("EN", "VDD_3V3"), "4": ("GND", "GND")})
    part(nl, "J20", "HDR-2", None, {"1": (None, "EXP_PWR_A"), "2": (None, "GND")})
    part(nl, "J21", "HDR-2", None, {"1": (None, "EXP_PWR_B"), "2": (None, "GND")})


def bus_supply(declared: bool = False) -> dict:
    return {"net:main:LINK_BUS": {"net": "net:main:LINK_BUS", "nets": ["net:main:LINK_BUS"], "consumers": ["grp:main:charger"],
                                  "onboard": False, "pass_through": ["grp:main:u50", "grp:main:u51"],
                                  "basis": "no on-board source: only pass-through switches touch it"}}


def test_a_bus_only_pass_through_switches_touch_is_raised_and_a_declared_shared_bus_makes_it_an_error(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, link_bus)
    C = ctx(ad, atlas, bus_supply())
    eecone.bus_no_onboard_source(C)
    rows = cands(C, "bus-no-onboard-source")
    assert [(r["subject"], r["severity"]) for r in rows] == [(["net:main:LINK_BUS"], "warning")]
    write_json(ad / "boards" / "system.json", {"power_feeds": [{"board": "main", "net": "LINK_BUS", "from": "bus", "prov": "engineer-declared",
                                                                "basis": "the engineer: a shared bus, no single source"}]})
    C = ctx(ad, atlas, bus_supply())
    eecone.bus_no_onboard_source(C)
    row = cands(C, "bus-no-onboard-source")[0]
    assert row["severity"] == "error" and "withdraw or confirm" in row["summary"]


def test_a_plain_power_input_with_one_way_in_is_not_a_bus(tmp_path):
    ad, atlas = project(tmp_path)
    s = bus_supply()
    s["net:main:LINK_BUS"]["pass_through"] = []
    C = ctx(ad, atlas, s)
    eecone.bus_no_onboard_source(C)
    assert cands(C, "bus-no-onboard-source") == []


def gated(nl: dict, tap_before: bool = False) -> None:
    part(nl, "U60", "BUCK0-6", None, {"1": ("VIN", "VBAT"), "2": ("GND", "GND"), "3": ("EN", "MAIN_EN"), "4": ("SW", "MAIN_SW"),
                                       "5": ("VOUT", "MAIN_RAIL"), "6": ("FB", "MAIN_FB")})
    part(nl, "U61", "BUF0-5", None, {"1": ("A", "WAKE_EXT"), "2": ("Y", "WAKE_IN"), "3": ("VCC", "MAIN_RAIL"), "4": ("GND", "GND"),
                                      "5": ("OE", "MAIN_RAIL")})
    part(nl, "Q60", "NFET0", None, {"1": (None, "WAKE_EXT" if tap_before else "WAKE_IN"), "2": (None, "GND"), "3": (None, "MAIN_EN")})
    part(nl, "R60", "RC0402-100k", "100k", {"1": (None, "MAIN_EN"), "2": (None, "VBAT")})
    part(nl, "J22", "HDR-2", None, {"1": (None, "WAKE_EXT"), "2": (None, "GND")})


MAIN = {"net:main:MAIN_RAIL": {"net": "net:main:MAIN_RAIL", "source": "grp:main:u60", "source_pin": "U60-5", "consumers": ["grp:main:u61"]}}


def test_a_wake_path_through_a_buffer_on_the_rail_it_wakes(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, gated)
    C = ctx(ad, atlas, MAIN)
    eecone.enable_path(C)
    rows = [r for r in cands(C, "enable-path-power-domain") if r["variant"] == "a"]
    assert [(sorted(r["subject"]), r["severity"]) for r in rows] == [(["hw:main:U60", "hw:main:U61"], "error")]
    assert "main:J22" in rows[0]["summary"]


def test_a_wake_tapped_before_the_buffer_passes(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: gated(nl, tap_before=True))
    C = ctx(ad, atlas, MAIN)
    eecone.enable_path(C)
    assert [r for r in cands(C, "enable-path-power-domain") if r["variant"] == "a"] == []


def test_a_power_off_that_the_regulators_own_input_defeats(tmp_path):
    ad, atlas = project(tmp_path)

    def latch(nl):
        gated(nl, tap_before=True)
        part(nl, "Q61", "NFET0", None, {"1": (None, "VIN_SENSE_DIV"), "2": (None, "GND"), "3": (None, "MAIN_EN")})
        part(nl, "R61", "RC0402-47k", "47k", {"1": (None, "VBAT"), "2": (None, "VIN_SENSE_DIV")})
        part(nl, "R62", "RC0402-100k", "100k", {"1": (None, "VIN_SENSE_DIV"), "2": (None, "GND")})
        move(nl, "U1-30", "MAIN_EN")
    edit(ad, NL, latch)
    sup = dict(MAIN)
    sup["net:main:VIN_SENSE_DIV"] = {"net": "net:main:VIN_SENSE_DIV", "fed_from": [{"kind": "divider", "net": "net:main:VBAT"}]}
    C = ctx(ad, atlas, sup)
    eecone.enable_path(C)
    rows = [r for r in cands(C, "enable-path-power-domain") if r["variant"] == "b"]
    assert [(r["subject"], r["severity"]) for r in rows] == [(["hw:main:U60"], "warning")] and "VBAT" in rows[0]["summary"]
    edit(ad, NL, lambda nl: move(nl, "U1-30", "EXP_GPIO"))
    C = ctx(ad, atlas, sup)
    eecone.enable_path(C)
    assert [r for r in cands(C, "enable-path-power-domain") if r["variant"] == "b"] == []
