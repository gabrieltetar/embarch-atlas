from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture
import factstore_translation as tl
import factstore_zephyr_fixture as zf
from embarch_atlas.factstore import readers, reader
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.readers import zephyr as zr

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas" / "factstore"
CHIP = "stm32l432"
I2C = "/soc/i2c@40005400"
GAUGE = f"{I2C}/gauge@36"


@pytest.fixture()
def made(tmp_path):
    t = zf.make(tmp_path)
    return t, readers.build(t["roots"], t["request"], tmp_path / "store")


def fact(store: st.Store, address: str) -> dict:
    found = store.get(address)
    assert found is not None, address
    return found


def stale(store: st.Store, roots: dict) -> set[str]:
    seen = readers.versions(store, roots)
    return {k.partition("|")[0] for k, m in reader.stale_marks(store, seen).items() if m["mark"] != "fresh"}


def test_a_zephyr_image_meets_the_contract_and_its_schemas(made):
    _, store = made
    assert st.check(store) == []
    validators = {n: jsonschema.Draft202012Validator(json.loads((SCHEMAS / f"{n}.schema.json").read_text())) for n in ("fact", "source", "store")}
    errors = [e.message for f in store.facts for e in validators["fact"].iter_errors(f)]
    errors += [e.message for s in store.sources.values() for e in validators["source"].iter_errors(s)]
    errors += [e.message for e in validators["store"].iter_errors(store.manifest)]
    assert errors == []
    image = store.image("img:kelp")
    assert image["built"] is True and image["chip"] == f"chip:{CHIP}" and image["part"] == "part:top:U1"
    identity = image["identity"]
    assert identity["board"] == "kelpboard" and identity["revision"] == "B" and identity["platform"] == {"name": "zephyr", "version": "4.9.9", "root": "zephyr"}
    assert identity["recipe"]["steps"] == ["west build -b kelpboard -s apps/kelp -- -DEXTRA_ZEPHYR_MODULES=fw:"]
    assert identity["conf"] == ["fw:apps/kelp/prj.conf"] and identity["toolchain"]["compiler"].startswith("GCC: (Invented SDK 0.1) 13.2.0")
    assert {r["name"] for r in store.manifest["readers"]} >= {"binding.zephyr", "rules"}


def test_nodes_and_properties_follow_the_contract_shapes(made):
    _, store = made
    node = fact(store, f"node:kelp:{I2C}")
    assert node["v"] == {"path": I2C, "labels": ["i2c1"], "compatible": ["st,stm32-i2c-v2"], "status": "okay", "parent": "node:kelp:/soc"}
    freq = fact(store, f"prop:kelp:{I2C}#clock-frequency")
    assert freq["v"]["value"] == 400000 and freq["v"]["quantity"] == st.quantity("400 kHz")
    assert freq["deps"] == [f"src:slice:kelp:{I2C}#clock-frequency"]
    assert not any("line" in c for c in freq["cites"] + fact(store, f"node:kelp:{I2C}")["cites"])
    lamp = fact(store, "prop:kelp:/leds/lamp#gpios")
    assert lamp["v"]["value"] == [["node:kelp:/soc/pin-controller@48000000/gpio@48000000", 0, 1]]
    assert lamp["v"]["refs"] == [f"pin:{CHIP}:PA0"]
    pinctrl = fact(store, f"prop:kelp:{I2C}#pinctrl-0")
    assert pinctrl["v"]["refs"] == ["node:kelp:/soc/pin-controller@48000000/i2c1_sda_pb3"]
    assert fact(store, f"prop:kelp:{GAUGE}#full-scale-microamp")["v"]["quantity"] == st.quantity("250 mA")
    assert fact(store, "prop:kelp:/soc/pin-controller@48000000/i2c1_sda_pb3#bias-pull-up")["v"]["value"] is True
    assert store.get("prop:kelp:/soc/interrupt-controller@e000e100#phandle") is None


