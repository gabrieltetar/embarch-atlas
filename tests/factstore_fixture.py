from __future__ import annotations

import struct
from pathlib import Path

from embarch_atlas.factstore import routing, rules
from embarch_atlas.factstore import store as st

NAME = "brinewatch"
ROOT = Path(__file__).resolve().parent / "fixtures" / "factstore" / NAME
STORES = ROOT / "stores"
REFRESHED = ROOT / "refreshed"
INPUTS = ROOT / "score-inputs"
STORE_NAME = "product"
G0 = "stm32g071"
NRF = "nrf52832"
DTS = "src:fw:app/boards/brinewatch_hull.dts"
DTSI = "src:fw:zephyr:dts/arm/st/g0/stm32g071.dtsi"
DT_SET = "src:set:app:devicetree"
LAMP_NODE = "/leds/lamp_en"
I2C_NODE = "/soc/i2c@40005400"
BARO_NODE = I2C_NODE + "/lps22hb@5c"
LAMP_SLICE = "src:slice:app:" + LAMP_NODE + "#gpios"
I2C_SLICE = "src:slice:app:" + I2C_NODE + "#clock-frequency"
GCC = "src:tool:arm-none-eabi-gcc"
CONFIGS = ("hwc:hull-a", "hwc:hull-a-lampfix")
BASE, LAMPFIX = CONFIGS
ENGINEER = {"by": "engineer", "on": "2031-03-04", "text": "confirmed against the hull drawing"}
BUILD_FOLDER = "/work/brinewatch/build"
OLD_ATLAS = {"from": "embarch/atlas/boards/hull", "version": st.digest("brinewatch old translation"), "tool": "embarch-atlas 0.1.0"}
Q = st.quantity
REMARK_TEXT = "blink the lamp at 2 Hz"
REMARK = f"remark:app:app/src/beacon.c#beacon_start~{st.text_hash(REMARK_TEXT)}"
IOC_KEY = "ADC1.Channel-0\\#ChannelRegularConversion"
NETLIST_TR = "src:tr:atlas:boards/hull/netlist.json"


def version(text: str) -> str:
    return st.digest("brinewatch fixture " + text)


def commit_of(label: str) -> str:
    return st.digest("brinewatch fixture commit " + label)[:40]


def source(sid: str, kind: str, role: str, path: str | None = None, edit: str = "", **extra) -> dict:
    row = {"id": sid, "kind": kind, "role": role, "path": path or sid.split(":", 2)[2], "version": version(sid + edit)}
    if kind == "file":
        row["root"] = "fw"
    row.update(extra)
    return row


def sources(edited: bool) -> list[dict]:
    e = " edited" if edited else ""
    rows = [
        source(DTS, "file", "dts", "app/boards/brinewatch_hull.dts", e),
        source(DTSI, "file", "dts", "dts/arm/st/g0/stm32g071.dtsi", root="zephyr"),
        source("src:fw:app/prj.conf", "file", "conf"),
        source("src:fw:app/src/beacon.c", "file", "tu"),
        source("src:fw:app/src/sense.c", "file", "tu"),
        source("src:fw:loader/src/clock.c", "file", "tu"),
        source("src:fw:probe/probe.ioc", "file", "ioc"),
        source("src:fw:probe/Core/Src/main.c", "file", "tu"),
        source("src:fw:radio/config/pins.h", "file", "header"),
        source("src:fw:radio/src/legacy.h", "file", "header"),
        source("src:fw:radio/Makefile", "file", "makefile"),
        source(GCC, "tool", "compiler", "arm-none-eabi-gcc", label="arm-none-eabi-gcc 12.2.1"),
        source("src:doc:hull-schematic-a", "document", "schematic", "hardware/hull-schematic-A.pdf", label="Rev A", board="hull", revision="A"),
        source("src:doc:hull-bom-a", "document", "bom", "hardware/hull-bom-A.csv", label="Rev A", board="hull", revision="A"),
        source("src:doc:mast-schematic-a", "document", "schematic", "hardware/mast-schematic-A.pdf", label="Rev A", board="mast", revision="A"),
        source("src:doc:lps22hb-datasheet", "document", "datasheet", "hardware/datasheets/lps22hb.pdf", label="Rev 7"),
        source("src:doc:stm32g071-svd", "document", "svd", "hardware/STM32G071.svd", label="1.4"),
        source("src:doc:stm32g071-datasheet", "document", "datasheet", "hardware/datasheets/stm32g071rb.pdf", label="Rev 9"),
        source("src:doc:stm32g0-family", "document", "family-table", "atlas/families/stm32g0.toml", label="3"),
        source("src:doc:nrf52832-svd", "document", "svd", "hardware/nrf52.svd", label="8.40"),
        source("src:doc:brinewatch-prd", "document", "prd", "hardware/brinewatch-prd.pdf", label="draft 5"),
        source("src:doc:iec-60529", "document", "standard", "hardware/standards/iec-60529.pdf", label="Ed. 2.2"),
        source("src:decl:pairing", "declaration", "pairing", "atlas/answers/pairing.toml"),
        source("src:decl:rework-lamp-swap", "declaration", "rework", "atlas/answers/rework-lamp-swap.toml"),
        source("src:decl:loader-pin-setup", "declaration", "confirmation", "atlas/answers/loader-pin-setup.toml"),
        source("src:decl:bridges", "declaration", "answer", "atlas/answers/bridges.toml"),
        source(NETLIST_TR, "translation", "netlist", "boards/hull/netlist.json", root="atlas", of=["src:doc:hull-schematic-a"],
               label="embarch-atlas 0.1.0"),
    ]
    by_id = {r["id"]: r for r in rows}
    sets = {DT_SET: ("devicetree", [DTS, DTSI], ["fw:app/boards/*", "zephyr:dts/*"]),
            "src:set:app:config": ("config", ["src:fw:app/prj.conf"], ["fw:app/*.conf"]),
            "src:set:app:all": ("all", [DTS, DTSI, "src:fw:app/prj.conf", "src:fw:app/src/beacon.c", "src:fw:app/src/sense.c", GCC], ["fw:app/*"]),
            "src:set:loader:all": ("all", ["src:fw:loader/src/clock.c", GCC], ["fw:loader/*"]),
            "src:set:probe:all": ("all", ["src:fw:probe/probe.ioc", "src:fw:probe/Core/Src/main.c", GCC], ["fw:probe/*"]),
            "src:set:radio:all": ("all", ["src:fw:radio/config/pins.h", "src:fw:radio/src/legacy.h", "src:fw:radio/Makefile", GCC], ["fw:radio/*"])}
    for sid, (role, members, roots) in sets.items():
        row = {"id": sid, "kind": "set", "role": role, "path": f"the {role} inputs of {sid.split(':')[2]}", "members": members, "roots": roots}
        row["version"] = st.set_version(by_id, row)
        rows.append(row)
        by_id[sid] = row
    rows += [
        {"id": LAMP_SLICE, "kind": "slice", "role": "devicetree-property", "of": DT_SET, "key": LAMP_NODE + ":gpios", "in": [DTS],
         "path": LAMP_NODE + ":gpios", "version": version(LAMP_SLICE + e)},
        {"id": I2C_SLICE, "kind": "slice", "role": "devicetree-property", "of": DT_SET, "key": I2C_NODE + ":clock-frequency", "in": [DTS],
         "path": I2C_NODE + ":clock-frequency", "version": version(I2C_SLICE)},
    ]
    outputs = [("src:out:app:zephyr/zephyr.dts", "compiled-devicetree", DT_SET, "build"),
               ("src:out:app:zephyr/.config", "resolved-config", "src:set:app:config", "build"),
               ("src:out:app:zephyr/zephyr.elf", "elf", "src:set:app:all", "build"),
               ("src:out:loader:loader.elf", "elf", "src:set:loader:all", "build"),
               ("src:out:probe:probe.elf", "elf", "src:set:probe:all", "build"),
               ("src:out:probe:main.i", "preprocessed", "src:set:probe:all", "reader"),
               ("src:out:radio:radio.out", "elf", "src:set:radio:all", "build"),
               ("src:out:radio:pins.i", "preprocessed", "src:set:radio:all", "reader")]
    for sid, role, made_from, made_by in outputs:
        path = sid.split(":", 3)[3]
        rows.append({"id": sid, "kind": "output", "role": role, "path": path, "from": made_from, "made_by": made_by,
                     "version": st.output_version(role, path, by_id[made_from]["version"])})
    return rows


