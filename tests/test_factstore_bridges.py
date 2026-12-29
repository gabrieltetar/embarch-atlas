from __future__ import annotations

import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import bridges, readers, rules
from embarch_atlas.factstore import store as st

STORE = fx.STORES / fx.STORE_NAME
SPEED = {"kind": "use", "where": {"v.aspect": "periph", "v.setting": "speed"}, "bind": {"$bus": "v.subject"}, "field": "v.quantity"}
VIA = [{"kind": "dev", "where": {"v.bus": {"var": "$bus"}}, "bind": {"$dev": "a"}},
       {"kind": "rep", "where": {"v.dev": {"var": "$dev"}}, "bind": {"$part": "v.part"}},
       {"kind": "part", "where": {"a": {"var": "$part"}, "v.fitted": True}, "bind": {"$type": "v.type"}}]
LIMIT = {"kind": "limit", "where": {"v.of": {"var": "$type"}, "v.param": {"re": "(?i)scl"}}, "field": "v.max"}
TABLE_7 = [{"src": "src:doc:lps22hb-datasheet", "page": 14, "label": "Table 7"}]
DRAFTER, VERIFIER = "bridge-drafter", "bridge-verifier"


def line(ident: str, **extra) -> dict:
    row = {"id": ident, "a": SPEED, "via": VIA, "b": LIMIT, "cmp": "at-most", "by": DRAFTER, "prov": "llm-verified", "verified_by": VERIFIER,
           "why": "a bus clock above a device's SCL maximum breaks its transfers", "reference": TABLE_7}
    row.update(extra)
    return {k: v for k, v in row.items() if v is not None}


ROWS = [
    line("bus-speed-vs-baro"),
    line("beacon-period-vs-requirement", a={"kind": "sym", "a": "sym:app:CONFIG_BEACON_PERIOD_MS", "field": "v.quantity"}, via=None,
         b={"kind": "req", "a": "req:REQ-7", "field": "v.quantity"}, cmp="equals", prov="proposed", verified_by=None,
         why="the beacon period the firmware sets is the one the requirement states", reference=[{"src": "src:doc:brinewatch-prd", "page": 6}]),
    line("speed-by-name", a=dict(SPEED, where={"v.aspect": "periph", "v.speed_hz": 400000})),
    line("clock-tree", a={"kind": "clock", "where": {"v.name": "SYSCLK"}, "field": "v.frequency"}),
    line("bus-speed-vs-baro", cmp="at-least"),
    line("unsigned", verified_by=None),
    line("elsewhere", reference=[{"src": "src:doc:not-supplied", "page": 3}]),
]


def written(folder: Path, rows: list[dict] = ROWS, name: str = "brinewatch.jsonl") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    return path


@pytest.fixture()
def applied(tmp_path):
    path = written(tmp_path / "drafts")
    made, report = bridges.apply(STORE, path, tmp_path / "with-bridges")
    return path, made, report


def test_a_bridge_file_becomes_a_source_and_its_bridges_facts_that_the_contract_accepts(applied):
    path, made, report = applied
    assert st.check(made) == []
    sid = "src:decl:bridges:brinewatch.jsonl"
    assert made.sources[sid] == {"id": sid, "kind": "declaration", "role": "bridge", "root": "bridges", "path": "brinewatch.jsonl",
                                 "version": hashlib.sha256(path.read_bytes()).hexdigest()}
    assert {"name": "bridges", "version": bridges.VERSION, "planes": ["knowledge"]}.items() <= next(
        r for r in made.manifest["readers"] if r["name"] == "bridges").items()
    signed = made.get("bridge:bus-speed-vs-baro")
    assert signed["prov"] == "llm-verified" and (signed["v"]["by"], signed["v"]["verified_by"]) == (DRAFTER, VERIFIER)
    assert signed["cites"] == [{"src": sid, "key": "bus-speed-vs-baro"}] + TABLE_7 and signed["v"]["why"].startswith("a bus clock")
    assert made.get("bridge:beacon-period-vs-requirement")["prov"] == "proposed"
    assert report["applied"] == ["bridge:beacon-period-vs-requirement", "bridge:bus-speed-vs-baro"]


