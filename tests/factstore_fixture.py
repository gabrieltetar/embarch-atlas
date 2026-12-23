from __future__ import annotations

from pathlib import Path

from embarch_atlas.factstore import rules
from embarch_atlas.factstore import store as st

NAME = "brinewatch"
ROOT = Path(__file__).resolve().parent / "fixtures" / "factstore" / NAME
G0 = "stm32g071"
NRF = "nrf52832"
DTS = "src:fw:app/boards/brinewatch_hull.dts"
LAMP_SLICE = DTS + "#lamp_en/gpios"
I2C_SLICE = DTS + "#i2c1/clock-frequency"
CONFIGS = ("hwc:hull-a", "hwc:hull-a-lampfix")
BASE, LAMPFIX = CONFIGS
ENGINEER = {"by": "engineer", "on": "2031-03-04", "text": "confirmed against the hull drawing"}
Q = st.quantity


def version(text: str) -> str:
    return st.digest("brinewatch fixture " + text)


def source(sid: str, kind: str, role: str, path: str | None = None, edit: str = "", **extra) -> dict:
    row = {"id": sid, "kind": kind, "role": role, "path": path or sid.split(":", 2)[2], "version": version(sid + edit)}
    row.update(extra)
    return row


def sources(edited: bool) -> list[dict]:
    e = " edited" if edited else ""
    rows = [
        source(DTS, "file", "dts", "app/boards/brinewatch_hull.dts", e),
        source(LAMP_SLICE, "file", "dts", "app/boards/brinewatch_hull.dts", e, slice_of=DTS),
        source(I2C_SLICE, "file", "dts", "app/boards/brinewatch_hull.dts", slice_of=DTS),
        source("src:fw:app/prj.conf", "file", "conf"),
        source("src:fw:app/src/beacon.c", "file", "tu"),
        source("src:fw:loader/src/clock.c", "file", "tu"),
        source("src:fw:probe/probe.ioc", "file", "ioc"),
        source("src:fw:probe/Core/Src/main.c", "file", "tu"),
        source("src:fw:radio/config/pins.h", "file", "header"),
        source("src:fw:radio/Makefile", "file", "makefile"),
        source("src:doc:hull-schematic-a", "document", "schematic", "hardware/hull-schematic-A.pdf", label="Rev A"),
        source("src:doc:hull-bom-a", "document", "bom", "hardware/hull-bom-A.csv", label="Rev A"),
        source("src:doc:mast-schematic-a", "document", "schematic", "hardware/mast-schematic-A.pdf", label="Rev A"),
        source("src:doc:lps22hb-datasheet", "document", "datasheet", "hardware/datasheets/lps22hb.pdf", label="Rev 7"),
        source("src:doc:stm32g071-svd", "document", "svd", "hardware/STM32G071.svd", label="1.4"),
        source("src:doc:stm32g071-datasheet", "document", "datasheet", "hardware/datasheets/stm32g071rb.pdf", label="Rev 9"),
        source("src:doc:stm32g0-family", "document", "family-table", "atlas/families/stm32g0.toml", label="3"),
        source("src:doc:nrf52832-svd", "document", "svd", "hardware/nrf52.svd", label="8.40"),
        source("src:doc:brinewatch-prd", "document", "prd", "hardware/brinewatch-prd.pdf", label="draft 5"),
        source("src:doc:iec-60529", "document", "standard", "hardware/standards/iec-60529.pdf", label="Ed. 2.2"),
        source("src:decl:pairing", "declaration", "pairing", "atlas/answers/pairing.toml"),
        source("src:decl:rework-lamp-swap", "declaration", "rework", "atlas/answers/rework-lamp-swap.toml"),
        source("src:decl:loader-pa5-direction", "declaration", "confirmation", "atlas/answers/loader-pa5-direction.toml"),
        source("src:decl:bridges", "declaration", "answer", "atlas/answers/bridges.toml"),
    ]
    by_id = {r["id"]: r for r in rows}
    sets = {"src:set:app:devicetree": ("devicetree", [DTS]), "src:set:app:config": ("config", ["src:fw:app/prj.conf"]),
            "src:set:app:all": ("all", [DTS, "src:fw:app/prj.conf", "src:fw:app/src/beacon.c"]),
            "src:set:loader:all": ("all", ["src:fw:loader/src/clock.c"]),
            "src:set:probe:all": ("all", ["src:fw:probe/probe.ioc", "src:fw:probe/Core/Src/main.c"]),
            "src:set:radio:all": ("all", ["src:fw:radio/config/pins.h", "src:fw:radio/Makefile"])}
    for sid, (role, members) in sets.items():
        row = {"id": sid, "kind": "set", "role": role, "path": f"the {role} inputs of {sid.split(':')[2]}", "members": members}
        row["version"] = st.set_version(by_id, row)
        rows.append(row)
        by_id[sid] = row
    outputs = [("src:out:app:zephyr/zephyr.dts", "compiled-devicetree", "src:set:app:devicetree"),
               ("src:out:app:zephyr/.config", "resolved-config", "src:set:app:config"),
               ("src:out:app:zephyr/zephyr.elf", "elf", "src:set:app:all"),
               ("src:out:loader:loader.elf", "elf", "src:set:loader:all"),
               ("src:out:probe:probe.elf", "elf", "src:set:probe:all"),
               ("src:out:radio:radio.out", "elf", "src:set:radio:all"),
               ("src:out:radio:pins.i", "preprocessed", "src:set:radio:all")]
    for sid, role, made_from in outputs:
        rows.append({"id": sid, "kind": "output", "role": role, "path": "build/" + sid.split(":", 2)[2].replace(":", "/"),
                     "from": made_from, "version": version(sid + by_id[made_from]["version"])})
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
        fact(f"{p}.I2C1", {"chip": c, "name": "I2C1", "type": "i2c", "base": "0x40005400"}, [key("src:doc:" + svd, "I2C1")]),
        fact(f"{p}.TIM3", {"chip": c, "name": "TIM3", "type": "timer", "base": "0x40000400"}, [key("src:doc:" + svd, "TIM3")]),
        fact(f"{p}.RCC", {"chip": c, "name": "RCC", "base": "0x40021000"}, [key("src:doc:" + svd, "RCC")]),
        fact(f"reg:{G0}.TIM3.PSC", {"periph": f"{p}.TIM3", "name": "PSC", "offset": "0x28", "width": 32}, [key("src:doc:" + svd, "TIM3.PSC")]),
        fact(f"reg:{G0}.TIM3.ARR", {"periph": f"{p}.TIM3", "name": "ARR", "offset": "0x2c", "width": 32}, [key("src:doc:" + svd, "TIM3.ARR")]),
        fact(f"reg:{G0}.RCC.APBENR1", {"periph": f"{p}.RCC", "name": "APBENR1", "offset": "0x3c", "reset": "0x0"},
             [key("src:doc:" + svd, "RCC.APBENR1")]),
        fact(f"field:{G0}.RCC.APBENR1.TIM3EN", {"reg": f"reg:{G0}.RCC.APBENR1", "name": "TIM3EN", "lsb": 1, "width": 1},
             [key("src:doc:" + svd, "RCC.APBENR1.TIM3EN")]),
        fact(f"gate:{G0}.TIM3", {"periph": f"{p}.TIM3", "field": f"field:{G0}.RCC.APBENR1.TIM3EN"}, [page(fam, 1, "gates")]),
        fact(f"irq:{G0}.TIM3", {"chip": c, "name": "TIM3", "number": 16, "periphs": [f"{p}.TIM3"]}, [key("src:doc:" + svd, "TIM3_TIM4")]),
        fact(f"clk:{G0}.HSI16", {"chip": c, "name": "HSI16", "role": "oscillator", "frequency": Q("16 MHz"), "sources": []}, [page(ds, 71, "Table 31")]),
        fact(f"clk:{G0}.SYSCLK", {"chip": c, "name": "SYSCLK", "role": "mux", "sources": [f"clk:{G0}.HSI16"]}, [page(fam, 1, "clocks")]),
        fact(f"trait:{G0}.exti-line-per-pin-number", {"chip": c, "text": "EXTI line n takes pin n of one port at a time"}, [page(fam, 1, "exti")]),
        fact(f"pinfn:{G0}.PB8.I2C1_SCL", {"pin": f"pin:{G0}.PB8", "signal": "I2C1_SCL", "periph": f"{p}.I2C1", "select": {"af": 6}},
             [page(ds, 46, "Table 14")]),
    ]
    for name, position in (("PA5", "22"), ("PB3", "55"), ("PB4", "56"), ("PB8", "61")):
        rows.append(fact(f"pin:{G0}.{name}", {"chip": c, "name": name, "position": {"LQFP64": position}}, [page(ds, 38, "Table 12")]))
    n = f"chip:{NRF}"
    rows.append(fact(n, {"part": "nRF52832-QFAA", "family": "nrf52", "vendor": "nordic", "core": "cortex-m4f"}, [key("src:doc:nrf52832-svd", "device")]))
    for name, position in (("P0.14", "17"), ("P0.17", "20")):
        rows.append(fact(f"pin:{NRF}.{name}", {"chip": n, "name": name, "position": {"QFN48": position}}, [key("src:doc:nrf52832-svd", "P0")]))
    return rows


