"""The hardware import beyond one bare drawing: configurations, the engineer's own files, circuit claims, disputed pads, the account."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import jsonschema
import pytest

import factstore_translation as tl
from embarch_atlas import hw as hw0
from embarch_atlas import overlay
from embarch_atlas.factstore import bridges, hwimport, padlook, readers
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.ledger import Ledger

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
BASE = "hwc:probe"
PULL = {"op": "value", "ref": "R1", "value": "2K2", "mpn": "RES-2K2", "expect": {"value": "4K7"}}
MOVE = [{"op": "cut", "net": "SENSE", "isolate": ["J1-2"], "expect": {"pins": ["J1-2"]}},
        {"op": "wire", "join": ["J1-2", "SWO"], "expect": {"J1-2": None}}]


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    """The package that owns readers/__init__.py takes the importer's configurations; until it does, the tests say so for it."""
    monkeypatch.setattr(readers, "hardware_configs", hwimport.hardware_configs)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def rework(slug: str, ops: list[dict], status: str = "confirmed", nl: dict | None = None) -> dict:
    prov = "engineer-confirmed" if status == "confirmed" else "llm-unverified"
    row = {"id": f"rw:Top:{slug}", "kind": "rework", "name": f"the {slug} change", "base": "A", "order": "2031-05-08", "status": status, "prov": prov,
           "ops": ops, "claims": [], "requires": [], "excludes": [], "supersedes": []}
    if status == "confirmed":
        row |= {"basis": f"{slug} done at the bench", "origin": {"by": "engineer", "drafted": "2031-05-08", "confirmed": "2031-05-09"}}
        row["fp"] = overlay.fingerprint(nl, ops)
    return row


def reworked(t: dict, rows: list[tuple], label: str = "Top") -> None:
    """`rows` are (slug, operations) of confirmed reworks, or (slug, operations, status)."""
    nl = load(t["atlas"] / "boards" / label / "netlist.json")
    tl.put(t["atlas"] / "boards" / label / "reworks.json",
           {"schema": 1, "board": label, "reworks": [rework(slug, ops, *rest, nl=nl) for slug, ops, *rest in rows]})


def second_revision(t: dict) -> None:
    """Rev B of Top: R1 becomes 10K."""
    from embarch_atlas import boardfiles
    digest = tl.document(t["hardware"], "Kelp Top Rev3.pdf", "top schematic, revision B")
    nl = load(t["atlas"] / "boards" / "Top" / "netlist.json")
    folder = boardfiles.add_revision(t["atlas"], "Top", "B", {"file": "Kelp Top Rev3.pdf", "sha256": digest})
    nl["source"] = {"file": "Kelp Top Rev3.pdf", "sha256": digest}
    nl["components"]["R1"]["value"] = "10K"
    tl.put(folder / "netlist.json", nl)


def built(t: dict, out: Path) -> tuple[st.Store, dict]:
    store = readers.build(t["roots"], t["request"], out)
    assert st.check(store) == []
    validator = jsonschema.Draft202012Validator(load(SCHEMAS / "factstore" / "fact.schema.json"))
    assert [f"{f['a']}: {e.message}" for f in store.facts for e in validator.iter_errors(f)] == []
    whole = jsonschema.Draft202012Validator(load(SCHEMAS / "factstore" / "store.schema.json"))
    assert [e.message for e in whole.iter_errors(store.manifest)] == []
    return store, load(out / readers.IMPORT)


def imported(t: dict) -> tuple[Ledger, hwimport.Hardware]:
    L = Ledger()
    return L, hwimport.import_hardware(L, {**t["request"]["hardware"], "fw_path": str(t["fw"])})


def listed(record: dict, text: str) -> list[dict]:
    return [r for r in record["unhomed"] if text in r["field"]]


def triples(store: st.Store) -> dict[str, tuple[str, str, str]]:
    return {f["a"]: (f["v"]["subject"], f["v"]["predicate"], f["v"]["object"]) for f in store.select(kind="rel")}


def configs(store: st.Store) -> dict[str, dict]:
    return {c["id"]: c for c in store.manifest["hardware"]}


# -------------------------------------------------------------------- configurations

def test_a_rework_gives_a_configuration_that_holds_only_what_it_changes_on_the_reworks_premise(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("pull-2k2", [PULL]), ("sense-moved", MOVE)])
    store, _ = built(t, tmp_path / "store")
    rows = configs(store)
    assert list(rows) == [BASE, "hwc:probe-top-pull-2k2", "hwc:probe-top-sense-moved"]
    assert "base" not in rows[BASE] and rows["hwc:probe-top-pull-2k2"]["base"] == BASE
    assert rows["hwc:probe-top-pull-2k2"]["boards"] == [{"board": "base", "revision": "A", "reworks": []},
                                                        {"board": "top", "revision": "A", "reworks": ["rw:top:pull-2k2"]}]
    assert store.image("img:probe")["pairing"]["default"] == BASE
    was, now = store.get("part:top:R1", BASE), store.get("part:top:R1", "hwc:probe-top-pull-2k2")
    assert (was["v"]["text"], now["v"]["text"], now["v"]["mpn"]) == ("4K7", "2K2", "RES-2K2")
    assert was["scope"]["configs"] == [BASE, "hwc:probe-top-sense-moved"] and "premises" not in was
    assert now["premises"] == ["rw:top:pull-2k2"] and now["prov"] == "deterministic"
    source = "src:decl:atlas:boards/Top/reworks.json"
    assert {"src": source, "key": "rw:Top:pull-2k2"} in now["cites"] and source in now["deps"]
    rw = store.get("rw:top:pull-2k2")
    assert rw["prov"] == "engineer-confirmed" and rw["v"] == {"revision": "A", "ops": [PULL], "confirmed": True}
    assert rw["basis"] == {"by": "engineer", "on": "2031-05-09", "text": "pull-2k2 done at the bench", "src": source}
    moved = store.get("pad:top:J1:2", "hwc:probe-top-sense-moved")
    assert moved["v"]["net"] == "net:top:SWO" and store.get("pad:top:J1:2", BASE)["v"]["net"] == "net:top:SENSE"
    scoped = {f["a"] for f in store.facts if f["scope"]["configs"]}
    assert scoped == {"part:top:R1", "pad:top:J1:2"}


