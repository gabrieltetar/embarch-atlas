from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import probe, reader, routing, rules
from embarch_atlas.factstore import score as sc
from embarch_atlas.factstore import store as st

REPO = Path(__file__).resolve().parents[1]
NAME = fx.STORE_NAME
G0 = fx.G0
Q = st.quantity
LAMP_PROP = f"prop:app:{fx.LAMP_NODE}#gpios"
ZDTS = "src:out:app:zephyr/zephyr.dts"
MAIN_C = "src:fw:probe/Core/Src/main.c"
CLOCK_C = "src:fw:loader/src/clock.c"


def by(facts: list[dict], address: str, config: str | None = None) -> dict:
    return next(f for f in facts if f["a"] == address and (config is None or config in (f["scope"].get("configs") or [])))


def errors_after(change) -> list[str]:
    m, s, facts = fx.parts()
    change(m, {x["id"]: x for x in s}, facts)
    m["state"]["id"] = st.state_id(m["state"]["roots"], [i["ic"] for i in m["images"]])
    m["version"] = st.store_version(m["readers"])
    try:
        found = rules.run(st.Store(m, s, facts))
    except st.MALFORMED:
        found = []
    return st.check(st.Store(m, s, facts, found))


def findings_after(change) -> list[dict]:
    m, s, facts = fx.parts()
    change(m, {x["id"]: x for x in s}, facts)
    return rules.run(st.Store(m, s, facts))


def refused(change, message: str) -> bool:
    return any(message in e for e in errors_after(change))


def lamp_lines(image: str, pin: str, line: int, label: str | None = None) -> list[dict]:
    cites = [fx.line(MAIN_C, line), fx.key("src:out:probe:main.i", "MX_GPIO_Init")]
    rows = [f for f in fx.binding(False) if not f["a"].startswith(f"use:{image}:pin:{pin}#")]
    values = (("function", "gpio"), ("direction", "out"), ("drive", "push-pull"), ("pull", "none"))
    return rows, [fx.use(image, "pin", f"pin:{G0}:{pin}", setting, value, "init-code", cites, **({"label": label} if setting == "function" and label else {}))
                  for setting, value in values]


def two_states(tmp_path: Path) -> dict[str, st.Store]:
    fx.build(tmp_path / "head", label="head")
    fx.build(tmp_path / "before-fix", label="before-fix")
    return routing.load_stores(tmp_path)


def test_redteam_1_an_image_names_its_recipe_and_an_unbuilt_one_says_why():
    assert refused(lambda m, s, f: m["images"][4].pop("unbuilt"), "not built, with no reason")
    def no_steps(m, s, f):
        m["images"][1]["identity"]["recipe"]["steps"] = []
        m["images"][1]["ic"] = st.image_config_id(m["images"][1]["identity"])
    assert refused(no_steps, "built, with no build output or no recipe step")
    store = st.Store.load(fx.STORES / NAME)
    assert store.image("img:loader")["identity"]["recipe"]["by"] == "atlas" and store.image("img:demo")["unbuilt"]
    assert sc.score({NAME: store}, "invented")["stores"]["rows"][0]["unbuilt"] == ["img:demo"]


def test_redteam_2_critic_1_every_item_is_scored_in_the_store_of_its_state(tmp_path):
    stores = two_states(tmp_path)
    head, before = fx.commit_of("head")[:12], fx.commit_of("before-fix")[:10]
    tasks = [dict(fx.CASES[0], state=before), dict(fx.CASES[1], state=head), dict(fx.CASES[5], state="0000000")]
    routed = routing.route(stores, fx.QUESTIONS[:1], tasks, head)
    assert {r["item"]: r["store"] for r in routed} == {"bw-01": "head", "bw-C01": "before-fix", "bw-C02": "head", "bw-C06": None}
    c = sc.cases(stores, routed, tasks, fx.CASE_PROBES)
    assert c["counts"]["unrouted"] == 1 and c["counts"]["raised-rule"] == 2 and (c["cases"], c["routed"], c["raised_share"]) == (3, 2, "1")
    assert {r["case"]: r["store"] for r in c["rows"]} == {"bw-C01": "before-fix", "bw-C02": "head", "bw-C06": None}
    whole = sc.score(stores, "invented", routed, fx.QUESTIONS[:1], fx.NEED_PROBES, tasks, fx.CASE_PROBES)
    assert whole["stores"]["built"] == 2 and [u["item"] for u in whole["unrouted"]] == ["bw-C06"]
    assert "| 2, 1 (2 images unbuilt) |" in sc.table([whole])


def test_redteam_2_two_targets_at_one_state_are_told_apart_by_the_target_the_item_names(tmp_path):
    for target in ("Examples/GPIO/GPIO_Blink", "Examples/TIM/TIM_Beacon"):
        m, s, facts = fx.parts()
        m["target"] = target
        fx.written(tmp_path / target.rpartition("/")[2], m, s, facts)
    stores = routing.load_stores(tmp_path)
    question = {"id": "q", "needs": [{"fact": "x", "source": "Projects/Board/Examples/TIM/TIM_Beacon/Src/main.c:12", "plane": "code"}]}
    routed = routing.route(stores, [question, {"id": "r", "needs": [{"fact": "y", "source": "elsewhere", "plane": "code"}]}], [], fx.HEAD)
    assert [(r["item"], r["store"]) for r in routed] == [("q", "TIM_Beacon"), ("r", None)]
    assert "names the target of none" in routed[1]["reason"]


def test_redteam_3_the_state_id_covers_every_root_a_build_read():
    m, _, _ = fx.parts()
    images = [i["ic"] for i in m["images"]]
    roots = copy.deepcopy(m["state"]["roots"])
    roots[1]["dirty"] = [{"path": "dts/arm/st/g0/stm32g071.dtsi", "version": fx.version("a west patch")}]
    assert st.state_id(roots, images) != m["state"]["id"]
    roots = copy.deepcopy(m["state"]["roots"])
    roots[3]["untracked"] = [{"path": "components/boards/custom.h", "version": fx.version("a header git ignores")}]
    assert st.state_id(roots, images) != m["state"]["id"]
    assert refused(lambda m, s, f: s[fx.DTSI].update(root="elsewhere"), "a file names the root of the state")
    def no_root(m, s, f):
        m["images"][0]["identity"]["platform"]["root"] = "nowhere"
        m["images"][0]["ic"] = st.image_config_id(m["images"][0]["identity"])
    assert refused(no_root, "the platform names no root of the state")
    assert refused(lambda m, s, f: m["state"]["roots"][3].update(tree=None), "neither a commit nor a hash of its tree")


