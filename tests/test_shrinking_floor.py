from __future__ import annotations

import copy
from pathlib import Path

from embarch_atlas import floorplan, groupfile
from embarch_atlas.common import read_json, write_json

import pl1_fw
from test_confirmation import edit_netlist, remove_part, restore_part, run
from test_floorplan import BOARD, assert_layout_holds, make_atlas, run_graph, schema_errors

EXTRA = [f"R9{k:02d}" for k in range(24)]


def area(g: dict) -> float:
    return g["map"]["w"] * g["map"]["h"]


def add_parts(refs: list[str]):
    def fn(nl):
        for k, ref in enumerate(refs):
            c = copy.deepcopy(nl["components"]["R17"])
            c["parts"] = [ref]
            for n, pin in c["pins"].items():
                pin["net"] = f"EXTRA_{k}_{n}"
            nl["components"][ref] = c
    return fn


def drop_parts(refs: list[str]):
    def fn(nl):
        for ref in refs:
            nl["components"].pop(ref, None)
    return fn


def set_members(ad: Path, gid: str, add: list[str] = (), remove: list[str] = ()) -> None:
    path = ad / "boards" / BOARD / "groups.json"
    doc = read_json(path)
    g = next(x for x in doc["groups"] if x["id"] == gid)
    g["members"] = [m for m in g["members"] if m["ref"] not in remove] + [
        {"ref": r, "prov": "engineer-declared", "basis": None} for r in add]
    write_json(path, doc)


def test_a_group_that_grows_and_shrinks_back_gives_the_floor_back(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    first = run_graph(ad, atlas)
    edit_netlist(ad, add_parts(EXTRA))
    set_members(ad, "grp:main:charge-sense", add=EXTRA)
    grown = run_graph(ad, atlas)
    assert area(grown) > area(first)
    edit_netlist(ad, drop_parts(EXTRA))
    set_members(ad, "grp:main:charge-sense", remove=EXTRA)
    back = run_graph(ad, atlas)
    assert not schema_errors(back)
    assert_layout_holds(back)
    assert area(back) <= 1.05 * area(first)
    assert back["map"]["moved"]["mode"] in ("inside", "floor") and "grp:main:charge-sense" in back["map"]["moved"]["ids"]
    steady = run_graph(ad, atlas)
    assert steady["map"]["moved"]["mode"] == "none" and steady["map"]["footprints"] == back["map"]["footprints"]


def test_with_no_features_the_strips_are_not_a_column(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    (ad / "features.json").unlink()
    g = run_graph(ad, atlas)
    strip = next(f for f in g["map"]["footprints"] if f["id"] == "map:unassigned")
    assert 1.0 <= strip["w"] / strip["h"] <= 2.5
    bare_ad, bare_atlas = make_atlas(tmp_path / "bare", with_map_files=False)
    bare = run_graph(bare_ad, bare_atlas)
    strip = next(f for f in bare["map"]["footprints"] if f["id"] == f"map:not-grouped:{BOARD}")
    assert 1.0 <= strip["w"] / strip["h"] <= 2.5


def test_an_emptied_group_is_flagged_cannot_be_confirmed_and_can_be_dropped(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    members = [m["ref"] for m in groupfile.find(groupfile.load(ad, BOARD), "lse-crystal")["members"]]
    keep: dict = {}
    for ref in members:
        edit_netlist(ad, remove_part(ref, keep))
    g = pl1_fw.build(ad, atlas)
    assert not schema_errors(g)
    item = next(x for x in g["groups"] if x["id"] == "grp:main:lse-crystal")
    assert item["empty"] is True and item["confirm_cmd"] is None
    assert run(ad, "declare-group", BOARD, "lse-crystal", "--confirm") == 2
    assert run(ad, "declare-group", BOARD, "lse-crystal", "--drop") == 0
    doc = groupfile.load(ad, BOARD)
    assert groupfile.find(doc, "lse-crystal") is None and "grp:main:lse-crystal" in doc["dropped"]
    for ref in members:
        edit_netlist(ad, restore_part(ref, keep))
    pl1_fw.map_step(ad, atlas)
    assert "grp:main:lse-crystal" not in {x["id"] for x in groupfile.load(ad, BOARD)["groups"]}
    capsys.readouterr()


def test_a_home_whose_feature_was_removed_says_so(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    fdoc = read_json(ad / "features.json")
    fdoc["features"] = [f for f in fdoc["features"] if f["id"] != "feat:debug"]
    write_json(ad / "features.json", fdoc)
    g = run_graph(ad, atlas)
    assert not schema_errors(g)
    assert_layout_holds(g)
    swd = next(x for x in g["groups"] if x["id"] == "grp:main:swd")
    assert swd["home"]["feature"] == "feat:debug" and swd["home"]["missing"] is True
    texts = [r["text"] for r in g["why"]["grp:main:swd"]]
    assert "its home feat:debug is not in features.json" in texts
    assert not any("no feature has taken" in t for t in texts)
    assert "home feature is not in features.json" in g["planes"][1]["reason"]


def test_a_removed_part_returns_to_its_place_and_its_tombstone_ages_out(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    first = run_graph(ad, atlas)
    keep: dict = {}
    edit_netlist(ad, remove_part("R17", keep))
    run_graph(ad, atlas)
    assert "hw:main:R17" in read_json(ad / floorplan.LAYOUT_FILE)["tombstones"]
    edit_netlist(ad, restore_part("R17", keep))
    back = run_graph(ad, atlas)
    assert back["map"]["pos"]["sch"]["hw:main:R17"] == first["map"]["pos"]["sch"]["hw:main:R17"]
    edit_netlist(ad, remove_part("R17", keep))
    for _ in range(floorplan.TOMBSTONE_BUILDS):
        run_graph(ad, atlas)
    assert read_json(ad / floorplan.LAYOUT_FILE)["tombstones"]["hw:main:R17"]["age"] == floorplan.TOMBSTONE_BUILDS - 1
    run_graph(ad, atlas)
    assert "hw:main:R17" not in read_json(ad / floorplan.LAYOUT_FILE)["tombstones"]
