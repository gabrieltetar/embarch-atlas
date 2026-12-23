from __future__ import annotations

import json
import shutil
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import score as sc
from embarch_atlas.factstore import store as st

REPO = Path(__file__).resolve().parents[1]
STORE = fx.ROOT / "store"
REFRESHED = fx.ROOT / "store-refreshed"
INPUTS = fx.ROOT / "score-inputs"
ZERO = {"held": 0, "held-proposed": 0, "gap": 0, "missing": 0, "outside": 0, "no-probe": 0}


def rows(name: str) -> list[dict]:
    return st.read_jsonl(INPUTS / name)


@pytest.fixture(scope="module")
def scored() -> dict:
    return sc.score(st.Store.load(STORE), "invented", rows("needs.jsonl"), rows("need-probes.jsonl"), rows("cases.jsonl"),
                    rows("case-probes.jsonl"), st.Store.load(STORE), rows("edits.jsonl"), st.Store.load(REFRESHED))


def test_the_score_validates_against_its_schema(scored):
    schema = json.loads((REPO / "schemas" / "factstore" / "score.schema.json").read_text())
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(scored)) == []
    assert scored["contract_errors"] == []
    assert scored["store"]["version"] == st.Store.load(STORE).manifest["version"]


def test_need_lists_are_counted_need_by_need_and_question_by_question(scored):
    n = scored["needs"]
    assert n["counts"] == {"held": 3, "held-proposed": 1, "gap": 1, "missing": 1, "outside": 1, "no-probe": 1}
    assert (n["questions"], n["answerable"], n["answerable_share"]) == (3, 1, "0.333")
    assert n["held_share"] == "0.429"
    assert n["by_plane"]["binding"] == {**ZERO, "held": 1, "gap": 1}
    assert n["by_plane"]["product"] == {**ZERO, "held-proposed": 1}
    assert {r["need"]: r["result"] for r in n["rows"]} == {
        "bw-01#0": "held", "bw-01#1": "held", "bw-02#0": "held", "bw-02#1": "gap", "bw-02#2": "held-proposed",
        "bw-03#0": "outside", "bw-03#1": "missing", "bw-03#2": "no-probe"}
    held = next(r for r in n["rows"] if r["need"] == "bw-01#0")
    assert held["facts"] == [f"pad:hull:U1.56|{fx.BASE}"] and held["prov"] == "deterministic"


def test_a_need_is_held_only_with_the_value_and_the_cite_it_names():
    store = st.Store.load(STORE)
    questions = [{"id": "x", "needs": [{"fact": "a", "plane": "knowledge"}, {"fact": "b", "plane": "knowledge"}]}]
    probes = [{"id": "x#0", "all": [{"a": "limit:lps22hb:scl-frequency", "where": {"v.max": {"q": "100 kHz"}}}]},
              {"id": "x#1", "all": [{"a": "limit:lps22hb:scl-frequency", "where": {"v.max": {"q": "0.4 MHz"}}, "cite": {"page": 15}}]}]
    assert sc.needs(store, questions, probes)["counts"] == {**ZERO, "missing": 2}
    probes[1]["all"][0]["cite"] = {"path": "hardware/datasheets/*.pdf", "page": 14}
    assert sc.needs(store, questions, probes)["counts"] == {**ZERO, "held": 1, "missing": 1}
    either = [{"id": "x#0", "any": [probes[0]["all"], probes[1]["all"]]}]
    assert sc.needs(store, questions[:1] and [{"id": "x", "needs": [{"fact": "a", "plane": "knowledge"}]}], either)["counts"]["held"] == 1


def test_chip_use_is_counted_per_image(scored):
    use = scored["chip_use"]
    assert use["img:app"] == {"binding": "zephyr", "built": True, "read": 22, "inferred": 0, "confirmed": 0, "gap": 0}
    assert use["img:loader"] == {"binding": "cmsis", "built": True, "read": 0, "inferred": 2, "confirmed": 1, "gap": 1}
    assert use["img:probe"] == {"binding": "stm32cube", "built": True, "read": 4, "inferred": 0, "confirmed": 0, "gap": 0}
    assert use["img:radio"] == {"binding": "nrf5-sdk", "built": True, "read": 4, "inferred": 0, "confirmed": 0, "gap": 0}
    assert use["img:demo"] == {"binding": "zephyr", "built": False, "read": 0, "inferred": 0, "confirmed": 0, "gap": 0}


def test_a_second_read_is_compared_byte_for_byte(scored, tmp_path):
    assert scored["determinism"] == {"checked": True, "same": True, "differing": []}
    assert sc.determinism(st.Store.load(STORE), None) == {"checked": False, "same": None, "differing": []}
    assert sc.determinism(st.Store.load(STORE), st.Store.load(REFRESHED)) == {
        "checked": True, "same": False, "differing": ["facts/binding.jsonl", "findings.jsonl", "sources.jsonl"]}


def test_cases_are_raised_comparable_or_short_of_a_side(scored):
    c = scored["cases"]
    assert c["counts"] == {"raised": 2, "comparable": 1, "one-side": 1, "no-side": 0, "no-probe": 1}
    assert c["raised_share"] == "0.4"
    by = {r["case"]: r for r in c["rows"]}
    assert by["bw-C01"]["finding"] == f"pin-label-vs-net|{fx.BASE}|net:hull:LAMP_EN,pin:stm32g071.PB3"
    assert by["bw-C02"]["finding"] == f"bom-vs-schematic|{fx.BASE}|part:hull:R7"
    assert by["bw-C03"]["result"] == "comparable" and by["bw-C04"]["result"] == "one-side" and by["bw-C05"]["result"] == "no-probe"
    assert c["findings"] == {"raised": 9, "fixed": 1, "not-run": 2}


