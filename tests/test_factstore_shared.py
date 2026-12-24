from __future__ import annotations

import copy

import factstore_fixture as fx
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
