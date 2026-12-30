from __future__ import annotations

import copy

import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import rules
from embarch_atlas.factstore import store as st

Q = st.quantity
STORE = fx.STORES / fx.STORE_NAME
REFRESHED = fx.REFRESHED / fx.STORE_NAME
G0 = fx.G0
LAMP = "pin-label-vs-net|{}|use:app:pin:{}#function"
SPEED = "bridge:bus-speed-vs-device-limit|{}|limit:lps22hb:scl-frequency,use:app:periph:I2C1#speed"
FLOOR = "bridge:temperature-floor|{}|limit:lps22hb:operating-temperature,req:REQ-12"
RATE = "bridge:lamp-rate-remark|{}|" + fx.REMARK + ",use:app:periph:TIM3#frequency"
R7 = "bom-vs-schematic:value|{}|part:hull:R7"

NOTHING = ("clock-vs-crystal", "clock-vs-limit", "input-undriven", "mate-vs-rail", "pull-vs-pull", "rail-vs-limit", "register-vs-datasheet",
           "supply-vs-inductor", "comment-vs-level", "firmware-vs-ordered", "ordered-leaves-open", "peripheral-clock-vs-limit", "sampling-vs-source",
           "supply-unconnected", "value-vs-step")


@pytest.fixture(scope="module")
def store() -> st.Store:
    return st.Store.load(STORE)


def rerun(store: st.Store, change) -> dict[str, dict]:
    facts = copy.deepcopy(store.facts)
    change({f["a"]: f for f in facts})
    return {f["key"]: f for f in rules.run(st.Store(store.manifest, list(store.sources.values()), facts))}


def test_the_stored_findings_are_what_the_rules_give_with_no_llm(store):
    assert rules.run(store) == store.findings
    assert rules.run(st.Store.load(REFRESHED)) == st.Store.load(REFRESHED).findings


def test_each_pair_shape_is_raised_from_the_store(store):
    by = {f["key"]: f for f in store.findings}
    states = {k: f["state"] for k, f in by.items() if f["config"] == fx.BASE}
    assert states == {
        R7.format(fx.BASE): "raised",
        f"bom-vs-schematic:present|{fx.BASE}|bom:hull:U9": "raised",
        f"bom-vs-schematic:present|{fx.BASE}|part:hull:C12.1": "raised",
        SPEED.format(fx.BASE): "raised",
        f"bridge:lamp-period-vs-requirement|{fx.BASE}|bridge:lamp-period-vs-requirement": "not-run",
        RATE.format(fx.BASE): "raised",
        FLOOR.format(fx.BASE): "raised",
        LAMP.format(fx.BASE, "PB3"): "raised",
        f"use-vs-stated|{fx.BASE}|sym:probe:PA5.GPIO_PuPd,use:probe:pin:PA5#pull": "raised",
        f"placed-and-discarded|{fx.BASE}|symb:app:spare_table": "raised",
        f"feature-no-code|{fx.BASE}|feat:beacon": "not-run",
        f"feature-vs-fitted|{fx.BASE}|feat:beacon": "not-run",
        **{f"{r}|{fx.BASE}|": "not-run" for r in NOTHING},
    }
    assert all(by[f"{r}|{fx.BASE}|"]["reason"].startswith("nothing to judge: it needs ") for r in NOTHING)
    pairs = {f["pair"] for f in store.findings if f["state"] == "raised"}
    assert pairs == {"schematic-schematic", "firmware-reference", "firmware-firmware", "design-reference", "schematic-firmware"}


def test_a_raised_finding_carries_two_cited_sides_and_its_weakest_provenance(store):
    for f in store.findings:
        if f["state"] != "raised":
            continue
        a, b = f["sides"]
        assert a["fact"] != b["fact"] and (a["value"] != b["value"] or "absent" in b)
        for side in (a, b):
            if side["fact"] and "absent" not in side:
                fact = store.get(side["fact"], f["config"])
                assert side["cites"] == fact["cites"] and side["side"] == st.contract()["sides"][fact["plane"]]
        assert f["prov"] != "proposed"
    speed = next(f for f in store.findings if f["key"] == SPEED.format(fx.BASE))
    assert [s["value"] for s in speed["sides"]] == [Q("1 MHz"), Q("400 kHz")]
    assert speed["prov"] == "llm-verified" and speed["image"] == "img:app"
    assert speed["premises"] == ["bridge:bus-speed-vs-device-limit", f"dev:app:{fx.BARO_NODE}", "part:hull:U4", f"rep:app:{fx.BARO_NODE}"]
    pin = next(f for f in store.findings if f["key"] == LAMP.format(fx.BASE, "PB3"))
    assert [s["side"] for s in pin["sides"]] == ["firmware", "schematic"] and pin["sides"][1]["value"] == [f"pin:{G0}:PB4"]
    assert pin["premises"] == ["net:hull:LAMP_EN", "part:hull:R7", "part:hull:U1"]


def test_a_fault_a_confirmed_rework_resolves_reads_fixed(store):
    fixed = next(f for f in store.findings if f["key"] == LAMP.format(fx.LAMPFIX, "PB3"))
    assert fixed["state"] == "fixed" and fixed["fixed_by"] == ["rw:hull:lamp-swap"]
    assert len(fixed["sides"]) == 2


