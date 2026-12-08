from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import jsonschema
import pytest

from embarch_atlas import features, floorplan, graph, groupfile, join
from embarch_atlas.common import read_json, write_json

REPO = Path(__file__).resolve().parents[1]
PL1 = REPO / "tests" / "fixtures" / "pl1"
BOARD = "main"
ATLAS_ID = "pl1@a1b2c3d4e5f6"
MODULES = [("fw", "apps/pl1/src/ph_logger.c", "app"), ("fw", "apps/pl1/src/power_mgr.c", "app"), ("fw", "apps/pl1/src/ble_svc.c", "app"),
           ("fw", "lib/ph_cal", "mw"), ("fw", "lib/logstore", "mw"), ("fw", "drivers/adc_afe", "drv"),
           ("fw", "drivers/charger", "drv"), ("fw", "drivers/isense", "drv"), ("zephyr", "subsys/bluetooth", "mw"),
           ("zephyr", "drivers/flash/spi_nor", "drv"), ("zephyr", "drivers/regulator", "drv")]
DT_NODES = {"/soc/adc@50040000/ph_afe": "ph_afe", "/soc/adc@50040000": "adc1", "/charger": "charger", "/isense": "isense",
            "/soc/spi@40013000/flash@0": "logflash", "/regulator-3v3": "vdd_3v3", "/clocks/clk-hse": "clk_hse",
            "/clocks/clk-lse": "clk_lse"}
REQUIREMENTS = {"PL-001": "Log pH every 10 s", "PL-002": "Charge from USB at up to 500 mA",
                "PL-003": "Send readings to the phone app over BLE", "PL-004": "Keep 30 days of readings",
                "PL-006": "Compensate pH for temperature from 5 to 45 °C"}
EXTRA_GROUP_REFS = ["FB2", "R31", "C37"]
OVER_BUDGET = floorplan.BUDGET_PARTS + 1


def make_atlas(tmp: Path, with_map_files: bool = True) -> tuple[Path, Path]:
    ad = tmp / "fw" / "embarch" / "atlas"
    board = ad / "boards" / BOARD
    board.mkdir(parents=True)
    for name in ("netlist.json", "bom.json", "geometry.json"):
        shutil.copy(PL1 / "boards" / BOARD / name, board / name)
    if with_map_files:
        for name in ("roles.json", "groups.json"):
            shutil.copy(PL1 / "boards" / BOARD / name, board / name)
        shutil.copy(PL1 / "features.json", ad / "features.json")
    prd = ad / "docs" / "pl1-prd@1.2"
    (prd / "records").mkdir(parents=True)
    write_json(prd / "doc.json", {"doc_id": "pl1-prd@1.2", "kind": "prd", "title": "PL-1 requirements"})
    (prd / "records" / "requirement.jsonl").write_text("".join(
        json.dumps({"kind": "requirement", "id": f"pl1-prd@1.2:{rid}", "rid": rid, "text": text, "p": 5,
                    "doc": "pl1-prd@1.2"}) + "\n" for rid, text in REQUIREMENTS.items()), encoding="utf-8")
    atlas = ad / "atlases" / ATLAS_ID
    atlas.mkdir(parents=True)
    write_json(atlas / "atlas.json", {"id": ATLAS_ID, "target": "pl1", "board": "pl1", "app": "app",
                                      "schematic_boards": [BOARD], "commit": "a1b2c3d4e5f6" + "0" * 28,
                                      "mcu": {"part": None, "ref": "U1"}, "created": "2026-12-05T12:00:00Z",
                                      "build": {"fw": str(tmp / "fw"), "worktree": str(Path("..") / "..")}})
    return ad, atlas


