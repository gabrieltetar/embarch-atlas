from __future__ import annotations

from pathlib import Path

from embarch_atlas import circuits, cli, groupfile, mapq, query, roles
from embarch_atlas.common import read_json, write_json

import pl1_fw
from pl1_board import copy_pl1, pl1_view
from test_floorplan import BOARD, make_atlas, run_graph, schema_errors

GROUPS = Path("boards") / BOARD / "groups.json"


def run(ad: Path, *argv: str) -> int:
    return cli.main(["--atlas-dir", str(ad), *argv])


def group(ad: Path, slug: str) -> dict:
    return groupfile.find(groupfile.load(ad, BOARD), slug)


def feature(ad: Path, slug: str) -> dict:
    return next(f for f in read_json(ad / "features.json")["features"] if f["id"] == f"feat:{slug}")


def edit_netlist(ad: Path, fn) -> None:
    path = ad / "boards" / BOARD / "netlist.json"
    nl = read_json(path)
    fn(nl)
    write_json(path, nl)


def set_value(ref: str, value: str):
    def fn(nl):
        nl["components"][ref]["value"] = value
    return fn


def rename_net(old: str, new: str):
    def fn(nl):
        for c in nl["components"].values():
            for p in (c.get("pins") or {}).values():
                if p.get("net") == old:
                    p["net"] = new
        if old in nl["nets"]:
            nl["nets"][new] = nl["nets"].pop(old)
    return fn


def rename_part(old: str, new: str):
    def fn(nl):
        c = nl["components"].pop(old)
        c["parts"] = [new]
        nl["components"][new] = c
        for n in nl["nets"].values():
            if isinstance(n, dict) and "pins" in n:
                n["pins"] = [p.replace(f"{old}-", f"{new}-") if p.startswith(f"{old}-") else p for p in n["pins"]]
            elif isinstance(n, list):
                n[:] = [p.replace(f"{old}-", f"{new}-") if isinstance(p, str) and p.startswith(f"{old}-") else p for p in n]
    return fn


def remove_part(ref: str, keep: dict):
    def fn(nl):
        keep[ref] = nl["components"].pop(ref)
    return fn


def restore_part(ref: str, keep: dict):
    def fn(nl):
        nl["components"][ref] = keep[ref]
    return fn