def fact(address: str, v: dict, cites: list[dict], prov: str = "deterministic", image: str | None = None,
         configs: list[str] | None = None, **extra) -> dict:
    kind = st.kind_of(address)
    plane = st.contract()["kinds"][kind]["plane"]
    if plane in ("binding", "code"):
        image = "img:" + address.split(":")[1]
    row = {"a": address, "kind": kind, "plane": plane, "v": v, "scope": {"image": image, "configs": configs}, "status": "held",
           "prov": prov, "cites": cites}
    if prov.startswith("engineer-"):
        row["basis"] = ENGINEER
    row.update(extra)
    return row


def gap(address: str, v: dict, reason: str, searched: list[str]) -> dict:
    row = fact(address, v, [])
    del row["prov"], row["cites"]
    row.update(status="gap", gap={"reason": reason, "searched": searched})
    return row


def absent(address: str, v: dict, searched: list[str]) -> dict:
    row = fact(address, v, [])
    del row["cites"]
    row.update(status="absent", absent={"searched": searched})
    return row


def page(doc: str, n: int, label: str | None = None) -> dict:
    return {"src": f"src:doc:{doc}", "page": n, **({"label": label} if label else {})}


def line(src: str, n: int, end: int | None = None) -> dict:
    return {"src": src, "line": n, **({"end": end} if end else {})}


def key(src: str, k: str) -> dict:
    return {"src": src, "key": k}


def silicon() -> list[dict]:
    svd, ds, fam = "stm32g071-svd", "stm32g071-datasheet", "stm32g0-family"
    c, p = f"chip:{G0}", f"periph:{G0}"
    rows = [
        fact(c, {"part": "STM32G071RBT6", "family": "stm32g0", "vendor": "st", "core": "cortex-m0+", "package": "LQFP64"}, [page(ds, 1)]),
        fact(f"{p}:I2C1", {"chip": c, "name": "I2C1", "type": "I2C", "base": "0x40005400"}, [key("src:doc:" + svd, "I2C1")]),
        fact(f"{p}:TIM3", {"chip": c, "name": "TIM3", "type": "TIM", "base": "0x40000400"}, [key("src:doc:" + svd, "TIM3")]),
        fact(f"{p}:RCC", {"chip": c, "name": "RCC", "base": "0x40021000"}, [key("src:doc:" + svd, "RCC")]),
        fact(f"reg:{G0}:TIM3:PSC", {"periph": f"{p}:TIM3", "name": "PSC", "offset": "0x28", "width": 32}, [key("src:doc:" + svd, "TIM3.PSC")]),
        fact(f"reg:{G0}:TIM3:CCMR1_Output", {"periph": f"{p}:TIM3", "name": "CCMR1_Output", "offset": "0x18", "width": 32},
             [key("src:doc:" + svd, "TIM3.CCMR1_Output")]),
        fact(f"reg:{G0}:RCC:APBENR1", {"periph": f"{p}:RCC", "name": "APBENR1", "offset": "0x3c", "reset": "0x0"},
             [key("src:doc:" + svd, "RCC.APBENR1")]),
        fact(f"field:{G0}:RCC:APBENR1:TIM3EN", {"reg": f"reg:{G0}:RCC:APBENR1", "name": "TIM3EN", "lsb": 1, "width": 1},
             [key("src:doc:" + svd, "RCC.APBENR1.TIM3EN")]),
        fact(f"gate:{G0}:TIM3", {"periph": f"{p}:TIM3", "field": f"field:{G0}:RCC:APBENR1:TIM3EN"}, [page(fam, 1, "gates")]),
        fact(f"irq:{G0}:TIM3", {"chip": c, "name": "TIM3", "number": 16, "periphs": [f"{p}:TIM3"]}, [key("src:doc:" + svd, "TIM3_TIM4")]),
        fact(f"clk:{G0}:HSI16", {"chip": c, "name": "HSI16", "role": "oscillator", "frequency": Q("16 MHz"), "sources": []}, [page(ds, 71, "Table 31")]),
        fact(f"clk:{G0}:SYSCLK", {"chip": c, "name": "SYSCLK", "role": "mux", "sources": [f"clk:{G0}:HSI16"]}, [page(fam, 1, "clocks")]),
        fact(f"trait:{G0}:exti-line-per-pin-number", {"chip": c, "text": "EXTI line n takes pin n of one port at a time"}, [page(fam, 1, "exti")]),
        fact(f"pinfn:{G0}:PB8:I2C1_SCL", {"pin": f"pin:{G0}:PB8", "signal": "I2C1_SCL", "periph": f"{p}:I2C1", "select": {"af": 6}},
             [page(ds, 46, "Table 14")]),
    ]
    for name, position in (("PA5", "22"), ("PB3", "55"), ("PB4", "56"), ("PB8", "61")):
        rows.append(fact(f"pin:{G0}:{name}", {"chip": c, "name": name, "position": {"LQFP64": position}}, [page(ds, 38, "Table 12")]))
    n, nsvd = f"chip:{NRF}", "src:doc:nrf52832-svd"
    rows.append(fact(n, {"part": "nRF52832-QFAA", "family": "nrf52", "vendor": "nordic", "core": "cortex-m4f"}, [key(nsvd, "device")]))
    for name, position in (("P0.14", "17"), ("P0.17", "20")):
        rows.append(fact(f"pin:{NRF}:{name}", {"chip": n, "name": name, "position": {"QFN48": position}}, [key(nsvd, "P0")]))
    rows += [
        fact(f"periph:{NRF}:UARTE0", {"chip": n, "name": "UARTE0", "type": "UARTE", "base": "0x40002000"}, [key(nsvd, "UARTE0")]),
        fact(f"reg:{NRF}:UARTE0:PSEL.RXD", {"periph": f"periph:{NRF}:UARTE0", "name": "PSEL.RXD", "offset": "0x514"}, [key(nsvd, "UARTE0.PSEL.RXD")]),
        fact(f"field:{NRF}:UARTE0:PSEL.RXD:PIN", {"reg": f"reg:{NRF}:UARTE0:PSEL.RXD", "name": "PIN", "lsb": 0, "width": 5},
             [key(nsvd, "UARTE0.PSEL.RXD.PIN")]),
        fact(f"trait:{NRF}:no-peripheral-clock-gate", {"chip": n, "text": "A peripheral has no clock gate: it requests its clock when enabled"},
             [key(nsvd, "device")]),
    ]
    return rows


