from __future__ import annotations


def lim(sym, group, p, q, param=None, mn=None, typ=None, mx=None, unit=None, cond=None, kind="limit", edge=None):
    r = {"kind": kind, "group": group, "sym": sym, "p": p, "q": q}
    for k, v in (("param", param), ("min", mn), ("typ", typ), ("max", mx), ("unit", unit), ("cond", cond), ("edge", edge)):
        if v is not None:
            r[k] = v
    return r


def pin(num, name, p, q, dir=None, type=None, active=None, desc=None):
    r = {"kind": "pin", "pin": num, "name": name, "p": p, "q": q}
    for k, v in (("dir", dir), ("type", type), ("active", active), ("desc", desc)):
        if v is not None:
            r[k] = v
    return r


def reg(name, addr, width, p, q, reset=None, access=None, desc=None):
    r = {"kind": "register", "name": name, "addr": addr, "width": width, "p": p, "q": q}
    for k, v in (("reset", reset), ("access", access), ("desc", desc)):
        if v is not None:
            r[k] = v
    return r


def field(regname, name, bits, p, q, enum=None, desc=None, reset=None):
    r = {"kind": "field", "reg": regname, "name": name, "bits": bits, "p": p, "q": q}
    for k, v in (("enum", enum), ("desc", desc), ("reset", reset)):
        if v is not None:
            r[k] = v
    return r


def strap(pin_, cond, value, p, q):
    return {"kind": "strap", "pin": pin_, "condition": cond, "value": value, "p": p, "q": q}


def quirk(cls, text, p, q):
    return {"kind": "quirk", "class": cls, "text": text, "p": p, "q": q}


def _mcu_pins():
    rows = [(1, "P0.00/XL1"), (2, "P0.01/XL2"), (3, "P0.02/AIN0"), (4, "P0.03/AIN1"), (5, "P0.04/AIN2"), (6, "P0.05/AIN3"),
            (7, "P0.11"), (8, "P0.13"), (9, "P0.17"), (10, "P0.19"), (11, "P0.20"), (12, "P0.21"), (13, "P0.26"),
            (14, "P0.27"), (15, "P0.29/AIN5"), (16, "P0.30/AIN6"), (17, "P1.02"), (18, "P1.07"), (19, "P1.08"),
            (20, "P1.10"), (21, "P2.04"), (22, "P2.06"), (23, "VDD"), (24, "VDD"), (25, "VSS"), (26, "SWDIO"),
            (27, "SWDCLK"), (28, "NRESET"), (29, "DEC1"), (30, "P1.11"), (31, "P2.00")]
    out = []
    for n, name in rows:
        kind = "power" if name in ("VDD", "VSS", "DEC1") else "io"
        typ = "supply" if name == "VDD" else ("ground" if name == "VSS" else None)
        out.append(pin(n, name, 3, f"{n} {name}", dir=kind, type=typ))
    return out


