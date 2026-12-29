from __future__ import annotations

import functools
import json
import os
import re
import struct
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping

from .. import store as st
from ..ledger import file_hash

NAME = "zephyr"
VERSION = "0.1.0"
PLANES = ("binding", "code")

BUILD_ROOT = "build"
FW = "fw"
DTS_OUT = "zephyr/zephyr.dts"
DT_HEADER_OUT = "zephyr/include/generated/zephyr/devicetree_generated.h"
CONFIG_OUT = "zephyr/.config"
ELF_OUT = "zephyr/zephyr.elf"
MAP_OUT = "zephyr/zephyr.map"
CC_OUT = "compile_commands.json"
INFO_OUT = "build_info.yml"
DTS_DEPS = "zephyr/zephyr.dts.d"
KCONFIG_SOURCES = "zephyr/kconfig/sources.txt"
BINDINGS_USED = "zephyr/dts_bindings_used.txt"
NINJA_DEPS = ".ninja_deps"
CACHE = "CMakeCache.txt"
MODULES = "zephyr_modules.txt"
DTS_SUFFIXES = (".dts", ".dtsi", ".overlay")
C_SUFFIXES = (".c", ".h")
SKIP_PROPS = ("phandle",)          # a number the devicetree compiler hands out, no property of the source
CMAKE = "CMakeLists.txt"
GPIO_ACTIVE_LOW, GPIO_SINGLE_ENDED, GPIO_LINE_OPEN_DRAIN, GPIO_PULL_UP, GPIO_PULL_DOWN = 0x1, 0x2, 0x4, 0x10, 0x20
PINMUX_ANALOG, PINMUX_GPIO = 0x10, 0x11
SUPPLY_PIN = re.compile(r"^(VDD|VSS|VBAT|VREF|VDDA|VSSA|VDDIO|VCAP|VDDUSB)", re.I)
PORT_PIN = re.compile(r"^P(?:([A-Z])|([0-9])\.)([0-9]{1,2})(?![0-9])")
GPIO_PORT = re.compile(r"^(?:GPIO([A-Z])|(?:GPIO_|GLOBAL_)?P([0-9])(?:_N?S)?)$")
NRF_PINCTRL, NRF_MACRO = "nrf-pinctrl.h", re.compile(r"^#define\s+NRF_((?:FUN|PIN|DRIVE)_\w+)\s+(\d+|0x[0-9A-Fa-f]+)U?\s*$", re.M)
BUS_COMPAT = re.compile(r"i2c|twi|spi|serial|uart|can|i3c|smbus")
# What a peripheral that shares its base with others is called, by the word of the node's compatible.
SHARED_BASE = (("i2c", "I2C"), ("twis", "TWIS"), ("twi", "TWI"), ("spis", "SPIS"), ("spi", "SPI"), ("uart", "UART"))
UPPER_MACRO = re.compile(r"\b[A-Z_][A-Z0-9_]{2,}\b")
IDENT = re.compile(r"[A-Za-z_]\w*")
NUMBER = re.compile(r"^[-+]?(0[xX][0-9a-fA-F]+|0[bB][01]+|0[0-7]*|[1-9][0-9]*)[uUlL]*$")
KCONFIG_ASSIGN = re.compile(r"^\s*CONFIG_(\w+)=(.*)$")
KCONFIG_UNSET = re.compile(r"^\s*#\s*CONFIG_(\w+) is not set\s*$")
KCONFIG_DEF = re.compile(r"^\s*(?:menu)?config\s+(\w+)\s*$")
KCONFIG_TOP = re.compile(r"^(?:\s*)(config|menuconfig|choice|endchoice|menu|endmenu|if|endif|source|rsource|osource|orsource|comment|mainmenu)\b")
KCONFIG_REVERSE = re.compile(r"^\s*(select|imply)\s+(\w+)")
PREPROCESSOR = re.compile(r"^\s*#\s*(include|define|undef|if|ifdef|ifndef|else|elif|endif|pragma|error|warning)\b")
DEFINE = re.compile(r"^\s*#\s*define\s+([A-Za-z_]\w*)(\([^)]*\))?(?:\s+(.*))?$")
SIGNAL_DIRECTION = (("_TX", "out"), ("_RX", "in"), ("_SDA", "bidirectional"), ("_SCL", "bidirectional"), ("_SCK", "out"),
                    ("_MOSI", "out"), ("_MISO", "in"), ("_NSS", "out"), ("_CTS", "in"), ("_RTS", "out"), ("_DP", "bidirectional"),
                    ("_DM", "bidirectional"), ("_CC1", "bidirectional"), ("_CC2", "bidirectional"), ("_DBCC1", "bidirectional"),
                    ("_DBCC2", "bidirectional"), ("_SWDIO", "bidirectional"), ("_SWCLK", "in"), ("_MCO", "out"))
# what the driver of a compatible does with a property's pin, whatever the board: a device the image holds states the direction
DRIVER_DIRECTION = {("gpio-leds", "gpios"): "out", ("regulator-fixed", "enable-gpios"): "out", ("gpio-keys", "gpios"): "in"}
GPIO_IN_WORDS = ("int", "irq", "alert", "detect", "det", "sense", "status", "fault", "ready", "rdy", "attach", "wake", "presence",
                 "button", "key", "pg", "pgood", "chg", "stat", "busy", "intn", "input", "in", "ok", "good", "prochot",
                 "vbus", "detect")
GPIO_OUT_WORDS = ("enable", "en", "reset", "rst", "cs", "select", "sel", "power", "pwr", "ctrl", "shdn", "shutdown", "sleep",
                  "standby", "boot", "led", "ce", "otg", "dc", "backlight", "bl", "output", "out", "control", "switch", "on",
                  "hiz", "discharge", "dis", "drive", "set")
QUANTITY_SUFFIXES = (("-microvolt-per-microsecond", None), ("-microvolt", "uV"), ("-millivolt", "mV"), ("-microamp", "uA"),
                     ("-milliamp", "mA"), ("-micro-ohms", "uOhm"), ("-milliohm", "mOhm"), ("-milliohms", "mOhm"), ("-ohms", "Ohm"),
                     ("-microseconds", "us"), ("-milliseconds", "ms"), ("-seconds", "s"), ("-us", "us"), ("-ms", "ms"),
                     ("-hz", "Hz"), ("-khz", "kHz"), ("-mhz", "MHz"), ("clock-frequency", "Hz"), ("-frequency", "Hz"),
                     ("max-frequency", "Hz"), ("-milliwatt", "mW"), ("-microwatt", "uW"), ("-bits", "bit"))
NAME_UNITS = (("_MV", "mV"), ("_UV", "uV"), ("_MA", "mA"), ("_UA", "uA"), ("_MW", "mW"), ("_MOHM", "mOhm"), ("_KOHM", "kOhm"),
              ("_OHM", "Ohm"), ("_MS", "ms"), ("_US", "us"), ("_NS", "ns"), ("_SEC", "s"), ("_S", "s"), ("_HZ", "Hz"),
              ("_KHZ", "kHz"), ("_MHZ", "MHz"), ("_MAH", "mAh"), ("_DEGC", "degC"), ("_V", "V"), ("_A", "A"), ("_W", "W"))
QUANTITY_TEXT = re.compile(r"(?<![\w.])([-+]?\d+(?:\.\d+)?)\s?(m?A|[uµ]A|[mkM]?V|[uµ]V|[mkM]?Hz|m?s|[uµ]s|ns|[mk]?Ohm|Ω|kΩ|mΩ|m?W|mAh|°C)(?![\w])")
C_KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "do", "else", "case", "goto", "break", "continue", "typedef",
              "struct", "union", "enum", "static", "const", "volatile", "extern", "inline", "default", "__attribute__",
              "_Static_assert", "__asm__", "asm", "alignof", "_Alignof", "offsetof", "defined"}
REGOP = {"=": "write", "|=": "set", "&=": "clear", "^=": "toggle"}
ISR_TABLE = "_sw_isr_table"
SPURIOUS = ("z_irq_spurious",)
DEVICE = "__device_"
DEVICE_ORD = re.compile(r"^__device_dts_ord_(\d+)$")
DT_GEN = re.compile(r"^#define (DT_N(?:_S_\w+?)?)_(PATH|ORD) (.+)$")
STT_OBJECT, STT_FUNC, STT_SECTION, STT_FILE = 1, 2, 3, 4
SYMBOL_TYPE = {0: "symbol", STT_FUNC: "function"}
UNPLACED = "a compiled file that lies in no tree or module the build names"
SHT_SYMTAB = 2
SHF_ALLOC = 0x2
BOARD_META = "board.yml"
ENV_REF = re.compile(r"\$\(\w+\)")
K32SRC = (("RC", "LFRC", None), ("SYNTH", "LFSYNT", None), ("XTAL", "LFXO", "crystal"), ("EXT_LOW_SWING", "LFXO", "bypass"),
          ("EXT_FULL_SWING", "LFXO", "bypass"))
STRUCTURE_PROPS = ("compatible", "status", "reg")
STRUCTURE_NODES = ("/chosen", "/aliases")
PINCTRL_SETTING_PROPS = {"pull": ("bias-pull-up", "bias-pull-down", "bias-disable"), "drive": ("drive-open-drain", "drive-push-pull"),
                         "speed": ("slew-rate",), "initial-level": ("output-high", "output-low")}
LEAVE_OUT_PATH_MOVED = True
MEMORY = re.compile(r"^(\S+)\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)(?:\s+\S+)?\s*$")


def port_pin(port: Any, pin: int) -> str:
    """The name the pins are looked up by: `PA4`, `P0.4`."""
    return f"P{port}{'.' if str(port).isdigit() else ''}{pin}"


def joined_cells(cells: Iterable[int]) -> int:
    return functools.reduce(lambda high, low: high << 32 | low, cells, 0)


def plain_model(compatible: str) -> str:
    """`nrf-twim` is TWIM."""
    return re.sub(r"[^A-Z0-9]", "", compatible.split(" ")[0].rpartition("-")[2].upper())


def sid(root: str, rel: str) -> str:
    return f"src:fw:{rel}" if root == FW else f"src:fw:{root}:{rel}"


def out_id(slug: str, path: str) -> str:
    return f"src:out:{slug}:{path}"


def set_id(slug: str, role: str) -> str:
    return f"src:set:{slug}:{role}"


def dt_slice_id(slug: str, path: str, prop: str) -> str:
    return f"src:slice:{slug}:{path}#{prop}"


def file_role(rel: str) -> str:
    name = rel.rsplit("/", 1)[-1]
    if name.endswith(DTS_SUFFIXES):
        return "dts"
    if name.endswith((".yaml", ".yml")) and "bindings" in rel:
        return "binding-yaml"
    if name.startswith("Kconfig"):
        return "kconfig"
    if name.endswith(".conf") or name.endswith("defconfig"):
        return "conf"
    if name.endswith((".c", ".S", ".s", ".cpp", ".cc")):
        return "tu"
    if name.endswith((".h", ".hpp", ".inc")):
        return "header"
    if name.endswith((".ld", ".cmd")):
        return "linker"
    if name == "CMakeLists.txt" or name.endswith(".cmake"):
        return "makefile"
    return "other"


def digest_of(rows: Any) -> str:
    return st.digest(st.canon(rows))


def collapse(text: str) -> str:
    return " ".join(str(text).split())


def read_text(path: Path) -> str:
    return Path(path).read_bytes().decode(st.UTF8, "replace")


def stat_key(path: Path) -> tuple:
    try:
        s = os.stat(path)
    except OSError:
        return (str(path), None, None)
    return (str(path), s.st_mtime_ns, s.st_size)


def int_text(text: str) -> int | None:
    t = str(text).strip()
    if not NUMBER.match(t):
        return None
    t = t.rstrip("uUlL")
    sign = -1 if t.startswith("-") else 1
    t = t.lstrip("+-")
    if t[:2] in ("0x", "0X"):
        return sign * int(t, 16)
    if t[:2] in ("0b", "0B"):
        return sign * int(t[2:], 2)
    if len(t) > 1 and t.startswith("0"):
        return sign * int(t, 8)
    return sign * int(t)


def quantity_text(number: Any, unit: str) -> dict | None:
    try:
        return st.quantity(f"{number} {unit}")
    except (ValueError, InvalidOperation):
        return None


def prop_quantity(name: str, value: Any) -> dict | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    for suffix, unit in QUANTITY_SUFFIXES:
        if name.endswith(suffix):
            return quantity_text(value, unit) if unit else None
    return None


def name_quantity(name: str, value: Any) -> dict | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    upper = name.upper()
    for suffix, unit in NAME_UNITS:
        if upper.endswith(suffix):
            return quantity_text(value, unit)
    return None


def text_quantities(text: str) -> list[dict]:
    out = []
    for number, unit in QUANTITY_TEXT.findall(text):
        unit = unit.replace("µ", "u").replace("Ω", "Ohm").replace("°C", "degC")
        q = quantity_text(number, unit)
        if q and q not in out:
            out.append(q)
    return out


def plain_name(name: str) -> str:
    return name.split(".")[0] if re.match(r"^[A-Za-z_]\w*\.(lto_priv|part|constprop|isra|cold|local)\b", name) else name


def scalar(text: str) -> Any:
    n = int_text(text)
    if n is not None:
        return n
    if text in ("y", "n"):
        return text == "y"
    return text


class BuildMeta:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.cache = self._cache()
        self.info = self._info()
        self.modules = self._modules()
        cmake = (self.info.get("cmake") or {})
        self.topdir = str(((self.info.get("west") or {}).get("topdir")) or "")
        self.zephyr_base = self.cache.get("ZEPHYR_BASE") or str((cmake.get("zephyr") or {}).get("zephyr-base") or "")
        self.app_dir = self.cache.get("APPLICATION_SOURCE_DIR") or str(((cmake.get("application") or {}).get("source-dir")) or "")
        self.binary_dir = self.cache.get("APPLICATION_BINARY_DIR") or self.cache.get("CMAKE_CACHEFILE_DIR") or ""
        self.board = (cmake.get("board") or {})
        self.zephyr_version = str((cmake.get("zephyr") or {}).get("version") or "")
        self.kconfig_files = [str(x) for x in ((cmake.get("kconfig") or {}).get("files") or [])]
        self.devicetree_files = [str(x) for x in ((cmake.get("devicetree") or {}).get("files") or [])]
        self.west_command = str((self.info.get("west") or {}).get("command") or "")

    def _cache(self) -> dict[str, str]:
        out = {}
        p = self.folder / CACHE
        if p.is_file():
            for line in read_text(p).splitlines():
                m = re.match(r"^([A-Za-z_][\w.-]*):[A-Z]+=(.*)$", line)
                if m:
                    out.setdefault(m.group(1), m.group(2))
        return out

    def _info(self) -> dict:
        p = self.folder / INFO_OUT
        if not p.is_file():
            return {}
        import yaml
        return yaml.safe_load(read_text(p)) or {}

    def _modules(self) -> dict[str, str]:
        out = {}
        p = self.folder / MODULES
        if p.is_file():
            for line in read_text(p).splitlines():
                parts = re.findall(r'"([^"]*)"', line)
                if len(parts) >= 2:
                    out[parts[0]] = parts[1]
        return out

    def fw_dir(self, fw: Path | None) -> str:
        """The path the build knew the firmware by. The tree given is taken when the application lies in it; else the module that holds the
        application; else what is left of the application's path once the part the given tree has too is cut off."""
        app = os.path.normpath(self.app_dir) if self.app_dir else ""
        inside = lambda base: app == base or app.startswith(base + os.sep)
        for base in {os.path.normpath(fw), os.path.realpath(fw)} if fw is not None and app else ():
            if inside(base):
                return base
        hits = [os.path.normpath(p) for p in self.modules.values() if p and app.startswith(os.path.normpath(p) + os.sep)]
        if hits:
            return max(hits, key=len)
        parts = app.split(os.sep)
        for k in range(1, len(parts) + 1) if fw is not None and app else ():
            if (Path(fw).joinpath(*parts[k:]) / CMAKE).is_file():
                return os.sep.join(parts[:k])
        extra = self.cache.get("EXTRA_ZEPHYR_MODULES") or ""
        return os.path.normpath(extra.split(";")[0]) if extra else ""


