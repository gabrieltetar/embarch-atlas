from __future__ import annotations

import json
import subprocess
from pathlib import Path

import jsonschema
import pytest

import tern_fixture as T
from embarch_atlas import bindingdiff as BD, build, diff, platformbasis as PB, platformpreview as PP, update, usedfiles as UF, \
    violation
from embarch_atlas.common import read_json

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "platform.schema.json").read_text())
GAIN_DTS = "/dts-v1/;\n&adc { vref-settle-us = <10>; tern,gain = <2>; };\n"


def stub_bindings(zdir, zephyr_base, python):
    f = Path(zdir) / "zephyr" / "edt_bindings.txt"
    return [x for x in f.read_text().splitlines() if x] if f.is_file() else None


def on_v442(t: T.Tern) -> None:
    T.git(t.zephyr, "checkout", "-q", "--", ".")
    t.checkout(t.zephyr, t.tags["v4.4.2"])
    subprocess.run(["git", "apply", "-"], cwd=t.zephyr, input=T.ADC_SETTLE.encode(), check=True, env=T.git_env())
    t.checkout(t.hal, t.hal_shas[0])


@pytest.fixture
def tern(tmp_path, monkeypatch) -> T.Tern:
    monkeypatch.setattr(UF, "edt_binding_paths", stub_bindings)
    monkeypatch.setenv("EMBARCH_ATLAS_CACHE", str(tmp_path / "cache"))
    t = T.make(tmp_path / "tern")
    on_v442(t)
    return t


def ad_of(t: T.Tern) -> Path:
    return t.fw / "embarch" / "atlas"


def built(t: T.Tern, commit: str) -> Path:
    return build.run_build(ad_of(t), t.cfg(), commit, log=lambda *a: None)


def valid(doc: dict, name: str) -> None:
    jsonschema.validate(doc, {**SCHEMA, "$ref": f"#/$defs/{name}"})


def test_a_preview_of_the_next_tag_reports_the_moved_property_before_building(tern):
    ad = ad_of(tern)
    A = built(tern, tern.fw_commits[1])
    assert read_json(A / "atlas.json")["platform"]["build"] == "exact"
    stamp_bytes, ledger_rows = (A / "atlas.json").read_bytes(), len(PB.ledger(ad))
    listings = {r: T.git_listing(r) for r in (tern.zephyr, tern.hal)}
    n = len(tern.calls())
    first = PP.run(ad, tern.cfg(), A, edit={"zephyr": "v4.5.0"}, build=False, log=lambda *a: None)
    assert len(tern.calls()) == n and not first["built"] and first["why"] == "not built (--no-build)"
    bb = first["before_build"]
    assert {(b["property"], b["change"], b.get("to")) for b in bb["bindings"]} == {
        ("vref-settle-us", "moved", "child-binding"), ("zephyr,resolution", "now required", None)}
    assert bb["properties"] == [{"rule": "dt-property-undeclared", "node": "&adc", "property": "vref-settle-us",
                                 "compatible": "tern,saadc", "file": "tern2_main.dts",
                                 "now_in": ["child-binding of tern,saadc"]}]
    text = "\n".join(PP.render(first))
    assert "before building:" in text and "`vref-settle-us` moved to child-binding (matched by name)" in text
    assert "dt-property-undeclared: &adc sets `vref-settle-us`" in text

    second = PP.run(ad, tern.cfg(), A, edit={"zephyr": "v4.5.0"}, log=lambda *a: None)
    assert second["built"] and second["key12"] == first["key12"] and len(tern.calls()) == n + 1
    call, scratch = tern.calls()[-1], read_json(second["scratch_path"] / "atlas.json")
    entry = Path(scratch["build"]["zephyr_base"])
    assert call["argv"][:2] == ["-z", str(entry)] and "store" in str(entry) and call["cwd"] == str(tern.top)
    p = scratch["platform"]
    assert p["run"]["route"] == "store" and p["build"] == "exact" and p["zephyr"]["version"] == "4.5.0"
    assert {b["name"]: b["from"] for b in p["run"]["built"]}["hal_tern"] == "store"
    assert next(x for x in p["projects"] if x["name"] == "hal_tern")["pinned"]["sha"] == tern.hal_shas[1]
    assert p["basis"]["candidate"] == {"label": "zephyr=v4.5.0", "set": {"zephyr": "v4.5.0"}}
    assert second["findings_from"] == PP.FROM_RULES
    assert second["findings"] == {"added": ["error dt-property-undeclared dt:&adc [vref-settle-us]"],
                                  "removed": ["warning dt-property-deprecated dt:&adc [vref-settle-us]"]}
    out = A / "platform" / second["key12"]
    valid(read_json(out / "platform.json"), "preview")
    assert read_json(out / "violations.json")["config"]["id"] == f"platform:{second['key12']}"
    assert not (out / "overlay.json").exists()
    (row,) = read_json(A / "platform" / "index.json")["previews"]
    assert (row["key12"], row["built"], row["counts"]["error"], row["added"], row["removed"]) == (second["key12"], True, 1, 1, 1)
    assert (A / "atlas.json").read_bytes() == stamp_bytes and len(PB.ledger(ad)) == ledger_rows
    assert {r: T.git_listing(r) for r in (tern.zephyr, tern.hal)} == listings
    assert PB.firmness(p["basis"]) == "firm" and "build: Platform: Zephyr 4.5.0" in "\n".join(PP.render(second))


