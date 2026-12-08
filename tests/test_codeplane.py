from __future__ import annotations

import copy
from pathlib import Path

from embarch_atlas import codeplane, floorplan
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_image
import pl1_variants
from test_contract_v4 import errors


def flow_doc() -> dict:
    return read_json(pl1_image.FW / "flow.json")


def built(tmp: Path, fl: dict | None = None, state: str = "A") -> tuple[Path, Path, dict]:
    ad, atlas = pl1_fw.make(tmp)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad)
    write_json(atlas / "flow.json", fl or flow_doc())
    return ad, atlas, pl1_fw.build(ad, atlas, state)


def fps(g: dict) -> dict[str, dict]:
    return {f["id"]: f for f in g["map"]["footprints"]}


def inside(p: dict, holder: dict) -> bool:
    return p["x"] >= 0 and p["y"] >= 0 and p["x"] + p["w"] <= holder["w"] + 0.5 and p["y"] + p["h"] <= holder["h"] + 0.5


def grown_flow() -> dict:
    fl = flow_doc()
    base = next(a for a in fl["activities"] if a["id"] == "act:ph-sample")
    for k in (1, 2):
        a = copy.deepcopy(base)
        a.update({"id": f"act:extra-{k}", "name": f"extra {k} thread", "thread": "thr:extra", "entries": [f"ent:thread:extra_{k}"],
                  "fns": [["code:fw:apps/pl1/src/ph_logger.c", f"extra_{k}"]]})
        fl["activities"].append(a)
    fl["threads"].append({"id": "thr:extra", "name": "extra", "entry": ["code:fw:apps/pl1/src/ph_logger.c", "extra_1"], "prio": 6,
                          "prio_basis": "the static thread table", "stack_sym": "_k_thread_stack_extra", "stack_bytes": 512,
                          "static": True, "created_in": None, "object": "_k_thread_obj_extra", "at": None})
    return fl


def test_every_feature_tile_has_one_strip_of_three_half_head_rows_under_its_head(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    assert errors(g) == []
    fp = fps(g)
    tiles = [f for f in fp.values() if f["kind"] == "feature"]
    strips = {f["parent"]: f for f in fp.values() if f["kind"] == "strip"}
    assert sorted(strips) == sorted(t["id"] for t in tiles)
    for t in tiles:
        s = strips[t["id"]]
        assert s["h"] == floorplan.strip_h(t["head"]) and inside({**s, "x": s["x"] - t["x"], "y": s["y"] - t["y"]}, t)
        kids = [c for c in fp.values() if c.get("parent") == t["id"] and c["kind"] != "strip"]
        assert all(c["y"] >= s["y"] + s["h"] - 0.5 for c in kids), t["id"]


def test_every_card_sits_in_a_group_or_a_block_and_every_row_in_its_feature_strip(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    fp, pos = fps(g), g["map"]["pos"]["code"]
    cards = {c["id"]: c for c in g["cards"]}
    assert cards and all(fp[c["in"]]["kind"] in ("group", "periph") for c in cards.values())
    for cid, c in cards.items():
        if cid in pos:
            assert pos[cid]["in"] == c["in"] and inside(pos[cid], fp[c["in"]]), cid
    per = {}
    for cid in pos:
        if cid in cards:
            per[pos[cid]["in"]] = per.get(pos[cid]["in"], 0) + 1
    assert max(per.values()) <= codeplane.CARDS_PER_MEMBER
    for fid, row in g["map"]["rows"]["code"].items():
        assert row["strip"] == "strip:" + fid[5:] and row["shown"] + row["more"] == len(row["ids"]) and row["shown"] <= 3
        for i in row["ids"][:row["shown"]]:
            assert pos[i]["in"] == row["strip"] and inside(pos[i], fp[row["strip"]]), i


def test_the_strip_order_is_leads_callbacks_the_machine_init_then_bench_folded_last(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    rows = g["map"]["rows"]["code"]
    origin = g["map"]["origin"]["tile"]
    assert "sm:pl1_sm" in rows[origin]["ids"] and len(rows[origin]["folded"]["sm:pl1_sm"]) == 5
    charging = rows["feat:charging"]["ids"]
    assert charging[0] == "act:power-mon" and charging[-1] == "act:shell-charger"
    assert rows["feat:ph-measurement"]["ids"][:2] == ["act:ph-sample", "act:ph-logger-init"]
    assert rows["feat:charging"]["count"].endswith("!")
    assert all(r["chars"]["Z0"] == 0 and 0 < r["chars"]["Z1"] <= 24 and r["chars"]["Z2"] >= r["chars"]["Z1"] for r in rows.values())


def test_a_bounded_call_is_never_routed_and_lane_hops_say_closed_break_or_not_traced(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    vias = {h["via"] for r in g["map"]["routes"]["code"] for h in r["hops"]}
    assert vias <= {"api"} and g["map"]["routes"]["code"]
    flush = next(a for a in g["activities"] if a["id"] == "act:logstore-flush")
    assert flush["bounded"] == [{"api": "api:flash_driver_api", "n": 2, "candidates": ["dt:flash_ctrl", "dt:logflash"]}]
    assert not [r for r in g["map"]["routes"]["code"] if r["of"] == "act:logstore-flush"]
    for lane in g["map"]["lanes"]:
        assert len(lane["hops"]) == len(lane["marks"]) - 1
        assert {h["code"] for h in lane["hops"]} <= {"closed", "break", "not-traced"}
        breaks = {h["i"] for h in lane["hops"] if h["code"] == "break"}
        assert breaks <= set(lane["breaks"])


def test_a_new_firmware_state_with_two_activities_a_thread_and_a_peripheral_moves_nothing(tmp_path):
    ad, atlas, first = built(tmp_path)
    write_json(atlas / "flow.json", grown_flow())
    second = pl1_fw.build(ad, atlas, "B")
    a, b = fps(first), fps(second)
    assert set(b) - set(a) <= {"periph:I2C1", "ref:mcu-core:I2C1"} and not set(a) - set(b)
    assert {k for k in a if a[k] != b[k]} == set()
    assert first["map"]["pos"]["sch"] == second["map"]["pos"]["sch"] and first["map"]["pos"]["feat"] == second["map"]["pos"]["feat"]
    assert "act:extra-1" in second["map"]["rows"]["code"]["feat:ph-measurement"]["ids"]
    assert any(t["id"] == "thr:extra" for t in second["threads"])


def test_a_rebuild_moves_nothing(tmp_path):
    ad, atlas, first = built(tmp_path)
    again = pl1_fw.build(ad, atlas)
    assert {k: v for k, v in again["map"].items() if k != "moved"} == {k: v for k, v in first["map"].items() if k != "moved"}
    assert again["map"]["moved"] == {"mode": "none", "ids": [], "reason": None}
