from __future__ import annotations

import json
import struct
from pathlib import Path

import factstore_translation as tl

TOOLCHAIN = "Invented GNU Arm (1.2-3000.01)"
ARTIFACT = "lumen"
FLASH = 0x08000000
TEXT = 0x08000200

DEVICE_H = """#ifndef DEVICE_H
#define DEVICE_H
#include <stdint.h>
#define __IO volatile
typedef enum { Reset_IRQn = -15, TIM2_IRQn = 28 } IRQn_Type;
typedef struct {
  __IO uint32_t MODER;
  __IO uint32_t OTYPER;
  __IO uint32_t OSPEEDR;
  __IO uint32_t PUPDR;
  __IO uint32_t IDR;
  __IO uint32_t ODR;
  __IO uint32_t BSRR;
  __IO uint32_t LCKR;
  __IO uint32_t AFR[2];
} GPIO_TypeDef;
typedef struct {
  __IO uint32_t CR;
  uint32_t RESERVED0[2];
  __IO uint32_t PLLCFGR;
  uint32_t RESERVED1[15];
  __IO uint32_t AHB2ENR;
} RCC_TypeDef;
#define RCC_CR_HSEON (0x1UL << 16U)
#define RCC_CR_PLLON (0x1UL << 24U)
#define RCC_PLLCFGR_PLLSRC (0x3UL << 0U)
#define RCC_PLLCFGR_PLLSRC_HSE (0x3UL << 0U)
typedef struct {
  __IO uint32_t MEMRMP;
  __IO uint32_t CFGR1;
  __IO uint32_t EXTICR[4];
} SYSCFG_TypeDef;
#define SYSCFG ((SYSCFG_TypeDef *) 0x40010000UL)
#define PERIPH_BASE (0x40000000UL)
#define AHB2PERIPH_BASE (PERIPH_BASE + 0x08000000UL)
#define GPIOA_BASE (AHB2PERIPH_BASE + 0x0000UL)
#define GPIOB_BASE (AHB2PERIPH_BASE + 0x0400UL)
#define RCC_BASE (PERIPH_BASE + 0x21000UL)
#define GPIOA ((GPIO_TypeDef *) GPIOA_BASE)
#define GPIOB ((GPIO_TypeDef *) GPIOB_BASE)
#define RCC ((RCC_TypeDef *) RCC_BASE)
#define RCC_AHB2ENR_GPIOAEN_Pos (0U)
#define RCC_AHB2ENR_GPIOAEN (0x1UL << RCC_AHB2ENR_GPIOAEN_Pos)
#define SET_BIT(REG, BIT) ((REG) |= (BIT))
#define CLEAR_BIT(REG, BIT) ((REG) &= ~(BIT))
#define WRITE_REG(REG, VAL) ((REG) = (VAL))
#define READ_REG(REG) ((REG))
#define MODIFY_REG(REG, CLEARMASK, SETMASK) WRITE_REG((REG), (((READ_REG(REG)) & (~(CLEARMASK))) | (SETMASK)))
void NVIC_EnableIRQ(IRQn_Type IRQn);
void NVIC_SetPriority(IRQn_Type IRQn, uint32_t priority);
#endif
"""

PADS_H = """#ifndef PADS_H
#define PADS_H
#include "device.h"
#define pad_mode(port, n, mode, pull) \\
\tMODIFY_REG(GPIO##port->MODER, 3U<<(2U*n), mode<<(2U*n)); \\
\tMODIFY_REG(GPIO##port->PUPDR, 3U<<(2U*n), pull<<(2U*n));
#define pad_high(port, n) GPIO##port->BSRR = (1U << n)
#define BEACON_RATE_HZ 4u /* blink rate of the beacon pad */
#define TICK_PRIORITY (BEACON_RATE_HZ + 1U)
#define HSE_VALUE ((uint32_t)8000000)
#define LUMEN_PLL_SOURCE RCC_PLLCFGR_PLLSRC_HSE
typedef enum { mode_in, mode_out, mode_alt, mode_analog } pad_mode_t;
typedef enum { LUMEN_OK, LUMEN_BUSY } lumen_status_t;
typedef struct { GPIO_TypeDef *port; uint8_t n; } pad_t;
void board_init(void);
void blink(void);
#endif
"""