def test_symbols_take_their_value_from_the_resolved_configuration(made):
    _, store = made
    sample = fact(store, "sym:kelp:CONFIG_KELP_SAMPLE_MS")
    assert sample["v"] == {"name": "CONFIG_KELP_SAMPLE_MS", "value": 500, "origin": "kconfig", "default": False, "quantity": st.quantity("0.5 s")}
    assert sample["cites"] == [{"key": "CONFIG_KELP_SAMPLE_MS", "src": "src:slice:kelp:CONFIG_KELP_SAMPLE_MS"},
                               {"key": "CONFIG_KELP_SAMPLE_MS", "src": "src:out:kelp:zephyr/.config"}]
    assert fact(store, "sym:kelp:CONFIG_KELP_DEBUG")["v"]["value"] is False
    assert fact(store, "sym:kelp:CONFIG_KELP_NAME")["v"]["value"] == "kelp"
    assert fact(store, "sym:kelp:CONFIG_NUM_IRQS")["v"]["default"] is True
    assert store.covered("sym", "img:kelp")


def test_devices_name_their_bus_address_and_interrupt_pin(made):
    _, store = made
    gauge = fact(store, f"dev:kelp:{GAUGE}")
    assert gauge["v"] == {"name": "gauge@36", "driver": "acme,brine-gauge", "bus": f"periph:{CHIP}:I2C1", "address": "0x36",
                          "interrupts": [f"pin:{CHIP}:PC14"]}
    assert {"key": f"__device_dts_ord_* of {GAUGE}", "src": "src:out:kelp:zephyr/zephyr.elf"} in gauge["cites"]
    assert "src:set:kelp:config" in gauge["deps"]


def test_chip_use_lines_are_read_from_the_devicetree_and_inferred_only_where_it_is_silent(made):
    _, store = made
    use = lambda s: fact(store, f"use:kelp:{s}")
    assert use("pin:PB3#function")["v"]["value"] == "alternate" and use("pin:PB3#signal")["v"]["value"] == "I2C1_SDA"
    assert use("pin:PB3#pull")["v"]["value"] == "up" and use("pin:PB3#drive")["v"]["value"] == "open-drain"
    direction = use("pin:PB3#direction")
    assert direction["v"]["basis"] == "inferred" and direction["prov"] == "proposed" and direction["v"]["value"] == "bidirectional"
    lamp = use("pin:PA0#active-level")
    assert lamp["v"]["value"] == "low" and lamp["prov"] == "deterministic" and lamp["v"]["label"] == "lamp"
    driven = use("pin:PA0#direction")       # the LED driver makes its pin an output, whatever the board
    assert (driven["v"]["value"], driven["v"]["basis"], driven["prov"]) == ("out", "read", "deterministic")
    assert {"key": "__device_dts_ord_* of /leds", "src": "src:out:kelp:zephyr/zephyr.elf"} in driven["cites"]
    assert use("pin:PA0#drive")["prov"] == "deterministic" and use("pin:PC14#direction")["prov"] == "proposed"
    assert use("pin:PC14#pull")["v"]["value"] == "up" and use("pin:PC14#direction")["v"]["value"] == "in"
    assert use("pin:VDD#function")["status"] == "na"
    assert use("periph:I2C1#enabled")["v"]["value"] is True
    assert use("periph:I2C1#speed")["v"]["quantity"] == st.quantity("400 kHz")
    assert use("periph:I2C1#clock")["status"] == "gap"
    assert use("irq:I2C1_EV#priority")["v"]["value"] == 0
    handler = use("irq:I2C1_EV#handler")
    assert handler["v"]["value"] == "i2c_isr" and handler["cites"] == [{"key": "_sw_isr_table[31]", "src": "src:out:kelp:zephyr/zephyr.elf"}]


