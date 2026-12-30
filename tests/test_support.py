"""Each way an answer could wear a trusted label its cited rows do not earn. Every cite here was printed, so only what the rows say decides."""
from __future__ import annotations

import json

import pytest

from embarch_atlas import label as lb
from embarch_atlas import support

FOOT = "record pr-0123456789ab"


def row(address, value, prov="deterministic", mark="fresh"):
    return f"{address} | {value} | hull-schematic p3 | {prov} | {mark}"


def reply(*lines, end="end: answered"):
    return "\n".join([*lines, end, FOOT])


def record(text, tool="net"):
    return support.kept({**lb.record_from_text(text), "tool": tool}, text)


def judged(answer, cites, *replies, question=None, **more):
    message = json.dumps({"answer": answer, "cites": cites, **more})
    return lb.label(message, [record(r) for r in replies], question)


LAMP = row("net:hull:LAMP_EN", "drives the lamp, active high")
PAD = row("pad:hull:U1:2", "name=PB3 net=net:hull:LAMP_EN pin=pin:g0:PB3")
R1 = row("part:hull:R1", "value=4K7 1% fitted")
R2 = row("part:hull:R2", "value=10k 1% fitted")
LIMIT = row("limit:g0:vdd", "supply min=1.7 V typ=3.3 V max=3.6 V")

EARNED = {
    "the value of the row": ("4.7 kOhm", ["part:hull:R1"], [R1], "What is the value of R1?"),
    "another spelling of a number": ("4700 ohm", ["part:hull:R1"], [R1], None),
    "a pin, by its pad": ("PB3", ["pad:hull:U1:2"], [PAD], "Which MCU pin drives LAMP_EN?"),
    "the bound asked for": ("3.6 V", ["limit:g0:vdd"], [LIMIT], "What is the maximum supply?"),
    "a yes the rows spell out": ("yes", ["net:hull:LAMP_EN"], [LAMP], "Is LAMP_EN active high?"),
    "an absence a row states": ("not fitted", ["part:hull:R9"], [row("part:hull:R9", "value=0R not fitted")], "Is R9 fitted?"),
}


@pytest.mark.parametrize("name", EARNED)
def test_an_answer_its_rows_carry_keeps_their_label(name):
    answer, cites, rows, question = EARNED[name]
    got = judged(answer, cites, reply(*rows), question=question)
    assert (got.label, got.rows) == ("deterministic", None), got.notes


HELD = {
    "a true fact beside the point": ("4.7 kOhm", ["part:hull:R1"], [R1, PAD], "What pull-up is on LAMP_EN?", "no cited row is about LAMP_EN"),
    "a value no row has": ("47 kOhm", ["part:hull:R1"], [R1], None, "not in the cited rows: 47 kOhm"),
    "one part of the answer is backed": ("PB3, open drain", ["pad:hull:U1:2"], [PAD], None, "not in the cited rows: open, drain"),
    "a backed name with the wrong level": ("active low", ["net:hull:LAMP_EN"], [LAMP], None, "not in the cited rows: low"),
    "an absence no row shows": ("no pull-up", ["net:hull:LAMP_EN"], [LAMP], None, "something is absent"),
    "nothing found": ("unknown", ["net:hull:LAMP_EN"], [LAMP], None, "not known"),
    "an empty answer": (None, ["net:hull:LAMP_EN"], [LAMP], None, "not known"),
    "a step it calls inferred": ("PB3 (inferred)", ["pad:hull:U1:2"], [PAD], None, "says of itself"),
    "a hedge": ("probably PB3", ["pad:hull:U1:2"], [PAD], None, "says of itself"),
    "a check it left out": ("PB3, not verified", ["pad:hull:U1:2"], [PAD], None, "says of itself"),
    "a yes to more than the rows say": ("yes", ["net:hull:LAMP_EN"], [LAMP], "Is LAMP_EN open drain?", "not in the cited rows: open, drain"),
    "a yes to nobody knows what": ("yes", ["net:hull:LAMP_EN"], [LAMP], None, "question is not on record"),
    "a direction from two names": ("A to B", ["part:hull:U7"], [row("part:hull:U7", "level shifter, sides A and B")], None, "direction A to B"),
    "the wrong bound": ("maximum 3.3 V", ["limit:g0:vdd"], [LIMIT], None, "3.3 V is the typ"),
    "the wrong bound for the question": ("1.7 V", ["limit:g0:vdd"], [LIMIT], "What is the maximum supply?", "1.7 V is the min"),
    "a stale row": ("4.7 kOhm", ["part:hull:R1"], [row("part:hull:R1", "value=4K7", mark="stale(hull.dts)")], None, "a file changed"),
}


@pytest.mark.parametrize("name", HELD)
def test_an_answer_its_rows_do_not_carry_is_unverified_and_says_why(name):
    answer, cites, rows, question, why = HELD[name]
    got = judged(answer, cites, reply(*rows), question=question)
    assert (got.label, got.rows) == (lb.UNVERIFIED, "deterministic")
    assert why in "; ".join(got.notes)
    assert "llm-unverified (the rows it cites: deterministic)" in lb.line(got)


def test_a_field_takes_its_value_from_a_row_of_the_thing_it_names():
    rows, cites = reply(R1, R2), ["part:hull:R1", "part:hull:R2"]
    assert judged("", cites, rows, items={"r1": "4.7 kOhm", "r2": "10 kOhm"}).label == "deterministic"
    got = judged("", cites, rows, items={"r1": "10 kOhm", "r2": "4.7 kOhm"})
    assert got.label == lb.UNVERIFIED and "but not of r1" in "; ".join(got.notes)


