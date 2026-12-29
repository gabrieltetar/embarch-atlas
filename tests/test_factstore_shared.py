from __future__ import annotations

import copy

import factstore_fixture as fx
from embarch_atlas.factstore import rules
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.ledger import Ledger

STORE = fx.STORES / fx.STORE_NAME
UARTE_CLOCK = "use:radio:periph:UARTE0#clock"


def test_the_ledger_writes_a_not_applicable_chip_use_row_the_contract_accepts():
    store = st.Store.load(STORE)
    held = store.get(UARTE_CLOCK)
    L = Ledger()
    row = L.na(UARTE_CLOCK, held["v"], held["na"]["reason"], held["premises"], "img:radio")
    assert row == held and L.facts[st.fact_key(row)] is row
    facts = [row if f["a"] == UARTE_CLOCK else f for f in copy.deepcopy(store.facts)]
    assert st.check(st.Store(store.manifest, list(store.sources.values()), facts, store.findings)) == []
    pinned = L.na("use:radio:pin:P0.17#pull", {"aspect": "pin", "subject": "pin:nrf52832:P0.17", "setting": "pull", "basis": "read",
                                              "how": "init-code"}, "a supply pin", ["pin:nrf52832:P0.17"], "img:radio", ["src:fw:radio/Makefile"])
    assert pinned["deps"] == ["src:fw:radio/Makefile"] and pinned["status"] == "na" and "prov" not in pinned


def test_two_chip_use_lines_of_one_pin_with_the_same_label_give_two_findings_keyed_by_their_addresses():
    store = st.Store.load(STORE)
    facts = copy.deepcopy(store.facts)
    direction = next(f for f in facts if f["a"] == "use:app:pin:PB3#direction")
    direction["v"]["label"] = "lamp_en"
    found = rules.run(st.Store(store.manifest, list(store.sources.values()), facts))
    keys = sorted(f["key"] for f in found if f["rule"] == rules.PIN_LABEL and f["config"] == fx.BASE)
    assert keys == [f"pin-label-vs-net|{fx.BASE}|use:app:pin:PB3#{s}" for s in ("direction", "function")]


def test_a_bridge_whose_pattern_binds_one_pair_twice_gives_one_finding_with_both_paths_as_premises():
    store = st.Store.load(STORE)
    facts = copy.deepcopy(store.facts)
    dev = next(f for f in facts if f["a"] == f"dev:app:{fx.BARO_NODE}")
    twin = copy.deepcopy(dev)
    twin["a"] = f"dev:app:{fx.BARO_NODE}-twin"
    rep = copy.deepcopy(next(f for f in facts if f["a"] == f"rep:app:{fx.BARO_NODE}"))
    rep.update(a=rep["a"] + "-twin", v=dict(rep["v"], dev=twin["a"]))
    facts += [twin, rep]
    found = rules.run(st.Store(store.manifest, list(store.sources.values()), facts))
    rows = [f for f in found if f["rule"] == "bridge:bus-speed-vs-device-limit" and f["config"] == fx.BASE]
    assert [(r["state"], r["subject"]) for r in rows] == [("raised", ["limit:lps22hb:scl-frequency", "use:app:periph:I2C1#speed"])]
    assert {dev["a"], twin["a"]} <= set(rows[0]["premises"])


def test_an_exists_bridge_keys_each_path_its_side_a_bound():
    store = st.Store.load(STORE)
    facts = copy.deepcopy(store.facts)
    bridge = next(f for f in facts if f["a"] == "bridge:sense-line-is-configured")
    bridge["v"]["via"] = [{"kind": "part", "where": {"a": {"var": "$part"}}}]
    bridge["v"]["a"]["bind"] = {"$pin": "v.chip_pin", "$part": "v.part"}
    found = rules.run(st.Store(store.manifest, list(store.sources.values()), facts))
    rows = [f for f in found if f["rule"] == "bridge:sense-line-is-configured" and f["state"] == "raised"]
    assert rows and all("part:hull:U1" in r["subject"] and "bridge:sense-line-is-configured" in r["subject"] for r in rows)
