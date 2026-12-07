from __future__ import annotations

from embarch_atlas import flight, organize, questions, storycli
from embarch_atlas.common import read_json

import pl1_flight_repo as fr
import pl1_fw


def hop_question(atlas) -> dict:
    return next(q for q in organize.read(atlas)["questions"] if q["gap"] == "G5" and q["about"][1] == "feat:ble-link")


def ready(tmp_path):
    ad, atlas, _g, shas = fr.flight_atlas(tmp_path)
    flight.refresh(ad, atlas)
    return ad, atlas, shas


def test_the_broken_hop_gets_a_link_candidate_and_the_in_flight_option_first(tmp_path):
    ad, atlas, shas = ready(tmp_path)
    q = hop_question(atlas)
    assert q["flight"][0]["ref"] == "feature/log-sync" and q["flight"][0]["evidence"] == "link"
    assert "Branch `feature/log-sync` (2 commits, last 2026-11-30, not built)" in q["fact"]
    assert "log_sync.c includes logstore.h and ble_svc.h" in q["fact"]
    first = q["options"][0]
    assert first["text"] == "It is in flight on `feature/log-sync`" and first["recommended"]
    assert first["revisit"] == "when a build has the hop, or the branch is gone"
    assert q["options"][1]["text"] == questions.POINT and not q["options"][1]["recommended"]
    assert q["options"][-1]["text"] == questions.DONT_KNOW


def test_taking_it_keeps_the_break_and_the_answer_survives_a_join(tmp_path):
    ad, atlas, shas = ready(tmp_path)
    q = hop_question(atlas)
    breaks = read_json(atlas / "graph.json")["map"]["chains"][0]["breaks"]
    storycli.answer(ad, atlas, [f"{q['id']}=1"], "2026-12-06")
    entry = read_json(ad / "story.json")["answers"][q["key"]]
    assert entry["state"] == "in-flight" and entry["flight"]["ref"] == "feature/log-sync" and entry["flight"]["evidence"] == "link"
    assert entry["took_recommended"] and entry["prov"] == "engineer-confirmed"
    assert hop_question(atlas)["state"] == "answered" and not hop_question(atlas)["in_round"]
    pl1_fw.build(ad, atlas, "B")
    assert read_json(atlas / "graph.json")["map"]["chains"][0]["breaks"] == breaks == [5]
    assert hop_question(atlas)["state"] == "answered"
    doc = flight.load(atlas)
    assert doc["answers"][q["key"]]["state"] == "present"
    assert next(h for h in doc["hops"] if h["stage"] == 5)["answered"]


def test_the_branch_deleted_unlanded_reopens_the_question(tmp_path):
    ad, atlas, shas = ready(tmp_path)
    q = hop_question(atlas)
    storycli.answer(ad, atlas, [f"{q['id']}=1"], "2026-12-06")
    for name in ("feature/log-sync-cbor", "feature/log-sync", "refs/remotes/origin/feature/log-sync"):
        fr.delete_ref(tmp_path / "fw", name)
    flight.refresh(ad, atlas)
    q2 = hop_question(atlas)
    assert q2["state"] == "reopened" and q2["note"] == questions.GONE_NOTE and q2["in_round"]


def test_the_branch_landed_on_the_trunk_says_update_the_atlas(tmp_path):
    ad, atlas, shas = ready(tmp_path)
    q = hop_question(atlas)
    storycli.answer(ad, atlas, [f"{q['id']}=1"], "2026-12-06")
    repo = fr.Repo(tmp_path / "fw")
    merged = repo.commit(shas["feature/log-sync"], {}, "Merge the log sync", "2026-12-03")
    repo.ref("main", merged)
    repo.ref("refs/remotes/origin/main", merged)
    for name in ("feature/log-sync-cbor", "feature/log-sync", "refs/remotes/origin/feature/log-sync"):
        fr.delete_ref(tmp_path / "fw", name)
    flight.refresh(ad, atlas)
    q2 = hop_question(atlas)
    assert q2["state"] == "answered" and q2["note"] == questions.LANDED_NOTE


def test_a_build_that_has_the_hop_drops_the_question(tmp_path):
    ad, atlas, shas = ready(tmp_path)
    pl1_fw.build(ad, atlas, "A")
    assert not [q for q in organize.read(atlas)["questions"] if q["gap"] == "G5" and q["about"][1] == "feat:ble-link"]
    assert not [c for r in flight.load(atlas)["refs"] for c in r["closes"]]


def test_only_both_sides_touched_offers_the_option_second(tmp_path):
    ad, atlas, shas = ready(tmp_path)
    doc = flight.load(atlas)
    for r in doc["refs"]:
        for c in r["closes"]:
            c["evidence"], c["basis"] = "both-sides", "touches logstore and ble_svc.c; no link read"
    flight.write(atlas, doc)
    storycli.refresh(ad, atlas)
    q = hop_question(atlas)
    assert q["options"][0]["text"] == questions.POINT and q["options"][0]["recommended"]
    assert q["options"][1]["text"].startswith("It is in flight") and not q["options"][1]["recommended"]
    assert "no link read" in q["fact"]
