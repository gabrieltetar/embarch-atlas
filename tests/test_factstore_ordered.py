"""The list a board is ordered from: which file it is, its facts, and what it says against the drawing."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import pytest

import bom_synth as bs
import factstore_translation as tl
from embarch_atlas import states
from embarch_atlas.factstore import ordered, readers, rules
from embarch_atlas.factstore import store as st
from embarch_atlas.serve import server, stores
from test_factstore_hwconfigs import reworked

RULE = ordered.RULE
PARTS = {**{f"R{n}": ("RES-10K-0402", "10K") for n in range(10, 30)}, **{f"C{n}": ("CAP-100N-0402", "100nF") for n in range(10, 30)},
         "U5": ("QX5500AB", None), "U6": ("QX6600-33", None), "D1": ("LED-RED", None), "D2": ("LED-RED", None), "J5": ("CONN-6P", None)}
SENT = [("U1", tl.MCU_MPN), ("U2", tl.SENSOR_MPN), ("C1", "CAP-0402")]


def atlas(root: Path) -> dict:
    """Top with enough parts for a list to be told from another, and what the drawing's own part data says of them."""
    t = tl.make(root)
    folder = t["atlas"] / "boards" / "Top"
    nl = json.loads((folder / "netlist.json").read_text())
    for ref, (mpn, value) in PARTS.items():
        nl["components"][ref] = tl.component({"1": tl.pin(None, "VCC"), "2": tl.pin(None, "GND")}, mpn=mpn, value=value)
    tl.put(folder / "netlist.json", nl)
    tl.put(folder / "bom.json", [{"ref": r, "mpn": c["mpn"], "value": c["value"], "dni": c["dni"], "pins": 2, "comment": c["value"], "in_bom": True}
                                 for r, c in nl["components"].items()])
    t["request"]["label"] = stores.tree_key(t["fw"])
    return t


def lines(change: dict | None = None, drop: tuple = ()) -> list[list]:
    """One line a part number, as drawn, but for the references `change` gives another (number, description[, fitted])."""
    held = {"R1": ("RES-4K7", "RES 4.7 kOhm"), **{r: (m, "") for r, m in SENT}, "F1": ("FUSE-750", ""), "Y2": ("XTAL-32K", ""), "J1": ("CONN-4P", "")}
    held |= {r: (m, {"R": "Résistance 10 kOhm 1%", "C": "CAP CER 100NF 16V"}.get(r[0], "")) for r, (m, _) in PARTS.items()} | (change or {})
    by: dict[tuple, list[str]] = {}
    for ref, said in held.items():
        if ref not in drop:
            by.setdefault(said, []).append(ref)
    return [bs.HEAD] + [bs.line(", ".join(refs), said[0], description=said[1], fitted=(*said, "Fitted")[2]) for said, refs in by.items()]


def built(t: dict, out: Path) -> st.Store:
    store = readers.build(t["roots"], t["request"], out)
    assert st.check(store) == []
    return store


def found(store: st.Store, state: str = "raised") -> dict[str, dict]:
    return {f["key"].replace("hwc:probe|", ""): f for f in store.findings
            if f["rule"].startswith(RULE) and f["state"] == state and f["config"] == "hwc:probe" and f["subject"] != ["board:base"]}


def said(f: dict) -> list:
    return [s["value"] for s in f["sides"]]


def serve(store: Path, repo: Path) -> server.Server:
    p = argparse.ArgumentParser()
    server.add_arguments(p)
    return server.from_args(p.parse_args(["--stores", str(store.parent), "--repo", str(repo)]))


@pytest.fixture
def as_built(monkeypatch):
    """The ledger answers for a state with a build only; these stores hold the hardware alone."""
    monkeypatch.setattr(stores, "has_firmware", lambda store: True)


def config(t: dict, text: str) -> None:
    path = t["atlas"] / "atlas.toml"
    path.write_text(path.read_text().replace('pdf = "Kelp Top Rev2.pdf"\n', 'pdf = "Kelp Top Rev2.pdf"\n' + text))