def test_the_code_plane_holds_units_symbols_links_constants_calls_guards_and_remarks(made):
    _, store = made
    assert fact(store, "unit:kelp:apps/kelp/src/main.c")["v"] == {"path": "apps/kelp/src/main.c", "linked": True}
    assert fact(store, "unit:kelp:zephyr/kernel/init.c")["v"]["linked"] is True
    main = fact(store, "symb:kelp:gauge_read")
    assert main["v"]["addr"] == "0x08000120" and main["v"]["unit"] == "unit:kelp:apps/kelp/src/main.c" and main["v"]["section"] == ".text"
    dropped = fact(store, "symb:kelp:unused_helper")
    assert dropped["v"]["linked"] is False and "addr" not in dropped["v"]
    assert fact(store, "link:kelp:FLASH")["v"] == {"name": "FLASH", "what": "region", "state": "defined", "addr": "0x08000000", "size": 262144}
    ticks = fact(store, "const:kelp:KELP_TICKS")
    assert ticks["v"] == {"name": "KELP_TICKS", "value": 1000, "from": "macro", "expr": "(KELP_PERIOD_MS * 4)"}
    assert fact(store, "const:kelp:KELP_PERIOD_MS")["v"]["quantity"] == st.quantity("250 ms")
    assert fact(store, "const:kelp:KELP_AUTO")["v"]["value"] == 6
    assert fact(store, "const:kelp:kelp_limits")["v"]["value"] == [1, 2, 3]
    guard = fact(store, "guard:kelp:gauge_read>return")
    assert guard["v"] == {"in": "symb:kelp:gauge_read", "cond": "out == NULL", "then": "return", "value": "-EINVAL", "seq": 0}
    call = fact(store, "call:kelp:gauge_read>k_msleep")
    assert call["v"]["args"] == ["KELP_PERIOD_MS"] and call["v"]["seq"] == 2
    assign = fact(store, "assign:kelp:gauge_read>%2Aout")
    assert assign["v"]["value"] == 1000 and assign["v"]["expr"] == "KELP_TICKS"
    assert fact(store, "assign:kelp:main>v")["v"]["value"] == 0
    remark = next(f for f in store.select(kind="remark") if f["v"]["text"] == "read the gauge every 250 ms")
    assert remark["v"]["quantities"] == [st.quantity("250 ms")]
    binding = next(f for f in store.select(kind="remark") if f["v"].get("on") == "full-scale-microamp")
    assert binding["a"].startswith("remark:kelp:dts/bindings/acme,brine-gauge.yaml#full-scale-microamp~")


def test_a_second_build_in_another_folder_gives_the_same_content(made, tmp_path):
    t, store = made
    other = zf.build(tmp_path / "build-b", each="kelp-fw-second")
    again = readers.build({**t["roots"], "build": other}, t["request"], tmp_path / "again")
    assert again.manifest["content"] == store.manifest["content"]
    limits = fact(store, "symb:kelp:kelp_limits")
    assert "addr" not in limits["v"] and limits["v"]["size"] == 12 and "size" not in fact(store, "link:kelp:.rodata")["v"]
    assert fact(store, "symb:kelp:__device_dts_ord_3")["v"]["addr"] == "0x08001000"
    for name in st.contract()["fact_files"] + st.contract()["content_files"]:
        assert (tmp_path / "again" / name).read_bytes() == (tmp_path / "store" / name).read_bytes()
    assert st.check(again) == []


def test_an_unchanged_tree_moves_nothing(made):
    t, store = made
    seen = readers.versions(store, t["roots"])
    assert seen["unseen"] == [] and not readers.moved(store, seen)


def test_a_devicetree_edit_stales_that_property_and_what_rests_on_it_only(made, tmp_path):
    t, store = made
    fw = tmp_path / "edited"
    shutil.copytree(t["fw"], fw, ignore=shutil.ignore_patterns(".git"))
    board = fw / zf.BOARD_DIR / "kelpboard.dts"
    board.write_text(board.read_text().replace("<400000>", "<100000>"))
    marked = stale(store, {**t["roots"], "fw": fw})
    assert f"prop:kelp:{I2C}#clock-frequency" in marked and "use:kelp:periph:I2C1#speed" in marked
    assert f"prop:kelp:{I2C}#pinctrl-0" not in marked and f"prop:kelp:{GAUGE}#reg" not in marked
    assert "sym:kelp:CONFIG_KELP_SAMPLE_MS" not in marked and "const:kelp:KELP_TICKS" not in marked
    assert "use:kelp:pin:PB3#pull" not in marked


