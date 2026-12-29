from __future__ import annotations

import copy

import pytest

from embarch_atlas.factstore import formats
from embarch_atlas.factstore import store as st

CITE = {"src": "src:doc:kelp-gauge", "path": "docs/kelp-gauge.pdf", "page": 7}
PRINTED = {"id": "pr-0123456789ab", "at": "2031-05-06T07:08:09Z", "tool": "net", "state": "fs-0123456789ab", "image": "img:kelp", "config": "hwc:top-b",
           "printed": [{"a": "pad:top:U1:2", "how": "row", "prov": "deterministic", "mark": "fresh", "files": [], "cites": [CITE]}]}
DRAFT = {"id": "dr-0123456789ab", "at": "2031-05-06T07:08:09Z", "by": "a-model", "state": "fs-0123456789ab", "image": None, "config": "hwc:top-b",
         "claim": {"subject": "part:top:C4", "predicate": "decouples", "object": "net:top:VDD"}, "cites": [CITE], "why": "drawn beside U1 pin 3"}
GOOD = {
    "printed": PRINTED,
    "ledger": {"session": "s-1", "agent": None, "record": PRINTED},
    "worklist": DRAFT,
    "answers": {"id": "a-1", "kind": "draft", "by": "Ada", "on": "2031-05-06", "text": "yes, that is its decoupling", "draft": "dr-0123456789ab",
                "verdict": "confirmed"},
    "corrections": {"answer": "a-1", "on": "2031-05-06", "predicate": "on-net", "fact": "pad:top:U1:2", "was": "net:top:A", "now": "net:top:B",
                    "prov": "llm-verified"},
    "waivers": {"id": "w-1", "verdict": "accepted", "finding": "bom-vs-schematic:value|hwc:top-b|part:top:R1", "by": "Ada", "on": "2031-05-06",
                "text": "either value works", "covers": {"part:top:R1|*": "0" * 64}},
    "refused": {"writer": "board", "claim": {"subject": "part:top:U1", "predicate": "admires", "object": "net:top:A"}, "reasons": ["not a predicate"]},
}


def test_the_contract_lists_the_formats_and_each_example_is_one():
    assert set(st.contract()["formats"]) == set(GOOD)
    for name, row in GOOD.items():
        assert formats.errors(name, row) == [], name


@pytest.mark.parametrize("name, change", [
    ("printed", lambda r: r.pop("printed")), ("printed", lambda r: r["printed"][0].pop("prov")), ("printed", lambda r: r["printed"][0]["cites"][0].pop("page")),
    ("printed", lambda r: r["printed"][0].update(prov="certain")), ("ledger", lambda r: r["record"].pop("tool")), ("ledger", lambda r: r.pop("session")),
    ("worklist", lambda r: r.update(cites=[])), ("worklist", lambda r: r["claim"].update(predicate="admires")),
    ("worklist", lambda r: r["claim"].update(object="part:top:U1")), ("worklist", lambda r: r.pop("claim")), ("worklist", lambda r: r.update(bridge={})),
    ("answers", lambda r: r.pop("text")), ("answers", lambda r: r.update(by="")), ("answers", lambda r: r.pop("draft")),
    ("answers", lambda r: r.update(kind="part", part="top:R1", field="fitted", value="no")), ("corrections", lambda r: r.update(predicate="admires")),
    ("waivers", lambda r: r.update(covers={})), ("waivers", lambda r: r.update(finding="R1")), ("refused", lambda r: r.update(reasons=[])),
])
def test_a_row_that_breaks_its_format_is_refused_and_not_written(tmp_path, name, change):
    row = copy.deepcopy(GOOD[name])
    change(row)
    assert formats.errors(name, row)
    with pytest.raises(formats.Refused):
        formats.write(tmp_path, name, row, **keys(name))
    assert list(tmp_path.iterdir()) == []


def keys(name: str) -> dict:
    return {"printed": {"id": PRINTED["id"]}, "ledger": {"session": "s-1"}}.get(name, {})


def test_a_row_goes_where_the_contract_says_and_a_second_one_is_added(tmp_path):
    for name, row in GOOD.items():
        one = st.contract()["formats"][name].get("one", False)
        for _ in range(2):
            out = formats.write(tmp_path, name, row, **keys(name))
        assert out == formats.path(tmp_path, name, **keys(name)) and tmp_path in out.parents
        assert formats.rows(tmp_path, name, **keys(name)) == [row] * (1 if one else 2)
    assert formats.rows(tmp_path / "none", "worklist") == []


def test_a_session_name_never_leaves_its_folder(tmp_path):
    with pytest.raises(formats.Refused):
        formats.path(tmp_path, "ledger", session="../elsewhere")


def test_a_correction_may_name_a_field_that_is_no_relation():
    assert formats.errors("corrections", {**GOOD["corrections"], "predicate": "part.value"}) == []
    assert formats.errors("corrections", {**GOOD["corrections"], "predicate": "pad.net"})
