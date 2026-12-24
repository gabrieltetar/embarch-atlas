from __future__ import annotations

import json
import re
import struct
from pathlib import Path

import factstore_translation as tl

TOP = "/build-time/top"
APP = "apps/kelp"
BOARD_DIR = "boards/acme/kelpboard"
SVD_PERIPHS = {"GPIOA": "0x48000000", "GPIOB": "0x48000400", "GPIOC": "0x48000800", "I2C1": "0x40005400"}
I2C_IRQ = 31
NUM_IRQS = 32
FLASH = 0x08000000

PLATFORM_DTSI = """/ {
\tsoc {
\t\t#address-cells = <1>;
\t\t#size-cells = <1>;
\t\tnvic: interrupt-controller@e000e100 {
\t\t\tcompatible = "arm,v7m-nvic";
\t\t\treg = <0xe000e100 0xc00>;
\t\t\t#interrupt-cells = <2>;
\t\t};
\t\tpinctrl: pin-controller@48000000 {
\t\t\tcompatible = "st,stm32-pinctrl";
\t\t\treg = <0x48000000 0x800>;
\t\t\tgpioa: gpio@48000000 {
\t\t\t\tcompatible = "st,stm32-gpio";
\t\t\t\treg = <0x48000000 0x400>;
\t\t\t};
\t\t\tgpiob: gpio@48000400 {
\t\t\t\tcompatible = "st,stm32-gpio";
\t\t\t\treg = <0x48000400 0x400>;
\t\t\t};
\t\t\tgpioc: gpio@48000800 {
\t\t\t\tcompatible = "st,stm32-gpio";
\t\t\t\treg = <0x48000800 0x400>;
\t\t\t};
\t\t\ti2c1_sda_pb3: i2c1_sda_pb3 {
\t\t\t\tpinmux = <0x264>;
\t\t\t\tbias-pull-up;
\t\t\t\tdrive-open-drain;
\t\t\t};
\t\t};
\t\ti2c1: i2c@40005400 {
\t\t\tcompatible = "st,stm32-i2c-v2";
\t\t\treg = <0x40005400 0x400>;
\t\t\tinterrupts = <31 0>;
\t\t\tclock-frequency = <100000>;
\t\t\tstatus = "disabled";
\t\t};
\t};
};
"""

BOARD_DTS = """/dts-v1/;
#include <kelp.dtsi>
#include <dt-bindings/kelp-gpio.h>

/ {
\tmodel = "Kelp board";
\tleds {
\t\tcompatible = "gpio-leds";
\t\tlamp: lamp {
\t\t\tgpios = <&gpioa 0 GPIO_ACTIVE_LOW>;
\t\t};
\t};
};

&i2c1 {
\tstatus = "okay";
\tclock-frequency = <400000>;
\tpinctrl-0 = <&i2c1_sda_pb3>;
\tpinctrl-names = "default";
\tgauge: gauge@36 {
\t\tcompatible = "acme,brine-gauge";
\t\treg = <0x36>;
\t\talert-gpios = <&gpioc 14 0x11>;
\t\tfull-scale-microamp = <250000>;
\t};
};
"""

GPIO_HEADER = "#define GPIO_ACTIVE_LOW 1\n"

BINDING = """description: An invented brine gauge on I2C
compatible: "acme,brine-gauge"
properties:
  alert-gpios:
    type: phandle-array
    description: The gauge's alert output, open drain, active low
  full-scale-microamp:
    type: int
    description: Current at full scale, 250 mA by default
"""

MAIN_H = """#define KELP_GAIN 3

enum kelp_mode {
\tKELP_OFF,
\tKELP_ON = 5,
\tKELP_AUTO,
};
"""

MAIN_C = """#include "main.h"

#define KELP_PERIOD_MS 250
#define KELP_TICKS (KELP_PERIOD_MS * 4)

static const int kelp_limits[] = {1, 2, KELP_GAIN};

/* read the gauge every 250 ms */
int gauge_read(int *out)
{
\tif (out == NULL) {
\t\treturn -EINVAL;
\t}
\t*out = KELP_TICKS;
\tk_msleep(KELP_PERIOD_MS);
\treturn 0;
}

static int unused_helper(void)
{
\treturn 1;
}

int main(void)
{
\tint v = 0;
\tgauge_read(&v);
\treturn v;
}
"""