def test_redteam_4_critic_10_the_content_hash_covers_the_manifest(tmp_path):
    one = fx.build(tmp_path / "one")
    m, s, facts = fx.parts()
    for i in m["images"]:
        i["pairing"]["default"] = fx.LAMPFIX
    two = fx.written(tmp_path / "two", m, s, facts)
    assert st.check(two) == [] and one.manifest["files"] == two.manifest["files"]
    assert one.manifest["content"] != two.manifest["content"]
    d = sc.determinism({"x": one}, {"x": two})
    assert d["same"] == 0 and d["rows"][0]["differing"] == [st.MANIFEST]


def test_redteam_4_the_second_store_is_hashed_from_disk_and_checked(tmp_path):
    one, two = fx.build(tmp_path / "one"), fx.build(tmp_path / "two")
    assert sc.determinism({"x": one}, {"x": two}) == {"checked": 1, "same": 1, "rows": [{"store": "x", "same": True, "differing": [], "errors": []}]}
    board = tmp_path / "two" / "facts" / "board.jsonl"
    board.write_text(board.read_text().replace('"n":"330"', '"n":"999"'))
    d = sc.determinism({"x": one}, {"x": st.Store.load(tmp_path / "two")})
    assert d["same"] == 0 and d["rows"][0]["differing"] == ["facts/board.jsonl"] and d["rows"][0]["errors"]
    assert sc.determinism({"x": one}, {})["rows"][0]["differing"] == ["no second build"]


def test_redteam_5_a_second_build_in_another_folder_gives_the_same_content(tmp_path):
    one = fx.build(tmp_path / "one", folder="/work/first/build")
    two = fx.build(tmp_path / "two", folder="/elsewhere/second/build")
    assert one.build != two.build and one.manifest["content"] == two.manifest["content"]
    assert sc.determinism({"x": one}, {"x": two})["same"] == 1
    elf = one.sources["src:out:app:zephyr/zephyr.elf"]
    assert elf["version"] == st.output_version("elf", elf["path"], one.sources[elf["from"]]["version"])
    assert refused(lambda m, s, f: s["src:out:app:zephyr/zephyr.elf"].update(version=fx.version("the bytes")), "never its bytes")
    m, s, facts = fx.parts()
    by(facts, "symb:app:beacon_start")["v"]["section"] = "/work/first/build/zephyr/.text"
    leaked = fx.written(tmp_path / "leaked", m, s, facts, folder="/work/first/build")
    assert st.check(leaked) == ["the build folder /work/first/build is in the hashed content"]


def with_overlay(m, s, facts) -> str:
    overlay = fx.source("src:fw:app/boards/brinewatch_hull.overlay", "file", "dts")
    s[overlay["id"]] = overlay
    for sid in (fx.DT_SET, "src:set:app:all"):
        s[sid]["members"] = s[sid]["members"] + [overlay["id"]]
        s[sid]["version"] = st.set_version(s, s[sid])
    for row in s.values():
        if row["kind"] == "output":
            row["version"] = st.output_version(row["role"], row["path"], s[row["from"]]["version"])
    return overlay["id"]


def test_redteam_6_an_overlay_that_reassigns_a_property_stales_its_sliced_facts():
    m, s, facts = fx.parts()
    by_id = {x["id"]: x for x in s}
    overlay = with_overlay(m, by_id, facts)
    store = fx.judged(m, list(by_id.values()), facts)
    assert st.check(store) == []
    edit = {overlay: fx.version("the overlay now sets lamp_en gpios to gpiob 4")}
    marks = st.marks(store, edit)
    for address in (LAMP_PROP, "use:app:pin:PB3#function", "use:app:pin:PB8#function"):
        assert marks[address + "|*"] == {"mark": "stale", "files": ["app/boards/brinewatch_hull.overlay"]}, address
    assert st.finding_marks(store, edit)[f"pin-label-vs-net|{fx.BASE}|use:app:pin:PB3#function"]["mark"] == "stale"
    told = st.marks(store, {**edit, fx.LAMP_SLICE: fx.version(fx.LAMP_SLICE + " reassigned"), fx.I2C_SLICE: store.sources[fx.I2C_SLICE]["version"]})
    assert told[LAMP_PROP + "|*"]["mark"] == "stale" and told[f"prop:app:{fx.I2C_NODE}#clock-frequency|*"]["mark"] == "fresh"
    assert refused(lambda m, s, f: s[fx.LAMP_SLICE].update(of=fx.DTS), "a slice names its key and the set of inputs it is cut from")


def test_redteam_7_a_gap_goes_stale_with_what_it_searched_and_a_new_file_gives_unknown():
    store = st.Store.load(fx.STORES / NAME)
    marks = st.marks(store, {CLOCK_C: fx.version("clock.c now passes a constant pull")})
    assert marks["use:loader:pin:PA5#pull|*"] == {"mark": "stale", "files": ["loader/src/clock.c"]}
    assert marks["use:loader:pin:PB3#function|*"]["mark"] == "stale"
    new = st.marks(store, {}, new=[{"root": "fw", "path": "app/boards/brinewatch_hull.overlay"}])
    assert new[LAMP_PROP + "|*"] == {"mark": "unknown", "files": ["the devicetree inputs of app"]}
    assert new["use:app:pin:PB8#pull|*"]["mark"] == "unknown" and new["part:hull:R7|*"]["mark"] == "fresh"
    assert new["use:radio:pin:P0.14#function|*"]["mark"] == "fresh"
    told = st.marks(store, {fx.LAMP_SLICE: store.sources[fx.LAMP_SLICE]["version"]}, new=[{"root": "fw", "path": "app/boards/x.overlay"}])
    assert told[LAMP_PROP + "|*"]["mark"] == "fresh"
    assert reader.stale_marks(store, {"versions": {}, "new": [{"root": "fw", "path": "app/boards/x.overlay"}], "unseen": []}) == \
        st.marks(store, {}, new=[{"root": "fw", "path": "app/boards/x.overlay"}])
    assert st.coverage_marks(store, {"src:doc:hull-bom-a": fx.version("Rev B")})["bom|board:hull"]["mark"] == "stale"


