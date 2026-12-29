from __future__ import annotations

import json
import shutil
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import routing
from embarch_atlas.factstore import score as sc
from embarch_atlas.factstore import store as st

REPO = Path(__file__).resolve().parents[1]
INPUTS = fx.INPUTS
NAME = fx.STORE_NAME
ZERO = {"held": 0, "held-proposed": 0, "gap": 0, "missing": 0, "outside": 0, "no-probe": 0, "unrouted": 0}
EVERY = [{"item": "x", "kind": "question", "state": fx.HEAD, "store": NAME, "image": None}]


def rows(name: str) -> list[dict]:
    return st.read_jsonl(INPUTS / name)


def load(name: str) -> st.Store:
    return st.Store.load(INPUTS / name)


@pytest.fixture(scope="module")
def stores() -> dict[str, st.Store]:
    return routing.load_stores(fx.STORES)


@pytest.fixture(scope="module")
def scored(stores) -> dict:
    return sc.score(stores, "invented", rows("routing.jsonl"), rows("needs.jsonl"), rows("need-probes.jsonl"), rows("cases.jsonl"),
                    rows("case-probes.jsonl"), routing.load_stores(fx.STORES), rows("edits.jsonl"), load)


def test_the_score_validates_against_its_schema(scored, stores):
    schema = json.loads((REPO / "schemas" / "factstore" / "score.schema.json").read_text())
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(scored)) == []
    assert scored["contract_errors"] == 0 and scored["contract"] == st.VERSION
    assert scored["versions"] == [stores[NAME].manifest["version"]]
    assert scored["stores"]["built"] == 1 and scored["stores"]["rows"][0]["unbuilt"] == ["img:demo"]


def test_need_lists_are_counted_need_by_need_and_question_by_question(scored):
    n = scored["needs"]
    assert n["counts"] == {**ZERO, "held": 6, "held-proposed": 1, "gap": 1, "missing": 1, "outside": 1, "no-probe": 1}
    assert (n["questions"], n["answerable"], n["answerable_share"]) == (4, 2, "0.5")
    assert (n["needs"], n["inside"], n["held_share"]) == (11, 10, "0.6")
    assert n["by_plane"]["binding"] == {**ZERO, "held": 1, "gap": 1}
    assert n["by_plane"]["product"] == {**ZERO, "held-proposed": 1}
    assert {r["need"]: r["result"] for r in n["rows"]} == {
        "bw-01#0": "held", "bw-01#1": "held", "bw-02#0": "held", "bw-02#1": "gap", "bw-02#2": "held-proposed",
        "bw-03#0": "outside", "bw-03#1": "missing", "bw-03#2": "no-probe", "bw-04#0": "held", "bw-04#1": "held", "bw-04#2": "held"}
    held = next(r for r in n["rows"] if r["need"] == "bw-01#0")
    assert held["facts"] == [f"pad:hull:U1:56|{fx.BASE}"] and held["prov"] == "deterministic" and held["store"] == NAME


def test_a_need_is_held_only_with_the_value_and_the_cite_it_names(stores):
    questions = [{"id": "x", "needs": [{"fact": "a", "plane": "knowledge"}, {"fact": "b", "plane": "knowledge"}]}]
    limit = lambda value, cite: {"kind": "limit", "where": {"v.param": {"re": "(?i)scl"}, "v.max": {"q": value}}, "cite": cite}
    probes = [{"id": "x#0", "all": [limit("100 kHz", {"page": 14})]}, {"id": "x#1", "all": [limit("0.4 MHz", {"page": 15})]}]
    assert sc.needs(stores, EVERY, questions, probes)["counts"] == {**ZERO, "missing": 2}
    probes[1]["all"][0]["cite"] = {"path": "hardware/datasheets/*.pdf", "page": 14}
    assert sc.needs(stores, EVERY, questions, probes)["counts"] == {**ZERO, "held": 1, "missing": 1}
    either = [{"id": "x#0", "any": [probes[0]["all"], probes[1]["all"]]}]
    assert sc.needs(stores, EVERY, [{"id": "x", "needs": [{"fact": "a", "plane": "knowledge"}]}], either)["counts"]["held"] == 1