def run_graph(ad: Path, atlas: Path, relayout: bool = False, pins: dict | None = None) -> dict:
    stamp = read_json(atlas / "atlas.json")
    dt = {"uses": [], "nodes": {path: {"labels": [label], "compats": ["pl1,node"], "okay": True}
                                for path, label in DT_NODES.items()}}
    code = {"modules": {f"code:{root}:{path}": {"id": f"code:{root}:{path}", "layer": layer, "label": path,
                                               "zephyr": root == "zephyr", "path": path + "/", "root": root,
                                               "functions": [], "files": []} for root, path, layer in MODULES},
            "calls": {(f"code:fw:{MODULES[0][1]}", f"code:{r}:{p}"): 1 for r, p, _l in MODULES[1:]},
            "devices": {}, "note": None}
    J, _root, _sysj = join.load_join(ad, atlas, stamp, dt, {"peripherals": {}}, log=lambda *a: None)
    return graph.run(ad, atlas, J, stamp, pins or {"pins": []}, {"candidates": [], "checks": []}, log=lambda *a: None,
                     code=code, relayout=relayout)


@pytest.fixture()
def pl1(tmp_path: Path) -> tuple[Path, Path, dict]:
    ad, atlas = make_atlas(tmp_path)
    return ad, atlas, run_graph(ad, atlas)


def schema_errors(g: dict) -> list[str]:
    validator = jsonschema.Draft202012Validator(read_json(REPO / "schemas" / "graph.schema.json"))
    return [f"{list(e.absolute_path)}: {e.message[:160]}" for e in validator.iter_errors(g)][:10]


def extents(g: dict) -> dict:
    plan = floorplan.Plan(copy.deepcopy(g), floorplan.empty_inputs([BOARD]), None, None, lambda *a: None)
    plan.extents()
    return plan.ext


def part_boxes(g: dict) -> dict[str, list[tuple]]:
    ext = extents(g)
    out: dict[str, list[tuple]] = {}
    for i, at in g["map"]["pos"]["sch"].items():
        l, t, r, b = ext[i]
        out.setdefault(at["in"], []).append((i, (at["x"] + l, at["y"] + t, at["x"] + r, at["y"] + b)))
    return out


def overlapping(boxes: list[tuple]) -> list[tuple]:
    return [(a, b) for k, (a, ra) in enumerate(boxes) for b, rb in boxes[k + 1:] if floorplan.hit(ra, rb)]


