from __future__ import annotations

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.factstore import formats

SCH, DS = "hull-schematic-a", "lps22hb-datasheet"
RUNG = "type:rungshift"
CHANNELS = (("A1", "B1"), ("A2", "B2"))
# Row by row the package puts A1 beside B2: pairing by number order, or side by side, gives the wrong channel.
PINS = {"1": "A1", "2": "A2", "3": "GND", "4": "OE", "5": "B1", "6": "B2", "7": "VCCA", "8": "VCCB"}
NETS = {"1": "REED_LV", "2": "GONG_LV", "3": "GND", "4": "RUNG_OE", "5": "REED_HV", "6": "GONG_HV", "7": "LOFT_LV", "8": "LOFT_HV"}


def net(name: str, role: str = "signal") -> dict:
    return fx.fact(f"net:hull:{name}", {"name": name, "named": True, "role": role}, [fx.page(SCH, 6)])


def part(ref: str, ty: str | None = RUNG, fitted: bool = True, prov: str = "deterministic") -> dict:
    return fx.fact(f"part:hull:{ref}", {"ref": ref, "mpn": "RUNGSHIFT-2", "fitted": fitted, **({"type": ty} if ty else {})}, [fx.page(SCH, 6)],
                   prov=prov)


def pads(ref: str, nets: dict, names: dict = PINS) -> list[dict]:
    return [fx.fact(f"pad:hull:{ref}:{n}", {"part": f"part:hull:{ref}", "number": n, "name": names.get(n), "net": f"net:hull:{x}" if x else None},
                    [fx.page(SCH, 6)]) for n, x in nets.items()]


def rung() -> dict:
    return fx.fact(RUNG, {"name": "RUNGSHIFT", "mpn": ["RUNGSHIFT-2"]}, [fx.page(DS, 1)])


def pair(a: str, b: str, when: str | None = None, prov: str = "llm-verified", name: str | None = None) -> dict:
    return fx.fact(f"tpass:rungshift:{name or f'{a}.{b}'}", {"of": RUNG, "from": a, "to": b, **({"when": when} if when else {})},
                   [fx.page(DS, 3)], prov=prov)


def tpin(name: str, *numbers: str, key: str | None = None) -> dict:
    return fx.fact(f"tpin:rungshift:{key or name}", {"of": RUNG, "name": name, "numbers": list(numbers), "function": name}, [fx.page(DS, 2)],
                   prov="llm-verified")


def shifter(recs: list[dict], names: dict = PINS, nets: dict = NETS, **of_part) -> list[dict]:
    roles = {"GND": "ground"}
    made = [net(x, roles.get(x, "signal")) for x in dict.fromkeys(nets.values()) if x and x != "GND"]
    return [rung(), part("U7", **of_part), *made, *pads("U7", nets, names), *recs]


PAIRS = [pair(a, b) for a, b in CHANNELS]


@pytest.fixture
def ask(tmp_path):
    def run(facts: list[dict], name: str, tool: str = "net", arg: str = "net", **switches) -> str:
        out, err = sc.t6(*sc.make(tmp_path, facts), **switches).call(tool, {arg: name})
        assert not err, out
        return out
    return run


def marked(out: str, word: str) -> list[str]:
    return [x for x in out.splitlines() if x.startswith(f"{word} signal: ")]


def bare(out: str) -> list[str]:
    return [x for x in out.splitlines() if x.startswith("not crossed")]


def walked(out: str) -> str:
    return next(x for x in out.splitlines() if x.startswith("walk signal: "))


@pytest.mark.parametrize("start, near, far, other", [
    ("REED_LV", "pad:hull:U7:1 (A1)", "pad:hull:U7:5 (B1) at net:hull:REED_HV", "GONG"),
    ("REED_HV", "pad:hull:U7:5 (B1)", "pad:hull:U7:1 (A1) at net:hull:REED_LV", "GONG"),
    ("GONG_LV", "pad:hull:U7:2 (A2)", "pad:hull:U7:6 (B2) at net:hull:GONG_HV", "REED"),
    ("GONG_HV", "pad:hull:U7:6 (B2)", "pad:hull:U7:2 (A2) at net:hull:GONG_LV", "REED")])