PLATFORM_KCONFIG = """config I2C
\tbool "I2C"

config GPIO
\tbool "GPIO"

config NUM_IRQS
\tint
\tdefault 32

config BOARD_REVISION
\tdef_string "$(BOARD_REVISION)"

config KELP_HAS_GAUGE
\tdef_bool $(dt_compat_enabled,acme,brine-gauge)
"""

BOARD_YML = "board:\n  name: kelpboard\n  revision:\n    default: B\n    revisions:\n      - name: A\n      - name: B\n"

FW_KCONFIG = """config KELP_SAMPLE_MS
\tint "Sample period"
\tdepends on I2C
\tdefault 1000

config KELP_DEBUG
\tbool "Debug"

config KELP_NAME
\tstring "Name"
\tdefault "kelp"

config KELP_FAST
\tbool "Fast"
\tselect GPIO
"""

PRJ_CONF = "CONFIG_KELP_SAMPLE_MS=500\nCONFIG_I2C=y\n"
DEFCONFIG = "CONFIG_GPIO=y\n"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def sources(fw: Path, zephyr: Path) -> None:
    write(zephyr / "dts" / "kelp.dtsi", PLATFORM_DTSI)
    write(zephyr / "Kconfig", PLATFORM_KCONFIG)
    write(zephyr / "kernel" / "init.c", "int z_init(void)\n{\n\treturn 0;\n}\n")
    write(fw / BOARD_DIR / "kelpboard.dts", BOARD_DTS)
    write(fw / BOARD_DIR / "kelpboard_defconfig", DEFCONFIG)
    write(fw / BOARD_DIR / "board.yml", BOARD_YML)
    write(fw / "include" / "dt-bindings" / "kelp-gpio.h", GPIO_HEADER)
    write(fw / "dts" / "bindings" / "acme,brine-gauge.yaml", BINDING)
    write(fw / "Kconfig", FW_KCONFIG)
    write(fw / APP / "prj.conf", PRJ_CONF)
    write(fw / APP / "src" / "main.h", MAIN_H)
    write(fw / APP / "src" / "main.c", MAIN_C)


def compiled_dts(each: str, shift: int = 0) -> str:
    board = f".each/{each}/{BOARD_DIR}/kelpboard.dts"
    return re.sub(rf"({re.escape(board)}):(\d+)", lambda m: f"{m.group(1)}:{int(m.group(2)) + shift}", dts_text(each, board))


