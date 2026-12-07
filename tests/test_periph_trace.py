from __future__ import annotations

import json
from pathlib import Path

import jsonschema

from embarch_atlas import graph, join, mapcheck, mapdata, organize
from embarch_atlas.common import read_json, write_json

import pl1_fw
from test_confirmation import run
from test_contract import SCHEMAS
from test_floorplan import schema_errors

TIM1 = "/soc/timers@40012c00"
TIM2 = "/soc/timers@40000000"
TIM3 = "/soc/timers@40000400"
TIM4 = "/soc/timers@40000800"
EXTI = "/soc/interrupt-controller@58000800"
RTC = "/soc/rtc@40002800"
GPIOB = "/soc/gpio@48000400"
BOARD_DTS = "fw:boards/pl1/pl1.dts:40"
SOC_DTSI = "zephyr:dts/arm/st/pl1-soc.dtsi:12"

FLOW = {
    "peripherals": [
        {"periph": "DMA1", "fns": 2, "modules": [], "entries": [
            {"module": "code:fw:lib/logstore", "kind": "init", "class": "product", "n": 1, "activities": ["act:logstore-init"]}]},
        {"periph": "CRC", "fns": 1, "modules": ["code:fw:lib/ph_cal"], "entries": []},
        {"periph": "TIM2", "fns": 3, "modules": ["code:zephyr:drivers/counter/counter_stm32"], "entries": [
            {"module": "code:zephyr:drivers/counter/counter_shell", "kind": "shell", "class": "bench", "n": 2, "activities": []}]},
        {"periph": "TIM3", "fns": 0, "modules": [], "entries": []},
        {"periph": "DMAMUX", "fns": 1, "modules": [], "with": ["DMA1", "TIM3"], "entries": []},
        {"periph": "ADC1", "fns": 1, "modules": [], "entries": [
            {"module": "code:fw:lib/logstore", "kind": "init", "class": "product", "n": 1, "activities": []}]},
    ],
    "entries": [{"id": "ent:isr:rtc_isr", "kind": "isr", "fn": "rtc_isr", "module": "code:fw:apps/pl1/src/power_mgr.c",
                 "detail": {"irq": 41, "device": None}}],
    "calls": [{"from": ["code:fw:apps/pl1/src/power_mgr.c", "power_mon_thread"], "scope": "exact", "api": "api:counter",
               "slot": "start", "targets": [{"dt": "dt:tim5", "to": None}]},
              {"from": ["code:zephyr:drivers/counter/counter_shell", "cmd_start"], "scope": "exact", "api": "api:counter",
               "slot": "start", "targets": [{"dt": "dt:tim3", "to": None}]}],
    "reach": {"code:zephyr:drivers/counter/counter_shell": {"class": "bench-only", "by": [], "layer": "drv"}},
}
TIM5 = "/soc/timers@40000c00"
PWR = "/soc/power@40007000"


def firmware(traced: bool):
    dt, in_use, pins, code = pl1_fw.firmware("A")
    if not traced:
        return dt, in_use, pins, code
    nodes = dt["nodes"]

    def node(path, label, compat, loc=BOARD_DTS, **extra):
        nodes[path] = {"labels": [label], "compats": [compat], "okay": True, "status": "okay", "parent": "/soc",
                       "ordinal": len(nodes) + 1, "refs": [], "props": {"status": {"loc": loc, "val": "okay"}}, **extra}

    node(TIM1, "tim1", "st,stm32-timers")
    node(TIM2, "tim2", "st,stm32-timers")
    node(TIM3, "tim3", "st,stm32-timers", loc=SOC_DTSI)
    node(TIM4, "tim4", "st,stm32-timers")
    node(TIM5, "tim5", "st,stm32-timers")
    node(PWR, "pwr", "st,stm32-pwr")
    node(PWR + "/vreg@600", "vreg_main", "st,stm32-vreg")
    dt["consumers"] = {"vreg_main": ["zephyr:soc/st/pl1/soc.c"]}
    node(EXTI, "exti", "st,stm32-exti", loc=SOC_DTSI)
    node(RTC, "rtc", "st,stm32-rtc", irqs=[{"controller": "/soc/nvic", "irq": 41, "priority": 0}])
    nodes["/charger"]["refs"] = [{"prop": "pwms", "node": TIM1}]
    nodes[GPIOB]["refs"] = [{"prop": "interrupt-parent", "node": EXTI}]
    nodes[pl1_fw.ADC]["refs"] = [{"prop": "clocks", "node": "/soc/rcc@58000000"}]
    per = in_use["peripherals"]
    for name, path in (("TIM1", TIM1), ("TIM2", TIM2), ("TIM3", TIM3), ("TIM4", TIM4), ("TIM5", TIM5), ("EXTI", EXTI), ("RTC", RTC)):
        per[name] = {"node": path, "dt_okay": True, "instantiated": name != "TIM3", "touched_by_code": name not in ("TIM3", "TIM4"),
                     "compatible": nodes[path]["compats"][0]}
    per["PWR"] = {"node": PWR, "dt_okay": True, "instantiated": False, "touched_by_code": False, "compatible": "st,stm32-pwr"}
    for name in ("DMA1", "CRC", "SCB", "DMAMUX"):
        per[name] = {"node": "", "dt_okay": False, "instantiated": False, "touched_by_code": True, "compatible": ""}
    return dt, in_use, pins, code


