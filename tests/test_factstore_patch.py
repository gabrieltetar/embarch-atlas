from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import probe, rules
from embarch_atlas.factstore import score as sc
from embarch_atlas.factstore import store as st

REPO = Path(__file__).resolve().parents[1]
NAME = fx.STORE_NAME
G0 = fx.G0
Q = st.quantity
BEACON = "src:fw:app/src/beacon.c"
ZDTS = "src:out:app:zephyr/zephyr.dts"
START = "symb:app:beacon_start"
LAMP_EN = "net:hull:LAMP_EN"
SCHEMA = json.loads((REPO / "schemas" / "factstore" / "probe.schema.json").read_text(encoding="utf-8"))


def built(extra=(), change=None) -> st.Store:
    m, s, facts = fx.parts()
    facts = facts + list(extra)
    if change:
        change({f["a"]: f for f in facts})
    m["version"] = st.store_version(m["readers"])
    return st.Store(m, s, facts)


def errors(extra=(), change=None) -> list[str]:
    store = built(extra, change)
    return st.check(st.Store(store.manifest, list(store.sources.values()), store.facts, rules.run(store)))


def result(store: st.Store, p: dict, image: str | None = None) -> str:
    assert probe.lint(p) == [], probe.lint(p)
    jsonschema.validate({"id": "x", **p}, SCHEMA)
    return probe.evaluate(store, p, image, fx.BASE)["result"]


def routed(item: str) -> list[dict]:
    return [{"item": item, "kind": "case", "state": fx.HEAD, "store": NAME, "image": None}]


def test_patch_1_an_absence_is_asked_of_the_board_or_image_a_variable_names():
    store = built()
    on_lamp = {"kind": "pad", "of": "$u", "where": {"v.part": {"var": "$u"}, "v.net": LAMP_EN}}
    assert result(store, {"all": [{"kind": "part", "where": {"v.ref": "U4"}, "bind": {"$u": "a"}}], "none": [on_lamp]}) == "held"
    assert result(store, {"all": [{"kind": "part", "where": {"v.ref": "U1"}, "bind": {"$u": "a"}, "a": "part:hull:*"}], "none": [on_lamp]}) == "missing"
    mast = {"all": [{"kind": "part", "a": "part:mast:U1", "bind": {"$u": "a"}}], "none": [on_lamp]}
    assert result(store, mast) == "gap"
    sleeps = lambda name: {"all": [{"kind": "symb", "where": {"v.name": name}, "bind": {"$f": "a"}}],
                           "none": [{"kind": "call", "of": "$f", "where": {"v.callee": {"re": "^k_msleep"}}}]}
    assert result(store, sleeps("beacon_start")) == "held"
    assert result(store, sleeps("clock_setup")) == "gap"
    assert probe.scope_named("pad:hull:U4:6") == "board:hull" and probe.scope_named(f"pin:{G0}:PB3") == f"chip:{G0}"
    assert probe.scope_named("img:app") == "img:app" and probe.scope_named("req:REQ-7") is None
    assert probe.lint({"none": [{"kind": "pad", "of": "$nobody"}]}) == ["variable $nobody is used before a pattern binds it"]
    assert "of names" in probe.lint({"none": [{"kind": "pad", "of": "the hull"}]})[0]


def test_patch_2_a_value_is_refused_and_an_absence_holds_a_join():
    store = built()
    lamp = {"kind": "pad", "where": {"v.net": LAMP_EN, "v.part": {"not": "part:hull:U1"}}}
    assert [f["a"] for f, _ in probe.match(store, lamp, {}, None, fx.BASE)] == ["pad:hull:R7:1"]
    u4 = {"kind": "part", "where": {"v.ref": "U4"}, "bind": {"$u": "a"}}
    between = lambda a, b: [{"kind": "pad", "of": "$u", "where": {"v.net": a}, "bind": {"$p": "v.part"}},
                            {"kind": "pad", "of": "$u", "where": {"v.net": b, "v.part": {"var": "$p"}}}]
    assert result(store, {"all": [u4], "none": [between("net:hull:3V3", LAMP_EN)]}) == "held"
    assert result(store, {"all": [u4], "none": [between("net:hull:3V3", "net:hull:GND")]}) == "missing"
    uncovered = [{"kind": "pad", "of": "$u", "where": {"v.net": LAMP_EN}, "bind": {"$n": "v.net"}}, {"kind": "net", "where": {"a": {"var": "$n"}, "v.named": False}}]
    assert result(store, {"all": [u4], "none": [uncovered]}) == "gap"
    assert probe.same(None, {"exists": False}) and probe.same(0, {"exists": True}) and not probe.same("x", {"not": {"re": "x"}})
    assert "is not a matcher" in probe.lint({"all": [{"kind": "pad", "where": {"v.net": {"isnt": "x"}}}]})[0]