def dts_text(each: str, board: str) -> str:
    plat = "zephyr/dts/kelp.dtsi"
    return f"""/dts-v1/;

/* node '/' defined in {plat}:1 */
/ {{
\tmodel = "Kelp board"; /* in {board}:6 */

\t/* node '/soc' defined in {plat}:2 */
\tsoc {{
\t\t#address-cells = < 0x1 >; /* in {plat}:3 */
\t\t#size-cells = < 0x1 >; /* in {plat}:4 */

\t\t/* node '/soc/interrupt-controller@e000e100' defined in {plat}:5 */
\t\tnvic: interrupt-controller@e000e100 {{
\t\t\tcompatible = "arm,v7m-nvic"; /* in {plat}:6 */
\t\t\treg = < 0xe000e100 0xc00 >; /* in {plat}:7 */
\t\t\t#interrupt-cells = < 0x2 >; /* in {plat}:8 */
\t\t\tphandle = < 0x1 >; /* in {plat}:5 */
\t\t}};

\t\t/* node '/soc/pin-controller@48000000' defined in {plat}:10 */
\t\tpinctrl: pin-controller@48000000 {{
\t\t\tcompatible = "st,stm32-pinctrl"; /* in {plat}:11 */
\t\t\treg = < 0x48000000 0x800 >; /* in {plat}:12 */

\t\t\t/* node '/soc/pin-controller@48000000/gpio@48000000' defined in {plat}:13 */
\t\t\tgpioa: gpio@48000000 {{
\t\t\t\tcompatible = "st,stm32-gpio"; /* in {plat}:14 */
\t\t\t\treg = < 0x48000000 0x400 >; /* in {plat}:15 */
\t\t\t\tphandle = < 0x2 >; /* in {plat}:13 */
\t\t\t}};

\t\t\t/* node '/soc/pin-controller@48000000/gpio@48000400' defined in {plat}:17 */
\t\t\tgpiob: gpio@48000400 {{
\t\t\t\tcompatible = "st,stm32-gpio"; /* in {plat}:18 */
\t\t\t\treg = < 0x48000400 0x400 >; /* in {plat}:19 */
\t\t\t}};

\t\t\t/* node '/soc/pin-controller@48000000/gpio@48000800' defined in {plat}:21 */
\t\t\tgpioc: gpio@48000800 {{
\t\t\t\tcompatible = "st,stm32-gpio"; /* in {plat}:22 */
\t\t\t\treg = < 0x48000800 0x400 >; /* in {plat}:23 */
\t\t\t\tphandle = < 0x3 >; /* in {plat}:21 */
\t\t\t}};

\t\t\t/* node '/soc/pin-controller@48000000/i2c1_sda_pb3' defined in {plat}:25 */
\t\t\ti2c1_sda_pb3: i2c1_sda_pb3 {{
\t\t\t\tpinmux = < 0x264 >; /* in {plat}:26 */
\t\t\t\tbias-pull-up; /* in {plat}:27 */
\t\t\t\tdrive-open-drain; /* in {plat}:28 */
\t\t\t\tphandle = < 0x4 >; /* in {plat}:25 */
\t\t\t}};
\t\t}};

\t\t/* node '/soc/i2c@40005400' defined in {plat}:31 */
\t\ti2c1: i2c@40005400 {{
\t\t\tcompatible = "st,stm32-i2c-v2"; /* in {plat}:32 */
\t\t\treg = < 0x40005400 0x400 >; /* in {plat}:33 */
\t\t\tinterrupts = < 0x1f 0x0 >; /* in {plat}:34 */
\t\t\tclock-frequency = < 0x61a80 >; /* in {board}:16 */
\t\t\tstatus = "okay"; /* in {board}:15 */
\t\t\tpinctrl-0 = < &i2c1_sda_pb3 >; /* in {board}:17 */
\t\t\tpinctrl-names = "default"; /* in {board}:18 */

\t\t\t/* node '/soc/i2c@40005400/gauge@36' defined in {board}:19 */
\t\t\tgauge: gauge@36 {{
\t\t\t\tcompatible = "acme,brine-gauge"; /* in {board}:20 */
\t\t\t\treg = < 0x36 >; /* in {board}:21 */
\t\t\t\talert-gpios = < &gpioc 0xe 0x11 >; /* in {board}:22 */
\t\t\t\tfull-scale-microamp = < 0x3d090 >; /* in {board}:23 */
\t\t\t}};
\t\t}};
\t}};

\t/* node '/leds' defined in {board}:7 */
\tleds {{
\t\tcompatible = "gpio-leds"; /* in {board}:8 */

\t\t/* node '/leds/lamp' defined in {board}:9 */
\t\tlamp: lamp {{
\t\t\tgpios = < &gpioa 0x0 0x1 >; /* in {board}:10 */
\t\t}};
\t}};
}};
"""


ORDS = {"/soc/pin-controller@48000000/gpio@48000000": 3, "/soc/pin-controller@48000000/gpio@48000800": 4, "/soc/i2c@40005400": 5,
        "/soc/i2c@40005400/gauge@36": 6, "/leds": 7}


def generated_header() -> str:
    out = ['#define DT_N_PATH "/"', "#define DT_N_ORD 0"]
    for path, n in ORDS.items():
        token = "DT_N" + "".join("_S_" + "".join(c if c.isalnum() else "_" for c in part) for part in path.strip("/").split("/"))
        out += [f'#define {token}_PATH "{path}"', f"#define {token}_ORD {n}"]
    return "\n".join(out) + "\n"


