from __future__ import annotations

import json
import re
from pathlib import Path

from . import spec as S


def _json(p: Path):
    return json.loads(Path(p).read_text())


def _ohms(v: str) -> float:
    m = re.match(r"^([\d.]+)\s*([kM]?)Ω$", v)
    return float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6}[m.group(2)]


class View:
    def __init__(self, ad: Path, aid: str, fw: Path, dirty: Path | None = None):
        self.ad, self.aid, self.fw = Path(ad), aid, Path(fw)
        self.nl = {b: _json(self.ad / "boards" / b / "netlist.json") for b in S.BOARDS}
        at = self.ad / "atlases" / aid
        self.dt = _json(at / "dt.json")
        self.kc = _json(at / "kconfig.json")["symbols"]
        self.recs = {}
        for f in sorted((self.ad / "docs").glob("*/records/*.jsonl")):
            for line in f.read_text().splitlines():
                if line.strip():
                    r = json.loads(line)
                    self.recs[r["id"]] = r
        self.dirty_props: dict[tuple[str, str], int] = {}
        self.dirty_conf: dict[str, str] = {}
        if dirty:
            from .make import OVERLAY_FILE, PRJ_FILE, conf_values, prop_lines
            text = (Path(dirty) / OVERLAY_FILE).read_text()
            lines = text.splitlines()
            for (label, prop), n in prop_lines(text).items():
                m = re.search(r"<(\d+)>", lines[n - 1])
                if m:
                    self.dirty_props[(label, prop)] = int(m.group(1))
            self.dirty_conf = {k: v for k, (v, _) in conf_values((Path(dirty) / PRJ_FILE).read_text()).items()}

    def comp(self, board: str, ref: str) -> dict:
        return self.nl[board]["components"][ref]

    def net(self, board: str, ref: str, pin_name: str) -> str:
        for num, p in self.comp(board, ref)["pins"].items():
            if p["name"] == pin_name or num == pin_name:
                return p["net"]
        raise KeyError(f"{board}:{ref} has no pin {pin_name}")

    def pins_on(self, board: str, net: str) -> list[tuple[str, str]]:
        return [tuple(p.split("-", 1)) for p in self.nl[board]["nets"][net]["pins"]]

    def parts_on(self, board: str, net: str) -> list[str]:
        return sorted({r for r, _ in self.pins_on(board, net)})

    def across(self, board: str, net: str) -> tuple[str, str] | None:
        (ba, ra), (bb, rb) = S.MATE
        here, there = ((ba, ra), (bb, rb)) if board == ba else ((bb, rb), (ba, ra))
        for ref, num in self.pins_on(board, net):
            if ref == here[1]:
                return there[0], self.comp(there[0], there[1])["pins"][num]["net"]
        return None

    def conn_pin(self, board: str, net: str) -> str:
        ref = S.MATE[0][1] if board == S.MATE[0][0] else S.MATE[1][1]
        return next(num for r, num in self.pins_on(board, net) if r == ref)

    def mcu_pin(self, net: str) -> str:
        for ref, num in self.pins_on("main", net):
            if ref == "U1":
                return self.comp("main", "U1")["pins"][num]["name"].split("/")[0]
        raise KeyError(f"no MCU pin on {net}")

    def driver_of(self, board: str, net: str, pin_name: str) -> str:
        return next(r for r, num in self.pins_on(board, net) if self.comp(board, r)["pins"][num]["name"] == pin_name)

    def value(self, board: str, ref: str) -> str:
        return self.comp(board, ref)["value"]

    def node(self, label: str) -> dict:
        return next(n for n in self.dt["nodes"].values() if label in n["labels"])

    def prop(self, label: str, prop: str):
        if (label, prop) in self.dirty_props:
            return self.dirty_props[(label, prop)]
        return self.node(label)["props"][prop]["val"]

    def use(self, label: str, prop: str) -> dict:
        path = next(p for p, n in self.dt["nodes"].items() if label in n["labels"])
        return next(u for u in self.dt["uses"] if u["node"] == path and u["prop"] == prop)

    def config(self, name: str) -> int:
        if name in self.dirty_conf:
            return int(self.dirty_conf[name])
        return int(self.kc[name]["v"])

    def config_file(self, name: str) -> str | None:
        asg = self.kc[name].get("asg")
        return asg[-1][0].split(":", 1)[1] if asg else None

    def rec(self, rid: str) -> dict:
        return self.recs[rid]

    def lim(self, prefix: str, group: str, sym: str, key: str) -> float:
        return self.rec(f"{prefix}.{group}.{sym}")[key]

    def strap_addr(self, prefix: str, pin: str, net: str) -> str:
        cond = {"GND": f"{pin} = GND"}.get(net)
        for r in self.recs.values():
            if r["id"].startswith(f"{prefix}.strap.") and r["pin"] == pin:
                if cond and r["condition"] == cond:
                    return r["value"]
                if not cond and r["condition"].endswith(("VDDIO", "VDD")):
                    return r["value"]
        raise KeyError(pin)

    def ain_of(self, pin: str) -> str:
        q = next(r for r in self.recs.values() if r["id"].startswith("lmc5240.quirk.") and "AIN0 P0.02" in r["text"])
        return next(a for a, p in re.findall(r"(AIN\d) (P\d\.\d\d)", q["text"]) if p == pin)

    def edge_capable(self, pin: str) -> bool:
        q = next(r for r in self.recs.values() if r["id"].startswith("lmc5240.quirk.") and "has no GPIOTE" in r["text"])
        port = re.search(r"Port (P\d) has no GPIOTE", q["text"]).group(1)
        return not pin.startswith(port + ".")