def board() -> list[dict]:
    sch, bom, mast = "hull-schematic-a", "hull-bom-a", "mast-schematic-a"
    rows = [
        fact("board:hull", {"name": "Hull board", "revision": "A"}, [page(sch, 1)]),
        fact("board:mast", {"name": "Mast board", "revision": "A"}, [page(mast, 1)]),
        fact("part:hull:U1", {"ref": "U1", "mpn": "STM32G071RBT6", "fitted": True, "chip": f"chip:{G0}"}, [page(sch, 2)]),
        fact("part:hull:U4", {"ref": "U4", "mpn": "LPS22HBTR", "fitted": True, "type": "type:lps22hb"}, [page(sch, 3)]),
        fact("part:hull:R7", {"ref": "R7", "value": Q("330 Ohm"), "text": "330R 1%", "fitted": True}, [page(sch, 3)]),
        fact("part:hull:D2", {"ref": "D2", "text": "amber LED", "mpn": "LTST-C190KFKT", "fitted": True}, [page(sch, 3)]),
        fact("part:hull:J3", {"ref": "J3", "text": "6-way mast header", "fitted": True}, [page(sch, 4)]),
        fact("part:mast:U1", {"ref": "U1", "mpn": "nRF52832-QFAA", "fitted": True, "chip": f"chip:{NRF}"}, [page(mast, 2)]),
        fact("part:mast:J1", {"ref": "J1", "text": "6-way hull header", "fitted": True}, [page(mast, 2)]),
        fact("bom:hull:R7", {"ref": "R7", "value": Q("470 Ohm"), "text": "RES 470R 1% 0402", "fitted": True}, [line("src:doc:" + bom, 14)]),
        fact("bom:hull:U4", {"ref": "U4", "mpn": "LPS22HBTR", "fitted": True, "type": "type:lps22hb"}, [line("src:doc:" + bom, 9)]),
        fact("bom:hull:D2", {"ref": "D2", "mpn": "LTST-C190KFKT", "fitted": True}, [line("src:doc:" + bom, 11)]),
        fact("grp:hull:lamp-drive", {"name": "Lamp drive", "members": ["part:hull:R7", "part:hull:D2"], "purpose": "drives the beacon lamp"},
             [page(sch, 3)], prov="proposed"),
        fact("note:hull:lamp-current", {"text": "Lamp current 4 mA with R7 = 330R", "quantities": [Q("4 mA"), Q("330 Ohm")],
                                        "about": ["part:hull:R7"]}, [page(sch, 3)], prov="llm-verified"),
        fact("rw:hull:lamp-swap", {"revision": "A", "ops": [{"op": "swap", "pads": ["pad:hull:U1.55", "pad:hull:U1.56"]}], "confirmed": True},
             [key("src:decl:rework-lamp-swap", "lamp-swap")], prov="engineer-declared"),
        fact("mate:hull:J3.4", {"pad": "pad:hull:J3.4", "to": "pad:mast:J1.4"}, [page(sch, 4), page(mast, 2)]),
    ]
    for name, named, role in (("LAMP_EN", True, "signal"), ("SENSE_INT", True, "signal"), ("I2C1_SCL", True, "signal"),
                              ("MAST_WAKE", True, "signal"), ("3V3", True, "rail"), ("GND", True, "ground"), ("N$4", False, "signal")):
        v = {"name": name, "named": named, "role": role}
        if role == "rail":
            v["voltage"] = Q("3.3 V")
        rows.append(fact(f"net:hull:{name}", v, [page(sch, 3)]))
    for name in ("MAST_WAKE", "BEACON_LED"):
        rows.append(fact(f"net:mast:{name}", {"name": name, "named": True, "role": "signal"}, [page(mast, 2)]))
    pads = [("U1", "61", "PB8", "I2C1_SCL", 2), ("U4", "2", "SCL", "I2C1_SCL", 3), ("U4", "5", "SDO/SA0", "GND", 3),
            ("U4", "6", "RES", None, 3), ("U4", "7", "INT_DRDY", "SENSE_INT", 3), ("U4", "10", "VDD", "3V3", 3),
            ("R7", "1", None, "LAMP_EN", 3), ("R7", "2", None, "N$4", 3), ("D2", "1", "A", "N$4", 3), ("D2", "2", "K", "GND", 3),
            ("J3", "4", None, "MAST_WAKE", 4)]
    for ref, number, name, net, sheet in pads:
        v = {"part": f"part:hull:{ref}", "number": number, "name": name, "net": f"net:hull:{net}" if net else None}
        if ref == "U1":
            v["chip_pin"] = f"pin:{G0}.{name}"
        rows.append(fact(f"pad:hull:{ref}.{number}", v, [page(sch, sheet)]))
    swap = {BASE: (("55", "PB3", "SENSE_INT"), ("56", "PB4", "LAMP_EN")), LAMPFIX: (("55", "PB3", "LAMP_EN"), ("56", "PB4", "SENSE_INT"))}
    for config, pins in swap.items():
        for number, name, net in pins:
            reworked = config == LAMPFIX
            rows.append(fact(f"pad:hull:U1.{number}", {"part": "part:hull:U1", "number": number, "name": name, "net": f"net:hull:{net}",
                                                       "chip_pin": f"pin:{G0}.{name}"},
                             [page(sch, 2)] + ([key("src:decl:rework-lamp-swap", "lamp-swap")] if reworked else []),
                             prov="deterministic", configs=[config], **({"premises": ["rw:hull:lamp-swap"]} if reworked else {})))
    for number, name, net in (("17", "P0.14", "MAST_WAKE"), ("20", "P0.17", "BEACON_LED")):
        rows.append(fact(f"pad:mast:U1.{number}", {"part": "part:mast:U1", "number": number, "name": name, "net": f"net:mast:{net}",
                                                   "chip_pin": f"pin:{NRF}.{name}"}, [page(mast, 2)]))
    rows.append(fact("pad:mast:J1.4", {"part": "part:mast:J1", "number": "4", "name": None, "net": "net:mast:MAST_WAKE"}, [page(mast, 2)]))
    return rows