def board() -> list[dict]:
    sch, bom, mast = "hull-schematic-a", "hull-bom-a", "mast-schematic-a"
    rows = [
        fact("board:hull", {"name": "Hull board", "revision": "A"}, [page(sch, 1)]),
        fact("board:mast", {"name": "Mast board", "revision": "A"}, [page(mast, 1)]),
        fact("part:hull:U1", {"ref": "U1", "mpn": "STM32G071RBT6", "fitted": True, "chip": f"chip:{G0}"}, [page(sch, 2)]),
        fact("part:hull:U4", {"ref": "U4", "mpn": "LPS22HBTR", "fitted": True, "type": "type:lps22hb"}, [page(sch, 3)]),
        fact("part:hull:R7", {"ref": "R7", "value": Q("330 Ohm"), "text": "330R 1%", "fitted": True}, [page(sch, 3)],
             deps=["src:doc:" + sch, NETLIST_TR], imported={"src": NETLIST_TR, "key": "components.R7"}),
        fact("part:hull:D2", {"ref": "D2", "text": "amber LED", "mpn": "LTST-C190KFKT", "fitted": True}, [page(sch, 3)]),
        fact("part:hull:J3", {"ref": "J3", "text": "6-way mast header", "fitted": True}, [page(sch, 4)]),
        fact("part:hull:C12.1", {"ref": "C12.1", "value": Q("100 nF"), "text": "100n, channel 1", "fitted": True}, [page(sch, 5)]),
        fact("part:mast:U1", {"ref": "U1", "mpn": "nRF52832-QFAA", "fitted": True, "chip": f"chip:{NRF}"}, [page(mast, 2)]),
        fact("part:mast:J1", {"ref": "J1", "text": "6-way hull header", "fitted": True}, [page(mast, 2)]),
        fact("bom:hull:U1", {"ref": "U1", "mpn": "STM32G071RBT6", "fitted": True}, [line("src:doc:" + bom, 3)]),
        fact("bom:hull:J3", {"ref": "J3", "text": "HDR 1x6", "fitted": True}, [line("src:doc:" + bom, 17)]),
        fact("bom:hull:R7", {"ref": "R7", "value": Q("470 Ohm"), "text": "RES 470R 1% 0402", "fitted": True}, [line("src:doc:" + bom, 14)]),
        fact("bom:hull:U4", {"ref": "U4", "mpn": "LPS22HBTR", "fitted": True, "type": "type:lps22hb"}, [line("src:doc:" + bom, 9)]),
        fact("bom:hull:D2", {"ref": "D2", "mpn": "LTST-C190KFKT", "fitted": True}, [line("src:doc:" + bom, 11)]),
        fact("bom:hull:U9", {"ref": "U9", "mpn": "TPS61021ADSGR", "text": "boost converter", "fitted": True}, [line("src:doc:" + bom, 21)]),
        fact("grp:hull:lamp-drive", {"name": "Lamp drive", "members": ["part:hull:R7", "part:hull:D2"], "purpose": "drives the beacon lamp"},
             [page(sch, 3)], prov="proposed"),
        fact("note:hull:lamp-current", {"text": "Lamp current 4 mA with R7 = 330R", "quantities": [Q("4 mA"), Q("330 Ohm")],
                                        "about": ["part:hull:R7"]}, [page(sch, 3)], prov="llm-verified"),
        fact("rw:hull:lamp-swap", {"revision": "A", "ops": [{"op": "swap", "pads": ["pad:hull:U1:55", "pad:hull:U1:56"]}], "confirmed": True},
             [key("src:decl:rework-lamp-swap", "lamp-swap")], prov="engineer-declared"),
        fact("mate:hull:J3:4", {"pad": "pad:hull:J3:4", "to": "pad:mast:J1:4"}, [page(sch, 4), page(mast, 2)]),
        fact("rel:hull:j3-drives-mast-wake", {"subject": "part:hull:J3", "predicate": "drives", "object": "net:hull:MAST_WAKE"}, [page(sch, 4)]),
    ]
    for name, named, role in (("LAMP_EN", True, "signal"), ("SENSE_INT", True, "signal"), ("I2C1_SCL", True, "signal"),
                              ("MAST_WAKE", True, "signal"), ("3V3", True, "rail"), ("GND", True, "ground"), ("N$4", False, "signal")):
        v = {"name": name, "named": named, "role": role}
        if role == "rail":
            v["voltage"] = Q("3.3 V")
        rows.append(fact(f"net:hull:{st.esc(name)}", v, [page(sch, 3)]))
    for name in ("MAST_WAKE", "BEACON_LED"):
        rows.append(fact(f"net:mast:{name}", {"name": name, "named": True, "role": "signal"}, [page(mast, 2)]))
    pads = [("U1", "61", "PB8", "I2C1_SCL", 2), ("U4", "2", "SCL", "I2C1_SCL", 3), ("U4", "5", "SDO/SA0", "GND", 3),
            ("U4", "6", "RES", None, 3), ("U4", "7", "INT_DRDY", "SENSE_INT", 3), ("U4", "10", "VDD", "3V3", 3),
            ("R7", "1", None, "LAMP_EN", 3), ("R7", "2", None, "N$4", 3), ("D2", "1", "A", "N$4", 3), ("D2", "2", "K", "GND", 3),
            ("J3", "4", None, "MAST_WAKE", 4), ("C12.1", "1", None, "3V3", 5), ("C12.1", "2", None, "GND", 5)]
    for ref, number, name, net, sheet in pads:
        v = {"part": f"part:hull:{ref}", "number": number, "name": name, "net": f"net:hull:{st.esc(net)}" if net else None}
        if ref == "U1":
            v["chip_pin"] = f"pin:{G0}:{name}"
        rows.append(fact(f"pad:hull:{ref}:{number}", v, [page(sch, sheet)]))
    swap = {BASE: (("55", "PB3", "SENSE_INT"), ("56", "PB4", "LAMP_EN")), LAMPFIX: (("55", "PB3", "LAMP_EN"), ("56", "PB4", "SENSE_INT"))}
    for config, pins in swap.items():
        for number, name, net in pins:
            reworked = config == LAMPFIX
            rows.append(fact(f"pad:hull:U1:{number}", {"part": "part:hull:U1", "number": number, "name": name, "net": f"net:hull:{net}",
                                                       "chip_pin": f"pin:{G0}:{name}"},
                             [page(sch, 2)] + ([key("src:decl:rework-lamp-swap", "lamp-swap")] if reworked else []),
                             prov="deterministic", configs=[config], **({"premises": ["rw:hull:lamp-swap"]} if reworked else {})))
    for number, name, net in (("17", "P0.14", "MAST_WAKE"), ("20", "P0.17", "BEACON_LED")):
        rows.append(fact(f"pad:mast:U1:{number}", {"part": "part:mast:U1", "number": number, "name": name, "net": f"net:mast:{net}",
                                                   "chip_pin": f"pin:{NRF}:{name}"}, [page(mast, 2)]))
    rows.append(fact("pad:mast:J1:4", {"part": "part:mast:J1", "number": "4", "name": None, "net": "net:mast:MAST_WAKE"}, [page(mast, 2)]))
    return rows


def use(image: str, aspect: str, subject: str, setting: str, value, how: str, cites: list[dict], basis: str = "read",
        prov: str = "deterministic", **extra) -> dict:
    v = {"aspect": aspect, "subject": subject, "setting": setting, "basis": basis, "how": how}
    if isinstance(value, dict) and st.is_quantity(value):
        v["quantity"] = value
    else:
        v["value"] = value
    for name in ("label", "stated"):
        if extra.get(name):
            v[name] = extra[name]
        extra.pop(name, None)
    return fact(f"use:{image}:{aspect}:{subject.split(':', 2)[2]}#{setting}", v, cites, prov=prov, **extra)


def slot(image: str, aspect: str, subject: str, setting: str, how: str, basis: str = "inferred") -> tuple[str, dict]:
    return (f"use:{image}:{aspect}:{subject.split(':', 2)[2]}#{setting}",
            {"aspect": aspect, "subject": subject, "setting": setting, "basis": basis, "how": how})


def untouched(image: str, aspect: str, subject: str, how: str, searched: list[str]) -> list[dict]:
    return [absent(*slot(image, aspect, subject, setting, how, "read"), searched)
            for setting in st.contract()["frame"][aspect]["required"]]


