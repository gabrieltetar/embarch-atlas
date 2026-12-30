"""Several firmware targets of one repository at one commit: one store each, served together."""
from __future__ import annotations

from pathlib import Path

import pytest
from test_states import CONF, SAMPLE, age, ask, edit, kelp  # noqa: F401

import zephyr_states as z
from embarch_atlas import states, steer
from embarch_atlas.factstore import store as st
from embarch_atlas.serve import answer, cache, server
from embarch_atlas.serve import stores as stores_mod


@pytest.fixture
def two(kelp):  # noqa: F811
    """A second target of the same board and application as the first."""
    toml = kelp["atlas"] / "atlas.toml"
    text = toml.read_text()
    toml.write_text(text + "\n" + text[text.index("[[targets]]"):].replace('name = "probe"', 'name = "sonde"'))
    return kelp


def load(p: dict, name: str) -> Path:
    return states.load(p["atlas"], z.bench(p, f"build-{name}"), p["fw"], name)


def both(p: dict) -> tuple[Path, Path]:
    first, second = load(p, "probe"), load(p, "sonde")
    age(first, 1000)
    return first, second


def folder(p: dict) -> Path:
    return p["atlas"] / "states"


def state_of(p: dict) -> stores_mod.State:
    return stores_mod.select(stores_mod.load_all(folder(p)), p["fw"])


def rows(text: str) -> dict[str, str]:
    return {x.split(":")[1]: x for x in text.splitlines() if x.startswith("sym:")}


def test_every_target_of_the_state_answers_and_each_row_names_its_image(two):
    first, second = both(two)
    state = state_of(two)
    assert state.names == [second.name, first.name] and state.image_ids() == ["img:probe", "img:sonde"] and state.without == []
    text = ask(two)
    assert set(rows(text)) == {"probe", "sonde"} and all(x.endswith(f"img:{n}") for n, x in rows(text).items())
    assert "| image all 2 |" in text and "not covered" not in text
    for named in ("img:probe", "probe", "PROBE"):
        one = ask(two, "fw", {**SAMPLE, "image": named})
        assert set(rows(one)) == {"probe"} and "| image img:probe |" in one


def test_the_hardware_is_served_once_and_each_fact_from_its_own_store(two):
    load(two, "probe")
    alone = state_of(two)
    load(two, "sonde")
    state = state_of(two)

    def hardware(s) -> list[str]:
        return sorted(f["a"] for f in s.facts if f["plane"] not in stores_mod.FIRMWARE_PLANES)
    assert hardware(state) == hardware(alone) and len({st.fact_key(f) for f in state.facts}) == len(state.facts)
    for f in state.facts:
        store, image = state.store_of(f), (f.get("scope") or {}).get("image")
        assert f in store.by_address[f["a"]] and (image is None or image in stores_mod.built_images(store))
    assert sum(x.startswith("part:top:U2 | ") for x in ask(two, "about", {"thing": "U2"}).splitlines()) == 1


def test_an_image_the_state_does_not_hold_is_an_error_that_lists_those_it_does(two):
    both(two)
    text, error = server.Server(folder(two), two["fw"]).call("fw", {**SAMPLE, "image": "img:buoy"})
    assert error and text == "no image 'img:buoy' at this state: it holds img:probe, img:sonde"


def test_a_target_without_a_store_at_this_state_is_named_in_every_answer(two):
    both(two)
    edit(two, 750)
    z.commit(two["fw"], "sample slower")
    load(two, "probe")
    text = ask(two)
    assert set(rows(text)) == {"probe"} and "750" in rows(text)["probe"]
    assert "; not covered: sonde (no store at this state) | " in text


def test_a_refused_target_is_named_and_the_other_still_answers(two):
    _, bad = both(two)
    facts = bad / "facts" / "binding.jsonl"
    facts.write_text(facts.read_text().replace("500", "501"))
    text = ask(two)
    assert set(rows(text)) == {"probe"} and "501" not in text
    assert "; not covered: sonde (its store is refused: the manifest's file hashes" in text


def test_each_target_takes_its_own_best_state(two):
    _, second = both(two)
    edit(two, 750)
    edited = load(two, "probe")
    assert set(state_of(two).names) == {edited.name, second.name}
    text = rows(ask(two))
    assert "fresh" in text["probe"] and f"stale({CONF})" in text["sonde"]


def test_an_image_of_two_targets_is_served_from_the_one_loaded_last(two):
    first = load(two, "probe")
    again = first.with_name(first.name.replace("probe@", "renamed@"))
    held = st.Store.load(first)
    st.write(again, {**held.manifest, "target": "renamed"}, held.sources.values(), held.facts, held.findings, held.cost, held.build)
    age(first, 1000)
    assert state_of(two).names == [again.name]


def test_one_finding_of_two_images_is_two_rows(two):
    both(two)
    state = state_of(two)
    images = [g["image"] for g in state.findings if g.get("image")]
    assert set(images) == {"img:probe", "img:sonde"} and images.count("img:probe") == images.count("img:sonde")
    assert all(g in state.store_of(g).findings for g in state.findings)


def test_the_index_of_several_targets_comes_from_the_cache_with_the_same_replies(two):
    both(two)
    out = folder(two) / cache.HELD_DIR
    args = cache.parser().parse_args(["--stores", str(folder(two)), "--repo", str(two["fw"]), "--out", str(out)])
    cache.build(args)
    said = cache.verify(args)
    assert said["view_hit"] and said["fresh_hits"] == [True, True]
    plain, held = server.Server(folder(two), two["fw"]), server.Server(folder(two), two["fw"], held=out)
    for tool, given in (("fw", SAMPLE), ("about", {"thing": "U2"}), ("findings", {}), ("search", {"text": "kelp"})):
        assert plain.call(tool, given)[0].rpartition(" | ")[0] == held.call(tool, given)[0].rpartition(" | ")[0]


def test_no_store_a_checkout_answers_from_is_evicted(two):
    first, second = both(two)
    assert states.evict(two["atlas"], 0, two["fw"]) == [] and first.is_dir() and second.is_dir()


def test_the_hook_judges_by_the_boundary_of_every_target(two):
    first, second = both(two)
    for store in (first, second):
        steer.write_boundary(store, two["fw"])
    assert steer.picks(folder(two), two["fw"]) == [(second, True), (first, True)]
    assert [b.store for b in steer.boundaries_of(folder(two), two["fw"])] == [second, first]


def test_the_boundary_verb_makes_the_one_of_every_target(two, capsys):
    from embarch_atlas.cli import main
    stores = both(two)
    for store in stores:
        (store / steer.BOUNDARY).unlink(missing_ok=True)
    assert main(["--atlas-dir", str(two["atlas"]), "boundary", "--repo", str(two["fw"])]) == 0
    assert all((s / steer.BOUNDARY).is_file() for s in stores) and all(s.name in capsys.readouterr().out for s in stores[:1])
    assert len(list(steer.boundaries_of(folder(two), two["fw"], make=False))) == 2


def test_a_long_reply_over_several_images_names_them_so_that_one_can_be_asked_for(two):
    both(two)
    s = server.Server(folder(two), two["fw"], rows=1)
    assert "images: img:probe, img:sonde; name one with image=" in s.call("fw", SAMPLE)[0].splitlines()
    assert "images:" not in s.call("fw", {**SAMPLE, "image": "probe"})[0] and "images:" not in ask(two)


def test_a_footer_counts_the_configurations_when_there_are_more_than_two():
    assert answer.configs_text(["hwc:a", "hwc:b", "hwc:c"]) == "all 3" and answer.configs_text(["hwc:a"]) == "hwc:a"