def test_a_two_channel_shifter_is_crossed_on_its_own_channel_from_both_sides(ask, start, near, far, other):
    out = ask(shifter(PAIRS), start)
    rec = "tpass:rungshift:" + ("A1.B1" if start.startswith("REED") else "A2.B2")
    assert marked(out, "cross") == [f"cross signal: net:hull:{start} at {near} -> through part:hull:U7 -> {far}, two nets | {rec} | "
                                    f"{DS} p3 | llm-verified"]
    assert marked(out, "stop") == [] and "end: answered\n" in out and "weakest: llm-verified" in out
    assert other not in out and f"net:hull:{start} | " in out and f"{rec} | pin " in out


def test_an_mcu_pin_is_followed_through_the_part_and_a_far_pin_is_found(ask):
    nets = {**NETS, "1": "SENSE_INT"}
    out = ask([f for f in shifter(PAIRS, nets=nets) if f["a"] != "net:hull:SENSE_INT"], "REED_HV")
    assert "at net:hull:SENSE_INT, two nets" in marked(out, "cross")[0] and "pin:stm32g071:PB3" in walked(out)


def test_a_pad_no_record_names_is_a_stated_stop(ask):
    out = ask(shifter(PAIRS), "RUNG_OE")
    assert marked(out, "cross") == [] and "end: answered\n" in out
    assert marked(out, "stop") == [] and bare(out) == ["not crossed, no pairing record: U7"]


@pytest.mark.parametrize("start", ["REED_LV", "REED_HV"])
def test_a_condition_on_a_pair_with_no_other_partner_is_printed_and_crossed(ask, start):
    out = ask(shifter([pair(a, b, when="OE = high") for a, b in CHANNELS]), start)
    assert len(marked(out, "cross")) == 1 and ", two nets, when OE = high | tpass:rungshift:A1.B1 | " in marked(out, "cross")[0]
    assert " | when OE = high | by " in walked(out) and marked(out, "stop") == [] and "end: answered\n" in out


SWITCH = [pair("A1", "B1", when="S = L"), pair("A1", "B2", when="S = H")]


@pytest.mark.parametrize("start, said", [
    ("REED_LV", ["pad 1 (A1): which pin it pairs with depends on a condition: pin B1 when S = L", "pin B2 when S = H"]),
    ("REED_HV", ["pad 5 (B1): which pin it pairs with depends on a condition: pin A1 when S = L"])])
def test_a_switch_stops_from_either_side_and_names_the_condition(ask, start, said):
    out = ask(shifter(SWITCH), start)
    assert marked(out, "cross") == [] and len(marked(out, "stop")) == len(said) and "when" not in walked(out)
    assert all(x in s for x, s in zip(said, marked(out, "stop"))) and "end: in part: signal walk: stops at part:hull:U7" in out


def test_a_switch_position_this_package_lacks_still_counts_as_a_partner(ask):
    out = ask(shifter([SWITCH[0], pair("A1", "B9", when="S = H")]), "REED_LV")
    assert marked(out, "cross") == [] and "depends on a condition: pin B1 when S = L" in marked(out, "stop")[0]


def test_two_records_of_one_pair_are_one_crossing_with_the_condition_and_the_weaker_label(ask):
    out = ask(shifter([pair("A1", "B1"), pair("B1", "A1", when="OE = high", name="again", prov="proposed")]), "REED_LV")
    got = marked(out, "cross")
    assert len(got) == 1 and "when OE = high | tpass:rungshift:again" in got[0] and got[0].endswith("| proposed")


@pytest.mark.parametrize("start", ["REED_LV", "REED_HV", "RUNG_OE"])
def test_duplicate_pin_names_stop_on_either_side(ask, start):
    out = ask(shifter(PAIRS, names={**PINS, "4": "B1"}), start)
    assert marked(out, "cross") == [] and "pin B1 is ambiguous: pads 4, 5 all match it" in marked(out, "stop")[0]
    assert "end: in part: " in out


def test_a_pin_record_tells_two_pads_of_one_name_apart_by_number(ask):
    out = ask(shifter([*PAIRS, tpin("B1", "5")], names={**PINS, "4": "B1"}), "REED_LV")
    assert "pad:hull:U7:5 (B1) at net:hull:REED_HV" in marked(out, "cross")[0]


