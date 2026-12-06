from __future__ import annotations

from test_confirmation import run
from test_hearth import hearth, prints

import pl1_fw


def test_blocks_strips_and_links_carry_what_the_tab_draws(tmp_path, capsys):
    ad, atlas, _g = hearth(tmp_path)
    assert run(ad, "declare-feature", "battery-gauge", "--new", "--name", "Battery gauge") == 0
    assert run(ad, "declare-feature", "battery-gauge", "--link", "dt=dt:vbat") == 0
    g = pl1_fw.build(ad, atlas)
    fp = prints(g)
    for z in g["map"]["levels"][1:]:
        assert any("periph-block" in z["planes"][p]["draw"] for p in ("sch", "feat")), z["id"]
        assert all("wire" not in z["planes"][p]["draw"] for p in ("sch", "feat"))
    radio = fp["periph:RADIO"]
    assert (radio["scope"], radio["prov"]) == ("dedicated", "llm-unverified")
    ref = fp["ref:battery-gauge:ADC1"]
    assert ref["pts"][1] == [round(fp["periph:ADC1"]["x"] + fp["periph:ADC1"]["w"] / 2, 1), round(fp["periph:ADC1"]["y"] + fp["periph:ADC1"]["h"] / 2, 1)]
    assert fp["map:unassigned"]["name"] == "Used by no feature" and fp["map:not-grouped:main"]["name"].startswith("Not grouped")
    assert fp["feat:ph-measurement"]["head"] > 0
    links = g["map"]["links"]
    lens = next(l for l in g["map"]["lenses"] if l["id"] == "proposed")["marks"]
    assert links and all("prov" in l for l in links)
    assert {l["id"] for l in links if l["prov"] in ("deterministic", "llm-unverified")} <= set(lens)
    assert "grp:main:log-flash" in lens
    capsys.readouterr()


def test_the_ribbon_runs_on_one_line_above_the_axis_and_inside_home(tmp_path):
    _ad, _atlas, g = hearth(tmp_path)
    ribbon = g["map"]["chains"][0]
    ys = {c["y"] for c in ribbon["chips"]}
    assert len(ys) == 1
    axis_top = g["map"]["origin"]["y"]
    assert ys.pop() + ribbon["chips"][0]["h"] <= axis_top
    xs = [c["x"] for c in ribbon["chips"]]
    assert xs == sorted(xs) and all(b - a >= ribbon["chips"][0]["w"] for a, b in zip(xs, xs[1:]))
    home = g["map"]["home"]
    for c in ribbon["chips"]:
        assert home["x"] <= c["x"] and c["x"] + c["w"] <= home["x"] + home["w"] and home["y"] <= c["y"]
    core = g["map"]["core"]
    cx, cy = home["x"] + home["w"] / 2, home["y"] + home["h"] / 2
    assert core["x"] <= cx <= core["x"] + core["w"] and core["y"] <= cy <= core["y"] + core["h"]
