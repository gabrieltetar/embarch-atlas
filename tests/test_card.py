from __future__ import annotations

import json
import os
import re
import time
import xml.etree.ElementTree as ET

import jsonschema
import pytest

from embarch_atlas import card, crop, query
from embarch_atlas.common import read_json, write_json

import pl1_cards
import pl1_fw
from test_contract import SCHEMAS, load
from test_floorplan import BOARD, make_atlas, run_graph
from test_near import synthetic_netlist

VOLATILE = ("svg", "svg_view")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return pl1_cards.card_atlas(tmp_path_factory.mktemp("cards"))


def validator():
    return jsonschema.Draft202012Validator(load(SCHEMAS / "card.schema.json"))


def stable(c: dict) -> dict:
    out = {k: v for k, v in c.items() if k not in VOLATILE}
    if out.get("probe"):
        out["probe"] = {k: v for k, v in out["probe"].items() if k != "nearby_sheet"}
    return out


def test_the_schema_is_valid_and_every_golden_validates_and_resolves(built):
    jsonschema.Draft202012Validator.check_schema(load(SCHEMAS / "card.schema.json"))
    ad, atlas = built
    v = card.View(ad, atlas)
    for name, addr in pl1_cards.ADDRESSES.items():
        g = pl1_cards.golden(name)
        assert not list(validator().iter_errors(g)), name
        assert g["address"] == addr and v.resolve(addr)[0] == addr
        ids = set(g["marks"]) | {p["part"] for p in ((g.get("probe") or {}).get("net") or {}).get("pins", [])}
        ids |= {f["pin"] for f in (g.get("probe") or {}).get("firmware", [])}
        assert all(v.resolve(i)[0] for i in ids), name


def test_the_goldens_are_what_card_answers(built):
    ad, atlas = built
    for name, addr in pl1_cards.ADDRESSES.items():
        c = card.build(ad, atlas, addr)
        c["atlas"]["stale"] = []
        assert not list(validator().iter_errors(c)), name
        if os.environ.get("EMBARCH_ATLAS_UPDATE_GOLDEN"):
            (pl1_cards.CARDS / f"{name}.json").write_text(json.dumps(c, indent=1, ensure_ascii=False) + "\n")
        assert stable(c) == stable(pl1_cards.golden(name)), name


def svg_ok(svg: str) -> ET.Element:
    root = ET.fromstring(svg)
    for el in root.iter():
        tag = el.tag.split("}", 1)[-1]
        assert tag in crop.ELEMENTS, tag
        for k in el.attrib:
            assert not k.lower().startswith("on") and "href" not in k.lower(), k
    assert "<script" not in svg and "foreignObject" not in svg and "url(" not in svg
    return root


def test_tp1_names_its_net_its_buffer_pin_the_adc_pin_the_ground_point_and_the_requirement(built):
    ad, atlas = built
    c = card.build(ad, atlas, "hw:main:TP1")
    text = card.render(c)
    assert c["probe"]["net"]["id"] == "net:main:PH_BUF"
    assert {"part": "hw:main:U3", "pin": "1", "role": "pin 1 (OUT)"} in c["probe"]["net"]["pins"]
    fw = c["probe"]["firmware"][0]
    assert fw["pin"] == "pin:PA0" and fw["periph"] == "periph:ADC1" and fw["use"] == "ADC1_IN5" and fw["from"] == "via grp:main:gain-filter"
    assert c["probe"]["ground"] == {"part": "hw:main:TP7", "net": "net:main:GND"}
    assert any("PL-001" in w["text"] for w in c["why"])
    assert "Side: not known: the atlas has read no board layout" in text
    drafted = [w for w in c["why"] if w["prov"] == "llm-unverified"]
    assert drafted and all(f"[proposed, llm-unverified" in l for l in text.splitlines() for w in drafted if l.strip().startswith(w["text"]))
    assert len(text) / query.CHARS_PER_TOKEN < 250
    assert c["board_entry"] == {"file": "boards/main/nets.md", "line": 5}
    assert c["open"] == "#atlas?focus=hw%3Amain%3ATP1&atlas=pl1%40a1b2c3d4e5f6"


