from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import build, mapgen, platformroute as PR, platformview as PV, query, usedfiles as UF
from embarch_atlas.common import read_json, write_json

EXACT = ["Platform: Zephyr 4.5.0 + 1 patch (1 local) · 2 of 4 west projects used · build exact"]
MIXED = ["Platform: Zephyr 4.4.2 + 1 patch (1 local) · 2 of 4 west projects used · build mixed",
         "> **Platform mixed:** zephyr differs by revision (pinned v4.4.2). What this atlas says about those projects may "
         "not be what the commit shipped with."]
UNVERIFIED = ["Platform: Zephyr 4.5.0 · build unverified (basis none)",
              "> **Platform unverified:** the west manifest is in another repo and nothing pairs this commit with one of its "
              "commits (`embarch-atlas platform declare`); nothing says which Zephyr this commit pins."]


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


@pytest.fixture
def tern(tmp_path, monkeypatch) -> T.Tern:
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    t = T.make(tmp_path / "tern")
    subprocess.run(["git", "apply", "-"], cwd=t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    return t


def stamp_of(t: T.Tern, i: int, **kw) -> dict:
    out = build.run_build(t.fw / "embarch" / "atlas", t.cfg(), t.fw_commits[i], log=lambda *a: None, **kw)
    return read_json(out / "atlas.json")


def test_the_map_lines_in_the_three_states(tern, monkeypatch, tmp_path):
    monkeypatch.setattr(PR, "ROUTE_FILE", tmp_path / "no-route.json")
    since = lambda i: f" · since {tern.fw_commits[i][:7]} (2026-01-01, 1 commit)"
    assert PV.map_lines(stamp_of(tern, 2)) == [EXACT[0] + since(2)]
    tern.checkout(tern.hal, tern.hal_shas[0])
    assert PV.map_lines(stamp_of(tern, 1)) == [MIXED[0] + since(1), MIXED[1]]
    tern.stub(config={"manifest.path": "elsewhere", "zephyr.base": "zephyr"})
    assert PV.map_lines(stamp_of(tern, 0)) == UNVERIFIED


def test_one_commit_built_by_two_routes_gives_the_same_map_lines_and_graph_sections(tern):
    T.git(tern.zephyr, "checkout", "-q", "--", ".")
    tern.checkout(tern.zephyr, tern.tags["v4.4.2"])
    subprocess.run(["git", "apply", "-"], cwd=tern.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    tern.checkout(tern.hal, tern.hal_shas[0])
    first = stamp_of(tern, 1)
    T.git(tern.zephyr, "checkout", "-q", "--", ".")
    tern.checkout(tern.zephyr, tern.tags["v4.5.0"])
    tern.checkout(tern.hal, tern.hal_shas[1])
    second = stamp_of(tern, 1, force=True)
    assert first["platform"]["run"]["route"] == "in-place" and second["platform"]["run"]["route"] == "store"
    assert PV.map_lines(first) == PV.map_lines(second)
    assert PV.graph_platform(first["platform"]) == PV.graph_platform(second["platform"])
    assert PV.graph_sw(first["platform"]) == PV.graph_sw(second["platform"])


def test_the_sw_entities_and_module_links(tern):
    sw = PV.graph_sw(stamp_of(tern, 2)["platform"])
    by = {e["id"]: e for e in sw}
    assert by["sw:zephyr"]["role"] == "kernel" and by["sw:zephyr"]["version"] == "4.5.0"
    assert by["sw:hal_tern"]["role"] == "hal" and by["sw:hal_tern"]["code_root"] == "tern" and by["sw:hal_tern"]["used"]
    assert by["sw:tern-proto"]["used"] is False
    assert by["sw:zephyr"]["patches"][0]["state"] == "applied"
    nodes = [{"id": "code:tern:src", "kind": "module"}, {"id": "code:fw:app", "kind": "module"}, {"id": "pin:PA1", "kind": "pin"}]
    PV.link_modules(nodes, sw)
    assert [n.get("sw") for n in nodes] == ["sw:hal_tern", None, None]


def test_the_src_mark_names_the_platform(tern):
    st = stamp_of(tern, 2)
    atlas = tern.fw / "embarch" / "atlas" / "atlases" / st["id"]
    assert PV.mark(atlas) == f"· platform {st['platform']['key'][:8]} exact"


def test_the_map_head_grows_by_at_most_two_lines_and_still_fits(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from test_join import make_project, run_join
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    before = (atlas / "MAP.md").read_text().splitlines()
    st = read_json(atlas / "atlas.json")
    st["platform"] = PLATFORM_MIXED
    write_json(atlas / "atlas.json", st)
    run_join(ad, atlas)
    after = (atlas / "MAP.md").read_text().splitlines()
    assert len(after) - len(before) == 2 and after[2:4] == PV.map_lines(st)
    assert mapgen.est_tokens("\n".join(after)) <= mapgen.BUDGET
    g = read_json(atlas / "graph.json")
    assert g["platform"]["headline"] == after[2] and g["platform"]["warning"] == after[3]
    assert [e["id"] for e in g["sw"]] == ["sw:hal_demo", "sw:zephyr"]


PLATFORM_MIXED = {
    "schema": 1, "key": "0123456789ab", "lock_key": "ba9876543210", "build": "mixed", "image": "application",
    "basis": {"kind": "commit", "repo": "fw", "commit": "0" * 40, "file": "west.yml", "patches_file": None},
    "zephyr": {"project": "zephyr", "version": "4.4.2", "describe": "v4.4.2", "fork": None, "distribution": None},
    "projects": [
        {"name": "zephyr", "path": "zephyr", "root": "zephyr", "pinned": {"revision": "v4.4.2", "sha": "1" * 40},
         "patches": [], "expect_tree": "2" * 40, "built": {"tree": "3" * 40}, "status": "mixed",
         "difference": {"kind": "revision", "paths": [], "n_paths": 0}, "used": True},
        {"name": "hal_demo", "path": "modules/hal/demo", "root": "demo", "pinned": {"revision": "4" * 40, "sha": "4" * 40},
         "patches": [], "expect_tree": "5" * 40, "built": {"tree": "5" * 40}, "status": "exact", "difference": None,
         "used": True}],
    "problems": [], "run": {"route": "in-place", "manifest": "differs", "fetched": [], "evicted": []}}