def test_a_list_that_agrees_raises_nothing_and_is_cited_by_sheet_and_row(tmp_path):
    t = atlas(tmp_path)
    rows = lines()
    bs.workbook(t["hardware"] / "Order list.xlsx", {"Rev B": rows, "Legend": [["Colour", "Meaning"], ["red", "changed"]]})
    store = built(t, tmp_path / "s")
    assert found(store) == {} and found(store, "not-run") == {}
    line = store.get("bom:top:C12@ordered")
    assert line["v"] == {"ref": "C12", "value": st.quantity("100 nF"), "text": "CAP CER 100NF 16V", "mpn": "CAP-100N-0402", "fitted": True}
    at = next(n for n, r in enumerate(rows, 1) if "C12" in r[0])
    assert line["cites"] == [{"src": "src:doc:top.Order-list.xlsx", "key": f"Rev B row {at}"}]
    assert store.sources["src:doc:top.Order-list.xlsx"]["path"] == "embarch/hardware/Order list.xlsx"
    assert store.covered("bom", "board:top") and "Legend (no part list)" in store.get("note:top:bill.not-read")["v"]["text"]
    assert store.get("bom:top:C12")["cites"][0]["src"] == "src:doc:top.schematic"       # the drawing's own part data stands beside it


def test_each_way_a_part_can_differ_is_one_finding_for_the_parts_that_differ_alike(tmp_path):
    t = atlas(tmp_path)
    change = {"R11": ("RES-12K-0402", "RES 12 kOhm"), "R12": ("RES-12K-0402", "RES 12 kOhm"), "U6": ("QX6600-18", ""), "J5": ("CONN-6P", "", "Not Fitted"),
              "U5": ("QX5500ABTR", ""), "X9": ("OSC-1", "")}
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines(change, drop=("D1", "D2"))})
    rows = found(built(t, tmp_path / "s"))
    assert {k: said(f) for k, f in rows.items()} == {
        f"{RULE}-value|part:top:R11,part:top:R12": ["10000 Ohm (RES-10K-0402)", "12000 Ohm (RES-12K-0402)"],
        f"{RULE}-mpn|part:top:U6": ["QX6600-33", "QX6600-18"],
        f"{RULE}-fitted|part:top:J5": ["fitted", "not fitted"],
        f"{RULE}-present|part:top:D1,part:top:D2": ["LED-RED", None],
        f"{RULE}-present|bom:top:X9@ordered": ["OSC-1", None],
        f"{RULE}-mpn-form|board:top": ["1 part number(s) as drawn", "QX5500AB / QX5500ABTR"]}
    assert all(s["cites"] or s.get("absent") for f in rows.values() for s in f["sides"])


def test_a_list_of_another_revision_is_one_finding_with_its_rows_behind_it(tmp_path, as_built):
    t = atlas(tmp_path)
    change = {f"R{n}": (f"RES-{n}K", f"RES {n + 1} kOhm") for n in range(10, 30)}
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev C": lines(change)})
    [(key, f)] = found(built(t, tmp_path / "stores" / "s")).items()
    assert key == f"{RULE}|board:top" and said(f)[0].startswith("20 differences over ") and said(f)[1] == "20 value"
    assert "a file that says Rev C, and the drawing's file says Rev 2" in f["reason"] and "bom:top:R20@ordered" in f["premises"]
    s = serve(tmp_path / "stores" / "s", t["fw"])
    text, _ = s.call("findings", {"scope": RULE})
    assert "R10: value | part:top:R10 = 10000 Ohm (RES-10K-0402) | bom:top:R10@ordered = 11000 Ohm (RES-10K)" in text and "more: " in text
    text, _ = s.call("findings", {"scope": "R20"})
    assert "R20: value" in text and "R21: value" not in text


def test_an_ordered_part_is_shown_with_its_part_only_when_it_differs(tmp_path):
    t = atlas(tmp_path)
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines({"U6": ("QX6600-18", "")}, drop=("D1",))})
    built(t, tmp_path / "stores" / "s")
    s = serve(tmp_path / "stores" / "s", t["fw"])
    text = {ref: s.call("about", {"thing": ref})[0] for ref in ("U6", "D1", "D2")}
    assert "mpn=QX6600-18" in text["U6"] and "not as drawn in part number" in text["U6"] and "top.b.xlsx Rev A row " in text["U6"]
    assert "drawn and not ordered" in text["D1"] and "ordered" not in text["D2"]