def test_a_macro_used_in_the_devicetree_stales_the_properties_that_use_it(made, tmp_path):
    t, store = made
    fw = tmp_path / "edited"
    shutil.copytree(t["fw"], fw, ignore=shutil.ignore_patterns(".git"))
    header = fw / "include" / "dt-bindings" / "kelp-gpio.h"
    header.write_text(header.read_text().replace(" 1", " 4"))
    marked = stale(store, {**t["roots"], "fw": fw})
    assert "prop:kelp:/leds/lamp#gpios" in marked and "use:kelp:pin:PA0#active-level" in marked
    assert f"prop:kelp:{I2C}#clock-frequency" not in marked


def test_a_configuration_edit_stales_that_symbol_and_those_that_depend_on_it(made, tmp_path):
    t, store = made
    fw = tmp_path / "edited"
    shutil.copytree(t["fw"], fw, ignore=shutil.ignore_patterns(".git"))
    conf = fw / zf.APP / "prj.conf"
    conf.write_text(conf.read_text().replace("=500", "=750"))
    marked = stale(store, {**t["roots"], "fw": fw})
    assert "sym:kelp:CONFIG_KELP_SAMPLE_MS" in marked
    assert "sym:kelp:CONFIG_KELP_NAME" not in marked and "sym:kelp:CONFIG_GPIO" not in marked
    conf.write_text(conf.read_text().replace("CONFIG_I2C=y", "CONFIG_I2C=n"))
    marked = stale(store, {**t["roots"], "fw": fw})
    assert {"sym:kelp:CONFIG_I2C", "sym:kelp:CONFIG_KELP_SAMPLE_MS"} <= marked
    kconfig = fw / "Kconfig"
    conf.write_text(zf.PRJ_CONF)
    kconfig.write_text(kconfig.read_text().replace("select GPIO", "select I2C"))
    marked = stale(store, {**t["roots"], "fw": fw})
    assert {"sym:kelp:CONFIG_GPIO", "sym:kelp:CONFIG_I2C"} <= marked and "sym:kelp:CONFIG_KELP_NAME" not in marked


def test_a_macro_edit_stales_the_constant_and_the_code_of_its_file_but_not_other_constants(made, tmp_path):
    t, store = made
    fw = tmp_path / "edited"
    shutil.copytree(t["fw"], fw, ignore=shutil.ignore_patterns(".git"))
    src = fw / zf.APP / "src" / "main.c"
    src.write_text(src.read_text().replace("#define KELP_PERIOD_MS 250", "#define KELP_PERIOD_MS 300"))
    marked = stale(store, {**t["roots"], "fw": fw})
    assert {"const:kelp:KELP_PERIOD_MS", "const:kelp:KELP_TICKS", "call:kelp:gauge_read>k_msleep"} <= marked
    assert "const:kelp:KELP_GAIN" not in marked and "const:kelp:KELP_AUTO" not in marked
    assert "sym:kelp:CONFIG_KELP_SAMPLE_MS" not in marked and f"prop:kelp:{I2C}#clock-frequency" not in marked


