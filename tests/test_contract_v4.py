from __future__ import annotations

import collections
import json

import pytest

from embarch_atlas import addresses, flow, graphpatch, planes

from test_contract import PL1, SCHEMAS, load, resolves, validator

LISTS = ("activities", "threads", "machines", "objects", "apis", "cards", "settings", "ifc", "modes")
NEW_KINDS = ("act", "thr", "sm", "st", "obj", "api", "cfg", "ifc", "mode")


@pytest.fixture(scope="module")
def v4() -> dict:
    return load(PL1 / "graph.v4.json")


def errors(doc: dict) -> list[str]:
    return [f"{list(e.absolute_path)}: {e.message[:200]}" for e in validator("graph").iter_errors(doc)]


def own_ids(g: dict) -> set[str]:
    out = {x["id"] for k in LISTS for x in g.get(k) or []}
    out |= {s["id"] for m in g.get("machines") or [] for s in m["states"]}
    out |= {a for x in g.get("activities") or [] for a in x.get("aliases") or []}
    return out


def plane_resolves(g: dict, addr: str, own: set[str]) -> bool:
    if addr.split(":", 1)[0] in NEW_KINDS:
        return addr in own
    return resolves(g, addr)


def addresses_in(g: dict) -> list[str]:
    out = []
    for a in g["activities"]:
        out += [a["id"], a["module"]] + a["reaches"] + a["sinks"] + a["states"] + ([a["thread"]] if a["thread"] else [])
        out += [c for b in a["bounded"] for c in b["candidates"]] + [b["api"] for b in a["bounded"]]
    for t in g["threads"]:
        out += [t["id"]] + t["activities"]
    for m in g["machines"]:
        out += [m["id"], m["module"]] + [s["id"] for s in m["states"]] + [x for s in m["states"] for x in s["starts"]]
    for o in g["objects"]:
        out += [o["id"]] + o["writers"] + o["readers"]
    for x in g["apis"]:
        out += [x["id"]] + x["devices"]
    for c in g["cards"]:
        out += [c["id"], c["module"]] + ([c["api"]] if c["api"] else [])
    for s in g["settings"]:
        out += [s["id"]] + s["gates"]
    for i in g["ifc"]:
        out += [i["id"]] + ([i["ext"]] if i["ext"] else [])
    for m in g["modes"]:
        out += [m["id"]] + ([m["state"]] if m["state"] else []) + m["requirements"]
    mp = g["map"]
    for plane in ("code", "bind"):
        out += list(mp["pos"].get(plane) or {})
    for row in mp["rows"]["code"].values():
        out += row["ids"] + [x for v in (row.get("folded") or {}).values() for x in v]
    for b in mp["blocks"]["code"].values():
        out += b["items"]
    for r in mp["routes"]["code"]:
        out += [r["of"]] + [h[k] for h in r["hops"] for k in ("from", "to")]
    for link in mp["plane_links"]["code"]:
        out += link["items"]
    return out


def test_the_hand_made_schema_4_graph_validates(v4):
    assert v4["schema"] == 4
    assert errors(v4) == []


def test_the_schema_3_and_2_fixtures_still_validate():
    assert errors(load(PL1 / "graph.v3.json")) == []
    assert errors(load(PL1 / "graph.v2.json")) == []


def test_every_address_the_planes_name_resolves(v4):
    own = own_ids(v4)
    bad = sorted({a for a in addresses_in(v4) if not plane_resolves(v4, a, own)})
    assert bad == []
    assert all(addresses.well_formed(a) for a in own)


def test_one_address_pattern_is_defined_once_and_referenced_everywhere():
    text = (SCHEMAS / "graph.schema.json").read_text()
    s = json.loads(text)
    pattern = s["$defs"]["address"]["pattern"]
    for kind in NEW_KINDS:
        assert f"|{kind}|" in pattern or pattern.endswith(f"|{kind}):.+$")
    assert text.count("(hw|net|pad|pin|periph|code|ext|grp|feat|dt|req|prob|trail") == 1
    assert text.count('"$ref": "#/$defs/address"') >= 13


def test_the_schema_has_no_loft_margin_need_or_proxies():
    s = json.loads((SCHEMAS / "graph.schema.json").read_text())
    map_props = s["properties"]["map"]["properties"]
    assert not {"need", "proxies"} & set(map_props)
    kinds = map_props["footprints"]["items"]["properties"]["kind"]["enum"]
    assert "strip" in kinds and not {"loft", "margin"} & set(kinds)


def test_a_driver_card_is_a_device_so_two_devices_of_one_driver_are_two_cards(v4):
    by_mod = collections.defaultdict(list)
    for c in v4["cards"]:
        by_mod[c["module"]].append(c)
    two = [cs for cs in by_mod.values() if len(cs) > 1]
    assert two, "the fixture holds a driver with two devices"
    pos, bind = v4["map"]["pos"]["code"], v4["map"]["pos"]["bind"]
    for cs in two:
        assert len({c["id"] for c in cs}) == len(cs) and all(c["id"].startswith("dt:") for c in cs)
        assert len({pos[c["id"]]["in"] for c in cs}) == len(cs)
    for c in v4["cards"]:
        assert pos[c["id"]]["in"] == c["in"]
        if c["id"].startswith("dt:"):
            assert bind[c["id"]]["in"] == pos[c["id"]]["in"]
        else:
            assert c["id"] == c["module"]
    fps = {f["id"]: f for f in v4["map"]["footprints"]}
    assert all(fps[c["in"]]["kind"] in ("group", "periph") for c in v4["cards"])