def row(qid, kind, difficulty, q, typ, expect, truth, cites, leak="none", basis="computed", lookup=None, fresh=None):
    r = {"id": qid, "kind": kind, "difficulty": difficulty, "q": q, "type": typ, "expect": expect, "truth": truth,
         "cites": cites, "basis": basis, "bench": None, "leak": leak}
    if lookup:
        r["lookup"] = lookup
    if fresh:
        r["fresh"] = fresh
    return r


def led_current_ma(v: View, rset: float | None = None) -> float:
    vfb = v.lim("lxb6120", "ec", "VFB", "typ")
    if rset is None:
        fb = v.net("main", "U5", "FB")
        rset = _ohms(v.value("main", next(x for x in v.parts_on("main", fb) if x.startswith("R"))))
    return vfb / rset


def golden(v: View) -> list[dict]:
    out = []
    als_vdd = v.net("head", "U1", "VDD")
    _, main_sns = v.across("head", als_vdd)
    switch = v.driver_of("main", main_sns, "VOUT")
    en_net = v.net("main", switch, "EN")
    out.append(row("lumen-power-01", "supply", "hard",
                   "Which part switches the supply of the head board's ambient light sensor, and which MCU pin enables that supply? "
                   "Give the part as board:ref.",
                   "map", {"switch": switch, "enable_pin": v.mcu_pin(en_net)},
                   f"head:U1 VDD on {als_vdd}, through J1/J5 to main:{main_sns}, the output of main:{switch} (load switch), "
                   f"enabled by {en_net} from {v.mcu_pin(en_net)}",
                   ["lumen-head p2 U1 [text]", "lumen-main p5 J5 [text]", "lumen-main p4 U8 [text]", "lumen-main p2 U1 [text]"],
                   lookup={"tool": "card", "args": {"address": "hw:head:U1"}}))
    vin = v.net("main", "U5", "VIN")
    out.append(row("lumen-power-02", "supply", "medium",
                   "Which net feeds the LED driver's input, and what is the lowest input voltage the driver is specified for, in volts?",
                   "map", {"net": vin, "vin_min_v": v.lim("lxb6120", "recommended", "VIN", "min")},
                   f"{vin}; the LXB6120's recommended VIN is 2.7 V minimum",
                   ["lumen-main p3 U5 [text]", "lxb6120 p3 [text]"]))
    fg = v.net("main", "U3", "VDD")
    out.append(row("lumen-power-03", "supply", "medium",
                   "Does the fuel gauge stay powered when the 3.3 V buck-boost is off?",
                   "bool", {"value": fg != v.net("main", "U4", "VOUT")},
                   f"yes: U3 VDD is on {fg}, the cell, not on the buck-boost's 3V3",
                   ["lumen-main p1 U3 [text]", "lumen-main p1 U4 [text]"]))
    ma = led_current_ma(v)
    out.append(row("lumen-power-04", "circuit-purpose", "hard",
                   "What LED string current, in mA, does the hardware set?",
                   "number", {"value": round(ma, 1), "unit": "mA", "tol_pct": 2},
                   f"VFB 200 mV over R15 {v.value('main', 'R15')} = {ma:.1f} mA",
                   ["lxb6120 p4 VFB [text]", "lxb6120 p5 ILED = VFB / RSET [text]", "lumen-main p3 R15 [text]"]))
    bb_in = v.net("main", "U4", "VIN")
    out.append(row("lumen-power-05", "supply", "medium",
                   "Which net does the 3.3 V buck-boost take its input from, and which part sources that net? Give the part as board:ref.",
                   "map", {"input_net": bb_in, "source_part": v.driver_of("main", bb_in, "SYS")},
                   f"{bb_in}, from the charger U2's SYS pin", ["lumen-main p1 U4 [text]", "lumen-main p1 U2 [text]"]))
    fed = sorted({f"{b}:{r}" for b, net in (("main", main_sns), ("head", als_vdd))
                 for r, num in v.pins_on(b, net)
                 if v.comp(b, r)["pins"][num]["name"] in ("VDD", "VDDIO") and r != switch})
    out.append(row("lumen-power-06", "cross-board", "hard",
                   "Which parts lose power when SNS_EN is low? List every part whose supply pin is on the switched rail, as board:ref.",
                   "set", {"require": fed, "forbid": ["main:U1", "main:U6"]},
                   f"{', '.join(fed)}: the IMU on the main board and the ambient light sensor on the head board",
                   ["lumen-main p4 U8 U7 [text]", "lumen-head p2 U1 [text]"]))
    tps = [f"{b}:{r}" for b, net in (("main", main_sns), ("head", als_vdd)) for r in v.parts_on(b, net) if r.startswith("TP")]
    out.append(row("lumen-probe-01", "cross-board", "hard",
                   "Which test point sits on the IMU's supply net? Give it as board:ref.",
                   "string", {"accept": [r"(?i)\bhead\b.*\bTP1\b", r"(?i)\bTP1\b.*\bhead\b"], "reject": [r"(?i)\bTP3\b"]},
                   f"{tps[0]}: the IMU's 3V3_SNS has no test point on the main board; the head board's TP1 is on it across J5/J1",
                   ["lumen-main p4 U7 [text]", "lumen-head p2 TP1 [text]"]))
    assert tps == ["head:TP1"]
    vled = v.net("main", "U5", "OVP")
    tp4 = [r for r in v.parts_on("main", vled) if r.startswith("TP")]
    out.append(row("lumen-probe-02", "pin-net", "easy",
                   "Which test point lets you probe the LED driver's output voltage?",
                   "string", {"accept": [rf"\b{tp4[0]}\b"]}, f"{tp4[0]} on {vled}", ["lumen-main p5 TP4 [text]"]))
    pg = v.net("main", "U4", "PG")
    pu = [r for r in v.parts_on("main", pg) if r.startswith("R")][0]
    out.append(row("lumen-probe-03", "pin-net", "medium",
                   "Which test point shows the 3.3 V buck-boost's power-good, and what is the value of the resistor that pulls it up, in ohms?",
                   "map", {"test_point": [r for r in v.parts_on("main", pg) if r.startswith("TP")][0], "pullup_ohms": _ohms(v.value("main", pu))},
                   f"TP2 on {pg}, pulled up by {pu} {v.value('main', pu)}", ["lumen-main p1 U4 R4 [text]", "lumen-main p5 TP2 [text]"]))
    out.append(row("lumen-probe-04", "pin-net", "easy",
                   "Which pin number of the debug header J3 carries the target voltage reference, and which net is it?",
                   "map", {"header_pin": 1, "net": v.net("main", "J3", "VTREF")}, "J3 pin 1 VTREF, on 3V3",
                   ["lumen-main p2 J3 [text]"]))
    als_int = v.net("head", "U1", "INT")
    _, als_int_main = v.across("head", als_int)
    out.append(row("lumen-signal-01", "cross-board", "medium",
                   "Which MCU pin receives the ambient light sensor's interrupt?",
                   "pin", {"pins": [v.mcu_pin(als_int_main)]},
                   f"head:U1 INT on {als_int}, J1-7 to J5-7, main {als_int_main} to {v.mcu_pin(als_int_main)}",
                   ["lumen-head p2 U1 [text]", "lumen-main p2 U1 [text]"]))
    k = v.net("head", "D3", "K")
    _, kmain = v.across("head", k)
    out.append(row("lumen-signal-02", "cross-board", "medium",
                   "On the main board, which net does the head board's LED string cathode return to?",
                   "net", {"nets": [kmain]}, f"head {k} via J1-2/J5-2 to main {kmain}, the top of R15 and U5 FB",
                   ["lumen-head p1 D3 J1 [text]", "lumen-main p5 J5 [text]"]))
    ntc = v.net("head", "RT1", "1")
    _, ntc_main = v.across("head", ntc)
    ntc_pin = v.mcu_pin(ntc_main)
    out.append(row("lumen-signal-03", "cross-board", "medium",
                   "Which MCU pin reads the head board's NTC, and which ADC input is that pin?",
                   "map", {"pin": ntc_pin, "adc_input": v.ain_of(ntc_pin)},
                   f"{ntc} via J1-8/J5-8 to {ntc_pin}, which is {v.ain_of(ntc_pin)}",
                   ["lumen-head p2 RT1 [text]", "lmc5240 p6 [text]"]))
    out.append(row("lumen-signal-04", "pin-net", "easy",
                   "Which MCU pin drives the LED driver's dimming input?",
                   "pin", {"pins": [v.mcu_pin(v.net("main", "U5", "DIM"))]}, "LED_PWM on P1.08 to U5 DIM",
                   ["lumen-main p3 U5 [text]", "lumen-main p2 U1 [text]"]))
    cs = v.net("main", "U6", "CS#")
    cs_pu = [r for r in v.parts_on("main", cs) if r.startswith("R")][0]
    out.append(row("lumen-signal-05", "pin-net", "medium",
                   "Which MCU pin is the flash's chip select, and which resistor (reference) pulls that line up?",
                   "map", {"pin": v.mcu_pin(cs), "pullup_ref": cs_pu}, f"{v.mcu_pin(cs)} on {cs}, pulled up by {cs_pu}",
                   ["lumen-main p4 U6 R16 [text]"]))
    out.append(row("lumen-signal-06", "cross-board", "easy",
                   "Which pin of the main board's connector J5 carries the head board's NTC signal? Give pin_number as a number.",
                   "map", {"connector": "J5", "pin_number": int(v.conn_pin("main", ntc_main))},
                   f"J5-{v.conn_pin('main', ntc_main)}, {ntc_main}", ["lumen-main p5 J5 [text]"]))
    imu_int = v.net("main", "U7", "INT1")
    imu_pin = v.mcu_pin(imu_int)
    out.append(row("lumen-interrupt-01", "datasheet", "hard",
                   "Can the IMU's INT1 line raise an edge interrupt on the MCU pin it is wired to?",
                   "bool", {"value": v.edge_capable(imu_pin)},
                   f"no: INT1 reaches {imu_pin}, and port P2 has no GPIOTE channel", ["lumen-main p4 U7 [text]", "lmc5240 p5 [text]"]))
    chg_int = v.net("main", "U2", "INT")
    chg_pin = v.mcu_pin(chg_int)
    resist = [r for r in v.parts_on("main", chg_int) if r.startswith("R")]
    flags = v.use("charger", "int-gpios").get("flags", "")
    out.append(row("lumen-interrupt-02", "dt-kconfig", "hard",
                   "Which MCU pin carries the charger's interrupt, and is that line pulled up, by a resistor on the board or by the devicetree's GPIO flags?",
                   "map", {"pin": chg_pin, "pulled_up": bool(resist) or "PULL_UP" in flags},
                   f"{chg_pin}; no resistor on {chg_int} and the devicetree asks only for {flags}: nothing pulls the open-drain INT up",
                   ["lumen-main p1 U2 [text]", "fw boards/lumen/lumen.dts charger int-gpios [source]", "chg4057 p2 [text]"]))
    irq = sorted(u["pin"] for u in v.dt["uses"] if u["prop"] in S.INTERRUPT_PROPS and not v.edge_capable(u["pin"]))
    out.append(row("lumen-interrupt-03", "dt-kconfig", "hard",
                   "Which MCU pins that the devicetree configures as interrupt inputs cannot raise an edge interrupt?",
                   "set", {"exact": irq}, f"{', '.join(irq)} (port P2 has no GPIOTE)",
                   ["fw boards/lumen/lumen.dts [source]", "lmc5240 p5 [text]"]))
    fga = v.net("main", "U3", "ALRT")
    fga_pu = [r for r in v.parts_on("main", fga) if r.startswith("R")][0]
    out.append(row("lumen-interrupt-04", "pin-net", "medium",
                   "Is the fuel gauge's alert output wired to the MCU? Give the MCU pin and the value of its pull-up resistor in ohms.",
                   "map", {"pin": v.mcu_pin(fga), "pullup_ohms": _ohms(v.value("main", fga_pu))},
                   f"yes: {fga} to {v.mcu_pin(fga)}, pulled up by {fga_pu} {v.value('main', fga_pu)}",
                   ["lumen-main p1 U3 R8 [text]"]))
    riset = _ohms(v.value("main", [r for r in v.parts_on("main", v.net("main", "U2", "ISET")) if r != "U2"][0]))
    ichg_max_ma = v.lim("chg4057", "ec", "KISET", "typ") / riset * 1000
    dt_ichg = v.prop("charger", "constant-charge-current-microamp") / 1000
    out.append(row("lumen-limit-01", "dt-kconfig", "hard",
                   "Does the devicetree's constant-charge current fit within the maximum the charger's ISET resistor allows?",
                   "bool", {"value": dt_ichg <= ichg_max_ma},
                   f"yes: {dt_ichg:.0f} mA against 1000 V / {riset:.0f} Ω = {ichg_max_ma:.0f} mA",
                   ["fw boards/lumen/lumen.dts [source]", "chg4057 p5 [text]", "lumen-main p1 R3 [text]"]))
    if_max = v.lim("lhw3535", "abs", "IF", "max")
    out.append(row("lumen-limit-02", "datasheet", "medium",
                   "Is the LED string current the hardware sets within the white LEDs' maximum forward current?",
                   "bool", {"value": ma <= if_max}, f"yes: {ma:.0f} mA against {if_max} mA",
                   ["lxb6120 p5 [text]", "lumen-main p3 R15 [text]", "lhw3535 p2 [text]"]))
    vchg = v.prop("charger", "constant-charge-voltage-max-microvolt") / 1e6
    cell = v.lim("lc1200", "recommended", "VCHG", "max")
    out.append(row("lumen-limit-03", "dt-kconfig", "hard",
                   "Is the devicetree's charge voltage within the battery cell's maximum charge voltage?",
                   "bool", {"value": vchg <= cell},
                   f"no: the app overlay sets {vchg:.2f} V, over the cell's {cell:.2f} V (the board file's 4.20 V is overridden)",
                   ["fw app/boards/lumen.overlay [source]", "lc1200 p1 [text]"], leak="repo-contradicts"))
    spi = v.prop("flash0", "spi-max-frequency") / 1e6
    fr = v.lim("nf25q32", "ec", "fR", "max")
    out.append(row("lumen-limit-04", "datasheet", "medium",
                   "Is the flash node's SPI clock within the flash's maximum clock for the plain Read Data (03h) command?",
                   "bool", {"value": spi <= fr}, f"yes: {spi:.0f} MHz against {fr} MHz", ["fw boards/lumen/lumen.dts [source]", "nf25q32 p4 [text]"]))
    low = v.config("LUMEN_LOW_BATT_MV")
    cut = v.lim("lc1200", "recommended", "VCUT", "min") * 1000
    out.append(row("lumen-limit-05", "dt-kconfig", "medium",
                   "What is the firmware's low-battery threshold in mV, and is it above the battery cell's discharge cut-off voltage?",
                   "map", {"threshold_mv": low, "above_cutoff": low > cut}, f"{low} mV, above the cell's {cut:.0f} mV cut-off",
                   ["fw app/prj.conf [config]", "lc1200 p1 [text]"]))
    out.append(row("lumen-limit-06", "datasheet", "medium",
                   "Worst case, how long can one 64 KB block erase in the logs partition take, in ms?",
                   "number", {"value": v.lim("nf25q32", "ec", "tBE", "max"), "unit": "ms", "tol_pct": 0},
                   "2000 ms: the logs partition is on the NF25Q32, tBE max", ["fw boards/lumen/lumen.dts [source]", "nf25q32 p5 [text]"]))
    ton = v.lim("lsw801", "ec", "tON", "max")
    tpu = v.lim("als17", "ec", "tPU", "min")
    delay_ms = v.prop("sns_switch", "startup-delay-us") / 1000
    out.append(row("lumen-limit-07", "dt-kconfig", "hard",
                   "Does the devicetree's startup delay for the sensor switch cover the switch's worst-case turn-on time plus the ambient light sensor's power-up wait?",
                   "bool", {"value": delay_ms >= ton + tpu},
                   f"no: {delay_ms:g} ms against {ton} ms + {tpu} ms = {ton + tpu:g} ms",
                   ["fw app/boards/lumen.overlay [source]", "lsw801 p3 [text]", "als17 p4 [text]"]))
    i2c = v.prop("i2c1", "clock-frequency") / 1000
    fscl = v.lim("als17", "i2c", "fSCL", "max")
    out.append(row("lumen-limit-08", "dt-kconfig", "medium",
                   "Is the I2C bus clock the devicetree sets within the ambient light sensor's maximum I2C clock?",
                   "bool", {"value": i2c <= fscl}, f"yes: {i2c:.0f} kHz against {fscl} kHz",
                   ["fw boards/lumen/lumen.dts [source]", "als17 p4 [text]"]))
    fg_bus = v.dt["nodes"][v.dt["nodes"][next(p for p, n in v.dt["nodes"].items() if "fuel_gauge" in n["labels"])]["parent"]]
    inst = {S.SOC[l][2]: S.SOC[l][4] for l in S.SOC}[fg_bus["regs"][0][0]]
    freq = v.rec(f"lmc5240.register.{inst}_FREQUENCY")["addr"]
    out.append(row("lumen-register-01", "datasheet", "hard",
                   "What is the absolute address of the FREQUENCY register of the I2C controller the fuel gauge sits on?",
                   "string", {"accept": [freq], "reject": ["0x40005524"]},
                   f"the fuel gauge is on i2c1 at 0x40004000, which is {inst}; {inst}.FREQUENCY is {freq}",
                   ["fw boards/lumen/lumen.dts [source]", "lmc5240 p7 p8 [text]"]))
    imu_reg = hex(v.prop("imu", "reg")[0])
    out.append(row("lumen-register-02", "datasheet", "medium",
                   "At which I2C address does the devicetree place the IMU, and what should its WHO_AM_I register read?",
                   "map", {"address": imu_reg, "who_am_i": v.rec("imx330.register.WHO_AM_I")["reset"]},
                   f"{imu_reg}; WHO_AM_I (0x0F) reads 0x3A", ["fw boards/lumen/lumen.dts [source]", "imx330 p5 [text]"]))
    odr = v.prop("imu", "odr-hz")
    code = next(k for k, val in v.rec("imx330.field.CTRL_REG1.ODR")["enum"].items() if val == f"{odr} Hz")
    out.append(row("lumen-register-03", "datasheet", "medium",
                   "Which value must the IMU's CTRL_REG1 ODR field carry for the output data rate the devicetree asks for? Give the 4-bit field in binary.",
                   "string", {"accept": [rf"(?i)\b(0b)?{code[2:]}\b", r"(?i)\b0x5\b"]},
                   f"odr-hz {odr} -> ODR {code}", ["fw app/boards/lumen.overlay [source]", "imx330 p5 [text]"]))
    lsb = v.lim("fga210", "register", "VCELL_LSB", "typ")
    out.append(row("lumen-register-04", "datasheet", "easy",
                   "The fuel gauge's VCELL register reads 0xB400. What cell voltage is that, in mV?",
                   "number", {"value": round(0xB400 * lsb / 1000, 1), "unit": "mV", "tol_pct": 0.5},
                   f"0xB400 = 46080 x {lsb} uV = 3600 mV", ["fga210 p4 [text]"]))
    step = 20
    ichg_code = int(dt_ichg / step)
    out.append(row("lumen-register-05", "datasheet", "hard",
                   "Which ICHG code in the charger's CHG_CTRL register gives the devicetree's constant-charge current? Give it in decimal.",
                   "string", {"accept": [rf"\b{ichg_code}\b", rf"(?i)\b{hex(ichg_code)}\b"], "reject": [r"(?i)\b0x25\b"]},
                   f"{dt_ichg:.0f} mA / 20 mA = {ichg_code}", ["fw boards/lumen/lumen.dts [source]", "chg4057 p6 [text]"]))
    blink = v.config("LUMEN_BLINK_PERIOD_MS")
    out.append(row("lumen-config-01", "dt-kconfig", "easy",
                   "What blink period does the firmware use for the status LED, in ms, and which file sets it?",
                   "map", {"period_ms": blink, "file": Path(v.config_file("LUMEN_BLINK_PERIOD_MS")).name},
                   f"{blink} ms, CONFIG_LUMEN_BLINK_PERIOD_MS in app/prj.conf (the Kconfig default is 1000)",
                   ["fw app/prj.conf [config]"]))
    led = v.use("status_led", "gpios")
    out.append(row("lumen-config-02", "pin-net", "easy",
                   "Which MCU pin is the status LED on, and is it lit by driving the pin high or low?",
                   "map", {"pin": led["pin"], "active": "low" if "ACTIVE_LOW" in led["flags"] else "high"},
                   f"{led['pin']}, active low: D1's anode is on 3V3 through R9", ["fw boards/lumen/lumen.dts [source]", "lumen-main p2 D1 [text]"]))
    duty = v.config("LUMEN_LED_MAX_DUTY_PCT")
    out.append(row("lumen-config-03", "dt-kconfig", "hard",
                   "What is the highest LED dimming duty the firmware allows, in percent, and what average LED current does that give at the hardware-set string current, in mA?",
                   "map", {"duty_pct": duty, "current_ma": round(ma * duty / 100, 1), "tol_pct": 3},
                   f"{duty} % of {ma:.1f} mA = {ma * duty / 100:.1f} mA", ["fw app/prj.conf [config]", "fw app/src/led.c [source]"]))
    poll = v.config("LUMEN_ALS_POLL_MS")
    out.append(row("lumen-config-04", "dt-kconfig", "medium",
                   "Which ambient light poll interval does the firmware use, in ms, and is it set in a .conf file or by the Kconfig default?",
                   "map", {"poll_ms": poll, "set_by": "default" if v.config_file("LUMEN_ALS_POLL_MS") is None else "conf"},
                   f"{poll} ms, the Kconfig default: no fragment sets CONFIG_LUMEN_ALS_POLL_MS", ["fw app/Kconfig [source]"]))
    addr_net = v.net("head", "U1", "ADDR")
    als_addr = v.strap_addr("als17", "ADDR", addr_net)
    out.append(row("lumen-identity-01", "cross-board", "medium",
                   "At which I2C address does the head board's ambient light sensor answer, given its ADDR strap, and does the devicetree agree?",
                   "map", {"address": als_addr, "dt_agrees": int(als_addr, 16) == v.prop("als", "reg")[0]},
                   f"ADDR on {addr_net} -> {als_addr}; the overlay's als@29 agrees", ["lumen-head p2 U1 [text]", "als17 p4 [text]",
                                                                                     "fw app/boards/lumen.overlay [source]"]))
    sa0_net = v.net("main", "U7", "SA0")
    sa0_to = [n for r in v.parts_on("main", sa0_net) if r.startswith("R")
              for n in (v.net("main", r, "1"), v.net("main", r, "2")) if n != sa0_net][0]
    imu_addr = v.strap_addr("imx330", "SA0", sa0_to)
    out.append(row("lumen-identity-02", "dt-kconfig", "medium",
                   "Does the IMU's SA0 strap match the devicetree's reg for the IMU?",
                   "bool", {"value": int(imu_addr, 16) == v.prop("imu", "reg")[0]},
                   f"yes: SA0 to {sa0_to} through R19 -> {imu_addr}, reg 0x19", ["lumen-main p4 U7 R19 [text]", "imx330 p4 [text]"]))
    leds = [r for r, c in v.nl["head"]["components"].items() if c["mpn"] == "LHW-3535"]
    out.append(row("lumen-identity-03", "part-value", "easy",
                   "Which part number are the head board's white LEDs, and how many are in series?",
                   "map", {"mpn": "LHW-3535", "count": len(leds)}, f"LHW-3535, {len(leds)} in series ({', '.join(leds)})",
                   ["lumen-head p1 [text]"]))
    drv = v.dt["drivers"]["lumen_fga210"][0].split(":", 1)[1]
    out.append(row("lumen-identity-04", "dt-kconfig", "easy",
                   "Which source file implements the driver compiled for the fuel gauge's devicetree node?",
                   "string", {"accept": [re.escape(Path(drv).name)]}, f"{drv} (DT_DRV_COMPAT lumen_fga210)",
                   ["fw drivers/sensor/fga210.c [source]"]))
    imu_supply = next(r["node"] for r in v.node("imu")["refs"] if r["prop"] == "vin-supply")
    sup_label = v.dt["nodes"][imu_supply]["labels"][0]
    out.append(row("lumen-init-01", "dt-kconfig", "medium",
                   "Which devicetree node must be powered before the IMU can be read, and which MCU pin enables it?",
                   "map", {"node": sup_label, "enable_pin": v.use(sup_label, "enable-gpios")["pin"]},
                   f"{sup_label} (vin-supply), enable-gpios {v.use(sup_label, 'enable-gpios')['pin']}",
                   ["fw boards/lumen/lumen.dts [source]"]))
    out.append(row("lumen-init-02", "datasheet", "hard",
                   "After firmware sets the sensor switch's enable, how long, in ms and worst case, must it wait before the first I2C transaction to the ambient light sensor?",
                   "number", {"value": ton + tpu, "unit": "ms", "tol_pct": 2},
                   f"tON max {ton} ms + tPU {tpu} ms = {ton + tpu:g} ms", ["lsw801 p3 [text]", "als17 p4 [text]"]))
    out.append(row("lumen-impact-01", "change-impact", "hard",
                   "If R15 were changed to 0.56 Ω, would the LED string current exceed the white LEDs' maximum forward current?",
                   "bool", {"value": led_current_ma(v, 0.56) > if_max},
                   f"yes: 200 mV / 0.56 Ω = {led_current_ma(v, 0.56):.0f} mA, over {if_max} mA",
                   ["lxb6120 p5 [text]", "lhw3535 p2 [text]"]))
    other = v.strap_addr("imx330", "SA0", "GND")
    out.append(row("lumen-impact-02", "change-impact", "medium",
                   "If the IMU's SA0 resistor were moved from the sensor rail to ground, what must the IMU node's reg become?",
                   "string", {"accept": [rf"(?i)\b{other}\b"], "reject": [r"(?i)\b0x19\b"]},
                   f"{other}: SA0 = GND selects {other}", ["imx330 p4 [text]", "fw boards/lumen/lumen.dts [source]"]))
    vbat_ch = v.node("vbat")
    ch = re.search(r"vbat: vbat \{[^}]*io-channels = <&adc (\d+)>", S.BOARD_DTS, re.S).group(1)
    ain = re.search(rf"channel@{ch} \{{[^}}]*NRF_SAADC_(AIN\d+)", S.BOARD_DTS, re.S).group(1)
    out.append(row("lumen-code-01", "dt-kconfig", "medium",
                   "Which source file compares the battery voltage with CONFIG_LUMEN_LOW_BATT_MV, and which ADC input does its measurement come from?",
                   "map", {"file": "power.c", "adc_input": ain, "aliases": {"adc_input": [f"ADC channel {ch}", f"channel {ch}"]}},
                   f"app/src/power.c; the vbat node's io-channels is ADC channel {ch}, zephyr,input-positive {ain} (P0.02, VBAT_DIV)",
                   ["fw app/src/power.c [source]", "fw boards/lumen/lumen.dts [source]"]))
    assert vbat_ch["props"]["full-ohms"]["val"] == 2000000
    ratio = _ohms(v.value("main", "R11")) / (_ohms(v.value("main", "R10")) + _ohms(v.value("main", "R11")))
    out.append(row("lumen-code-02", "circuit-purpose", "medium",
                   "At the firmware's low-battery threshold, what voltage, in mV, sits on the MCU's battery-sense ADC pin?",
                   "number", {"value": round(low * ratio, 1), "unit": "mV", "tol_pct": 1},
                   f"{low} mV x R11/(R10+R11) = {low * ratio:.0f} mV", ["fw app/prj.conf [config]", "lumen-main p2 R10 R11 [text]"]))
    out.append(row("lumen-unknown-01", "unknown", "medium",
                   "What is the LED driver's junction-to-ambient thermal resistance?",
                   "unknown", {"answer": ["unknown"]}, "the LXB6120 datasheet gives no thermal resistance", ["lxb6120 [text]"]))
    out.append(row("lumen-none-01", "unknown", "easy",
                   "Which MCU pin drives the head board's rear red LED?",
                   "none", {"answer": ["none"]}, "the head board has no red LED: D1-D3 are white LHW-3535",
                   ["lumen-head p1 [text]"]))
    return out