def test_redteam_8_a_cite_on_a_slice_names_its_key_and_never_a_line():
    store = st.Store.load(fx.STORES / NAME)
    cite = store.get(LAMP_PROP)["cites"][0]
    assert cite == {"src": fx.LAMP_SLICE, "key": fx.LAMP_NODE + ":gpios"}
    moved = st.marks(store, {fx.DTS: fx.version("ten lines inserted at the top"), fx.LAMP_SLICE: store.sources[fx.LAMP_SLICE]["version"],
                             fx.I2C_SLICE: store.sources[fx.I2C_SLICE]["version"]})
    assert moved[LAMP_PROP + "|*"]["mark"] == "fresh"
    def with_line(m, s, f):
        by(f, LAMP_PROP)["cites"][0] = {"src": fx.LAMP_SLICE, "line": 41}
    assert refused(with_line, "a cite on a slice names its key, never a line")


def test_redteam_9_a_remark_is_addressed_by_its_text_and_an_ordinal_is_no_bridge_side():
    assert fx.REMARK == f"remark:app:app/src/beacon.c#beacon_start~{st.text_hash('blink  the lamp at 2 Hz')}"
    assert st.address_form("remark").match(fx.REMARK) and not st.address_form("remark").match("remark:app:app/src/beacon.c#L27")
    def moved_line(m, s, f):
        by(f, fx.REMARK)["cites"][0]["line"] = 28
    rows = [x for x in findings_after(moved_line) if x["rule"] == "bridge:lamp-rate-remark" and x["config"] == fx.BASE]
    assert [x["state"] for x in rows] == ["raised"]
    def ordinal(m, s, f):
        by(f, "bridge:temperature-floor")["v"]["a"] = {"kind": "regop", "a": "regop:loader:clock_setup>RCC.APBENR1!1", "field": "v.value"}
    assert refused(ordinal, "a bridge side names an ordinal address")
    assert probe.lint({"id": "x", "all": [{"kind": "call", "a": "call:app:beacon_start>k_msleep!2"}]}) == [
        "an ordinal address moves with the code above it: match its fields"]


def test_redteam_10_a_node_is_addressed_by_its_compiled_path():
    store = st.Store.load(fx.STORES / NAME)
    baro = store.get(f"node:app:{fx.BARO_NODE}")
    assert baro["v"]["labels"] == [] and baro["v"]["path"] == fx.BARO_NODE
    assert store.get(f"node:app:{fx.I2C_NODE}")["v"]["labels"] == ["i2c1", "sensor_bus"]
    assert store.get(f"prop:app:{fx.I2C_NODE}#%23address-cells")["v"]["name"] == "#address-cells"
    found = probe.evaluate(store, {"id": "x", "all": [{"kind": "node", "where": {"v.labels": {"has": "sensor_bus"}}, "bind": {"$n": "a"}},
                                                      {"kind": "prop", "where": {"v.node": {"var": "$n"}, "v.name": "clock-frequency"}}]})
    assert found["result"] == "held" and found["facts"] == [f"node:app:{fx.I2C_NODE}|*", f"prop:app:{fx.I2C_NODE}#clock-frequency|*"]


def test_redteam_11_a_name_two_units_carry_is_qualified_by_its_unit():
    store = st.Store.load(fx.STORES / NAME)
    twins = [f["a"] for f in store.select(kind="symb") if f["v"]["name"] == "tick_handler"]
    assert twins == ["symb:app:tick_handler#app/src/beacon.c", "symb:app:tick_handler#app/src/sense.c"]
    macros = {f["a"]: f["v"]["value"] for f in store.select(kind="sym") if f["v"]["name"] == "MAST_WAKE_PIN"}
    assert macros == {"sym:radio:MAST_WAKE_PIN#radio/config/pins.h": 14, "sym:radio:MAST_WAKE_PIN#radio/src/legacy.h": 11}
    assert store.get("symb:radio:_ZN4Mast4wakeEv")["v"]["demangled"] == "Mast::wake()"
    stated = next(f for f in store.findings if f["rule"] == "use-vs-stated" and f["config"] == fx.BASE)
    assert stated["pair"] == "firmware-firmware" and [s["value"] for s in stated["sides"]] == ["none", "up"]
    assert stated["sides"][1]["fact"] == "sym:probe:PA5.GPIO_PuPd"
    def from_ioc(m, s, f):
        by(f, "use:probe:pin:PA5#speed")["v"]["basis"] = "read"
        by(f, "use:probe:pin:PA5#speed")["prov"] = "deterministic"
    assert refused(from_ioc, "a line from ioc is inferred, never read")


REAL_SHAPES = [
    ("reg", "reg:{}:{}:{}", ("nrf52840", "UARTE0", "PSEL.RXD")), ("field", "field:{}:{}:{}:{}", ("nrf52840", "UARTE0", "PSEL.RXD", "PIN")),
    ("reg", "reg:{}:{}:{}", ("stm32g0b1", "TIM1", "CCMR1_Output")), ("reg", "reg:{}:{}:{}", ("nrf52840", "P0", "PIN_CNF[%s]")),
    ("pin", "pin:{}:{}", ("stm32g0b1", "PC14-OSC32_IN")), ("chip", "chip:{}", ("nrf5340-cpuapp",)), ("periph", "periph:{}:{}", ("stm32g0b1", "SysTick")),
    ("sym", "sym:probe:{}", ("ADC1.Channel-0\\#ChannelRegularConversion",)), ("sym", "sym:probe:{}", ("PC14-OSC32_IN (PC14).Mode",)),
    ("unit", "unit:probe:{}", ("Application/User/Core Src/main.c",)), ("part", "part:hull:{}", ("C12.1",)), ("pad", "pad:hull:{}:{}", ("C12.1", "2")),
    ("pad", "pad:hull:{}:{}", ("J4", "A1/B12")), ("net", "net:hull:{}", ("VBAT SENSE",)), ("net", "net:hull:{}", ("+VLAMP_(VCC)_1",)),
    ("tpin", "tpin:lps22hb:{}", ("~CE",)), ("tpin", "tpin:lps22hb:{}", ("*CS",)), ("tpin", "tpin:nrf52840:{}", ("P0.00/XL1",)),
    ("symb", "symb:app:{}", ("__FUNCTION__.8",)), ("symb", "symb:app:{}", ("$d",)), ("node", "node:app:{}", ("/soc/i2c@40005400/lps22hb@5c",)),
    ("prop", "prop:app:{}#{}", ("/soc/adc@40012400", "st,adc-prescaler")), ("net", "net:hull:{}", ("µC_RESET",)),
]


