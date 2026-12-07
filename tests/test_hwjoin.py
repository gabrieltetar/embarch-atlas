from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import pl1_fw
import pl1_hardware
from embarch_atlas import join
from embarch_atlas.common import read_json, write_json

QUIET = dict(log=lambda *a: None)
R8_PINS = hashlib.sha256(json.dumps(sorted([("1", "CHG_PROG"), ("2", "GND")]), separators=(",", ":")).encode()).hexdigest()[:12]


def project(tmp_path: Path, hardware: str | None, install: bool = True, revision_b: bool = False) -> tuple[Path, Path]:
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    if hardware:
        (ad / "atlas.toml").write_text(f'[[targets]]\nname = "pl1"\nhardware = "{hardware}"\n')
    if install:
        pl1_hardware.install(ad, revision_b=revision_b)
    return ad, atlas


def unvaried(b: bytes) -> bytes:
    g = json.loads(b)
    for row in (g.get("near") or {}).values():
        if isinstance(row, dict):
            row.pop("varies", None)
    g.pop("hardware", None)
    g["map"].pop("marks", None)
    g["map"]["lenses"] = [x for x in g["map"]["lenses"] if x["id"] != "reworks"]
    for v in g["violations"]["rows"]:
        for k in ("in_configs", "fix", "introduced_by"):
            v.pop(k, None)
    g["violations"].pop("config", None)
    g["violations"].pop("judged_against", None)
    return json.dumps(g, sort_keys=True).encode()


def outputs(atlas: Path) -> dict[str, bytes]:
    root = str(atlas.parents[3]).encode()
    return {str(p.relative_to(atlas)): p.read_bytes().replace(root, b"<tmp>") for p in sorted(atlas.rglob("*"))
            if p.is_file() and p.relative_to(atlas).parts[0] not in ("inputs", "config") and p.name not in ("inputs.json", "violations.json")}


def r8_fingerprint(groups_path: Path) -> None:
    doc = read_json(groups_path)
    for g in doc["groups"]:
        for m in g["members"]:
            if m["ref"] == "R8":
                m["fp"] = {"mpn": "RC0402-2k", "value": "2k", "dni": False, "pins": R8_PINS}
    write_json(groups_path, doc)


def group(ad: Path, gid: str, rev: str | None = None) -> dict:
    p = ad / "boards" / "main" / (f"rev-{rev}" if rev else "") / "groups.json"
    return next(g for g in read_json(p)["groups"] if g["id"] == gid)


def test_a_declared_configuration_with_no_overlay_joins_to_the_same_bytes(tmp_path):
    ad1, atlas1 = project(tmp_path / "plain", "main@A", install=False)
    join.run(ad1, atlas1, **QUIET)
    ad2, atlas2 = project(tmp_path / "declared", "main@A")
    join.run(ad2, atlas2, **QUIET)
    o1, o2 = outputs(atlas1), outputs(atlas2)
    o1["graph.json"], o2["graph.json"] = unvaried(o1["graph.json"]), unvaried(o2["graph.json"])
    head, _, rest = o2["MAP.md"].partition(b"\n## Hardware configuration\n")
    assert rest and o1["MAP.md"] == head + b"\n" + rest.partition(b"\n\n")[2]
    o1.pop("MAP.md"), o2.pop("MAP.md")
    assert o1 == o2
    for rel in ("features.json", "map_layout.json", "boards/main/groups.json", "boards/main/roles.json"):
        assert (ad1 / rel).read_bytes() == (ad2 / rel).read_bytes(), rel
    v1, v2 = read_json(atlas1 / "violations.json"), read_json(atlas2 / "violations.json")
    across = ("in_configs", "fix", "introduced_by")
    assert [{k: x for k, x in v.items() if k not in across} for v in v1["violations"]] == \
        [{k: x for k, x in v.items() if k not in across} for v in v2["violations"]]
    assert (v1["config"]["id"], v2["config"]["expr"]) == ("default", "main@A")
    hw = read_json(atlas2 / "inputs.json")["hardware"]
    assert (hw["expr"], hw["boards"]["main"]["rev"], hw["variant"]) == ("main@A", "A", "var:standard")
    assert hw["key"] == v2["config"]["key"]
    assert (ad2 / "boards" / "main" / "netlist.json").read_bytes() == (ad1 / "boards" / "main" / "netlist.json").read_bytes()


