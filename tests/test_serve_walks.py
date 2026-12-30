"""The walks: named steps over the contract's predicates, printed under every hardware answer, in at most two calls a question."""
from __future__ import annotations

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.factstore import rules, vocab
from embarch_atlas.serve import walks
from test_serve_crossing import NETS, PAIRS, shifter

G0 = fx.G0
SCH = "hull-schematic-a"


def text(where, tool: str, args: dict) -> str:
    out, err = sc.t6(*where).call(tool, args)
    assert not err, out
    return out


def walk(out: str, name: str) -> str:
    return next((x for x in out.splitlines() if x.startswith(f"walk {name}: ")), "")


def rows(out: str) -> set[str]:
    return {x.split(" | ")[0] for x in out.splitlines() if " | " in x and not x.startswith(("-- ", "walk "))}


@pytest.fixture
def hull(tmp_path):
    return sc.make(tmp_path)


def rel(name: str, subject: str, predicate: str, obj: str, prov: str = "deterministic") -> dict:
    return fx.fact(f"rel:hull:{name}", {"subject": subject, "predicate": predicate, "object": obj}, [fx.page(SCH, 5)], prov=prov)


def supply(claims: list[dict]) -> list[dict]:
    """A regulator, U5, whose pins are named for no role, and a part, U8, with a pin named VDD on a net nothing says is a supply."""
    nets = [fx.fact(f"net:hull:{n}", {"name": n, "named": True, "role": "signal"}, [fx.page(SCH, 5)]) for n in ("REEF_IN", "REEF_OUT")]
    parts = [fx.fact(f"part:hull:{r}", {"ref": r, "fitted": True}, [fx.page(SCH, 5)]) for r in ("U5", "U8")]
    pads = [("U5", "1", "P1", "REEF_IN"), ("U5", "2", "P2", "REEF_OUT"), ("U5", "3", "P3", "LAMP_EN"), ("U8", "1", "VDD", "REEF_OUT")]
    return nets + parts + [fx.fact(f"pad:hull:{r}:{n}", {"part": f"part:hull:{r}", "number": n, "name": name, "net": f"net:hull:{net}"},
                                   [fx.page(SCH, 5)]) for r, n, name, net in pads] + claims


CLAIMS = [rel("feeds-u8", "net:hull:REEF_OUT", "powers", "part:hull:U8"), rel("reef-out", "part:hull:U5", "regulates", "net:hull:REEF_OUT"),
          rel("feeds-u5", "net:hull:REEF_IN", "powers", "part:hull:U5", "llm-verified"), rel("u5-on", "net:hull:LAMP_EN", "enables", "part:hull:U5")]


def test_every_step_of_every_walk_is_a_predicate_of_the_contract_or_its_inverse():
    known = set(vocab.predicates()) | set(vocab.inverses())
    for name, row in walks.table().items():
        assert set(row.get("steps", []) + row.get("path", [])) <= known and row["asks"].endswith("?"), name
    assert set(walks.table()) == set(walks.WALKS) and set(walks.SPELLED) | set(walks.SOURCES) <= known


def test_a_walk_takes_no_step_its_row_does_not_name(hull):
    s = sc.t6(*hull)
    with pytest.raises(ValueError, match="the irq walk has no step on-net"):
        walks.Walk(s.view()[1], "irq").linked("pad:hull:U4:7", "on-net")


@pytest.mark.parametrize("tool, args, line", [
    ("about", {"thing": "R7"}, "walk relations: part:hull:R7 | "),
    ("net", {"net": "*_EN"}, "walk signal: net:hull:LAMP_EN > part:hull:R7 > pin:stm32g071:PB4 > "),
    ("fw", {"name": "/leds/lamp_en"}, "walk signal: node:app:/leds/lamp_en > pin:stm32g071:PB3 > pad:hull:U1:55 > net:hull:SENSE_INT > "),
    ("code", {"symbol": "beacon_start"}, "walk relations: symb:app:beacon_start | "),
    ("search", {"text": "LPS22HB SCL"}, "walk applies: limit:lps22hb:scl-frequency > type:lps22hb > part:hull:U4 > "),
    ("findings", {"scope": "R7"}, "walk relations: part:hull:R7 | ")])
def test_each_lookup_prints_a_walk_under_a_hardware_fact(hull, tool, args, line):
    out = text(hull, tool, args)
    assert any(x.startswith(line) for x in out.splitlines()), out
    assert out.index(line) < out.index("\nend: ") < out.index("\n-- ")