def test_a_rework_that_merges_two_nets_leaves_the_lost_net_to_the_other_configurations(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("joined", [{"op": "wire", "join": ["XTAL", "SWO"], "as": "SWO", "expect": {}}])])
    store, _ = built(t, tmp_path / "store")
    on = "hwc:probe-top-joined"
    assert store.get("net:top:XTAL", BASE) and store.get("net:top:XTAL", on) is None
    pad = store.get("pad:top:Y1:1", on)
    assert pad["v"]["net"] == "net:top:SWO" and pad["premises"] == ["rw:top:joined"]


def test_a_part_a_rework_adds_cites_the_rework_and_no_page(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("clamp", [{"op": "fit", "ref": "D9", "new": {"mpn": "DZ-1", "value": None, "pins": {"1": "SENSE", "2": "GND"}}}])])
    store, _ = built(t, tmp_path / "store")
    assert store.get("part:top:D9", BASE) is None
    new = store.get("part:top:D9", "hwc:probe-top-clamp")
    assert new["cites"] == [{"src": "src:decl:atlas:boards/Top/reworks.json", "key": "rw:Top:clamp"}] and new["premises"] == ["rw:top:clamp"]


def test_a_finding_a_confirmed_rework_resolves_reads_fixed(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("pull-2k2", [PULL]), ("sense-moved", MOVE)])
    limit = t["atlas"] / "docs" / "qx7781@B" / "records" / "limit.jsonl"
    limit.write_text(limit.read_text() + json.dumps(tl.record("qx7781@B", "limit", "qx7781.ec.RPU", param="Pull-up resistance", max=3, unit="kΩ")) + "\n")
    built(t, tmp_path / "store")
    row = {"id": "pull-vs-limit", "a": {"kind": "part", "a": "part:top:R1", "field": "v.value"},
           "b": {"kind": "limit", "a": "limit:qx7781:qx7781.ec.RPU", "field": "v.max"}, "cmp": "at-most", "by": "drafter", "prov": "llm-verified",
           "verified_by": "verifier", "why": "a pull-up above the limit is too weak", "reference": [{"src": "src:doc:qx7781@B", "page": 4}]}
    made, report = bridges.apply(tmp_path / "store", tl.lines(tmp_path / "b.jsonl", [row]), tmp_path / "out")
    assert report["refused"] == [] and st.check(made) == []
    found = {f["config"]: f for f in made.findings if f["rule"] == "bridge:pull-vs-limit"}
    assert {c: f["state"] for c, f in found.items()} == {BASE: "raised", "hwc:probe-top-pull-2k2": "fixed", "hwc:probe-top-sense-moved": "raised"}
    assert found["hwc:probe-top-pull-2k2"]["fixed_by"] == ["rw:top:pull-2k2"]


def test_a_proposed_rework_and_one_whose_base_moved_are_held_and_give_no_configuration(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("draft", [PULL], "proposed"), ("old", MOVE)])
    path = t["atlas"] / "boards" / "Top" / "reworks.json"
    doc = load(path)
    doc["reworks"][1]["fp"]["parts"]["J1"]["pins"] = "0" * 16
    tl.put(path, doc)
    store, record = built(t, tmp_path / "store")
    assert list(configs(store)) == [BASE]
    draft, old = store.get("rw:top:draft"), store.get("rw:top:old")
    assert (draft["prov"], draft["v"]["confirmed"]) == ("proposed", False)
    assert (old["prov"], old["v"]["confirmed"]) == ("engineer-confirmed", False)
    assert listed(record, "reworks (proposed: held")[0]["example"] == "rw:Top:draft"
    assert listed(record, "reworks (confirmed-base-changed: held")[0]["example"] == "rw:Top:old"


def test_each_revision_is_drawn_from_its_own_files_and_cites_its_own_schematic(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("pull-2k2", [PULL])])
    second_revision(t)
    store, record = built(t, tmp_path / "store")
    rows = configs(store)
    assert list(rows) == [BASE, "hwc:probe-top-a", "hwc:probe-top-a-pull-2k2"]
    assert [b["revision"] for b in rows[BASE]["boards"]] == ["A", "B"] and rows["hwc:probe-top-a-pull-2k2"]["base"] == "hwc:probe-top-a"
    texts = {c: store.get("part:top:R1", c)["v"]["text"] for c in rows}
    assert texts == {BASE: "10K", "hwc:probe-top-a": "4K7", "hwc:probe-top-a-pull-2k2": "2K2"}
    assert store.get("part:top:R1", BASE)["cites"] == [{"src": "src:doc:top.schematic", "page": 2}]
    assert store.get("part:top:R1", "hwc:probe-top-a")["cites"] == [{"src": "src:doc:top.A.schematic", "page": 2}]
    assert store.sources["src:doc:top.schematic"]["revision"] == "B" and store.sources["src:doc:top.A.schematic"]["revision"] == "A"
    assert store.get("board:top", "hwc:probe-top-a")["v"]["revision"] == "A"
    assert listed(record, "targets.hardware (none named")