def binding(edited: bool) -> list[dict]:
    zdts, conf, elf = "src:out:app:zephyr/zephyr.dts", "src:out:app:zephyr/.config", "src:out:app:zephyr/zephyr.elf"
    beacon = "src:fw:app/src/beacon.c"
    lamp = f"pin:{G0}:" + ("PB4" if edited else "PB3")
    idle = f"pin:{G0}:" + ("PB3" if edited else "PB4")
    lamp_cites = [key(LAMP_SLICE, LAMP_NODE + ":gpios"), key(zdts, LAMP_NODE + ":gpios")]
    code_cites = [line(beacon, 32), key(elf, "beacon_start")]
    i2c_cites = [key(I2C_SLICE, I2C_NODE + ":clock-frequency"), key(zdts, I2C_NODE + ":clock-frequency")]
    pinctrl = [key(zdts, "/soc/pin-controller/i2c1_scl_pb8")]
    sysclk, tim3, i2c1 = f"clk:{G0}:SYSCLK", f"periph:{G0}:TIM3", f"periph:{G0}:I2C1"
    rows = [
        fact(f"node:app:{LAMP_NODE}", {"path": LAMP_NODE, "labels": ["lamp_en"], "compatible": [], "status": "okay"}, [key(zdts, LAMP_NODE)]),
        fact(f"node:app:{I2C_NODE}", {"path": I2C_NODE, "labels": ["i2c1", "sensor_bus"], "compatible": ["st,stm32-i2c-v2"], "status": "okay"},
             [key(zdts, I2C_NODE)]),
        fact(f"node:app:{BARO_NODE}", {"path": BARO_NODE, "labels": [], "compatible": ["st,lps22hb-press"],
                                       "status": "okay", "parent": f"node:app:{I2C_NODE}"}, [key(zdts, BARO_NODE)]),
        fact(f"prop:app:{LAMP_NODE}#gpios", {"node": f"node:app:{LAMP_NODE}", "name": "gpios",
                                             "value": [["node:app:/soc/gpio@50000400", 4 if edited else 3, 0]], "refs": [lamp]},
             lamp_cites, deps=[LAMP_SLICE]),
        fact(f"prop:app:{I2C_NODE}#clock-frequency", {"node": f"node:app:{I2C_NODE}", "name": "clock-frequency", "value": 1000000,
                                                      "quantity": Q("1 MHz")}, i2c_cites, deps=[I2C_SLICE]),
        fact(f"prop:app:{I2C_NODE}#{st.esc('#address-cells')}", {"node": f"node:app:{I2C_NODE}", "name": "#address-cells", "value": 1},
             [key(zdts, I2C_NODE + ":#address-cells")]),
        fact("sym:app:CONFIG_BEACON_PERIOD_MS", {"name": "CONFIG_BEACON_PERIOD_MS", "value": 500, "origin": "kconfig", "quantity": Q("500 ms"),
                                                 "default": False}, [key(conf, "CONFIG_BEACON_PERIOD_MS"), line("src:fw:app/prj.conf", 12)]),
        fact(f"dev:app:{BARO_NODE}", {"name": "lps22hb@5c", "driver": "st,lps22hb-press", "bus": i2c1, "address": "0x5c", "interrupts": []},
             [key(zdts, BARO_NODE)], premises=[f"node:app:{BARO_NODE}"]),
        fact(f"rep:app:{BARO_NODE}", {"dev": f"dev:app:{BARO_NODE}", "part": "part:hull:U4"}, [key(zdts, BARO_NODE)],
             premises=[f"dev:app:{BARO_NODE}", f"node:app:{BARO_NODE}", "part:hull:U4"]),
        use("app", "pin", lamp, "function", "gpio", "devicetree-property", lamp_cites, deps=[LAMP_SLICE], label="lamp_en"),
        use("app", "pin", lamp, "active-level", "high", "devicetree-property", lamp_cites, deps=[LAMP_SLICE]),
        use("app", "pin", lamp, "direction", "out", "init-code", code_cites, deps=[LAMP_SLICE, beacon, elf]),
        use("app", "pin", lamp, "initial-level", "low", "init-code", code_cites, deps=[LAMP_SLICE, beacon, elf]),
        use("app", "pin", lamp, "drive", "push-pull", "init-code", code_cites, basis="inferred", prov="proposed", deps=[LAMP_SLICE, beacon, elf]),
        use("app", "pin", lamp, "pull", "none", "init-code", code_cites, basis="inferred", prov="proposed", deps=[LAMP_SLICE, beacon, elf]),
        use("app", "pin", f"pin:{G0}:PB8", "function", "alternate", "devicetree-property", pinctrl),
        use("app", "pin", f"pin:{G0}:PB8", "signal", "I2C1_SCL", "devicetree-property", pinctrl),
        use("app", "pin", f"pin:{G0}:PB8", "direction", "bidirectional", "devicetree-property", pinctrl),
        use("app", "pin", f"pin:{G0}:PB8", "drive", "open-drain", "devicetree-property", pinctrl),
        use("app", "pin", f"pin:{G0}:PB8", "pull", "up", "devicetree-property", pinctrl),
        use("app", "clock", sysclk, "source", f"clk:{G0}:HSI16", "devicetree-property", [key(zdts, "/soc/rcc:clocks")]),
        use("app", "clock", sysclk, "frequency", Q("16 MHz"), "devicetree-property", [key(zdts, "/soc/rcc:clock-frequency")]),
        use("app", "periph", i2c1, "enabled", True, "devicetree-property", [key(zdts, I2C_NODE + ":status")]),
        use("app", "periph", i2c1, "clock", sysclk, "devicetree-property", [key(zdts, I2C_NODE + ":clocks")]),
        use("app", "periph", i2c1, "speed", Q("1 MHz"), "devicetree-property", i2c_cites, deps=[I2C_SLICE]),
        use("app", "periph", tim3, "enabled", True, "build-output", [key(elf, "beacon_start")]),
        use("app", "periph", tim3, "clock", sysclk, "build-output", [key(elf, "beacon_start")]),
        use("app", "periph", tim3, "prescaler", 15999, "build-output", [key(elf, "BEACON_PRESCALER")]),
        use("app", "periph", tim3, "period", 1999, "build-output", [key(elf, "BEACON_PERIOD")]),
        use("app", "periph", tim3, "frequency", Q("0.5 Hz"), "build-output", [],
            premises=["use:app:periph:TIM3#prescaler", "use:app:periph:TIM3#period", "use:app:clock:SYSCLK#frequency"]),
        use("app", "irq", f"irq:{G0}:TIM3", "enabled", True, "build-output", [key(elf, "beacon_start")]),
        use("app", "irq", f"irq:{G0}:TIM3", "priority", 2, "build-output", [key(elf, "beacon_start")]),
        use("app", "irq", f"irq:{G0}:TIM3", "handler", "tick_handler", "build-output", [key(elf, "_irq_vector_table[16]")]),
    ]
    rows += untouched("app", "pin", idle, "build-output", [zdts, elf])
    clock_c, lelf, pa5 = "src:fw:loader/src/clock.c", "src:out:loader:loader.elf", f"pin:{G0}:PA5"
    setup = [line(clock_c, 44), key(lelf, "gpio_setup")]
    args = [{"name": "port", "means": "port"}, {"name": "pin", "means": "pin"},
            {"name": "mode", "means": "pin.direction", "values": {"MODE_OUT": "out", "MODE_IN": "in"}},
            {"name": "pull", "means": "pin.pull", "values": {"PULL_NONE": "none", "PULL_UP": "up", "PULL_DOWN": "down"}}]
    rows += [
        fact("idiom:loader:pin_setup", {"name": "pin_setup", "form": "function", "args": args, "sets": {"pin.function": "gpio"}},
             [line(clock_c, 12), key("src:decl:loader-pin-setup", "pin_setup")], prov="engineer-confirmed"),
        fact("idiom:loader:PIN_ALT", {"name": "PIN_ALT", "form": "macro", "args": args[:2], "sets": {"pin.function": "alternate"}},
             [line(clock_c, 9)], prov="proposed"),
        use("loader", "pin", pa5, "function", "gpio", "idiom", setup, basis="inferred", prov="engineer-confirmed", premises=["idiom:loader:pin_setup"]),
        use("loader", "pin", pa5, "direction", "out", "idiom", setup, basis="inferred", prov="engineer-confirmed", premises=["idiom:loader:pin_setup"]),
        use("loader", "pin", pa5, "drive", "push-pull", "emulated-init", [key(lelf, "gpio_setup")], basis="inferred", prov="proposed"),
        gap(*slot("loader", "pin", pa5, "pull", "idiom"), "the pull argument is computed at run time", [clock_c, lelf]),
        use("loader", "pin", f"pin:{G0}:PB8", "function", "alternate", "idiom", [line(clock_c, 47), key(lelf, "gpio_setup")], basis="inferred",
            prov="proposed", premises=["idiom:loader:PIN_ALT"]),
        use("loader", "periph", tim3, "enabled", True, "init-code", [line(clock_c, 26), key(lelf, "clock_setup")]),
        gap(*slot("loader", "periph", tim3, "clock", "init-code"), "the clock tree is left at reset and no reset record is held", [lelf]),
    ]
    rows += [gap(*slot("loader", "pin", f"pin:{G0}:PB8", s, "idiom"), "PIN_ALT sets the function only", [clock_c, lelf])
             for s in ("direction", "drive", "pull")]
    for name in ("PB3", "PB4"):
        rows += untouched("loader", "pin", f"pin:{G0}:{name}", "init-code", [lelf])
    ioc, main_c, main_i = "src:fw:probe/probe.ioc", "src:fw:probe/Core/Src/main.c", "src:out:probe:main.i"
    init = lambda n: [line(main_c, n), key(main_i, "MX_GPIO_Init")]
    rows += [
        fact("sym:probe:PA5.GPIO_Label", {"name": "PA5.GPIO_Label", "value": "PROBE_LED", "origin": "ioc"}, [line(ioc, 88)]),
        fact("sym:probe:PA5.GPIO_PuPd", {"name": "PA5.GPIO_PuPd", "value": "GPIO_PULLUP", "origin": "ioc"}, [line(ioc, 89)]),
        fact(f"sym:probe:{st.esc(IOC_KEY)}", {"name": IOC_KEY, "value": "ADC_CHANNEL_0", "origin": "ioc"}, [line(ioc, 14)]),
        use("probe", "pin", pa5, "function", "gpio", "init-code", init(212), label="PROBE_LED"),
        use("probe", "pin", pa5, "direction", "out", "init-code", init(212)),
        use("probe", "pin", pa5, "drive", "push-pull", "init-code", init(213)),
        use("probe", "pin", pa5, "pull", "none", "init-code", init(214), stated=[{"by": "sym:probe:PA5.GPIO_PuPd", "value": "up"}]),
        use("probe", "pin", pa5, "speed", "low", "ioc", [line(ioc, 90)], basis="inferred", prov="proposed"),
    ]
    for name in ("PB3", "PB4", "PB8"):
        rows += untouched("probe", "pin", f"pin:{G0}:{name}", "init-code", [main_i, "src:out:probe:probe.elf"])
    rows += untouched("probe", "periph", tim3, "init-code", ["src:out:probe:probe.elf"])
    pins_h, pins_i, radio = "src:fw:radio/config/pins.h", "src:out:radio:pins.i", "src:out:radio:radio.out"
    wake, uarte = f"pin:{NRF}:P0.14", f"periph:{NRF}:UARTE0"
    rows += [
        fact("sym:radio:MAST_WAKE_PIN#radio/config/pins.h", {"name": "MAST_WAKE_PIN", "value": 14, "origin": "header-macro",
                                                             "unit": "radio/config/pins.h"}, [line(pins_h, 9), key(pins_i, "MAST_WAKE_PIN")]),
        fact("sym:radio:MAST_WAKE_PIN#radio/src/legacy.h", {"name": "MAST_WAKE_PIN", "value": 11, "origin": "header-macro",
                                                            "unit": "radio/src/legacy.h"}, [line("src:fw:radio/src/legacy.h", 4)]),
        fact("sym:radio:BOARD_MAST", {"name": "BOARD_MAST", "value": 1, "origin": "define"}, [line("src:fw:radio/Makefile", 31)]),
        use("radio", "pin", wake, "function", "gpio", "macro", [line(pins_h, 9), key(pins_i, "MAST_WAKE_PIN")], label="MAST_WAKE"),
        use("radio", "pin", wake, "direction", "in", "init-code", [key(radio, "mast_gpio_init")]),
        use("radio", "pin", wake, "drive", "none", "init-code", [key(radio, "mast_gpio_init")]),
        use("radio", "pin", wake, "pull", "down", "init-code", [key(radio, "mast_gpio_init")]),
        use("radio", "periph", uarte, "enabled", True, "init-code", [key(radio, "mast_uart_init")]),
        {**fact(*slot("radio", "periph", uarte, "clock", "init-code", "read"), []), "status": "na",
         "na": {"reason": "an nRF52 peripheral has no clock gate"}, "premises": [f"trait:{NRF}:no-peripheral-clock-gate"]},
    ]
    del rows[-1]["prov"], rows[-1]["cites"]
    rows += untouched("radio", "pin", f"pin:{NRF}:P0.17", "init-code", [radio])
    return rows