def test_the_power_walk_follows_claims_from_a_part_to_the_pin_that_enables_its_supply(tmp_path):
    out = text(sc.make(tmp_path, supply(CLAIMS)), "about", {"thing": "U8", "via": "power"})
    path = walk(out, "power").split(" | ")[0]
    assert path == ("walk power: part:hull:U8 > net:hull:REEF_OUT > part:hull:U5 > net:hull:LAMP_EN > "
                    f"pin:{G0}:PB4 > net:hull:REEF_IN")
    assert {"powered-by", "regulated-by", "enabled-by"} <= set(walk(out, "power").split(" | by ")[1].split(" | ")[0].split(", "))
    assert "end: in part: power walk: no claim says what regulates or switches net:hull:REEF_IN" in out


def test_the_power_of_a_circuit_is_that_of_its_parts(tmp_path):
    circuit = fx.fact("grp:hull:reef", {"name": "Reef sensor", "members": ["part:hull:R7", "part:hull:U8"]}, [fx.page(SCH, 5)])
    lone = fx.fact("grp:hull:lone", {"name": "Pull-up", "members": ["part:hull:R7"]}, [fx.page(SCH, 5)])
    linked = rel("lone-u8", "grp:hull:lone", "contains", "part:hull:U8", "proposed")
    out = text(sc.make(tmp_path / "a", supply([*CLAIMS, circuit, lone])), "about", {"thing": "grp:hull:reef", "via": "power"})
    assert walk(out, "power").startswith("walk power: grp:hull:reef > part:hull:U8 > net:hull:REEF_OUT > part:hull:U5 > net:hull:LAMP_EN")
    assert "part:hull:R7" not in walk(out, "power") and " | by contains, " in walk(out, "power")
    out = text(sc.make(tmp_path / "b", supply([*CLAIMS, lone])), "about", {"thing": "grp:hull:lone", "via": "power"})
    assert "no part of grp:hull:lone has a datasheet or a claim that says what powers it" in out
    out = text(sc.make(tmp_path / "c", supply([*CLAIMS, lone, linked])), "about", {"thing": "grp:hull:lone", "via": "power"})
    assert "grp:hull:lone > part:hull:U8 > net:hull:REEF_OUT" in walk(out, "power") and "rel:hull:lone-u8" in rows(out)


def test_the_part_that_drives_a_net_that_powers_something_feeds_it(tmp_path):
    drives = rel("reef-out", "part:hull:U5", "drives", "net:hull:REEF_OUT")
    out = text(sc.make(tmp_path, supply([CLAIMS[0], drives, *CLAIMS[2:]])), "about", {"thing": "U8", "via": "power"})
    assert walk(out, "power").startswith("walk power: part:hull:U8 > net:hull:REEF_OUT > part:hull:U5 > net:hull:LAMP_EN")


def test_a_driven_net_that_powers_nothing_is_no_rail(tmp_path):
    drives = rel("reef-out", "part:hull:U5", "drives", "net:hull:REEF_OUT")
    out = text(sc.make(tmp_path, supply([drives])), "about", {"thing": "net:hull:REEF_OUT", "via": "power"})
    assert "stops: no claim says what regulates" in out or "no claim says what regulates or switches net:hull:REEF_OUT" in out


def test_a_pin_named_like_a_supply_is_no_claim(tmp_path):
    out = text(sc.make(tmp_path, supply([])), "about", {"thing": "U8", "via": "power"})
    assert "REEF_OUT" not in walk(out, "power") and "end: in part: power walk: no claim says what powers part:hull:U8" in out


def test_a_net_the_board_gives_a_supply_role_is_named_with_the_missing_claim(hull):
    out = text(hull, "about", {"thing": "U4"})
    assert walk(out, "power").startswith("walk power: part:hull:U4 > net:hull:3V3 | ")
    assert walk(out, "power").endswith(" | stops: no claim says what powers part:hull:U4") and "end: answered\n" in out


def test_a_walk_longer_than_its_line_says_how_many_hops_it_left_out(tmp_path):
    crowd = [f for n in range(12) for f in (
        fx.fact(f"part:hull:TP{n}", {"ref": f"TP{n}", "fitted": True}, [fx.page(SCH, 5)]),
        fx.fact(f"pad:hull:TP{n}:1", {"part": f"part:hull:TP{n}", "number": "1", "name": None, "net": "net:hull:N$4"}, [fx.page(SCH, 5)]))]
    assert " (+5) | by " in walk(text(sc.make(tmp_path, crowd), "net", {"net": "N$4"}), "signal")


def test_every_fact_the_state_holds_is_printed_by_about_its_address(hull):
    s = sc.t6(*hull)
    ix = s.view()[1]
    missed = [f["a"] for f in ix.state.facts if not s.call("about", {"thing": f["a"]})[0].startswith(f["a"] + " | ")]
    assert missed == [] and len(ix.state.facts) > 150


