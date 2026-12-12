import json
import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import bounds, claims, fresh, limits, load, query

CHARGER_I = "dt:charger#constant-charge-current-microamp"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.fixture()
def lumen(built, tmp_path, monkeypatch):
    root = tmp_path / "copy"
    shutil.copytree(built["root"], root, symlinks=True)
    fw = root / "ws" / "lumen-fw"
    ad = fw / "embarch" / "atlas"
    toml = ad / "atlas.toml"
    toml.write_text(toml.read_text().replace(str(built["root"]), str(root)))
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(fw))
    fresh._CACHE.clear()
    return {"fw": fw, "ad": ad, "at": ad / "atlases" / built["atlas"]}


def edit(l, rel, old, new):
    p = l["fw"] / rel
    text = p.read_text()
    assert old in text
    p.write_text(text.replace(old, new, 1))
    fresh._CACHE.clear()


def layer(l, value):
    dt = json.loads((l["at"] / "dt.json").read_text())
    node = dt["nodes"]["/soc/i2c@40004000/charger@6b"]
    node["props"]["constant-charge-current-microamp"]["val"] = value
    d = load.layer_root(l["ad"], l["fw"]) / "builds" / "ic-test"
    d.mkdir(parents=True)
    (d / "dt.json").write_text(json.dumps(dt))
    (d / "atlas.json").write_text(json.dumps({"product": True, "pinned": l["at"].name, "finished_at": time.time(),
                                             "image_configuration": "ic-test", "build_dir": str(l["fw"] / "build")}))
    (d / "loaded.json").write_text("{}")
    return d


def test_the_bounds_table_holds_each_pairing_and_drives_the_same_verdict(lumen):
    rows = bounds.load(lumen["at"])
    row = next(r for r in rows if r["property"] == CHARGER_I)
    assert row["record"] == "chg4057.ec.ICHG" and row["compare"] == "within" and row["verdict"] == "inside"
    assert (row["lo"], row["hi"], row["mapping"]) == (0.02, 1.0, "proposed")
    dt = json.loads((lumen["at"] / "dt.json").read_text())
    judged = bounds.judge(rows, dt)
    assert judged[CHARGER_I]["status"] == "inside" and judged[CHARGER_I]["rule"] is None
    rep = json.loads((lumen["at"] / "limits.json").read_text())
    compared = {bounds.address(dt, x["node"], x["prop"]): x["status"] for x in rep["properties"] if x["comparisons"]}
    assert {k: v["status"] for k, v in judged.items()} == compared


def test_a_limit_verdict_is_a_claim_resting_on_the_property_and_the_record(lumen):
    con = claims.connect(claims.db_path(lumen["at"]))
    c = con.execute("SELECT * FROM claims WHERE p = 'limits' AND o = ?", (CHARGER_I,)).fetchone()
    assert c["s"] == "fact:chg4057.ec.ICHG" and c["v"] == "inside"
    prem = [con.execute("SELECT s, p FROM claims WHERE id = ?", (p,)).fetchone() for p in json.loads(c["premises"])]
    assert sorted((x["s"], x["p"]) for x in prem) == [(CHARGER_I, "configures"), ("fact:chg4057.ec.ICHG", "documents")]
    con.close()


def test_a_limit_verdict_goes_stale_when_its_property_is_edited_and_only_then(lumen):
    edit(lumen, "app/boards/lumen.overlay", "constant-charge-voltage-max-microvolt = <4350000>",
         "constant-charge-voltage-max-microvolt = <4200000>")
    lines, rep = bounds.check(lumen["ad"], lumen["at"])
    assert rep["limit_verdicts_stale"] == []
    edit(lumen, "boards/lumen/lumen.dts", "constant-charge-current-microamp = <500000>",
         "constant-charge-current-microamp = <700000>")
    lines, rep = bounds.check(lumen["ad"], lumen["at"])
    assert [x["property"] for x in rep["limit_verdicts_stale"]] == [CHARGER_I]
    assert any(ln.startswith(f"  limit verdict stale: {CHARGER_I} against chg4057.ec.ICHG: inside in the pinned build")
               for ln in lines)
    assert "dt-limit-outside-ec" in rep["stale_rules"] and "battery-chain" in rep["stale_rules"]
    assert any("not checked: edited, not built" in ln for ln in lines)


