from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import pl1_hardware
from embarch_atlas import boardfiles, groupfile, netalias, pinnames, roles, smartpdf
from embarch_atlas.common import read_json
from test_floorplan import make_atlas

REPO = Path(__file__).resolve().parents[1]


def tree_bytes(d: Path) -> dict[str, bytes]:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def revs_validator() -> jsonschema.Draft202012Validator:
    s = read_json(REPO / "schemas" / "hardware.schema.json")
    return jsonschema.Draft202012Validator({**s["$defs"]["revs"], "$defs": s["$defs"]})


def test_a_one_revision_board_resolves_to_its_flat_folder_and_nothing_moves(tmp_path):
    ad, _atlas = make_atlas(tmp_path)
    before = tree_bytes(ad / "boards")
    assert boardfiles.labels(ad) == ["main"]
    assert boardfiles.revisions(ad, "main") == ["A"]
    assert boardfiles.rev_dir(ad, "main") == ad / "boards" / "main"
    assert groupfile.path(ad, "main") == ad / "boards" / "main" / "groups.json"
    assert netalias.path(ad, "main") == ad / "boards" / "main" / "net_aliases.json"
    assert roles.roles_path(ad, "main") == ad / "boards" / "main" / "roles.json"
    assert pinnames.overlay_path(ad, "main") == ad / "boards" / "main" / "pin_names.json"
    assert tree_bytes(ad / "boards") == before
    assert not (ad / "boards" / "main" / boardfiles.REVS).exists()


def test_the_declared_revision_of_a_flat_board_comes_from_atlas_toml(tmp_path):
    ad, _atlas = make_atlas(tmp_path)
    (ad / "atlas.toml").write_text('[[boards]]\nlabel = "main"\npdf = "main.pdf"\nrev = "C"\n')
    assert boardfiles.revisions(ad, "main") == ["C"]
    with pytest.raises(boardfiles.RevisionError):
        boardfiles.rev_dir(ad, "main", "D")


def test_adding_revision_b_moves_a_once_untouched_and_carries_the_engineer_files(tmp_path):
    ad, _atlas = make_atlas(tmp_path)
    (ad / "boards" / "main" / "pin_names.json").write_text('{"schema": 1, "pins": []}\n')
    before = tree_bytes(ad / "boards" / "main")
    new = boardfiles.add_revision(ad, "main", "B", {"file": "main-b.pdf", "sha256": "b" * 64}, title_block_rev="B")
    assert new == ad / "boards" / "main" / "rev-B"
    assert tree_bytes(ad / "boards" / "main" / "rev-A") == before
    assert sorted(p.name for p in new.iterdir()) == ["groups.json", "pin_names.json"]
    for name in ("groups.json", "pin_names.json"):
        assert (new / name).read_bytes() == before[name]
    doc = read_json(ad / "boards" / "main" / boardfiles.REVS)
    assert not list(revs_validator().iter_errors(doc))
    assert [(r["rev"], r["after"]) for r in doc["revs"]] == [("A", None), ("B", "A")]
    assert doc["revs"][0]["source"]["sha256"] == read_json(ad / "boards" / "main" / "rev-A" / "netlist.json")["source"]["sha256"]
    assert boardfiles.revisions(ad, "main") == ["A", "B"]
    assert boardfiles.labels(ad) == ["main"]
    assert boardfiles.rev_dir(ad, "main") == new
    assert boardfiles.rev_dir(ad, "main", "A") == ad / "boards" / "main" / "rev-A"
    assert groupfile.path(ad, "main") == new / "groups.json"
    with pytest.raises(boardfiles.RevisionError):
        boardfiles.add_revision(ad, "main", "B", {"file": "x.pdf", "sha256": ""})
    with pytest.raises(boardfiles.RevisionError):
        boardfiles.rev_dir(ad, "main", "Z")


def test_the_schematic_verb_writes_a_new_revision_into_its_own_folder(tmp_path, monkeypatch):
    ad, _atlas = make_atlas(tmp_path)
    a_before = tree_bytes(ad / "boards" / "main")
    nl_b, bom_b = pl1_hardware.rev_b_netlist(), pl1_hardware.rev_b_bom()
    nl_b["source"] = {"file": "main-b.pdf", "sha256": "b" * 64}
    nl_b.setdefault("issues", [])
    monkeypatch.setattr(smartpdf, "parse_all", lambda pdf, board, rel, geometry: (json.loads(json.dumps(nl_b)), bom_b, None))
    monkeypatch.setattr("embarch_atlas.sheetnotes.read", lambda *a: {"pages": {}})
    monkeypatch.setattr("embarch_atlas.library.keep_copy", lambda *a, **k: None)
    for name in ("render_nets_md", "render_parts_md", "render_issues_md"):
        monkeypatch.setattr(smartpdf, name, lambda *a: "rendered")
    pdf = tmp_path / "main-b.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    smartpdf.run(ad, pdf, "main", geometry=False, rev="B")
    assert tree_bytes(ad / "boards" / "main" / "rev-A") == a_before
    b = ad / "boards" / "main" / "rev-B"
    assert read_json(b / "netlist.json")["components"]["R8"]["value"] == "10k"
    assert (b / "groups.json").read_bytes() == a_before["groups.json"]
    smartpdf.run(ad, pdf, "main", geometry=False)
    assert boardfiles.revisions(ad, "main") == ["A", "B"]
    assert tree_bytes(ad / "boards" / "main" / "rev-A") == a_before
