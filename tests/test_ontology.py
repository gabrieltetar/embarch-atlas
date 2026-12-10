import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import graph, ontology, query


@pytest.fixture(scope="module")
def lumen(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


def test_the_ontology_file_is_valid_and_complete():
    assert ontology.validate() == []
    o = ontology.load()
    assert len(o["predicates"]) == 29 and len(o["walks"]) == 12
    measured = {p["name"] for p in o["predicates"] if p["measured"]}
    assert len(measured) == 26
    assert not {"serves", "fixed-by", "violates"} & set(ontology.predicates())


def test_every_drawing_edge_kind_maps_to_a_predicate():
    assert set(graph.EDGE_KINDS) == set(ontology.load()["edge_kinds"])
    assert all(ontology.edge_predicate(k) in ontology.predicates() for k in graph.EDGE_KINDS)


def test_every_relation_in_the_fixture_stores_maps_to_a_predicate(lumen):
    at = lumen["atlas_dir"] / "atlases" / lumen["atlas"]
    g = json.loads((at / "graph.json").read_text())
    kinds = {e.get("kind") for e in g.get("edges") or []}
    assert kinds and all(ontology.edge_predicate(k) for k in kinds), kinds
    preds = {p for v in ontology.load()["stores"].values() for p in v}
    assert preds <= set(ontology.predicates())
    counts = ontology.store_counts(lumen["atlas_dir"], at)
    assert counts["has-pin"] > 100 and counts["uses-pin"] == 16 and counts["documents"] > 100 and counts["mates"] == 1


def test_a_claim_outside_its_predicates_range_is_refused():
    ontology.check("on-net", "pad:main:U5-1", "net:main:VSYS")
    ontology.check("uses-pin", "dt:sns_switch#enable-gpios", "pin:P0.30")
    with pytest.raises(ontology.OutOfRange):
        ontology.check("on-net", "net:main:VSYS", "pad:main:U5-1")
    with pytest.raises(ontology.OutOfRange):
        ontology.check("serves", "hw:main:U5", "net:main:VSYS")
    with pytest.raises(ontology.OutOfRange):
        ontology.check("represents", "dt:imu", "net:main:3V3_SNS")


def test_the_lookup_prints_counts_walks_and_the_boundary(lumen):
    out = query.ontology(query.Atlas(lumen["atlas_dir"], lumen["atlas"]))
    assert out.startswith("src: ontology.toml")
    assert "29 predicates, 12 walks" in out and "power: which rail feeds this part" in out
    assert "Coverage boundary:" in out and "not populated here:" in out
    assert "uses-pin: dt|dtprop|periph -> pin; inverse pin-used-by; read; 16" in out and "on-bus: dt|hw|code -> dt|periph" in out
    assert "the `ontology` lookup" in (lumen["atlas_dir"] / "atlases" / lumen["atlas"] / "MAP.md").read_text()