MAIN_C = """#include "pads.h"

const pad_t beacon = {GPIOB, 3};

void board_init(void)
{
\tSET_BIT(RCC->AHB2ENR, RCC_AHB2ENR_GPIOAEN);
\t// the sense input stays analog for the comparator
\tpad_mode(A, 0, mode_analog, 0);
\tpad_mode(B, 3, mode_out, 1);
\tpad_high(B, 3);
\tMODIFY_REG(SYSCFG->EXTICR[0], 0xFU << 12, 0x1U << 12);
\tSET_BIT(RCC->CR, RCC_CR_HSEON);
\tCLEAR_BIT(RCC->CR, RCC_CR_PLLON);
\tMODIFY_REG(RCC->PLLCFGR, RCC_PLLCFGR_PLLSRC, LUMEN_PLL_SOURCE);
\tSET_BIT(RCC->CR, RCC_CR_PLLON);
\tNVIC_SetPriority(TIM2_IRQn, TICK_PRIORITY);
\tNVIC_EnableIRQ(TIM2_IRQn);
}

int main(void)
{
\tboard_init();
\tblink();
\twhile (1) {}
}

void TIM2_IRQHandler(void)
{
}
"""

BLINK_C = """#include "pads.h"

struct cadence_t { uint32_t Prescaler; uint32_t Period; };
struct cadence_t cadence;
uint8_t steps[] = {BEACON_RATE_HZ, 2};

void blink(void)
{
\tGPIOB->ODR = 0;
}

uint8_t cadence_setup(uint8_t level)
{
\tuint8_t scratch = level;
\tcadence.Prescaler = 47;
\tcadence.Period = 10-1;
\tif (!level) return LUMEN_BUSY;
\tuint8_t frame[3] = {level, 0x0A, BEACON_RATE_HZ};
\tframe[0] |= 0x80;
\tscratch = 2;
\treturn scratch;
}

void unused_helper(void)
{
}
"""

SOURCES = {"Core/Inc/device.h": DEVICE_H, "Core/Inc/pads.h": PADS_H, "Core/Src/main.c": MAIN_C, "Core/Src/blink.c": BLINK_C}
UNITS = ["Core/Src/blink.c", "Core/Src/main.c"]
OBJECTS = [("beacon", "Core/Src/main.c", ".rodata"), ("cadence", "Core/Src/blink.c", ".bss")]
FUNCTIONS = [("Reset_Handler", "Core/Src/main.c", 0x10), ("main", "Core/Src/main.c", 0x10), ("board_init", "Core/Src/main.c", 0x40),
             ("cadence_setup", "Core/Src/blink.c", 0x20),
             ("TIM2_IRQHandler", "Core/Src/main.c", 0x4), ("Default_Handler", "Core/Src/main.c", 0x4), ("blink", "Core/Src/blink.c", 0x10)]


def layout() -> dict[str, int]:
    out, at = {}, TEXT
    for name, _, size in FUNCTIONS:
        out[name] = at
        at += size
    for name, _, _ in OBJECTS:
        out[name] = at
        at += 8
    return out


