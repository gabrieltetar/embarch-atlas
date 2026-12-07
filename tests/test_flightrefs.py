from __future__ import annotations

import time

from embarch_atlas import flight, flightrefs
from embarch_atlas.common import read_json, write_json

import pl1_flight_repo as fr


def states(doc: dict) -> dict[str, str]:
    out = {r["ref"]: r["state"] for r in doc["refs"]}
    for r in doc["refs"]:
        for a in r["aliases"]:
            out[a] = "alias:" + r["ref"]
    for k, s in (("skipped", "skipped"), ("dormant", "dormant"), ("landed", "landed"), ("landed_unbuilt", "landed-unbuilt")):
        for x in doc[k]:
            out.setdefault(x["ref"], s)
    return out


def test_the_seven_refs_get_their_seven_verdicts(tmp_path):
    ad, atlas, _g, shas = fr.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas)
    s = states(doc)
    assert s["feature/log-sync"] == "in-flight" and s["feature/log-sync-cbor"] == "in-flight"
    assert s["feature/temp-comp-v2"] == "in-flight"
    assert s["backup/log-sync-pre-rebase"] == "skipped"
    assert s["feature/usb-msc"] == "dormant"
    assert s["fix/adc-settle"] == "landed"
    assert s["origin/main"] == "landed-unbuilt" and s["main"] == "alias:origin/main"
    assert s["origin/feature/log-sync"] == "alias:feature/log-sync"
    trunk = next(r for r in doc["refs"] if r["state"] == "landed-unbuilt")
    assert trunk["ahead"] == 3 and doc["trunk"]["ahead"] == 3 and doc["commit_on_trunk"]
    skipped = next(x for x in doc["skipped"] if x["ref"] == "backup/log-sync-pre-rebase")
    assert skipped["pattern"] == "backup/*"
    assert doc["counts"]["in-flight"] == 3 and doc["counts"]["refs"] == 9


def test_a_stacked_branch_counts_only_its_own_delta(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas)
    rows = {r["ref"]: r for r in doc["refs"]}
    cbor = rows["feature/log-sync-cbor"]
    assert cbor["stack_on"] == "flight:feature-log-sync"
    assert [e["id"] for e in cbor["entities"] if e["kind"] == "module"] == ["code:fw:apps/pl1/src/log_cbor.c"]
    sync = next(e for e in rows["feature/log-sync"]["entities"] if e["id"] == "code:fw:apps/pl1/src/log_sync.c")
    assert sync["also_on"] == ["flight:feature-log-sync-cbor"]


def test_a_rebased_branch_keeps_its_row_and_a_deleted_one_leaves(tmp_path):
    ad, atlas, _g, shas = fr.flight_atlas(tmp_path)
    flight.write(atlas, flight.compute(ad, atlas))
    new = fr.rebase_log_sync(tmp_path / "fw", shas["main"])
    doc, said = flight.fresh(ad, atlas)
    assert said and "rebuilt" in said
    row = next(r for r in doc["refs"] if r["ref"] == "feature/log-sync")
    assert row["tip"] == new[:12] and row["was_tip"] == shas["feature/log-sync"][:12] and row["rebased"]
    fr.delete_ref(tmp_path / "fw", "feature/log-sync")
    fr.delete_ref(tmp_path / "fw", "refs/remotes/origin/feature/log-sync")
    doc, said = flight.fresh(ad, atlas)
    assert said and "feature/log-sync" not in {r["ref"] for r in doc["refs"]}


def test_the_key_is_one_for_each_ref_and_tip_and_a_reader_never_prints_from_a_stale_one(tmp_path):
    ad, atlas, _g, shas = fr.flight_atlas(tmp_path)
    doc = flight.compute(ad, atlas)
    flight.write(atlas, doc)
    assert flight.fresh(ad, atlas)[1] is None
    started = time.perf_counter()
    assert flightrefs.current_key(tmp_path / "fw", shas["C"], {}) == doc["refs_key"]
    assert time.perf_counter() - started < 1.0
    fr.Repo(tmp_path / "fw").ref("feature/new-idea", shas["C"])
    assert flightrefs.current_key(tmp_path / "fw", shas["C"], {}) != doc["refs_key"]


def test_an_atlas_built_off_the_trunk_says_so_and_judges_against_both(tmp_path):
    ad, atlas, _g, shas = fr.flight_atlas(tmp_path)
    fr.stamp_atlas(atlas, shas["feature/temp-comp-v2"])
    doc = flight.compute(ad, atlas)
    assert doc["commit_on_trunk"] is False and doc["commit_ref"] == "feature/temp-comp-v2"
    assert doc["trunk"]["behind"] == 1 and doc["trunk"]["ahead"] == 3
    s = states(doc)
    assert "feature/temp-comp-v2" not in s and s["feature/log-sync"] == "in-flight" and s["fix/adc-settle"] == "landed"


def test_the_cap_draws_twelve_and_names_the_rest(tmp_path):
    ad, atlas, _g, _shas = fr.flight_atlas(tmp_path)
    (ad / "atlas.toml").write_text("[flight]\nmax_refs = 1\n")
    doc = flight.compute(ad, atlas)
    assert [r["ref"] for r in doc["refs"] if r["state"] == "in-flight"] == ["feature/log-sync-cbor"]
    assert doc["more"] == 2 and set(doc["more_refs"]) == {"feature/log-sync", "feature/temp-comp-v2"}
    every = flight.compute(ad, atlas, all_refs=True)
    assert sum(1 for r in every["refs"] if r["state"] == "in-flight") == 3 and every["more"] == 0


def test_no_repository_means_no_file(tmp_path):
    import pl1_fw
    from test_hearth import hearth
    ad, atlas, _g = hearth(tmp_path)
    assert flight.compute(ad, atlas) is None and not flight.path(atlas).exists()
