from __future__ import annotations

import json
import os

import jsonschema
import pytest

from embarch_atlas import flight

import pl1_flight_repo
import pl1_fw
from test_contract import PL1, SCHEMAS, load, resolves

LAYOUT = ("read", "ghosts", "hops", "strips", "near", "lens")
DT_LABELS = {lab for lab, _c, _p in pl1_fw.NODES.values()}


@pytest.fixture(scope="module")
def golden() -> dict:
    return load(PL1 / "flight.json")


@pytest.fixture(scope="module")
def v3() -> dict:
    return load(PL1 / "graph.v3.json")


def validator() -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(load(SCHEMAS / "flight.schema.json"))


def test_the_schema_is_valid_and_the_golden_validates(golden):
    jsonschema.Draft202012Validator.check_schema(load(SCHEMAS / "flight.schema.json"))
    errors = [f"{list(e.absolute_path)}: {e.message[:160]}" for e in validator().iter_errors(golden)]
    assert not errors, errors[:5]


def built(v3: dict, address: str) -> bool:
    if address.startswith("dt:") and address[3:] in DT_LABELS:
        return True
    return resolves(v3, address)


def test_every_address_resolves_in_the_graph_or_is_declared_in_flight_only(golden, v3):
    only = {g["id"] for g in golden["ghosts"]} | {r["id"] for r in golden["refs"]}
    for r in golden["refs"]:
        for e in r["entities"]:
            if e["change"] in ("added", "defined") or e["kind"] in ("activity", "kconfig"):
                assert e["id"] in only or e["kind"] == "kconfig" or e["class"] != "product", e["id"]
                assert not built(v3, e["id"]), f"{e['id']} is declared in flight only and exists in the build"
            else:
                assert built(v3, e["id"]) or e["id"] in only, e["id"]
            if e["feature"]:
                assert resolves(v3, e["feature"])
        for c in r["closes"]:
            assert resolves(v3, c["from"]) and resolves(v3, c["to"])
            assert c["chain"] in {x["id"] for x in v3["map"]["chains"]}
    strips = {s["id"] for s in golden["strips"]}
    for g in golden["ghosts"]:
        assert g["in"] in strips or resolves(v3, g["in"])
    for m in golden["marks"]:
        assert built(v3, m["id"]), m["id"]
    for k in golden["near"]:
        assert built(v3, k) or k in only, k
    assert all(a.startswith("act:flight:") for r in golden["refs"] for a in (e["id"] for e in r["entities"]) if a.startswith("act:"))


def test_the_golden_is_what_the_reader_writes_on_the_fixture_repository(tmp_path, golden):
    ad, atlas, _g, _shas = pl1_flight_repo.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas, now=golden["read"])
    assert not list(validator().iter_errors(doc))
    if os.environ.get("EMBARCH_ATLAS_UPDATE_GOLDEN"):
        (PL1 / "flight.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    assert {k: v for k, v in doc.items() if k not in LAYOUT} == {k: v for k, v in golden.items() if k not in LAYOUT}


def test_a_graph_carries_the_constant_flight_vocabulary(golden):
    assert flight.VOCAB["marks"] == {"pointer": "⇡", "hop": "⇢"} and "in-flight" in flight.VOCAB["states"]
    assert golden["lens"]["on"] and golden["hops"] and golden["hops"][0]["evidence"] == "link"
