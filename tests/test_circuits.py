from __future__ import annotations

import sys
from pathlib import Path

import pytest

from embarch_atlas import circuits, join, roles

sys.path.insert(0, str(Path(__file__).parent))
from pl1_board import copy_pl1, pl1_view  # noqa: E402


@pytest.fixture(scope="module")
def pl1(tmp_path_factory):
    ad = copy_pl1(tmp_path_factory.mktemp("pl1"))
    V = pl1_view(ad)
    R = roles.board_roles(V)
    res = circuits.candidate_groups(V, R)
    return V, R, res, {d.key: d for d in res["groups"]}


def test_group_keys_are_the_first_anchor_in_lower_case(pl1):
    _V, _R, _res, G = pl1
    assert {"u1", "u2", "u4", "u7", "y1", "y2", "rt1", "d4", "ant1", "j3"} <= set(G)
    assert all(circuits.slug(k) == k for k in G)


def test_satellites_follow_their_role(pl1):
    _V, _R, _res, G = pl1
    assert set(G["u4"].members) == {"U4", "R17", "R18", "R19", "R20", "R21", "C22", "TP4"}
    assert set(G["y1"].members) == {"Y1", "C28", "C29"}
    assert set(G["rt1"].members) == {"RT1", "R7", "C8"}
    assert set(G["ant1"].members) == {"ANT1", "C31", "C32", "L3", "L4", "TP8"}
    assert G["u4"].members["R17"].startswith("role: shunt")


def test_an_led_the_mcu_drives_is_its_own_group(pl1):
    _V, _R, res, G = pl1
    assert set(G["d4"].members) == {"D4", "R25"}
    assert res["group_of"]["D3"] == "u2"


def test_private_net_joins_anchors_on_one_sheet_and_the_mcu_joins_nothing(pl1):
    V, _R, res, G = pl1
    assert set(G["u3"].anchors) == {"U3", "U8", "J4"}
    assert any(b.startswith("private net") for b in G["u3"].basis)
    assert G["u1"].anchors == ["U1"] and "U1" in res["hubs"]
    for d in res["groups"]:
        assert len({V.parts[r].sheet for r in d.anchors}) == 1


def test_test_points_sit_in_their_net_group(pl1):
    _V, _R, res, _G = pl1
    assert res["group_of"]["TP4"] == "u4"
    assert res["group_of"]["TP6"] == "u7"
    assert "TP7" not in res["group_of"]


def test_ports_carry_a_direction_where_pins_give_one(pl1):
    _V, _R, _res, G = pl1
    ports = {p["net"]: p["dir"] for p in G["u4"].ports}
    assert ports["ICHG_SENSE"] == "out"
    assert ports["VDD_3V3"] == "power"
    assert "ISENSE_INN" in G["u4"].internal
    assert all(p["prov"] == "deterministic" for p in G["u4"].ports)


def test_every_part_is_in_at_most_one_group(pl1):
    V, _R, res, _G = pl1
    seen = [r for d in res["groups"] for r in d.members]
    assert len(seen) == len(set(seen))
    assert set(seen) | set(res["not_grouped"]) == set(V.parts)


def _board(comps: dict) -> roles.BoardView:
    nets: dict[str, list[str]] = {}
    for ref, c in comps.items():
        for num, p in c["pins"].items():
            nets.setdefault(p["net"], []).append(f"{ref}-{num}")
    nl = {"board": "T", "components": comps, "nets": {n: {"pins": p} for n, p in nets.items()}, "sheets": {}}
    J = join.Join(Path("/nonexistent"), Path("/nonexistent"), {"T": join.Board("T", nl)}, {"uses": [], "nodes": {}}, {},
                  join.Docs(Path("/nonexistent")), [], {}, [], None, "T:U1")
    return roles.BoardView(J, "T", {}, {})


def _c(value, pins, mpn=None, sheet="S"):
    return {"mpn": mpn, "value": value, "pages": [1], "sheets": [sheet],
            "pins": {str(k): {"name": n, "net": net} for k, (n, net) in pins.items()}}


def test_repeated_circuits_are_noted_not_templated():
    comps = {"U1": _c(None, {1: ("VDD", "3V3"), 2: ("GND", "GND"), 3: ("PA0", "CH1_OUT"), 4: ("PA1", "CH2_OUT")}, "MCU0")}
    for ch, sheet in (("1", "Channel 1"), ("2", "Channel 2")):
        comps[f"U{ch}0"] = _c(None, {1: ("V+", "3V3"), 2: ("IN+", f"CH{ch}_IN"), 3: ("OUT", f"CH{ch}_OUT"), 4: ("V-", "GND")},
                             "OPA1", sheet)
        comps[f"C{ch}0"] = _c("100n", {1: (None, "3V3"), 2: (None, "GND")}, sheet=sheet)
        comps[f"R{ch}0"] = _c("10k", {1: (None, f"CH{ch}_IN"), 2: (None, "GND")}, sheet=sheet)
    V = _board(comps)
    R = roles.board_roles(V)
    G = {d.key: d for d in circuits.candidate_groups(V, R)["groups"]}
    assert G["u10"].template == G["u20"].template and G["u10"].template.startswith("tpl:opa1-")
    assert (G["u10"].instance, G["u20"].instance) == ("1 of 2", "2 of 2")
    assert G["u1"].template is None
