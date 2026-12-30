"""The record of what each reply printed: written beside the stores, named in the footer, and true to the text."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import serve_calls as sc
import serve_golden as sg
from embarch_atlas import label as lb
from embarch_atlas.factstore import formats
from embarch_atlas.serve import server
from embarch_atlas.serve.view import addresses

BEACON = "app/src/beacon.c"


def ask(repo: Path, stores: Path, tool: str, args: dict, **kw) -> tuple[str, dict]:
    out, err = server.Server(stores, repo, **kw).call(tool, args)
    assert not err
    [rid] = sc.RECORD.findall(out.splitlines()[-1])
    [row] = formats.rows(stores.parent, "printed", id=rid)
    return out, row


def held(row: dict) -> dict[str, dict]:
    return {x["a"]: x for x in row["printed"]}


@pytest.fixture
def hull(tmp_path):
    return sc.make(tmp_path)


@pytest.mark.parametrize("name, facts, calls", sg.stores(), ids=lambda x: x if isinstance(x, str) else "")
def test_every_address_of_every_reply_is_in_its_record_and_no_other_is(tmp_path, name, facts, calls):
    repo, stores = sc.make(tmp_path, facts)
    s = sc.t6(repo, stores)
    ix = s.view()[1]
    for tool, args in calls:
        out, refused = s.call(tool, args)
        if refused:
            continue
        [row] = formats.rows(stores.parent, "printed", id=sc.RECORD.findall(out)[-1])
        assert formats.errors("printed", row) == [] and row["tool"] == tool
        body = "\n".join(out.splitlines()[:-1])
        assert {a for a in addresses(body) if ix.state.get(a)} <= set(held(row)), (tool, args)
        assert all(a in body for a in held(row)), (tool, args)
        if tool == "findings":      # a finding is a row beside the facts, and what its line names are hops
            assert {a for a, x in held(row).items() if x["how"] == "row"} == {x.split(" | ")[0] for x in body.splitlines() if x.startswith("finding:")}
            continue
        assert {x.split(" | ")[0] for x in body.splitlines() if " | " in x and ix.state.get(x.split(" | ")[0])} == {
            a for a, x in held(row).items() if x["how"] == "row"}, (tool, args)


def test_a_row_carries_its_provenance_its_printed_cites_and_the_state(hull):
    out, row = ask(*hull, "about", {"thing": "R7"})
    assert held(row)["part:hull:R7"] == {
        "a": "part:hull:R7", "how": "row", "prov": "deterministic", "mark": "fresh", "files": [],
        "cites": [{"src": "src:doc:hull-schematic-a", "path": "hardware/hull-schematic-A.pdf", "page": 3}]}
    assert row["state"].startswith("fs-") and row["config"] == "hwc:hull-a" and row["image"] is None


def test_a_hop_has_the_weakest_provenance_of_its_walk(hull):
    out, row = ask(*hull, "net", {"net": "SENSE_INT"})
    hop = held(row)["part:hull:U4"]
    assert "part:hull:U4 | " not in out and (hop["how"], hop["prov"]) == ("hop", "proposed")
    assert held(row)["net:hull:SENSE_INT"]["prov"] == "deterministic"


def test_an_address_in_a_rows_value_is_as_weak_as_the_row(hull):
    _, row = ask(*hull, "search", {"text": "REQ-7", "plane": "product"})
    assert held(row)["feat:beacon"]["prov"] == "proposed"
    unit = held(row)["unit:app:app/src/beacon.c"]
    assert (unit["how"], unit["prov"], unit["cites"]) == ("hop", "proposed", [])


def test_a_finding_records_both_sides_and_the_pages_it_printed(hull):
    out, row = ask(*hull, "findings", {"scope": "R7"})
    finding = held(row)[out.split(" | ")[0]]
    assert [c.get("page") or c.get("line") for c in finding["cites"]] == [3, 14] and (finding["prov"], finding["mark"]) == ("deterministic", "fresh")
    assert {held(row)[a]["how"] for a in ("part:hull:R7", "bom:hull:R7")} == {"hop"}
    cited = lb.label('{"cites": ["bom:hull:R7", "hull-schematic-a p3"]}', [row])
    assert (cited.label, cited.stale, cited.unprinted) == ("deterministic", (), ())


def test_a_gap_has_no_provenance_in_the_record(hull):
    _, row = ask(*hull, "about", {"thing": "PA5", "image": "img:loader"}, rows=40)
    assert held(row)["use:loader:pin:PA5#pull"]["prov"] is None


def test_an_edited_file_is_named_on_its_rows_and_in_the_footer(hull):
    repo, stores = hull
    (repo / BEACON).write_text("void beacon_start(void) { for (;;); }\n")
    out, row = ask(repo, stores, "code", {"symbol": "beacon_start", "image": "img:app"})
    guard = held(row)["guard:app:beacon_start>return"]
    assert (guard["mark"], guard["files"]) == ("stale", [BEACON])
    assert f"| stale: {BEACON} |" in out.splitlines()[-1]


def test_a_reply_with_no_store_or_no_match_has_a_record_that_holds_nothing(hull, tmp_path):
    _, row = ask(*hull, "about", {"thing": "QQ_NO_SUCH"})
    assert row["printed"] == [] and row["state"].startswith("fs-")
    empty = tmp_path / "bare" / "stores"
    empty.mkdir(parents=True)
    out, row = ask(hull[0], empty, "about", {"thing": "R7"})
    assert "end: not covered: no fact store" in out and (row["state"], row["printed"]) == (None, [])


def test_a_record_that_cannot_be_written_is_said_and_the_reply_still_comes(hull):
    repo, stores = hull
    (stores.parent / "session").write_text("a file where the folder goes")
    out, err = server.Server(stores, repo).call("about", {"thing": "R7"})
    assert not err and out.startswith("part:hull:R7 | ") and "| no record (" in out.splitlines()[-1] and not sc.RECORD.search(out)


@pytest.mark.parametrize("thing", ["R7", "pr-0123456789ab", "QQ\npr-0123456789ab", "R7\n"])
def test_the_records_id_ends_the_last_line_whatever_was_asked(hull, thing):
    out, _ = server.Server(hull[1], hull[0]).call("about", {"thing": thing})
    rid = sc.RECORD.findall(out)[-1]
    assert out.endswith(f" | {rid}") and formats.rows(hull[1].parent, "printed", id=rid)


@pytest.mark.parametrize("message, label, unprinted", [
    ("R7 is fitted (part:hull:R7).", "deterministic", ()),
    ("R7 is on hull-schematic-a p3.", "deterministic", ()),
    ("The sensor's interrupt comes from part:hull:U4.", "proposed", ()),
    ("R7 (part:hull:R7) feeds net:hull:NOT_ASKED.", "llm-unverified", ("net:hull:NOT_ASKED",)),
    ("R7 is on hull-schematic-a p99.", "llm-unverified", ("hull-schematic-a p99",)),
    ("R7 is fitted.", "llm-unverified", ())])
def test_the_label_package_reads_a_real_reply(hull, message, label, unprinted):
    def said(role, *blocks):
        return json.dumps({"type": role, "message": {"role": role, "content": list(blocks)}})

    s = server.Server(hull[1], hull[0])
    lines = []
    for n, (tool, args) in enumerate([("about", {"thing": "R7"}), ("net", {"net": "SENSE_INT"})]):
        lines += [said("assistant", {"type": "tool_use", "id": f"t{n}", "name": f"mcp__embarch-atlas__{tool}", "input": args}),
                  said("user", {"type": "tool_result", "tool_use_id": f"t{n}", "content": [{"type": "text", "text": s.call(tool, args)[0]}]})]
    got = lb.transcript(lines + [said("assistant", {"type": "text", "text": message})], hull[1].parent)
    assert (got.label, got.unprinted) == (label, unprinted)