def use(image: str, aspect: str, subject: str, setting: str, value, how: str, cites: list[dict], basis: str = "read",
        prov: str = "deterministic", **extra) -> dict:
    v = {"aspect": aspect, "subject": subject, "setting": setting, "basis": basis, "how": how}
    if isinstance(value, dict) and st.is_quantity(value):
        v["quantity"] = value
    else:
        v["value"] = value
    label = extra.pop("label", None)
    if label:
        v["label"] = label
    return fact(f"use:{image}:{aspect}.{subject.partition('.')[2]}#{setting}", v, cites, prov=prov, **extra)


def binding(edited: bool) -> list[dict]:
    zdts, conf, elf = "src:out:app:zephyr/zephyr.dts", "src:out:app:zephyr/.config", "src:out:app:zephyr/zephyr.elf"
    lamp = f"pin:{G0}." + ("PB4" if edited else "PB3")
    lamp_cites = [line(LAMP_SLICE, 41), key(zdts, "/leds/lamp_en:gpios")]
    i2c_cites = [line(I2C_SLICE, 58), key(zdts, "/soc/i2c@40005400:clock-frequency")]
    sysclk, tim3, i2c1 = f"clk:{G0}.SYSCLK", f"periph:{G0}.TIM3", f"periph:{G0}.I2C1"
    rows = [
        fact("node:app:lamp_en", {"path": "/leds/lamp_en", "labels": ["lamp_en"], "compatible": [], "status": "okay"}, [key(zdts, "/leds/lamp_en")]),
        fact("node:app:i2c1", {"path": "/soc/i2c@40005400", "labels": ["i2c1"], "compatible": ["st,stm32-i2c-v2"], "status": "okay"},
             [key(zdts, "/soc/i2c@40005400")]),
        fact("node:app:baro", {"path": "/soc/i2c@40005400/lps22hb@5c", "labels": ["baro"], "compatible": ["st,lps22hb-press"],
                               "status": "okay", "parent": "node:app:i2c1"}, [key(zdts, "/soc/i2c@40005400/lps22hb@5c")]),
        fact("prop:app:lamp_en#gpios", {"node": "node:app:lamp_en", "name": "gpios", "value": [["&gpiob", 4 if edited else 3, "GPIO_ACTIVE_HIGH"]],
                                        "refs": [lamp]}, lamp_cites, deps=[LAMP_SLICE]),
        fact("prop:app:i2c1#clock-frequency", {"node": "node:app:i2c1", "name": "clock-frequency", "value": 1000000, "quantity": Q("1 MHz")},
             i2c_cites, deps=[I2C_SLICE]),
        fact("sym:app:CONFIG_BEACON_PERIOD_MS", {"name": "CONFIG_BEACON_PERIOD_MS", "value": 500, "origin": "kconfig", "quantity": Q("500 ms"),
                                                 "default": False}, [key(conf, "CONFIG_BEACON_PERIOD_MS"), line("src:fw:app/prj.conf", 12)]),
        fact("dev:app:baro", {"name": "baro", "driver": "st,lps22hb-press", "bus": i2c1, "address": "0x5c", "interrupts": [],
                              "represents": "part:hull:U4"}, [key(zdts, "/soc/i2c@40005400/lps22hb@5c")],
             premises=["node:app:baro", "part:hull:U4"]),
        use("app", "pin", lamp, "function", "gpio-out", "devicetree-property", lamp_cites, deps=[LAMP_SLICE], label="lamp_en"),
        use("app", "pin", lamp, "direction", "out", "devicetree-property", lamp_cites, deps=[LAMP_SLICE]),
        use("app", "pin", lamp, "drive", "push-pull", "devicetree-property", lamp_cites, deps=[LAMP_SLICE]),
        use("app", "pin", lamp, "pull", "none", "devicetree-property", lamp_cites, deps=[LAMP_SLICE]),
        use("app", "pin", lamp, "active-level", "high", "devicetree-property", lamp_cites, deps=[LAMP_SLICE]),
        use("app", "pin", f"pin:{G0}.PB8", "function", "alternate", "devicetree-property", [key(zdts, "/soc/pin-controller:i2c1_scl_pb8")]),
        use("app", "pin", f"pin:{G0}.PB8", "signal", "I2C1_SCL", "devicetree-property", [key(zdts, "/soc/pin-controller:i2c1_scl_pb8")]),
        use("app", "pin", f"pin:{G0}.PB8", "direction", "bidirectional", "devicetree-property", [key(zdts, "/soc/pin-controller:i2c1_scl_pb8")]),
        use("app", "pin", f"pin:{G0}.PB8", "drive", "open-drain", "devicetree-property", [key(zdts, "/soc/pin-controller:i2c1_scl_pb8")]),
        use("app", "pin", f"pin:{G0}.PB8", "pull", "up", "devicetree-property", [key(zdts, "/soc/pin-controller:i2c1_scl_pb8")]),
        use("app", "clock", sysclk, "source", f"clk:{G0}.HSI16", "devicetree-property", [key(zdts, "/soc/rcc:clocks")]),
        use("app", "clock", sysclk, "frequency", Q("16 MHz"), "devicetree-property", [key(zdts, "/soc/rcc:clock-frequency")]),
        use("app", "periph", i2c1, "enabled", True, "devicetree-property", [key(zdts, "/soc/i2c@40005400:status")]),
        use("app", "periph", i2c1, "clock", sysclk, "devicetree-property", [key(zdts, "/soc/i2c@40005400:clocks")]),
        use("app", "periph", i2c1, "speed", Q("1 MHz"), "devicetree-property", i2c_cites, deps=[I2C_SLICE]),
        use("app", "periph", tim3, "enabled", True, "build-output", [key(elf, "beacon_start")]),
        use("app", "periph", tim3, "clock", sysclk, "build-output", [key(elf, "beacon_start")]),
        use("app", "periph", tim3, "prescaler", 15999, "build-output", [key(elf, "BEACON_PRESCALER")]),
        use("app", "periph", tim3, "period", 1999, "build-output", [key(elf, "BEACON_PERIOD")]),
        use("app", "periph", tim3, "frequency", Q("0.5 Hz"), "build-output", [],
            premises=["use:app:periph.TIM3#prescaler", "use:app:periph.TIM3#period", "use:app:clock.SYSCLK#frequency"]),
        use("app", "irq", f"irq:{G0}.TIM3", "enabled", True, "build-output", [key(elf, "_irq_vector_table[16]")]),
        use("app", "irq", f"irq:{G0}.TIM3", "priority", 2, "build-output", [key(elf, "beacon_start")]),
    ]
    clock_c, lelf, pa5 = "src:fw:loader/src/clock.c", "src:out:loader:loader.elf", f"pin:{G0}.PA5"
    rows += [
        use("loader", "pin", pa5, "function", "gpio-out", "init-code", [line(clock_c, 44)], basis="inferred", prov="proposed"),
        use("loader", "pin", pa5, "direction", "out", "init-code", [line(clock_c, 44), key("src:decl:loader-pa5-direction", "PA5")],
            basis="inferred", prov="engineer-confirmed"),
        use("loader", "pin", pa5, "drive", "push-pull", "emulated-init", [key(lelf, "gpio_setup")], basis="inferred", prov="proposed"),
        gap("use:loader:pin.PA5#pull", {"aspect": "pin", "subject": pa5, "setting": "pull", "basis": "inferred", "how": "init-code"},
            "the pull register is written with a value computed at run time", [clock_c, lelf]),
    ]
    ioc, main_c = "src:fw:probe/probe.ioc", "src:fw:probe/Core/Src/main.c"
    rows += [
        fact("sym:probe:PA5.GPIO_Label", {"name": "PA5.GPIO_Label", "value": "PROBE_LED", "origin": "ioc"}, [line(ioc, 88)]),
        use("probe", "pin", pa5, "function", "gpio-out", "ioc", [line(ioc, 86), line(main_c, 212)], label="PROBE_LED"),
        use("probe", "pin", pa5, "direction", "out", "init-code", [line(main_c, 212)]),
        use("probe", "pin", pa5, "drive", "push-pull", "init-code", [line(main_c, 213)]),
        use("probe", "pin", pa5, "pull", "none", "init-code", [line(main_c, 214)]),
    ]
    pins_h, pins_i, wake = "src:fw:radio/config/pins.h", "src:out:radio:pins.i", f"pin:{NRF}.P0.14"
    rows += [
        fact("sym:radio:MAST_WAKE_PIN", {"name": "MAST_WAKE_PIN", "value": 14, "origin": "header-macro"}, [line(pins_h, 9), key(pins_i, "MAST_WAKE_PIN")]),
        fact("sym:radio:BOARD_MAST", {"name": "BOARD_MAST", "value": "1", "origin": "define"}, [line("src:fw:radio/Makefile", 31)]),
        use("radio", "pin", wake, "function", "gpio-in", "macro", [line(pins_h, 9), key(pins_i, "MAST_WAKE_PIN")], label="MAST_WAKE"),
        use("radio", "pin", wake, "direction", "in", "init-code", [key("src:out:radio:radio.out", "mast_gpio_init")]),
        use("radio", "pin", wake, "drive", "none", "init-code", [key("src:out:radio:radio.out", "mast_gpio_init")]),
        use("radio", "pin", wake, "pull", "down", "init-code", [key("src:out:radio:radio.out", "mast_gpio_init")]),
    ]
    return rows


