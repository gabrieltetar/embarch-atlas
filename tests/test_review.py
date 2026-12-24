from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import factstore_fixture as fx
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.ledger import file_hash
from embarch_atlas.serve import server, tools

FILES = {
    "app/src/beacon.c": "void beacon_start(void) {}\n",
    "app/boards/brinewatch_hull.dts": "/ { leds { lamp_en { gpios = <&gpiob 3 0>; }; }; };\n",
    "app/prj.conf": "CONFIG_BEACON=y\n",
    "app/src/sense.c": "int sense;\n",
}
OTHER_COMMIT = "0ddba11c0de5"
Q = st.quantity
G0 = fx.G0
CHG = "type:quillcharge"
CHG_NODE = fx.I2C_NODE + "/qc7710@6a"
DS = "quillcharge-datasheet"
LOG_NODE = fx.I2C_NODE + "/eeprom@50"
SHEET_HEAD = re.compile(r"^pair \d+, (same pin|same register|same named quantity|same dimension)")


def charger() -> list[dict]:
    zdts, beacon = "src:out:app:zephyr/zephyr.dts", "src:fw:app/src/beacon.c"
    sch = "hull-schematic-a"
    pa9 = f"pin:{G0}:PA9"
    node = f"node:app:{CHG_NODE}"
    dt = [fx.key(zdts, CHG_NODE)]
    fields = {"CHARGE_LIMIT_7_0": {"lsb": 0, "width": 8, "access": "rw"}}
    return [
        fx.fact(pa9, {"chip": f"chip:{G0}", "name": "PA9", "position": {"LQFP64": "42"}}, [fx.page("stm32g071-datasheet", 38, "Table 12")]),
        fx.fact("part:hull:U6", {"ref": "U6", "mpn": "QC7710RGT", "fitted": True, "type": CHG}, [fx.page(sch, 6)]),
        fx.fact("part:hull:R12", {"ref": "R12", "value": Q("10 mOhm"), "text": "10m 1%", "fitted": True}, [fx.page(sch, 6)]),
        fx.fact("net:hull:STAT_N", {"name": "STAT_N", "named": True, "role": "signal"}, [fx.page(sch, 6)]),
        fx.fact("net:hull:SRP_SENSE", {"name": "SRP_SENSE", "named": True, "role": "signal"}, [fx.page(sch, 6)]),
        fx.fact("pad:hull:U6:3", {"part": "part:hull:U6", "number": "3", "name": "STAT", "net": "net:hull:STAT_N"}, [fx.page(sch, 6)]),
        fx.fact("pad:hull:U6:5", {"part": "part:hull:U6", "number": "5", "name": "SRP", "net": "net:hull:SRP_SENSE"}, [fx.page(sch, 6)]),
        fx.fact("pad:hull:R12:1", {"part": "part:hull:R12", "number": "1", "name": None, "net": "net:hull:SRP_SENSE"}, [fx.page(sch, 6)]),
        fx.fact("pad:hull:U1:42", {"part": "part:hull:U1", "number": "42", "name": "PA9", "net": "net:hull:STAT_N", "chip_pin": pa9},
                [fx.page(sch, 2)]),
        fx.fact(node, {"path": CHG_NODE, "labels": ["charger"], "compatible": ["rivet,qc7710"], "status": "okay",
                       "parent": f"node:app:{fx.I2C_NODE}"}, dt),
        fx.fact(f"prop:app:{CHG_NODE}#charge-limit-microamp", {"node": node, "name": "charge-limit-microamp", "value": 1000000,
                                                              "quantity": Q("1 A")}, [fx.key(zdts, CHG_NODE + ":charge-limit-microamp")]),
        fx.fact(f"prop:app:{CHG_NODE}#sense-resistor-milliohm", {"node": node, "name": "sense-resistor-milliohm", "value": 20,
                                                                "quantity": Q("20 mOhm")}, [fx.key(zdts, CHG_NODE + ":sense-resistor-milliohm")]),
        fx.fact(f"prop:app:{CHG_NODE}#stat-gpios", {"node": node, "name": "stat-gpios", "value": [["node:app:/soc/gpio@50000000", 9, 1]],
                                                   "refs": [pa9]}, [fx.key(zdts, CHG_NODE + ":stat-gpios")]),
        fx.fact(f"dev:app:{CHG_NODE}", {"name": "qc7710@6a", "driver": "rivet,qc7710", "bus": f"periph:{G0}:I2C1", "address": "0x6a",
                                        "interrupts": [], "represents": "part:hull:U6"}, dt, premises=[node, "part:hull:U6"]),
        fx.use("app", "pin", pa9, "function", "gpio", "devicetree-property", [fx.key(zdts, CHG_NODE + ":stat-gpios")]),
        fx.use("app", "pin", pa9, "active-level", "low", "devicetree-property", [fx.key(zdts, CHG_NODE + ":stat-gpios")]),
        fx.use("app", "pin", pa9, "direction", "in", "devicetree-property", [fx.key(zdts, CHG_NODE + ":stat-gpios")], basis="inferred",
               prov="proposed"),
        *[fx.absent(*fx.slot("app", "pin", pa9, setting, "devicetree-property", "read"), [zdts]) for setting in ("drive", "pull")],
        *fx.untouched("loader", "pin", pa9, "init-code", ["src:out:loader:loader.elf"]),
        *fx.untouched("probe", "pin", pa9, "init-code", ["src:out:probe:probe.elf"]),
        fx.fact("node:app:/pack", {"path": "/pack", "labels": ["pack"], "compatible": ["simple-battery"], "status": "okay"}, [fx.key(zdts, "/pack")]),
        fx.fact("prop:app:/pack#constant-charge-current-max-microamp", {"node": "node:app:/pack", "name": "constant-charge-current-max-microamp",
                                                                     "value": 1200000, "quantity": Q("1.2 A")},
                [fx.key(zdts, "/pack:constant-charge-current-max-microamp")]),
        fx.fact(f"prop:app:{CHG_NODE}#monitored-battery", {"node": node, "name": "monitored-battery", "value": [["node:app:/pack"]],
                                                          "refs": ["node:app:/pack"]}, [fx.key(zdts, CHG_NODE + ":monitored-battery")]),
        fx.fact(f"node:app:{LOG_NODE}", {"path": LOG_NODE, "labels": ["logbook"], "compatible": ["rivet,logbook-eeprom"], "status": "okay",
                                         "parent": f"node:app:{fx.I2C_NODE}"}, [fx.key(zdts, LOG_NODE)]),
        fx.fact(f"dev:app:{LOG_NODE}", {"name": "eeprom@50", "driver": "rivet,logbook-eeprom", "bus": f"periph:{G0}:I2C1", "address": "0x50",
                                        "interrupts": []}, [fx.key(zdts, LOG_NODE)], premises=[f"node:app:{LOG_NODE}"]),
        fx.fact("const:app:QC7710_REG_CHARGE_LIMIT", {"name": "QC7710_REG_CHARGE_LIMIT", "value": 20, "from": "macro", "expr": "0x14"},
                [fx.line(beacon, 18)]),
        fx.fact("const:app:QC7710_ILIM_STEP_UA", {"name": "QC7710_ILIM_STEP_UA", "value": 50000, "from": "macro", "quantity": Q("50 mA")},
                [fx.line(beacon, 19)]),
        fx.fact(CHG, {"name": "QC7710", "mpn": ["QC7710", "QC7710RGT"], "role": "charger"}, [fx.page(DS, 1)], prov="llm-verified"),
        fx.fact("treg:quillcharge:ChargeLimit_LSB", {"of": CHG, "name": "ChargeLimit_LSB", "address": "0x14", "fields": fields},
                [fx.page(DS, 30)]),
        fx.fact("treg:quillcharge:ChargeLimit_MSB", {"of": CHG, "name": "ChargeLimit_MSB", "address": "0x15",
                                                     "fields": {"CHARGE_LIMIT_12_8": {"lsb": 0, "width": 5}}}, [fx.page(DS, 30)]),
        fx.fact("limit:quillcharge:charge-limit-lsb", {"of": CHG, "param": "charge limit setting LSB", "typ": Q("64 mA")},
                [fx.page(DS, 12, "Table 4")], prov="llm-verified"),
        fx.fact("limit:quillcharge:charge-limit-range", {"of": CHG, "param": "charge limit setting range", "min": Q("64 mA"),
                                                         "max": Q("8.128 A")}, [fx.page(DS, 12, "Table 4")], prov="llm-verified"),
        fx.fact("limit:quillcharge:input-voltage", {"of": CHG, "param": "Input voltage operating range", "min": Q("3.5 V"), "max": Q("24 V")},
                [fx.page(DS, 9)], prov="llm-verified"),
        fx.fact("tpin:quillcharge:STAT", {"of": CHG, "name": "STAT", "numbers": ["3"], "function": "open-drain status output, active low",
                                          "direction": "out", "active": "low"}, [fx.page(DS, 5)], prov="llm-verified"),
        fx.fact("tpin:quillcharge:SRP", {"of": CHG, "name": "SRP", "numbers": ["5"], "function": "charge current sense resistor positive input",
                                         "direction": "in"}, [fx.page(DS, 5)], prov="llm-verified"),
        fx.fact("req:REQ-21", {"text": "The pack charges at no more than 1.5 A", "param": "charge-limit-max", "op": "at-most",
                               "quantity": Q("1.5 A"), "about": ["part:hull:U6"]}, [fx.page("brinewatch-prd", 8)], prov="llm-verified"),
    ]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def make(tmp_path: Path, at_head: bool = True) -> tuple[Path, Path]:
    repo = tmp_path / "fw"
    for rel, text in FILES.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git(repo, "add", *FILES)
    git(repo, "commit", "-qm", "fixture")
    head = git(repo, "rev-parse", "HEAD")
    m, s, facts = fx.parts(label=head[:12] if at_head else OTHER_COMMIT)
    for src in s:
        if src["kind"] == "file" and src.get("root") == "fw" and src["path"] in FILES:
            src["version"] = file_hash(repo / src["path"])
    s.append(fx.source("src:doc:" + DS, "document", "datasheet", "hardware/datasheets/qc7710.pdf", label="Rev B"))
    for image in m["images"]:
        image["pairing"]["documents"].append("src:doc:" + DS)
    stores = tmp_path / "stores"
    fx.written(stores / fx.STORE_NAME, m, s, facts + charger())
    return repo, stores