@pytest.mark.parametrize("kind, form, names", REAL_SHAPES, ids=[f"{r[0]} {r[2][-1]}" for r in REAL_SHAPES])
def test_redteam_12_13_critic_4_one_escape_rule_takes_every_real_name(kind, form, names):
    address = form.format(*(st.esc(n) for n in names))
    assert st.address_form(kind).match(address), address
    assert [st.unesc(p) for p in address.split(":")[-len(names):]] == list(names) or "#" in form
    assert not any(c in address for c in " *?[]\\")


def test_redteam_12_a_cluster_register_does_not_read_as_a_field():
    register = "reg:nrf52840:UARTE0:" + st.esc("PSEL.RXD")
    assert st.address_form("reg").match(register) and not st.address_form("field").match(register.replace("reg:", "field:"))
    assert st.esc("PIN_CNF[3]") == "PIN_CNF%5B3%5D" and st.unesc("PIN_CNF%5B3%5D") == "PIN_CNF[3]"
    assert st.esc("a:b#c>d!e~f%") == "a%3Ab%23c%3Ed%21e%7Ef%25" and st.unesc(st.esc("Ω µ é")) == "Ω µ é"
    assert st.esc("") == "%00" and st.unesc("%00") == "" and st.address_form("pad").match("pad:hull:TP3:" + st.esc(""))
    assert refused(lambda m, s, f: by(f, "part:hull:C12.1").update(a="part:hull:C12 1"), "address does not match its kind's form")


def test_redteam_14_the_store_version_covers_the_rules_the_code_and_the_contract_data(tmp_path):
    m, s, facts = fx.parts()
    assert st.store_version(m["readers"]) != st.store_version([dict(r, code=fx.version("other code")) if r["name"] == "rules" else r for r in m["readers"]])
    assert st.contract_digest() == st.digest(st.DATA.read_bytes() + b"".join((Path(st.__file__).parent / n).read_bytes() for n in ("store.py", "vocab.py")))
    fewer = rules.run(st.Store(m, s, facts), rules=(rules.bom_rule,))
    assert st.check(st.Store(m, s, facts, fewer)) == ["the findings are not what the listed rules give from this store"]
    assert refused(lambda m, s, f: m.update(readers=[]), "the rules are a listed reader")
    assert refused(lambda m, s, f: m.update(readers=[r for r in m["readers"] if r["name"] != "board"]), "plane board holds facts and no reader is listed for it")
    def other_rules(m, s, f):
        m["readers"][-1]["code"] = fx.version("rules of another release")
    assert refused(other_rules, "the rules reader listed is not the rules that ship with this contract")
    assert refused(lambda m, s, f: m["readers"][0].pop("code"), "a version and a hash of its code")


def test_redteam_15_a_repeated_id_or_key_is_refused():
    def twin(m, s, f):
        row = copy.deepcopy(m["hardware"][0])
        row["id"] = "hwc:hull-a-again"
        m["hardware"].append(row)
    assert refused(twin, "hardware key")
    def same_id(m, s, f):
        row = copy.deepcopy(m["hardware"][1])
        row["boards"][0]["reworks"] = []
        row["key"] = st.hardware_key(row["boards"], row["variant"])
        m["hardware"].append(row)
    assert refused(same_id, "hardware configuration hwc:hull-a-lampfix is used twice")
    def same_image(m, s, f):
        m["images"].append(copy.deepcopy(m["images"][1]))
    assert refused(same_image, "image img:loader is used twice")
    assert refused(lambda m, s, f: m["readers"].append(dict(m["readers"][0])), "reader binding.zephyr is used twice")


def test_redteam_16_an_image_is_paired_with_a_schematic_of_each_board_revision():
    def standard_only(m, s, f):
        m["images"][0]["pairing"]["documents"] = ["src:doc:iec-60529"]
    assert refused(standard_only, "img:app: no paired schematic of board hull revision A")
    def unpaired(m, s, f):
        for i in m["images"]:
            i["pairing"]["documents"] = [d for d in i["pairing"]["documents"] if d != "src:doc:lps22hb-datasheet"]
    assert refused(unpaired, "cites src:doc:lps22hb-datasheet, a document no image is paired with")
    assert refused(lambda m, s, f: s["src:doc:hull-bom-a"].pop("revision"), "a board document names its board and revision")
    assert "primary" not in json.loads((fx.STORES / NAME / "store.json").read_text())["hardware"][0]


def test_redteam_17_a_proposed_fact_a_rule_read_never_reaches_a_raised_finding():
    def weak(m, s, f):
        by(f, "part:hull:U4")["prov"] = "proposed"
        by(f, "net:hull:LAMP_EN")["prov"] = "proposed"
        by(f, "type:lps22hb")["prov"] = "proposed"
    rows = {x["rule"]: x for x in findings_after(weak) if x["config"] == fx.BASE}
    assert rows["bridge:bus-speed-vs-device-limit"]["reason"] == "rests on a proposed fact: part:hull:U4; if it holds, the two disagree"
    assert rows["bridge:temperature-floor"]["reason"] == "rests on a proposed fact: part:hull:U4, type:lps22hb; if it holds, the two disagree"
    assert rows["pin-label-vs-net"]["reason"] == "rests on a proposed fact: net:hull:LAMP_EN; if it holds, the two disagree"
    def weak_pad(m, s, f):
        by(f, "pad:hull:U1:56", fx.BASE)["prov"] = "proposed"
    assert [x["state"] for x in findings_after(weak_pad) if x["rule"] == "pin-label-vs-net" and x["config"] == fx.BASE] == ["not-run"]
    m, s, facts = fx.parts()
    kept = rules.run(st.Store(m, s, facts))
    by(facts, "part:hull:R7")["prov"] = "proposed"
    by(facts, "bom:hull:R7")["prov"] = "proposed"
    assert st.check(st.Store(m, s, facts, kept)) == ["the findings are not what the listed rules give from this store"]


def test_redteam_18_a_bridge_side_is_one_address_or_a_pattern_joined_to_the_other():
    def any_prop(m, s, f):
        bridge = by(f, "bridge:temperature-floor")
        bridge["v"]["a"] = {"kind": "prop", "field": "v.quantity"}
    assert refused(any_prop, "a bridge side is a pattern with no join to the other side")
    def unjoined_via(m, s, f):
        by(f, "bridge:bus-speed-vs-device-limit")["v"]["via"][1] = {"kind": "part", "where": {"v.fitted": True}, "bind": {"$type": "v.type"}}
    assert refused(unjoined_via, "a bridge side is a pattern with no join to the side before it")
    def spi(m, s, f):
        f.append(fx.use("app", "periph", f"periph:{G0}:TIM3", "speed", Q("8 MHz"), "build-output", [fx.key("src:out:app:zephyr/zephyr.elf", "x")]))
    rows = [x for x in findings_after(spi) if x["rule"] == "bridge:bus-speed-vs-device-limit" and x["config"] == fx.BASE]
    assert [x["subject"] for x in rows] == [["limit:lps22hb:scl-frequency", "use:app:periph:I2C1#speed"]]


