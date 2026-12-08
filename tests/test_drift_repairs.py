from __future__ import annotations

import shutil
from pathlib import Path

from embarch_atlas import floorplan, flow
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_image
from test_floorplan import BOARD, assert_layout_holds, make_atlas, run_graph, schema_errors


def fw_pins(rows: list[tuple[str, str, int, list[tuple[str, str, str | None]]]]) -> dict:
    out = []
    for port, net, pin, uses in rows:
        out.append({"port": port, "net": net, "key": f"{BOARD}:U1-{pin}", "num": str(pin), "io": True, "rail": False, "far": [],
                    "dt": [{"kind": kind, "label": label, "prop": "pinctrl-0" if kind == "pinctrl" else "gpios", "func": func}
                           for kind, label, func in uses]})
    return {"pins": out}


FW_A = fw_pins([("PA0", "PH_ADC", 9, [("pinctrl", "adc1", "ADC1_IN5")]),
                ("PA4", "LOG_FLASH_NCS", 13, [("gpio", "spi1", None)])])
FW_B = fw_pins([("PA0", "PH_ADC", 9, [("pinctrl", "adc1", "ADC1_IN5"), ("gpio", "ph_afe", None)]),
                ("PA4", "LOG_FLASH_NCS", 13, [("gpio", "spi1", None)]),
                ("PA8", "STAT_LED", 17, [("gpio", "led_status_with_a_long_label", None)]),
                ("PA9", "EXP_I2C_SCL", 18, [("pinctrl", "i2c1", "I2C1_SCL")])])


def placed(g: dict) -> tuple:
    return g["map"]["footprints"], g["map"]["pos"]["sch"]


def test_firmware_text_sizes_no_hardware_footprint(tmp_path):
    ad_a, atlas_a = make_atlas(tmp_path / "a")
    ad_b, atlas_b = make_atlas(tmp_path / "b")
    a = run_graph(ad_a, atlas_a, pins=FW_A)
    b = run_graph(ad_b, atlas_b, pins=FW_B)
    assert any(n.get("fw") for n in b["nets"].values())
    assert {k: n.get("fw", {}).get("text") for k, n in a["nets"].items()} != {k: n.get("fw", {}).get("text") for k, n in b["nets"].items()}
    assert placed(a) == placed(b)
    again = run_graph(ad_a, atlas_a, pins=FW_B)
    assert placed(again) == placed(a)
    back = run_graph(ad_a, atlas_a, pins=FW_A)
    assert placed(back) == placed(a)


