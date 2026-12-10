import json
import multiprocessing as mp
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import claims, fresh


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
    at = ad / "atlases" / built["atlas"]
    return {"fw": fw, "ad": ad, "at": at}


def rows(db, sql, *args):
    con = claims.connect(db)
    out = [dict(r) for r in con.execute(sql, args)]
    con.close()
    return out


def test_every_drawing_edge_has_a_claim_and_the_build_prints_its_size(lumen):
    r = claims.build(lumen["ad"], lumen["at"])
    assert r["claims"] > 500 and r["bytes"] > 0
    assert not [g for g in r["gaps"] if "has no claim" in g or "outside the" in g]
    db = Path(r["db"])
    edges = rows(db, "SELECT * FROM edges")
    g = json.loads((lumen["at"] / "graph.json").read_text())
    assert len(edges) == len(g["edges"]) and all(e["claim"] for e in edges)


def test_delete_and_rebuild_gives_the_same_export(lumen):
    claims.build(lumen["ad"], lumen["at"])
    first = (lumen["at"] / claims.EXPORT).read_bytes()
    (lumen["at"] / claims.DB).unlink()
    (lumen["at"] / claims.EXPORT).unlink()
    claims.build(lumen["ad"], lumen["at"])
    assert (lumen["at"] / claims.EXPORT).read_bytes() == first


def test_counts_by_verdict_and_violation_state_equal_the_stores(lumen):
    at = lumen["at"]
    (at / "second_look.jsonl").write_text(
        json.dumps({"fact": "lxb6120.ec.VFB", "verdict": "conflict"}) + "\n"
        + json.dumps({"fact": "lsw801.ec.tON", "verdict": "unresolved"}) + "\n"
        + json.dumps({"fact": "als17.ec.tPU", "verdict": "agree"}) + "\n")
    r = claims.build(lumen["ad"], at)
    c = claims.counts(Path(r["db"]))
    assert c["verdict"] == {"conflict": 1, "unresolved": 1, "agree": 1}
    v = json.loads((at / "violations.json").read_text())["violations"]
    assert c["violation_state"] == dict(Counter(x.get("state") for x in v))
    vf = rows(Path(r["db"]), "SELECT extra FROM claims WHERE s = 'fact:lxb6120.ec.VFB'")
    assert json.loads(vf[0]["extra"])["verdict"] == "conflict"
    recs = sum(1 for f in lumen["ad"].glob("docs/*/records/*.jsonl") for _ in f.read_text().splitlines())
    assert c["p"]["documents"] == recs


def test_a_build_over_budget_is_refused_and_leaves_the_old_index(lumen):
    claims.build(lumen["ad"], lumen["at"])
    before = (lumen["at"] / claims.DB).read_bytes()
    with pytest.raises(RuntimeError, match="over budget"):
        claims.build(lumen["ad"], lumen["at"], budget_rows=10)
    assert (lumen["at"] / claims.DB).read_bytes() == before


def _reader(db: str, n: int, q) -> None:
    try:
        for _ in range(n):
            claims.counts(Path(db))
        q.put("ok")
    except Exception as e:
        q.put(f"error {e}")


def _writer(ad: str, at: str, n: int, q) -> None:
    try:
        for _ in range(n):
            claims.build(Path(ad), Path(at))
        q.put("ok")
    except Exception as e:
        q.put(f"error {e}")


def test_two_readers_and_a_rebuild_run_together_with_no_lock_error(lumen):
    claims.build(lumen["ad"], lumen["at"])
    db = str(lumen["at"] / claims.DB)
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    ps = [ctx.Process(target=_reader, args=(db, 40, q)), ctx.Process(target=_reader, args=(db, 40, q)),
          ctx.Process(target=_writer, args=(str(lumen["ad"]), str(lumen["at"]), 4, q))]
    for p in ps:
        p.start()
    for p in ps:
        p.join(120)
    assert sorted(q.get() for _ in ps) == ["ok", "ok", "ok"]


