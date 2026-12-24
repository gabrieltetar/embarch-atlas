from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

CHIP = "KX100"
TOOLCHAIN = "Invented Tools for KX (1.0)"
SOURCES = ("Src/main.c", "Src/kx_it.c")
HAL_SOURCES = ("Src/kx_hal_gpio.c", "Src/kx_hal_tmr.c")

DEVICE_H = """#ifndef KX_DEVICE_H
#define KX_DEVICE_H
#include <stdint.h>
typedef struct { volatile uint32_t MODER; volatile uint32_t PUPDR; volatile uint32_t BSRR; } GPIO_TypeDef;
typedef struct { volatile uint32_t CR; volatile uint32_t ENR; } RCC_TypeDef;
typedef struct { volatile uint32_t CR1; volatile uint32_t PSC; volatile uint32_t ARR; } TMR_TypeDef;
typedef enum { EXTI4_15_IRQn = 7, TMR2_IRQn = 15 } IRQn_Type;
#define PERIPH_BASE 0x40000000UL
#define TMR2_BASE (PERIPH_BASE + 0x00000000UL)
#define RCC_BASE (PERIPH_BASE + 0x00021000UL)
#define GPIOA_BASE 0x50000000UL
#define GPIOC_BASE (GPIOA_BASE + 0x00000800UL)
#define TMR2 ((TMR_TypeDef *) TMR2_BASE)
#define RCC ((RCC_TypeDef *) RCC_BASE)
#define GPIOA ((GPIO_TypeDef *) GPIOA_BASE)
#define GPIOC ((GPIO_TypeDef *) GPIOC_BASE)
#define RCC_ENR_GPIOAEN (0x1UL << 0U)
#define RCC_ENR_TMR2EN (0x1UL << 4U)
#define RCC_ENR_GPIOCEN (0x1UL << 2U)
#define RCC_CR_DRV (0x3UL << 3U)
#define SET_BIT(REG, BIT) ((REG) |= (BIT))
#define CLEAR_BIT(REG, BIT) ((REG) &= ~(BIT))
#define READ_REG(REG) ((REG))
#define WRITE_REG(REG, VAL) ((REG) = (VAL))
#define MODIFY_REG(REG, CLEARMASK, SETMASK) WRITE_REG((REG), (((READ_REG(REG)) & (~(CLEARMASK))) | (SETMASK)))
static inline __attribute__((always_inline)) void __set_CONTROL(uint32_t control)
{
  __asm volatile ("" : : "r" (control) : "memory");
}
static inline __attribute__((always_inline)) void __set_PSP(uint32_t stack)
{
  __asm volatile ("" : : "r" (stack) : "memory");
}
#endif
"""

HAL_H = """#ifndef KX_HAL_H
#define KX_HAL_H
#include "kx_device.h"
typedef struct { uint32_t Pin; uint32_t Mode; uint32_t Pull; uint32_t Speed; } GPIO_InitTypeDef;
typedef struct { TMR_TypeDef *Instance; struct { uint32_t Prescaler; uint32_t Period; } Init; } TMR_HandleTypeDef;
#define GPIO_PIN_0 ((uint16_t)0x0001)
#define GPIO_PIN_5 ((uint16_t)0x0020)
#define GPIO_PIN_13 ((uint16_t)0x2000)
#define GPIO_MODE_INPUT 0x00000000u
#define GPIO_MODE_OUTPUT_PP 0x00000001u
#define GPIO_MODE_OUTPUT_OD 0x00000011u
#define GPIO_MODE_IT_FALLING 0x10220000u
#define GPIO_NOPULL 0x00000000u
#define GPIO_PULLUP 0x00000001u
#define GPIO_PULLDOWN 0x00000002u
#define GPIO_SPEED_FREQ_LOW 0x00000000u
#define GPIO_SPEED_FREQ_HIGH 0x00000002u
#define __HAL_RCC_GPIOA_CLK_ENABLE() do { SET_BIT(RCC->ENR, RCC_ENR_GPIOAEN); } while(0U)
#define __HAL_RCC_TMR2_CLK_ENABLE() do { SET_BIT(RCC->ENR, RCC_ENR_TMR2EN); } while(0U)
#define RCC_DRIVE_LOW 0x00000000U
#define RCC_DRIVE_HIGH (0x3UL << 3U)
#define __HAL_RCC_DRIVE_CONFIG(DRIVE) MODIFY_REG(RCC->CR, RCC_CR_DRV, (DRIVE))
void HAL_GPIO_Init(GPIO_TypeDef *GPIOx, GPIO_InitTypeDef *init);
void HAL_NVIC_SetPriority(IRQn_Type IRQn, uint32_t pre, uint32_t sub);
void HAL_NVIC_EnableIRQ(IRQn_Type IRQn);
int HAL_TMR_Init(TMR_HandleTypeDef *htmr);
#endif
"""

