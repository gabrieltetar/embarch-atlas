from __future__ import annotations

import json
from pathlib import Path

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.serve import server, tools

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "serve" / "t6-calls.json"
SCH, MAST = "hull-schematic-a", "mast-schematic-a"
ON = "on"


def tide_facts() -> list[dict]:
    return [
        fx.fact("part:hull:U6", {"ref": "U6", "mpn": "KELPSV-1", "text": "tide supervisor", "fitted": True}, [fx.page(SCH, 6)]),
        fx.fact("part:mast:U6", {"ref": "U6", "mpn": "KELPLD-2", "text": "tide regulator", "fitted": True}, [fx.page(MAST, 3)]),
        fx.fact("net:hull:TIDE_RDY", {"name": "TIDE_RDY", "named": True, "role": "signal"}, [fx.page(SCH, 6)]),
        fx.fact("net:hull:N$9", {"name": "N$9", "named": False, "role": "signal"}, [fx.page(SCH, 6)]),
        fx.fact("pad:hull:U6:3", {"part": "part:hull:U6", "number": "3", "name": "RDY", "net": "net:hull:TIDE_RDY"}, [fx.page(SCH, 6)]),
        fx.fact("pad:hull:U6:4", {"part": "part:hull:U6", "number": "4", "name": "NC", "net": "net:hull:N$9"}, [fx.page(SCH, 6)]),
        fx.fact("pad:mast:U6:1", {"part": "part:mast:U6", "number": "1", "name": "OUT", "net": "net:mast:BEACON_LED"}, [fx.page(MAST, 3)]),
        fx.fact("note:hull:tide-rdy-port", {"text": "TIDE_RDY leaves sheet 6 on a port marked no-connect", "about": ["net:hull:TIDE_RDY"]},
                [fx.page(SCH, 6)], prov="llm-verified"),
    ]


@pytest.fixture
def tide(tmp_path):
    return sc.make(tmp_path, tide_facts())


def text(s: server.Server, name: str, args: dict) -> str:
    out, err = s.call(name, args)
    assert not err
    return out


def footer(out: str) -> str:
    return out.splitlines()[-1]


def rows_of(out: str) -> list[str]:
    return [line for line in out.splitlines() if " | " in line and not line.startswith("-- ")]


def test_every_switch_off_renders_round_one_t6_byte_for_byte(tmp_path):
    golden = json.loads(GOLDEN.read_text())
    assert [[n, a] for n, a in sc.CALLS] == golden["calls"]
    repo, stores = sc.make(tmp_path)
    assert sc.before_stops(sc.render(sc.t6(repo, stores))) == golden["replies"]


def test_switches_are_read_from_the_environment_and_default_off(tmp_path):
    repo, stores = sc.make(tmp_path)
    assert sc.t6(repo, stores).switches == frozenset()
    on = sc.t6(repo, stores, ATLAS_CLAIM=ON, ATLAS_AMBIG="1", ATLAS_ABSENT="yes", ATLAS_BYHAND="true", ATLAS_STAMP="On", ATLAS_CODE_LAST="YES")
    assert on.switches == frozenset(tools.SWITCHES)
    assert sc.t6(repo, stores, ATLAS_CLAIM="off", ATLAS_AMBIG="").switches == frozenset()


def test_claim_counts_the_rows_labels_and_names_no_label(tide):
    off = footer(text(sc.t6(*tide), "fw", {"name": "BEACON_PERIOD_MS"}))
    assert off.startswith("-- weakest: deterministic")
    on = footer(text(sc.t6(*tide, ATLAS_CLAIM=ON), "fw", {"name": "BEACON_PERIOD_MS"}))
    assert on.startswith("-- rows: deterministic ×1 | stale: ")
    assert "weakest" not in on and "walk:" not in on


def test_claim_counts_every_label_on_the_page_strongest_first(tide):
    out = text(sc.t6(*tide, ATLAS_CLAIM=ON), "about", {"thing": "TIDE_RDY"})
    assert footer(out).startswith("-- rows: deterministic ×2 | walk: deterministic (every hop a row) | ")
    found = text(sc.t6(*tide, ATLAS_CLAIM=ON), "search", {"text": "tide"})
    assert footer(found).startswith("-- rows: deterministic ×4, llm-verified ×1 | stale: ")
    mixed = text(sc.t6(*tide, ATLAS_CLAIM=ON), "pin", {"pin": "PA5"})
    assert footer(mixed).startswith("-- rows: engineer-confirmed ×3, deterministic ×5, proposed ×2, gap ×1 | "
                                    "walk: proposed (every hop a row) | ")


def test_claim_gives_a_walk_its_weakest_label(tide):
    s = sc.t6(*tide, ATLAS_CLAIM=ON)
    out = text(s, "net", {"net": "SENSE_INT"})
    assert "| walk: proposed (every hop a row) |" in footer(out)
    assert footer(text(sc.t6(*tide), "net", {"net": "SENSE_INT"})).startswith("-- weakest: proposed | ")


def test_claim_instructions_state_the_per_claim_rule(tide):
    s = sc.t6(*tide, ATLAS_CLAIM=ON)
    init = server.handle(s, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]["instructions"]
    assert "the weakest prov is the answer's label" not in init
    assert "only when every claim in it is a printed row or a printed walk" in init
    assert "a join across calls, a value read from a file and what a part type is known to do are llm-unverified" in init
    assert s.definitions() == tools.DEFINITIONS


