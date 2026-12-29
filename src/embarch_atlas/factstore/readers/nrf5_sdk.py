from __future__ import annotations

import ast
import bisect
import glob
import hashlib
import json
import os
import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .. import store as st
from .cmsis import LinkMap

NAME = "nrf5"
VERSION = "0.1.0"
PLANES = ("binding", "code")

FW = "fw"
BUILD_ROOT = "build."
MAKEFILE = "Makefile"
TEMPLATE = "components/toolchain/gcc/Makefile.common"
POSIX = "components/toolchain/gcc/Makefile.posix"
SDK_LINK = "nRF5_SDK"
SDK_CONFIG = "sdk_config.h"
DEFAULT_TARGET = "nrf52840_xxaa"
DEFAULT_OUTPUT = "_build"
PREFIX = "arm-none-eabi"
TOOLCHAIN_GLOBS = ("/opt/gcc-arm-none-eabi-*/bin/", "/usr/local/gcc-arm-none-eabi-*/bin/", "/usr/bin/")
C_UNIT = (".c",)
CXX_UNIT = (".cpp", ".cc", ".cxx")
ASM_UNIT = (".S", ".s")
WORKERS = 8
GONE = "gone"
MASK32 = 0xFFFFFFFF

MAKE_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(\+=|:=|\?=|=)\s*(.*)$")
MAKE_TARGET_ASSIGN = re.compile(r"^([^:=#]+):\s*([A-Za-z_][A-Za-z0-9_]*)\s*(\+=|:=|\?=|=)\s*(.*)$")
MAKE_REF = re.compile(r"\$\(([A-Za-z_][A-Za-z0-9_]*)\)")
MAKE_FINDSTRING = re.compile(r"^(ifneq|ifeq)\s*\(\s*,\s*\$\(findstring\s+([^,]+),\s*([^)]*\)?)\)\s*\)\s*$")
LINEMARK = re.compile(r'^# (\d+) "((?:[^"\\]|\\.)*)"((?: \d)*)\s*$')
DEFINE = re.compile(r"^#define ([A-Za-z_]\w*)(\([^)]*\))?(?:\s+(.*))?$")
UNDEF = re.compile(r"^#undef ([A-Za-z_]\w*)")
REG_WRITE = re.compile(r"\(\s*\(\s*(NRF_\w+_Type)\s*\*\s*\)\s*(0x[0-9A-Fa-f]+)[uUlL]*\s*\)\s*->\s*"
                       r"([A-Za-z_]\w*(?:\s*\[[^\]]+\])?(?:\s*\.\s*[A-Za-z_]\w*(?:\s*\[[^\]]+\])?)*)\s*(\|=|&=|\^=|=)(?!=)")
FIELD_ASSIGN = re.compile(r"(?<![\w.>])([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*=(?!=)")
CALL = re.compile(r"(?<![\w.>:])([A-Za-z_][\w:]*)\s*\(")
INT_LITERAL = re.compile(r"\b(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\b")
CAST = re.compile(r"\(\s*(?:(?:const|volatile|unsigned|signed|long|int|short|char|bool|uint(?:8|16|32|64)_t|int(?:8|16|32|64)_t|"
                  r"size_t|nrf_gpio_pin_\w+_t|nrfx?_\w+_t)\s*)+\)")
KEYWORDS = {"if", "while", "for", "switch", "return", "sizeof", "do", "else", "case", "catch", "defined", "__attribute__",
            "__asm", "__asm__", "asm", "__typeof__", "typeof", "alignof", "_Alignof", "__builtin_offsetof", "static_assert",
            "_Static_assert", "decltype", "new", "delete", "throw"}
SCOPE_OPENERS = re.compile(r"(?:\bextern\s+\"C\"|\bnamespace(?:\s+\w+)?)\s*$")
FUNC_HEAD = re.compile(r"([A-Za-z_~][\w:~]*)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*(?:const\s*)?(?:noexcept\s*)?(?:__attribute__\s*\(\(.*\)\)\s*)?$", re.S)

GPIO_TYPE = "NRF_GPIO_Type"
POWER_TYPE = "NRF_POWER_Type"
PIN_CNF = re.compile(r"^PIN_CNF\[(\d+)\]$")
PSEL_MEMBER = re.compile(r"^(?:PSEL\.(\w+)|PSEL(\w+)|PSEL\[(\d+)\])$")
DIR = {0: "in", 1: "out"}
PULL = {0: "none", 1: "down", 3: "up"}
DRIVE = {0: "S0S1", 1: "H0S1", 2: "S0H1", 3: "H0H1", 4: "D0S1", 5: "D0H1", 6: "S0D1", 7: "H0D1"}
DRIVE_KIND = {"S0D1": "open-drain", "H0D1": "open-drain", "D0S1": "open-source", "D0H1": "open-source"}
SENSE = {0: "disabled", 2: "high", 3: "low"}
POLARITY = {1: "rising", 2: "falling", 3: "both"}
PIN_CNF_RESET = 0x2
AIN_PINS = (2, 3, 4, 5, 28, 29, 30, 31)

HAL_CFG = {
    "nrf_gpio_cfg": ("pin", "dir", "input", "pull", "drive", "sense"),
    "nrf_gpio_cfg_output": ("pin",),
    "nrf_gpio_cfg_input": ("pin", "pull"),
    "nrf_gpio_cfg_default": ("pin",),
    "nrf_gpio_cfg_watcher": ("pin",),
    "nrf_gpio_cfg_sense_input": ("pin", "pull", "sense"),
    "nrf_gpio_input_disconnect": ("pin",),
}
HAL_LEVEL = {"nrf_gpio_pin_set": "high", "nrf_gpio_pin_clear": "low", "nrf_gpio_pin_write": None}
NRFX_PINS = {
    "nrfx_spis_init": {"config": 1, "pins": {"sck_pin": ("SPIS", "SCK", "in"), "mosi_pin": ("SPIS", "MOSI", "in"),
                                             "miso_pin": ("SPIS", "MISO", "in"), "csn_pin": ("SPIS", "CSN", "in")},
                       "pull": {"csn_pin": "csn_pullup"}},
    "nrf_drv_spis_init": {"config": 1, "pins": {"sck_pin": ("SPIS", "SCK", "in"), "mosi_pin": ("SPIS", "MOSI", "in"),
                                                "miso_pin": ("SPIS", "MISO", "in"), "csn_pin": ("SPIS", "CSN", "in")},
                          "pull": {"csn_pin": "csn_pullup"}},
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def norm(text: str) -> str:
    return " ".join(text.split())


@dataclass
class Make:
    vars: dict[str, str]
    target_vars: dict[str, dict[str, str]]
    lines: dict[str, int]

    def get(self, name: str, target: str | None = None) -> str:
        base = self.vars.get(name, "")
        extra = self.target_vars.get(target or "", {}).get(name, "")
        return expand(" ".join(x for x in (base, extra) if x), self.vars)


def expand(text: str, env: Mapping[str, str], depth: int = 0) -> str:
    if depth > 8:
        return text
    out = MAKE_REF.sub(lambda m: env.get(m.group(1), ""), text)
    return expand(out, env, depth + 1) if MAKE_REF.search(out) else out


def logical_lines(text: str) -> list[tuple[int, str]]:
    out, buf, start = [], "", 0
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if not buf:
            start = n
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        out.append((start, buf + line))
        buf = ""
    if buf:
        out.append((start, buf))
    return out


def strip_comment(line: str) -> str:
    return line.split("#", 1)[0] if "#" in line else line


def parse_makefile(text: str, preset: Mapping[str, str]) -> Make:
    env = dict(preset)
    fixed = set(preset)
    target_vars: dict[str, dict[str, str]] = {}
    lines: dict[str, int] = {}
    stack: list[bool] = []
    for n, raw in logical_lines(text):
        line = strip_comment(raw).strip()
        if not line:
            continue
        m = MAKE_FINDSTRING.match(line)
        if m:
            found = m.group(2).strip() in expand(m.group(3).rstrip(")"), env)
            stack.append(found if m.group(1) == "ifneq" else not found)
            continue
        if line.startswith(("ifeq", "ifneq", "ifdef", "ifndef")):
            stack.append(False)
            continue
        if line == "else":
            if stack:
                stack[-1] = not stack[-1]
            continue
        if line == "endif":
            if stack:
                stack.pop()
            continue
        if stack and not all(stack):
            continue
        m = MAKE_ASSIGN.match(line)
        if m and not line.startswith("$(") and ":" not in m.group(1):
            name, op, value = m.group(1), m.group(2), " ".join(m.group(3).split())
            if name in fixed:
                continue
            if op == "+=":
                env[name] = " ".join(x for x in (env.get(name, ""), value) if x)
            elif op == "?=":
                env.setdefault(name, value)
            elif op == ":=":
                env[name] = expand(value, env)
            else:
                env[name] = value
            lines.setdefault(name, n)
            continue
        m = MAKE_TARGET_ASSIGN.match(line)
        if m:
            target = expand(m.group(1).strip(), env)
            name, op, value = m.group(2), m.group(3), " ".join(m.group(4).split())
            row = target_vars.setdefault(target, {})
            row[name] = " ".join(x for x in (row.get(name, ""), value) if x) if op == "+=" else value
    return Make(env, target_vars, lines)


def toolchain_bin(roots: Mapping[str, Path], hint: str | None = None) -> Path | None:
    for candidate in [roots.get("toolchain"), hint]:
        if candidate:
            p = Path(candidate)
            p = p / "bin" if (p / "bin" / f"{PREFIX}-gcc").is_file() else p
            if (p / f"{PREFIX}-gcc").is_file():
                return p
    for pattern in TOOLCHAIN_GLOBS:
        for d in sorted(glob.glob(pattern), reverse=True):
            if (Path(d) / f"{PREFIX}-gcc").is_file():
                return Path(d)
    return None


def tool_text(bin_dir: Path) -> str:
    rows = []
    for exe in (f"{PREFIX}-gcc", f"{PREFIX}-c++"):
        try:
            done = subprocess.run([str(bin_dir / exe), "--version"], capture_output=True, check=True)
            rows.append(done.stdout.decode(st.UTF8, "replace").splitlines()[0].strip())
        except (OSError, subprocess.CalledProcessError, IndexError):
            rows.append(f"{exe}: not runnable")
    return "; ".join(rows)


@dataclass
class Image:
    name: str
    root: Path
    dir: str
    target: str
    outputs: str
    bin: Path | None
    make: Make
    preset: dict[str, str]
    build: Path | None = None

    @property
    def out_dir(self) -> Path:
        return self.build if self.build is not None else self.path / self.outputs

    @property
    def path(self) -> Path:
        return self.root / self.dir

    def at(self, name: str) -> str:
        """The path under the firmware root of a file named from the image's folder, which may be the root itself."""
        return os.path.normpath(f"{self.dir}/{name}")

    def rel(self, f: str) -> str | None:
        p = os.path.normpath(f if os.path.isabs(f) else os.path.join(str(self.path), f))
        root = os.path.normpath(str(self.root))
        if p == root or not p.startswith(root + os.sep):
            return None
        real, real_root = os.path.realpath(p), os.path.realpath(root)
        if real.startswith(real_root + os.sep) and os.path.exists(real):
            p, root = real, real_root
        return p[len(root) + 1:].replace(os.sep, "/")

    def sdk(self) -> str:
        sdk_root = self.make.get("SDK_ROOT") or SDK_LINK
        return self.rel(sdk_root) or self.at(SDK_LINK)


def load_image(root: Path, name: str, spec: Mapping[str, Any], roots: Mapping[str, Path]) -> Image:
    folder = str(spec.get("dir") or name)
    preset = {k: str(v) for k, v in (spec.get("make") or {}).items()}
    preset["CURDIR"] = str(Path(root) / folder)
    text = (Path(root) / folder / MAKEFILE).read_bytes().decode(st.UTF8, "replace")
    make = parse_makefile(text, preset)
    target = str(spec.get("target_name") or (make.get("TARGETS").split() or [DEFAULT_TARGET])[0])
    outputs = str(spec.get("output_dir") or preset.get("OUTPUT_DIRECTORY") or make.get("OUTPUT_DIRECTORY") or DEFAULT_OUTPUT)
    hint = preset.get("GNU_INSTALL_ROOT")
    build = roots.get(f"{BUILD_ROOT}{name}")
    return Image(name, Path(root), folder, target, outputs, toolchain_bin(roots, hint), make, preset, Path(build) if build else None)


def units_of(img: Image) -> list[str]:
    return [x for x in (img.make.get("SRC_FILES") + " " + img.make.get("SRC_FILES_" + img.target)).split() if x]


def flags_of(img: Image, unit: str) -> list[str]:
    inc = [f"-I{d}" for d in (img.make.get("INC_FOLDERS") + " " + img.make.get("INC_FOLDERS_" + img.target)).split() if d]
    cflags = shlex.split(img.make.get("CFLAGS", img.target))
    if unit.endswith(CXX_UNIT):
        return cflags + shlex.split(img.make.get("CXXFLAGS", img.target)) + inc
    if unit.endswith(ASM_UNIT):
        return ["-x", "assembler-with-cpp"] + shlex.split(img.make.get("ASMFLAGS", img.target)) + inc
    return ["-std=c99"] + cflags + inc


def compiler_of(img: Image, unit: str) -> str:
    exe = f"{PREFIX}-c++" if unit.endswith(CXX_UNIT) else f"{PREFIX}-gcc"
    return str(img.bin / exe) if img.bin else exe


def preprocess(img: Image, unit: str) -> str | None:
    if unit.endswith(ASM_UNIT) or img.bin is None:
        return None
    cmd = [compiler_of(img, unit), "-E", "-dD"] + flags_of(img, unit) + [unit]
    try:
        done = subprocess.run(cmd, cwd=str(img.path), capture_output=True)
    except OSError:
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode(st.UTF8, "replace")


@dataclass
class Macro:
    name: str
    params: str | None
    body: str
    file: str
    line: int


@dataclass
class Unit:
    path: str
    text: str
    origins: list[tuple[str, int]]
    macros: dict[str, Macro]
    defs: list[Macro]


def parse_pp(img: Image, unit: str, pp: str) -> Unit:
    chunks: list[str] = []
    origins: list[tuple[str, int]] = []
    macros: dict[str, Macro] = {}
    defs: list[Macro] = []
    cur_file, cur_line = "", 1
    rel_cache: dict[str, str] = {}

    def rel(f: str) -> str:
        if f not in rel_cache:
            if f.startswith("<"):
                rel_cache[f] = f
            else:
                rel_cache[f] = img.rel(f) or ("<toolchain>" if img.bin and f.startswith(str(img.bin.parent)) else f"<outside>")
        return rel_cache[f]

    for line in pp.split("\n"):
        m = LINEMARK.match(line) if line.startswith("# ") else None
        if m:
            cur_file, cur_line = rel(m.group(2)), int(m.group(1))
            continue
        if line.startswith("#define "):
            d = DEFINE.match(line)
            if d:
                mac = Macro(d.group(1), d.group(2), (d.group(3) or "").strip(), cur_file, cur_line)
                macros[mac.name] = mac
                defs.append(mac)
            cur_line += 1
            continue
        if line.startswith("#undef "):
            u = UNDEF.match(line)
            if u:
                macros.pop(u.group(1), None)
            cur_line += 1
            continue
        if line.startswith("#"):
            cur_line += 1
            continue
        chunks.append(line)
        origins.append((cur_file, cur_line))
        cur_line += 1
    return Unit(unit, "\n".join(chunks), origins, macros, defs)


def blank_literals(text: str) -> str:
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            out.append(c + "".join("\n" if ch == "\n" else " " for ch in text[i + 1:j]) + (c if j < n else ""))
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


@dataclass
class Function:
    name: str
    unit: str
    start: int
    end: int
    head: str
    origin: tuple[str, int]


def line_starts(text: str) -> list[int]:
    starts = [0]
    for i, c in enumerate(text):
        if c == "\n":
            starts.append(i + 1)
    return starts


def functions_of(u: Unit, clean: str) -> list[Function]:
    out: list[Function] = []
    depth = 0
    scopes: list[str] = []
    last = 0
    i, n = 0, len(clean)
    starts = line_starts(clean)
    while i < n:
        c = clean[i]
        if c == "{":
            head = clean[last:i]
            if depth == 0 and SCOPE_OPENERS.search(head.strip()):
                scopes.append("open")
                last = i + 1
                i += 1
                continue
            if depth == 0:
                m = FUNC_HEAD.search(" ".join(head.split()))
                name = m.group(1) if m else None
                if name and name.split("::")[-1] not in KEYWORDS and "=" not in head.split("(")[0]:
                    end = match_brace(clean, i)
                    k = bisect.bisect_right(starts, i) - 1
                    out.append(Function(name, u.path, i, end, " ".join(head.split()), u.origins[k] if k < len(u.origins) else ("", 0)))
                    i = end + 1
                    last = i
                    continue
            depth += 1
        elif c == "}":
            if depth == 0 and scopes:
                scopes.pop()
            else:
                depth = max(0, depth - 1)
            last = i + 1
        elif c == ";" and depth == 0:
            last = i + 1
        i += 1
    return out


def match_brace(text: str, i: int) -> int:
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(text) - 1


def balanced(text: str, i: int) -> int:
    depth = 0
    for j in range(i, len(text)):
        if text[j] in "([{":
            depth += 1
        elif text[j] in ")]}":
            depth -= 1
            if depth == 0:
                return j
    return len(text) - 1


def statement_end(text: str, i: int, stop: int) -> int:
    depth = 0
    for j in range(i, stop):
        c = text[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return j
            depth -= 1
        elif c in ";," and depth == 0:
            return j
    return stop


def split_args(text: str) -> list[str]:
    out, depth, cur = [], 0, []
    for c in text:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            out.append(norm("".join(cur)))
            cur = []
            continue
        cur.append(c)
    tail = norm("".join(cur))
    if tail or out:
        out.append(tail)
    return out


class NotConstant(Exception):
    pass


BINARY = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
          ast.FloorDiv: lambda a, b: int(a / b), ast.Mod: lambda a, b: a - int(a / b) * b, ast.BitAnd: lambda a, b: a & b,
          ast.BitOr: lambda a, b: a | b, ast.BitXor: lambda a, b: a ^ b}
COMPARE = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
           ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b}
