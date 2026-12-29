"""Drafts, answers, corrections and waivers on the brinewatch store: what is written, what is refused, what it changes."""
from __future__ import annotations

import json
import shutil

import pytest

import factstore_fixture as fx
from embarch_atlas import cli, relay
from embarch_atlas.factstore import formats, rules, waivers
from embarch_atlas.factstore import store as st

SAID = {"by": "Ada", "on": "2031-05-06", "text": "yes, on the bench"}
SHEET = [{"src": "src:doc:hull-schematic-a", "page": 3}]
CLAIM = {"subject": "part:hull:R7", "predicate": "pulls", "object": "net:hull:LAMP_EN"}
DRAFT = {"claim": CLAIM, "cites": SHEET, "why": "the sheet draws it so", "by": "a model"}
R7 = f"bom-vs-schematic:value|{fx.BASE}|part:hull:R7"


@pytest.fixture
def atlas(tmp_path):
    shutil.copytree(fx.STORES / fx.STORE_NAME, tmp_path / "atlas" / "states" / "app@one")
    return tmp_path / "atlas"


def change(atlas, address: str, **v) -> None:
    """The store as a later build would leave it: one fact's fields moved, the rules run again."""
    s = relay.newest(atlas)
    for f in s.by_address[address]:
        f["v"].update(v)
    found = rules.run(s)
    st.write(s.root, s.manifest, list(s.sources.values()), s.facts, found, s.cost, s.build)


# ---------------------------------------------------------------- drafts

def test_a_cited_draft_waits_on_the_worklist_until_an_answer_names_it(atlas):
    ident = relay.draft(atlas, DRAFT)
    assert relay.draft(atlas, DRAFT) == ident and [d["id"] for d in relay.open_drafts(atlas)] == [ident]
    [row] = formats.rows(atlas, "worklist")
    assert formats.errors("worklist", row) == [] and row["state"] == relay.newest(atlas).manifest["state"]["id"]
    relay.answer(atlas, {"kind": "draft", "draft": ident, "verdict": "confirmed", **SAID})
    assert relay.open_drafts(atlas) == [] and formats.rows(atlas, "corrections") == []
    with pytest.raises(formats.Refused, match="no open draft"):
        relay.answer(atlas, {"kind": "draft", "draft": ident, "verdict": "refused", **SAID})


@pytest.mark.parametrize("row, why", [
    ({**DRAFT, "cites": []}, "no cite"),
    ({k: v for k, v in DRAFT.items() if k != "cites"}, "no cite"),
    ({**DRAFT, "cites": [{"src": "src:doc:nowhere", "page": 1}]}, "not a source of the store"),
    ({**DRAFT, "claim": {**CLAIM, "predicate": "admires"}}, "not a predicate"),
    ({**DRAFT, "claim": {**CLAIM, "object": "net:hull:NOT_THERE"}}, "the store holds no net:hull:NOT_THERE"),
    ({**DRAFT, "claim": {"subject": "pad:hull:R7:1", "predicate": "on-net", "object": "net:hull:LAMP_EN"}}, "states it already"),
    ({**DRAFT, "verdict": "confirmed"}, "verdict is not a key of a draft"),
])
def test_a_draft_that_does_not_stand_is_refused_and_logged(atlas, row, why):
    with pytest.raises(formats.Refused, match=why):
        relay.draft(atlas, row)
    assert formats.rows(atlas, "worklist") == [] and why in " ".join(formats.rows(atlas, "refused")[0]["reasons"])


def test_a_bridge_is_drafted_with_the_checks_of_the_bridge_file(atlas):
    bridge = {"id": "supply-floor", "a": {"kind": "limit", "a": "limit:lps22hb:scl-frequency", "field": "v.max"}, "cmp": "at-least",
              "b": {"kind": "use", "a": "use:app:periph:I2C1#speed", "field": "v.quantity"}, "why": "the bus", "reference": [{"src": "src:doc:lps22hb-datasheet", "page": 14}]}
    row = {"bridge": bridge, "cites": bridge["reference"], "why": "the bus", "by": "a model"}
    assert relay.draft(atlas, row).startswith("dr-")
    with pytest.raises(formats.Refused, match="cmp is one of"):
        relay.draft(atlas, {**row, "bridge": {**bridge, "cmp": "is-like"}})


# ---------------------------------------------------------------- answers and corrections

@pytest.mark.parametrize("missing", ["by", "on", "text"])
def test_an_answer_with_no_basis_is_refused(atlas, missing):
    with pytest.raises(formats.Refused):
        relay.answer(atlas, {"kind": "part", "part": "hull:R7", "field": "mpn", "value": "RC-1", **{**SAID, missing: ""}})
    assert formats.rows(atlas, "answers") == []


def test_an_answer_that_changes_a_claim_is_logged_against_it_and_counted(atlas):
    relay.answer(atlas, {"id": "a-1", "kind": "part", "part": "hull:R7", "field": "fitted", "value": False, **SAID})
    ident = relay.draft(atlas, {**DRAFT, "claim": {"subject": "pad:hull:R7:1", "predicate": "on-net", "object": "net:hull:GND"}})
    relay.answer(atlas, {"id": "a-2", "kind": "draft", "draft": ident, "verdict": "confirmed", **SAID})
    first, second = formats.rows(atlas, "corrections")
    assert {k: first[k] for k in ("answer", "predicate", "fact", "was", "now", "prov")} == {
        "answer": "a-1", "predicate": "part.fitted", "fact": "part:hull:R7", "was": True, "now": False, "prov": "deterministic"}
    assert (second["predicate"], second["was"], second["now"]) == ("on-net", "net:hull:LAMP_EN", "net:hull:GND")
    rates = relay.correction_rates(atlas)
    pads = [f for f in relay.newest(atlas).by_kind["pad"] if f["status"] == "held" and f["v"]["net"]]
    assert rates["on-net"] == (1, len(pads)) and rates["part.fitted"][0] == 1 and rates["pin-of"][0] == 0


