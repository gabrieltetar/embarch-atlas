"""`update` without a target: what a script redoes by itself, what it leaves for an LLM page by page, and the engineer's files it keeps."""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pymupdf
import pytest

import datasheet_synth as ds
import zephyr_states as z
from embarch_atlas import boardfiles, cli, common, freeze, hw, pinnames, project, renew, rework, states, translate
from embarch_atlas import records as R
from embarch_atlas import smartpdf as sp
from embarch_atlas.factstore import padlook
from embarch_atlas.factstore import store as st
from test_geom import build_rails

DOC = "syn1234@norev"
PDF = "rails_schematic.pdf"
CONFIG = f'\n[[boards]]\nlabel = "rails"\npdf = "{PDF}"\n'


@pytest.fixture
def top(tmp_path):
    fw, sources = tmp_path / "fw", tmp_path / "sources"
    sources.mkdir()
    subprocess.run(["git", "init", "-q", str(fw)], check=True)
    return {"fw": fw, "sources": sources, "ad": fw / "embarch" / "atlas"}


def update(top: dict) -> dict:
    ad = top["ad"]
    if not (ad / project.CONFIG_NAME).is_file():
        project.init(top["fw"], ad, str(top["sources"]))
    return renew.run(ad)


def board(top: dict) -> dict:
    """A project of one board, translated."""
    build_rails(top["sources"] / PDF)
    project.init(top["fw"], top["ad"], str(top["sources"]))
    config = top["ad"] / project.CONFIG_NAME
    config.write_text(config.read_text() + CONFIG)
    return update(top)


def netlist(top: dict) -> Path:
    return top["ad"] / "boards" / "rails" / "netlist.json"


def net(top: dict, ref: str, pad: str = "1") -> str:
    return common.read_json(netlist(top))["components"][ref]["pins"][pad]["net"]


def older(top: dict) -> None:
    """The netlist an older translator left: the PDF's own net list, taken as it is."""
    sp.run(top["ad"], top["sources"] / PDF, "rails", geometry=False)
    held = common.read_json(netlist(top))
    del held["translator"]
    common.write_json(netlist(top), held)
    assert net(top, "R12") == "VRAW"


# ---------------------------------------------------------------- the translator

def imports(path: Path) -> set[str]:
    out = set()
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.ImportFrom) and n.level == 1:
            out |= {n.module.split(".")[0]} if n.module else {a.name for a in n.names}
    return {f"{x}.py" for x in out}


def test_the_digest_covers_the_code_that_decides_a_netlist():
    here = Path(sp.__file__).parent
    others = {"common.py", "project.py", "boardfiles.py", "library.py"}            # files and folders, never what a netlist says
    assert set().union(*(imports(here / name) for name in sp.TRANSLATOR_CODE)) <= {*sp.TRANSLATOR_CODE, *others}


def test_a_board_an_older_translator_made_is_translated_again_and_the_moved_pads_are_named(top):
    board(top)
    good = netlist(top).read_bytes()
    older(top)
    [line] = update(top)["boards"]
    assert "translated again" in line and "2 pads on another net: R12-1 VRAW -> +VREG, R13-1 VRAW -> +VREG" in line
    assert netlist(top).read_bytes() == good and update(top)["boards"] == []


def test_the_engineers_files_survive_and_what_no_longer_holds_is_named(top):
    board(top)
    ad = top["ad"]
    older(top)
    pinnames.declare(ad, "rails", "R11", "1", "SENSE", prov="engineer-confirmed")
    rev = boardfiles.revisions(ad, "rails")[-1]
    for name, ref in (("holds", "R11"), ("moves", "R12")):
        path = top["fw"] / f"{name}.json"
        common.write_json(path, {"schema": 1, "board": "rails", "reworks": [
            {"id": f"rw:rails:{name}", "name": name, "base": rev, "ops": [{"op": "dnp", "ref": ref, "expect": {}}]}]})
        assert rework.ingest(ad, path)[0] == [f"rw:rails:{name}"]
        rework.confirm(ad, f"rw:rails:{name}", "said in a test")
    beside = {name: (ad / "boards" / "rails" / name).read_bytes() for name in ("pin_names.json", "reworks.json")}
    [line] = update(top)["boards"]
    assert "to confirm again: rw:rails:moves" in line and "rw:rails:holds" not in line
    assert {name: (ad / "boards" / "rails" / name).read_bytes() for name in beside} == beside
    assert common.read_json(netlist(top))["components"]["R11"]["pins"]["1"]["name"] == "SENSE"
    assert hw.rework_status(ad, hw.rework(ad, "rw:rails:holds"))[0] == "confirmed"