class PathMap:
    def __init__(self, meta: BuildMeta, roots: Mapping[str, Path], module_roots: Mapping[str, str]):
        self.meta = meta
        self.roots = {k: Path(v) for k, v in roots.items()}
        bases: list[tuple[str, str]] = []
        self.fw_dir = meta.fw_dir(self.roots.get(FW))
        if self.fw_dir:
            bases.append((self.fw_dir, FW))
        if meta.zephyr_base:
            bases.append((os.path.normpath(meta.zephyr_base), "zephyr"))
        for name, path in meta.modules.items():
            root = module_roots.get(name)
            if path and root:
                bases.append((os.path.normpath(path), root))
        if meta.binary_dir:
            bases.append((os.path.normpath(meta.binary_dir), BUILD_ROOT))
        self.bases = sorted(bases, key=lambda b: -len(b[0]))

    def locate(self, path: str) -> tuple[str, str] | None:
        if not path:
            return None
        p = path if os.path.isabs(path) else os.path.join(self.meta.topdir, path)
        p = os.path.normpath(p)
        for base, root in self.bases:
            if p == base or p.startswith(base + os.sep):
                return root, os.path.relpath(p, base).replace(os.sep, "/")
        return None

    def current(self, root: str, rel: str) -> Path | None:
        base = self.roots.get(root)
        return base / rel if base is not None else None

    def strip(self, text: str) -> str:
        for base, root in self.bases:
            text = text.replace(base, f"{root}:")
        return text


@dataclass
class DProp:
    name: str
    raw: str
    where: str | None
    line: int


@dataclass
class DNode:
    path: str
    name: str
    labels: list[str]
    parent: str | None
    where: str | None
    props: dict[str, DProp] = field(default_factory=dict)
    children: list[str] = field(default_factory=list)


def strip_preprocessor(text: str) -> tuple[str, list[str]]:
    lines = text.split("\n")
    out, defines = [], []
    cont = False
    for line in lines:
        if cont or PREPROCESSOR.match(line):
            if not cont and re.match(r"^\s*#\s*define\b", line):
                defines.append(collapse(line))
            elif cont and defines and re.match(r"^\s*#\s*define\b", defines[-1]):
                defines[-1] = collapse(defines[-1].rstrip("\\") + " " + line)
            cont = line.rstrip().endswith("\\")
            out.append("")
        else:
            out.append(line)
    return "\n".join(out), defines


DT_TOKEN = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"|&\{[^}]*\}|[{};]|\n|[^{};"/&\n]+|[/&]', re.S)


def dt_statements(text: str) -> list[tuple[str, str, int, str | None]]:
    out: list[tuple[str, str, int, str | None]] = []
    buf: list[str] = []
    line, start = 1, 1
    pending: str | None = None
    for m in DT_TOKEN.finditer(text):
        tok = m.group(0)
        if tok == "\n":
            line += 1
            continue
        if tok.startswith("/*") or tok.startswith("//"):
            body = tok[2:-2].strip() if tok.startswith("/*") else tok[2:].strip()
            if body.startswith("in ") and out and out[-1][0] == "stmt" and out[-1][2] == line and out[-1][3] is None:
                kind, txt, ln, _ = out[-1]
                out[-1] = (kind, txt, ln, body[3:].strip())
            elif body.startswith("node '"):
                pending = body.split(" defined in ", 1)[1].strip() if " defined in " in body else None
            line += tok.count("\n")
            continue
        if not "".join(buf).strip():
            start = line
        if tok == "{":
            out.append(("open", collapse("".join(buf)), start, pending))
            pending = None
            buf = []
        elif tok == "}":
            if "".join(buf).strip():
                out.append(("stmt", collapse("".join(buf)), start, None))
            out.append(("close", "", line, None))
            buf = []
        elif tok == ";":
            text_ = collapse("".join(buf))
            if text_:
                out.append(("stmt", text_, start, None))
            buf = []
        else:
            buf.append(tok)
            line += tok.count("\n")
    return out


OPEN_LABELS = re.compile(r"^((?:[A-Za-z_][\w]*\s*:\s*)*)(.*)$")


def split_open(text: str) -> tuple[list[str], str]:
    text = text.replace("/omit-if-no-ref/", "").strip()
    m = OPEN_LABELS.match(text)
    labels = [x.strip() for x in m.group(1).split(":") if x.strip()]
    return labels, m.group(2).strip()


def child_path(parent: str, name: str) -> str:
    return "/" + name if parent == "/" else f"{parent}/{name}"


def parse_compiled(text: str) -> tuple[dict[str, DNode], dict[str, str]]:
    nodes: dict[str, DNode] = {}
    labels: dict[str, str] = {}
    stack: list[str] = []
    for kind, body, line, where in dt_statements(text):
        if kind == "open":
            names, ref = split_open(body)
            if ref == "/":
                path = "/"
            elif stack:
                path = child_path(stack[-1], ref)
            else:
                path = ref
            node = nodes.get(path)
            if node is None:
                node = DNode(path, ref if ref != "/" else "/", names, stack[-1] if stack else None, where)
                nodes[path] = node
                if stack:
                    nodes[stack[-1]].children.append(path)
            for n in names:
                labels.setdefault(n, path)
            stack.append(path)
        elif kind == "close":
            if stack:
                stack.pop()
        elif stack and not body.startswith("/"):
            name, eq, raw = body.partition("=")
            nodes[stack[-1]].props[name.strip()] = DProp(name.strip(), raw.strip() if eq else "", where, line)
    return nodes, labels


VALUE_PART = re.compile(r'\s*(?:"((?:\\.|[^"\\])*)"|<([^>]*)>|\[([^\]]*)\]|&\{([^}]*)\}|&([\w.,+-]+))\s*,?', re.S)
CELL = re.compile(r"&\{[^}]*\}|&[\w.,+-]+|\([^)]*\)|[^\s]+")


def parse_value(raw: str) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    pos = 0
    raw = raw.strip()
    while pos < len(raw):
        m = VALUE_PART.match(raw, pos)
        if not m or m.end() == pos:
            out.append(("text", raw[pos:].strip()))
            break
        s, cells, data, pref, plabel = m.groups()
        if s is not None:
            out.append(("str", bytes(s, "utf-8").decode("unicode_escape") if "\\" in s else s))
        elif cells is not None:
            items = []
            for c in CELL.findall(cells):
                if c.startswith("&{"):
                    items.append(("ref", c[2:-1], True))
                elif c.startswith("&"):
                    items.append(("ref", c[1:], False))
                else:
                    n = int_text(c)
                    items.append(n if n is not None else ("text", c))
            out.append(("cells", items))
        elif data is not None:
            out.append(("bytes", [int(x, 16) for x in data.split()]))
        elif pref is not None:
            out.append(("pathref", (pref, True)))
        else:
            out.append(("pathref", (plabel, False)))
        pos = m.end()
    return out


class DtSource:
    def __init__(self, labels: Mapping[str, str]):
        self.labels = dict(labels)
        self.assign: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self.deleted: dict[str, list[str]] = {}
        self.defines: list[tuple[str, str]] = []

    def resolve(self, ref: str) -> str | None:
        if ref.startswith("&{"):
            return ref[2:-1]
        if ref.startswith("&"):
            return self.labels.get(ref[1:])
        return None

    def add(self, fid: str, text: str) -> None:
        body, defines = strip_preprocessor(text)
        self.defines += [(fid, d) for d in defines]
        stack: list[str | None] = []
        for kind, stmt, _, _ in dt_statements(body):
            if kind == "open":
                names, ref = split_open(stmt)
                if ref == "/":
                    path: str | None = "/"
                elif ref.startswith("&"):
                    path = self.resolve(ref)
                elif stack and stack[-1] is not None:
                    path = child_path(stack[-1], ref)
                else:
                    path = None
                for n in names:
                    if path is not None:
                        self.labels.setdefault(n, path)
                stack.append(path)
            elif kind == "close":
                if stack:
                    stack.pop()
            elif stack and stack[-1] is not None:
                here = stack[-1]
                if stmt.startswith("/delete-node/"):
                    target = stmt[len("/delete-node/"):].strip()
                    gone = self.resolve(target) if target.startswith("&") else child_path(here, target)
                    if gone:
                        self.deleted.setdefault(gone, []).append(fid)
                elif stmt.startswith("/delete-property/"):
                    prop = stmt[len("/delete-property/"):].strip()
                    self.assign.setdefault((here, prop), []).append((fid, "/delete-property/"))
                elif not stmt.startswith("/"):
                    name, eq, raw = stmt.partition("=")
                    self.assign.setdefault((here, name.strip()), []).append((fid, collapse(raw) if eq else "true"))
            elif kind == "stmt" and stmt.startswith("/delete-node/"):
                target = stmt[len("/delete-node/"):].strip()
                gone = self.resolve(target)
                if gone:
                    self.deleted.setdefault(gone, []).append(fid)

    def version(self, path: str, prop: str, macro_ctx: str) -> tuple[str, list[str]]:
        rows = [[f, t] for f, t in self.assign.get((path, prop), [])]
        p = path
        while True:
            rows += [[f, "/delete-node/"] for f in self.deleted.get(p, [])]
            if p == "/" or "/" not in p:
                break
            p = p.rsplit("/", 1)[0] or "/"
        uses_macro = any(UPPER_MACRO.search(t) for _, t in rows)
        body = {"assign": sorted(rows), "macros": macro_ctx if uses_macro else None}
        return digest_of(body), sorted({f for f, _ in self.assign.get((path, prop), [])})


@functools.lru_cache(maxsize=64)
def _parsed_dts(key: tuple) -> tuple[dict, dict]:
    return parse_compiled(read_text(Path(key[0])))


def compiled_dts(path: Path) -> tuple[dict[str, DNode], dict[str, str]]:
    return _parsed_dts(stat_key(path))


def make_deps(text: str) -> list[str]:
    body = text.replace("\\\n", " ")
    _, _, rest = body.partition(":")
    return [t for t in rest.split() if t]


def ninja_deps(path: Path) -> dict[str, list[str]]:
    try:
        data = path.read_bytes()
    except OSError:
        return {}
    sig = b"# ninjadeps\n"
    if not data.startswith(sig):
        return {}
    version = struct.unpack_from("<i", data, len(sig))[0]
    if version not in (3, 4):
        return {}
    mt = 8 if version == 4 else 4
    paths: list[str] = []
    deps: dict[int, list[int]] = {}
    i = len(sig) + 4
    while i + 4 <= len(data):
        head = struct.unpack_from("<I", data, i)[0]
        i += 4
        size = head & 0x7FFFFFFF
        rec = data[i:i + size]
        i += size
        if len(rec) < size:
            break
        if head & 0x80000000:
            o = struct.unpack_from("<i", rec, 0)[0]
            deps[o] = list(struct.unpack_from(f"<{(size - 4 - mt) // 4}i", rec, 4 + mt))
        else:
            paths.append(rec[:-4].rstrip(b"\0").decode(st.UTF8, "replace"))
    return {paths[o]: [paths[k] for k in ins if 0 <= k < len(paths)] for o, ins in deps.items() if 0 <= o < len(paths)}