def elf_bytes(addrs: dict[str, int]) -> bytes:
    vectors = [0x20010000, addrs["Reset_Handler"] | 1] + [addrs["Default_Handler"] | 1] * (16 + 28 - 2) + [addrs["TIM2_IRQHandler"] | 1]
    text = bytes(addrs[OBJECTS[-1][0]] + 8 - TEXT)
    sections = [("", 0, 0, 0, b""), (".isr_vector", 1, 2, FLASH, b"".join(struct.pack("<I", w) for w in vectors)),
                (".text", 1, 6, TEXT, text)]
    strtab = b"\0"
    symbols = [b"\0" * 16]
    for name, _, size in FUNCTIONS:
        symbols.append(struct.pack("<IIIBBH", len(strtab), addrs[name] | 1, size, 0x12, 0, 2))
        strtab += name.encode() + b"\0"
    for name, _, _ in OBJECTS:
        symbols.append(struct.pack("<IIIBBH", len(strtab), addrs[name], 8, 0x11, 0, 2))
        strtab += name.encode() + b"\0"
    sections += [(".symtab", 2, 0, 0, b"".join(symbols)), (".strtab", 3, 0, 0, strtab)]
    shstr = b"\0"
    names = []
    for s in sections + [(".shstrtab", 3, 0, 0, b"")]:
        names.append(len(shstr) if s[0] else 0)
        if s[0]:
            shstr += s[0].encode() + b"\0"
    sections.append((".shstrtab", 3, 0, 0, shstr))
    body, offsets = b"", []
    for s in sections:
        offsets.append(52 + len(body))
        body += s[4]
    shoff = 52 + len(body)
    headers = b""
    for k, (name, kind, flags, addr, data) in enumerate(sections):
        link = len(sections) - 2 if name == ".symtab" else 0
        headers += struct.pack("<IIIIIIIIII", names[k], kind, flags, addr, offsets[k] if k else 0, len(data), link, 0, 4, 16 if kind == 2 else 0)
    ident = b"\x7fELF\x01\x01\x01" + b"\0" * 9
    head = ident + struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, addrs["Reset_Handler"] | 1, 0, shoff, 0, 52, 0, 0, 40, len(sections), len(sections) - 1)
    return head + body + headers


def listing(addrs: dict[str, int]) -> str:
    def call(at: int, target: str) -> str:
        return f" {at:x}:\tf000 f800 \tbl\t{addrs[target]:x} <{target}>\n"
    rows = [f"\n{ARTIFACT}.elf:     file format elf32-littlearm\n\nSections:\nIdx Name Size\n\nDisassembly of section .text:\n\n"]
    rows.append(f"{addrs['Reset_Handler']:08x} <Reset_Handler>:\n  bl main\n" + call(addrs["Reset_Handler"], "main") + "\n")
    rows.append(f"{addrs['main']:08x} <main>:\nint main(void)\n{{\n {addrs['main']:x}:\tb580      \tpush\t{{r7, lr}}\n\tboard_init();\n"
                + call(addrs["main"] + 2, "board_init") + "\tblink();\n" + call(addrs["main"] + 6, "blink") + "\n")
    rows.append(f"{addrs['board_init']:08x} <board_init>:\nvoid board_init(void)\n{{\n {addrs['board_init']:x}:\tb480      \tpush\t{{r7}}\n"
                "\tNVIC_EnableIRQ(TIM2_IRQn);\n" + call(addrs["board_init"] + 0x20, "TIM2_IRQHandler") + "\n")
    for name in ("TIM2_IRQHandler", "Default_Handler", "blink", "cadence_setup"):
        rows.append(f"{addrs[name]:08x} <{name}>:\n {addrs[name]:x}:\t4770      \tbx\tlr\n\n")
    return "".join(rows)


