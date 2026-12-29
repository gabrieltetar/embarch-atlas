from __future__ import annotations

import glob
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import factstore_translation as tl

FW = Path(__file__).resolve().parent / "fixtures" / "emulate" / "wicket"
OUTPUTS = FW / "outputs"
ARTIFACT = "wicket"
PREFIX = "arm-none-eabi-"
TOOLCHAIN = "Invented GNU Arm (2.0-3000.02)"
UNITS = ["Core/Src/main.c", "Core/Src/startup.c"]
SOURCES = ["Core/Inc/device.h", "Core/Inc/wicket.h", *UNITS, "wicket.ld"]
CPU = ["-mcpu=cortex-m4", "-mthumb", "-mfloat-abi=hard", "-mfpu=fpv4-sp-d16"]
CFLAGS = [*CPU, "-std=gnu11", "-g", "-O0", "-ffunction-sections", "-fdata-sections", "-ffreestanding", "-fno-common", "-Wall"]
CHIP = "stm32l432"
DOC = "stm32l432-svd"
GPIO = {"GPIOA": 0x48000000, "GPIOB": 0x48000400, "GPIOC": 0x48000800}
GPIO_REGISTERS = (("MODER", 0x0, "0xabffffff", "MODE", 2), ("OTYPER", 0x4, "0x0", "OT", 1), ("OSPEEDR", 0x8, "0x0", "OSPEED", 2),
                  ("PUPDR", 0xC, "0x0", "PUPD", 2), ("ODR", 0x14, "0x0", "OD", 1), ("BSRR", 0x18, "0x0", None, 1),
                  ("AFRL", 0x20, "0x0", "AFSEL", 4))
TIM2_REGISTERS = (("CR1", 0x0, (("CEN", 0, 1),)), ("CNT", 0x24, (("CNT", 0, 32),)), ("ARR", 0x2C, (("ARR", 0, 32),)),
                  ("CCR3", 0x3C, (("CCR3", 0, 16),)))
RCC_REGISTERS = (("CR", 0x0, "0x500", (("HSION", 8, 1), ("HSIRDY", 10, 1), ("HSEON", 16, 1), ("HSERDY", 17, 1))),
                 ("AHB2ENR", 0x4C, "0x0", (("GPIOAEN", 0, 1), ("GPIOBEN", 1, 1), ("GPIOCEN", 2, 1))))
IMAGE = "wicket"


def toolchain() -> Path | None:
    found = shutil.which(PREFIX + "gcc")
    if found:
        return Path(found).parent
    for d in sorted(glob.glob("/opt/gcc-arm-none-eabi-*/bin"), reverse=True):
        if (Path(d) / (PREFIX + "gcc")).is_file():
            return Path(d)
    return None