class Elf:
    def __init__(self, path: Path):
        self.data = Path(path).read_bytes()
        d = self.data
        if d[:4] != b"\x7fELF" or d[4] != 1:
            raise ValueError(f"{path}: not a 32-bit ELF file")
        self.end = "<" if d[5] == 1 else ">"
        shoff, = struct.unpack_from(self.end + "I", d, 0x20)
        shentsize, shnum, shstrndx = struct.unpack_from(self.end + "HHH", d, 0x2E)
        self.sections = []
        for i in range(shnum):
            name, typ, flags, addr, off, size, link, info, align, entsize = struct.unpack_from(self.end + "IIIIIIIIII", d, shoff + i * shentsize)
            self.sections.append({"name_off": name, "type": typ, "flags": flags, "addr": addr, "off": off, "size": size, "link": link,
                                  "entsize": entsize, "index": i})
        names = self.sections[shstrndx]
        for s in self.sections:
            s["name"] = self._str(names["off"], s["name_off"])
        self.symbols = self._symbols()

    def _str(self, off: int, idx: int) -> str:
        end = self.data.index(b"\0", off + idx)
        return self.data[off + idx:end].decode(st.UTF8, "replace")

    def _symbols(self) -> list[dict]:
        out = []
        for s in self.sections:
            if s["type"] != SHT_SYMTAB:
                continue
            strtab = self.sections[s["link"]]
            ent = s["entsize"] or 16
            for i in range(s["size"] // ent):
                name, value, size, info, other, shndx = struct.unpack_from(self.end + "IIIBBH", self.data, s["off"] + i * ent)
                out.append({"name": self._str(strtab["off"], name), "value": value, "size": size, "type": info & 0xF, "bind": info >> 4,
                            "shndx": shndx})
        return out

    def section_of(self, shndx: int) -> dict | None:
        return self.sections[shndx] if 0 < shndx < len(self.sections) else None

    def word(self, addr: int) -> int | None:
        for s in self.sections:
            if s["flags"] & SHF_ALLOC and s["type"] != 8 and s["addr"] <= addr < s["addr"] + s["size"] - 3:
                return struct.unpack_from(self.end + "I", self.data, s["off"] + addr - s["addr"])[0]
        return None

    def comment(self) -> str:
        s = next((x for x in self.sections if x["name"] == ".comment"), None)
        if s is None:
            return ""
        return self.data[s["off"]:s["off"] + s["size"]].replace(b"\0", b"\n").decode(st.UTF8, "replace").strip().splitlines()[0]


@dataclass
class KconfigFile:
    blocks: dict[str, list[str]]
    reverse: list[tuple[str, str]]


def parse_kconfig(text: str) -> KconfigFile:
    blocks: dict[str, list[str]] = {}
    reverse: list[tuple[str, str]] = []
    current: str | None = None
    lines: list[str] = []

    def close() -> None:
        if current is not None:
            blocks.setdefault(current, []).append(collapse("\n".join(lines)))

    for line in text.splitlines():
        m = KCONFIG_DEF.match(line)
        if m:
            close()
            current, lines = m.group(1), [line]
            continue
        if KCONFIG_TOP.match(line) and not line.startswith((" ", "\t")):
            close()
            current, lines = None, []
            continue
        if current is not None:
            lines.append(line)
            r = KCONFIG_REVERSE.match(line)
            if r:
                reverse.append((current, r.group(2)))
    close()
    return KconfigFile(blocks, reverse)


def parse_fragment(text: str) -> list[tuple[str, str, int]]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        m = KCONFIG_ASSIGN.match(line)
        if m:
            out.append((m.group(1), m.group(2).strip(), n))
            continue
        m = KCONFIG_UNSET.match(line)
        if m:
            out.append((m.group(1), "n", n))
    return out


@functools.lru_cache(maxsize=8192)
def _kconfig_file(key: tuple) -> KconfigFile:
    return parse_kconfig(read_text(Path(key[0]))) if key[1] is not None else KconfigFile({}, [])


@functools.lru_cache(maxsize=512)
def _fragment_file(key: tuple) -> list[tuple[str, str, int]]:
    return parse_fragment(read_text(Path(key[0]))) if key[1] is not None else []


class ConfigModel:
    def __init__(self, fragments: list[tuple[str, Path]], kconfigs: list[tuple[str, Path]]):
        self.assign: dict[str, list[tuple[str, str, int]]] = {}
        self.blocks: dict[str, list[tuple[str, str]]] = {}
        self.reverse: dict[str, list[tuple[str, str]]] = {}
        self.env: tuple[str, list[str]] = ("", [])
        self.dt = ""
        for fid, path in fragments:
            for name, value, line in _fragment_file(stat_key(path)):
                self.assign.setdefault(name, []).append((fid, value, line))
        for fid, path in kconfigs:
            parsed = _kconfig_file(stat_key(path))
            for name, texts in parsed.blocks.items():
                self.blocks.setdefault(name, []).extend((fid, t) for t in texts)
            for selector, target in parsed.reverse:
                self.reverse.setdefault(target, []).append((selector, fid))

    def referenced(self, name: str) -> list[str]:
        out = set()
        for _, text in self.blocks.get(name, []):
            for line in re.split(r"\s(?=depends on|default|select|imply|range|visible if)", text):
                if line.startswith(("depends on", "default", "range", "visible if")) or " if " in line:
                    out |= {w for w in UPPER_MACRO.findall(line) if w != name}
        return sorted(out)

    def version(self, name: str) -> tuple[str, list[str]]:
        rows = {"assign": [[f, v] for f, v, _ in self.assign.get(name, [])],
                "blocks": sorted([f, t] for f, t in self.blocks.get(name, [])),
                "refs": [[r, [[f, v] for f, v, _ in self.assign.get(r, [])]] for r in self.referenced(name)],
                "selected_by": sorted([s, f, [[g, v] for g, v, _ in self.assign.get(s, [])]] for s, f in self.reverse.get(name, []))}
        files = {f for f, _, _ in self.assign.get(name, [])} | {f for f, _ in self.blocks.get(name, [])}
        files |= {f for _, f in self.reverse.get(name, [])}
        text = " ".join(t for _, t in self.blocks.get(name, []))
        if not text or ENV_REF.search(text):
            rows["env"] = self.env[0]
            files |= set(self.env[1])
        if not text or "$(dt_" in text:
            rows["devicetree"] = self.dt
        return digest_of(rows), sorted(files)


@dataclass
class CDefine:
    name: str
    args: str | None
    text: str
    line: int


@dataclass
class CStatement:
    kind: str
    pos: int
    line: int
    v: dict


@dataclass
class CFunc:
    name: str
    line: int
    start: int
    end: int
    static: bool
    statements: list[CStatement] = field(default_factory=list)


@dataclass
class CFile:
    defines: list[CDefine]
    functions: list[CFunc]
    comments: list[tuple[str, int, int, int]]
    enums: list[tuple[str, str | None, int]]
    consts: list[tuple[str, str, int, str]]
    types: dict[str, str]


C_TOKEN = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


def c_masks(text: str) -> tuple[str, str, list[tuple[str, int, int]]]:
    nocomment, masked = list(text), list(text)
    comments = []
    for m in C_TOKEN.finditer(text):
        tok = m.group(0)
        if tok.startswith(("/*", "//")):
            comments.append((tok, m.start(), m.end()))
            for i in range(m.start(), m.end()):
                if text[i] != "\n":
                    nocomment[i] = " "
                    masked[i] = " "
        else:
            for i in range(m.start() + 1, m.end() - 1):
                masked[i] = "_"
    return "".join(nocomment), "".join(masked), comments


def match_close(text: str, start: int, open_: str = "(", close: str = ")") -> int:
    depth = 0
    for i in range(start, len(text)):
        c = text[i]
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return i
    return len(text) - 1


def split_args(text: str) -> list[str]:
    out, depth, cur = [], 0, []
    for c in text:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            out.append(collapse("".join(cur)))
            cur = []
        else:
            cur.append(c)
    last = collapse("".join(cur))
    if last or out:
        out.append(last)
    return out


def comment_text(tok: str) -> str:
    if tok.startswith("//"):
        body = tok[2:]
    else:
        body = tok[2:-2]
        body = "\n".join(re.sub(r"^\s*\*+ ?", "", x) for x in body.split("\n"))
    return collapse(body.lstrip("*!<").strip())


FUNC_HEAD = re.compile(r"([A-Za-z_]\w*)\s*\($")
LVALUE = re.compile(r"((?:\*\s*)?[A-Za-z_][\w]*(?:\s*(?:\.|->)\s*[A-Za-z_]\w*|\s*\[[^\]]*\])*)\s*$")
ASSIGN_OP = re.compile(r"(?<![=!<>+\-*/%&|^])(=|\|=|&=|\^=|\+=|-=|<<=|>>=)(?!=)")
TYPED_PTR = re.compile(r"\b([A-Za-z_]\w*)_TypeDef\s*\*\s*(?:const\s+)?([A-Za-z_]\w*)")


def line_at(index: list[int], pos: int) -> int:
    lo, hi = 0, len(index)
    while lo < hi:
        mid = (lo + hi) // 2
        if index[mid] <= pos:
            lo = mid + 1
        else:
            hi = mid
    return lo


def scan_c(text: str) -> CFile:
    nocomment, masked, comment_spans = c_masks(text)
    starts = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]
    defines: list[CDefine] = []
    lines = nocomment.split("\n")
    blank = list(masked)
    i = 0
    while i < len(lines):
        if PREPROCESSOR.match(lines[i]):
            first = i
            body = lines[i]
            while body.rstrip().endswith("\\") and i + 1 < len(lines):
                i += 1
                body = body.rstrip()[:-1] + " " + lines[i]
            m = DEFINE.match(body)
            if m:
                defines.append(CDefine(m.group(1), m.group(2), collapse(m.group(3) or ""), first + 1))
            for k in range(first, i + 1):
                for p in range(starts[k], starts[k] + len(lines[k])):
                    blank[p] = " "
        i += 1
    masked = "".join(blank)
    functions: list[CFunc] = []
    enums: list[tuple[str, str | None, int]] = []
    consts: list[tuple[str, str, int, str]] = []
    types: dict[str, str] = {}
    depth, head_start, pos = 0, 0, 0
    n = len(masked)
    while pos < n:
        c = masked[pos]
        if c in ";}" and depth == 0:
            if c == ";":
                head = masked[head_start:pos]
                const = re.search(r"\bconst\b[^=;]*?\b([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*=\s*(.+)$", head, re.S)
                if const and "(" not in head[:const.start(1)]:
                    consts.append((const.group(1), collapse(nocomment[head_start + const.start(3):pos]), line_at(starts, head_start + const.start(1)),
                                   collapse(nocomment[head_start:pos])))
            head_start = pos + 1
        elif c == "{":
            if depth == 0:
                head = masked[head_start:pos]
                stripped = re.sub(r"__attribute__\s*\(\(.*?\)\)", "", head, flags=re.S).rstrip()
                end = match_close(masked, pos, "{", "}")
                if stripped.endswith(")") and "=" not in stripped.split("(")[0] and not re.match(r"^\s*(typedef|struct|union|enum)\b", stripped):
                    open_at = stripped.rfind("(", 0, len(stripped))
                    depth_ = 0
                    for k in range(len(stripped) - 1, -1, -1):
                        if stripped[k] == ")":
                            depth_ += 1
                        elif stripped[k] == "(":
                            depth_ -= 1
                            if depth_ == 0:
                                open_at = k
                                break
                    m = FUNC_HEAD.search(stripped[:open_at + 1])
                    if m and m.group(1) not in C_KEYWORDS:
                        name_pos = head_start + m.start(1)
                        functions.append(CFunc(m.group(1), line_at(starts, name_pos), pos, end, bool(re.search(r"\bstatic\b", head))))
                        for t in TYPED_PTR.finditer(nocomment[head_start:end]):
                            types[t.group(2)] = t.group(1)
                elif re.search(r"\benum\b", stripped):
                    body = nocomment[pos + 1:end]
                    for item in split_args(body):
                        nm, eq, val = item.partition("=")
                        if IDENT.fullmatch(nm.strip()):
                            enums.append((nm.strip(), collapse(val) if eq else None, line_at(starts, pos + 1 + body.find(nm.strip()))))
                else:
                    const = re.search(r"\bconst\b[^=;]*?\b([A-Za-z_]\w*)\s*(\[[^\]]*\])*\s*=\s*$", stripped, re.S)
                    if const:
                        close_ = masked.find(";", end)
                        consts.append((const.group(1), collapse(nocomment[pos:end + 1]), line_at(starts, head_start + const.start(1)),
                                       collapse(nocomment[head_start:close_ if close_ > 0 else end + 1])))
                pos = end
                head_start = end + 1
                if head_start < n and masked[head_start:].lstrip().startswith(";"):
                    head_start = masked.find(";", head_start) + 1
                    pos = head_start - 1
            else:
                depth += 1
        elif c == "}":
            depth -= 1
        pos += 1
    for f in functions:
        f.statements = scan_body(nocomment, masked, starts, f.start, f.end)
    comments = []
    for tok, a, b in comment_spans:
        comments.append((comment_text(tok), line_at(starts, a), line_at(starts, b), a))
    for t in TYPED_PTR.finditer(nocomment):
        types.setdefault(t.group(2), t.group(1))
    return CFile(defines, functions, comments, enums, consts, types)


def statement_start(masked: str, start: int, pos: int) -> int:
    k = pos - 1
    depth = 0
    while k > start:
        c = masked[k]
        if c in ")]":
            depth += 1
        elif c in "([":
            if depth == 0:
                return k + 1
            depth -= 1
        elif c in ";{}" and depth == 0:
            return k + 1
        k -= 1
    return start + 1


def scan_body(nocomment: str, masked: str, starts: list[int], start: int, end: int) -> list[CStatement]:
    out: list[CStatement] = []
    body = masked[start:end]
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", body):
        name = m.group(1)
        at = start + m.start(1)
        open_ = start + m.end() - 1
        close = match_close(masked, open_)
        if name in ("if", "while", "switch", "for") or name in C_KEYWORDS:
            if name == "if":
                guard = guard_of(nocomment, masked, open_, close, end)
                if guard:
                    out.append(CStatement("guard", at, line_at(starts, at), guard))
            continue
        prev = masked[:at].rstrip()
        if prev.endswith(("->", ".")):
            continue
        args = split_args(nocomment[open_ + 1:close])
        out.append(CStatement("call", at, line_at(starts, at), {"callee": name, "args": args}))
    for m in ASSIGN_OP.finditer(body):
        op = m.group(1)
        at = start + m.start()
        if op == "=" and masked[at - 1:at] in "<>" and masked[at - 2:at] in ("<<", ">>"):
            continue
        s = statement_start(masked, start, at)
        lhs = masked[s:at]
        if "(" in lhs and not lhs.strip().startswith("("):
            if re.search(r"\b(for|while|if)\s*\(", masked[max(start, s - 8):at]):
                pass
        lv = LVALUE.search(nocomment[s:at])
        if not lv:
            continue
        e = at + len(op)
        depth = 0
        k = e
        while k < end:
            c = masked[k]
            if c in "([{":
                depth += 1
            elif c in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif c in ";," and depth == 0:
                break
            k += 1
        target = collapse(lv.group(1)).replace(" ", "")
        if IDENT.search(nocomment[s:s + lv.start(1)]):
            target = target.lstrip("*")
        value = collapse(nocomment[e:k])
        if not value:
            continue
        out.append(CStatement("assign", s + lv.start(1), line_at(starts, s + lv.start(1)), {"target": target, "op": op, "value": value}))
    out.sort(key=lambda x: (x.pos, x.kind))
    return out


def guard_of(nocomment: str, masked: str, open_: int, close: int, end: int) -> dict | None:
    cond = collapse(nocomment[open_ + 1:close])
    rest = masked[close + 1:end]
    lead = len(rest) - len(rest.lstrip())
    k = close + 1 + lead
    inner_end = None
    if masked[k:k + 1] == "{":
        inner_end = match_close(masked, k, "{", "}")
        stmt = masked[k + 1:inner_end].strip()
        text = nocomment[k + 1:inner_end].strip()
        if stmt.count(";") != 1 or not stmt.endswith(";"):
            return None
    else:
        semi = masked.find(";", k)
        stmt = masked[k:semi + 1].strip()
        text = nocomment[k:semi + 1].strip()
    m = re.match(r"^(return|break|continue|goto)\b(.*);$", text, re.S)
    if not m:
        return None
    value = collapse(m.group(2))
    return {"cond": cond, "then": m.group(1), "value": value or None}


@functools.lru_cache(maxsize=4096)
def _c_file(key: tuple) -> CFile:
    return scan_c(read_text(Path(key[0]))) if key[1] is not None else CFile([], [], [], [], [], {})


def c_file(path: Path) -> CFile:
    return _c_file(stat_key(path))


