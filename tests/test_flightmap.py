from __future__ import annotations

from embarch_atlas import flight, flightmap

import pl1_flight_repo as fr


def rows(doc: dict) -> dict[str, dict]:
    return {r["ref"]: r for r in doc["refs"]}


def ent(row: dict, eid: str) -> dict:
    return next(e for e in row["entities"] if e["id"] == eid)


def test_the_new_module_is_a_ghost_in_its_feature_gated_off_by_default(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas)
    sync = rows(doc)["feature/log-sync"]
    mod = ent(sync, "code:fw:apps/pl1/src/log_sync.c")
    assert mod["change"] == "added" and mod["feature"] == "feat:log-storage" and mod["class"] == "product"
    assert mod["gate"]["symbol"] == "kconfig:APP_LOG_SYNC" and mod["gate"]["default"] == "n"
    assert mod["gate"]["off_by_default"] and not mod["gate"]["set_in_build"]
    ghost = next(g for g in doc["ghosts"] if g["id"] == mod["id"])
    assert ghost["in"] == "feat:log-storage" and ghost["gate"] == "off by default" and ghost["chip"] == "log-sync"
    assert ent(sync, "kconfig:APP_LOG_SYNC")["change"] == "defined"
    assert ent(sync, "act:flight:feature-log-sync:log_sync")["act_kind"] == "thread"
    assert sync["evidence"] == "text"


def test_a_devicetree_node_enabled_on_a_branch(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    temp = rows(flight.compute(ad, atlas))["feature/temp-comp-v2"]
    node = ent(temp, "dt:temp_sensor")
    assert node["change"] == "enabled" and "disabled -> okay" in node["basis"]


def test_tests_are_listed_not_drawn_and_a_line_under_if_0_still_counts(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas)
    sync = rows(doc)["feature/log-sync"]
    classes = {f["path"]: f["class"] for f in sync["files"]}
    assert classes["tests/log_sync/src/main.c"] == "test" and classes["tests/log_sync/testcase.yaml"] == "test"
    assert sync["counts"]["test"] == 2
    assert not any(g["id"].startswith("code:fw:tests") for g in doc["ghosts"])
    retry = ent(sync, "act:flight:feature-log-sync:log_sync_retry")
    assert retry["act_kind"] == "work"
    assert "#if" in doc["note"] and "still counts" in doc["note"]


def test_a_built_module_the_branch_changes_gets_a_corner_mark(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas)
    marks = {m["id"]: m["refs"] for m in doc["marks"]}
    assert marks["code:fw:apps/pl1/src/ble_svc.c"] == ["flight:feature-log-sync"]
    links = {(l["from"], l["to"], l["kind"]) for l in rows(doc)["feature/log-sync"]["links"]}
    assert ("code:fw:apps/pl1/src/log_sync.c", "code:fw:lib/logstore", "include") in links
    assert ("code:fw:apps/pl1/src/log_sync.c", "code:fw:apps/pl1/src/ble_svc.c", "include") in links


def test_a_module_no_feature_names_goes_to_the_strip_and_nothing_is_guessed(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path, link=False)
    doc = flight.compute(ad, atlas)
    mod = ent(rows(doc)["feature/log-sync"], "code:fw:apps/pl1/src/log_sync.c")
    assert mod["feature"] is None
    ghost = next(g for g in doc["ghosts"] if g["id"] == mod["id"])
    assert ghost["in"] == flight.STRIP and doc["strips"][0]["id"] == flight.STRIP


def test_the_text_readers_on_their_own():
    assert flightmap.kconfig_symbols("config A\n\tbool \"a\"\n\tdefault y\n\tdepends on B\n")["A"] == {"default": "y", "depends": "B"}
    gates = flightmap.cmake_gates("target_sources_ifdef(CONFIG_X app PRIVATE src/x.c)\ntarget_sources(app PRIVATE src/y.c)\n",
                                  "apps/a/CMakeLists.txt")
    assert gates == {"apps/a/src/x.c": "X", "apps/a/src/y.c": None}
    nodes = flightmap.dt_nodes('&i2c1 { status = "okay"; /* x */ t: tmp@48 { status = "disabled"; }; };')
    assert nodes["i2c1"]["props"]["status"] == '"okay"' and nodes["t"]["defined"] and nodes["t"]["props"]["status"] == '"disabled"'


def test_a_chain_of_added_modules_closes_a_break_by_text(tmp_path):
    ad, atlas, _g, shas = fr.flight_atlas(tmp_path, link=False)
    repo = fr.Repo(tmp_path / "fw")
    files = {"apps/pl1/src/bridge.c": '#include "logstore.h"\n#include "relay.h"\n',
             "apps/pl1/src/relay.h": "int relay_push(void);\n",
             "apps/pl1/src/relay.c": '#include "relay.h"\n#include "ble_svc.h"\n'}
    repo.ref("feature/relay", repo.commit(shas["C"], files, "Relay the log", "2026-12-02"))
    doc = flight.compute(ad, atlas)
    relay = rows(doc)["feature/relay"]
    close = next(c for c in relay["closes"] if c["label"] == "store ⌿ send")
    assert close["evidence"] == "link" and "adds bridge.c, relay.c" in close["basis"] and "by text" in close["basis"]