def test_chip_use_is_counted_per_image_against_its_slots(scored):
    use = scored["chip_use"]
    by = {r["image"]: {k: r[k] for k in ("binding", "built", *sc.USE_COUNTS)} for r in use["rows"]}
    assert by["img:app"] == {"binding": "zephyr", "built": True, "slots": 28, "read": 22, "inferred": 2, "confirmed": 0, "gap": 0, "absent": 4, "na": 0}
    assert by["img:loader"] == {"binding": "cmsis", "built": True, "slots": 18, "read": 1, "inferred": 2, "confirmed": 2, "gap": 5, "absent": 8, "na": 0}
    assert by["img:probe"] == {"binding": "stm32cube", "built": True, "slots": 19, "read": 4, "inferred": 1, "confirmed": 0, "gap": 0, "absent": 14, "na": 0}
    assert by["img:radio"] == {"binding": "nrf5", "built": True, "slots": 10, "read": 5, "inferred": 0, "confirmed": 0, "gap": 0, "absent": 4, "na": 1}
    assert by["img:demo"] == {"binding": "zephyr", "built": False, **{k: 0 for k in sc.USE_COUNTS}}
    assert (use["images"], use["slots"]) == (4, 75)
    assert all(sum(r[k] for k in sc.USE_COUNTS[1:]) == r["slots"] for r in use["rows"])


def test_cases_are_raised_by_a_rule_or_a_bridge_comparable_or_short_of_a_side(scored):
    c = scored["cases"]
    assert c["counts"] == {"raised-rule": 3, "raised-bridge": 1, "comparable": 1, "one-side": 1, "no-side": 0, "outside": 0, "no-probe": 1, "unrouted": 1}
    assert (c["cases"], c["routed"], c["unscored"], c["raised_share"]) == (8, 7, 1, "0.571")
    by = {r["case"]: r for r in c["rows"]}
    assert by["bw-C01"]["finding"] == f"pin-label-vs-net|{fx.BASE}|use:app:pin:PB3#function"
    assert by["bw-C02"]["finding"] == f"bom-vs-schematic:value|{fx.BASE}|part:hull:R7"
    assert by["bw-C07"]["finding"] == f"bom-vs-schematic:present|{fx.BASE}|bom:hull:U9"
    assert by["bw-C03"]["result"] == "comparable" and by["bw-C04"]["result"] == "one-side" and by["bw-C05"]["result"] == "no-probe"
    assert c["bridges"] == [{"case": "bw-C06", "bridge": "bridge:bus-speed-vs-device-limit", "prov": "engineer-declared", "by": "engineer",
                             "verified_by": None}]
    assert c["findings"] == {"raised": 16, "fixed": 1, "not-run": 24}


def test_a_case_is_not_raised_by_a_finding_of_another_configuration():
    refreshed = {NAME: st.Store.load(fx.REFRESHED / NAME)}
    probes = [{"id": "bw-C01", "sides": [{"all": [{"kind": "use", "a": "use:app:pin:PB4#function"}]},
                                         {"all": [{"kind": "pad", "a": "pad:hull:U1:*", "where": {"v.net": "net:hull:LAMP_EN"}}]}]}]
    route = [{"item": "bw-C01", "kind": "case", "state": fx.HEAD, "store": NAME, "image": None}]
    assert sc.cases(refreshed, route, rows("cases.jsonl")[:1], probes)["counts"]["comparable"] == 1


def test_staleness_and_the_refresh_are_scored_from_two_stores_and_the_readers_versions(scored, stores):
    t = scored["staleness"]
    assert (t["edits"], t["changed"], t["stale_named"], t["unchanged"], t["kept_fresh"], t["marked_stale"]) == (1, 11, 11, 199, 169, 41)
    assert (t["refreshed"], t["refresh_ok"]) == (1, 1)
    row = t["rows"][0]
    assert row["state_moved"] is True and row["missed"] == [] and row["new_facts"] == 2 and row["refresh_differing"] == []
    alone = sc.staleness(stores, [{k: v for k, v in fx.EDIT.items() if k != "updated"}], load)
    assert alone["stale_named"] == 11 and alone["rows"][0]["refresh_same"] is None and alone["refreshed"] == 0


def test_a_refresh_that_kept_the_old_value_scores_nothing(stores):
    t = sc.staleness(stores, [dict(fx.EDIT, updated="../stores/product")], load)
    assert (t["refreshed"], t["refresh_ok"]) == (1, 0) and t["rows"][0]["refresh_differing"] == ["facts/binding.jsonl", "findings.jsonl", "sources.jsonl"]


def test_cost_is_measured_imported_or_not_measured(scored, tmp_path):
    build = scored["cost"]["build"]
    assert (build["seconds"], build["tokens"], build["llm_calls"]) == (0.43, 0, 0)
    assert build["imported"] == ["board", "knowledge", "silicon"] and build["not_measured"] == ["bridges", "product"]
    assert scored["cost"]["update"]["seconds"] == 0.09 and scored["cost"]["update"]["measured"] == ["binding.zephyr"]
    shutil.copytree(fx.STORES / NAME, tmp_path / NAME)
    (tmp_path / NAME / "cost.json").unlink()
    bare = sc.score(routing.load_stores(tmp_path), "invented")
    assert bare["cost"]["build"]["seconds"] is None
    assert "| not measured | not measured | not known |" in sc.table([bare])
    assert "0.43 s, 0 tokens; imported, not measured: board, knowledge, silicon" in sc.table([scored])


