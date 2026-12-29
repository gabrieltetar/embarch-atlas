from __future__ import annotations

import pytest

import factstore_fixture as fx
import serve_calls as sc

SCH = "hull-schematic-a"
ON = "on"


def pad(number: str, name: str | None, net: str | None, **more) -> dict:
    v = {"part": "part:hull:U6", "number": number, "name": name, "net": f"net:hull:{net}" if net else None, **more}
    return fx.fact(f"pad:hull:U6:{number}", v, [fx.page(SCH, 6)])


def note(name: str, about: str) -> dict:
    return fx.fact(f"note:hull:{name}", {"text": f"{name} is a no-connect", "about": [about]}, [fx.page(SCH, 6)], prov="llm-verified")


def facts() -> list[dict]:
    nets = [fx.fact(f"net:hull:{n}", {"name": n, "named": True, "role": "signal"}, [fx.page(SCH, 6)]) for n in ("TIDE_A", "TIDE_B", "TIDE_C")]
    return nets + [
        fx.fact("part:hull:U6", {"ref": "U6", "mpn": "KELPSV-1", "fitted": True}, [fx.page(SCH, 6)]),
        pad("1", "NC", "TIDE_A", no_connect=True), pad("2", "NC", "TIDE_B"), pad("3", "FLOAT", None, no_connect=True), pad("4", "OUT", None),
        pad("5", "SPARE", "TIDE_C"), note("tide-a", "net:hull:TIDE_A"), note("tide-c", "net:hull:TIDE_C")]


@pytest.fixture
def tide(tmp_path):
    return sc.make(tmp_path, facts())


def call(tide, net: str, **switches) -> str:
    out, err = sc.t6(*tide, **switches).call("net", {"net": net})
    assert not err
    return out


def lines(out: str) -> list[str]:
    return [x for x in out.splitlines() if x.startswith("no-connect: ")]


def test_the_sheets_marker_outranks_the_pin_name_and_the_note(tide):
    out = call(tide, "TIDE_A", ATLAS_ABSENT=ON)
    assert lines(out) == ["no-connect: pad:hull:U6:1 (marked on the sheet, hull-schematic-a p6, deterministic)"]


def test_without_a_marker_the_name_and_the_note_still_tell(tide):
    assert lines(call(tide, "TIDE_B", ATLAS_ABSENT=ON)) == ["no-connect: pad:hull:U6:2 (pin named NC)"]
    assert lines(call(tide, "TIDE_C", ATLAS_ABSENT=ON)) == ["no-connect: note:hull:tide-c tide-c is a no-connect"]


def test_the_pad_row_shows_the_marker_and_says_nothing_without_one(tide):
    row = next(x for x in call(tide, "TIDE_A").splitlines() if x.startswith("pad:hull:U6:1 | "))
    assert row.split(" | ")[1:4] == ["pad 1 (NC) net=net:hull:TIDE_A no-connect marked on the sheet", "hull-schematic-a p6", "deterministic"]
    row = next(x for x in call(tide, "TIDE_C").splitlines() if x.startswith("pad:hull:U6:5 | "))
    assert "connect" not in row


def test_a_marked_pad_on_no_net_is_answered_and_an_unmarked_one_is_a_gap(tide):
    assert "end: answered\n" in call(tide, "U6-3")
    assert "end: in part: pad:hull:U6:4 is on no net" in call(tide, "U6-4")
