"""Firmware states of nRF5 SDK, STM32Cube and bare CMSIS projects: a finished build loads, and a commit builds if the project says how."""
from __future__ import annotations

import pytest

import other_states as other
from embarch_atlas import states
from embarch_atlas.build import BuildError
from embarch_atlas.factstore import store as st
from embarch_atlas.load import Refused
from embarch_atlas.serve import fresh
from embarch_atlas.serve import stores as stores_mod
from test_factstore_reader_nrf5 import needs_host
from test_states import hashed

pytestmark = needs_host


@pytest.fixture(params=["nrf5", "stm32cube", other.OUTSIDE, "cmsis"])
def p(request, tmp_path, monkeypatch):
    made = other.make(tmp_path, request.param)
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(made["fw"]))
    return made


def load(p: dict) -> st.Store:
    return st.Store.load(states.load(p["atlas"], other.bench(p), p["fw"]))


def marks(p: dict, store: st.Store) -> set[str]:
    made = fresh.check(store, p["fw"], {}, None)
    return {made.mark(f)["mark"] for f in store.facts}


def test_a_finished_build_loads_and_its_edit_is_stale_until_the_next(p):
    first = load(p)
    assert first.root.name == f"{p['target']}@{p['head'][:12]}" and st.check(first) == []
    assert first.manifest["images"][0]["binding"] == p["row"]["binding"] and first.manifest["images"][0]["built"]
    assert marks(p, first) == {"fresh"}
    path = p["fw"] / p["edited"]
    path.write_text("/* one more line */\n" + path.read_text())
    picked = stores_mod.pick(stores_mod.load_manifests(states.root_of(p["atlas"])), p["fw"])
    assert picked.names == [first.root.name] or not picked.matched
    second = load(p)
    assert second.root.name.startswith(first.root.name + "+") and st.check(second) == []
    assert states.pick(p["atlas"], p["fw"]) == second.root and marks(p, second) == {"fresh"}
    assert "stale" in marks(p, first)


def test_a_new_commit_is_not_covered_until_its_build_is_loaded(p):
    load(p)
    (p["fw"] / "notes.txt").write_text("one more commit\n")
    other.z.commit(p["fw"], "notes")
    picked = stores_mod.pick(stores_mod.load_manifests(states.root_of(p["atlas"])), p["fw"])
    assert not picked.matched and picked.why == f"build {p['target']} with the EmbArch build tool to load this state"


def test_a_target_nobody_built_has_its_hardware(p):
    store = st.Store.load(states.hardware(p["atlas"]))
    assert st.check(store) == [] and not stores_mod.has_firmware(store)
    assert store.manifest["images"][0]["binding"] == p["row"]["binding"]


def test_a_commit_is_built_by_the_declared_command_and_gives_the_same_bytes(p):
    other.declare(p, {**p["row"], "build": p["command"]})
    if p["binding"] == other.OUTSIDE:
        with pytest.raises(Refused, match="HAL outside the repository"):
            states.build(p["atlas"], "HEAD")
        return
    pushed = load(p).root
    handed = hashed(pushed)
    pushed.rename(p["root"] / "pushed")
    built = states.build(p["atlas"], "HEAD")
    assert built == pushed
    assert {k for k, v in hashed(built).items() if v != handed[k]} == set()


def test_a_declared_command_that_fails_says_so(p):
    if p["binding"] != other.OUTSIDE:
        other.declare(p, {**p["row"], "build": ["false"]})
        with pytest.raises(BuildError, match="`false` at .* ended with 1 and no"):
            states.build(p["atlas"], "HEAD")


def test_a_commit_is_not_built_without_a_declared_command(p):
    with pytest.raises(Refused, match="declares no `build` command.*EmbArch build tool"):
        states.build(p["atlas"], "HEAD")


def test_the_record_says_what_the_target_leaves_out_and_never_another_binding(p):
    other.declare(p, {"schematic_boards_note": "none"})
    with pytest.raises(Refused, match="says which `binding` it is"):
        load(p)
    row = {k: v for k, v in p["row"].items() if k != "outputs"}
    store = st.Store.load(states.load(p["atlas"], other.bench(p, **row), p["fw"]))
    assert store.manifest["images"][0]["binding"] == p["row"]["binding"]
    other.declare(p, {"binding": "cmsis" if p["binding"] != "cmsis" else "nrf5"})
    with pytest.raises(Refused, match="they agree"):
        states.load(p["atlas"], other.bench(p, **row), p["fw"])


def test_a_build_folder_names_its_target_when_the_record_does_not(p):
    def loaded(spare: str) -> str:
        other.declare(p, p["row"])
        toml = p["atlas"] / "atlas.toml"
        toml.write_text(toml.read_text() + f'\n[[targets]]\nname = "spare"\noutputs = "{spare}"\n')
        return states.load(p["atlas"], other.bench(p, target=None), p["fw"]).name
    assert loaded("elsewhere").startswith(p["target"] + "@")
    with pytest.raises(Refused, match="name one target"):
        loaded(p["row"]["outputs"])