def code() -> list[dict]:
    beacon, elf = "src:fw:app/src/beacon.c", "src:out:app:zephyr/zephyr.elf"
    clock_c, main_c = "src:fw:loader/src/clock.c", "src:fw:probe/Core/Src/main.c"
    return [
        fact("unit:app:app/src/beacon.c", {"path": "app/src/beacon.c", "linked": True}, [key(elf, "app/src/beacon.c")]),
        fact("symb:app:beacon_start", {"name": "beacon_start", "type": "function", "addr": "0x08004a10", "size": 96, "section": ".text",
                                       "unit": "unit:app:app/src/beacon.c"}, [key(elf, "beacon_start"), line(beacon, 30)]),
        fact("const:app:BEACON_PRESCALER", {"name": "BEACON_PRESCALER", "value": 15999, "from": "macro", "expr": "(16000 - 1)"},
             [line(beacon, 12), key(elf, "BEACON_PRESCALER")]),
        fact("regop:app:beacon_start#TIM3.PSC", {"in": "symb:app:beacon_start", "reg": f"reg:{G0}.TIM3.PSC", "op": "write", "value": 15999,
                                                 "expr": "BEACON_PRESCALER"}, [line(beacon, 34)]),
        fact("call:app:beacon_start>gpio_pin_configure_dt", {"caller": "symb:app:beacon_start", "callee": "gpio_pin_configure_dt",
                                                             "args": ["&lamp", "GPIO_OUTPUT_INACTIVE"]}, [line(beacon, 32)]),
        fact("remark:app:app/src/beacon.c#L27", {"text": "blink the lamp at 2 Hz", "quantities": [Q("2 Hz")],
                                                 "about": ["use:app:periph.TIM3#frequency"]}, [line(beacon, 27)]),
        fact("link:app:.noinit", {"name": ".noinit", "what": "section", "state": "kept", "addr": "0x20000400", "size": 64}, [key(elf, ".noinit")]),
        fact("unit:loader:loader/src/clock.c", {"path": "loader/src/clock.c", "linked": True}, [key("src:out:loader:loader.elf", "loader/src/clock.c")]),
        fact("symb:loader:clock_setup", {"name": "clock_setup", "type": "function", "unit": "unit:loader:loader/src/clock.c"},
             [key("src:out:loader:loader.elf", "clock_setup"), line(clock_c, 20)]),
        fact("regop:loader:clock_setup#RCC.APBENR1.TIM3EN", {"in": "symb:loader:clock_setup", "reg": f"reg:{G0}.RCC.APBENR1",
                                                             "field": f"field:{G0}.RCC.APBENR1.TIM3EN", "op": "set"}, [line(clock_c, 26)]),
        fact("symb:probe:MX_GPIO_Init", {"name": "MX_GPIO_Init", "type": "function"}, [key("src:out:probe:probe.elf", "MX_GPIO_Init"), line(main_c, 204)]),
        fact("assign:probe:MX_GPIO_Init#GPIO_InitStruct.Pull", {"in": "symb:probe:MX_GPIO_Init", "target": "GPIO_InitStruct.Pull",
                                                                "value": "GPIO_NOPULL"}, [line(main_c, 214)]),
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
        fact("treg:lps22hb:WHO_AM_I", {"of": t, "name": "WHO_AM_I", "address": "0x0f", "reset": "0xb1"}, [page(ds, 33)], prov="llm-verified"),
        fact("strap:lps22hb:sa0-low", {"of": t, "pin": "SDO/SA0", "condition": "tied to GND", "selects": {"i2c-address": "0x5c"}},
             [page(ds, 27)], prov="llm-verified"),
        fact("quirk:lps22hb:one-shot-idle", {"of": t, "text": "ONE_SHOT reads 1 until the conversion ends"}, [page(ds, 36)], prov="proposed"),
        fact(f"formula:{G0}:timer-update-rate", {"of": f"chip:{G0}", "expr": "f = f_clk / ((PSC + 1) * (ARR + 1))",
                                                 "result": {"name": "f", "unit": "Hz"}, "vars": {"f_clk": "Hz", "PSC": "1", "ARR": "1"}},
             [page("stm32g0-family", 1, "timers")]),
        fact("std:iec-60529:ip67-immersion", {"standard": "IEC 60529", "text": "IPX7: immersion to 1 m for 30 min"}, [page("iec-60529", 21)],
             prov="llm-verified"),
        fact("says:brinewatch-prd:lamp-colour", {"text": "The beacon lamp is amber", "about": ["part:hull:D2"]}, [page("brinewatch-prd", 6)],
             prov="proposed"),
        fact("bridge:i2c-speed-vs-baro", {"pair": "firmware-reference", "a": {"a": "prop:app:i2c1#clock-frequency", "field": "v.quantity"},
                                          "b": {"a": "limit:lps22hb:scl-frequency", "field": "v.max"}, "cmp": "at-most", "needs_fitted": t},
             decl, prov="engineer-declared"),
        fact("bridge:temperature-floor", {"pair": "design-schematic", "a": {"a": "limit:lps22hb:operating-temperature", "field": "v.min"},
                                          "b": {"a": "req:REQ-12", "field": "v.quantity"}, "cmp": "at-most", "needs_fitted": t},
             decl, prov="engineer-declared"),
        fact("bridge:lamp-rate-remark", {"pair": "firmware-firmware", "a": {"a": "remark:app:app/src/beacon.c#L27", "field": "v.quantities.0"},
                                         "b": {"a": "use:app:periph.TIM3#frequency", "field": "v.quantity"}, "cmp": "equals"},
             decl, prov="engineer-declared"),
        fact("bridge:lamp-period-vs-requirement", {"pair": "design-firmware", "a": {"a": "sym:app:CONFIG_BEACON_PERIOD_MS", "field": "v.quantity"},
                                                   "b": {"a": "req:REQ-7", "field": "v.quantity"}, "cmp": "equals"},
             [page("brinewatch-prd", 6)], prov="proposed"),
    ]