def call(tmp_path: Path, area: str, at_head: bool = True, **kw) -> tuple[str, Path]:
    repo, stores = make(tmp_path, at_head)
    args = {"area": area, **{k: v for k, v in kw.items() if k in ("image", "offset")}}
    s = server.Server(stores, repo, rows=kw.get("rows", 200), footer=kw.get("footer", "full"))
    text, err = s.call("review", args)
    assert not err
    return text, stores


def block(text: str, head: str) -> list[str]:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(head))
    out = [lines[start]]
    for line in lines[start + 1:]:
        if not line.startswith("  "):
            break
        out.append(line)
    return out


def pair_with(text: str, address: str) -> list[str]:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("pair ") and any(x.startswith("  ") and address in x for x in block(text, line)[1:]):
            return block(text, line)
    raise AssertionError(f"no pair holds {address}")


def test_the_store_with_the_charger_is_valid(tmp_path):
    _, stores = make(tmp_path)
    loaded = st.Store.load(stores / fx.STORE_NAME)
    assert [e for e in st.check(loaded) if "the version does not hash its members" not in e] == []


def test_a_part_puts_its_pins_beside_the_board_and_the_datasheet(tmp_path):
    text, _ = call(tmp_path, "U6", image="img:app")
    head = block(text, "pair 1, same pin: PA9 on STAT_N")
    assert any(x.strip().startswith("firmware prop:app:" + CHG_NODE + "#stat-gpios") for x in head)
    assert any(x.strip().startswith("firmware use:app:pin:PA9#active-level | active-level=low") for x in head)
    assert any(x.strip().startswith("board    pad:hull:U1:42") for x in head) and any("pad:hull:U6:3" in x for x in head)
    assert any(x.strip().startswith("document tpin:quillcharge:STAT") for x in head)
    assert "(weakest proposed)" in head[0]