def test_a_variant_is_a_configuration_with_no_rework_and_the_targets_own_configuration_is_the_default(tmp_path):
    t = tl.make(tmp_path)
    tl.put(t["atlas"] / "boards" / "variants.json", {"schema": 1, "default": "var:full", "variants": [
        {"id": "var:full", "name": "Full", "status": "confirmed", "prov": "engineer-declared", "boards": {}},
        {"id": "var:lite", "name": "Lite", "status": "confirmed", "prov": "engineer-declared",
         "boards": {"Top": {"ops": [{"op": "dnp", "ref": "U2"}]}}},
        {"id": "var:guess", "name": "Guess", "status": "proposed", "prov": "llm-unverified", "boards": {}}]})
    toml = t["atlas"] / "atlas.toml"
    toml.write_text(toml.read_text() + 'hardware = "Top@A/lite"\n')
    store, record = built(t, tmp_path / "store")
    rows = configs(store)
    assert {c: r["variant"] for c, r in rows.items()} == {"hwc:probe-lite": "lite", BASE: "full"} and "base" not in rows["hwc:probe-lite"]
    assert store.image("img:probe")["pairing"]["default"] == "hwc:probe-lite"
    gone = store.get("part:top:U2", "hwc:probe-lite")
    assert gone["v"]["fitted"] is False and "premises" not in gone
    assert gone["cites"][-1] == {"src": "src:decl:atlas:boards/variants.json", "key": "var:lite"}
    assert store.get("rel:top:drives.U2.1", BASE) and store.get("rel:top:drives.U2.1", "hwc:probe-lite") is None
    assert listed(record, "variants (proposed")[0]["example"] == "var:guess"


def test_a_configuration_that_does_not_hold_is_listed_with_why(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("pull-2k2", [PULL]), ("other", MOVE, "proposed")])
    tl.put(t["atlas"] / "boards" / "configs.json", {"schema": 1, "configs": [
        {"id": "cfg:bench", "name": "bench", "expr": "Top@A+pull-2k2+other", "prov": "engineer-declared", "basis": None},
        {"id": "cfg:lost", "name": "lost", "expr": "Top@C", "prov": "engineer-declared", "basis": None}]})
    store, record = built(t, tmp_path / "store")
    assert list(configs(store)) == [BASE, "hwc:probe-top-pull-2k2"]
    row = listed(record, "configuration (it does not hold)")[0]
    assert row["count"] == 2 and "rw:Top:other is proposed" in row["example"]


def test_an_operation_whose_expectation_fails_is_not_applied_and_is_listed(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("pull", [{**PULL, "expect": {"value": "1K"}}])])
    store, record = built(t, tmp_path / "store")
    assert store.get("part:top:R1", "hwc:probe-top-pull")["v"]["text"] == "4K7"
    assert "R1 value is '4K7'" in listed(record, "overlay operation (what it expects")[0]["example"]


def declared(t: dict, rows: list[dict]) -> None:
    path = tl.lines(t["fw"].parent / "declarations" / "kelpmeter.jsonl", [{"by": "the engineer", "on": "2031-05-07", **r} for r in rows])
    t["request"]["hardware"]["declarations"] = str(path)
    t["roots"]["declarations"] = path.parent


def test_a_declared_field_is_of_the_latest_revision_and_a_rework_that_sets_it_wins_in_its_configuration(tmp_path):
    t = tl.make(tmp_path)
    declared(t, [
        {"id": "r1", "kind": "part", "part": "Top:R1", "field": "value", "value": "5K1", "text": "read off the part"},
        {"id": "j1", "kind": "confirm", "fact": "pad:top:J1:2", "text": "checked with a meter"},
        {"id": "strap", "kind": "rework", "board": "Top", "revision": "A", "ops": MOVE, "confirmed": True, "text": "moved at the bench"},
        {"id": "odd", "kind": "rework", "board": "Top", "revision": "A", "ops": [{"op": "melt"}], "confirmed": True, "text": "no such thing"}])
    reworked(t, [("pull-2k2", [PULL])])
    store, record = built(t, tmp_path / "store")
    assert list(configs(store)) == [BASE, "hwc:probe-top-pull-2k2", "hwc:probe-top-strap"]
    texts = {c: store.get("part:top:R1", c)["v"]["text"] for c in configs(store)}
    assert texts == {BASE: "5K1", "hwc:probe-top-pull-2k2": "2K2", "hwc:probe-top-strap": "5K1"}
    drawn, moved = store.get("pad:top:J1:2", BASE), store.get("pad:top:J1:2", "hwc:probe-top-strap")
    assert drawn["prov"] == "engineer-confirmed" and moved["prov"] == "deterministic" and moved["premises"] == ["rw:top:strap"]
    assert listed(record, "a rework or a variant sets the same field")[0]["example"] == "r1"
    assert listed(record, "an operation the overlay format does not have")[0]["example"] == "odd"