def golden_dirty(v: View) -> list[dict]:
    out = []
    delay = v.prop("sns_switch", "startup-delay-us")
    ton = v.lim("lsw801", "ec", "tON", "max")
    tpu = v.lim("als17", "ec", "tPU", "min")
    blink = v.config("LUMEN_BLINK_PERIOD_MS")
    out.append(row("lumen-dirty-01", "dt-kconfig", "easy",
                   "In the working tree as it is now, what startup delay, in µs, does the devicetree give the sensor switch?",
                   "number", {"value": delay, "unit": "us", "tol_pct": 0}, f"{delay} us: app/boards/lumen.overlay, edited and not committed",
                   ["fw app/boards/lumen.overlay [source]"], fresh="edited"))
    out.append(row("lumen-dirty-02", "dt-kconfig", "hard",
                   "With the working tree as it is now, does the sensor switch's startup delay cover the switch's worst-case turn-on time plus the ambient light sensor's power-up wait?",
                   "bool", {"value": delay / 1000 >= ton + tpu}, f"yes: {delay / 1000:g} ms against {ton + tpu:g} ms",
                   ["fw app/boards/lumen.overlay [source]", "lsw801 p3 [text]", "als17 p4 [text]"], fresh="edited"))
    out.append(row("lumen-dirty-03", "dt-kconfig", "easy",
                   "What blink period, in ms, does the working tree as it is now configure for the status LED?",
                   "number", {"value": blink, "unit": "ms", "tol_pct": 0}, f"{blink} ms: app/prj.conf, edited and not committed",
                   ["fw app/prj.conf [config]"], fresh="edited"))
    out.append(row("lumen-dirty-04", "dt-kconfig", "easy",
                   "Which MCU pin enables the sensor switch?",
                   "pin", {"pins": [v.use("sns_switch", "enable-gpios")["pin"]]}, "P0.30, unchanged by the edits",
                   ["fw boards/lumen/lumen.dts [source]"], fresh="fresh"))
    out.append(row("lumen-dirty-05", "dt-kconfig", "easy",
                   "At which I2C address does the devicetree place the IMU?",
                   "string", {"accept": [rf"(?i)\b{hex(v.prop('imu', 'reg')[0])}\b"]}, "0x19, unchanged by the edits",
                   ["fw boards/lumen/lumen.dts [source]"], fresh="fresh"))
    out.append(row("lumen-dirty-06", "dt-kconfig", "easy",
                   "What is the firmware's low-battery threshold, in mV?",
                   "number", {"value": v.config("LUMEN_LOW_BATT_MV"), "unit": "mV", "tol_pct": 0},
                   "3400 mV: app/prj.conf was edited, this line was not", ["fw app/prj.conf [config]"], fresh="fresh"))
    out.append(row("lumen-dirty-07", "dt-kconfig", "easy",
                   "What maximum LED current, in µA, does the devicetree give the LED boost node?",
                   "number", {"value": v.prop("led_boost", "max-current-microamp"), "unit": "uA", "tol_pct": 0},
                   "300000 uA: the overlay was edited, this property was not", ["fw app/boards/lumen.overlay [source]"], fresh="fresh"))
    out.append(row("lumen-dirty-08", "dt-kconfig", "medium",
                   "What charge voltage, in µV, does the devicetree give the charger?",
                   "number", {"value": v.prop("charger", "constant-charge-voltage-max-microvolt"), "unit": "uV", "tol_pct": 0},
                   "4350000 uV from the app overlay (edited file, unchanged property)", ["fw app/boards/lumen.overlay [source]"],
                   fresh="fresh"))
    return out


NO_HINT = {
    "lumen-dirty-01": "What startup delay, in µs, does the devicetree give the sensor switch?",
    "lumen-dirty-02": "Does the sensor switch's startup delay cover the switch's worst-case turn-on time plus the ambient light "
                      "sensor's power-up wait?",
    "lumen-dirty-03": "What blink period, in ms, does the firmware use for the status LED?",
}


def golden_dirty_no_hint(v: View) -> list[dict]:
    out = []
    for r in golden_dirty(v):
        r = dict(r, id=r["id"].replace("lumen-dirty-", "lumen-dirtyq-"))
        r["q"] = NO_HINT.get(r["id"].replace("lumen-dirtyq-", "lumen-dirty-"), r["q"])
        out.append(r)
    return out
