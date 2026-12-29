from __future__ import annotations

import json
import tomllib

import pytest

import factstore_fixture as fx
import factstore_translation as tl
from embarch_atlas.factstore import formats, readers, rules, vocab
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.ledger import Ledger
from test_factstore_contract import mutated

STORE = fx.STORES / fx.STORE_NAME
REL = "rel:hull:j3-drives-mast-wake"


@pytest.fixture(scope="module")
def store() -> st.Store:
    return st.Store.load(STORE)


def test_the_predicate_list_agrees_with_the_fields_that_state_it():
    assert vocab.data_errors() == []
    for name, p in vocab.predicates().items():
        assert set(p) == {"domain", "range", "inverse", "writer"} and all(p.values()), name


@pytest.mark.parametrize("change, message", [
    (lambda c: c["predicates"].pop("on-net"), "a field states on-net, which is not in the list"),
    (lambda c: c["predicates"]["on-net"].update(domain=["pin"]), "on-net: the domain is pin and the fields state it from pad"),
    (lambda c: c["predicates"]["on-net"].update(range=["wire"]), "on-net: wire is not a kind"),
    (lambda c: c["predicates"]["on-net"].update(writer=[]), "on-net: no writer"),
    (lambda c: c["predicates"]["on-net"].update(inverse="calls"), "calls names two relations"),
], ids=["missing", "domain", "range", "writer", "inverse"])
def test_a_bad_row_of_the_predicate_list_is_named(monkeypatch, change, message):
    data = tomllib.loads(st.DATA.read_text())
    change(data)
    st.field_type.cache_clear()
    monkeypatch.setattr(st, "contract", lambda: data)
    try:
        assert message in vocab.data_errors()
    finally:
        st.field_type.cache_clear()


def test_a_fact_states_its_claims(store):
    def said(address):
        return {tuple(c) for c in vocab.claims(store.get(address))}
    assert ("pad:hull:U1:55", "on-net", "net:hull:SENSE_INT") in said("pad:hull:U1:55")
    v = store.get(REL)["v"]
    assert said(REL) == {(v["subject"], v["predicate"], v["object"])}
    call = store.by_kind["call"][0]
    asked = {**call, "v": {**call["v"], "to": "symb:app:lamp_on"}}      # the kind's `subject` field: its function calls, not the call
    assert (call["v"]["caller"], "calls", "symb:app:lamp_on") in vocab.claims(asked)


def test_a_claim_outside_the_vocabulary_is_not_a_fact_and_is_logged():
    L = Ledger()
    kept = L.fact("pad:hull:U1:2", {"part": "part:hull:U1", "number": "2", "net": "part:hull:U2"})
    assert kept["v"] == {"part": "part:hull:U1", "number": "2", "net": None} and st.fact_key(kept) in L.facts
    L.fact("rel:hull:x", {"subject": "net:hull:A", "predicate": "decouples", "object": "part:hull:C1"})
    L.fact("rel:hull:y", {"subject": "part:hull:C1", "predicate": "feeds-power", "object": "net:hull:A"})
    assert list(L.facts) == [st.fact_key(kept)]
    rows = {r["claim"]["predicate"]: r for r in L.refused_rows()}
    assert set(rows) == {"on-net", "decouples", "feeds-power"} and all(r["writer"] == "board" for r in rows.values())
    assert rows["on-net"]["claim"] == {"subject": "pad:hull:U1:2", "predicate": "on-net", "object": "part:hull:U2"}
    assert rows["feeds-power"]["reasons"] == ["'feeds-power' is not a predicate of the contract"]
    assert len(rows["decouples"]["reasons"]) == 2