def test_the_import_reads_the_same_twice_and_a_changed_rework_file_stales_what_it_changed(tmp_path):
    t = tl.make(tmp_path)
    reworked(t, [("pull-2k2", [PULL])])
    store, _ = built(t, tmp_path / "one")
    built(t, tmp_path / "two")
    for name in ("facts/board.jsonl", "store.json"):
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()
    path = t["atlas"] / "boards" / "Top" / "reworks.json"
    path.write_text(path.read_text().replace("2K2", "2K4"))
    marks = st.marks(store, readers.versions(store, t["roots"])["versions"])
    assert marks["part:top:R1|hwc:probe-top-pull-2k2"]["mark"] == "stale" and marks[f"part:top:R1|{BASE}"]["mark"] == "fresh"


# -------------------------------------------------------------------- interfaces

def test_every_declared_mating_rule_and_a_pin_map_give_their_contacts(tmp_path):
    t = tl.make(tmp_path)
    path = t["atlas"] / "boards" / "system.json"
    entry = load(path)["interfaces"][0]
    for given, want in (({"rule": "identity"}, "1"), ({"rule": "mirror"}, "4"), ({"rule": "row-swap"}, "2"), ({"rule": None, "pin_map": {"1": "3"}}, "3")):
        tl.put(path, {"interfaces": [{**entry, **given}]})
        store, _ = built(t, tmp_path / want)
        assert store.get("mate:top:J1:1")["v"]["to"] == f"pad:base:J2:{want}" and store.get("mate:top:J1:1")["prov"] == "engineer-declared"
        assert len(store.select(kind="mate")) == (1 if "pin_map" in given else 4)
    tl.put(path, {"interfaces": [{**entry, "rule": "folded"}]})
    _, record = built(t, tmp_path / "none")
    assert listed(record, "interfaces (rule folded)")[0]["count"] == 1


# -------------------------------------------------------------------- the engineer's product files

def group(slug: str, members: list[dict], status: str = "confirmed", **extra) -> dict:
    prov = "engineer-confirmed" if status == "confirmed" else "llm-unverified"
    return {"id": f"grp:Top:{slug}", "name": f"The {slug}", "purpose": f"what {slug} is for", "status": status, "prov": prov, "confirmed": "2031-05-10",
            "basis": ["same sheet"], "members": members, "serves": [], "home": None, **extra}


def member(ref: str, prov: str = "engineer-confirmed", kind: str | None = None, net: str | None = None, role_prov: str | None = None, **extra) -> dict:
    row = {"ref": ref, "prov": prov, "basis": None, **extra}
    if kind:
        row["role"] = {"kind": kind, "of": "U2", "net": net, "text": f"{kind} on {net}", "prov": role_prov or prov}
    return row


def product(t: dict) -> None:
    link = {"feature": "feat:sampling", "prov": "engineer-confirmed", "basis": None}
    tl.put(t["atlas"] / "boards" / "Top" / "groups.json", {"schema": 1, "board": "Top", "revision": None, "groups": [
        group("sensor", [member("U2"), member("R1", kind="pull-up", net="VCC"), member("C1", kind="decoupling", net="VCC"),
                         member("F1", "llm-unverified"), member("Y1", changed=[{"field": "mpn", "was": "a", "now": "b"}])], home=link),
        group("clock", [member("Y2", "llm-unverified", "decoupling", "XTAL")], "proposed", home={**link, "prov": "llm-unverified"})]})
    req = "req:prd.sample-rate"
    tl.put(t["atlas"] / "features.json", {"schema": 1, "product": "Kelpmeter", "features": [
        {"id": "feat:sampling", "name": "Sampling", "purpose": "one sample a minute", "status": "confirmed", "prov": "engineer-confirmed",
         "confirmed": "2031-05-10", "basis": ["PRD 2"], "requirements": [{"id": req, "prov": "engineer-confirmed"}, {"id": "req:gone", "prov": "engineer-confirmed"}],
         "externals": [{"id": "ext:sea", "prov": "engineer-confirmed"}], "modules": [{"id": "code:fw:src/a.c", "prov": "engineer-confirmed"}]},
        {"id": "feat:radio", "name": "Radio", "status": "proposed", "prov": "llm-unverified", "requirements": [{"id": req, "prov": "llm-unverified"}]}]})
    tl.put(t["atlas"] / "story.json", {"schema": 1, "product": "Kelpmeter", "purpose": {"text": "Logs the sea", "status": "proposed", "prov": "llm-unverified",
                                                                                     "cites": []},
        "inputs": [{"id": "ext:sea", "what": "the water's light", "prov": "engineer-declared", "cites": []}], "outputs": [],
        "modes": [{"id": "mode:sleep", "name": "Sleep", "requirements": [req], "prov": "llm-unverified", "status": "proposed"}],
        "chains": [{"id": "chain:one", "name": "one"}], "tiers": {"feat:sampling": {"tier": "core"}},
        "answers": {"q:feed:VCC": {"question": "q:feed:VCC", "gap": "G6", "choice": 1, "text": "the base board feeds it", "prov": "engineer-confirmed",
                                   "date": "2031-05-11", "basis": None, "applied": []}}})
    tl.put(t["atlas"] / "boards" / "hw_issues.json", {"schema": 1, "issues": [
        {"id": "issue:KM-1", "title": "R1 is too weak", "board": "Top", "source": {"file": "x.md", "key": "1"}, "kind": "electrical",
         "subject": ["hw:Top:R1", "net:Top:VCC", "hw:Top:R77"], "reworks": [], "prov": "engineer-confirmed", "status": "confirmed", "basis": "seen on the bench"}]})
    (t["atlas"] / "inventory" / "answers.toml").write_text(
        '[parts."CAP-0402"]\nanswer = "not-needed"\nwhy = "a plain capacitor"\n\n[parts."GONE-1"]\nanswer = "supplied"\n\n'
        '[documents."0123456789ab"]\nfile = "old.pdf"\nkind = "appnote"\n')


