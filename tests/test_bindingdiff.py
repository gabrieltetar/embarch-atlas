from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import tern_fixture as T
from embarch_atlas import bindingdiff as BD, build, diff, platformview as PV, query, usedfiles as UF
from embarch_atlas.common import read_json, write_json


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


def test_a_property_moved_to_the_child_binding_and_one_now_required():
    a, b = PV.parse_binding(T.binding("v4.4.2")), PV.parse_binding(T.binding("v4.5.0"))
    rows = BD.diff_properties("tern,saadc", a["properties"], b["properties"], {},
                              (b["child_binding"] or {})["properties"])
    assert rows == [{"compatible": "tern,saadc", "property": "vref-settle-us", "change": "moved", "to": "child-binding",
                     "inferred": True},
                    {"compatible": "tern,saadc", "property": "zephyr,resolution", "change": "now required"}]


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    t = T.make(tmp_path / "tern")
    ad = t.fw / "embarch" / "atlas"
    outs = []
    for i, tag, hal in ((1, "v4.4.2", 0), (2, "v4.5.0", 1)):
        T.git(t.zephyr, "checkout", "-q", "--", ".")
        t.checkout(t.zephyr, t.tags[tag])
        subprocess.run(["git", "apply", "-"], cwd=t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
        t.checkout(t.hal, t.hal_shas[hal])
        out = build.run_build(ad, t.cfg(), t.fw_commits[i], log=lambda *a: None)
        write_json(out / PV.BINDINGS, PV.bindings_doc(out, read_json(out / "atlas.json"), ad))
        outs.append(out)
    return t, ad, outs


def test_the_diff_opens_with_the_platform_block(two):
    t, ad, (a, b) = two
    block = BD.platform_block(a, b)
    assert block["moved"] and [x["name"] for x in block["projects"]] == ["hal_tern", "zephyr"]
    z = next(x for x in block["projects"] if x["name"] == "zephyr")
    assert z["from"] == "v4.4.2" and z["to"] == "v4.5.0" and z["used"] and z["used_files_changed"] >= 1
    assert {(r["property"], r["change"]) for r in block["bindings"]} == {("vref-settle-us", "moved"),
                                                                         ("zephyr,resolution", "now required")}
    assert block["patches"] == {"added": [], "dropped": [], "refreshed": []} and block["used_changed"]["n"] >= 2
    text = diff.render(diff.diff(a, b))
    head = text.split("## Stamp")[0]
    assert "- platform moved: " in head and "- zephyr: v4.4.2 -> v4.5.0" in head
    assert "- binding tern,saadc: `vref-settle-us` moved to child-binding (matched by name)" in head
    lookup = query.platform(query.Atlas(ad, b.name), vs=a.name)
    assert "platform moved:" in lookup and "zephyr: v4.4.2 -> v4.5.0" in lookup
    vs = query.binding(query.Atlas(ad, b.name), "tern,saadc", vs=a.name)
    assert f"vs {a.name}:" in vs and "`vref-settle-us` moved to child-binding (matched by name)" in vs
    assert "`zephyr,resolution` now required" in vs


def test_two_atlases_differing_only_in_run_diff_as_equal(two):
    t, ad, (a, b) = two
    c = ad / "atlases" / "copy@000000000000"
    shutil.copytree(b, c)
    st = read_json(c / "atlas.json")
    st["platform"]["run"] = {"route": "store", "manifest": "differs", "fetched": [{"project": "zephyr"}],
                             "evicted": [{"entry": "zephyr/abc"}], "workspace": [], "moved": []}
    write_json(c / "atlas.json", st)
    block = BD.platform_block(b, c)
    assert not block["moved"] and block["projects"] == [] and block["bindings"] == []
    assert block["used_changed"]["n"] == 0 and not any(block["patches"].values())
    assert BD.render_block(block) == ["## Platform", "", f"- platform unchanged: {block['from']}", ""]


def test_the_changed_since_view_gets_the_platform_moved_summary(two):
    from embarch_atlas import changes
    t, ad, (a, b) = two
    got = changes._platform(b, a)["platform"]
    assert got["moved"] and got["bindings"] == 2 and got["to"].startswith("Platform: Zephyr 4.5.0")
    assert {"name": "zephyr", "from": "v4.4.2", "to": "v4.5.0"} in got["projects"]
    assert changes._platform(b, b)["platform"]["moved"] is False