def test_a_second_look_holds_where_the_pad_reads_the_same(top):
    build_rails(top["sources"] / PDF, sense_label=True)
    project.init(top["fw"], top["ad"], str(top["sources"]))
    config = top["ad"] / project.CONFIG_NAME
    config.write_text(config.read_text() + CONFIG)
    update(top)
    ad, rev = top["ad"], boardfiles.revisions(top["ad"], "rails")[-1]
    held = common.read_json(netlist(top))
    [(ref, pad), *_] = [(r, n) for r, c in held["components"].items() for n, p in c["pins"].items() if padlook.is_disputed(p, held)]
    held, _ = hw.base_board(ad, "rails", rev)
    key = padlook.pad_key(held, "rails", rev, ref, pad)
    common.write_json(ad / padlook.path_of(key), {"id": padlook.pad_id("rails", rev, ref, pad), "key": key, "kind": padlook.KIND, "reader": padlook.READER,
                                                  "verdict": "confirmed", "value": held["components"][ref]["pins"][pad]["net"],
                                                  "p": held["components"][ref]["pages"]})
    assert padlook.verdict(ad, held, "rails", rev, ref, pad)[0]
    path = netlist(top)
    path.write_text(path.read_text().replace(sp.translator(), "0" * 16))
    [line] = update(top)["boards"]
    assert "translated again" in line and "confirm again" not in line
    assert padlook.verdict(ad, hw.base_board(ad, "rails", rev)[0], "rails", rev, ref, pad)[0]


def test_without_the_pdf_the_board_keeps_its_netlist_and_update_says_so(top):
    board(top)
    older(top)
    (top["sources"] / PDF).unlink()
    [line] = update(top)["boards"]                              # the copy the atlas kept is the same file
    assert "translated again" in line and net(top, "R12") == "+VREG"
    assert common.read_json(netlist(top))["source"]["file"] == PDF
    held = common.read_json(netlist(top))
    held.update(translator="0" * 16, source={"file": PDF, "sha256": "0" * 64})
    common.write_json(netlist(top), held)
    before = netlist(top).read_bytes()
    [line] = update(top)["boards"]
    assert "not translated again" in line and PDF in line and "is not there" in line and "wrong net" in line
    assert netlist(top).read_bytes() == before


def test_a_new_drawing_is_translated_and_an_unreadable_one_leaves_the_netlist(top):
    board(top)
    build_rails(top["sources"] / PDF, raw_named=False)
    [line] = update(top)["boards"]
    assert "from the new drawing" in line and update(top)["boards"] == []
    before = netlist(top).read_bytes()
    (top["sources"] / PDF).write_bytes(b"no PDF")
    [line] = update(top)["boards"]
    assert "not translated" in line and netlist(top).read_bytes() == before


def test_a_load_translates_an_older_translators_CONFIG(tmp_path, capfd):
    k = z.make(tmp_path)
    ad = k["atlas"]
    label = boardfiles.labels(ad)[0]
    rev = boardfiles.revisions(ad, label)[-1]
    states.load(ad, z.bench(k), k["fw"])
    assert "an older translator made its netlist" in capfd.readouterr().err
    store = states.load(ad, z.bench(k), k["fw"])
    assert len(st.read_json(store / states.LOADED)["old_boards"]) == len(boardfiles.labels(ad))
    pdf = build_rails(tmp_path / "again.pdf")
    path = boardfiles.file(ad, label, "netlist.json", rev)
    held = common.read_json(path)
    held["source"]["sha256"] = common.sha256_file(pdf)
    common.write_json(path, held)
    kept = ad / "files" / held["source"]["sha256"] / "again.pdf"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(pdf.read_bytes())
    assert [b.state for b in translate.boards(ad, project.load_config(ad), drawings=False) if b.label == label] == [translate.AGAIN]
    assert common.read_json(path)["translator"] == sp.translator()


# ---------------------------------------------------------------- documents

def translated(top: dict) -> Path:
    """The synthetic datasheet, prepped by `update` and translated as an LLM would leave it."""
    ds.build_pdf(top["sources"] / "SYN1234-2b.pdf")
    [row] = update(top)["read"]
    assert (row["doc"], row["pages"], row["images"]) == (DOC, [1, 2, 3, 4, 5], [4])
    docdir = top["ad"] / "docs" / DOC
    by_kind: dict[str, list] = {}
    for r in ds.records(DOC):
        by_kind.setdefault(r["kind"], []).append(r)
    for kind, rows in by_kind.items():
        common.write_jsonl(docdir / "records" / f"{kind}.jsonl", rows)
    (docdir / "s").mkdir()
    (docdir / "s" / "7.1.md").write_text("# SYN1234 7.1: Overview (p.3)\n\nThermal shutdown at 165 C (p.3).\n")
    (docdir / "s" / "6.5.md").write_text("# SYN1234 6.5 (p.2)\n\nUVLO 2.8 V (p.2).\n")
    freeze.freeze(top["ad"], DOC, model="m")
    assert update(top)["read"] == []
    return docdir