def link_map(addrs: dict[str, int], tool: str) -> str:
    rows = ["Archive member included to satisfy reference by file (symbol)\n\n", "Discarded input sections\n\n",
            f" .text          0x0000000000000000        0x0 {tool}/lib/crti.o\n",
            " .text.unused_helper\n                0x0000000000000000        0x8 ./Core/Src/blink.o\n",
            " .group         0x0000000000000000        0xc ./Core/Src/main.o\n\n",
            "Memory Configuration\n\nName             Origin             Length             Attributes\n",
            "FLASH            0x0000000008000000 0x0000000000040000 xr\nRAM              0x0000000020000000 0x0000000000010000 xrw\n",
            "*default*        0x0000000000000000 0xffffffffffffffff\n\nLinker script and memory map\n\n"]
    for name, unit, size in FUNCTIONS:
        obj = "./" + unit.replace(".c", ".o")
        rows.append(f" .text.{name}\n                0x{addrs[name]:016x}     0x{size:x} {obj}\n                0x{addrs[name]:016x}                {name}\n")
    for name, unit, section in OBJECTS:
        rows.append(f" {section}.{name} 0x{addrs[name]:016x}        0x8 ./{unit.replace('.c', '.o')}\n")
    return "".join(rows)


def write_build(folder: Path, fw: Path, prefix: str) -> Path:
    addrs = layout()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{ARTIFACT}.elf").write_bytes(elf_bytes(addrs))
    (folder / f"{ARTIFACT}.list").write_text(listing(addrs))
    (folder / f"{ARTIFACT}.map").write_text(link_map(addrs, prefix + "/toolchain"))
    flags = ("-mcpu=cortex-m4 -std=gnu11 -g3 -DDEBUG -DLUMEN_BOARD=2 -c -I../Core/Inc -O0 -ffunction-sections -Wall -MMD -MP "
             '-MF"$(@:%.o=%.d)" -MT"$@"')
    (folder / "makefile").write_text(f"# Toolchain: {TOOLCHAIN}\n\nBUILD_ARTIFACT_NAME := {ARTIFACT}\n\n{ARTIFACT}.elf: $(OBJS) "
                                     f'{prefix}\\LUMEN_FLASH.ld\n\tarm-gcc -o "{ARTIFACT}.elf" @"objects.list" -T"{prefix}\\LUMEN_FLASH.ld"\n')
    (folder / "objects.list").write_text("".join(f'"./{u.replace(".c", ".o")}"\n' for u in UNITS))
    sub = folder / "Core" / "Src"
    sub.mkdir(parents=True, exist_ok=True)
    srcs = "".join(f"../{u} \\\n" for u in UNITS).rstrip(" \\\n") + " \n"
    objs = "".join(f"./{u.replace('.c', '.o')} \\\n" for u in UNITS).rstrip(" \\\n") + " \n"
    (sub / "subdir.mk").write_text(f"C_SRCS += \\\n{srcs}\nOBJS += \\\n{objs}\n"
                                   f'Core/Src/%.o Core/Src/%.su: ../Core/Src/%.c Core/Src/subdir.mk\n\tarm-gcc "$<" {flags} -o "$@"\n')
    for u in UNITS:
        stem = Path(u).stem
        absolute = f"{prefix}\\core\\inc\\device.h".lower()
        (sub / f"{stem}.d").write_text(f"Core/Src/{stem}.o: ../{u} \\\r\n ../Core/Inc/pads.h {absolute}\r\n../Core/Inc/pads.h:\r\n")
    return folder