HAL_GPIO_C = """#include "kx_hal.h"
void HAL_GPIO_Init(GPIO_TypeDef *GPIOx, GPIO_InitTypeDef *init)
{
  GPIOx->MODER = init->Mode;
  GPIOx->PUPDR = init->Pull;
}
void HAL_NVIC_SetPriority(IRQn_Type IRQn, uint32_t pre, uint32_t sub)
{
  (void)IRQn; (void)pre; (void)sub;
}
void HAL_NVIC_EnableIRQ(IRQn_Type IRQn)
{
  (void)IRQn;
}
void HAL_GPIO_DeInit(GPIO_TypeDef *GPIOx)
{
  GPIOx->MODER = 0xFFFFFFFFu;
}
"""

HAL_TMR_C = """#include "kx_hal.h"
int HAL_TMR_Init(TMR_HandleTypeDef *htmr)
{
  if (htmr == 0)
  {
    return 1;
  }
  htmr->Instance->PSC = htmr->Init.Prescaler;
  htmr->Instance->ARR = htmr->Init.Period;
  return 0;
}
"""

MAIN_H = """#ifndef MAIN_H
#define MAIN_H
#include "kx_hal.h"
#define LAMP_PIN GPIO_PIN_5
#define LAMP_PORT GPIOA
#define KNOB_PIN GPIO_PIN_13
/* the tick runs from the 16 MHz oscillator */
#define TICK_PRESCALER (16000U - 1U)
#define TICK_PERIOD 999U
#define MODE_USER 0x01U
#define STACK_SPLIT 0x02U
#define POOL_SIZE 0x40U
#endif
"""

MAIN_C = """#include "main.h"
TMR_HandleTypeDef htmr2;
uint8_t stack_pool[POOL_SIZE];
uint8_t spare_table[16] __attribute__((section(".spareSection")));
static void lamp_init(void);
static void knob_init(void);
int main(void)
{
  lamp_init();
  knob_init();
  __HAL_RCC_DRIVE_CONFIG(RCC_DRIVE_LOW);
  __set_PSP((uint32_t)(uintptr_t)stack_pool + POOL_SIZE);
  __set_CONTROL(MODE_USER | STACK_SPLIT);
  __HAL_RCC_TMR2_CLK_ENABLE();
  htmr2.Instance = TMR2;
  htmr2.Init.Prescaler = TICK_PRESCALER;
  htmr2.Init.Period = TICK_PERIOD;
  if (HAL_TMR_Init(&htmr2) != 0)
  {
    return 1;
  }
  return 0;
}
static void lamp_init(void)
{
  GPIO_InitTypeDef s = {0};
  /* the lamp blinks at 2 Hz on the front panel */
  __HAL_RCC_GPIOA_CLK_ENABLE();
  s.Pin = LAMP_PIN;
  s.Mode = GPIO_MODE_OUTPUT_PP;
  s.Pull = GPIO_NOPULL;
  s.Speed = GPIO_SPEED_FREQ_LOW;
  HAL_GPIO_Init(LAMP_PORT, &s);
}
static void knob_init(void)
{
  GPIO_InitTypeDef s = {0};
  SET_BIT(RCC->ENR, RCC_ENR_GPIOCEN);
  s.Pin = KNOB_PIN;
  s.Mode = GPIO_MODE_IT_FALLING;
  s.Pull = GPIO_PULLUP;
  HAL_GPIO_Init(GPIOC, &s);
  HAL_NVIC_SetPriority(EXTI4_15_IRQn, 2, 0);
  HAL_NVIC_EnableIRQ(EXTI4_15_IRQn);
}
void spare_helper(void)
{
  GPIOA->BSRR = LAMP_PIN;
}
"""

IT_C = """#include "main.h"
void EXTI4_15_IRQHandler(void)
{
  GPIOC->BSRR = KNOB_PIN;
}
"""