def test_the_firmware_slot_keeps_the_widest_text_any_build_gave(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    run_graph(ad, atlas, pins=FW_B)
    wide = read_json(ad / floorplan.LAYOUT_FILE)["fw_slots"]
    run_graph(ad, atlas, pins=FW_A)
    kept = read_json(ad / floorplan.LAYOUT_FILE)["fw_slots"]
    assert kept == wide and f"{BOARD}:STAT_LED" in kept and kept[f"{BOARD}:STAT_LED"] > 0


def test_extents_round_up_to_the_module(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    run_graph(ad, atlas)
    ext = read_json(ad / floorplan.LAYOUT_FILE)["ext"]
    solid = {i: e for i, e in ext.items() if e[3] - e[1] != 2 * floorplan.TEST_POINT_RADIUS}
    assert solid and all(v % floorplan.EXTENT_MODULE == 0 for e in solid.values() for v in e)


def set_value(ad: Path, ref: str, value: str) -> None:
    path = ad / "boards" / BOARD / "netlist.json"
    nl = read_json(path)
    nl["components"][ref]["value"] = value
    write_json(path, nl)


def test_a_value_change_moves_no_sibling(tmp_path):
    for ref in ("R1", "C20"):
        ad, atlas = make_atlas(tmp_path / ref)
        first = run_graph(ad, atlas)
        group = first["map"]["pos"]["sch"][f"hw:{BOARD}:{ref}"]["in"]
        set_value(ad, ref, "4.7uF 50V X7R 10% 1206 long value")
        second = run_graph(ad, atlas)
        assert not schema_errors(second)
        assert_layout_holds(second)
        was, now = first["map"]["pos"]["sch"], second["map"]["pos"]["sch"]
        siblings = [i for i, at in was.items() if at["in"] == group and i != f"hw:{BOARD}:{ref}"]
        assert siblings and all(now[i] == was[i] for i in siblings), ref


def cli_run(ad: Path, *argv: str) -> int:
    from embarch_atlas import cli
    return cli.main(["--atlas-dir", str(ad), *argv])


def map_files(ad: Path, atlas: Path) -> dict[str, bytes]:
    return {**pl1_fw.root_bytes(ad), "chain.json": (atlas / "chain.json").read_bytes()}


def test_the_map_step_twice_leaves_every_file_byte_identical(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    groups = read_json(ad / "boards" / BOARD / "groups.json")
    next(g for g in groups["groups"] if g["id"] == f"grp:{BOARD}:log-flash")["home"] = None
    write_json(ad / "boards" / BOARD / "groups.json", groups)
    fdoc = read_json(ad / "features.json")
    store = next(f for f in fdoc["features"] if f["id"] == "feat:log-storage")
    store["dt"].append({"id": "dt:spi1", "prov": "llm-unverified", "basis": "drafted", "cite": None, "missing": True})
    write_json(ad / "features.json", fdoc)
    pl1_fw.map_step(ad, atlas, "A")
    first = map_files(ad, atlas)
    pl1_fw.map_step(ad, atlas, "A")
    assert map_files(ad, atlas) == first
    assert read_json(atlas / "chain.json")["homes"][f"grp:{BOARD}:log-flash"]["feature"] == "feat:log-storage"


def test_missing_and_unresolved_are_apart_and_requirements_are_checked(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    fdoc = read_json(ad / "features.json")
    ph = next(f for f in fdoc["features"] if f["id"] == "feat:ph-measurement")
    ph["dt"].append({"id": "dt:zephyr,user", "prov": "llm-unverified", "basis": None, "cite": None})
    ph["modules"].append({"id": "code:fw:lib/not_built", "prov": "llm-unverified", "basis": None, "cite": None})
    ph["requirements"].append({"id": "req:PL-099", "prov": "llm-unverified", "basis": None, "cite": None})
    write_json(ad / "features.json", fdoc)
    pl1_fw.map_step(ad, atlas, "A")
    ph = next(f for f in read_json(ad / "features.json")["features"] if f["id"] == "feat:ph-measurement")
    by = {l["id"]: l for k in ("dt", "modules", "requirements") for l in ph[k]}
    gone = set(read_json(atlas / "chain.json")["missing"]["feat:ph-measurement"])
    assert by["dt:zephyr,user"].get("unresolved") and "dt:zephyr,user" not in gone
    assert "code:fw:lib/not_built" in gone and not by["code:fw:lib/not_built"].get("unresolved")
    assert "req:PL-099" in gone and "req:PL-001" not in gone and "dt:adc1" not in gone
    assert not any(l.get("missing") for l in by.values()) and not by["dt:adc1"].get("unresolved")


def test_an_ingest_naming_an_unknown_requirement_or_kind_is_refused(tmp_path, capsys):
    ad, _atlas = make_atlas(tmp_path)
    before = (ad / "features.json").read_bytes()
    answer = tmp_path / "answer.json"
    write_json(answer, {"features": [
        {"id": "sensing", "name": "Sensing", "kind": "sensor", "cites": ["sch:main:3"]},
        {"id": "alarm", "name": "Alarm", "cites": ["sch:main:3"], "requirements": ["req:NO-SUCH"]},
        {"id": "bad-node", "name": "Bad", "cites": ["sch:main:3"], "dt": ["dt:zephyr,user"]}]})
    assert cli_run(ad, "features", "ingest", str(answer)) == 1
    out = capsys.readouterr().out
    assert "kind is product or commons" in out and "req:NO-SUCH" in out and "zephyr,user" in out
    assert {f["id"] for f in read_json(ad / "features.json")["features"]} == {f["id"] for f in __import__("json").loads(before)["features"]}
    write_json(answer, [{"id": "x"}])
    assert cli_run(ad, "groups", "ingest", str(answer)) == 1
    assert "JSON object" in capsys.readouterr().out


def test_cli_edits_that_would_write_an_invalid_file_are_refused(tmp_path, capsys):
    ad, _atlas = make_atlas(tmp_path)
    feats, groups = (ad / "features.json").read_bytes(), (ad / "boards" / BOARD / "groups.json").read_bytes()
    assert cli_run(ad, "declare-feature", "charging", "--unlink", "module=drivers/charger") == 2
    assert cli_run(ad, "declare-feature", "charging", "--link", "modules") == 2
    assert cli_run(ad, "declare-feature", "charging", "--link", "requirements=req:NO-SUCH") == 2
    assert cli_run(ad, "declare-group", BOARD, "d4", "--home", "no-such-feature") == 2
    assert cli_run(ad, "declare-group", BOARD, "d4", "--serves", "no-such-feature") == 2
    capsys.readouterr()
    assert (ad / "features.json").read_bytes() == feats and (ad / "boards" / BOARD / "groups.json").read_bytes() == groups


def test_a_json_typo_in_an_owned_file_stops_the_map_step_and_the_lookups_say_so(tmp_path):
    import pytest
    from embarch_atlas import query
    ad, atlas = pl1_fw.make(tmp_path)
    groups = (ad / "boards" / BOARD / "groups.json").read_bytes()
    (ad / "features.json").write_text('{"schema": 1, "product": "x", "features": [ }')
    with pytest.raises(SystemExit) as stop:
        pl1_fw.map_step(ad, atlas, "A")
    assert "features.json" in str(stop.value) and "line 1" in str(stop.value)
    assert (ad / "boards" / BOARD / "groups.json").read_bytes() == groups
    for answer in (query.group(query.Atlas(ad), "R17"), query.feature(query.Atlas(ad)), query.why(query.Atlas(ad), "R17"),
                   query.map_link(query.Atlas(ad), "hw:main:R17")):
        assert "features.json" in answer and "not valid JSON" in answer


def copied_project(tmp_path: Path, worktree: str) -> tuple[Path, Path, dict]:
    from test_join import make_project
    ad, atlas = make_project(tmp_path)
    stamp = read_json(atlas / "atlas.json")
    stamp["build"]["worktree"] = worktree
    stamp["build"]["fw"] = None
    stamp["build"]["zephyr_base"] = "/zb"
    write_json(atlas / "atlas.json", stamp)
    return ad, atlas, stamp


def test_a_copied_atlas_whose_elf_paths_resolve_nowhere_stops_and_names_the_path(tmp_path):
    import pytest
    from embarch_atlas import graph
    from test_graph import NM, OBJDUMP
    ad, atlas, stamp = copied_project(tmp_path, str(Path("..") / ".." / "nowhere"))
    with pytest.raises(SystemExit) as stop:
        graph.code_model(ad, atlas, stamp, {"nodes": {}}, nm_text=NM.format(wt="/old/place/fw", zb="/zb"), objdump_text=OBJDUMP)
    assert "/old/place/fw/app/src/main.c" in str(stop.value) and "build.worktree" in str(stop.value)


def test_elf_paths_are_remapped_by_their_trailing_worktree_part(tmp_path):
    from embarch_atlas import graph
    from test_graph import NM, OBJDUMP
    tail = Path(".work") / "a1b2c3d4e5f6" / "fw"
    ad, atlas, stamp = copied_project(tmp_path, str(tail))
    old = f"/elsewhere/embarch/atlas/{tail.as_posix()}"
    code = graph.code_model(ad, atlas, stamp, {"nodes": {}}, nm_text=NM.format(wt=old, zb="/zb"), objdump_text=OBJDUMP)
    assert {"code:fw:lib/led", "code:fw:drivers"} <= set(code["modules"])


def test_a_copy_whose_old_worktree_sits_under_the_firmware_repo_is_remapped_too():
    from embarch_atlas import graph
    roots = graph.Roots(Path("/copy/atlas"), {"build": {"worktree": ".work/a1b2c3d4e5f6/fw", "fw": "/repos/fw"}})
    old = "/repos/fw/embarch/atlas/.work/a1b2c3d4e5f6/fw/lib/led/led.c"
    assert roots.split(old) == ("fw", "lib/led/led.c")
    assert roots.split("/repos/fw/lib/led/led.c") == ("fw", "lib/led/led.c")


def chain_kinds(atlas: Path) -> set[str]:
    return {l["kind"] for links in read_json(atlas / "chain.json")["groups"].values() for l in links}


def test_the_flow_links_feed_no_home_link_or_hop_and_two_builds_leave_the_owned_files_alone(tmp_path):
    plain_ad, plain = pl1_fw.make(tmp_path / "plain")
    ad, atlas = pl1_fw.make(tmp_path / "flow")
    shutil.copy(pl1_image.FW / "flow.json", atlas / "flow.json")
    pl1_fw.build(plain_ad, plain)
    pl1_fw.build(ad, atlas)
    first = map_files(ad, atlas)
    pl1_fw.build(ad, atlas)
    assert map_files(ad, atlas) == first
    assert {"api", "entry", "msg"} <= chain_kinds(atlas) and not chain_kinds(plain) & set(flow.CHAIN_KINDS)
    with_flow, without = read_json(atlas / "chain.json"), read_json(plain / "chain.json")
    for key in ("homes", "serves", "links", "missing", "supplies"):
        assert with_flow[key] == without[key], key
    no_bench = lambda ps: [{k: v for k, v in p.items() if k != "bench"} for p in ps]
    assert no_bench(with_flow["peripherals"]) == no_bench(without["peripherals"])
    assert not any(p["bench"] for p in without["peripherals"])
    assert pl1_fw.root_bytes(ad) == pl1_fw.root_bytes(plain_ad)

    def hops(a: Path) -> list:
        return [(s["at"], s["hop"]) for c in read_json(a / "organize.json")["chains"] for s in c["stages"]]
    assert hops(atlas) == hops(plain)


def test_an_activity_takes_its_feature_from_a_rule_derived_link_and_the_flow_file_is_stable(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    write_json(atlas / "flow.json", pl1_image.flow_of_fixture(read_json(ad / "features.json")))
    shell = next(a for a in read_json(atlas / "flow.json")["activities"] if a["id"] == "act:shell-charger")
    assert shell["feature"] is None
    pl1_fw.map_step(ad, atlas)
    first = (atlas / "flow.json").read_bytes()
    pl1_fw.map_step(ad, atlas)
    assert (atlas / "flow.json").read_bytes() == first
    derived = {(fid, l["id"]) for fid, kinds in read_json(atlas / "chain.json")["links"].items() for l in kinds.get("modules") or []}
    declared = {l["id"] for f in read_json(ad / "features.json")["features"] for l in f["modules"]}
    placed = [a["id"] for a in read_json(atlas / "flow.json")["activities"]
              if (a["feature"], a["module"]) in derived and a["module"] not in declared]
    assert "act:shell-charger" in placed