def test_register_constants_and_settings_share_one_register_group(tmp_path):
    text, _ = call(tmp_path, "U6", image="img:app")
    group = pair_with(text, "const:app:QC7710_REG_CHARGE_LIMIT")
    assert "same register: ChargeLimit_LSB, ChargeLimit_MSB" in group[0]
    assert any("firmware prop:app:" + CHG_NODE + "#charge-limit-microamp" in x for x in group)
    assert sum("document treg:quillcharge:ChargeLimit_" in x for x in group) == 2


def test_a_setting_meets_its_range_and_step_by_name_and_the_requirement_by_dimension(tmp_path):
    text, _ = call(tmp_path, "U6", image="img:app")
    named = [b for b in (block(text, line) for line in text.splitlines() if SHEET_HEAD.match(line))
             if b[1].strip().startswith("firmware prop:app:" + CHG_NODE + "#charge-limit-microamp") and "same register" not in b[0]]
    assert len(named) == 1
    cells = named[0]
    assert "same named quantity" in cells[0] and len(cells) == 5
    assert any("limit:quillcharge:charge-limit-lsb" in x and "[same named quantity]" in x for x in cells)
    assert any("limit:quillcharge:charge-limit-range" in x for x in cells)
    assert any("req:REQ-21" in x for x in cells)


