from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import jsonschema
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import multichannel_synth as mc  # noqa: E402

from embarch_atlas import addresses, smartpdf as sp  # noqa: E402
from embarch_atlas.common import read_json, write_json  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def nl(tmp_path_factory):
    pdf = mc.build(tmp_path_factory.mktemp("mc") / "valves.pdf")
    out, _bom = sp.parse(pdf, "M", "valves.pdf")
    return out


def net_of(nl: dict, pid: str) -> str:
    ref, pin = sp.split_pin_id(pid, nl["components"])
    return nl["components"][ref]["pins"][pin]["net"]


def test_bus_members_are_nets_and_the_bus_is_not(nl):
    assert net_of(nl, "U7-30") == "LED0"
    assert nl["nets"]["LED0"]["pins"] == ["D10-1", "U7-30"]
    assert nl["nets"]["LED2"]["sheets"] == ["Ctrl", "Panel", "Top"]
    assert not [n for n in nl["nets"] if "[" in n]
    assert all(p["net"] for c in nl["components"].values() for p in c["pins"].values())


def test_each_channel_port_joins_its_bus_member_on_the_parent(nl):
    for k in mc.CHANNELS:
        on = net_of(nl, f"U7-{mc.ON_PIN[k]}")
        assert on == f"VLV_ON{k}"
        assert nl["nets"][on]["pins"] == [f"R12.{k}-1", f"U7-{mc.ON_PIN[k]}"]
        assert nl["nets"][on]["aliases"] == [f"VLV_ON.{k}"]
        assert net_of(nl, f"U7-{mc.SENSE_PIN[k]}") == net_of(nl, f"R13.{k}-2") == f"VLV_SENSE{k}"


def test_a_shared_entry_joins_every_channel_to_one_parent_net(nl):
    fault = nl["nets"][net_of(nl, "U7-20")]
    assert net_of(nl, "U7-20") == "VLV_FAULT"
    assert fault["pins"] == ["K5-2", "K6-2", "K7-2", "R30-1", "U7-20"]
    assert fault["aliases"] == ["VLV_FAULT.1", "VLV_FAULT.2", "VLV_FAULT.3"]


def test_channel_copies_stay_distinct_parts_and_nets(nl):
    comps = nl["components"]
    assert [r for r in comps if r.startswith("Q4")] == ["Q4.1", "Q4.2", "Q4.3"]
    assert {comps[f"Q4.{k}"]["mpn"] for k in mc.CHANNELS} == {"NMOS-SOT23X"}
    assert comps["Q4.2"]["pins"]["1"]["net"] == "NetQ4.2_1" and nl["nets"]["NetQ4.2_1"]["auto"]
    assert [net_of(nl, f"Q4.{k}-3") for k in mc.CHANNELS] == ["VLV_DRV.1", "VLV_DRV.2", "VLV_DRV.3"]
    assert comps["K6"]["sheets"] == ["Valve2"]
    assert nl["nets"]["+12V"]["pins"] == ["D3.1-2", "D3.2-2", "D3.3-2"]


def test_channel_sheets_say_which_channel_they_are(nl):
    assert nl["sheets"]["Valve2"]["channel"] == {"of": "Valve", "index": 2, "tag": ".2"}
    assert "channel" not in nl["sheets"]["Ctrl"]
    assert not [i for i in nl["issues"] if "no partner" in i or i.startswith("channel")]


def test_without_the_repeat_text_the_channel_ports_stay_unjoined(tmp_path):
    out, _ = sp.parse(mc.build(tmp_path / "v.pdf", top_words=[]), "M", "v.pdf", geometry=False)
    assert net_of(out, "U7-10") == "VLV_ON1" and out["nets"]["VLV_ON1"]["pins"] == ["U7-10"]
    assert sum("no partner" in i for i in out["issues"]) == 9


def test_page_repeats_reads_the_symbol_range_and_the_repeated_entries():
    symbols, entries = sp.page_repeats(["Repeat(Valve,1,3)", "Repeat(VLV_ON)", "VLV_FAULT", "Repeat(x y)"])
    assert symbols == {"Valve": (1, 3)} and entries == {"VLV_ON"}


def test_channel_tag_needs_every_port_to_carry_it():
    assert sp.channel_tag(["A.3", "B.3"], 3, "Ch3") == ".3"
    assert sp.channel_tag(["A_Ch3", "B_Ch3"], 3, "Ch3") == "_Ch3"
    assert sp.channel_tag(["A.3", "B"], 3, "Ch3") is None


