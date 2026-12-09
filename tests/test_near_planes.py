from __future__ import annotations

from pathlib import Path

from embarch_atlas import near, nearq
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_image
import pl1_variants
from test_contract import validator

LISTS = ("activities", "threads", "machines", "objects", "apis", "settings", "ifc", "modes")


def built(tmp: Path, state: str = "A") -> tuple[Path, Path, dict, dict]:
    ad, atlas = pl1_fw.make(tmp)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad, lambda s: s.update(modes=[{"id": "mode:logging", "name": "Logging", "requirements": ["req:PL-001"],
                                                            "state": "st:pl1_sm:LOGGING", "prov": "llm-unverified", "status": "proposed",
                                                            "basis": None, "cite": None}]))
    write_json(atlas / "flow.json", read_json(pl1_image.FW / "flow.json"))
    g = pl1_fw.build(ad, atlas, state)
    return ad, atlas, g, read_json(near.path(atlas))["rows"]


def test_every_new_address_has_a_row_and_the_table_still_validates_and_mirrors(tmp_path):
    _ad, atlas, g, rows = built(tmp_path)
    assert not list(validator("near").iter_errors(read_json(near.path(atlas))))
    ids = {x["id"] for k in LISTS for x in g.get(k) or []} | {s["id"] for m in g["machines"] for s in m["states"]}
    assert ids and ids <= set(rows)
    assert {x.split(":", 1)[0] for x in ids} == {"act", "thr", "sm", "st", "obj", "api", "cfg", "ifc", "mode"} - ({"cfg"} if not g["settings"] else set())
    assert not near.mirror_errors(rows)
    assert rows["act:ph-sample"]["at"]["plane"] == "code" and rows["mode:logging"]["at"]["plane"] == "prod"


def test_three_planes_up_from_a_part_visit_its_pin_its_node_and_its_card(tmp_path):
    _ad, _atlas, g, rows = built(tmp_path)
    pin = rows["hw:main:R17"]["above"][0][0]
    node = rows[pin]["above"][0][0]
    card = next(c for c in g["cards"] if c["id"] == node)
    assert (pin, node) == ("pin:PA1", "dt:isense") and rows[node]["above"][0][0] == card["module"]
    assert any(p[0] == "periph:ADC1" for p in rows[pin]["above"])
    assert any(p[0] == "pin:PA1" for p in rows["periph:ADC1"]["below"]) or rows["periph:ADC1"].get("more", {}).get("below")


def test_an_activity_always_has_somewhere_to_go_up_and_down_the_planes(tmp_path):
    _ad, _atlas, g, rows = built(tmp_path)
    for a in g["activities"]:
        for move in ("above", "below"):
            items = rows[a["id"]][move]
            assert items, (a["id"], move)
            breaks = [p for p in items if p[0] is None]
            assert len(breaks) <= 1 and (not breaks or len(items) == 1) and all(p[2] == near.BREAK_MARK for p in breaks)
    assert rows["act:log-fetch"]["below"][0][0] is None and rows["act:log-fetch"]["below"][0][1].startswith("no-device:")
    assert any(p[0] == "dt:ph_afe" for p in rows["act:ph-sample"]["below"])
    assert any(p[0] == "obj:msgq:ph_readings" for p in rows["act:ph-sample"]["next"])
    assert any(p[0] == "act:logstore-flush" for p in rows["obj:msgq:ph_readings"]["next"])
    assert any(p[0] == "act:ph-sample" for p in rows["st:pl1_sm:LOGGING"]["next"])
    assert rows["st:pl1_sm:LOGGING"]["above"][0][0] == "mode:logging"


def test_a_footprint_shows_at_most_six_plane_neighbours_binding_first(tmp_path):
    _ad, _atlas, _g, rows = built(tmp_path)
    for a, r in rows.items():
        if r["kind"] in near.FOOTPRINT_KINDS:
            for move in ("above", "below"):
                assert len(r[move]) <= near.FOOTPRINT_CAP
                ranks = [near.PLANE_RANK.get(near.PLANE.get(str(p[0]).split(":", 1)[0]) or "", 3) for p in r[move]]
                assert ranks == sorted(ranks), (a, move)
                if (r.get("more") or {}).get(move):
                    assert len(r[move]) == near.FOOTPRINT_CAP


def test_a_path_across_a_chain_hop_nothing_closes_ends_on_the_break(tmp_path):
    _ad, _atlas, _g, rows = built(tmp_path, "B")
    text = nearq.render_path(rows, "hw:main:U6", "ext:phone-app")
    assert text.startswith("hw:main:U6") and "⌿ break: no link the atlas reads closes the hop from feat:log-storage to feat:ble-link" in text
    assert "hops short of ext:phone-app" in text
    assert nearq.crosses_open_hop(rows, "hw:main:U6", "ext:phone-app")


def closure(rows: dict, a: str) -> set[str]:
    out = {a}
    for move in ("above", "below"):
        frontier = [a]
        for _ in range(near.SAMPLE_DEPTH):
            frontier = [p[0] for x in frontier for p in rows.get(x, {}).get(move) or [] if p[0] and p[0] not in out]
            out |= set(frontier)
    return out


def test_the_core_sample_is_the_plane_closure_top_first_and_says_where_it_breaks(tmp_path):
    _ad, _atlas, g, rows = built(tmp_path, "B")
    s = g["sample"]
    assert s and all(c["plane"] in near.SAMPLE_PLANES for cells in s.values() for c in cells)
    for a, cells in s.items():
        order = [c["plane"] for c in cells]
        assert order == [p for p in near.SAMPLE_PLANES if p in order], a
        assert {ch[0] for c in cells if c["plane"] != "feat" for ch in c["chips"]} <= closure(rows, a), a
        assert all(ch[0].startswith("feat:") for c in cells if c["plane"] == "feat" for ch in c["chips"]), a
    r17 = {c["plane"]: c for c in s["hw:main:R17"]}
    walk, at = [], "hw:main:R17"
    for _ in range(3):
        at = rows[at]["above"][0][0]
        walk.append(at)
    assert walk[0] in [x[0] for x in r17["bind"]["chips"]] and walk[1] in [x[0] for x in r17["bind"]["chips"]]
    assert walk[2] in [x[0] for x in r17["code"]["chips"]] and r17["prod"]["chips"] and not any(c["break"] for c in r17.values())
    u6 = {c["plane"]: c for c in s["hw:main:U6"]}
    assert u6["feat"]["break"]["class"] == "hop" and "Log storage to BLE link" in u6["feat"]["break"]["words"]
    assert u6["prod"]["chips"] == [] and u6["prod"]["break"]["class"] == "no-requirement"