def rect(f: dict) -> tuple:
    return (f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"])


def assert_layout_holds(g: dict) -> None:
    prints = {f["id"]: f for f in g["map"]["footprints"]}
    floor = {"x": 0.0, "y": 0.0, "w": g["map"]["w"], "h": g["map"]["h"]}
    for f in prints.values():
        outer = rect(prints[f["parent"]] if f["parent"] else floor)
        inner = rect(f)
        assert outer[0] <= inner[0] and outer[1] <= inner[1] and inner[2] <= outer[2] and inner[3] <= outer[3], f["id"]
    for parent in {f["parent"] for f in prints.values()}:
        assert not overlapping([(f["id"], rect(f)) for f in prints.values() if f["parent"] == parent])
    for container, boxes in part_boxes(g).items():
        assert not overlapping(boxes), container
        for part, (x0, y0, x1, y1) in boxes:
            assert 0 <= x0 and 0 <= y0 and x1 <= prints[container]["w"] and y1 <= prints[container]["h"], part
    for n in g["nodes"]:
        if n["kind"] == "part":
            at = g["map"]["pos"]["sch"][n["id"]]
            assert at["in"] == (n["group"] or f"map:not-grouped:{n['board']}")
            assert (n["x"], n["y"]) == (prints[at["in"]]["x"] + at["x"], prints[at["in"]]["y"] + at["y"])
    for group in g["groups"]:
        strip = "map:no-home" if group["serves"] else "map:unassigned"
        home = group["home"]["feature"] if group["home"] and not group["home"].get("missing") else strip
        assert prints[group["id"]]["parent"] == home
        assert all(0 <= p["x"] <= prints[group["id"]]["w"] and 0 <= p["y"] <= prints[group["id"]]["h"] for p in group["ports"])


def resolves(g: dict, address: str) -> bool:
    kind, _, key = address.partition(":")
    if kind in ("hw", "pin", "periph", "code", "ext"):
        return any(n["id"] == address for n in g["nodes"])
    if kind == "net":
        return key in g["nets"]
    if kind == "grp":
        return any(address == x["id"] or address in x["aliases"] for x in g["groups"])
    if kind == "feat":
        return any(address == x["id"] or address in x["aliases"] for x in g["features"])
    if kind in ("dt", "req"):
        return any(e["id"] == address for e in g["entities"])
    if kind == "prob":
        return any(p["id"] == key for p in g["problems"])
    if kind == "link":
        return any(l["id"] == address for l in g["map"]["links"])
    return False


def test_pl1_graph_is_schema_3_and_validates(pl1):
    _ad, _atlas, g = pl1
    assert g["schema"] == 3 and g["clusters_use"] == "draft-hint" and g["product"]["name"] == "PL-1 pocket pH logger"
    assert not schema_errors(g)
    assert len(g["groups"]) == 18 and len(g["features"]) == 8 and g["counts"]["not_grouped"] == 3
    assert [p["id"] for p in g["planes"]] == ["sch", "feat", "bind", "code", "prod"]
    assert [p["drawn"] for p in g["planes"]] == [True, True, True, False, True]
    assert g["planes"][3]["state"] == "not-read" and g["planes"][3]["reason"].startswith("no flow.json")
    feat = g["planes"][1]
    assert feat["state"] == "moved" and "3 parts not grouped" in feat["reason"] and feat["key"].startswith("features#")


def test_pl1_layout_has_no_overlap_and_everything_sits_inside_its_parent(pl1):
    _ad, _atlas, g = pl1
    assert_layout_holds(g)
    assert {x["layout"] for x in g["groups"]} == {"page", "packed"}
    assert all((x["layout"] == "page") == (x["page"] is not None) for x in g["groups"])


def test_a_page_group_keeps_the_order_the_schematic_page_drew(pl1):
    _ad, _atlas, g = pl1
    parts = {n["id"]: n for n in g["nodes"] if n["kind"] == "part"}
    at = g["map"]["pos"]["sch"]
    kept = total = 0
    for group in g["groups"]:
        if group["layout"] != "page":
            continue
        ids = [m["id"] for m in group["members"] if not m["missing"] and parts[m["id"]].get("box")]
        centre = {i: ((parts[i]["box"][0] + parts[i]["box"][2]) / 2, (parts[i]["box"][1] + parts[i]["box"][3]) / 2) for i in ids}
        for k, a in enumerate(ids):
            for b in ids[k + 1:]:
                for axis, key in ((0, "x"), (1, "y")):
                    on_page = centre[a][axis] - centre[b][axis]
                    if abs(on_page) > 4:
                        total += 1
                        kept += (on_page > 0) == (at[a][key] - at[b][key] > 0)
    assert total and kept / total > 0.97


def test_test_points_are_dots_and_carry_their_lens(pl1):
    _ad, _atlas, g = pl1
    ext = extents(g)
    dots = [n["id"] for n in g["nodes"] if n.get("sym_kind") == "testpoint"]
    assert len(dots) == 10
    assert all(ext[i][3] - ext[i][1] == 2 * floorplan.TEST_POINT_RADIUS for i in dots)
    lenses = {l["id"]: l for l in g["map"]["lenses"]}
    assert lenses["test-points"]["marks"] == sorted(dots) and not lenses["test-points"]["on"]
    assert all(l["count"] == len(l["marks"]) for l in lenses.values())
    loose = {i for b in g["boards"] for i in b["not_grouped"]} | {x["id"] for x in g["groups"] if x["home"] is None}
    assert set(lenses["not-grouped"]["marks"]) == loose
    assert {x["id"] for x in g["groups"] + g["features"] if x["status"] == "proposed"} <= set(lenses["proposed"]["marks"])
    for level in g["map"]["levels"][:3]:
        assert "test-point-dot" in level["planes"]["sch"]["draw"] or level["id"] == "Z0"


def test_graph_agrees_with_the_files_and_every_address_resolves(pl1):
    ad, _atlas, g = pl1
    file_groups = {x["id"]: x for x in read_json(ad / "boards" / BOARD / "groups.json")["groups"]}
    file_features = {x["id"]: x for x in read_json(ad / "features.json")["features"]}
    roles = read_json(ad / "boards" / BOARD / "roles.json")["roles"]
    assert set(file_groups) == {x["id"] for x in g["groups"]}
    overrides = {m["ref"]: m["role"] for x in file_groups.values() for m in x["members"] if "role" in m}
    for n in g["nodes"]:
        if n["kind"] != "part":
            continue
        want = overrides.get(n["ref"]) or roles.get(n["ref"])
        assert (n["role"] is None) == (want is None)
        if want:
            assert (n["role"]["kind"], n["role"]["text"], n["role"]["prov"]) == (want["kind"], want["text"], want["prov"])
    for x in g["groups"]:
        src = file_groups[x["id"]]
        assert (x["status"], x["prov"], x["name"], x["home"]) == (src["status"], src["prov"], src["name"], src["home"])
        assert (x["confirm_cmd"] is None) == (groupfile.confirm_cmd(src, BOARD) is None), x["id"]
    named: list[str] = []
    for x in g["groups"]:
        named += x["anchors"] + [m["id"] for m in x["members"] if not m["missing"]] + x["internal_nets"]
        named += [p["net"] for p in x["ports"]] + [t for p in x["ports"] for t in p["to"]]
    for f in g["features"]:
        named += f["children"] + [l["id"] for k in ("groups", "served_by", "modules", "dt", "requirements", "externals")
                                  for l in f[k] if not l.get("missing")]
        assert (f["confirm_cmd"] is None) == (features.confirm_cmd(file_features[f["id"]], {BOARD: {"groups": list(file_groups.values())}}) is None), f["id"]
    named += [i for plane in g["map"]["pos"].values() for i in plane] + [i for l in g["map"]["lenses"] for i in l["marks"]]
    named += [i for l in g["map"]["links"] for i in [l["a"], l["b"], *l["nets"]]]
    named += list(g["why"]) + [r["target"] for rungs in g["why"].values() for r in rungs if r["target"]]
    named += [i for p in g["planes"] for i in p["moved"]] + [f for e in g["entities"] for f in e["features"]]
    assert not sorted({i for i in named if not resolves(g, i)})
    missing = [l["id"] for f in g["features"] for l in f["externals"] if l.get("missing")]
    assert missing == ["ext:phone-app"]
    ph = next(f for f in g["features"] if f["id"] == "feat:ph-measurement")
    assert ph["children"] == ["feat:ph-temp-comp"] and ph["roll"]["groups"] == 4
    module = next(n for n in g["nodes"] if n["id"] == "code:fw:drivers/isense")
    assert module["features"] == [{"id": "feat:charging", "prov": "deterministic"}]


def test_why_ladder_never_leaves_a_rung_blank(pl1):
    _ad, _atlas, g = pl1
    wanted = {n["id"] for n in g["nodes"] if n["kind"] == "part"} | {x["id"] for x in g["groups"] + g["features"]}
    assert wanted == set(g["why"])
    for rungs in g["why"].values():
        assert rungs and all(r["text"] for r in rungs)
        assert all(r["empty"] == (r["prov"] is None and r["target"] is None) or r["rung"] in ("role", "problem") for r in rungs)
    shunt = g["why"][f"hw:{BOARD}:R17"]
    assert [r["rung"] for r in shunt][:3] == ["role", "group", "feature"]
    assert any(r["rung"] == "needed-by" and r["target"] == "req:PL-002" for r in shunt)


def test_links_bundle_nets_per_feature_pair_and_stay_off_other_tiles(pl1):
    _ad, _atlas, g = pl1
    links = g["map"]["links"]
    tops = {f["id"]: f for f in g["map"]["footprints"] if f["parent"] is None}
    assert links and len({l["id"] for l in links}) == len(links)
    for l in links:
        assert l["a"] in tops and l["b"] in tops and l["a"] != l["b"] and l["n"] == len(l["nets"]) >= 1
        assert not any(g["nets"][n[4:]]["ground"] for n in l["nets"])
        for (x0, y0), (x1, y1) in zip(l["pts"], l["pts"][1:]):
            for step in range(1, 20):
                x, y = x0 + (x1 - x0) * step / 20, y0 + (y1 - y0) * step / 20
                crossed = [t["id"] for t in tops.values() if t["id"] not in (l["a"], l["b"])
                           and t["x"] < x < t["x"] + t["w"] and t["y"] < y < t["y"] + t["h"]]
                assert not crossed, (l["id"], crossed)


def test_a_rebuild_keeps_every_place(pl1):
    ad, atlas, first = pl1
    assert read_json(ad / floorplan.LAYOUT_FILE)["footprints"] == first["map"]["footprints"]
    second = run_graph(ad, atlas)
    assert second["map"]["footprints"] == first["map"]["footprints"] and second["map"]["pos"] == first["map"]["pos"]
    assert [(x["id"], x["layout"], x["page"]) for x in second["groups"]] == [(x["id"], x["layout"], x["page"]) for x in first["groups"]]


def add_group(ad: Path, refs: list[str], home: str | None) -> str:
    path = ad / "boards" / BOARD / "groups.json"
    data = read_json(path)
    gid = f"grp:{BOARD}:{refs[0].lower()}"
    data["groups"].append({"id": gid, "aliases": [], "name": "Added group", "purpose": None, "status": "proposed",
                           "prov": "deterministic", "origin": "deterministic", "drafted": "2026-12-05", "confirmed": None,
                           "basis": [], "cites": [], "anchors": [], "members": [{"ref": r, "prov": "deterministic"} for r in refs],
                           "ports": [], "template": None, "instance": None,
                           "home": {"feature": home, "prov": "deterministic", "basis": None} if home else None, "serves": []})
    write_json(path, data)
    return gid


def test_one_added_group_does_not_reshuffle_the_board(pl1):
    ad, atlas, first = pl1
    gid = add_group(ad, EXTRA_GROUP_REFS, "feat:debug")
    second = run_graph(ad, atlas)
    assert not schema_errors(second)
    assert_layout_holds(second)
    before = {f["id"]: f for f in first["map"]["footprints"]}
    after = {f["id"]: f for f in second["map"]["footprints"]}
    assert set(after) - set(before) == {gid} and after[gid]["parent"] == "feat:debug"
    listed = set(second["map"]["moved"]["ids"])
    for fid, was in before.items():
        if fid.startswith("map:"):
            continue
        if (after[fid]["x"], after[fid]["y"]) != (was["x"], was["y"]):
            assert fid in listed and after[fid]["parent"].startswith("map:"), fid
            continue
        assert after[fid]["w"] >= was["w"] and after[fid]["h"] >= was["h"]
    moved = {f"hw:{BOARD}:{r}" for r in EXTRA_GROUP_REFS}
    for part, was in first["map"]["pos"]["sch"].items():
        if part not in moved and not was["in"].startswith("map:"):
            assert second["map"]["pos"]["sch"][part] == was, part
    assert all(second["map"]["pos"]["sch"][p]["in"] == gid for p in moved)


def test_a_feature_that_outgrows_its_tile_pushes_and_keeps_the_order(pl1):
    ad, atlas, first = pl1
    netlist = read_json(ad / "boards" / BOARD / "netlist.json")
    grouped = {m["ref"] for x in read_json(ad / "boards" / BOARD / "groups.json")["groups"] for m in x["members"]}
    assert set(EXTRA_GROUP_REFS) <= set(netlist["components"]) - grouped
    for k, ref in enumerate(EXTRA_GROUP_REFS):
        add_group(ad, [ref], "feat:ble-link")
    second = run_graph(ad, atlas)
    assert_layout_holds(second)
    before = {f["id"]: f for f in first["map"]["footprints"]}
    after = {f["id"]: f for f in second["map"]["footprints"]}
    for fid, was in before.items():
        if was["parent"]:
            parent_was, parent_now = before[was["parent"]], after[was["parent"]]
            assert (after[fid]["x"] - parent_now["x"], after[fid]["y"] - parent_now["y"]) == (was["x"] - parent_was["x"], was["y"] - parent_was["y"])
    tops = [f for f in before if before[f]["parent"] is None]
    assert sorted(tops, key=lambda f: (before[f]["y"], before[f]["x"])) == sorted(tops, key=lambda f: (after[f]["y"], after[f]["x"]))


def test_a_tile_keeps_room_for_its_name_at_the_fitted_zoom(pl1):
    ad, atlas, g = pl1
    kept = read_json(ad / floorplan.LAYOUT_FILE)
    home = g["map"]["home"]
    upp = floorplan.Plan.upp_for(home["w"], home["h"])
    assert kept["upp"] >= 0.9 * upp
    assert floorplan.FEATURE_HEAD <= kept["head"] <= floorplan.FEATURE_HEAD_MAX
    names = {f["id"]: f["name"] for f in g["features"]}
    by = {f["id"]: f for f in g["map"]["footprints"]}
    for f in by.values():
        if f["kind"] == "feature":
            _one, two = floorplan.name_chars(names[f["id"]])
            need = (two * floorplan.NAME_CHAR_PX + floorplan.NAME_PAD_PX) * kept["upp"]
            assert f["w"] - 2 * floorplan.FEATURE_PAD >= min(need, floorplan.FEATURE_MIN_W_MAX) - 1, f["id"]
            assert f["head"] == kept["heads"][f["id"]] >= floorplan.FEATURE_HEAD
            first = min((c["y"] for c in by.values() if c["parent"] == f["id"]), default=None)
            assert first is None or first - f["y"] >= f["head"]
    again = run_graph(ad, atlas)
    assert read_json(ad / floorplan.LAYOUT_FILE)["head"] == kept["head"]
    assert again["map"]["footprints"] == g["map"]["footprints"]


def test_every_printed_confirm_command_runs(pl1, capsys):
    from embarch_atlas import cli
    ad, _atlas, g = pl1
    printed = [x["confirm_cmd"] for x in g["groups"] + g["features"] if x["confirm_cmd"]]
    assert printed
    for line in printed:
        words = line.split()
        assert words[0] == "embarch-atlas"
        assert cli.main(["--atlas-dir", str(ad)] + words[1:]) == 0, line
    capsys.readouterr()


def test_relayout_starts_from_scratch(pl1):
    ad, atlas, first = pl1
    add_group(ad, EXTRA_GROUP_REFS, "feat:debug")
    kept = run_graph(ad, atlas)
    fresh = run_graph(ad, atlas, relayout=True)
    assert_layout_holds(fresh)
    assert fresh["map"]["moved"]["mode"] == "all" and kept["map"]["moved"]["mode"] != "all"


def test_the_first_cut_into_features_lays_the_floor_out_again(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    groups_file = ad / "boards" / BOARD / "groups.json"
    with_homes = groups_file.read_text()
    doc = json.loads(with_homes)
    for g in doc["groups"]:
        g["home"], g["serves"] = None, []
    write_json(groups_file, doc)
    features_file = ad / "features.json"
    with_features = features_file.read_text()
    features_file.unlink()
    strips_only = run_graph(ad, atlas)
    assert strips_only["features"] == []
    groups_file.write_text(with_homes)
    features_file.write_text(with_features)
    cut = run_graph(ad, atlas)
    assert_layout_holds(cut)
    assert cut["map"]["footprints"] == run_graph(ad, atlas, relayout=True)["map"]["footprints"]


def test_without_the_map_files_every_part_sits_in_the_not_grouped_strip(tmp_path):
    ad, atlas = make_atlas(tmp_path, with_map_files=False)
    g = run_graph(ad, atlas)
    assert not schema_errors(g)
    assert_layout_holds(g)
    strip = f"map:not-grouped:{BOARD}"
    assert g["groups"] == [] and g["features"] == [] and g["map"]["links"] == []
    assert {f["id"] for f in g["map"]["footprints"]} == {"map:unassigned", "map:no-home", "map:origin", strip}
    assert all(f.get("chip") for f in g["map"]["footprints"] if f["id"] not in (strip, "map:origin"))
    assert g["map"]["origin"]["rung"] == 3 and "no circuit group" in g["map"]["origin"]["reason"]
    parts = [n for n in g["nodes"] if n["kind"] == "part"]
    assert len(parts) == 106 and all(g["map"]["pos"]["sch"][n["id"]]["in"] == strip for n in parts)
    assert all(n["group"] is None and n["role"] is None and n["member_prov"] is None for n in parts)
    assert g["planes"][1]["state"] == "not-read"
    assert [w["code"] for w in g["map"]["warnings"]] == ["feature-count"]
    assert all(rungs[1]["empty"] and rungs[1]["rung"] == "group" for i, rungs in g["why"].items() if i.startswith("hw:"))


def test_level_budgets_are_kept_or_warned(pl1):
    ad, atlas, g = pl1
    assert [(l["id"], l["budget"]) for l in g["map"]["levels"]] == [("Z0", 12), ("Z1", 15), ("Z2", 60), ("Z3", None)]
    assert g["map"]["warnings"] == []
    assert max(len(f["groups"]) + len(f["children"]) for f in g["features"]) <= floorplan.BUDGET_BLOCKS
    assert max(x["roll"]["parts"] for x in g["groups"]) <= floorplan.BUDGET_PARTS
    path = ad / "boards" / BOARD / "groups.json"
    data = read_json(path)
    refs = sorted(read_json(ad / "boards" / BOARD / "netlist.json")["components"])[:OVER_BUDGET]
    data["groups"] = [{**data["groups"][0], "members": [{"ref": r, "prov": "deterministic"} for r in refs], "anchors": [],
                       "ports": []}]
    write_json(path, data)
    features = read_json(ad / "features.json")
    features["features"] = features["features"][:1]
    write_json(ad / "features.json", features)
    crowded = run_graph(ad, atlas)
    assert_layout_holds(crowded)
    codes = {(w["code"], w["entity"]) for w in crowded["map"]["warnings"]}
    assert ("level-budget", data["groups"][0]["id"]) in codes and ("feature-count", None) in codes


def test_keep_and_place_keeps_origins_and_fills_free_room():
    kept = {"a": (0.0, 0.0), "b": (60.0, 0.0)}
    at = floorplan.keep_and_place([("a", 50.0, 50.0), ("b", 50.0, 50.0), ("c", 40.0, 40.0)], kept, (0.0, 0.0), (200.0, 200.0), 10.0)
    assert at["a"] == (0.0, 0.0) and at["b"] == (60.0, 0.0) and at["c"] == (120.0, 0.0)
    grown = floorplan.keep_and_place([("a", 80.0, 50.0), ("b", 50.0, 50.0)], kept, (0.0, 0.0), (200.0, 200.0), 10.0)
    assert grown["a"] == (0.0, 0.0) and grown["b"] == (60.0, 60.0)


def test_squeeze_closes_voids_and_keeps_the_order():
    ext = {k: (-5.0, -5.0, 5.0, 5.0) for k in "abc"}
    out = floorplan.squeeze({"a": (0.0, 0.0), "b": (100.0, 0.0), "c": (100.0, 300.0)}, ext, 10.0)
    assert out == {"a": (0.0, 0.0), "b": (20.0, 0.0), "c": (20.0, 20.0)}