def test_a_product_with_several_configurations_must_name_the_target_one(tmp_path):
    ad, atlas = project(tmp_path, None)
    with pytest.raises(SystemExit, match="names no hardware configuration"):
        join.run(ad, atlas, **QUIET)


def test_a_part_the_variant_does_not_fit_feeds_and_consumes_nothing(tmp_path):
    ad, atlas = project(tmp_path / "std", "main@A")
    join.run(ad, atlas, **QUIET)
    consumers = {c for s in read_json(atlas / "chain.json")["supplies"] for c in s.get("consumers") or []}
    assert "grp:main:log-flash" in consumers
    ad, atlas = project(tmp_path / "lite", "main@A/lite")
    join.run(ad, atlas, **QUIET)
    consumers = {c for s in read_json(atlas / "chain.json")["supplies"] for c in s.get("consumers") or []}
    assert "grp:main:log-flash" not in consumers
    assert read_json(atlas / "inputs" / "netlist_main.json")["components"]["U6"]["dni"] is True
    assert read_json(ad / "boards" / "main" / "netlist.json")["components"]["U6"]["dni"] in (None, False)


def test_a_member_a_rework_changed_is_attributed_and_flips_nothing(tmp_path):
    ad, atlas = project(tmp_path / "bare", "main@A")
    r8_fingerprint(ad / "boards" / "main" / "groups.json")
    join.run(ad, atlas, **QUIET)
    bare = group(ad, "grp:main:charger")
    ad, atlas = project(tmp_path / "rw", "main@A+chg-100ma")
    r8_fingerprint(ad / "boards" / "main" / "groups.json")
    join.run(ad, atlas, **QUIET)
    g = group(ad, "grp:main:charger")
    r8 = next(m for m in g["members"] if m["ref"] == "R8")
    assert {(c["field"], c["was"], c["now"], c["by"]) for c in r8["changed"]} == \
        {("mpn", "RC0402-2k", "RC0402-10k", "rw:main:chg-100ma"), ("value", "2k", "10k", "rw:main:chg-100ma")}
    assert g["status"] == bare["status"]
    assert read_json(atlas / "inputs.json")["hardware"]["boards"]["main"]["overlays"][0]["id"] == "rw:main:chg-100ma"


def test_revision_b_is_joined_from_its_own_folder_and_reads_was_now(tmp_path):
    ad, atlas = project(tmp_path, "main@B", revision_b=True)
    r8_fingerprint(ad / "boards" / "main" / "rev-B" / "groups.json")
    a_before = {p.name: p.read_bytes() for p in (ad / "boards" / "main" / "rev-A").iterdir()}
    join.run(ad, atlas, **QUIET)
    assert {p.name: p.read_bytes() for p in (ad / "boards" / "main" / "rev-A").iterdir()} == a_before
    g = group(ad, "grp:main:charger", "B")
    r8 = next(m for m in g["members"] if m["ref"] == "R8")
    assert {(c["field"], c["was"], c["now"]) for c in r8["changed"]} >= {("value", "2k", "10k")}
    assert all("by" not in c for c in r8["changed"])
    assert g["status"] == "confirmed-members-changed"
    assert (ad / "boards" / "main" / "rev-B" / "roles.json").is_file()
    assert not (ad / "boards" / "main" / "roles.json").exists()
    assert read_json(atlas / "pins.json")["counts"]["package_pins"] > 0
    assert read_json(ad / "boards" / "main" / "reworks.json")["reworks"][0]["revisions"]["B"]["state"] == "absorbed"


def test_an_earlier_revision_with_a_rework_is_joined_from_that_revision(tmp_path):
    ad, atlas = project(tmp_path, "main@A+chg-100ma", revision_b=True)
    join.run(ad, atlas, **QUIET)
    nl = read_json(atlas / "inputs" / "netlist_main.json")
    assert nl["components"]["R8"]["value"] == "10k" and "TP11" not in nl["components"]
    assert nl["components"]["U1"]["pins"]["11"]["net"] == "PH_TEMP_ADC"
    assert (ad / "boards" / "main" / "rev-A" / "roles.json").is_file()