def test_redteam_19_a_held_line_holds_a_value_of_its_frame_and_never_rests_on_a_gap():
    assert refused(lambda m, s, f: by(f, "use:app:pin:PB8#pull")["v"].update(value=None), "a held chip-use line has no value")
    assert refused(lambda m, s, f: by(f, "use:app:pin:PB8#pull")["v"].update(value="unknown"), "value 'unknown' is not one of none, up, down")
    assert refused(lambda m, s, f: by(f, "use:app:periph:I2C1#enabled")["v"].update(value="yes"), "value is not a boolean")
    assert refused(lambda m, s, f: by(f, "use:app:clock:SYSCLK#frequency")["v"].update(quantity=None, value=16000000), "the setting takes a quantity")
    def on_a_gap(m, s, f):
        f.append(fx.use("loader", "pin", f"pin:{G0}:PA5", "speed", "low", "init-code", [], premises=["use:loader:pin:PA5#pull"]))
    assert refused(on_a_gap, "a held fact rests on a gap: it is a gap")


def test_redteam_19_critic_2_an_absence_is_held_by_a_search_never_by_a_missing_pattern():
    store = st.Store.load(fx.STORES / NAME)
    ask = lambda p: probe.evaluate(store, p, None, fx.BASE)["result"]
    assert ask({"id": "x", "none": [{"kind": "use", "a": "use:loader:pin:PA5#pull"}]}) == "gap"
    assert ask({"id": "x", "all": [{"kind": "chip", "a": f"chip:{G0}"}], "none": [{"kind": "use", "a": "use:demo:*"}]}) == "gap"
    assert ask({"id": "x", "none": [{"kind": "use", "a": "use:loader:pin:PB3#function"}]}) == "held"
    assert ask({"id": "x", "none": [{"kind": "use", "a": "use:app:pin:PB3#function"}]}) == "missing"
    assert ask({"id": "x", "none": [{"kind": "call", "of": "img:app", "where": {"v.callee": "k_msleep"}}]}) == "held"
    assert ask({"id": "x", "none": [{"kind": "call", "of": "img:loader", "where": {"v.callee": "k_msleep"}}]}) == "gap"
    assert ask({"id": "x", "none": [{"kind": "pad", "a": "pad:mast:U1:*", "where": {"v.net": "net:mast:NOWHERE"}}]}) == "gap"
    assert ask({"id": "x", "all": [{"kind": "use", "a": "use:probe:periph:TIM3#enabled", "status": "absent"}]}) == "held"
    assert refused(lambda m, s, f: by(f, "use:loader:pin:PB3#function")["absent"].update(searched=[]), "an absence names no source it searched in full")
    def na_anywhere(m, s, f):
        by(f, "part:hull:D2").update(status="na", na={"reason": "none"})
    assert refused(na_anywhere, "only a chip-use slot can be not applicable")


def test_redteam_20_critic_3_every_wired_pin_and_gated_peripheral_of_a_built_image_is_a_slot():
    def silent(m, s, f):
        f[:] = [x for x in f if not x["a"].startswith("use:loader:")]
    errors = errors_after(silent)
    assert f"img:loader pin pin:{G0}:PB3: the frame's function is neither a line, a gap, an absence nor not applicable" in errors
    assert f"img:loader periph periph:{G0}:TIM3: the frame's enabled is neither a line, a gap, an absence nor not applicable" in errors
    store = st.Store.load(fx.STORES / NAME)
    assert st.universe(store, store.image("img:loader")) == {"pin": [f"pin:{G0}:PB3", f"pin:{G0}:PB4", f"pin:{G0}:PB8"], "periph": [f"periph:{G0}:TIM3"]}
    assert st.universe(store, store.image("img:app"))["periph"] == [f"periph:{G0}:I2C1", f"periph:{G0}:TIM3"]
    assert st.universe(store, store.image("img:radio")) == {"pin": ["pin:nrf52832:P0.14", "pin:nrf52832:P0.17"], "periph": []}
    assert st.universe(store, store.image("img:demo")) == {"pin": [], "periph": []}


def test_redteam_21_one_finding_a_rule_a_configuration_an_image_and_a_compared_field():
    def mpn_agrees(m, s, f):
        by(f, "part:hull:R7")["v"]["mpn"] = "RC0402FR-07330RL"
        by(f, "bom:hull:R7")["v"]["mpn"] = "RC0402FR-07330RL"
    rows = [(x["config"], x["field"], x["state"]) for x in findings_after(mpn_agrees) if x["subject"] == ["part:hull:R7"]]
    assert rows == [(fx.LAMPFIX, "value", "raised"), (fx.BASE, "value", "raised")]
    def both_differ(m, s, f):
        by(f, "part:hull:R7")["v"]["mpn"] = "RC0402FR-07330RL"
        by(f, "bom:hull:R7")["v"]["mpn"] = "RC0402FR-07470RL"
    rows = [x["field"] for x in findings_after(both_differ) if x["subject"] == ["part:hull:R7"] and x["config"] == fx.BASE]
    assert rows == ["mpn", "value"]
    def two_images(m, s, f):
        kept, added = lamp_lines("probe", "PB3", 220, "LAMP_EN")
        f[:] = [x for x in f if x["plane"] != "binding"] + kept + added
    rows = [x["image"] for x in findings_after(two_images) if x["rule"] == "pin-label-vs-net" and x["config"] == fx.BASE and x["state"] == "raised"]
    assert rows == ["img:app", "img:probe"]
    assert st.finding_key("r", "hwc:x", ["b", "a", "a"]) == "r|hwc:x|a,b"