def test_ambig_lists_one_row_a_candidate_and_no_pads(tide):
    before = text(sc.t6(*tide), "about", {"thing": "U6"})
    assert rows_of(before)[0].startswith("part:hull:U6") and "pad:hull:U6:3" in before
    out = text(sc.t6(*tide, ATLAS_AMBIG=ON), "about", {"thing": "U6"})
    rows = rows_of(out)
    assert [r.split(" | ")[0] for r in rows] == ["part:hull:U6", "part:mast:U6"]
    assert "mpn=KELPSV-1" in rows[0] and "hull-schematic-a p6" in rows[0] and "mpn=KELPLD-2" in rows[1]
    assert "pad:" not in out
    assert "end: in part: ambiguous: 2 parts are named U6, on boards hull, mast; call again with board (logged)" in out
    assert "next:" not in footer(out)


def test_ambig_about_takes_board(tide):
    s = sc.t6(*tide, ATLAS_AMBIG=ON)
    about = next(d for d in s.definitions() if d["name"] == "about")
    assert "board" in about["inputSchema"]["properties"] and about["inputSchema"]["required"] == ["thing"]
    assert not any("board" in d["inputSchema"]["properties"] for d in sc.t6(*tide).definitions() if d["name"] == "about")
    out = text(s, "about", {"thing": "U6", "board": "mast"})
    assert rows_of(out)[0].startswith("part:mast:U6") and "pad:mast:U6:1" in out and "ambiguous" not in out
    walked = text(s, "about", {"thing": "U6", "board": "hull", "via": "signal"})
    assert "walk signal: pad:hull:U6:3" in walked
    missing = text(s, "about", {"thing": "U6", "board": "keel"})
    assert "end: not covered: no fact on board keel is named 'U6'" in missing


def test_ambig_leaves_a_name_one_entity_holds_alone(tide):
    for args in ({"thing": "R7"}, {"thing": "TIDE_RDY"}, {"thing": "PB3", "image": "img:app"}):
        assert text(sc.t6(*tide, ATLAS_AMBIG=ON), "about", args) == text(sc.t6(*tide), "about", args)


def test_absent_says_no_mcu_pin_and_answers_none(tide):
    before = text(sc.t6(*tide), "net", {"net": "TIDE_RDY"})
    assert "end: answered\n" in before and "absent:" not in before
    out = text(sc.t6(*tide, ATLAS_ABSENT=ON), "net", {"net": "TIDE_RDY"})
    assert "absent: MCU pin on net:hull:TIDE_RDY, searched in full" in out
    assert "no-connect: note:hull:tide-rdy-port TIDE_RDY leaves sheet 6 on a port marked no-connect" in out
    assert "end: answered: none\n" in out


def test_absent_names_a_pin_marked_no_connect(tide):
    out = text(sc.t6(*tide, ATLAS_ABSENT=ON), "net", {"net": "U6-4"})
    assert "absent: MCU pin on net:hull:N$9, searched in full" in out
    assert "no-connect: pad:hull:U6:4 (pin named NC)" in out and "end: answered: none" in out


def test_absent_leaves_a_walk_that_reaches_an_mcu_pin_alone(tide):
    for name, args in (("net", {"net": "LAMP_EN", "board": "hull"}), ("about", {"thing": "MAST_WAKE"}), ("pin", {"pin": "PB3"}),
                       ("net", {"net": "U4-6"})):
        assert text(sc.t6(*tide, ATLAS_ABSENT=ON), name, args) == text(sc.t6(*tide), name, args)


def test_absent_does_not_claim_a_full_search_on_a_board_whose_pads_are_not_complete(tmp_path):
    more = [fx.fact("net:mast:KEEL_ALARM", {"name": "KEEL_ALARM", "named": True, "role": "signal"}, [fx.page(MAST, 3)]),
            fx.fact("part:mast:U6", {"ref": "U6", "text": "tide regulator", "fitted": True}, [fx.page(MAST, 3)]),
            fx.fact("pad:mast:U6:2", {"part": "part:mast:U6", "number": "2", "name": "ALM", "net": "net:mast:KEEL_ALARM"}, [fx.page(MAST, 3)])]
    out = text(sc.t6(*sc.make(tmp_path, more), ATLAS_ABSENT=ON), "net", {"net": "KEEL_ALARM"})
    assert "searched in full" not in out
    assert "end: in part: no MCU pin found on net:mast:KEEL_ALARM; the pads of board:mast are not marked complete" in out


def test_byhand_adds_one_sentence_to_the_instructions_and_nothing_else(tide):
    s = sc.t6(*tide, ATLAS_BYHAND=ON)
    assert " ".join([tools.HOLDS, tools.ROW_LABEL, tools.ENDS]) == tools.INSTRUCTIONS
    assert s.instructions() == " ".join([tools.HOLDS, tools.ROW_LABEL, tools.BY_HAND, tools.ENDS])
    assert "A fact read with Bash, Grep or Read is llm-unverified unless a row states it; cite the row." in s.instructions()
    assert s.definitions() == tools.DEFINITIONS
    for name, args in sc.CALLS[:12]:
        assert text(s, name, args) == text(sc.t6(*tide), name, args)


def test_labels4_carries_all_four(tide):
    s = sc.t6(*tide, ATLAS_CLAIM=ON, ATLAS_AMBIG=ON, ATLAS_ABSENT=ON, ATLAS_BYHAND=ON)
    assert s.instructions() == " ".join([tools.HOLDS, tools.CLAIM_LABEL, tools.BY_HAND, tools.ENDS])
    assert "board" in next(d for d in s.definitions() if d["name"] == "about")["inputSchema"]["properties"]
    out = text(s, "about", {"thing": "TIDE_RDY"})
    assert "absent: MCU pin on net:hull:TIDE_RDY, searched in full" in out and "end: answered: none" in out
    assert footer(out).startswith("-- rows: deterministic ×2 | walk: deterministic (every hop a row) | ")
    assert "in part: ambiguous" in text(s, "about", {"thing": "U6"})
