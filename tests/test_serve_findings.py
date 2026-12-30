"""The `findings` lookup: a finding is a row, with a waiver's standing, its severity and what went stale under it."""
from __future__ import annotations

import re

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.factstore import formats, waivers
from embarch_atlas.factstore import store as st
from embarch_atlas.serve import byhand

SAID = {"by": "Ada", "on": "2031-05-06", "text": "the sheet is right, order 330"}
R7 = "bom-vs-schematic:value|{}|part:hull:R7"


@pytest.fixture
def hull(tmp_path):
    return sc.make(tmp_path)


def rows(hull, scope: str) -> list[list[str]]:
    out, _ = sc.t6(*hull).call("findings", {"scope": scope})
    return [x.split(" | ") for x in out.splitlines() if x.startswith("finding:")]


def store_of(hull) -> st.Store:
    return next(iter(sc.t6(*hull).stores().values()))


def test_a_finding_is_a_row_with_both_sides_both_cites_its_provenance_and_freshness(hull):
    [r] = rows(hull, "bom-vs-schematic:value")
    assert r[1:] == ["raised=bom-vs-schematic:value (unscored) a=part:hull:R7 = 330 Ohm b=bom:hull:R7 = 470 Ohm", "hull-schematic-a p3; hull-bom-a:14",
                     "deterministic", "fresh"]
    assert rows(hull, r[0]) == [r]


def test_a_finding_goes_stale_with_a_premise_it_does_not_print(hull):
    before = rows(hull, "pin-label-vs-net")[0]
    assert before[4] == "fresh"
    (hull[0] / "app/boards/brinewatch_hull.dts").write_text("/ { };\n")
    [after, *_] = rows(hull, "pin-label-vs-net")
    assert after[4] == "stale(app/boards/brinewatch_hull.dts)" and rows(hull, "bom-vs-schematic:value")[0][4] == "fresh"


def test_an_absence_prints_what_was_searched_for_and_a_derived_side_the_cite_under_it(hull):
    found = {r[1].split(" ")[0]: r for r in rows(hull, "a")}
    assert "b=no use of use:app:pin:PB4#function, searched config=hwc:hull-a-lampfix" in found["raised=bridge:sense-line-is-configured"][1]
    assert "zephyr/zephyr.elf" in found["raised=bridge:lamp-rate-remark"][2]


def test_a_waived_finding_names_who_said_so_in_its_configuration_only_and_a_lapsed_one_what_changed(hull):
    store = store_of(hull)
    waivers.waive(hull[1].parent, store, {"finding": R7.format(fx.BASE), **SAID})
    waived, raised = sorted(rows(hull, "bom-vs-schematic:value"), key=lambda r: r[1].startswith("raised"))
    assert waived[1].startswith("waived=bom-vs-schematic:value ") and waived[1].endswith(
        "waiver=Ada 2031-05-06: the sheet is right, order 330 config=hwc:hull-a") and raised[1].endswith("config=hwc:hull-a-lampfix")
    path = formats.path(hull[1].parent, "waivers")
    path.write_text(path.read_text().replace(st.digest(st.canon(store.get("bom:hull:R7")["v"])), "0" * 64))
    lapsed = next(r for r in rows(hull, "bom-vs-schematic:value") if r[1].startswith("lapsed="))
    assert lapsed[1].startswith("lapsed=bom-vs-schematic:value (unscored) ") and " since=bom:hull:R7 changed " in lapsed[1]


def test_rules_with_nothing_to_judge_are_one_line_and_never_a_pass(hull):
    out, _ = sc.t6(*hull).call("findings", {})
    assert re.search(r'\d+ of \d+ checks had nothing to compare and say nothing either way: findings\("not-run"\)', out) and "clock-vs-limit" not in out
    [r] = rows(hull, "clock-vs-limit")
    assert r[1].startswith("not-run=clock-vs-limit why=nothing to judge: it needs ") and r[3] == "not-run"


