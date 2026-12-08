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
    assert rows[origin]["folded"]["act:drift-check"] == ["act:shell-factory", "act:soak"]
    ble = rows["feat:ble-link"]
    assert ble["ids"][-1] == "sm:conn" and "sm:conn" not in rows[origin]["ids"]
    sdk = next(m for m in g["machines"] if m["id"] == "sm:conn")
    assert not sdk["own"] and sdk["feature"] == "feat:ble-link" and not any(s["starts_nothing"] for s in sdk["states"])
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


def test_the_graph_serves_levels_drawn_roster_and_the_two_lenses(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    assert errors(dict(g, schema=4)) == []
    code = next(p for p in g["planes"] if p["id"] == "code")
    assert code["drawn"] and code["state"] == "fresh"
    z0 = g["map"]["levels"][0]["planes"]["code"]
    assert "strip-mark" in z0["draw"] and "activity-row" not in z0["draw"]
    assert set(z0["by_tier"]) == set(g["map"]["levels"][0]["planes"]["feat"]["by_tier"])
    assert "group-block" in z0["by_tier"]["core"]["draw"] and "group-block" not in z0["by_tier"]["power"]["draw"]
    assert "activity-row" in g["map"]["levels"][1]["planes"]["code"]["draw"]
    roster = g["map"]["roster"]
    prios = [r["prio"] for r in roster["read"]]
    assert prios == sorted(prios) and all(r["basis"] for r in roster["read"]) and "thr:idle" in roster["not_read"]
    assert roster["coverage"].endswith(f"of {len(g['activities'])} rows have a thread")
    lenses = {x["id"]: x for x in g["map"]["lenses"]}
    assert {"bench-only", "unreached"} <= set(lenses) and not {"by-thread", "by-state", "modules"} & set(lenses)
    assert {"act:shell-charger", "dt:charger", "grp:main:charger"} <= set(lenses["bench-only"]["marks"])
    assert all(f.get("flow_cover") for f in g["features"] if f["id"] in ("feat:ph-measurement", "feat:log-storage"))


def test_without_a_flow_file_the_code_plane_says_why_it_is_not_drawn(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    g = pl1_fw.build(ad, atlas)
    code = next(p for p in g["planes"] if p["id"] == "code")
    assert not code["drawn"] and code["state"] == "not-read" and "flow.json" in code["reason"]
    assert "activities" not in g and "code" not in g["map"]["levels"][0]["planes"]


def renamed_flow() -> dict:
    fl = flow_doc()
    for t in fl["threads"]:
        if t["id"] == "thr:ph_sample":
            t["id"], t["name"] = "thr:ph_sampler", "ph_sampler"
    for a in fl["activities"]:
        if a["id"] == "act:ph-sample":
            a["id"], a["thread"] = "act:ph-sampler", "thr:ph_sampler"
    return fl


def test_changes_list_a_renamed_thread_as_one_alias_and_a_new_callback_as_one_added(tmp_path):
    from embarch_atlas import changes
    acts, thrs = changes.flow_changes(renamed_flow(), flow_doc())
    assert acts["aliases"] == [{"was": "act:ph-sample", "now": "act:ph-sampler"}] and not acts["added"] and not acts["removed"]
    assert thrs["aliases"] == [{"was": "thr:ph_sample", "now": "thr:ph_sampler"}] and not thrs["added"] and not thrs["removed"]
    grown = flow_doc()
    cb = copy.deepcopy(next(a for a in grown["activities"] if a["id"] == "act:log-fetch"))
    cb.update({"id": "act:log-erase", "fns": [["code:fw:apps/pl1/src/ble_svc.c", "log_erase"]], "entries": ["ent:callback:log_erase"]})
    grown["activities"].append(cb)
    acts, thrs = changes.flow_changes(grown, flow_doc())
    assert acts["added"] == ["act:log-erase"] and not acts["removed"] and not acts["aliases"] and thrs == {"added": [], "removed": [], "aliases": []}


def test_a_rebuilt_atlas_marks_the_renamed_activity_in_the_changed_lens(tmp_path):
    import shutil
    from embarch_atlas import changes
    ad, atlas, _g = built(tmp_path)
    base = atlas.parent / "pl1@base00000000"
    shutil.copytree(atlas, base)
    write_json(atlas / "flow.json", renamed_flow())
    g = pl1_fw.build(ad, atlas)
    doc = changes.compute(atlas, base)
    assert doc["activities"]["aliases"] == [{"was": "act:ph-sample", "now": "act:ph-sampler"}]
    assert doc["entities"]["act:ph-sampler"]["kind"] == "renamed"
    changes.apply(g, {}, doc, {}, read_json(base / "graph.json"))
    lens = next(x for x in g["map"]["lenses"] if x["id"] == "changed")
    assert "act:ph-sampler" in lens["marks"]


def test_a_device_card_sits_on_the_group_of_its_feature_on_the_net_of_the_pin_it_claims(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    cards = {c["id"]: c["in"] for c in g["cards"]}
    assert cards["dt:isense"] == "grp:main:charge-sense" and cards["dt:charger"] == "grp:main:charger"
    assert cards["dt:adc1"] == "periph:ADC1" and cards["dt:logflash"] == "periph:SPI1"


def test_a_kept_layout_of_the_three_row_engine_is_laid_afresh_once_and_says_why(tmp_path):
    ad, atlas, _g = built(tmp_path)
    kept = read_json(ad / floorplan.LAYOUT_FILE)
    write_json(ad / floorplan.LAYOUT_FILE, dict(kept, engine=4))
    g = pl1_fw.build(ad, atlas)
    reason = g["map"]["moved"]["reason"]
    assert g["map"]["moved"]["mode"] == "all" and f"layout engine 4 to {floorplan.LAYOUT_ENGINE}" in reason
    assert "one row" in reason and "its own name" in reason
    again = pl1_fw.build(ad, atlas)
    assert again["map"]["moved"]["mode"] == "none"


def test_one_strip_line_holds_the_shown_rows_side_by_side():
    assert codeplane.slots(2, 1) == (1, 2) and codeplane.slots(3, 3) == (3, 1) and codeplane.slots(0, 1) == (1, 1)
    fps = {"strip:a": {"id": "strip:a", "x": 0, "y": 0, "w": 300.0, "h": 20.0}}
    pos = codeplane.strip_positions({"feat:a": {"strip": "strip:a", "ids": ["act:x", "act:y", "act:z"], "shown": 2}}, fps, 1)
    assert pos["act:x"] == {"in": "strip:a", "x": 0.0, "y": 0.0, "w": 150.0, "h": 20.0} and pos["act:y"]["x"] == 150.0
    assert "act:z" not in pos


def test_a_card_starts_under_its_group_s_name_row_and_the_roster_counts_sdk_objects(tmp_path):
    fl = flow_doc()
    fl["objects"].append({"id": "obj:sem:hci_rx_sem", "kind": "sem", "symbol": "hci_rx_sem", "module": "code:zephyr:subsys/bluetooth",
                          "at": None, "writers": [], "readers": []})
    _ad, _atlas, g = built(tmp_path, fl)
    fp, pos = fps(g), g["map"]["pos"]["code"]
    for c in g["cards"]:
        if c["id"] in pos and fp[c["in"]]["kind"] == "group":
            assert pos[c["id"]]["y"] >= floorplan.GROUP_HEAD + floorplan.CARD_GAP_UNITS
    roster = g["map"]["roster"]
    assert "obj:sem:hci_rx_sem" not in roster["objects"] and roster["sdk_objects"] == 1
    assert all(o.startswith("obj:") for o in roster["objects"])
    own = {o["id"] for o in g["objects"] if (o["module"] or "").startswith("code:fw:") and o["feature"] is None}
    assert set(roster["objects"]) == own


def test_each_block_takes_its_own_name_s_width_and_blocks_never_overlap(tmp_path):
    _ad, _atlas, g = built(tmp_path)
    fp = fps(g)
    blocks = [f for f in fp.values() if f["kind"] in ("periph", "periph-ref")]
    for b in blocks:
        name = b.get("name") or b["id"]
        assert b["w"] == max(floorplan.PERIPH_W, floorplan.grid_up(len(name) * floorplan.BLOCK_CHAR_UNITS + floorplan.BLOCK_PAD_UNITS)), b["id"]
    for a in blocks:
        for c in blocks:
            if a is not c and a["parent"] == c["parent"]:
                assert not floorplan.hit((a["x"], a["y"], a["x"] + a["w"], a["y"] + a["h"]), (c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"]))


def test_a_removed_activity_is_a_ghost_in_its_tile_strip_and_a_renamed_one_is_in_the_changed_lens(tmp_path):
    import shutil
    ad, atlas, _g = built(tmp_path)
    base = atlas.parent / "pl1@base00000000"
    shutil.copytree(atlas, base)
    fl = renamed_flow()
    fl["activities"] = [a for a in fl["activities"] if a["id"] not in ("act:idle-timeout", "act:power-mon")]
    write_json(atlas / "flow.json", fl)
    g = pl1_fw.build(ad, atlas)
    assert g["changes"] and errors(g) == []
    origin = g["map"]["origin"]["tile"]
    ghosts = {x["id"]: x for x in g["map"]["ghosts"] if x["kind"] == "activity"}
    assert set(ghosts) == {"act:idle-timeout", "act:power-mon"}
    assert ghosts["act:idle-timeout"]["in"] == "strip:" + origin[5:] and ghosts["act:power-mon"]["in"] == "strip:charging"
    strip = fps(g)["strip:charging"]
    assert {k: ghosts["act:power-mon"][k] for k in ("x", "y", "w", "h")} == {k: strip[k] for k in ("x", "y", "w", "h")}
    lens = next(x for x in g["map"]["lenses"] if x["id"] == "changed")
    assert "act:ph-sampler" in lens["marks"] and "thr:ph_sampler" in lens["marks"] and "act:idle-timeout" not in lens["marks"]
