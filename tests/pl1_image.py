from __future__ import annotations

import glob
import gzip
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

FW = Path(__file__).resolve().parent / "fixtures" / "pl1" / "fw"
DUMPS = FW / "dumps"
PREFIX = "arm-zephyr-eabi-"
CFLAGS = ["-mcpu=cortex-m4", "-mthumb", "-Os", "-gdwarf-4", "-ffunction-sections", "-fdata-sections", "-fno-common",
          "-ffreestanding", "-fno-builtin", "-fno-asynchronous-unwind-tables", "-fno-unwind-tables", "-Wall",
          "-DCONFIG_POWER_MGR_PERIOD_MS=1000"]
ROOTS = {"fw": "/pl1/fw", "zephyr": "/pl1/zephyr"}


def toolchain() -> Path | None:
    found = shutil.which(PREFIX + "gcc")
    if found:
        return Path(found).parent
    home = Path.home()
    for pattern in ("zephyr-sdk-*/arm-zephyr-eabi/bin", "zephyr-sdk-*/gnu/arm-zephyr-eabi/bin"):
        for d in sorted(glob.glob(str(home / pattern)), reverse=True):
            if (Path(d) / (PREFIX + "gcc")).is_file():
                return Path(d)
    return None


def sources() -> list[Path]:
    return sorted(p for root in ROOTS for p in (FW / root).rglob("*.c"))


def build(out: Path, bin_dir: Path, opt: str = "-Os") -> Path:
    out.mkdir(parents=True, exist_ok=True)
    gcc = str(bin_dir / (PREFIX + "gcc"))
    maps = [f"-fdebug-prefix-map={FW / root}={dest}" for root, dest in ROOTS.items()]
    incs = ["-I", str(FW / "zephyr" / "include"), "-I", str(FW / "fw" / "include")]
    objs = []
    for i, src in enumerate(sources()):
        obj = out / f"{i:02d}_{src.stem}.o"
        flags = [opt if f == "-Os" else f for f in CFLAGS]
        subprocess.run([gcc, *flags, *maps, *incs, "-c", str(src), "-o", str(obj)], check=True)
        objs.append(str(obj))
    elf = out / "zephyr.elf"
    subprocess.run([gcc, "-mcpu=cortex-m4", "-mthumb", "-nostdlib", "-nostartfiles", "-T", str(FW / "pl1.ld"),
                    "-o", str(elf), *objs, "-lgcc"], check=True)
    return elf


def tool_text(bin_dir: Path, tool: str, args: list[str], elf: Path) -> str:
    return subprocess.run([str(bin_dir / (PREFIX + tool)), *args, str(elf)], check=True, capture_output=True,
                          text=True).stdout


def write_dumps(elf: Path, bin_dir: Path, dest: Path) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from embarch_atlas import flowread, shellcmds
    dest.mkdir(parents=True, exist_ok=True)
    nm = tool_text(bin_dir, "nm", ["-l", "--defined-only", "-S"], elf)
    (dest / "symbols.txt").write_text(nm, encoding="utf-8")
    (dest / "disasm.txt").write_text(tool_text(bin_dir, "objdump", ["-d", "--no-show-raw-insn"], elf), encoding="utf-8")
    with gzip.GzipFile(dest / "info.txt.gz", "wb", mtime=0) as f:
        f.write(tool_text(bin_dir, "readelf", ["--debug-dump=info"], elf).encode("utf-8"))
    (dest / "rodata.json").write_text(json.dumps(flowread.Image.from_elf(elf).dump(), indent=1) + "\n", encoding="utf-8")
    from embarch_atlas import graph
    lines = {s["addr"]: (s["file"], s["line"]) for s in graph.parse_nm(nm) if s["file"] and s["line"]}
    inv = shellcmds.inventory(elf, lines, {"SHELL": "y"})
    inv["elf"] = {"name": "zephyr.elf", "mtime": 0, "size": 0, "sha256": flowread.Image.from_elf(elf).sha16}
    (dest / "shell.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def flow_of_fixture(features: dict | None = None, dumps: Path = DUMPS) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from embarch_atlas import flow, graph
    roots = graph.Roots(Path("/"), {"build": {"fw": ROOTS["fw"], "zephyr_base": ROOTS["zephyr"]}})
    if features is None:
        features = json.loads((FW.parent / "features.json").read_text(encoding="utf-8"))
    return flow.build(flow.Dumps.from_dir(dumps), roots, json.loads((FW / "dt.json").read_text(encoding="utf-8")),
                      json.loads((FW / "kconfig.json").read_text(encoding="utf-8")), features, "pl1@a1b2c3d4e5f6",
                      log=lambda *a: None)


def write_flow() -> None:
    (FW / "flow.json").write_text(json.dumps(flow_of_fixture(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    if sys.argv[1:] == ["--flow"]:
        write_flow()
        print(f"{FW / 'flow.json'} written")
        return 0
    bin_dir = toolchain()
    if bin_dir is None:
        print("no arm-zephyr-eabi toolchain found", file=sys.stderr)
        return 1
    tmp = Path(os.environ.get("PL1_FW_BUILD", "/tmp/pl1-fw-build"))
    elf = build(tmp, bin_dir)
    write_dumps(elf, bin_dir, DUMPS)
    write_flow()
    print(f"{elf}: dumps and flow.json written to {FW}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