def test_a_record_for_another_package_stops(ask):
    moved = [tpin("A1", "3"), tpin("B1", "5")]
    out = ask(shifter([*PAIRS, *moved]), "REED_LV")
    assert marked(out, "cross") == [] and "pin A1 is number 3 in the datasheet and pad 1 on the board: another package" in marked(out, "stop")[0]


def test_a_record_that_gives_numbers_is_checked_against_the_names(ask):
    numbered = pair("1", "5")
    right = ask(shifter([numbered, tpin("A1", "1"), tpin("B1", "5")]), "REED_LV")
    assert "REED_HV, two nets" in marked(right, "cross")[0]


@pytest.mark.parametrize("tpins, why", [
    ([("OE", "1"), ("B1", "5")], "pin 1 (OE) is number 1 in the datasheet and pad 4 on the board: another package"),
    ([("FLUE", "1"), ("B1", "5")], "pin 1 (FLUE) is pad 1 by its number in the datasheet, and the board names that pad A1: another package"),
    ([("A1", "1"), ("VCCA", "1"), ("B1", "5")], "pin 1 has more than one name in the datasheet's pin records"),
    ([], "pin 1 is a number alone in the record and no pin record names it")])
def test_a_record_that_gives_numbers_of_another_package_stops(ask, tpins, why):
    out = ask(shifter([pair("1", "5"), *[tpin(*t) for t in tpins]]), "REED_LV")
    assert marked(out, "cross") == [] and why in marked(out, "stop")[0]


def test_pads_without_names_match_by_number_until_a_name_shows_another_numbering(ask):
    facts = shifter([pair("1", "5")], names={})
    assert "pad:hull:U7:5 at net:hull:REED_HV" in marked(ask(facts, "REED_LV"), "cross")[0]


def test_unnamed_pads_of_a_part_whose_named_pad_is_numbered_otherwise_stop(ask):
    out = ask(shifter([*PAIRS, tpin("A1", "1"), tpin("B1", "5"), tpin("VCCB", "3")], names={"3": "GND"}), "REED_LV")
    assert marked(out, "cross") == [] and "matched by number alone, and pad 3 is named GND" in marked(out, "stop")[0]


@pytest.mark.parametrize("tpins", [[tpin("A1", "1"), tpin("GND", "A1")], [tpin("GND", "A1")]])
def test_a_token_that_is_one_pins_name_and_anothers_number_stops(ask, tpins):
    out = ask(shifter([*PAIRS, *tpins]), "REED_LV")
    assert marked(out, "cross") == [] and "it is one pin's name and another pin's number" in marked(out, "stop")[0]


@pytest.mark.parametrize("ty", [RUNG, None])
def test_a_part_with_no_record_is_a_stated_gap(ask, ty):
    out = ask(shifter([], ty=ty), "REED_LV")
    assert bare(out) == ["not crossed, no pairing record: U7"] and marked(out, "stop") == marked(out, "cross") == []
    assert "REED_HV" not in out and "end: answered\n" in out


def test_the_parts_a_net_ends_at_take_one_short_line_and_a_blocked_pair_keeps_its_reason(ask):
    ends = [f for n in range(20, 25) for f in (part(f"U{n}", None), *pads(f"U{n}", {"1": "REED_LV", "2": None, "3": None}, {}))]
    out = ask([*shifter(SWITCH), *ends], "REED_LV")
    assert bare(out) == ["not crossed, no pairing record: U20, U21, U22 (+2)"]
    assert len(marked(out, "stop")) == 2 and all("part:hull:U7" in x for x in marked(out, "stop"))


@pytest.mark.parametrize("ref", ["J9", "CN2", "TP4", "P3"])
def test_a_connector_or_test_point_with_no_record_is_not_named(ask, ref):
    out = ask([net("REED_LV"), part(ref, None), *pads(ref, {"1": "REED_LV", "2": None, "3": None}, {})], "REED_LV")
    assert bare(out) == marked(out, "stop") == []


def test_a_part_not_fitted_is_not_crossed(ask):
    out = ask(shifter(PAIRS, fitted=False), "REED_LV")
    assert marked(out, "cross") == [] and "the part is not fitted" in marked(out, "stop")[0]


def test_a_proposed_pair_drops_the_walks_label(ask):
    out = ask(shifter([pair("A1", "B1", prov="proposed")]), "REED_LV")
    assert marked(out, "cross")[0].endswith("| proposed") and "-- weakest: proposed |" in out


