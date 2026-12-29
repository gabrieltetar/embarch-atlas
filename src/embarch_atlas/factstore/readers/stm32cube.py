from __future__ import annotations

import bisect
import os
import posixpath
import re
import subprocess
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any, Iterable, Mapping

from ...dt import Elf
from .. import clockmath
from .. import store as st
from ..hwimport import gpio_token
from ..ledger import file_hash

NAME = "stm32cube"
VERSION = "0.1.0"
PLANES = ("binding", "code")

READELF = "readelf"
FW = "fw"
DRIVES = {"C:/": "/mnt/c/"}
PROJECT_FILES = (".project", ".cproject")
STT_OBJECT, STT_FUNC, STT_SECTION, STT_FILE = 1, 2, 3, 4
SHN_UNDEF, SHN_ABS = 0, 0xFFF1
SHF_ALLOC = 2
IRQ_BASE = 16
KEYWORDS = {"if", "while", "for", "switch", "return", "sizeof", "volatile", "__volatile__", "_Alignof", "alignof", "else", "do", "case", "default", "break", "continue", "goto",
            "__asm", "__asm__", "asm", "__ASM", "typedef", "defined", "__attribute__", "__typeof__", "typeof", "_Static_assert"}
JUMPS = ("return", "break", "continue", "goto")
ASSIGN_OPS = ("<<=", ">>=", "|=", "&=", "^=", "+=", "-=", "*=", "/=", "%=", "=")
REG_OPS = {"=": "write", "|=": "set", "^=": "toggle"}
GPIO_MEMBERS = ("Pin", "Mode", "Pull", "Speed", "Alternate")
GPIO_INIT = "HAL_GPIO_Init"
NVIC_PRIORITY, NVIC_ENABLE = "HAL_NVIC_SetPriority", "HAL_NVIC_EnableIRQ"
DEFAULT_HANDLER = "Default_Handler"
CLOCK_ENABLE = re.compile(r"^__HAL_RCC_(\w+?)_CLK_ENABLE$")
HANDLE_TYPE = re.compile(r"^(\w+?)_HandleTypeDef$")
TYPEDEF_PTR = re.compile(r"\b(\w+?)_(TypeDef|HandleTypeDef)\s*\*\s*(\w+)")
CAST_BASE = re.compile(r"^\(\s*\(\s*(\w+?)_TypeDef\s*\*\s*\)\s*\(?\s*(\w+)\s*\)?\s*\)$")
MEMBER_RE = re.compile(r"^(?P<obj>.+?)\s*->\s*(?P<reg>[A-Za-z_]\w*)\s*(?:\[\s*(?P<idx>[^\]]+)\s*\])?$")
NUMBER = re.compile(r"^(0[xX][0-9a-fA-F]+|0[bB][01]+|[0-9]+)([uUlL]*)$")
TOKEN = re.compile(r"\s*(?:(?P<id>[A-Za-z_]\w*)|(?P<num>(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)[uUlLfF]*)"
                   r"|(?P<str>\"(?:\\.|[^\"\\])*\")|(?P<chr>'(?:\\.|[^'\\])*')"
                   r"|(?P<op>##|<<=|>>=|->|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||\|=|&=|\^=|\+=|-=|\*=|/=|%=|[-+*/%&|^~!<>=?:;,.()\[\]{}#\\]))")
DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)(\([^)]*\))?(.*)$")
MACRO_TEXT = re.compile(r"^([A-Za-z_]\w*)(\([^)]*\))?\s?(.*)$")
DIE = re.compile(r"^\s*<(\d+)><([0-9a-f]+)>: Abbrev Number: (\d+)(?: \(DW_TAG_(\w+)\))?")
ATTR = re.compile(r"^\s*<[0-9a-f]+>\s+DW_AT_(\w+)\s*:\s?(.*)$")
INDIRECT = re.compile(r"^\(indirect (?:line )?string, offset: (?:0x)?[0-9a-f]+\): (.*)$")
REF = re.compile(r"<0x([0-9a-f]+)>")
ADDR_OP = re.compile(r"\(DW_OP_addr: ([0-9a-f]+)\)")
MACRO_OFFSET = re.compile(r"^\s*Offset:\s+(0x[0-9a-f]+|\d+)\s*$")
MACRO_OP = re.compile(r"^\s*DW_MACRO_(\w+)(?:\s*-\s*(.*))?$")
MAP_REGION = re.compile(r"^(\S+)\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)(?:\s+(\S+))?\s*$")
DISCARD = re.compile(r"^\s(\.\S+)\s*(?:0x[0-9a-f]+\s+0x([0-9a-f]+)\s+(\S+))?\s*$")
NAMED_SECTION = re.compile(r"^\.(?:text|rodata|data|bss)\.(\S+)$")
CORE_WRITE = re.compile(r"^__set_([A-Z][A-Z_]*)$")
DISCARD_TAIL = re.compile(r"^\s+0x[0-9a-f]+\s+0x([0-9a-f]+)\s+(\S+)\s*$")
QUANTITY_TEXT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?(GHz|MHz|kHz|KHz|Hz|ms|us|µs|ns|s|mV|V|mA|uA|µA|A|KB|kB|Kbytes|bytes)(?![\w])")
QUANTITY_UNITS = {"GHz": "GHz", "MHz": "MHz", "kHz": "kHz", "KHz": "kHz", "Hz": "Hz", "ms": "ms", "us": "us", "µs": "us", "ns": "ns",
                  "s": "s", "mV": "mV", "V": "V", "mA": "mA", "uA": "uA", "µA": "uA", "A": "A"}
GPIO_MODES = {"GPIO_MODE_INPUT": ("gpio", "in", "none", None), "GPIO_MODE_OUTPUT_PP": ("gpio", "out", "push-pull", None),
              "GPIO_MODE_OUTPUT_OD": ("gpio", "out", "open-drain", None), "GPIO_MODE_AF_PP": ("alternate", None, "push-pull", None),
              "GPIO_MODE_AF_OD": ("alternate", None, "open-drain", None), "GPIO_MODE_ANALOG": ("analog", "none", "none", None),
              "GPIO_MODE_IT_RISING": ("gpio", "in", "none", "rising"), "GPIO_MODE_IT_FALLING": ("gpio", "in", "none", "falling"),
              "GPIO_MODE_IT_RISING_FALLING": ("gpio", "in", "none", "both"), "GPIO_MODE_EVT_RISING": ("gpio", "in", "none", None),
              "GPIO_MODE_EVT_FALLING": ("gpio", "in", "none", None), "GPIO_MODE_EVT_RISING_FALLING": ("gpio", "in", "none", None)}
GPIO_PULLS = {"GPIO_NOPULL": "none", "GPIO_PULLUP": "up", "GPIO_PULLDOWN": "down"}
GPIO_SPEEDS = {"GPIO_SPEED_FREQ_LOW": "low", "GPIO_SPEED_FREQ_MEDIUM": "medium", "GPIO_SPEED_FREQ_HIGH": "high",
               "GPIO_SPEED_FREQ_VERY_HIGH": "very-high"}
AF_NAME = re.compile(r"^GPIO_AF(\d+)_(\w+)$")
PIN_LABEL = re.compile(r"^(\w+?)_(?:PIN|Pin|pin)$")
INIT_SETTINGS = {"Prescaler": "prescaler", "Period": "period", "Mode": "mode", "Resolution": "resolution", "OwnAddress1": "address"}
IOC_SIGNAL = {"GPIO_Output": ("gpio", "out"), "GPIO_Input": ("gpio", "in"), "GPIO_Analog": ("analog", "none")}
IOC_EDGE = {"GPIO_MODE_IT_RISING": "rising", "GPIO_MODE_IT_FALLING": "falling", "GPIO_MODE_IT_RISING_FALLING": "both"}
IOC_DRIVE = {"GPIO_MODE_OUTPUT_PP": "push-pull", "GPIO_MODE_OUTPUT_OD": "open-drain", "GPIO_MODE_AF_PP": "push-pull",
             "GPIO_MODE_AF_OD": "open-drain"}
IOC_LEVEL = {"GPIO_PIN_SET": "high", "GPIO_PIN_RESET": "low"}
CLOCK_STRUCT = re.compile(r"\bRCC_(?:Osc|Clk|PeriphCLK)InitTypeDef\s+([A-Za-z_]\w*)")
SUPPLY_CALLS = ("HAL_PWREx_ConfigSupply", "HAL_PWREx_SMPS_SetMode", "LL_PWR_ConfigSupply")
CLOCK_OVERRIDES = ("LL_RCC_SetSysClkSource", "HAL_RCC_DeInit", "LL_RCC_DeInit")         # the clock tree is not the one the structures give
NO_RATE = "the clock that feeds it is not worked out: the init code does not state every term, or the reader has no formula for this family"
NO_CLOCK = "the reader reads no kernel-clock mux, and the silicon plane gives the muxes no values, so the clock that feeds a peripheral is not named"
SOURCE_MACRO = "!source-macro"
IOC_KEYS_FOR = {"function": ("Signal",), "direction": ("Signal",), "drive": ("GPIO_ModeDefaultOutputPP", "GPIO_Mode"),
                "pull": ("GPIO_PuPd", "GPIO_Pu")}
SETTING_MEMBERS = {"pull": ("Pull",), "speed": ("Mode", "Speed"), "signal": ("Mode", "Alternate")}
AF_DIRECTION = "an alternate-function pin's direction is set by the peripheral signal it carries; the init code does not state it"


@dataclass
class Macro:
    name: str
    params: tuple[str, ...] | None
    body: str
    file: str
    line: int
    elf: bool = True


@dataclass
class Unit:
    offset: int
    name: str
    comp_dir: str
    producer: str
    macro_offset: int | None
    path: str | None = None
    broken: bool = False
    macros: dict[str, Macro] = field(default_factory=dict)
    defined: list[Macro] = field(default_factory=list)


@dataclass
class Func:
    name: str
    unit: Unit
    low: int
    external: bool
    decl_line: int | None
    linked: bool


@dataclass
class Body:
    path: str
    name: str
    start: int
    open: int
    close: int


@dataclass
class Event:
    kind: str
    text: str
    start: int
    end: int
    cond: str | None = None
    guard: tuple[str, str] | None = None


@dataclass
class Site:
    fn: Func
    port: str
    members: dict[str, str]
    bind: dict[str, str]
    deps: set[str]
    unit: Unit
    member_deps: dict[str, str] = field(default_factory=dict)


def source_versions(sources: Iterable[Mapping[str, Any]], roots: Mapping[str, Path], request: Mapping[str, Any]) -> dict[str, str | None]:
    """The slices as the files hold them now, each file read and split once. The compiler is known only from a build, so it stands as built."""
    texts: dict[Path, Text | None] = {}
    out: dict[str, str | None] = {}
    for s in sources:
        if s["kind"] == "tool":
            out[s["id"]] = s.get("version")
            continue
        file = next((f for f in s.get("in") or [] if f.startswith("src:fw:")), None)
        root, _, rel = file[len("src:fw:"):].partition(":") if file else ("", "", "")
        if root not in roots:
            continue
        path = Path(roots[root]) / st.unesc(rel)
        if path not in texts:
            texts[path] = Text(read_source(path)) if path.is_file() else None
        if texts[path] is not None:
            key = str(s["key"])
            out[s["id"]] = texts[path].version(s["role"], key.partition("#")[2] if s["role"] == "initializer" else key)
    return out


@dataclass
class Statements:
    """A function's text, and its statements by what they assign and what they call."""
    text: str
    assigns: dict[str, list[str]]
    calls: dict[str, list[str]]
    comments: dict[str, list[str]]