def elf(path: Path, handler_irq: int = I2C_IRQ, rodata_text: bytes = b"") -> None:
    funcs = [("main", 0x100, 24), ("gauge_read", 0x120, 32), ("i2c_isr", 0x140, 16), ("z_irq_spurious", 0x160, 4), ("z_init", 0x170, 8)]
    text = bytes(0x200)
    table = b"".join(struct.pack("<II", 0, (FLASH + (0x140 if i == handler_irq else 0x160)) | 1) for i in range(NUM_IRQS))
    limits_at = 0x1010 + len(rodata_text) + (-len(rodata_text) % 4)
    rodata = bytes(16) + rodata_text + bytes(limits_at - 0x1010 - len(rodata_text) + 12)
    sections = [(".text", 0x6, FLASH, text), (".rodata", 0x2, FLASH + 0x1000, rodata), ("sw_isr_table", 0x2, FLASH + 0x2000, table)]
    symbols = [(name, FLASH + off | 1, size, 2, 1) for name, off, size in funcs]
    symbols += [(f"__device_dts_ord_{n}", FLASH + 0x1000 + 4 * k, 4, 1, 2) for k, n in enumerate(sorted(ORDS.values()))]
    symbols += [("kelp_limits", FLASH + limits_at, 12, 1, 2), ("_sw_isr_table", FLASH + 0x2000, len(table), 1, 3)]
    strtab = b"\0"
    entries = [bytes(16)]
    for name, value, size, typ, shndx in symbols:
        entries.append(struct.pack("<IIIBBH", len(strtab), value, size, (1 << 4) | typ, 0, shndx))
        strtab += name.encode() + b"\0"
    comment = b"GCC: (Invented SDK 0.1) 13.2.0\0"
    names = [s[0] for s in sections] + [".comment", ".symtab", ".strtab", ".shstrtab"]
    shstr = b"\0" + b"".join(n.encode() + b"\0" for n in names)
    offsets = {n: shstr.index(n.encode() + b"\0") for n in names}
    body = bytearray(52)
    headers = [bytes(40)]

    def add(name: str, typ: int, flags: int, addr: int, data: bytes, link: int = 0, info: int = 0, entsize: int = 0) -> None:
        off = len(body)
        body.extend(data)
        headers.append(struct.pack("<IIIIIIIIII", offsets[name], typ, flags, addr, off, len(data), link, info, 4, entsize))

    for name, flags, addr, data in sections:
        add(name, 1, flags, addr, data)
    add(".comment", 1, 0, 0, comment)
    symtab_index = len(headers)
    add(".symtab", 2, 0, 0, b"".join(entries), link=symtab_index + 1, info=1, entsize=16)
    add(".strtab", 3, 0, 0, strtab)
    add(".shstrtab", 3, 0, 0, shstr)
    shoff = len(body)
    ident = b"\x7fELF" + bytes([1, 1, 1]) + bytes(9)
    body[0:52] = ident + struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, FLASH, 0, shoff, 0, 52, 0, 0, 40, len(headers), len(headers) - 1)
    body.extend(b"".join(headers))
    path.write_bytes(bytes(body))


def ninja_deps(path: Path, deps: dict[str, list[str]]) -> None:
    out = bytearray(b"# ninjadeps\n" + struct.pack("<i", 4))
    ids: dict[str, int] = {}

    def node(p: str) -> int:
        if p not in ids:
            raw = p.encode()
            raw += b"\0" * (-len(raw) % 4)
            ids[p] = len(ids)
            out.extend(struct.pack("<I", len(raw) + 4) + raw + struct.pack("<i", ~ids[p]))
        return ids[p]

    for target, ins in deps.items():
        o = node(target)
        idx = [node(i) for i in ins]
        rec = struct.pack("<iq", o, 0) + b"".join(struct.pack("<i", i) for i in idx)
        out.extend(struct.pack("<I", 0x80000000 | len(rec)) + rec)
    path.write_bytes(bytes(out))