def image(slug: str, role: str, binding_name: str, platform: dict, chip: str, target: str, outputs: list[str], built: bool = True) -> dict:
    identity = {"image": slug, "binding": binding_name, "platform": platform, "target": target, "defines": [], "variant": "default"}
    docs = ["src:doc:hull-schematic-a", "src:doc:hull-bom-a", "src:doc:mast-schematic-a"]
    return {"id": f"img:{slug}", "name": slug, "role": role, "binding": binding_name, "platform": platform, "chip": f"chip:{chip}",
            "target": target, "identity": identity, "ic": st.image_config_id(identity), "built": built, "outputs": outputs,
            "pairing": {"configs": list(CONFIGS), "default": BASE, "documents": docs, "prov": "engineer-declared",
                        "basis": {"by": "engineer", "on": "2031-03-04", "text": "every image runs on hull A and mast A", "src": "src:decl:pairing"}}}


def manifest(edited: bool) -> dict:
    images = [
        image("app", "application", "zephyr", {"name": "zephyr", "version": "4.1.0"}, G0, "brinewatch_hull",
              ["src:out:app:zephyr/zephyr.dts", "src:out:app:zephyr/.config", "src:out:app:zephyr/zephyr.elf"]),
        image("loader", "bootloader", "cmsis", {"name": "cmsis-device-g0", "version": "1.4.3"}, G0, "loader/Makefile", ["src:out:loader:loader.elf"]),
        image("probe", "factory-test", "stm32cube", {"name": "STM32CubeG0", "version": "1.6.1"}, G0, "probe/probe.ioc", ["src:out:probe:probe.elf"]),
        image("radio", "application", "nrf5-sdk", {"name": "nRF5 SDK", "version": "17.1.0"}, NRF, "radio/Makefile",
              ["src:out:radio:radio.out", "src:out:radio:pins.i"]),
        image("demo", "demo", "zephyr", {"name": "zephyr", "version": "4.1.0"}, G0, "brinewatch_hull/demo", [], built=False),
    ]
    dirty = [{"path": "app/boards/brinewatch_hull.dts", "version": version(DTS + " edited")}] if edited else []
    commit = st.digest("brinewatch fixture commit")[:40]
    boards = [{"board": "hull", "revision": "A", "reworks": []}, {"board": "mast", "revision": "A", "reworks": []}]
    fixed = [{"board": "hull", "revision": "A", "reworks": ["rw:hull:lamp-swap"]}, boards[1]]
    return {"project": NAME, "target": "product",
            "state": {"id": st.state_id(commit, dirty, [i["ic"] for i in images]), "commit": commit, "dirty": dirty},
            "images": images,
            "hardware": [{"id": BASE, "boards": boards, "variant": "default", "primary": True, "key": st.hardware_key(boards, "default")},
                         {"id": LAMPFIX, "boards": fixed, "variant": "default", "primary": False, "base": BASE,
                          "key": st.hardware_key(fixed, "default")}],
            "readers": [{"name": n, "version": "0.1.0"} for n in ("binding.cmsis", "binding.nrf5-sdk", "binding.stm32cube", "binding.zephyr",
                                                                 "board", "knowledge", "product", "silicon")]}


