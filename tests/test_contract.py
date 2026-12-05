from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

REPO = Path(__file__).resolve().parents[1]
SCHEMAS = REPO / "schemas"
PL1 = REPO / "tests" / "fixtures" / "pl1"
BOARD = "main"
PROPOSED_PROV = {"deterministic", "llm-unverified"}
TOP_LEVEL_FEATURES = range(5, 13)
SCHEMA_1_TOP = ["atlas", "vocab", "layout", "clusters", "nodes", "edges", "nets", "problems", "counts", "docs"]
SCHEMA_1_VOCAB = ["layers", "kinds", "status", "edges", "symbols"]
SCHEMA_1_LAYOUT = ["scene_w", "depth", "stub", "font", "pitch", "bands"]
SCHEMA_1_PART = ["id", "layer", "kind", "label", "status", "x", "y", "cluster", "board", "ref", "sym_kind", "sym", "pages"]


def load(path: Path):
    return json.loads(path.read_text())


def validator(name: str) -> jsonschema.Draft202012Validator:
    schema = load(SCHEMAS / f"{name}.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


@pytest.fixture(scope="module")
def pl1() -> dict:
    board = PL1 / "boards" / BOARD
    return {"netlist": load(board / "netlist.json"), "bom": load(board / "bom.json"), "geometry": load(board / "geometry.json"),
            "roles": load(board / "roles.json"), "groups": load(board / "groups.json"), "features": load(PL1 / "features.json"),
            "graph": load(PL1 / "graph.v2.json")}


def resolves(graph: dict, address: str) -> bool:
    kind, _, key = address.partition(":")
    if kind in ("hw", "pin", "periph", "code", "ext"):
        return any(n["id"] == address for n in graph["nodes"])
    if kind == "net":
        return key in graph["nets"]
    if kind == "pad":
        part, _, pin = key.rpartition("-")
        node = next((n for n in graph["nodes"] if n["id"] == f"hw:{part}"), None)
        return node is not None and any(pin in p["n"].split(",") for p in node["sym"]["pins"])
    if kind == "grp":
        return any(address == g["id"] or address in g.get("aliases", []) for g in graph["groups"])
    if kind == "feat":
        return any(address == f["id"] or address in f.get("aliases", []) for f in graph["features"])
    if kind in ("dt", "req"):
        return any(e["id"] == address for e in graph["entities"])
    if kind == "prob":
        return any(p["id"] == key for p in graph["problems"])
    if kind == "trail":
        return any(t["id"] == address for t in graph["trails"])
    return False


@pytest.mark.parametrize("schema,path", [
    ("roles", f"boards/{BOARD}/roles.json"), ("groups", f"boards/{BOARD}/groups.json"),
    ("features", "features.json"), ("graph", "graph.v2.json")])
def test_fixture_file_validates(schema, path):
    errors = sorted(validator(schema).iter_errors(load(PL1 / path)), key=lambda e: list(e.absolute_path))
    assert not errors, "\n".join(f"{list(e.absolute_path)}: {e.message[:200]}" for e in errors[:10])


def test_schemas_reject_a_proposed_item_that_claims_confirmation():
    groups = load(PL1 / "boards" / BOARD / "groups.json")
    draft = next(g for g in groups["groups"] if g["prov"] == "llm-unverified")
    draft["status"] = "confirmed"
    assert list(validator("groups").iter_errors(groups))
    features = load(PL1 / "features.json")
    features["features"][0]["prov"] = "deterministic"
    assert list(validator("features").iter_errors(features))
    roles = load(PL1 / "boards" / BOARD / "roles.json")
    next(iter(roles["roles"].values()))["prov"] = "engineer-confirmed"
    assert list(validator("roles").iter_errors(roles))


def test_board_inputs_are_the_size_the_rules_need(pl1):
    comps = pl1["netlist"]["components"]
    assert 60 <= len(comps) <= 150
    sheets_with_parts = {s for c in comps.values() for s in c["sheets"]}
    assert 4 <= len(sheets_with_parts) <= 7 and sheets_with_parts <= set(pl1["netlist"]["sheets"])
    assert {row["ref"] for row in pl1["bom"]} == set(comps)
    for name, net in pl1["netlist"]["nets"].items():
        for pin in net["pins"]:
            ref, _, num = pin.rpartition("-")
            assert comps[ref]["pins"][num]["net"] == name
    located = {p["part"] for page in pl1["geometry"]["pages"].values() for p in page["pins"].values()}
    assert located <= set(comps) and len(located) > len(comps) * 0.9


def test_roles_name_real_parts_and_nets(pl1):
    comps, nets = pl1["netlist"]["components"], pl1["netlist"]["nets"]
    for ref, role in pl1["roles"]["roles"].items():
        assert ref in comps
        assert role["of"] is None or role["of"] in comps
        assert role["net"] is None or role["net"] in nets
        assert role["cite"]["doc"] == f"sch:{BOARD}" and role["cite"]["p"] == comps[ref]["pages"][0]


def test_groups_file_cross_references(pl1):
    comps, nets = pl1["netlist"]["components"], pl1["netlist"]["nets"]
    feature_ids = {f["id"] for f in pl1["features"]["features"]}
    seen: dict[str, str] = {}
    ids = [g["id"] for g in pl1["groups"]["groups"]]
    aliases = [a for g in pl1["groups"]["groups"] for a in g.get("aliases", [])]
    assert len(set(ids + aliases)) == len(ids + aliases)
    for g in pl1["groups"]["groups"]:
        assert g["id"].startswith(f"grp:{BOARD}:")
        present = [m["ref"] for m in g["members"] if not m.get("missing")]
        assert present and set(present) <= set(comps)
        assert all(m["ref"] not in comps for m in g["members"] if m.get("missing"))
        assert set(g["anchors"]) <= set(present)
        for ref in present:
            assert ref not in seen, f"{ref} is in {seen.get(ref)} and {g['id']}"
            seen[ref] = g["id"]
        for port in g["ports"]:
            pins = {p.rpartition("-")[0] for p in nets[port["net"]]["pins"]}
            assert pins & set(present) and pins - set(present)
        for link in ([g["home"]] if g["home"] else []) + g["serves"]:
            assert link["feature"] in feature_ids
        assert g["home"] is None or g["home"]["feature"] not in {s["feature"] for s in g["serves"]}
        for m in g["members"]:
            role = m.get("role")
            assert role is None or ((role["of"] is None or role["of"] in comps) and (role["net"] is None or role["net"] in nets))


def test_features_file_cross_references(pl1):
    features = {f["id"]: f for f in pl1["features"]["features"]}
    assert len(features) == len(pl1["features"]["features"])
    for f in features.values():
        if f["parent"] is not None:
            assert features[f["parent"]]["parent"] is None
        for kind in ("modules", "dt", "requirements", "externals"):
            for link in f[kind]:
                assert resolves(pl1["graph"], link["id"]), link["id"]


def test_fixture_holds_every_state_the_map_draws(pl1):
    groups = {g["id"]: g for g in pl1["groups"]["groups"]}
    features = {f["id"]: f for f in pl1["features"]["features"]}
    for items in (groups.values(), features.values()):
        assert {"deterministic", "llm-unverified"} <= {i["prov"] for i in items if i["status"] == "proposed"}
        assert any(i["status"] == "confirmed" for i in items)
    assert any(g["status"] == "confirmed-members-changed" for g in groups.values())
    assert {"deterministic", "llm-unverified", "engineer-confirmed"} <= {m["prov"] for g in groups.values() for m in g["members"]}
    role_provs = {m["role"]["prov"] for g in groups.values() for m in g["members"] if "role" in m}
    assert {"llm-unverified", "engineer-confirmed"} <= role_provs and pl1["roles"]["roles"]
    assert any(g["home"] is None for g in groups.values())
    crystal = groups[f"grp:{BOARD}:hse-crystal"]
    assert crystal["home"]["feature"] == "feat:mcu-core" and [s["feature"] for s in crystal["serves"]] == ["feat:ble-link"]
    op_amp_homes = {g["home"]["feature"] for g in groups.values() for a in g["anchors"]
                    if pl1["netlist"]["components"][a]["mpn"] in ("OPA333", "MCP6001") and g["status"] != "proposed"}
    assert op_amp_homes == {"feat:ph-measurement", "feat:charging"}
    test_points = [r for r in pl1["netlist"]["components"] if r.startswith("TP")]
    assert len(test_points) >= 5 and all(pl1["roles"]["roles"][r]["kind"] == "test-point" for r in test_points)
    assert {f["kind"] for f in features.values()} == {"product", "commons"}
    assert any(f["parent"] for f in features.values())


def test_graph_keeps_what_a_schema_1_tab_reads(pl1):
    graph = pl1["graph"]
    assert all(k in graph for k in SCHEMA_1_TOP)
    assert all(k in graph["vocab"] for k in SCHEMA_1_VOCAB) and all(k in graph["layout"] for k in SCHEMA_1_LAYOUT)
    clusters = {c["id"] for c in graph["clusters"]}
    for n in graph["nodes"]:
        assert n["cluster"] in clusters and "x" in n and "y" in n
        if n["kind"] == "part":
            assert all(k in n for k in SCHEMA_1_PART) and "lab" in n["sym"]
            assert all(p["net"] is None or p["net"] in graph["nets"] for p in n["sym"]["pins"])
    ids = {n["id"] for n in graph["nodes"]}
    assert all(e["a"] in ids and e["b"] in ids for e in graph["edges"])
    assert all(i in ids for p in graph["problems"] for i in p["nodes"])


def test_graph_agrees_with_the_engineer_files(pl1):
    graph = pl1["graph"]
    file_groups = {g["id"]: g for g in pl1["groups"]["groups"]}
    assert set(file_groups) == {g["id"] for g in graph["groups"]}
    for g in graph["groups"]:
        src = file_groups[g["id"]]
        assert (g["status"], g["prov"], g["name"], g["home"]) == (src["status"], src["prov"], src["name"], src["home"])
        assert [m["id"] for m in g["members"]] == [f"hw:{BOARD}:{m['ref']}" for m in src["members"]]
        assert (g["confirm_cmd"] is None) == (g["status"] == "confirmed")
    file_features = {f["id"]: f for f in pl1["features"]["features"]}
    assert set(file_features) == {f["id"] for f in graph["features"]}
    for f in graph["features"]:
        homed = {g["id"] for g in file_groups.values() if g["home"] and g["home"]["feature"] == f["id"]}
        served = {g["id"] for g in file_groups.values() if any(s["feature"] == f["id"] for s in g["serves"])}
        assert {l["id"] for l in f["groups"]} == homed and {l["id"] for l in f["served_by"]} == served
        assert set(f["children"]) == {c["id"] for c in file_features.values() if c["parent"] == f["id"]}
        assert (f["confirm_cmd"] is None) == (f["status"] != "proposed")
    roles = pl1["roles"]["roles"]
    overrides = {m["ref"]: m["role"] for g in file_groups.values() for m in g["members"] if "role" in m}
    for n in graph["nodes"]:
        if n["kind"] != "part":
            continue
        want = overrides.get(n["ref"]) or roles.get(n["ref"])
        assert (n["role"] is None) == (want is None)
        if want:
            assert (n["role"]["kind"], n["role"]["text"], n["role"]["prov"]) == (want["kind"], want["text"], want["prov"])
        member_of = [g["id"] for g in graph["groups"] if any(m["id"] == n["id"] for m in g["members"])]
        assert member_of == ([n["group"]] if n["group"] else [])


def test_every_address_in_the_graph_resolves(pl1):
    graph = pl1["graph"]
    named: list[str] = []
    for g in graph["groups"]:
        named += g["anchors"] + [m["id"] for m in g["members"] if not m.get("missing")] + g["internal_nets"]
        named += [p["net"] for p in g["ports"]] + [t for p in g["ports"] for t in p["to"]]
        named += [l["feature"] for l in ([g["home"]] if g["home"] else []) + g["serves"]]
    for f in graph["features"]:
        named += f["children"] + ([f["parent"]] if f["parent"] else [])
        named += [l["id"] for k in ("groups", "served_by", "modules", "dt", "requirements", "externals") for l in f[k]]
    for n in graph["nodes"]:
        role = n.get("role")
        named += [x for x in ((role or {}).get("of"), (role or {}).get("net"), n.get("group")) if x]
        named += [l["id"] for l in n.get("features", [])]
    named += [f for e in graph["entities"] for f in e["features"]]
    named += [i for b in graph["boards"] for i in b["not_grouped"]]
    named += [i for p in graph["planes"] for i in p["moved"]]
    named += [i for plane in graph["map"]["pos"].values() for i in plane]
    named += [i for lens in graph["map"]["lenses"] for i in lens["marks"]]
    named += [i for link in graph["map"]["links"] for i in [link["a"], link["b"], *link["nets"]]]
    named += list(graph["why"]) + [r["target"] for rungs in graph["why"].values() for r in rungs if r.get("target")]
    named += [h["entity"] for t in graph["trails"] for h in t["hops"]]
    named += [i for p in graph["problems"] for i in p.get("marks", [])]
    missing = sorted({i for i in named if not resolves(graph, i)})
    assert not missing, missing[:20]
    assert resolves(graph, f"pad:{BOARD}:U4-1") and not resolves(graph, f"pad:{BOARD}:U4-99")
    assert resolves(graph, f"grp:{BOARD}:u4") and resolves(graph, "prob:M1") and not resolves(graph, "feat:nothing")


def inside(inner: dict, outer: dict) -> bool:
    return (inner["x"] >= outer["x"] and inner["y"] >= outer["y"]
            and inner["x"] + inner["w"] <= outer["x"] + outer["w"] and inner["y"] + inner["h"] <= outer["y"] + outer["h"])


def overlap(a: dict, b: dict) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def test_footprints_register_every_feature_and_group_once(pl1):
    graph = pl1["graph"]
    prints = graph["map"]["footprints"]
    by_id = {f["id"]: f for f in prints}
    assert len(by_id) == len(prints)
    wanted = {g["id"] for g in graph["groups"]} | {f["id"] for f in graph["features"]}
    assert wanted <= set(by_id) and set(by_id) - wanted == {"map:unassigned", f"map:not-grouped:{BOARD}"}
    floor = {"x": 0, "y": 0, "w": graph["map"]["w"], "h": graph["map"]["h"]}
    groups = {g["id"]: g for g in graph["groups"]}
    features = {f["id"]: f for f in graph["features"]}
    for fp in prints:
        assert inside(fp, by_id[fp["parent"]] if fp["parent"] else floor), fp["id"]
        if fp["kind"] == "group":
            home = groups[fp["id"]]["home"]
            assert fp["parent"] == (home["feature"] if home else "map:unassigned")
        if fp["kind"] == "feature":
            assert fp["parent"] == features[fp["id"]]["parent"]
    for parent in {fp["parent"] for fp in prints}:
        siblings = [fp for fp in prints if fp["parent"] == parent]
        assert not [(a["id"], b["id"]) for i, a in enumerate(siblings) for b in siblings[i + 1:] if overlap(a, b)]


def test_every_part_has_a_place_on_the_schematic_plane(pl1):
    graph = pl1["graph"]
    prints = {f["id"]: f for f in graph["map"]["footprints"]}
    pos = graph["map"]["pos"]["sch"]
    for n in graph["nodes"]:
        if n["kind"] != "part":
            continue
        at = pos[n["id"]]
        assert at["in"] == (n["group"] or f"map:not-grouped:{n['board']}")
        box = prints[at["in"]]
        assert 0 <= at["x"] <= box["w"] and 0 <= at["y"] <= box["h"]
        assert (n["x"], n["y"]) == (round(box["x"] + at["x"], 1), round(box["y"] + at["y"], 1))
    for g in graph["groups"]:
        box = prints[g["id"]]
        assert (g["layout"] == "page") == (g["page"] is not None)
        assert all(0 <= p["x"] <= box["w"] and 0 <= p["y"] <= box["h"] for p in g["ports"])
    assert {g["layout"] for g in graph["groups"]} == {"page", "packed"}


def test_levels_lenses_planes_and_warnings(pl1):
    graph = pl1["graph"]
    assert [l["id"] for l in graph["map"]["levels"]] == ["Z0", "Z1", "Z2", "Z3"]
    assert [p["id"] for p in sorted(graph["planes"], key=lambda p: p["order"])] == ["sch", "feat", "bind", "code", "prod"]
    assert [p["id"] for p in graph["vocab"]["planes"]] == ["sch", "feat", "bind", "code", "prod"]
    assert all(p["drawn"] == (p["stage"] == 1) for p in graph["planes"])
    lenses = {l["id"]: l for l in graph["map"]["lenses"]}
    assert set(lenses) == {"proposed", "not-grouped", "test-points"}
    assert all(l["count"] == len(l["marks"]) for l in lenses.values())
    proposed = {i["id"] for i in graph["groups"] + graph["features"] if i["status"] == "proposed"}
    assert proposed <= set(lenses["proposed"]["marks"])
    assert set(lenses["test-points"]["marks"]) == {n["id"] for n in graph["nodes"] if n.get("sym_kind") == "testpoint"}
    not_grouped = {i for b in graph["boards"] for i in b["not_grouped"]} | {g["id"] for g in graph["groups"] if g["home"] is None}
    assert set(lenses["not-grouped"]["marks"]) == not_grouped
    top_level = sum(1 for f in graph["features"] if f["parent"] is None)
    warned = any(w["code"] == "feature-count" for w in graph["map"]["warnings"])
    assert warned == (top_level not in TOP_LEVEL_FEATURES)
    assert set(graph["vocab"]["prov"]) == {"deterministic", "llm-unverified", "engineer-confirmed", "engineer-declared"}
    assert all(graph["vocab"]["prov"][p]["proposed"] == (p in PROPOSED_PROV) for p in graph["vocab"]["prov"])
    roles_used = {n["role"]["kind"] for n in graph["nodes"] if n.get("role")}
    assert roles_used <= set(graph["vocab"]["roles"])
    features = {f["id"] for f in graph["features"]}
    assert all(l["a"] in features and l["b"] in features and l["a"] != l["b"] and l["n"] == len(l["nets"]) for l in graph["map"]["links"])


def test_why_ladder_never_leaves_a_rung_blank(pl1):
    graph = pl1["graph"]
    wanted = {n["id"] for n in graph["nodes"] if n["kind"] == "part"} | {g["id"] for g in graph["groups"]} | {f["id"] for f in graph["features"]}
    assert wanted <= set(graph["why"])
    for entity, rungs in graph["why"].items():
        assert rungs and all(r["text"] for r in rungs)
        assert all(r["empty"] == (r.get("prov") is None and r.get("target") is None) or r["rung"] in ("role", "problem") for r in rungs), entity
    shunt = graph["why"][f"hw:{BOARD}:R17"]
    assert [r["rung"] for r in shunt][:3] == ["role", "group", "feature"] and shunt[-1]["target"] == "prob:M1"
