"""What the rules make of the public PL-1 board: a design with no fault in it, then the same with one fault at a time."""
from __future__ import annotations

import copy

import pytest

import pl1_store
from embarch_atlas.factstore import rules
from embarch_atlas.factstore import store as st

USE = "use:pl1:pin:{}#{}"


@pytest.fixture(scope="module")
def store(tmp_path_factory) -> st.Store:
    return pl1_store.with_firmware(pl1_store.build(tmp_path_factory.mktemp("pl1")))


def raised(store: st.Store, change=lambda by: None) -> dict[str, list[str]]:
    facts = copy.deepcopy(store.facts)
    change({f["a"]: f for f in facts})
    return {f["rule"]: f["subject"] for f in rules.run(st.Store(store.manifest, list(store.sources.values()), facts)) if f["state"] == "raised"}


def test_the_board_raises_nothing_and_every_rule_that_judged_nothing_says_why(store):
    found = rules.run(store)
    assert {f["state"] for f in found} == {"not-run"} and all(f["reason"] for f in found)
    assert {"bom-vs-schematic", "signal-vs-pad", "device-pin-vs-net", "device-vs-fitted", "pin-not-connected", "pin-label-vs-net"} == {r.rule for r in rules.RULES} - {f["rule"] for f in found}


def swapped(by):
    by[USE.format("PA6", "signal")]["v"]["value"], by[USE.format("PA5", "signal")]["v"]["value"] = "SPI1_SCK", "SPI1_MISO"


def unread(by):
    """Two links of this feature are only proposed, its requirement and the group of its second amplifier: here an engineer confirmed them."""
    amplifier = next(a for a, f in by.items() if f["kind"] == "grp" and "part:main:U8" in f["v"]["members"])
    by["feat:ph-measurement"]["v"].update(requirements=["req:PL-001"], groups=[amplifier])
    by[amplifier]["prov"] = "engineer-confirmed"
    for f in by.values():
        if f["kind"] == "rel" and f["v"]["predicate"] == "implemented-by":
            f["v"]["object"] = amplifier
    by[USE.format("PA0", "function")].update(status="absent", absent={"searched": [pl1_store.DTS]})


@pytest.mark.parametrize("change,rule", [
    (swapped, "signal-vs-pad"),
    (lambda by: by["dev:pl1:" + pl1_store.FLASH]["v"].update(select=by["use:pl1:pin:PA8#function"]["v"]["subject"]), "device-pin-vs-net"),
    (lambda by: by["part:main:U6"]["v"].update(fitted=False), "device-vs-fitted"),
    (lambda by: by[USE.format("PB2", "function")]["v"].update(label="stat-led"), "pin-label-vs-net"),
    (unread, "feature-no-code"),
])
def test_one_fault_is_raised_by_its_rule_alone(store, change, rule):
    assert list(raised(store, change)) == [rule]


def test_a_link_that_is_only_proposed_speaks_against_a_finding_and_never_for_one(store):
    def confirmed_but_for_a_link(by):
        unread(by)
        next(f for f in by.values() if f["kind"] == "rel" and f["v"]["predicate"] == "implemented-by")["v"]["object"] = "grp:main:swd"
    assert raised(store, confirmed_but_for_a_link) == {}


def test_a_link_the_engineer_confirmed_counts_as_one_of_the_feature(store):
    """The fault of the feature with no code, told by three links of their own instead of the feature's fields."""
    def linked(by):
        unread(by)
        amplifier = by["feat:ph-measurement"]["v"]["groups"].pop()
        by["feat:ph-measurement"]["v"]["requirements"] = []
        for f in by.values():
            if f["kind"] == "rel" and f["v"]["subject"] == "feat:ph-measurement":
                f["prov"] = "engineer-confirmed"
                f["v"]["object"] = amplifier if f["v"]["predicate"] == "implemented-by" else f["v"]["object"]
    assert raised(store, linked) == {"feature-no-code": ["feat:ph-measurement"]}