def test_a_value_change_inside_a_confirmed_group_flips_it_and_marks_the_member(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.map_step(ad, atlas)
    assert run(ad, "declare-group", BOARD, "charge-sense", "--confirm") == 0
    r17 = next(m for m in group(ad, "charge-sense")["members"] if m["ref"] == "R17")
    assert r17["fp"]["value"] == "10m" and r17["role"]["prov"] == "engineer-confirmed"
    edit_netlist(ad, set_value("R17", "20m"))
    pl1_fw.map_step(ad, atlas)
    g = group(ad, "charge-sense")
    assert g["status"] == "confirmed-members-changed"
    r17 = next(m for m in g["members"] if m["ref"] == "R17")
    assert {"field": "value", "was": "10m", "now": "20m"} in r17["changed"]
    assert not any(m.get("changed") for m in g["members"] if m["ref"] != "R17")
    graph = pl1_fw.build(ad, atlas)
    assert not schema_errors(graph)
    member = next(m for x in graph["groups"] if x["id"] == "grp:main:charge-sense" for m in x["members"] if m["id"] == "hw:main:R17")
    assert member["changed"][0]["field"] == "value"


def test_a_role_that_would_change_is_listed_after_confirming(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.map_step(ad, atlas)
    assert run(ad, "declare-group", BOARD, "charge-sense", "--confirm") == 0
    edit_netlist(ad, set_value("R17", "10k"))
    pl1_fw.map_step(ad, atlas)
    r17 = next(m for m in group(ad, "charge-sense")["members"] if m["ref"] == "R17")
    assert {c["field"] for c in r17["changed"]} >= {"value", "role"}
    assert r17["role"]["kind"] == "shunt"


def test_a_part_that_leaves_and_comes_back_leaves_the_group_confirmed(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.map_step(ad, atlas)
    assert run(ad, "declare-group", BOARD, "charge-sense", "--confirm") == 0
    keep: dict = {}
    edit_netlist(ad, remove_part("R17", keep))
    pl1_fw.map_step(ad, atlas)
    assert group(ad, "charge-sense")["status"] == "confirmed-members-changed"
    edit_netlist(ad, restore_part("R17", keep))
    pl1_fw.map_step(ad, atlas)
    g = group(ad, "charge-sense")
    assert g["status"] == "confirmed" and not any(m.get("missing") or m.get("changed") for m in g["members"])


def test_confirming_holds_the_home_when_the_firmware_link_goes(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    doc = read_json(ad / GROUPS)
    next(g for g in doc["groups"] if g["id"] == "grp:main:log-flash")["home"] = None
    write_json(ad / GROUPS, doc)
    assert run(ad, "declare-feature", "log-storage", "--link", "dt=dt:spi1") == 0
    pl1_fw.map_step(ad, atlas, "A")
    assert group(ad, "log-flash")["home"] is None
    assert read_json(atlas / "chain.json")["homes"]["grp:main:log-flash"]["prov"] == "deterministic"
    assert run(ad, "declare-group", BOARD, "log-flash", "--confirm") == 0
    home = group(ad, "log-flash")["home"]
    assert (home["feature"], home["prov"]) == ("feat:log-storage", "engineer-confirmed") and "spi1" in home["basis"]
    pl1_fw.map_step(ad, atlas, "C")
    assert group(ad, "log-flash")["home"]["feature"] == "feat:log-storage"


def test_an_auto_named_net_renamed_by_a_rework_keeps_its_old_address(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    edit_netlist(ad, rename_net("PH_GAIN_FB", "NetR12_2"))
    pl1_fw.map_step(ad, atlas)
    edit_netlist(ad, rename_net("NetR12_2", "NetC9_1"))
    pl1_fw.map_step(ad, atlas)
    assert read_json(ad / "boards" / BOARD / "net_aliases.json")["aliases"] == {"NetC9_1": ["NetR12_2"]}
    M = mapq.MapData(ad, atlas)
    assert mapq.exists(M, "net:main:NetR12_2") and M.net_name(BOARD, "NetR12_2") == "NetC9_1"
    graph = pl1_fw.build(ad, atlas)
    assert graph["nets"]["main:NetC9_1"]["aliases"] == ["main:NetR12_2"]


def test_an_edit_holds_the_field_it_edits_and_never_confirms_a_draft(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    assert run(ad, "declare-group", BOARD, "u8", "--serves", "ble-link") == 0
    u8 = group(ad, "u8")
    assert (u8["prov"], u8["status"]) == ("llm-unverified", "proposed")
    assert next(s for s in u8["serves"] if s["feature"] == "feat:ble-link")["prov"] == "engineer-declared"
    assert run(ad, "declare-group", BOARD, "u8", "--name", "Gain stage") == 0
    u8 = group(ad, "u8")
    assert (u8["prov"], u8["status"], u8["fields"]) == ("llm-unverified", "proposed", {"id": "engineer-declared", "name": "engineer-declared"})
    assert run(ad, "declare-feature", "ble-link", "--link", "modules=code:fw:app/radio") == 0
    ble = feature(ad, "ble-link")
    assert (ble["prov"], ble["status"]) == ("llm-unverified", "proposed")
    assert run(ad, "declare-feature", "log-storage", "--new") == 2
    assert feature(ad, "log-storage")["status"] == "proposed"
    graph = run_graph(ad, atlas)
    assert not schema_errors(graph)
    gu8 = next(x for x in graph["groups"] if x["id"] == "grp:main:gain-filter")
    assert gu8["status"] == "proposed" and gu8["fields"]["name"] == "engineer-declared" and gu8["confirm_cmd"]
    proposed = next(l for l in graph["map"]["lenses"] if l["id"] == "proposed")["marks"]
    assert "grp:main:gain-filter" in proposed and "feat:ble-link" in proposed
    assert run(ad, "declare-group", BOARD, "u8", "--confirm") == 0
    assert "fields" not in group(ad, "u8")


def test_confirm_commands_are_printed_wherever_a_draft_remains(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    graph = run_graph(ad, atlas)
    feats = {f["id"]: f for f in graph["features"]}
    assert feats["feat:ph-measurement"]["status"] == "confirmed" and feats["feat:ph-measurement"]["confirm_cmd"]
    assert feats["feat:charging"]["confirm_cmd"]
    for line in [x["confirm_cmd"] for x in graph["groups"] + graph["features"] if x["confirm_cmd"]]:
        assert run(ad, *line.split()[1:]) == 0, line
    again = run_graph(ad, atlas)
    assert not [x["id"] for x in again["groups"] + again["features"] if x["confirm_cmd"]]


def test_a_drafted_home_is_tagged_on_the_groups_feature_rung(tmp_path):
    ad, atlas = make_atlas(tmp_path)
    graph = run_graph(ad, atlas)
    rung = next(r for r in graph["why"]["grp:main:gain-filter"] if r["rung"] == "feature")
    assert rung["target"] == "feat:ph-measurement" and rung["prov"] == "llm-unverified"
    M = mapq.MapData(ad, atlas)
    _src, text = mapq.why_answer(M, "grp:main:gain-filter")
    line = next(x for x in text.splitlines() if x.strip().startswith("feature:"))
    assert "proposed" in line and "home llm-unverified" in line


def test_an_engineer_home_follows_a_rule_group_whose_anchor_was_renumbered(tmp_path):
    ad = copy_pl1(tmp_path)

    def rule_pass(view=None):
        V = view or pl1_view(ad)
        R = roles.board_roles(V)
        doc = groupfile.load(ad, BOARD)
        rep = groupfile.merge(doc, V, circuits.candidate_groups(V, R), "0" * 64, "2026-12-05", R=R)
        groupfile.save(ad, BOARD, doc)
        return doc, rep

    doc, _ = rule_pass()
    g = groupfile.find(doc, "u6")
    g["home"] = {"feature": "feat:log-storage", "prov": "engineer-confirmed", "basis": None}
    groupfile.save(ad, BOARD, doc)
    edit_netlist(ad, rename_part("U6", "U16"))
    doc, rep = rule_pass()
    heir = groupfile.find(doc, "grp:main:u6")
    assert heir is not None and heir["id"] == "grp:main:u16"
    assert heir["home"]["feature"] == "feat:log-storage" and heir["home"]["prov"] == "engineer-confirmed"
    assert ("grp:main:u6", "grp:main:u16") in rep["carried"] and not rep["dropped_links"]


def test_chain_lookups_follow_a_renamed_group(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.map_step(ad, atlas)
    before = query.why(query.Atlas(ad), "grp:main:charger")
    assert "read by: code:" in before
    assert run(ad, "declare-group", BOARD, "charger", "--rename", "chg") == 0
    after = query.why(query.Atlas(ad), "grp:main:chg")
    assert "read by: code:" in after and "no firmware path" not in after