def test_the_boost_enable_reaches_an_mcu_pin_through_three_claims(lumen):
    r = claims.build(lumen["ad"], lumen["at"])
    c = rows(Path(r["db"]), "SELECT * FROM claims WHERE s = 'pin:P1.07' AND p = 'enables' AND o = 'hw:main:U5'")
    assert len(c) == 1
    prem = json.loads(c[0]["premises"])
    got = {(x["s"], x["p"], x["o"]) for pid in prem for x in rows(Path(r["db"]), "SELECT * FROM claims WHERE id = ?", pid)}
    assert got == {("hw:main:U5", "has-pin", "pad:main:U5-2"), ("pad:main:U5-2", "on-net", "net:main:LED_EN"),
                   ("pin:P1.07", "on-net", "net:main:LED_EN")}


def test_a_port_without_edge_interrupts_yields_no_interrupts_claim(lumen):
    r = claims.build(lumen["ad"], lumen["at"])
    db = Path(r["db"])
    assert rows(db, "SELECT * FROM claims WHERE s = 'hw:head:U1' AND p = 'interrupts' AND o = 'pin:P1.02'")
    assert not rows(db, "SELECT * FROM claims WHERE s = 'hw:main:U7' AND p = 'interrupts'")
    assert any("pin:P2.04, whose port has no edge interrupt" in g for g in r["gaps"])


def test_a_derived_claim_goes_stale_when_a_premise_file_changes(lumen):
    r = claims.build(lumen["ad"], lumen["at"])
    db = Path(r["db"])
    drv = rows(db, "SELECT id FROM claims WHERE s = 'pin:P1.07' AND p = 'drives'")[0]["id"]
    con = claims.connect(db)
    f = fresh.Freshness(lumen["ad"], lumen["at"], lumen["fw"])
    assert claims.freshness(con, drv, f) == ("fresh", None)
    dts = lumen["fw"] / "boards" / "lumen" / "lumen.dts"
    dts.write_text(dts.read_text().replace("enable-gpios = <&gpio1 7 GPIO_ACTIVE_HIGH>", "enable-gpios = <&gpio1 9 GPIO_ACTIVE_HIGH>"))
    f = fresh.Freshness(lumen["ad"], lumen["at"], lumen["fw"])
    assert claims.freshness(con, drv, f) == ("stale", "boards/lumen/lumen.dts")
    con.close()


def test_power_and_supply_derivations_cross_the_connector(lumen):
    r = claims.build(lumen["ad"], lumen["at"])
    db = Path(r["db"])
    assert rows(db, "SELECT * FROM claims WHERE s = 'hw:main:U8' AND p = 'regulates' AND o = 'net:main:3V3_SNS'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'net:main:3V3_SNS' AND p = 'powers' AND o = 'hw:head:U1'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'hw:main:U8' AND p = 'switches'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'hw:main:U5' AND p = 'regulates' AND o = 'net:main:VLED'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'hw:main:C11' AND p = 'decouples' AND o = 'net:main:3V3_SNS'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'dt:i2c1' AND p = 'instance-of' AND o = 'periph:TWIM1'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'dt:imu' AND p = 'represents' AND o = 'hw:main:U7'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'hw:main:U7' AND p = 'is-a' AND o = 'type:IMX330'")


def test_bus_and_peripheral_edges_of_a_driver_get_claims(lumen):
    g = json.loads((lumen["at"] / "graph.json").read_text())
    g["edges"] += [{"a": "code:fw:drivers/sensor/fga210", "b": "periph:TWIM1", "kind": "bus", "label": "i2c1", "status": "ok"},
                   {"a": "code:zephyr:drivers/pwm/pwm_nrfx", "b": "periph:PWM0", "kind": "periph", "label": "PWM0", "status": "ok"}]
    (lumen["at"] / "graph.json").write_text(json.dumps(g))
    r = claims.build(lumen["ad"], lumen["at"])
    assert not [x for x in r["gaps"] if "has no claim" in x]
    db = Path(r["db"])
    assert rows(db, "SELECT * FROM claims WHERE s = 'code:fw:drivers/sensor/fga210' AND p = 'on-bus' AND o = 'periph:TWIM1'")
    assert rows(db, "SELECT * FROM claims WHERE s = 'periph:PWM0' AND p = 'binds' AND o = 'code:zephyr:drivers/pwm/pwm_nrfx'")