def test_features_interface_items_modes_and_groups_keep_their_files_strength_and_signer(tmp_path):
    t = tl.make(tmp_path)
    product(t)
    store, record = built(t, tmp_path / "store")
    sensor, clock = store.get("grp:top:sensor"), store.get("grp:top:clock")
    assert sensor["prov"] == "engineer-confirmed" and sensor["v"]["members"] == ["part:top:U2", "part:top:R1", "part:top:C1"]
    assert sensor["basis"] == {"by": "engineer", "on": "2031-05-10", "text": "same sheet", "src": "src:decl:atlas:boards/Top/groups.json"}
    assert clock["prov"] == "proposed" and "basis" not in clock
    assert listed(record, "groups.members (weaker than its item")[0]["example"] == "grp:Top:sensor F1"
    assert listed(record, "groups.members (changed since")[0]["example"] == "grp:Top:sensor Y1"
    sampling = store.get("feat:sampling")
    assert sampling["v"] == {"name": "Sampling", "requirements": ["req:prd.sample-rate"], "groups": ["grp:top:sensor"]}
    assert sampling["prov"] == "engineer-confirmed" and store.get("feat:radio")["prov"] == "proposed"
    assert listed(record, "features.requirements (names nothing")[0]["example"] == "feat:sampling req:gone"
    assert listed(record, "groups.home (weaker than its item")[0]["count"] == 1 and listed(record, "features.modules")[0]["count"] == 1
    sea = store.get("ifc:sea")
    assert sea["v"] == {"name": "sea", "text": "the water's light", "about": ["feat:sampling"]} and sea["prov"] == "engineer-declared"
    assert store.get("mode:sleep")["v"] == {"name": "Sleep", "requirements": ["req:prd.sample-rate"]} and store.get("mode:sleep")["prov"] == "proposed"
    assert store.get("says:story:purpose")["prov"] == "proposed"
    answer = store.get("says:story:q%3Afeed%3AVCC")
    assert answer["v"]["text"] == "q:feed:VCC: the base board feeds it" and answer["prov"] == "engineer-confirmed" and answer["basis"]["on"] == "2031-05-11"
    issue = store.get("note:top:issue%3AKM-1")
    assert sorted(issue["v"]["about"]) == ["net:top:VCC", "part:top:R1"] and issue["basis"]["text"] == "seen on the bench"
    feed = store.get("note:top:feed.VCC.Base")
    assert feed["v"] == {"text": "VCC is fed from Base", "about": ["net:top:VCC"]} and feed["prov"] == "engineer-declared"
    said = store.get("note:top:answer.CAP-0402")
    assert said["v"]["about"] == ["part:top:C1"] and "a plain capacitor" in said["v"]["text"] and said["prov"] == "engineer-declared"
    assert store.get("says:answers:0123456789ab")["v"]["text"] == "old.pdf: it is a appnote"


def test_a_project_without_the_product_files_holds_none_of_their_kinds(tmp_path):
    store, _ = built(tl.make(tmp_path), tmp_path / "store")
    assert not [f for f in store.facts if f["kind"] in ("feat", "ifc", "mode", "grp", "rw")]


def test_an_engineers_document_answer_links_the_part_and_a_rejection_unlinks_it(tmp_path):
    t = tl.make(tmp_path)
    digest = load(t["atlas"] / "docs" / "qx7781@B" / "doc.json")["sha256"]
    path = t["atlas"] / "inventory" / "answers.toml"
    path.write_text(f'[parts."CAP-0402"]\nanswer = "document"\nfile = "qx7781.pdf"\nsha256 = "{digest}"\n\n'
                    f'[parts."{tl.SENSOR_MPN}"]\nrejected = [{{ file = "qx7781.pdf", sha256 = "{digest}" }}]\n')
    store, _ = built(t, tmp_path / "store")
    linked = store.get("part:top:C1")
    assert (linked["v"]["type"], linked["v"]["type_by"]) == ("type:qx7781", "mpn") and "src:decl:atlas:inventory/answers.toml" in linked["deps"]
    assert store.get("part:top:U2")["v"].get("type") is None
    assert "is not its document" in store.get(f"note:top:answer.{tl.SENSOR_MPN}")["v"]["text"]


# -------------------------------------------------------------------- circuit claims