def test_every_finding_is_printed_by_findings_page_by_page(hull):
    s = sc.t6(*hull)
    held = {(g["rule"], g["state"], bool(g["subject"])) for g in s.view()[1].state.findings}
    seen, out = [], "more: "
    while "more: " in out:
        out = s.call("findings", {"offset": len(seen)})[0]
        page = [x for x in out.splitlines() if x.startswith("finding:")]
        assert page
        seen += page
    assert {tuple(x.split(" | ")[1].split(" ")[0].split("=")[::-1]) for x in seen} == {(rule, state) for rule, state, about in held if about}
    idle = sorted({rule for rule, _, about in held if not about} - {rule for rule, _, about in held if about})
    assert f'{len(idle)} of {len(rules.RULES)} checks had nothing to compare and say nothing either way: findings("not-run") tells what each lacks' in out
    lacks = "".join(s.call("findings", {"scope": "not-run", "offset": n})[0] for n in range(0, 2 * len(rules.RULES), 12))
    assert all(f"not-run={rule} why=nothing to judge: it needs " in lacks for rule in idle)


def test_a_call_the_build_never_makes_is_absent_with_its_search(hull):
    assert "absent: call k_msleep searched in full for img:app, none" in text(hull, "code", {"symbol": "k_msleep"})
    assert "end: not covered" in text(hull, "code", {"symbol": "k_msleep", "image": "img:loader"})


# Each question, the calls that answer it, and what they must print: rows, or a piece of the text. bw- are the fixture's own.
QUESTIONS = [
    ("bw-01", [("about", {"thing": "LAMP_EN"}), ("about", {"thing": "/leds/lamp_en", "via": "signal", "image": "img:app"})],
     {"pad:hull:U1:56", "prop:app:/leds/lamp_en#gpios", "use:app:pin:PB3#active-level"}, [f"pin=pin:{G0}:PB4", f"refs=pin:{G0}:PB3"]),
    ("bw-02", [("about", {"thing": "PA5", "image": "img:loader"}), ("search", {"text": "beacon lamp|scl clock"})],
     {"use:loader:pin:PA5#pull", "limit:lps22hb:scl-frequency", "feat:beacon"}, ["computed at run time", "400000 Hz", "grp:hull:lamp-drive"]),
    ("bw-04", [("about", {"thing": "U4"}), ("code", {"symbol": "k_msleep"})],
     {"part:hull:U4", "pad:hull:U4:6"}, ["pad 6 (RES) net=none", "absent: call k_msleep searched in full for img:app, none"]),
    ("Does the sensor bus run within the pressure sensor's SCL limit?",
     [("search", {"text": "LPS22HB SCL"}), ("about", {"thing": f"periph:{G0}:I2C1", "image": "img:app"})],
     {"limit:lps22hb:scl-frequency", "use:app:periph:I2C1#speed"}, ["400000 Hz", "1000000 Hz", f"> periph:{G0}:I2C1 | by documents"]),
    ("Which pin of the mast's MCU does the hull's wake line reach, and with which pull?", [("net", {"net": "MAST_WAKE", "board": "hull"})],
     {"mate:hull:J3:4", "use:radio:pin:P0.14#pull"}, ["pull=down"]),
    ("Which clock runs TIM3, and which bit gates it?", [("fw", {"name": "TIM3", "image": "img:app"})],
     {"use:app:periph:TIM3#clock", f"gate:{G0}:TIM3"}, [f"clk:{G0}:HSI16", "TIM3EN"]),
]


@pytest.mark.parametrize("question, calls, printed, said", QUESTIONS, ids=[q[0][:24] for q in QUESTIONS])
def test_a_covered_multi_hop_question_takes_at_most_two_calls(hull, question, calls, printed, said):
    assert len(calls) <= 2
    out = [text(hull, *c) for c in calls]
    assert printed <= set().union(*map(rows, out)), printed - set().union(*map(rows, out))
    assert [x for x in said if not any(x in o for o in out)] == []


def test_a_level_shifter_is_crossed_to_the_mcu_in_one_call(tmp_path):
    nets = {**NETS, "1": "SENSE_INT"}
    crossed = text(sc.make(tmp_path, [f for f in shifter(PAIRS, nets=nets) if f["a"] != "net:hull:SENSE_INT"]), "net", {"net": "REED_HV"})
    assert f"pin:{G0}:PB3" in walk(crossed, "signal") and "cross signal: " in crossed


def test_the_fixtures_question_the_store_does_not_hold_ends_not_covered(hull):
    assert {q["id"] for q in fx.QUESTIONS} == {"bw-03"} | {q[0] for q in QUESTIONS if q[0].startswith("bw-")}
    assert "end: not covered: nothing in every plane matches 'WDT_RELOAD' (logged)" in text(hull, "search", {"text": "WDT_RELOAD"})