def test_the_next_call_of_a_reply_is_one_that_answers(hull):
    ident = rows(hull, "bom-vs-schematic:value")[0][0]
    for scope in (ident, "bom-vs-schematic:value", "R7"):
        out, _ = sc.t6(*hull).call("findings", {"scope": scope})
        then = out.rpartition("next: about(\"")[2].partition("\")")[0]
        reply, _ = sc.t6(*hull).call("about", {"thing": then})
        assert then == ("R7" if scope == "R7" else "part:hull:R7") and "end: answered" in reply
    reply, _ = sc.t6(*hull).call("about", {"thing": ident})
    assert "end: answered" in reply and any(x.startswith(f"{ident} | ") for x in reply.splitlines())


def test_a_finding_that_could_not_be_judged_shows_both_values_and_says_it_is_no_pass(hull):
    [r] = [x for x in rows(hull, "feature-vs-fitted") if "part:hull:R7" in x[1]]
    assert r[1].startswith("not-run=feature-vs-fitted a=feat:beacon = Beacon lamp b=part:hull:R7 = fitted why=not judged, the two agree if it holds: rests on")
    assert (r[2], r[3]) == ("-", "not-run")
    assert "show two values the atlas could not judge" in sc.t6(*hull).call("findings", {"scope": "feature-vs-fitted"})[0]


# ---------------------------------------------------------------- what no rule compared

def remark_on(of: str, name: str, text: str, *pages: int, **kw) -> dict:
    cites = [{"src": "src:doc:lps22hb-datasheet", "page": p} for p in pages]
    return fx.fact(f"quirk:lps22hb:{name}", {"of": of, "text": text}, cites, **{"prov": "llm-verified", **kw})


def test_where_a_datasheet_contradicts_itself_is_told_with_the_part_and_counted_without(tmp_path):
    t = "type:lps22hb"
    where = sc.make(tmp_path, [remark_on(t, "clock-twice", "Table 7 gives 400 kHz and the text 1 MHz", 14, 20), remark_on(t, "odd", "The two tables disagree", 14),
                               remark_on(t, "plain", "ONE_SHOT clears itself", 36), remark_on(t, "guess", "The two figures disagree", 3, 4, prov="proposed")])
    out, _ = sc.t6(*where).call("findings", {"scope": "U4"})
    assert "where lps22hb's documents contradict or correct themselves" in out and "quirk:lps22hb:odd | The two tables disagree | " in out
    assert "quirk:lps22hb:plain" not in out and "quirk:lps22hb:guess" not in out
    out, _ = sc.t6(*where).call("findings", {"scope": "lps22hb"})
    assert out.index("quirk:lps22hb:odd") < out.index("quirk:lps22hb:clock-twice")
    out, _ = sc.t6(*where).call("findings", {})
    assert 'listed by part: findings("lps22hb") 2' in out and "quirk:lps22hb:odd" not in out


def test_a_thing_with_no_finding_is_told_as_unread_and_never_as_passed(hull):
    out, _ = sc.t6(*hull).call("findings", {"scope": "J3"})
    assert "no finding is not a pass: " in out and "Read by hand" in out
    out, _ = sc.t6(*hull).call("findings", {"scope": "R7"})
    assert "no finding is not a pass: " not in out


def test_documents_of_the_repository_the_atlas_never_read_are_named(hull):
    for name in ("docs/power-spec.md", "docs/README.md", "docs/meeting.md"):
        (hull[0] / name).parent.mkdir(exist_ok=True)
        (hull[0] / name).write_text("text\n")
    sc.git(hull[0], "add", "-A")
    out, _ = sc.t6(*hull).call("findings", {})
    [line] = [x for x in out.splitlines() if x.startswith("in the repository and not in the atlas")]
    assert line.endswith(": docs/power-spec.md. Read the ones that bear on what you review")
    for scope in ("U4", "nothing-by-this-name"):       # a review asks part by part, and never for the whole list
        assert line in sc.t6(*hull).call("findings", {"scope": scope})[0].splitlines()
    for scope in ("bom-vs-schematic:value", "not-run", rows(hull, "bom-vs-schematic:value")[0][0]):
        assert line not in sc.t6(*hull).call("findings", {"scope": scope})[0]