def code() -> list[dict]:
    beacon, elf = "src:fw:app/src/beacon.c", "src:out:app:zephyr/zephyr.elf"
    clock_c, main_c, pelf = "src:fw:loader/src/clock.c", "src:fw:probe/Core/Src/main.c", "src:out:probe:probe.elf"
    return [
        fact("unit:app:app/src/beacon.c", {"path": "app/src/beacon.c", "linked": True}, [key(elf, "app/src/beacon.c")]),
        fact("unit:app:app/src/sense.c", {"path": "app/src/sense.c", "linked": True}, [key(elf, "app/src/sense.c")]),
        fact("symb:app:beacon_start", {"name": "beacon_start", "type": "function", "addr": "0x08004a10", "size": 96, "section": ".text",
                                       "unit": "unit:app:app/src/beacon.c"}, [key(elf, "beacon_start"), line(beacon, 30)]),
        fact("symb:app:tick_handler#app/src/beacon.c", {"name": "tick_handler", "type": "function", "addr": "0x08004a70", "size": 20,
                                                        "unit": "unit:app:app/src/beacon.c"}, [key(elf, "tick_handler")]),
        fact("symb:app:tick_handler#app/src/sense.c", {"name": "tick_handler", "type": "function", "addr": "0x08004b00", "size": 28,
                                                       "unit": "unit:app:app/src/sense.c"}, [key(elf, "tick_handler")]),
        fact("const:app:BEACON_PRESCALER", {"name": "BEACON_PRESCALER", "value": 15999, "from": "macro", "expr": "(16000 - 1)"},
             [line(beacon, 12), key(elf, "BEACON_PRESCALER")]),
        fact("regop:app:beacon_start>TIM3.PSC", {"in": "symb:app:beacon_start", "on": "PSC", "type": "TIM", "periph": f"periph:{G0}:TIM3",
                                                 "reg": f"reg:{G0}:TIM3:PSC", "op": "write", "value": 15999, "expr": "BEACON_PRESCALER", "seq": 2},
             [line(beacon, 34)]),
        fact("call:app:beacon_start>gpio_pin_configure_dt", {"caller": "symb:app:beacon_start", "callee": "gpio_pin_configure_dt",
                                                             "args": ["&lamp", "GPIO_OUTPUT_INACTIVE"], "seq": 1}, [line(beacon, 32)]),
        fact("guard:app:beacon_start>return", {"in": "symb:app:beacon_start", "cond": "!device_is_ready(lamp.port)", "then": "return",
                                               "value": "-ENODEV", "seq": 0}, [line(beacon, 31)]),
        fact("symb:app:spare_table", {"name": "spare_table", "type": "object", "section": ".spare", "linked": False,
                                      "unit": "unit:app:app/src/beacon.c"}, [line(beacon, 14)]),
        fact(REMARK, {"text": REMARK_TEXT, "in": "symb:app:beacon_start", "quantities": [Q("2 Hz")],
                      "about": ["use:app:periph:TIM3#frequency"]}, [line(beacon, 27)]),
        fact("link:app:.noinit", {"name": ".noinit", "what": "section", "state": "kept", "addr": "0x20000400", "size": 64}, [key(elf, ".noinit")]),
        fact("unit:loader:loader/src/clock.c", {"path": "loader/src/clock.c", "linked": True}, [key("src:out:loader:loader.elf", "loader/src/clock.c")]),
        fact("symb:loader:clock_setup", {"name": "clock_setup", "type": "function", "unit": "unit:loader:loader/src/clock.c"},
             [key("src:out:loader:loader.elf", "clock_setup"), line(clock_c, 20)]),
        fact("regop:loader:clock_setup>RCC.APBENR1!1", {"in": "symb:loader:clock_setup", "on": "APBENR1", "periph": f"periph:{G0}:RCC",
                                                        "reg": f"reg:{G0}:RCC:APBENR1", "field": f"field:{G0}:RCC:APBENR1:TIM3EN", "op": "set"},
             [line(clock_c, 26)]),
        fact("symb:probe:MX_GPIO_Init", {"name": "MX_GPIO_Init", "type": "function"}, [key(pelf, "MX_GPIO_Init"), line(main_c, 204)]),
        fact("symb:probe:HAL_I2C_Init", {"name": "HAL_I2C_Init", "type": "function"}, [key(pelf, "HAL_I2C_Init")]),
        fact("regop:probe:HAL_I2C_Init>I2C.OAR1", {"in": "symb:probe:HAL_I2C_Init", "on": "OAR1", "type": "I2C", "via": "hi2c->Instance",
                                                   "op": "write", "expr": "(I2C_OAR1_OA1EN | hi2c->Init.OwnAddress1)"}, [key(pelf, "HAL_I2C_Init")]),
        fact("assign:probe:MX_GPIO_Init>GPIO_InitStruct.Pull", {"in": "symb:probe:MX_GPIO_Init", "target": "GPIO_InitStruct.Pull",
                                                                "value": "GPIO_NOPULL"}, [line(main_c, 214)]),
        fact("symb:radio:_ZN4Mast4wakeEv", {"name": "_ZN4Mast4wakeEv", "demangled": "Mast::wake()", "type": "function"},
             [key("src:out:radio:radio.out", "_ZN4Mast4wakeEv")]),
    ]


def product() -> list[dict]:
    prd = "brinewatch-prd"
    return [
        fact("req:REQ-7", {"text": "The beacon lamp flashes once every 2 s", "param": "lamp-period", "op": "equals", "quantity": Q("2 s"),
                           "about": ["grp:hull:lamp-drive"]}, [page(prd, 6)], prov="llm-verified"),
        fact("req:REQ-12", {"text": "The logger operates down to -50 degC", "param": "operating-temperature-min", "op": "at-most",
                            "quantity": Q("-50 degC")}, [page(prd, 9)], prov="llm-verified"),
        fact("feat:beacon", {"name": "Beacon lamp", "requirements": ["req:REQ-7"], "groups": ["grp:hull:lamp-drive"],
                             "code": ["unit:app:app/src/beacon.c"]}, [page(prd, 6)], prov="proposed"),
        fact("ifc:mast-link", {"name": "Mast link", "text": "one wake line from the hull to the mast", "about": ["net:hull:MAST_WAKE"]},
             [page(prd, 4)], prov="llm-verified"),
        fact("mode:deployed", {"name": "Deployed", "text": "logging, lamp flashing", "requirements": ["req:REQ-7"]}, [page(prd, 5)], prov="proposed"),
    ]


