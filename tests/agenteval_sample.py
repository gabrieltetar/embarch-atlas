import json
import sys
from pathlib import Path

from agenteval_project import git

REPO = Path(__file__).resolve().parents[1]
FAKE_MCP = REPO / "tests" / "agenteval_fake_mcp.py"
from agenteval_plan import USAGE, login  # noqa: E402

STUB = REPO / "tests" / "agenteval_stub_claude.py"
IOC = "Mcu.Name=STM32WB55RGVx\nPA4.Signal=GPIO_Output\nPA4.GPIO_Label=LOG_FLASH_NCS\nSPI1.Mode=SPI_MODE_MASTER\n"
GPIO_C = "void MX_GPIO_Init(void) { HAL_GPIO_WritePin(GPIOA, GPIO_PIN_4, GPIO_PIN_SET); }\n"
MAP = "Memory Configuration\nFLASH 0x08000000 0x00100000\n .text 0x08000000 0x1a2c\n"
QUESTIONS = [
    {"id": "cube-01", "kind": "pin-net", "difficulty": "easy", "q": "Which MCU pin drives the log flash's chip select?",
     "type": "pin", "expect": {"pins": ["PA4"]}, "truth": "PA4, labelled LOG_FLASH_NCS in the .ioc",
     "cites": ["pl1.ioc line 3 [source]"], "basis": "read", "bench": None, "leak": "source",
     "needs": [{"fact": "PA4 carries LOG_FLASH_NCS", "source": "pl1.ioc line 3", "plane": "binding"}], "split": "tune"},
    {"id": "cube-02", "kind": "dt-kconfig", "difficulty": "medium", "q": "How many bytes of FLASH does the .text section take?",
     "type": "number", "expect": {"value": 6700, "unit": "B", "tol_pct": 0}, "truth": "0x1a2c bytes, from the map",
     "cites": ["STM32CubeIDE/Debug/pl1.map line 3 [config]"], "basis": "read", "bench": None, "leak": "none",
     "needs": [{"fact": ".text is 0x1a2c bytes", "source": "STM32CubeIDE/Debug/pl1.map line 3", "plane": "code"}],
     "split": "confirm"},
    {"id": "cube-03", "kind": "unknown", "difficulty": "hard", "q": "How long does the log flash take to wake on this board?",
     "type": "unknown", "expect": {"answer": ["unknown"]}, "truth": "No document or build output says; a bench measurement would",
     "cites": ["sources folder: no flash datasheet"], "basis": "read", "bench": "Scope CS to first MISO edge",
     "leak": "none", "needs": [], "split": "vault"},
]


def make_cube(base: Path) -> dict:
    fw = base / "pl1-cube"
    (fw / "Core" / "Src").mkdir(parents=True)
    git(fw, "init", "-q", "-b", "main")
    (fw / "pl1.ioc").write_text(IOC)
    (fw / "Core" / "Src" / "gpio.c").write_text(GPIO_C)
    (fw / ".gitignore").write_text("STM32CubeIDE/Debug/\nembarch/\n")
    git(fw, "add", "-A")
    git(fw, "commit", "-q", "-m", "import")
    commit = git(fw, "rev-parse", "HEAD").strip()
    debug = fw / "STM32CubeIDE" / "Debug"
    debug.mkdir(parents=True)
    (debug / "pl1.map").write_text(MAP)
    (debug / "pl1.elf").write_bytes(b"\x7fELF fake image")
    hw = fw / "embarch" / "hardware"
    (hw / "datasheets").mkdir(parents=True)
    (hw / "pl1-main.pdf").write_text("%PDF-1.4 fake schematic\n")
    (hw / "datasheets" / "w25q.pdf").write_text("%PDF-1.4 fake datasheet\n")
    host = base / "host-build"
    host.mkdir()
    (host / "pl1.map").write_text(MAP)
    (host / "build_info.txt").write_text("toolchain: gcc-arm-none-eabi\n")
    ev = base / "eval"
    ev.mkdir()
    golden = ev / "golden.jsonl"
    golden.write_text("".join(json.dumps(q) + "\n" for q in QUESTIONS))
    store = base / "store"
    store.mkdir()
    (store / "facts.jsonl").write_text('{"pin": "PA4", "net": "LOG_FLASH_NCS"}\n')
    prompt = base / "candidate-map.md"
    prompt.write_text("# Candidate map\n\nAsk the store first.\n")
    return {"base": base, "fw": fw, "commit": commit, "debug": debug, "hw": hw, "host": host, "golden": golden,
            "store": store, "prompt": prompt, "results": base / "results", "eval": ev}


def toml_list(xs) -> str:
    return "[" + ", ".join(json.dumps(str(x)) for x in xs) + "]"


def toml_value(v) -> str:
    if isinstance(v, (list, tuple)):
        return toml_list(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        return "{" + ", ".join(f"{a} = {toml_value(b)}" for a, b in v.items()) + "}"
    return json.dumps(str(v))


def write_config(t: dict, arms=("A",), extra: str = "", build: str | None = None, sample: str = "", **ev) -> Path:
    settings = {"golden": t["golden"], "results": t["results"], "claude": f"{sys.executable} {STUB}",
                "models": ["sonnet"], "repeats": 1, "parallel": 1, "wall_s": 20, "sandbox": "copy", "stop_usd": 100,
                "usage_check": USAGE, "config_dir": login(t["base"]), **ev}
    lines = ["[eval]"]
    for k, v in settings.items():
        lines.append(f"{k} = {toml_value(v)}")
    lines.append(f"arms = {toml_list(arms)}")
    lines += ["", "[sample]", 'name = "pl1-cube"', 'binding = "stm32cube"', f'fw = "{t["fw"]}"', 'commit = "main"',
              'docs = ["embarch/hardware"]', sample]
    lines.append(build if build is not None else (
        '[[sample.build]]\nsrc = "STM32CubeIDE/Debug"\n\n'
        f'[[sample.build]]\nsrc = "{t["host"]}/pl1.map"\n\n'
        f'[[sample.build]]\nsrc = "{t["host"]}/build_info.txt"\nas = "build-pinned/info/build_info.txt"\n'))
    p = t["base"] / "eval.toml"
    p.write_text("\n".join(lines) + "\n" + extra)
    return p


def candidate_toml(t: dict, name: str = "lean", tools=("pin", "about"), descriptions="short", **kw) -> str:
    lines = [f"[candidates.{name}]", f'label = "lean profile"',
             f'command = {toml_list([sys.executable, FAKE_MCP, "--store", "{store}", "--fw", "{fw}"])}',
             f'store = "{t["store"]}"', f'prompt = {toml_list([t["prompt"]])}']
    if tools is not None:
        lines.append(f"tools = {toml_list(tools)}")
    lines.append(f"descriptions = {json.dumps(descriptions)}")
    for k, v in kw.items():
        lines.append(f"{k} = {toml_value(v)}")
    return "\n".join(lines) + "\n"
