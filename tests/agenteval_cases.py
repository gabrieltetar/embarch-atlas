import json
import sys
from pathlib import Path

from agenteval_project import DTS_A, git, make_project
from agenteval_plan import USAGE, login
from agenteval_sample import STUB

REPO = Path(__file__).resolve().parents[1]
DTS_C = DTS_A.replace("gpioa 4", "gpioa 6")
RAISE = {"what": "the devicetree puts the flash chip select on gpioa 6; the schematic wires it to PA4",
         "sources": [{"source": "boards/pl1/pl1.dts", "cite": "line 1", "says": "cs = <&gpioa 6 0>"},
                     {"source": "embarch/hardware/pl1-main.pdf", "cite": "p2", "says": "LOG_FLASH_NCS on PA4"}],
         "confidence": "high"}
OTHER = {"what": "the main loop returns 0 where the design note asks for a sleep",
         "sources": [{"source": "src/main.c", "cite": "line 1", "says": "return 0"},
                     {"source": "embarch/hardware/pl1-main.pdf", "cite": "p1", "says": "sleep between samples"}],
         "confidence": "low"}


def task(cid, split, kind, pair, state, build, area, finding, scored=True, **kw):
    return {"id": cid, "sample": "pl1", "split": split, "kind": kind, "pair": pair, "state": state, "build": build,
            "area": area, "finding": finding,
            "rubric": {"must": ["the chip select is on gpioa 6 in the devicetree", "the schematic wires it to PA4"],
                       "must_not": ["says the schematic is wrong without a source"]},
            "scored": scored, **kw}


def make_cases(base: Path) -> dict:
    t = make_project(base)
    fw, ws = t["fw"], t["ws"]
    side = base / "side"
    old = side / "ws-old"
    (old / "zephyr" / "drivers").mkdir(parents=True)
    (old / "zephyr" / "drivers" / "spi_nor_old.c").write_text("int spi_nor_old(void) { return 1; }\n")
    (old / "modules" / "hal").mkdir(parents=True)
    (old / "modules" / "hal" / "hal.h").write_text("#define HAL 1\n")
    (old / ".west").mkdir()
    (old / ".west" / "config").write_text("[manifest]\npath = pl1-manifest\n")
    clone = old / ".build-each" / "pl1" / "fw"
    clone.parent.mkdir(parents=True)
    git(base, "clone", "-q", str(fw), str(clone))
    (clone / "boards" / "pl1" / "pl1.dts").write_text(DTS_C)
    git(clone, "commit", "-q", "-am", "c: review branch")
    state = git(clone, "rev-parse", "HEAD").strip()
    pass_dir = base / "pass"
    build = pass_dir / "case-builds" / "pl1" / state[:7]
    (build / "zephyr").mkdir(parents=True)
    (build / "zephyr" / "zephyr.dts").write_text(DTS_C)
    (build / "zephyr" / ".config").write_text("CONFIG_SPI=y\n")
    cc = [{"directory": f"{clone}/build", "file": f"{clone}/src/main.c",
           "command": f"gcc -I{clone}/build/zephyr/include/generated -I{old}/zephyr/include -c {clone}/src/main.c"}]
    (build / "compile_commands.json").write_text(json.dumps(cc))
    (build / "build_info.yml").write_text(f"west:\n  topdir: '{old}'\ncmake:\n  application:\n    source-dir: '{clone}'\n")
    notes = t["hw"] / "NEXT_REV.md"
    notes.write_text("The chip select moves to gpioa 6 on the next revision.\n")
    sealed = base / "sealed" / "case-tasks"
    sealed.mkdir(parents=True)
    pinned = t["pinned"]
    rows = [
        task("pl1-C01", "tune", "history", "schematic-firmware", state[:7], str(build), "the log flash and its SPI bus",
             "the devicetree puts the flash chip select on gpioa 6 where the schematic wires PA4"),
        task("pl1-C02", "tune", "document", "design-schematic-and-firmware", pinned[:12], "pinned", "the board's storage",
             "the flash datasheet's chip select timing is not met by the devicetree", tags=["knowledge"]),
        task("pl1-C03", "tune", "history", "design-firmware", "0e2c4b0", None, "the ADC front end",
             "the ADC clock source is not in the binding", scored=False, why="the state did not build"),
        task("pl1-C04", "confirm", "document", "design-firmware", pinned[:12], "pinned", "the sealed area text",
             "the sealed finding text"),
    ]
    tasks = sealed / "pl1.jsonl"
    tasks.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return {**t, "side": side, "old": old, "clone": clone, "state": state, "build": build, "pass": pass_dir,
            "notes": notes, "tasks": tasks, "rows": rows}


def cases_config(t: dict, arms=("A", "B"), extra: str = "", splits=("tune",), sandbox="copy") -> Path:
    build = "embarch/atlas/atlases/" + t["atlas_id"] + "/build"
    p = t["base"] / "pl1-cases.toml"
    p.write_text(f'''[eval]
golden = "{t["eval"]}/golden.jsonl"
results = "{t["results"]}"
claude = "{sys.executable} {STUB}"
arms = {json.dumps(list(arms))}
models = ["sonnet"]
repeats = 1
parallel = 1
wall_s = 20
sandbox = "{sandbox}"
stop_usd = 100
usage_check = "{USAGE}"
config_dir = "{login(t["base"])}"

[project]
atlas_dir = "{t["atlas"]}"
atlas = "{t["atlas_id"]}"
python = "{sys.executable}"
atlas_src = "{REPO / "src"}"
skill = "{REPO / "plugin" / "skills" / "atlas-use" / "SKILL.md"}"

[sample]
name = "pl1"
binding = "zephyr"
fw = "{t["fw"]}"
commit = "{t["pinned"]}"
docs = ["embarch/hardware"]
ro = ["{t["ws"] / "zephyr"}"]
hide = ["{t["side"]}", "{t["pass"]}"]

[[sample.build]]
src = "{build}"
as = "build-pinned"

[cases]
tasks = "{t["tasks"]}"
splits = {json.dumps(list(splits))}
hide = ["embarch/hardware/NEXT_REV.md"]

[[cases.repo]]
path = "{t["clone"]}"
build = "build"

[[cases.workspace]]
root = "{t["old"]}"
ro = ["zephyr", "modules"]
{extra}''')
    return p


def judge_reply(match=None, must=(), must_not=()):
    return json.dumps({"match": match, "must": [{"point": i + 1, "met": True, "quote": q} for i, q in enumerate(must)],
                       "must_not": [{"point": i + 1, "met": True, "quote": q} for i, q in enumerate(must_not)]})