def rewrite(path: Path, edit) -> None:
    doc = pymupdf.open(path)
    edit(doc)
    data = doc.tobytes()
    doc.close()
    path.write_bytes(data)


def note(doc, page: int = 2) -> None:
    doc[page].insert_text((30, 200), "The restart delay is 20 ms.", fontname="cour", fontsize=8)


def test_a_changed_page_is_the_only_one_left_to_read(top):
    docdir = translated(top)
    rewrite(top["sources"] / "SYN1234-2b.pdf", note)
    report = update(top)
    [row] = report["read"]
    assert (row["doc"], row["pages"], row["images"]) == (DOC, [3], []) and 0 < row["tokens"] < 200 and "changed" in row["why"]
    assert (docdir / "s" / "6.5.md").is_file() and not (docdir / "s" / "7.1.md").is_file()
    carried = common.read_json(docdir / "carried.json")
    assert {r["unit"] for r in carried["redo"]} == {"rec:syn1234.rule.tsd", "rec:syn1234.rule.out_max", "prose:s/7.1.md"}
    draft = top["ad"] / carried["from"]
    assert (draft / "s" / "7.1.md").is_file()                   # what the changed page is translated from
    assert "pages 3; " in renew.render(report)
    assert [r["pages"] for r in update(top)["read"]] == [[3]]   # still to read until it is translated
    freeze.freeze(top["ad"], DOC, model="m")
    assert update(top)["read"] == []


def test_an_inserted_page_moves_the_cites_of_those_behind_it(top):
    docdir = translated(top)

    def edit(doc):
        doc.new_page(1, width=612, height=792).insert_text((30, 60), "Notes added in this file.", fontname="cour", fontsize=8)
    rewrite(top["sources"] / "SYN1234-2b.pdf", edit)
    [row] = update(top)["read"]
    assert row["pages"] == [2]
    recs = {r["id"]: r for _, r in R.load_records(docdir)}
    assert recs["syn1234.rule.tsd"]["p"] == 4 and recs["syn1234.quirk.tsd_above_operating"]["p"] == [1, 3]
    assert len(recs) >= len(ds.records())
    assert "(p.4)" in (docdir / "s" / "7.1.md").read_text() and "(p.3)" in (docdir / "s" / "6.5.md").read_text()


def test_a_file_saved_again_with_the_same_pages_costs_no_reading(top):
    docdir = translated(top)
    rewrite(top["sources"] / "SYN1234-2b.pdf", lambda doc: doc.set_metadata({"title": "saved again"}))
    report = update(top)
    assert [d["state"] for d in report["documents"]] == ["changed"] and report["read"] == [] and report["cost"]["tokens"] == 0
    assert len([r for _, r in R.load_records(docdir)]) == len(ds.records())
    again = update(top)
    assert again["documents"] == [] and again["read"] == []


def test_an_unreadable_file_leaves_the_translation_that_was_there(top):
    docdir = translated(top)
    before = {p.relative_to(docdir): p.read_bytes() for p in docdir.rglob("*") if p.is_file()}
    (top["sources"] / "SYN1234-2b.pdf").write_bytes(b"%PDF-1.4 cut short")
    assert "failed: SYN1234-2b.pdf: no page of it could be read" in renew.render(update(top))
    assert {p.relative_to(docdir): p.read_bytes() for p in docdir.rglob("*") if p.is_file()} == before


def test_a_reference_manual_waits_for_the_sections_in_use_and_keeps_its_place(top, monkeypatch):
    import test_rm
    doc = pymupdf.open()
    for text in test_rm.PAGES:
        page = doc.new_page(width=842, height=1190)
        for i, line in enumerate(text.splitlines()):
            page.insert_text((20, 40 + 10 * i), line, fontname="cour", fontsize=7)
    doc.set_toc([list(x) for x in test_rm.TOC])
    doc.set_metadata({"title": "Demo reference manual"})
    doc.save(top["sources"] / "demo-rm.pdf")
    (top["fw"] / "demo.svd").write_text(test_rm.SVD_XML)
    project.init(top["fw"], top["ad"], str(top["sources"]))
    config = top["ad"] / project.CONFIG_NAME
    config.write_text(config.read_text().replace("[mcu]\n", f'[mcu]\npart = "DEMO"\nsvd = "{top["fw"] / "demo.svd"}"\n'))
    monkeypatch.setattr(renew, "in_use", lambda ad: test_rm.IN_USE)
    report = update(top)
    assert report["failed"] == [] and "demo.svd" in report["svd"]
    [row] = report["read"]
    assert row["kind"] == "reference-manual" and row["pages"] and "peripherals in use" in row["why"]
    assert len(row["pages"]) < len(test_rm.PAGES)
    assert (top["ad"] / "docs" / row["doc"] / "worklist.json").is_file() and (top["ad"] / "docs" / row["doc"] / "vote.json").is_file()
    again = update(top)
    assert again["svd"] is None and again["documents"] == [] and again["read"] == report["read"]