def build(folder: Path, each: str = "kelp-fw", handler_irq: int = I2C_IRQ, sample_ms: int = 500, shift: int = 0, revision: str = "B") -> Path:
    fw_at = f"{TOP}/.each/{each}"
    zephyr_at = f"{TOP}/zephyr"
    binary = f"{fw_at}/build"
    z = folder / "zephyr"
    write(folder / "CMakeCache.txt", f"ZEPHYR_BASE:PATH={zephyr_at}\nAPPLICATION_SOURCE_DIR:PATH={fw_at}/{APP}\n"
                                      f"APPLICATION_BINARY_DIR:PATH={binary}\nBOARD:STRING=kelpboard\nCONF_FILE:STRING={fw_at}/{APP}/prj.conf\n"
                                      f"DTC_OVERLAY_FILE:STRING=\nZEPHYR_TOOLCHAIN_VARIANT:STRING=invented\n")
    write(folder / "build_info.yml", "cmake:\n  application:\n    source-dir: '" + f"{fw_at}/{APP}" + "'\n  board:\n    name: 'kelpboard'\n"
                                     "    path:\n     - '" + f"{fw_at}/{BOARD_DIR}" + "'\n    revision: '" + revision + "'\n  kconfig:\n    files:\n     - '" + f"{fw_at}/{BOARD_DIR}/kelpboard_defconfig" + "'\n"
                                     "     - '" + f"{fw_at}/{APP}/prj.conf" + "'\n  zephyr:\n    version: '4.9.9'\n    zephyr-base: '" + zephyr_at +
                                     "'\nwest:\n  command: '/usr/bin/west build -b kelpboard -s " + APP + " -- -DEXTRA_ZEPHYR_MODULES=" + fw_at +
                                     "'\n  topdir: '" + TOP + "'\n")
    write(folder / "zephyr_modules.txt", f'"{each}":"{fw_at}":"{fw_at}"\n')
    write(z / "zephyr.dts", compiled_dts(each, shift))
    write(z / "zephyr.dts.d", f"empty_file.o: {zephyr_at}/misc/empty_file.c \\\n {fw_at}/{BOARD_DIR}/kelpboard.dts \\\n"
                              f" {zephyr_at}/dts/kelp.dtsi \\\n {fw_at}/include/dt-bindings/kelp-gpio.h\n")
    write(z / "dts_bindings_used.txt", f"{fw_at}/dts/bindings/acme,brine-gauge.yaml\n")
    write(z / "include" / "generated" / "zephyr" / "devicetree_generated.h", generated_header())
    write(z / ".config", f"CONFIG_KELP_SAMPLE_MS={sample_ms}\nCONFIG_I2C=y\nCONFIG_GPIO=y\n# CONFIG_KELP_DEBUG is not set\n"
                         f"CONFIG_NUM_IRQS={NUM_IRQS}\nCONFIG_KELP_NAME=\"kelp\"\nCONFIG_BOARD_REVISION=\"{revision}\"\nCONFIG_KELP_HAS_GAUGE=y\n")
    write(z / "kconfig" / "sources.txt", f"{zephyr_at}/Kconfig\n{fw_at}/Kconfig\n")
    write(folder / "compile_commands.json", json.dumps([
        {"directory": binary, "command": f"/opt/sdk/bin/arm-invented-gcc -o app/CMakeFiles/app.dir/src/main.c.obj -c {fw_at}/{APP}/src/main.c",
         "file": f"{fw_at}/{APP}/src/main.c", "output": "app/CMakeFiles/app.dir/src/main.c.obj"},
        {"directory": binary, "command": f"/opt/sdk/bin/arm-invented-gcc -o zephyr/kernel/CMakeFiles/kernel.dir/init.c.obj -c {zephyr_at}/kernel/init.c",
         "file": f"{zephyr_at}/kernel/init.c", "output": "zephyr/kernel/CMakeFiles/kernel.dir/init.c.obj"}], indent=1))
    write(z / "zephyr.map", "Archive member included to satisfy reference by file (symbol)\n\napp/libapp.a(main.c.obj)\n"
                            "zephyr/kernel/libkernel.a(init.c.obj)\n\nMemory Configuration\n\nName             Origin             Length             Attributes\n"
                            "FLASH            0x08000000         0x00040000         xr\nRAM              0x20000000         0x00010000         xw\n"
                            "*default*        0x00000000         0xffffffff\n\nLinker script and memory map\n")
    ninja_deps(folder / ".ninja_deps", {"app/CMakeFiles/app.dir/src/main.c.obj": [f"{fw_at}/{APP}/src/main.c", f"{fw_at}/{APP}/src/main.h"]})
    elf(z / "zephyr.elf", handler_irq, f"WEST_TOPDIR/.each/{each}/{APP}/src/main.c".encode() + b"\0")
    return folder


def peripherals(atlas: Path) -> None:
    path = atlas / "docs" / "stm32l432-svd" / "peripherals.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for name, base in SVD_PERIPHS.items():
        data["peripherals"][name] = {"base": base, "derived_from": None, "desc": name, "group": name.rstrip("ABC") if name.startswith("GPIO") else "I2C",
                                     "irqs": [], "registers": 0, "size": "0x400", "slice": f"s/{name}.md"}
    data["interrupts"].append({"desc": ["i2c 1"], "names": ["I2C1_EV"], "peripherals": ["I2C1"], "value": I2C_IRQ})
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def make(root: Path) -> dict:
    t = tl.make(root)
    peripherals(t["atlas"])
    zephyr = root / "zephyr"
    sources(t["fw"], zephyr)
    folder = build(root / "build-a")
    request = json.loads(json.dumps(t["request"]))
    request["roots"] = {"fw": "firmware", "zephyr": "platform"}
    request["images"] = [{"name": "kelp", "binding": "zephyr", "role": "application", "target": "probe", "outputs": "build"}]
    roots = {**t["roots"], "zephyr": zephyr, "build": folder}
    return {**t, "zephyr": zephyr, "build": folder, "request": request, "roots": roots}