def map_step(ad: Path, atlas: Path, traced: bool = True) -> dict[str, dict]:
    dt, in_use, pins, code = firmware(traced)
    write_json(atlas / "dt.json", dt)
    write_json(atlas / "in_use.json", in_use)
    write_json(atlas / "pins.json", pins)
    if traced:
        write_json(atlas / "flow.json", FLOW)
    elif (atlas / "flow.json").is_file():
        (atlas / "flow.json").unlink()
    stamp = read_json(atlas / "atlas.json")
    J, _r, _s = join.load_join(ad, atlas, stamp, dt, in_use, log=lambda *a: None)
    mapdata.run(ad, atlas, J, stamp, pins, code, log=lambda *a: None)
    return {p["id"]: p for p in read_json(atlas / "chain.json")["peripherals"]}


def build(ad: Path, atlas: Path) -> dict:
    map_step(ad, atlas)
    dt, in_use, pins, code = firmware(True)
    stamp = read_json(atlas / "atlas.json")
    J, _r, _s = join.load_join(ad, atlas, stamp, dt, in_use, log=lambda *a: None)
    report = {"candidates": [dict(f, severity=f["severity"]) for f in mapcheck.run(ad, atlas)["findings"]], "checks": []}
    return graph.run(ad, atlas, J, stamp, pins, report, log=lambda *a: None, code=code)


def via(p: dict, fid: str) -> str | None:
    return next((f["via"] for f in p["features"] if f["id"] == fid), None)