def test_pin_records_state_what_powers_and_drives_and_never_against_the_pads_own_name(tmp_path):
    t = tl.make(tmp_path)
    doc = "qx7781@B"
    pins = t["atlas"] / "docs" / doc / "records" / "pin.jsonl"
    rows = [tl.record(doc, "pin", "qx7781.pin.OUT", name="OUT", pin=1, dir="out"),
            tl.record(doc, "pin", "qx7781.pin.VDD", name="VDD", pin="2", dir="power", type="supply", flow="sink"),
            tl.record(doc, "pin", "qx7781.pin.TEST", name="TEST", pin=3, dir="out")]
    tl.lines(pins, rows)
    store, record = built(t, tmp_path / "store")
    assert triples(store) == {
        "rel:top:drives.U2.1": ("part:top:U2", "drives", "net:top:SENSE"), "rel:top:powers.U2.2": ("net:top:VCC", "powers", "pad:top:U2:2")}
    one = store.get("rel:top:powers.U2.2")
    assert one["prov"] == "llm-verified" and one["cites"] == [{"src": "src:doc:qx7781@B", "page": 4}]
    assert set(one["premises"]) == {"part:top:U2", "pad:top:U2:2", "tpin:qx7781:qx7781.pin.VDD"}
    assert listed(record, "names the pad otherwise than the datasheet")[0]["example"] == "U2-3 GND / TEST"
    tl.lines(pins, [{**r, "package": "S8"} for r in rows])
    none, record = built(t, tmp_path / "packaged")
    assert none.select(kind="rel") == [] and listed(record, "packages (the datasheet names this pin per package")
    tl.put(t["atlas"] / "boards" / "bindings.json", {"packages": {"Top:U2": "S8"}})
    assert len(built(t, tmp_path / "told")[0].select(kind="rel")) == 2


def test_a_confirmed_groups_roles_state_pulls_and_decouples_and_a_draft_states_nothing(tmp_path):
    t = tl.make(tmp_path)
    product(t)
    reworked(t, [("pull-2k2", [PULL])])
    store, record = built(t, tmp_path / "store")
    pulls = store.get("rel:top:pulls.R1.VCC", BASE)
    assert pulls["v"] == {"subject": "part:top:R1", "predicate": "pulls", "object": "net:top:VCC"} and "grp:top:sensor" in pulls["premises"]
    assert pulls["prov"] == "deterministic"
    assert store.get("rel:top:pulls.R1.VCC", "hwc:probe-top-pull-2k2") is None         # the engineer spoke of the part as drawn
    assert store.get("rel:top:decouples.C1.VCC")["v"]["object"] == "net:top:VCC"
    assert not [f for f in store.select(kind="rel") if "Y2" in f["a"]]
    assert listed(record, "groups.members.role (no engineer confirmed it")[0]["example"] == "grp:Top:clock Y2"


def test_a_standard_function_answer_states_its_enable_supply_and_output(tmp_path):
    t = tl.make(tmp_path)
    path = t["atlas"] / "boards" / "Top" / "netlist.json"
    nl = load(path)
    nl["components"]["U7"] = tl.component({"1": tl.pin(None, "SWO"), "2": tl.pin(None, "XTAL"), "3": tl.pin(None, "SENSE"), "4": tl.pin(None, "VCC")},
                                          mpn="BUF-9")
    tl.put(path, nl)
    (t["atlas"] / "inventory" / "answers.toml").write_text(
        '[parts."BUF-9"]\nanswer = "standard-function"\nfunction = "buffer-oe"\npins = { "1" = "OE", "2" = "A", "3" = "Y", "4" = "VCC" }\n')
    store, _ = built(t, tmp_path / "store")
    said = {x for a, x in triples(store).items() if "U7" in a}
    assert said == {("net:top:SWO", "enables", "part:top:U7"), ("part:top:U7", "drives", "net:top:SENSE"),
                    ("net:top:VCC", "powers", "pad:top:U7:4")}
    assert "pin 1 is OE" in store.get("note:top:answer.BUF-9")["v"]["text"]


# -------------------------------------------------------------------- disputed pads

def look(t: dict, **change) -> Path:
    [row] = padlook.disputed_pads(t["atlas"])
    entry = {"id": row["id"], "verdict": "confirmed", "value": "SENSE", "p": 2, "q": None, "reader": "second-look", "kind": row["kind"], "key": row["key"], **change}
    return tl.put(t["atlas"] / "cache" / "llm" / f"sl-{row['key']}.json", entry)


def test_a_second_look_settles_one_disputed_pad_until_the_netlist_or_the_drawing_changes(tmp_path):
    t = tl.make(tmp_path)
    path = t["atlas"] / "boards" / "Top" / "netlist.json"
    nl = load(path)
    nl["components"]["U1"]["pins"]["1"].update(crosscheck="disagree", disputed=True, outline_net="SWO")
    tl.put(path, nl)
    [row] = padlook.disputed_pads(t["atlas"])
    assert row["id"] == "sch:Top@A:pad:U1-1" and row["p"] == [2] and row["src"] == "figure" and "SENSE" not in row["ask"] and "SWO" not in row["ask"]
    assert built(t, tmp_path / "s0")[0].get("pad:top:U1:1")["prov"] == "proposed"
    for change in ({"verdict": "conflict"}, {"value": "SWO"}, {"p": 9}, {"p": None}, {"reader": "someone"}, {"id": "sch:Top@A:pad:U1-2"}, {"kind": "pin"}):
        look(t, **change)
        assert built(t, tmp_path / "s1")[0].get("pad:top:U1:1")["prov"] == "proposed", change
        shutil.rmtree(tmp_path / "s1")
    file = look(t)
    store, _ = built(t, tmp_path / "s2")
    pad = store.get("pad:top:U1:1")
    assert pad["prov"] == "llm-verified" and pad["cites"] == [{"src": "src:doc:top.schematic", "page": 2, "label": "second look"}]
    assert f"src:tr:atlas:cache/llm/{file.name}" in pad["deps"] and padlook.disputed_pads(t["atlas"]) == []
    for lapse in ("netlist", "drawing"):
        changed = copy.deepcopy(nl)
        if lapse == "netlist":
            changed["nets"]["SENSE"]["pins"].append("R1-2")
        else:
            changed["source"]["sha256"] = tl.document(t["hardware"], "Kelp Top Rev2.pdf", "redrawn")
        tl.put(path, changed)
        assert built(t, tmp_path / lapse)[0].get("pad:top:U1:1")["prov"] == "proposed"
        assert [r["id"] for r in padlook.disputed_pads(t["atlas"])] == [row["id"]]