def test_update_reads_the_new_build_and_equals_a_fresh_build(made, tmp_path):
    t, store = made
    newer = zf.build(tmp_path / "build-new", sample_ms=750)
    conf = t["fw"] / zf.APP / "prj.conf"
    conf.write_text(conf.read_text().replace("=500", "=750"))
    roots = {**t["roots"], "build": newer}
    marked = stale(store, roots)
    updated = readers.update(store, roots, tmp_path / "updated")
    fresh = readers.build(roots, t["request"], tmp_path / "fresh")
    assert st.check(updated) == [] and updated.manifest["content"] == fresh.manifest["content"]
    assert fact(updated, "sym:kelp:CONFIG_KELP_SAMPLE_MS")["v"]["value"] == 750
    before = {st.fact_key(f): st.canon(f) for f in store.facts if f["plane"] in ("binding", "code") and f["kind"] in ("sym", "prop", "const")}
    after = {st.fact_key(f): st.canon(f) for f in fresh.facts if f["plane"] in ("binding", "code") and f["kind"] in ("sym", "prop", "const")}
    differ = {k.partition("|")[0] for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert differ and differ <= marked


def test_the_reader_needs_the_build_root_to_answer_its_slices(made):
    t, store = made
    roots = {k: v for k, v in t["roots"].items() if k != "build"}
    seen = readers.versions(store, roots)
    assert any(s.startswith("src:slice:kelp:CONFIG_") for s in seen["unseen"])


def test_the_parsers_on_small_inputs():
    nodes, labels = zr.parse_compiled(zf.compiled_dts("x"))
    assert labels["gauge"] == GAUGE and nodes[GAUGE].props["reg"].where.endswith("kelpboard.dts:21")
    assert zr.parse_value("< &gpioa 0x3 0x1 >, < &{/a/b} 2 >") == [("cells", [("ref", "gpioa", False), 3, 1]), ("cells", [("ref", "/a/b", True), 2])]
    assert zr.parse_value('"a", "b"') == [("str", "a"), ("str", "b")]
    assert zr.eval_int("(A * 4) | BIT(2)", {"A": "0x10U"}) == 68
    assert zr.eval_int("foo(1)", {}) is None
    cf = zr.scan_c("int f(int *p)\n{\n\tif (!p)\n\t\treturn -1;\n\tREG->CR1 |= 4;\n\tg(p, 2);\n\treturn 0;\n}\n")
    kinds = [(s.kind, s.v.get("callee") or s.v.get("target") or s.v.get("then")) for s in cf.functions[0].statements]
    assert kinds == [("guard", "return"), ("assign", "REG->CR1"), ("call", "g")]
    k = zr.parse_kconfig("config A\n\tbool\n\tselect B if C\n\nconfig B\n\tbool\n")
    assert k.reverse == [("A", "B")] and set(k.blocks) == {"A", "B"}
    assert zr.prop_quantity("output-voltage-max-microvolt", 5000000) == st.quantity("5 V")
    assert zr.name_quantity("CHARGE_LIMIT_MA", 1500) == st.quantity("1.5 A")


def test_with_the_switch_off_the_moved_addresses_are_kept_as_read_and_a_second_build_differs(tmp_path, monkeypatch):
    monkeypatch.setattr(zr, "LEAVE_OUT_PATH_MOVED", False)
    t = zf.make(tmp_path)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    other = zf.build(tmp_path / "build-b", each="kelp-fw-second")
    again = readers.build({**t["roots"], "build": other}, t["request"], tmp_path / "again")
    assert st.check(store) == [] and fact(store, "symb:kelp:kelp_limits")["v"]["addr"] == "0x08001040"
    assert fact(store, "link:kelp:.rodata")["v"]["size"] > 0
    assert again.manifest["content"] != store.manifest["content"]


def edited_tree(t: dict, tmp_path: Path) -> Path:
    fw = tmp_path / "edited"
    shutil.copytree(t["fw"], fw, ignore=shutil.ignore_patterns(".git"))
    return fw


def differing(before: st.Store, after: st.Store) -> set[str]:
    now = {st.fact_key(f): st.canon(f) for f in after.facts}
    return {st.fact_key(f).partition("|")[0] for f in before.facts if now.get(st.fact_key(f)) != st.canon(f)}


def test_lines_inserted_above_a_property_leave_the_facts_read_from_its_slice_equal_and_fresh(made, tmp_path):
    t, store = made
    fw = edited_tree(t, tmp_path)
    board = fw / zf.BOARD_DIR / "kelpboard.dts"
    board.write_text("/* a new first line */\n" + board.read_text())
    roots = {**t["roots"], "fw": fw, "build": zf.build(tmp_path / "build-shifted", shift=1)}
    rebuilt = readers.build(roots, t["request"], tmp_path / "rebuilt")
    marked = stale(store, roots)
    changed = {a for a in differing(store, rebuilt) if a.split(":")[0] in ("node", "prop", "sym", "dev", "const")}
    assert changed == set() and f"prop:kelp:{I2C}#clock-frequency" not in marked and f"node:kelp:{GAUGE}" not in marked


def test_a_board_metadata_edit_stales_the_symbols_its_environment_sets(made, tmp_path):
    t, store = made
    fw = edited_tree(t, tmp_path)
    meta = fw / zf.BOARD_DIR / "board.yml"
    meta.write_text(meta.read_text().replace("default: B", "default: A"))
    roots = {**t["roots"], "fw": fw, "build": zf.build(tmp_path / "build-a-rev", revision="A")}
    seen = readers.versions(store, roots)
    marks = reader.stale_marks(store, seen)
    revision = marks["sym:kelp:CONFIG_BOARD_REVISION|*"]
    assert revision["mark"] == "stale" and f"{zf.BOARD_DIR}/board.yml" in revision["files"]
    assert marks["sym:kelp:CONFIG_KELP_NAME|*"]["mark"] == "fresh"
    rebuilt = readers.build(roots, t["request"], tmp_path / "rebuilt")
    assert fact(rebuilt, "sym:kelp:CONFIG_BOARD_REVISION")["v"]["value"] == "A"


def test_a_pin_control_property_added_by_an_overlay_stales_the_setting_it_decides_only(made, tmp_path):
    t, store = made
    fw = edited_tree(t, tmp_path)
    board = fw / zf.BOARD_DIR / "kelpboard.dts"
    board.write_text(board.read_text() + "\n&i2c1_sda_pb3 {\n\tbias-pull-down;\n};\n")
    marked = stale(store, {**t["roots"], "fw": fw})
    assert "use:kelp:pin:PB3#pull" in marked
    assert "use:kelp:pin:PB3#signal" not in marked and "use:kelp:pin:PB3#function" not in marked


def test_a_symbol_whose_default_reads_the_devicetree_goes_stale_when_a_node_is_switched_off(made, tmp_path):
    t, store = made
    fw = edited_tree(t, tmp_path)
    board = fw / zf.BOARD_DIR / "kelpboard.dts"
    board.write_text(board.read_text().replace("\t\treg = <0x36>;", "\t\treg = <0x36>;\n\t\tstatus = \"disabled\";"))
    marked = stale(store, {**t["roots"], "fw": fw})
    assert "sym:kelp:CONFIG_KELP_HAS_GAUGE" in marked and f"node:kelp:{GAUGE}" in marked
    assert "sym:kelp:CONFIG_KELP_NAME" not in marked and "sym:kelp:CONFIG_KELP_SAMPLE_MS" not in marked


def test_the_check_names_every_kind_a_source_held_and_the_store_lost(made):
    _, store = made
    assert factstore_fixture.watched(store) >= {"node", "prop", "sym", "dev", "unit", "symb", "link"}


def built(t: dict, out: Path) -> tuple[st.Store, dict]:
    store = readers.build(t["roots"], t["request"], out)
    assert st.check(store) == []
    path = out / st.IMPORT
    return store, json.loads(path.read_text()) if path.is_file() else {}


def test_firmware_that_is_no_module_of_its_own_still_has_its_file_sources(made, tmp_path):
    t, whole = made
    (t["build"] / "zephyr_modules.txt").write_text("")
    info = t["build"] / "build_info.yml"
    info.write_text(re.sub(r" -- -DEXTRA_ZEPHYR_MODULES=[^']*", "", info.read_text()))
    zf.write(t["fw"] / zf.APP / "CMakeLists.txt", "project(kelp)\n")
    store, _ = built(t, tmp_path / "plain")
    files = lambda s: {x["path"] for x in s.sources.values() if x["kind"] == "file" and x.get("root") == "fw"}
    assert files(store) >= files(whole) and files(whole) and f"{zf.APP}/src/main.c" in files(store)
    assert {f["a"] for f in store.select(kind="unit")} == {f["a"] for f in whole.select(kind="unit")}


def test_generated_files_and_modules_are_units_and_a_file_in_no_tree_withholds_the_coverage(made, tmp_path):
    t, _ = made
    (t["build"] / "zephyr_modules.txt").open("a").write(f'"reef":"{zf.TOP}/modules/reef":"x"\n')
    commands = t["build"] / "compile_commands.json"
    rows = json.loads(commands.read_text())
    base = rows[0]["directory"]
    more = [(f"{base}/zephyr/isr_tables.c", "zephyr/isr_tables.c.obj"), (f"{zf.TOP}/modules/reef/reef.c", "modules/reef/reef.c.obj")]
    rows += [{"directory": base, "command": f"cc -o {o} -c {f}", "file": f, "output": o} for f, o in more]
    commands.write_text(json.dumps(rows))
    store, _ = built(t, tmp_path / "more")
    paths = {f["v"]["path"]: f["v"]["linked"] for f in store.select(kind="unit")}
    assert paths["build/zephyr/isr_tables.c"] is False and paths["reef/reef.c"] is False and paths[f"{zf.APP}/src/main.c"] is True
    assert ("unit", "img:kelp") in {(r["kind"], r["of"]) for r in store.manifest["coverage"]}
    rows.append({"directory": base, "command": "cc -o x.obj -c /somewhere/x.c", "file": "/somewhere/x.c", "output": "x.obj"})
    commands.write_text(json.dumps(rows))
    store, said = built(t, tmp_path / "lost")
    assert ("unit", "img:kelp") not in {(r["kind"], r["of"]) for r in store.manifest["coverage"]}
    assert [r["kind"] for r in said["withheld"]] == ["unit"] and "x.c" in json.dumps(said["unhomed"])


def test_a_device_the_devicetree_does_not_make_is_a_gap_not_silence(made, tmp_path, monkeypatch):
    t, _ = made
    ords = dict(zf.ORDS)
    raw = (t["build"] / "zephyr" / "zephyr.elf").read_bytes()
    last = f"__device_dts_ord_{max(ords.values())}".encode()
    (t["build"] / "zephyr" / "zephyr.elf").write_bytes(raw.replace(last + b"\0", b"__device_net_stack_".ljust(len(last), b"x")[:len(last)] + b"\0"))
    store, _ = built(t, tmp_path / "dev")
    gap = [f for f in store.select(kind="dev") if f["status"] == "gap" and "net_stack" in json.dumps(f)]
    assert len(gap) == 1 and gap[0]["gap"]["reason"]


def test_a_symbol_without_a_type_is_held_as_the_label_it_is(made, tmp_path):
    t, _ = made
    factstore_fixture.untype(t["build"] / "zephyr" / "zephyr.elf", "z_init")
    store, _ = built(t, tmp_path / "labels")
    assert fact(store, "symb:kelp:z_init")["v"]["type"] == "symbol"


NESTED = "/soc/peripheral@50000000/i2c@c7000"
NRF_HEADER = "#define NRF_FUN_POS 24U\n#define NRF_FUN_MSK 0xFFU\n#define NRF_PIN_POS 0U\n#define NRF_PIN_MSK 0x1FFU\n#define NRF_FUN_TWIM_SCL 11U\n#define NRF_FUN_TWIM_SDA 12U\n"
NESTED_DTS = """
	pin-controller {
		compatible = "nordic,nrf-pinctrl";
		bus_default: bus_default {
			group1 {
				psels = < 0xc000022 0xb000023 >;
				bias-pull-up;
			};
		};
	};
	soc {
		peripheral@50000000 {
			#address-cells = < 0x1 >;
			#size-cells = < 0x1 >;
			ranges = < 0x0 0x50000000 0x10000000 >;
			gpio0: gpio@842500 {
				compatible = "nordic,nrf-gpio";
				reg = < 0x842500 0x300 >;
				port = < 0x0 >;
			};
			i2c@c7000 {
				compatible = "nordic,nrf-twim";
				#address-cells = < 0x1 >;
				#size-cells = < 0x0 >;
				reg = < 0xc7000 0x1000 >;
				clock-frequency = < 0x61a80 >;
				pinctrl-0 = < &bus_default >;
				pinctrl-names = "default";
				sensor@48 {
					compatible = "acme,qx7781";
					reg = < 0x48 >;
				};
				sensor@49 {
					compatible = "acme,qx7781";
					reg = < 0x49 >;
					alert-gpios = < &gpio0 0x4 0x1 >;
				};
			};
		};
	};
};
"""


def nested(t: dict, tmp_path: Path, monkeypatch) -> st.Store:
    """The tree with a bus below another bus node, its pins in `psels`, and two identical sensors on it."""
    build = t["build"]
    monkeypatch.setattr(zf, "ORDS", {**zf.ORDS, NESTED: 20, f"{NESTED}/sensor@48": 21, f"{NESTED}/sensor@49": 22})
    dts = build / "zephyr" / "zephyr.dts"
    dts.write_text(dts.read_text().rstrip().removesuffix("};") + NESTED_DTS.lstrip("\n"))
    (build / "zephyr" / "include" / "generated" / "zephyr" / "devicetree_generated.h").write_text(zf.generated_header())
    zf.elf(build / "zephyr" / "zephyr.elf")
    header = "include/zephyr/dt-bindings/pinctrl/nrf-pinctrl.h"
    zf.write(Path(t["roots"]["zephyr"]) / header, NRF_HEADER)
    deps = build / "zephyr" / "zephyr.dts.d"
    deps.write_text(deps.read_text().rstrip() + f" \\\n {zf.TOP}/zephyr/{header}\n")
    svd = t["atlas"] / "docs" / "stm32l432-svd" / "peripherals.json"
    data = json.loads(svd.read_text())
    for name in ("SPIM7", "TWI7", "TWIM7", "TWIS7"):
        data["peripherals"][name] = {**data["peripherals"]["I2C1"], "base": "0x500C7000", "desc": name}
    svd.write_text(json.dumps(data))
    netlist = t["atlas"] / "boards" / "Top" / "netlist.json"
    top = json.loads(netlist.read_text())
    top["components"]["U1"]["pins"].update({"6": tl.pin("P1.02", "SDA"), "7": tl.pin("P1.03", "SCL"), "8": tl.pin("P0.04", "ALERT")})
    for ref, strap in (("U5", "GND"), ("U6", "VCC")):
        top["components"][ref] = tl.component({"1": tl.pin("SDA", "SDA"), "2": tl.pin("SCL", "SCL"), "3": tl.pin("ADDR", strap), "4": tl.pin("VDD", "VCC")}, mpn=tl.SENSOR_MPN)
    top["components"].pop("U2")
    top["nets"].update(SDA=tl.net([]), SCL=tl.net([]), ALERT=tl.net([]))
    netlist.write_text(json.dumps(top))
    straps = t["atlas"] / "docs" / "qx7781@B" / "records" / "strap.jsonl"
    tl.lines(straps, [tl.record("qx7781@B", "strap", f"qx7781.strap.ADDR.{c}", pin="ADDR", condition=c, value=v) for c, v in (("GND", "0x48"), ("VDD", "0x49"))])
    return readers.build(t["roots"], t["request"], tmp_path / "nested")


def test_a_device_below_a_nested_bus_has_its_bus_its_address_and_its_part(tmp_path, monkeypatch):
    store = nested(zf.make(tmp_path), tmp_path, monkeypatch)
    assert st.check(store) == []
    dev = fact(store, f"dev:kelp:{NESTED}/sensor@49")
    assert (dev["v"]["bus"], dev["v"]["address"]) == (f"periph:{CHIP}:TWIM7", "0x49")
    assert dev["v"]["interrupts"] == [f"pin:{CHIP}:P0.04"]
    use = lambda s: fact(store, f"use:kelp:pin:{s}")["v"]["value"]
    assert (use("P1.02#signal"), use("P1.03#signal"), use("P1.02#pull")) == ("TWIM7_SDA", "TWIM7_SCL", "up")
    assert fact(store, "use:kelp:periph:TWIM7#speed")["v"]["quantity"] == st.quantity("400 kHz")
    rep = {n: fact(store, f"rep:kelp:{NESTED}/sensor@{n}") for n in (48, 49)}
    assert [rep[n]["v"].get("part") for n in (48, 49)] == ["part:top:U5", "part:top:U6"]
    assert {"strap:qx7781:qx7781.strap.ADDR.VDD", "pad:top:U6:3", "use:kelp:pin:P1.02#signal", dev["a"]} <= set(rep[49]["premises"])