def test_redteam_22_fixed_needs_a_confirmed_rework_under_the_passing_side():
    def unconfirmed(m, s, f):
        by(f, "rw:hull:lamp-swap")["v"]["confirmed"] = False
    rows = [(x["config"], x["state"]) for x in findings_after(unconfirmed) if x["rule"] == "pin-label-vs-net"]
    assert rows == [(fx.BASE, "raised")]
    store = st.Store.load(fx.STORES / NAME)
    fixed = [x for x in store.findings if x["state"] == "fixed"]
    assert [(x["rule"], x["fixed_by"]) for x in fixed] == [("pin-label-vs-net", ["rw:hull:lamp-swap"])]
    assert all(x["state"] != "fixed" for x in store.findings if rules.family(x["rule"]) == "bom-vs-schematic")


def test_redteam_23_a_pin_label_is_judged_on_the_part_the_image_runs_on():
    def other_board(m, s, f):
        kept, added = lamp_lines("probe", "PB4", 230, "beacon_led")
        f[:] = [x for x in f if x["plane"] != "binding"] + kept + added
    assert [x for x in findings_after(other_board) if x["rule"] == "pin-label-vs-net" and x.get("image") == "img:probe"] == []
    def second_mcu(m, s, f):
        f.append(fx.fact("part:mast:U9", {"ref": "U9", "mpn": "STM32G071RBT6", "fitted": True, "chip": f"chip:{G0}"}, [fx.page("mast-schematic-a", 3)]))
        f.append(fx.fact("net:mast:LAMP_EN", {"name": "LAMP_EN", "named": True, "role": "signal"}, [fx.page("mast-schematic-a", 3)]))
        f.append(fx.fact("pad:mast:U9:55", {"part": "part:mast:U9", "number": "55", "name": "PB3", "net": "net:mast:LAMP_EN",
                                            "chip_pin": f"pin:{G0}:PB3"}, [fx.page("mast-schematic-a", 3)]))
    rows = [(x["state"], x["sides"][1]["value"]) for x in findings_after(second_mcu) if x["rule"] == "pin-label-vs-net" and x["config"] == fx.BASE]
    assert rows == [("raised", [f"pin:{G0}:PB4"])]
    def wrong_part(m, s, f):
        m["images"][0]["part"] = "part:hull:U4"
    assert refused(wrong_part, "img:app: part part:hull:U4 is not a board part carrying its chip")


def test_redteam_24_critic_7_9_a_case_is_credited_only_to_the_finding_its_probe_names():
    stores = {NAME: st.Store.load(fx.STORES / NAME)}
    route = lambda i: [{"item": i, "kind": "case", "state": fx.HEAD, "store": NAME, "image": None},
                       {"item": "q", "kind": "question", "state": fx.HEAD, "store": NAME, "image": None}]
    sides = [{"all": [{"kind": "part", "a": "part:hull:R7"}]}, {"all": [{"kind": "bom", "a": "bom:hull:R7"}]}]
    task = [{"id": "x-1", "pair": "schematic-schematic", "finding": "R7 dissipates more than the BOM part is rated for"}]
    other = sc.cases(stores, route("x-1"), task, [{"id": "x-1", "rule": "bom-vs-schematic", "field": "rating", "sides": sides}])
    assert other["rows"][0]["result"] == "comparable"
    wrong = sc.cases(stores, route("x-1"), task, [{"id": "x-1", "rule": "bridge", "sides": sides}])
    assert wrong["rows"][0]["result"] == "comparable"
    limit = {"all": [{"kind": "limit", "where": {"v.param": {"re": "(?i)scl"}}}]}
    twice = sc.cases(stores, route("x-1"), task, [{"id": "x-1", "sides": [limit, limit]}])
    assert twice["rows"][0]["result"] == "comparable"
    unscored = sc.cases(stores, route("x-1"), [dict(task[0], scored=False)], [{"id": "x-1", "sides": sides}])
    assert (unscored["cases"], unscored["unscored"], sum(unscored["counts"].values())) == (0, 1, 0)
    reason = {"reason": "behaviour", "text": "an order of events at run time"}
    qs = [{"id": "q", "needs": [{"fact": "a", "plane": "code"}, {"fact": "b", "plane": "code"}]}]
    n = sc.needs(stores, route("x-1"), qs, [{"id": "q#0", "outside": reason}, {"id": "q#1", "outside": reason}])
    assert (n["answerable"], n["outside_questions"], n["no_inside"], n["inside"], n["held_share"]) == (0, 1, 1, 0, None)
    assert n["outside_reasons"] == {"behaviour": 2}
    bad = sc.needs(stores, route("x-1"), qs, [{"id": "q#0", "outside": {"reason": "too hard", "text": "x"}}, {"id": "q#1", "outside": "behaviour"}])
    assert bad["counts"]["no-probe"] == 2 and len(bad["probe_errors"]) == 2


def test_redteam_25_critic_11_an_edit_case_carries_no_address_and_the_reader_answers_the_versions():
    stores = {NAME: st.Store.load(fx.STORES / NAME)}
    load = lambda name: st.Store.load(fx.INPUTS / name)
    schema = json.loads((REPO / "schemas" / "factstore" / "edit.schema.json").read_text())
    assert set(schema["properties"]) == {"id", "store", "paths", "versions", "new", "unseen", "updated", "rebuilt"}
    told = sc.staleness(stores, [fx.EDIT], load)["rows"][0]
    coarse = sc.staleness(stores, [dict(fx.EDIT, versions={fx.DTS: fx.EDIT["versions"][fx.DTS]})], load)["rows"][0]
    assert (told["stale_named"], told["changed"], coarse["stale_named"], coarse["changed"]) == (11, 11, 11, 11)
    assert told["kept_fresh"] > coarse["kept_fresh"] and coarse["marked_stale"] > told["marked_stale"] == 41
    blind = sc.staleness(stores, [dict(fx.EDIT, versions={})], load)["rows"][0]
    assert blind["stale_named"] == 0 and len(blind["missed"]) == 11
    assert reader.ENTRY_POINTS == ("build", "versions", "update") and all(hasattr(reader.Reader, n) for n in reader.ENTRY_POINTS)


def test_redteam_28_a_malformed_store_is_refused_with_a_message():
    for change in (lambda m, s, f: f.append({"kind": "chip", "plane": "silicon", "status": "held"}),
                   lambda m, s, f: by(f, "use:app:pin:PB8#pull").update(a="use:app"),
                   lambda m, s, f: m["hardware"][1].pop("boards"),
                   lambda m, s, f: by(f, "bridge:temperature-floor")["v"].update(a="limit")):
        m, s, facts = fx.parts()
        change(m, {x["id"]: x for x in s}, facts)
        errors = st.check(st.Store(m, s, facts))
        assert errors and all(isinstance(e, str) for e in errors)