def make(root: Path) -> dict:
    t = tl.make(root)
    for rel, text in SOURCES.items():
        path = t["fw"] / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (t["fw"] / ".project").write_text("<projectDescription><name>lumen</name></projectDescription>\n")
    (t["fw"] / "LUMEN_FLASH.ld").write_text("MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 256K }\n")
    svd = t["atlas"] / "docs" / "stm32l432-svd"
    peripherals = json.loads((svd / "peripherals.json").read_text())
    for name, base in (("GPIOA", "0x48000000"), ("GPIOB", "0x48000400"), ("SYSCFG", "0x40010000")):
        peripherals["peripherals"][name] = {"base": base, "derived_from": None, "desc": "port", "group": "GPIO", "irqs": [], "registers": 4,
                                            "size": "0x400", "slice": f"s/{name}.md"}
    (svd / "peripherals.json").write_text(json.dumps(peripherals, indent=1, sort_keys=True) + "\n")
    regs, fields = [], []
    for port, base in (("GPIOA", 0x48000000), ("GPIOB", 0x48000400)):
        for reg, off in (("MODER", 0), ("OTYPER", 4), ("PUPDR", 0xC), ("ODR", 0x14), ("BSRR", 0x18)):
            rid = f"stm32l432.reg.{port}.{reg}"
            regs.append(tl.record("stm32l432-svd", "register", rid, "deterministic", None, addr=hex(base + off), name=reg, reset="0x0",
                                  width=32, src="svd", q=None))
            for n in range(16):
                if reg in ("MODER", "PUPDR"):
                    name, bits = ("MODE" if reg == "MODER" else "PUPD") + str(n), [2 * n + 1, 2 * n]
                elif reg == "BSRR":
                    fields.append(tl.record("stm32l432-svd", "field", f"{rid}.BR{n}", "deterministic", None, reg=rid, name=f"BR{n}",
                                            bits=[n + 16, n + 16], src="svd", q=None))
                    name, bits = f"BS{n}", [n, n]
                else:
                    name, bits = ("OT" if reg == "OTYPER" else "OD") + str(n), [n, n]
                fields.append(tl.record("stm32l432-svd", "field", f"{rid}.{name}", "deterministic", None, reg=rid, name=name, bits=bits,
                                        src="svd", q=None))
    regs.append(tl.record("stm32l432-svd", "register", "stm32l432.reg.RCC.AHB2ENR", "deterministic", None, addr="0x4002104c",
                          name="AHB2ENR", reset="0x0", width=32, src="svd", q=None))
    fields.append(tl.record("stm32l432-svd", "field", "stm32l432.reg.RCC.AHB2ENR.GPIOAEN", "deterministic", None,
                            reg="stm32l432.reg.RCC.AHB2ENR", name="GPIOAEN", bits=[0, 0], src="svd", q=None))
    for reg, off, rows in (("CR", 0, (("HSEON", 16, "HSE clock enable"), ("PLLON", 24, "Main PLL enable"))),
                           ("PLLCFGR", 0xC, (("PLLSRC", 0, "Main PLL entry clock source"),))):
        rid = f"stm32l432.reg.RCC.{reg}"
        regs.append(tl.record("stm32l432-svd", "register", rid, "deterministic", None, addr=hex(0x40021000 + off), name=reg,
                              reset="0x0", width=32, src="svd", q=None))
        for name, lsb, desc in rows:
            width = 2 if name == "PLLSRC" else 1
            fields.append(tl.record("stm32l432-svd", "field", f"{rid}.{name}", "deterministic", None, reg=rid, name=name,
                                    bits=[lsb + width - 1, lsb], desc=desc, src="svd", q=None))
    regs.append(tl.record("stm32l432-svd", "register", "stm32l432.reg.SYSCFG.EXTICR1", "deterministic", None, addr="0x40010008",
                          name="EXTICR1", reset="0x0", width=32, src="svd", q=None))
    fields += [tl.record("stm32l432-svd", "field", f"stm32l432.reg.SYSCFG.EXTICR1.EXTI{n}", "deterministic", None,
                         reg="stm32l432.reg.SYSCFG.EXTICR1", name=f"EXTI{n}", bits=[4 * n + 3, 4 * n], src="svd", q=None) for n in range(4)]
    tl.lines(svd / "records" / "gpio.jsonl", regs + fields)
    build_a = write_build(root / "build-a", t["fw"], "C:\\Work\\lumen-a")
    build_b = write_build(root / "build-b", t["fw"], "D:\\Other\\Lumen-B")
    request = json.loads(json.dumps(t["request"]))
    request["state"] = {"exclude": ["embarch/"]}
    request["images"][0].update(unbuilt=None, outputs=str(build_a), configuration="Debug", emulate=False,
                                recipe={"by": "project", "steps": ["the IDE's headless build of lumen/Debug"]})
    return {**t, "build_a": build_a, "build_b": build_b, "request": request}