def test_each_trace_rule_attributes_a_peripheral_to_the_feature_that_uses_it(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    p = map_step(ad, atlas)
    assert via(p["periph:TIM1"], "feat:charging") == "dt-ref:charger.pwms"
    assert via(p["periph:DMA1"], "feat:log-storage") == "act:logstore-init"
    assert via(p["periph:CRC"], "feat:ph-measurement") == "code:fw:lib/ph_cal"
    assert via(p["periph:SCB"], "feat:mcu-core") == "cpu-core"
    assert via(p["periph:RTC"], "feat:charging") == "isr:rtc_isr"
    assert via(p["periph:TIM5"], "feat:charging") == "api:code:fw:apps/pl1/src/power_mgr.c"
    assert p["periph:TIM3"]["bench"] == ["code:zephyr:drivers/counter/counter_shell"]
    assert via(p["periph:PWR"], "feat:mcu-core") == "consumer:zephyr:soc/st/pl1/soc.c"
    assert {f["id"]: f["via"] for f in p["periph:DMAMUX"]["features"]} == {"feat:log-storage": "with:DMA1"}
    rcc = {f["id"]: f["via"] for f in p["periph:RCC"]["features"]}
    assert rcc == {f["id"]: "dt-ref:adc1.clocks" for f in p["periph:ADC1"]["features"]} and p["periph:RCC"]["scope"] == "shared"
    gpiob = {f["id"] for f in p["periph:GPIOB"]["features"]}
    exti = p["periph:EXTI"]["features"]
    assert gpiob == {"feat:charging"} and {f["id"] for f in exti} == gpiob
    assert {f["via"] for f in exti} == {"dt-ref:gpiob.interrupt-parent"}


def test_the_trace_never_drops_what_the_earlier_rules_found(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    before = map_step(ad, atlas, traced=False)
    after = map_step(ad, atlas)
    for pid, p in before.items():
        assert {f["id"] for f in p["features"]} <= {f["id"] for f in after[pid]["features"]}
    assert before["periph:RADIO"]["scope"] == after["periph:RADIO"]["scope"] == "dedicated"
    assert "feat:log-storage" not in {f["id"] for f in after["periph:ADC1"]["features"]}
    left = sorted(pid for pid, p in after.items() if p["scope"] == "none")
    assert left == ["periph:IWDG", "periph:TIM2", "periph:TIM3", "periph:TIM4"]


def test_an_enabled_peripheral_with_no_feature_is_a_warning_unless_its_intent_is_declared(tmp_path):
    ad, atlas = pl1_fw.make(tmp_path)
    write_json(ad / "boards" / "bindings.json", {"dt_intent": {"tim4": "kept for the next board's buzzer"}})
    p = map_step(ad, atlas)
    tim2, tim3, tim4 = p["periph:TIM2"], p["periph:TIM3"], p["periph:TIM4"]
    assert tim2["warn"] and tim2["enabled_at"] == BOARD_DTS and tim2["bench"] == ["code:zephyr:drivers/counter/counter_shell"]
    assert tim3["warn"] and not tim3["touched"] and tim3["enabled_at"] == SOC_DTSI
    assert not tim4["warn"] and tim4["intent"] == "kept for the next board's buzzer"
    assert not p["periph:SCB"]["warn"] and not p["periph:DMA1"]["warn"]
    found = [f for f in mapcheck.run(ad, atlas)["findings"] if f["class"] == "periph-no-purpose"]
    assert sorted(f["key"] for f in found) == ["periph:TIM2", "periph:TIM3"] and {f["severity"] for f in found} == {"warning"}
    assert any("used only by shell commands" in e for e in found[0]["evidence"])


def test_the_warning_is_a_mark_on_the_map_a_problem_and_a_question(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    write_json(ad / "boards" / "bindings.json", {"dt_intent": {"tim4": "kept for the next board's buzzer"}})
    g = build(ad, atlas)
    assert not schema_errors(g)
    fps = {f["id"]: f for f in g["map"]["footprints"]}
    assert fps["periph:TIM2"].get("warn") and fps["periph:TIM3"].get("warn") and "warn" not in fps["periph:TIM1"]
    warned = [x for x in g["problems"] if x["sev"] == "warn"]
    assert sorted(n for x in warned for n in x["nodes"]) == ["periph:TIM2", "periph:TIM3"] and all(x["id"][0] == "W" for x in warned)
    org = organize.read(atlas)
    jsonschema.Draft202012Validator(read_json(SCHEMAS / "organize.schema.json")).validate(org)
    qs = {q["id"]: q for q in org["questions"] if q["gap"] == "G17"}
    assert set(qs) == {"q:periph:TIM2", "q:periph:vendor-defaults"}
    own = qs["q:periph:TIM2"]
    assert own["options"][0]["recommended"] and "Is it needed?" in own["ask"] and "counter_shell" in own["fact"]
    assert qs["q:periph:vendor-defaults"]["about"] == ["periph:TIM3"]
    assert {c["class"] for c in org["checks"]} >= {"periph-no-purpose"}
    assert run(ad, "story", "answer", "q:periph:TIM2=2") == 0
    assert "tim2" in read_json(ad / "boards" / "bindings.json")["dt_intent"]
    g = build(ad, atlas)
    fps = {f["id"]: f for f in g["map"]["footprints"]}
    assert "periph:TIM2" in fps["map:idle"]["members"] if "periph:TIM2" not in fps else "warn" not in fps["periph:TIM2"]
    assert "q:periph:TIM2" not in {q["id"] for q in organize.read(atlas)["questions"]}
    assert run(ad, "story", "answer", "--undo", "q:periph:TIM2") == 0
    assert list(read_json(ad / "boards" / "bindings.json")["dt_intent"]) == ["tim4"]
    capsys.readouterr()


def test_the_flow_file_lists_who_touches_each_register_block():
    import pl1_image
    fl = json.loads((pl1_image.FW / "flow.json").read_text())
    by = {r["periph"]: r for r in fl["peripherals"]}
    assert by["ADC1"]["modules"] == ["code:zephyr:drivers/adc/adc_stm32"]
    assert {(e["module"], e["class"]) for e in by["ADC1"]["entries"]} >= {("code:fw:apps/pl1/src/ph_logger.c", "product")}
    assert by["I2C2"]["entries"] == [{"module": "code:fw:drivers/charger", "kind": "shell", "class": "bench", "n": 2,
                                      "activities": ["act:shell-charger"]}]
    assert by["TIM6"] == {"periph": "TIM6", "fns": 0, "modules": [], "computed": 0, "with": [], "entries": []}


def test_no_disable_it_turns_the_warning_into_a_decided_change(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    write_json(ad / "boards" / "bindings.json", {"dt_intent": {"tim4": "kept for the next board's buzzer"}})
    build(ad, atlas)
    assert run(ad, "story", "answer", "q:periph:TIM2=3") == 0
    change = read_json(ad / "boards" / "bindings.json")["dt_change"]["tim2"]
    assert change["status"] == "disabled" and change["overlay"] == '&tim2 { status = "disabled"; };'
    g = build(ad, atlas)
    assert not schema_errors(g)
    fp = {f["id"]: f for f in g["map"]["footprints"]}["periph:TIM2"]
    assert fp["change"] == {"status": "disabled", "overlay": '&tim2 { status = "disabled"; };'} and "warn" not in fp
    found = {f["class"]: f for f in mapcheck.run(ad, atlas)["findings"] if f["key"] == "periph:TIM2"}
    assert set(found) == {"periph-change-decided"} and found["periph-change-decided"]["severity"] == "info"
    assert '&tim2 { status = "disabled"; };' in found["periph-change-decided"]["evidence"]
    assert "q:periph:TIM2" not in {q["id"] for q in organize.read(atlas)["questions"]}
    capsys.readouterr()


def test_a_driver_shared_by_several_instances_attributes_an_instance_only_when_nothing_else_does(tmp_path, monkeypatch):
    from embarch_atlas import features
    ad, atlas = pl1_fw.make(tmp_path)
    map_step(ad, atlas)
    fdoc = features.load(ad)
    features.link(features.find(fdoc, "log-storage"), "dt", "dt:tim2", prov="engineer-declared")
    features.save(ad, fdoc)
    flow = json.loads(json.dumps(FLOW))
    for r in flow["peripherals"]:
        if r["periph"] == "TIM2":
            r["modules"] = ["code:fw:lib/ph_cal"]
    flow["peripherals"].append({"periph": "TIM4", "fns": 1, "modules": ["code:fw:lib/ph_cal"], "entries": []})
    monkeypatch.setattr(__import__(__name__), "FLOW", flow)
    p = map_step(ad, atlas)
    assert {f["id"] for f in p["periph:TIM2"]["features"]} == {"feat:log-storage"}
    assert via(p["periph:TIM4"], "feat:ph-measurement") == "code:fw:lib/ph_cal"
    assert via(p["periph:CRC"], "feat:ph-measurement") == "code:fw:lib/ph_cal"


def test_a_peripheral_only_a_possible_route_reaches_stays_attributed_and_says_possible(tmp_path, monkeypatch):
    ad, atlas = pl1_fw.make(tmp_path)
    flow = json.loads(json.dumps(FLOW))
    flow["peripherals"].append({"periph": "TIM4", "fns": 2, "modules": [], "computed": 2, "with": [], "entries": [
        {"module": "code:fw:lib/logstore", "kind": "callback", "class": "possible", "n": 1, "activities": ["act:logstore-init"]}]})
    monkeypatch.setattr(__import__(__name__), "FLOW", flow)
    p = map_step(ad, atlas)
    assert via(p["periph:TIM4"], "feat:log-storage") == "possible:act:logstore-init"
    assert not p["periph:TIM4"]["warn"] and p["periph:TIM4"]["scope"] == "dedicated"
    assert p["periph:TIM2"]["warn"] and p["periph:TIM3"]["warn"]
    assert via(p["periph:DMA1"], "feat:log-storage") == "act:logstore-init"
    found = {f["key"] for f in mapcheck.run(ad, atlas)["findings"] if f["class"] == "periph-no-purpose"}
    assert "periph:TIM4" not in found and {"periph:TIM2", "periph:TIM3"} <= found
