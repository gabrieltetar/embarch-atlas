"""A datasheet's text reaches a pad only when it is that pin's, and never under the pad's own provenance."""
from __future__ import annotations

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.factstore import formats
from embarch_atlas.serve import pins

SCH, DS = "hull-schematic-a", "lps22hb-datasheet"
KELP = "type:kelpreg"


def tpin(name: str, *numbers: str, text: str | None = None, key: str = "") -> dict:
    slug = fx.st.esc(name + key)
    return fx.fact(f"tpin:kelpreg:{slug}", {"of": KELP, "name": name, "numbers": list(numbers), "function": text or f"text of {name}"},
                   [fx.page(DS, 4)], prov="llm-verified")


def regulator(names: dict[str, str | None], tpins: list[dict], **of_part) -> list[dict]:
    """U8, a small regulator: its pads by number, and what its datasheet's records say."""
    pads = [fx.fact(f"pad:hull:U8:{n}", {"part": "part:hull:U8", "number": n, "name": name, "net": "net:hull:GND"}, [fx.page(SCH, 6)])
            for n, name in names.items()]
    return [fx.fact(KELP, {"name": "KELPREG", "mpn": ["KELPREG-5"]}, [fx.page(DS, 1)], prov="llm-verified"),
            fx.fact("part:hull:U8", {"ref": "U8", "fitted": True, "type": KELP, **of_part}, [fx.page(SCH, 6)]), *pads, *tpins]


def match(names: dict[str, str | None], tpins: list[dict]) -> dict[str, str]:
    """Each pad's number and the name of the record it gets."""
    pads = [{"a": f"pad:x:U8:{n}", "v": {"number": n, "name": name}} for n, name in names.items()]
    got = {p["v"]["number"]: pins.record_of(p, pads, tpins) for p in pads}
    return {n: r["v"]["name"] for n, r in got.items() if r}


SOT = {"1": "IN", "2": "GND", "3": "EN", "4": "NC", "5": "OUT"}
OTHER = [tpin("OUT", "1"), tpin("GND", "2", "5"), tpin("IN", "4"), tpin("EN", "3")]      # the records number another package


def test_a_pad_never_gets_the_text_of_the_pin_its_number_has_in_another_package(tmp_path):
    repo, stores = sc.make(tmp_path, regulator(SOT, OTHER))
    s = sc.t6(repo, stores)
    for tool, args in [("about", {"thing": "U8"}), ("about", {"thing": "U8", "via": "power"}), ("net", {"net": "U8-5"}), ("net", {"net": "GND"})]:
        out = s.call(tool, args)[0]
        assert not any("text of" in x for x in out.splitlines() if x.startswith("pad:")), out
        assert "text of OUT" not in out and "text of IN" not in out, out
    assert match(SOT, OTHER) == {"2": "GND", "3": "EN"}


def test_a_pins_text_has_its_own_row_and_the_pad_keeps_its_own_provenance(tmp_path):
    repo, stores = sc.make(tmp_path, regulator(SOT, [tpin("EN", "3")]))
    out = sc.t6(repo, stores).call("about", {"thing": "U8"})[0]
    assert "pad:hull:U8:3 | pad 3 (EN) net=net:hull:GND | hull-schematic-a p6 | deterministic | fresh\n" in out
    assert "tpin:kelpreg:EN | EN pins 3 text of EN | lps22hb-datasheet p4 | llm-verified | fresh\n" in out
    [row] = formats.rows(stores.parent, "printed", id=sc.RECORD.findall(out)[-1])
    held = {x["a"]: (x["how"], x["prov"]) for x in row["printed"]}
    assert held["pad:hull:U8:3"] == ("row", "deterministic") and held["tpin:kelpreg:EN"] == ("row", "llm-verified")