def test_a_case_is_not_raised_by_a_finding_of_another_configuration():
    refreshed = st.Store.load(REFRESHED)
    probes = [{"id": "bw-C01", "sides": [{"all": [{"a": "use:app:pin.PB4#function"}]},
                                         {"all": [{"kind": "pad", "a": "pad:hull:U1.*", "where": {"v.net": "net:hull:LAMP_EN"}}]}]}]
    assert sc.cases(refreshed, rows("cases.jsonl")[:1], probes)["counts"]["comparable"] == 1


def test_staleness_and_the_refresh_are_scored_from_the_edit_cases(scored):
    t = scored["staleness"]
    assert (t["edits"], t["stale"], t["stale_named"], t["fresh"], t["kept_fresh"], t["refreshed"], t["refresh_ok"]) == (1, 3, 3, 5, 5, 2, 2)
    row = t["rows"][0]
    assert row["state_moved"] is True and row["marked_stale"] == 30
    assert row["files_untouched"] == ["facts/board.jsonl", "facts/code.jsonl", "facts/knowledge.jsonl", "facts/product.jsonl", "facts/silicon.jsonl"]
    alone = sc.staleness(st.Store.load(STORE), rows("edits.jsonl"), None)
    assert alone["stale_named"] == 3 and alone["rows"][0]["refresh_ok"] is None


def test_a_refresh_that_kept_the_old_value_scores_nothing():
    t = sc.staleness(st.Store.load(STORE), rows("edits.jsonl"), st.Store.load(STORE))
    assert (t["refreshed"], t["refresh_ok"]) == (2, 0) and t["rows"][0]["state_moved"] is False


def test_cost_is_reported_as_measured_or_not_measured(scored, tmp_path):
    assert scored["cost"]["build"] == {"seconds": 0.41, "tokens": 0, "llm_calls": 0}
    assert scored["cost"]["update"] == {"seconds": 0.09, "tokens": 0, "llm_calls": 0}
    shutil.copytree(STORE, tmp_path / "s")
    (tmp_path / "s" / "cost.json").unlink()
    bare = sc.score(st.Store.load(tmp_path / "s"), "invented")
    assert bare["cost"]["build"] == {"seconds": None, "tokens": None, "llm_calls": None}
    assert "not measured, not measured" in sc.table([bare])


def test_a_store_alone_still_scores(tmp_path):
    bare = sc.score(st.Store.load(STORE), "invented")
    assert bare["needs"]["counts"] == ZERO and bare["needs"]["held_share"] is None and bare["cases"]["cases"] == 0
    assert bare["facts"]["binding"] == {"held": 43, "gap": 1}


def test_the_table_has_one_row_a_family(scored):
    lines = sc.table([scored, scored]).splitlines()
    assert len(lines) == 4 and lines[0].startswith("| Family | Store version | Need lists held |")
    cells = [c.strip() for c in lines[2].strip("|").split("|")]
    assert cells[0] == "invented" and cells[2] == "3 of 7" and cells[3] == "1 of 3" and cells[5] == "yes"
    assert "loader (cmsis) 0, 2, 1, 1" in cells[4]
    assert cells[6] == "2 of 5 (1)" and cells[7] == "3 of 3, 5 of 5, 2 of 2" and cells[8] == "0.41, 0"


def test_the_command_line_writes_the_score_and_fails_on_a_broken_store(tmp_path, capsys):
    out = tmp_path / "score.json"
    code = sc.main([str(STORE), "--family", "invented", "--needs", str(INPUTS / "needs.jsonl"), "--need-probes",
                    str(INPUTS / "need-probes.jsonl"), "--cases", str(INPUTS / "cases.jsonl"), "--case-probes",
                    str(INPUTS / "case-probes.jsonl"), "--second", str(STORE), "--edits", str(INPUTS / "edits.jsonl"),
                    "--refreshed", str(REFRESHED), "--json", str(out)])
    assert code == 0 and json.loads(out.read_text())["needs"]["counts"]["held"] == 3
    assert "| invented |" in capsys.readouterr().out
    shutil.copytree(STORE, tmp_path / "s")
    code_file = tmp_path / "s" / "facts" / "code.jsonl"
    code_file.write_text(code_file.read_text() + code_file.read_text().splitlines()[-1] + "\n")
    assert sc.main([str(tmp_path / "s"), "--family", "invented"]) == 1


def test_a_need_that_states_an_absence_is_held_by_the_search_and_refuted_by_a_fact():
    store = st.Store.load(STORE)
    questions = [{"id": "x", "needs": [{"fact": "the sensor's RES pin is on no net", "plane": "board"},
                                       {"fact": "the 3V3 rail does not reach the sensor", "plane": "board"}]}]
    probes = [{"id": "x#0", "all": [{"a": "pad:hull:U4.6", "where": {"v.net": None}}]},
              {"id": "x#1", "all": [{"a": "part:hull:U4"}], "none": [{"kind": "pad", "a": "pad:hull:U4.*", "where": {"v.net": "net:hull:3V3"}}]}]
    assert {r["need"]: r["result"] for r in sc.needs(store, questions, probes)["rows"]} == {"x#0": "held", "x#1": "missing"}
    probes[1]["none"][0]["where"]["v.net"] = "net:hull:LAMP_EN"
    assert sc.needs(store, questions, probes)["counts"]["held"] == 2
    schema = json.loads((REPO / "schemas" / "factstore" / "probe.schema.json").read_text())
    assert [list(jsonschema.Draft202012Validator(schema).iter_errors(p)) for p in probes] == [[], []]