def knowledge() -> list[dict]:
    ds, t = "lps22hb-datasheet", "type:lps22hb"
    decl = [key("src:decl:bridges", "bridges")]
    return [
        fact(t, {"name": "LPS22HB", "mpn": ["LPS22HBTR"], "role": "pressure sensor"}, [page(ds, 1)], prov="llm-verified"),
        fact("limit:lps22hb:scl-frequency", {"of": t, "param": "SCL clock frequency", "max": Q("400 kHz"), "conditions": "fast mode"},
             [page(ds, 14, "Table 7")], prov="llm-verified"),
        fact("limit:lps22hb:operating-temperature", {"of": t, "param": "operating temperature", "min": Q("-40 degC"), "max": Q("85 degC")},
             [page(ds, 11, "Table 3")], prov="llm-verified"),
        fact("timing:lps22hb:boot-time", {"of": t, "param": "boot time", "max": Q("2.2 ms")}, [page(ds, 12)], prov="llm-verified"),
        fact("tpin:lps22hb:INT_DRDY", {"of": t, "name": "INT_DRDY", "numbers": ["7"], "function": "interrupt or data ready", "direction": "out",
                                       "active": "high"}, [page(ds, 9, "Table 2")], prov="llm-verified"),
        fact(f"tpin:lps22hb:{st.esc('CS#')}", {"of": t, "name": "CS#", "numbers": ["6"], "function": "chip select, tie high for I2C",
                                               "direction": "in", "active": "low"}, [page(ds, 9, "Table 2")], prov="llm-verified"),
        fact("treg:lps22hb:WHO_AM_I", {"of": t, "name": "WHO_AM_I", "address": "0x0f", "reset": "0xb1",
                                       "fields": {"ID": {"lsb": 0, "width": 8, "access": "r", "text": "device identity"}}}, [page(ds, 33)], prov="llm-verified"),
        fact("strap:lps22hb:sa0-low", {"of": t, "pin": "SDO/SA0", "condition": "tied to GND", "selects": {"i2c-address": "0x5c"}},
             [page(ds, 27)], prov="llm-verified"),
        fact("tpass:lps22hb:test-path", {"of": t, "from": "SCL", "to": "SDO/SA0", "when": "factory test mode"}, [page(ds, 27)], prov="proposed"),
        fact("quirk:lps22hb:one-shot-idle", {"of": t, "text": "ONE_SHOT reads 1 until the conversion ends"}, [page(ds, 36)], prov="proposed"),
        fact(f"formula:{G0}:timer-update-rate", {"of": f"chip:{G0}", "expr": "f = f_clk / ((PSC + 1) * (ARR + 1))",
                                                 "result": {"name": "f", "unit": "Hz"}, "vars": {"f_clk": "Hz", "PSC": "1", "ARR": "1"}},
             [page("stm32g0-family", 1, "timers")]),
        fact("std:iec-60529:ip67-immersion", {"standard": "IEC 60529", "text": "IPX7: immersion to 1 m for 30 min"}, [page("iec-60529", 21)],
             prov="llm-verified"),
        fact("says:brinewatch-prd:lamp-colour", {"text": "The beacon lamp is amber", "about": ["part:hull:D2"]}, [page("brinewatch-prd", 6)],
             prov="proposed"),
        fact("bridge:bus-speed-vs-device-limit",
             {"a": {"kind": "use", "where": {"v.aspect": "periph", "v.setting": "speed"}, "bind": {"$bus": "v.subject"}, "field": "v.quantity"},
              "via": [{"kind": "dev", "where": {"v.bus": {"var": "$bus"}}, "bind": {"$dev": "a"}},
                      {"kind": "rep", "where": {"v.dev": {"var": "$dev"}}, "bind": {"$part": "v.part"}},
                      {"kind": "part", "where": {"a": {"var": "$part"}, "v.fitted": True}, "bind": {"$type": "v.type"}}],
              "b": {"kind": "limit", "where": {"v.of": {"var": "$type"}, "v.param": {"re": "(?i)scl"}}, "field": "v.max"},
              "cmp": "at-most", "by": "engineer"}, decl, prov="engineer-declared"),
        fact("bridge:temperature-floor", {"a": {"kind": "limit", "a": "limit:lps22hb:operating-temperature", "field": "v.min"},
                                          "b": {"kind": "req", "a": "req:REQ-12", "field": "v.quantity"}, "cmp": "at-most", "needs_fitted": t,
                                          "by": "engineer"}, decl, prov="engineer-declared"),
        fact("bridge:lamp-rate-remark", {"a": {"kind": "remark", "a": REMARK, "field": "v.quantities.0"},
                                         "b": {"kind": "use", "a": "use:app:periph:TIM3#frequency", "field": "v.quantity"}, "cmp": "equals",
                                         "by": "engineer"}, decl, prov="engineer-declared"),
        fact("bridge:sense-line-is-configured",
             {"a": {"kind": "pad", "where": {"v.net": "net:hull:SENSE_INT", "v.part": "part:hull:U1"}, "bind": {"$pin": "v.chip_pin"},
                    "field": "v.chip_pin"},
              "b": {"kind": "use", "where": {"v.subject": {"var": "$pin"}, "v.setting": "function"}, "field": "v.value"},
              "cmp": "exists", "by": "llm", "verified_by": "llm-reviewer"}, [page(ds, 9, "Table 2")], prov="llm-verified"),
        fact("bridge:lamp-period-vs-requirement", {"a": {"kind": "sym", "a": "sym:app:CONFIG_BEACON_PERIOD_MS", "field": "v.quantity"},
                                                   "b": {"kind": "req", "a": "req:REQ-7", "field": "v.quantity"}, "cmp": "equals", "by": "llm"},
             [page("brinewatch-prd", 6)], prov="proposed"),
    ]


def identity(slug: str, binding_name: str, platform: dict, recipe: dict, **keys) -> dict:
    return {"image": slug, "binding": binding_name, "platform": platform, "toolchain": {"name": "arm-none-eabi-gcc", "version": "12.2.1"},
            "recipe": recipe, **keys}


def image(slug: str, role: str, target: str, chip: str, part: str, ident: dict, outputs: list[str], unbuilt: str | None = None) -> dict:
    docs = ["src:doc:hull-schematic-a", "src:doc:hull-bom-a", "src:doc:mast-schematic-a", "src:doc:lps22hb-datasheet",
            "src:doc:stm32g071-svd", "src:doc:stm32g071-datasheet", "src:doc:stm32g0-family", "src:doc:nrf52832-svd",
            "src:doc:brinewatch-prd", "src:doc:iec-60529"]
    row = {"id": f"img:{slug}", "name": slug, "role": role, "binding": ident["binding"], "platform": ident["platform"], "chip": f"chip:{chip}",
           "part": part, "target": target, "identity": ident, "ic": st.image_config_id(ident), "built": unbuilt is None, "outputs": outputs,
           "pairing": {"configs": list(CONFIGS), "default": BASE, "documents": docs, "prov": "engineer-declared",
                       "basis": {"by": "engineer", "on": "2031-03-04", "text": "every image runs on hull A and mast A, today's documents",
                                 "src": "src:decl:pairing"}}}
    if unbuilt:
        row["unbuilt"] = unbuilt
    return row


def images() -> list[dict]:
    zephyr = {"name": "zephyr", "version": "4.1.0", "root": "zephyr"}
    west = lambda app: {"by": "project", "steps": [f"west build -b brinewatch_hull {app}"]}
    zkeys = {"board": "brinewatch_hull", "revision": "A", "sysbuild": False, "overlays": [], "snippets": [], "defines": []}
    return [
        image("app", "application", "app", G0, "part:hull:U1", identity("app", "zephyr", zephyr, west("app"), conf=["app/prj.conf"], **zkeys),
              ["src:out:app:zephyr/zephyr.dts", "src:out:app:zephyr/.config", "src:out:app:zephyr/zephyr.elf"]),
        image("loader", "bootloader", "loader/Makefile", G0, "part:hull:U1",
              identity("loader", "cmsis", {"name": "cmsis-device-g0", "version": "1.4.3", "root": "fw"},
                       {"by": "atlas", "steps": ["make -C loader"], "reproduces": version("loader.elf as found")},
                       project="loader/Makefile", configuration="release", defines=[]), ["src:out:loader:loader.elf"]),
        image("probe", "factory-test", "probe/probe.ioc", G0, "part:hull:U1",
              identity("probe", "stm32cube", {"name": "STM32CubeG0", "version": "1.6.1", "root": "cubeg0"},
                       {"by": "project", "steps": ["headless IDE build of probe, configuration Debug"]},
                       project="probe/probe.ioc", configuration="Debug", defines=["USE_HAL_DRIVER"]),
              ["src:out:probe:probe.elf", "src:out:probe:main.i"]),
        image("radio", "application", "radio/Makefile", NRF, "part:mast:U1",
              identity("radio", "nrf5", {"name": "nRF5 SDK", "version": "17.1.0", "root": "nrf5-sdk"},
                       {"by": "project", "steps": ["make -C radio nrf52832_xxaa"]},
                       makefile="radio/Makefile", target="nrf52832_xxaa", defines=["BOARD_MAST"]),
              ["src:out:radio:radio.out", "src:out:radio:pins.i"]),
        image("demo", "demo", "demo", G0, "part:hull:U1", identity("demo", "zephyr", zephyr, west("demo"), conf=["demo/prj.conf"], **zkeys),
              [], unbuilt="the link fails at this commit: undefined reference to demo_main"),
    ]