def test_the_label_drops_when_the_pairs_row_is_on_a_later_page(ask):
    crowd = [f for n in range(20) for f in (part(f"TP{n}", None), *pads(f"TP{n}", {"1": "REED_LV"}, {}))]
    out = ask([*shifter([pair("A1", "B1", prov="proposed")]), *crowd], "REED_LV")
    assert "more: " in out and "tpass:rungshift:A1.B1 | pin" not in out
    assert "-- weakest: proposed | " in out


def test_a_part_joined_to_its_type_by_a_guess_drops_the_label(ask):
    assert marked(ask(shifter(PAIRS, prov="proposed"), "REED_LV"), "cross")[0].endswith("| proposed")


def chain(last: str) -> list[dict]:
    again = {**NETS, "1": "REED_HV", "2": "GONG_FAR", "5": last, "6": "GONG_END"}
    held = set(NETS.values())
    return [*shifter(PAIRS), part("U8"), *[net(x) for x in ("GONG_FAR", "GONG_END", last) if x not in held], *pads("U8", again)]


def test_a_chain_of_two_parts_is_crossed_twice_and_each_crossing_is_shown(ask):
    out = ask(chain("REED_END"), "REED_LV")
    got = marked(out, "cross")
    assert len(got) == 2 and "through part:hull:U7" in got[0] and "through part:hull:U8" in got[1] and "net:hull:REED_END" in got[1]


def test_a_loop_of_two_parts_ends(ask):
    got = marked(ask(chain("REED_LV"), "REED_LV"), "cross")
    assert len(got) == 2 and len(set(got)) == 2


def test_a_supply_net_and_a_net_over_the_limit_are_not_crossed_into_or_from(ask):
    tied = shifter(PAIRS, nets={**NETS, "5": "GND"})
    out = ask(tied, "REED_LV")
    assert marked(out, "cross") == [] and "net:hull:GND is a supply net, not followed" in marked(out, "stop")[0] and "end: answered\n" in out


def test_a_crowded_net_is_not_followed(ask):
    crowd = [f for n in range(40) for f in (part(f"TP{n}", None), *pads(f"TP{n}", {"1": "REED_HV"}, {}))]
    out = ask([*shifter(PAIRS), *crowd], "REED_LV")
    assert marked(out, "cross") == [] and "net:hull:REED_HV has 41 pads, over the 32 a crossing follows" in marked(out, "stop")[0]


def test_a_two_pin_part_behaves_as_before_even_with_a_record(ask):
    facts = [rung(), part("R6"), net("REED_LV"), net("REED_HV"), *pads("R6", {"1": "REED_LV", "2": "REED_HV"}, {}), pair("1", "2")]
    out = ask(facts, "REED_LV")
    assert marked(out, "cross") == marked(out, "stop") == [] and "REED_HV" not in out


def test_the_record_holds_the_addresses_and_the_page_a_crossing_prints(tmp_path):
    repo, stores = sc.make(tmp_path, shifter([pair("A1", "B1", prov="proposed")]))
    out, _ = sc.t6(repo, stores).call("net", {"net": "REED_LV"})
    [rid] = sc.RECORD.findall(out)
    [row] = formats.rows(stores.parent, "printed", id=rid)
    held = {x["a"]: x for x in row["printed"]}
    assert held["tpass:rungshift:A1.B1"]["prov"] == "proposed" and held["tpass:rungshift:A1.B1"]["cites"][0]["page"] == 3
    assert {"net:hull:REED_HV", "part:hull:U7", "pad:hull:U7:5"} <= set(held)


def test_a_types_documents_list_its_pairs(tmp_path):
    out, _ = sc.t6(*sc.make(tmp_path, shifter([pair("A1", "B1", when="OE is high")]))).call("about", {"thing": RUNG})
    assert "1 tpass" in out and "tpass:rungshift:A1.B1 | pin A1 through to pin B1 when OE is high | " in out