def sheets_for_links(top_buses: dict, top_nets: dict) -> dict:
    ch = {"page": 2, "parent": "Top", "components": {}, "buses": {}, "ports": ["EN.1", "OK.1"],
          "nets": {"EN.1": {"pins": ["R1.1-1"], "port_names": ["EN.1"]}, "OK.1": {"pins": ["R2.1-1"], "port_names": ["OK.1"]}}}
    top = {"page": 1, "parent": None, "components": {}, "ports": [], "buses": top_buses, "nets": top_nets}
    return {"Top": top, "Ch1": ch}


def test_an_entry_with_no_bus_or_net_on_the_parent_is_an_issue():
    sheets = sheets_for_links({"EN[1..4]": ["EN1", "EN2", "EN3", "EN4"]}, {})
    issues: list[str] = []
    chans = sp.read_channels(sheets, {"Top": ({"Ch": (1, 2)}, {"EN"})}, issues)
    assert issues == ["channel Ch2 of Repeat(Ch,1,2) on sheet Top is not in the outline"]
    assert sp.channel_links(sheets, chans, issues) == []
    assert issues[1:] == ["channel Ch1: repeated entry EN meets no bus EN[..] of 2 members on sheet Top, so net EN.1 joins nothing there",
                          "channel Ch1: entry OK is no net on sheet Top, so net OK.1 joins nothing there"]
    assert sp.classify_issue(issues[1], {"Ch1": {"page": 2}})["kind"] == "channel-unjoined"


def test_a_channel_whose_ports_share_no_suffix_is_an_issue():
    sheets = sheets_for_links({}, {})
    sheets["Ch1"]["ports"] = ["EN.1", "OK"]
    issues: list[str] = []
    assert sp.read_channels(sheets, {"Top": ({"Ch": (1, 1)}, set())}, issues) == {}
    assert issues == ["channel Ch1: its ports share no channel suffix, so none joins the parent sheet"]


@pytest.mark.parametrize("ref", ["C140", "Q4.2", "R12.3", "U1_A", "TP3.12", "C1.CH2"])
def test_a_channel_suffix_is_a_reference(ref):
    assert addresses.REF.match(ref)
    assert addresses.well_formed(f"hw:M:{ref}")


@pytest.mark.parametrize("ref", ["4R", "Q4.", "Q4.2.1", "Q4-2", ".2"])
def test_what_is_not_a_reference(ref):
    assert not addresses.REF.match(ref)


def test_the_readers_that_split_a_reference_take_a_channel_suffix():
    from embarch_atlas import claims, derive, graph, mapq, violation, walks

    assert walks.PAD_NAME.match("M:R12.3-1").groups() == ("M", "R12.3", "1")
    assert walks.TP.match("hw:M:TP3.2") and derive.RESISTOR.match("hw:M:R12.3")
    assert violation.PAD_RE.match("M:Q4.2-3").groups() == ("M", "Q4.2", "3")
    assert graph.BOARD_KEY.search("netlist M:Q4.2-3 on VLV_DRV.2").groups() == ("M", "Q4.2", "3")
    assert claims.CAPACITOR.match("C41.3")
    assert mapq.entity_of({"key": "M:Q4.2"}, {"M"}) == "hw:M:Q4.2"


def nb_with(tmp_path: Path, nl: dict) -> Path:
    from test_join import make_project
    from test_no_board import write_toml

    ad, _ = make_project(tmp_path)
    shutil.rmtree(ad / "atlases")
    write_toml(ad, "no_board = true")
    write_json(ad / "boards" / "M" / "netlist.json", nl)
    return ad


def test_the_graph_of_a_multichannel_board_passes_the_schema(nl, tmp_path):
    from test_join import run_join
    from test_no_board import build_nb

    ad = nb_with(tmp_path, nl)
    out = build_nb(ad)
    run_join(ad, out)
    g = read_json(out / "graph.json")
    v = jsonschema.Draft202012Validator(read_json(REPO / "schemas" / "graph.schema.json"))
    assert [e.message[:160] for e in v.iter_errors(g)][:5] == []
    ids = {n["id"] for n in g["nodes"]}
    assert {"hw:M:Q4.1", "hw:M:Q4.2", "hw:M:Q4.3"} <= ids
    pins = {p["name"]: p for p in read_json(out / "pins.json")["pins"] if p["key"].startswith("M:U7-")}
    assert pins["PB2"]["net"] == "VLV_ON3"
    assert re.search(r"\| PB2 \|.*\| VLV_ON3 \| M:R12\.3-1 ", (out / "pins.md").read_text())