def test_lists_that_fit_alike_are_a_question_and_the_engineers_answer_settles_it(tmp_path):
    t = atlas(tmp_path)
    book = bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines(), "Rev B": lines({"U6": ("QX6600-18", "")})})
    store = built(t, tmp_path / "s1")
    [row] = found(store, "not-run").values()
    assert row["reason"].startswith("Which list is board Top ordered from? 2 fit it alike: b.xlsx, sheet Rev A") and "bom_sheet" in row["reason"]
    assert not any(f["a"].endswith("@ordered") for f in store.select(kind="bom", held=True)) and not store.covered("bom", "board:top")
    config(t, f'bom = "{book.name}"\nbom_sheet = "Rev B"\n')
    store = built(t, tmp_path / "s2")
    assert list(found(store)) == [f"{RULE}-mpn|part:top:U6"] and "Rev A" in store.get("note:top:bill.not-read")["v"]["text"]


def test_the_sheet_of_the_drawings_declared_revision_is_taken(tmp_path):
    t = atlas(tmp_path)
    config(t, 'rev = "B"\n')
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines(), "Rev B": lines({"U6": ("QX6600-18", "")})})
    assert list(found(built(t, tmp_path / "s"))) == [f"{RULE}-mpn|part:top:U6"]


def test_the_revision_in_the_drawings_file_name_settles_it_where_none_is_declared(tmp_path):
    t = atlas(tmp_path)
    path = t["atlas"] / "atlas.toml"
    path.write_text(path.read_text().replace("Kelp Top Rev2.pdf", "Kelp Top v1.4.B Release.pdf"))
    (t["hardware"] / "Kelp Top Rev2.pdf").rename(t["hardware"] / "Kelp Top v1.4.B Release.pdf")
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines(), "Rev B": lines({"U6": ("QX6600-18", "")})})
    assert list(found(built(t, tmp_path / "s"))) == [f"{RULE}-mpn|part:top:U6"]


def test_a_chip_and_an_inductor_stand_alone_beside_a_long_list_of_resistors(tmp_path):
    t = atlas(tmp_path)
    change = {f"R{n}": (f"RES-{n}K", f"RES {n + 1} kOhm") for n in range(10, 30)}
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev C": lines({**change, "U6": ("QX6600-18", "")})})
    store = built(t, tmp_path / "stores" / "s")
    rows = found(store)
    whole = rows.pop(f"{RULE}|board:top")
    assert said(whole)[1] == "20 value"
    [chip] = rows.values()
    assert chip["subject"] == ["part:top:U6"] and "QX6600-18" in said(chip)[1]


def test_a_list_that_differs_nearly_everywhere_is_one_finding_chips_first():
    def d(ref):
        return ordered.Difference("mpn", "a" + ref, "b", [ref])
    few, many = ([d(f"U{n}") for n in range(k)] + [d(f"R{n}") for n in range(20)] for k in (3, 40))
    assert [x.refs[0] for x in ordered.folded(few)] == [f"R{n}" for n in range(20)]
    assert ordered.folded(many) == many and ordered.folded(many[:12]) == []


def test_a_file_that_is_named_and_missing_or_of_another_board_is_said(tmp_path):
    t = atlas(tmp_path)
    bs.table(t["hardware"] / "other.csv", [bs.HEAD] + [bs.line(r, f"OTHER-{r}") for r in PARTS])
    [row] = found(built(t, tmp_path / "s1"), "not-run").values()
    assert "its part numbers are not this board's" in row["reason"]
    config(t, 'bom = "gone.xlsx"\n')
    [row] = found(built(t, tmp_path / "s2"), "not-run").values()
    assert "gone.xlsx" in row["reason"]


def test_a_quantity_that_is_not_the_number_of_references_is_a_note_on_its_parts(tmp_path):
    t = atlas(tmp_path)
    rows = lines()
    at = next(n for n, r in enumerate(rows) if r[5] == "LED-RED")
    rows[at][1] = 3
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": rows})
    note = built(t, tmp_path / "s").get(f"note:top:bill.row-{at + 1}")
    assert "quantity 3 for 2 references" in note["v"]["text"] and note["v"]["about"] == ["part:top:D1", "part:top:D2"]