# -------------------------------------------------------------------- small gaps

@pytest.mark.parametrize("part, configured, want", [
    ("STM32L432KBU6", "STM32L432", True), ("STM32L432", "STM32L432KBU6", True), ("STM32L4x2", "STM32L432", True), ("STM32L432KBU6", "STM32L432xx", True),
    ("STM32L4", "STM32L432", True), ("STM32F103", "STM32L432", False), ("STM32", "STM32L432", False), ("QX7781", "STM32L432", False), (None, "STM32L432", False)])
def test_a_part_name_and_its_order_code_are_one_chip(part, configured, want):
    assert hwimport.same_chip(part, configured) is want


def test_a_chip_datasheet_named_by_its_order_code_speaks_of_the_chip(tmp_path):
    t = tl.make(tmp_path)
    toml = t["atlas"] / "atlas.toml"
    toml.write_text(toml.read_text().replace(f'part = "{tl.MCU}"', 'part = "STM32L432xx"'))
    ds = t["atlas"] / "docs" / "stm32l432-ds"
    digest = tl.document(t["hardware"], "l432.pdf", "chip datasheet")
    tl.put(ds / "doc.json", {"doc_id": "stm32l432-ds", "kind": "datasheet", "file": "l432.pdf", "part": "STM32L432KBU6", "sha256": digest, "tool": tl.TOOL})
    tl.lines(ds / "records" / "limit.jsonl", [tl.record("stm32l432-ds", "limit", "l432.abs.VDD", param="Supply", max=4, unit="V")])
    store, _ = built(t, tmp_path / "store")
    assert store.select(kind="limit")[0]["v"]["of"] and store.get("limit:stm32l432xx:l432.abs.VDD")["v"]["of"] == "chip:stm32l432xx"
    assert store.get("type:stm32l432-ds") is None


def second_svd(t: dict, name: str = "a-first-svd", device: str = "ZX90B1") -> None:
    first, svd = t["atlas"] / "docs" / "stm32l432-svd", t["atlas"] / "docs" / name
    shutil.copytree(first, svd)
    digest = tl.document(t["hardware"], f"{device}.svd", "another svd")
    tl.put(svd / "doc.json", {**load(first / "doc.json"), "doc_id": name, "file": f"{device}.svd", "part": device, "sha256": digest})
    tl.put(svd / "peripherals.json", {**load(first / "peripherals.json"), "device": device, "peripherals": {"ZED": {"base": "0x1000"}}})


def test_a_second_chips_svd_is_not_imported_against_the_configured_one(tmp_path):
    t = tl.make(tmp_path)
    second_svd(t)
    store, record = built(t, tmp_path / "store")
    assert store.get("chip:stm32l432")["v"]["family"] == "STM32L432" and store.get("periph:stm32l432:ZED") is None
    assert len(store.select(kind="reg")) == 2
    assert sum(r["count"] for r in listed(record, "an SVD of another chip")) == 6


def test_an_svd_with_no_field_records_says_nothing_of_gates(tmp_path):
    t = tl.make(tmp_path)
    (t["atlas"] / "docs" / "stm32l432-svd" / "records" / "field.jsonl").write_text("")
    store, _ = built(t, tmp_path / "store")
    assert store.select(kind="trait") and store.get("trait:stm32l432:no-peripheral-clock-gate") is None and store.covered("gate", "chip:stm32l432") is None


# -------------------------------------------------------------------- the account

def counted(atlas: Path) -> int:
    """The records of a fixture atlas, counted with no help from the importer: lines, list items and pins."""
    n = sum(1 for p in atlas.glob("docs/*/records/*.jsonl") for x in p.read_text().splitlines() if x.strip())
    for p in atlas.glob("docs/*/peripherals.json"):
        n += len(load(p)["peripherals"]) + sum(len(i["names"]) for i in load(p)["interrupts"])
    n += sum(1 for p in atlas.glob("docs/*/s/*.md") for x in p.read_text().splitlines() if x.startswith("- "))
    for p in atlas.glob("boards/**/netlist.json"):
        c = load(p)["components"]
        n += len(c) + sum(len(x["pins"]) for x in c.values()) + len(load(p)["nets"])
    n += sum(len(load(p)) for p in atlas.glob("boards/**/bom.json"))
    n += sum(len(x) for p in atlas.glob("boards/**/pin_names.json") for x in load(p)["pins"].values())
    n += sum(1 for p in atlas.glob("boards/**/*.jsonl") for x in p.read_text().splitlines() if x.strip())
    lists = {"revs.json": ["revs"], "groups.json": ["groups"], "reworks.json": ["reworks"], "variants.json": ["variants"], "configs.json": ["configs"], "units.json": ["units"],
             "hw_issues.json": ["issues"], "system.json": ["interfaces", "power_feeds", "name_check", "proposed"], "roles.json": ["roles"],
             "features.json": ["features"], "story.json": ["inputs", "outputs", "modes", "chains", "tiers", "answers"], "waivers.json": ["waivers"]}
    for p in [*atlas.glob("*.json"), *atlas.glob("boards/**/*.json")]:
        n += sum(len(load(p).get(k) or []) for k in lists.get(p.name, []))
        n += p.name == "story.json" and bool(load(p).get("purpose"))
        n += sum(len(x) for x in load(p).values()) if p.name == "bindings.json" else 0
    toml = atlas / "inventory" / "answers.toml"
    n += toml.read_text().count("\n[") + toml.read_text().startswith("[") if toml.is_file() else 0
    return n + (len((atlas / "measured.jsonl").read_text().splitlines()) if (atlas / "measured.jsonl").is_file() else 0)