def test_patch_3_a_group_of_any_carries_its_own_absence():
    store = built()
    lone = lambda ref: {"all": [{"kind": "part", "where": {"v.ref": ref}, "bind": {"$u": "a"}, "a": "part:hull:*"}],
                        "none": [{"kind": "pad", "of": "$u", "where": {"v.part": {"var": "$u"}, "v.net": LAMP_EN}}]}
    stub = [{"kind": "pad", "a": "pad:hull:U4:6", "where": {"v.net": None}}]
    assert result(store, {"any": [lone("U1"), lone("U4")]}) == "held"
    assert result(store, {"any": [lone("U1"), stub]}) == "held"
    assert result(store, {"any": [lone("U1"), [{"kind": "part", "where": {"v.ref": "U77"}}]]}) == "missing"
    shared = {"any": [lone("U4"), stub], "none": [{"kind": "part", "a": "part:hull:R7"}]}
    assert result(store, shared) == "missing"


def test_patch_4_the_paths_a_probe_asks_have_one_spelling_and_the_store_checks_it():
    values = lambda f: f[f"field:{G0}:RCC:APBENR1:TIM3EN"]["v"].update(values={"Disabled": 0, "Enabled": 1})
    step = lambda f: f["treg:lps22hb:WHO_AM_I"]["v"]["fields"].update(ODR={"lsb": 4, "width": 3, "step": Q("25 Hz"), "values": {"OneShot": 0}})
    cfg = fx.fact("const:app:beacon_cfg", {"name": "beacon_cfg", "value": [1, 74, "LAMP_MODE"], "from": "initializer"}, [fx.line(BEACON, 16)])
    store = built([cfg], lambda f: (values(f), step(f)))
    assert errors([cfg], lambda f: (values(f), step(f))) == []
    held = lambda kind, where: result(store, {"all": [{"kind": kind, "where": where}]}) == "held"
    assert held("call", {"v.callee": "gpio_pin_configure_dt", "v.args.1": "GPIO_OUTPUT_INACTIVE"})
    assert held("const", {"v.name": "beacon_cfg", "v.value.1": 74}) and not held("const", {"v.name": "beacon_cfg", "v.value.1": "0x4A"})
    assert held("prop", {"v.name": "gpios", "v.value.0.0": "node:app:/soc/gpio@50000400", "v.value.0.1": 3, "v.value.0.2": 0})
    assert held("field", {"v.name": "TIM3EN", "v.values.Enabled": 1})
    assert held("treg", {"v.name": "WHO_AM_I", "v.fields.ODR.step": {"q": "25 Hz"}, "v.fields.ODR.values.OneShot": 0, "v.fields.ID.width": 8})
    assert held("treg", {"v.name": "WHO_AM_I", "v.fields.ID": {"exists": True}, "v.fields.BDU": {"exists": False}})
    assert held("treg", {"v.name": "WHO_AM_I", "v.fields.*.step": {"q": "25 Hz"}}) and not held("treg", {"v.name": "WHO_AM_I", "v.fields.*.step": {"q": "50 Hz"}})
    assert held("const", {"v.name": "beacon_cfg", "v.value.*": "LAMP_MODE"}) and held("prop", {"v.name": "gpios", "v.value.*.1": 3})
    assert held("regop", {"v.on": "PSC", "v.expr|v.value": "BEACON_PRESCALER"}) and held("assign", {"v.target": "GPIO_InitStruct.Pull", "v.expr|v.value": "GPIO_NOPULL"})
    assert not held("regop", {"v.on": "PSC", "v.expr|v.value": 15999}) and held("regop", {"v.on": "PSC", "v.value": 15999})
    assert any("expr repeats value" in e for e in errors(change=lambda f: f["assign:probe:MX_GPIO_Init>GPIO_InitStruct.Pull"]["v"].update(expr="GPIO_NOPULL")))
    assert "names no one value" in probe.lint({"all": [{"kind": "treg", "bind": {"$s": "v.fields.*.step"}}]})[0]
    refused = lambda change, message: any(message in e for e in errors(change=change))
    assert refused(lambda f: f["call:app:beacon_start>gpio_pin_configure_dt"]["v"].update(args=["&lamp", 1]), "args is not a string")
    assert refused(lambda f: f["const:app:BEACON_PRESCALER"]["v"].update(value="0x3E7F"), "a number is an integer")
    assert refused(lambda f: f["sym:app:CONFIG_BEACON_PERIOD_MS"]["v"].update(value="y"), "y or n a boolean")
    assert refused(lambda f: f[f"prop:app:{fx.LAMP_NODE}#gpios"]["v"].update(value=[["&gpiob", 3, 0]]), "starts with the address of the node")
    assert refused(lambda f: f[f"prop:app:{fx.LAMP_NODE}#gpios"]["v"].update(value=[["node:app:/soc/gpio@50000400", 3, "GPIO_ACTIVE_HIGH"]]), "cells are integers")
    assert refused(lambda f: f[f"field:{G0}:RCC:APBENR1:TIM3EN"]["v"].update(values=[["Enabled", 1]]), "values maps each enumerated value")
    assert refused(lambda f: f["treg:lps22hb:WHO_AM_I"]["v"].update(fields={"ID": {"lsb": 0, "width": 8, "colour": "red"}}), "colour is not a key of a register field")
    assert refused(lambda f: f["treg:lps22hb:WHO_AM_I"]["v"].update(fields={"ID": {"lsb": 0, "width": 8, "step": "25 Hz"}}), "step is not a canonical quantity")
    assert refused(lambda f: f["treg:lps22hb:WHO_AM_I"]["v"].update(address="0x0F"), "address is written 0x and lower-case digits")
    c = st.contract()
    assert {"scalar", "hex", "call.args", "const.value", "prop.value", "prop.refs", "field.values", "treg.fields", "seq"} <= set(c["shapes"])
    assert c["kinds"]["call"]["fields"]["args"] == "s[]?"