def test_a_clean_tree_checks_clean(lumen):
    lines, rep = bounds.check(lumen["ad"], lumen["at"])
    assert rep["edits"] == [] and rep["stale_rules"] == {} and "the ledger is current" in "\n".join(lines)


def test_the_violations_lookup_marks_what_an_edit_reaches(lumen):
    edit(lumen, "app/boards/lumen.overlay", "constant-charge-voltage-max-microvolt = <4350000>",
         "constant-charge-voltage-max-microvolt = <4200000>")
    out = query.violations(query.Atlas(lumen["ad"], lumen["at"]))
    chain = next(ln for ln in out.splitlines() if " battery-chain " in ln)
    assert chain.endswith("[stale (app/boards/lumen.overlay: charger constant-charge-voltage-max-microvolt): edited, not built]")
    pin = next(ln for ln in out.splitlines() if " event-pin-cannot-interrupt " in ln)
    assert pin.endswith("[not checked: its rule reads app/boards/lumen.overlay, edited, not built]")
    net = next(ln for ln in out.splitlines() if " cross-board-net-name " in ln)
    assert not net.endswith("edited, not built]")
    assert "come from a rule that reads an input edited since the build" in out


def test_a_bench_build_layer_says_what_would_open_and_leaves_the_pinned_ledger_alone(lumen):
    before = {n: (lumen["at"] / n).read_bytes() for n in ("violations.json", "limits.json", "bounds.json")}
    waivers = sorted(lumen["ad"].glob("**/waivers.json"))
    wbytes = {p: p.read_bytes() for p in waivers}
    d = layer(lumen, 1500000)
    edit(lumen, "boards/lumen/lumen.dts", "constant-charge-current-microamp = <500000>",
         "constant-charge-current-microamp = <1500000>")
    lines, rep = bounds.check(lumen["ad"], lumen["at"])
    assert [(x["now"], x["subject"]) for x in rep["would_open"]] == [("dt-limit-outside-ec", "prop:charger.constant-charge-current-microamp")]
    assert rep["would_close"] == [] and "1.5 A outside chg4057.ec.ICHG [20 mA, 1 A] (ec)" == rep["would_open"][0]["why"]
    assert any(ln.startswith("    would open: dt-limit-outside-ec prop:charger.constant-charge-current-microamp") for ln in lines)
    assert json.loads((d / bounds.REPORT).read_text())["would_open"][0]["subject"] == "prop:charger.constant-charge-current-microamp"
    assert {n: (lumen["at"] / n).read_bytes() for n in before} == before
    assert {p: p.read_bytes() for p in waivers} == wbytes


def test_a_bench_build_back_inside_would_close_what_the_pinned_build_opened(lumen):
    rows = bounds.load(lumen["at"])
    dt = json.loads((lumen["at"] / "dt.json").read_text())
    hot = json.loads(json.dumps(dt))
    hot["nodes"]["/soc/i2c@40004000/charger@6b"]["props"]["constant-charge-current-microamp"]["val"] = 1500000
    w = bounds.would(rows, hot, dt, lumen["at"])
    assert [(x["was"], x["now"]) for x in w["would_close"]] == [("dt-limit-outside-ec", None)]


def test_the_standalone_limits_run_writes_the_same_report_and_table(lumen):
    before = {n: (lumen["at"] / n).read_bytes() for n in ("limits.json", "bounds.json", "violations.json")}
    limits.run(lumen["ad"], lumen["at"], log=lambda *_: None)
    assert {n: (lumen["at"] / n).read_bytes() for n in before} == before
