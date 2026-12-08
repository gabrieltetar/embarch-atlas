from __future__ import annotations

import json
import random
from pathlib import Path

import jsonschema

from embarch_atlas import near
from embarch_atlas.common import read_json, write_json

import pl1_fw
from test_contract import SCHEMAS
from test_floorplan import BOARD, make_atlas, run_graph, schema_errors
from test_hearth import hearth, prints


def table(atlas: Path) -> dict:
    doc = read_json(atlas / "near.json")
    jsonschema.Draft202012Validator(read_json(SCHEMAS / "near.schema.json")).validate(doc)
    return doc


def test_every_pointer_resolves_and_every_move_mirrors(tmp_path):
    _ad, atlas, g = hearth(tmp_path)
    rows = table(atlas)["rows"]
    assert not near.mirror_errors(rows)
    known = set(rows) | {e["id"] for e in g["entities"]} | {n["id"] for n in g["nodes"]}
    for a, row in rows.items():
        for move in near.MOVES:
            for p in row[move]:
                assert p[0] in known or (p[0] is None and p[2] == near.BREAK_MARK and move in ("above", "below")), (a, move, p)
        for d in ("w", "e", "n", "s"):
            assert row[d] is None or row[d][0] in rows
    assert rows["product"]["down"][0][0] == "feat:ph-measurement"


def test_up_is_containment_and_follows_the_footprint_parent(tmp_path):
    _ad, atlas, g = hearth(tmp_path)
    rows = table(atlas)["rows"]
    for f in g["map"]["footprints"]:
        if f["id"] not in rows or (f["parent"] or "").startswith("map:"):
            continue
        want = f["parent"] or "product"
        assert rows[f["id"]]["up"][0][0] == want, f["id"]


def test_a_confirmed_group_behind_a_drafted_home_carries_the_draft_mark_and_orphans_have_no_tier(tmp_path):
    _ad, atlas, _g = hearth(tmp_path)
    rows = table(atlas)["rows"]
    flash = rows["grp:main:log-flash"]
    assert flash["mark"] == "" and flash["up"][0] == ["feat:log-storage", "Log storage", "?"]
    assert rows["grp:main:d4"]["at"]["tier"] is None and rows["grp:main:j5"]["at"]["tier"] is None
    assert rows["grp:main:probe-buffer"]["at"]["tier"] == "core" and rows["grp:main:probe-buffer"]["at"]["stage"] == "chain:ph#1"


def test_spatial_moves_follow_the_floor(tmp_path):
    _ad, atlas, _g = hearth(tmp_path)
    rows = table(atlas)["rows"]
    assert rows["grp:main:probe-buffer"]["e"][0] == "grp:main:gain-filter"
    assert rows["feat:ph-measurement"]["e"][0] == "feat:mcu-core"
    assert rows["feat:mcu-core"]["e"][0] == "feat:log-storage"
    assert rows["feat:mcu-core"]["s"][0] in ("feat:charging", "feat:power-tree", "feat:debug")
    assert rows[rows["feat:mcu-core"]["w"][0]]["e"][0] == "feat:mcu-core"
    assert rows["origin"]["at"]["grid"] == {"row": 0, "col": 0, "order": rows["origin"]["at"]["grid"]["order"], "zone": "origin"}
    assert rows["feat:ph-measurement"]["at"]["grid"]["col"] == -1 and rows["feat:log-storage"]["at"]["grid"]["col"] == 1


def test_peripheral_rows_have_their_feature_and_the_groups_their_pins_reach(tmp_path):
    _ad, atlas, _g = hearth(tmp_path)
    rows = table(atlas)["rows"]
    assert rows["periph:RADIO"]["up"][0][0] == "feat:ble-link"
    assert "grp:main:gain-filter" in [p[0] for p in rows["periph:ADC1"]["prev"]]
    assert rows["periph:ADC1"]["at"]["plane"] == "bind"


def test_the_two_copies_are_equal_after_a_relayout_and_two_runs_give_the_same_bytes(tmp_path):
    ad, atlas, g = hearth(tmp_path)
    assert g["near"] == table(atlas)["rows"]
    first = (atlas / "near.json").read_bytes()
    pl1_fw.build(ad, atlas)
    assert (atlas / "near.json").read_bytes() == first
    again = pl1_fw.build(ad, atlas, relayout=True)
    assert again["near"] == table(atlas)["rows"]


def synthetic_netlist(n_ics: int = 100, per_ic: int = 19) -> dict:
    rnd = random.Random(7)
    comps, nets = {}, {}

    def pin(ref, num, net, name=None):
        comps[ref]["pins"][str(num)] = {"name": name, "name_source": None, "net": net}
        nets.setdefault(net, {"pins": [], "sheets": ["S1"], "labels": 0, "ports": 0})["pins"].append(f"{ref}-{num}")

    for i in range(1, n_ics + 1):
        u = f"U{i}"
        comps[u] = {"mpn": f"IC-{i % 7}", "value": None, "dni": False, "parts": [u], "sheets": ["S1"], "pins": {}, "pages": [1 + i % 9]}
        for p in range(1, 9):
            pin(u, p, "GND" if p == 4 else ("3V3" if p == 8 else f"N{i}_{p}"), name=f"P{p}")
        for k in range(per_ic):
            ref = f"{'R' if k % 2 else 'C'}{i * 100 + k}"
            comps[ref] = {"mpn": None, "value": "10k" if k % 2 else "100n", "dni": False, "parts": [ref], "sheets": ["S1"], "pins": {},
                          "pages": [1 + i % 9]}
            pin(ref, 1, f"N{i}_{1 + k % 7 if k % 7 != 3 else 2}")
            pin(ref, 2, "GND" if k % 3 == 0 else f"N{rnd.randint(1, n_ics)}_{1 + rnd.randint(0, 6)}")
    for n in nets.values():
        n["pins"].sort()
    return {"board": BOARD, "source": {"file": "synthetic.pdf", "sha256": "1" * 64}, "method": "synthetic",
            "sheets": {"S1": {"page": 1}}, "components": comps, "nets": nets, "counts": {}, "issues": []}


def test_a_two_thousand_part_board_keeps_the_table_under_two_megabytes(tmp_path):
    ad, atlas = make_atlas(tmp_path, with_map_files=False)
    write_json(ad / "boards" / BOARD / "netlist.json", synthetic_netlist())
    for name in ("bom.json", "geometry.json"):
        (ad / "boards" / BOARD / name).unlink()
    pl1_fw.map_step(ad, atlas)
    g = run_graph(ad, atlas)
    assert sum(1 for n in g["nodes"] if n["kind"] == "part") == 2000
    size = (atlas / "near.json").stat().st_size
    assert size < 2_000_000, size
