from __future__ import annotations

import json
from pathlib import Path

import pytest

import serve_calls as sc
from embarch_atlas.serve import server, tools

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "serve" / "byhand-calls.json"
ON = "on"
DRAFT_FIRST = "assign:app:kiln_start>FlueCfg.DraftSelect"
DRAFT_LAST = "assign:app:kiln_start>AshCfg.DraftSelect"
ENABLE_FIRST = "regop:app:kiln_start>RCC.APBENR1"
ENABLE_LAST = "regop:app:kiln_start>RCC.APBENR1!1"
SOOT = "assign:app:kiln_start>SootCfg.Level"


@pytest.fixture
def kiln(tmp_path):
    return sc.make(tmp_path, sc.kiln_facts())


def text(s: server.Server, name: str, args: dict) -> str:
    out, err = s.call(name, args)
    assert not err
    return out


def addresses(out: str) -> list[str]:
    return [line.split(" | ")[0] for line in out.splitlines() if " | " in line and not line.startswith("-- ")]


def row_of(out: str, address: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith(address + " | ")]


def test_byhand_with_stamp_and_code_last_off_renders_round_two_byte_for_byte(tmp_path):
    golden = json.loads(GOLDEN.read_text())
    assert [[n, a] for n, a in sc.CALLS] == golden["calls"]
    assert [[n, a] for n, a in sc.KILN_CALLS] == golden["kiln_calls"]
    repo, stores = sc.make(tmp_path / "plain")
    assert sc.before_stops(sc.render(sc.t6(repo, stores, ATLAS_BYHAND=ON))) == golden["replies"]
    repo, stores = sc.make(tmp_path / "kiln", sc.kiln_facts())
    assert sc.before_stops(sc.render(sc.t6(repo, stores, ATLAS_BYHAND=ON), sc.KILN_CALLS)) == golden["kiln_replies"]


def test_stamp_and_code_last_are_read_from_the_environment(kiln):
    assert sc.t6(*kiln, ATLAS_STAMP=ON, ATLAS_CODE_LAST="1").switches == frozenset({"stamp", "codelast"})
    assert sc.t6(*kiln, ATLAS_STAMP="off", ATLAS_CODE_LAST="").switches == frozenset()


def test_code_last_prints_a_members_last_write_after_its_first(kiln):
    before = text(sc.t6(*kiln, ATLAS_BYHAND=ON), "code", {"symbol": "kiln_start", "image": "img:app"})
    assert DRAFT_LAST not in before
    out = text(sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_CODE_LAST=ON), "code", {"symbol": "kiln_start", "image": "img:app"})
    rows = addresses(out)
    assert rows[rows.index(DRAFT_FIRST) + 1] == DRAFT_LAST
    assert row_of(out, DRAFT_LAST) == [f"{DRAFT_LAST} | #11 AshCfg.DraftSelect = 0 [last write to DraftSelect, after #0] | "
                                       "app/src/beacon.c:61 | deterministic | fresh"]
    assert "more: 5 rows, call again with offset=12" in out


def test_code_last_prints_a_register_fields_last_write_after_its_first(kiln):
    before = text(sc.t6(*kiln, ATLAS_BYHAND=ON), "code", {"symbol": "kiln_start", "image": "img:app"})
    assert ENABLE_LAST not in before
    out = text(sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_CODE_LAST=ON), "code", {"symbol": "kiln_start", "image": "img:app"})
    rows = addresses(out)
    assert rows[rows.index(ENABLE_FIRST) + 1] == ENABLE_LAST
    assert "#12 APBENR1 clear 2" in row_of(out, ENABLE_LAST)[0] and "[last write to TIM3EN, after #3]" in row_of(out, ENABLE_LAST)[0]


def test_code_last_leaves_a_write_whose_last_is_on_the_page_or_unchanged_alone(kiln):
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_CODE_LAST=ON)
    out = text(s, "code", {"symbol": "kiln_start", "image": "img:app"})
    rows = addresses(out)
    assert len(rows) == 14
    assert rows.count("assign:app:kiln_start>FlueCfg.Vents!1") == 1 and "assign:app:kiln_start>EmberCfg.Hold!1" not in rows
    second = sc.t6(*kiln, ATLAS_BYHAND=ON)
    for args in ({"symbol": "kiln_start", "image": "img:app", "offset": 12}, {"symbol": "beacon_start", "image": "img:app"}):
        assert text(s, "code", args) == text(second, "code", args)
    assert text(s, "about", {"thing": "kiln_start"}) == text(second, "about", {"thing": "kiln_start"})


def test_code_last_leaves_a_plain_variable_alone(tmp_path):
    status = [sc.kiln_statement("assign", "status", -1, {"target": "status", "value": 0}),
              sc.kiln_statement("assign", "status!1", 16, {"target": "status", "value": -5})]
    s = sc.t6(*sc.make(tmp_path, sc.kiln_facts() + status), ATLAS_BYHAND=ON, ATLAS_CODE_LAST=ON)
    rows = addresses(text(s, "code", {"symbol": "kiln_start", "image": "img:app"}))
    assert "assign:app:kiln_start>status" in rows and "assign:app:kiln_start>status!1" not in rows
    assert rows[rows.index(DRAFT_FIRST) + 1] == DRAFT_LAST


