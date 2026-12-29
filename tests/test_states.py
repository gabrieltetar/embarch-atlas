"""Firmware states: a store a state, two ways to make it, one that answers. Gate D10 runs last, by script."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import zephyr_states as z
from embarch_atlas import cli, states
from embarch_atlas.factstore import store as st
from embarch_atlas.load import Refused
from embarch_atlas.serve import server
from embarch_atlas.serve import stores as stores_mod

CONF = f"{z.zf.APP}/prj.conf"
SAMPLE = {"name": "CONFIG_KELP_SAMPLE_MS"}


@pytest.fixture
def kelp(tmp_path, monkeypatch):
    p = z.make(tmp_path)
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(p["fw"]))
    return p


def hashed(store: Path) -> dict[str, bytes]:
    return {name: (store / name).read_bytes() for name in [*st.disk_files(store), st.MANIFEST]}


def edit(p: dict, value: int) -> None:
    path = p["fw"] / CONF
    path.write_text(path.read_text().replace("500", str(value)))


def load(p: dict, name: str = "build") -> Path:
    return states.load(p["atlas"], z.bench(p, name), p["fw"])


def ask(p: dict, tool: str = "fw", args: dict = SAMPLE) -> str:
    text, error = server.Server(p["atlas"] / "states", p["fw"]).call(tool, args)
    assert not error
    return text


def age(store: Path, seconds: int) -> None:
    when = time.time() - seconds
    os.utime(store / st.MANIFEST, (when, when))


def test_a_build_handed_over_and_a_commit_asked_for_give_the_same_bytes(kelp):
    pushed = load(kelp)
    assert pushed.name == f"probe@{kelp['head'][:12]}" and st.check(st.Store.load(pushed)) == []
    handed = hashed(pushed)
    pushed.rename(kelp["top"] / "pushed")
    built = states.build(kelp["atlas"], kelp["head"])
    assert built == pushed and hashed(built) == handed


def test_a_commit_is_built_as_it_is_and_never_with_the_edits_beside_it(kelp):
    edit(kelp, 750)
    built = states.build(kelp["atlas"], "HEAD")
    assert built.name == f"probe@{kelp['head'][:12]}"
    assert st.Store.load(built).get("sym:probe:CONFIG_KELP_SAMPLE_MS")["v"]["value"] == 500
    assert load(kelp).name.startswith(f"probe@{kelp['head'][:12]}+")


def test_the_same_build_is_loaded_once(kelp):
    folder = z.bench(kelp)
    first = states.load(kelp["atlas"], folder, kelp["fw"])
    when = (first / st.MANIFEST).stat().st_mtime_ns
    assert (states.load(kelp["atlas"], folder, kelp["fw"]) / st.MANIFEST).stat().st_mtime_ns == when


def test_a_file_changed_after_the_build_refuses_the_load(kelp):
    folder = z.bench(kelp)
    edit(kelp, 750)
    later = time.time() + 60
    os.utime(kelp["fw"] / CONF, (later, later))
    with pytest.raises(Refused, match=f"{CONF} changed after this build"):
        states.load(kelp["atlas"], folder, kelp["fw"])
    assert stores_mod.store_dirs(kelp["atlas"] / "states") == {}


def test_a_build_of_no_target_of_the_project_is_refused(kelp):
    toml = kelp["atlas"] / "atlas.toml"
    toml.write_text(toml.read_text().replace('board = "kelpboard"', 'board = "reefboard"'))
    with pytest.raises(Refused, match="no target of atlas.toml has board kelpboard@B"):
        load(kelp)


def test_the_working_trees_store_comes_first_then_the_commits(kelp):
    clean = load(kelp)
    edit(kelp, 750)
    assert states.pick(kelp["atlas"], kelp["fw"]) == clean
    assert "=500" in ask(kelp).replace("value=", "=") and f"stale({CONF})" in ask(kelp)
    edited = load(kelp)
    age(edited, 1000)       # by its content, not by its age
    assert states.pick(kelp["atlas"], kelp["fw"]) == edited
    z.git(kelp["fw"], "checkout", "-q", "--", CONF)
    assert states.pick(kelp["atlas"], kelp["fw"]) == clean


def test_an_edit_committed_after_its_build_is_still_covered(kelp):
    edit(kelp, 750)
    edited = load(kelp)
    z.commit(kelp["fw"], "sample slower")
    assert states.pick(kelp["atlas"], kelp["fw"]) == edited and "fresh" in ask(kelp)


def test_a_second_edit_is_answered_from_the_first_ones_build_and_marked_stale(kelp):
    edit(kelp, 750)
    edited = load(kelp)
    path = kelp["fw"] / CONF
    path.write_text(path.read_text().replace("750", "900"))
    assert states.pick(kelp["atlas"], kelp["fw"]) == edited and f"stale({CONF})" in ask(kelp)


def test_another_commit_is_not_covered_and_names_the_build_that_loads_it(kelp):
    load(kelp)
    edit(kelp, 750)
    head = z.commit(kelp["fw"], "sample slower")
    assert states.pick(kelp["atlas"], kelp["fw"]) is None
    text = ask(kelp)
    assert "end: not covered" in text and "=500" not in text
    assert f"build probe with the EmbArch build tool to load this state, or run `embarch-atlas states build {head[:12]}`" in text
    assert ask(kelp, "about", {"thing": "U2"}).startswith("part:top:U2")


def test_a_store_its_check_refuses_ends_not_covered_with_the_reason(kelp):
    good = load(kelp)
    age(good, 1000)
    edit(kelp, 750)
    bad = load(kelp)
    facts = bad / "facts" / "binding.jsonl"
    facts.write_text(facts.read_text().replace("750", "751"))
    text = ask(kelp)
    assert "end: not covered" in text and "the check refuses the store of this state: the manifest's file hashes" in text
    assert "=75" not in text and "=500" not in text
    assert ask(kelp, "about", {"thing": "U2"}).startswith("part:top:U2")
    with pytest.raises(states.RefusedStore, match="file hashes"):
        states.checked(bad)
    assert states.checked(good).facts


def test_two_stores_of_one_state_are_never_mixed(kelp):
    first = load(kelp)
    second = first.with_name(first.name.replace("probe@", "sonde@"))
    second.mkdir()
    for name, body in hashed(first).items():
        (second / name).parent.mkdir(exist_ok=True)
        (second / name).write_bytes(body)
    age(first, 1000)
    state = stores_mod.select(stores_mod.load_all(kelp["atlas"] / "states"), kelp["fw"])
    assert state.names == [second.name] and len(state.stores) == 1 and state.matched


def test_old_stores_go_but_not_one_in_use_or_signed(kelp):
    in_use = load(kelp)
    made = []
    for n in range(4):
        copy = in_use.with_name(f"probe@{n:012x}")
        copy.mkdir()
        manifest = json.loads((in_use / st.MANIFEST).read_text())
        manifest["state"]["label"] = f"{n:012x}"
        (copy / st.MANIFEST).write_text(json.dumps(manifest))
        age(copy, 100 - n)
        made.append(copy)
    age(in_use, 1000)
    (made[0] / states.SIGNED).write_text("{}")
    assert states.evict(kelp["atlas"], 1, kelp["fw"]) == [made[2], made[1]]
    assert in_use.is_dir() and made[0].is_dir() and made[3].is_dir()


def test_a_project_with_no_build_is_served_for_its_hardware(kelp):
    store = states.hardware(kelp["atlas"])
    assert states.checked(store).facts and store.name == "probe@hardware"
    assert ask(kelp, "about", {"thing": "U2"}).startswith("part:top:U2")
    assert "limit:" in ask(kelp, "search", {"text": "supply"})
    text = ask(kelp)
    assert "end: not covered" in text and "build probe with the EmbArch build tool" in text
    loaded = load(kelp)
    assert [p.name for p in stores_mod.store_dirs(kelp["atlas"] / "states").values()] == [loaded.name]


def test_a_server_that_runs_takes_up_a_store_loaded_meanwhile(kelp):
    folder = kelp["atlas"] / "states"
    load(kelp)
    s = server.Server(folder, kelp["fw"])
    assert "fresh" in s.call("fw", SAMPLE)[0]
    edit(kelp, 750)
    assert f"stale({CONF})" in s.call("fw", SAMPLE)[0]
    load(kelp)
    text = s.call("fw", SAMPLE)[0]
    assert "=750" in text and "fresh" in text and "stale(" not in text


def test_a_load_that_fails_says_why_to_the_next_question(kelp, capsys):
    load(kelp)
    edit(kelp, 750)
    z.commit(kelp["fw"], "sample slower")
    folder = z.bench(kelp)
    (kelp["atlas"] / "boards" / "Top" / "netlist.json").unlink()
    assert cli.main(["--atlas-dir", str(kelp["atlas"]), "load", "--build-dir", str(folder)]) == 1
    assert "the last build of this state was not loaded: FileNotFoundError" in ask(kelp)


def run(p: dict, *args: str, said: str | None = None) -> str:
    return subprocess.run([sys.executable, "-m", "embarch_atlas.cli", "--atlas-dir", str(p["atlas"]), *args], input=said, check=True,
                          capture_output=True, text=True).stdout


def session(p: dict) -> str:
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "fw", "arguments": SAMPLE}}
    out = run(p, "serve", "--stores", str(p["atlas"] / "states"), "--repo", str(p["fw"]), said=json.dumps(call) + "\n")
    return json.loads(out)["result"]["content"][0]["text"]


def test_gate_d10_edit_ask_build_ask(kelp):
    run(kelp, "load", "--build-dir", str(z.bench(kelp)))
    assert "=500" in session(kelp) and "stale(" not in session(kelp)
    edit(kelp, 750)
    before = session(kelp)
    assert "=500" in before and f"stale({CONF})" in before
    run(kelp, "load", "--build-dir", str(z.bench(kelp)))
    after = session(kelp)
    assert "=750" in after and "=500" not in after and "stale(" not in after


def test_a_load_forgets_the_sessions_of_a_month_ago_and_keeps_the_rest(kelp):
    printed = kelp["atlas"] / "session" / "printed"
    printed.mkdir(parents=True)
    for name, days in (("old", 31), ("new", 29)):
        (printed / f"{name}.json").write_text("{}")
        when = time.time() - days * 24 * 3600
        os.utime(printed / f"{name}.json", (when, when))
    states.after_load(kelp["atlas"], load(kelp), kelp["fw"])
    assert [p.name for p in printed.iterdir()] == ["new.json"]
