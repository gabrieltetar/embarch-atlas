from __future__ import annotations

import shutil
from pathlib import Path

import jsonschema

from embarch_atlas import organize, query
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_variants
from test_confirmation import edit_netlist, remove_part, rename_net, run, set_value
from test_contract import SCHEMAS
from test_floorplan import BOARD, schema_errors

B_ID = "pl1@b2c3d4e5f6a7"


def second_atlas(ad: Path, first: Path, tool: str | None = None) -> Path:
    atlas = ad / "atlases" / B_ID
    atlas.mkdir()
    stamp = read_json(first / "atlas.json")
    stamp.update({"id": B_ID, "commit": "b2c3d4e5f6a7" + "0" * 28, "created": "2026-12-06T12:00:00Z"})
    if tool:
        stamp["tool"] = {"name": "embarch-atlas", "version": "1", "git": tool}
    write_json(atlas / "atlas.json", stamp)
    return atlas


def two_builds(tmp: Path, tool_a: str | None = None, tool_b: str | None = None) -> tuple[Path, Path, Path, dict]:
    ad, a = pl1_fw.make(tmp)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad)
    doc = read_json(ad / "boards" / BOARD / "groups.json")
    next(g for g in doc["groups"] if g["id"] == "grp:main:log-flash")["home"] = None
    write_json(ad / "boards" / BOARD / "groups.json", doc)
    assert run(ad, "declare-feature", "log-storage", "--link", "dt=dt:spi1") == 0
    edit_netlist(ad, rename_net("PH_GAIN_FB", "NetR4_1"))
    if tool_a:
        stamp = read_json(a / "atlas.json")
        stamp["tool"] = {"name": "embarch-atlas", "version": "1", "git": tool_a}
        write_json(a / "atlas.json", stamp)
    pl1_fw.build(ad, a, "A")
    b = second_atlas(ad, a, tool_b)
    keep: dict = {}
    edit_netlist(ad, remove_part("R17", keep))
    edit_netlist(ad, set_value("C20", "220n"))
    edit_netlist(ad, rename_net("NetR4_1", "NetC5_2"))
    pl1_fw.write_state(b, "C")
    g = pl1_fw.build(ad, b, "C")
    return ad, a, b, g


def test_changes_since_the_base_list_each_change_once_with_why(tmp_path, capsys):
    ad, a, b, g = two_builds(tmp_path)
    doc = read_json(b / "changes.json")
    jsonschema.Draft202012Validator(read_json(SCHEMAS / "changes.schema.json")).validate(doc)
    assert not schema_errors(g)
    assert doc["base"] == a.name and doc["parts"]["removed"] == ["hw:main:R17"]
    assert [c["id"] for c in doc["parts"]["changed"]] == ["hw:main:C20"]
    assert {"field": "value", "was": next(c for c in doc["parts"]["changed"])["changes"][0]["was"], "now": "220n"} in doc["parts"]["changed"][0]["changes"]
    assert doc["nets"]["renamed"] == [{"was": "net:main:NetR4_1", "now": "net:main:NetC5_2"}]
    home = next(h for h in doc["homes"] if h["id"] == "grp:main:log-flash")
    assert (home["was"], home["now"]) == ("feat:log-storage", None) and "dt:spi1" in home["why"]
    assert any(l["to"] == "dt:spi1" for l in doc["chain_links"]["lost"])
    ents = doc["entities"]
    assert ents["hw:main:R17"]["kind"] == "removed" and ents["grp:main:log-flash"]["why"] == home["why"]
    assert g["changes"]["base"] == a.name and next(l for l in g["map"]["lenses"] if l["id"] == "changed")["marks"]
    capsys.readouterr()


def test_the_removed_part_is_a_ghost_at_its_old_place_and_the_schematic_plane_moved(tmp_path, capsys):
    ad, a, b, g = two_builds(tmp_path)
    first = read_json(a / "graph.json")
    was = first["map"]["pos"]["sch"]["hw:main:R17"]
    box = next(f for f in first["map"]["footprints"] if f["id"] == was["in"])
    ghost = next(x for x in g["map"]["ghosts"] if x["id"] == "hw:main:R17")
    now_box = next(f for f in g["map"]["footprints"] if f["id"] == was["in"])
    assert ghost["kind"] == "part" and ghost["in"] == was["in"] and ghost["name"] == "R17"
    assert (ghost["x"] - now_box["x"], ghost["y"] - now_box["y"]) == (was["x"], was["y"])
    sch = next(p for p in g["planes"] if p["id"] == "sch")
    assert sch["state"] == "moved" and "hw:main:C20" in sch["moved"]
    capsys.readouterr()


def test_an_atlas_against_itself_has_no_change_and_one_finding_keeps_one_key(tmp_path, capsys):
    ad, a, b, _g = two_builds(tmp_path)
    J, stamp, pins, code = pl1_fw.load(ad, a, "A")
    from embarch_atlas import graph
    graph.run(ad, a, J, stamp, pins, {"candidates": [], "checks": []}, log=lambda *x: None, code=code, base=a.name)
    assert read_json(a / "changes.json")["entities"] == {}
    ka = {c["key"] for c in organize.read(a)["checks"]}
    kb = {c["key"] for c in organize.read(b)["checks"]}
    assert "doc-part-not-on-board:PL-009:SSD1306" in ka & kb
    capsys.readouterr()


def test_tool_versions_that_differ_put_a_warning_first(tmp_path, capsys):
    _ad, _a, b, g = two_builds(tmp_path, "aaaa111", "bbbb222")
    doc = read_json(b / "changes.json")
    assert doc["tools"] == {"atlas": "bbbb222", "base": "aaaa111"} and "different embarch-atlas versions" in doc["warnings"][0]
    assert g["changes"]["warnings"][0] == doc["warnings"][0]
    capsys.readouterr()


def test_the_table_marks_changed_entities_and_lists_them_by_tier(tmp_path, capsys):
    ad, _a, b, g = two_builds(tmp_path)
    assert g["near"]["grp:main:log-flash"]["mark"] == "Δ"
    out = query.near(query.Atlas(ad, b.name), changed=True)
    lines = [l for l in out.splitlines() if not l.startswith("src:") and l.strip()]
    assert any("grp:main:log-flash" in l for l in lines) and any("hw:main:C20" in l for l in lines)
    tiers = [l.split()[0] for l in lines]
    assert tiers == sorted(tiers, key=lambda t: ("core", "transport", "interface", "auxiliary", "power", "platform", "service",
                                                 "dormant").index(t) if t in ("core", "transport", "interface", "auxiliary", "power",
                                                                              "platform", "service", "dormant") else 99)
    capsys.readouterr()