IOC = """#MicroXplorer Configuration settings - do not modify
Mcu.Name=KX100
Mcu.Pin0=PA5
Mcu.Pin1=PC13
Mcu.Pin2=PB0
NVIC.EXTI4_15_IRQn=true\\:2\\:0\\:true\\:false
PA5.GPIO_Label=LAMP
PA5.Signal=GPIO_Output
PB0.GPIO_PuPd=GPIO_PULLDOWN
PB0.Signal=GPIO_Input
PC13.GPIO_PuPd=GPIO_NOPULL
PC13.Signal=GPXTI13
TMR2.IPParameters=Prescaler
TMR2.Prescaler=15999
"""

LINE = "\tarm-none-eabi-gcc \"$<\" -g3 -DKX100 -DUSE_HAL_DRIVER -c -I../../Inc -o \"$@\"\n"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def available() -> bool:
    return bool(shutil.which("gcc") and shutil.which("readelf"))


def tree(root: Path) -> dict:
    top = root / "tree"
    fw = top / "Projects" / "lampkit"
    hal = top / "Drivers" / "KX_HAL"
    put(hal / "Inc" / "kx_device.h", DEVICE_H)
    put(hal / "Inc" / "kx_hal.h", HAL_H)
    put(hal / "Src" / "kx_hal_gpio.c", HAL_GPIO_C)
    put(hal / "Src" / "kx_hal_tmr.c", HAL_TMR_C)
    put(fw / "Inc" / "main.h", MAIN_H)
    put(fw / "Src" / "main.c", MAIN_C)
    put(fw / "Src" / "kx_it.c", IT_C)
    put(fw / "lampkit.ioc", IOC)
    put(fw / "IDE" / ".project", "<projectDescription><name>lampkit</name></projectDescription>\n")
    return {"top": top, "fw": fw, "hal": hal}


def build(t: dict, out: Path) -> Path:
    fw, hal = t["fw"], t["hal"]
    folder = fw / "IDE" / "Debug"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    objects = []
    rules = {"Application/User": [fw / s for s in SOURCES], "Drivers/KX_HAL": [hal / s for s in HAL_SOURCES]}
    for sub, sources in rules.items():
        (folder / sub).mkdir(parents=True, exist_ok=True)
        lines = [f"# Toolchain: {TOOLCHAIN}\n", "C_SRCS += \\\n"] + [f"{s} \\\n" for s in sources[:-1]] + [f"{sources[-1]} \n", "\n"]
        for s in sources:
            obj = folder / sub / (s.stem + ".o")
            subprocess.run(["gcc", "-c", "-g3", "-gdwarf-4", "-O0", "-ffunction-sections", "-fdata-sections", "-fno-pie", "-MMD", "-MP",
                            "-DKX100", "-DUSE_HAL_DRIVER", f"-I{fw / 'Inc'}", f"-I{hal / 'Inc'}", str(s), "-o", str(obj)],
                           check=True, cwd=folder)
            objects.append(obj)
            lines += [f"{sub}/{s.stem}.o: {s} {sub}/subdir.mk\n", LINE]
        (folder / sub / "subdir.mk").write_text("".join(lines), encoding="utf-8")
    subprocess.run(["gcc", "-no-pie", "-o", str(folder / "lampkit.elf"), *map(str, objects), "-Wl,--gc-sections", f"-Wl,-Map={folder / 'lampkit.map'}"],
                   check=True, cwd=folder)
    (folder / "makefile").write_text(f"# Toolchain: {TOOLCHAIN}\nBUILD_ARTIFACT_NAME := lampkit\n", encoding="utf-8")
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(folder, out, ignore=shutil.ignore_patterns("*.o"))
    return out