def test_a_verified_bridge_raises_and_a_proposed_one_stays_not_run(applied):
    _, made, _ = applied
    by = {f["key"]: f for f in made.findings if f["config"] == fx.BASE}
    raised = by[f"bridge:bus-speed-vs-baro|{fx.BASE}|limit:lps22hb:scl-frequency,use:app:periph:I2C1#speed"]
    assert raised["state"] == "raised" and raised["prov"] == "llm-verified"
    weak = by[f"bridge:beacon-period-vs-requirement|{fx.BASE}|bridge:beacon-period-vs-requirement"]
    assert weak["state"] == "not-run" and "proposed" in weak["reason"]


def test_a_bridge_naming_what_the_contract_lacks_or_signed_by_nobody_is_refused_with_its_reason(applied):
    _, _, report = applied
    reasons = {r["line"]: " | ".join(r["reasons"]) for r in report["refused"]}
    assert sorted(reasons) == [3, 4, 5, 6, 7]
    assert "v.speed_hz names no field of a use fact" in reasons[3]
    assert "a pattern names a kind of the contract" in reasons[4]
    assert "the id is used by an earlier line" in reasons[5]
    assert "verified_by is a non-empty string" in reasons[6]
    assert "reference src:doc:not-supplied is not a document source of this store" in reasons[7]


def test_one_file_applied_to_two_builds_of_one_state_gives_the_same_content_and_applying_it_again_changes_nothing(tmp_path):
    a = fx.build(tmp_path / "a")
    b = fx.build(tmp_path / "b", folder="/elsewhere/brinewatch/build-b")
    assert a.manifest["content"] == b.manifest["content"]
    path = written(tmp_path / "drafts")
    made_a, _ = bridges.apply(tmp_path / "a", path, tmp_path / "a-bridged")
    made_b, _ = bridges.apply(tmp_path / "b", path, tmp_path / "b-bridged")
    assert made_a.manifest["content"] == made_b.manifest["content"] != a.manifest["content"]
    again, _ = bridges.apply(tmp_path / "a-bridged", path, tmp_path / "a-again")
    assert again.manifest["content"] == made_a.manifest["content"]


def test_a_revised_bridge_file_replaces_the_bridges_it_brought_and_the_old_ones_go_stale(applied, tmp_path):
    path, made, _ = applied
    seen = readers.versions(made, {"bridges": path.parent})
    assert seen["versions"]["src:decl:bridges:brinewatch.jsonl"] == made.sources["src:decl:bridges:brinewatch.jsonl"]["version"]
    written(path.parent, ROWS[:1])
    seen = readers.versions(made, {"bridges": path.parent})
    marks = st.marks(made, seen["versions"])
    assert marks["bridge:bus-speed-vs-baro|*"] == {"mark": "stale", "files": ["brinewatch.jsonl"]}
    revised, _ = bridges.apply(tmp_path / "with-bridges", path, tmp_path / "revised")
    assert revised.get("bridge:beacon-period-vs-requirement") is None and revised.get("bridge:bus-speed-vs-baro") is not None
    assert st.check(revised) == []


def test_the_apply_command_writes_a_store_check_accepts(tmp_path):
    path = written(tmp_path / "drafts")
    assert bridges.main(["apply", str(STORE), str(path), "--out", str(tmp_path / "cli")]) == 0
    assert json.loads((tmp_path / "cli" / bridges.REPORT).read_text())["applied"] == ["bridge:beacon-period-vs-requirement",
                                                                                     "bridge:bus-speed-vs-baro"]


def test_check_refuses_a_held_bridge_whose_side_names_a_field_its_kind_lacks():
    store = st.Store.load(STORE)
    facts = copy.deepcopy(store.facts)
    bridge = next(f for f in facts if f["a"] == "bridge:bus-speed-vs-device-limit")
    bridge["v"]["b"]["field"] = "v.maximum"
    errors = st.check(st.Store(store.manifest, list(store.sources.values()), facts, store.findings))
    assert "bridge:bus-speed-vs-device-limit|*: v.maximum names no field of a limit fact" in errors


def test_a_store_built_with_earlier_rules_is_listed_with_the_rules_that_judged_it_after_apply(tmp_path):
    old = tmp_path / "old"
    shutil.copytree(STORE, old)
    manifest = json.loads((old / st.MANIFEST).read_text())
    manifest["readers"] = [dict(r, version="0.0.1") if r["name"] == "rules" else r for r in manifest["readers"]]
    (old / st.MANIFEST).write_text(json.dumps(manifest))
    made, _ = bridges.apply(old, written(tmp_path / "drafts"), tmp_path / "new")
    assert st.check(made) == [] and next(r for r in made.manifest["readers"] if r["name"] == "rules") == rules.reader()
