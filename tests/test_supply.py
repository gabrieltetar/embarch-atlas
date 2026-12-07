from __future__ import annotations

import copy
from pathlib import Path

from embarch_atlas import features, groupfile, supply
from embarch_atlas.common import read_json, write_json

import pl1_fw
from test_confirmation import edit_netlist, run
from test_floorplan import BOARD, schema_errors

EXPECTED = {
    "net:main:VREF_RAW": {"source": "grp:main:u5", "source_pin": "U5-2", "covers": "net:main:VREF_2V5", "scope": "dedicated",
                          "to": "feat:ph-measurement", "prov": "llm-unverified"},
    "net:main:VDD_3V3": {"source": "grp:main:ldo-3v3", "source_pin": "U7-5", "covers": "net:main:VDD_ANA", "scope": "shared",
                         "to": None, "prov": "llm-unverified"},
    "net:main:VBAT": {"source": "grp:main:battery", "source_pin": None, "covers": "net:main:VBAT", "scope": None, "to": None, "prov": None},
}


def chain_of(atlas: Path) -> dict:
    return read_json(atlas / "chain.json")


def supplies(atlas: Path) -> dict[str, dict]:
    return {s["net"]: s for s in chain_of(atlas)["supplies"]}


def hold_u5(ad: Path) -> None:
    path = ad / "boards" / BOARD / "groups.json"
    doc = read_json(path)
    next(g for g in doc["groups"] if g["id"] == "grp:main:u5")["fields"] = {"name": "engineer-declared"}
    write_json(path, doc)