def test_a_preview_refuses_a_project_the_platform_does_not_have(tern):
    A = built(tern, tern.fw_commits[1])
    with pytest.raises(PP.PreviewError, match="nope is not a west project"):
        PP.run(ad_of(tern), tern.cfg(), A, edit={"nope": "v1"}, build=False, log=lambda *a: None)
    with pytest.raises(PP.PreviewError, match="give <west project>=<revision>"):
        PP.parse_sets(["zephyr"])


def bumped_with_a_gain(t: T.Tern) -> str:
    clock = T.Clock()
    clock.i = 200
    T.git(t.fw, "checkout", "-q", "-b", "bump", t.fw_commits[1])
    sha = T.commit(t.fw, clock, "pin v4.5.0, and a gain on the ADC", {
        "west.yml": T.manifest_yml("v4.5.0", t.proto_sha), "boards/tern/tern2_main/tern2_main.dts": GAIN_DTS})
    T.git(t.fw, "checkout", "-q", "main")
    return sha


def test_the_cross_build_puts_one_seeded_finding_in_platform_and_one_in_firmware(tern):
    ad = ad_of(tern)
    b = bumped_with_a_gain(tern)
    A, B = built(tern, tern.fw_commits[1]), built(tern, b)
    assert read_json(B / "atlas.json")["platform"]["run"]["route"] == "store"
    for atlas in (A, B):
        violation.write(atlas, PP.rule_findings(ad, atlas, read_json(atlas / "atlas.json"), violation.DEFAULT_CONFIG))
    guessed = BD.platform_block(A, B)["findings"]
    assert len(guessed["platform"]) == 3 and guessed["firmware"] == [] and not BD.platform_block(A, B)["isolated"]
    cross = PP.isolate(ad, tern.cfg(), A, B, log=lambda *a: None)
    assert cross["isolated"] and cross["findings_from"] == PP.FROM_RULES and cross["platform_of"] == A.name
    assert cross["bins"] == {"platform": ["-dt-property-deprecated dt:&adc [vref-settle-us]",
                                          "+dt-property-undeclared dt:&adc [vref-settle-us]"],
                             "firmware": ["+dt-property-undeclared dt:&adc [tern,gain]"], "both": [], "unattributed": []}
    x = read_json(B / "platform" / cross["key12"] / "platform.json")
    assert x["cross"] and x["label"] == f"platform of {A.name}" and x["platform"]["zephyr"]["version"] == "4.4.2"
    scratch = read_json(ad / x["scratch"] / "atlas.json")
    assert scratch["commit"] == read_json(B / "atlas.json")["commit"] and scratch["platform"]["run"]["route"] == "in-place"
    block = diff.diff(A, B, cross)["platform"]
    valid(block, "diff")
    text = diff.render(diff.diff(A, B, cross))
    assert f"measured by building {B.name}'s commit on the platform of {A.name}" in text
    assert "  - firmware: +dt-property-undeclared dt:&adc [tern,gain]" in text


