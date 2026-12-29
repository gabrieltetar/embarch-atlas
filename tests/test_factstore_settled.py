"""An engineer's verdict on a draft, from the worklist to the store that is built next."""
from __future__ import annotations

import json

import pytest

import factstore_translation as tl
from embarch_atlas import relay
from embarch_atlas.factstore import readers
from embarch_atlas.factstore import store as st
from test_factstore_devparts import Boards
from test_factstore_hwconfigs import product

SAID = {"by": "Ada", "on": "2031-05-06", "text": "yes, seen on the bench"}
SHEET = {"src": "src:doc:top.schematic", "page": 2}


class Project:
    """The translated project, its stores beside it as a session sees them."""
    def __init__(self, tmp_path):
        self.t = tl.make(tmp_path)
        product(self.t)
        self.atlas, self.n = self.t["atlas"], 0
        self.store = self.built()

    def built(self) -> st.Store:
        said = self.atlas / "engineer" / "answers.jsonl"
        hardware = {**self.t["request"]["hardware"], **({"declarations": str(said)} if said.is_file() else {})}
        self.n += 1
        self.store = readers.build(self.t["roots"], {**self.t["request"], "hardware": hardware}, self.atlas / "states" / f"probe@{self.n}")
        assert st.check(self.store) == []
        return self.store

    def settle(self, claim: tuple[str, str, str] | None = None, verdict: str = "confirmed", **draft) -> str:
        if claim:
            draft["claim"] = dict(zip(("subject", "predicate", "object"), claim))
        ident = relay.draft(self.atlas, {"cites": [SHEET], "why": "the sheet draws it so", "by": "a model", **draft})
        relay.answer(self.atlas, {"kind": "draft", "draft": ident, "verdict": verdict, **SAID})
        return ident

    def listed(self) -> list[str]:
        rows = json.loads((self.store.root / readers.IMPORT).read_text())["unhomed"]
        return [r["field"] for r in rows if r["reader"] == "declarations"]


@pytest.fixture
def p(tmp_path) -> Project:
    return Project(tmp_path)


def test_a_confirmed_claim_is_a_fact_of_the_next_store_with_who_said_it_and_the_drafts_cites(p):
    ident = p.settle(("part:top:F1", "switches", "net:top:VBUS"))
    fact = p.built().get(f"rel:top:{ident}")
    assert fact["v"] == {"subject": "part:top:F1", "predicate": "switches", "object": "net:top:VBUS"}
    assert fact["prov"] == "engineer-confirmed" and SHEET in fact["cites"]
    assert (fact["basis"]["by"], fact["basis"]["on"], fact["basis"]["text"]) == tuple(SAID.values())
    assert p.listed() == []


def test_a_confirmed_member_joins_its_circuit_as_a_link_the_rules_take(p):
    held = next(f for f in p.store.select(kind="rel") if f["v"]["object"] == "part:top:F1")
    assert held["prov"] == "proposed"
    p.settle(("grp:top:sensor", "contains", "part:top:F1"))
    after = p.built().get(held["a"])
    assert after["v"] == held["v"] and after["prov"] == "engineer-confirmed"
    p.settle(("grp:top:clock", "contains", "part:top:Y1"))
    assert [f["prov"] for f in p.built().select(kind="rel") if f["v"]["subject"] == "grp:top:clock"] == ["engineer-confirmed"]


def test_a_confirmed_value_of_a_field_goes_into_it_before_anything_is_worked_out_from_it(p):
    assert "type" not in p.store.get("part:top:C1")["v"]
    p.settle(("part:top:C1", "is-a", "type:qx7781"))
    part = p.built().get("part:top:C1")
    assert (part["v"]["type"], part["prov"], part["basis"]["by"]) == ("type:qx7781", "engineer-confirmed", "Ada")
    drives = lambda: {f["v"]["object"] for f in p.store.select(kind="rel") if f["v"]["predicate"] == "drives" and f["v"]["subject"] == "part:top:U2"}
    assert drives() == {"net:top:SENSE"}
    p.settle(("pad:top:U2:1", "on-net", "net:top:SWO"))
    p.built()
    assert drives() == {"net:top:SWO"}


def test_a_refused_claim_is_no_longer_proposed(p):
    held = next(f for f in p.store.select(kind="rel") if f["v"]["object"] == "part:top:F1")
    p.settle(("grp:top:sensor", "contains", "part:top:F1"), "refused")
    p.settle(("feat:radio", "meets", "req:prd.sample-rate"), "refused")
    after = p.built()
    assert after.get(held["a"]) is None and after.get("feat:radio")["v"]["requirements"] == []


def test_a_verdict_with_no_place_in_the_store_is_listed_with_why(p):
    ident = p.settle(("part:top:F1", "switches", "net:top:VBUS"))
    lines = (p.atlas / "worklist.jsonl").read_text().splitlines()
    (p.atlas / "worklist.jsonl").write_text("".join(x + "\n" for x in lines if ident not in x))
    p.built()
    assert p.listed() == ["draft (not on the worklist)"]


def test_a_confirmed_bridge_is_judged_by_the_next_store(p):
    page = {"src": "src:doc:qx7781", "page": 4}
    src = next(s for s, x in p.store.sources.items() if x["kind"] == "document" and "qx7781" in s)
    page["src"] = src
    bridge = {"id": "supply-ceiling", "a": {"kind": "limit", "a": "limit:qx7781:qx7781.abs.VDD", "field": "v.max"}, "cmp": "at-least",
              "b": {"kind": "net", "a": "net:top:VCC", "field": "v.voltage"}, "why": "the supply", "reference": [page]}
    p.settle(bridge=bridge, cites=[page])
    fact = p.built().get("bridge:supply-ceiling")
    assert fact["prov"] == "engineer-confirmed" and fact["basis"]["text"] == SAID["text"]
    assert any(f["rule"] == "bridge:supply-ceiling" for f in p.store.findings) and p.listed() == []


def test_the_part_an_engineer_gives_a_device_stands_and_one_he_refuses_is_out():
    from embarch_atlas.factstore import devparts, settled
    from embarch_atlas.factstore.ledger import Ledger
    b = Boards()
    b.sensor("U3")
    rep = b.device("0x48")

    def said(part: str, confirmed: bool) -> settled.Settled:
        claim = {"subject": rep.replace("rep:", "dev:", 1), "predicate": "represents", "object": part}
        return settled.Settled({"id": "dr-1", "claim": claim}, confirmed, {**SAID, "src": "src:doc:kit-sheet"}, [{"src": "src:doc:kit-sheet", "page": 1}])

    def read(*rows) -> dict:
        store, L = b.store(), Ledger()
        devparts.write(L, store, store.manifest["images"][0], rows)
        return next(f for f in L.facts.values() if f["a"] == rep)
    assert read()["status"] == "gap"
    given = read(said("part:kit:U3", True))
    assert (given["v"]["part"], given["prov"], given["basis"]["by"]) == ("part:kit:U3", "engineer-confirmed", "Ada")
    assert read(said("part:kit:U3", False))["v"]["part"] == "part:kit:U2"
    assert "do not hold" in read(said("part:kit:U77", True))["gap"]["reason"]