def test_patch_5_refs_holds_the_node_a_clock_phandle_points_at():
    hsi, rcc = "node:app:/clocks/clk-hsi", "node:app:/soc/rcc@40021000"
    nodes = [fx.fact(hsi, {"path": "/clocks/clk-hsi", "labels": ["clk_hsi"], "compatible": ["fixed-clock"], "status": "okay"}, [fx.key(ZDTS, "/clocks/clk-hsi")]),
             fx.fact(rcc, {"path": "/soc/rcc@40021000", "labels": ["rcc"], "compatible": ["st,stm32g0-rcc"], "status": "okay"}, [fx.key(ZDTS, "/soc/rcc@40021000")])]
    clocks = lambda refs: fx.fact("prop:app:/soc/rcc@40021000#clocks", {"node": rcc, "name": "clocks", "value": [[hsi]], "refs": refs},
                                  [fx.key(ZDTS, "/soc/rcc@40021000:clocks")])
    assert errors(nodes + [clocks([hsi])]) == []
    assert any("the target node of every other phandle" in e for e in errors(nodes + [clocks([f"clk:{G0}:HSI16"])]))
    assert any("refs and the phandle entries name different nodes" in e for e in errors(nodes + [clocks([rcc])]))
    assert any("refs holds the pin of a gpios entry" in e for e in errors(change=lambda f: f[f"prop:app:{fx.LAMP_NODE}#gpios"]["v"].update(refs=[hsi])))
    p = {"all": [{"kind": "node", "where": {"v.labels": {"has": "clk_hsi"}}, "bind": {"$hsi": "a"}},
                 {"kind": "node", "where": {"v.labels": {"has": "rcc"}}, "bind": {"$rcc": "a"}},
                 {"kind": "prop", "where": {"v.node": {"var": "$rcc"}, "v.name": "clocks", "v.refs": {"has": {"var": "$hsi"}}, "v.value.0.0": {"var": "$hsi"}}}]}
    assert result(built(nodes + [clocks([hsi])]), p) == "held"