def test_a_problem_card_opens_on_what_it_marks_and_marks_the_rest(built):
    ad, atlas = built
    c = card.build(ad, atlas, "prob:M1")
    assert c["kind"] == "problem" and c["title"].startswith("U3 pin 4") and c["problems"][0]["id"] == "prob:M1"
    root = svg_ok(c["svg"])
    ids = {el.get("data-id") for el in root.iter() if el.get("data-id")}
    assert "hw:main:U3" in ids


def test_every_drawn_part_sits_at_its_graph_position_under_one_transform(built):
    ad, atlas = built
    v = card.View(ad, atlas)
    for addr in ("hw:main:TP1", "grp:main:probe-buffer", "net:main:PH_BUF"):
        c = card.build(ad, atlas, addr)
        sv = c["svg_view"]
        root = svg_ok(c["svg"])
        assert len(c["svg"].encode()) <= crop.MAX_BYTES
        drawn = 0
        for el in root.iter():
            pid, tr = el.get("data-id"), el.get("transform")
            if not pid or not tr or pid not in v.nodes:
                continue
            x, y = map(float, re.findall(r"-?[\d.]+", tr))
            n = v.nodes[pid]
            assert abs(x - ((n["x"] - sv["x0"]) * sv["scale"] + sv["ox"])) < 0.06
            assert abs(y - ((n["y"] - sv["y0"]) * sv["scale"] + sv["oy"])) < 0.06
            assert 0 <= x <= sv["w"] and 0 <= y <= sv["h"]
            drawn += 1
        assert drawn >= 2, addr
        assert card.build(ad, atlas, addr)["svg"] == c["svg"]


def test_a_net_named_like_markup_is_escaped(tmp_path):
    ad, atlas = pl1_cards.card_atlas(tmp_path)
    g = read_json(atlas / "graph.json")
    raw = json.dumps(g).replace("PH_BUF", "<script>x</script>")
    write_json(atlas / "graph.json", json.loads(raw))
    c = card.build(ad, atlas, "hw:main:TP1")
    svg_ok(c["svg"])
    assert "&lt;script&gt;" in c["svg"]


def test_a_light_theme_and_a_missing_address(built):
    ad, atlas = built
    assert card.build(ad, atlas, "hw:main:TP1", theme="light")["svg"] != card.build(ad, atlas, "hw:main:TP1")["svg"]
    with pytest.raises(KeyError):
        card.build(ad, atlas, "hw:main:TP99")
    assert card.build(ad, atlas, "TP1")["address"] == "hw:main:TP1"


def test_q_card_is_the_text_and_refs_reports_the_verb(built):
    ad, atlas = built
    out = query.card(query.Atlas(ad, atlas.name), "hw:main:TP1")
    assert out.startswith("src: pl1@a1b2c3d4e5f6 graph.json") and "Net PH_BUF" in out and "<svg" not in out
    from embarch_atlas import refs
    assert "card" in refs.collect(None)["verbs"]


def test_a_two_thousand_part_board_answers_within_the_budget(tmp_path):
    ad, atlas = make_atlas(tmp_path, with_map_files=False)
    write_json(ad / "boards" / BOARD / "netlist.json", synthetic_netlist())
    for name in ("bom.json", "geometry.json"):
        (ad / "boards" / BOARD / name).unlink()
    pl1_fw.map_step(ad, atlas)
    run_graph(ad, atlas)
    card._GRAPH.clear()
    started = time.perf_counter()
    c = card.build(ad, atlas, "hw:main:U50")
    took = time.perf_counter() - started
    assert c["svg"] and len(c["svg"].encode()) <= crop.MAX_BYTES and took < 1.0, took