@pytest.mark.parametrize("board, sheet", [
    ("en", "EN"), ("nCS", "CS"), ("CS", "CS#"), ("/CS", "nCS"), ("~{CS}", "CS_N"), ("C\\S\\", "CS*"), ("VIN_1", "VIN1"), ("N/C", "NC"),
    ("SDO", "SDO/SA0"), ("SCL/SPC", "SCL")])
def test_the_usual_decorations_of_one_name_agree(board, sheet):
    assert match({"3": board}, [tpin(sheet, "3")]) == {"3": sheet}


@pytest.mark.parametrize("board, sheet", [
    ("OUT", "GND"), ("NC", "IN"), ("D+", "D-"), ("P1.10", "P11.0"), ("VDD", "VDDIO"), ("IN1", "IN2"), ("EN", "N"), ("I", "I/O")])
def test_names_that_conflict_match_nothing_whatever_the_number(board, sheet):
    assert match({"3": board}, [tpin(sheet, "3")]) == {}


def test_a_mark_that_tells_two_pins_apart_is_no_decoration():
    both = [tpin("Q", "1"), tpin("/Q", "2")]
    assert match({"1": "Q", "2": "/Q"}, both) == {"1": "Q", "2": "/Q"}
    assert match({"1": "~Q", "2": "/Q"}, both) == {"2": "/Q"}
    assert match({"1": "Q", "2": "/Q"}, [tpin("Q", key="1")]) == {"1": "Q"}


def test_the_number_must_agree_where_the_record_gives_one():
    assert match({"1": "OUT"}, [tpin("OUT", "5")]) == {}
    assert match({"1": "OUT"}, [tpin("OUT")]) == {"1": "OUT"}
    assert match({"B2": "OUT"}, [tpin("OUT", "5", "B2")]) == {"B2": "OUT"}


UNNAMED = {"1": None, "2": None, "3": None}


@pytest.mark.parametrize("names, tpins, got", [
    (UNNAMED, [tpin("IN", "1"), tpin("GND", "2", "3")], {"1": "IN", "2": "GND", "3": "GND"}),
    (UNNAMED, [tpin("IN", "1"), tpin("OUT", "1")], {}),                                     # one number, two pins: two packages
    (UNNAMED, [tpin("IN", "1", "A1"), tpin("GND", "2")], {}),                               # leads and balls
    (UNNAMED, [tpin("IN", "1"), tpin("GND", "2", "3", "4")], {}),                           # more numbers than the part has pads
    ({**UNNAMED, "3": "OUT"}, [tpin("IN", "1"), tpin("GND", "2", "3")], {}),                 # a named pad says it is another package
    ({"1": "1", "2": "2"}, [tpin("IN", "1"), tpin("GND", "2")], {"1": "IN", "2": "GND"})])   # a name that is the number is none
def test_a_pad_with_no_name_goes_by_number_only_where_one_package_is_numbered(names, tpins, got):
    assert match(names, tpins) == got


def test_the_crossing_does_not_go_by_number_where_the_records_number_two_packages(tmp_path):
    from test_serve_crossing import marked, pair, shifter
    from test_serve_crossing import tpin as rung_pin
    recs = [pair("A1", "B1"), rung_pin("A1", "1"), rung_pin("B1", "5"), rung_pin("B2", "5")]
    out = sc.t6(*sc.make(tmp_path, shifter(recs, names={}))).call("net", {"net": "REED_LV"})[0]
    assert marked(out, "cross") == [] and "the datasheet's pin records number more than one package" in out


def test_a_part_whose_claims_name_two_types_has_none(tmp_path):
    other = [fx.fact("type:mastreg", {"name": "MASTREG", "mpn": []}, [fx.page(DS, 1)]),
             fx.fact("rel:hull:u8-type", {"subject": "part:hull:U8", "predicate": "is-a", "object": "type:mastreg"}, [fx.page(SCH, 6)])]
    out = sc.t6(*sc.make(tmp_path, [*regulator(SOT, [tpin("EN", "3")]), *other])).call("about", {"thing": "U8"})[0]
    assert "text of EN" not in out


