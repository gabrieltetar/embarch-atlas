"""second-look: which used facts are queued, what the reader is asked, recording and freezing verdicts."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_join import make_project, run_join  # noqa: E402

from embarch_atlas import secondlook as sl  # noqa: E402
from embarch_atlas.common import read_jsonl, write_json, write_jsonl  # noqa: E402


def _project(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    return ad, atlas


def test_reasons():
    assert sl.reasons({"kind": "limit", "prov": "deterministic", "unit": "V", "q": "x"}, set()) == []
    r = sl.reasons({"kind": "limit", "prov": "llm-verified", "unit": "µA", "cond": "active", "q": "IQ 60 80"}, set())
    assert r == ["limit", "unit not in the quoted row (unit-prefix risk)", "condition-bearing"]
    assert sl.reasons({"kind": "limit", "prov": "llm-verified", "unit": "µA", "q": "IQ 60 80 uA"}, set()) == ["limit"]
    assert sl.reasons({"kind": "quirk", "src": "figure", "prov": "llm-unverified"}, set()) == ["figure-only", "llm-unverified", "quirk"]
    assert sl.reasons({"kind": "field", "prov": "llm-verified"}, set()) == ["register semantics"]
    assert sl.reasons({"kind": "strap", "prov": "llm-verified"}, {"strap"}) == ["strap fact read by the join"]
    assert sl.reasons({"kind": "requirement", "prov": "llm-verified"}, {"strap"}) == []
    assert sl.reasons({"kind": "conflict", "prov": "llm-unverified"}, set()) == ["llm-unverified", "conflict"]
    assert sl.reasons({"kind": "conflict", "prov": "deterministic"}, set()) == []     # mcu vote's, doc regparse's


def test_ask_never_carries_the_first_pass_value():
    r = {"kind": "limit", "param": "Quiescent current", "sym": "IQ", "cond": "active mode", "typ": 60, "max": 80, "unit": "µA"}
    a = sl.ask(r)
    assert "IQ" in a and "active mode" in a
    assert "60" not in a and "80" not in a and "µA" not in a
    assert "0x44" not in sl.ask({"kind": "strap", "pin": "A0", "condition": "GND", "value": "0x44"})


def test_queue_contents(tmp_path):
    ad, atlas = _project(tmp_path)
    q, st = sl.build_queue(ad, atlas)
    ids = {x["id"]: x for x in q}
    assert "sns701.abs.VS" not in ids                               # deterministic: no second look
    assert set(ids) == {"sns701.ec.VS", "sns701.ec.IQ.active", "sns701.quirk.alert_default", "sns701.pin.ALERT",
                        "sns701.strap.A0.gnd", "sns701.strap.A0.vs", "sns701.strap.A0.sda", "sns701.strap.A0.scl"}
    iq = ids["sns701.ec.IQ.active"]
    assert iq["p"] == [6] and "unit not in the quoted row (unit-prefix risk)" in iq["why"] and "condition-bearing" in iq["why"]
    assert iq["pdf"].endswith("sns701.pdf")
    assert ids["sns701.quirk.alert_default"]["src"] == "figure"
    assert st["used_records"] == 9 and st["queued"] == 8 and st["frozen"] == 0


def test_mcu_doc_records_only_for_peripherals_in_use(tmp_path):
    ad, atlas = _project(tmp_path)
    d = ad / "docs" / "rm0@1"
    write_json(d / "doc.json", {"doc_id": "rm0@1", "kind": "reference-manual", "part": "MCU0"})
    write_jsonl(d / "records" / "field.jsonl", [
        {"id": "rm0.field.I2C.CR1.PE", "kind": "field", "doc": "rm0@1", "p": 900, "q": "PE", "src": "table", "prov": "llm-verified",
         "reg": "I2C_CR1", "name": "PE", "bits": [0, 0]},
        {"id": "rm0.field.SPI.CR1.SPE", "kind": "field", "doc": "rm0@1", "p": 1000, "q": "SPE", "src": "table", "prov": "llm-verified",
         "reg": "SPI_CR1", "name": "SPE", "bits": [6, 6]}])
    q, _ = sl.build_queue(ad, atlas)
    ids = {x["id"] for x in q}
    assert "rm0.field.I2C.CR1.PE" in ids and "rm0.field.SPI.CR1.SPE" not in ids


def test_record_validates_appends_and_freezes(tmp_path):
    ad, atlas = _project(tmp_path)
    q, _ = sl.build_queue(ad, atlas)
    write_jsonl(atlas / "second_look_queue.jsonl", q)
    bad = tmp_path / "bad.jsonl"
    write_jsonl(bad, [{"id": "sns701.ec.VS", "verdict": "maybe", "reader": "me"}, {"id": "nope", "verdict": "confirmed", "reader": "second-look"}])
    with pytest.raises(SystemExit) as e:
        sl.record(ad, atlas, bad)
    assert "verdict 'maybe'" in str(e.value) and "not in second_look_queue" in str(e.value) and "reader" in str(e.value)
    assert not (atlas / "second_look.jsonl").exists()
    good = tmp_path / "good.jsonl"
    write_jsonl(good, [
        {"id": "sns701.ec.VS", "verdict": "confirmed", "value": [2.7, 5.5], "unit": "V", "cond": None,
         "q": "VS Supply voltage 2.7 5.5 V", "p": 5, "reader": "second-look"},
        {"id": "sns701.ec.IQ.active", "verdict": "conflict", "value": 90, "unit": "µA", "cond": "active mode",
         "q": "IQ 60 90 uA", "p": 6, "reader": "second-look"},
        {"id": "sns701.quirk.alert_default", "verdict": "unresolved", "reader": "second-look"}])
    res = sl.record(ad, atlas, good)
    assert res["added"] == 3 and res["by_verdict"] == {"confirmed": 1, "conflict": 1, "unresolved": 1}
    assert any("not on p[6]" in w for w in res["warnings"])        # the second quote is not on the page text
    rows = {r["id"]: r for r in read_jsonl(atlas / "second_look.jsonl")}
    assert rows["sns701.ec.VS"]["q_on_page"] is True and rows["sns701.ec.IQ.active"]["first"] == {"typ": 60, "max": 80, "unit": "µA",
                                                                                                    "cond": "active mode"}
    assert len(list((ad / "cache" / "llm").glob("sl-*.json"))) == 3
    # recording twice appends nothing; the next queue reuses the frozen verdicts
    assert sl.record(ad, atlas, good)["added"] == 0
    q2, st2 = sl.build_queue(ad, atlas)
    assert st2["frozen"] == 3 and {x["id"] for x in q2}.isdisjoint(rows)
    # a changed page re-queues its facts
    (ad / "docs" / "sns701@a" / "pages" / "p005.txt").write_text("VS Supply voltage 2.7 5.0 V\n")
    q3, _ = sl.build_queue(ad, atlas)
    assert "sns701.ec.VS" in {x["id"] for x in q3}
    json.dumps(q3)


def test_a_new_atlas_carries_the_frozen_verdicts_it_reuses(tmp_path):
    ad, atlas = _project(tmp_path)
    q, _ = sl.build_queue(ad, atlas)
    write_jsonl(atlas / "second_look_queue.jsonl", q)
    good = tmp_path / "good.jsonl"
    write_jsonl(good, [{"id": "sns701.ec.VS", "verdict": "confirmed", "value": [2.7, 5.5], "unit": "V",
                        "q": "VS Supply voltage 2.7 5.5 V", "p": 5, "reader": "second-look"}])
    sl.record(ad, atlas, good)
    # the same records, another atlas: nothing to read again, and the verdict is there
    other = atlas.parent / "demo@00000000beef"
    shutil.copytree(atlas, other)
    (other / "second_look.jsonl").unlink()
    _q2, st = sl.build_queue(ad, other)
    assert st["frozen"] == 1
    assert sl.carry_frozen(ad, other, st["frozen_keys"]) == 1
    row = next(read_jsonl(other / "second_look.jsonl"))
    assert row["id"] == "sns701.ec.VS" and row["verdict"] == "confirmed" and row["kind"] != "second-look" and "version" not in row
    assert sl.carry_frozen(ad, other, st["frozen_keys"]) == 0          # carried once


def test_cli_queue_and_record(tmp_path, capsys):
    from embarch_atlas import cli
    ad, atlas = _project(tmp_path)
    assert cli.main(["--atlas-dir", str(ad), "second-look", "queue", atlas.name]) == 0
    assert "8 queued" in capsys.readouterr().out
    v = tmp_path / "v.jsonl"
    write_jsonl(v, [{"id": "sns701.pin.ALERT", "verdict": "confirmed", "q": "C2 ALERT O open-drain", "p": 3, "reader": "second-look"}])
    assert cli.main(["--atlas-dir", str(ad), "second-look", "record", atlas.name, str(v)]) == 0
    assert "recorded 1" in capsys.readouterr().out


def test_figure_ask_uses_caption_not_description():
    a = sl.ask({"kind": "figure", "fig": "F1", "caption": "Typical application", "what": "R1 47k pull-up"})
    assert "Typical application" in a and "47k" not in a


def test_reasons_accepts_a_list_quote():
    from embarch_atlas.secondlook import reasons
    r = {"kind": "limit", "unit": "mV", "q": ["Threshold rising", "10 12 14 mV"], "src": "table"}
    why = reasons(r, set())
    assert "limit" in why and not any("unit-prefix" in w for w in why)


def test_priority_and_page_batches():
    from embarch_atlas.secondlook import batches, priority
    assert priority(["strap fact read by the join"]) > priority(["figure-only"]) > priority(["limit"])
    assert priority(["limit", "condition-bearing"]) == 20
    q = [{"id": f"x{i}", "doc": "d@1", "p": [3 if i < 10 else 4], "ask": "?", "key": str(i), "pdf": "f.pdf",
          "priority": 100 - i} for i in range(12)]
    bs = batches(q, top=12, per_batch=8)
    assert [len(b["items"]) for b in bs] == [8, 2, 2]
    assert bs[0]["pages"] == [3] and bs[0]["priority"] == 100


def test_compare_one_is_deterministic():
    from embarch_atlas.secondlook import compare_one
    lim = {"kind": "limit", "min": 22, "typ": 23, "max": 25, "unit": "V"}
    assert compare_one(lim, {"found": True, "values": {"min": "22", "typ": 23, "max": 25, "unit": "V"}})[0] == "confirmed"
    v, why = compare_one(lim, {"found": True, "values": {"min": 22, "typ": 23, "max": 24.5, "unit": "V"}})
    assert v == "conflict" and "max" in why[0]
    assert compare_one(lim, {"found": True, "values": {"min": 22, "typ": 23, "max": 25, "unit": "mV"}})[0] == "conflict"
    assert compare_one(lim, {"found": False})[0] == "unresolved"
    strap = {"kind": "strap", "value": "0x44 (1000100b)"}
    assert compare_one(strap, {"found": True, "values": {"value": "44h"}})[0] == "confirmed"
    assert compare_one(strap, {"found": True, "values": {"value": "0x45"}})[0] == "conflict"
    q = {"kind": "quirk", "text": "x"}
    assert compare_one(q, {"found": True, "claim": "contradicts"})[0] == "conflict"
    fld = {"kind": "field", "bits": [7, 7], "reset": "0b0", "access": "rw"}
    assert compare_one(fld, {"found": True, "values": {"bits": [7, 7], "reset": "0", "access": "R/W"}})[0] == "confirmed"
    fig = {"kind": "figure", "what": "Figure 5: discharge through 200 Ohm, 10 mOhm FETs, 35 ms"}
    assert compare_one(fig, {"found": True, "values": {"numbers": ["200 Ohm", "10 mOhm", "35 ms"]}})[0] == "confirmed"
    assert compare_one(fig, {"found": True, "values": {"numbers": ["200 Ohm", "10 mOhm"]}})[0] == "confirmed"
    assert compare_one(fig, {"found": True, "values": {"numbers": ["470 Ohm"]}})[0] == "conflict"
    assert compare_one(fig, {"found": True, "values": {"numbers": ["200 Ohm"]}})[0] == "unresolved"
    assert compare_one({"kind": "figure", "what": "Figure 3 shows pins 1 and 2"}, {"found": True, "values": {"numbers": []}})[0] == "unresolved"


def test_reader_prompt_never_carries_first_values():
    from embarch_atlas.secondlook import reader_prompt
    text = reader_prompt({"pdf": "x.pdf", "pages": [8], "items": [{"id": "a.ec.V", "ask": "V under cond: min/typ/max", "key": "k"}]})
    assert "a.ec.V" in text and "NOT seen" in text


def test_compare_mode_strap_by_printed_value():
    from embarch_atlas.secondlook import compare_one
    s = {"kind": "strap", "value": "2S (2 cells)"}
    assert compare_one(s, {"found": True, "values": {"value": "2S"}})[0] == "confirmed"
    assert compare_one(s, {"found": True, "values": {"value": "3S"}})[0] == "conflict"


def test_addresses_binary_and_8bit_forms():
    from embarch_atlas.secondlook import compare_one
    s = {"kind": "strap", "value": "0x44"}
    assert compare_one(s, {"found": True, "values": {"value": "1000100"}})[0] == "confirmed"
    s = {"kind": "strap", "value": "0x36 (7-bit)"}
    assert compare_one(s, {"found": True, "values": {"value": "6Ch"}})[0] == "confirmed"
    assert compare_one(s, {"found": True, "values": {"value": "6Dh"}})[0] == "confirmed"
    assert compare_one(s, {"found": True, "values": {"value": "0x37"}})[0] == "conflict"


def test_text_value_verdict_compares_meaning():
    from embarch_atlas.secondlook import text_value_verdict as tv
    assert tv("2.2 µH inductor (recommended for 800 kHz)", "2.2 uH (recommended for 800 kHz)")[0] == "confirmed"
    assert tv("4.7 µH inductor", "3.3 µH")[0] == "conflict"
    assert tv("1-Wire standard speed (variant B)", "standard speed 1-wire communication")[0] == "confirmed"
    assert tv("removal: charge voltage 4.2 V", "Battery removal")[0] == "unresolved"
    assert tv("2S", "2S")[0] == "confirmed"


def test_pin_compare_uses_what_the_join_reads():
    from embarch_atlas.secondlook import compare_one
    first = {"kind": "pin", "name": "EN̅", "dir": "power", "type": "logic", "active": "low"}
    assert compare_one(first, {"found": True, "values": {"name": "EN-bar", "dir": "supply", "type": "digital"}})[0] == "confirmed"
    assert compare_one({"kind": "pin", "name": "FLT", "type": "od"}, {"found": True, "values": {"name": "FLT", "type": "pp"}})[0] == "conflict"
    assert compare_one({"kind": "pin", "name": "ACOK"}, {"found": True, "values": {"name": "ACOK-bar"}})[0] == "conflict"


def test_pin_io_structure_compared():
    from embarch_atlas.secondlook import ask, compare_one
    r = {"kind": "pin", "pin": [2], "name": "PC10", "dir": "io", "io": "FT_fa"}
    assert "I/O structure" in ask(r)
    assert compare_one(r, {"found": True, "values": {"name": "PC10", "io": "FT_fa"}})[0] == "confirmed"
    assert compare_one(r, {"found": True, "values": {"name": "PC10", "io": "TT_a"}})[0] == "conflict"


def test_select_targets_reasons_and_docs_keeping_rank():
    from embarch_atlas import secondlook
    q = [{"id": "a", "doc": "d1@A", "why": ["pin fact read by the join"]},
         {"id": "b", "doc": "d2@A", "why": ["figure-only", "llm-unverified"]},
         {"id": "c", "doc": "d1@A", "why": ["unit not in the quoted row (unit-prefix risk)"]},
         {"id": "d", "doc": "d2@A", "why": ["limit"]}]
    assert [x["id"] for x in secondlook.select(q, "llm-unverified,unit")] == ["b", "c"]
    assert [x["id"] for x in secondlook.select(q, "llm-unverified,unit", "d1@A")] == ["c"]
    assert secondlook.select(q) == q


def test_compare_reads_a_plus_minus_value_cell_as_min_and_max():
    from embarch_atlas.secondlook import compare_one
    first = {"kind": "limit", "min": -2, "max": 2, "unit": "kV"}
    seen = {"found": True, "values": {"nom": "±2", "unit": "kV"}}
    assert compare_one(first, seen)[0] == "confirmed"
    assert compare_one(first, {"found": True, "values": {"max": "±3", "unit": "kV"}})[0] == "conflict"
    # a TYP printed ±X is kept as text by the first pass: compared as the printed string, not expanded
    t = {"kind": "limit", "typ": "±0.48", "unit": "%"}
    assert compare_one(t, {"found": True, "values": {"typ": "±0.48", "unit": "%"}})[0] == "confirmed"


def test_compare_reads_a_one_cell_pair_as_min_and_max():
    from embarch_atlas.secondlook import compare_one
    both = {"kind": "limit", "min": -5, "max": 0, "unit": "mA"}
    na = {"kind": "limit", "min": -5, "max": "NA", "unit": "mA"}
    assert compare_one(both, {"found": True, "values": {"max": "-5 / 0", "unit": "mA"}})[0] == "confirmed"
    assert compare_one(na, {"found": True, "values": {"max": "-5 / NA(3)", "unit": "mA"}})[0] == "confirmed"
    assert compare_one(both, {"found": True, "values": {"max": "-4 / 0", "unit": "mA"}})[0] == "conflict"


def test_a_verdict_survives_a_change_to_a_field_the_look_does_not_check(tmp_path):
    d = tmp_path / "docs" / "demo@1"
    (d / "pages").mkdir(parents=True)
    (d / "pages" / "p005.txt").write_text("VOVP 22 23 25 V\n")
    r = {"id": "demo.ec.VOVP", "kind": "limit", "doc": "demo@1", "p": 5, "sym": "VOVP", "min": 22, "typ": 23,
         "max": 25, "unit": "V", "q": "VOVP 22 23 25 V"}
    k = sl.checked_key(r, d)
    assert sl.checked_key({**r, "q": "another quote", "note": "x", "desc": "y"}, d) == k
    assert sl.checked_key({**r, "max": 26}, d) != k
    (d / "pages" / "p005.txt").write_text("VOVP 22 23 26 V\n")
    assert sl.checked_key(r, d) != k          # the page itself changed


def test_a_verdict_frozen_under_the_whole_record_key_is_found_and_aliased(tmp_path):
    d = tmp_path / "docs" / "demo@1"
    (d / "pages").mkdir(parents=True)
    (d / "pages" / "p003.txt").write_text("3 VIN PWR Input power supply\n")
    r = {"id": "demo.pin.VIN", "kind": "pin", "doc": "demo@1", "p": 3, "pin": 3, "name": "VIN", "dir": "power",
         "desc": "input"}
    legacy = sl.content_key(r, d)
    write_json(sl.cache_path(tmp_path, legacy), {"id": r["id"], "key": legacy, "verdict": "confirmed"})
    key, frozen = sl.frozen_key(tmp_path, r, d)
    assert frozen and key == sl.checked_key(r, d) and key != legacy
    assert json.loads(sl.cache_path(tmp_path, key).read_text())["alias_of"] == legacy
    # Now a field the look does not check changes, and the verdict still holds.
    assert sl.frozen_key(tmp_path, {**r, "desc": "changed"}, d) == (key, True)
    # A checked field it never saw (flow) is a new fact to look at.
    assert sl.frozen_key(tmp_path, {**r, "flow": "sink"}, d)[1] is False


def test_pin_flow_is_compared():
    first = {"kind": "pin", "name": "OUT", "dir": "power", "flow": "source"}
    ok = sl.compare_one(first, {"values": {"name": "OUT", "dir": "supply", "flow": "source"}})
    assert ok[0] == "confirmed"
    bad = sl.compare_one(first, {"values": {"name": "OUT", "dir": "supply", "flow": "sink"}})
    assert bad[0] == "conflict" and "flow" in bad[1][0]
    vague = sl.compare_one(first, {"values": {"name": "OUT", "dir": "supply", "flow": "unstated"}})
    assert vague[0] == "unresolved"
    asked = "which way power moves"
    assert asked in sl.ask({"kind": "pin", "pin": 2, "flow": "sink"}) and asked not in sl.ask({"kind": "pin", "pin": 2})


def test_a_limit_read_under_another_condition_is_not_confirmed():
    first = {"kind": "limit", "min": 1.0, "max": 2.0, "unit": "V", "cond": "VDD = 3.3 V, TA = 25 °C"}
    same = {"found": True, "values": {"min": 1.0, "max": 2.0, "unit": "V", "cond": "TA = 25 °C, VDD = 3.3 V"}}
    other = {"found": True, "values": {"min": 1.0, "max": 2.0, "unit": "V", "cond": "VDD = 1.8 V, TA = 85 °C"}}
    silent = {"found": True, "values": {"min": 1.0, "max": 2.0, "unit": "V"}}
    assert sl.compare_one(first, same)[0] == "confirmed"
    assert sl.compare_one(first, other)[0] == "conflict"
    assert sl.compare_one(first, silent)[0] == "confirmed"
    v, why = sl.compare_one({**first, "cond": "supply voltage rising slowly"},
                           {"found": True, "values": {**same["values"], "cond": "supply falling quickly"}})
    assert v != "confirmed" and any(w.startswith("cond") for w in why)


def test_a_strap_read_under_another_condition_is_not_confirmed():
    first = {"kind": "strap", "value": "2S", "condition": "CFG pin tied to GND"}
    assert sl.compare_one(first, {"found": True, "values": {"value": "2S", "condition": "CFG tied to GND"}})[0] == "confirmed"
    assert sl.compare_one(first, {"found": True, "values": {"value": "2S", "condition": "battery only, charger absent"}})[0] == "conflict"


def test_a_register_read_at_another_width_is_a_conflict():
    first = {"kind": "register", "name": "R", "addr": "0x10", "width": 16}
    assert sl.compare_one(first, {"found": True, "values": {"addr": "0x10", "width": 32}})[0] == "conflict"
    assert sl.compare_one(first, {"found": True, "values": {"addr": "0x10", "width": "16"}})[0] == "confirmed"


def test_a_strap_with_agreeing_address_is_not_a_conflict_over_wording():
    f = {"kind": "strap", "value": "0x6A", "condition": "fixed"}
    r = {"found": True, "values": {"value": "0x6A", "condition": "fixed 7-bit address; no address pin or strap shown on this page"}}
    assert sl.compare_one(f, r)[0] == "confirmed"
    f = {"kind": "strap", "value": "1101010b", "condition": "SEL = GND"}
    r = {"found": True, "values": {"value": "0x6A", "condition": "SEL pin connected to ground (LSb = 0)"}}
    assert sl.compare_one(f, r)[0] == "confirmed"
    r = {"found": True, "values": {"value": "106", "condition": "tied low through a resistor on the board"}}
    assert sl.compare_one(f, r)[0] == "confirmed"
    r = {"found": True, "values": {"value": "0x6A", "condition": "address select behaviour described elsewhere"}}
    v, why = sl.compare_one(f, r)
    assert v == "unresolved" and "wording differs" in why[0]


def test_a_strap_with_another_address_or_pin_state_is_still_a_conflict():
    f = {"kind": "strap", "value": "0x6A", "condition": "SEL = GND"}
    assert sl.compare_one(f, {"found": True, "values": {"value": "0x6B", "condition": "SEL = GND"}})[0] == "conflict"
    assert sl.compare_one(f, {"found": True, "values": {"value": "0x6A", "condition": "SEL = VDD"}})[0] == "conflict"


def test_the_reader_is_told_to_state_only_the_pin_state():
    assert "only the pin state" in sl.READER_RULES


def test_high_impedance_and_floating_are_the_same_pin_state():
    for w in ("high-impedance", "hi-z", "High-Z", "high impedance"):
        assert sl.pin_states(w) == {"float"}
    f = {"kind": "strap", "value": "0x6A", "condition": "SEL floating"}
    r = {"found": True, "values": {"value": "0x6A", "condition": "SEL high-impedance"}}
    assert sl.compare_one(f, r)[0] == "confirmed"


def test_open_drain_names_no_pin_state():
    assert sl.pin_states("open-drain output") == set()


def test_a_negated_pin_state_is_not_counted():
    assert sl.pin_states("SEL not floating") == set()
    assert sl.pin_states("must not be left floating, tie to VDD") == {"vdd"}


# ---------------------------------------------------------------- the PRD's conflicts and their promotion

PRD_PAGES = {1: "4.2 Charging shall be allowed from 0 C to 45 C.",
             2: "6.1 The battery shall only be charged between 5 C and 40 C."}


def _prd(ad: Path) -> str:
    """A PRD whose two requirements disagree, and the LLM conflict record `doc check` holds unverified."""
    d = ad / "docs" / "prd0@1"
    write_json(d / "doc.json", {"doc_id": "prd0@1", "kind": "prd", "file": "prd0.pdf", "path": "../src/prd0.pdf",
                                "sha256": "2" * 64, "pages": len(PRD_PAGES)})
    (d / "pages").mkdir(parents=True)
    for n, text in PRD_PAGES.items():
        (d / "pages" / f"p{n:03d}.txt").write_text(text + "\n", encoding="utf-8")
    write_jsonl(d / "records" / "requirement.jsonl", [
        {"id": "prd0.req.4.2.charge-temp", "kind": "requirement", "doc": "prd0@1", "p": 1, "src": "text",
         "prov": "llm-verified", "q": "Charging shall be allowed from 0 C to 45 C.", "rid": "prd.4.2.charge-temp",
         "text": "charging allowed from 0 C to 45 C", "fw_relevant": True, "modality": "shall"},
        {"id": "prd0.req.6.1.charge-temp", "kind": "requirement", "doc": "prd0@1", "p": 2, "src": "text",
         "prov": "llm-verified", "q": "The battery shall only be charged between 5 C and 40 C.",
         "rid": "prd.6.1.charge-temp", "text": "charge only between 5 C and 40 C", "fw_relevant": True,
         "modality": "shall"}])
    cid = "prd0.conflict.charge-temp"
    write_jsonl(d / "records" / "conflict.jsonl", [
        {"id": cid, "kind": "conflict", "doc": "prd0@1", "p": [1, 2], "src": "text", "prov": "llm-unverified",
         "q": ["Charging shall be allowed from 0 C to 45 C.", "The battery shall only be charged between 5 C and 40 C."],
         "refs": ["prd0.req.4.2.charge-temp", "prd0.req.6.1.charge-temp"],
         "sources": ["prd0@1 4.2 p1: 0 C to 45 C", "prd0@1 6.1 p2: 5 C to 40 C"],
         "text": "the charge temperature range is 0-45 C in 4.2 and 5-40 C in 6.1"}])
    return cid


def _conflict_prov(ad: Path, cid: str) -> str:
    return next(r for r in read_jsonl(ad / "docs" / "prd0@1" / "records" / "conflict.jsonl") if r["id"] == cid)["prov"]


def _look(tmp_path, ad, atlas, cid, claim):
    q, _ = sl.build_queue(ad, atlas)
    write_jsonl(atlas / "second_look_queue.jsonl", q)
    readings = tmp_path / f"readings-{claim}.jsonl"
    write_jsonl(readings, [{"id": cid, "reader": "second-look", "found": True, "p": 2, "claim": claim,
                            "q": "The battery shall only be charged between 5 C and 40 C."}])
    verdicts = tmp_path / f"verdicts-{claim}.jsonl"
    write_jsonl(verdicts, sl.compare(ad, atlas, readings))
    return sl.record(ad, atlas, verdicts)


def test_the_prds_conflicts_are_queued_and_its_other_records_are_not(tmp_path):
    ad, atlas = _project(tmp_path)
    cid = _prd(ad)
    q, _ = sl.build_queue(ad, atlas)
    ids = {x["id"]: x for x in q}
    assert cid in ids and not any(i.startswith("prd0.req") for i in ids)
    assert ids[cid]["why"] == ["llm-unverified", "conflict"] and ids[cid]["p"] == [1, 2]
    a = ids[cid]["ask"]
    assert "really disagree" in a and "prd0@1 4.2 p1" in a and "prd0@1 6.1 p2" in a
    assert "conflict" in sl.READER_RULES.split('"claim" is only for', 1)[1]


def test_a_confirmed_conflict_becomes_llm_verified_and_stays_so(tmp_path):
    from embarch_atlas import check
    ad, atlas = _project(tmp_path)
    cid = _prd(ad)
    res = _look(tmp_path, ad, atlas, cid, "supports")
    assert res["by_verdict"]["confirmed"] == 1 and res["promoted"] == [cid] and res["held"] == []
    assert _conflict_prov(ad, cid) == "llm-verified"
    rep = check.run_check(ad / "docs" / "prd0@1", render=False)           # the next doc check keeps it
    assert next(x for x in rep["records"] if x["id"] == cid)["prov"] == "llm-verified"
    q, st = sl.build_queue(ad, atlas)                                       # and the next queue reuses the verdict
    assert cid not in {x["id"] for x in q} and st["frozen"] == 1


def test_a_contradicted_conflict_stays_llm_unverified(tmp_path):
    ad, atlas = _project(tmp_path)
    cid = _prd(ad)
    res = _look(tmp_path, ad, atlas, cid, "contradicts")
    assert res["by_verdict"]["conflict"] == 1 and res["promoted"] == [] and res["held"] == []
    assert _conflict_prov(ad, cid) == "llm-unverified"


# ---------------------------------------------------------------- disputed schematic pads

def _disputed(ad, net="SENSE_A", outline="SENSE_B", name="IN", pages=(2,)):
    path = ad / "boards" / "M" / "netlist.json"
    nl = json.loads(path.read_text())
    nl["source"] = {"file": "Kelp Main.pdf", "sha256": "ab" * 32}
    nl["components"]["U77"] = {"mpn": "BUF-9", "pages": list(pages), "pins": {
        "4": {"name": name, "net": net, "outline_net": outline, "disputed": True, "crosscheck": "disagree"}}}
    nl["nets"][net] = {"pins": ["U77-4"]}
    write_json(path, nl)
    [row] = [q for q in sl.build_queue(ad, ad / "atlases" / next((ad / "atlases").iterdir()).name)[0] if q["kind"] == "pad"]
    return row


def _look_at_pad(tmp_path, ad, atlas, **reading):
    q, _ = sl.build_queue(ad, atlas)
    write_jsonl(atlas / "second_look_queue.jsonl", q)
    pad = next(x for x in q if x["kind"] == "pad")
    write_jsonl(tmp_path / "r.jsonl", [{"id": pad["id"], "reader": "second-look", "found": True, "p": 2, "q": None, **reading}])
    return pad, sl.compare(ad, atlas, tmp_path / "r.jsonl")


def test_a_disputed_pad_is_queued_and_its_reader_is_told_neither_net(tmp_path):
    ad, atlas = _project(tmp_path)
    pad = _disputed(ad)
    assert pad["p"] == [2] and pad["pdf"].endswith("Kelp Main.pdf") and pad["priority"] == 80 and "(IN)" in pad["ask"]
    [batch] = [b for b in sl.batches([pad], 5)]
    prompt = sl.reader_prompt(batch)
    assert "Kelp Main.pdf" in prompt and "Pages: [2]" in prompt and "U77" in prompt and 'pad {"net"}' in prompt
    assert "SENSE_A" not in prompt and "SENSE_B" not in prompt
    assert "SENSE_A" not in json.dumps(pad) and "SENSE_B" not in json.dumps(pad)
    assert "SENSE_B" not in _disputed(ad, name="SENSE_B")["ask"]                # a pin named like the net gives it away


def test_a_pad_reading_confirms_disagrees_or_settles_nothing(tmp_path):
    ad, atlas = _project(tmp_path)
    _disputed(ad)
    for reading, verdict, says in [
            ({"values": {"net": "SENSE_A"}}, "confirmed", ""),
            ({"values": {"net": "SENSE_B"}}, "conflict", "the drawing disagrees"),
            ({"values": {"net": "OTHER"}}, "conflict", "'OTHER'"),
            ({"values": {"net": "Sense-A"}}, "unresolved", "spells"),
            ({"values": {"net": None}}, "unresolved", "no net name"),
            ({"values": {"net": "SENSE_A"}, "p": 9}, "unresolved", "page 9"),
            ({"found": False}, "unresolved", "")]:
        _, [row] = _look_at_pad(tmp_path, ad, atlas, **reading)
        assert row["verdict"] == verdict and says in " ".join(row["why"]), reading


def test_a_recorded_pad_verdict_settles_the_pad_or_keeps_it_disputed_without_asking_again(tmp_path):
    from embarch_atlas import hw
    from embarch_atlas.factstore import padlook
    for net, settled in (("SENSE_A", True), ("SENSE_B", False)):
        ad, atlas = _project(tmp_path / net)
        _disputed(ad)
        pad, rows = _look_at_pad(tmp_path, ad, atlas, values={"net": net})
        write_jsonl(tmp_path / "v.jsonl", rows)
        assert sl.record(ad, atlas, tmp_path / "v.jsonl")["added"] == 1
        rev = pad["id"].split(":")[1].split("@", 1)[1]
        found, why = padlook.verdict(ad, hw.base_board(ad, "M", rev)[0], "M", rev, "U77", "4")
        assert bool(found) is settled and (settled or "conflict" in why)
        q, st = sl.build_queue(ad, atlas)
        assert not [x for x in q if x["kind"] == "pad"] and st["frozen"] == (0 if settled else 1)
        _disputed(ad, outline="SENSE_C")                                       # the netlist changed: asked again


def test_a_pad_whose_netlist_changed_since_the_queue_is_not_judged(tmp_path):
    ad, atlas = _project(tmp_path)
    _disputed(ad)
    _look_at_pad(tmp_path, ad, atlas, values={"net": "SENSE_A"})
    _disputed(ad, outline="SENSE_C")
    [row] = sl.compare(ad, atlas, tmp_path / "r.jsonl")
    assert row["verdict"] == "unresolved" and "changed since" in row["why"][0]


def test_one_page_number_of_two_drawings_makes_two_batches():
    q = [{"id": i, "doc": "sch:M", "p": [2], "pdf": f"{i}.pdf", "priority": 1, "ask": "", "key": i} for i in ("a", "b")]
    assert sorted(b["pdf"] for b in sl.batches(q, 5)) == ["a.pdf", "b.pdf"]