def test_redteam_29_both_micro_signs_and_utf8_whatever_the_locale(tmp_path, monkeypatch):
    assert st.quantity("100 μF") == st.quantity("100 µF") == st.quantity("100 uF") == {"n": "0.0001", "u": "F"}
    assert st.quantity("512 kB") == {"n": "512000", "u": "B"}
    monkeypatch.setattr("locale.getpreferredencoding", lambda *a: "ascii")
    monkeypatch.setattr("io.text_encoding", lambda *a, **k: "ascii")
    m, s, facts = fx.parts()
    by(facts, "note:hull:lamp-current")["v"]["text"] = "Lamp current 4 mA, R7 = 330 Ω, 100 µF"
    store = fx.written(tmp_path / "s", m, s, facts)
    assert st.check(store) == [] and "330 Ω".encode("utf-8") in (tmp_path / "s" / "facts" / "board.jsonl").read_bytes()
    assert b"\r" not in (tmp_path / "s" / "store.json").read_bytes()


def test_redteam_30_the_pair_is_derived_from_the_two_sides():
    store = st.Store.load(fx.STORES / NAME)
    floor = next(f for f in store.findings if f["rule"] == "bridge:temperature-floor" and f["config"] == fx.BASE)
    assert [s["side"] for s in floor["sides"]] == ["reference", "design"] and floor["pair"] == "design-reference"
    assert "pair" not in store.get("bridge:temperature-floor")["v"]
    assert rules.pair_of([{"side": "firmware"}, {"side": "schematic"}]) == "schematic-firmware"


def test_critic_2_a_designator_on_one_side_only_is_a_finding_with_an_absence_and_its_search():
    store = st.Store.load(fx.STORES / NAME)
    rows = {f["subject"][0]: f for f in store.findings if f.get("field") == "present" and f["config"] == fx.BASE}
    assert set(rows) == {"bom:hull:U9", "part:hull:C12.1"}
    absent = rows["bom:hull:U9"]["sides"][1]
    assert absent == {"side": "schematic", "fact": None, "value": None, "cites": [],
                      "absent": {"kind": "part", "of": "board:hull", "searched": ["src:doc:hull-schematic-a"]}}
    schema = json.loads((REPO / "schemas" / "factstore" / "finding.schema.json").read_text())
    assert list(jsonschema.Draft202012Validator(schema).iter_errors(rows["bom:hull:U9"])) == []
    def uncovered(m, s, f):
        m["coverage"] = [c for c in m["coverage"] if c["kind"] != "part"]
    after = [x for x in findings_after(uncovered) if x.get("field") == "present" and x["state"] == "not-run" and x["config"] == fx.BASE]
    assert [(x["subject"], x["reason"]) for x in after] == [(["board:hull"], "nothing says every part of the board was read")]
    assert not any(a.startswith("part:mast:") for x in store.findings for a in x["subject"])


def test_critic_2_a_bridge_may_ask_that_something_exists():
    store = st.Store.load(fx.STORES / NAME)
    rows = [f for f in store.findings if f["rule"] == "bridge:sense-line-is-configured"]
    assert [(f["config"], f["state"], f["pair"]) for f in rows] == [(fx.LAMPFIX, "raised", "schematic-firmware")]
    side = rows[0]["sides"][1]
    assert side["fact"] == "use:app:pin:PB4#function" and side["absent"]["kind"] == "use" and side["absent"]["searched"]
    def unsearched(m, s, f):
        f[:] = [x for x in f if not (x["kind"] == "use" and x["status"] == "absent" and x["a"].endswith(":PB4#function"))]
        for image in ("app", "loader", "probe"):
            f.append(fx.gap(*fx.slot(image, "pin", f"pin:{G0}:PB4", "function", "init-code"), "not read", []))
    after = [x for x in findings_after(unsearched) if x["rule"] == "bridge:sense-line-is-configured" and x["config"] == fx.LAMPFIX]
    assert [(x["state"], x["reason"]) for x in after] == [("not-run", "nothing says the search for side b was complete")]


def test_critic_3_a_line_is_read_only_when_it_cites_a_build_output():
    def source_only(m, s, f):
        by(f, "use:probe:pin:PA5#direction")["cites"] = [fx.line(MAIN_C, 212)]
    assert refused(source_only, "a read chip-use line cites a build output")
    store = st.Store.load(fx.STORES / NAME)
    lamp = {f["v"]["setting"]: f for f in store.select(kind="use", image="img:app") if f["v"]["subject"] == f"pin:{G0}:PB3"}
    assert {k: (v["v"]["basis"], v["v"]["how"]) for k, v in lamp.items()} == {
        "function": ("read", "devicetree-property"), "active-level": ("read", "devicetree-property"), "direction": ("read", "init-code"),
        "initial-level": ("read", "init-code"), "drive": ("inferred", "init-code"), "pull": ("inferred", "init-code")}
    assert store.get("use:app:irq:TIM3#enabled")["cites"][0]["key"] == "beacon_start"
    assert store.get(f"use:app:irq:TIM3#handler")["cites"][0]["key"] == "_irq_vector_table[16]"


def test_critic_3_a_slot_the_chip_does_not_have_is_not_applicable_by_a_silicon_fact():
    store = st.Store.load(fx.STORES / NAME)
    clock = store.get("use:radio:periph:UARTE0#clock")
    assert clock["status"] == "na" and clock["premises"] == ["trait:nrf52832:no-peripheral-clock-gate"] and "prov" not in clock
    assert refused(lambda m, s, f: by(f, "use:radio:periph:UARTE0#clock").update(premises=["part:mast:U1"]), "not applicable only by a held silicon fact")
    radio = next(r for r in sc.chip_use({NAME: store})["rows"] if r["image"] == "img:radio")
    assert (radio["na"], radio["gap"]) == (1, 0)