def test_a_store_alone_still_scores(stores):
    bare = sc.score(stores, "invented")
    assert bare["needs"]["counts"] == ZERO and bare["needs"]["held_share"] is None and bare["cases"]["cases"] == 0
    assert bare["facts"]["binding"] == {"held": 56, "gap": 5, "absent": 30, "na": 1}


def test_the_table_has_one_row_a_family(scored):
    lines = sc.table([scored, scored]).splitlines()
    assert len(lines) == 4 and lines[0].startswith("| Family | Contract, store versions | Stores built, items unrouted |")
    cells = [c.strip() for c in lines[2].strip("|").split("|")]
    assert cells[0] == "invented" and cells[2] == "1, 1 (1 images unbuilt)" and cells[3] == "6 of 10 (1)"
    assert cells[4] == "2 of 4 (1 with a need outside)" and cells[5] == "75; 32, 5, 2, 5, 30, 1 over 4 images" and cells[6] == "1 of 1"
    assert cells[7] == "3, 1 (1) of 7; 1 unscored" and cells[8] == "11 of 11, 169 of 199, 41; 1 of 1"
    assert cells[11] == "yes: needs held under 80 %" and scored["short"] == {"needs": True, "bytes": False, "short": True}


def test_a_family_is_short_under_four_fifths_of_its_needs_or_on_one_differing_byte(stores, tmp_path):
    questions = [{"id": "x", "needs": [{"fact": str(n), "plane": "board"} for n in range(5)]}]
    probes = [{"id": f"x#{n}", "all": [{"kind": "part", "a": "part:hull:R7"}]} for n in range(4)]
    four = sc.score(stores, "invented", EVERY, questions, probes + [{"id": "x#4", "all": [{"kind": "part", "a": "part:hull:R99"}]}])
    assert four["short"] == {"needs": False, "bytes": None, "short": False} and sc.table([four]).rstrip().endswith("| no |")
    unrouted = sc.score(stores, "invented", [], questions, probes)
    assert unrouted["needs"]["counts"]["unrouted"] == 4 and unrouted["needs"]["held_share"] == "0" and unrouted["short"]["needs"] is True
    m, s, facts = fx.parts()
    facts[0]["v"]["package"] = "LQFP48"
    other = {NAME: fx.written(tmp_path / NAME, m, s, facts)}
    assert sc.score(stores, "invented", second=other)["short"] == {"needs": None, "bytes": True, "short": True}


def test_the_command_line_writes_the_score_and_fails_on_a_broken_store(tmp_path, capsys):
    out = tmp_path / "score.json"
    code = sc.main([str(fx.STORES), "--family", "invented", "--routing", str(INPUTS / "routing.jsonl"), "--needs", str(INPUTS / "needs.jsonl"),
                    "--need-probes", str(INPUTS / "need-probes.jsonl"), "--cases", str(INPUTS / "cases.jsonl"), "--case-probes",
                    str(INPUTS / "case-probes.jsonl"), "--second", str(fx.STORES), "--edits", str(INPUTS / "edits.jsonl"), "--json", str(out)])
    assert code == 0 and json.loads(out.read_text())["needs"]["counts"]["held"] == 6
    assert "| invented |" in capsys.readouterr().out
    shutil.copytree(fx.STORES / NAME, tmp_path / "stores" / NAME)
    code_file = tmp_path / "stores" / NAME / "facts" / "code.jsonl"
    code_file.write_text(code_file.read_text() + code_file.read_text().splitlines()[-1] + "\n")
    assert sc.main([str(tmp_path / "stores"), "--family", "invented"]) == 1


def test_the_routing_command_writes_what_the_fixture_holds(tmp_path, capsys):
    out = tmp_path / "routing.jsonl"
    assert routing.main([str(fx.STORES), "--head", fx.HEAD, "--needs", str(INPUTS / "needs.jsonl"), "--cases", str(INPUTS / "cases.jsonl"),
                         "--out", str(out)]) == 0
    assert out.read_bytes() == (INPUTS / "routing.jsonl").read_bytes()
    assert "12 routed, 1 unrouted" in capsys.readouterr().err


def test_dollars_print_only_where_a_reader_recorded_them():
    row = {"seconds": 1.0, "tokens": 5, "usd": None, "imported": []}
    assert sc.cost_cell(row) == "1.0 s, 5 tokens" and sc.cost_cell({**row, "usd": 1.5}) == "1.0 s, 5 tokens, $1.50"