def test_the_record_says_where_a_reply_stopped_for_want_of_a_pair_and_the_label_reads_it(tmp_path):
    from embarch_atlas import label as lb
    s = sc.t6(*sc.make(tmp_path, shifter([])))
    replies = [s.call("net", {"net": n})[0] for n in ("REED_LV", "REED_HV")]
    records = [lb.read_record(s.stores_dir.parent, lb.record_id(r)) for r in replies]
    assert [(u["part"], u["side"][0]) for r in records for u in r["uncrossed"]] == [
        ("part:hull:U7", "net:hull:REED_LV"), ("part:hull:U7", "net:hull:REED_HV")]
    got = lb.label("net:hull:REED_LV goes on as net:hull:REED_HV", records)
    assert got.label == "proposed" and "no path through part:hull:U7" in got.notes[0]
    crossed = sc.t6(*sc.make(tmp_path / "paired", shifter(PAIRS)))
    reply = crossed.call("net", {"net": "REED_LV"})[0]
    assert "uncrossed" not in lb.read_record(crossed.stores_dir.parent, lb.record_id(reply))


def test_a_side_reaches_through_one_series_part_and_never_onto_a_supply(tmp_path):
    from embarch_atlas import label as lb
    series = [net("REED_IN"), net("BILGE", "supply"), part("R3"), part("R4"), *pads("R3", {"1": "REED_IN", "2": "REED_LV"}, {}),
              *pads("R4", {"1": "BILGE", "2": "REED_LV"}, {})]
    s = sc.t6(*sc.make(tmp_path, shifter([]) + series))
    records = [lb.read_record(s.stores_dir.parent, lb.record_id(s.call("net", {"net": n})[0])) for n in ("REED_LV", "REED_HV", "REED_IN")]
    side = records[0]["uncrossed"][0]["side"]
    assert side == ["net:hull:REED_LV", "net:hull:REED_IN", "pad:hull:R3:1", "pad:hull:R3:2", "pad:hull:R4:2", "pad:hull:U7:1"]
    assert lb.label("pad:hull:R3:1 net:hull:REED_HV", records).label == "proposed"
    assert lb.label("net:hull:REED_IN net:hull:REED_LV", records).label == "deterministic"


def by_name(out: str) -> list[str]:
    return [x for x in out.splitlines() if x.startswith("by pin names alone")]


# The pads of one side alternate with the other's in name, so the pad beside A3 is B2 and the pad across is B3.
WEAVE = {"1": "A1", "2": "B2", "3": "A3", "4": "OE", "5": "GND", "6": "B1", "7": "A2", "8": "B3"}
WOVEN = {"1": "REED_LV", "2": "GONG_HV", "3": "BELL_LV", "4": "RUNG_OE", "5": "GND", "6": "REED_HV", "7": "GONG_LV", "8": "BELL_HV"}


@pytest.mark.parametrize("start, said", [("BELL_LV", "U7 pad 3 (A3) is numbered as pad 8 (B3)"), ("GONG_HV", "U7 pad 2 (B2) is numbered as pad 7 (A2)")])
def test_a_stop_names_the_pad_of_the_same_channel_number_and_crosses_nothing(ask, start, said):
    out = ask(shifter([], names=WEAVE, nets=WOVEN), start)
    assert by_name(out) == [f"by pin names alone, no record: {said}"] and bare(out) == ["not crossed, no pairing record: U7"]
    assert marked(out, "cross") == []


@pytest.mark.parametrize("names, start", [
    ({"1": "1A", "2": "1B", "3": "1Y", "4": "2A", "5": "2B", "6": "2Y"}, "REED_LV"),        # a gate: three series
    ({"1": "A1", "2": "A2", "3": "B1", "4": "B3", "5": "GND"}, "REED_LV"),        # other numbers on the other side
    ({"1": "A1", "2": "B1", "3": "GND", "4": "OE"}, "REED_LV"),        # one number is no series
    ({"1": "A1", "2": "A2", "3": "B1", "4": "B2", "5": "B2"}, "REED_LV"),        # two pads of one name
    ({"1": "OE", "2": "A1", "3": "A2", "4": "B1", "5": "B2"}, "REED_LV"),        # the pad has no number
    ({"1": None, "2": None, "3": None}, "REED_LV")])
def test_names_that_leave_more_than_one_reading_pair_nothing(ask, names, start):
    out = ask(shifter([], names=names, nets={n: "REED_LV" if n == "1" else f"NET_{n}" for n in names}), start)
    assert by_name(out) == [] and bare(out) == ["not crossed, no pairing record: U7"]
