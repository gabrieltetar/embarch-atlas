from __future__ import annotations

from embarch_atlas import flight

import pl1_flight_repo as fr
import pl1_fw


def inside(g: dict, f: dict) -> bool:
    return f["x"] <= g["x"] and f["y"] <= g["y"] and g["x"] + g["w"] <= f["x"] + f["w"] and g["y"] + g["h"] <= f["y"] + f["h"]


def overlap(a: dict, b: dict) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def test_every_ghost_lies_inside_its_footprint_and_overlaps_no_cell_of_the_map(tmp_path):
    ad, atlas, g, _shas = fr.flight_atlas(tmp_path, link=False)
    doc = flight.compute(ad, atlas)
    fps = {f["id"]: f for f in g["map"]["footprints"]}
    strips = {s["id"]: s for s in doc["strips"]}
    assert doc["ghosts"]
    for gh in doc["ghosts"]:
        home = fps.get(gh["in"]) or strips[gh["in"]]
        assert inside(gh, home), gh
        for f in g["map"]["footprints"]:
            if f["id"] != gh["in"] and not inside(home, f):
                assert not overlap(gh, f), (gh["id"], f["id"])
    for s in doc["strips"]:
        assert s["y"] >= g["map"]["h"] and not any(overlap(s, f) for f in g["map"]["footprints"])
    ids = [gh["id"] for gh in doc["ghosts"]]
    assert len(ids) == len(set(ids))


def test_the_hop_spans_the_break_between_its_two_chips(tmp_path):
    ad, atlas, g, _shas = fr.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas)
    hop = next(h for h in doc["hops"] if h["stage"] == 5)
    chips = {c["stage"]: c for c in g["map"]["chains"][0]["chips"]}
    (x1, y1), (x2, y2) = hop["pts"]
    assert x1 == chips[4]["x"] + chips[4]["w"] and x2 == chips[5]["x"] and y1 == y2 < chips[4]["y"]
    assert hop["chip"] == "log-sync" and hop["evidence"] == "link" and doc["lens"]["on"]


def test_graph_and_near_keep_their_bytes_when_flight_runs(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    before = {n: (atlas / n).read_bytes() for n in ("graph.json", "near.json")}
    flight.refresh(ad, atlas)
    fr.Repo(tmp_path / "fw").ref("feature/another", _shas["feature/temp-comp-v2"])
    flight.refresh(ad, atlas)
    assert {n: (atlas / n).read_bytes() for n in ("graph.json", "near.json")} == before


def test_without_a_flight_candidate_the_lens_is_off_and_the_count_stays(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    pl1_fw.build(ad, atlas, "A")
    doc = flight.load(atlas)
    assert not doc["hops"] and doc["lens"]["on"] is False and doc["lens"]["count"] == 3