def atlas(root: Path, t: dict) -> dict:
    hw = root / "hw"
    atlas = hw / "embarch" / "atlas"
    hardware = hw / "embarch" / "hardware"
    schematic = put(hardware / "lampkit main.pdf", "invented schematic")
    svd = put(hardware / "KX100.svd", "invented svd")
    put(atlas / "atlas.toml", f'[project]\nfw = "{hw}"\nsources = "embarch/hardware"\n\n[mcu]\npart = "{CHIP}"\nref = "Main:U1"\n\n'
        '[[boards]]\nlabel = "Main"\npdf = "lampkit main.pdf"\n')
    docs = [("lampkit main.pdf", sha(schematic.read_bytes()), "schematic"), ("KX100.svd", sha(svd.read_bytes()), "other")]
    put(atlas / "inventory" / "manifest.json", json.dumps({"documents": [{"file": f, "sha256": s, "kind": k} for f, s, k in docs]}))
    pins = {"1": ("PA5", "LAMP"), "2": ("PC13", "KNOB"), "3": ("PB0", "SPARE"), "4": ("PA0", "TEST"), "5": ("VDD", "VCC")}
    nets = {}
    for n, (_, net) in pins.items():
        nets.setdefault(net, {"auto": False, "crosscheck": "agree", "labels": 1, "pins": [], "ports": 0, "sheets": ["Main"]})["pins"].append(f"U1-{n}")
    netlist = {"board": "Main", "components": {"U1": {"dni": False, "mpn": "KX100-Q", "pages": [1], "parts": [], "sheets": ["Main"], "value": None,
                                                     "pins": {n: {"crosscheck": "agree", "name": name, "net": net} for n, (name, net) in pins.items()}}},
               "nets": nets, "sheets": {"Main": {"page": 1, "parent": None}}, "source": {"file": "lampkit main.pdf", "sha256": docs[0][1]}}
    put(atlas / "boards" / "Main" / "netlist.json", json.dumps(netlist, indent=1, sort_keys=True))
    folder = atlas / "docs" / "kx100-svd"
    put(folder / "doc.json", json.dumps({"doc_id": "kx100-svd", "file": "KX100.svd", "kind": "svd", "part": "kx100", "rev": "1",
                                         "sha256": docs[1][1], "tool": "invented"}))
    peripherals = {"GPIOA": ("0x50000000", "GPIO"), "GPIOC": ("0x50000800", "GPIO"), "RCC": ("0x40021000", "RCC"), "TMR2": ("0x40000000", "TMR")}
    put(folder / "peripherals.json", json.dumps({"device": CHIP, "cpu": {"name": "CM0+"}, "interrupts": [
        {"names": ["EXTI4_15"], "peripherals": [], "value": 7}, {"names": ["TMR2"], "peripherals": ["TMR2"], "value": 15}],
        "peripherals": {k: {"base": b, "group": g} for k, (b, g) in peripherals.items()}}))
    registers = [{"doc": "kx100-svd", "id": f"kx100.reg.RCC.{name}", "kind": "register", "addr": addr, "name": name, "reset": "0x0", "width": 32,
                  "prov": "deterministic"} for name, addr in (("CR", "0x40021000"), ("ENR", "0x40021004"))]
    fields = [{"doc": "kx100-svd", "id": f"kx100.reg.RCC.{reg}.{name}", "kind": "field", "reg": f"kx100.reg.RCC.{reg}", "name": name, "bits": bits,
               "prov": "deterministic"} for reg, name, bits in (("ENR", "GPIOAEN", [0, 0]), ("ENR", "GPIOCEN", [2, 2]), ("CR", "DRV", [4, 3]))]
    put(folder / "records" / "register.jsonl", "".join(json.dumps(r) + "\n" for r in registers))
    put(folder / "records" / "field.jsonl", "".join(json.dumps(r) + "\n" for r in fields))
    return {"hw": hw, "atlas": atlas}


def make(root: Path, side: str = "a") -> dict:
    t = tree(root / side)
    hw = atlas(root, t)
    folder = build(t, root / side / "out")
    request = {"project": "lampkit", "target": "lampkit", "label": "head", "roots": {"fw": "firmware", "hal": "platform"},
               "state": {"exclude": ["IDE/Debug/", "embarch/"]},
               "hardware": {"atlas": str(hw["atlas"]), "fw_root": "hw", "target": "lampkit", "boards": ["Main"]},
               "images": [{"name": "lampkit", "binding": "stm32cube", "role": "application", "target": "Projects/lampkit/IDE",
                           "platform": {"name": "KX HAL", "version": "1.0", "root": "hal"},
                           "recipe": {"by": "project", "steps": ["invented IDE build of lampkit, configuration Debug"]},
                           "outputs": "build:", "stm32cube": {"configuration": "Debug", "ioc": "Projects/lampkit/lampkit.ioc"}}]}
    roots = {"fw": t["fw"], "hal": t["hal"], "hw": hw["hw"], "atlas": hw["atlas"], "build": folder}
    return {"tree": t, "folder": folder, "request": request, "roots": roots, **hw}