def chip(ref: str, page: int, pads: int = 8, **v) -> list[dict]:
    at = [{"src": "src:doc:hull-schematic-a", "page": page}]
    return [fx.fact(f"part:hull:{ref}", {"ref": ref, "mpn": "QX77", "fitted": True, **v}, at),
            *(fx.fact(f"pad:hull:{ref}:{n}", {"part": f"part:hull:{ref}", "number": str(n), "name": None, "net": None}, at) for n in range(1, pads + 1))]


def test_a_chip_says_what_the_atlas_does_not_hold_of_it_and_a_small_part_does_not(tmp_path):
    where = sc.make(tmp_path, [*chip("U77", 6), *chip("U78", 3), *chip("U79", 6, type="type:lps22hb"), *chip("R77", 6, 2), *chip("J77", 6)])
    gaps = lambda thing: [x for x in sc.t6(*where).call("about", {"thing": thing})[0].splitlines() if x.startswith("not in the atlas, read by hand: ")]
    assert gaps("U77") == ["not in the atlas, read by hand: the datasheet of QX77, with its limits, timing and modes; the notes written on its sheet, hull-schematic-A.pdf p6"]
    assert gaps("U78") == ["not in the atlas, read by hand: the datasheet of QX77, with its limits, timing and modes"]       # a note was read from page 3
    assert gaps("U79") == ["not in the atlas, read by hand: the notes written on its sheet, hull-schematic-A.pdf p6"]
    assert not gaps("R77") and not gaps("J77") and not gaps("U4")


def test_a_thing_with_no_finding_names_the_sheets_whose_notes_nobody_read(tmp_path):
    more = [f for n in range(6) for f in chip(f"U8{n}", 6 + n, fitted=False)] + chip("U90", 3, fitted=False) + [fx.fact("type:qx77", {"name": "QX77", "mpn": ["QX77"]}, [{"src": "src:doc:lps22hb-datasheet", "page": 1}])]
    for f in more:
        if f["kind"] == "part" and f["v"]["ref"] != "U90":
            f["v"]["type"] = "type:qx77"
    where = sc.make(tmp_path, more)
    said = lambda scope: sc.t6(*where).call("findings", {"scope": scope})[0]
    assert "the notes on the sheet (the atlas holds none of hull-schematic-A.pdf p4), the ordered list" in said("J3")
    assert "(the atlas holds none of hull-schematic-A.pdf p6), " in said("U80") and "p6), " in said("pad:hull:U80:1")
    assert "(the atlas holds none of hull-schematic-A.pdf p6 p7 p8 p9 (+2 pages)), " in said("qx77")
    assert "the notes on the sheet, the ordered list" in said("U90")       # a note was read from page 3


def printed(n: int, page: int, text: str, *about: str) -> dict:
    return fx.fact(f"note:hull:sheet.p{page}.{n:08x}", {"text": text, "about": list(about)}, [{"src": "src:doc:hull-schematic-a", "page": page}])


def test_the_notes_of_a_chips_sheet_are_printed_with_its_findings_its_own_first(tmp_path):
    notes = [printed(1, 6, "Bus pull-ups are on the other board"), printed(9, 6, "The limit is about 3.1 A", "part:hull:U77"), printed(2, 7, "Nothing of this sheet")]
    where = sc.make(tmp_path, [*chip("U77", 6), *chip("R77", 6, 2), *notes])
    out = sc.t6(*where).call("findings", {"scope": "U77"})[0]
    assert "notes about it and on its sheet, which no rule compared" in out
    assert out.index("The limit is about 3.1 A") < out.index("Bus pull-ups are on") and "Nothing of this sheet" not in out
    assert "on its sheet, which no rule" not in sc.t6(*where).call("findings", {"scope": "R77"})[0]
    assert "The limit is about 3.1 A" in sc.t6(*where).call("about", {"thing": "U77"})[0]