def test_every_record_of_an_atlas_is_held_or_listed_with_why(tmp_path):
    t = tl.make(tmp_path)
    product(t)
    reworked(t, [("pull-2k2", [PULL]), ("draft", MOVE, "proposed")])
    second_svd(t)
    second_revision(t)
    boards = t["atlas"] / "boards"
    tl.put(boards / "variants.json", {"schema": 1, "default": "var:full", "variants": [
        {"id": "var:full", "name": "Full", "status": "confirmed", "prov": "engineer-declared", "boards": {}},
        {"id": "var:guess", "name": "Guess", "status": "proposed", "prov": "llm-unverified", "boards": {}}]})
    tl.put(boards / "configs.json", {"configs": [{"id": "cfg:b", "name": "b", "expr": "Top@B", "prov": "engineer-declared"}]})
    tl.put(boards / "units.json", {"units": [{"id": "unit:1", "name": "one", "config": "Top@A+pull-2k2"}]})
    tl.put(boards / "bindings.json", {"packages": {"U2": "S8"}, "rails": ["^V"], "dt_intent": {"uart0": "later"}})
    tl.put(boards / "Base" / "roles.json", {"roles": {"J2": {"kind": "strap"}}})
    tl.lines(boards / "straps.jsonl", [{"part": "QX", "fixed": "0x48"}])
    tl.lines(boards / "Base" / "notes.jsonl", [{"id": "n1", "kind": "note", "text": "Keep J2 clear", "p": 2, "prov": "llm-verified"},
                                              {"id": "n2", "kind": "note", "text": None, "p": 2, "prov": "llm-verified"}])
    tl.lines(t["atlas"] / "measured.jsonl", [{"id": "m1"}])
    tl.put(t["atlas"] / "waivers.json", {"waivers": [{"id": "w1"}]})
    section = t["atlas"] / "docs" / "rm0394@1" / "s" / "timer.md"
    section.parent.mkdir()
    section.write_text("- The counter clock is the prescaler input divided by PSC + 1 [p.900]\n- The timer counts up [p.901]\n")
    spare = boards / "Spare"
    tl.put(spare / "netlist.json", tl.netlist("Spare", "s.pdf", "0" * 64, {"R1": tl.component({"1": tl.pin(None, "N")})}, {"N": tl.net(["R1-1"])}))
    tl.lines(t["atlas"] / "docs" / "qx7781@B" / "records" / "zz.jsonl", [tl.record("qx7781@B", "limit", "qx7781.abs.VDD", "llm-unverified", param="again")])
    L, hw = imported(t)
    rows = hw.account
    assert len(rows) == counted(t["atlas"]) == len([r for r in rows if r.get("held")]) + len([r for r in rows if r.get("why")])
    known = {f["a"] for f in L.facts.values()} | {c["id"] for c in hw.configs}
    assert [(r["key"], a) for r in rows for a in r.get("held") or [] if a not in known] == []
    assert [r for r in rows if r.get("why") == "nothing reads this record"] == []
    why = {r["key"]: r["why"] for r in rows if "why" in r}
    assert "a waiver is read by the rules" in why["w1"]
    assert why["n2"].startswith("note (no text") and why["chain:one"].startswith("chains")
    assert {r["why"] for r in rows if "/Spare/" in r["file"]} == {"a board the target does not have"}
    said = {r["field"] for r in L.unhomed_rows()}
    assert all(any(r["why"] in f for f in said) for r in rows if "why" in r)


def test_a_record_the_importer_forgets_is_named_as_read_by_nothing(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    monkeypatch.setattr(hwimport.Importer, "import_board_notes", lambda self, *a: None)
    tl.lines(t["atlas"] / "boards" / "Base" / "notes.jsonl", [{"id": "n1", "kind": "note", "text": "Keep J2 clear", "p": 2, "prov": "llm-verified"}])
    L, hw = imported(t)
    assert [r["why"] for r in hw.account if r["key"] == "n1"] == ["nothing reads this record"]
    assert [r["count"] for r in L.unhomed_rows() if "nothing reads this record" in r["field"]] == [1]


def test_the_existing_configuration_files_are_read_as_the_rule_check_reads_them(tmp_path):
    """The store's difference is the one `hw.effective` gives: one overlay engine, two readers."""
    t = tl.make(tmp_path)
    reworked(t, [("sense-moved", MOVE)])
    store, _ = built(t, tmp_path / "store")
    e, _ = hw0.resolve(t["atlas"], "Top@A+sense-moved", "probe")
    nl = hw0.effective(t["atlas"], e)["boards"]["Top"]["netlist"]
    for ref, c in nl["components"].items():
        for number, pin in c["pins"].items():
            assert store.get(f"pad:top:{ref}:{number}", "hwc:probe-top-sense-moved")["v"]["net"] == f"net:top:{pin['net']}"