def rebuild(bin_dir: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "wicket"
        for rel in SOURCES:
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(FW / rel, tree / rel)
        build = tree / "build"
        (build / "Core" / "Src").mkdir(parents=True)
        maps = [f"-fdebug-prefix-map={build}=.", f"-fdebug-prefix-map={bin_dir.parent}=/toolchain"]
        objs = []
        for unit in UNITS:
            obj = "./" + unit.replace(".c", ".o")
            subprocess.run([str(bin_dir / (PREFIX + "gcc")), *CFLAGS, *maps, "-I../Core/Inc", "-MMD", "-MP", "-c", "../" + unit, "-o", obj],
                           cwd=build, check=True)
            objs.append(obj)
        subprocess.run([str(bin_dir / (PREFIX + "gcc")), *CPU, "-nostdlib", "-nostartfiles", "-Wl,-n", "-T", "../wicket.ld", f"-Wl,-Map={ARTIFACT}.map",
                        "-o", f"{ARTIFACT}.elf", *objs], cwd=build, check=True)
        listing = subprocess.run([str(bin_dir / (PREFIX + "objdump")), "-h", "-S", f"{ARTIFACT}.elf"], cwd=build, check=True,
                                 capture_output=True, text=True).stdout
        OUTPUTS.mkdir(parents=True, exist_ok=True)
        shutil.copy(build / f"{ARTIFACT}.elf", OUTPUTS / f"{ARTIFACT}.elf")
        shutil.copy(build / f"{ARTIFACT}.map", OUTPUTS / f"{ARTIFACT}.map")
        (OUTPUTS / f"{ARTIFACT}.list").write_text(listing)


def write_build(folder: Path, prefix: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in (f"{ARTIFACT}.elf", f"{ARTIFACT}.map", f"{ARTIFACT}.list"):
        shutil.copy(OUTPUTS / name, folder / name)
    flags = " ".join(CFLAGS) + ' -I../Core/Inc -MMD -MP -MF"$(@:%.o=%.d)" -MT"$@"'
    (folder / "makefile").write_text(f"# Toolchain: {TOOLCHAIN}\n\nBUILD_ARTIFACT_NAME := {ARTIFACT}\n\n{ARTIFACT}.elf: $(OBJS) "
                                     f'{prefix}\\wicket.ld\n\tarm-gcc -o "{ARTIFACT}.elf" @"objects.list" -T"{prefix}\\wicket.ld"\n')
    (folder / "objects.list").write_text("".join(f'"./{u.replace(".c", ".o")}"\n' for u in UNITS))
    sub = folder / "Core" / "Src"
    sub.mkdir(parents=True, exist_ok=True)
    srcs = "".join(f"../{u} \\\n" for u in UNITS).rstrip(" \\\n") + " \n"
    objs = "".join(f"./{u.replace('.c', '.o')} \\\n" for u in UNITS).rstrip(" \\\n") + " \n"
    (sub / "subdir.mk").write_text(f"C_SRCS += \\\n{srcs}\nOBJS += \\\n{objs}\n"
                                   f'Core/Src/%.o Core/Src/%.su: ../Core/Src/%.c Core/Src/subdir.mk\n\tarm-gcc "$<" {flags} -o "$@"\n')
    for u in UNITS:
        stem = Path(u).stem
        headers = " ../Core/Inc/wicket.h ../Core/Inc/device.h" if stem == "main" else ""
        (sub / f"{stem}.d").write_text(f"Core/Src/{stem}.o: ../{u}{headers}\r\n")
    return folder


def svd_records() -> list[dict]:
    rows = []

    def register(periph: str, name: str, addr: int, reset: str) -> str:
        rid = f"{CHIP}.reg.{periph}.{name}"
        rows.append(tl.record(DOC, "register", rid, "deterministic", None, addr=hex(addr), name=name, reset=reset, width=32, src="svd", q=None))
        return rid

    def field(rid: str, name: str, lsb: int, width: int) -> None:
        rows.append(tl.record(DOC, "field", f"{rid}.{name}", "deterministic", None, reg=rid, name=name, bits=[lsb + width - 1, lsb],
                              src="svd", q=None))

    for port, base in GPIO.items():
        for name, off, reset, stem, width in GPIO_REGISTERS:
            rid = register(port, name, base + off, reset)
            for n in range(8 if name == "AFRL" else 16):
                if stem is None:
                    field(rid, f"BS{n}", n, 1)
                    field(rid, f"BR{n}", n + 16, 1)
                else:
                    field(rid, f"{stem}{n}", n * width, width)
    for name, off, fields in TIM2_REGISTERS:
        rid = register("TIM2", name, 0x40000000 + off, "0x0")
        for fname, lsb, width in fields:
            field(rid, fname, lsb, width)
    for name, off, reset, fields in RCC_REGISTERS:
        rid = register("RCC", name, 0x40021000 + off, reset)
        for fname, lsb, width in fields:
            field(rid, fname, lsb, width)
    return rows


def make(root: Path, emulate: bool = True) -> dict:
    t = tl.make(root)
    for rel in SOURCES:
        path = t["fw"] / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FW / rel, path)
    (t["fw"] / ".project").write_text("<projectDescription><name>wicket</name></projectDescription>\n")
    svd = t["atlas"] / "docs" / DOC
    peripherals = json.loads((svd / "peripherals.json").read_text())
    for name, base in GPIO.items():
        peripherals["peripherals"][name] = {"base": hex(base), "derived_from": None, "desc": "port", "group": "GPIO", "irqs": [],
                                            "registers": len(GPIO_REGISTERS), "size": "0x400", "slice": f"s/{name}.md"}
    (svd / "peripherals.json").write_text(json.dumps(peripherals, indent=1, sort_keys=True) + "\n")
    tl.lines(svd / "records" / "wicket.jsonl", svd_records())
    build_a = write_build(root / "build-a", "C:\\Work\\wicket-a")
    build_b = write_build(root / "build-b", "D:\\Elsewhere\\Wicket-B")
    request = json.loads(json.dumps(t["request"]))
    request["state"] = {"exclude": ["embarch/"]}
    request["images"][0].update(name=IMAGE, unbuilt=None, outputs=str(build_a), configuration="Debug",
                                recipe={"by": "project", "steps": ["the IDE's headless build of wicket/Debug"]})
    if not emulate:
        request["images"][0]["emulate"] = False
    return {**t, "build_a": build_a, "build_b": build_b, "request": request}


def main() -> int:
    bin_dir = toolchain()
    if bin_dir is None:
        print("no arm-none-eabi toolchain found", file=sys.stderr)
        return 1
    rebuild(bin_dir)
    print(f"{OUTPUTS}: {ARTIFACT}.elf, .map and .list rebuilt with {bin_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
