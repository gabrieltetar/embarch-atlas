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


def fan_in_atlas(tmp: Path):
    from test_confirmation import run
    from test_story import atlas_with_docs
    import pl1_variants
    ad, atlas = atlas_with_docs(tmp)

    def fan_in(story):
        ph = story["chains"][0]
        temp = copy.deepcopy(ph)
        temp.update({"id": "chain:temp", "stages": [ph["stages"][0], {"at": "feat:ph-temp-comp", "label": "temperature (compensation)"}]
                     + ph["stages"][3:]})
        story["chains"].append(temp)
    pl1_variants.with_story(ad, fan_in)
    assert run(ad, "declare-story", "--source", "ext:ph-probe=the sample at the probe tip, where the electrode sits",
               "--sink", "ext:phone-app=the phone app", "--combines", "the compensated reading") == 0
    return ad, atlas, pl1_fw.build(ad, atlas, "A")


def test_the_outside_source_is_a_tile_and_a_walk_reaches_the_sink(tmp_path, capsys):
    ad, atlas, g = fan_in_atlas(tmp_path)
    assert not schema_errors(g)
    fp = prints(g)
    src, sink = fp["ext:ph-probe"], fp["ext:phone-app"]
    assert src["kind"] == sink["kind"] == "outside" and src["outside"]["role"] == "source" and sink["outside"]["role"] == "sink"
    assert src["outside"]["what"].startswith("the sample") and src["name"] == "probe voltage"
    tops = [f for f in g["map"]["footprints"] if f["parent"] is None and f["kind"] == "feature"]
    assert src["x"] + src["w"] < min(f["x"] for f in tops) and sink["x"] > max(f["x"] + f["w"] for f in tops)
    home = g["map"]["home"]
    assert home["x"] <= src["x"] and src["x"] + src["w"] <= sink["x"] + sink["w"] <= home["x"] + home["w"]
    rows = read_json(atlas / "near.json")["rows"]
    assert rows["ext:ph-probe"]["up"][0][0] == "product" and rows["ext:phone-app"]["up"][0][0] == "product"
    at, seen = "ext:ph-probe", ["ext:ph-probe"]
    while rows[at]["next"] and at != "ext:phone-app" and len(seen) < 12:
        at = rows[at]["next"][0][0]
        seen.append(at)
    assert at == "ext:phone-app", seen
    assert rows["feat:ble-link"]["e"][0] == "ext:phone-app"
    assert rows["feat:ph-measurement"]["prev"] and rows["feat:ph-measurement"]["next"]
    capsys.readouterr()


def test_lanes_carry_short_names_land_on_their_block_and_the_core_holds_both_ends(tmp_path, capsys):
    ad, atlas, g = fan_in_atlas(tmp_path)
    fp, m = prints(g), g["map"]
    for lane in m["lanes"]:
        for mark in lane["marks"]:
            assert mark["name"] and len(mark["name"].split()) <= floorplan.SHORT_NAME_WORDS and "(" not in mark["name"]
        send = next(k for k, mk in enumerate(lane["marks"]) if mk["at"] == "feat:ble-link")
        x, y = lane["pts"][lane["marks"][send]["i"]]
        radio = fp["periph:RADIO"]
        assert radio["x"] <= x <= radio["x"] + radio["w"] and radio["y"] <= y <= radio["y"] + radio["h"]
        core = m["core"]
        for x, y in (lane["pts"][0], lane["pts"][-1]):
            assert core["x"] <= x <= core["x"] + core["w"] and core["y"] <= y <= core["y"] + core["h"]
    temp = next(l for l in m["lanes"] if l["chain"] == "chain:temp")
    assert temp["marks"][1]["name"] == "temperature"
    mcu = [l["pts"][mk["i"]] for l in m["lanes"] for mk in l["marks"] if mk["label"] == "MCU"]
    assert len({tuple(p) for p in mcu}) <= 1
    capsys.readouterr()


def test_modules_nodes_and_requirements_climb_to_their_feature(tmp_path):
    _ad, atlas, g = hearth(tmp_path)
    rows = read_json(atlas / "near.json")["rows"]
    linked = {l["id"] for f in g["features"] for k in ("modules", "dt", "requirements") for l in f[k] if not l.get("missing")}
    for a in linked:
        if a in rows:
            assert rows[a]["up"], a
    assert rows["product"]["down"][0][0] == "feat:ph-measurement"


def test_the_origin_tile_faces_only_shared_peripherals_and_folds_the_idle_ones(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    m, fp = g["map"], prints(g)
    o = m["origin"]
    blocks = [f for f in m["footprints"] if f["kind"] == "periph"]
    shared = {f["of"] for f in blocks if f["parent"] == o["tile"] and f.get("scope") == "shared"}
    assert {f["periph"] for f in o["faces"]} == shared and len(o["faces"]) == len(shared)
    assert not any(fp[f["block"]]["parent"] != o["tile"] for f in o["faces"])
    assert sum(s["count"] for s in o["sides"]) == len(o["faces"])
    for s in o["sides"]:
        assert 1 <= len(s["names"]) <= floorplan.SIDE_NAMES and len(s["names"]) == len(s["ids"])
    idle = [f for f in m["footprints"] if f["kind"] == "periph-fold"]
    assert all(f.get("scope") != "none" or f.get("warn") or f.get("change") for f in blocks if f["parent"] == o["tile"])
    if idle:
        assert idle[0]["id"] == floorplan.IDLE_FOLD and idle[0]["parent"] == o["tile"] and o["folded"] == len(idle[0]["members"])
        assert not set(idle[0]["members"]) & {f["of"] for f in blocks}
    assert not schema_errors(g)


def test_blocks_on_an_edge_run_by_family_and_hold_their_names():
    order = sorted(["SPIM00", "P1", "CLOCK", "TIMER10", "GPIOTE20", "CRACEN", "P0"], key=lambda n: floorplan.block_order(n, n))
    assert order == ["CLOCK", "P0", "P1", "SPIM00", "TIMER10", "GPIOTE20", "CRACEN"]
    assert floorplan.periph_name("GLOBAL_OSCILLATORS_S") == "OSCILLATORS"


def test_the_panel_tells_the_signal_path_and_checks_say_names(tmp_path, capsys):
    from embarch_atlas import mapcheck
    ad, atlas, g = fan_in_atlas(tmp_path)
    panel = g["map"]["panel"]
    assert [p["kind"] for p in panel][:2] == ["purpose", "path"]
    lines = {l["chain"]: l for l in panel[1]["lines"]}
    assert set(lines) == {l["chain"] for l in g["map"]["lanes"]}
    ph = lines["chain:ph"]
    assert ph["text"] == " → ".join(s["name"] for s in ph["steps"]) and ph["steps"][0]["at"] == "ext:ph-probe"
    assert "(" not in ph["text"]
    zones = {z["id"]: z for z in g["map"]["zones"]}
    assert zones["origin"]["name"] == "Platform · origin"
    write_json(atlas / "flow.json", {"clocks": [{"module": "code:fw:apps/pl1/src/ph_logger.c", "fn": "ph_read", "reads": "k_uptime_get",
                                                 "clock": "system-timer", "what": "x", "at": None}]})
    found = [f for f in mapcheck.run(ad, atlas)["findings"] if f["class"].startswith("timebase")]
    assert found
    for f in found:
        assert "ext:" not in f["summary"] and "the phone app" in f["summary"]
    capsys.readouterr()
