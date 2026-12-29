"""`names`: what a chat may link, each one a name `about` answers with the fact it stands beside."""
from __future__ import annotations

import json

import pytest

import factstore_fixture as fx
import serve_calls as sc
import serve_golden as sg
from embarch_atlas import cli
from embarch_atlas.serve import lookups, names


@pytest.mark.parametrize("facts", [f for _, f, _ in sg.stores()], ids=[n for n, _, _ in sg.stores()])
def test_about_answers_every_name_listed_and_every_fact_is_listed(tmp_path, facts):
    ix = sc.t6(*sc.make(tmp_path, facts)).view()[1]
    held = names.rows(ix)
    assert [a for a, _, _ in held] == sorted(ix.state.by_address)
    for name in {x for a, more, _ in held for x in (a, *more)}:
        a = lookups.about(ix, name)
        assert a.rows and not a.end.startswith("not covered"), name


def test_a_name_that_leads_to_another_fact_is_not_listed(tmp_path):
    ix = sc.t6(*sc.make(tmp_path)).view()[1]
    held = {a: more for a, more, _ in names.rows(ix)}
    pinfn, pin = f"pinfn:{fx.G0}:PB8:I2C1_SCL", f"pin:{fx.G0}:PB8"
    assert pin in names.names_of(ix.state.get(pinfn)) and pin not in held[pinfn] and "I2C1_SCL" in held[pinfn]
    assert all(a in {f["a"] for f in lookups.resolve(ix, x)} for a, more in held.items() for x in more)


def test_the_verb_prints_a_row_a_fact_and_logs_nothing(tmp_path, capsys):
    repo, stores = sc.make(tmp_path)
    before = sorted(p for p in tmp_path.rglob("*") if ".cache" not in p.parts and ".git" not in p.parts)
    assert cli.main(["names", "--json", "--stores", str(stores), "--repo", str(repo / "app")]) == 0
    out = capsys.readouterr().out
    held = {a: (more, cite) for a, more, cite in json.loads(out)}
    assert held["part:hull:R7"] == (["R7", "hull:R7"], "hull-schematic-a p3") and len(out.splitlines()) == len(held)
    assert sorted(p for p in tmp_path.rglob("*") if ".cache" not in p.parts and ".git" not in p.parts) == before


def test_the_stores_are_the_projects_by_default_and_none_is_an_error(tmp_path, capsys, monkeypatch):
    repo, stores = sc.make(tmp_path)
    monkeypatch.chdir(repo / "app")
    assert cli.main(["names", "--json"]) == 1 and "names: no fact store under " in capsys.readouterr().err
    (repo / "embarch" / "atlas").mkdir(parents=True)
    stores.rename(repo / "embarch" / "atlas" / "states")
    assert cli.main(["names"]) == 0 and "part:hull:R7 | R7, hull:R7 | hull-schematic-a p3" in capsys.readouterr().out.splitlines()