def test_patch_6_two_statements_of_one_function_are_asked_in_their_order():
    store = built()
    first = {"kind": "call", "where": {"v.callee": "gpio_pin_configure_dt"}, "bind": {"$f": "v.caller", "$at": "v.seq"}}
    later = lambda cmp: {"kind": "regop", "where": {"v.in": {"var": "$f"}, "v.on": "PSC", "v.seq": {cmp: {"var": "$at"}}}}
    assert result(store, {"all": [first, later("gt")]}) == "held"
    assert result(store, {"all": [first, later("lt")]}) == "missing"
    guard = {"kind": "guard", "where": {"v.in": {"var": "$f"}, "v.seq": {"lt": {"var": "$at"}}}}
    assert result(store, {"all": [first, guard]}) == "held"
    assert any("seq 1 is also" in e for e in errors(change=lambda f: f["regop:app:beacon_start>TIM3.PSC"]["v"].update(seq=1)))
    assert st.contract()["kinds"]["regop"].get("ordinal") and "!" not in json.dumps(later("gt"))


def test_patch_7_the_missing_units_and_a_tolerance_inside_a_list():
    assert Q("0.5 uA/V") == {"n": "0.0000005", "u": "A/V"} and Q("0.5 µA/V") == Q("0.5 uA/V")
    assert Q("8 ppm/degC") == {"n": "0.000008", "u": "1/degC"} and Q("0.01 %/degC") == {"n": "0.0001", "u": "1/degC"}
    assert Q("160.5 cycles") == {"n": "160.5", "u": "cycle"} and Q("1 cycle") == {"n": "1", "u": "cycle"}
    assert all(st.is_quantity(Q(x)) for x in ("0.5 uA/V", "8 ppm/degC", "160.5 cycles"))
    drift = fx.fact("limit:lps22hb:drift", {"of": "type:lps22hb", "param": "temperature drift", "max": Q("8 ppm/degC")}, [fx.page("lps22hb-datasheet", 11)],
                    prov="llm-verified")
    assert errors([drift]) == []
    store = built([drift])
    assert result(store, {"all": [{"kind": "limit", "where": {"v.max": {"q": "8 ppm/degC"}}}]}) == "held"
    assert result(store, {"all": [{"kind": "limit", "where": {"v.max": {"q": "8 ppm"}}}]}) == "missing"
    near = lambda q, tol: result(store, {"all": [{"kind": "remark", "where": {"v.quantities": {"has": {"q": q, "tol": tol}}}}]})
    assert near("2.01 Hz", "0.01") == "held" and near("2.01 Hz", "0") == "missing" and near("2 s", "0.5") == "missing"
    assert result(store, {"all": [{"kind": "limit", "where": {"v.max": {"gt": {"q": "300 kHz"}}, "v.param": {"re": "(?i)scl"}}}]}) == "held"


def test_patch_8_a_binding_description_a_dropped_symbol_and_a_conditional_return_have_a_home():
    store = built()
    assert result(store, {"all": [{"kind": "guard", "where": {"v.cond": {"re": "device_is_ready"}, "v.then": "return", "v.value": "-ENODEV"}}]}) == "held"
    assert result(store, {"all": [{"kind": "symb", "where": {"v.name": "spare_table", "v.linked": False, "v.section": ".spare", "v.addr": {"exists": False}}}]}) == "held"
    assert any("then 'explode' is not one of" in e for e in errors(change=lambda f: f["guard:app:beacon_start>return"]["v"].update(then="explode")))
    assert any("a symbol the linker dropped has no address" in e for e in errors(change=lambda f: f["symb:app:spare_table"]["v"].update(addr="0x20000000")))
    text = "Flash period of the lamp at rated current"
    described = fx.fact(f"remark:app:app/prj.conf#lamp-period-ms~{st.text_hash(text)}", {"text": text, "on": "lamp-period-ms"}, [fx.line("src:fw:app/prj.conf", 3)])
    assert errors([described]) == []
    asked = {"all": [{"kind": "remark", "where": {"v.on": "lamp-period-ms", "v.text": {"re": "rated current"}}, "cite": {"path": "app/prj.conf"}}]}
    assert result(built([described]), asked) == "held" and result(store, asked) == "missing"
    c = st.contract()
    assert c["kinds"]["guard"]["plane"] == "code" and {"remark.on", "symb.linked"} <= set(c["shapes"])