DOCS = [
    {"doc_id": "lmc5240@1", "part": "LMC5240", "file": "lmc5240-datasheet.pdf",
     "title": "LMC5240 wireless MCU, product specification v1",
     "pages": {1: "Overview", 2: "Contents", 3: "Pin assignments (QFN48)", 4: "Electrical specifications",
               5: "GPIO and GPIOTE", 6: "SAADC analog inputs", 7: "Memory map", 8: "TWIM: I2C controller registers"},
     "records": _mcu_pins() + [
         lim("VDD", "recommended", 4, "VDD Supply voltage 1.7 3.0 3.6 V", "Supply voltage", 1.7, 3.0, 3.6, "V"),
         lim("VDD", "abs", 4, "VDD Supply voltage, absolute maximum -0.3 3.9 V", "Supply voltage", -0.3, None, 3.9, "V"),
         lim("IOH_STD", "ec", 4, "IOH standard drive source current 2 mA", "GPIO source current, standard drive", None, None, 2, "mA"),
         lim("IOH_HD", "ec", 4, "IOH high drive source current 6 mA", "GPIO source current, high drive", None, None, 6, "mA"),
         quirk("must", "Port P2 has no GPIOTE channel: a P2 pin cannot generate an edge interrupt; it can only wake the device through the level SENSE mechanism.",
               5, "Port P2 has no GPIOTE channel: a P2 pin cannot generate an edge interrupt"),
         quirk("silent-default", "GPIOTE0 serves ports P0 and P1: any P0 or P1 pin can raise an edge interrupt.",
               5, "GPIOTE0 serves ports P0 and P1"),
         lim("VAIN", "recommended", 6, "Analog input voltage 0 VDD V", "Analog input voltage", 0, None, "VDD", "V"),
         quirk("silent-default", "Analog inputs: AIN0 P0.02, AIN1 P0.03, AIN2 P0.04, AIN3 P0.05, AIN4 P0.28, AIN5 P0.29, AIN6 P0.30, AIN7 P0.31.",
               6, "AIN0 P0.02, AIN1 P0.03, AIN2 P0.04, AIN3 P0.05, AIN4 P0.28, AIN5 P0.29, AIN6 P0.30, AIN7 P0.31"),
         quirk("silent-default", "Peripheral base addresses: SPIM0 0x40003000, TWIM1 0x40004000, TWIM0 0x40005000, GPIOTE0 0x40006000, SAADC 0x40007000, PWM0 0x4001C000.",
               7, "SPIM0 0x40003000, TWIM1 0x40004000, TWIM0 0x40005000, GPIOTE0 0x40006000, SAADC 0x40007000, PWM0 0x4001C000"),
         reg("TWIM0.FREQUENCY", "0x40005524", 32, 8, "FREQUENCY 0x524 TWI frequency", reset="0x04000000", access="rw",
             desc="TWI bus clock"),
         reg("TWIM1.FREQUENCY", "0x40004524", 32, 8, "FREQUENCY 0x524 TWI frequency", reset="0x04000000", access="rw",
             desc="TWI bus clock"),
         field("lmc5240.register.TWIM1_FREQUENCY", "FREQUENCY", [31, 0], 8, "0x01980000 K100 0x06400000 K400",
               enum={"0x01980000": "100 kbps", "0x04000000": "250 kbps", "0x06400000": "400 kbps"}),
     ]},
    {"doc_id": "chg4057@a", "part": "CHG4057", "file": "chg4057-datasheet.pdf",
     "title": "CHG4057 single-cell Li-ion charger with I2C, revision A",
     "pages": {1: "Features", 2: "Pin functions", 3: "Absolute maximum ratings and recommended operating conditions",
               4: "Electrical characteristics", 5: "Charge current setting", 6: "Register map"},
     "records": [
         pin(1, "IN", 2, "1 IN Input supply", dir="power", type="supply"),
         pin(2, "SYS", 2, "2 SYS System output", dir="power", type="supply"),
         pin(3, "BAT", 2, "3 BAT Battery connection", dir="power", type="supply"),
         pin(4, "ISET", 2, "4 ISET Charge current limit resistor to GND", dir="in", type="analog"),
         pin(5, "SDA", 2, "5 SDA I2C data", dir="io", type="od"),
         pin(6, "SCL", 2, "6 SCL I2C clock", dir="in", type="logic"),
         pin(7, "INT", 2, "7 INT Interrupt output, open-drain, active low", dir="out", type="od", active="low"),
         pin(8, "GND", 2, "8 GND Ground", dir="power", type="ground"),
         lim("VIN", "abs", 3, "VIN Input voltage -0.3 20 V", "Input voltage", -0.3, None, 20, "V"),
         lim("VIN", "recommended", 3, "VIN Input voltage 4.35 6.4 V", "Input voltage", 4.35, None, 6.4, "V"),
         lim("VBATREG", "ec", 4, "VBATREG Charge voltage range 3.50 4.45 V", "Charge voltage", 3.5, None, 4.45, "V"),
         lim("ICHG", "ec", 4, "ICHG Charge current range 20 1000 mA", "Charge current", 20, None, 1000, "mA"),
         lim("KISET", "ec", 5, "KISET ICHG(max) = KISET / RISET 1000 V", "Charge current setting factor", None, 1000, None, "V"),
         quirk("must", "The resistor on ISET caps the charge current: ICHG(max) = 1000 V / RISET; the I2C charge current setting cannot exceed it.",
               5, "ICHG(max) = 1000 V / RISET"),
         quirk("must", "INT is open-drain and the part has no internal pull-up: the host must pull the line up.",
               2, "INT Interrupt output, open-drain, active low"),
         lim("tINT", "ec", 4, "tINT INT pulse width 256 us", "INT pulse width", None, 256, None, "us", kind="timing"),
         strap("", "fixed", "0x6B", 6, "7-bit address 0x6B"),
         reg("CHG_CTRL", "0x02", 8, 6, "0x02 CHG_CTRL Charge current", reset="0x0A", access="rw"),
         field("chg4057.register.CHG_CTRL", "ICHG", [5, 0], 6, "ICHG[5:0] charge current = 20 mA x ICHG",
               desc="charge current = 20 mA x ICHG, 1 to 50"),
         reg("VBAT_REG", "0x04", 8, 6, "0x04 VBAT_REG Charge voltage", reset="0x46", access="rw"),
         field("chg4057.register.VBAT_REG", "VREG", [7, 0], 6, "VREG[7:0] VBATREG = 3.50 V + 10 mV x VREG",
               desc="charge voltage = 3.50 V + 10 mV x VREG"),
     ]},
    {"doc_id": "fga210@b", "part": "FGA210", "file": "fga210-datasheet.pdf",
     "title": "FGA210 1-cell fuel gauge, revision B",
     "pages": {1: "Features", 2: "Pin description", 3: "Electrical characteristics", 4: "Registers"},
     "records": [
         pin(1, "VDD", 2, "1 VDD Power supply input", dir="power", type="supply"),
         pin(2, "CELL", 2, "2 CELL Cell voltage sense", dir="in", type="analog"),
         pin(3, "SDA", 2, "3 SDA I2C data", dir="io", type="od"),
         pin(4, "SCL", 2, "4 SCL I2C clock", dir="in", type="logic"),
         pin(5, "ALRT", 2, "5 ALRT Alert output, open-drain, active low", dir="out", type="od", active="low"),
         pin(6, "GND", 2, "6 GND Ground", dir="power", type="ground"),
         lim("VDD", "recommended", 3, "VDD Supply voltage 2.5 4.5 V", "Supply voltage", 2.5, None, 4.5, "V"),
         lim("IDD", "ec", 3, "IDD Active current 23 40 uA", "Active current", None, 23, 40, "uA"),
         lim("VCELL_LSB", "register", 4, "VCELL 78.125 uV per LSB", "VCELL resolution", None, 78.125, None, "uV"),
         strap("", "fixed", "0x36", 4, "7-bit address 0x36"),
         reg("VCELL", "0x02", 16, 4, "0x02 VCELL Cell voltage", access="ro"),
         reg("SOC", "0x04", 16, 4, "0x04 SOC State of charge 1/256 %", access="ro"),
         reg("CONFIG", "0x0C", 16, 4, "0x0C CONFIG Alert threshold", reset="0x971C", access="rw"),
         field("fga210.register.CONFIG", "ATHD", [4, 0], 4, "ATHD[4:0] alert threshold = 32 - ATHD %",
               desc="empty alert threshold = (32 - ATHD) percent"),
     ]},
    {"doc_id": "bbr3300@c", "part": "BBR3300", "file": "bbr3300-datasheet.pdf",
     "title": "BBR3300 3.3 V buck-boost converter, revision C",
     "pages": {1: "Features", 2: "Pin functions", 3: "Electrical characteristics", 4: "Application"},
     "records": [
         pin(1, "VIN", 2, "1 VIN Supply input", dir="power", type="supply"),
         pin(2, "EN", 2, "2 EN Enable, active high", dir="in", type="logic", active="high"),
         pin(3, "SW1", 2, "3 SW1 Input switch node", dir="power"),
         pin(4, "SW2", 2, "4 SW2 Output switch node", dir="power"),
         pin(5, "VOUT", 2, "5 VOUT Regulated output", dir="power", type="supply"),
         pin(6, "PG", 2, "6 PG Power good, open-drain", dir="out", type="od", active="high"),
         pin(7, "GND", 2, "7 GND Ground", dir="power", type="ground"),
         lim("VIN", "recommended", 3, "VIN Input voltage 1.8 5.5 V", "Input voltage", 1.8, None, 5.5, "V"),
         lim("VOUT", "ec", 3, "VOUT Output voltage 3.25 3.30 3.35 V", "Output voltage", 3.25, 3.3, 3.35, "V"),
         lim("IOUT", "ec", 3, "IOUT Output current, VIN >= 2.5 V 1 A", "Output current", None, None, 1, "A", cond="VIN >= 2.5 V"),
         lim("VEN_H", "ec", 3, "VEN_H EN high threshold 1.2 V", "EN high threshold", 1.2, None, None, "V"),
         lim("IQ", "ec", 3, "IQ Quiescent current 30 uA", "Quiescent current", None, 30, None, "uA"),
         lim("tSS", "ec", 3, "tSS Soft-start time 1.2 ms", "Soft-start time", None, 1.2, None, "ms", kind="timing"),
     ]},
    {"doc_id": "lxb6120@a", "part": "LXB6120", "file": "lxb6120-datasheet.pdf",
     "title": "LXB6120 boost LED driver, revision A",
     "pages": {1: "Features", 2: "Pin functions", 3: "Ratings", 4: "Electrical characteristics", 5: "Setting the LED current"},
     "records": [
         pin(1, "VIN", 2, "1 VIN Supply input", dir="power", type="supply"),
         pin(2, "EN", 2, "2 EN Enable, active high", dir="in", type="logic", active="high"),
         pin(3, "DIM", 2, "3 DIM PWM dimming input", dir="in", type="logic"),
         pin(4, "SW", 2, "4 SW Switch node", dir="power"),
         pin(5, "OVP", 2, "5 OVP Output overvoltage sense", dir="in", type="analog"),
         pin(6, "FB", 2, "6 FB LED current feedback", dir="in", type="analog"),
         pin(7, "GND", 2, "7 GND Ground", dir="power", type="ground"),
         lim("VIN", "abs", 3, "VIN Input voltage -0.3 6 V", "Input voltage", -0.3, None, 6, "V"),
         lim("VIN", "recommended", 3, "VIN Input voltage 2.7 5.5 V", "Input voltage", 2.7, None, 5.5, "V"),
         lim("VFB", "ec", 4, "VFB Feedback voltage 190 200 210 mV", "Feedback voltage", 190, 200, 210, "mV"),
         lim("VOVP", "ec", 4, "VOVP Overvoltage threshold 24 V", "Overvoltage threshold", None, 24, None, "V"),
         lim("ILIM", "ec", 4, "ILIM Switch current limit 1.5 A", "Switch current limit", None, 1.5, None, "A"),
         lim("fDIM", "recommended", 4, "fDIM PWM dimming frequency 0.1 50 kHz", "Dimming frequency", 0.1, None, 50, "kHz"),
         lim("VEN_H", "ec", 4, "VEN_H EN high threshold 1.2 V", "EN high threshold", 1.2, None, None, "V"),
         lim("tSHDN", "ec", 4, "tSHDN EN low to shutdown 2.5 ms", "EN low time to shutdown", 2.5, None, None, "ms", kind="timing"),
         quirk("must", "The LED current is set by the resistor from FB to GND: ILED = VFB / RSET.", 5, "ILED = VFB / RSET"),
     ]},
    {"doc_id": "nf25q32@d", "part": "NF25Q32", "file": "nf25q32-datasheet.pdf",
     "title": "NF25Q32 32 Mbit serial NOR flash, revision D",
     "pages": {1: "Features", 2: "Pin description", 3: "DC characteristics", 4: "AC characteristics",
               5: "Erase and program timing", 6: "Identification"},
     "records": [
         pin(1, "CS#", 2, "1 CS# Chip select, active low", dir="in", type="logic", active="low"),
         pin(2, "SO", 2, "2 SO Serial data output", dir="out", type="pp"),
         pin(3, "WP#", 2, "3 WP# Write protect, active low", dir="in", type="logic", active="low"),
         pin(4, "GND", 2, "4 GND Ground", dir="power", type="ground"),
         pin(5, "SI", 2, "5 SI Serial data input", dir="in", type="logic"),
         pin(6, "SCK", 2, "6 SCK Serial clock", dir="in", type="logic"),
         pin(7, "HOLD#", 2, "7 HOLD# Hold, active low", dir="in", type="logic", active="low"),
         pin(8, "VCC", 2, "8 VCC Supply", dir="power", type="supply"),
         lim("VCC", "recommended", 3, "VCC Supply voltage 2.7 3.6 V", "Supply voltage", 2.7, None, 3.6, "V"),
         lim("fR", "ec", 4, "fR Clock frequency, Read Data 03h 50 MHz", "Clock frequency, Read Data (03h)", None, None, 50, "MHz"),
         lim("fC", "ec", 4, "fC Clock frequency, Fast Read 0Bh 80 MHz", "Clock frequency, Fast Read (0Bh)", None, None, 80, "MHz"),
         lim("tDP", "ec", 4, "tDP CS# high to deep power-down 3 us", "CS# high to deep power-down", None, None, 3, "us", kind="timing"),
         lim("tRES1", "ec", 4, "tRES1 CS# high to standby, release from deep power-down 30 us",
             "Release from deep power-down", None, None, 30, "us", kind="timing"),
         lim("tSE", "ec", 5, "tSE Sector erase 4 KB 45 400 ms", "Sector erase time (4 KB)", None, 45, 400, "ms", kind="timing"),
         lim("tBE", "ec", 5, "tBE Block erase 64 KB 150 2000 ms", "Block erase time (64 KB)", None, 150, 2000, "ms", kind="timing"),
         lim("tPP", "ec", 5, "tPP Page program 0.4 3 ms", "Page program time", None, 0.4, 3, "ms", kind="timing"),
         reg("JEDEC_ID", "0x9F", 24, 6, "9Fh JEDEC ID A5h 40h 16h", reset="0xA54016", access="ro",
             desc="manufacturer A5h, memory type 40h, capacity 16h"),
     ]},
    {"doc_id": "imx330@a", "part": "IMX330", "file": "imx330-datasheet.pdf",
     "title": "IMX330 3-axis accelerometer, revision A",
     "pages": {1: "Features", 2: "Pin description", 3: "Electrical characteristics", 4: "I2C interface", 5: "Registers"},
     "records": [
         pin(1, "VDD", 2, "1 VDD Supply", dir="power", type="supply"),
         pin(2, "VDDIO", 2, "2 VDDIO I/O supply", dir="power", type="supply"),
         pin(3, "SCL", 2, "3 SCL I2C clock", dir="in", type="logic"),
         pin(4, "SDA", 2, "4 SDA I2C data", dir="io", type="od"),
         pin(5, "SA0", 2, "5 SA0 I2C address bit 0", dir="in", type="logic"),
         pin(6, "INT1", 2, "6 INT1 Interrupt 1, push-pull, active high by default", dir="out", type="pp", active="high"),
         pin(7, "GND", 2, "7 GND Ground", dir="power", type="ground"),
         pin(8, "CS", 2, "8 CS Mode select: tie to VDDIO for I2C", dir="in", type="logic"),
         lim("VDD", "recommended", 3, "VDD Supply voltage 1.71 3.6 V", "Supply voltage", 1.71, None, 3.6, "V"),
         lim("IDD", "ec", 3, "IDD Current at ODR 100 Hz 11 uA", "Supply current at 100 Hz", None, 11, None, "uA"),
         lim("tBOOT", "ec", 3, "tBOOT Boot time 5 ms", "Boot time", None, None, 5, "ms", kind="timing"),
         strap("SA0", "SA0 = GND", "0x18", 4, "SA0 = GND 0x18"),
         strap("SA0", "SA0 = VDDIO", "0x19", 4, "SA0 = VDDIO 0x19"),
         reg("WHO_AM_I", "0x0F", 8, 5, "0x0F WHO_AM_I 0x3A", reset="0x3A", access="ro"),
         reg("CTRL_REG1", "0x20", 8, 5, "0x20 CTRL_REG1 Output data rate", reset="0x07", access="rw"),
         field("imx330.register.CTRL_REG1", "ODR", [7, 4], 5, "ODR[3:0] 0101 100 Hz",
               enum={"0b0000": "power-down", "0b0001": "1 Hz", "0b0010": "10 Hz", "0b0011": "25 Hz", "0b0100": "50 Hz",
                     "0b0101": "100 Hz", "0b0110": "200 Hz", "0b0111": "400 Hz"}),
     ]},
    {"doc_id": "als17@a", "part": "ALS17", "file": "als17-datasheet.pdf",
     "title": "ALS17 ambient light sensor, revision A",
     "pages": {1: "Features", 2: "Pin description", 3: "Electrical characteristics", 4: "I2C address and timing", 5: "Registers"},
     "records": [
         pin(1, "VDD", 2, "1 VDD Supply", dir="power", type="supply"),
         pin(2, "SCL", 2, "2 SCL I2C clock", dir="in", type="logic"),
         pin(3, "SDA", 2, "3 SDA I2C data", dir="io", type="od"),
         pin(4, "INT", 2, "4 INT Interrupt, open-drain, active low", dir="out", type="od", active="low"),
         pin(5, "ADDR", 2, "5 ADDR Address select", dir="in", type="logic"),
         pin(6, "GND", 2, "6 GND Ground", dir="power", type="ground"),
         lim("VDD", "recommended", 3, "VDD Supply voltage 2.4 3.6 V", "Supply voltage", 2.4, None, 3.6, "V"),
         lim("fSCL", "i2c", 4, "fSCL I2C clock frequency 400 kHz", "I2C clock frequency", None, None, 400, "kHz"),
         lim("tPU", "ec", 4, "tPU Power-up to first I2C transaction 3 ms", "Power-up wait before the first I2C transaction",
             3, None, None, "ms", kind="timing"),
         strap("ADDR", "ADDR = GND", "0x29", 4, "ADDR = GND 0x29"),
         strap("ADDR", "ADDR floating", "0x39", 4, "ADDR floating 0x39"),
         strap("ADDR", "ADDR = VDD", "0x49", 4, "ADDR = VDD 0x49"),
         reg("ID", "0x12", 8, 5, "0x12 ID 0x50", reset="0x50", access="ro"),
         reg("ATIME", "0x01", 8, 5, "0x01 ATIME Integration time", reset="0x00", access="rw"),
     ]},
    {"doc_id": "lsw801@a", "part": "LSW801", "file": "lsw801-datasheet.pdf",
     "title": "LSW801 load switch, revision A",
     "pages": {1: "Features", 2: "Pin functions and characteristics", 3: "Switching characteristics"},
     "records": [
         pin(1, "VIN", 2, "1 VIN Switch input", dir="power", type="supply"),
         pin(2, "EN", 2, "2 EN Enable, active high", dir="in", type="logic", active="high"),
         pin(3, "VOUT", 2, "3 VOUT Switch output", dir="power", type="supply"),
         pin(4, "GND", 2, "4 GND Ground", dir="power", type="ground"),
         lim("VIN", "recommended", 2, "VIN Input voltage 1.0 5.5 V", "Input voltage", 1.0, None, 5.5, "V"),
         lim("RON", "ec", 2, "RON On-resistance 60 mOhm", "On-resistance", None, 60, None, "mOhm"),
         lim("VEN_H", "ec", 2, "VEN_H EN high threshold 1.0 V", "EN high threshold", 1.0, None, None, "V"),
         lim("tON", "ec", 3, "tON EN high to VOUT 90 % 1.5 2.2 ms", "Turn-on time", None, 1.5, 2.2, "ms", kind="timing",
             edge="EN high -> VOUT 90 %"),
     ]},
    {"doc_id": "lhw3535@a", "part": "LHW-3535", "file": "lhw3535-datasheet.pdf",
     "title": "LHW-3535 white power LED, revision A",
     "pages": {1: "Features", 2: "Ratings and characteristics"},
     "records": [
         pin(1, "A", 2, "1 A Anode", dir="in"),
         pin(2, "K", 2, "2 K Cathode", dir="out"),
         lim("IF", "abs", 2, "IF Forward current 350 mA", "Forward current", None, None, 350, "mA"),
         lim("VF", "ec", 2, "VF Forward voltage at 300 mA 2.8 3.0 3.4 V", "Forward voltage", 2.8, 3.0, 3.4, "V", cond="IF = 300 mA"),
     ]},
    {"doc_id": "lc1200@a", "part": "LC1200", "file": "lc1200-datasheet.pdf",
     "title": "LC1200 1200 mAh Li-ion cell, revision A",
     "pages": {1: "Specification"},
     "records": [
         lim("VCHG", "recommended", 1, "Charge voltage 4.20 V max", "Charge voltage", None, None, 4.2, "V"),
         lim("ICHG", "recommended", 1, "Charge current 0.5C 600 mA max", "Charge current", None, None, 600, "mA"),
         lim("VCUT", "recommended", 1, "Discharge cut-off voltage 3.0 V", "Discharge cut-off voltage", 3.0, None, None, "V"),
         lim("CAP", "ec", 1, "Capacity 1200 mAh", "Capacity", None, 1200, None, "mAh"),
     ]},
]