def test_the_edit_moves_the_fault_to_the_reworked_board():
    by = {f["key"]: f["state"] for f in st.Store.load(REFRESHED).findings}
    assert by[LAMP.format(fx.LAMPFIX, "PB4")] == "raised"
    assert not any(k.startswith("pin-label-vs-net|" + fx.BASE + "|") for k in by)


def test_a_rule_that_could_not_run_is_listed(store):
    skipped = next(f for f in store.findings if f["rule"] == "bridge:lamp-period-vs-requirement")
    assert skipped["state"] == "not-run" and "proposed" in skipped["reason"] and "sides" not in skipped


def test_no_rule_asserts_from_a_proposed_side(store):
    by = rerun(store, lambda f: f["limit:lps22hb:scl-frequency"].update(prov="proposed"))
    row = by[SPEED.format(fx.BASE)]
    assert row["state"] == "not-run" and row["reason"] == "rests on a proposed fact: limit:lps22hb:scl-frequency; if it holds, the two disagree"
    assert [s["fact"] for s in row["sides"]] == ["use:app:periph:I2C1#speed", "limit:lps22hb:scl-frequency"]
    by = rerun(store, lambda f: f["bom:hull:R7"].update(prov="proposed"))
    assert by[R7.format(fx.BASE)]["state"] == "not-run"
    by = rerun(store, lambda f: f["use:app:pin:PB3#function"].update(prov="proposed"))
    assert by[LAMP.format(fx.BASE, "PB3")]["state"] == "not-run"


def test_a_limit_is_judged_only_where_its_part_is_fitted(store):
    by = rerun(store, lambda f: f["part:hull:U4"]["v"].update(fitted=False))
    row = by[f"bridge:temperature-floor|{fx.BASE}|bridge:temperature-floor"]
    assert row["state"] == "not-run" and row["reason"] == f"no fitted part of type:lps22hb in {fx.BASE}"
    assert not any(k.startswith("bridge:bus-speed-vs-device-limit|" + fx.BASE) and r["state"] == "raised" for k, r in by.items())


def test_a_side_with_no_fact_is_not_a_pass(store):
    by = rerun(store, lambda f: f["req:REQ-12"].update(status="gap", gap={"reason": "the PRD page is missing"}))
    row = by[f"bridge:temperature-floor|{fx.BASE}|bridge:temperature-floor"]
    assert row["state"] == "not-run" and row["reason"] == "a side holds no fact: b"


def test_a_disagreement_that_goes_away_leaves_no_row(store):
    by = rerun(store, lambda f: f["bom:hull:R7"]["v"].update(value=Q("330 Ohm")))
    assert not any(k.startswith("bom-vs-schematic:value") for k in by)


def test_the_comparators():
    assert rules.compare("equals", Q("2 Hz"), Q("2000 mHz")) is True
    assert rules.compare("equals", Q("13.2 A"), Q("12.9 A"), "0.01") is False
    assert rules.compare("equals", Q("13.2 A"), Q("12.9 A"), "0.05") is True
    assert rules.compare("at-most", Q("8 MHz"), Q("2.048 MHz")) is False
    assert rules.compare("at-least", Q("2.5 us"), Q("4 us")) is False
    assert rules.compare("multiple-of", Q("6150 mV"), Q("100 mV")) is False
    assert rules.compare("multiple-of", Q("6200 mV"), Q("100 mV")) is True
    assert rules.compare("within", Q("3.3 V"), {"min": Q("1.7 V"), "max": Q("3.6 V")}) is True
    assert rules.compare("within", Q("3.3 V"), {"max": Q("3 V")}) is False
    assert rules.compare("same-text", "BSN20BK", "bsn20-bk") is True
    assert rules.compare("at-most", Q("8 MHz"), Q("2 V")) is None
    assert rules.compare("at-most", "fast", Q("2 V")) is None
    assert rules.compare("within", Q("3.3 V"), {}) is None


def test_a_finding_goes_stale_with_its_own_premises(store):
    marks = st.finding_marks(store, fx.EDIT["versions"])
    assert marks[LAMP.format(fx.BASE, "PB3")] == {"mark": "stale", "files": fx.EDIT["paths"]}
    assert marks[LAMP.format(fx.LAMPFIX, "PB3")]["mark"] == "stale"
    assert marks[R7.format(fx.BASE)] == {"mark": "fresh", "files": []}
    assert marks[SPEED.format(fx.BASE)] == {"mark": "stale", "files": fx.EDIT["paths"]}
    assert marks[FLOOR.format(fx.BASE)]["mark"] == "fresh"
    assert marks[RATE.format(fx.BASE)]["mark"] == "stale"
    moved = st.finding_marks(store, {"src:doc:lps22hb-datasheet": fx.version("Rev 8")})
    assert moved[FLOOR.format(fx.BASE)] == {"mark": "stale", "files": ["hardware/datasheets/lps22hb.pdf"]}
    assert all(m["mark"] == "fresh" for m in st.finding_marks(store, {}).values())
