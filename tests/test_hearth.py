from __future__ import annotations

import copy
from pathlib import Path

from embarch_atlas.common import read_json, write_json

from embarch_atlas import floorplan

import pl1_fw
import pl1_variants
from test_confirmation import edit_netlist, run
from test_floorplan import BOARD, assert_layout_holds, schema_errors
from test_shrinking_floor import add_parts, set_members

ORIGIN = "feat:mcu-core"


def hearth(tmp: Path, edit=None, state: str = "A") -> tuple[Path, Path, dict]:
    ad, atlas = pl1_fw.make(tmp)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad, edit)
    return ad, atlas, pl1_fw.build(ad, atlas, state)


def prints(g: dict) -> dict[str, dict]:
    return {f["id"]: f for f in g["map"]["footprints"]}


def rel(g: dict) -> dict[str, tuple]:
    o = g["map"]["origin"]
    return {f["id"]: (f["x"] - o["x"], f["y"] - o["y"]) for f in g["map"]["footprints"] if f["parent"] is None and not f["id"].startswith("map:")}


def test_the_hearth_puts_the_core_around_the_origin(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    assert not schema_errors(g)
    assert_layout_holds(g)
    fp, o, m = prints(g), g["map"]["origin"], g["map"]
    assert (o["rung"], o["tile"], o["entity"]) == (1, ORIGIN, "grp:main:mcu-core")
    assert (fp[ORIGIN]["x"], fp[ORIGIN]["y"]) == (o["x"], o["y"])
    west, east, transport = fp["feat:ph-measurement"], fp["feat:log-storage"], fp["feat:ble-link"]
    assert west["x"] + west["w"] <= o["x"] and east["x"] >= o["x"] + fp[ORIGIN]["w"] and transport["x"] > east["x"]
    assert all(fp[f]["y"] > o["y"] + fp[ORIGIN]["h"] for f in ("feat:charging", "feat:power-tree", "feat:debug"))
    home, core = m["home"], m["core"]
    cx, cy = home["x"] + home["w"] / 2, home["y"] + home["h"] / 2
    assert core["x"] <= cx <= core["x"] + core["w"] and core["y"] <= cy <= core["y"] + core["h"]
    for f in fp.values():
        if f["parent"] is None and f["kind"] == "feature":
            assert home["x"] <= f["x"] and f["x"] + f["w"] <= home["x"] + home["w"] and f["y"] + f["h"] <= home["y"] + home["h"]
    zones = {z["id"]: z for z in m["zones"]}
    assert zones["west-core"]["tiles"] == ["feat:ph-measurement"] and zones["west-core"]["anchor"] == "tr"
    assert zones["transport"]["tiles"] == ["feat:ble-link"] and zones["power"]["tiles"] == ["feat:charging", "feat:power-tree"]
    assert [p["kind"] for p in m["panel"]][:3] == ["purpose", "path", "tier"] and m["panel"][2]["ids"] == ["feat:ph-measurement", "feat:log-storage"]
    assert all(f["x"] >= 0 and f["y"] >= 0 for f in m["footprints"])


def test_both_orphans_stay_in_the_drawer_and_every_feature_has_hardware(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    fp = prints(g)
    assert fp["grp:main:d4"]["parent"] == "map:unassigned" and fp["grp:main:j5"]["parent"] == "map:unassigned"
    for f in g["features"]:
        if f["parent"]:
            continue
        fam = {f["id"], *f["children"]}
        assert any(x["parent"] in fam and x["kind"] in ("group", "periph", "periph-ref") for x in fp.values()), f["id"]


def test_stage_groups_run_left_to_right_in_a_core_tile_and_blocks_pack_inside_their_tile(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    fp = prints(g)
    buf, gain = fp["grp:main:probe-buffer"], fp["grp:main:gain-filter"]
    assert buf["y"] == gain["y"] and buf["x"] < gain["x"]
    for bid, tid in (("periph:RADIO", "feat:ble-link"), ("periph:SPI1", "feat:log-storage")):
        b, t = fp[bid], fp[tid]
        assert b["parent"] == tid and t["x"] <= b["x"] and b["x"] + b["w"] <= t["x"] + t["w"] and t["y"] <= b["y"] <= t["y"] + t["h"]
        siblings = [f for f in fp.values() if f.get("parent") == tid and f["id"] != bid and f["kind"] != "strip"]
        assert not any(floorplan.hit((b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"]), (s["x"], s["y"], s["x"] + s["w"], s["y"] + s["h"]))
                       for s in siblings)


def test_faces_on_the_origin_tile_never_cross(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    fp, faces = prints(g), g["map"]["origin"]["faces"]
    assert "periph:ADC1" in {f["periph"] for f in faces} and not {"periph:RADIO", "periph:SPI1"} & {f["periph"] for f in faces}
    assert fp["periph:RADIO"]["parent"] == "feat:ble-link" and fp["periph:SPI1"]["parent"] == "feat:log-storage"
    for side in ("w", "e", "n", "s"):
        mine = sorted((f for f in faces if f["side"] == side), key=lambda f: f["order"])
        axis = "y" if side in ("w", "e") else "x"
        along = [f[axis] for f in mine]
        target = [fp[f["to"] or f["block"]][axis] for f in mine]
        assert along == sorted(along) and target == sorted(target), side


def test_a_part_added_west_moves_nothing_else_and_siblings_keep_their_corner(tmp_path):
    ad, atlas, first = hearth(tmp_path)
    edit_netlist(ad, add_parts(["C990"]))
    set_members(ad, "grp:main:u5", add=["C990"])
    second = pl1_fw.build(ad, atlas)
    before, after = rel(first), rel(second)
    for t in before:
        if t != "feat:ph-measurement":
            assert after[t] == before[t], t
    f1, f2 = prints(first), prints(second)
    tile1, tile2 = f1["feat:ph-measurement"], f2["feat:ph-measurement"]
    for gid in ("grp:main:gain-filter", "grp:main:probe-buffer"):
        right1 = tile1["x"] + tile1["w"] - (f1[gid]["x"] + f1[gid]["w"])
        right2 = tile2["x"] + tile2["w"] - (f2[gid]["x"] + f2[gid]["w"])
        assert (right1, f1[gid]["y"] - tile1["y"]) == (right2, f2[gid]["y"] - tile2["y"]), gid


def test_an_overflow_moves_the_outward_zones_by_one_vector_and_says_so(tmp_path):
    ad, atlas, first = hearth(tmp_path)
    many = [f"C9{k:02d}" for k in range(40)]
    edit_netlist(ad, add_parts(many))
    set_members(ad, "grp:main:probe-buffer", add=many)
    second = pl1_fw.build(ad, atlas)
    before, after = rel(first), rel(second)
    moved = {t: (after[t][0] - before[t][0], after[t][1] - before[t][1]) for t in before if after[t] != before[t] and t != "feat:ph-measurement"}
    assert moved
    for z in second["map"]["zones"]:
        mine = {moved[t] for t in z["tiles"] if t in moved}
        assert len(mine) <= 1, z["id"]
        assert not mine or all(t in moved for t in z["tiles"]), z["id"]
    assert set(moved) <= set(second["map"]["moved"]["ids"]) and second["map"]["moved"]["mode"] in ("floor", "refloor")
    assert after[ORIGIN] == (0.0, 0.0)


def untiered_story(story):
    pl1_variants.untiered(story, keep=("feat:ph-measurement", "feat:log-storage", "feat:mcu-core"))


def test_tiering_in_three_orders_gives_the_same_floor(tmp_path, capsys):
    steps = [("feat:ble-link", "transport"), ("feat:charging", "power"), ("feat:debug", "service"), ("feat:power-tree", "power")]
    finals = []
    for n, order in enumerate((steps, steps[::-1], steps[1:] + steps[:1])):
        ad, atlas, g = hearth(tmp_path / str(n), untiered_story)
        last = rel(g)
        for fid, tier in order:
            assert run(ad, "declare-story", "--tier", f"{fid}={tier}") == 0
            g = pl1_fw.build(ad, atlas)
            now = rel(g)
            changed = {t for t in now if now[t] != last.get(t)}
            assert changed <= set(g["map"]["moved"]["ids"]) | {fid}, (fid, changed)
            last = now
        finals.append((g["map"]["footprints"], g["map"]["pos"], g["map"]["zones"]))
    assert finals[0] == finals[1] == finals[2]
    capsys.readouterr()


def test_confirming_a_feature_under_a_new_slug_moves_nothing(tmp_path, capsys):
    ad, atlas, first = hearth(tmp_path)
    assert run(ad, "declare-feature", "log-storage", "--rename", "logbook") == 0
    second = pl1_fw.build(ad, atlas)
    before, after = rel(first), rel(second)
    after["feat:log-storage"] = after.pop("feat:logbook")
    assert before == after and second["map"]["moved"]["mode"] in ("none", "inside")
    capsys.readouterr()


def test_a_tier_change_moves_tiles_and_nothing_inside_them(tmp_path, capsys):
    ad, atlas, first = hearth(tmp_path)
    assert run(ad, "declare-story", "--tier", "feat:charging=service") == 0
    second = pl1_fw.build(ad, atlas)
    f1, f2 = prints(first), prints(second)
    assert second["map"]["moved"]["mode"] == "refloor"
    for gid, fp in f1.items():
        if fp["kind"] == "group" and fp["parent"] and fp["parent"].startswith("feat:"):
            p1, p2 = f1[fp["parent"]], f2[fp["parent"]]
            assert (fp["x"] - p1["x"], fp["y"] - p1["y"]) == (f2[gid]["x"] - p2["x"], f2[gid]["y"] - p2["y"]), gid
    assert {z["id"]: z for z in second["map"]["zones"]}["service"]["tiles"] == ["feat:charging", "feat:debug"]
    capsys.readouterr()


def test_the_origin_ladder_reports_its_rung_on_each_variant(tmp_path):
    cases = {"no-groups": (pl1_variants.no_groups, 3), "no-features": (pl1_variants.no_features, 3),
             "mcu-in-core": (pl1_variants.mcu_in_core, 2), "second-mcu": (pl1_variants.second_mcu, 3)}
    for name, (variant, rung) in cases.items():
        ad, atlas = pl1_fw.make(tmp_path / name)
        pl1_variants.with_docs(ad)
        pl1_variants.with_story(ad)
        variant(ad)
        g = pl1_fw.build(ad, atlas)
        assert not schema_errors(g), name
        assert_layout_holds(g)
        assert g["map"]["origin"]["rung"] == rung, (name, g["map"]["origin"])
        if rung in (2, 3):
            assert g["map"]["origin"]["tile"] == "map:origin" or g["map"]["origin"]["tile"].startswith("map:")


def test_no_core_means_the_packed_floor_and_the_first_core_lays_the_hearth_once(tmp_path, capsys):
    def no_core(story):
        story["chains"][0]["made_at"] = None
        story["tiers"] = {k: v for k, v in story["tiers"].items() if v["tier"] != "core"}
    ad, atlas, g = hearth(tmp_path, no_core)
    assert g["story"]["organized"] is False and g["map"]["core"] is None
    assert run(ad, "declare-story", "--tier", "feat:ph-measurement=core") == 0
    g = pl1_fw.build(ad, atlas)
    assert g["story"]["organized"] is True and g["map"]["moved"]["mode"] == "refloor" and g["map"]["core"]
    capsys.readouterr()


def test_a_chain_whose_pivot_is_not_the_mcu_runs_above_the_origin(tmp_path):
    def no_mcu(story):
        c = story["chains"][0]
        c["stages"] = [s for s in c["stages"] if not s["at"].startswith("periph:")]
        c["pivot"] = None
    _ad, _atlas, g = hearth(tmp_path, no_mcu)
    chain = g["map"]["chains"][0]
    assert chain["route"] == "above" and all(ch["in"] != ORIGIN for ch in chain["chips"])
    assert {z["id"]: z for z in g["map"]["zones"]}["west-core"]["tiles"]


def test_the_first_screen_draws_core_groups_and_not_power_groups(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    by = g["map"]["levels"][0]["planes"]["feat"]["by_tier"]
    assert "group-block" in by["core"]["draw"] and "group-block" not in by["power"]["draw"]
    z1 = g["map"]["levels"][1]["planes"]["feat"]
    assert "chain-ribbon" in z1["by_tier"]["core"]["draw"] and "chain-ribbon" not in z1["draw"]
    ribbon = g["map"]["chains"][0]
    assert ribbon["breaks"] == [] and len(ribbon["chips"]) == 7 and ribbon["chips"][3]["in"] == "periph:ADC1"