def test_a_store_keeps_the_log_of_what_it_refused(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    readers.build(t["roots"], t["request"], tmp_path / "clean")
    assert not (tmp_path / "clean" / st.REFUSED).exists()
    real = readers.import_hardware

    def with_one_more(L, *a, **k):
        out = real(L, *a, **k)
        L.fact("rel:top:odd", {"subject": "part:top:U1", "predicate": "admires", "object": "net:top:VDD"})
        return out
    monkeypatch.setattr(readers, "import_hardware", with_one_more)
    made = readers.build(t["roots"], t["request"], tmp_path / "store")
    [row] = st.read_jsonl(tmp_path / "store" / st.REFUSED)
    assert row["claim"]["predicate"] == "admires" and formats.errors("refused", row) == []
    assert st.check(made) == [] and made.get("rel:top:odd") is None


@pytest.mark.parametrize("change, message", [
    (lambda by: by[REL]["v"].update(predicate="admires"), "'admires' is not a predicate of the contract"),
    (lambda by: by[REL]["v"].update(predicate="contains"), "is outside the domain of contains (grp)"),
    (lambda by: by[REL]["v"].update(subject="pad:hull:U1:55", predicate="on-net", object="net:hull:LAMP_EN"), "on-net has a field of its own"),
    (lambda by: by["pad:hull:U1:55"]["v"].update(net="part:hull:U1"), "net 'part:hull:U1' is not an address of net"),
], ids=["unknown predicate", "outside the domain", "a field states it", "outside the range"])
def test_the_check_refuses_a_claim_outside_the_vocabulary(store, change, message):
    assert any(message in e for e in mutated(store, lambda m, s, by, f, d: change(by)))


def test_the_check_refuses_a_claim_whose_plane_no_writer_of_it_read(store):
    def change(m, s, by, f, d):
        for r in m["readers"]:
            if r["name"] == "board":
                r["name"] = "guesser"
    assert "on-net claims of the board plane: none of its writers (board) is a listed reader of that plane" in mutated(store, change)


def test_the_check_names_every_kind_a_source_held_and_the_store_lost(store):
    assert fx.watched(store) == {"part", "pad", "bom", "call", "limit"}


def test_a_source_that_truly_has_none_passes_and_coverage_must_say_how_many_were_read(store):
    assert {"kind": "limit", "of": "src:doc:iec-60529", "records": 0} in store.manifest["read"] and st.check(store) == []

    def forget(m, s, by, f, d):
        m["read"] = [r for r in m["read"] if r["kind"] != "pad"]
    assert "coverage pad of board:hull: nothing says how many records its sources held" in mutated(store, forget)


def keys(store: st.Store) -> set[str]:
    return {f["key"] for f in rules.run(store)}


def renamed(store: st.Store, old: str, new: str) -> st.Store:
    text = json.dumps([store.manifest, list(store.sources.values()), store.facts]).replace(f"net:hull:{old}", f"net:hull:{new}")
    m, s, f = json.loads(text)
    for x in f:
        if x["a"] == f"net:hull:{new}":
            x["v"]["name"] = new
    return st.Store(m, s, f, [])


def test_renaming_a_net_moves_no_finding_key(store):
    assert any("net:hull:LAMP_EN" in f["premises"] for f in store.findings if f["state"] != "not-run")
    assert keys(renamed(store, "LAMP_EN", "LAMP-EN")) == keys(store)


def test_a_finding_about_a_net_is_keyed_by_its_first_pad_so_a_rename_keeps_it(store):
    def about_a_net(s, config):
        [net] = [f for f in s.by_kind["net"] if f["a"] in ("net:hull:LAMP_EN", "net:hull:LAMP-EN")]
        side = rules.side(net, "x")
        return [rules.evaluation("invented", None, [net["a"]], [side, side], True, None, [net])], []
    first, second = ({f["key"] for f in rules.run(s, (about_a_net,))} for s in (store, renamed(store, "LAMP_EN", "LAMP-EN")))
    assert first == second and all("|pad:hull:" in k for k in first)


def test_a_key_is_the_rule_the_configuration_and_the_addresses(store):
    for f in store.findings:
        assert f["key"] == "|".join((f["rule"], f["config"], ",".join(f["subject"])))
        assert not any(a.startswith("net:") for a in f["subject"])
    fixed = next(f for f in store.findings if f["state"] == "fixed")
    before = next(f for f in store.findings if f["rule"] == fixed["rule"] and f["config"] == fx.BASE)
    assert before["subject"] == fixed["subject"] and before["state"] == "raised"