def test_the_hook_path_never_runs_the_cross_build(tern, monkeypatch):
    from embarch_atlas import join
    ad = ad_of(tern)
    b = bumped_with_a_gain(tern)
    A, B = built(tern, tern.fw_commits[1]), built(tern, b)

    def refuse(*a, **k):
        raise AssertionError("a cross build ran outside `diff --isolate`")
    monkeypatch.setattr(PP, "isolate", refuse)
    monkeypatch.setattr(PP, "run", refuse)
    monkeypatch.setattr(join, "run", lambda *a, **k: None)
    monkeypatch.setattr(update, "changes_since", lambda *a: ([], ""))
    monkeypatch.setattr(update, "rm_todo", lambda *a: None)
    monkeypatch.setattr(update, "second_look_diff", lambda *a: {"carried": 0, "frozen": 0, "diff": 0, "batches": 0,
                                                                "prev_queue": None, "backlog": 0})
    assert update._join_and_queue(ad, B, A, "main", lambda *a: None) == 0
    text = (B / f"diff-from-{A.name}.md").read_text()
    assert "- platform moved: " in text and "measured by building" not in text
    assert not (B / "platform").exists()


GRAPH = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "graph.schema.json").read_text())


def joined_by_hand(ad: Path, atlas: Path) -> dict:
    from embarch_atlas import graph4, platformview as PV
    st = read_json(atlas / "atlas.json")
    doc = PP.rule_findings(ad, atlas, st, violation.DEFAULT_CONFIG)
    violation.write(atlas, doc)
    gp = PV.graph_platform(st["platform"])
    gp["timeline"] = []
    g = graph4.upgrade({"schema": 4, "atlas": atlas.name, "nodes": [], "map": {"footprints": []}, "platform": gp,
                        "sw": PV.graph_sw(st["platform"])}, doc)
    (atlas / "graph.json").write_text(json.dumps(g))
    return g


def test_a_preview_is_a_selectable_configuration_of_the_atlas_graph(tern):
    from embarch_atlas import graphpatch
    ad = ad_of(tern)
    A = built(tern, tern.fw_commits[1])
    before = joined_by_hand(ad, A)
    files = sorted(p.relative_to(A) for p in A.rglob("*"))
    doc = PP.run(ad, tern.cfg(), A, edit={"zephyr": "v4.5.0"}, log=lambda *a: None)
    assert [p for p in sorted(x.relative_to(A) for x in A.rglob("*")) if p.parts[0] != "platform"] == files
    assert doc["built"] and doc["findings_from"] == PP.FROM_RULES and "the join of the preview failed" in doc["note"]
    ov = read_json(A / doc["overlay"])
    assert ov["config"] == {"id": f"platform:{doc['key12']}", "expr": "zephyr=v4.5.0", "name": "platform preview zephyr=v4.5.0",
                            "key": doc["key"], "primary": False, "preview": True}
    seen = graphpatch.apply(before, ov)
    assert seen["platform"]["headline"].startswith("Platform: Zephyr 4.5.0 + 1 patch") and seen["platform"]["preview"] == {
        "key12": doc["key12"], "label": "zephyr=v4.5.0"}
    assert seen["violations"]["counts"]["error"] == 1 and before["violations"]["counts"]["error"] == 0
    g = read_json(A / "graph.json")
    jsonschema.validate(g["platform"], GRAPH["properties"]["platform"])
    jsonschema.validate(seen["platform"], GRAPH["properties"]["platform"])
    (p,) = g["platform"]["previews"]
    assert (p["key12"], p["file"], p["stale"], p["counts"]["error"]) == (doc["key12"], doc["overlay"], False, 1)
    cand = g["platform"]["timeline"][0]
    assert cand["candidate"] and cand["preview"] == doc["key12"] and cand["zephyr"] == "v4.5.0" and not cand["current"]
    again = PP.decorate(dict(g["platform"]), A, read_json(A / "atlas.json"), after_join=True)
    assert again["previews"][0]["stale"] and read_json(A / "platform" / "index.json")["previews"][0]["stale"]
    assert [x for x in again["timeline"] if x.get("candidate")] == [cand]