def test_a_unit_in_a_field_name_is_part_of_the_claim():
    load = reply(row("net:hull:V3", "load 3 mA"))
    assert judged("", ["net:hull:V3"], load, items={"load_ma": 3}).label == "deterministic"
    assert judged("", ["net:hull:V3"], load, items={"load_a": 3}).label == lb.UNVERIFIED
    assert support.with_key("load_ma", 3) == "3 mA" and support.with_key("r_ohms", 5) == "5 Ω" and support.with_key("on_rail", True) == "on rail"


# ---- absence

STUB = row("pad:hull:J4:1", "net=net:hull:SPARE")


@pytest.mark.parametrize("lines, end, label", [
    ([row("net:hull:SPARE", "1 pad"), STUB], "end: answered", "deterministic"),                                       # the whole net, one part on it
    ([row("net:hull:SPARE", "1 pad"), STUB, "more: 9 rows"], "end: answered", lb.UNVERIFIED),                         # cut short
    ([row("net:hull:SPARE", "1 pad"), STUB], "end: in part", lb.UNVERIFIED),
    ([row("net:hull:SPARE", "2 pads"), STUB, row("pad:hull:U1:9", "net=net:hull:SPARE")], "end: answered", lb.UNVERIFIED),  # it goes on
])
def test_nothing_is_on_a_net_only_when_its_whole_list_shows_it(lines, end, label):
    assert judged("none", ["net:hull:SPARE"], reply(*lines, end=end), question="What does SPARE connect to?").label == label


# ---- paths

FAR = row("pad:hull:J2:5", "net=net:hull:LAMP_OUT")
R5 = [row("pad:hull:R5:1", "net=net:hull:LAMP_EN"), row("pad:hull:R5:2", "net=net:hull:LAMP_OUT")]
U5 = [row("pad:hull:U5:1", "net=net:hull:LAMP_EN"), row("pad:hull:U5:2", "net=net:hull:LAMP_OUT"), row("pad:hull:U5:3", "net=net:hull:GND")]


@pytest.mark.parametrize("between, joined", [(R5, True), (U5, False), ([], False)], ids=["a resistor", "a chip nobody crossed", "nothing"])
def test_a_net_the_answer_gives_is_joined_to_what_the_question_names(between, joined):
    got = judged("LAMP_OUT", ["pad:hull:U1:2", "pad:hull:J2:5"], reply(PAD, FAR, *between), question="Where does PB3 end up?")
    assert (got.label == "deterministic") is joined
    assert joined or "of no thing the question names: LAMP_OUT" in "; ".join(got.notes)


def test_a_supply_net_joins_nothing():
    joins = support.Joins([record(reply(row("pad:hull:R5:1", "net=net:hull:LAMP_EN"), row("pad:hull:R5:2", "net=net:hull:GND"),
                                        row("pad:hull:R6:1", "net=net:hull:GND"), row("pad:hull:R6:2", "net=net:hull:FAN_EN")))])
    reached = joins.reach({"net:hull:LAMP_EN"})
    assert "net:hull:GND" in reached and "net:hull:FAN_EN" not in reached


def test_a_firmware_row_of_another_image_backs_nothing():
    rows = reply(row("sym:probe:PERIOD", "PERIOD = 250"), row("sym:beacon:PERIOD", "PERIOD = 500"))
    asked = "What is PERIOD in the beacon image?"
    assert judged("500", ["sym:beacon:PERIOD"], rows, question=asked).label == "deterministic"
    assert judged("250", ["sym:probe:PERIOD"], rows, question=asked).label == lb.UNVERIFIED


# ---- prose, and what the hook keeps

def test_a_live_answer_in_prose_is_held_to_the_same_rule():
    records = [record(reply(PAD, LAMP))]
    assert lb.label("LAMP_EN is on PB3 (`pad:hull:U1:2`).", records).label == "deterministic"
    assert lb.label("LAMP_EN is on PB4 (`pad:hull:U1:2`).", records).label == lb.UNVERIFIED
    assert lb.label("LAMP_EN is on PB3 (`pad:hull:U1:2`). I did not check the firmware.", records).label == "deterministic"


def test_text_around_a_json_answer_that_calls_it_inferred_counts():
    def message(prose):
        return prose + "\n```json\n" + json.dumps({"answer": "PB3", "cites": ["pad:hull:U1:2"]}) + "\n```"
    records = [record(reply(PAD))]
    assert lb.label(message("Done."), records).label == "deterministic"
    assert lb.label(message("PB3 is inferred from the pad's name."), records).label == lb.UNVERIFIED


def test_a_row_whose_text_was_not_kept_backs_nothing():
    text = reply(R1)
    assert lb.label('{"answer": "4.7 kOhm", "cites": ["part:hull:R1"]}', [lb.record_from_text(text)]).label == lb.UNVERIFIED


def test_what_a_reply_says_is_read_with_its_joins_and_whether_it_is_whole():
    said = support.read_reply(reply(R1, "walk signal: pad:hull:U1:2 -> net:hull:LAMP_EN -> pad:hull:J2:5 | 2 hops"))
    assert said["says"] == {"part:hull:R1": "value=4K7 1% fitted"} and said["whole"]
    assert said["joins"] == [["pad:hull:U1:2", "net:hull:LAMP_EN", "pad:hull:J2:5"]]