SHIFT_LIMIT = 64


def literal(text: str) -> int:
    if re.fullmatch(r"0\d+", text):
        try:
            return int(text, 8)
        except ValueError as e:
            raise NotConstant(text) from e
    return int(text, 0)


def evaluate(node: ast.AST) -> int:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp):
        x = evaluate(node.operand)
        if isinstance(node.op, ast.Invert):
            return ~x & MASK32
        if isinstance(node.op, ast.USub):
            return -x
        if isinstance(node.op, ast.UAdd):
            return x
        if isinstance(node.op, ast.Not):
            return int(not x)
    if isinstance(node, ast.BinOp):
        a, b = evaluate(node.left), evaluate(node.right)
        if isinstance(node.op, (ast.LShift, ast.RShift)):
            if not 0 <= b <= SHIFT_LIMIT:
                raise NotConstant("shift")
            return (a << b) & ((1 << SHIFT_LIMIT) - 1) if isinstance(node.op, ast.LShift) else a >> b
        if type(node.op) in BINARY:
            if isinstance(node.op, (ast.FloorDiv, ast.Mod)) and b == 0:
                raise NotConstant("division")
            return BINARY[type(node.op)](a, b)
    if isinstance(node, ast.BoolOp):
        values = [evaluate(v) for v in node.values]
        return int(all(values)) if isinstance(node.op, ast.And) else int(any(values))
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE:
        return int(COMPARE[type(node.ops[0])](evaluate(node.left), evaluate(node.comparators[0])))
    raise NotConstant(ast.dump(node)[:40])


def c_value(expr: str, names: Mapping[str, int] | None = None) -> int:
    text = norm(expr)
    if not text:
        raise NotConstant(expr)
    for _ in range(4):
        text2 = CAST.sub(" ", text)
        if text2 == text:
            break
        text = text2
    if names:
        text = re.sub(r"\b[A-Za-z_]\w*\b", lambda m: str(names[m.group(0)]) if m.group(0) in names else m.group(0), text)
    text = INT_LITERAL.sub(lambda m: str(literal(m.group(1))), text)
    if re.search(r"[A-Za-z_]", text):
        raise NotConstant(expr)
    if "?" in text or ":" in text:
        raise NotConstant(expr)
    text = text.replace("&&", " and ").replace("||", " or ").replace("/", "//")
    text = re.sub(r"!(?!=)", " not ", text)
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except SyntaxError as e:
        raise NotConstant(expr) from e
    value = evaluate(tree.body)
    return value & MASK32 if value < 0 else value


def try_value(expr: str, names: Mapping[str, int] | None = None) -> int | None:
    try:
        return c_value(expr, names)
    except NotConstant:
        return None


def member_reg(member: str) -> str:
    text = re.sub(r"\s+", "", member)
    return re.sub(r"\[(\w+)\]", r"\1", text).replace(".", "_")


@dataclass
class Write:
    unit: str
    function: str
    origin: tuple[str, int]
    type: str
    base: int
    member: str
    op: str
    value: int | None
    expr: str
    seq: int
    pos: int


@dataclass
class Call:
    unit: str
    function: str
    origin: tuple[str, int]
    callee: str
    args: list[str]
    seq: int
    pos: int


@dataclass
class Assign:
    unit: str
    function: str
    origin: tuple[str, int]
    target: str
    field: str
    expr: str
    value: int | None
    seq: int
    pos: int


@dataclass
class Body:
    function: Function
    writes: list[Write] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    assigns: list[Assign] = field(default_factory=list)
    inits: dict[str, dict[str, str]] = field(default_factory=dict)


def origin_at(u: Unit, starts: list[int], pos: int) -> tuple[str, int]:
    k = bisect.bisect_right(starts, pos) - 1
    return u.origins[k] if 0 <= k < len(u.origins) else ("", 0)


DECL_INIT = re.compile(r"\b([A-Za-z_]\w*_t|struct\s+\w+)\s+([A-Za-z_]\w*)\s*=\s*\{")
DESIGNATED = re.compile(r"\.\s*([A-Za-z_]\w*)\s*=")