MACRO_FUNCS = {"BIT": lambda x: 1 << x, "KB": lambda x: x * 1024, "MB": lambda x: x * 1024 * 1024, "BIT_MASK": lambda x: (1 << x) - 1}
EXPR_TOKEN = re.compile(r"\s*(0[xX][0-9a-fA-F]+[uUlL]*|\d+[uUlL]*|[A-Za-z_]\w*|<<|>>|[-+*/%()&|^~,])")
CAST = re.compile(r"\(\s*(?:const\s+)?(?:unsigned\s+|signed\s+)?(?:u?int(?:8|16|32|64)_t|int|long|short|char|size_t|unsigned|uint|float|double)\s*\)")


def eval_int(text: str, lookup: Mapping[str, str], depth: int = 0) -> int | None:
    if depth > 12 or not text:
        return None
    text = CAST.sub(" ", text)
    out: list[str] = []
    pos = 0
    tokens = []
    while pos < len(text):
        m = EXPR_TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip():
                return None
            break
        tokens.append(m.group(1))
        pos = m.end()
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t[0].isdigit():
            n = int_text(t)
            if n is None:
                return None
            out.append(str(n))
        elif IDENT.fullmatch(t):
            if t in MACRO_FUNCS and i + 1 < len(tokens) and tokens[i + 1] == "(":
                depth_, j = 0, i + 1
                while j < len(tokens):
                    depth_ += tokens[j] == "("
                    depth_ -= tokens[j] == ")"
                    if depth_ == 0:
                        break
                    j += 1
                inner = eval_int(" ".join(tokens[i + 2:j]), lookup, depth + 1)
                if inner is None:
                    return None
                out.append(str(MACRO_FUNCS[t](inner)))
                i = j + 1
                continue
            if t not in lookup:
                return None
            inner = eval_int(lookup[t], lookup, depth + 1)
            if inner is None:
                return None
            out.append(f"({inner})")
        elif t == "/":
            out.append("//")
        elif t == ",":
            return None
        else:
            out.append(t)
        i += 1
    expr = " ".join(out)
    if not expr:
        return None
    try:
        value = eval(expr, {"__builtins__": {}}, {})
    except Exception:
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def macro_texts(files: Iterable[Path]) -> dict[str, list[str]]:
    texts: dict[str, list[str]] = {}
    for path in files:
        for d in c_file(path).defines:
            texts.setdefault(d.name, []).append(f"{d.args or ''} {d.text}".strip())
    return texts


def macro_closure(name: str, texts: Mapping[str, list[str]]) -> list[list[str]]:
    """The definitions of a macro and of every macro they use."""
    seen, todo, rows = set(), [name], []
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for t in texts.get(n, []):
            rows.append([n, t])
            todo += [w for w in IDENT.findall(t) if w in texts and w not in seen]
    return sorted(rows)


@functools.lru_cache(maxsize=32)
def _build_meta(key: tuple) -> BuildMeta:
    return BuildMeta(Path(key[0]).parent)


def build_meta(folder: Path) -> BuildMeta:
    return _build_meta(sum((stat_key(Path(folder) / name) for name in (CACHE, INFO_OUT, MODULES)), ()))


def module_roots(meta: BuildMeta, roots: Iterable[str]) -> dict[str, str]:
    names = set(roots)
    return {m: m for m in meta.modules if m in names and m not in (FW, "zephyr", BUILD_ROOT)}


def parse_fid(fid: str, roots: Mapping[str, Path]) -> tuple[str, str] | None:
    rest = fid[len("src:fw:"):] if fid.startswith("src:fw:") else None
    if rest is None:
        return None
    head, colon, tail = rest.partition(":")
    if colon and head in roots:
        return head, tail
    return FW, rest


def fid_path(fid: str, roots: Mapping[str, Path]) -> Path | None:
    loc = parse_fid(fid, roots)
    return Path(roots[loc[0]]) / loc[1] if loc and loc[0] in roots else None


def located(meta: BuildMeta, roots: Mapping[str, Path], names: Iterable[str]) -> list[tuple[str, str, Path]]:
    paths = PathMap(meta, roots, module_roots(meta, roots))
    out, seen = [], set()
    for name in names:
        loc = paths.locate(name)
        if not loc or loc[0] == BUILD_ROOT or loc[0] not in roots or loc in seen:
            continue
        seen.add(loc)
        out.append((loc[0], loc[1], paths.current(*loc)))
    return out


def roots_key(roots: Mapping[str, Path]) -> tuple:
    return tuple(sorted((k, str(v)) for k, v in roots.items()))


_INPUTS: dict[tuple, Any] = {}


def dt_inputs(folder: Path, roots: Mapping[str, Path]) -> list[tuple[str, str, Path]]:
    p = Path(folder) / DTS_DEPS
    key = ("dt", stat_key(p), stat_key(Path(folder) / CACHE), roots_key(roots))
    if key not in _INPUTS:
        _INPUTS[key] = located(build_meta(folder), roots, make_deps(read_text(p)) if p.is_file() else [])
    return _INPUTS[key]


_MODELS: dict[tuple, Any] = {}


def dt_model(folder: Path, roots: Mapping[str, Path]) -> tuple[DtSource, str]:
    inputs = dt_inputs(folder, roots)
    key = ("dt", str(folder), tuple(stat_key(p) for _, _, p in inputs), roots_key(roots))
    if key not in _MODELS:
        _, labels = compiled_dts(Path(folder) / DTS_OUT)
        model = DtSource(labels)
        headers = []
        for root, rel, path in inputs:
            if not path.is_file():
                continue
            if rel.endswith(DTS_SUFFIXES):
                model.add(sid(root, rel), read_text(path))
            else:
                headers.append([sid(root, rel), file_hash(path)])
        macro_ctx = digest_of({"headers": sorted(headers), "defines": sorted([f, d] for f, d in model.defines)})
        _MODELS[key] = (model, macro_ctx)
    return _MODELS[key]


def config_inputs(folder: Path, roots: Mapping[str, Path]) -> tuple[list[tuple[str, str, Path]], list[tuple[str, str, Path]]]:
    key = ("config", stat_key(Path(folder) / KCONFIG_SOURCES), stat_key(Path(folder) / CACHE), roots_key(roots))
    if key not in _INPUTS:
        _INPUTS[key] = _config_inputs(folder, roots)
    return _INPUTS[key]


def _config_inputs(folder: Path, roots: Mapping[str, Path]) -> tuple[list[tuple[str, str, Path]], list[tuple[str, str, Path]]]:
    meta = build_meta(folder)
    frags = located(meta, roots, meta.kconfig_files or [x for x in (meta.cache.get("CONF_FILE") or "").split(";") if x])
    src = Path(folder) / KCONFIG_SOURCES
    names = [x.strip() for x in read_text(src).splitlines() if x.strip()] if src.is_file() else []
    kconfigs = located(meta, roots, names)
    return frags, kconfigs


def board_files(folder: Path, roots: Mapping[str, Path]) -> list[tuple[str, str, Path]]:
    meta = build_meta(folder)
    dirs = meta.board.get("path") or []
    dirs = dirs if isinstance(dirs, list) else [dirs]
    return [x for x in located(meta, roots, [f"{d}/{BOARD_META}" for d in dirs]) if x[2].is_file()]


def dt_structure(model: DtSource) -> str:
    rows = sorted([p, k, sorted(t for _, t in texts)] for (p, k), texts in model.assign.items()
                  if k in STRUCTURE_PROPS or p.startswith(STRUCTURE_NODES))
    return digest_of({"assign": rows, "deleted": sorted(model.deleted)})


def config_model(folder: Path, roots: Mapping[str, Path]) -> ConfigModel:
    frags, kconfigs = config_inputs(folder, roots)
    boards = board_files(folder, roots)
    dt_files = [p for root, _, p in dt_inputs(folder, roots) if root == FW]
    key = ("config", str(folder), tuple(stat_key(p) for _, _, p in frags + boards),
           tuple(stat_key(p) for root, _, p in kconfigs if root == FW), tuple(stat_key(p) for p in dt_files), roots_key(roots))
    if key not in _MODELS:
        model = ConfigModel([(sid(r, rel), p) for r, rel, p in frags], [(sid(r, rel), p) for r, rel, p in kconfigs])
        model.env = (digest_of(sorted([sid(r, rel), file_hash(p)] for r, rel, p in boards)), [sid(r, rel) for r, rel, _ in boards])
        model.dt = dt_structure(dt_model(folder, roots)[0])
        _MODELS[key] = model
    return _MODELS[key]


def initializer_rows(name: str, path: Path) -> list[str]:
    f = c_file(path)
    return sorted(text for n, _, _, text in f.consts if n == name) + sorted(f"{n}={v}" for n, v, _ in f.enums if n == name)


def tool_label(folder: Path) -> str:
    elf = Path(folder) / ELF_OUT
    comment = Elf(elf).comment() if elf.is_file() else ""
    meta = build_meta(folder)
    return collapse(f"{comment} ({meta.cache.get('ZEPHYR_TOOLCHAIN_VARIANT') or 'unknown'} toolchain)")


class Now:
    """The inputs as they are: each file, the devicetree model and the config model read once for all the slices that rest on them."""
    def __init__(self, roots: Mapping[str, Path]):
        self.roots = {k: Path(v) for k, v in roots.items()}
        self.folder = self.roots.get(BUILD_ROOT)
        self.macros: dict[tuple[str, ...], dict[str, list[str]]] = {}

    @functools.cached_property
    def tool(self) -> str:
        return st.digest(tool_label(self.folder))

    @functools.cached_property
    def devicetree(self) -> tuple[DtSource, str]:
        return dt_model(self.folder, self.roots)

    @functools.cached_property
    def config(self) -> ConfigModel:
        return config_model(self.folder, self.roots)

    def version(self, source: Mapping[str, Any]) -> str | None:
        kind, role, key = source.get("kind"), source.get("role"), str(source.get("key"))
        if self.folder is None and (kind == "tool" or role in ("devicetree-property", "config-symbol")):
            return None
        if kind == "tool":
            return self.tool
        if role == "devicetree-property":
            path, _, prop = key.rpartition(":")
            model, macros = self.devicetree
            return model.version(path, prop, macros)[0]
        if role == "config-symbol":
            return self.config.version(key[len("CONFIG_"):])[0]
        ids, name = tuple(source.get("in") or ()), key.partition("#")[0]
        files = [p for p in (fid_path(f, self.roots) for f in ids) if p is not None]
        if role == "macro":
            if ids not in self.macros:
                self.macros[ids] = macro_texts(files)
            return digest_of(macro_closure(name, self.macros[ids]))
        return digest_of([[p.name, initializer_rows(name, p)] for p in files]) if role == "initializer" else None


def source_versions(sources: Iterable[Mapping[str, Any]], roots: Mapping[str, Path], request: Mapping[str, Any]) -> dict[str, str | None]:
    now, out = Now(roots), {}
    for s in sources:
        try:
            out[s["id"]] = now.version(s)
        except (OSError, ValueError, KeyError, IndexError, struct.error):
            out[s["id"]] = None
    return out


def read(ctx: Any, image: Mapping[str, Any]) -> dict:
    return Reader(ctx, image).run()