class Text:
    """A source file and its parts, each split out once: the slices the facts rest on are versions of these."""
    def __init__(self, text: str):
        self.text = text

    @cached_property
    def masked(self) -> tuple[str, list[tuple[int, int, str]]]:
        return mask(self.text)

    @cached_property
    def functions(self) -> dict[str, tuple[int, int, int]]:
        return scan_functions(self.masked[0])

    @cached_property
    def defines(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for m in filter(None, map(DEFINE.match, logical_lines(self.text))):
            out.setdefault(m.group(1), []).append(" ".join(m.group(0).split()))
        return out

    @cached_property
    def ioc(self) -> dict[str, tuple[str, int]]:
        return ioc_pairs(self.text)

    @cached_property
    def bodies(self) -> dict[str, Statements]:
        return {}

    def body(self, fn: str) -> Statements | None:
        if fn not in self.bodies and fn in self.functions:
            start, _, end = self.functions[fn]
            self.bodies[fn] = split_function(self.text[start:end + 1])
        return self.bodies.get(fn)

    def version(self, role: str, name: str) -> str | None:
        if role == "macro":
            found = self.defines.get(name)
            return st.digest("macro\n" + "\n".join(found)) if found else None
        if role == "config-symbol":
            return st.digest("ioc\n" + self.ioc[name][0]) if name in self.ioc else st.digest("ioc-absent\n" + name)
        fn, _, target = name.partition("#")
        body = self.body(fn) if role == "initializer" else None
        if body is None:
            return None
        if not target:
            return st.digest("fn\n" + " ".join(body.text.split()))
        what, _, rest = target.partition(":")
        found = (body.comments.get(rest) if what == "remark" else body.calls.get(rest) if what == "call" else body.assigns.get(target)) or []
        return st.digest("stmt\n" + "\n".join(found))


def split_function(text: str) -> Statements:
    masked, comments = mask(text)
    out = Statements(text, {}, {}, {})
    open_at = masked.find("{")
    close = match_close(masked, open_at, "{", "}") if open_at >= 0 else -1
    if close < 0:
        return out
    for c in filter(None, (clean_comment(x[2]) for x in comments)):
        out.comments.setdefault(st.text_hash(c), []).append(c)
    for e in statements(text, masked, open_at + 1, close):
        for name in {c[0] for c in calls_in(e.text, mask(e.text)[0])}:
            out.calls.setdefault(name, []).append(e.text)
        found = find_assign(e.text) if e.kind == "stmt" else None
        if found:
            out.assigns.setdefault(" ".join(found[0].split()), []).append(e.text)
    return out


def read_source(path: Path) -> str:
    return path.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def logical_lines(text: str) -> list[str]:
    return [line for line, _ in numbered_logical_lines(text)]


def numbered_logical_lines(text: str) -> list[tuple[str, int]]:
    out, held, first = [], "", None
    for n, raw in enumerate(text.split("\n"), 1):
        if first is None:
            first = n
        if raw.endswith("\\"):
            held += raw[:-1] + " "
            continue
        out.append((held + raw, first))
        held, first = "", None
    if held:
        out.append((held, first or 1))
    return out


def mask(text: str) -> tuple[str, list[tuple[int, int, str]]]:
    out = list(text)
    comments: list[tuple[int, int, str]] = []
    i, n = 0, len(text)
    line_start = True
    while i < n:
        c = text[i]
        if c == "\n":
            line_start = True
            i += 1
            continue
        if line_start and c in " \t":
            i += 1
            continue
        if line_start and c == "#":
            j = i
            while j < n and text[j] != "\n":
                if text.startswith("/*", j):
                    k = text.find("*/", j + 2)
                    k = n if k < 0 else k + 2
                    comments.append((j, k, text[j:k]))
                    for x in range(j, k):
                        if out[x] != "\n":
                            out[x] = " "
                    j = k
                    continue
                if text.startswith("//", j):
                    k = text.find("\n", j)
                    k = n if k < 0 else k
                    comments.append((j, k, text[j:k]))
                    for x in range(j, k):
                        out[x] = " "
                    j = k
                    continue
                if text[j] == "\\" and j + 1 < n and text[j + 1] == "\n":
                    out[j] = " "
                    j += 2
                    continue
                out[j] = " "
                j += 1
            i = j
            continue
        line_start = False
        if text.startswith("/*", i):
            k = text.find("*/", i + 2)
            k = n if k < 0 else k + 2
            comments.append((i, k, text[i:k]))
            for x in range(i, k):
                if out[x] != "\n":
                    out[x] = " "
            i = k
            continue
        if text.startswith("//", i):
            k = text.find("\n", i)
            k = n if k < 0 else k
            comments.append((i, k, text[i:k]))
            for x in range(i, k):
                out[x] = " "
            i = k
            continue
        if c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                if text[j] == "\\":
                    out[j] = " "
                    j += 1
                if j < n and text[j] != "\n":
                    out[j] = " "
                j += 1
            i = j + 1
            continue
        i += 1
    return "".join(out), comments


def match_close(masked: str, i: int, open_c: str = "(", close_c: str = ")") -> int:
    depth = 0
    for j in range(i, len(masked)):
        if masked[j] == open_c:
            depth += 1
        elif masked[j] == close_c:
            depth -= 1
            if depth == 0:
                return j
    return -1


def scan_functions(masked: str) -> dict[str, tuple[int, int, int]]:
    out: dict[str, tuple[int, int, int]] = {}
    i, n, depth = 0, len(masked), 0
    while i < n:
        c = masked[i]
        if c == "{":
            j = match_close(masked, i, "{", "}")
            i = n if j < 0 else j + 1
            continue
        if c == "(":
            k = i - 1
            while k >= 0 and masked[k] in " \t\n":
                k -= 1
            e = k + 1
            while k >= 0 and (masked[k].isalnum() or masked[k] == "_"):
                k -= 1
            name = masked[k + 1:e]
            close = match_close(masked, i)
            if close < 0:
                break
            j = close + 1
            while j < n and masked[j] in " \t\n":
                j += 1
            if name and (name[0].isalpha() or name[0] == "_") and name not in KEYWORDS and j < n and masked[j] == "{":
                end = match_close(masked, j, "{", "}")
                if end < 0:
                    break
                start = masked.rfind("\n", 0, k + 1) + 1
                out.setdefault(name, (start, j, end))
                i = end + 1
                continue
            i = close + 1
            continue
        i += 1
    return out


def ioc_unescape(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: m.group(1), text)


def ioc_pairs(text: str) -> dict[str, tuple[str, int]]:
    out: dict[str, tuple[str, int]] = {}
    for n, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith(("#", "!")) or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[ioc_unescape(k.strip())] = (" ".join(ioc_unescape(v).split()), n)
    return out


def scalar(text: str) -> Any:
    t = text.strip()
    m = NUMBER.match(t)
    if m:
        body = m.group(1)
        return int(body[2:], 2) if body[:2] in ("0b", "0B") else int(body, 0) if not (len(body) > 1 and body[0] == "0" and body.isdigit()) else int(body, 8)
    if t in ("true", "false"):
        return t == "true"
    return t


def tokens(text: str) -> list[str]:
    out, i = [], 0
    while i < len(text):
        m = TOKEN.match(text, i)
        if not m or m.end() == i:
            if text[i:].strip() == "":
                break
            out.append(text[i])
            i += 1
            continue
        out.append(m.group(m.lastgroup))
        i = m.end()
    return out


def split_args(text: str) -> list[str]:
    out, depth, cur = [], 0, []
    for c in text:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(c)
    if "".join(cur).strip() or out:
        out.append("".join(cur))
    return [" ".join(a.split()) for a in out]


class Expander:
    def __init__(self, macros: Mapping[str, Macro], stop: Iterable[str] = (), bind: Mapping[str, str] | None = None):
        self.macros = macros
        self.stop = set(stop)
        self.bind = dict(bind or {})

    def expand(self, toks: list[str], hide: frozenset[str] = frozenset(), depth: int = 0) -> list[str]:
        if depth > 60:
            return toks
        out: list[str] = []
        i = 0
        while i < len(toks):
            t = toks[i]
            if t in self.bind and t not in hide:
                out += self.expand(tokens(self.bind[t]), hide | {t}, depth + 1)
                i += 1
                continue
            m = self.macros.get(t)
            if m is None or t in hide or t in self.stop:
                out.append(t)
                i += 1
                continue
            if m.params is None:
                out += self.expand(tokens(m.body), hide | {t}, depth + 1)
                i += 1
                continue
            if i + 1 >= len(toks) or toks[i + 1] != "(":
                out.append(t)
                i += 1
                continue
            args, j = self.collect(toks, i + 1)
            if j < 0:
                out.append(t)
                i += 1
                continue
            out += self.expand(self.substitute(m, args, hide, depth), hide | {t}, depth + 1)
            i = j + 1
        return out

    def collect(self, toks: list[str], i: int) -> tuple[list[list[str]], int]:
        depth, args, cur = 0, [], []
        for j in range(i, len(toks)):
            t = toks[j]
            if t == "(":
                depth += 1
                if depth == 1:
                    continue
            elif t == ")":
                depth -= 1
                if depth == 0:
                    args.append(cur)
                    return args, j
            elif t == "," and depth == 1:
                args.append(cur)
                cur = []
                continue
            cur.append(t)
        return [], -1

    def substitute(self, m: Macro, args: list[list[str]], hide: frozenset[str], depth: int) -> list[str]:
        params = list(m.params or ())
        variadic = bool(params) and params[-1].endswith("...")
        if variadic:
            name = params[-1][:-3].strip() or "__VA_ARGS__"
            params[-1] = name
            if len(args) > len(params):
                rest = args[len(params) - 1:]
                joined: list[str] = []
                for n, a in enumerate(rest):
                    joined += ([","] if n else []) + a
                args = args[:len(params) - 1] + [joined]
        table = {p: (args[n] if n < len(args) else []) for n, p in enumerate(params)}
        body = tokens(m.body)
        out: list[str] = []
        i = 0
        while i < len(body):
            t = body[i]
            if t == "#" and i + 1 < len(body) and body[i + 1] in table:
                out.append('"' + " ".join(table[body[i + 1]]) + '"')
                i += 2
                continue
            if t in table:
                pasted = (i + 1 < len(body) and body[i + 1] == "##") or (out and out[-1] == "##")
                out += table[t] if pasted else self.expand(table[t], hide, depth + 1)
                i += 1
                continue
            out.append(t)
            i += 1
        pasted: list[str] = []
        for t in out:
            if pasted and pasted[-1] == "##":
                pasted.pop()
                prev = pasted.pop() if pasted else ""
                pasted.append(prev + t)
            else:
                pasted.append(t)
        return pasted


class Evaluator:
    def __init__(self, toks: list[str], enums: Mapping[str, int], objects: Mapping[str, tuple[int, bool]] | None = None):
        self.t = [x for x in toks if x not in ("__IO", "volatile", "const")]
        self.i = 0
        self.enums = enums
        self.objects = objects or {}
        self.unsigned = False

    def run(self) -> int | None:
        try:
            v = self.ternary()
        except (IndexError, ValueError, ZeroDivisionError, TypeError):
            return None
        if self.i != len(self.t) or v is None:
            return None
        return v & 0xFFFFFFFF if v < 0 and self.unsigned else v

    def peek(self) -> str | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self) -> str:
        t = self.t[self.i]
        self.i += 1
        return t

    def ternary(self) -> int:
        c = self.binary(0)
        if self.peek() == "?":
            self.take()
            a = self.ternary()
            if self.take() != ":":
                raise ValueError("ternary")
            b = self.ternary()
            return a if c else b
        return c

    LEVELS = [("||",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="), ("<", ">", "<=", ">="), ("<<", ">>"), ("+", "-"), ("*", "/", "%")]

    def binary(self, level: int) -> int:
        if level == len(self.LEVELS):
            return self.unary()
        v = self.binary(level + 1)
        while self.peek() in self.LEVELS[level]:
            op = self.take()
            w = self.binary(level + 1)
            v = self.apply(op, v, w)
        return v

    def apply(self, op: str, a: int, b: int) -> int:
        if op == "/":
            return int(a / b)
        if op == "%":
            return a - int(a / b) * b
        return {"||": lambda: int(bool(a or b)), "&&": lambda: int(bool(a and b)), "|": lambda: a | b, "^": lambda: a ^ b,
                "&": lambda: a & b, "==": lambda: int(a == b), "!=": lambda: int(a != b), "<": lambda: int(a < b), ">": lambda: int(a > b),
                "<=": lambda: int(a <= b), ">=": lambda: int(a >= b), "<<": lambda: (a << b) & 0xFFFFFFFFFFFFFFFF, ">>": lambda: a >> b,
                "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b}[op]()

    def is_cast(self) -> bool:
        j = self.i + 1
        seen = False
        while j < len(self.t) and self.t[j] != ")":
            if not (re.match(r"^[A-Za-z_]\w*$", self.t[j]) or self.t[j] == "*"):
                return False
            if self.t[j] in self.enums:
                return False
            seen = True
            j += 1
        if not seen or j >= len(self.t) - 1:
            return False
        nxt = self.t[j + 1]
        return nxt not in (")", ",", "|", "&", "^", "+", "-", "*", "/", "%", "<<", ">>", "?", ":", "==", "!=", "<", ">") or nxt in ("-", "~")

    def unary(self) -> int:
        t = self.peek()
        if t in ("-", "+", "~", "!"):
            self.take()
            v = self.unary()
            if t == "~":
                self.unsigned = True
            return {"-": -v, "+": v, "~": ~v, "!": int(not v)}[t]
        if t == "&" and self.i + 1 < len(self.t) and self.t[self.i + 1] in self.objects:
            self.take()
            return self.objects[self.take()][0]
        if t == "(":
            if self.is_cast():
                while self.take() != ")":
                    pass
                types = self.t[self.i - 1:self.i]
                if any(x.startswith("uint") for x in types):
                    self.unsigned = True
                return self.unary()
            self.take()
            v = self.ternary()
            if self.take() != ")":
                raise ValueError("paren")
            return v
        return self.primary()

    def primary(self) -> int:
        t = self.take()
        m = NUMBER.match(t)
        if m:
            if "u" in m.group(2).lower():
                self.unsigned = True
            return scalar(m.group(1))
        if t in self.enums:
            return self.enums[t]
        if t in self.objects and self.objects[t][1]:
            return self.objects[t][0]
        if t.startswith("'") and len(t) == 3:
            return ord(t[1])
        raise ValueError(t)


def strip_parens(text: str) -> str:
    t = text.strip()
    while t.startswith("(") and match_close(t, 0) == len(t) - 1:
        t = t[1:-1].strip()
    return t


def find_assign(text: str) -> tuple[str, str, str] | None:
    depth = 0
    i = 0
    while i < len(text):
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif depth == 0:
            for op in ASSIGN_OPS:
                if text.startswith(op, i):
                    before = text[i - 1] if i else ""
                    after = text[i + len(op)] if i + len(op) < len(text) else ""
                    if op == "=" and (after == "=" or before in "=!<>+-*/%&|^"):
                        break
                    if op in ("<<=", ">>=") or before not in "<>":
                        return text[:i].strip(), op, text[i + len(op):].strip()
                    break
        i += 1
    return None


def calls_in(text: str, masked: str) -> list[tuple[str, list[str], int]]:
    out = []
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", masked):
        name = m.group(1)
        if name in KEYWORDS:
            continue
        open_at = m.end() - 1
        close = match_close(masked, open_at)
        if close < 0:
            continue
        out.append((name, split_args(text[open_at + 1:close]), m.start()))
    return out


def statements(text: str, masked: str, start: int, end: int) -> list[Event]:
    events: list[Event] = []
    parse_block(text, masked, start, end, events)
    return events


def skip_ws(masked: str, i: int, end: int) -> int:
    while i < end and masked[i] in " \t\n":
        i += 1
    return i


def word_at(masked: str, i: int) -> str:
    m = re.match(r"[A-Za-z_]\w*", masked[i:i + 64])
    return m.group(0) if m else ""


def segment_end(masked: str, i: int, end: int) -> int:
    depth = 0
    while i < end:
        c = masked[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth == 0 and c in ";{}":
            return i
        i += 1
    return end


def parse_block(text: str, masked: str, i: int, end: int, events: list[Event]) -> None:
    while True:
        i = skip_ws(masked, i, end)
        if i >= end:
            return
        i = parse_statement(text, masked, i, end, events)


def parse_statement(text: str, masked: str, i: int, end: int, events: list[Event]) -> int:
    i = skip_ws(masked, i, end)
    if i >= end:
        return end
    c = masked[i]
    if c == "{":
        close = match_close(masked, i, "{", "}")
        close = end if close < 0 else close
        parse_block(text, masked, i + 1, close, events)
        return close + 1
    if c in ";}":
        return i + 1
    w = word_at(masked, i)
    if w in ("if", "while", "for", "switch"):
        p = skip_ws(masked, i + len(w), end)
        if p < end and masked[p] == "(":
            close = match_close(masked, p)
            if close < 0:
                return end
            cond = " ".join(text[p + 1:close].split())
            head = Event("cond", text[i:close + 1], i, close + 1, cond=cond)
            events.append(head)
            mark = len(events)
            j = parse_statement(text, masked, close + 1, end, events)
            if w == "if":
                inner = [e for e in events[mark:]]
                if len(inner) == 1 and inner[0].kind in ("jump", "stmt"):
                    e = inner[0]
                    if e.kind == "jump":
                        head.guard = (e.cond or "return", e.text)
                    elif calls_in(e.text, mask(e.text)[0]):
                        head.guard = ("call", e.text)
                k = skip_ws(masked, j, end)
                if word_at(masked, k) == "else":
                    j = parse_statement(text, masked, k + 4, end, events)
            return j
    if w == "do":
        j = parse_statement(text, masked, i + 2, end, events)
        k = skip_ws(masked, j, end)
        if word_at(masked, k) == "while":
            p = skip_ws(masked, k + 5, end)
            close = match_close(masked, p) if p < end and masked[p] == "(" else -1
            if close >= 0:
                events.append(Event("cond", text[k:close + 1], k, close + 1, cond=" ".join(text[p + 1:close].split())))
                return segment_end(masked, close + 1, end) + 1
        return j
    if w == "else":
        return parse_statement(text, masked, i + 4, end, events)
    if w in ("case", "default"):
        j = i
        depth = 0
        while j < end:
            if masked[j] == "(":
                depth += 1
            elif masked[j] == ")":
                depth -= 1
            elif masked[j] == ":" and depth == 0 and not masked.startswith("::", j):
                return j + 1
            j += 1
        return end
    j = segment_end(masked, i, end)
    raw = " ".join(text[i:j].split())
    if j < end and masked[j] == "{":
        close = match_close(masked, j, "{", "}")
        close = end if close < 0 else close
        if raw:
            events.append(Event("stmt", raw, i, j))
        parse_block(text, masked, j + 1, close, events)
        return close + 1
    if raw:
        if w in JUMPS:
            events.append(Event("jump", raw[len(w):].strip(), i, j, cond=w))
        else:
            label = re.match(r"^([A-Za-z_]\w*)\s*:\s*(.*)$", raw)
            if label and not label.group(2).startswith(":"):
                raw = label.group(2)
            if raw:
                events.append(Event("stmt", raw, i, j))
    return j + 1


class Image:
    def __init__(self, ctx: Any, image: Mapping[str, Any]):
        self.ctx = ctx
        self.L = ctx.ledger
        self.image = image
        self.slug = ctx.slug
        self.img = ctx.image_id
        self.cfg = dict(image.get(NAME) or {})
        self.drives = dict(self.cfg.get("drives") or DRIVES)
        self.folder = self.output_folder(ctx)
        names = sorted((ctx.request.get("roots") or {FW: "firmware"}).keys())
        self.roots = {n: Path(ctx.roots[n]) for n in names if n in ctx.roots}
        top = os.path.commonpath([str(p) for p in self.roots.values()]) if len(self.roots) > 1 else None
        self.prefix = {n: (posixpath.relpath(str(p), top) if top else "") for n, p in self.roots.items()}
        self.prefix = {n: ("" if p == "." else p) for n, p in self.prefix.items()}
        self.loc: dict[str, tuple[str, str]] = {}
        self.hw = ctx.hardware
        self.chip = self.hw.chip if self.hw else image.get("chip")
        self.chip_name = (self.chip or "chip:").split(":", 1)[1]
        self.files: dict[str, str] = {}
        self.texts: dict[str, Text] = {}
        self.slices: dict[str, str] = {}
        self.read_dirs: set[str] = set()
        self.seq: dict[str, int] = {}
        self.addresses: dict[str, int] = {}
        self.sites: list[Site] = []
        self.unresolved: list[str] = []
        self.calls: dict[str, list[tuple[str, list[str], set[str], Unit]]] = {}
        self.handles: dict[str, dict] = {}
        self.clock_init: dict[tuple[str, str], dict[str, list[tuple[str, Any, set[str], Unit]]]] = {}
        self.clock_on: dict[str, tuple[set[str], list[dict]]] = {}
        self.nvic: dict[str, dict[str, tuple[Any, set[str], list[dict]]]] = {}
        self.symb_of: dict[str, str] = {}
        self.gpio_deps: set[str] = set()

    @staticmethod
    def output_folder(ctx: Any) -> Path:
        text = str(ctx.folder)
        m = re.match(r"^([A-Za-z0-9_-]{2,}):(.*)$", text)
        if m and m.group(1) in ctx.roots:
            return Path(ctx.roots[m.group(1)]) / m.group(2) if m.group(2) else Path(ctx.roots[m.group(1)])
        return Path(text)

    def native(self, text: str) -> str:
        t = text.replace("\\", "/")
        for win, posix in sorted(self.drives.items(), key=lambda x: -len(x[0])):
            if t.lower().startswith(win.lower()):
                return posix + t[len(win):]
        return t

    def place(self, text: str, base: str | None = None) -> str | None:
        t = text.replace("\\", "/")
        if not re.match(r"^[A-Za-z]:/", t) and not t.startswith("/"):
            if base is None:
                return None
            t = base.replace("\\", "/").rstrip("/") + "/" + t
        t = posixpath.normpath(self.native(t))
        best = None
        for name, path in self.roots.items():
            root = str(path).rstrip("/")
            if t.lower().startswith(root.lower() + "/") and (best is None or len(root) > best[2]):
                best = (name, t[len(root) + 1:], len(root))
        if best is None:
            return None
        tree = posixpath.join(self.prefix[best[0]], best[1]) if self.prefix[best[0]] else best[1]
        self.loc[tree] = (best[0], best[1])
        return tree

    def path(self, tree: str) -> Path:
        root, rel = self.loc[tree]
        return self.roots[root] / rel

    def exists(self, tree: str | None) -> bool:
        return bool(tree) and tree in self.loc and self.path(tree).is_file()

    def file_source(self, rel: str, role: str) -> str:
        root, path = self.loc[rel]
        sid = f"src:fw:{root}:{st.esc(path)}"
        if sid not in self.L.sources:
            version = file_hash(self.path(rel))
            if version is None:
                raise FileNotFoundError(self.path(rel))
            self.L.source({"id": sid, "kind": "file", "role": role, "path": path, "root": root, "version": version})
        self.files[rel] = sid
        self.read_dirs.add(f"{root}:{posixpath.dirname(path)}")
        return sid

    def source(self, rel: str) -> Text:
        if rel not in self.texts:
            self.texts[rel] = Text(read_source(self.path(rel)))
        return self.texts[rel]

    def text(self, rel: str) -> str:
        return self.source(rel).text

    def masked(self, rel: str) -> tuple[str, list[tuple[int, int, str]]]:
        return self.source(rel).masked

    def functions(self, rel: str) -> dict[str, tuple[int, int, int]]:
        return self.source(rel).functions

    def run(self) -> dict:
        self.read_outputs()
        self.read_inputs()
        self.read_dwarf()
        self.make_sources()
        self.code_plane()
        self.binding_plane()
        return self.entry()

    def read_outputs(self) -> None:
        elfs = sorted(self.folder.glob("*.elf"))
        if len(elfs) != 1:
            raise FileNotFoundError(f"{self.folder}: expected one ELF, found {len(elfs)}")
        self.elf_path = elfs[0]
        self.elf = Elf(self.elf_path)
        self.artifact = self.elf_path.stem
        self.map_path = self.folder / f"{self.artifact}.map"
        self.list_path = self.folder / f"{self.artifact}.list"
        self.mk = sorted(p for p in self.folder.rglob("subdir.mk"))
        self.deps_files = sorted(p for p in self.folder.rglob("*.d"))
        self.makefile = self.folder / "makefile"
        self.toolchain = ""
        self.defines: set[str] = set()
        self.given: dict[str, dict[Any, set[str]]] = {}         # a -D of the compile commands: its values, and the files that give each
        self.sources: list[tuple[str, str]] = []                # an object of the build and the source it is made from
        for p in self.mk + [self.makefile]:
            if not p.is_file():
                continue
            text = read_source(p)
            m = re.search(r"^# Toolchain: (.+)$", text, re.M)
            if m:
                self.toolchain = m.group(1).strip()
            sub = "" if p.parent == self.folder else str(p.parent.relative_to(self.folder)).replace("\\", "/") + "/"
            for line in text.split("\n"):
                if line.startswith("\tarm-none-eabi-gcc") and " -c " in line:
                    found = set(re.findall(r"(?:^|\s)-D(\S+)", line))
                    self.defines |= found if "-x assembler" not in line else set()
                    for d in found:
                        name, eq, value = d.partition("=")
                        self.given.setdefault(name, {}).setdefault(value if eq else "1", set()).add(p.relative_to(self.folder).as_posix())
            for block in re.findall(r"^(?:C|S|S_UPPER)_SRCS \+= \\\n((?:.*\\\n)*.*)", text, re.M):
                names = [x.strip() for x in block.replace("\\\n", "\n").split("\n") if x.strip()]
                self.sources += [(sub + posixpath.splitext(posixpath.basename(x.replace("\\", "/")))[0] + ".o", x) for x in names]
        comment = next((s for s in self.elf.sections if s.get("name") == ".comment"), None)
        self.compiler = ""
        if comment:
            raw = self.elf.data[comment["off"]:comment["off"] + comment["size"]].split(b"\0")
            self.compiler = sorted({x.decode("utf-8", "replace").strip() for x in raw if x.strip()})[0] if any(x.strip() for x in raw) else ""
        link = read_source(self.makefile) if self.makefile.is_file() else ""
        m = re.search(r'-T"?([^"\s]+)"?', link)
        self.linker_script = m.group(1) if m else None

    def readelf(self, *args: str, wide: bool = False) -> str:
        done = subprocess.run([READELF, *(["-W"] if wide else []), *args, str(self.elf_path)], capture_output=True, check=True,
                              env={**os.environ, "LC_ALL": "C"})
        return done.stdout.decode("utf-8", "replace")

    def read_inputs(self) -> None:
        self.dep_lists: dict[str, list[str]] = {}
        for p in self.deps_files:
            text = read_source(p).replace("\\\n", " ")
            first = text.split("\n", 1)[0]
            target, _, rest = first.partition(":")
            if not rest:
                continue
            self.dep_lists[str(p.relative_to(self.folder)).replace("\\", "/")] = rest.split()

    def read_dwarf(self) -> None:
        info = self.readelf("--debug-dump=info")
        units: list[Unit] = []
        dies: dict[int, dict] = {}
        cur: dict | None = None
        unit: Unit | None = None
        stack: list[int] = []
        for line in info.split("\n"):
            m = DIE.match(line)
            if m:
                depth, off, tag = int(m.group(1)), int(m.group(2), 16), m.group(4)
                if tag is None:
                    cur = None
                    continue
                stack = stack[:depth]
                parent = stack[-1] if stack else None
                stack.append(off)
                cur = {"tag": tag, "depth": depth, "off": off, "parent": parent, "at": {}, "unit": None}
                dies[off] = cur
                if tag == "compile_unit":
                    unit = Unit(off, "", "", "", None)
                    units.append(unit)
                cur["unit"] = unit
                continue
            a = ATTR.match(line)
            if a and cur is not None:
                name, value = a.group(1), a.group(2).strip()
                ind = INDIRECT.match(value)
                cur["at"][name] = ind.group(1) if ind else value
                if cur["tag"] == "compile_unit" and unit is not None:
                    if name == "name":
                        unit.name = cur["at"][name]
                    elif name == "comp_dir":
                        unit.comp_dir = cur["at"][name]
                    elif name == "producer":
                        unit.producer = cur["at"][name]
                    elif name in ("macros", "GNU_macros"):
                        unit.macro_offset = int(value.split()[-1], 0)
        self.units = units
        self.dies = dies
        for u in units:
            u.path = self.place(u.name, u.comp_dir)
        self.read_macros()
        self.enums: dict[str, int] = {}
        for d in dies.values():
            if d["tag"] == "enumerator" and "name" in d["at"] and "const_value" in d["at"]:
                try:
                    self.enums.setdefault(d["at"]["name"], int(d["at"]["const_value"].split()[0], 0))
                except ValueError:
                    pass
        self.funcs: list[Func] = []
        self.globals: list[dict] = []
        for d in dies.values():
            at = d["at"]
            if d["tag"] == "subprogram" and d["depth"] == 1 and "low_pc" in at and "name" in at:
                low = int(at["low_pc"].split()[-1], 0)
                self.funcs.append(Func(at["name"], d["unit"], low, "external" in at, self.int_at(at, "decl_line"), self.alloc(low)))
            if d["tag"] == "variable" and d["depth"] == 1 and "name" in at and ADDR_OP.search(at.get("location", "")):
                addr = int(ADDR_OP.search(at["location"]).group(1), 16)
                self.globals.append({"name": at["name"], "unit": d["unit"], "addr": addr, "type": self.type_name(at.get("type")),
                                     "external": "external" in at, "linked": self.alloc(addr), "array": self.is_array(at.get("type"))})
        self.inline_lines: dict[str, set[int]] = {}
        for d in dies.values():
            at = d["at"]
            if d["tag"] != "inlined_subroutine" or self.int_at(at, "call_file") != 1 or "call_line" not in at:
                continue
            low = at.get("low_pc") or at.get("entry_pc")
            if low and self.alloc(int(low.split()[-1], 0)) and d["unit"] is not None and d["unit"].path:
                self.inline_lines.setdefault(d["unit"].path, set()).add(self.int_at(at, "call_line"))
        self.objects: dict[str, tuple[int, bool]] = {}
        for g in sorted(self.globals, key=lambda g: (g["name"], g["addr"])):
            if g["linked"]:
                self.objects.setdefault(g["name"], (g["addr"], g["array"]))
        self.read_lines()

    def is_array(self, ref: str | None, depth: int = 0) -> bool:
        m = REF.search(ref or "")
        d = self.dies.get(int(m.group(1), 16)) if m else None
        if d is None or depth > 12:
            return False
        if d["tag"] == "array_type":
            return True
        if d["tag"] in ("typedef", "volatile_type", "const_type"):
            return self.is_array(d["at"].get("type"), depth + 1)
        return False

    def int_at(self, at: Mapping[str, str], name: str) -> int | None:
        try:
            return int(at[name].split()[0], 0)
        except (KeyError, ValueError):
            return None

    def type_name(self, ref: str | None, depth: int = 0) -> str | None:
        if not ref or depth > 12:
            return None
        m = REF.search(ref)
        if not m:
            return None
        d = self.dies.get(int(m.group(1), 16))
        if d is None:
            return None
        if d["tag"] == "typedef" and "name" in d["at"]:
            return d["at"]["name"]
        if d["tag"] in ("volatile_type", "const_type", "array_type"):
            return self.type_name(d["at"].get("type"), depth + 1)
        if d["tag"] == "structure_type":
            return d["at"].get("name")
        return d["at"].get("name")

    def alloc(self, addr: int) -> bool:
        return any(s["flags"] & SHF_ALLOC and s["addr"] and s["addr"] <= addr < s["addr"] + s["size"] for s in self.elf.sections)

    def read_macros(self) -> None:
        dump = self.readelf("--debug-dump=macro")
        blocks: dict[int, list[tuple[str, str]]] = {}
        self.cu_blocks: set[int] = set()
        cur: list[tuple[str, str]] | None = None
        here = None
        for line in dump.split("\n"):
            m = MACRO_OFFSET.match(line)
            if m:
                here = int(m.group(1), 0)
                cur = blocks.setdefault(here, [])
                continue
            if line.strip().startswith("Offset into .debug_line") and here is not None:
                self.cu_blocks.add(here)
                continue
            m = MACRO_OP.match(line)
            if m and cur is not None:
                cur.append((m.group(1), m.group(2) or ""))
        for u in self.units:
            if u.macro_offset is None:
                continue
            files: list[str] = [u.name]
            self.walk_macros(u, blocks, u.macro_offset, files, set())
        pool: dict[str, set[tuple[tuple[str, ...] | None, str]]] = {}
        first: dict[str, Macro] = {}
        for u in self.units:
            for m in u.defined:
                pool.setdefault(m.name, set()).add((m.params, m.body))
                first.setdefault(m.name, m)
        for u in self.units:
            if not u.broken:
                continue
            for name, found in pool.items():
                if name not in u.macros and len(found) == 1 and first[name].line:
                    u.macros[name] = first[name]
            self.header_macros(u)

    def header_macros(self, u: Unit) -> None:
        stem = posixpath.splitext(posixpath.basename(u.name.replace("\\", "/")))[0]
        lists = [v for k, v in sorted(self.dep_lists.items()) if posixpath.splitext(posixpath.basename(k))[0] == stem]
        if len(lists) != 1:
            return
        for item in lists[0][1:]:
            tree = self.place(item, u.comp_dir)
            if not tree or not self.exists(tree):
                continue
            for name, params, body, n in self.header_defines(tree):
                if name not in u.macros:
                    u.macros[name] = Macro(name, params, body, item, n, elf=False)

    def header_defines(self, tree: str) -> list[tuple[str, tuple[str, ...] | None, str, int]]:
        if not hasattr(self, "_defines"):
            self._defines: dict[str, list] = {}
        if tree not in self._defines:
            out = []
            for line, first in numbered_logical_lines(self.text(tree)):
                m = DEFINE.match(line)
                if m:
                    params = tuple(p.strip() for p in m.group(2)[1:-1].split(",")) if m.group(2) else None
                    if params == ("",):
                        params = ()
                    body = re.sub(r"/\*.*?(\*/|$)", " ", m.group(3)).split("//")[0]
                    out.append((m.group(1), params, " ".join(body.split()), first))
            self._defines[tree] = out
        return self._defines[tree]

    def walk_macros(self, u: Unit, blocks: Mapping[int, list[tuple[str, str]]], offset: int, files: list[str], seen: set[int]) -> None:
        if offset in seen:
            return
        seen = seen | {offset}
        for op, rest in blocks.get(offset, []):
            if op == "start_file":
                m = re.search(r"filename: (.*)$", rest)
                files.append(m.group(1).strip() if m else "")
            elif op == "end_file":
                if len(files) > 1:
                    files.pop()
            elif op == "import":
                m = re.search(r"offset : (0x[0-9a-f]+|\d+)", rest)
                target = int(m.group(1), 0) if m else None
                if target is None or target in self.cu_blocks or target not in blocks:
                    u.broken = True
                    continue
                self.walk_macros(u, blocks, target, files, seen)
            elif op.startswith("define") or op.startswith("undef"):
                m = re.match(r"lineno\s*:\s*(\d+)\s+macro\s*:\s?(.*)$", rest)
                if not m:
                    continue
                line, text = int(m.group(1)), m.group(2).rstrip()
                mm = MACRO_TEXT.match(text)
                if not mm:
                    continue
                if op.startswith("undef"):
                    u.macros.pop(mm.group(1), None)
                    continue
                params = tuple(p.strip() for p in mm.group(2)[1:-1].split(",")) if mm.group(2) else None
                if params == ("",):
                    params = ()
                macro = Macro(mm.group(1), params, mm.group(3).strip(), files[-1], line)
                u.macros[macro.name] = macro
                u.defined.append(macro)

    def read_lines(self) -> None:
        dump = self.readelf("--debug-dump=decodedline", wide=True)
        self.linked_lines: dict[str, set[int]] = {}
        self.first_line: dict[tuple[str, int], tuple[str, int]] = {}
        unit: Unit | None = None
        current: str | None = None
        by_name = {u.name: u for u in self.units}
        for line in dump.split("\n"):
            if line.startswith("CU: ") and line.endswith(":"):
                name = line[4:-1]
                unit = by_name.get(name) or next((u for u in self.units if u.name.endswith(name)), None)
                current = self.place(name, unit.comp_dir if unit else None) if unit else None
                continue
            if line and not line.startswith(" ") and line.endswith(":") and not line.startswith(("Contents", "File name")):
                current = self.place(line[:-1], unit.comp_dir if unit else None) if unit else None
                continue
            parts = line.split()
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].startswith("0x") and current:
                addr = int(parts[2], 16)
                if self.alloc(addr):
                    self.linked_lines.setdefault(current, set()).add(int(parts[1]))
        self.line_index = {k: sorted(v) for k, v in self.linked_lines.items()}

    def linked(self, rel: str, a: int, b: int) -> bool:
        rows = self.line_index.get(rel) or []
        k = bisect.bisect_left(rows, a)
        return (k < len(rows) and rows[k] <= b) or any(a <= n <= b for n in self.inline_lines.get(rel, ()))

    def make_sources(self) -> None:
        L = self.L
        label = "; ".join(x for x in (self.toolchain, self.compiler) if x) or "arm-none-eabi-gcc"
        self.tool = L.source({"id": "src:tool:arm-none-eabi-gcc", "kind": "tool", "role": "compiler", "path": "arm-none-eabi-gcc",
                              "label": label, "version": st.digest(label)})
        roles = {".c": "tu", ".s": "tu", ".S": "tu", ".h": "header", ".ld": "linker", ".ioc": "ioc"}
        members = {self.tool}
        comp = next((u.comp_dir for u in self.units if u.comp_dir), None)
        self.comp_dir = comp
        for deps in self.dep_lists.values():
            for p in deps:
                rel = self.place(p, comp)
                if self.exists(rel):
                    members.add(self.file_source(rel, roles.get(Path(rel).suffix, "other")))
        for _, p in self.sources:
            rel = self.place(p, comp)
            if self.exists(rel):
                members.add(self.file_source(rel, roles.get(Path(rel).suffix, "other")))
        for u in self.units:
            if self.exists(u.path):
                members.add(self.file_source(u.path, roles.get(Path(u.path).suffix, "other")))
        if self.linker_script:
            rel = self.place(self.linker_script, comp)
            if self.exists(rel):
                members.add(self.file_source(rel, "linker"))
                self.linker_rel = rel
        project_dir = posixpath.dirname(self.place(comp, None) or "") if comp else ""
        self.project_dir = project_dir
        for name in PROJECT_FILES:
            rel = posixpath.join(project_dir, name)
            if self.locate(rel):
                members.add(self.file_source(rel, "project"))
        self.ioc_rel = self.cfg.get("ioc") or self.find_ioc(project_dir)
        if self.ioc_rel and not self.locate(self.ioc_rel):
            self.ioc_rel = None
        self.ioc_src = self.file_source(self.ioc_rel, "ioc") if self.ioc_rel else None
        globs = sorted({f"{d}/*" if not d.endswith(":") else f"{d}*" for d in self.read_dirs})
        self.set_all = L.set_source(f"src:set:{self.slug}:all", "all", members, globs, path=f"the inputs of {self.slug}")
        if self.ioc_src:
            self.set_config = L.set_source(f"src:set:{self.slug}:config", "config", [self.ioc_src], [":".join(self.loc[self.ioc_rel])],
                                           path=f"the CubeMX configuration of {self.slug}")
        folder = str(self.folder)
        self.out_elf = L.output(f"src:out:{self.slug}:{self.elf_path.name}", "elf", self.elf_path.name, self.set_all,
                                file_hash(self.elf_path), folder)
        self.outputs = [self.out_elf]
        if self.map_path.is_file():
            self.out_map = L.output(f"src:out:{self.slug}:{self.map_path.name}", "map", self.map_path.name, self.set_all,
                                    file_hash(self.map_path), folder)
            self.outputs.append(self.out_map)
        else:
            self.out_map = None
        if self.list_path.is_file():
            self.outputs.append(L.output(f"src:out:{self.slug}:{self.list_path.name}", "listing", self.list_path.name, self.set_all,
                                         file_hash(self.list_path), folder))
        for p in self.mk:
            rel = str(p.relative_to(self.folder)).replace("\\", "/")
            self.outputs.append(L.output(f"src:out:{self.slug}:{st.esc(rel)}", "compile-commands", rel, self.set_all, file_hash(p), folder))

    def find_ioc(self, project_dir: str) -> str | None:
        here = posixpath.dirname(project_dir)
        folder = self.folder_of(here) if here else None
        found = sorted(folder.glob("*.ioc")) if folder and folder.is_dir() else []
        return posixpath.join(here, found[0].name) if len(found) == 1 and self.locate(posixpath.join(here, found[0].name)) else None

    def split(self, tree: str) -> tuple[str, str] | None:
        for name, prefix in sorted(self.prefix.items(), key=lambda x: -len(x[1])):
            if not prefix or tree == prefix or tree.startswith(prefix + "/"):
                return name, (tree[len(prefix) + 1:] if prefix and tree != prefix else ("" if prefix else tree))
        return None

    def folder_of(self, tree: str) -> Path | None:
        found = self.split(tree)
        return None if found is None else self.roots[found[0]] / found[1]

    def locate(self, tree: str) -> bool:
        found = self.split(tree)
        if found is None or not (self.roots[found[0]] / found[1]).is_file():
            return False
        self.loc[tree] = found
        return True

    def project(self, rel: str | None) -> bool:
        if not rel:
            return False
        prefixes = self.cfg.get("project_paths")
        if prefixes:
            return any(rel.startswith(p) for p in prefixes)
        top = posixpath.dirname(self.project_dir) if self.project_dir else ""
        return bool(top) and rel.startswith(top + "/") or "/BSP/" in rel

    def slice_of(self, role: str, rel: str, name: str) -> str | None:
        file_id = self.files.get(rel)
        if file_id is None:
            return None
        key = f"{rel}#{name}" if role == "initializer" else name
        sid = f"src:slice:{self.slug}:{'fn' if role == 'initializer' else 'macro'}:{st.esc(rel)}#{st.esc(name)}"
        if sid in self.slices:
            return sid
        version = self.source(rel).version(role, name)
        if version is None:
            return None
        self.L.source({"id": sid, "kind": "slice", "role": role, "of": self.set_all, "key": key, "in": [file_id], "path": f"{rel}#{name}",
                       "version": version})
        self.slices[sid] = version
        return sid

    def macro_slice(self, m: Macro, unit: Unit) -> str | None:
        rel = self.place(m.file, unit.comp_dir)
        if rel is None or rel not in self.files:
            return None
        return self.slice_of("macro", rel, m.name)

    def ioc_slice(self, key: str) -> str:
        sid = f"src:slice:{self.slug}:ioc:{st.esc(key)}"
        if sid not in self.slices:
            version = self.source(self.ioc_rel).version("config-symbol", key)
            self.L.source({"id": sid, "kind": "slice", "role": "config-symbol", "of": self.set_config, "key": key, "in": [self.ioc_src],
                           "path": f"{self.ioc_rel}#{key}", "version": version})
            self.slices[sid] = version
        return sid

    def used_macros(self, text: str, unit: Unit, bind: Mapping[str, str] | None = None, depth: int = 0) -> set[str]:
        out: set[str] = set()
        if depth > 30:
            return out
        for t in set(tokens(text)):
            if bind and t in bind:
                continue
            m = unit.macros.get(t)
            if m is None:
                continue
            sid = self.macro_slice(m, unit)
            if sid:
                out.add(sid)
            if not m.elf:
                out.add(SOURCE_MACRO)
            out |= self.used_macros(m.body, unit, None, depth + 1)
        return out

    def periph_names(self) -> dict[str, str]:
        if not hasattr(self, "_periphs"):
            self._periphs = {f["v"]["name"]: f["a"] for f in self.L.facts.values() if f["kind"] == "periph" and f["v"]["chip"] == self.chip}
            self._bases = {}
            for f in self.L.facts.values():
                if f["kind"] == "periph" and f["v"]["chip"] == self.chip and f["v"].get("base"):
                    self._bases.setdefault(int(f["v"]["base"], 16), f["a"])
        return self._periphs

    def evaluate(self, text: str, unit: Unit, bind: Mapping[str, str] | None = None) -> int | None:
        toks = Expander(unit.macros, (), bind).expand(self.subscripts(tokens(text), unit, bind))
        toks = self.subscripts(toks, unit, bind)
        return Evaluator(toks, self.enums, self.objects).run()

    def subscripts(self, toks: list[str], unit: Unit, bind: Mapping[str, str] | None) -> list[str]:
        arrays = self.arrays(unit)
        out: list[str] = []
        i = 0
        while i < len(toks):
            t = toks[i]
            if t in arrays and i + 1 < len(toks) and toks[i + 1] == "[":
                j = i + 1
                depth = 0
                while j < len(toks):
                    if toks[j] == "[":
                        depth += 1
                    elif toks[j] == "]":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                idx = Evaluator(Expander(unit.macros, (), bind).expand(toks[i + 2:j]), self.enums).run()
                items = arrays[t]
                if idx is None and len(items) == 1:
                    idx = 0
                if idx is not None and 0 <= idx < len(items):
                    out += ["("] + tokens(items[idx]) + [")"]
                    i = j + 1
                    continue
            out.append(t)
            i += 1
        return out

    def arrays(self, unit: Unit) -> dict[str, list[str]]:
        if not hasattr(unit, "_arrays"):
            found: dict[str, list[str]] = {}
            if self.exists(unit.path):
                text = self.text(unit.path)
                masked, _ = self.masked(unit.path)
                for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\[[^\]\n]*\]\s*=\s*\{", masked):
                    close = match_close(masked, m.end() - 1, "{", "}")
                    if close > 0:
                        found[m.group(1)] = [a for a in split_args(text[m.end():close]) if a]
            unit._arrays = found
        return unit._arrays

    def instance(self, text: str, unit: Unit, bind: Mapping[str, str] | None = None, depth: int = 0) -> str | None:
        periphs = self.periph_names()
        t = strip_parens(text)
        if depth > 20:
            return None
        if t in periphs:
            return t
        if bind and t in bind:
            return self.instance(bind[t], unit, None, depth + 1)
        m = re.match(r"^([A-Za-z_]\w*)\s*\[(.+)\]$", t)
        if m and m.group(1) in self.arrays(unit):
            items = self.arrays(unit)[m.group(1)]
            idx = self.evaluate(m.group(2), unit, bind)
            if idx is None and len(items) == 1:
                idx = 0
            if idx is not None and 0 <= idx < len(items):
                return self.instance(items[idx], unit, bind, depth + 1)
            return None
        macro = unit.macros.get(t)
        if macro is not None and macro.params is None:
            return self.instance(macro.body, unit, bind, depth + 1)
        m = CAST_BASE.match(t)
        if m:
            base = self.evaluate(m.group(2), unit, bind)
            self.periph_names()
            found = self._bases.get(base) if base is not None else None
            return found.split(":")[-1] if found else None
        return None

    def source_name(self, text: str, unit: Unit, bind: Mapping[str, str], depth: int = 0) -> str:
        t = strip_parens(text)
        if depth > 8:
            return t
        if t in bind:
            return self.source_name(bind[t], unit, {}, depth + 1)
        m = re.match(r"^([A-Za-z_]\w*)\s*\[(.+)\]$", t)
        if m and m.group(1) in self.arrays(unit):
            items = self.arrays(unit)[m.group(1)]
            idx = self.evaluate(m.group(2), unit, bind)
            if idx is None and len(items) == 1:
                idx = 0
            if idx is not None and 0 <= idx < len(items):
                return self.source_name(items[idx], unit, bind, depth + 1)
        return t

    def name_of(self, value: int, names: Iterable[str], unit: Unit) -> str | None:
        hits = [n for n in names if n in unit.macros and self.evaluate(n, unit) == value]
        return hits[0] if len(hits) == 1 else (hits[0] if hits else None)

    def entry(self) -> dict:
        identity = {"image": self.slug, "binding": NAME, "platform": self.image.get("platform"),
                    "toolchain": self.toolchain or self.compiler or None,
                    "recipe": self.image.get("recipe") or {"by": "project", "steps": ["headless STM32CubeIDE build of the project, "
                                                                                     f"configuration {self.cfg.get('configuration', 'Debug')}"]},
                    "project": self.project_dir or None, "configuration": self.cfg.get("configuration", "Debug"),
                    "defines": sorted(self.defines)}
        return {"identity": identity, "built": True, "outputs": sorted(self.outputs), "target": self.image.get("target") or self.project_dir}

    def fn_address(self, f: Func) -> str:
        return self.symb_of.get(f"{f.name}|{f.unit.offset}") or self.symb_of.get(f.name) or f"symb:{self.slug}:{st.esc(f.name)}"

    def code_plane(self) -> None:
        self.unit_facts()
        self.symbols()
        self.link_facts()
        self.consts()
        self.functions_scan()

    @cached_property
    def compiled(self) -> list[tuple[str, str]]:
        """The objects of the compile commands, each with the source of the given trees it is made from."""
        found = ((obj, self.place(p, self.comp_dir)) for obj, p in self.sources)
        return [(obj, tree) for obj, tree in found if tree]

    def unit_facts(self) -> None:
        linked = {u.path for u in self.units if u.path}
        paths = linked | {tree for _, tree in self.compiled}
        for path in sorted(paths):
            deps = self.project_files() or ([self.files[path]] if path in self.files else [])
            self.L.fact(f"unit:{self.slug}:{st.esc(path)}", {"path": path, "linked": path in linked},
                        [{"src": self.out_elf if path in linked else (self.out_map or self.out_elf), "key": path}], image=self.img,
                        deps=deps or None)
        self.L.cover("unit", self.img, [self.out_elf] + ([self.out_map] if self.out_map else []), len(paths), {
            "compiled sources outside the given trees": len(self.sources) - len(self.compiled),
            "linked units with debug information outside the given trees": sum(not u.path for u in self.units),
            "the build kept no compile commands to list the units left out of the link": int(not self.sources)})

    def project_files(self) -> list[str]:
        return [self.files[t] for t in sorted(self.files) if posixpath.basename(t) in PROJECT_FILES]

    def define_facts(self) -> None:
        """The -D of the compile commands: a symbol of the build as much as a line of the .ioc is."""
        out = {self.L.sources[o]["path"]: o for o in self.outputs}
        for name, values in sorted(self.given.items()):
            address = f"sym:{self.slug}:{st.esc(name)}"
            files = sorted({f for fs in values.values() for f in fs})
            cites = [{"src": out[f], "key": f"-D{name}"} for f in files if f in out] or [{"src": self.set_all, "key": f"-D{name}"}]
            if len(values) > 1:
                said = "; ".join(f"{v} in {', '.join(sorted(fs))}" for v, fs in sorted(values.items()))
                self.L.gap(address, {"name": name, "origin": "define"}, f"the compile commands give it more than one value: {said}",
                           [c["src"] for c in cites], image=self.img)
                continue
            self.L.fact(address, {"name": name, "value": scalar(next(iter(values))), "origin": "define"}, cites, image=self.img,
                        deps=self.project_files() or None)

    def symbols(self) -> None:
        sections = self.elf.sections
        rows: list[dict] = []
        file_unit: Unit | None = None
        by_base = {}
        for u in self.units:
            if u.path:
                by_base.setdefault(posixpath.basename(u.path), []).append(u)
        funcs = {}
        for f in self.funcs:
            if f.linked:
                funcs.setdefault((f.name, f.low & ~1), f)
        gvars = {(g["name"], g["addr"]): g for g in self.globals if g["linked"]}
        for s in self.elf.symbols():
            typ = s["type"]
            if typ == STT_FILE:
                cands = by_base.get(posixpath.basename(s["name"].replace("\\", "/"))) or []
                file_unit = cands[0] if len(cands) == 1 else None
                continue
            name = s["name"]
            if not name or name.startswith("$") or s["shndx"] == SHN_UNDEF:
                continue
            if typ == STT_SECTION:
                continue
            addr = s["value"] & ~1 if typ == STT_FUNC else s["value"]
            sec = sections[s["shndx"]]["name"] if s["shndx"] < len(sections) else ("*ABS*" if s["shndx"] == SHN_ABS else None)
            unit = None
            if typ == STT_FUNC and (name, addr) in funcs:
                unit = funcs[(name, addr)].unit
            elif typ == STT_OBJECT and (name, addr) in gvars:
                unit = gvars[(name, addr)]["unit"]
            elif s["bind"] == 0:
                unit = file_unit
            kind = {STT_FUNC: "function", STT_OBJECT: "object"}.get(typ, "symbol")
            rows.append({"name": name, "type": kind, "addr": f"0x{addr:x}", "size": s["size"], "section": sec, "unit": unit, "linked": True})
        for name, section, size, unit in self.discarded():
            rows.append({"name": name, "type": "function" if section.startswith(".text") else "object", "section": section, "size": size,
                         "unit": unit, "linked": False})
        groups: dict[str, list[dict]] = {}
        for r in rows:
            groups.setdefault(r["name"], []).append(r)
        for name, group in sorted(groups.items()):
            uniq = {(r["addr"] if r["linked"] else r["section"], (r["unit"] or Unit(-1, "", "", "", None)).path, r["linked"]): r for r in group}
            group = list(uniq.values())
            qualify = len(group) > 1
            seen_addr: dict[str, int] = {}
            for r in sorted(group, key=lambda r: (not r["linked"], str((r["unit"] and r["unit"].path) or ""), str(r.get("addr")))):
                upath = r["unit"].path if r["unit"] and r["unit"].path else None
                suffix = f"#{st.esc(upath)}" if qualify and upath else ""
                address = f"symb:{self.slug}:{st.esc(name)}{suffix}"
                n = seen_addr[address] = seen_addr.get(address, 0) + 1
                address += f"!{n}" if n > 1 else ""
                v = {"name": name, "type": r["type"], "addr": r.get("addr") if r["linked"] else None, "size": r["size"] if r["size"] else None,
                     "section": r["section"], "unit": f"unit:{self.slug}:{st.esc(upath)}" if upath else None,
                     "linked": None if r["linked"] else False}
                if v["unit"] and self.L.get(v["unit"]) is None:
                    v["unit"] = None
                cites = [{"src": self.out_elf, "key": name}] if r["linked"] else [{"src": self.out_map or self.out_elf, "key": r["section"]}]
                self.L.fact(address, v, cites, image=self.img)
                if r["unit"] is not None and r["linked"]:
                    self.symb_of[f"{name}|{r['unit'].offset}"] = address
                if r["linked"] and name not in self.symb_of:
                    self.symb_of[name] = address
        self.L.cover("symb", self.img, [self.out_elf] + ([self.out_map] if self.out_map else []),
                     len(rows))

    def discarded(self) -> list[tuple[str, str, int | None, Unit | None]]:
        if not self.map_path.is_file():
            return []
        lines = read_source(self.map_path).split("\n")
        out = []
        try:
            start = lines.index("Discarded input sections")
        except ValueError:
            return []
        by_path = {u.path: u for u in self.units if u.path}
        i = start + 1
        custom: dict[tuple[str, str], int | None] = {}
        while i < len(lines) and not lines[i].startswith("Memory Configuration"):
            m = DISCARD.match(lines[i])
            if m:
                section, size, obj = m.group(1), m.group(2), m.group(3)
                if obj is None and i + 1 < len(lines):
                    t = DISCARD_TAIL.match(lines[i + 1])
                    if t:
                        size, obj = t.group(1), t.group(2)
                        i += 1
                made = {tree for o, tree in self.compiled if obj and ("/" + obj.replace("\\", "/")).endswith("/" + o)}
                path = made.pop() if len(made) == 1 else None
                unit = by_path.get(path) or Unit(-1, path, "", "", None, path=path) if path else None
                named = NAMED_SECTION.match(section)
                if unit is not None and named:
                    out.append((named.group(1), section, int(size, 16) if size else None, unit))
                elif unit is not None and unit.path:
                    custom[(unit.path, section)] = int(size, 16) if size else None
            i += 1
        seen = {(n, u.path) for n, _, _, u in out}
        for g in sorted(self.globals, key=lambda g: (g["name"], g["addr"])):
            unit = g["unit"]
            if g["linked"] or not unit or not unit.path or (g["name"], unit.path) in seen or not self.exists(unit.path):
                continue
            section = section_attribute(self.text(unit.path), g["name"])
            if section and (unit.path, section) in custom:
                out.append((g["name"], section, custom[(unit.path, section)], unit))
                seen.add((g["name"], unit.path))
        return out

    def link_facts(self) -> None:
        if self.map_path.is_file():
            lines = read_source(self.map_path).split("\n")
            if "Memory Configuration" in lines:
                i = lines.index("Memory Configuration") + 3
                while i < len(lines) and lines[i].strip():
                    m = MAP_REGION.match(lines[i].strip())
                    if m and m.group(1) != "*default*":
                        self.L.fact(f"link:{self.slug}:{st.esc(m.group(1))}", {"name": m.group(1), "what": "region", "state": "defined",
                                                                               "addr": f"0x{int(m.group(2), 16):x}", "size": int(m.group(3), 16)},
                                    [{"src": self.out_map, "key": f"Memory Configuration:{m.group(1)}"}], image=self.img)
                    i += 1
        for s in self.elf.sections:
            if s.get("name") and s["flags"] & SHF_ALLOC:
                self.L.fact(self.L.unused(f"link:{self.slug}:{st.esc(s['name'])}"), {"name": s["name"], "what": "section", "state": "kept",
                                                                      "addr": f"0x{s['addr']:x}", "size": s["size"]},
                            [{"src": self.out_elf, "key": s["name"]}], image=self.img)
        self.L.cover("link", self.img, [self.out_elf] + ([self.out_map] if self.out_map else []),
                     sum(bool(s["flags"] & SHF_ALLOC) for s in self.elf.sections),
                     {"the memory regions: the build left no link map": int(not self.out_map)})

    def consts(self) -> None:
        defs: dict[str, dict[tuple[str, str], tuple[Macro, Unit]]] = {}
        for u in self.units:
            fallback = [m for m in u.macros.values() if not m.elf] if u.broken else []
            for m in u.defined + sorted(fallback, key=lambda m: (m.file, m.line, m.name)):
                if m.params is not None or m.line == 0:
                    continue
                rel = self.place(m.file, u.comp_dir)
                if not self.project(rel) or rel not in self.files:
                    continue
                defs.setdefault(m.name, {}).setdefault((rel, m.body), (m, u))
        for name, found in sorted(defs.items()):
            qualify = len({k[0] for k in found}) > 1
            for (rel, body), (m, u) in sorted(found.items()):
                address = f"const:{self.slug}:{st.esc(name)}" + (f"#{st.esc(rel)}" if qualify else "")
                if self.L.get(address) is not None:
                    continue
                value: Any = self.evaluate(name, u) if body else None
                v = {"name": name, "value": value if value is not None else (body or ""), "from": "macro",
                     "expr": body if value is not None and body and body != str(value) else None}
                sid = self.slice_of("macro", rel, name)
                cites = ([{"src": self.out_elf, "key": f"macro:{name}"}] if m.elf else []) + ([{"src": sid, "key": name}] if sid else [])
                if not cites:
                    continue
                deps = [sid] if sid else None
                periph = self.instance(body, u) if body else None
                if periph:
                    v["refs"] = [self.periph_names()[periph]]
                self.L.fact(address, v, cites, image=self.img, deps=deps)
                for c in self.define_comments(rel, m.line):
                    self.remark(c[1], rel, name, None, name, [{"src": sid, "key": name}] if sid else cites, deps)

    def define_comments(self, rel: str, line: int) -> list[tuple[int, str]]:
        text = self.text(rel)
        _, comments = self.masked(rel)
        starts = self.line_starts(rel)
        out = []
        for a, b, body in comments:
            first = bisect.bisect_right(starts, a)
            last = bisect.bisect_right(starts, max(a, b - 1))
            if first == line or (last == line - 1 and not text[starts[last - 1]:a].strip()):
                out.append((first, clean_comment(body)))
        return [x for x in out if x[1]]

    def line_starts(self, rel: str) -> list[int]:
        key = f"_starts:{rel}"
        if not hasattr(self, "_line_starts"):
            self._line_starts: dict[str, list[int]] = {}
        if key not in self._line_starts:
            text = self.text(rel)
            self._line_starts[key] = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]
        return self._line_starts[key]

    def line_of(self, rel: str, offset: int) -> int:
        return bisect.bisect_right(self.line_starts(rel), offset)

    def remark(self, text: str, unit_rel: str, symbol: str, fn_address: str | None, on: str | None, cites: list[dict],
               deps: list[str] | None) -> None:
        base = f"remark:{self.slug}:{st.esc(unit_rel)}#{st.esc(symbol)}~{st.text_hash(text)}"
        address = base
        n = 1
        while self.L.get(address) is not None:
            if self.L.get(address)["v"]["text"] == text and self.L.get(address)["v"].get("in") == fn_address:
                return
            address = f"{base}!{n}"
            n += 1
        quantities = []
        for m in QUANTITY_TEXT.finditer(text):
            unit = QUANTITY_UNITS.get(m.group(2))
            if unit:
                try:
                    quantities.append(st.quantity(f"{m.group(1)} {unit}"))
                except ValueError:
                    pass
        v = {"text": text, "in": fn_address, "on": on, "quantities": quantities, "about": []}
        self.L.fact(address, v, cites, image=self.img, deps=deps)

    def functions_scan(self) -> None:
        linked = sorted((f for f in self.funcs if f.linked and f.unit.path), key=lambda f: (f.unit.path, f.name))
        per_file: dict[str, list[Func]] = {}
        for f in linked:
            per_file.setdefault(f.unit.path, []).append(f)
        found: list[tuple[Func, str, tuple[int, int, int]]] = []
        for rel, fns in sorted(per_file.items()):
            if rel not in self.files or Path(rel).suffix.lower() == ".s":
                continue
            bodies = self.functions(rel)
            for f in fns:
                if f.name in bodies:
                    found.append((f, rel, bodies[f.name]))
        for f, rel, span in found:
            self.scan_function(f, rel, span)
        self.resolve_sites()

    def scan_function(self, f: Func, rel: str, span: tuple[int, int, int]) -> None:
        text = self.text(rel)
        masked, comments = self.masked(rel)
        start, open_at, close = span
        fslice = self.slice_of("initializer", rel, f.name)
        if fslice is None:
            return
        fn = self.fn_address(f)
        if self.L.get(fn) is None:
            return
        project = self.project(rel)
        fcite = [{"src": fslice, "key": f"{rel}#{f.name}"}, {"src": self.out_elf, "key": f.name}]
        params = {m.group(3): m.group(1) for m in TYPEDEF_PTR.finditer(text[start:open_at])}
        params.update({m.group(3): m.group(1) for m in TYPEDEF_PTR.finditer(text[open_at:close])})
        events = statements(text, masked, open_at + 1, close)
        struct: dict[str, dict[str, tuple[str, int, str]]] = {}
        clock_structs = set(CLOCK_STRUCT.findall(masked[open_at:close]))

        def part(target: str) -> tuple[str, list[dict]]:
            sid = self.part_slice(rel, f.name, target) or fslice
            return sid, [{"src": sid, "key": self.L.sources[sid]["key"]}, {"src": self.out_elf, "key": f.name}]

        def calls(found: list[tuple[str, list[str], int]]) -> None:
            for name, args, _ in found:
                sid, cites = part("call:" + name)
                self.call_fact(f, fn, name, args, cites, sid, project)

        for e in events:
            a, b = self.line_of(rel, e.start), self.line_of(rel, max(e.start, e.end - 1))
            if not self.linked(rel, a, b):
                continue
            emasked = mask(e.text)[0]
            if e.kind == "cond":
                calls(calls_in(e.text, emasked))
                if e.guard and project:
                    then, body = e.guard
                    self.ordered(fn, "guard", then, {"in": fn, "cond": e.cond, "then": then, "value": body or None}, fcite, [fslice])
                continue
            if e.kind == "jump":
                calls(calls_in(e.text, emasked))
                continue
            if re.match(r"^(?:static\s+|const\s+|volatile\s+|__IO\s+)*[A-Za-z_]\w*(?:\s*\*)*\s+\**[A-Za-z_]\w*\s*(?:\[[^\]]*\])?\s*(?:=|$)", e.text) \
                    and not re.match(r"^[A-Za-z_]\w*\s*=", e.text):
                found = find_assign(e.text)
                if found:
                    calls(calls_in(found[2], mask(found[2])[0]))
                continue
            found = find_assign(e.text)
            if found:
                lhs, op, rhs = found
                calls(calls_in(rhs, mask(rhs)[0]))
                sid, cites = part(" ".join(lhs.split()))
                if not self.regop(f, fn, lhs, op, rhs, e.text, params, cites, sid) and project:
                    self.assign_fact(f, fn, lhs, op, rhs, cites, sid)
                    member = re.match(r"^([A-Za-z_]\w*)\s*(?:\.|->)\s*(\w+)$", lhs)
                    if member and member.group(2) in GPIO_MEMBERS:
                        struct.setdefault(member.group(1), {})[member.group(2)] = (rhs, a, sid)
                    self.handle_assign(f, lhs, rhs, sid)
                    self.clock_assign(f, clock_structs, lhs, rhs, sid)
                continue
            for name, args, pos in calls_in(e.text, emasked):
                sid, cites = part("call:" + name)
                if pos == 0 or not e.text[:pos].strip():
                    macro = f.unit.macros.get(name)
                    if macro is not None and macro.params is not None:
                        self.macro_statement(f, fn, name, e.text, params, cites, sid, project)
                        continue
                self.call_fact(f, fn, name, args, cites, sid, project)
                if name == GPIO_INIT and len(args) == 2:
                    var = strip_parens(args[1]).lstrip("&").strip()
                    held = struct.get(var, {})
                    self.sites.append(Site(f, args[0], {k: v[0] for k, v in held.items()}, {}, {sid}, f.unit,
                                           member_deps={k: v[2] for k, v in held.items()}))
                if name in (NVIC_PRIORITY, NVIC_ENABLE) and project:
                    self.nvic_call(f, name, args, cites, sid)
        if project:
            for a, b, body in comments:
                if open_at < a < close:
                    t = clean_comment(body)
                    if t:
                        sid = self.part_slice(rel, f.name, f"remark:{st.text_hash(t)}") or fslice
                        self.remark(t, rel, f.name, fn, None, [{"src": sid, "key": self.L.sources[sid]["key"]}], [sid])

    def part_slice(self, rel: str, fn: str, target: str) -> str | None:
        file_id = self.files.get(rel)
        if file_id is None:
            return None
        sid = f"src:slice:{self.slug}:fn:{st.esc(rel)}#{st.esc(fn)}#{st.esc(target)}"
        if sid not in self.slices:
            version = self.source(rel).version("initializer", f"{fn}#{target}")
            if version is None:
                return None
            self.L.source({"id": sid, "kind": "slice", "role": "initializer", "of": self.set_all, "key": f"{rel}#{fn}#{target}", "in": [file_id],
                           "path": f"{rel}#{fn}#{target}", "version": version})
            self.slices[sid] = version
        return sid

    def param_names(self, head: str, name: str) -> list[str]:
        k = head.find(name)
        if k < 0:
            return []
        p = head.find("(", k)
        close = match_close(head, p) if p >= 0 else -1
        if close < 0:
            return []
        out = []
        for part in split_args(head[p + 1:close]):
            m = re.search(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$", part)
            if m and m.group(1) != "void":
                out.append(m.group(1))
        return out

    def ordered(self, fn: str, kind: str, name: str, v: dict, cites: list[dict], deps: list[str]) -> str:
        base = f"{kind}:{self.slug}:{fn.split(':', 2)[2]}>{st.esc(name)}"
        n = self.addresses.get(base, 0)
        self.addresses[base] = n + 1
        self.L.read(kind, self.img)
        address = base if n == 0 else f"{base}!{n}"
        seq = self.seq.get(fn, 0)
        self.seq[fn] = seq + 1
        self.L.fact(address, {**v, "seq": seq}, cites, image=self.img, deps=clean(deps))
        return address

    def is_function(self, name: str) -> bool:
        if not hasattr(self, "_function_names"):
            self._function_names = {f.name for f in self.funcs} | set(self.symb_of)
        return name in self._function_names

    def call_fact(self, f: Func, fn: str, name: str, args: list[str], cites: list[dict], fslice: str, project: bool) -> None:
        macro = f.unit.macros.get(name)
        if macro is not None and macro.params is not None:
            return
        if name in KEYWORDS or (macro is not None and macro.params is None and not self.is_function(name)):
            return
        self.ordered(fn, "call", name, {"caller": fn, "callee": name, "args": args}, cites, [fslice])
        self.calls.setdefault(name, []).append((fn, args, {fslice}, f.unit))
        core = CORE_WRITE.match(name)
        if core and len(args) == 1:
            target = {"periph": None, "reg": core.group(1), "type": "core", "via": None}
            expanded = " ".join(Expander(f.unit.macros, set(self.periph_names())).expand(tokens(args[0])))
            self.regop_fact(f, fn, target, "=", args[0], expanded, args[0], cites, {fslice} | self.used_macros(args[0], f.unit))

    def assign_fact(self, f: Func, fn: str, lhs: str, op: str, rhs: str, cites: list[dict], fslice: str) -> None:
        target = " ".join(lhs.split())
        value: Any = self.evaluate(rhs, f.unit) if op == "=" else None
        deps = {fslice} | self.used_macros(rhs, f.unit)
        v: dict[str, Any] = {"in": fn, "target": target}
        if value is not None:
            v["value"] = value
            if rhs != str(value):
                v["expr"] = rhs
        else:
            v["value"] = rhs if op == "=" else f"{op} {rhs}"
        periph = self.instance(rhs, f.unit)
        if periph:
            v["refs"] = [self.periph_names()[periph]]
        self.ordered(fn, "assign", target, v, cites, sorted(deps))

    def handle_assign(self, f: Func, lhs: str, rhs: str, fslice: str) -> None:
        m = re.match(r"^([A-Za-z_]\w*)\s*\.\s*(Instance|Init\s*\.\s*[\w.\s\[\]]+)$", lhs)
        if not m:
            return
        var = m.group(1)
        g = next((g for g in self.globals if g["name"] == var and g["linked"] and g["type"] and HANDLE_TYPE.match(g["type"])), None)
        if g is None:
            return
        h = self.handles.setdefault(var, {"type": g["type"], "instance": None, "init": {}, "deps": set(), "unit": f.unit})
        deps = {fslice} | self.used_macros(rhs, f.unit)
        if m.group(2) == "Instance":
            h["instance"] = (rhs, self.instance(rhs, f.unit), deps)
        else:
            member = re.sub(r"\s+", "", m.group(2))[len("Init."):]
            h["init"].setdefault(member, []).append((rhs, self.evaluate(rhs, f.unit), deps, f.unit))

    def clock_assign(self, f: Func, structs: set[str], lhs: str, rhs: str, fslice: str) -> None:
        """A member of a structure HAL_RCC_OscConfig, HAL_RCC_ClockConfig or HAL_RCCEx_PeriphCLKConfig is given."""
        var, _, member = re.sub(r"\s+", "", lhs).partition(".")
        if var in structs and member:
            self.clock_init.setdefault((f.name, var), {}).setdefault(member, []).append(
                (strip_parens(rhs), self.evaluate(rhs, f.unit), {fslice} | self.used_macros(rhs, f.unit), f.unit))

    def regop(self, f: Func, fn: str, lhs: str, op: str, rhs: str, source: str, params: Mapping[str, str], cites: list[dict],
              fslice: str) -> bool:
        if "->" not in lhs:
            return False
        stop = set(self.periph_names())
        expanded = " ".join(Expander(f.unit.macros, stop).expand(tokens(lhs)))
        target = self.register(expanded, params, f.unit)
        if target is None:
            return False
        rhs_x = " ".join(Expander(f.unit.macros, stop).expand(tokens(rhs)))
        self.regop_fact(f, fn, target, op, rhs, rhs_x, rhs, cites, {fslice} | self.used_macros(source, f.unit))
        return True

    def register(self, expanded: str, params: Mapping[str, str], unit: Unit) -> dict | None:
        t = strip_parens(expanded)
        m = MEMBER_RE.match(t)
        if not m:
            return None
        obj, reg = strip_parens(m.group("obj")), m.group("reg")
        periphs = self.periph_names()
        if obj in periphs:
            return {"periph": obj, "reg": reg, "type": None, "via": None}
        cast = CAST_BASE.match("(" + obj + ")") or CAST_BASE.match(obj)
        if cast:
            base = self.evaluate(cast.group(2), unit)
            found = self._bases.get(base) if base is not None else None
            if found:
                return {"periph": found.split(":")[-1], "reg": reg, "type": cast.group(1), "via": None}
            return {"periph": None, "reg": reg, "type": cast.group(1), "via": cast.group(2)}
        inst = re.match(r"^\(?\s*([A-Za-z_]\w*)\s*\)?\s*->\s*Instance$", obj)
        if inst:
            var = inst.group(1)
            kind = params.get(var)
            return {"periph": None, "reg": reg, "type": kind, "via": f"{var}->Instance"}
        var = re.match(r"^\(?\s*([A-Za-z_]\w*)\s*\)?$", obj)
        if var and params.get(var.group(1)):
            return {"periph": None, "reg": reg, "type": params[var.group(1)], "via": var.group(1)}
        return None

    def regop_fact(self, f: Func, fn: str, target: dict, op: str, rhs: str, rhs_x: str, expr: str, cites: list[dict], deps: set[str]) -> None:
        clear = op == "&=" and strip_parens(rhs_x).startswith("~")
        kind = "clear" if clear else REG_OPS.get(op, "write" if op == "=" else "modify")
        value_text = strip_parens(rhs_x)[1:] if clear else rhs_x
        modify = modify_parts(rhs_x) if op == "=" else None
        if modify:
            kind = "modify"
            value_text = modify[1]
        value = Evaluator(tokens(value_text), self.enums, self.objects).run() if value_text else None
        mask_value = Evaluator(tokens(modify[0]), self.enums, self.objects).run() if modify else (value if kind in ("set", "clear") else None)
        periph = target["periph"]
        name = f"{periph or target['type'] or 'REG'}.{target['reg']}"
        v: dict[str, Any] = {"in": fn, "on": target["reg"], "type": target["type"], "via": target["via"], "op": kind}
        if periph:
            pa = self.periph_names().get(periph)
            v["periph"] = pa
            v["type"] = v["type"] or ((self.L.get(pa) or {"v": {}})["v"].get("type") if pa else None)
            reg = f"reg:{self.chip_name}:{st.esc(periph)}:{st.esc(target['reg'])}"
            if self.L.get(reg) is not None:
                v["reg"] = reg
                span = bit_span(mask_value)
                if span:
                    hits = [a for a, lsb, width in self.fields_of(reg) if (lsb, width) == span]
                    if hits:
                        v["field"] = hits[0]
        if value is not None:
            v["value"] = value
            v["expr"] = expr if expr != str(value) else None
        else:
            v["expr"] = expr
        refs = self.symbol_refs(expr, f.unit)
        if refs:
            v["refs"] = refs
        self.ordered(fn, "regop", name, v, cites, sorted(deps))

    def symbol_refs(self, text: str, unit: Unit) -> list[str]:
        names = set(tokens(" ".join(Expander(unit.macros, set(self.periph_names())).expand(tokens(text)))))
        return sorted({self.symb_of[n] for n in names if n in self.objects and n in self.symb_of})

    def macro_statement(self, f: Func, fn: str, name: str, source: str, params: Mapping[str, str], cites: list[dict], fslice: str,
                        project: bool) -> None:
        stop = set(self.periph_names())
        expanded = " ".join(Expander(f.unit.macros, stop).expand(tokens(source)))
        deps = {fslice} | self.used_macros(source, f.unit)
        m = CLOCK_ENABLE.match(name)
        if m and project:
            periph = m.group(1)
            if periph in self.periph_names():
                held = self.clock_on.setdefault(periph, (set(), []))
                held[0].update(deps)
                held[1].extend(c for c in cites if c not in held[1])
        for e in statements(expanded, mask(expanded)[0], 0, len(expanded)):
            if e.kind != "stmt":
                continue
            found = find_assign(strip_parens(e.text))
            if not found:
                continue
            lhs, op, rhs = found
            if "->" not in lhs:
                continue
            target = self.register(lhs, params, f.unit)
            if target is None:
                continue
            self.regop_fact(f, fn, target, op, rhs, rhs, source, cites, deps)

    def nvic_call(self, f: Func, name: str, args: list[str], cites: list[dict], fslice: str) -> None:
        if not args:
            return
        number = self.evaluate(args[0], f.unit)
        irq = self.irq_by_number(number)
        if irq is None:
            return
        deps = {fslice} | self.used_macros(" ".join(args), f.unit)
        lines = self.nvic.setdefault(irq, {})
        if name == NVIC_ENABLE:
            lines.setdefault("enabled", (True, deps, cites))
        elif len(args) >= 2:
            prio = self.evaluate(args[1], f.unit)
            if prio is not None:
                lines.setdefault("priority", (prio, deps, cites))

    def irq_by_number(self, number: int | None) -> str | None:
        if number is None or number < 0:
            return None
        if not hasattr(self, "_irqs"):
            self._irqs: dict[int, str] = {}
            for x in sorted(self.L.facts.values(), key=lambda x: x["a"]):
                if x["kind"] == "irq" and x["v"]["chip"] == self.chip:
                    self._irqs.setdefault(x["v"]["number"], x["a"])
        return self._irqs.get(number)

    def fields_of(self, reg: str) -> list[tuple[str, int, int]]:
        if not hasattr(self, "_fields"):
            self._fields: dict[str, list[tuple[str, int, int]]] = {}
            for x in sorted(self.L.facts.values(), key=lambda x: x["a"]):
                if x["kind"] == "field" and x["status"] == "held":
                    self._fields.setdefault(x["v"]["reg"], []).append((x["a"], x["v"]["lsb"], x["v"]["width"]))
        return self._fields.get(reg, [])

    def resolve_sites(self) -> None:
        resolved: list[tuple[Site, str, dict[str, str], set[str], list[dict]]] = []
        for site in self.sites:
            uses = set(tokens(site.port + " " + " ".join(site.members.values())))
            span = self.functions(site.fn.unit.path)[site.fn.name]
            names = self.param_names(self.text(site.fn.unit.path)[span[0]:span[1]], site.fn.name)
            bound = uses & set(names)
            bindings: list[tuple[dict[str, str], set[str], Unit | None]] = [({}, set(), None)]
            if bound:
                bindings = []
                for caller, args, deps, cunit in self.calls.get(site.fn.name, []):
                    bind = {}
                    for n, p in enumerate(names):
                        if n < len(args) and p in bound:
                            value = self.evaluate(args[n], cunit)
                            bind[p] = str(value) if value is not None else args[n]
                    bindings.append((bind, deps | self.used_macros(" ".join(args), cunit), cunit))
                if not bindings:
                    self.unresolved.append(f"{site.fn.name}: {GPIO_INIT}({site.port}, ...) takes its pin from a parameter no linked caller sets")
                    continue
            for bind, extra, _ in bindings:
                port = self.instance(site.port, site.unit, bind)
                pins = self.evaluate(site.members.get("Pin", ""), site.unit, bind) if site.members.get("Pin") else None
                deps = set(site.deps) | extra | self.used_macros(site.port + " " + site.members.get("Pin", ""), site.unit, bind)
                if "Pin" in site.member_deps:
                    deps.add(site.member_deps["Pin"])
                self.gpio_deps |= deps
                if port is None or pins is None or not re.match(r"^GPIO[A-Z]$", port):
                    self.unresolved.append(f"{site.fn.name}: {GPIO_INIT}({site.port}, ...) with pin {site.members.get('Pin')!r}")
                    continue
                for bit in range(16):
                    if pins >> bit & 1:
                        call = sorted(site.deps)[0]
                        resolved.append((site, f"P{port[-1]}{bit}", bind, deps, [{"src": self.out_elf, "key": site.fn.name},
                                                                             {"src": call, "key": self.L.sources[call]["key"]}]))
        self.resolved = resolved

    def pin_address(self, name: str) -> str | None:
        if not hasattr(self, "_pins"):
            self._pins: dict[str, str] = {}
            pins = sorted((x for x in self.L.facts.values() if x["kind"] == "pin" and x["v"]["chip"] == self.chip), key=lambda x: x["a"])
            for x in pins:
                self._pins.setdefault(str(x["v"]["name"]).upper(), x["a"])
            for x in pins:
                self._pins.setdefault(gpio_token(str(x["v"]["name"])).upper(), x["a"])
        return self._pins.get(name.upper())

    def binding_plane(self) -> None:
        self.ioc = self.read_symbols()
        self.pin_lines()
        self.clock_lines()
        self.periph_lines()
        self.irq_lines()

    def read_symbols(self) -> dict[str, tuple[str, int]]:
        """The symbols the build is configured with, the -D of its commands and the lines of the .ioc; the .ioc's are returned."""
        self.define_facts()
        pairs = self.read_ioc() if self.ioc_src else {}
        self.L.cover("sym", self.img, [self.set_config] if self.ioc_src else [self.set_all], len(self.given) + len(pairs),
                     {"the build kept no compile commands to read its defines from": int(not self.sources)})
        return pairs

    def read_ioc(self) -> dict[str, tuple[str, int]]:
        pairs = self.source(self.ioc_rel).ioc
        for key, (value, line) in sorted(pairs.items()):
            sid = self.ioc_slice(key)
            self.L.fact(f"sym:{self.slug}:{st.esc(key)}", {"name": key, "value": scalar(value) if value else "", "origin": "ioc"},
                        [{"src": self.ioc_src, "key": key}, {"src": sid, "key": key}], image=self.img, deps=[sid])
        return pairs

    def use(self, aspect: str, subject: str, setting: str, value: Any, cites: list[dict], deps: Iterable[str], basis: str = "read",
            how: str = "init-code", prov: str = "deterministic", label: str | None = None, stated: list[dict] | None = None,
            premises: list[str] | None = None) -> None:
        deps = set(deps)
        if SOURCE_MACRO in deps and basis == "read":
            basis, how, prov = "inferred", "macro", "proposed"
        v: dict[str, Any] = {"aspect": aspect, "subject": subject, "setting": setting, "basis": basis, "how": how}
        if isinstance(value, dict) and st.is_quantity(value):
            v["quantity"] = value
        else:
            v["value"] = value
        if label:
            v["label"] = label
        if stated:
            v["stated"] = stated
            deps |= {self.ioc_slice(st.unesc(row["by"].split(":", 2)[2])) for row in stated if row["by"].startswith("sym:")}
        self.L.fact(self.use_address(aspect, subject, setting), v, cites, prov, image=self.img, deps=clean(deps), premises=premises)

    def use_address(self, aspect: str, subject: str, setting: str) -> str:
        return f"use:{self.slug}:{aspect}:{subject.split(':', 2)[2]}#{st.esc(setting)}"

    def use_gap(self, aspect: str, subject: str, setting: str, reason: str, searched: Iterable[str], how: str = "init-code") -> None:
        self.L.gap(self.use_address(aspect, subject, setting), {"aspect": aspect, "subject": subject, "setting": setting, "basis": "read",
                                                                 "how": how}, reason, clean(searched), image=self.img)

    def pin_lines(self) -> None:
        per_pin: dict[str, dict[str, list[tuple[Any, set[str], list[dict], str]]]] = {}
        labels: dict[str, str] = {}
        for site, pin, bind, deps, cites in self.resolved:
            unit = site.unit
            mode_text = site.members.get("Mode")
            values: dict[str, Any] = {}
            where = f"{site.fn.name}"
            if mode_text:
                mode = self.evaluate(mode_text, unit, bind)
                name = self.name_of(mode, GPIO_MODES, unit) if mode is not None else None
                if name:
                    function, direction, drive, edge = GPIO_MODES[name]
                    values.update({"function": function, "drive": drive})
                    if direction:
                        values["direction"] = direction
                    if edge:
                        values["interrupt-edge"] = edge
                    if function == "alternate":
                        alt = site.members.get("Alternate")
                        if alt:
                            stem = AF_NAME.match(strip_parens(alt))
                            if stem:
                                values["signal"] = stem.group(2)
                    if function != "analog" and direction != "in" and site.members.get("Speed"):
                        speed = self.evaluate(site.members["Speed"], unit, bind)
                        sname = self.name_of(speed, GPIO_SPEEDS, unit) if speed is not None else None
                        if sname:
                            values["speed"] = GPIO_SPEEDS[sname]
            if site.members.get("Pull"):
                pull = self.evaluate(site.members["Pull"], unit, bind)
                pname = self.name_of(pull, GPIO_PULLS, unit) if pull is not None else None
                if pname:
                    values["pull"] = GPIO_PULLS[pname]
            pin_text = self.source_name(site.members.get("Pin", ""), unit, bind)
            lab = PIN_LABEL.match(pin_text)
            if lab and unit.macros.get(pin_text) and self.project(self.place(unit.macros[pin_text].file, unit.comp_dir)):
                labels.setdefault(pin, lab.group(1))
            for setting, value in values.items():
                members = SETTING_MEMBERS.get(setting, ("Mode",))
                extra = {site.member_deps[m] for m in members if m in site.member_deps}
                extra |= self.used_macros(" ".join(site.members.get(m, "") for m in members), unit, bind)
                per_pin.setdefault(pin, {}).setdefault(setting, []).append((value, set(deps) | extra, cites, where))
        searched = sorted(self.gpio_deps) or [self.out_elf]
        if self.unresolved:
            searched = sorted(set(searched) | {self.out_elf})
        configured = set()
        stated_pins = self.ioc_pins()
        for pin, settings in sorted(per_pin.items()):
            subject = self.pin_address(pin)
            if subject is None:
                continue
            configured.add(subject)
            for setting, rows in sorted(settings.items()):
                values = sorted({json_key(r[0]) for r in rows})
                deps = set().union(*(r[1] for r in rows))
                cites = []
                for r in rows:
                    cites += [c for c in r[2] if c not in cites]
                if len(values) > 1:
                    self.use_gap("pin", subject, setting, "the init code sets this pin more than once with different values: "
                                 + "; ".join(f"{r[0]} in {r[3]}" for r in rows), deps)
                    continue
                stated = self.ioc_stated(pin, setting, rows[0][0], stated_pins)
                self.use("pin", subject, setting, rows[0][0], cites, deps, label=labels.get(pin) if setting == "function" else None,
                         stated=stated)
            if "direction" not in settings and settings.get("function") and settings["function"][0][0] == "alternate":
                self.use_gap("pin", subject, "direction", AF_DIRECTION, set().union(*(r[1] for r in settings["function"])))
            for setting in st.contract()["frame"]["pin"]["required"]:
                if setting not in settings and not (setting == "direction" and settings.get("function") and settings["function"][0][0] == "alternate"):
                    self.use_gap("pin", subject, setting, "the init code that configures this pin does not set it", searched)
        for pin, keys in sorted(stated_pins.items()):
            subject = self.pin_address(pin)
            if subject is None or subject in configured:
                continue
            self.ioc_pin_lines(pin, subject, keys)
            configured.add(subject)
        left = len(self.sources) - len(self.compiled)
        unread = (f"{left} compiled source files lie outside the given trees" if left else
                  "" if self.compiled else "the build kept no compile commands, so no source file was read")
        part = self.ctx.image.get("part") or (self.hw.part if self.hw else None)
        for pad in sorted((x for x in self.L.facts.values() if x["kind"] == "pad" and x["v"].get("part") == part and x["v"].get("chip_pin")
                           and x["v"].get("net")), key=lambda x: x["a"]):
            subject = pad["v"]["chip_pin"]
            if subject in configured:
                continue
            configured.add(subject)
            port = re.match(r"^P([A-Z])\d+$", gpio_token(str((self.L.get(subject) or {"v": {}})["v"].get("name", ""))))
            for setting in st.contract()["frame"]["pin"]["required"]:
                if unread:
                    self.use_gap("pin", subject, setting, unread + ": one of them may configure this pin", searched)
                elif self.unresolved:
                    self.use_gap("pin", subject, setting, "a GPIO init call in the code could not be resolved to its pins: "
                                 + "; ".join(sorted(set(self.unresolved))), searched)
                else:
                    self.L.absent(self.use_address("pin", subject, setting), {"aspect": "pin", "subject": subject, "setting": setting,
                                                                               "basis": "read", "how": "init-code"}, clean(searched), image=self.img)

    def ioc_pins(self) -> dict[str, dict[str, tuple[str, int]]]:
        out: dict[str, dict[str, tuple[str, int]]] = {}
        for key, val in self.ioc.items():
            m = re.match(r"^(P[A-Z]\d+)(?:[-_ ][^.]*)?\.(\w+)$", key)
            if m:
                out.setdefault(m.group(1), {})[m.group(2)] = (key, val[0])
        return out

    def ioc_stated(self, pin: str, setting: str, value: Any, pins: Mapping[str, Mapping[str, tuple[str, str]]]) -> list[dict] | None:
        keys = pins.get(pin) or {}
        said = self.ioc_values(keys)
        if setting not in said:
            return None
        key, stated = said[setting]
        if setting == "signal" and isinstance(value, str) and str(stated).startswith(value + "_"):
            return None
        return [{"by": f"sym:{self.slug}:{st.esc(key)}", "value": stated}]

    def ioc_values(self, keys: Mapping[str, tuple[str, str]]) -> dict[str, tuple[str, Any]]:
        out: dict[str, tuple[str, Any]] = {}
        if "Signal" in keys:
            key, sig = keys["Signal"]
            if sig in IOC_SIGNAL:
                out["function"] = (key, IOC_SIGNAL[sig][0])
                out["direction"] = (key, IOC_SIGNAL[sig][1])
            elif sig.startswith("GPXTI"):
                out["function"] = (key, "gpio")
                out["direction"] = (key, "in")
            elif sig.startswith("ADC") or sig.startswith("COMP") or sig.startswith("DAC"):
                out["function"] = (key, "analog")
            elif not sig.startswith("GPIO_") and "_" in sig:
                out["function"] = (key, "alternate")
                out["signal"] = (key, sig)
        for k in ("GPIO_PuPd", "GPIO_Pu"):
            if k in keys and keys[k][1] in GPIO_PULLS:
                out["pull"] = (keys[k][0], GPIO_PULLS[keys[k][1]])
        if "GPIO_Speed" in keys:
            key, val = keys["GPIO_Speed"]
            if val in GPIO_SPEEDS:
                out["speed"] = (key, GPIO_SPEEDS[val])
        if "GPIO_ModeDefaultEXTI" in keys:
            key, val = keys["GPIO_ModeDefaultEXTI"]
            if val in IOC_EDGE:
                out["interrupt-edge"] = (key, IOC_EDGE[val])
        for k in ("GPIO_ModeDefaultOutputPP", "GPIO_Mode"):
            if k in keys and keys[k][1] in IOC_DRIVE:
                out["drive"] = (keys[k][0], IOC_DRIVE[keys[k][1]])
        if "PinState" in keys and keys["PinState"][1] in IOC_LEVEL:
            out["initial-level"] = (keys["PinState"][0], IOC_LEVEL[keys["PinState"][1]])
        return out

    def ioc_pin_lines(self, pin: str, subject: str, keys: Mapping[str, tuple[str, str]]) -> None:
        said = self.ioc_values(keys)
        label = keys.get("GPIO_Label", (None, None))[1]
        for setting, (key, value) in sorted(said.items()):
            sid = self.ioc_slice(key)
            self.use("pin", subject, setting, value, [{"src": self.ioc_src, "key": key}, {"src": sid, "key": key}], [sid], basis="inferred",
                     how="ioc", prov="proposed", label=label if setting == "function" else None)
        prefix = next(iter(keys.values()))[0].rpartition(".")[0]
        for setting in st.contract()["frame"]["pin"]["required"]:
            if setting not in said:
                searched = {self.ioc_slice(f"{prefix}.{k}") for k in IOC_KEYS_FOR[setting]} | set(self.gpio_deps)
                self.use_gap("pin", subject, setting, "only the .ioc names this pin, and it does not state this setting; no init code configures it",
                             searched, how="ioc")

    def periph_lines(self) -> None:
        lines: dict[str, dict[str, tuple[Any, set[str], list[dict]]]] = {}
        gaps: dict[str, dict[str, tuple[str, set[str]]]] = {}
        stated_ioc = self.ioc_periphs()
        for var, h in sorted(self.handles.items()):
            inst = h.get("instance")
            periph = inst[1] if inst else None
            stem = HANDLE_TYPE.match(h["type"]).group(1)
            g = next(g for g in self.globals if g["name"] == var and g["linked"])
            deps = set(inst[2]) if inst else set()
            cites = [{"src": self.out_elf, "key": var}]
            v = {"name": var, "driver": f"HAL {stem}", "bus": self.periph_names().get(periph) if periph else None}
            self.L.fact(f"dev:{self.slug}:{st.esc(var)}", v, cites, image=self.img, deps=clean(deps) or None)
            if periph is None:
                continue
            ioc_name = strip_parens(inst[0])
            initialized = any(c for c in self.calls if re.match(rf"^HAL_{stem}(?:Ex)?_Init$", c) and
                              any(var in " ".join(a) for _, a, _, _ in self.calls[c]))
            if initialized:
                lines.setdefault(periph, {})["enabled"] = (True, deps, cites)
            for member, rows in sorted(h["init"].items()):
                values = {r[1] for r in rows}
                mdeps = deps | set().union(*(r[2] for r in rows))
                settings = [f"parameter.{member}"] + ([INIT_SETTINGS[member]] if member in INIT_SETTINGS else [])
                for setting in settings:
                    if len(values) != 1 or None in values:
                        gaps.setdefault(periph, {})[setting] = ("the init code sets it to a value computed at run time or more than once: "
                                                                + "; ".join(r[0] for r in rows), mdeps)
                    else:
                        lines.setdefault(periph, {})[setting] = (rows[0][1], mdeps, cites)
            self.ioc_periph_names[periph] = ioc_name
        gated = self.gated_enables()
        for periph, (deps, cites, _) in sorted(gated.items()):
            lines.setdefault(periph, {}).setdefault("enabled", (True, deps, cites))
        for periph, (deps, cites) in sorted(self.clock_on.items()):
            lines.setdefault(periph, {}).setdefault("enabled", (True, deps, cites))
        for periph, settings in sorted(lines.items()):
            subject = self.periph_names()[periph]
            for setting, (value, deps, cites) in sorted(settings.items()):
                stated = self.periph_stated(periph, setting, value)
                premises = [gated[periph][2]] if setting == "enabled" and periph in gated else None
                self.use("periph", subject, setting, value, cites, deps, stated=stated, premises=premises)
            for setting, (reason, deps) in sorted(gaps.get(periph, {}).items()):
                if setting not in settings:
                    self.use_gap("periph", subject, setting, reason, deps)
        for periph, settings in sorted(gaps.items()):
            if periph in lines:
                continue
            subject = self.periph_names()[periph]
            for setting, (reason, deps) in sorted(settings.items()):
                self.use_gap("periph", subject, setting, reason, deps)
        done = set(lines) | set(gaps)
        for ip, keys in sorted(stated_ioc.items()):
            periph = ip if ip in self.periph_names() else None
            if periph is None or periph in done or periph in self.ioc_periph_names:
                continue
            subject = self.periph_names()[periph]
            for param, key in sorted(keys.items()):
                sid = self.ioc_slice(key)
                value = scalar(self.ioc[key][0])
                resolved = self.ioc_value(value)
                self.use("periph", subject, f"parameter.{param}", resolved, [{"src": self.ioc_src, "key": key}, {"src": sid, "key": key}],
                         [sid], basis="inferred", how="ioc", prov="proposed")
            done.add(periph)
            self.use_gap("periph", subject, "enabled", "only the .ioc names this peripheral; no init code enables it",
                         [self.ioc_slice(f"{ip}.IPParameters")] + sorted(self.gpio_deps), how="ioc")
        subjects = set()
        for x in list(self.L.facts.values()):
            if x["kind"] == "use" and x["scope"]["image"] == self.img and x["v"]["aspect"] == "periph":
                subjects.add(x["v"]["subject"])
        for x in list(self.L.facts.values()):
            if x["kind"] == "dev" and x["scope"]["image"] == self.img and x["v"].get("bus"):
                subjects.add(x["v"]["bus"])
        for subject in sorted(subjects):
            for setting in ("enabled", "clock"):
                address = self.use_address("periph", subject, setting)
                if self.L.get(address) is not None:
                    continue
                if setting == "clock":
                    self.use_gap("periph", subject, "clock", NO_CLOCK, [])
                else:
                    self.use_gap("periph", subject, "enabled", "no clock-enable macro and no HAL init call for this peripheral was found "
                                 "in the init code", sorted(self.gpio_deps) or [self.out_elf])

    # ---------------------------------------------------------------- clocks, bus rates, supply

    def clock_said(self, member: str) -> tuple[str | None, Any, set[str]]:
        """The one value the init code gives a member of its RCC structures, as text and number; `?` where two places differ. An
        oscillator structure sets only the oscillators its type names, and its PLL only when it switches it."""
        rows = []
        for given in self.clock_init.values():
            if member.startswith("PLL.") and any(r[0].endswith("_NONE") for r in given.get("PLL.PLLState", [])):
                continue
            kind, types = re.match(r"^(HSE|LSE|HSI48|HSI|LSI)(State|Div)$", member), given.get("OscillatorType")
            if kind and types and not any(re.search(rf"OSCILLATORTYPE_{kind[1]}\b", r[0]) for r in types):
                continue
            rows += given.get(member, [])
        deps = set().union(*(r[2] for r in rows)) if rows else set()
        if not rows:
            return None, None, deps
        return (rows[0][0], rows[0][1], deps) if len({(r[0], r[1]) for r in rows}) == 1 else ("?", None, deps)

    def oscillator(self, name: str, deps: set[str]) -> int | None:
        """An oscillator's frequency, as the macro the HAL itself computes with gives it."""
        found = {}
        for unit in {id(r[3]): r[3] for given in self.clock_init.values() for rows in given.values() for r in rows}.values():
            value = self.evaluate(f"{name}_VALUE", unit)
            if type(value) is int and value > 0:
                found.setdefault(value, set()).update(self.used_macros(f"{name}_VALUE", unit))
        if len(found) != 1:
            return None
        value, used = found.popitem()
        deps |= used
        return value

    def clock_lines(self) -> None:
        clks = {f["v"]["name"]: f["a"] for f in self.L.facts.values() if f["kind"] == "clk" and f["v"].get("chip") == self.chip}
        cites = [{"src": self.out_elf, "key": fn} for fn in sorted({fn for fn, _ in self.clock_init})]
        for name in ("HSE", "LSE"):
            state, _, deps = self.clock_said(name + "State")
            subject = clks.get(name)
            if subject is None or not deps:
                continue
            m = re.search(r"_(ON|OFF|BYPASS(?:_DIGITAL)?(?:_RTC_ONLY|_PWR)?|ON_RTC_ONLY)$", state or "")
            if m is None:
                self.use_gap("clock", subject, "enabled", "the init code gives it more than one state, or one the reader does not know", deps)
                continue
            self.use("clock", subject, "enabled", m[1] != "OFF", cites, deps)
            self.L.na(self.use_address("clock", subject, "source"), {"aspect": "clock", "subject": subject, "setting": "source", "basis": "read",
                      "how": "init-code"}, "an oscillator is a root of the clock tree: no clock feeds it", [subject], self.img)
            if m[1] != "OFF":
                self.use("clock", subject, "mode", "bypass" if m[1].startswith("BYPASS") else "crystal", cites, deps)
                of: set[str] = set()
                if value := self.oscillator(name, of):
                    self.use("clock", subject, "frequency", st.quantity(f"{value} Hz"), cites, of or deps)
        source, _, deps = self.clock_said("RTCClockSelection")
        m = re.match(r"^RCC_RTCCLKSOURCE_(HSE|LSE|LSI)", source or "")
        if m and m[1] in clks and "RTC" in self.periph_names():
            self.use("periph", self.periph_names()["RTC"], "clock", clks[m[1]], cites, deps)
        self.supply_line()
        for var, h in sorted(self.handles.items()):
            stem = HANDLE_TYPE.match(h["type"]).group(1)
            periph = h["instance"][1] if h.get("instance") else None
            if stem not in ("SPI", "I2C", "FMPI2C") or periph is None:
                continue
            if stem == "SPI" and any(r[0] != "SPI_MODE_MASTER" for r in h["init"].get("Mode", [("", )])):
                continue                    # a slave's clock comes in on its pin
            deps = set(h["instance"][2])
            rate, why = self.spi_rate(h, periph, deps) if stem == "SPI" else self.i2c_rate(h, periph, deps)
            subject = self.periph_names()[periph]
            if rate:
                self.use("periph", subject, "speed", st.quantity(clockmath.hertz(rate)), [{"src": self.out_elf, "key": var}, *cites], deps)
            else:
                self.use_gap("periph", subject, "speed", why, deps)

    def supply_line(self) -> None:
        rows = [(strip_parens(args[-1]), fn, deps) for name in SUPPLY_CALLS for fn, args, deps, _ in self.calls.get(name, [])
                if args and strip_parens(args[-1]).startswith("PWR_")]
        subject, said = self.periph_names().get("PWR"), {r[0] for r in rows}
        if not rows or subject is None:
            return
        deps = set().union(*(r[2] for r in rows))
        modes = {"ldo" if x in ("PWR_LDO_SUPPLY", "PWR_SMPS_BYPASS") else "dc-dc" if "SMPS" in x else None for x in said}
        if len(modes) == 1 and None not in modes:
            self.use("periph", subject, "mode", modes.pop(), [{"src": self.out_elf, "key": st.unesc(fn.split(":", 2)[2])} for _, fn, _ in rows], deps)
        else:
            self.use_gap("periph", subject, "mode", "the init code sets the supply to " + ", ".join(sorted(said)), deps)

    def pclk(self, periph: str, deps: set[str]) -> Any:
        """The APB clock of a peripheral, from the structures given to the HAL's clock calls."""
        if any(self.calls.get(name) for name in CLOCK_OVERRIDES):
            return None
        gate = next((f["v"]["field"] for f in self.L.facts.values() if f["kind"] == "gate" and f["status"] == "held"
                     and f["v"]["periph"] == self.periph_names()[periph]), "")

        def said(member: str) -> tuple[str | None, Any]:
            text, value, used = self.clock_said(member)
            deps.update(used)
            return text, value
        f = clockmath.hal_sysclk(self.family(), said, lambda name: self.oscillator(name, deps))
        ahb = clockmath.divider(*said("AHBCLKDivider"))
        bus = "APB2CLKDivider" if ":APB2ENR" in gate else "APB1CLKDivider" if re.search(r":APB1?ENR\d?:|:APB1L?ENR", gate) else None
        apb = clockmath.divider(*said(bus)) if bus else None
        return f / ahb / apb if f and ahb and apb else None

    def family(self) -> str:
        return self.chip_name.upper()

    def spi_rate(self, h: Mapping[str, Any], periph: str, deps: set[str]) -> tuple[Any, str]:
        rows = h["init"].get("BaudRatePrescaler", [])
        deps |= set().union(*(r[2] for r in rows)) if rows else set()
        by = {m[1] if (m := re.match(r"^SPI_BAUDRATEPRESCALER_(\d+)$", strip_parens(r[0]))) else None for r in rows}
        if len(by) != 1 or None in by:
            return None, "the init code gives its prescaler no single value the reader knows"
        clock = self.pclk(periph, deps) if self.family().startswith(clockmath.SPI_ON_APB) else None
        return (clock / int(by.pop()), "") if clock else (None, NO_RATE)

    def i2c_rate(self, h: Mapping[str, Any], periph: str, deps: set[str]) -> tuple[Any, str]:
        for member in ("ClockSpeed", "Timing"):
            rows = h["init"].get(member, [])
            if not rows:
                continue
            deps |= set().union(*(r[2] for r in rows))
            values = {r[1] for r in rows}
            if len(values) != 1 or None in values:
                return None, f"the init code gives {member} no single value the reader knows"
            if member == "ClockSpeed":
                return values.pop(), ""
            selected, _, used = self.clock_said(f"{periph.capitalize()}ClockSelection")
            deps |= used
            m = re.match(rf"^RCC_{periph}CLKSOURCE_(HSI|D?\d?PCLK1?)$", selected or "")
            if selected is None and not self.family().startswith(clockmath.I2C_ON_APB):
                return None, NO_RATE
            kernel = self.oscillator("HSI", deps) if m and m[1] == "HSI" else self.pclk(periph, deps) if m or selected is None else None
            loud = not any("I2C_ANALOGFILTER_DISABLE" in " ".join(a) for _, a, _, _ in self.calls.get("HAL_I2CEx_ConfigAnalogFilter", []))
            return (clockmath.i2c_rate(values.pop(), kernel, loud), "") if kernel else (None, NO_RATE)
        return None, "the init code states neither its clock speed nor its timing register"

    def gated_enables(self) -> dict[str, tuple[set[str], list[dict], str]]:
        gates = {x["v"]["field"]: x for x in self.L.facts.values() if x["kind"] == "gate" and x["status"] == "held"}
        out: dict[str, tuple[set[str], list[dict], str]] = {}
        for x in sorted(self.L.facts.values(), key=lambda x: x["a"]):
            v = x["v"]
            if x["kind"] != "regop" or x["scope"]["image"] != self.img or v.get("field") not in gates:
                continue
            setting = v["op"] == "set" or (v["op"] == "modify" and isinstance(v.get("value"), int) and v["value"] != 0)
            unit = (self.L.get(v["in"]) or {"v": {}})["v"].get("unit")
            path = st.unesc(unit.split(":", 2)[2]) if unit else None
            if not setting or not path or not self.project(path) or any(u.broken for u in self.units if u.path == path):
                continue
            gate = gates[v["field"]]
            name = gate["v"]["periph"].split(":")[-1]
            if name in self.periph_names() and name not in out:
                out[name] = (set(x.get("deps") or []), list(x["cites"]), gate["a"])
        return out

    def ioc_periphs(self) -> dict[str, dict[str, str]]:
        self.ioc_periph_names: dict[str, str] = {}
        out: dict[str, dict[str, str]] = {}
        for key, (value, _) in self.ioc.items():
            m = re.match(r"^([A-Z][A-Z0-9_]*\d*)\.IPParameters$", key)
            if not m:
                continue
            ip = m.group(1)
            for param in [p.strip() for p in value.split(",") if p.strip()]:
                if f"{ip}.{param}" in self.ioc:
                    out.setdefault(ip, {})[param] = f"{ip}.{param}"
        return out

    def ioc_value(self, value: Any) -> Any:
        if isinstance(value, str) and re.match(r"^[A-Za-z_]\w*$", value):
            for u in self.units:
                if value in u.macros:
                    got = self.evaluate(value, u)
                    if got is not None:
                        return got
        return value

    def periph_stated(self, periph: str, setting: str, value: Any) -> list[dict] | None:
        if not setting.startswith("parameter."):
            return None
        name = self.ioc_periph_names.get(periph) or periph
        key = f"{name}.{setting[len('parameter.'):]}"
        if key not in self.ioc:
            return None
        stated = self.ioc_value(scalar(self.ioc[key][0]))
        if not isinstance(stated, int) or isinstance(stated, bool):
            return None
        return [{"by": f"sym:{self.slug}:{st.esc(key)}", "value": stated}]

    def irq_lines(self) -> None:
        handlers = self.vector_handlers()
        subjects = set(self.nvic)
        for irq, (handler, cite) in handlers.items():
            if handler != DEFAULT_HANDLER:
                subjects.add(irq)
        for irq in sorted(subjects):
            lines = self.nvic.get(irq, {})
            for setting in ("enabled", "priority"):
                if setting in lines:
                    value, deps, cites = lines[setting]
                    stated = self.irq_stated(irq, setting, value)
                    self.use("irq", irq, setting, value, cites, deps, stated=stated)
                else:
                    self.use_gap("irq", irq, setting, "no NVIC call for this interrupt line was found in the project's init code; a library "
                                 "may set it at run time", sorted(self.gpio_deps | {self.out_elf}))
            if irq in handlers:
                handler, cite = handlers[irq]
                self.use("irq", irq, "handler", handler, [cite], [self.out_elf], how="build-output")

    def irq_stated(self, irq: str, setting: str, value: Any) -> list[dict] | None:
        name = (self.L.get(irq) or {"v": {}})["v"].get("name")
        for key in sorted(self.ioc):
            m = re.match(r"^NVIC\.(\w+)_IRQn$", key)
            if not m:
                continue
            number = self.enums.get(f"{m.group(1)}_IRQn")
            if self.irq_by_number(number) != irq:
                continue
            fields = self.ioc[key][0].split(":")
            if setting == "enabled" and fields and fields[0] in ("true", "false"):
                return [{"by": f"sym:{self.slug}:{st.esc(key)}", "value": fields[0] == "true"}]
            if setting == "priority" and len(fields) > 1 and fields[1].isdigit():
                return [{"by": f"sym:{self.slug}:{st.esc(key)}", "value": int(fields[1])}]
        return None

    def vector_handlers(self) -> dict[str, tuple[str, dict]]:
        sec = next((s for s in self.elf.sections if s.get("name") == ".isr_vector"), None)
        if sec is None:
            return {}
        names: dict[int, list[str]] = {}
        default = None
        for s in self.elf.symbols():
            if s["name"] == DEFAULT_HANDLER and s["shndx"] != SHN_UNDEF:
                default = s["value"] & ~1
            if s["type"] == STT_FUNC and s["shndx"] != SHN_UNDEF:
                names.setdefault(s["value"] & ~1, []).append(s["name"])
        out = {}
        count = sec["size"] // 4
        for n in range(IRQ_BASE, count):
            word = int.from_bytes(self.elf.data[sec["off"] + 4 * n:sec["off"] + 4 * n + 4], "little" if self.elf.end == "<" else "big")
            irq = self.irq_by_number(n - IRQ_BASE)
            if irq is None or word == 0:
                continue
            addr = word & ~1
            if addr == default:
                handler = DEFAULT_HANDLER
            else:
                strong = sorted(names.get(addr, []))
                handler = strong[0] if len(strong) == 1 else (strong[0] if strong else f"0x{addr:x}")
            out[irq] = (handler, {"src": self.out_elf, "key": f".isr_vector[{n}]"})
        return out


def clean_comment(body: str) -> str:
    t = body.strip()
    if t.startswith("//"):
        t = t[2:]
    elif t.startswith("/*"):
        t = t[2:-2] if t.endswith("*/") else t[2:]
    lines = []
    for line in t.split("\n"):
        line = line.strip().lstrip("*").strip()
        line = re.sub(r"^[!<]+\s*", "", line)
        if line and not re.fullmatch(r"[-=*/#\s]+", line):
            lines.append(line)
    return " ".join(" ".join(lines).split())


def clean(deps: Iterable[str]) -> list[str]:
    return sorted({d for d in deps if d and d != SOURCE_MACRO})


def json_key(value: Any) -> str:
    return repr(value)


def read(ctx: Any, image: Mapping[str, Any]) -> dict:
    return Image(ctx, image).run()


def section_attribute(text: str, name: str) -> str | None:
    for m in re.finditer(rf"\b{re.escape(name)}\b[^;{{}}]*?__attribute__\s*\(\(\s*(?:__)?section(?:__)?\s*\(\s*\"([^\"]+)\"", text):
        return m.group(1)
    return None


def modify_parts(rhs: str) -> tuple[str, str] | None:
    t = strip_parens(rhs)
    parts = [p for p in split_level(t, "|")]
    if len(parts) != 2:
        return None
    keep, setting = strip_parens(parts[0]), parts[1]
    ands = split_level(keep, "&")
    if len(ands) != 2:
        return None
    cleared = strip_parens(ands[1])
    if not cleared.startswith("~") or "->" not in ands[0]:
        return None
    return cleared[1:].strip(), setting.strip()


def split_level(text: str, sep: str) -> list[str]:
    out, depth, cur, i = [], 0, [], 0
    while i < len(text):
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == sep and depth == 0 and text[i + 1:i + 2] != sep and (i == 0 or text[i - 1] != sep):
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def bit_span(mask: int | None) -> tuple[int, int] | None:
    if not mask or mask < 0:
        return None
    lsb = (mask & -mask).bit_length() - 1
    width = (mask >> lsb).bit_length()
    return (lsb, width) if (mask >> lsb) == (1 << width) - 1 else None