def test_every_feature_tile_has_one_strip_and_its_rows_sit_in_it(v4):
    fps = {f["id"]: f for f in v4["map"]["footprints"]}
    strips = [f for f in fps.values() if f["kind"] == "strip"]
    tiles = [f for f in fps.values() if f["kind"] == "feature"]
    assert sorted(s["parent"] for s in strips) == sorted(t["id"] for t in tiles)
    for s in strips:
        t = fps[s["parent"]]
        assert t["x"] <= s["x"] and s["x"] + s["w"] <= t["x"] + t["w"] + 0.5 and t["y"] <= s["y"] <= t["y"] + t["h"]
    rows = v4["map"]["rows"]["code"]
    pos = v4["map"]["pos"]["code"]
    for fid, row in rows.items():
        assert row["strip"] == "strip:" + fid[5:]
        assert row["shown"] + row["more"] == len(row["ids"])
        for i in row["ids"][:row["shown"]]:
            assert pos[i]["in"] == row["strip"]
        s = fps[row["strip"]]
        for i in row["ids"][:row["shown"]]:
            assert pos[i]["y"] + pos[i]["h"] <= s["h"] + 0.5


def test_flow_cover_and_lane_hops_are_served(v4):
    covered = [f for f in v4["features"] if "flow_cover" in f]
    assert covered and all(set(f["flow_cover"]) == {"entries", "unresolved_indirect", "bounded"} for f in covered)
    lane = v4["map"]["lanes"][0]
    assert {h["code"] for h in lane["hops"]} == {"closed", "break", "not-traced"}
    assert all(0 <= h["i"] < len(lane["marks"]) for h in lane["hops"])


def test_a_bounded_call_is_never_a_route(v4):
    vias = {h["via"] for r in v4["map"]["routes"]["code"] for h in r["hops"]}
    assert "bounded" not in vias and vias <= {"entry", "call", "api", "msg", "callback"}
    bounded = [a for a in v4["activities"] if a["bounded"]]
    assert bounded and all(b["n"] == len(b["candidates"]) >= 2 for a in bounded for b in a["bounded"])


def test_vocab_reach_is_the_flow_words_and_product_never_says_runs(v4):
    words = planes.vocab()
    assert {k: v["name"] for k, v in words["reach"].items()} == flow.REACH_WORDS
    assert words["reach"]["product"]["name"] == "reached from a product entry"
    assert set(words["trigger"]) == set(flow.TRIGGER)
    for k in ("reach", "via", "trigger", "break", "hop", "disclaimer"):
        assert v4["vocab"][k] == words[k]
    text = json.dumps(words).lower()
    assert not any(w in text for w in (" runs", "is used", "active"))


def test_activity_names_fit_24_characters_and_a_rename_keeps_an_alias(v4):
    assert all(len(a["name"]) <= flow.SHORT_NAME_MAX for a in v4["activities"])
    assert any(a.get("aliases") for a in v4["activities"])
    over = json.loads(json.dumps(v4))
    over["activities"][0]["name"] = "x" * 25
    assert errors(over)


def test_every_new_address_kind_has_a_form_and_a_home_plane():
    samples = {"act": "act:ph-sample", "thr": "thr:ph_sample", "sm": "sm:pl1_sm", "st": "st:pl1_sm:LOGGING",
               "obj": "obj:msgq:ph_readings", "api": "api:adc_driver_api", "cfg": "cfg:PH_LOGGER", "ifc": "ifc:gatt:pl1_log_svc",
               "mode": "mode:logging"}
    for kind, addr in samples.items():
        assert addresses.well_formed(addr), addr
        assert addresses.plane_of(addr) in ("code", "bind", "prod")
    assert addresses.plane_of("cfg:a-lab") is None and addresses.well_formed("cfg:a-lab")
    assert not addresses.well_formed("act:Ph_Sample") and not addresses.well_formed("obj:bogus:x")
    assert addresses.plane_of("hw:main:U1") == "sch" and addresses.plane_of("feat:x") == "feat"


def test_every_new_section_has_a_patch_kind_and_a_configuration_patch_still_applies(v4):
    assert set(v4) <= set(graphpatch.SECTION_KIND)
    other = json.loads(json.dumps(v4))
    other["cards"][0]["reach"] = "bench-only"
    other["activities"].append(dict(other["activities"][0], id="act:extra", name="extra"))
    other["map"]["rows"]["code"]["feat:ph-measurement"]["count"] = "4 · 2 !"
    patch = graphpatch.diff(v4, other)
    assert {"cards", "activities", "map"} <= set(patch["patch"])
    got = graphpatch.apply(v4, patch)
    assert json.dumps(got, ensure_ascii=False) == json.dumps(other, ensure_ascii=False)
