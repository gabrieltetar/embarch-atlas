import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import claims, graphpatch, graphview


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.fixture(scope="module")
def graph(built):
    at = Path(built["atlas_dir"]) / "atlases" / built["atlas"]
    return at, json.loads((at / "graph.json").read_text())


def test_every_edge_carries_its_predicate_and_the_claim_the_index_holds_for_it(graph):
    at, g = graph
    con = claims.connect(claims.db_path(at))
    held = {r["edge"]: r["claim"] for r in con.execute("SELECT edge, claim FROM edges")}
    con.close()
    assert g["edges"] and all(e.get("p") for e in g["edges"])
    assert {i: e.get("claim") for i, e in enumerate(g["edges"])} == held


def test_the_view_serves_predicates_and_a_style_for_every_edge(graph):
    _, g = graph
    styles = g["vocab"]["styles"]
    assert {e["p"] for e in g["edges"]} <= set(styles) and all(s["class"].startswith("k-") for s in styles.values())
    assert styles["on-net"]["class"] == "k-net" and "represents" in g["vocab"]["predicates"]


def test_the_walks_section_holds_a_chain_per_node_and_net_members(graph):
    _, g = graph
    w = g["walks"]
    assert set(w["chain"]) == {n["id"] for n in g["nodes"]}
    for nid, c in w["chain"].items():
        assert nid in c["on"] and all(0 <= i < len(g["edges"]) for i in c["eon"])
    some = next(k for k, v in w["members"].items() if v)
    assert all(m[0].startswith("hw:") and isinstance(m[1], int) for m in w["members"][some])


def test_a_chain_walk_follows_edges_and_stops_at_a_hub():
    g = {"vocab": {"layers": [{"id": "hw"}, {"id": "fw"}]},
         "nodes": [{"id": "hw:a", "kind": "part", "layer": "hw", "sym": {"pins": [{"net": "N1"}]}},
                   {"id": "pin:x", "kind": "pin", "layer": "hw"},
                   {"id": "periph:p", "kind": "periph", "layer": "fw"},
                   {"id": "code:d", "kind": "code", "layer": "fw"},
                   {"id": "hw:b", "kind": "part", "layer": "hw", "sym": {"pins": [{"net": "N1"}, {"net": "VDD"}]}}],
         "edges": [{"a": "hw:a", "b": "pin:x", "kind": "net"}, {"a": "pin:x", "b": "periph:p", "kind": "periph"},
                   {"a": "periph:p", "b": "code:d", "kind": "call"}],
         "nets": {"N1": {}, "VDD": {"rail": True}}}
    w = graphview.walks(g)
    assert w["chain"]["hw:a"]["on"] == ["hw:a", "periph:p", "pin:x"] and w["chain"]["hw:a"]["eon"] == [0, 1]
    assert w["neighbours"]["hw:a"] == ["hw:b"] and w["members"]["N1"] == [["hw:a", 0], ["hw:b", 0]]


def test_a_configuration_overlay_carries_its_own_walks(graph):
    _, g = graph
    full = copy.deepcopy(g)
    full["edges"] = full["edges"][1:]
    full = graphview.annotate(full)
    d = graphpatch.diff(g, full)
    assert "walks" in d["patch"]
    assert graphpatch.apply(copy.deepcopy(g), json.loads(json.dumps(d)))["walks"] == full["walks"]