def test_the_supply_tree_matches_the_hand_written_table(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    hold_u5(ad)
    pl1_fw.map_step(ad, atlas)
    got = supplies(atlas)
    for net, want in EXPECTED.items():
        s = got[net]
        assert s["source"] == want["source"] and (s["source_pin"] or "").split(":")[-1] == (want["source_pin"] or ""), net
        assert want["covers"] in s["nets"], net
        if want["scope"]:
            assert (s["scope"], s["to"], s["prov"]) == (want["scope"], want["to"], want["prov"]), net
    assert "U5-2 pin OUT drives it" in got["net:main:VREF_RAW"]["basis"]
    assert not any(s["net"] in ("net:main:STAT_LED", "net:main:CHG_STAT_N", "net:main:PH_BUF", "net:main:ICHG_SENSE") for s in got.values())


def view(ad: Path, atlas: Path) -> tuple[dict, dict]:
    docs = {BOARD: groupfile.load(ad, BOARD)}
    fdoc = features.load(ad)
    features.overlay(docs, fdoc, features.read_chains(atlas))
    return docs, fdoc


def vref(J, docs, fdoc) -> dict:
    return next(s for s in supply.tree(J, docs, fdoc) if s["net"] == "net:main:VREF_RAW")


def test_an_ungrouped_consumer_makes_a_dedicated_supply_unknown_and_confirmed_homes_lift_the_prov(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    hold_u5(ad)
    pl1_fw.map_step(ad, atlas)
    J, _stamp, _pins, _code = pl1_fw.load(ad, atlas, "A")
    docs, fdoc = view(ad, atlas)
    assert vref(J, docs, fdoc)["scope"] == "dedicated"
    loose = copy.deepcopy(docs)
    rt1 = next(g for g in loose[BOARD]["groups"] if g["id"] == "grp:main:rt1")
    rt1["members"] = [m for m in rt1["members"] if m["ref"] != "RT1"]
    s = vref(J, loose, fdoc)
    assert s["scope"] == "unknown" and "RT1 is in no group" in s["basis"]
    firm = copy.deepcopy(docs)
    for g in firm[BOARD]["groups"]:
        if g.get("home"):
            g["home"]["prov"] = "engineer-confirmed"
        for m in g["members"]:
            m["prov"] = "engineer-confirmed"
    assert vref(J, firm, fdoc)["prov"] == "deterministic"


def test_a_signal_named_net_is_never_a_supply_even_as_two_power_ports(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.map_step(ad, atlas)
    J, _stamp, _pins, _code = pl1_fw.load(ad, atlas, "A")
    docs, fdoc = view(ad, atlas)
    for gid in ("grp:main:charger", "grp:main:mcu-core"):
        next(g for g in docs[BOARD]["groups"] if g["id"] == gid)["ports"].append({"net": "CHG_STAT_N", "dir": "power", "prov": "deterministic"})
    assert supply.signal_named("CHG_STAT_N") and supply.signal_named("LDO_EN") and not supply.signal_named("VDD_3V3")
    assert not any(s["net"] == "net:main:CHG_STAT_N" for s in supply.tree(J, docs, fdoc))


def add_boost(nl):
    c = copy.deepcopy(nl["components"]["U7"])
    c["parts"], c["mpn"] = ["U30"], "TPS61023"
    c["pins"] = {"1": {"name": "VIN", "net": "VBAT"}, "2": {"name": "SW", "net": "BOOST_SW"}, "3": {"name": "GND", "net": "GND"},
                 "4": {"name": "VOUT", "net": "VBOOST"}, "5": {"name": "FB", "net": "BOOST_FB"}}
    nl["components"]["U30"] = c
    for net, pins in (("BOOST_SW", ["U30-2"]), ("VBOOST", ["U30-4"]), ("BOOST_FB", ["U30-5"])):
        nl["nets"][net] = {"pins": pins, "sheets": ["Power"], "labels": 0, "ports": 0}
    nl["nets"]["VBAT"]["pins"].append("U30-1")


def test_a_boost_is_the_source_of_its_output_and_not_of_its_input(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    edit_netlist(ad, add_boost)
    pl1_fw.map_step(ad, atlas)
    got = supplies(atlas)
    assert got["net:main:VBOOST"]["source"] == "grp:main:u30"
    assert got["net:main:VBAT"]["source"] == "grp:main:battery"


def test_a_regulator_output_whose_datasheet_record_is_for_another_package_still_proves_the_source(monkeypatch):
    class Board:
        pin_name = {"U9-1": "VOUT"}

    class Join:
        boards = {"main": Board()}

        def is_ground(self, net):
            return net == "GND"

        def is_rail(self, board, net):
            return True

    pins = {"1V8": [{"kind": "part", "key": "U9-1", "ref": "U9", "pin_name": "GND", "rec": {"type": "ground", "flow": None, "name": "GND"}}],
            "GND": [{"kind": "part", "key": "U9-3", "ref": "U9", "pin_name": "GND", "rec": {"type": "ground", "flow": None, "name": "GND"}}]}
    monkeypatch.setattr(supply, "members", lambda J, board, net: pins[net])
    monkeypatch.setattr(supply, "_amplifier", lambda J, board, ref: False)
    got = supply._source_pins(Join(), "main", "1V8")
    assert [k for k, _w in got] == ["U9-1"] and "pin VOUT drives it" in got[0][1] and "another package" in got[0][1]
    assert supply._source_pins(Join(), "main", "GND") == []


def test_a_lone_connector_group_with_a_power_port_brings_the_supply_and_two_prove_nothing(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.map_step(ad, atlas)
    vbat = supplies(atlas)["net:main:VBAT"]
    assert vbat["source"] == "grp:main:battery" and vbat["source_pin"] is None
    assert "brings it onto the board through its connector" in vbat["basis"]
    path = ad / "boards" / BOARD / "groups.json"
    doc = read_json(path)
    probe = next(g for g in doc["groups"] if any(a.startswith("J") for a in g.get("anchors") or []) and g["id"] != "grp:main:battery")
    probe["ports"] = list(probe.get("ports") or []) + [{"net": "VBAT", "dir": "power", "prov": "engineer-declared"}]
    probe.setdefault("fields", {})["ports"] = "engineer-declared"
    write_json(path, doc)
    pl1_fw.map_step(ad, atlas)
    assert supplies(atlas)["net:main:VBAT"]["source"] is None


def test_peripherals_are_dedicated_or_shared_per_build(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    hold_u5(ad)
    pl1_fw.map_step(ad, atlas)
    per = {p["id"]: p for p in chain_of(atlas)["peripherals"]}
    assert per["periph:RADIO"]["scope"] == "dedicated" and per["periph:RADIO"]["features"][0]["id"] == "feat:ble-link"
    assert per["periph:SPI1"]["scope"] == "dedicated" and per["periph:SPI1"]["features"][0]["id"] == "feat:log-storage"
    assert per["periph:ADC1"]["scope"] == "shared"
    assert {f["id"] for f in per["periph:ADC1"]["features"]} >= {"feat:ph-measurement", "feat:charging"}
    assert per["periph:IWDG"]["scope"] == "none" and per["periph:RCC"]["scope"] == "none"
    g = pl1_fw.build(ad, atlas)
    assert not schema_errors(g)
    ble = next(f for f in g["features"] if f["id"] == "feat:ble-link")
    assert ble["peripherals"][0]["id"] == "periph:RADIO" and ble["peripherals"][0]["scope"] == "dedicated"
    u5 = next(x for x in g["groups"] if x["id"] == "grp:main:u5")
    assert u5["enables"] and u5["enables"][0]["to"] == "feat:ph-measurement" and u5["enables"][0]["scope"] == "dedicated"


def test_rule_derived_homes_and_links_never_reach_the_root_files_and_a_b_a_leaves_them_as_they_were(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_story = Path(__file__).parent / "fixtures" / "pl1" / "story.json"
    (ad / "story.json").write_bytes(pl1_story.read_bytes())
    pl1_fw.map_step(ad, atlas, "A")
    before = pl1_fw.root_bytes(ad)
    assert all(not g.get("home") or g["home"]["prov"] != "deterministic" for g in read_json(ad / "boards" / BOARD / "groups.json")["groups"])
    assert all((l["prov"] != "deterministic" or k not in features.DERIVED_KINDS) and "missing" not in l
               for f in read_json(ad / "features.json")["features"] for k in features.LINK_KINDS for l in f[k])
    chain_a = (atlas / "chain.json").read_bytes()
    pl1_fw.map_step(ad, atlas, "B")
    assert (atlas / "chain.json").read_bytes() != chain_a
    assert pl1_fw.root_bytes(ad) == before
    pl1_fw.map_step(ad, atlas, "A")
    assert pl1_fw.root_bytes(ad) == before and (atlas / "chain.json").read_bytes() == chain_a


def _nets(comps: dict) -> dict:
    nets: dict = {}
    for ref, c in comps.items():
        for num, p in c["pins"].items():
            if p["net"]:
                nets.setdefault(p["net"], {"pins": [], "sheets": ["S1"], "labels": 0, "ports": 0})["pins"].append(f"{ref}-{num}")
    for n in nets.values():
        n["pins"].sort()
    return nets


def test_a_rail_made_on_one_board_and_used_on_another_is_followed(tmp_path):
    from test_features import rebuild
    from test_join import make_project, run_join
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    m = read_json(ad / "boards" / "M" / "netlist.json")
    m["components"]["J1"]["pins"]["4"]["net"] = "VS"
    m["components"]["U9"] = {**copy.deepcopy(m["components"]["U2"]), "mpn": "LDO-SOT23", "parts": ["U9"],
                             "pins": {"1": {"name": "VIN", "net": "3V3"}, "2": {"name": "GND", "net": "GND"}, "3": {"name": "VOUT", "net": "VS"}}}
    m["nets"] = _nets(m["components"])
    write_json(ad / "boards" / "M" / "netlist.json", m)
    s = read_json(ad / "boards" / "S" / "netlist.json")
    s["components"]["J1"]["pins"]["3"]["net"] = "VS"
    s["components"]["U1"]["pins"]["C1"]["net"] = "VS"
    s["components"]["C1"]["pins"]["1"]["net"] = "VS"
    s["nets"] = _nets(s["components"])
    write_json(ad / "boards" / "S" / "netlist.json", s)
    rebuild(ad, atlas)
    assert run(ad, "declare-feature", "sensing", "--new", "--name", "Sensing") == 0
    assert run(ad, "declare-group", "S", "u1", "--home", "sensing") == 0
    rebuild(ad, atlas)
    vs = next(x for x in chain_of(atlas)["supplies"] if x["net"] == "net:M:VS")
    assert vs["source"] == "grp:M:u9" and "net:S:VS" in vs["nets"] and "grp:S:u1" in vs["consumers"]
    assert vs["scope"] == "dedicated" and vs["to"] == "feat:sensing"
    assert not any(c.startswith("grp:M:j1") for c in vs["consumers"])


def test_a_connector_proves_only_a_net_some_part_takes_power_from(monkeypatch):
    class Board:
        pin_name = {"U7-4": "VREF", "U3-1": "VIN", "U5-3": "VDD"}

    class Join:
        boards = {"main": Board()}

    pins = {"VREF": [{"kind": "part", "key": "U7-4", "rec": {"flow": None, "type": "analog", "name": "VREF"}}],
            "IN_BY_NAME": [{"kind": "part", "key": "U3-1", "rec": None}],
            "IN_BY_RECORD": [{"kind": "part", "key": "U5-3", "rec": {"flow": "sink", "type": "supply", "name": "VDD"}}]}
    monkeypatch.setattr(supply, "members", lambda J, board, net: pins[net])
    assert not supply._takes_power(Join(), "main", "VREF")
    assert supply._takes_power(Join(), "main", "IN_BY_NAME") and supply._takes_power(Join(), "main", "IN_BY_RECORD")


def test_a_declared_feed_names_its_group_as_the_source_and_a_proven_one_says_whether_it_agrees(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    write_json(ad / "boards" / "system.json", {"power_feeds": [
        {"net": "VBAT", "from": "grp:main:battery", "prov": "engineer-declared"},
        {"net": "VDD_3V3", "from": "grp:main:ldo-3v3", "prov": "engineer-declared"},
        {"net": "VREF_RAW", "from": "grp:main:charger", "prov": "engineer-declared"}]})
    pl1_fw.map_step(ad, atlas)
    got = supplies(atlas)
    assert got["net:main:VBAT"]["source"] == "grp:main:battery" and "by power_feeds" in got["net:main:VBAT"]["basis"]
    assert got["net:main:VDD_3V3"]["source"] == "grp:main:ldo-3v3"
    assert "power_feeds declares the same, grp:main:ldo-3v3" in got["net:main:VDD_3V3"]["basis"]
    assert got["net:main:VREF_RAW"]["source"] == "grp:main:u5"
    assert "power_feeds declares grp:main:charger instead" in got["net:main:VREF_RAW"]["basis"]


def test_a_buck_with_no_datasheet_sources_the_net_past_its_inductor_and_a_boost_input_is_never_its_output(monkeypatch):
    def part(key, name=None):
        return {"kind": "part", "key": key, "ref": key.split("-")[0], "pin_name": name, "rec": None}

    def series(key, ref, to_net, value="10uH"):
        return {"kind": "series", "key": key, "ref": ref, "to_net": to_net, "to_ground": False, "value": value}

    pins = {"VDD_3V3": [series("L3-2", "L3", "BUCK_SW"), part("U7-4", "VDD")],
            "BUCK_SW": [part("U4-8", "PH"), {"kind": "part", "key": "D10-1", "ref": "D10", "rec": None}, series("L3-1", "L3", "VDD_3V3")],
            "LAMP_RAIL": [part("U8-1", "OUT"), part("U9-7", "VIN"), series("L5-1", "L5", "LAMP_SW")],
            "LAMP_SW": [part("U9-1", "SW"), series("L5-2", "L5", "LAMP_RAIL")],
            "BB_SW2": [part("U2-9", "SW2"), part("Q4-5"), series("L1-2", "L1", "BB_SW1")],
            "BB_SW1": [part("U2-8", "SW1"), part("Q3-5"), series("L1-1", "L1", "BB_SW2")]}
    monkeypatch.setattr(supply, "members", lambda J, board, net: pins[net])
    got = supply._switcher_output(None, "main", "VDD_3V3")
    assert [k for k, _w in got] == ["U4-8"] and "power inductor L3" in got[0][1]
    assert supply._switcher_output(None, "main", "LAMP_RAIL") == []
    assert supply._switcher_output(None, "main", "LAMP_SW") == []
    assert supply._switcher_output(None, "main", "BB_SW2") == []


def test_a_connector_group_brings_only_a_net_one_of_its_connectors_is_on(monkeypatch):
    pins = {"PACK_SENSE": [{"kind": "series", "key": "R1-1", "ref": "R1", "to_net": "PACK_P", "to_ground": False, "value": "1"},
                           {"kind": "part", "key": "U1-5", "ref": "U1", "rec": None}],
            "PACK_P": [{"kind": "connector", "key": "J6-1", "ref": "J6"}],
            "DRV_VCC": [{"kind": "part", "key": "U39-5", "ref": "U39", "rec": None}, {"kind": "cap", "key": "C114-2", "ref": "C114"}]}
    monkeypatch.setattr(supply, "members", lambda J, board, net: pins[net])
    assert supply._connector_on(None, "main", "PACK_SENSE")
    assert not supply._connector_on(None, "main", "DRV_VCC")


def test_a_supply_question_offers_the_groups_that_may_make_it_and_the_answer_writes_the_feed(tmp_path):
    from types import SimpleNamespace
    from embarch_atlas import questions, storycli
    groups = {"grp:main:chg": ("main", {"id": "grp:main:chg", "name": "Battery charger", "members": []}),
              "grp:main:sw1": ("main", {"id": "grp:main:sw1", "name": "Input switch one", "members": []}),
              "grp:main:sw2": ("main", {"id": "grp:main:sw2", "name": "Input switch two", "members": []})}
    chain = {"supplies": [{"net": "net:main:VSYS", "source": None, "candidates": ["grp:main:chg"], "consumers": []},
                          {"net": "net:main:VBUS_SHARED", "source": None, "drivers": ["grp:main:sw1", "grp:main:sw2"],
                           "candidates": ["grp:main:sw1", "grp:main:sw2"], "consumers": []}]}
    F = SimpleNamespace(groups=groups, feats={}, chain=chain)
    qs = {q["id"]: q for q in questions.g6(F)}
    vsys = qs["q:supply:net:main:VSYS"]
    assert vsys["options"][0]["text"].startswith("Battery charger (grp:main:chg)")
    assert vsys["options"][0]["applies"] == ["feed net:main:VSYS=grp:main:chg"] and not vsys["options"][0]["recommended"]
    bus = qs["q:supply:net:main:VBUS_SHARED"]
    assert "several sources" in bus["ask"] and "grp:main:sw1, grp:main:sw2" in bus["fact"]
    assert any("shared bus" in o["text"] for o in bus["options"])
    ad = tmp_path / "atlas"
    (ad / "boards").mkdir(parents=True)
    write_json(ad / "boards" / "system.json", {"interfaces": [], "power_feeds": [{"net": "VSYS", "from": "grp:main:old"}]})
    entry = storycli.apply(ad, {"product": "demo", "tiers": {}, "chains": [], "history": []}, vsys, vsys["options"][0], None, "2026-01-02")
    feeds = read_json(ad / "boards" / "system.json")["power_feeds"]
    assert feeds == [{"board": "main", "net": "VSYS", "from": "grp:main:chg", "prov": "engineer-declared",
                      "basis": "answer q:supply:net:main:VSYS, 2026-01-02"}]
    assert entry["applied"] == ["feed net:main:VSYS=grp:main:chg"]
    assert read_json(ad / "boards" / "system.json")["interfaces"] == []


def _switch_board(far_fed: bool):
    from types import SimpleNamespace
    from embarch_atlas.join import Board
    parts = {"U7": {"A1": "LINK_BUS", "B2": "CONTACT_A"}, "U20": {"A1": "LINK_BUS", "B2": "CONTACT_B"},
             "U11": {"B2": "LINK_BUS", "A1": "CHG_IN"}, "J1": {"1": "CONTACT_A"}, "J6": {"1": "CONTACT_B"}}
    if far_fed:
        parts["U5"] = {"1": "CONTACT_A"}
    comps = {r: {"pins": {n: {"net": net, "name": None} for n, net in p.items()}} for r, p in parts.items()}
    J = SimpleNamespace(boards={"main": Board("main", {"components": comps, "nets": {}})}, is_ground=lambda n: n == "GND")
    rec = {("U7", "A1"): ("bidir", "VSYS"), ("U7", "B2"): ("bidir", "VBUS"), ("U20", "A1"): ("bidir", "VSYS"),
           ("U20", "B2"): ("bidir", "VBUS"), ("U11", "B2"): ("sink", "IN"), ("U11", "A1"): ("source", "OUT"), ("U5", "1"): ("source", "OUT")}

    def members(_J, board, net):
        B = J.boards[board]
        out = []
        for key, n in B.pin_net.items():
            if n != net:
                continue
            ref, num = key.rsplit("-", 1)
            if ref.startswith("J"):
                out.append({"key": key, "ref": ref, "kind": "connector"})
                continue
            flow, name = rec[(ref, num)]
            out.append({"key": key, "ref": ref, "kind": "part", "pin_name": name,
                        "rec": {"flow": flow, "dir": "power", "type": "power", "name": name}})
        return out
    return J, members


def test_a_bus_only_pass_through_switches_and_a_one_way_sink_touch_has_no_on_board_source(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from embarch_atlas import questions
    J, members = _switch_board(far_fed=False)
    monkeypatch.setattr(supply, "members", members)
    assert supply._bidir_pins(J, "main", "LINK_BUS", {}) == []
    assert supply._pass_through(J, "main", "LINK_BUS", {}) == ["U7-A1", "U20-A1"]
    assert supply._source_pins(J, "main", "LINK_BUS") == []
    rec = {"net": "net:main:LINK_BUS", "source": None, "pass_through": ["grp:main:u20", "grp:main:u7"], "onboard": False,
           "candidates": [], "consumers": []}
    q = questions.g6(SimpleNamespace(groups={}, feats={}, chain={"supplies": [rec]}))[0]
    assert q["ask"] == "main:LINK_BUS has no on-board source. Is that intended?"
    assert "pass-through switches" in q["fact"] and not any(o["applies"] and o["applies"][0].startswith("feed") for o in q["options"])
    assert questions.g6(SimpleNamespace(groups={}, feats={}, chain={"supplies": [dict(rec, off_board="engineer-declared")]})) == []
    from embarch_atlas import storycli
    ad = tmp_path / "atlas"
    (ad / "boards").mkdir(parents=True)
    storycli.apply(ad, {"product": "demo", "tiers": {}, "chains": [], "history": []}, q, q["options"][0], None, "2026-01-04")
    assert read_json(ad / "boards" / "system.json")["power_feeds"][0]["from"] == "off-board"
    J, members = _switch_board(far_fed=True)
    monkeypatch.setattr(supply, "members", members)
    assert [k for k, _w in supply._bidir_pins(J, "main", "LINK_BUS", {})] == ["U7-A1"]
    assert supply._pass_through(J, "main", "LINK_BUS", {}) == ["U20-A1"]


def test_a_shared_bus_answer_is_recorded_and_the_bus_is_not_asked_again(tmp_path):
    from types import SimpleNamespace
    from embarch_atlas import questions, storycli
    groups = {g: ("main", {"id": g, "name": g, "members": []}) for g in ("grp:main:sw1", "grp:main:sw2")}
    bus = {"net": "net:main:VBUS_SHARED", "source": None, "drivers": ["grp:main:sw1", "grp:main:sw2"],
           "candidates": ["grp:main:sw1", "grp:main:sw2"], "consumers": []}
    F = SimpleNamespace(groups=groups, feats={}, chain={"supplies": [bus]})
    q = questions.g6(F)[0]
    assert q["options"][0]["recommended"] and "shared bus" in q["options"][0]["text"]
    ad = tmp_path / "atlas"
    (ad / "boards").mkdir(parents=True)
    storycli.apply(ad, {"product": "demo", "tiers": {}, "chains": [], "history": []}, q, q["options"][0], None, "2026-01-03")
    assert read_json(ad / "boards" / "system.json")["power_feeds"][0]["from"] == "bus"
    F.chain["supplies"] = [dict(bus, bus="engineer-confirmed")]
    assert questions.g6(F) == []


def _passive_board(parts: dict[str, dict[str, str]], names: dict[str, str] | None = None):
    from types import SimpleNamespace
    from embarch_atlas.join import Board
    comps = {ref: {"pins": {num: {"net": net, "name": (names or {}).get(f"{ref}-{num}")} for num, net in pins.items()}}
             for ref, pins in parts.items()}
    return SimpleNamespace(boards={"main": Board("main", {"components": comps, "nets": {}})}, is_ground=lambda n: n == "GND")


def _members_of(J):
    def members(_J, board, net):
        B = J.boards[board]
        out = []
        for key, n in B.pin_net.items():
            if n != net:
                continue
            ref = key.rsplit("-", 1)[0]
            two = len(B.pins(ref)) == 2 and ref[0] in "RCL"
            other = next((B.net(k) for k in B.pins(ref) if k != key), None) if two else None
            out.append({"key": key, "ref": ref, "kind": "series" if two and ref[0] in "RL" else "part",
                        "to_net": other, "to_ground": other == "GND", "value": {"R5": "47k", "R6": "100k"}.get(ref),
                        "pin_name": B.pin_name.get(key), "rec": None})
        return out
    return members


def test_a_rail_fed_through_a_diode_or_a_pass_switch_and_a_divided_sense_are_traced(monkeypatch):
    J = _passive_board({"D4": {"1": "BUCK_IN", "2": "SYS_RAIL"}, "D7": {"1": "OR_RAIL", "2": "JACK_VBUS"},
                        "Q3": {"1": "OR_RAIL", "2": "OR_RAIL", "3": "GATE_N", "4": "BUCK_IN", "7": "BUCK_IN"},
                        "R5": {"1": "LAMP_FEED", "2": "BUCK_IN"}, "R6": {"1": "GND", "2": "LAMP_FEED"},
                        "U9": {"1": "SYS_RAIL", "2": "GND"}}, names={"U9-1": "VOUT"})
    monkeypatch.setattr(supply, "members", _members_of(J))
    fed = supply._fed_from(J, "main", "BUCK_IN", {})
    assert {(e["kind"], e["net"], e["through"]) for e in fed} == {("diode", "net:main:SYS_RAIL", "main:D4"),
                                                                    ("switch", "net:main:OR_RAIL", "main:Q3")}
    assert supply._fed_from(J, "main", "SYS_RAIL", {}) == []
    sense = supply._fed_from(J, "main", "LAMP_FEED", {})
    assert sense == [{"net": "net:main:BUCK_IN", "through": "main:R5", "kind": "divider", "to_ground": "main:R6", "ratio": 0.68}]
    assert "a sense of that rail, not a supply of its own" in supply._fed_text(sense[0])


def test_a_rail_made_through_a_gate_driven_fet_has_its_driver_as_the_source_and_a_converter_input_does_not(monkeypatch):
    J = _passive_board({"U2": {"24": "HD2", "22": "SYS_RAIL", "23": "SW_OUT"},
                        "Q2": {"1": "SW_OUT", "2": "SW_OUT", "4": "HD2", "5": "SYS_RAIL", "6": "SYS_RAIL"},
                        "U30": {"3": "SYS_RAIL", "8": "DR1", "2": "SW_IN"},
                        "Q10": {"1": "SW_IN", "4": "DR1", "5": "SYS_RAIL", "6": "SYS_RAIL"}},
                       names={"U2-24": "HDRV2", "U2-22": "VSYS", "U2-23": "SW2", "U30-3": "VIN", "U30-8": "DR1H", "U30-2": "SW1"})
    monkeypatch.setattr(supply, "members", _members_of(J))
    got = supply._gate_driven(J, "main", "SYS_RAIL")
    assert [k for k, _w in got] == ["U2-24"] and "drives Q2 onto it" in got[0][1]
    J2 = _passive_board({"U30": {"3": "SYS_RAIL", "8": "DR1"}, "Q10": {"1": "SW_IN", "4": "DR1", "5": "SYS_RAIL", "6": "SYS_RAIL"}},
                        names={"U30-3": "VIN", "U30-8": "DR1H"})
    monkeypatch.setattr(supply, "members", _members_of(J2))
    assert supply._gate_driven(J2, "main", "SYS_RAIL") == []