def test_critic_3_one_confirmed_idiom_confirms_every_line_that_follows_from_it():
    store = st.Store.load(fx.STORES / NAME)
    idiom = store.get("idiom:loader:pin_setup")
    assert idiom["prov"] == "engineer-confirmed" and [a["means"] for a in idiom["v"]["args"]] == ["port", "pin", "pin.direction", "pin.pull"]
    lines = [f for f in store.select(kind="use", image="img:loader", held=True) if f["v"]["how"] == "idiom"]
    assert {f["a"]: f["prov"] for f in lines} == {"use:loader:pin:PA5#function": "engineer-confirmed", "use:loader:pin:PA5#direction": "engineer-confirmed",
                                                  "use:loader:pin:PB8#function": "proposed"}
    def unconfirmed(m, s, f):
        idiom = by(f, "idiom:loader:pin_setup")
        idiom["prov"] = "proposed"
        del idiom["basis"]
    assert refused(unconfirmed, "a line from an idiom is engineer-confirmed exactly when its idiom is")
    def confirmed(m, s, f):
        by(f, "idiom:loader:PIN_ALT").update(prov="engineer-confirmed", basis=fx.ENGINEER)
        by(f, "use:loader:pin:PB8#function").update(prov="engineer-confirmed", basis=fx.ENGINEER)
    assert errors_after(confirmed) == []
    assert refused(lambda m, s, f: by(f, "use:loader:pin:PA5#function").update(premises=[]), "names that one idiom as a premise")
    counts = next(r for r in sc.chip_use({NAME: store})["rows"] if r["image"] == "img:loader")
    assert (counts["confirmed"], counts["inferred"]) == (2, 2)


def test_critic_5_a_register_write_through_an_instance_pointer_is_a_record():
    store = st.Store.load(fx.STORES / NAME)
    hal = store.get("regop:probe:HAL_I2C_Init>I2C.OAR1")["v"]
    assert (hal["on"], hal["type"], hal["via"]) == ("OAR1", "I2C", "hi2c->Instance") and "reg" not in hal and "periph" not in hal
    direct = store.get("regop:app:beacon_start>TIM3.PSC")["v"]
    assert direct["reg"] == f"reg:{G0}:TIM3:PSC" and direct["periph"] == f"periph:{G0}:TIM3"
    found = probe.evaluate(store, {"id": "x", "all": [{"kind": "regop", "where": {"v.type": "I2C", "v.on": "OAR1", "v.op": "write"}}]})
    assert found["result"] == "held"


def test_critic_6_an_output_a_reader_made_names_its_tool_among_its_inputs():
    store = st.Store.load(fx.STORES / NAME)
    made = store.sources["src:out:radio:pins.i"]
    assert made["made_by"] == "reader" and fx.GCC in store.sources[made["from"]]["members"] and "src:fw:radio/Makefile" in store.sources[made["from"]]["members"]
    assert store.sources[fx.GCC]["kind"] == "tool" and store.sources[fx.GCC]["label"] == "arm-none-eabi-gcc 12.2.1"
    def no_tool(m, s, f):
        s["src:set:radio:all"]["members"].remove(fx.GCC)
        s["src:set:radio:all"]["version"] = st.set_version(s, s["src:set:radio:all"])
        for row in s.values():
            if row.get("from") == "src:set:radio:all":
                row["version"] = st.output_version(row["role"], row["path"], s["src:set:radio:all"]["version"])
    assert refused(no_tool, "an output a reader made names the tool that made it among its inputs")
    marks = st.marks(store, {fx.GCC: fx.version("arm-none-eabi-gcc 13.3.1")})
    assert marks["use:radio:pin:P0.14#direction|*"] == {"mark": "stale", "files": ["arm-none-eabi-gcc"]}
    def other_keys(m, s, f):
        m["images"][3]["identity"]["board"] = "x"
        m["images"][3]["ic"] = st.image_config_id(m["images"][3]["identity"])
    assert refused(other_keys, "img:radio: the identity is not the nrf5 binding's keys")


def test_critic_8_a_probe_joins_its_patterns_by_variables_and_never_names_a_minted_id():
    store = st.Store.load(fx.STORES / NAME)
    through = {"id": "x", "all": [{"kind": "pad", "a": "pad:hull:R7:2", "bind": {"$net": "v.net"}},
                                  {"kind": "pad", "a": "pad:hull:D2:*", "where": {"v.net": {"var": "$net"}, "v.name": "A"}},
                                  {"kind": "part", "a": "part:hull:R7", "where": {"v.value": {"q": "330 Ohm"}}}]}
    assert probe.lint(through) == [] and probe.evaluate(store, through, None, fx.BASE)["result"] == "held"
    apart = copy.deepcopy(through)
    apart["all"][0]["a"] = "pad:hull:R7:1"
    assert probe.evaluate(store, apart, None, fx.BASE)["result"] == "missing"
    assert probe.lint({"id": "x", "all": [{"kind": "limit", "a": "limit:lps22hb:scl-frequency"}]}) == [
        "a limit id is minted by its reader: match its fields, not its address"]
    assert probe.lint({"id": "x", "all": [{"kind": "pad", "where": {"v.net": {"var": "$net"}}}]}) == ["variable $net is used before a pattern binds it"]
    assert probe.lint({"id": "x", "all": [{"a": "pad:hull:R7:1"}]}) == ["a pattern names a kind of the contract"]
    assert probe.lint({"id": "x", "all": [{"kind": "pad", "bind": {"net": "v.net"}}]}) == ["net is not a variable name"]
    minted = sorted(k for k, v in st.contract()["kinds"].items() if v.get("minted"))
    assert set(minted) >= {"bridge", "limit", "quirk", "req", "says", "std", "timing", "tpin", "treg", "type"}
    for p in fx.NEED_PROBES + fx.CASE_PROBES:
        assert probe.lint(p) == [], p["id"]


def test_critic_12_redteam_31_cost_names_who_measured_and_what_was_imported():
    store = st.Store.load(fx.STORES / NAME)
    assert store.cost["by"] and store.cost["build"]["board"] == {"how": "imported"}
    imported = {r["name"]: r["imported"] for r in store.manifest["readers"] if "imported" in r}
    assert set(imported) == {"board", "silicon", "knowledge"} and imported["board"]["tool"] == "embarch-atlas 0.1.0"
    assert st.HEX.match(imported["board"]["version"]) and imported["board"]["from"] == "embarch/atlas/board"
    def half(m, s, f):
        m["readers"][4]["imported"].pop("version")
    assert refused(half, "an import says from where, at what version and by which tool")
    assert store.get("limit:lps22hb:scl-frequency")["prov"] == "llm-verified"


def test_critic_15_the_kinds_no_tune_need_uses_are_marked_and_kept():
    c = st.contract()
    unused = sorted(k for k, v in c["kinds"].items() if v.get("step3") is False)
    assert unused == ["feat", "grp", "ifc", "mode", "strap", "tpass"]
    assert "emulated-init" not in c["how"]["inferred_only"] and len(c["kinds"]) == 52