def test_a_nets_row_that_lists_its_pads_is_as_weak_as_the_weakest_of_them(tmp_path):
    weak = fx.fact("pad:hull:TP1:1", {"part": "part:hull:TP1", "number": "1", "name": None, "net": "net:hull:TIDE_X"}, [fx.page(SCH, 6)], prov="proposed")
    net = fx.fact("net:hull:TIDE_X", {"name": "TIDE_X", "named": True}, [fx.page(SCH, 6)])
    repo, stores = sc.make(tmp_path, [fx.fact("part:hull:TP1", {"ref": "TP1"}, [fx.page(SCH, 6)]), net, weak])
    out = sc.t6(repo, stores).call("net", {"net": "TIDE_*"})[0]
    assert "[1 pads: TP1-1] | hull-schematic-a p6 | proposed | fresh" in out and "-- weakest: proposed |" in out
    [row] = formats.rows(stores.parent, "printed", id=sc.RECORD.findall(out)[-1])
    assert next(x for x in row["printed"] if x["a"] == "net:hull:TIDE_X")["prov"] == "proposed"


def test_every_pad_of_a_name_is_given_and_not_the_first(tmp_path):
    out = sc.t6(*sc.make(tmp_path, regulator({"1": "GND", "2": "GND"}, []))).call("net", {"net": "U8-GND"})[0]
    assert "pad:hull:U8:1 | " in out and "pad:hull:U8:2 | " in out


def test_an_mcu_pad_without_its_pin_takes_it_from_its_own_chip(tmp_path):
    pin = fx.fact(f"pin:{fx.NRF}:PB9", {"chip": f"chip:{fx.NRF}", "name": "PB9"}, [fx.page(SCH, 2)])
    pad = fx.fact("pad:hull:U1:62", {"part": "part:hull:U1", "number": "62", "name": "PB9", "net": "net:hull:TIDE_X"}, [fx.page(SCH, 2)])
    net = fx.fact("net:hull:TIDE_X", {"name": "TIDE_X", "named": True}, [fx.page(SCH, 6)])
    s = sc.t6(*sc.make(tmp_path, [pin, pad, net]))
    assert f"pin:{fx.NRF}:PB9" not in s.call("net", {"net": "TIDE_X"})[0]
    assert "pad:hull:U1:62" not in s.call("about", {"thing": f"pin:{fx.NRF}:PB9"})[0]


def test_a_beginning_that_two_types_share_names_neither(tmp_path):
    two = [fx.fact(f"type:{n.lower()}", {"name": n, "mpn": []}, [fx.page(DS, 1)]) for n in ("KELPREG50", "KELPREG33")]
    ix = sc.t6(*sc.make(tmp_path, two)).view()[1]
    assert ix.type_of("KELPREG") is None and ix.type_of("KELPREG33DBV") == "type:kelpreg33" and ix.type_of("KELPREG5") == "type:kelpreg50"


@pytest.mark.parametrize("tool, args, said", [
    ("about", {"thing": "R7", "board": "mast"}, "unknown argument board: about takes thing, via, image, offset"),
    ("net", {"name": "GND"}, "unknown argument name: net takes net, board, image, offset")])
def test_an_unknown_argument_is_refused_with_the_ones_the_lookup_takes(tmp_path, tool, args, said):
    assert sc.t6(*sc.make(tmp_path)).call(tool, args) == (said, True)


def test_the_footer_names_only_the_unchecked_roots_the_answer_rests_on(tmp_path):
    s = sc.t6(*sc.make(tmp_path))
    foot = s.call("net", {"net": "GND"})[0].splitlines()[-1]
    assert " | unchecked: 5 roots, here document | " in foot
    assert "unchecked" not in s.call("fw", {"name": "BEACON_PERIOD_MS"})[0] and "unchecked" not in s.call("about", {"thing": "QQ_NO"})[0]