def test_a_devicetree_value_meets_the_board_value_beside_the_part(tmp_path):
    text, _ = call(tmp_path, "U6", image="img:app")
    cells = pair_with(text, "#sense-resistor-milliohm")
    assert any(x.strip().startswith("board    part:hull:R12") and "a board value" in x for x in cells)


def test_the_bus_speed_meets_the_device_limit_and_the_address_meets_the_strap(tmp_path):
    text, _ = call(tmp_path, "U4", image="img:app")
    speed = pair_with(text, "prop:app:" + fx.I2C_NODE + "#clock-frequency")
    assert any("limit:lps22hb:scl-frequency" in x for x in speed)
    strap = pair_with(text, "strap:lps22hb:sa0-low")
    assert strap[1].strip().startswith("firmware dev:app:" + fx.BARO_NODE)


def test_the_sheet_asserts_nothing(tmp_path):
    text, _ = call(tmp_path, "U4", image="img:app")
    first = text.splitlines()[0]
    assert first.startswith("review sheet for U4: 1 block (part:hull:U4)") and "never a finding" in first
    heads = [line for line in text.splitlines() if line.startswith("pair ")]
    assert heads and all(SHEET_HEAD.match(h) for h in heads)
    body = [line for line in text.splitlines() if not line.startswith("finding: ")]
    assert not any(re.search(r"(?i)\b(mismatch|violat|wrong|disagree)", line) for line in body)


def test_findings_and_rules_not_run_close_the_block(tmp_path):
    text, _ = call(tmp_path, "U4", image="img:app")
    rows = [line for line in text.splitlines() if line.startswith("finding: ")]
    assert any(r.startswith("finding: bridge:bus-speed-vs-device-limit | raised") for r in rows)
    assert all("hwc:hull-a-lampfix" not in r for r in rows)
    lamp, _ = call(tmp_path / "b", "R7", image="img:app")
    assert "finding: bom-vs-schematic | raised | schematic: part:hull:R7 = 330 Ohm" in lamp


def test_a_net_lists_its_parts_and_the_pin_the_image_leaves_alone(tmp_path):
    text, _ = call(tmp_path, "LAMP_EN", image="img:app")
    assert "block net:hull:LAMP_EN: LAMP_EN (net)" in text
    pin = block(text, "pair 1, same pin: PB4 on LAMP_EN")
    assert any("use:app:pin:PB4#function | absent:" in x for x in pin)
    assert "part:hull:R7 | R7 330R 1%" in text


def test_a_pin_is_followed_across_the_board_to_board_connector(tmp_path):
    text, _ = call(tmp_path, "J3")
    pin = block(text, "pair 1, same pin: P0.14 on")
    assert any("use:radio:pin:P0.14#pull | pull=down" in x for x in pin)
    assert any("pad:hull:J3:4" in x for x in pin)


def test_a_peripheral_brings_its_pins_and_the_devices_on_its_bus(tmp_path):
    text, _ = call(tmp_path, "I2C1", image="img:app")
    first = text.splitlines()[0]
    assert "periph:stm32g071:I2C1" in first and "part:hull:U4" in first and "part:hull:U6" in first
    assert block(text, "block periph:stm32g071:I2C1")
    assert first.count("periph:stm32g071:I2C1") == 1 and "3 blocks" in first
    nodes = next(line for line in text.splitlines() if line.startswith("block periph:stm32g071:I2C1"))
    assert "node:app:" + fx.I2C_NODE in nodes
    assert any(line.startswith("pair ") and "same pin: PB8 on I2C1_SCL" in line for line in text.splitlines())