def designated(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    body = text.strip()
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    for part in split_args(body):
        m = DESIGNATED.match(part)
        if m:
            out[m.group(1)] = norm(part[m.end():])
    return out


def scan_body(u: Unit, clean: str, starts: list[int], fn: Function) -> Body:
    body = Body(fn)
    text = clean[fn.start + 1:fn.end]
    base = fn.start + 1
    events: list[tuple[int, str, Any]] = []
    for m in REG_WRITE.finditer(text):
        end = statement_end(text, m.end(), len(text))
        rhs = text[m.end():end]
        events.append((m.start(), "w", (m, rhs)))
    for m in FIELD_ASSIGN.finditer(text):
        end = statement_end(text, m.end(), len(text))
        events.append((m.start(), "a", (m, text[m.end():end])))
    for m in DECL_INIT.finditer(text):
        close = balanced(text, m.end() - 1)
        body.inits[m.group(2)] = designated(text[m.end() - 1:close + 1])
    for m in CALL.finditer(text):
        name = m.group(1)
        if name.split("::")[-1] in KEYWORDS or name.startswith("__builtin"):
            continue
        close = balanced(text, m.end() - 1)
        events.append((m.start(), "c", (m, text[m.end():close])))
    events.sort(key=lambda e: e[0])
    seq = 0
    for pos, kind, (m, rest) in events:
        origin = origin_at(u, starts, base + pos)
        if kind == "w":
            member = re.sub(r"\s+", "", m.group(3))
            index = re.search(r"\[([^\]]+)\]", member)
            if index and not re.fullmatch(r"\d+", index.group(1)):
                v = try_value(index.group(1))
                member = member.replace(f"[{index.group(1)}]", f"[{v}]") if v is not None else member
            body.writes.append(Write(u.path, fn.name, origin, m.group(1), int(m.group(2), 16), member, m.group(4), try_value(rest),
                                     norm(rest), seq, base + pos))
        elif kind == "a":
            body.assigns.append(Assign(u.path, fn.name, origin, m.group(1), m.group(2), norm(rest), try_value(rest), seq, base + pos))
        else:
            body.calls.append(Call(u.path, fn.name, origin, m.group(1), split_args(rest), seq, base + pos))
        seq += 1
    return body


def read_dep_file(path: Path) -> list[str]:
    try:
        text = path.read_bytes().decode(st.UTF8, "replace")
    except OSError:
        return []
    first = text.split("\n\n", 1)[0].replace("\\\n", " ")
    _, _, rest = first.partition(":")
    return [x.replace("\\ ", " ") for x in re.split(r"(?<!\\)\s+", rest.strip()) if x]


ENUM = re.compile(r"\benum\b\s*\w*\s*(?::\s*\w+\s*)?\{([^{}]*)\}")
PTR_WRITE = re.compile(r"(?<![\w.>])([A-Za-z_]\w*)\s*->\s*([A-Za-z_]\w*(?:\s*\[[^\]]+\])?(?:\s*\.\s*[A-Za-z_]\w*(?:\s*\[[^\]]+\])?)*)"
                       r"\s*(\|=|&=|\^=|=)(?!=)")
PARAM_TYPE = re.compile(r"NRF_(\w+)_Type\b")
LABEL_STEM = re.compile(r"\b([A-Za-z]\w*?)_(?:Port|Pin|PIN_NUMBER|PIN|pin|port|PORT)\b")
IDENT = re.compile(r"\b[A-Za-z_]\w*\b")
SDK_ENTRY = ("SystemInit", "main")
DRIVER_UNIT = re.compile(r"/nrfx/drivers/src/nrfx_([a-z]+)\.c#")
DRIVER_PIN = re.compile(r"->\s*([a-z]+)_pin\b")


def enums_of(text: str, known: Mapping[str, int] | None = None) -> dict[str, int]:
    out: dict[str, int] = dict(known or {})
    for m in ENUM.finditer(text):
        n: int | None = -1
        for part in split_args(m.group(1)):
            name, eq, val = part.partition("=")
            name = name.strip()
            if not re.fullmatch(r"[A-Za-z_]\w*", name):
                continue
            if eq:
                n = try_value(val, out)
            elif n is not None:
                n += 1
            if n is not None:
                out[name] = n
    return out


def macro_int(name: str, macros: Mapping[str, Macro], names: Mapping[str, int], depth: int = 0) -> int | None:
    mac = macros.get(name)
    if mac is None or mac.params is not None or depth > 12:
        return names.get(name)
    body = mac.body
    if not body:
        return None

    def sub(m: re.Match) -> str:
        v = macro_int(m.group(0), macros, names, depth + 1) if m.group(0) in macros else names.get(m.group(0))
        return str(v) if v is not None else m.group(0)

    return try_value(IDENT.sub(sub, body), names)


def params_of(head: str) -> list[tuple[str, str]]:
    m = FUNC_HEAD.search(head)
    if not m:
        return []
    out = []
    for part in split_args(m.group(2)):
        ids = IDENT.findall(part)
        if not ids or part.strip() == "void":
            continue
        out.append((ids[-1], part))
    return out


@dataclass
class Fn:
    key: str
    name: str
    unit: str
    origin: tuple[str, int]
    header: bool
    params: list[tuple[str, str]]
    events: list[tuple[int, str, Any]]
    ptr_cnf: list[tuple[str, int]]
    inits: dict[str, dict[str, str]]
    linked: bool = False


@dataclass
class Event:
    kind: str
    origins: list[tuple[str, int]]
    data: dict
    fn: str


@dataclass
class Extract:
    img: Image
    units: list[dict]
    fns: dict[str, Fn]
    macros: dict[str, Macro]
    enums: dict[str, int]
    pp: dict[str, str]
    instances: dict[tuple[str, int], str]
    failed: list[str]
    inits: dict[str, dict] = field(default_factory=dict)


def unit_lang(unit: str) -> str:
    return "c++" if unit.endswith(CXX_UNIT) else ("asm" if unit.endswith(ASM_UNIT) else "c")


def extract(img: Image) -> Extract:
    units = units_of(img)
    with ThreadPoolExecutor(WORKERS) as ex:
        pps = list(ex.map(lambda u: preprocess(img, u), units))
    fns: dict[str, Fn] = {}
    macros: dict[str, Macro] = {}
    enums: dict[str, int] = {}
    rows, pp_hash, failed = [], {}, []
    inits: dict[str, dict] = {}
    for unit, pp in zip(units, pps):
        rel = img.rel(unit) or unit
        rows.append({"unit": rel, "lang": unit_lang(unit), "preprocessed": pp is not None})
        if pp is None:
            if not unit.endswith(ASM_UNIT):
                failed.append(rel)
            continue
        pp_hash[rel] = sha(pp.replace(str(img.root), "").encode(st.UTF8))
        u = parse_pp(img, rel, pp)
        for mac in u.defs:
            macros.setdefault(mac.name, mac) if mac.file.startswith("<") else macros.__setitem__(mac.name, mac)
        clean = blank_literals(u.text)
        starts = line_starts(clean)
        enums = enums_of(clean, enums)
        for name, origin, init in top_inits(u, clean, starts):
            if project_file(img, origin[0]):
                inits.setdefault(name, {"name": name, "unit": rel, "origin": list(origin), "init": init})
        for f in functions_of(u, clean):
            if not f.origin[0] or f.origin[0].startswith("<"):
                continue
            key = f"{f.origin[0]}#{f.name}"
            if key in fns:
                continue
            body = scan_body(u, clean, starts, f)
            text = clean[f.start + 1:f.end]
            params = params_of(f.head)
            events: list[tuple[int, str, Any]] = []
            for w in body.writes:
                events.append((w.pos, "write", w))
            for a in body.assigns:
                events.append((a.pos, "assign", a))
            for c in body.calls:
                events.append((c.pos, "call", c))
            pnames = {p for p, _ in params}
            for m in PTR_WRITE.finditer(text):
                var = m.group(1)
                if var not in pnames:
                    continue
                decl = next(d for p, d in params if p == var)
                t = PARAM_TYPE.search(decl)
                if not t:
                    continue
                end = statement_end(text, m.end(), len(text))
                pos = f.start + 1 + m.start()
                events.append((pos, "ptr", {"var": var, "type": f"NRF_{t.group(1)}_Type", "member": re.sub(r"\s+", "", m.group(2)),
                                            "op": m.group(3), "expr": norm(text[m.end():end]), "origin": origin_at(u, starts, pos)}))
            ptr_cnf = [origin_at(u, starts, f.start + 1 + m.start()) for m in re.finditer(r"->\s*(?:PIN_CNF|DIRSET|DIRCLR|DIR\b)", text)
                       if not REG_WRITE.search(text[max(0, m.start() - 80):m.end() + 4])]
            events.sort(key=lambda e: e[0])
            fns[key] = Fn(key, f.name, rel, f.origin, f.origin[0].endswith((".h", ".hpp")), params, events, ptr_cnf, body.inits)
    instances = {}
    for name, mac in macros.items():
        m = re.fullmatch(r"NRF_(\w+)_BASE", name)
        if m and mac.params is None:
            base = macro_int(name, macros, enums)
            inst = macros.get(f"NRF_{m.group(1)}")
            t = re.search(r"\(\s*(NRF_\w+_Type)\s*\*\s*\)", inst.body) if inst else None
            if base is not None and t:
                instances[(t.group(1), base)] = m.group(1)
    return Extract(img, rows, fns, macros, enums, pp_hash, instances, failed, inits)


def resolve_callee(ex: Extract, caller: Fn, name: str) -> Fn | None:
    same = ex.fns.get(f"{caller.origin[0]}#{name}")
    if same:
        return same
    hits = [f for f in ex.fns.values() if f.name == name or f.name.endswith("::" + name)]
    if not hits:
        return None
    hits.sort(key=lambda f: (f.header, f.key))
    return hits[0]


def value_in(ex: Extract, expr: str, structs: Mapping[str, dict]) -> int | None:
    text = norm(expr)
    for _ in range(3):
        text = re.sub(r"\b([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)", lambda m: struct_field(m, structs), text)
    names = dict(ex.enums)
    v = try_value(text, names)
    if v is None:
        v = try_value(IDENT.sub(lambda m: str(macro_int(m.group(0), ex.macros, names)) if macro_int(m.group(0), ex.macros, names) is not None
                                else m.group(0), text), names)
    return v


def driver_instance(ex: Extract, fn: Fn, arg: str) -> str | None:
    """The bus peripheral a driver's instance variable holds: `NRF_DRV_SPI_INSTANCE(0)` expands to its register pointer."""
    name = norm(arg).lstrip("&").strip()
    text = str((ex.inits.get(name) or {}).get("init") or "") + " ".join(map(str, (fn.inits.get(name) or {}).values()))
    found = {ex.instances.get((t, int(base, 0))) for t, base in BUS_INSTANCE.findall(text)} - {None}
    if len(found) > 1:                      # the driver that serves both kinds names each: the one with EasyDMA is the one it starts
        found = {x for x in found if x[:4] in ("SPIM", "TWIM")}
    return found.pop() if len(found) == 1 else None


def struct_field(m: re.Match, scope: Mapping[str, Any]) -> str:
    s = scope.get(m.group(1))
    if isinstance(s, dict) and m.group(2) in s:
        return f"({s[m.group(2)]})"
    return m.group(0)


DRIVER_IDIOMS = {
    "nrf_drv_spis_init": {"config": 1, "periph": "SPIS", "fields": ("sck_pin", "mosi_pin", "miso_pin", "csn_pin")},
    "nrfx_spis_init": {"config": 1, "periph": "SPIS", "fields": ("sck_pin", "mosi_pin", "miso_pin", "csn_pin")},
    "nrf_drv_spi_init": {"config": 1, "periph": "SPIM", "fields": ("sck_pin", "mosi_pin", "miso_pin", "ss_pin")},
    "nrfx_spim_init": {"config": 1, "periph": "SPIM", "fields": ("sck_pin", "mosi_pin", "miso_pin", "ss_pin")},
    "nrf_drv_uart_init": {"config": 1, "periph": "UART", "fields": ("pseltxd", "pselrxd", "pselcts", "pselrts")},
    "nrfx_uarte_init": {"config": 1, "periph": "UARTE", "fields": ("pseltxd", "pselrxd", "pselcts", "pselrts")},
    "nrf_drv_twi_init": {"config": 1, "periph": "TWIM", "fields": ("scl", "sda")},
    "nrfx_twim_init": {"config": 1, "periph": "TWIM", "fields": ("scl", "sda")},
}
BUSES = ("SPIM", "TWIM")
BUS_TYPE = re.compile(r"^NRF_(SPIM?|TWIM?)_Type$")
BUS_INSTANCE = re.compile(r"\(\s*(NRF_(?:SPIM?|TWIM?)_Type)\s*\*\s*\)\s*\(?\s*(0x[0-9A-Fa-f]+|\d+)")
RATE_NAME = re.compile(r"^([KM])(\d+)$")        # how the SVD names a FREQUENCY value: K125, M4
SUPPLY_CALLS = ("sd_power_dcdc_mode_set", "nrf_power_dcdcen_set")
HAL_TEXT = {
    "nrf_gpio_cfg": "pin, direction, input buffer, pull, drive, sense: writes all five into the pin's PIN_CNF",
    "nrf_gpio_cfg_output": "pin: an output, input buffer disconnected, no pull, S0S1",
    "nrf_gpio_cfg_input": "pin, pull: an input, input buffer connected, that pull, S0S1",
    "nrf_gpio_cfg_default": "pin: the reset state, an input with its buffer disconnected and no pull",
    "nrf_gpio_cfg_watcher": "pin: connects the input buffer",
    "nrf_gpio_cfg_sense_input": "pin, pull, sense: an input with that pull and sense level",
    "nrf_gpio_input_disconnect": "pin: disconnects the input buffer",
    "nrf_gpio_pin_set": "pin: drives the output high",
    "nrf_gpio_pin_clear": "pin: drives the output low",
    "nrf_gpio_pin_write": "pin, value: drives the output to the value",
}


def project_idioms(ex: Extract, img: Image) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted(ex.fns.values(), key=lambda f: f.key):
        if f.header or not f.params or not project_file(img, f.origin[0]):
            continue
        names = [p for p, _ in f.params]
        for _, kind, ev in f.events:
            if kind != "write":
                continue
            index = re.search(r"\[([A-Za-z_]\w*)\]", ev.member)
            value = ev.expr if ev.expr in names else None
            meaning = None
            if re.search(r"PSEL[PN]$", ev.member) and value and ev.type == "NRF_SAADC_Type":
                meaning = ("analog", names.index(value), "the SAADC channel's positive input: an AnalogInput number")
            elif re.match(r"^PSEL\.\w+$", ev.member) and value:
                meaning = ("psel", names.index(value), f"the pin {ev.member.split('.')[-1]} of the peripheral is connected to")
            elif index and index.group(1) in names and ev.member.startswith("PIN_CNF") and ev.value is not None:
                meaning = ("cnf", names.index(index.group(1)), "the pin whose PIN_CNF it writes")
            if meaning and f.name not in out:
                out[f.name] = {"name": f.name, "kind": meaning[0], "arg": meaning[1], "param": names[meaning[1]], "text": meaning[2],
                               "origin": list(ev.origin), "type": ev.type, "base": ev.base, "member": ev.member, "op": ev.op,
                               "value": ev.value}
    return out


def local_events(ex: Extract, img: Image, idioms: Mapping[str, dict]) -> list[Event]:
    out: list[Event] = []
    for fn in sorted(ex.fns.values(), key=lambda f: f.key):
        if fn.header or not fn.linked:
            continue
        structs: dict[str, dict] = {k: dict(v) for k, v in fn.inits.items()}
        for _, kind, ev in fn.events:
            if kind == "write":
                member = ev.member
                m = re.search(r"\[([^\]]+)\]", member)
                if m and not re.fullmatch(r"\d+", m.group(1)):
                    v = value_in(ex, m.group(1), {})
                    member = member.replace(f"[{m.group(1)}]", f"[{v}]") if v is not None else member
                value = ev.value if ev.value is not None else value_in(ex, ev.expr, {})
                out.append(Event("write", [ev.origin], {"type": ev.type, "base": ev.base, "member": member, "op": ev.op, "value": value,
                                                        "expr": ev.expr, "basis": "read"}, fn.key))
            elif kind == "ptr":
                if re.match(r"^(PIN_CNF|PSEL|DIR)", ev["member"]):
                    out.append(Event("ptr", [ev["origin"]], {"type": ev["type"], "member": ev["member"], "op": ev["op"], "value": None,
                                                             "expr": ev["expr"], "basis": "read"}, fn.key))
            elif kind == "assign":
                structs.setdefault(ev.target, {})[ev.field] = ev.expr
            elif kind == "call":
                name = ev.callee.split("::")[-1]
                if name in HAL_CFG or name in HAL_LEVEL:
                    args = [value_in(ex, a, structs) for a in ev.args]
                    out.append(Event("hal", [ev.origin], {"name": name, "args": args, "text": ev.args, "basis": "inferred", "idiom": name}, fn.key))
                elif name in DRIVER_IDIOMS:
                    spec = DRIVER_IDIOMS[name]
                    arg = norm(ev.args[spec["config"]]) if len(ev.args) > spec["config"] else ""
                    var = arg[1:].strip() if arg.startswith("&") else None
                    config = structs.get(var or "")
                    bus = driver_instance(ex, fn, ev.args[0]) if spec["periph"] in BUSES and ev.args else None
                    if bus and config is not None and "frequency" in config:
                        out.append(Event("speed", [ev.origin], {"inst": bus, "value": value_in(ex, config["frequency"], {}), "basis": "inferred"}, fn.key))
                    if config is None:
                        out.append(Event("driver", [ev.origin], {"idiom": name, "pin": None, "basis": "inferred"}, fn.key))
                        continue
                    for field_name in spec["fields"]:
                        if field_name not in config:
                            continue
                        v = value_in(ex, config[field_name], {})
                        where = [a.origin for _, k, a in fn.events if k == "assign" and a.target == var and a.field == field_name]
                        signal = f"{bus or spec['periph']}.{field_name.replace('_pin', '').replace('psel', '').upper()}"
                        out.append(Event("driver", where + [ev.origin], {"idiom": name, "pin": v, "signal": signal, "basis": "inferred",
                                                                         "field": field_name}, fn.key))
                elif name in SUPPLY_CALLS and ev.args:
                    out.append(Event("supply", [ev.origin], {"value": value_in(ex, ev.args[-1], structs), "basis": "read"}, fn.key))
                elif name in idioms and project_file(img, fn.origin[0]):
                    idiom = idioms[name]
                    v = value_in(ex, ev.args[idiom["arg"]], structs) if len(ev.args) > idiom["arg"] else None
                    out.append(Event("idiom", [ev.origin], {"idiom": name, "value": v, "kind": idiom["kind"], "basis": "inferred",
                                                            "spec": idiom}, fn.key))
    return out


@dataclass
class Symbol:
    name: str
    demangled: str
    type: str
    addr: int
    size: int
    bind: str
    section: str
    file: str | None
    nth: int = 1
    obj: str | None = None          # the source file its object is made from, by the link map, when the symbol table names none

    @property
    def ident(self) -> str:
        return self.name + (f"#{self.file}" if self.file else "") + (f"!{self.nth}" if self.nth > 1 else "")


SYMBOL_KINDS = {"FUNC": "function", "OBJECT": "object", "TLS": "object", "COMMON": "object", "NOTYPE": "symbol"}


def run_tool(img: Image, tool: str, *args: str) -> str:
    exe = str(img.bin / f"{PREFIX}-{tool}") if img.bin else f"{PREFIX}-{tool}"
    try:
        done = subprocess.run([exe, *args], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return ""
    return done.stdout.decode(st.UTF8, "replace")


def elf_path(img: Image) -> Path:
    return img.out_dir / f"{img.target}.out"


def map_path(img: Image) -> Path:
    return img.out_dir / f"{img.target}.map"


SECTION_ROW = re.compile(r"^\s*\[\s*(\d+)\]\s+(\S+)\s+(\S+)\s+([0-9a-f]{8,16})\s+([0-9a-f]{6,16})\s+([0-9a-f]{6,16})\s+\S+\s*(\S*)")
SYMBOL_ROW = re.compile(r"^\s*\d+:\s+([0-9a-f]{8,16})\s+(\d+)\s+(\w+)\s+(\w+)\s+\w+\s+(\S+)\s+(.+)$")


def sections_of(img: Image, path: Path) -> list[dict]:
    out = []
    for line in run_tool(img, "readelf", "-SW", str(path)).splitlines():
        m = SECTION_ROW.match(line)
        if m and m.group(2) != "NULL" and m.group(2) != "":
            out.append({"index": int(m.group(1)), "name": m.group(2), "type": m.group(3), "addr": int(m.group(4), 16), "offset": int(m.group(5), 16),
                        "size": int(m.group(6), 16), "flags": m.group(7)})
    return out


def place_symbols(img: Image, symbols: list[Symbol]) -> None:
    """The object a global symbol lies in, from the link map: a symbol table names a file for local symbols only."""
    if not map_path(img).is_file():
        return
    placed = LinkMap(map_path(img))
    for s in symbols:
        at = placed.at(s.addr) if s.file is None and s.section not in ("ABS", "COM") else None
        if at is not None:
            s.obj = at.obj.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".o")


def symbols_of(img: Image, path: Path) -> list[Symbol]:
    if not path.is_file():
        return []
    sections = {s["index"]: s["name"] for s in sections_of(img, path)}
    raw = run_tool(img, "readelf", "-sW", str(path))
    demangled = run_tool(img, "readelf", "-sWC", str(path))
    out, current = [], None
    seen: dict[tuple[str, str | None], int] = {}
    for line, nice in zip(raw.splitlines(), demangled.splitlines()):
        m = SYMBOL_ROW.match(line)
        if not m:
            continue
        addr, size, kind, bind, ndx, name = m.groups()
        if kind == "FILE":
            current = name.strip()
            continue
        if kind not in SYMBOL_KINDS or ndx == "UND" or name.startswith("$"):        # $t, $d: the assembler's own marks
            continue
        file = current if bind == "LOCAL" else None
        nth = seen[(name.strip(), file)] = seen.get((name.strip(), file), 0) + 1
        n = SYMBOL_ROW.match(nice)
        out.append(Symbol(name.strip(), (n.group(6).strip() if n else name.strip()), SYMBOL_KINDS[kind],
                          int(addr, 16) & ~1 if kind == "FUNC" else int(addr, 16), int(size), bind,
                          sections.get(int(ndx), ndx) if ndx.isdigit() else ndx, file, nth))
    return out


REGION_ROW = re.compile(r"^(\S+)\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)(?:\s+(\S+))?\s*$")


def regions_of(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out, inside = [], False
    for n, line in enumerate(path.read_bytes().decode(st.UTF8, "replace").splitlines(), 1):
        if line.startswith("Memory Configuration"):
            inside = True
            continue
        if inside and line.startswith("Linker script and memory map"):
            break
        m = REGION_ROW.match(line.strip()) if inside else None
        if m and m.group(1) != "*default*":
            out.append({"name": m.group(1), "addr": int(m.group(2), 16), "size": int(m.group(3), 16), "attrs": m.group(4) or "", "line": n})
    return out


def short_name(qualified: str) -> str:
    return qualified.split("(")[0].strip()


def mark_linked(ex: Extract, symbols: list[Symbol]) -> None:
    names = {s.name for s in symbols if s.type == "function"} | {short_name(s.demangled) for s in symbols if s.type == "function"}
    for f in ex.fns.values():
        f.linked = not f.header and f.name in names
    grew = True
    while grew:
        grew = False
        for f in list(ex.fns.values()):
            if not f.linked:
                continue
            for _, kind, ev in f.events:
                if kind != "call":
                    continue
                callee = resolve_callee(ex, f, ev.callee.split("::")[-1])
                if callee is not None and not callee.linked and not callee.header:
                    callee.linked = True
                    grew = True


def pin_name(port: int, pin: int) -> str:
    return f"P{port}.{pin:02d}"


FIELDS = {"DIR": (0, 1), "INPUT": (1, 1), "PULL": (2, 2), "DRIVE": (8, 3), "SENSE": (16, 2)}


@dataclass
class FnState:
    mask: int = 0
    value: int = 0
    events: list[Event] = field(default_factory=list)
    idiom: str | None = None


@dataclass
class PinState:
    name: str
    cnf: dict[str, FnState] = field(default_factory=dict)
    levels: dict[str, tuple[str, Event]] = field(default_factory=dict)
    psel: list[tuple[str, Event]] = field(default_factory=list)
    gpiote: list[tuple[dict, Event]] = field(default_factory=list)
    reset: Event | None = None
    analog: list[tuple[str, Event]] = field(default_factory=list)


def gpio_ports(ex: Extract) -> dict[int, int]:
    out = {}
    for (t, base), inst in ex.instances.items():
        m = re.fullmatch(r"P(\d)", inst)
        if t == GPIO_TYPE and m:
            out[base] = int(m.group(1))
    return out


def instance_of(ex: Extract, t: str, base: int | None) -> str:
    if base is not None and (t, base) in ex.instances:
        return ex.instances[(t, base)]
    return t[len("NRF_"):-len("_Type")] if t.startswith("NRF_") and t.endswith("_Type") else t


def hal_cnf(name: str, args: list[int | None]) -> tuple[int, int] | None:
    def arg(i: int) -> int | None:
        return args[i] if i < len(args) else None
    full = 0x3070F
    if name == "nrf_gpio_cfg":
        parts = [arg(1), arg(2), arg(3), arg(4), arg(5)]
        if any(p is None for p in parts):
            return None
        d, i, p, dr, s = parts
        return full, d | (i << 1) | (p << 2) | (dr << 8) | (s << 16)
    if name == "nrf_gpio_cfg_output":
        return full, 1 | (1 << 1)
    if name == "nrf_gpio_cfg_input":
        p = arg(1)
        return None if p is None else (full, p << 2)
    if name in ("nrf_gpio_cfg_default", "nrf_gpio_input_disconnect"):
        return (full, 1 << 1) if name == "nrf_gpio_cfg_default" else (0x2, 0x2)
    if name == "nrf_gpio_cfg_watcher":
        return 0x2, 0
    if name == "nrf_gpio_cfg_sense_input":
        p, s = arg(1), arg(2)
        return None if p is None or s is None else (full, (p << 2) | (s << 16))
    return None


def simulate(ex: Extract, events: list[Event]) -> tuple[dict[str, PinState], list[Event]]:
    ports = gpio_ports(ex)
    pins: dict[str, PinState] = {}
    unresolved: list[Event] = []

    def state(port: int, pin: int) -> PinState:
        name = pin_name(port, pin)
        return pins.setdefault(name, PinState(name))

    def cnf(ps: PinState, op: str, mask: int, value: int, ev: Event) -> None:
        s = ps.cnf.setdefault(ev.fn, FnState())
        if op == "=":
            s.mask, s.value = MASK32, value
        elif op == "|=":
            s.mask, s.value = s.mask | value, s.value | value
        elif op == "&=":
            s.mask, s.value = s.mask | (~value & MASK32), s.value & value
        elif op == "set":
            s.mask, s.value = s.mask | mask, (s.value & ~mask) | (value & mask)
        else:
            s.mask = s.mask & ~value
        s.events.append(ev)
        if ev.data.get("idiom"):
            s.idiom = s.idiom or ev.data["idiom"]

    def level(ps: PinState, high: bool, ev: Event) -> None:
        ps.levels[ev.fn] = ("high" if high else "low", ev)

    for ev in events:
        d = ev.data
        if ev.kind == "write" and d["type"] == GPIO_TYPE and d["base"] in ports:
            port = ports[d["base"]]
            m = PIN_CNF.match(d["member"])
            if m and d["value"] is not None:
                cnf(state(port, int(m.group(1))), d["op"], 0, d["value"], ev)
            elif d["member"] in ("OUTSET", "OUTCLR") and d["value"] is not None:
                for bit in range(32):
                    if d["value"] >> bit & 1:
                        level(state(port, bit), d["member"] == "OUTSET", ev)
            elif d["member"] in ("DIRSET", "DIRCLR") and d["value"] is not None:
                for bit in range(32):
                    if d["value"] >> bit & 1:
                        cnf(state(port, bit), "set", 1, 1 if d["member"] == "DIRSET" else 0, ev)
            elif d["member"].startswith(("PIN_CNF", "DIR")):
                unresolved.append(ev)
        elif ev.kind == "write" and d["type"] == "NRF_UICR_Type" and d["member"].startswith("PSELRESET") and d["value"] is not None:
            v = d["value"]
            if not v >> 31 & 1:
                state(v >> 5 & 1, v & 0x1F).reset = ev
        elif ev.kind == "write" and d["type"] == "NRF_GPIOTE_Type" and d["member"].startswith("CONFIG["):
            v = d["value"]
            if v is None:
                unresolved.append(ev)
            elif v & 3:
                ch = re.search(r"\[(\d+)\]", d["member"])
                state(v >> 13 & 1, v >> 8 & 0x1F).gpiote.append(({"mode": v & 3, "polarity": v >> 16 & 3, "outinit": v >> 20 & 1,
                                                                   "channel": int(ch.group(1)) if ch else None}, ev))
        elif ev.kind == "write" and re.match(r"^(PSEL\.\w+|PSEL\w+)$", d["member"]) and d["type"] != "NRF_SAADC_Type":
            v = d["value"]
            if v is None:
                unresolved.append(ev)
            elif not (v >> 31 & 1):
                signal = d["member"].replace("PSEL.", "").replace("PSEL", "")
                state(v >> 5 & 1, v & 0x1F).psel.append((f"{instance_of(ex, d['type'], d['base'])}.{signal}", ev))
        elif ev.kind == "write" and d["type"] == "NRF_SAADC_Type" and re.search(r"PSEL[PN]$", d["member"]):
            v = d["value"]
            if v is None:
                unresolved.append(ev)
            elif 1 <= v <= 8:
                state(0, AIN_PINS[v - 1]).analog.append((f"SAADC.AIN{v - 1}", ev))
        elif ev.kind == "ptr":
            unresolved.append(ev)
        elif ev.kind == "hal":
            pin = d["args"][0] if d["args"] else None
            if pin is None:
                unresolved.append(ev)
                continue
            ps = state(pin >> 5 & 1, pin & 0x1F)
            if d["name"] in HAL_CFG:
                got = hal_cnf(d["name"], d["args"])
                if got is None:
                    unresolved.append(ev)
                else:
                    cnf(ps, "set", got[0], got[1], ev)
            elif d["name"] == "nrf_gpio_pin_write":
                v = d["args"][1] if len(d["args"]) > 1 else None
                if v is not None:
                    level(ps, bool(v), ev)
            else:
                level(ps, d["name"] == "nrf_gpio_pin_set", ev)
        elif ev.kind == "driver":
            pin = d.get("pin")
            if pin is None:
                unresolved.append(ev)
            elif pin < 64:
                state(pin >> 5 & 1, pin & 0x1F).psel.append((d["signal"], ev))
        elif ev.kind == "idiom":
            v, spec = d["value"], d["spec"]
            if v is None:
                unresolved.append(ev)
            elif spec["kind"] == "analog" and 1 <= v <= 8:
                state(0, AIN_PINS[v - 1]).analog.append((f"SAADC.AIN{v - 1}", ev))
            elif spec["kind"] == "psel" and v < 64:
                state(v >> 5 & 1, v & 0x1F).psel.append((f"{instance_of(ex, spec['type'], spec['base'])}.{spec['member'].split('.')[-1]}", ev))
            elif spec["kind"] == "cnf" and spec["value"] is not None and spec["base"] in ports:
                cnf(state(ports[spec["base"]], v), spec["op"], 0, spec["value"], ev)
    applied = {e.data["idiom"] for e in events if e.kind in ("driver", "idiom") and e.data.get("pin", e.data.get("value")) is not None}
    periphs = {DRIVER_IDIOMS[a]["periph"] for a in applied if a in DRIVER_IDIOMS}
    covered = {e.fn for e in events if e.kind in ("driver", "idiom")} | {k for k in {e.fn for e in unresolved} if k.split("#")[-1] in applied
                                                                         or DRIVER_IDIOMS.get(k.split("#")[-1], {}).get("periph") in periphs}
    kept = [e for e in unresolved if e.fn not in covered]
    return pins, kept


CONFIG_FILE = re.compile(r"(?i)(?:^|/)(?:sdk_config|freertosconfig|[\w-]*_config)\.h$")
GPIO_NAME = re.compile(r"^P(\d)\.(\d{2})$")
RELEASE_NOTES = "documentation/release_notes.txt"
SDK_VERSION = re.compile(r"nRF5 SDK v?(\d+\.\d+\.\d+)")
HOW = "init-code"
GROUP_ROLE = {"macro": "macro", "const": "macro", "data": "initializer", "clock": "initializer", "periph": "initializer", "speed": "initializer", "supply": "initializer", "pin": "initializer", "fn": "initializer", "symbol": "initializer",
              "unit": "initializer", "link": "initializer"}


@dataclass
class Analysis:
    img: Image
    ex: Extract
    symbols: list[Symbol]
    sections: list[dict]
    regions: list[dict]
    pins: dict[str, PinState]
    unresolved: list[Event]
    inputs: list[str]
    tool: str
    groups: dict[str, Any]
    idioms: dict[str, dict] = field(default_factory=dict)
    data: dict[str, dict] = field(default_factory=dict)
    fn_table: dict[str, dict] = field(default_factory=dict)
    config: dict[str, list] = field(default_factory=dict)


def project_file(img: Image, path: str) -> bool:
    return (img.at(".") == "." or path.startswith(img.at(".") + "/")) and not path.startswith(("/", "<")) and not path.startswith(img.sdk() + "/")


def dep_inputs(img: Image) -> list[str]:
    folder = img.out_dir / img.target
    out: set[str] = set()
    for d in sorted(folder.glob("*.d")):
        for f in read_dep_file(d):
            rel = img.rel(f) or relocated(img, f)
            if rel and not rel.endswith((".o", ".d")):
                out.add(rel)
    out.add(img.at(MAKEFILE))
    linker = img.make.get("LINKER_SCRIPT", f"{img.make.get('OUTPUT_DIRECTORY')}/{img.target}.out").split()
    for x in linker[:1]:
        rel = img.rel(x)
        if rel and (img.root / rel).is_file():
            out.add(rel)
    for x in (TEMPLATE, POSIX):
        p = f"{img.sdk()}/{x}"
        if (img.root / p).is_file():
            out.add(p)
    return sorted(out)


def origin_key(o: tuple[str, int]) -> str:
    return f"{o[0]}:{o[1]}"


def source_line(img: Image, path: str, line: int, cache: dict[str, list[str]]) -> str:
    if path not in cache:
        try:
            cache[path] = (img.root / path).read_bytes().decode(st.UTF8, "replace").splitlines()
        except OSError:
            cache[path] = []
    rows = cache[path]
    return rows[line - 1] if 0 < line <= len(rows) else ""


def labels_of(img: Image, origins: Iterable[tuple[str, int]], pin: str, ex: Extract, cache: dict[str, list[str]]) -> list[str]:
    out: list[str] = []
    for path, line in origins:
        if not project_file(img, path):
            continue
        text = source_line(img, path, line, cache).split("//")[0]
        stems = sorted(set(LABEL_STEM.findall(text)))
        if len(stems) == 1 and stems[0] not in out:
            out.append(stems[0])
            continue
        if not stems:
            m = re.search(r"=\s*([A-Za-z_]\w*)\s*;", text) or re.search(r"\(\s*([A-Za-z_]\w*)\s*[,)]", text)
            if m and m.group(1) in ex.macros and m.group(1) not in out:
                out.append(m.group(1))
    return out


def affects_cnf(e: Event) -> bool:
    member = str(e.data.get("member", ""))
    return e.kind == "hal" or member.startswith(("PIN_CNF", "DIR")) or e.data.get("kind") == "cnf"


def pin_rows(an: Analysis, cache: dict[str, list[str]]) -> dict[str, list[dict]]:
    img, ex = an.img, an.ex
    cnf_open = [e for e in an.unresolved if affects_cnf(e)]
    fn_open = an.unresolved
    out: dict[str, list[dict]] = {}
    for name, ps in sorted(an.pins.items()):
        out[name] = settings_of(img, ex, ps, cache)
    out["*"] = [{"open": sorted({origin_key(o) for e in cnf_open for o in e.origins})},
                {"function-open": sorted({origin_key(o) for e in fn_open for o in e.origins})}]
    return out


def ev_origins(events: Iterable[Event]) -> list[tuple[str, int]]:
    seen: list[tuple[str, int]] = []
    for e in events:
        for o in e.origins:
            if o not in seen:
                seen.append(o)
    return seen


def field_of(s: FnState, name: str) -> int | None:
    pos, width = FIELDS[name]
    m = ((1 << width) - 1) << pos
    return (s.value >> pos) & ((1 << width) - 1) if (s.mask & m) == m else None


def basis_of(events: Iterable[Event]) -> tuple[str, str | None]:
    idioms = [e.data.get("idiom") for e in events if e.data.get("basis") == "inferred"]
    reads = [e for e in events if e.data.get("basis") != "inferred"]
    return ("read", None) if reads and not idioms else ("inferred", idioms[0]) if idioms else ("read", None)


def combine(setting: str, cands: list[tuple[Any, list[Event], str]]) -> dict | None:
    if not cands:
        return None
    values = sorted({c[0] for c in cands}, key=str)
    if len(values) > 1:
        said = "; ".join(f"{v} in {', '.join(sorted({c[2].split('#')[-1] for c in cands if c[0] == v}))}" for v in values)
        return {"setting": setting, "status": "gap", "origins": [list(o) for o in ev_origins(e for c in cands for e in c[1])],
                "reason": f"set to {said}: the reader does not follow calls, so which one holds last is not read"}
    events = [e for c in cands for e in c[1]]
    reads = [e for e in events if e.data.get("basis") != "inferred"]
    use = reads or events
    basis, idiom = basis_of(use)
    return {"setting": setting, "status": "held", "value": values[0], "basis": basis, "idiom": idiom,
            "origins": [list(o) for o in ev_origins(use)], "fns": sorted({e.fn for e in use})}


def settings_of(img: Image, ex: Extract, ps: PinState, cache: dict[str, list[str]]) -> list[dict]:
    rows: list[dict] = []
    direction, pull, drive, speed, gpio = [], [], [], [], []
    for fn, s in sorted(ps.cnf.items()):
        d, i, p, dr = field_of(s, "DIR"), field_of(s, "INPUT"), field_of(s, "PULL"), field_of(s, "DRIVE")
        if d == 1:
            direction.append(("out", s.events, fn))
        elif d == 0 and i is not None:
            direction.append(("none" if i else "in", s.events, fn))
        if p is not None:
            pull.append((PULL.get(p, f"PULL={p}"), s.events, fn))
        if d == 0:
            drive.append(("none", s.events, fn))
        elif d == 1 and dr is not None:
            drive.append((DRIVE_KIND.get(DRIVE[dr], "push-pull"), s.events, fn))
            speed.append((DRIVE[dr], s.events, fn))
        if d is not None:
            gpio.append(("gpio", s.events, fn))
    for g, e in ps.gpiote:
        gpio.append(("gpio", [e], e.fn))
        if not ps.cnf:
            direction.append(("in" if g["mode"] == 1 else "out", [e], e.fn))
    if ps.reset is not None:
        rows.append(combine("function", [("system", [ps.reset], ps.reset.fn)]))
        rows.append(combine("signal", [("RESET", [ps.reset], ps.reset.fn)]))
    elif ps.psel:
        rows.append(combine("function", [("alternate", [e], e.fn) for _, e in ps.psel]))
        rows.append(combine("signal", [("; ".join(sorted({s for s, _ in ps.psel})), [e for _, e in ps.psel], ps.psel[0][1].fn)]))
    elif ps.analog:
        rows.append(combine("function", [("analog", [e], e.fn) for _, e in ps.analog]))
        rows.append(combine("signal", [("; ".join(sorted({s for s, _ in ps.analog})), [e for _, e in ps.analog], ps.analog[0][1].fn)]))
    elif gpio:
        rows.append(combine("function", gpio))
        if ps.gpiote:
            channels = sorted({f"GPIOTE.{'IN' if g['mode'] == 1 else 'OUT'}{g['channel']}" for g, _ in ps.gpiote})
            rows.append(combine("signal", [("; ".join(channels), [e for _, e in ps.gpiote], ps.gpiote[0][1].fn)]))
    for setting, cands in (("direction", direction), ("drive", drive), ("pull", pull), ("speed", speed)):
        row = combine(setting, cands)
        if row and not (setting == "speed" and row["status"] == "gap"):
            rows.append(row)
    outs = {fn for fn, s in ps.cnf.items() if field_of(s, "DIR") == 1}
    level = combine("initial-level", [(v, [e], fn) for fn, (v, e) in sorted(ps.levels.items()) if fn in outs])
    if level and level["status"] == "held":
        rows.append(level)
    edges = [(POLARITY.get(g["polarity"], "none"), [e], e.fn) for g, e in ps.gpiote if g["mode"] == 1]
    edge = combine("interrupt-edge", edges)
    if edge and edge["status"] == "held":
        rows.append(edge)
    rows = [r for r in rows if r]
    events = [e for s in ps.cnf.values() for e in s.events] + [e for _, e in ps.psel] + [e for _, e in ps.gpiote] + [e for _, e in ps.analog]
    labels = labels_of(img, ev_origins(events), ps.name, ex, cache)
    order = ["function", "direction", "drive", "pull", "signal", "initial-level", "interrupt-edge", "speed"]
    held = [r for r in sorted(rows, key=lambda r: order.index(r["setting"])) if r["status"] == "held"]
    for row, label in zip(held, labels):
        row["label"] = label
    return sorted(rows, key=lambda r: order.index(r["setting"]))


def analyse(img: Image) -> Analysis:
    ex = extract(img)
    elf = elf_path(img)
    symbols = symbols_of(img, elf)
    place_symbols(img, symbols)
    mark_linked(ex, symbols)
    idioms = project_idioms(ex, img)
    events = local_events(ex, img, idioms)
    pins, unresolved = simulate(ex, events)
    an = Analysis(img, ex, symbols, sections_of(img, elf) if elf.is_file() else [], regions_of(map_path(img)), pins, unresolved,
                  dep_inputs(img), tool_text(img.bin) if img.bin else "no toolchain found", {})
    an.idioms = idioms
    an.data = data_objects(img, ex, symbols, an.sections)
    an.config = config_writes(ex, events)
    an.groups = groups_of(an)
    return an


def defined_macros(an: Analysis, config: bool) -> dict[str, Macro]:
    out: dict[str, Macro] = {}
    for d in sorted(an.ex.macros.values(), key=lambda m: m.name):
        is_config = d.file == "<command-line>" or bool(CONFIG_FILE.search(d.file))
        if config and is_config or not config and not is_config and project_file(an.img, d.file) and d.params is None and d.body:
            out[d.name] = d
    return out


def macro_row(an: Analysis, d: Macro) -> dict:
    value = macro_int(d.name, an.ex.macros, an.ex.enums)
    return {"name": d.name, "file": d.file, "line": d.line, "body": norm(d.body), "value": value}


def fn_rows(an: Analysis) -> dict[str, dict]:
    out = {}
    for f in sorted(an.ex.fns.values(), key=lambda f: f.key):
        if f.header or not project_file(an.img, f.origin[0]):
            continue
        rows = []
        for _, kind, ev in f.events:
            if kind == "write":
                rows.append({"kind": "regop", "type": ev.type, "base": ev.base, "member": ev.member, "op": ev.op, "value": ev.value,
                             "expr": ev.expr, "origin": list(ev.origin)})
            elif kind == "ptr":
                rows.append({"kind": "regop", "type": ev["type"], "base": None, "member": ev["member"], "op": ev["op"], "value": None,
                             "expr": ev["expr"], "via": ev["var"], "origin": list(ev["origin"])})
            elif kind == "assign":
                rows.append({"kind": "assign", "target": f"{ev.target}.{ev.field}", "value": ev.value, "expr": ev.expr, "origin": list(ev.origin)})
            elif kind == "call":
                rows.append({"kind": "call", "callee": ev.callee, "args": ev.args, "origin": list(ev.origin)})
        out[f"{f.origin[0]}#{f.name}"] = {"name": f.name, "unit": f.origin[0], "line": f.origin[1], "linked": f.linked, "rows": rows}
    return out


def groups_of(an: Analysis) -> dict[str, Any]:
    cache: dict[str, list[str]] = {}
    g: dict[str, Any] = {}
    pins = pin_rows(an, cache)
    for name, rows in pins.items():
        g["pin:*" if name == "*" else f"pin:{name}"] = rows
    for name, idiom in an.idioms.items():
        g[f"idiom:{name}"] = idiom
    for d in defined_macros(an, True).values():
        g[f"macro:{d.name}"] = macro_row(an, d)
    for d in defined_macros(an, False).values():
        g[f"const:{d.name}"] = macro_row(an, d)
    an.fn_table = fn_rows(an)
    for key, row in an.fn_table.items():
        g[f"fn:{key}"] = {k: row[k] for k in ("name", "unit", "line", "linked")}
        seen: dict[str, int] = {}
        for seq, r in enumerate(row["rows"]):
            g[f"fn:{key}>{row_ident(an, r, seen)}"] = {**r, "seq": seq}
    for s in an.symbols:
        g[f"symbol:{s.ident}"] = {"name": s.name, "demangled": s.demangled, "type": s.type, "addr": s.addr, "size": s.size, "section": s.section,
                  "file": s.file or s.obj}
    for key, rows in an.config.items():
        g[key] = rows
    for name, row in an.data.items():
        g[f"data:{name}"] = row
    for u in an.ex.units:
        g[f"unit:{u['unit']}"] = u
    for r in an.regions:
        g[f"link:region:{r['name']}"] = r
    for s in an.sections:
        if "A" in s["flags"]:
            g[f"link:section:{s['name']}"] = s
    return g


def group_version(content: Any) -> str:
    return st.digest(st.canon(content))


_CACHE: dict[tuple[str, ...], tuple[list[tuple[str, int, int]], Analysis]] = {}


def fingerprint(img: Image, files: Iterable[str]) -> list[tuple[str, int, int]]:
    out = []
    root = str(img.root)
    for f in files:
        try:
            s = os.stat(f"{root}/{f}")
            out.append((f, s.st_mtime_ns, s.st_size))
        except OSError:
            out.append((f, -1, -1))
    for p in (elf_path(img), map_path(img), *([img.bin / f"{PREFIX}-gcc"] if img.bin else [])):
        try:
            s = p.stat()
            out.append((str(p), s.st_mtime_ns, s.st_size))
        except OSError:
            out.append((str(p), -1, -1))
    return out


def cached_analysis(img: Image) -> Analysis:
    key = (str(img.root), img.dir, img.target, img.outputs, str(img.build), str(img.bin), st.canon(img.preset))
    held = _CACHE.get(key)
    if held is not None and fingerprint(img, held[1].inputs) == held[0]:
        return held[1]
    an = analyse(img)
    _CACHE[key] = (fingerprint(img, an.inputs), an)
    return an


def group_content(an: Analysis, key: str) -> Any:
    if key.startswith("pin:") and key != "pin:*":
        return {"rows": an.groups.get(key) or [], "open": an.groups.get("pin:*")}
    if key.startswith("idiom:hal:"):
        return {"name": key[len("idiom:hal:"):], "text": HAL_TEXT.get(key[len("idiom:hal:"):]),
                "in": sorted({e.fn for e in hal_events(an) if e.data.get("idiom") == key[len("idiom:hal:"):]})}
    return an.groups.get(key, GONE)


def hal_events(an: Analysis) -> list[Event]:
    return [e for s in an.pins.values() for f in s.cnf.values() for e in f.events if e.data.get("basis") == "inferred"] + \
        [e for s in an.pins.values() for _, e in s.psel + s.analog if e.data.get("basis") == "inferred"]


REQUIRED = ("function", "direction", "drive", "pull")
NA_REASON = "a supply, decoupling, crystal, antenna, debug or USB pin: neither P0 nor P1 has a PIN_CNF for it, so no image configures it"
GAP_OPEN = "no write that resolves statically sets it, and writes the reader could not resolve could: "
GAP_UNREAD = "{n} source files did not preprocess, the first {unit}: one of them may configure this pin"
ROLE_BY_SUFFIX = ((CXX_UNIT + C_UNIT + ASM_UNIT, "tu"), ((".h", ".hpp"), "header"), ((".ld",), "linker"), ((".mk", "Makefile"), "makefile"))


def file_role(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    for suffixes, role in ROLE_BY_SUFFIX:
        if name.endswith(suffixes) or name.startswith("Makefile"):
            return role if not name.startswith("Makefile") else "makefile"
    return "other"


def sid_text(text: str) -> str:
    return re.sub(r"\s", lambda m: f"%{ord(m.group(0)):02X}", text)


class Emitter:
    def __init__(self, ctx: Any, img: Image, an: Analysis, fw: str):
        self.ctx, self.L, self.img, self.an, self.fw = ctx, ctx.ledger, img, an, fw
        self.slug = ctx.slug
        self.image_id = ctx.image_id
        self.chip = ctx.hardware.chip if ctx.hardware else None
        self.chip_name = self.chip.split(":", 1)[1] if self.chip else None
        self.folder = str(img.out_dir)
        self.files: set[str] = set()

    def file(self, path: str) -> str | None:
        sid = f"src:fw:{sid_text(path)}"
        if sid in self.L.sources:
            return sid
        p = self.img.root / path
        if not p.is_file():
            return None
        self.L.source({"id": sid, "kind": "file", "role": file_role(path), "path": path, "root": self.fw, "version": sha(p.read_bytes())})
        return sid

    def tool(self) -> str:
        return self.L.source({"id": f"src:tool:{self.slug}:compiler", "kind": "tool", "role": "compiler", "path": f"{PREFIX}-gcc",
                              "label": self.an.tool, "version": st.digest(self.an.tool)})

    def sources(self) -> None:
        pairs = [(p, x) for p, x in ((p, self.file(p)) for p in self.an.inputs) if x]
        members = [x for _, x in pairs]
        tool = self.tool()
        inc = [self.img.rel(d) for d in self.img.make.get("INC_FOLDERS").split()]
        roots = sorted({f"{self.fw}:{d}/*" for d in inc if d} | {f"{self.fw}:{self.img.at(MAKEFILE)}"})
        self.sources_set = self.L.set_source(f"src:set:{self.slug}:sources", "sources", members + [tool], roots, f"{self.img.dir}:sources")
        config = [m for p, m in pairs if CONFIG_FILE.search(p) or p.endswith(f"/{MAKEFILE}")]
        self.config_set = self.L.set_source(f"src:set:{self.slug}:config", "config", config + [tool], roots, f"{self.img.dir}:config")
        out = self.img.outputs
        self.elf = self.output("elf", self.img.at(f"{out}/{self.img.target}.out"), elf_path(self.img))
        self.map = self.output("map", self.img.at(f"{out}/{self.img.target}.map"), map_path(self.img))
        self.pp = {}
        for u in self.an.ex.units:
            if u["preprocessed"]:
                sid = f"src:out:{self.slug}:pp:{sid_text(u['unit'])}"
                self.L.output(sid, "preprocessed", f"{u['unit']}.i", self.sources_set, self.an.ex.pp[u["unit"]], self.folder, "reader")
                self.pp[u["unit"]] = sid

    def output(self, role: str, path: str, real: Path) -> str | None:
        if not real.is_file():
            return None
        sid = f"src:out:{self.slug}:{role}"
        self.L.output(sid, "elf" if role == "elf" else "map", path, self.sources_set, sha(real.read_bytes()), self.folder)
        return sid

    def slice(self, key: str) -> str:
        sid = f"src:slice:{self.slug}:{sid_text(key)}"
        if sid not in self.L.sources:
            of = self.config_set if key.startswith("macro:") else self.sources_set
            self.L.source({"id": sid, "kind": "slice", "role": GROUP_ROLE.get(key.split(":")[0], "initializer"), "of": of, "key": key,
                           "path": self.img.at(self.img.outputs), "version": group_version(group_content(self.an, key))})
        return sid

    def cites(self, origins: Iterable[Iterable[Any]], fns: Iterable[str] = ()) -> list[dict]:
        out: list[dict] = []
        units = sorted({self.an.ex.fns[k].unit for k in fns if k in self.an.ex.fns})
        for path, line in origins:
            src = self.file(path) if path and not path.startswith("<") else None
            if src:
                row = {"src": src, "line": int(line)}
                if row not in out:
                    out.append(row)
            for u in units:
                if u in self.pp:
                    row = {"src": self.pp[u], "key": f"{path}:{line}"}
                    if row not in out:
                        out.append(row)
        return out


def universe_pins(ctx: Any) -> list[tuple[str, str]]:
    hw = ctx.hardware
    if hw is None:
        return []
    out = set()
    for f in ctx.ledger.facts.values():
        if f["kind"] == "pad" and f["status"] == "held" and f["v"].get("part") == hw.part and f["v"].get("chip_pin") and f["v"].get("net"):
            out.add(f["v"]["chip_pin"])
    return sorted((a, st.unesc(a.split(":", 2)[2])) for a in out)


def emit_pins(e: Emitter) -> dict[str, int]:
    L, an = e.L, e.an
    counts: dict[str, int] = {}
    pins = dict(universe_pins(e.ctx))
    for name in an.pins:
        address = f"pin:{e.chip_name}:{st.esc(name)}"
        if address not in pins and L.get(address):
            pins[address] = name
    open_rows = an.groups.get("pin:*") or [{"open": []}, {"function-open": []}]
    cnf_open, fn_open = open_rows[0]["open"], open_rows[1]["function-open"]
    idioms: dict[str, str] = {}
    for address, name in sorted(pins.items()):
        key = f"pin:{name}"
        dep = e.slice(key)
        rows = {r["setting"]: r for r in an.groups.get(key) or []}
        gpio = GPIO_NAME.match(name)
        for setting in list(REQUIRED) + sorted(set(rows) - set(REQUIRED)):
            a = f"use:{e.slug}:pin:{st.esc(name)}#{setting}"
            row = rows.get(setting)
            v = {"aspect": "pin", "subject": address, "setting": setting, "basis": "read", "how": HOW}
            if not gpio:
                L.na(a, v, NA_REASON, [address], image=e.image_id, deps=[dep])
                counts["na"] = counts.get("na", 0) + 1
                continue
            if row is None:
                opened = cnf_open if setting != "function" else fn_open
                if an.ex.failed:
                    L.gap(a, v, GAP_UNREAD.format(n=len(an.ex.failed), unit=an.ex.failed[0]), [dep], image=e.image_id)
                    counts["gap"] = counts.get("gap", 0) + 1
                elif opened:
                    L.gap(a, v, GAP_OPEN + ", ".join(opened[:4]) + (f" and {len(opened) - 4} more" if len(opened) > 4 else ""), [dep],
                          image=e.image_id)
                    counts["gap"] = counts.get("gap", 0) + 1
                else:
                    L.absent(a, v, [dep], image=e.image_id)
                    counts["absent"] = counts.get("absent", 0) + 1
                continue
            if row["status"] == "gap":
                L.gap(a, v, row["reason"], [dep], image=e.image_id)
                counts["gap"] = counts.get("gap", 0) + 1
                continue
            v["value"] = row["value"]
            if row.get("label"):
                v["label"] = row["label"]
            premises = None
            prov = "deterministic"
            if row["basis"] == "inferred":
                v["basis"], v["how"] = "inferred", "idiom"
                idiom = idioms.get(row["idiom"]) or emit_idiom(e, row["idiom"])
                idioms[row["idiom"]] = idiom
                premises, prov = [idiom], "proposed"
            L.fact(a, v, e.cites(row["origins"], row.get("fns") or []), prov, image=e.image_id, deps=[dep], premises=premises)
            counts[row["basis"]] = counts.get(row["basis"], 0) + 1
    return counts


def emit_idiom(e: Emitter, name: str) -> str:
    an = e.an
    project = an.idioms.get(name)
    key = f"idiom:{name}" if project else f"idiom:hal:{name}"
    address = f"idiom:{e.slug}:{st.esc(name)}"
    if project:
        v = {"name": name, "form": "function", "args": {project["param"]: project["text"]},
             "sets": {"kind": project["kind"], "register": f"{instance_of(an.ex, project['type'], project['base'])}->{project['member']}"}}
        origins = [project["origin"]]
    else:
        spec = DRIVER_IDIOMS.get(name)
        text = HAL_TEXT.get(name) or (f"argument {spec['config']}: a config struct whose fields {', '.join(spec['fields'])} are "
                                      f"the {spec['periph']} pins" if spec else name)
        v = {"name": name, "form": "sdk-function", "args": text}
        hit = sorted((f for f in an.ex.fns.values() if f.name == name), key=lambda f: f.key)
        origins = [list(hit[0].origin)] if hit else []
    cites = e.cites(origins) or [{"src": e.sources_set, "key": name}]
    e.L.fact(address, v, cites, "proposed", image=e.image_id, deps=[e.slice(key)])
    return address


def macro_value(row: Mapping[str, Any]) -> Any:
    if row["value"] is not None:
        return row["value"]
    return row["body"]


def emit_macros(e: Emitter) -> dict[str, int]:
    counts = {"sym": 0, "const": 0, "sym-left": 0}
    makefile = e.img.at(MAKEFILE)
    mk_lines = (e.img.root / makefile).read_bytes().decode(st.UTF8, "replace").splitlines() if (e.img.root / makefile).is_file() else []
    for key in sorted(k for k in e.an.groups if k.startswith(("macro:", "const:"))):
        row = e.an.groups[key]
        kind = key.split(":", 1)[0]
        name = row["name"]
        if row["file"] == "<command-line>":
            n = next((i for i, x in enumerate(mk_lines, 1) if re.search(rf"-D{re.escape(name)}\b", x) and not x.lstrip().startswith("#")), None)
            cites = [{"src": e.file(makefile), "line": n}] if n else [{"src": e.file(makefile), "key": f"-D{name}"}]
            origin = makefile
        else:
            cites = e.cites([(row["file"], row["line"])])
            origin = row["file"]
        if not cites:
            counts["sym-left"] += kind == "macro"
            e.L.unhome(f"binding.{NAME}", e.slug, "a macro defined outside the firmware tree", name)
            continue
        value = macro_value(row)
        if kind == "macro":
            v = {"name": name, "value": value, "origin": origin}
            e.L.fact(f"sym:{e.slug}:{st.esc(name)}", v, cites, "deterministic", image=e.image_id, deps=[e.slice(key)])
            counts["sym"] += 1
        else:
            v = {"name": name, "value": value, "from": origin}
            if isinstance(value, int) and row["body"] and row["body"] != str(value):
                v["expr"] = row["body"]
            e.L.fact(f"const:{e.slug}:{st.esc(name)}", v, cites, "deterministic", image=e.image_id, deps=[e.slice(key)])
            counts["const"] += 1
    return counts


def symbol_addresses(e: Emitter) -> dict[str, str]:
    names: dict[str, int] = {}
    for s in e.an.symbols:
        names[s.name] = names.get(s.name, 0) + 1
    out = {}
    for s in e.an.symbols:
        part = st.esc(s.name) if names[s.name] == 1 else f"{st.esc(s.name)}#{st.esc((s.file or 'global').removesuffix('.o'))}"
        out[s.ident] = f"symb:{e.slug}:{part}" + (f"!{s.nth}" if s.nth > 1 else "")
    return out


def unit_address(e: Emitter, path: str) -> str:
    return f"unit:{e.slug}:{st.esc(path)}"


def emit_code(e: Emitter) -> dict[str, int]:
    L, an = e.L, e.an
    counts: dict[str, int] = {}
    makefile = e.file(e.img.at(MAKEFILE))
    by_base = {}
    link_map = map_path(e.img).read_bytes().decode(st.UTF8, "replace") if e.map else ""
    for u in an.ex.units:
        a, base = unit_address(e, u["unit"]), u["unit"].rsplit("/", 1)[-1]
        if L.get(a):
            continue
        if e.map:
            L.fact(a, {"path": u["unit"], "linked": f"/{base}.o" in link_map}, [{"src": makefile, "key": "SRC_FILES"}, {"src": e.map, "key": f"{base}.o"}],
                   "deterministic", image=e.image_id, deps=[e.slice(f"unit:{u['unit']}"), e.map])
        else:
            L.gap(a, {"path": u["unit"]}, "the build left no link map to say whether it is linked", [makefile], image=e.image_id)
        by_base.setdefault(base, []).append(u["unit"])
        counts["unit"] = counts.get("unit", 0) + 1
    addresses = symbol_addresses(e)
    by_name: dict[str, str] = {}
    for s in an.symbols:
        a = addresses[s.ident]
        unit = by_base.get(s.file or s.obj or "", [])
        v = {"name": s.name, "type": s.type, "demangled": s.demangled if s.demangled != s.name else None, "addr": f"0x{s.addr:x}",
             "size": s.size, "section": s.section, "unit": unit_address(e, unit[0]) if len(unit) == 1 else None}
        L.fact(a, v, [{"src": e.elf, "key": s.name}], "deterministic", image=e.image_id, deps=[e.slice(f"symbol:{s.ident}")])
        counts["symb"] = counts.get("symb", 0) + 1
        by_name.setdefault(s.name, a)
        by_name.setdefault(short_name(s.demangled), a)
    for key, row in sorted((f"fn:{k}", r) for k, r in an.fn_table.items()):
        dep = e.slice(key)
        symb = by_name.get(row["name"])
        if symb is None:
            symb = f"symb:{e.slug}:{st.esc(row['name'])}"
            if L.get(symb) is None:
                L.fact(symb, {"name": row["name"], "type": "function", "unit": unit_address(e, row["unit"]) if L.get(unit_address(e, row["unit"])) else None,
                              "linked": False if an.symbols and not row["linked"] else None},
                       e.cites([(row["unit"], row["line"])]), "deterministic", image=e.image_id, deps=[dep])
                counts["symb"] = counts.get("symb", 0) + 1
        part = symb.split(":", 2)[2]
        seen: dict[str, int] = {}
        fns = [f"{row['unit']}#{row['name']}"]
        idents: dict[str, int] = {}
        for seq, r in enumerate(row["rows"]):
            cites = e.cites([r["origin"]], fns)
            premises: list[str] = []
            if r["kind"] == "regop":
                inst = instance_of(an.ex, r["type"], r["base"])
                reg = member_reg(r["member"])
                thing = f"{inst}.{reg}"
                n = seen[thing] = seen.get(thing, 0) + 1
                a = f"regop:{e.slug}:{part}>{st.esc(thing)}" + (f"!{n}" if n > 1 else "")
                periph = f"periph:{e.chip_name}:{st.esc(inst)}"
                reg_a = f"reg:{e.chip_name}:{st.esc(inst)}:{st.esc(reg)}"
                value, refs = r["value"], []
                target = address_of(e, r["expr"]) if value is None else None
                if target is not None:
                    value, refs = target
                    premises += refs
                v = {"in": symb, "on": f"NRF_{inst}->{r['member']}" if not r.get("via") else f"{r['via']}->{r['member']}", "type": r["type"],
                     "via": r.get("via"), "periph": periph if L.get(periph) else None, "reg": reg_a if L.get(reg_a) else None, "op": r["op"],
                     "value": value, "expr": r["expr"] if value is not None and r["expr"] != str(value) else
                     (r["expr"] if value is None else None), "refs": refs or None, "seq": seq}
                bits = field_for(e, reg_a, value) if L.get(reg_a) and r["op"] in ("=", "|=") else None
                if bits:
                    v["field"] = bits
                    premises.append(bits)
                if v["value"] is None:
                    v.pop("value")
            elif r["kind"] == "call":
                thing = r["callee"]
                n = seen[thing] = seen.get(thing, 0) + 1
                a = f"call:{e.slug}:{part}>{st.esc(thing)}" + (f"!{n}" if n > 1 else "")
                v = {"caller": symb, "callee": r["callee"], "args": r["args"], "seq": seq}
            else:
                thing = r["target"]
                n = seen[thing] = seen.get(thing, 0) + 1
                a = f"assign:{e.slug}:{part}>{st.esc(thing)}" + (f"!{n}" if n > 1 else "")
                v = {"in": symb, "target": r["target"], "value": r["value"] if r["value"] is not None else r["expr"],
                     "expr": r["expr"] if r["value"] is not None and r["expr"] != str(r["value"]) else None, "seq": seq}
            ident = row_ident(an, r, idents)
            L.fact(a, v, cites, "deterministic", image=e.image_id, deps=[e.slice(f"{key}>{ident}")], premises=premises or None)
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    for key in sorted(k for k in an.groups if k.startswith("data:")):
        r = an.groups[key]
        a = f"const:{e.slug}:{st.esc(r['name'])}"
        if L.get(a):
            a = f"{a}#{st.esc(r['unit'].rsplit('/', 1)[-1])}"
        cites = ([{"src": e.elf, "key": r["name"]}] if e.elf else []) + e.cites([r["origin"]])
        v = {"name": r["name"], "value": r["value"], "from": r["section"], "expr": r["init"] if r["init"] != str(r["value"]) else None}
        L.fact(a, v, cites, "deterministic", image=e.image_id, deps=[e.slice(key)])
        counts["data"] = counts.get("data", 0) + 1
    for key in sorted(k for k in an.groups if k.startswith("link:")):
        r = an.groups[key]
        what = key.split(":")[1]
        v = {"name": r["name"], "what": what, "state": "declared" if what == "region" else "allocated", "addr": f"0x{r['addr']:x}",
             "size": r["size"]}
        src = e.map if what == "region" else e.elf
        if src is None:
            continue
        cite = {"src": src, "line": r["line"]} if what == "region" else {"src": src, "key": r["name"]}
        L.fact(L.unused(f"link:{e.slug}:{st.esc(r['name'])}"), v, [cite], "deterministic", image=e.image_id, deps=[e.slice(key)])
        counts["link"] = counts.get("link", 0) + 1
    return counts


def sdk_version(img: Image) -> str | None:
    p = img.root / img.sdk() / RELEASE_NOTES
    if not p.is_file():
        return None
    m = SDK_VERSION.search(p.read_bytes()[:400].decode(st.UTF8, "replace"))
    return m.group(1) if m else None


def identity(e: Emitter, image: Mapping[str, Any]) -> dict:
    img, an = e.img, e.an
    sdk_files = [[p, (e.L.sources.get(f"src:fw:{sid_text(p)}") or {}).get("version")] for p in an.inputs if p.startswith(img.sdk() + "/")]
    platform = {"name": "nRF5 SDK", "version": sdk_version(img), "root": e.fw, "path": img.sdk(), "inputs": st.digest(st.canon(sdk_files))}
    defines = sorted(x for x in shlex.split(img.make.get("CFLAGS", img.target)) if x.startswith("-D"))
    return {"image": image["name"], "binding": NAME, "platform": platform, "toolchain": {"name": f"{PREFIX}-gcc", "version": an.tool},
            "recipe": image.get("recipe") or {"by": "project", "steps": [f"make {img.target}"]}, "makefile": img.at(MAKEFILE),
            "target": img.target, "defines": defines}


def image_spec(image: Mapping[str, Any]) -> dict:
    outputs = str(image.get("outputs") or "")
    spec = dict(image)
    spec.setdefault("dir", image["name"])
    if outputs and "output_dir" not in spec:
        spec["output_dir"] = Path(outputs).name
    make = dict(spec.get("make") or {})
    make.setdefault("OUTPUT_DIRECTORY", spec.get("output_dir") or DEFAULT_OUTPUT)
    spec["make"] = make
    return spec


def cover(e: Emitter, counts: Mapping[str, int]) -> None:
    an, ex = e.an, e.an.ex
    held = lambda *groups: sum(1 for k in an.groups if k.startswith(groups))
    for unit in ex.failed:
        e.L.unhome(f"binding.{NAME}", e.slug, "a unit that did not preprocess: its macros and functions are not read", unit)
    project = [m for m in ex.macros.values() if project_file(an.img, m.file)]
    unread = {"units that did not preprocess": len(ex.failed)}
    sym_left = {**unread, "config macros defined outside the firmware tree": counts["sym-left"]}
    const_left = {**unread, "macros that take arguments": sum(m.params is not None for m in project),
                  "macros with no body": sum(not m.body and m.params is None for m in project),
                  "macros of the SDK and the toolchain": len(ex.macros) - len(project), "enumerators": len(ex.enums)}
    for kind, sources, records, left in (("sym", [e.config_set], held("macro:"), sym_left),
                                         ("const", [e.sources_set], held("const:", "data:"), const_left),
                                         ("unit", [e.sources_set], len(ex.units), None), ("symb", [e.elf], len(an.symbols), None),
                                         ("link", [e.map, e.elf], held("link:"), None)):
        if all(sources):
            e.L.cover(kind, e.image_id, sources, records, left)
        else:
            e.L.unhome(f"binding.{NAME}", e.slug, f"no {kind} is covered: the build left no {'link map' if e.elf else 'ELF'}")
    for kind in ("regop", "call", "assign"):
        e.L.read(kind, e.image_id, sum(r["kind"] == kind for row in an.fn_table.values() for r in row["rows"]))


def read(ctx: Any, image: Mapping[str, Any]) -> dict:
    fw = str((ctx.request.get("hardware") or {}).get("fw_root") or FW)
    root = Path(ctx.roots[fw])
    img = load_image(root, image["name"], image_spec(image), ctx.roots)
    an = cached_analysis(img)
    e = Emitter(ctx, img, an, fw)
    e.sources()
    counts = {}
    if e.chip:
        counts.update(emit_pins(e))
        counts.update(emit_clocks(e))
        counts.update(emit_buses(e))
    counts.update(emit_macros(e))
    counts.update(emit_code(e))
    cover(e, counts)
    return {"identity": identity(e, image), "built": bool(e.elf), "outputs": [x for x in (e.elf, e.map) if x]}


def image_of(request: Mapping[str, Any], name: str) -> Mapping[str, Any] | None:
    return next((i for i in request.get("images") or [] if i.get("name") == name and i.get("binding") == NAME), None)


FROM_SOURCE = ("macro:", "const:")          # the groups the sources alone decide; the others need the linked image too


def source_versions(sources: Iterable[Mapping[str, Any]], roots: Mapping[str, Path], request: Mapping[str, Any]) -> dict[str, str | None]:
    """The slices and tools of each image as they are now, from one analysis of it, set up as the build of the store was."""
    fw = str((request.get("hardware") or {}).get("fw_root") or FW)
    by_image: dict[str, list[Mapping[str, Any]]] = {}
    for s in sources:
        by_image.setdefault(str(s["id"]).split(":", 3)[2], []).append(s)
    out: dict[str, str | None] = {}
    for name, rows in sorted(by_image.items()):
        image = image_of(request, name)
        if image is None or fw not in roots:
            continue
        try:
            img = load_image(Path(roots[fw]), name, image_spec(image), roots)
            an = cached_analysis(img)
        except (OSError, ValueError):
            continue
        if img.bin is None:
            continue
        linked = elf_path(img).is_file()
        for s in rows:
            key = str(s.get("key"))
            if s["kind"] == "tool":
                out[s["id"]] = st.digest(an.tool)
            elif linked or key.startswith(FROM_SOURCE):
                out[s["id"]] = group_version(group_content(an, key))
    return out


ADDR_OF = re.compile(r"&\s*\(\s*\(\s*(NRF_\w+_Type)\s*\*\s*\)\s*(0x[0-9A-Fa-f]+)[uUlL]*\s*\)\s*->\s*"
                     r"([A-Za-z_]\w*(?:\s*\[\s*\d+\s*\])?(?:\s*\.\s*[A-Za-z_]\w*(?:\s*\[\s*\d+\s*\])?)*)\s*\)?\s*$")


def address_of(e: Emitter, expr: str) -> tuple[int, list[str]] | None:
    m = ADDR_OF.search(expr)
    if not m:
        return None
    inst = instance_of(e.an.ex, m.group(1), int(m.group(2), 16))
    reg_a = f"reg:{e.chip_name}:{st.esc(inst)}:{st.esc(member_reg(m.group(3)))}"
    reg = e.L.get(reg_a)
    if reg is None or reg["status"] != "held":
        return None
    return int(m.group(2), 16) + int(reg["v"]["offset"], 16), [reg_a]


def field_for(e: Emitter, reg_a: str, value: Any) -> str | None:
    if not isinstance(value, int) or value <= 0:
        return None
    hits = [f["a"] for f in fields_of(e, reg_a)
            if value & ~(((1 << f["v"]["width"]) - 1) << f["v"]["lsb"]) & MASK32 == 0]
    return hits[0] if len(hits) == 1 else None


def top_inits(u: Unit, clean: str, starts: list[int]) -> list[tuple[str, tuple[str, int], str]]:
    out = []
    depth, last = 0, 0
    opaque: list[bool] = []
    n = len(clean)
    i = 0
    while i < n:
        c = clean[i]
        if c == "{":
            scope = depth == 0 and bool(SCOPE_OPENERS.search(clean[last:i].strip()))
            opaque.append(scope)
            if not scope:
                depth += 1
            last = i + 1
        elif c == "}":
            if opaque and not opaque.pop():
                depth = max(0, depth - 1)
            last = i + 1
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth = max(0, depth - 1)
        elif c == ";" and depth == 0:
            last = i + 1
        elif c == "=" and depth == 0 and clean[i + 1:i + 2] != "=" and clean[i - 1:i] not in ("=", "!", "<", ">", "+", "-", "*", "/", "%",
                                                                                              "&", "|", "^"):
            m = re.search(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$", clean[max(last, i - 200):i])
            end = statement_end(clean, i + 1, n)
            if m and clean[end:end + 1] == ";":
                out.append((m.group(1), origin_at(u, starts, max(last, i - 200) + m.start()), norm(clean[i + 1:end])))
            i = end
            last = end + 1
        i += 1
    return out


ELEMENT_SIZES = (1, 2, 4, 8)
DATA_LIMIT = 1024


def data_objects(img: Image, ex: Extract, symbols: list[Symbol], sections: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    by_name = {s["name"]: s for s in sections}
    try:
        blob = elf_path(img).read_bytes()
    except OSError:
        return out
    for s in symbols:
        sec = by_name.get(s.section)
        init = ex.inits.get(s.name)
        if s.type != "object" or init is None or sec is None or not s.section.startswith((".data", ".rodata")) or not 0 < s.size <= DATA_LIMIT:
            continue
        text = init["init"]
        if re.search(r"\.\s*[A-Za-z_]\w*\s*=", text) or "{" in text[1:]:
            continue
        if text.startswith("{"):
            members = [m for m in split_args(text[1:-1] if text.endswith("}") else text[1:]) if m]
            elem = s.size // len(members) if members and s.size % len(members) == 0 else None
        else:
            elem = s.size
        if elem not in ELEMENT_SIZES:
            continue
        start = sec["offset"] + s.addr - sec["addr"]
        raw = blob[start:start + s.size]
        values = [int.from_bytes(raw[k:k + elem], "little") for k in range(0, len(raw), elem)]
        out[s.name] = {**init, "section": s.section, "addr": s.addr, "size": s.size, "element": elem,
                       "value": values if text.startswith("{") else values[0]}
    return out


def relocated(img: Image, path: str) -> str | None:
    if not os.path.isabs(path) or img.build is None:
        return None
    if img.at(".") == ".":
        return None
    marker = f"/{img.at('.')}/"
    for at in sorted({path.find(marker), path.rfind(marker)} - {-1}):
        rest = path[at + len(marker):]
        if (img.path / rest).is_file():
            return img.rel(str(img.path / rest))
    return None


def row_ident(an: Analysis, r: Mapping[str, Any], seen: dict[str, int]) -> str:
    if r["kind"] == "regop":
        thing = f"{instance_of(an.ex, r['type'], r['base'])}.{member_reg(r['member'])}"
    else:
        thing = r["callee"] if r["kind"] == "call" else r["target"]
    n = seen[thing] = seen.get(thing, 0) + 1
    return f"{r['kind']}:{thing}" + (f"!{n}" if n > 1 else "")


CLOCK_TYPE = "NRF_CLOCK_Type"
ENABLE = "ENABLE"
TASK_START = re.compile(r"^Start (\w+)\b")
ACRONYM = re.compile(r"\(([A-Za-z0-9_]+)\)\s*$")
NO_GATE = "no-peripheral-clock-gate"
NO_GATE_REASON = "the chip has no peripheral clock gate, by its silicon trait: no per-peripheral clock is selected or enabled"


def config_writes(ex: Extract, events: list[Event]) -> dict[str, list]:
    out: dict[str, list] = {}
    for ev in events:
        d = ev.data
        if ev.kind in ("speed", "supply"):
            key = f"speed:{d['inst']}" if ev.kind == "speed" else "supply:POWER"
            out.setdefault(key, []).append({"fn": ev.fn, "member": "FREQUENCY" if ev.kind == "speed" else "DCDCEN", "value": d["value"],
                                            "basis": d["basis"], "origin": list(ev.origins[-1])})
            continue
        if ev.kind != "write":
            continue
        inst = instance_of(ex, d["type"], d["base"])
        if d["member"] == "FREQUENCY" and BUS_TYPE.match(d["type"]) or d["type"] == POWER_TYPE and d["member"] == "DCDCEN":
            out.setdefault(f"{'speed' if d['member'] == 'FREQUENCY' else 'supply'}:{inst}", []).append(
                {"fn": ev.fn, "member": d["member"], "value": d["value"] if d["op"] == "=" else None, "basis": "read", "origin": list(ev.origins[-1])})
            continue
        if d["value"] is None or d["op"] != "=":
            continue
        if d["type"] == CLOCK_TYPE:
            key = f"clock:{inst}"
        elif d["member"] == ENABLE:
            key = f"periph:{inst}"
        else:
            continue
        out.setdefault(key, []).append({"fn": ev.fn, "member": d["member"], "value": d["value"], "origin": list(ev.origins[-1])})
    return out


def last_per_function(rows: list[dict]) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for r in rows:
        out[(r["fn"], r["member"])] = r
    return out


def record_of(e: Emitter, fact: Mapping[str, Any]) -> dict:
    mark = fact.get("imported") or {}
    src = e.L.sources.get(mark.get("src") or "")
    if not src or not mark.get("key"):
        return {}
    if not hasattr(e, "records"):
        e.records = {}
    if src["id"] not in e.records:
        base = e.ctx.roots.get(src.get("root") or "")
        rows: dict[str, dict] = {}
        path = Path(base) / src["path"] if base else None
        if path is not None and path.is_file():
            for line in path.read_bytes().decode(st.UTF8, "replace").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    rows[str(rec.get("id"))] = rec
        e.records[src["id"]] = rows
    return e.records[src["id"]].get(mark["key"]) or {}


def clocks_of(e: Emitter) -> list[dict]:
    return [f for f in e.L.facts.values() if f["kind"] == "clk" and f["status"] == "held" and f["v"].get("chip") == e.chip]


def clock_choices(e: Emitter, inst: str, member: str, value: int) -> list[tuple[str, str, list[str]]]:
    out = []
    reg = member_reg(member)
    reg_a = f"reg:{e.chip_name}:{st.esc(inst)}:{st.esc(reg)}"
    parents = [c for c in clocks_of(e) if c["v"].get("role") == "clock"]
    for f in fields_of(e, reg_a):
        key = f"{inst}.{reg}.{f['v']['name']}"
        for parent in parents:
            if not any(c.get("key") == key for c in parent.get("cites") or []):
                continue
            selected = (value >> f["v"]["lsb"]) & ((1 << f["v"]["width"]) - 1)
            text = str((record_of(e, f).get("enum") or {}).get(str(selected)) or "")
            m = ACRONYM.search(text)
            source = f"clk:{e.chip_name}:{st.esc(m.group(1))}" if m else None
            if source in (parent["v"].get("sources") or []):
                out.append((parent["a"], source, [f["a"], source]))
    if member.startswith("TASKS_") and value == 1 and e.L.get(reg_a):
        m = TASK_START.match(str(record_of(e, e.L.get(reg_a)).get("desc") or ""))
        for parent in parents if m else []:
            source = f"clk:{e.chip_name}:{st.esc(m.group(1))}"
            if source in (parent["v"].get("sources") or []):
                out.append((parent["a"], source, [reg_a, source]))
    return out


def decided(cands: list[tuple[Any, list, str]]) -> tuple[str, Any, list]:
    values = sorted({c[0] for c in cands}, key=str)
    origins = [o for c in cands for o in c[1]]
    if len(values) > 1:
        said = "; ".join(f"{v} in {', '.join(sorted({c[2].split('#')[-1] for c in cands if c[0] == v}))}" for v in values)
        return "gap", f"set to {said}: the reader does not follow calls, so which one holds last is not read", origins
    return "held", values[0], origins


def emit_clocks(e: Emitter) -> dict[str, int]:
    L, an = e.L, e.an
    counts: dict[str, int] = {}
    trait = f"trait:{e.chip_name}:{NO_GATE}"
    for key in sorted(k for k in an.groups if k.startswith(("clock:", "periph:"))):
        dep = e.slice(key)
        inst = key.split(":", 1)[1]
        rows = last_per_function(an.groups[key])
        if key.startswith("clock:"):
            chosen: dict[str, list] = {}
            for (fn, member), r in sorted(rows.items()):
                for parent, source, premises in clock_choices(e, inst, member, r["value"]):
                    chosen.setdefault(parent, []).append((source, [r["origin"]], fn, premises))
            for parent, cands in sorted(chosen.items()):
                state, value, origins = decided([(c[0], c[1], c[2]) for c in cands])
                name = parent.split(":", 2)[2]
                fns = sorted({c[2] for c in cands})
                premises = sorted({p for c in cands for p in c[3] if c[0] == value}) if state == "held" else []
                for setting in ("source", "frequency"):
                    a = f"use:{e.slug}:clock:{name}#{setting}"
                    v = {"aspect": "clock", "subject": parent, "setting": setting, "basis": "read", "how": HOW}
                    quantity = (L.get(value) or {}).get("v", {}).get("frequency") if state == "held" else None
                    if state == "gap" or (setting == "frequency" and quantity is None):
                        L.gap(a, v, value if state == "gap" else "the selected source has no frequency among the silicon facts", [dep],
                              image=e.image_id)
                        counts["clock-gap"] = counts.get("clock-gap", 0) + 1
                        continue
                    if setting == "source":
                        v["value"] = value
                    else:
                        v["quantity"] = quantity
                    L.fact(a, v, e.cites(origins, fns), "deterministic", image=e.image_id, deps=[dep], premises=premises)
                    counts["clock"] = counts.get("clock", 0) + 1
                fed = [r for (_, member), r in rows.items() if state == "held" and str(value).endswith("XO")
                       and any(c[0] == parent for c in clock_choices(e, inst, member, r["value"]))]
                modes = {"bypass" if any(f["v"]["name"] == "EXTERNAL" and r["value"] >> f["v"]["lsb"] & 1
                                         for f in fields_of(e, f"reg:{e.chip_name}:{st.esc(inst)}:{r['member']}")) else "crystal" for r in fed}
                if len(modes) == 1:
                    L.fact(f"use:{e.slug}:clock:{name}#mode", {"aspect": "clock", "subject": parent, "setting": "mode", "basis": "read", "how": HOW,
                           "value": modes.pop()}, e.cites(origins, fns), "deterministic", image=e.image_id, deps=[dep], premises=premises)
            continue
        periph = f"periph:{e.chip_name}:{st.esc(inst)}"
        reg_a = f"reg:{e.chip_name}:{st.esc(inst)}:{ENABLE}"
        if L.get(periph) is None:
            L.unhome(f"binding.{NAME}", e.slug, "an ENABLE write to a peripheral the silicon facts do not hold", inst)
            continue
        fields = [f for f in fields_of(e, reg_a) if "Disabled" in (f["v"].get("values") or {})]
        if len(fields) != 1:
            L.gap(f"use:{e.slug}:periph:{st.esc(inst)}#enabled", {"aspect": "periph", "subject": periph, "setting": "enabled", "basis": "read",
                  "how": HOW}, "ENABLE is written, but the silicon facts do not say which value of it means disabled", [dep], image=e.image_id)
            continue
        f = fields[0]
        mask = ((1 << f["v"]["width"]) - 1)
        cands = [((r["value"] >> f["v"]["lsb"]) & mask != f["v"]["values"]["Disabled"], [r["origin"]], fn)
                 for (fn, member), r in sorted(rows.items())]
        state, value, origins = decided(cands)
        a = f"use:{e.slug}:periph:{st.esc(inst)}#enabled"
        v = {"aspect": "periph", "subject": periph, "setting": "enabled", "basis": "read", "how": HOW}
        if state == "gap":
            L.gap(a, v, value, [dep], image=e.image_id)
        else:
            L.fact(a, {**v, "value": value}, e.cites(origins, sorted({c[2] for c in cands})), "deterministic", image=e.image_id,
                   deps=[dep], premises=[f["a"]])
        counts["periph"] = counts.get("periph", 0) + 1
        a = f"use:{e.slug}:periph:{st.esc(inst)}#clock"
        v = {"aspect": "periph", "subject": periph, "setting": "clock", "basis": "read", "how": HOW}
        if L.get(trait) is not None:
            L.na(a, v, NO_GATE_REASON, [trait], image=e.image_id, deps=[dep])
        else:
            L.gap(a, v, "no write the reader read selects this peripheral's clock", [dep], image=e.image_id)
    return counts


def emit_buses(e: Emitter) -> dict[str, int]:
    """The clock each SPI and I2C master is set to, and whether the DC/DC converter is on: absent when every unit was read and none writes it."""
    L, an = e.L, e.an
    counts = {"speed": 0, "supply": 0}
    for key in sorted(k for k in an.groups if k.startswith(("speed:", "supply:"))):
        what, inst = key.split(":", 1)
        subject = f"periph:{e.chip_name}:{st.esc(inst)}"
        setting = "speed" if what == "speed" else "mode"
        if L.get(subject) is None:
            continue
        member = "FREQUENCY" if what == "speed" else "DCDCEN"
        named = {v: name for f in fields_of(e, f"reg:{e.chip_name}:{st.esc(inst)}:{member}") for name, v in (f["v"].get("values") or {}).items()}
        cands, unread = [], []
        for r in last_per_function(an.groups[key]).values():
            m = RATE_NAME.match(named.get(r["value"], "")) if what == "speed" else None
            value = f"{int(m[2]) * (1000 if m[1] == 'K' else 1000000)} Hz" if m else (
                "dc-dc" if r["value"] else "ldo") if what == "supply" and r["value"] is not None else None
            cands.append((value, [r["origin"]], r["fn"])) if value else unread.append(r["fn"].split("#")[-1])
        basis = "read" if all(r["basis"] == "read" for r in an.groups[key]) else "inferred"
        a, dep = f"use:{e.slug}:periph:{st.esc(inst)}#{setting}", e.slice(key)
        v = {"aspect": "periph", "subject": subject, "setting": setting, "basis": basis, "how": HOW}
        state, value, origins = decided(cands) if cands else ("gap", "", [])
        if unread or state == "gap":
            L.gap(a, v, f"{', '.join(sorted(set(unread)))} writes a {member} the reader does not resolve" if unread else value, [dep], image=e.image_id)
            continue
        v.update({"quantity": st.quantity(value)} if what == "speed" else {"value": value})
        L.fact(a, v, e.cites(origins, sorted({c[2] for c in cands})), "deterministic" if basis == "read" else "proposed", image=e.image_id, deps=[dep])
        counts[what] += 1
    power = f"periph:{e.chip_name}:POWER"
    if L.get(f"reg:{e.chip_name}:POWER:DCDCEN") and L.get(power) and L.get(f"use:{e.slug}:periph:POWER#mode") is None:
        v = {"aspect": "periph", "subject": power, "setting": "mode", "basis": "read", "how": HOW}
        if an.ex.failed:
            L.gap(f"use:{e.slug}:periph:POWER#mode", v, f"{len(an.ex.failed)} units were not read, {an.ex.failed[0]} first, and one of them may write it",
                  [e.sources_set], image=e.image_id)
        else:
            L.absent(f"use:{e.slug}:periph:POWER#mode", v, [e.sources_set], image=e.image_id)
    return counts


def fields_of(e: Emitter, reg_a: str) -> list[dict]:
    if not hasattr(e, "fields"):
        e.fields = {}
        for f in e.L.facts.values():
            if f["kind"] == "field" and f["status"] == "held":
                e.fields.setdefault(f["v"]["reg"], []).append(f)
    return e.fields.get(reg_a, [])
