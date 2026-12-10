from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, platformq as PQ, platformview as PV, query, usedfiles as UF
from embarch_atlas.common import read_json


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


@pytest.fixture
def built(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    t = T.make(tmp_path / "tern")
    subprocess.run(["git", "apply", "-"], cwd=t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    c3 = T.commit(t.fw, T.Clock(), "app only", {"app/src/main.c": "int main(void) { return 3; }\n"})
    ad = t.fw / "embarch" / "atlas"
    out = build.run_build(ad, t.cfg(), c3, log=lambda *a: None)
    st = read_json(out / "atlas.json")
    (out / PV.BINDINGS).write_text(json.dumps(PV.bindings_doc(out, st, ad)))
    return t, ad, out, st, c3


def test_the_timeline_cuts_the_history_into_runs_of_one_platform(built):
    t, ad, out, st, c3 = built
    tl = PQ.timeline(t.fw, c3, st)
    assert tl["firm"] and [(r["zephyr"], r["newest"], r["oldest"], r["commits"]) for r in tl["runs"]] == [
        ("v4.5.0", c3, t.fw_commits[2], 2), ("v4.4.2", t.fw_commits[1], t.fw_commits[1], 1),
        ("v4.3.0", t.fw_commits[0], t.fw_commits[0], 1)]
    assert st["platform"]["since"] == {"commit": t.fw_commits[2], "date": "2026-01-01", "commits": 2, "firm": True}
    assert PV.map_lines(st)[0].endswith(f" · since {t.fw_commits[2][:7]} (2026-01-01, 2 commits)")


def test_the_platform_and_binding_lookups(built):
    t, ad, out, st, c3 = built
    a = query.Atlas(ad, out.name)
    key8 = st["platform"]["key"][:8]
    z8 = t.tags["v4.5.0"][:8]
    assert query.platform(a) == (
        f"src: {out.name}/atlas.json platform · platform {key8} exact\n\n"
        f"Zephyr 4.5.0 (v4.5.0, {z8}), upstream, + 1 patch. build: exact (basis: commit west.yml).\n"
        "used: hal_tern 1 TUs · zephyr 1 TUs\n"
        "not used: cmsis_6, tern-proto\n"
        f"since {t.fw_commits[2][:7]} 2026-01-01 (2 commits). before: Zephyr v4.4.2, 1 patch.\n")
    assert query.platform(a, timeline=True).splitlines()[-3:] == [
        f"  {c3[:7]}..{t.fw_commits[2][:7]} 2026-01-01: Zephyr v4.5.0, 1 patch, 2 commits",
        f"  {t.fw_commits[1][:7]}..{t.fw_commits[1][:7]} 2026-01-01: Zephyr v4.4.2, 1 patch, 1 commit",
        f"  {t.fw_commits[0][:7]}..{t.fw_commits[0][:7]} 2026-01-01: Zephyr v4.3.0, 0 patches, 1 commit"]
    assert query.platform(a, "zephyr").splitlines()[2:] == [
        f"zephyr at v4.5.0 ({z8}): exact, used: " + json.dumps({"binding": 1, "dts": 1, "header": 1, "kconfig": 1, "tu": 1}),
        "path zephyr, code root `code:zephyr:`",
        "  patch zephyr/local/adc-settle.patch (local, applied)"]
    b = query.binding(a, "tern,saadc")
    assert b.splitlines()[2:] == [
        f"tern,saadc: zephyr:dts/bindings/adc/tern,saadc.yaml (blob {b.split('(blob ')[1][:8]})",
        "  zephyr,resolution: type=int, required=True", "  child vref-settle-us: type=int", "  include: base.yaml"]
    assert "no binding for 'tern,missing'" in query.binding(a, "tern,missing")


def test_a_separate_manifest_has_no_firm_timeline(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    s = T.make_separate(tmp_path)
    subprocess.run(["git", "apply", "-"], cwd=s.t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    out = build.run_build(s.t.fw / "embarch" / "atlas", s.t.cfg(), s.f_commits[1], log=lambda *a: None)
    st = read_json(out / "atlas.json")
    assert st["platform"]["since"] is None and " since " not in PV.map_lines(st)[0]
    a = query.Atlas(s.t.fw / "embarch" / "atlas", out.name)
    assert "since: not known (the manifest is not a file of the firmware commit (basis workspace)" in query.platform(a)


def test_the_tool_count_moved_by_two():
    assert {"platform", "binding"} <= set(query.TOOLS) and len(query.TOOLS) == 49


def test_the_graph_carries_the_timeline_with_the_atlas_run_current(built):
    t, ad, out, st, c3 = built
    runs = PV.graph_timeline(st)
    assert [(r["zephyr"], r["commits"], r["current"]) for r in runs] == [("v4.5.0", 2, True), ("v4.4.2", 1, False),
                                                                         ("v4.3.0", 1, False)]
