from __future__ import annotations

import copy
from pathlib import Path

from embarch_atlas import floorplan
from embarch_atlas.common import read_json, write_json

import pl1_fw
from test_floorplan import assert_layout_holds, schema_errors
from test_hearth import hearth, prints

LONG = {"feat:ph-measurement": "Blood sample pH measurement", "feat:charging": "Battery charging and gauging",
        "feat:debug": "Storage, debug and console", "feat:ble-link": "Bluetooth link to the app"}


def fill(g: dict) -> tuple[float, float]:
    m, home = g["map"], g["map"]["home"]
    tops = [f for f in m["footprints"] if f["parent"] is None and f["kind"] in ("feature", "origin-card", "outside")]
    return home["w"] / home["h"], sum(f["w"] * f["h"] for f in tops) / (home["w"] * home["h"])


def zoom(g: dict) -> float:
    home = g["map"]["home"]
    return min(floorplan.REF_VIEW_W / home["w"], floorplan.REF_VIEW_H / home["h"])


def four_chains(story: dict) -> None:
    base = story["chains"][0]
    for k, fid in enumerate(("feat:charging", "feat:power-tree", "feat:debug")):
        story["tiers"][fid]["tier"] = "core"
        c = copy.deepcopy(base)
        c.update({"id": f"chain:extra-{k}", "name": f"extra {k}", "pivot": "periph:ADC1",
                  "stages": [{"at": fid, "label": f"stage {k}"}, {"at": "periph:ADC1", "label": "convert"}] + base["stages"][4:6]})
        story["chains"].append(c)


def long_names(ad: Path) -> None:
    doc = read_json(ad / "features.json")
    for f in doc["features"]:
        f["name"] = LONG.get(f["id"], f["name"])
    write_json(ad / "features.json", doc)


def test_the_home_floor_is_laid_to_the_reference_canvas(tmp_path):
    for name, edit in (("one", None), ("four", four_chains)):
        _ad, _atlas, g = hearth(tmp_path / name, edit)
        assert not schema_errors(g), name
        assert_layout_holds(g)
        aspect, share = fill(g)
        assert 1.2 <= aspect <= 1.8, (name, aspect)
        assert share >= (0.55 if name == "one" else 0.4), (name, share)
        fp, o = prints(g), g["map"]["origin"]
        west = {z["id"]: z for z in g["map"]["zones"]}["west-core"]["tiles"]
        assert all(fp[t]["x"] + fp[t]["w"] <= o["x"] for t in west), name
    assert len(west) == 4 and len({fp[t]["y"] for t in west}) < 4


def test_short_west_rows_sit_side_by_side_with_the_last_stage_nearest_the_origin():
    from embarch_atlas import hearth as H
    tiles = {"a": (900.0, 300.0), "b": (300.0, 200.0), "c": (250.0, 260.0), "d": (200.0, 100.0)}
    rows = [["a"], ["b"], ["c"], ["d"]]
    bands = H.west_bands(rows, tiles)
    assert bands[0] == [["a"]] and [r for b in bands[1:] for r in b] == [["b"], ["c"], ["d"]] and len(bands) < 4
    rel, _zones = H.arrange("o", (400.0, 400.0), tiles, {t: "west-core" for t in tiles}, [["b", "c"]], {})
    assert rel["c"][0] > rel["b"][0]


def test_the_north_and_south_rows_are_centred_on_the_core(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    fp, zones = prints(g), {z["id"]: z for z in g["map"]["zones"]}
    core = [fp[t] for t in zones["west-core"]["tiles"] + zones["origin"]["tiles"]]
    lo, hi = min(f["x"] for f in core), max(f["x"] + f["w"] for f in core)
    south = [fp[t] for z in ("platform", "power", "service", "dormant") for t in zones[z]["tiles"]]
    s_lo, s_hi = min(f["x"] for f in south), max(f["x"] + f["w"] for f in south)
    assert abs((s_lo + s_hi) / 2 - (lo + hi) / 2) < 0.25 * (hi - lo) or s_lo >= zones["west-core"]["x"]


def test_every_feature_tile_holds_its_name_over_two_lines_at_the_home_zoom(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    import pl1_variants
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad)
    long_names(ad)
    g = pl1_fw.build(ad, atlas, "A")
    kept = read_json(ad / floorplan.LAYOUT_FILE)
    upp = floorplan.Plan.upp_for(g["map"]["home"]["w"], g["map"]["home"]["h"])
    assert abs(kept["upp"] - upp) <= 0.1 * upp
    names = {f["id"]: f["name"] for f in g["features"]}
    for f in g["map"]["footprints"]:
        if f["kind"] != "feature":
            continue
        one, two = floorplan.name_chars(names[f["id"]])
        need = (two * floorplan.NAME_CHAR_PX + floorplan.NAME_PAD_PX) * kept["upp"]
        assert f["w"] - 2 * floorplan.FEATURE_PAD >= min(need, floorplan.FEATURE_MIN_W_MAX) - 1, (f["id"], f["w"], need)
        lines = 1 if f["w"] - 2 * floorplan.FEATURE_PAD >= (one * floorplan.NAME_CHAR_PX + floorplan.NAME_PAD_PX) * kept["upp"] else 2
        assert f["head"] >= min(floorplan.FEATURE_HEAD_MAX, (lines * floorplan.HEAD_LINE_PX + floorplan.HEAD_PAD_PX) * kept["upp"]) - 1
    assert floorplan.name_chars("Blood pressure measurement") == (26, 14)
    again = pl1_fw.build(ad, atlas, "A")
    assert again["map"]["footprints"] == g["map"]["footprints"] and again["map"]["moved"]["mode"] == "none"


def test_every_level_names_the_blocks_it_draws_and_tiles_say_their_purpose(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    for lv in g["map"]["levels"]:
        for pid, pl in lv["planes"].items():
            for sub in [pl] + list((pl.get("by_tier") or {}).values()):
                if "periph-block" in sub["draw"]:
                    assert "periph-name" in sub["label"], (lv["id"], pid)
    z0 = g["map"]["levels"][0]["planes"]["feat"]["by_tier"]
    assert all("feature-purpose" in v["label"] for t, v in z0.items() if t != "core")
    z1 = g["map"]["levels"][1]["planes"]["feat"]
    assert {"group-purpose", "group-roll"} <= set(z1["label"])