def readers() -> list[dict]:
    rows = [{"name": f"binding.{b}", "version": "0.1.0", "code": version("reader " + b), "planes": ["binding", "code"]}
            for b in st.contract()["bindings"]]
    rows += [{"name": n, "version": "0.1.0", "code": version("reader " + n), "planes": [n],
              "imported": {**OLD_ATLAS, "from": f"embarch/atlas/{n}"}} for n in ("board", "silicon", "knowledge")]
    rows.append({"name": "bridges", "version": "0.1.0", "code": version("reader bridges"), "planes": ["knowledge"]})
    rows.append({"name": "product", "version": "0.1.0", "code": version("reader product"), "planes": ["product"]})
    return rows + [rules.reader()]


def roots(edited: bool, label: str) -> list[dict]:
    dirty = [{"path": "app/boards/brinewatch_hull.dts", "version": version(DTS + " edited")}] if edited else []
    return [{"name": "fw", "role": "firmware", "commit": commit_of(label), "dirty": dirty, "untracked": []},
            {"name": "zephyr", "role": "platform", "commit": commit_of("zephyr 4.1.0"), "dirty": [], "untracked": []},
            {"name": "cubeg0", "role": "sdk", "commit": commit_of("cubeg0 1.6.1"), "dirty": [], "untracked": []},
            {"name": "nrf5-sdk", "role": "sdk", "commit": None, "tree": version("nrf5 sdk tree"), "dirty": [], "untracked": []}]


def manifest(edited: bool, label: str = "head") -> dict:
    found = images()
    boards = [{"board": "hull", "revision": "A", "reworks": []}, {"board": "mast", "revision": "A", "reworks": []}]
    fixed = [{"board": "hull", "revision": "A", "reworks": ["rw:hull:lamp-swap"]}, boards[1]]
    state = roots(edited, label)
    hull, elf = ["src:doc:hull-schematic-a"], ["src:out:app:zephyr/zephyr.elf"]
    return {"contract": st.VERSION, "version": st.store_version(readers()), "project": NAME, "target": "product",
            "state": {"id": st.state_id(state, [i["ic"] for i in found]), "label": label, "roots": state},
            "images": found,
            "hardware": [{"id": BASE, "boards": boards, "variant": "default", "key": st.hardware_key(boards, "default")},
                         {"id": LAMPFIX, "boards": fixed, "variant": "default", "base": BASE, "key": st.hardware_key(fixed, "default")}],
            "readers": readers(),
            "coverage": [{"kind": "part", "of": "board:hull", "sources": hull}, {"kind": "pad", "of": "board:hull", "sources": hull},
                         {"kind": "bom", "of": "board:hull", "sources": ["src:doc:hull-bom-a"]},
                         {"kind": "call", "of": "img:app", "sources": elf}],
            "read": [{"kind": "part", "of": "board:hull", "records": 6}, {"kind": "pad", "of": "board:hull", "records": 17},
                     {"kind": "bom", "of": "board:hull", "records": 6}, {"kind": "call", "of": "img:app", "records": 1},
                     {"kind": "limit", "of": "src:doc:lps22hb-datasheet", "records": 2}, {"kind": "limit", "of": "src:doc:iec-60529", "records": 0}]}


COST = {"by": "the fixture's harness",
        "build": {"binding.zephyr": {"how": "measured", "seconds": 0.21, "tokens": 0, "llm_calls": 0},
                  "binding.cmsis": {"how": "measured", "seconds": 0.08, "tokens": 0, "llm_calls": 0},
                  "binding.stm32cube": {"how": "measured", "seconds": 0.07, "tokens": 0, "llm_calls": 0},
                  "binding.nrf5": {"how": "measured", "seconds": 0.05, "tokens": 0, "llm_calls": 0},
                  "rules": {"how": "measured", "seconds": 0.02, "tokens": 0, "llm_calls": 0},
                  "board": {"how": "imported"}, "silicon": {"how": "imported"}, "knowledge": {"how": "imported"},
                  "product": {"how": "not-measured"}, "bridges": {"how": "not-measured"}},
        "update": {"binding.zephyr": {"how": "measured", "seconds": 0.09, "tokens": 0, "llm_calls": 0}}}


def build_record(found: list[dict], folder: str) -> dict:
    return {"outputs": {s["id"]: {"raw": version(s["id"] + folder), "folder": folder} for s in found if s["kind"] == "output"}}


def parts(edited: bool = False, label: str = "head") -> tuple[dict, list[dict], list[dict]]:
    return manifest(edited, label), sources(edited), silicon() + board() + binding(edited) + code() + product() + knowledge()


def judged(m: dict, s: list[dict], facts: list[dict]) -> st.Store:
    return st.Store(m, s, facts, rules.run(st.Store(m, s, facts)))


def written(root: Path, m: dict, s: list[dict], facts: list[dict], findings: list[dict] | None = None, folder: str = BUILD_FOLDER) -> st.Store:
    found = rules.run(st.Store(m, s, facts)) if findings is None else findings
    st.write(root, m, s, facts, found, COST, build_record(s, folder))
    return st.Store.load(root)


def build(root: Path, edited: bool = False, label: str = "head", folder: str = BUILD_FOLDER) -> st.Store:
    return written(root, *parts(edited, label), folder=folder)


HEAD = commit_of("head")[:12]
EDIT = {"id": "bw-edit-1", "store": STORE_NAME, "paths": ["app/boards/brinewatch_hull.dts"],
        "versions": {DTS: version(DTS + " edited"), LAMP_SLICE: version(LAMP_SLICE + " edited"), I2C_SLICE: version(I2C_SLICE)},
        "new": [], "unseen": [], "updated": "../refreshed/product", "rebuilt": "../refreshed/product"}