def test_a_device_with_no_part_falls_back_to_its_bus_without_looping(tmp_path):
    text, _ = call(tmp_path, "logbook", image="img:app")
    first = text.splitlines()[0]
    assert first.startswith("review sheet for logbook: 1 block (periph:stm32g071:I2C1)")
    assert "end: answered" in text


def test_a_node_with_no_part_is_reviewed_through_the_node_that_points_at_it(tmp_path):
    text, _ = call(tmp_path, "/pack", image="img:app")
    assert text.splitlines()[0].startswith("review sheet for /pack: 1 block (part:hull:U6)")
    cells = pair_with(text, "prop:app:/pack#constant-charge-current-max-microamp")
    assert any("quillcharge" in x or "REQ-21" in x for x in cells[2:])


def test_a_firmware_value_with_no_part_is_set_against_the_requirements(tmp_path):
    text, _ = call(tmp_path, "CONFIG_BEACON_PERIOD_MS", image="img:app")
    assert "block sym:app:CONFIG_BEACON_PERIOD_MS" in text
    cells = pair_with(text, "req:REQ-7")
    assert cells[1].strip().startswith("firmware sym:app:CONFIG_BEACON_PERIOD_MS")


def test_a_part_in_a_feature_reaches_the_feature_settings(tmp_path):
    text, _ = call(tmp_path, "R7", image="img:app")
    cells = pair_with(text, "req:REQ-7")
    assert cells[1].strip().startswith("firmware sym:app:CONFIG_BEACON_PERIOD_MS") and "same dimension" in cells[0]


def test_a_few_words_find_the_part_type_most_facts_name(tmp_path):
    text, _ = call(tmp_path, "pressure sensor", image="img:app")
    first = text.splitlines()[0]
    assert first.startswith("review sheet for pressure sensor: 1 block (type:lps22hb)")
    assert "part:hull:U4 | U4 mpn=LPS22HBTR" in text


def test_an_unknown_area_is_not_covered_and_logged(tmp_path):
    text, stores = call(tmp_path, "QQ_NOTHING_NAMED")
    assert "end: not covered: no part, node, net, pin, peripheral, part type or firmware value is named 'QQ_NOTHING_NAMED'" in text
    assert 'next: search("QQ_NOTHING_NAMED")' in text
    log = [json.loads(x) for x in (stores / "misses.jsonl").read_text().splitlines()]
    assert log[-1]["tool"] == "review"


def test_the_mcu_is_not_an_area(tmp_path):
    text, _ = call(tmp_path, "part:hull:U1")
    assert "end: not covered: part:hull:U1 is the MCU" in text


def test_no_store_at_head_keeps_the_board_and_documents_and_ends_in_part(tmp_path):
    text, _ = call(tmp_path, "U6", at_head=False)
    assert "end: in part: no store at" in text and "the firmware column is empty" in text
    assert "part:hull:U6 | U6 mpn=QC7710RGT" in text
    assert "firmware use:" not in text and "firmware prop:" not in text


def test_pairs_page_as_one_row_each(tmp_path):
    first, _ = call(tmp_path, "U6", image="img:app", rows=4)
    m = re.search(r"more: (\d+) rows, call again with offset=4", first)
    assert m
    assert sum(1 for line in first.splitlines() if line.startswith("pair ")) == 1
    second, _ = call(tmp_path / "b", "U6", image="img:app", rows=1, offset=4)
    assert "pair 2, same register" in second and "pair 1," not in second


def test_the_footer_carries_the_weakest_label_of_the_page(tmp_path):
    text, _ = call(tmp_path, "U6", image="img:app", footer="verdict")
    assert "label this answer proposed; beyond these rows: llm-unverified" in text.splitlines()[-1]


def test_review_is_defined_with_a_one_sentence_short_form():
    d = next(t for t in tools.DEFINITIONS if t["name"] == "review")
    short = re.split(r"(?<=[.!?])\s+", d["description"], maxsplit=1)[0]
    assert short.startswith("An area review sheet:") and short.endswith(".") and short != d["description"]
    assert d["inputSchema"]["required"] == ["area"]
    assert "review" in tools.NAMES_ALL and len(d["description"].split()) + len(d["inputSchema"]["properties"]["area"]["description"].split()) < 90
