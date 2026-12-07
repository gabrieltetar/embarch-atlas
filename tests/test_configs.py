from __future__ import annotations

import itertools
import json
from pathlib import Path

import jsonschema

import pl1_fw
import pl1_hardware
from embarch_atlas import cli, configs, graphpatch, hw, join
from embarch_atlas.common import read_json

REPO = Path(__file__).resolve().parents[1]
QUIET = dict(log=lambda *a: None)


def project(tmp_path: Path, toml: str = "") -> tuple[Path, Path]:
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    (ad / "atlas.toml").write_text('[[targets]]\nname = "pl1"\nhardware = "cfg:a-lab"\n' + toml)
    pl1_hardware.install(ad, revision_b=True)
    join.run(ad, atlas, **QUIET)
    return ad, atlas


def validator(defn: str) -> jsonschema.Draft202012Validator:
    s = read_json(REPO / "schemas" / "config.schema.json")
    return jsonschema.Draft202012Validator({**s["$defs"][defn], "$defs": s["$defs"]})


def test_the_star_holds_the_primary_names_units_switches_variants_bases_and_revisions(tmp_path):
    ad, atlas = project(tmp_path)
    idx = read_json(atlas / "config" / "index.json")
    assert not list(validator("index").iter_errors(idx))
    got = [(c["expr"], c["why"]) for c in idx["configs"]]
    assert got == [("main@A+chg-100ma+led-dim", "primary"), ("main@A", "base"), ("main@B", "named"),
                   ("main@A+chg-100ma", "unit"), ("main@A+led-dim", "switch"), ("main@A/lite", "base"),
                   ("main@A+chg-100ma+led-dim/lite", "variant")]
    assert idx["primary"] == "cfg:a-lab" and idx["configs"][2]["id"] == "cfg:b"
    assert not any("temp-adc" in e for e, _w in got)
    for c in idx["configs"]:
        ov = read_json(atlas / c["dir"] / "overlay.json")
        assert not list(validator("overlay").iter_errors(ov))
        assert c["dir"] == f"config/{c['key'][:12]}"
    assert len({c["key"][:12] for c in idx["configs"]}) == len(idx["configs"])


def test_applying_each_file_to_the_primary_gives_the_full_graph_bytes(tmp_path):
    ad, atlas = project(tmp_path)
    primary = read_json(atlas / "graph.json")
    rows, _ = configs.plan(ad, hw.resolve(ad, None, "pl1")[0], {"id": "cfg:a-lab"})
    for row in rows[1:]:
        full, _v, _s = configs.join_config(ad, atlas, row, None)
        full = configs.pin_layout(primary, full)
        ov = read_json(atlas / "config" / row["eff"]["key"][:12] / "overlay.json")
        got = graphpatch.apply(primary, ov)
        assert json.dumps(got, sort_keys=False) == json.dumps(full, sort_keys=False), row["eff"]["expr"]


def test_positions_are_equal_across_every_pair_of_configurations(tmp_path):
    ad, atlas = project(tmp_path)
    idx = read_json(atlas / "config" / "index.json")
    graphs = {c["expr"]: configs.config_graph(atlas, c["id"])[0] for c in idx["configs"]}
    assert "hw:main:TP11" in {n["id"] for n in graphs["main@B"]["nodes"]}
    for a, b in itertools.combinations(graphs, 2):
        na = {n["id"]: (n["x"], n["y"]) for n in graphs[a]["nodes"] if "x" in n}
        nb = {n["id"]: (n["x"], n["y"]) for n in graphs[b]["nodes"] if "x" in n}
        assert all(na[i] == nb[i] for i in set(na) & set(nb)), (a, b)
        fa = {f["id"]: (f["x"], f["y"], f["w"], f["h"]) for f in graphs[a]["map"]["footprints"]}
        fb = {f["id"]: (f["x"], f["y"], f["w"], f["h"]) for f in graphs[b]["map"]["footprints"]}
        assert all(fa[i] == fb[i] for i in set(fa) & set(fb)), (a, b)
        assert graphs[b]["map"]["moved"]["mode"] == "none"


def test_an_unchanged_join_recomputes_no_configuration(tmp_path):
    ad, atlas = project(tmp_path)
    rows, _ = configs.plan(ad, hw.resolve(ad, None, "pl1")[0], {"id": "cfg:a-lab"})
    cache = sorted(p.name for p in (ad / "cache" / "config").iterdir())
    assert len(cache) == len(rows) - 1
    join.run(ad, atlas, **QUIET)
    assert sorted(p.name for p in (ad / "cache" / "config").iterdir()) == cache
    for row in rows[1:]:
        assert configs.join_config(ad, atlas, row, None)[2] < 0.5


def test_past_the_cap_the_report_names_what_was_skipped(tmp_path, capsys):
    ad, atlas = project(tmp_path, "[hardware]\nmax_configs = 3\n")
    idx = read_json(atlas / "config" / "index.json")
    assert [c["why"] for c in idx["configs"]] == ["primary", "base", "named"]
    assert idx["skipped"][:2] == ["main@A+chg-100ma", "main@A+led-dim"]
    assert cli.main(["--atlas-dir", str(ad), "drc", "--atlas", str(atlas)]) in (0, 1)
    first = capsys.readouterr().out.splitlines()[0]
    assert "4 configuration(s) not computed past the cap: main@A+chg-100ma" in first


def test_config_list_build_and_diff(tmp_path, capsys):
    ad, atlas = project(tmp_path)
    assert cli.main(["--atlas-dir", str(ad), "config", "--atlas", str(atlas)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("cfg:a-lab") and "main@B" in out
    assert cli.main(["--atlas-dir", str(ad), "config", "build", "main@A+chg-100ma+led-dim+temp-adc", "--atlas", str(atlas)]) == 0
    capsys.readouterr()
    idx = read_json(atlas / "config" / "index.json")
    asked = next(c for c in idx["configs"] if c["why"] == "asked")
    assert asked["expr"] == "main@A+chg-100ma+led-dim+temp-adc"
    assert read_json(atlas / asked["dir"] / "overlay.json")["config"]["preview"] is True
    assert cli.main(["--atlas-dir", str(ad), "config", "diff", "main@A", "cfg:a-lab", "--atlas", str(atlas)]) == 0
    out = capsys.readouterr().out
    assert "main: R8 value 2k -> 10k" in out and "main: R25 value 1k -> 4.7k" in out