def test_only_so_many_notes_of_a_sheet_are_printed_and_the_rest_is_counted(tmp_path):
    where = sc.make(tmp_path, [*chip("U77", 6), *(printed(n, 6, f"Note number {n} of the sheet") for n in range(20))])
    server = sc.t6(*where)
    assert ", 10 of 20:" in server.call("findings", {"scope": "U77"})[0]
    assert len(byhand.sheet_notes(server.view()[1], {"part:hull:U77"})) == 11


def test_a_note_that_states_a_figure_comes_before_one_that_does_not(tmp_path):
    where = sc.make(tmp_path, [*chip("U77", 6), printed(1, 6, "Bidirectional switch 2", "part:hull:U77"), printed(2, 6, "The limit is about 3.1 A", "part:hull:U77")])
    assert [n["v"]["text"][:3] for n in byhand.notes_about(sc.t6(*where).view()[1], {"part:hull:U77"})] == ["The", "Bid"]


def test_a_reason_is_printed_whole(hull, monkeypatch):
    from embarch_atlas.serve import render
    why = "no datasheet in the atlas of " + "; ".join(f"QX{n} (U{n})" for n in range(12)) + ": read there the highest clock. The firmware sets SPI9 8000000 Hz"
    row = {"kind": "finding", "status": "not-run", "v": {"not-run": "bus-speed-vs-limit", "why": why, "of": None, "about": "x" * 200}}
    assert len(why) > render.SHORT_CHARS and f"why={why} about=" in render.value(row) and render.value(row).endswith("...")


def test_a_part_asked_for_is_not_one_whose_reference_begins_alike(tmp_path):
    where = sc.make(tmp_path, [*chip("R70", 6, 2)])
    assert any("part:hull:R7 " in r[1] for r in rows(where, "part:hull:R7"))
    from embarch_atlas.serve import findings
    server = sc.t6(*where)
    state, ix = server.view()
    [g] = [g for g in state.findings if g["rule"] == "bom-vs-schematic:value" and g["config"] == fx.BASE]
    other = {**g, "key": g["key"].replace("R7", "R70"), "subject": ["part:hull:R70"], "sides": [], "premises": [], "state": "not-run", "reason": "x"}
    state.findings.append(other)
    assert not any(r["v"].get("about") == "part:hull:R70" for r in findings.findings(ix, "part:hull:R7").rows if isinstance(r, dict))
    assert any(r["v"].get("about") == "part:hull:R70" for r in findings.findings(ix, "part:hull:R70").rows if isinstance(r, dict))


def test_the_rules_with_nothing_to_compare_say_what_each_lacks(hull):
    listed = [r[1] for r in rows(hull, "not-run")]
    assert listed and all(x.startswith("not-run=") and " a=" not in x for x in listed)
    assert any(x.startswith("not-run=pull-vs-pull why=nothing to judge: it needs ") for x in listed)


def test_a_sheet_not_read_whole_is_said_beside_the_chip_and_outside_the_cap(tmp_path):
    lost = printed(0, 6, "1 picture(s) pasted on this sheet: the words in them were not read")
    lost["a"] = "note:hull:sheet.p6.unread"
    where = sc.make(tmp_path, [*chip("U77", 6), lost, *(printed(n, 6, f"Rail {n} is 3.{n} V") for n in range(1, 13))])
    server = sc.t6(*where)
    assert "the notes written on its sheet, hull-schematic-A.pdf p6" in server.call("about", {"thing": "U77"})[0]
    rows = byhand.sheet_notes(server.view()[1], {"part:hull:U77"})
    assert len(rows) == 12 and rows[-1]["a"].endswith(".unread")


def test_a_long_note_is_printed_to_its_end(tmp_path):
    where = sc.make(tmp_path, [*chip("U77", 6), printed(1, 6, "word " * 80 + "up to 3.1 A", "part:hull:U77")])
    assert "word up to 3.1 A | " in sc.t6(*where).call("about", {"thing": "U77"})[0]