QUESTIONS = [
    {"id": "bw-01", "q": "Which MCU pin does the firmware drive for the lamp, and which pin carries LAMP_EN on the hull?",
     "needs": [{"fact": "LAMP_EN is on PB4", "source": "hull-schematic-A.pdf p2", "plane": "board"},
               {"fact": "lamp_en is gpiob 3, active high", "source": "app/boards/brinewatch_hull.dts:41", "plane": "binding"}]},
    {"id": "bw-02", "q": "Can the loader leave PA5 floating while the pressure sensor boots?",
     "needs": [{"fact": "LPS22HB SCL is 400 kHz at most", "source": "lps22hb.pdf p14", "plane": "knowledge"},
               {"fact": "the loader's pull on PA5", "source": "loader/src/clock.c", "plane": "binding"},
               {"fact": "the beacon feature holds the lamp drive", "source": "brinewatch-prd.pdf p6", "plane": "product"}]},
    {"id": "bw-03", "q": "What reload does the watchdog take?",
     "needs": [{"fact": "CONTROL bit 1 selects the process stack", "source": "Arm v6-M (general knowledge)", "plane": "silicon"},
               {"fact": "the watchdog reload constant", "source": "app/src/wdt.c:14", "plane": "code"},
               {"fact": "R7 limits the lamp current", "source": "hull-schematic-A.pdf p3", "plane": "board"}]},
    {"id": "bw-04", "q": "Is the sensor's RES pin wired, and does the beacon code ever sleep?",
     "needs": [{"fact": "the sensor's RES pin is on no net", "source": "hull-schematic-A.pdf p3", "plane": "board"},
               {"fact": "no pad of U4 is on LAMP_EN", "source": "hull-schematic-A.pdf p3", "plane": "board"},
               {"fact": "the application never calls k_msleep", "source": "app/src/beacon.c", "plane": "code"}]},
]
NEED_PROBES = [
    {"id": "bw-01#0", "all": [{"kind": "pad", "a": "pad:hull:U1:*", "where": {"v.net": "net:hull:LAMP_EN", "v.name": "PB4"},
                               "cite": {"path": "hardware/hull-schematic-A.pdf", "page": 2}}]},
    {"id": "bw-01#1", "all": [{"kind": "node", "where": {"v.labels": {"has": "lamp_en"}}, "bind": {"$node": "a"}},
                              {"kind": "prop", "where": {"v.node": {"var": "$node"}, "v.name": "gpios"}, "bind": {"$pin": "v.refs.0"},
                               "cite": {"path": "app/boards/brinewatch_hull.dts", "key": "/leds/lamp_en:gpios"}},
                              {"kind": "pin", "where": {"a": {"var": "$pin"}, "v.name": "PB3"}},
                              {"kind": "use", "where": {"v.subject": {"var": "$pin"}, "v.setting": "active-level", "v.value": "high"}}]},
    {"id": "bw-02#0", "all": [{"kind": "type", "where": {"v.mpn": {"has": {"re": "^LPS22HB"}}}, "bind": {"$type": "a"}},
                              {"kind": "limit", "where": {"v.of": {"var": "$type"}, "v.param": {"re": "(?i)scl"}, "v.max": {"q": "400 kHz"}},
                               "cite": {"page": 14}}]},
    {"id": "bw-02#1", "all": [{"kind": "use", "a": "use:loader:pin:PA5#pull"}]},
    {"id": "bw-02#2", "all": [{"kind": "grp", "where": {"v.name": {"ci": "lamp drive"}}, "bind": {"$grp": "a"}},
                              {"kind": "feat", "where": {"v.groups": {"has": {"var": "$grp"}}}}]},
    {"id": "bw-03#0", "outside": {"reason": "general-knowledge", "text": "architecture knowledge, in no document the engineer supplied"}},
    {"id": "bw-03#1", "all": [{"kind": "const", "where": {"v.name": {"re": "^WDT_RELOAD"}}}]},
    {"id": "bw-04#0", "all": [{"kind": "pad", "a": "pad:hull:U4:6", "where": {"v.net": None}}]},
    {"id": "bw-04#1", "all": [{"kind": "part", "a": "part:hull:U4"}],
     "none": [{"kind": "pad", "a": "pad:hull:U4:*", "where": {"v.net": "net:hull:LAMP_EN"}}]},
    {"id": "bw-04#2", "none": [{"kind": "call", "of": "img:app", "where": {"v.callee": {"re": "^k_msleep"}}}]},
]
CASES = [
    {"id": "bw-C01", "pair": "schematic-firmware", "state": HEAD, "scored": True,
     "finding": "The firmware drives PB3 for the lamp; the hull puts LAMP_EN on PB4."},
    {"id": "bw-C02", "pair": "schematic-schematic", "state": HEAD, "scored": True, "finding": "R7 is 330 Ohm on the schematic and 470 Ohm on the BOM."},
    {"id": "bw-C03", "pair": "design-firmware", "state": HEAD, "scored": True, "finding": "The build flashes the lamp every 500 ms; the PRD asks for 2 s."},
    {"id": "bw-C04", "pair": "design-firmware", "state": HEAD, "scored": True,
     "finding": "The driver reads the sensor 1 ms after power-up; it boots in 2.2 ms."},
    {"id": "bw-C05", "pair": "design-schematic", "state": HEAD, "scored": True, "finding": "The lamp's colour is not the one the PRD names."},
    {"id": "bw-C06", "pair": "design-firmware", "state": HEAD, "scored": True,
     "finding": "The sensor bus runs at 1 MHz; the pressure sensor's SCL limit is 400 kHz."},
    {"id": "bw-C07", "pair": "schematic-schematic", "state": HEAD, "scored": True,
     "finding": "The BOM fits a boost converter, U9, that the schematic does not draw."},
    {"id": "bw-C08", "pair": "design-firmware", "state": HEAD, "scored": False, "finding": "A case the test pass left unscored."},
    {"id": "bw-C09", "pair": "schematic-firmware", "state": "0ddba11c0de5", "scored": True,
     "finding": "At an older commit the loader drove the lamp pin."},
]
CASE_PROBES = [
    {"id": "bw-C01", "rule": "pin-label-vs-net",
     "sides": [{"all": [{"kind": "use", "a": "use:app:pin:PB3#function"}]},
               {"all": [{"kind": "pad", "a": "pad:hull:U1:*", "where": {"v.net": "net:hull:LAMP_EN"}}]}]},
    {"id": "bw-C02", "rule": "bom-vs-schematic", "field": "value",
     "sides": [{"all": [{"kind": "part", "a": "part:hull:R7", "where": {"v.value": {"q": "330 Ohm"}}}]},
               {"all": [{"kind": "bom", "a": "bom:hull:R7", "where": {"v.value": {"q": "470 Ohm"}}}]}]},
    {"id": "bw-C03", "sides": [{"all": [{"kind": "sym", "a": "sym:app:CONFIG_BEACON_PERIOD_MS"}]},
                               {"all": [{"kind": "req", "where": {"v.param": "lamp-period"}}]}]},
    {"id": "bw-C04", "sides": [{"all": [{"kind": "timing", "where": {"v.param": {"re": "(?i)boot"}}}]},
                               {"all": [{"kind": "call", "where": {"v.callee": {"re": "^k_msleep"}}}]}]},
    {"id": "bw-C06", "rule": "bridge",
     "sides": [{"all": [{"kind": "use", "a": "use:app:periph:I2C1#speed"}]},
               {"all": [{"kind": "limit", "where": {"v.param": {"re": "(?i)scl"}, "v.max": {"q": "400 kHz"}}}]}]},
    {"id": "bw-C07", "rule": "bom-vs-schematic", "field": "present",
     "sides": [{"all": [{"kind": "bom", "a": "bom:hull:U9"}]}, {"none": [{"kind": "part", "a": "part:hull:U9"}]}]},
    {"id": "bw-C08", "sides": [{"all": [{"kind": "sym", "a": "sym:app:CONFIG_BEACON_PERIOD_MS"}]},
                               {"all": [{"kind": "req", "where": {"v.param": "lamp-period"}}]}]},
    {"id": "bw-C09", "sides": [{"all": [{"kind": "use", "a": "use:loader:pin:PB3#function"}]},
                               {"all": [{"kind": "pad", "a": "pad:hull:U1:*", "where": {"v.net": "net:hull:LAMP_EN"}}]}]},
]


def score_inputs(stores: dict[str, st.Store]) -> dict[str, list[dict]]:
    return {"needs.jsonl": QUESTIONS, "need-probes.jsonl": NEED_PROBES, "cases.jsonl": CASES, "case-probes.jsonl": CASE_PROBES,
            "edits.jsonl": [EDIT], "routing.jsonl": routing.route(stores, QUESTIONS, CASES, HEAD)}


def write_all(root: Path = ROOT) -> None:
    store = build(root / "stores" / STORE_NAME)
    build(root / "refreshed" / STORE_NAME, edited=True)
    (root / "score-inputs").mkdir(parents=True, exist_ok=True)
    for name, rows in score_inputs({STORE_NAME: store}).items():
        st.write_text(root / "score-inputs" / name, st.lines(rows))


def watched(store: st.Store) -> set[str]:
    """Lose, in turn, every fact of each kind a source held records of: the check must name it. Returns the kinds tried."""
    tried = set()
    for row in store.manifest["read"]:
        if not row["records"]:
            continue
        left = [f for f in store.facts if not (f["kind"] == row["kind"] and st.comes_from(store, f, row["of"]))]
        errors = st.check(st.Store(store.manifest, list(store.sources.values()), left, store.findings))
        assert f"read {row['kind']} of {row['of']}: the source held {row['records']} and the store holds none" in errors, row
        tried.add(row["kind"])
    return tried


if __name__ == "__main__":
    write_all()


def untype(elf: Path, name: str) -> None:
    """Take the type off a symbol of an ELF32 file, as an assembler leaves a label."""
    data = bytearray(elf.read_bytes())
    at, = struct.unpack_from("<I", data, 0x20)
    size, count = struct.unpack_from("<HH", data, 0x2E)
    rows = [struct.unpack_from("<IIIIIIIIII", data, at + k * size) for k in range(count)]
    table = next(r for r in rows if r[1] == 2)
    names = rows[table[6]][4]
    for entry in range(table[4], table[4] + table[5], 16):
        start = names + struct.unpack_from("<I", data, entry)[0]
        if data[start:data.index(0, start)].decode() == name:
            data[entry + 12] &= 0xF0
    elf.write_bytes(data)