def test_an_answer_that_agrees_or_only_adds_is_no_correction(atlas):
    relay.answer(atlas, {"kind": "part", "part": "hull:R7", "field": "fitted", "value": True, **SAID})
    relay.answer(atlas, {"kind": "confirm", "fact": "part:hull:R7", **SAID})
    relay.answer(atlas, {"kind": "note", "board": "hull", **SAID})
    assert formats.rows(atlas, "corrections") == [] and len(formats.rows(atlas, "answers")) == 3


def test_a_refused_draft_corrects_the_proposed_claim_it_repeats(atlas):
    held = next(f for f in relay.newest(atlas).facts if f["a"] == "feat:beacon")
    assert held["prov"] == "proposed"
    claim = {"subject": "feat:beacon", "predicate": "implemented-by", "object": held["v"]["groups"][0]}
    ident = relay.draft(atlas, {**DRAFT, "claim": claim})
    relay.answer(atlas, {"kind": "draft", "draft": ident, "verdict": "refused", **SAID})
    [c] = formats.rows(atlas, "corrections")
    assert (c["fact"], c["was"], c["now"], c["prov"]) == ("feat:beacon", claim["object"], None, "proposed")


# ---------------------------------------------------------------- waivers and severity

def waive(atlas, **more) -> str:
    return waivers.waive(atlas, relay.newest(atlas), {"finding": R7, **SAID, **more})


def standing(atlas) -> waivers.Standing | None:
    s = relay.newest(atlas)
    return waivers.standing(s, next(f for f in s.findings if f["key"] == R7), formats.rows(atlas, "waivers"))


def test_a_waiver_holds_until_a_fact_it_covered_changes(atlas):
    assert standing(atlas) is None
    ident = waive(atlas)
    [row] = formats.rows(atlas, "waivers")
    assert formats.errors("waivers", row) == [] and {k.partition("|")[0] for k in row["covers"]} == {"part:hull:R7", "bom:hull:R7"}
    assert standing(atlas).waiver["id"] == ident and standing(atlas).lapsed is None
    with pytest.raises(formats.Refused, match="already covers it"):
        waive(atlas)
    change(atlas, "net:hull:LAMP_EN", role="load")
    assert standing(atlas).lapsed is None
    change(atlas, "bom:hull:R7", value=st.quantity("560 Ohm"))
    assert standing(atlas).lapsed == "bom:hull:R7 changed"
    assert waive(atlas) != ident and standing(atlas).lapsed is None


@pytest.mark.parametrize("more, why", [({"by": ""}, "never decides"), ({"text": " "}, "never decides"), ({"on": None}, "never decides"),
                                       ({"finding": R7.replace("R7", "R8")}, "no finding raised now")])
def test_a_waiver_needs_who_when_which_words_and_a_raised_finding(atlas, more, why):
    with pytest.raises(formats.Refused, match=why):
        waive(atlas, **more)
    assert formats.rows(atlas, "waivers") == []


def test_severity_is_the_share_a_rule_was_right_and_unscored_until_enough_are_judged(monkeypatch):
    row = lambda n, wrong=False: {"id": f"w-{n}", "verdict": "wrong" if wrong else "accepted", "finding": f"bom-vs-schematic:value|hwc:x|part:x:R{n}"}
    assert waivers.severity("bom-vs-schematic:value", [row(1), row(2)]) == "unscored"
    assert waivers.severity("bom-vs-schematic:mpn", [row(1), row(2), row(3)]) == "error"
    assert waivers.severity("bom-vs-schematic:value", [row(1), row(2, True), row(3)]) == "warning"
    assert waivers.severity("bom-vs-schematic:value", [row(1, True), row(2, True), row(3)]) == "info"
    assert waivers.severity("pin-label-vs-net", [row(1), row(2), row(3)]) == "unscored"
    monkeypatch.setattr(waivers, "scores", lambda: {"least": 3, "share": {"error": 0.9, "warning": 0.5, "info": 0}, "caught": {"pin-label-vs-net": 9}})
    assert waivers.severity("pin-label-vs-net", []) == "error"


def test_the_verb(atlas, capsys):
    run = lambda *a: (cli.main(["--atlas-dir", str(atlas), "relay", *a]), capsys.readouterr())
    code, out = run("draft", json.dumps(DRAFT))
    ident = out.out.strip()
    assert code == 0 and ident in run("open")[1].out
    assert run("answer", json.dumps({"kind": "draft", "draft": ident, "verdict": "confirmed"}))[0] == 1
    assert run("waive", json.dumps({"finding": R7, "verdict": "untrue", **SAID}))[0] == 1
    assert run("waive", json.dumps({"finding": R7, "verdict": "wrong", **SAID}))[1].out.startswith("w-")
    assert [w["verdict"] for w in formats.rows(atlas, "waivers")] == ["wrong"]
    code, out = run("rates")
    assert code == 0 and out.out == "no correction\n"
    code, out = run("draft", "{not json")
    assert code == 1 and out.err.startswith("relay: ")