def test_code_last_takes_no_register_read_for_a_write(tmp_path):
    read = [sc.kiln_statement("regop", "RCC.APBENR1!2", 16, {**sc.KILN_ENABLE, "op": "read"})]
    s = sc.t6(*sc.make(tmp_path, sc.kiln_facts() + read), ATLAS_BYHAND=ON, ATLAS_CODE_LAST=ON)
    rows = addresses(text(s, "code", {"symbol": "kiln_start", "image": "img:app"}))
    assert rows[rows.index(ENABLE_FIRST) + 1] == ENABLE_LAST and "regop:app:kiln_start>RCC.APBENR1!2" not in rows


def test_code_last_says_what_a_guard_row_and_a_write_row_hold(kiln):
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_CODE_LAST=ON)
    code = next(d for d in s.definitions() if d["name"] == "code")
    assert code["description"].endswith(tools.CODE_ROWS)
    assert "A guard row is `#<order> if (<condition>) <then> <value>`" in code["description"]
    assert "A write row is `#<order> <register> <op> <value>`" in code["description"]
    assert [d for d in s.definitions() if d["name"] != "code"] == [d for d in tools.DEFINITIONS if d["name"] != "code"]
    assert s.instructions() == sc.t6(*kiln, ATLAS_BYHAND=ON).instructions()


def test_stamp_offers_label_and_its_instructions_say_the_label_is_its_reply(kiln):
    off = sc.t6(*kiln, ATLAS_BYHAND=ON)
    assert off.call("label", {"cites": [sc.KILN]}) == ("unknown tool 'label'", True)
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_STAMP=ON)
    assert s.definitions() == tools.DEFINITIONS + [tools.LABEL]
    assert s.instructions() == " ".join([tools.HOLDS, tools.STAMP_LABEL, tools.BY_HAND, tools.ENDS])
    assert "call `label` with every address it cites: the answer's label is that lookup's reply" in s.instructions()
    assert "the weakest prov is the answer's label" not in s.instructions()


def test_stamp_labels_cites_printed_in_two_lookups_with_the_weakest_stored_label(kiln):
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_STAMP=ON)
    text(s, "code", {"symbol": "kiln_start", "image": "img:app"})
    text(s, "fw", {"name": "BEACON_PERIOD_MS"})
    assert text(s, "label", {"cites": [sc.KILN, DRAFT_FIRST, "sym:app:CONFIG_BEACON_PERIOD_MS"]}).splitlines()[0] == "label: deterministic"
    out = text(s, "label", {"cites": [DRAFT_FIRST, SOOT]})
    assert out.splitlines() == ["label: llm-verified", f"{DRAFT_FIRST} | deterministic | row", f"{SOOT} | llm-verified | row"]


def test_stamp_names_a_cite_it_never_printed_and_answers_llm_unverified(kiln):
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_STAMP=ON)
    text(s, "code", {"symbol": "kiln_start", "image": "img:app"})
    out = text(s, "label", {"cites": [DRAFT_FIRST, DRAFT_LAST, "app/src/beacon.c:61"]})
    assert out.splitlines() == ["label: llm-unverified", f"not printed in this session: {DRAFT_LAST}, app/src/beacon.c:61",
                                f"{DRAFT_FIRST} | deterministic | row"]
    text(s, "code", {"symbol": "kiln_start", "image": "img:app", "offset": 12})
    assert text(s, "label", {"cites": [DRAFT_FIRST, DRAFT_LAST]}).splitlines()[0] == "label: deterministic"
    assert text(s, "label", {"cites": []}) == "label: llm-unverified\nno address was cited"


def test_stamp_counts_a_hop_printed_only_in_a_walk_under_the_walks_weakest_row(kiln):
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_STAMP=ON)
    out = text(s, "net", {"net": "SENSE_INT"})
    assert "part:hull:U4" not in addresses(out) and "> part:hull:U4 >" in out
    assert text(s, "label", {"cites": ["part:hull:U4"]}).splitlines() == ["label: proposed", "part:hull:U4 | proposed | walk hop"]
    assert "net:hull:SENSE_INT" in addresses(out) and "walk signal: net:hull:SENSE_INT >" in out
    assert text(s, "label", {"cites": "net:hull:SENSE_INT, pad:hull:U4:7"}).splitlines() == [
        "label: deterministic", "net:hull:SENSE_INT | deterministic | row", "pad:hull:U4:7 | deterministic | row"]
    assert text(s, "label", {"cites": ["net:hull:SENSE_INT", "part:hull:U4"]}).splitlines()[0] == "label: proposed"


def test_stamp_lets_a_later_row_replace_a_hop_and_keeps_the_weakest_row(kiln):
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_STAMP=ON)
    text(s, "net", {"net": "SENSE_INT"})
    text(s, "about", {"thing": "U4"})
    assert text(s, "label", {"cites": ["part:hull:U4"]}).splitlines()[1] == "part:hull:U4 | deterministic | row"
    text(s, "net", {"net": "SENSE_INT"})
    assert text(s, "label", {"cites": ["part:hull:U4"]}).splitlines()[1] == "part:hull:U4 | deterministic | row"


def test_stamp_starts_each_session_empty_and_leaves_replies_alone(kiln):
    s = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_STAMP=ON)
    plain = sc.t6(*kiln, ATLAS_BYHAND=ON)
    for name, args in sc.KILN_CALLS[:6]:
        assert text(s, name, args) == text(plain, name, args)
    assert text(s, "label", {"cites": [sc.KILN]}).splitlines()[0] == "label: deterministic"
    fresh = sc.t6(*kiln, ATLAS_BYHAND=ON, ATLAS_STAMP=ON)
    assert text(fresh, "label", {"cites": [sc.KILN]}).splitlines()[:2] == ["label: llm-unverified",
                                                                         f"not printed in this session: {sc.KILN}"]
