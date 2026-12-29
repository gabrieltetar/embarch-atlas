"""The `findings` lookup: a finding is a row, with a waiver's standing, its severity and what went stale under it."""
from __future__ import annotations

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.factstore import formats, waivers
from embarch_atlas.factstore import store as st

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
    assert "not run, nothing to judge: active-level-vs-datasheet, " in out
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
