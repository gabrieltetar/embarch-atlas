from __future__ import annotations

import jsonschema

import pl1_fw
import pl1_hardware
from embarch_atlas import cli, join
from embarch_atlas.common import read_json
from test_configs import REPO

QUIET = dict(log=lambda *a: None)


def project(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    (ad / "atlas.toml").write_text('[[targets]]\nname = "pl1"\nhardware = "cfg:a-lab"\n')
    pl1_hardware.install(ad, revision_b=True)
    join.run(ad, atlas, **QUIET)
    return ad, atlas


def q(ad, atlas, capsys, *args) -> str:
    assert cli.main(["--atlas-dir", str(ad), "q", *args, "--atlas", atlas.name]) in (0, None)
    return capsys.readouterr().out


def test_connected_names_the_configuration_the_rework_and_the_weakest_input(tmp_path, capsys):
    ad, atlas = project(tmp_path)
    out = q(ad, atlas, capsys, "connected", "U1-6", "RT1-2", "--unit", "bench-1")
    lines = out.splitlines()
    assert lines[0] == "config: main rev A + chg-100ma · variant standard · unit bench-1"
    assert lines[1].startswith("no: pin U1-6 is on no net and pin RT1-2 on PH_TEMP_ADC")
    out = q(ad, atlas, capsys, "connected", "U1-6", "RT1-2", "--config", "main@A+chg-100ma+temp-adc")
    assert "yes: pin U1-6 is on PH_TEMP_ADC and pin RT1-2 on PH_TEMP_ADC" in out
    assert "because: rw:main:temp-adc (proposed, llm-unverified) changes PH_TEMP_ADC" in out
    assert "without its reworks (main@A): no" in out and "weakest input: llm-unverified" in out
    assert "preview: rw:main:temp-adc proposed, fixes nothing" in out.splitlines()[0]


def test_any_lookup_answers_for_the_configuration_it_is_given(tmp_path, capsys):
    ad, atlas = project(tmp_path)
    out = q(ad, atlas, capsys, "net-trace", "CHG_PROG")
    assert "R8" in out and "10k" in out
    out = q(ad, atlas, capsys, "net-trace", "CHG_PROG", "--config", "main@A")
    assert out.splitlines()[0].startswith("config: main rev A · variant standard · not the primary (main@A+chg-100ma+led-dim)")
    assert "2k" in out and "10k" not in out
    out = q(ad, atlas, capsys, "group", "grp:main:charger", "--config", "main@B")
    assert out.startswith("config: main rev B")


def test_hardware_rework_and_unit_lookups(tmp_path, capsys):
    ad, atlas = project(tmp_path)
    out = q(ad, atlas, capsys, "hardware")
    assert out.splitlines()[0].startswith("cfg:a-lab") and "main@B" in out
    out = q(ad, atlas, capsys, "hardware", "cfg:b")
    assert "against the primary:" in out and "TP11" in out
    out = q(ad, atlas, capsys, "rework", "rw:main:led-dim")
    assert "value R25 1k -> 4.7k" in out and "rev B: still-needed (deterministic)" in out
    out = q(ad, atlas, capsys, "unit", "bench-1")
    assert "2026-10-03: main@A+chg-100ma (reworked at the bench)" in out


def test_a_near_row_says_which_configurations_change_its_entity(tmp_path):
    ad, atlas = project(tmp_path)
    g = read_json(atlas / "graph.json")
    r8 = g["near"]["hw:main:R8"]
    assert ["rw:main:chg-100ma", "value 10k -> 2k; mpn RC0402-10k -> RC0402-2k", ""] in r8["varies"]
    assert any(v[0] == "cfg:b" and v[1] == "absent" for v in g["near"]["hw:main:R25"].get("varies", [])) is False
    assert "varies" not in g["near"]["hw:main:C1"]
    near_schema = read_json(REPO / "schemas" / "near.schema.json")
    v = jsonschema.Draft202012Validator({**near_schema["$defs"]["row"], "$defs": near_schema["$defs"]})
    assert not list(v.iter_errors(r8))
    m = (atlas / "MAP.md").read_text()
    assert "## Hardware configuration" in m and "config: main rev A + chg-100ma, led-dim · variant standard · primary of pl1" in m