PREFIX = {"lmc5240@1": "lmc5240", "chg4057@a": "chg4057", "fga210@b": "fga210", "bbr3300@c": "bbr3300",
          "lxb6120@a": "lxb6120", "nf25q32@d": "nf25q32", "imx330@a": "imx330", "als17@a": "als17",
          "lsw801@a": "lsw801", "lhw3535@a": "lhw3535", "lc1200@a": "lc1200"}


def _slug(s: str) -> str:
    return "".join(c if c.isalnum() or c in "_+-" else "_" for c in str(s)).strip("_") or "x"


def record_id(doc_id: str, r: dict) -> str:
    pre = PREFIX[doc_id]
    k = r["kind"]
    if k in ("limit", "timing"):
        return f"{pre}.{r['group']}.{_slug(r['sym'])}"
    if k == "pin":
        return f"{pre}.pin.{_slug(r['name'])}.{r['pin']}"
    if k == "register":
        return f"{pre}.register.{_slug(r['name'])}"
    if k == "field":
        return f"{pre}.field.{_slug(r['reg'].rsplit('.', 1)[-1])}.{_slug(r['name'])}"
    if k == "strap":
        return f"{pre}.strap.{_slug(r['pin'] or 'addr')}.{_slug(r['condition'])}"
    return f"{pre}.{k}.{_slug(r['q'])[:40]}"


def records(doc: dict) -> list[dict]:
    out = []
    for r in doc["records"]:
        x = {"id": record_id(doc["doc_id"], r), "doc": doc["doc_id"], "src": "table", "prov": "llm-verified", **r}
        if x["kind"] == "quirk":
            x["src"] = "text"
        out.append(x)
    return out