def build(root: Path, edited: bool = False) -> st.Store:
    facts = silicon() + board() + binding(edited) + code() + product() + knowledge()
    m, s = manifest(edited), sources(edited)
    findings = rules.run(st.Store(m, s, facts))
    seconds = {"seconds": 0.41, "tokens": 0, "llm_calls": 0}
    st.write(root, m, s, facts, findings, {"build": seconds, "update": {"seconds": 0.09, "tokens": 0, "llm_calls": 0}})
    return st.Store.load(root)


EDIT = {"id": "bw-edit-1", "path": "app/boards/brinewatch_hull.dts",
        "versions": {DTS: version(DTS + " edited"), LAMP_SLICE: version(LAMP_SLICE + " edited"), I2C_SLICE: version(I2C_SLICE)},
        "stale": ["prop:app:lamp_en#gpios", "use:app:pin.PB3#function", "use:app:pin.PB3#active-level"],
        "fresh": ["prop:app:i2c1#clock-frequency", "use:app:periph.I2C1#speed", "sym:app:CONFIG_BEACON_PERIOD_MS", "part:hull:R7",
                  "use:radio:pin.P0.14#function"],
        "refreshed": {"prop:app:lamp_en#gpios": {"field": "v.refs", "equals": [f"pin:{G0}.PB4"]},
                      "use:app:pin.PB4#function": {"field": "v.value", "equals": "gpio-out"}}}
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
]
NEED_PROBES = [
    {"id": "bw-01#0", "all": [{"kind": "pad", "a": "pad:hull:U1.*", "where": {"v.net": "net:hull:LAMP_EN", "v.name": "PB4"},
                               "cite": {"path": "hardware/hull-schematic-A.pdf", "page": 2}}]},
    {"id": "bw-01#1", "all": [{"a": "prop:app:lamp_en#gpios", "where": {"v.refs": {"has": f"pin:{G0}.PB3"}},
                               "cite": {"path": "app/boards/brinewatch_hull.dts", "line": 41}},
                              {"a": "use:app:pin.PB3#active-level", "where": {"v.value": "high"}}]},
    {"id": "bw-02#0", "all": [{"a": "limit:lps22hb:scl-frequency", "where": {"v.max": {"q": "400 kHz"}}, "cite": {"page": 14}}]},
    {"id": "bw-02#1", "all": [{"a": "use:loader:pin.PA5#pull"}]},
    {"id": "bw-02#2", "all": [{"a": "feat:beacon", "where": {"v.groups": {"has": "grp:hull:lamp-drive"}}}]},
    {"id": "bw-03#0", "outside": "general architecture knowledge, in no document the engineer supplied"},
    {"id": "bw-03#1", "all": [{"kind": "const", "a": "const:app:WDT_RELOAD*"}]},
]
CASES = [
    {"id": "bw-C01", "pair": "schematic-firmware", "scored": True, "finding": "The firmware drives PB3 for the lamp; the hull puts LAMP_EN on PB4."},
    {"id": "bw-C02", "pair": "schematic-schematic", "scored": True, "finding": "R7 is 330 Ohm on the schematic and 470 Ohm on the BOM."},
    {"id": "bw-C03", "pair": "design-firmware", "scored": True, "finding": "The build flashes the lamp every 500 ms; the PRD asks for 2 s."},
    {"id": "bw-C04", "pair": "design-firmware", "scored": True, "finding": "The driver reads the sensor 1 ms after power-up; it boots in 2.2 ms."},
    {"id": "bw-C05", "pair": "design-schematic", "scored": True, "finding": "The lamp's colour is not the one the PRD names."},
]
CASE_PROBES = [
    {"id": "bw-C01", "sides": [{"all": [{"a": "use:app:pin.PB3#function"}]},
                               {"all": [{"kind": "pad", "a": "pad:hull:U1.*", "where": {"v.net": "net:hull:LAMP_EN"}}]}]},
    {"id": "bw-C02", "sides": [{"all": [{"a": "part:hull:R7", "where": {"v.value": {"q": "330 Ohm"}}}]},
                               {"all": [{"a": "bom:hull:R7", "where": {"v.value": {"q": "470 Ohm"}}}]}]},
    {"id": "bw-C03", "sides": [{"all": [{"a": "sym:app:CONFIG_BEACON_PERIOD_MS"}]}, {"all": [{"a": "req:REQ-7"}]}]},
    {"id": "bw-C04", "sides": [{"all": [{"a": "timing:lps22hb:boot-time"}]}, {"all": [{"kind": "call", "a": "call:app:*>k_msleep*"}]}]},
]
SCORE_INPUTS = {"needs.jsonl": QUESTIONS, "need-probes.jsonl": NEED_PROBES, "cases.jsonl": CASES, "case-probes.jsonl": CASE_PROBES,
                "edits.jsonl": [EDIT]}


def write_all(root: Path = ROOT) -> None:
    build(root / "store")
    build(root / "store-refreshed", edited=True)
    (root / "score-inputs").mkdir(parents=True, exist_ok=True)
    for name, rows in SCORE_INPUTS.items():
        (root / "score-inputs" / name).write_text(st.lines(rows))


if __name__ == "__main__":
    write_all()
