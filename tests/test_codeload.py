import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import claims, codeload, fresh, load, query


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
    cc = ad / "atlases" / built["atlas"] / "build" / "compile_commands.json"
    cc.write_text(cc.read_text().replace(str(built["root"]), str(root)))
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(fw))
    fresh._CACHE.clear()
    return {"root": root, "fw": fw, "ad": ad, "at": ad / "atlases" / built["atlas"]}


def code_claims(l) -> dict[str, list[str]]:
    con = claims.connect(claims.db_path(l["at"]))
    f = fresh.for_atlas(l["ad"], l["at"])
    out: dict[str, list[str]] = {}
    for c in con.execute("SELECT * FROM claims WHERE s LIKE 'code:fw:%' AND p IN ('reads', 'calls') ORDER BY s, p, o"):
        out.setdefault(claims.freshness(con, c["id"], f)[0], []).append(f"{c['s'][8:]} {c['p']} {c['o']}")
    con.close()
    return out


def test_the_code_plane_claims_cite_their_unit_and_line(lumen):
    con = claims.connect(claims.db_path(lumen["at"]))
    row = con.execute("SELECT * FROM claims WHERE s = 'code:fw:app/src/power.c' AND p = 'reads' AND o = 'cfg:LUMEN_LOW_BATT_MV'").fetchone()
    con.close()
    assert row is not None and json.loads(row["src"]) == [{"kind": "tu", "line": 15, "path": "fw:app/src/power.c"}]


def test_editing_one_c_file_stales_only_that_units_claims(lumen):
    before = code_claims(lumen)
    assert set(before) == {"fresh"} and any(x.startswith("app/src/power.c ") for x in before["fresh"])
    p = lumen["fw"] / "app" / "src" / "power.c"
    p.write_text(p.read_text() + "\n")
    fresh._CACHE.clear()
    after = code_claims(lumen)
    assert after["stale"] and all(x.startswith("app/src/power.c ") for x in after["stale"])
    assert not any(x.startswith("app/src/power.c ") for x in after["fresh"])
    assert len(after["stale"]) + len(after["fresh"]) == len(before["fresh"])


def test_the_code_walk_lists_what_a_unit_reads_and_its_staleness_follows_the_unit(lumen):
    a = query.Atlas(lumen["ad"], lumen["at"])
    out = query.trace(a, "dt:vbat", "code")
    assert "dt:vbat read by code:fw:app/src/power.c (fw:app/src/power.c:6)" in out and "fresh " in out
    p = lumen["fw"] / "app" / "src" / "power.c"
    p.write_text(p.read_text() + "\n")
    fresh._CACHE.clear()
    out = query.trace(a, "dt:vbat", "code")
    assert "stale 1: app/src/power.c (edited, not built)" in out


def test_the_code_plane_of_a_bench_build_loads_on_the_first_code_question(lumen):
    bench = make.make_bench(lumen["root"])
    r = load.load(lumen["ad"], bench, lumen["fw"], lumen["at"])
    assert r["state"] == "loaded" and "code" not in r["stages"]
    layer = Path(r["dir"])
    assert not (layer / codeload.FILE).exists()
    a = query.Atlas(lumen["ad"], lumen["at"])
    out = query.code(a, "power_battery_low")
    assert "bench build of the working tree" in out.splitlines()[0]
    assert "code plane: loaded from the bench build's compile_commands.json" in out
    assert (layer / codeload.FILE).is_file() and "code" in json.loads((layer / "loaded.json").read_text())["stages"]
    again = query.code(a, "power_battery_low")
    assert "code plane: loaded already" in again