def test_patch_9_a_formula_is_a_kind_of_step_3_and_an_interface_is_not():
    c = st.contract()
    assert "step3" not in c["kinds"]["formula"] and c["kinds"]["ifc"]["step3"] is False
    store = built()
    assert result(store, {"all": [{"kind": "formula", "where": {"v.expr": {"re": r"f_clk\s*/\s*\(\(PSC \+ 1\)"}, "v.vars.PSC": "1"}}]}) == "held"


def test_patch_10_a_case_side_may_be_outside_and_leaves_the_denominator():
    stores = {NAME: built()}
    said = {"outside": {"reason": "no-supplied-document", "text": "the lamp maker's sheet was never supplied"}}
    p = {"id": "x-1", "sides": [{"all": [{"kind": "part", "a": "part:hull:D2"}]}, said]}
    assert probe.lint(p) == [] and jsonschema.validate(p, SCHEMA) is None
    task = [{"id": "x-1", "pair": "design-schematic", "finding": "The lamp is not the one its maker's sheet describes."}]
    c = sc.cases(stores, routed("x-1"), task, [p])
    assert c["rows"][0]["result"] == "outside" and c["counts"]["outside"] == 1 and c["routed"] == 0 and c["raised_share"] is None
    assert c["outside_reasons"] == {"no-supplied-document": 1}
    assert [r["result"] for r in probe.evaluate_sides(stores[NAME], p, None, fx.BASE)] == ["held", "outside"]
    bad = {"id": "x-1", "sides": [{"all": [{"kind": "part", "a": "part:hull:D2"}]}, {"outside": {"reason": "too hard", "text": "x"}}]}
    assert probe.lint(bad) == ["outside gives one reason of the contract's list and a sentence"]
    jsonschema.validate(sc.score({NAME: st.Store.load(fx.STORES / NAME)}, "invented", [], [], [], task, [p])["cases"],
                        json.loads((REPO / "schemas" / "factstore" / "score.schema.json").read_text(encoding="utf-8"))["properties"]["cases"])


def test_patch_11_the_second_side_of_a_case_sees_what_the_first_side_bound():
    stores = {NAME: st.Store.load(fx.STORES / NAME)}
    part = {"kind": "part", "a": "part:hull:*", "where": {"v.ref": {"in": ["C12.1", "D2", "R7"]}, "v.value": {"exists": True}},
            "bind": {"$ref": "v.ref", "$value": "v.value"}}
    bom = {"kind": "bom", "where": {"v.ref": {"var": "$ref"}, "v.value": {"not": {"var": "$value"}}}}
    p = {"id": "x-1", "rule": "bom-vs-schematic", "field": "value", "sides": [{"all": [part]}, {"all": [bom]}]}
    assert probe.lint(p) == [] and jsonschema.validate(p, SCHEMA) is None
    a, b = probe.evaluate_sides(stores[NAME], p, None, fx.BASE)
    assert (a["result"], b["result"]) == ("held", "held") and a["facts"] == ["part:hull:R7|*"] and b["facts"] == ["bom:hull:R7|*"]
    task = [{"id": "x-1", "pair": "schematic-schematic", "finding": "A part's value differs between the schematic and the BOM."}]
    c = sc.cases(stores, routed("x-1"), task, [p])
    assert c["rows"][0]["result"] == "raised-rule" and "part:hull:R7" in c["rows"][0]["finding"]
    alone = {"id": "x-1", "sides": [{"all": [bom]}, {"all": [part]}]}
    assert probe.lint(alone) == ["variable $ref is used before a pattern binds it", "variable $value is used before a pattern binds it"]