def test_a_disputed_pad_goes_through_the_second_look_verbs_from_the_folder_update_writes(top, capsys):
    build_rails(top["sources"] / PDF, sense_label=True)
    project.init(top["fw"], top["ad"], str(top["sources"]))
    config = top["ad"] / project.CONFIG_NAME
    config.write_text(config.read_text() + CONFIG)
    look = update(top)["second_look"]
    assert look["facts"] and look["batches"] and look["pages"] == 1
    folder, run = top["ad"] / renew.LOOKS, lambda *a: cli.main(["--atlas-dir", str(top["ad"]), "second-look", *map(str, a)])
    queue = list(common.read_jsonl(folder / "second_look_queue.jsonl"))
    assert {q["kind"] for q in queue} == {"pad"}
    capsys.readouterr()
    assert run("prompt", folder, 0) == 0 and PDF in capsys.readouterr().out
    nets = {f"{r}-{n}": p["net"] for r, c in common.read_json(netlist(top))["components"].items() for n, p in c["pins"].items()}
    common.write_jsonl(top["fw"] / "r.jsonl", [{"id": q["id"], "reader": "second-look", "found": True, "p": q["p"][0], "q": None,
                                               "values": {"net": nets[q["id"].rpartition(":")[2]]}} for q in queue])
    assert run("compare", folder, top["fw"] / "r.jsonl", "-o", top["fw"] / "v.jsonl") == 0
    assert run("record", folder, top["fw"] / "v.jsonl") == 0
    assert update(top)["second_look"]["facts"] == 0


# ---------------------------------------------------------------- the path

def test_from_nothing_the_command_makes_the_atlas_and_asks_what_it_cannot_know(top, capsys):
    build_rails(top["sources"] / PDF)
    ds.build_pdf(top["sources"] / "SYN1234-2b.pdf")
    assert cli.main(["update", "--fw", str(top["fw"]), "--sources", str(top["sources"])]) == 0
    said = capsys.readouterr().out
    assert "syn1234@norev (datasheet): pages 1-5, 1 viewed as images: 4;" in said
    assert f"which board does {PDF} draw" in said and "which MCU part" in said and "which firmware targets" in said
    assert "5 pages to read, 1 of them as images" in said and " s without an LLM" in said
    assert common.read_json(top["ad"] / renew.REPORT)["cost"]["pages"] == 5
    assert cli.main(["--atlas-dir", str(top["ad"]), "update", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["files"] == {"added": [], "changed": [], "removed": []}


def test_a_document_no_part_of_the_boards_needs_is_left_out_and_named(top):
    ds.build_pdf(top["sources"] / "SYN1234-2b.pdf")
    report = board(top)
    assert report["read"] == [] and report["unused"] == ["SYN1234-2b.pdf"]


def test_a_missing_sources_folder_is_refused_and_a_second_update_waits_outside(top, capsys):
    from embarch_atlas import bump
    top["fw"].joinpath("embarch", "atlas").mkdir(parents=True)
    assert cli.main(["update", "--fw", str(top["fw"]), "--sources", str(top["sources"] / "none")]) == 2
    assert "is not there" in capsys.readouterr().err
    lock = bump.try_lock(top["ad"], bump.UPDATE_LOCK)
    assert cli.main(["update", "--fw", str(top["fw"])]) == 3
    bump.release(lock)


def test_a_changed_hardware_side_loads_the_held_build_again_or_says_its_build_is_gone(tmp_path):
    k = z.make(tmp_path)
    ad, cfg = k["atlas"], project.load_config(k["atlas"])
    build = z.bench(k)
    store = states.load(ad, build, k["fw"])
    assert renew.builds(ad, cfg, k["fw"]) == []
    (ad / "docs" / "note.json").write_text("{}")
    [said] = renew.builds(ad, cfg, k["fw"])
    assert said.startswith(store.name + ":") and "gone" not in said and renew.builds(ad, cfg, k["fw"]) == []
    assert renew.covered(ad, k["fw"]) == f"the working tree is answered from {store.name}"
    (ad / "docs" / "note.json").write_text("[]")
    build.rename(tmp_path / "elsewhere")
    [said] = renew.builds(ad, cfg, k["fw"])
    assert "its build is gone" in said


def test_the_peripherals_in_use_come_from_the_loaded_builds(tmp_path):
    k = z.make(tmp_path)
    assert renew.in_use(k["atlas"]) == {"peripherals": {}}
    states.load(k["atlas"], z.bench(k), k["fw"])
    assert renew.in_use(k["atlas"])["peripherals"]["GPIOA"]["instantiated"]