def test_an_unread_reference_withholds_that_the_list_is_whole(tmp_path):
    t = atlas(tmp_path)
    rows = lines(drop=("D1",))
    rows.append(bs.line("see note", "GLUE-1", qty=1, description="glue"))
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": rows})
    store = built(t, tmp_path / "s")
    assert not store.covered("bom", "board:top") and found(store) == {}
    assert [f["reason"] for f in found(store, "not-run").values()] == ["nothing says every bom of the board was read"]


def test_a_rework_of_an_ordered_part_is_no_fault_of_the_order_and_can_fix_one(tmp_path):
    t = atlas(tmp_path)
    op = lambda ref, value, mpn: {"op": "value", "ref": ref, "value": value, "mpn": mpn, "expect": {"value": "10K"}}
    reworked(t, [("right", [op("R11", "12K", "RES-12K-0402")]), ("tune", [op("R15", "22K", "RES-22K-0402")])])
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines({"R11": ("RES-12K-0402", "RES 12 kOhm")})})
    rows = {(f["config"], f["state"]): f["subject"] for f in built(t, tmp_path / "s").findings if f["rule"].startswith(RULE) and f["state"] != "not-run"}
    assert rows == {("hwc:probe", "raised"): ["part:top:R11"], ("hwc:probe-top-right", "fixed"): ["part:top:R11"], ("hwc:probe-top-tune", "raised"): ["part:top:R11"]}


def test_a_part_proposed_for_its_datasheet_is_still_held_against_the_order(tmp_path):
    t = atlas(tmp_path)
    bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines({"U6": ("QX6600-18", "")})})
    store = built(t, tmp_path / "s")
    facts = copy.deepcopy(store.facts)
    run = lambda: [f for f in rules.run(st.Store(store.manifest, list(store.sources.values()), facts)) if f["rule"] == f"{RULE}-mpn"]
    next(f for f in facts if f["a"] == "part:top:U6")["prov"] = "proposed"
    [f] = run()
    assert f["state"] == "raised" and f["sides"][0]["fact"] == "bom:top:U6" and f["prov"] == "deterministic"
    next(f for f in facts if f["a"] == "bom:top:U6")["prov"] = "proposed"
    [f] = run()
    assert f["state"] == "not-run" and said(f) == ["QX6600-33", "QX6600-18"] and f["reason"].endswith("if it holds, the two disagree")


def test_a_changed_list_makes_its_facts_and_findings_stale_and_the_next_load_reads_it(tmp_path, as_built):
    t = atlas(tmp_path)
    book = bs.workbook(t["hardware"] / "b.xlsx", {"Rev A": lines({"U6": ("QX6600-18", "")})})
    store = built(t, tmp_path / "stores" / "s")
    key = states.hardware_key(t["atlas"])
    assert "stale(" not in serve(tmp_path / "stores" / "s", t["fw"]).call("findings", {"scope": "U6"})[0]
    bs.workbook(book, {"Rev A": lines()})
    text, _ = serve(tmp_path / "stores" / "s", t["fw"]).call("findings", {"scope": "U6"})
    assert "stale(embarch/hardware/b.xlsx)" in text and states.hardware_key(t["atlas"]) != key
    assert st.coverage_marks(store, readers.versions(store, t["roots"])["versions"])["bom|board:top"]["mark"] == "stale"


@pytest.mark.parametrize("a,b,alike", [
    ("AB1234CD", "AB-1234-CD", True), ("AB1234CD", "AB1234CDTR", True), ("LM1117-3.3", "LM1117-3.3/NOPB", True), ("ERJ-2RKF100", "ERJ-2RKF1001", False),
    ("QX6600-33", "QX6600-18", False), ("LM358", "LM358DR", False), ("AB1234CD", "AB1234CD-LONGER", False)])
def test_what_an_order_suffix_is(a, b, alike):
    assert ordered.same_form(a, b) is alike and ordered.same_form(b, a) is alike
