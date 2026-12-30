"""A state with many images: what they have alike is one row, what they differ in keeps its own, and a name leads to its row."""
from __future__ import annotations

import pytest

import factstore_fixture as fx
import serve_calls as sc
from embarch_atlas.serve import fold
from embarch_atlas.serve.answer import Answer

IMAGES = [f"img:tide{n}" for n in range(6)]
FRESH = {"mark": "fresh"}


def use(image: str, setting: str, value: str | None = None, prov: str = "deterministic") -> dict:
    v = {"subject": "pin:g0:PB4", "setting": setting, **({"value": value} if value else {})}
    slug = image.split(":")[1]
    f = {"a": f"use:{slug}:pin:PB4#{setting}", "kind": "use", "v": v, "prov": prov, "scope": {"image": image}, "status": "held" if value else "absent"}
    return f if value else {**f, "absent": {"searched": [f"fw:file:{slug}.c"]}}


def symb(image: str, addr: str) -> dict:
    slug = image.split(":")[1]
    return {"a": f"symb:{slug}:tick", "kind": "symb", "v": {"name": "tick", "addr": addr, "unit": f"unit:{slug}:src/tick.c"}, "prov": "deterministic",
            "scope": {"image": image}, "status": "held"}


def folded(rows: list[dict], image: str | None = None, door: bool = False, mark=lambda f: FRESH, held=IMAGES) -> tuple[Answer, list[tuple[str, str]]]:
    a = fold.fold(Answer("about", {}, rows=rows, image=image), held, mark, door)
    return a, [(f["a"], a.extra.get(id(f), ("",))[0]) for f in a.rows]


def test_a_pin_no_image_sets_up_is_one_row():
    rows = [use(i, s) for i in IMAGES for s in ("direction", "function", "pull")]
    assert folded(rows)[1] == [("use:tide0:pin:PB4#function", "also direction, pull; same in all 6 images")]


def test_one_images_settings_are_one_row_too_and_its_other_rows_stay():
    rows = [use(IMAGES[0], "direction"), use(IMAGES[0], "function"), use(IMAGES[0], "label", "LAMP")]
    assert folded(rows, image=IMAGES[0])[1] == [("use:tide0:pin:PB4#function", "also direction"), ("use:tide0:pin:PB4#label", "")]


@pytest.mark.parametrize("alike, said, line", [
    ([0, 1], "same in img:tide1", None),
    ([0, 1, 2, 3], "same in img:tide1, img:tide2, img:tide3", None),
    ([0, 1, 2, 3, 4], "same in all 6 images but img:tide5", None)])
def test_the_row_names_the_images_it_stands_for(alike, said, line):
    a, rows = folded([use(IMAGES[n], "pull", "up" if n in alike else f"r{n}") for n in range(6)])
    assert rows[0] == ("use:tide0:pin:PB4#pull", said) and len(rows) == 1 + 6 - len(alike) and a.notes == []


def test_images_too_many_for_the_row_are_named_once_under_it(monkeypatch):
    monkeypatch.setattr(fold, "NAMED_IMAGES", 1)
    a, rows = folded([use(i, s, "up" if n < 4 else f"r{n}") for n, i in enumerate(IMAGES) for s in ("pull", "drive")])
    assert [x for x in rows if x[1]] == [("use:tide0:pin:PB4#pull", "same in 3 more images"), ("use:tide0:pin:PB4#drive", "same in 3 more images")]
    assert a.notes == ["3 more images as img:tide0: img:tide1, img:tide2, img:tide3"]


def test_rows_that_differ_in_value_provenance_or_freshness_stay_apart():
    a, b, c = use(IMAGES[0], "pull", "up"), use(IMAGES[1], "pull", "up", prov="proposed"), use(IMAGES[2], "pull", "up")
    stale = lambda f: {"mark": "stale", "files": ["a.c"]} if f is c else FRESH  # noqa: E731
    assert [x for x, _ in folded([a, b, c], mark=stale)[1]] == [a["a"], b["a"], c["a"]]


def test_a_few_images_keep_a_row_each():
    few = IMAGES[:3]
    assert [x for _, x in folded([use(i, "pull", "up") for i in few], held=few)[1]] == ["", "", ""]


def test_only_a_search_counts_rows_of_one_name_that_differ():
    rows = [symb(i, hex(n)) for n, i in enumerate(IMAGES)]
    assert len(folded(rows)[1]) == 6
    assert folded(rows, door=True)[1] == [("symb:tide0:tick", ""), ("symb:tide1:tick", "differs in 4 more")]
    assert len(folded(rows, image=IMAGES[0], door=True)[1]) == 6


@pytest.fixture
def hull(tmp_path):
    limit = {"of": "type:lps22hb", "max": fx.Q("400 kHz")}
    cite = [fx.page("lps22hb-datasheet", 12)]
    return sc.t6(*sc.make(tmp_path, [
        fx.fact("limit:lps22hb:ec.noise.lowpower", {**limit, "param": "noise with fODR low"}, cite, prov="llm-verified"),
        fx.fact("limit:lps22hb:ec.fODR.range1", {**limit, "param": "output data rate"}, cite, prov="llm-verified")]))


def test_a_datasheets_symbol_finds_its_own_row_first(hull):
    text, _ = hull.call("search", {"text": "fodr"})
    assert [x.split(" | ")[0] for x in text.splitlines()[:2]] == ["limit:lps22hb:ec.fODR.range1", "limit:lps22hb:ec.noise.lowpower"]


def test_a_pattern_no_net_matches_finds_the_pads_named_so(hull):
    text, _ = hull.call("net", {"net": "*INT_DRDY*"})
    assert text.startswith("pad:hull:U4:7 | ") and "end: in part: no net matches '*INT_DRDY*'; these pads' names do" in text
    assert "end: not covered: no net on " in hull.call("net", {"net": "*NO_SUCH*"})[0]


def test_an_address_made_from_the_chips_own_address_is_understood(hull):
    assert hull.call("about", {"thing": f"pin:chip:{fx.G0}:PB4"})[0].startswith(f"pin:{fx.G0}:PB4 | ")