class Reader:
    def __init__(self, ctx: Any, image: Mapping[str, Any]):
        self.ctx, self.L, self.image = ctx, ctx.ledger, image
        self.slug, self.img = ctx.slug, ctx.image_id
        folder = str(ctx.folder)
        self.roots = {k: Path(v) for k, v in ctx.roots.items()}
        if folder in self.roots:
            self.folder = self.roots[folder]
        else:
            self.folder = Path(folder)
            self.roots[BUILD_ROOT] = self.folder
        self.state_roots = set((ctx.request.get("roots") or {}).keys())
        self.meta = build_meta(self.folder)
        self.paths = PathMap(self.meta, self.roots, module_roots(self.meta, self.roots))
        self.files: dict[tuple[str, str], str | None] = {}
        hw = ctx.hardware
        self.chip = hw.chip if hw else image.get("chip")
        self.chip_name = str(self.chip).split(":", 1)[1]
        self.part = hw.part if hw else image.get("part")
        self.candidates: dict[tuple[str, str, str], list[dict]] = {}
        self.num_irqs = 0
        self.unhomed: dict[str, int] = {}

    def run(self) -> dict:
        self.index_silicon()
        self.make_sources()
        self.read_devicetree()
        self.read_config()
        self.read_elf()
        self.read_devices()
        self.read_pins()
        self.read_irqs()
        self.read_clocks()
        self.emit_lines()
        self.fill_slots()
        self.read_units()
        self.read_symbols()
        self.read_links()
        self.read_fw_code()
        self.read_binding_remarks()
        self.cover()
        return {"identity": self.identity(), "built": True, "outputs": sorted(self.outputs.values()), "platform": self.platform()}

    def index_silicon(self) -> None:
        facts = list(self.L.facts.values())
        self.pins: dict[str, str] = {}
        self.pin_facts: dict[str, dict] = {}
        for f in sorted((f for f in facts if f["kind"] == "pin" and f["v"].get("chip") == self.chip), key=lambda f: f["a"]):
            name = str(f["v"]["name"])
            m = PORT_PIN.match(name)
            self.pins.setdefault(port_pin(m.group(1) or m.group(2), int(m.group(3))) if m else name.upper(), f["a"])
            self.pin_facts[f["a"]] = f
        self.periph_by_base: dict[int, list[str]] = {}
        self.periph_names: dict[str, str] = {}
        for f in sorted((f for f in facts if f["kind"] == "periph" and f["v"].get("chip") == self.chip), key=lambda f: f["a"]):
            base = f["v"].get("base")
            if base:
                self.periph_by_base.setdefault(int(base, 16), []).append(f["a"])
            self.periph_names[str(f["v"]["name"])] = f["a"]
        self.irqs: dict[int, list[dict]] = {}
        for f in sorted((f for f in facts if f["kind"] == "irq" and f["v"].get("chip") == self.chip), key=lambda f: f["a"]):
            self.irqs.setdefault(int(f["v"]["number"]), []).append(f)
        self.regs = {f["a"] for f in facts if f["kind"] == "reg"}

    def file(self, root: str, rel: str) -> str | None:
        key = (root, rel)
        if key in self.files:
            return self.files[key]
        got = None
        if root != BUILD_ROOT and root in self.state_roots:
            path = self.paths.current(root, rel)
            version = file_hash(path) if path is not None else None
            if version is not None:
                got = self.L.source({"id": sid(root, rel), "kind": "file", "role": file_role(rel), "path": rel, "root": root,
                                     "version": version})
        self.files[key] = got
        return got

    def abs_file(self, path: str) -> str | None:
        loc = self.paths.locate(path)
        return self.file(*loc) if loc else None

    def where(self, text: str | None) -> dict | None:
        if not text:
            return None
        name, _, line = text.rpartition(":")
        fid = self.abs_file(name)
        return {"src": fid, "line": int(line)} if fid and line.isdigit() else None

    def make_sources(self) -> None:
        f = self.folder
        dts_d = f / DTS_DEPS
        dt_members = {x for x in (self.abs_file(p) for p in (make_deps(read_text(dts_d)) if dts_d.is_file() else [])) if x}
        used = f / BINDINGS_USED
        if used.is_file():
            dt_members |= {x for x in (self.abs_file(p.strip()) for p in read_text(used).splitlines() if p.strip()) if x}
        self.dt_bindings_listed = used.is_file()
        frags, kconfigs = config_inputs(f, self.roots)
        boards = {x for x in (self.file(r, rel) for r, rel, _ in board_files(f, self.roots)) if x}
        dt_members |= boards
        config_members = {x for x in (self.file(r, rel) for r, rel, _ in frags + kconfigs) if x} | boards
        self.fragments = [(sid(r, rel), p) for r, rel, p in frags]
        cc = json.loads(read_text(f / CC_OUT)) if (f / CC_OUT).is_file() else []
        self.compile_entries = cc
        tus = {x for x in (self.abs_file(e.get("file", "")) for e in cc) if x}
        headers = set()
        for ins in ninja_deps(f / NINJA_DEPS).values():
            for p in ins:
                x = self.abs_file(p if os.path.isabs(p) else str(f / p))
                if x:
                    headers.add(x)
        self.code_files = sorted(tus | headers)
        label = tool_label(f)
        compiler = (cc[0].get("command", "").split() or ["cc"])[0].rsplit("/", 1)[-1] if cc else "cc"
        self.tool = self.L.source({"id": f"src:tool:{compiler}", "kind": "tool", "role": "compiler", "path": compiler, "label": label,
                                   "version": st.digest(label)})
        app = self.paths.locate(self.meta.app_dir)
        app_rel = app[1] if app else ""
        globs = lambda members, extra: sorted({f"{self.L.sources[m]['root']}:{self.L.sources[m]['path'].rsplit('/', 1)[0]}/*"
                                               for m in members if self.L.sources[m]["root"] == FW} | set(extra))
        self.set_dt = self.L.set_source(set_id(self.slug, "devicetree"), "devicetree", dt_members,
                                         globs(dt_members, [f"fw:{app_rel}/boards/*.overlay", f"fw:{app_rel}/app.overlay"]),
                                         f"the devicetree inputs of {self.slug}")
        self.set_config = self.L.set_source(set_id(self.slug, "config"), "config", config_members,
                                             [f"fw:{app_rel}/*.conf", f"fw:{app_rel}/boards/*.conf"], f"the config inputs of {self.slug}")
        self.set_sources = self.L.set_source(set_id(self.slug, "sources"), "sources", (tus | headers) - dt_members - config_members,
                                              globs(tus, []), f"the source inputs of {self.slug}")
        self.set_all = self.L.set_source(set_id(self.slug, "all"), "all", [self.set_dt, self.set_config, self.set_sources, self.tool],
                                          [f"fw:{app_rel}/*"], f"all inputs of {self.slug}")
        self.outputs: dict[str, str] = {}
        for rel, role, made_from in ((DTS_OUT, "compiled-devicetree", self.set_dt), (DT_HEADER_OUT, "compiled-devicetree", self.set_dt),
                                     (CONFIG_OUT, "resolved-config", self.set_config), (ELF_OUT, "elf", self.set_all),
                                     (MAP_OUT, "map", self.set_all), (CC_OUT, "compile-commands", self.set_all),
                                     (INFO_OUT, "build-info", self.set_all)):
            if (f / rel).is_file():
                self.outputs[rel] = self.L.output(out_id(self.slug, rel), role, rel, made_from, file_hash(f / rel), str(f))
        self.dts_out = self.outputs.get(DTS_OUT)
        self.config_out = self.outputs.get(CONFIG_OUT)
        self.elf_out = self.outputs.get(ELF_OUT)
        self.map_out = self.outputs.get(MAP_OUT)
        self.cc_out = self.outputs.get(CC_OUT)
        self.dt_header_out = self.outputs.get(DT_HEADER_OUT)

    def platform(self) -> dict:
        return {"name": "zephyr", "version": self.meta.zephyr_version or None, "root": "zephyr"}

    def sanitize(self, token: str) -> str:
        key, eq, value = token.partition("=")
        if eq and os.path.isabs(value):
            return f"{key}={self.sanitize(value)}"
        if not os.path.isabs(token):
            return token
        loc = self.paths.locate(token)
        if loc:
            return f"{loc[0]}:{loc[1]}" if loc[1] != "." else f"{loc[0]}:"
        return token.rsplit("/", 1)[-1]

    def identity(self) -> dict:
        cmd = [self.sanitize(t) for t in self.meta.west_command.split()]
        defines = {}
        if "--" in cmd:
            for t in cmd[cmd.index("--") + 1:]:
                if t.startswith("-D"):
                    k, _, v = t[2:].partition("=")
                    defines[k] = v
        listed = lambda key: [self.sanitize(x) for x in (self.meta.cache.get(key) or "").split(";") if x]
        rev = str(self.meta.board.get("revision") or "") or None
        return {"image": self.slug, "binding": NAME, "platform": self.platform(),
                "toolchain": {"name": self.meta.cache.get("ZEPHYR_TOOLCHAIN_VARIANT") or None, "compiler": self.L.sources[self.tool]["label"]},
                "recipe": {"by": "project", "steps": [" ".join(cmd)] if cmd else ["west build"]},
                "board": self.meta.board.get("name") or self.meta.cache.get("BOARD"), "revision": rev, "sysbuild": (self.folder / "domains.yaml").is_file(),
                "conf": listed("CONF_FILE"), "overlays": listed("DTC_OVERLAY_FILE"), "snippets": listed("SNIPPET"), "defines": defines}

    def dt_slice(self, path: str, prop: str) -> str:
        sid_ = dt_slice_id(self.slug, path, prop)
        if sid_ not in self.L.sources:
            version, files = self.dt_src.version(path, prop, self.dt_macros)
            self.L.source({"id": sid_, "kind": "slice", "role": "devicetree-property", "path": f"{path}:{prop}", "key": f"{path}:{prop}",
                           "of": self.set_dt, "in": files or None, "version": version})
        return sid_

    def node_addr(self, path: str) -> str:
        return f"node:{self.slug}:{st.esc(path)}"

    def prop_addr(self, path: str, prop: str) -> str:
        return f"prop:{self.slug}:{st.esc(path)}#{st.esc(prop)}"

    def pkey(self, path: str, prop: str) -> dict:
        return {"src": self.dts_out, "key": f"{path}:{prop}"}

    def read_devicetree(self) -> None:
        self.nodes, self.labels = compiled_dts(self.folder / DTS_OUT)
        self.dt_src, self.dt_macros = dt_model(self.folder, self.roots)
        self.values: dict[tuple[str, str], list] = {}
        for path, node in self.nodes.items():
            for name, p in node.props.items():
                self.values[(path, name)] = parse_value(p.raw)
        for path, node in sorted(self.nodes.items()):
            compat = self.strings(path, "compatible")
            status = (self.strings(path, "status") or ["okay"])[0]
            deps = [self.dt_slice(path, "status")] + ([self.dt_slice(path, "compatible")] if "compatible" in node.props else [])
            cites = [{"src": self.dts_out, "key": path}]
            self.L.fact(self.node_addr(path), {"path": path, "labels": sorted(node.labels), "compatible": compat, "status": status,
                                               "parent": self.node_addr(node.parent) if node.parent else None},
                        cites, image=self.img, deps=deps)
        for path, node in sorted(self.nodes.items()):
            for name, p in sorted(node.props.items()):
                if name in SKIP_PROPS:
                    continue
                value, refs = self.fact_value(path, name)
                slice_ = self.dt_slice(path, name)
                cites = [{"src": slice_, "key": f"{path}:{name}"}, self.pkey(path, name)]
                v = {"node": self.node_addr(path), "name": name, "value": value, "quantity": prop_quantity(name, value), "refs": refs}
                self.L.fact(self.prop_addr(path, name), v, cites, image=self.img, deps=[slice_])

    def strings(self, path: str, prop: str) -> list[str]:
        return [x for k, x in self.values.get((path, prop), []) if k == "str"]

    def cells(self, path: str, prop: str) -> list:
        return [c for k, x in self.values.get((path, prop), []) if k == "cells" for c in x]

    def ints(self, path: str, prop: str) -> list[int]:
        return [c for c in self.cells(path, prop) if isinstance(c, int)]

    def ref_path(self, ref: tuple) -> str | None:
        _, name, is_path = ref
        return name if is_path else self.labels.get(name)

    def entries(self, path: str, prop: str) -> list[tuple[str | None, list[int]]]:
        out: list[tuple[str | None, list[int]]] = []
        for c in self.cells(path, prop):
            if isinstance(c, tuple) and c[0] == "ref":
                out.append((self.ref_path(c), []))
            elif out and isinstance(c, int):
                out[-1][1].append(c)
        return out

    def fact_value(self, path: str, name: str) -> tuple[Any, list[str] | None]:
        parts = self.values.get((path, name), [])
        if not parts:
            return True, None
        flat: list = []
        refs: list[str] = []
        has_ref = any(k == "cells" and any(isinstance(c, tuple) and c[0] == "ref" for c in x) for k, x in parts)
        gpio = name == "gpios" or name.endswith("-gpios")
        for kind, x in parts:
            if kind == "str":
                flat.append(scalar(x) if NUMBER.match(x) or x in ("y", "n") else x)
            elif kind == "bytes":
                flat.extend(x)
            elif kind == "pathref":
                target = x[0] if x[1] else self.labels.get(x[0])
                flat.append(target or x[0])
                if target and target in self.nodes:
                    refs.append(self.node_addr(target))
            elif kind == "cells" and has_ref:
                for c in x:
                    if isinstance(c, tuple) and c[0] == "ref":
                        target = self.ref_path(c)
                        flat.append([self.node_addr(target) if target in self.nodes else f"node:{self.slug}:{st.esc(str(c[1]))}"])
                    elif flat and isinstance(flat[-1], list):
                        flat[-1].append(c if isinstance(c, int) else collapse(str(c[1])))
                    else:
                        flat.append(c if isinstance(c, int) else collapse(str(c[1])))
            elif kind == "cells":
                flat.extend(c if isinstance(c, int) else collapse(str(c[1])) for c in x)
            else:
                flat.append(collapse(str(x)))
        if has_ref:
            entries = [e for e in flat if isinstance(e, list)]
            if gpio:
                pins = [self.gpio_pin(self.node_path(e[0]), e[1]) if len(e) > 1 else None for e in entries]
                refs = pins if all(pins) else []
            else:
                refs = [e[0] for e in entries]
                if any(r not in self.L_nodes() for r in refs):
                    refs = []
        value = flat[0] if len(flat) == 1 and not isinstance(flat[0], list) else flat
        return value, refs or None

    def L_nodes(self) -> set[str]:
        if not hasattr(self, "_node_addrs"):
            self._node_addrs = {self.node_addr(p) for p in self.nodes}
        return self._node_addrs

    def node_path(self, addr: str) -> str | None:
        prefix = f"node:{self.slug}:"
        return st.unesc(addr[len(prefix):]) if addr.startswith(prefix) else None

    def reg_base(self, path: str | None) -> int | None:
        """Where a node's first register is on the CPU's bus: its `reg`, moved by the `ranges` of the buses it is nested in."""
        node = self.nodes.get(path or "")
        regs = self.ints(path, "reg") if node else []
        if not regs:
            return None
        cells = lambda at, what, default: next(iter(self.ints(at, what)), default)
        address, at = joined_cells(regs[:cells(node.parent, "#address-cells", 1)]), node.parent
        while at and at in self.nodes:
            ranges, up = self.ints(at, "ranges"), self.nodes[at].parent
            if ranges and up:
                inner, outer, size = cells(at, "#address-cells", 1), cells(up, "#address-cells", 1), cells(at, "#size-cells", 1)
                step = inner + outer + size
                rows = [ranges[k:k + step] for k in range(0, len(ranges) - step + 1, step)]
                hit = next((r for r in rows if 0 <= address - joined_cells(r[:inner]) < joined_cells(r[inner + outer:])), None)
                if hit is None:
                    return None
                address += joined_cells(hit[inner:inner + outer]) - joined_cells(hit[:inner])
            at = up
        return address

    def periph_of(self, path: str | None) -> str | None:
        """The peripheral at a node's address. Of several there (a chip's TWI, SPI and UART may share one), the one the compatible names."""
        if not path or not path.startswith("/soc/"):
            return None
        found = self.periph_by_base.get(self.reg_base(path), [])
        if len(found) < 2:
            return found[0] if found else None
        model = " ".join(c.split(",", 1)[-1] for c in self.strings(path, "compatible"))
        word = next((name for text, name in SHARED_BASE if text in model), None)
        named = [p for p in found if word and re.match(rf"(GLOBAL_)?{word}(?!S)", p.rpartition(":")[2])]
        exact = [p for p in named if re.match(r"(GLOBAL_)?" + plain_model(model) + r"\d", p.rpartition(":")[2])]
        return (exact or named or [None])[0] if word else found[0]

    def gpio_pin(self, ctrl: str | None, pin: int) -> str | None:
        port = self.ints(ctrl, "port") if ctrl and any("nrf-gpio" in c for c in self.strings(ctrl, "compatible")) else []
        m = GPIO_PORT.match((self.periph_of(ctrl) or "").rpartition(":")[2]) if not port else None
        return self.pins.get(port_pin(port[0] if port else m.group(1) or m.group(2), pin)) if port or m else None

    def read_config(self) -> None:
        path = self.folder / CONFIG_OUT
        model = config_model(self.folder, self.roots)
        assigned_in = {}
        for fid, frag in self.fragments:
            for name, _, line in _fragment_file(stat_key(frag)):
                assigned_in[name] = (fid, line)
        for n, line in enumerate(read_text(path).splitlines(), 1):
            m = KCONFIG_ASSIGN.match(line)
            u = KCONFIG_UNSET.match(line)
            if not m and not u:
                continue
            name = (m or u).group(1)
            raw = m.group(2) if m else "n"
            if name == "NUM_IRQS" and raw.isdigit():
                self.num_irqs = int(raw)
            if raw.startswith('"') and raw.endswith('"'):
                value: Any = self.safe_text(self.paths.strip(json.loads(raw) if "\\" in raw else raw[1:-1]))
            else:
                value = scalar(raw)
            version, files = model.version(name)
            slice_ = f"src:slice:{self.slug}:CONFIG_{name}"
            self.L.source({"id": slice_, "kind": "slice", "role": "config-symbol", "path": f"CONFIG_{name}", "key": f"CONFIG_{name}",
                           "of": self.set_config, "in": files or None, "version": version})
            cites = [{"src": slice_, "key": f"CONFIG_{name}"}, {"src": self.config_out, "key": f"CONFIG_{name}"}]
            self.L.fact(f"sym:{self.slug}:{st.esc('CONFIG_' + name)}",
                        {"name": f"CONFIG_{name}", "value": value, "origin": "kconfig", "default": name not in assigned_in,
                         "quantity": name_quantity(name, value)}, cites, image=self.img, deps=[slice_])

    def read_elf(self) -> None:
        self.elf = Elf(self.folder / ELF_OUT)
        self.by_addr: dict[int, str] = {}
        for s in self.elf.symbols:
            if s["type"] == STT_FUNC and s["name"]:
                self.by_addr.setdefault(s["value"] & ~1, s["name"])
        self.instantiated: dict[str, str] = {}
        self.unnamed_devices: list[str] = []
        ords: dict[int, str] = {}
        header = self.folder / DT_HEADER_OUT
        paths: dict[str, str] = {}
        if header.is_file():
            for line in read_text(header).splitlines():
                m = DT_GEN.match(line)
                if m:
                    if m.group(2) == "PATH":
                        paths[m.group(1)] = json.loads(m.group(3))
                    elif m.group(1) in paths and m.group(3).strip().isdigit():
                        ords[int(m.group(3))] = paths[m.group(1)]
        for s in self.elf.symbols:
            m = DEVICE_ORD.match(s["name"])
            if m and int(m.group(1)) in ords:
                self.instantiated[ords[int(m.group(1))]] = s["name"]
            elif s["type"] == STT_OBJECT and s["name"].startswith(DEVICE):
                self.unnamed_devices.append(s["name"][len(DEVICE):])
        self.path_layout()
        self.isr: dict[int, str] = {}
        table = next((s for s in self.elf.symbols if s["name"] == ISR_TABLE), None)
        count = table["size"] // 8 if table and table["size"] else self.num_irqs
        if table:
            for i in range(count):
                isr = self.elf.word(table["value"] + 8 * i + 4)
                if isr is not None:
                    self.isr[i] = plain_name(self.by_addr.get(isr & ~1, f"0x{isr:08x}"))

    def note(self, what: str) -> None:
        self.unhomed[what] = self.unhomed.get(what, 0) + 1

    def path_layout(self) -> None:
        paths = [p for p in (self.paths.fw_dir, self.meta.binary_dir) if p]
        top = os.path.normpath(self.meta.topdir) if self.meta.topdir else None
        paths += [os.path.relpath(p, top) for p in paths if top and p.startswith(top + os.sep)]
        markers = sorted({m.encode(st.UTF8) for m in paths})
        self.path_sections: set[int] = set()
        self.path_bounds: list[int] = []
        for s in self.elf.sections:
            if not (s["flags"] & SHF_ALLOC) or s["type"] == 8 or not s["size"]:
                continue
            data = self.elf.data[s["off"]:s["off"] + s["size"]]
            hits = [i for i in (data.find(m) for m in markers) if i >= 0]
            if hits:
                self.path_sections.add(s["index"])
                self.path_bounds.append(s["addr"] + min(hits))

    def path_moved(self, addr: int) -> bool:
        return LEAVE_OUT_PATH_MOVED and any(addr > b and addr >> 24 == b >> 24 for b in self.path_bounds)

    def okay(self, path: str | None) -> bool:
        while path:
            if (self.strings(path, "status") or ["okay"])[0] not in ("okay", "ok"):
                return False
            path = self.nodes[path].parent if path in self.nodes else None
        return True

    def driven(self, path: str) -> bool:
        if path in self.instantiated:
            return True
        if self.strings(path, "compatible"):
            return False
        parent = self.nodes[path].parent
        while parent and not self.strings(parent, "compatible"):
            parent = self.nodes[parent].parent
        return bool(parent) and parent in self.instantiated

    def device_cite(self, path: str) -> dict:
        return {"src": self.elf_out, "key": f"__device_dts_ord_* of {path}"}

    def dev_cites(self, path: str) -> list[dict]:
        out = [{"src": self.dts_out, "key": path}]
        if path in self.instantiated:
            out.append(self.device_cite(path))
        return out

    def read_devices(self) -> None:
        for name in sorted(set(self.unnamed_devices)):
            self.L.gap(f"dev:{self.slug}:{st.esc(name)}", {"name": name}, "a device the image holds and the devicetree does not define: its driver "
                       "makes it in code, which the reader does not read", [self.elf_out], image=self.img)
        for path in sorted(self.instantiated):
            node = self.nodes.get(path)
            if node is None:
                self.L.unhome(f"binding.{NAME}", self.slug, "a device of a node the compiled devicetree does not hold", path)
                continue
            compat = self.strings(path, "compatible")
            parent = node.parent
            parent_compat = " ".join(self.strings(parent, "compatible")) if parent else ""
            bus = self.periph_of(parent) if parent and BUS_COMPAT.search(parent_compat) else None
            regs = self.ints(path, "reg")
            address = f"0x{regs[0]:x}" if bus and regs else None
            select = None
            if bus and "spi" in parent_compat and regs:
                cs = self.entries(parent, "cs-gpios")
                if regs[0] < len(cs) and cs[regs[0]][1]:
                    select = self.gpio_pin(cs[regs[0]][0], cs[regs[0]][1][0])
            interrupts = []
            for name in sorted(node.props):
                if (name.endswith("-gpios") and re.search(r"int|irq|alert", name)):
                    for ctrl, cells in self.entries(path, name):
                        pin = self.gpio_pin(ctrl, cells[0]) if cells else None
                        if pin and pin not in interrupts:
                            interrupts.append(pin)
            deps = [self.dt_slice(path, "status")] + [self.dt_slice(path, p) for p in ("compatible", "reg") if p in node.props]
            if parent:
                deps.append(self.dt_slice(parent, "status"))
            deps.append(self.set_config)
            self.L.fact(f"dev:{self.slug}:{st.esc(path)}",
                        {"name": node.name, "driver": compat[0] if compat else None, "bus": bus, "address": address, "select": select,
                         "interrupts": interrupts},
                        self.dev_cites(path), image=self.img, deps=deps,
                        premises=[self.node_addr(path)])

    def line(self, aspect: str, subject: str | None, setting: str, value: Any = None, quantity: dict | None = None, basis: str = "read",
             how: str = "devicetree-property", cites: Iterable[dict] = (), deps: Iterable[str] = (), label: str | None = None) -> None:
        if not subject:
            return
        self.candidates.setdefault((aspect, subject, setting), []).append(
            {"value": value, "quantity": quantity, "basis": basis, "how": how, "cites": [c for c in cites if c], "deps": list(deps), "label": label})

    def read_pins(self) -> None:
        for path in sorted(self.nodes):
            if not self.okay(path) or not self.nodes[path].props:
                continue
            node = self.nodes[path]
            live = self.driven(path)
            names = self.strings(path, "pinctrl-names")
            if "pinctrl-0" in node.props and (not names or names[0] == "default") and path in self.instantiated:
                for group, _ in self.entries(path, "pinctrl-0"):
                    if group:
                        self.pinctrl_group(path, group)
                        for part in self.nodes[group].children if group in self.nodes else ():
                            self.psel_group(path, group, part)
            for name in sorted(node.props):
                if (name == "gpios" or name.endswith("-gpios")) and live:
                    for n, (ctrl, cells) in enumerate(self.entries(path, name)):
                        self.gpio_entry(path, name, ctrl, cells)

    def nrf_macros(self) -> dict[str, int]:
        """The numbers of the tree's own nRF pin control header: where a `psels` cell keeps its pin and its function changed between versions."""
        if not hasattr(self, "_nrf"):
            path = next((p for _, rel, p in dt_inputs(self.folder, self.roots) if rel.endswith(NRF_PINCTRL) and p.is_file()), None)
            self._nrf = {name: int(value, 0) for name, value in NRF_MACRO.findall(read_text(path))} if path else {}
        return self._nrf

    def psel_group(self, owner: str, group: str, part: str) -> None:
        cells, m = self.ints(part, "psels"), self.nrf_macros()
        if not cells:
            return
        if not {"PIN_POS", "PIN_MSK", "FUN_POS", "FUN_MSK"} <= set(m):
            self.note("a psels property whose encoding the build's header does not give")
            return
        names = {value: name.removeprefix("FUN_") for name, value in reversed(m.items()) if name.startswith("FUN_") and name not in ("FUN_POS", "FUN_MSK")}
        periph = (self.periph_of(owner) or "").rpartition(":")[2]
        base = [self.dt_slice(owner, "pinctrl-0"), self.dt_slice(part, "psels")]
        cite, props = {"src": self.dts_out, "key": part}, self.nodes[part].props
        drive = next((k for k, v in m.items() if k.startswith("DRIVE_") and k not in ("DRIVE_POS", "DRIVE_MSK")
                      and v == next(iter(self.ints(part, "nordic,drive-mode")), 0)), "DRIVE_S0S1").removeprefix("DRIVE_")
        for cell in cells:
            number = cell >> m["PIN_POS"] & m["PIN_MSK"]
            if number == m["PIN_MSK"]:
                continue                # NRF_PSEL_DISCONNECTED
            pin, function = self.pins.get(port_pin(number // 32, number % 32)), names.get(cell >> m["FUN_POS"] & m["FUN_MSK"])
            if pin is None or function is None:
                self.note("a psels cell names a pin or a function the chip's pin table or the header lacks")
                continue
            signal = f"{periph}_{function.partition('_')[2]}" if periph else function
            args = lambda *more: dict(cites=[cite], deps=base + [self.dt_slice(part, p) for p in more], label=group.rsplit("/", 1)[-1])
            self.line("pin", pin, "function", "alternate", **args())
            self.line("pin", pin, "signal", signal, **args())
            self.line("pin", pin, "pull", "up" if "bias-pull-up" in props else "down" if "bias-pull-down" in props else "none",
                      **args("bias-pull-up", "bias-pull-down"))
            opened = "TWI" in function and drive == "S0S1"      # the pin control driver opens the drain of a two-wire bus left at the default
            self.line("pin", pin, "drive", "open-drain" if opened or drive.endswith("D1") else "open-source" if drive.startswith("D0") else "push-pull",
                      basis="inferred" if opened else "read", **args("nordic,drive-mode"))
            direction = next((d for suffix, d in SIGNAL_DIRECTION if signal.endswith(suffix)), None)
            if direction:
                self.line("pin", pin, "direction", direction, basis="inferred", **args())

    def pinctrl_group(self, owner: str, group: str) -> None:
        base = [self.dt_slice(owner, "pinctrl-0"), self.dt_slice(group, "pinmux")]
        deps = {setting: base + [self.dt_slice(group, p) for p in props] for setting, props in PINCTRL_SETTING_PROPS.items()}
        cite = {"src": self.dts_out, "key": group}
        gname = group.rsplit("/", 1)[-1]
        for mux in self.ints(group, "pinmux"):
            port = chr(ord("A") + ((mux >> 9) & 0x1F))
            line_ = (mux >> 5) & 0xF
            mode = mux & 0x1F
            pin = self.pins.get(f"P{port}{line_}")
            if pin is None:
                self.unhomed["pinmux names a pin the chip's pin table lacks"] = self.unhomed.get("pinmux names a pin the chip's pin table lacks", 0) + 1
                continue
            function = "analog" if mode == PINMUX_ANALOG else "gpio" if mode == PINMUX_GPIO else "alternate"
            signal = re.sub(rf"_p{port.lower()}{line_}$", "", gname).upper()
            props = self.nodes[group].props
            args = lambda setting: dict(cites=[cite], deps=deps.get(setting, base), label=gname)
            self.line("pin", pin, "function", function, **args("function"))
            self.line("pin", pin, "signal", signal, **args("signal"))
            pull = "up" if "bias-pull-up" in props else "down" if "bias-pull-down" in props else "none"
            self.line("pin", pin, "pull", pull, **args("pull"))
            drive = "none" if function == "analog" else "open-drain" if "drive-open-drain" in props else "push-pull"
            self.line("pin", pin, "drive", drive, **args("drive"))
            if "slew-rate" in props:
                self.line("pin", pin, "speed", (self.strings(group, "slew-rate") or [None])[0], **args("speed"))
            if "output-high" in props or "output-low" in props:
                self.line("pin", pin, "initial-level", "high" if "output-high" in props else "low", **args("initial-level"))
            direction = None
            if function == "analog":
                direction = "out" if signal.startswith("DAC") else "in"
            elif function == "alternate":
                direction = next((d for suffix, d in SIGNAL_DIRECTION if signal.endswith(suffix) or f"{suffix}_" in signal), None)
                if direction is None and re.search(r"_CH\d+N?$", signal):
                    direction = "out"
            if direction:
                self.line("pin", pin, "direction", direction, basis="inferred", **args("direction"))

    def gpio_entry(self, path: str, name: str, ctrl: str | None, cells: list[int]) -> None:
        if not cells:
            return
        pin = self.gpio_pin(ctrl, cells[0])
        if pin is None:
            self.unhomed["a gpios entry whose controller or pin the silicon plane lacks"] = self.unhomed.get(
                "a gpios entry whose controller or pin the silicon plane lacks", 0) + 1
            return
        flags = cells[1] if len(cells) > 1 else 0
        slice_ = self.dt_slice(path, name)
        label = (self.nodes[path].labels or [self.nodes[path].name])[0]
        args = dict(cites=[{"src": slice_, "key": f"{path}:{name}"}, self.pkey(path, name)], deps=[slice_], label=label)
        self.line("pin", pin, "function", "gpio", **args)
        self.line("pin", pin, "active-level", "low" if flags & GPIO_ACTIVE_LOW else "high", **args)
        if flags & (GPIO_PULL_UP | GPIO_PULL_DOWN):
            self.line("pin", pin, "pull", "up" if flags & GPIO_PULL_UP else "down", **args)
        else:
            self.line("pin", pin, "pull", "none", basis="inferred", **args)
        owners = [*self.strings(path, "compatible"), *self.strings(self.nodes[path].parent or "", "compatible")]
        known = next((d for c in owners if (d := DRIVER_DIRECTION.get((c, name)))), "out" if name == "cs-gpios" and any("spi" in c for c in owners) else None)
        words = set(re.split(r"[-_]", name.removesuffix("gpios").strip("-").lower())) - {""}
        basis = "read" if known else "inferred"
        if known:
            direction = known
            args["cites"].append(self.device_cite(path if path in self.instantiated else str(self.nodes[path].parent)))
        elif words & set(GPIO_IN_WORDS):
            direction = "in"
        elif words & set(GPIO_OUT_WORDS):
            direction = "out"
        else:
            direction = None
        if direction:
            self.line("pin", pin, "direction", direction, basis=basis, **args)
        if flags & GPIO_SINGLE_ENDED:
            self.line("pin", pin, "drive", "open-drain" if flags & GPIO_LINE_OPEN_DRAIN else "open-source", **args)
        else:
            self.line("pin", pin, "drive", "none" if direction == "in" else "push-pull", basis=basis, **args)

    def read_irqs(self) -> None:
        nvic = next((p for p, n in self.nodes.items() if any("nvic" in c for c in self.strings(p, "compatible"))), None)
        for path in sorted(self.nodes):
            node = self.nodes[path]
            if "reg" in node.props and path.startswith("/soc/"):
                periph = self.periph_of(path)
                if periph:
                    status_slice = self.dt_slice(path, "status")
                    cites = [{"src": status_slice, "key": f"{path}:status"}, self.pkey(path, "status")]
                    if not self.okay(path):
                        self.line("periph", periph, "enabled", False, cites=cites, deps=[status_slice], label=node.name)
                    elif path in self.instantiated:
                        self.line("periph", periph, "enabled", True, cites=cites + [self.device_cite(path)],
                                  deps=[status_slice, self.set_config], label=node.name)
                    elif self.strings(path, "compatible"):
                        self.line("periph", periph, "enabled", False, how="build-output",
                                  cites=cites + [{"src": self.elf_out, "key": f"__device_dts_ord of {path}"}], deps=[status_slice, self.elf_out],
                                  label=node.name)
                    if self.okay(path):
                        for prop in ("clock-frequency", "current-speed"):
                            if prop in node.props and len(self.ints(path, prop)) == 1:
                                s = self.dt_slice(path, prop)
                                value = self.ints(path, prop)[0]
                                self.line("periph", periph, "speed", None if prop == "clock-frequency" else value,
                                          prop_quantity(prop, value) if prop == "clock-frequency" else None,
                                          cites=[{"src": s, "key": f"{path}:{prop}"}, self.pkey(path, prop)], deps=[s], label=node.name)
            if "interrupts" in node.props and self.okay(path) and nvic:
                parent = path
                cells = self.ints(path, "interrupts")
                s = self.dt_slice(path, "interrupts")
                for k in range(0, len(cells) - 1, 2):
                    irq = self.irq_subject(cells[k], self.periph_of(path))
                    self.line("irq", irq, "priority", cells[k + 1], cites=[{"src": s, "key": f"{path}:interrupts"}, self.pkey(path, "interrupts")],
                              deps=[s], label=node.name)
                del parent
        for number, handler in sorted(self.isr.items()):
            irq = self.irq_subject(number, None)
            if irq is None:
                continue
            on = handler not in SPURIOUS
            cites = [{"src": self.elf_out, "key": f"{ISR_TABLE}[{number}]"}]
            self.line("irq", irq, "enabled", on, how="build-output", cites=cites, deps=[self.elf_out])
            if on:
                self.line("irq", irq, "handler", handler, how="build-output", cites=cites, deps=[self.elf_out])

    def read_clocks(self) -> None:
        """The oscillators the devicetree or Kconfig starts, crystal or clock input, and whether the chip's DC/DC converter is on."""
        clks = {str(f["v"]["name"]): f["a"] for f in self.L.facts.values() if f["kind"] == "clk" and f["v"].get("chip") == self.chip}
        said = lambda path, prop: dict(cites=[{"src": self.dt_slice(path, prop), "key": f"{path}:{prop}"}, self.pkey(path, prop)],
                                       deps=[self.dt_slice(path, prop)], label=self.nodes[path].name)
        for path in sorted(p for p in self.nodes if self.okay(p)):
            kinds = self.strings(path, "compatible")
            for name in ("HSE", "LSE"):
                if any(re.match(rf"st,stm32\w*-{name.lower()}-clock$", k) for k in kinds) or (name == "HSE" and path == "/clocks/clk-hse"):
                    bypass, rate = name.lower() + "-bypass", self.ints(path, "clock-frequency")
                    where = said(path, "status" if "status" in self.nodes[path].props else "compatible")
                    self.line("clock", clks.get(name), "enabled", True, **where)
                    self.line("clock", clks.get(name), "mode", "bypass" if bypass in self.nodes[path].props else "crystal",
                              **(said(path, bypass) if bypass in self.nodes[path].props else where))
                    if len(rate) == 1:
                        self.line("clock", clks.get(name), "frequency", None, prop_quantity("clock-frequency", rate[0]), **said(path, "clock-frequency"))
            if any(re.match(r"nordic,nrf5x-regulator$", k) for k in kinds):
                mode = "regulator-initial-mode"
                self.line("periph", self.periph_names.get("POWER"), "mode", "dc-dc" if self.ints(path, mode) == [1] else "ldo",
                          **said(path, mode if mode in self.nodes[path].props else "compatible"))
            supply = (self.strings(path, "power-supply") or [""])[0] if any(k.endswith("-pwr") and k.startswith("st,") for k in kinds) else ""
            if supply:
                self.line("periph", self.periph_names.get("PWR"), "mode", "dc-dc" if "smps" in supply else "ldo" if supply == "ldo" else supply,
                          **said(path, "power-supply"))
        for sym, osc, mode in K32SRC:
            name = f"CONFIG_CLOCK_CONTROL_NRF_K32SRC_{sym}"
            f = self.L.get(f"sym:{self.slug}:{st.esc(name)}")
            if f and f["v"].get("value") is True and clks.get(osc):
                where = dict(how="config", cites=f["cites"], deps=f.get("deps") or [])
                self.line("clock", clks.get("LFCLK"), "source", clks[osc], **where)
                if mode:
                    self.line("clock", clks.get("LFCLK"), "mode", mode, **where)

    def irq_subject(self, number: int, periph: str | None) -> str | None:
        found = self.irqs.get(number) or []
        if periph:
            hit = [f for f in found if periph in (f["v"].get("periphs") or [])]
            if hit:
                return hit[0]["a"]
        return found[0]["a"] if found else None

    def use_addr(self, aspect: str, subject: str, setting: str) -> str:
        return f"use:{self.slug}:{aspect}:{subject.split(':', 2)[2]}#{setting}"

    def emit_lines(self) -> None:
        self.held: set[tuple[str, str]] = set()
        self.said: dict[tuple[str, str], set[str]] = {}
        for (aspect, subject, setting), rows in sorted(self.candidates.items()):
            read = [r for r in rows if r["basis"] == "read"]
            chosen = read or rows
            if aspect == "periph" and setting == "enabled" and any(r["value"] is True for r in chosen):
                chosen = [r for r in chosen if r["value"] is True]
            values = {st.canon([r["value"], r["quantity"]]) for r in chosen}
            address = self.use_addr(aspect, subject, setting)
            base = {"aspect": aspect, "subject": subject, "setting": setting, "basis": chosen[0]["basis"], "how": chosen[0]["how"]}
            self.said.setdefault((aspect, subject), set()).add(setting)
            if len(values) > 1:
                labels = sorted({str(r["label"]) for r in chosen if r["label"]})
                said = sorted({str(r["value"] if r["value"] is not None else r["quantity"]) for r in chosen})
                self.L.gap(address, base, f"the devicetree configures it two ways: {', '.join(said)} (from {', '.join(labels)})",
                           sorted({c["src"] for r in chosen for c in r["cites"]} | {d for r in chosen for d in r["deps"]}), image=self.img)
                continue
            r = chosen[0]
            cites, deps = [], []
            for x in chosen:
                cites += [c for c in x["cites"] if c not in cites]
                deps += [d for d in x["deps"] if d not in deps]
            labels = sorted({str(x["label"]) for x in chosen if x["label"]})
            v = dict(base, value=r["value"], quantity=r["quantity"], label=", ".join(labels) or None)
            self.L.fact(address, v, cites, "deterministic" if r["basis"] == "read" else "proposed", image=self.img, deps=deps or None)

    def fill_slots(self) -> None:
        frames = st.contract()["frame"]
        universe: dict[tuple[str, str], set[str]] = {}
        image = {"part": self.part}
        for f in self.L.facts.values():
            if f["kind"] == "pad" and f["status"] == "held" and f["v"].get("part") == image["part"] and f["v"].get("chip_pin") and f["v"].get("net"):
                universe.setdefault(("pin", f["v"]["chip_pin"]), set())
        for f in self.L.facts.values():
            if f["kind"] == "dev" and f["scope"].get("image") == self.img and f["v"].get("bus"):
                universe.setdefault(("periph", f["v"]["bus"]), set())
        for key in self.said:
            universe.setdefault(key, set())
        for (aspect, subject), _ in sorted(universe.items()):
            said = self.said.get((aspect, subject), set())
            for setting in frames[aspect]["required"]:
                if setting in said:
                    continue
                address = self.use_addr(aspect, subject, setting)
                v = {"aspect": aspect, "subject": subject, "setting": setting, "basis": "read", "how": "devicetree-property"}
                pin = self.pin_facts.get(subject)
                if aspect == "pin" and pin and SUPPLY_PIN.match(str(pin["v"]["name"])):
                    self.L.na(address, v, "a supply pin has no pin configuration", [subject], image=self.img)
                elif aspect == "pin" and not said:
                    self.L.absent(address, dict(v, how="build-output"), [self.dts_out], image=self.img)
                elif aspect == "clock" and setting == "source" and "enabled" in said:
                    self.L.na(address, v, "an oscillator is a root of the clock tree: no clock feeds it", [subject], image=self.img)
                elif aspect == "periph" and setting == "clock":
                    self.L.gap(address, v, "the silicon plane holds no clock facts to name the bus clock the devicetree's clocks property gates",
                               [self.dts_out], image=self.img)
                elif aspect == "pin" and setting == "direction":
                    self.L.gap(address, v, "the devicetree does not state the direction and its use names no direction this reader infers",
                               [self.dts_out], image=self.img)
                elif aspect == "irq" and setting == "priority":
                    self.L.gap(address, v, "no okay devicetree node gives this interrupt a priority; the driver sets it in code",
                               [self.dts_out, self.elf_out], image=self.img)
                else:
                    self.L.gap(address, v, f"the devicetree and the image do not state the {setting}", [self.dts_out, self.elf_out], image=self.img)

    def unit_path(self, root: str, rel: str) -> str:
        return rel if root == FW else f"{root}/{rel}"

    def unit_addr(self, root: str, rel: str) -> str:
        return f"unit:{self.slug}:{st.esc(self.unit_path(root, rel))}"

    def read_units(self) -> None:
        """Every compile command, the generated files and the modules' among them; a file built more than once is linked when one of its objects is."""
        text = read_text(self.folder / MAP_OUT) if self.map_out else ""
        self.units: set[str] = set()
        self.unplaced = 0
        linked: dict[str, bool] = {}
        for e in self.compile_entries:
            upath = self.compiled_path(e.get("file", ""))
            if upath is None:
                self.unplaced += 1
                self.L.unhome(f"binding.{NAME}", self.slug, UNPLACED, e.get("file", "").rsplit("/", 1)[-1])
                continue
            output = e.get("output") or next(iter(re.findall(r"\s-o\s+(\S+)", e.get("command", ""))), "")
            linked[upath] = linked.get(upath, False) or self.linked(output, text)
        for upath, is_linked in sorted(linked.items()):
            address = f"unit:{self.slug}:{st.esc(upath)}"
            self.units.add(address)
            if self.map_out:
                self.L.fact(address, {"path": upath, "linked": is_linked}, [{"src": self.map_out, "key": upath}, {"src": self.cc_out, "key": upath}],
                            image=self.img, deps=[self.map_out])
            else:
                self.L.gap(address, {"path": upath}, "the build left no link map to say whether it is linked", [self.cc_out], image=self.img)

    def compiled_path(self, path: str) -> str | None:
        """A compiled file by the tree it is in: the firmware's by its own path, another's after the name of the tree or the module."""
        loc = self.paths.locate(path)
        if loc:
            return self.unit_path(*loc)
        p = os.path.normpath(path if os.path.isabs(path) else os.path.join(self.meta.topdir, path)) if path else ""
        hits = [(os.path.normpath(base), name) for name, base in self.meta.modules.items() if base and p.startswith(os.path.normpath(base) + os.sep)]
        if not hits:
            return None
        base, name = max(hits, key=lambda x: len(x[0]))
        return f"{name}/{os.path.relpath(p, base)}".replace(os.sep, "/")

    def linked(self, output: str, text: str) -> bool:
        if not output:
            return False
        if output in text:
            return True
        m = re.match(r"^(.*?)/?CMakeFiles/([^/]+)\.dir/(.+)$", output)
        if not m:
            return False
        folder = f"{m.group(1)}/" if m.group(1) else ""
        return f"{folder}lib{m.group(2)}.a({m.group(3).rsplit('/', 1)[-1]})" in text

    def scan_fw(self) -> None:
        self.cfiles: list[tuple[str, str, str, Path, CFile]] = []
        for fid in self.code_files:
            row = self.L.sources[fid]
            if row["root"] != FW or not row["path"].endswith(C_SUFFIXES):
                continue
            path = self.paths.current(FW, row["path"])
            self.cfiles.append((fid, FW, row["path"], path, c_file(path)))
        self.macros = macro_texts(p for _, _, _, p, _ in self.cfiles)
        self.defined_in: dict[str, set[str]] = {}
        self.lookup: dict[str, str] = {}
        for fid, _, _, _, cf in self.cfiles:
            for d in cf.defines:
                self.defined_in.setdefault(d.name, set()).add(fid)
                if d.args is None and d.text:
                    self.lookup.setdefault(d.name, d.text)

    def named_symbols(self) -> list[dict]:
        """Every symbol the image defines: functions, objects, and the linker's and the assembler's labels; not the marks `$t`, `$d`."""
        return [s for s in self.elf.symbols if s["type"] not in (STT_SECTION, STT_FILE) and s["shndx"] and s["name"] and not s["name"].startswith("$")]

    def read_symbols(self) -> None:
        self.scan_fw()
        defs: dict[str, list[tuple[str, str, str, int, bool]]] = {}
        for fid, root, rel, _, cf in self.cfiles:
            for fn in cf.functions:
                if (fid, fn.name) not in {(d[0], fn.name) for d in defs.get(fn.name, [])}:
                    defs.setdefault(fn.name, []).append((fid, root, rel, fn.line, fn.static))
        elf_syms = self.named_symbols()
        exact = {s["name"] for s in elf_syms}
        bases = Counter(s["name"].split(".")[0] for s in elf_syms)
        groups: dict[str, list[dict]] = {}
        for s in elf_syms:
            base = s["name"].split(".")[0] if re.match(r"^[A-Za-z_]\w*\.", s["name"]) else s["name"]
            key = base if base not in exact and bases[base] == 1 else s["name"]
            groups.setdefault(key, []).append(s)
        self.symb: dict[tuple[str, str], str] = {}
        for name in sorted(set(groups) | set(defs)):
            syms = sorted(groups.get(name, []), key=lambda s: (s["value"], s["name"]))
            found = defs.get(name, [])
            if len(found) > 1:
                for fid, root, rel, line, _ in found:
                    address = f"symb:{self.slug}:{st.esc(name)}#{st.esc(self.unit_path(root, rel))}"
                    self.symb[(fid, name)] = address
                    self.L.fact(address, {"name": name, "type": "function", "unit": self.unit_or_none(root, rel)}, [{"src": fid, "line": line}],
                                image=self.img, deps=[fid, self.elf_out])
                for n, s in enumerate(syms, 1):
                    self.elf_symb(f"symb:{self.slug}:{st.esc(name)}!{n}", name, s)
                continue
            if found:
                fid, root, rel, line, _ = found[0]
                address = f"symb:{self.slug}:{st.esc(name)}"
                self.symb[(fid, name)] = address
                if syms:
                    self.elf_symb(address, name, syms[0], unit=self.unit_or_none(root, rel), source={"src": fid, "line": line}, dep=fid)
                    for n, s in enumerate(syms[1:], 2):
                        self.elf_symb(f"{address}!{n}", name, s)
                else:
                    self.L.fact(address, {"name": name, "type": "function", "unit": self.unit_or_none(root, rel), "linked": False},
                                [{"src": fid, "line": line}, {"src": self.elf_out, "key": name}], image=self.img, deps=[fid, self.elf_out])
                continue
            for n, s in enumerate(syms, 1):
                self.elf_symb(f"symb:{self.slug}:{st.esc(name)}" + (f"!{n}" if n > 1 else ""), name, s)

    def unit_or_none(self, root: str, rel: str) -> str | None:
        address = self.unit_addr(root, rel)
        return address if address in self.units else None

    def elf_symb(self, address: str, name: str, s: dict, unit: str | None = None, source: dict | None = None, dep: str | None = None) -> None:
        section = self.elf.section_of(s["shndx"])
        addr = s["value"] & ~1 if s["type"] == STT_FUNC else s["value"]
        cites = [{"src": self.elf_out, "key": s["name"]}] + ([source] if source else [])
        moved = self.path_moved(addr)
        if moved:
            self.note("a symbol address left out: it moves with the build folder's path")
        self.L.fact(address, {"name": name, "type": SYMBOL_TYPE.get(s["type"], "object"), "addr": None if moved else f"0x{addr:08x}",
                              "size": s["size"], "section": section["name"] if section else None, "unit": unit},
                    cites, image=self.img, deps=[self.elf_out] + ([dep] if dep else []))

    def read_links(self) -> None:
        text = read_text(self.folder / MAP_OUT) if self.map_out else ""
        body = text.split("Memory Configuration", 1)[1].split("Linker script and memory map", 1)[0] if "Memory Configuration" in text else ""
        for line in body.splitlines():
            m = MEMORY.match(line.strip())
            if m and m.group(1) not in ("Name", "*default*"):
                self.L.fact(f"link:{self.slug}:{st.esc(m.group(1))}", {"name": m.group(1), "what": "region", "state": "defined",
                                                                        "addr": f"0x{int(m.group(2), 16):08x}", "size": int(m.group(3), 16)},
                            [{"src": self.map_out, "key": f"Memory Configuration {m.group(1)}"}], image=self.img, deps=[self.map_out])
        for s in self.elf.sections:
            if s["flags"] & SHF_ALLOC and s["name"]:
                address = self.L.unused(f"link:{self.slug}:{st.esc(s['name'])}")
                moved, grows = self.path_moved(s["addr"]), LEAVE_OUT_PATH_MOVED and s["index"] in self.path_sections
                if moved or grows:
                    self.note("a section's address or size left out: it moves with the build folder's path")
                self.L.fact(address, {"name": s["name"], "what": "section", "state": "kept", "addr": None if moved else f"0x{s['addr']:08x}",
                                      "size": None if grows else s["size"]},
                            [{"src": self.elf_out, "key": s["name"]}], image=self.img, deps=[self.elf_out])

    def macro_slice(self, name: str, key: str) -> str:
        sid_ = f"src:slice:{self.slug}:{key}"
        if sid_ in self.L.sources:
            return sid_
        rows = macro_closure(name, self.macros)
        files = sorted(set().union(*(self.defined_in.get(n, ()) for n, _ in rows)))
        version = digest_of(rows)
        self.L.source({"id": sid_, "kind": "slice", "role": "macro", "path": key, "key": key, "of": self.set_sources, "in": files or None,
                       "version": version})
        return sid_

    def init_slice(self, name: str, key: str, fid: str) -> str:
        sid_ = f"src:slice:{self.slug}:{key}"
        if sid_ not in self.L.sources:
            path = fid_path(fid, self.roots)
            self.L.source({"id": sid_, "kind": "slice", "role": "initializer", "path": key, "key": key, "of": self.set_sources, "in": [fid],
                           "version": digest_of([[path.name, initializer_rows(name, path)]])})
        return sid_

    def const_value(self, text: str) -> tuple[Any, str | None]:
        n = eval_int(text, self.lookup)
        if n is not None:
            return n, (text if text != str(n) else None)
        t = collapse(text)
        if t.startswith("{") and t.endswith("}"):
            items = []
            for item in split_args(t[1:-1]):
                if not item:
                    continue
                k = eval_int(item, self.lookup)
                items.append(k if k is not None else self.safe_text(item))
            return items, t
        return self.safe_text(t), None

    def safe_text(self, text: str) -> Any:
        if st.NUMBER_TEXT.match(text) or text in ("y", "n"):
            return scalar(text)
        return text

    def read_fw_code(self) -> None:
        counts: dict[str, int] = {}
        for _, _, _, _, cf in self.cfiles:
            for d in cf.defines:
                if d.args is None and d.text:
                    counts[d.name] = counts.get(d.name, 0) + 1
            for name, _, _ in cf.enums:
                counts[name] = counts.get(name, 0) + 1
            for name, _, _, _ in cf.consts:
                counts[name] = counts.get(name, 0) + 1
        seen_const: set[str] = set()
        for fid, root, rel, path, cf in self.cfiles:
            unit = self.unit_path(root, rel)
            for d in cf.defines:
                if d.args is not None or not d.text:
                    continue
                key = d.name if counts.get(d.name, 0) == 1 else f"{d.name}#{unit}"
                address = f"const:{self.slug}:{st.esc(key.partition('#')[0])}" + (f"#{st.esc(unit)}" if "#" in key else "")
                if address in seen_const:
                    continue
                seen_const.add(address)
                value, expr = self.const_value(d.text)
                self.L.fact(address, {"name": d.name, "value": value, "from": "macro", "expr": expr, "quantity": name_quantity(d.name, value)},
                            [{"src": self.macro_slice(d.name, key), "key": key}], image=self.img, deps=[self.macro_slice(d.name, key)])
            previous: int | None = -1
            for name, text, line in cf.enums:
                if text is not None:
                    value = eval_int(text, {**self.lookup, **{n: str(v) for n, v in self.enum_values.items()}}) if hasattr(self, "enum_values") else eval_int(text, self.lookup)
                else:
                    value = previous + 1 if previous is not None else None
                previous = value
                self.enum_values = getattr(self, "enum_values", {})
                if value is not None:
                    self.enum_values[name] = value
                key = name if counts.get(name, 0) == 1 else f"{name}#{unit}"
                address = f"const:{self.slug}:{st.esc(name)}" + (f"#{st.esc(unit)}" if "#" in key else "")
                if address in seen_const:
                    continue
                seen_const.add(address)
                self.L.fact(address, {"name": name, "value": value if value is not None else self.safe_text(text or name), "from": "enum",
                                      "expr": text if value is not None and text and text != str(value) else None,
                                      "quantity": name_quantity(name, value)},
                            [{"src": fid, "line": line}], image=self.img, deps=[fid])
            for name, init, line, _ in cf.consts:
                key = name if counts.get(name, 0) == 1 else f"{name}#{unit}"
                address = f"const:{self.slug}:{st.esc(name)}" + (f"#{st.esc(unit)}" if "#" in key else "")
                if address in seen_const:
                    continue
                seen_const.add(address)
                value, expr = self.const_value(init)
                self.L.fact(address, {"name": name, "value": value, "from": "initializer", "expr": expr if expr != value else None,
                                      "quantity": name_quantity(name, value)},
                            [{"src": self.init_slice(name, key, fid), "key": key}], image=self.img, deps=[self.init_slice(name, key, fid)])
            for fn in cf.functions:
                self.function_facts(fid, fn, cf)
            self.remarks(fid, unit, cf, path)

    def function_facts(self, fid: str, fn: CFunc, cf: CFile) -> None:
        symb = self.symb.get((fid, fn.name))
        if symb is None:
            return
        fname = symb.split(":", 2)[2]
        seen: dict[str, int] = {}
        seq = 0
        for s in fn.statements:
            v = dict(s.v)
            if s.kind == "call":
                key, kind = f"{fname}>{st.esc(v['callee'])}", "call"
                body = {"caller": symb, "callee": v["callee"], "args": v["args"]}
            elif s.kind == "guard":
                key, kind = f"{fname}>{v['then']}", "guard"
                body = {"in": symb, "cond": v["cond"], "then": v["then"], "value": v["value"]}
            else:
                m = re.match(r"^([A-Za-z_]\w*)->([A-Za-z_]\w*)$", v["target"])
                value = eval_int(v["value"], self.lookup)
                if value is None and v["value"] in ("y", "n"):
                    continue
                if m and (m.group(1) in self.periph_names or m.group(1) in cf.types) and v["op"] in REGOP:
                    kind = "regop"
                    key = f"{fname}>{st.esc(m.group(1) + '.' + m.group(2))}"
                    periph = self.periph_names.get(m.group(1))
                    reg = f"reg:{self.chip_name}:{st.esc(m.group(1))}:{st.esc(m.group(2))}" if periph else None
                    body = {"in": symb, "on": m.group(2), "type": cf.types.get(m.group(1)) or (m.group(1) if periph else None),
                            "via": None if periph else m.group(1), "periph": periph, "reg": reg if reg in self.regs else None,
                            "op": REGOP[v["op"]], "value": value, "expr": v["value"] if value is None or v["value"] != str(value) else None}
                    if body["value"] is None:
                        body["expr"] = v["value"]
                else:
                    kind = "assign"
                    key = f"{fname}>{st.esc(v['target'])}"
                    body = {"in": symb, "target": v["target"], "value": value if value is not None else self.safe_text(v["value"]),
                            "expr": v["value"] if value is not None and v["value"] != str(value) else None}
            self.L.read(kind, self.img)
            n = seen.get(f"{kind}:{key}", 0) + 1
            seen[f"{kind}:{key}"] = n
            address = f"{kind}:{self.slug}:{key}" + (f"!{n}" if n > 1 else "")
            body["seq"] = seq
            seq += 1
            self.L.fact(address, body, [{"src": fid, "line": s.line}], image=self.img, deps=[fid])

    def remarks(self, fid: str, unit: str, cf: CFile, path: Path) -> None:
        text = read_text(path)
        lines = text.split("\n")
        seen: dict[str, int] = {}
        for body, line, end, pos in cf.comments:
            if len(body) < 3 or re.search(r"SPDX-License-Identifier|Copyright", body):
                continue
            fn = next((f for f in cf.functions if f.start <= pos <= f.end), None)
            if fn is not None:
                symbol = fn.name
            else:
                symbol = "-"
                for nxt in lines[end:end + 4]:
                    m = DEFINE.match(nxt) or re.search(r"([A-Za-z_]\w*)\s*(?:\(|=|;|\[|\{)", nxt)
                    if m and nxt.strip():
                        symbol = m.group(1)
                        break
            base = f"remark:{self.slug}:{st.esc(unit)}#{st.esc(symbol)}~{st.text_hash(body)}"
            n = seen.get(base, 0) + 1
            seen[base] = n
            symb = self.symb.get((fid, fn.name)) if fn else None
            self.L.fact(base + (f"!{n}" if n > 1 else ""), {"text": body, "in": symb, "quantities": text_quantities(body) or None},
                        [{"src": fid, "line": line}], image=self.img, deps=[fid])

    def read_binding_remarks(self) -> None:
        import yaml
        compats = {c for p in self.nodes for c in self.strings(p, "compatible")}
        for fid in sorted(m for m in self.L.sources[self.set_dt]["members"] if self.L.sources[m].get("role") == "binding-yaml"
                          and self.L.sources[m]["root"] == FW):
            row = self.L.sources[fid]
            try:
                doc = yaml.safe_load(read_text(self.paths.current(FW, row["path"]))) or {}
            except yaml.YAMLError:
                self.L.unhome(f"binding.{NAME}", self.slug, "a binding file that is not readable YAML", row["path"])
                continue
            if not isinstance(doc, dict):
                continue
            compat = str(doc.get("compatible") or "")
            if compat and compat not in compats:
                continue
            entries = [(compat or row["path"], doc.get("description"))]
            entries += [(name, (p or {}).get("description")) for name, p in sorted((doc.get("properties") or {}).items()) if isinstance(p, dict)]
            for on, desc in entries:
                if not desc:
                    continue
                body = collapse(str(desc))
                address = f"remark:{self.slug}:{st.esc(row['path'])}#{st.esc(on)}~{st.text_hash(body)}"
                if self.L.get(address):
                    continue
                self.L.fact(address, {"text": body, "on": on, "quantities": text_quantities(body) or None}, [{"src": fid, "key": on}],
                            image=self.img, deps=[fid])

    def cover(self) -> None:
        config = read_text(self.folder / CONFIG_OUT).splitlines()
        for kind, sources, records in (
                ("node", [self.dts_out], len(self.nodes)),
                ("prop", [self.dts_out], sum(name not in SKIP_PROPS for n in self.nodes.values() for name in n.props)),
                ("sym", [self.config_out], sum(bool(KCONFIG_ASSIGN.match(x) or KCONFIG_UNSET.match(x)) for x in config)),
                ("dev", [self.dts_out, self.dt_header_out, self.elf_out], len(self.instantiated) + len(set(self.unnamed_devices))),
                ("unit", [self.cc_out, self.map_out], len(self.compile_entries)),
                ("symb", [self.elf_out], len(self.named_symbols())),
                ("link", [self.map_out, self.elf_out], sum(bool(s["flags"] & SHF_ALLOC) for s in self.elf.sections))):
            if all(sources):
                self.L.cover(kind, self.img, sources, records, {UNPLACED: self.unplaced} if kind == "unit" else None)
            else:
                self.L.unhome(f"binding.{NAME}", self.slug, f"no {kind} is covered: an output of the build it is read from is missing")
        if not self.paths.fw_dir:
            self.L.unhome(f"binding.{NAME}", self.slug, "no firmware source is read: the build does not say where the firmware tree lay")
        for what, n in sorted(self.unhomed.items()):
            for _ in range(n):
                self.L.unhome(f"binding.{NAME}", self.slug, what)
