from __future__ import annotations

import copy

import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import rules
from embarch_atlas.factstore import store as st

Q = st.quantity
STORE = fx.ROOT / "store"
REFRESHED = fx.ROOT / "store-refreshed"
LAMP = "pin-label-vs-net|{}|net:hull:LAMP_EN,pin:stm32g071.{}"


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
        f"bom-vs-schematic|{fx.BASE}|part:hull:R7": "raised",
        f"bridge:i2c-speed-vs-baro|{fx.BASE}|limit:lps22hb:scl-frequency,prop:app:i2c1#clock-frequency": "raised",
        f"bridge:lamp-period-vs-requirement|{fx.BASE}|bridge:lamp-period-vs-requirement": "not-run",
        f"bridge:lamp-rate-remark|{fx.BASE}|remark:app:app/src/beacon.c#L27,use:app:periph.TIM3#frequency": "raised",
        f"bridge:temperature-floor|{fx.BASE}|limit:lps22hb:operating-temperature,req:REQ-12": "raised",
        LAMP.format(fx.BASE, "PB3"): "raised",
    }
    pairs = {f["pair"] for f in store.findings if f["state"] == "raised"}
    assert pairs == {"schematic-schematic", "firmware-reference", "firmware-firmware", "design-schematic", "schematic-firmware"}


def test_a_raised_finding_carries_two_cited_sides_and_its_weakest_provenance(store):
    for f in store.findings:
        if f["state"] != "raised":
            continue
        a, b = f["sides"]
        assert a["fact"] != b["fact"] and a["value"] != b["value"]
        for side in (a, b):
            fact = store.get(side["fact"], f["config"])
            assert side["cites"] == fact["cites"] and side["side"] == st.contract()["sides"][fact["plane"]]
        assert f["prov"] != "proposed"
    speed = next(f for f in store.findings if f["rule"] == "bridge:i2c-speed-vs-baro")
    assert [s["value"] for s in speed["sides"]] == [Q("1 MHz"), Q("400 kHz")]
    assert speed["prov"] == "llm-verified" and speed["premises"] == ["bridge:i2c-speed-vs-baro"] and speed["image"] == "img:app"
    pin = next(f for f in store.findings if f["key"] == LAMP.format(fx.BASE, "PB3"))
    assert [s["side"] for s in pin["sides"]] == ["firmware", "schematic"] and pin["sides"][1]["value"] == ["pin:stm32g071.PB4"]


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
    row = by[f"bridge:i2c-speed-vs-baro|{fx.BASE}|limit:lps22hb:scl-frequency,prop:app:i2c1#clock-frequency"]
    assert row["state"] == "not-run" and row["reason"] == "a side is proposed"
    by = rerun(store, lambda f: f["bom:hull:R7"].update(prov="proposed"))
    assert by[f"bom-vs-schematic|{fx.BASE}|part:hull:R7"]["state"] == "not-run"
    by = rerun(store, lambda f: f["use:app:pin.PB3#function"].update(prov="proposed"))
    assert by[f"pin-label-vs-net|{fx.BASE}|pin:stm32g071.PB3"]["state"] == "not-run"


def test_a_limit_is_judged_only_where_its_part_is_fitted(store):
    by = rerun(store, lambda f: f["part:hull:U4"]["v"].update(fitted=False))
    row = by[f"bridge:i2c-speed-vs-baro|{fx.BASE}|bridge:i2c-speed-vs-baro"]
    assert row["state"] == "not-run" and row["reason"] == f"no fitted part of type:lps22hb in {fx.BASE}"


def test_a_side_with_no_fact_is_not_a_pass(store):
    by = rerun(store, lambda f: f["req:REQ-12"].update(status="gap", gap={"reason": "the PRD page is missing"}))
    row = by[f"bridge:temperature-floor|{fx.BASE}|bridge:temperature-floor"]
    assert row["state"] == "not-run" and row["reason"] == "a side holds no fact: b"


def test_a_disagreement_that_goes_away_leaves_no_row(store):
    by = rerun(store, lambda f: f["bom:hull:R7"]["v"].update(value=Q("330 Ohm")))
    assert not any(k.startswith("bom-vs-schematic") for k in by)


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
    assert marks[LAMP.format(fx.BASE, "PB3")] == {"mark": "stale", "files": [fx.EDIT["path"]]}
    assert marks[LAMP.format(fx.LAMPFIX, "PB3")]["mark"] == "stale"
    assert marks[f"bom-vs-schematic|{fx.BASE}|part:hull:R7"] == {"mark": "fresh", "files": []}
    assert marks[f"bridge:i2c-speed-vs-baro|{fx.BASE}|limit:lps22hb:scl-frequency,prop:app:i2c1#clock-frequency"]["mark"] == "fresh"
    assert marks[f"bridge:lamp-rate-remark|{fx.BASE}|remark:app:app/src/beacon.c#L27,use:app:periph.TIM3#frequency"]["mark"] == "stale"
    moved = st.finding_marks(store, {"src:doc:lps22hb-datasheet": fx.version("Rev 8")})
    assert moved[f"bridge:temperature-floor|{fx.BASE}|limit:lps22hb:operating-temperature,req:REQ-12"] == {
        "mark": "stale", "files": ["hardware/datasheets/lps22hb.pdf"]}
    assert all(m["mark"] == "fresh" for m in st.finding_marks(store, {}).values())
