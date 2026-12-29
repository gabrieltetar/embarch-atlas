from __future__ import annotations

import bisect
import itertools
import posixpath
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .. import emulate
from .. import clockmath
from .. import store as st
from ..ledger import code_hash, file_hash

NAME = "cmsis"
VERSION = "0.1.0"
PLANES = ("binding", "code")

FW_ROOT = "fw"
BUILD_ROOT = "build"
OBJECTS = "objects.list"
MAKEFILE = "makefile"
SUBDIR = "subdir.mk"
TOOLCHAIN = re.compile(r"^#\s*Toolchain:\s*(.+?)\s*$", re.M)
ARTIFACT = re.compile(r"^BUILD_ARTIFACT_NAME\s*:=\s*(\S+)", re.M)
LINKER = re.compile(r"-T\"?([^\"\s]+)\"?")
DEFINE = re.compile(r"(?<!\S)-D([A-Za-z_]\w*)(?:=(\S+))?")
INCLUDE = re.compile(r"(?<!\S)-I\"?([^\"\s]+)\"?")
PATTERN_RULE = re.compile(r"^(\S+)/%\.o\b[^:\n]*:\s*\.\./(\S+)/%\.(\w+)\b", re.M)
FILE_RULE = re.compile(r"^([^%:\s]+\.o)(?:[ \t]+[^%:\s]+)*:[ \t]+\.\./[^%\n]*$", re.M)          # a file with settings of its own
LIST_VAR = re.compile(r"^(\w+)\s*\+=\s*\\\n((?:[^\n]*\\\n)*[^\n]*)", re.M)
PROJECT_NAME = re.compile(r"<name>([^<]+)</name>")
FUNC_HEAD = re.compile(r"^([0-9a-f]{8}) <(.+)>:$")
CALL_TARGET = re.compile(r"^([0-9a-f]+) <([^>+]+)>$")
SOURCE_ROLES = {".c": "tu", ".cpp": "tu", ".cc": "tu", ".cxx": "tu", ".s": "tu", ".S": "tu", ".h": "header", ".hpp": "header",
                ".ld": "linker", ".cproject": "project", ".project": "project"}
LANG = {".c": "c", ".cpp": "c++", ".cc": "c++", ".cxx": "c++", ".s": "asm", ".S": "asm"}
PROJECT_FILES = (".cproject", ".project")
SYMBOL_TYPES = {0: "symbol", 1: "object", 2: "function", 5: "object", 6: "object"}
ABSOLUTE = 0xFFF1
STATEMENTS = ("regop", "assign", "guard", "call")
NO_SOURCE = "the object is linked, but the source it is made from is not found in the firmware tree"
CODE_SECTION = re.compile(r"^\.text\.(.+)$")
DATA_SECTION = re.compile(r"^\.(?:rodata|data|bss)\.(.+)$")
SKIP_SECTION = re.compile(r"^\.(?:group|debug|comment|ARM|stab)")
MAP_SECTION = re.compile(r"^ (\.\S+)(?:\s+(0x[0-9a-f]+)\s+(0x[0-9a-f]+)\s+(\S.*))?$")
UNPLACED = re.compile(r"\.(debug|zdebug|comment|group|stab|note\.GNU-stack|ARM\.attributes|line\b|gnu\.lto)")   # not in memory: listed from address 0, over the code
MAP_PLACED = re.compile(r"^\s+(0x[0-9a-f]+)\s+(0x[0-9a-f]+)\s+(\S.*)$")
MAP_SYMBOL = re.compile(r"^\s+(0x[0-9a-f]+)\s+([A-Za-z_$.][\w$.]*)\s*$")
MAP_REGION = re.compile(r"^(\S+)\s+(0x[0-9a-f]+)\s+(0x[0-9a-f]+)(?:\s+(\S+))?\s*$")
MANGLED = re.compile(r"^_Z")
CALL_OPS = ("bl", "blx")
MAX_SECTION = 16


def digest_rows(rows: Iterable[Iterable[str]]) -> str:
    return st.digest(st.canon(sorted([list(r) for r in rows])))


def read_text(path: Path) -> str:
    return Path(path).read_bytes().decode(st.UTF8, "replace").replace("\r\n", "\n")


def hex_text(n: int) -> str:
    return f"0x{n:x}"


def demangle(name: str) -> str | None:
    if not MANGLED.match(name):
        return None
    i, parts = 2, []
    nested = name[i:i + 1] == "N"
    if nested:
        i += 1
        while name[i:i + 1] in ("K", "V", "r"):
            i += 1
    while i < len(name):
        if name[i:i + 2] in ("C1", "C2", "C3") and parts:
            parts.append(parts[-1])
            i += 2
        elif name[i:i + 2] in ("D0", "D1", "D2") and parts:
            parts.append("~" + parts[-1])
            i += 2
        elif name[i].isdigit():
            m = re.match(r"\d+", name[i:])
            n = int(m.group(0))
            i += len(m.group(0))
            parts.append(name[i:i + n])
            i += n
        else:
            break
        if not nested:
            break
    return "::".join(parts) if parts else None


@dataclass
class Unit:
    src: str
    obj: str
    lang: str
    flags: str
    deps: list[str] = field(default_factory=list)
    external: int = 0

    @property
    def defines(self) -> list[tuple[str, str | None]]:
        return [(m.group(1), m.group(2)) for m in DEFINE.finditer(self.flags)]

    @property
    def includes(self) -> list[str]:
        return [m.group(1) for m in INCLUDE.finditer(self.flags)]


class Tree:
    def __init__(self, root: Path, exclude: tuple[str, ...]):
        self.root = Path(root)
        self.by_lower: dict[str, str] = {}
        for p in sorted(self.root.rglob("*")):
            if p.is_file():
                rel = p.relative_to(self.root).as_posix()
                if not rel.startswith(exclude):
                    self.by_lower.setdefault(rel.lower(), rel)

    def resolve(self, text: str) -> str | None:
        text = text.replace("\\", "/")
        if text.startswith("../"):
            rel = posixpath.normpath("build/" + text)
            return self.by_lower.get(rel.lower())
        parts = [p for p in text.split("/") if p and not p.endswith(":")]
        for k in range(len(parts)):
            found = self.by_lower.get(posixpath.normpath("/".join(parts[k:])).lower())
            if found:
                return found
        return None


class Build:
    def __init__(self, folder: Path, tree: Tree):
        self.folder = Path(folder)
        self.tree = tree
        makefile = read_text(self.folder / MAKEFILE)
        self.toolchain = (TOOLCHAIN.search(makefile) or [None, "unknown toolchain"])[1]
        self.artifact = (ARTIFACT.search(makefile) or [None, None])[1]
        linker = LINKER.search(makefile)
        self.linker = tree.resolve(linker.group(1)) if linker else None
        self.rules: dict[tuple[str, str], str] = {}
        self.own_rules: dict[str, str] = {}
        sources: dict[str, str] = {}
        self.subdirs = sorted(p.relative_to(self.folder).as_posix() for p in self.folder.rglob(SUBDIR))
        for rel in self.subdirs:
            text = read_text(self.folder / rel)
            for m in PATTERN_RULE.finditer(text):
                recipe = text[m.end():].split("\n", 2)[1] if "\n" in text[m.end():] else ""
                self.rules[(m.group(1), m.group(3))] = recipe.strip()
            for m in FILE_RULE.finditer(text):
                self.own_rules[posixpath.normpath(m.group(1))] = text[m.end() + 1:].split("\n", 1)[0].strip()
            for m in LIST_VAR.finditer(text):
                if m.group(1).endswith("_SRCS"):
                    for item in m.group(2).replace("\\\n", " ").split():
                        if item.startswith("../"):
                            sources[posixpath.splitext(item[3:])[0]] = item
        self.units: list[Unit] = []
        self.unread: list[str] = []         # objects of the link whose source is not in the firmware tree
        for line in read_text(self.folder / OBJECTS).splitlines():
            obj = line.strip().strip('"')
            if not obj:
                continue
            obj = obj[2:] if obj.startswith("./") else obj
            stem = posixpath.splitext(obj)[0]
            src_text = sources.get(stem)
            src = tree.resolve(src_text) if src_text else None
            if src is None:
                self.unread.append(obj)
                continue
            ext = posixpath.splitext(src)[1]
            flags = self.own_rules.get(obj) or self.rules.get((posixpath.dirname(obj), ext.lstrip(".")), "")
            unit = Unit(src, obj, LANG.get(ext, "other"), flags)
            dep = self.folder / (stem + ".d")
            if dep.is_file():
                unit.deps, unit.external = self.read_deps(dep, src)
            else:
                unit.deps = [src]
            self.units.append(unit)
        self.units.sort(key=lambda u: u.src)

    def read_deps(self, path: Path, src: str) -> tuple[list[str], int]:
        text = read_text(path).replace("\\\n", " ")
        first = text.split("\n", 1)[0]
        _, _, rest = first.partition(": ")
        out, external = [src], 0
        for token in rest.split():
            found = self.tree.resolve(token)
            if found is None:
                external += 1
            elif found not in out:
                out.append(found)
        return out, external


@dataclass
class Symbol:
    name: str
    addr: int
    size: int
    kind: str
    bind: int
    section: str


class Elf:
    def __init__(self, path: Path):
        data = Path(path).read_bytes()
        if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 1:
            raise ValueError(f"{path} is not a 32-bit little-endian ELF")
        self.data = data
        shoff, = struct.unpack_from("<I", data, 0x20)
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x2E)
        raw = [struct.unpack_from("<IIIIIIIIII", data, shoff + k * shentsize) for k in range(shnum)]
        names = raw[shstrndx]
        self.sections = []
        for r in raw:
            self.sections.append({"name": self._str(names[4], r[0]), "type": r[1], "flags": r[2], "addr": r[3], "offset": r[4],
                                  "size": r[5], "link": r[6], "entsize": r[9]})
        self.symbols: list[Symbol] = []
        for s in self.sections:
            if s["type"] != 2:
                continue
            strtab = self.sections[s["link"]]
            for k in range(s["size"] // 16):
                name_off, value, size, info, _, shndx = struct.unpack_from("<IIIBBH", data, s["offset"] + 16 * k)
                kind, bind = info & 0xF, info >> 4
                name = self._str(strtab["offset"], name_off)
                section = self.sections[shndx]["name"] if 0 < shndx < len(self.sections) else "*ABS*" if shndx == ABSOLUTE else ""
                self.symbols.append(Symbol(name, value & ~1 if kind == 2 else value, size, SYMBOL_TYPES.get(kind, "other"),
                                           bind, section))

    def _str(self, base: int, off: int) -> str:
        end = self.data.index(b"\0", base + off)
        return self.data[base + off:end].decode(st.UTF8, "replace")

    def word(self, addr: int, size: int = 4) -> int | None:
        for s in self.sections:
            if s["type"] == 1 and s["flags"] & 2 and not s["flags"] & 1 and s["addr"] <= addr and addr + size <= s["addr"] + s["size"]:
                return int.from_bytes(self.data[s["offset"] + addr - s["addr"]:s["offset"] + addr - s["addr"] + size], "little")
        return None

    def loaded(self) -> list[dict]:
        return [s for s in self.sections if s["flags"] & 2 and s["size"]]


@dataclass
class Placed:
    name: str
    addr: int
    size: int
    obj: str


class LinkMap:
    def __init__(self, path: Path):
        text = read_text(path)
        discarded, _, rest = text.partition("\nMemory Configuration")
        memory, _, layout = rest.partition("\nLinker script and memory map")
        self.discarded = self._sections(discarded.partition("Discarded input sections")[2])
        self.placed = [p for p in self._sections(layout) if p.size and not UNPLACED.match(p.name)]
        self.placed.sort(key=lambda p: (p.addr, p.size))
        self.starts = [p.addr for p in self.placed]
        self.ends = list(itertools.accumulate((p.addr + p.size for p in self.placed), max))      # nothing up to k reaches further
        self.regions = []
        for line in memory.splitlines():
            m = MAP_REGION.match(line)
            if m and m.group(1) not in ("Name", "*default*"):
                self.regions.append({"name": m.group(1), "addr": int(m.group(2), 16), "size": int(m.group(3), 16), "attrs": m.group(4) or ""})

    @staticmethod
    def _sections(text: str) -> list[Placed]:
        out, pending = [], None
        for line in text.splitlines():
            m = MAP_SECTION.match(line)
            if m:
                pending = m.group(1)
                if m.group(2):
                    out.append(Placed(pending, int(m.group(2), 16), int(m.group(3), 16), m.group(4).strip()))
                    pending = None
                continue
            m = MAP_PLACED.match(line)
            if m and pending:
                out.append(Placed(pending, int(m.group(1), 16), int(m.group(2), 16), m.group(3).strip()))
            pending = None
        return out

    def at(self, addr: int) -> Placed | None:
        k = bisect.bisect_right(self.starts, addr) - 1
        while k >= 0 and self.ends[k] > addr:
            p = self.placed[k]
            if addr < p.addr + p.size:
                return p
            k -= 1
        return None


@dataclass
class Call:
    pc: int
    target: int
    callee: str
    line_text: str | None


@dataclass
class Function:
    addr: int
    name: str
    calls: list[Call] = field(default_factory=list)


def read_listing(path: Path) -> dict[int, Function]:
    out: dict[int, Function] = {}
    current, source = None, None
    in_text = False
    for line in read_text(path).splitlines():
        if line.startswith("Disassembly of section"):
            in_text = line.strip().rstrip(":").endswith(".text")
            current = None
            continue
        if not in_text:
            continue
        m = FUNC_HEAD.match(line)
        if m:
            current = Function(int(m.group(1), 16), m.group(2))
            out[current.addr] = current
            source = None
            continue
        if current is None or not line.strip():
            continue
        parts = line.split("\t")
        head = parts[0].strip()
        if len(parts) >= 3 and head.endswith(":") and re.fullmatch(r"[0-9a-f]+", head[:-1]):
            op = parts[2].strip()
            if op.split(".")[0] in CALL_OPS and len(parts) > 3:
                t = CALL_TARGET.match(parts[3].split(";")[0].strip())
                if t:
                    current.calls.append(Call(int(head[:-1], 16), int(t.group(1), 16), t.group(2), source))
            continue
        source = " ".join(line.split())
    return out


REG_OPS = {"MODIFY_REG": "modify", "SET_BIT": "set", "CLEAR_BIT": "clear", "WRITE_REG": "write", "CLEAR_REG": "write",
           "READ_REG": "read", "READ_BIT": "read"}
NVIC_CALLS = {"NVIC_EnableIRQ": "enable", "NVIC_DisableIRQ": "disable", "NVIC_SetPriority": "priority"}
KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "catch", "do", "else", "case", "defined", "alignof", "decltype",
            "static_assert", "new", "delete", "throw", "typeid"}
TYPE_SIZES = {"uint8_t": 1, "int8_t": 1, "char": 1, "uint16_t": 2, "int16_t": 2, "uint32_t": 4, "int32_t": 4, "uint64_t": 8,
              "int64_t": 8, "int": 4, "unsigned": 4, "float": 4, "double": 8}
QUALIFIERS = re.compile(r"\b(?:__IO|__IOM|__IM|__OM|__I|__O|volatile|const|static|unsigned|signed)\b")
IDENT = re.compile(r"[A-Za-z_]\w*")
NUMBER = re.compile(r"^(0[xX][0-9A-Fa-f]+|0[bB][01]+|\d+)[uUlL]*$")
TOKEN = re.compile(r"\s*(0[xX][0-9A-Fa-f]+[uUlL]*|0[bB][01]+[uUlL]*|\d+[uUlL]*|[A-Za-z_]\w*|<<|>>|&&|\|\||==|!=|<=|>=|->|[-+*/%&|^~!()<>?:.,\[\]])")
CAST = re.compile(r"^\(\s*(?:const\s+|volatile\s+)*(?:unsigned\s+|signed\s+)?[A-Za-z_]\w*\s*\**\s*\)")
DEFINE_LINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)(\([^)]*\))?[ \t]*(.*)$")
COND_LINE = re.compile(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b(.*)$")
FUNC_DEF = re.compile(r"([A-Za-z_~][\w:~]*)\s*\(([^;{}()]*(?:\([^;{}()]*\)[^;{}()]*)*)\)\s*(?:const\s*)?(?:noexcept\s*)?(?::(?!:)[^;{]*)?\{")
STRUCT = re.compile(r"\bstruct\s*(\w*)\s*\{([^{}]*)\}\s*(\w*)\s*;")
ENUM = re.compile(r"\benum\s*(?:class\s+)?(\w*)\s*(?::\s*\w+\s*)?\{([^{}]*)\}")
INITIALIZER = re.compile(r"\b(?:static\s+)?(?:const\s+)?(?:volatile\s+)?([A-Za-z_]\w*)\s*\*?\s*(?:const\s+)?([A-Za-z_]\w*)\s*(?:\[[^\]\n]*\])?\s*=\s*\{([^{};]*)\}\s*;")
DECLARATION = re.compile(r"^(?:(?:const|static|volatile|unsigned|signed|struct|enum|register)\s+)*([A-Za-z_][\w:]*)(?:\s+|\s*[*&]+\s*)([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*=\s*(.+)$")
ASSIGNMENT = re.compile(r"^([A-Za-z_*(][^=]*?)\s*(<<=|>>=|\+=|-=|\*=|/=|%=|&=|\|=|\^=|(?<![=!<>])=(?!=))\s*(.+)$")
BITWISE = ("|=", "&=", "^=", "<<=", ">>=")
IF = re.compile(r"\bif\s*\(")
EXTI_LINE = re.compile(r"^EXTI(\d+)$")
CONTROL = re.compile(r"^(?:else\b\s*|do\b\s*|case\b[^:]*:\s*|default\s*:\s*|return\b\s*)+")
GPIO_FIELDS = {"MODER": re.compile(r"^MODER?(\d+)$"), "OTYPER": re.compile(r"^OT(\d+)$"), "OSPEEDR": re.compile(r"^OSPEEDR?(\d+)$"),
               "PUPDR": re.compile(r"^PUPDR?(\d+)$"), "AFR": re.compile(r"^AFR?SEL(\d+)$|^AFR[LH](\d+)$"),
               "BS": re.compile(r"^BS(\d+)$"), "BR": re.compile(r"^BR(\d+)$")}
GPIO_PERIPH = re.compile(r"^GPIO([A-Z])$")
MODE = {0: ("gpio", "in"), 1: ("gpio", "out"), 2: ("alternate", None), 3: ("analog", "none")}
DRIVE = {0: "push-pull", 1: "open-drain"}
PULL = {0: "none", 1: "up", 2: "down"}
SPEED = {0: "low", 1: "medium", 2: "high", 3: "very-high"}
IRQ_SUFFIX = "_IRQn"
HANDLER_SUFFIX = "_IRQHandler"
CORE_VECTORS = 16
MAX_EXPAND = 12
EMULATOR_LOG = "src:out:emulator-log"
EMULATED = "emulated-init"
NVIC_ISER = 0xE000E100
NVIC_ICER = 0xE000E180
NVIC_IPR = 0xE000E400
NVIC_WORDS = 16
NVIC_LINES = 32 * NVIC_WORDS
PRIO_BITS = "__NVIC_PRIO_BITS"
BYTE_BITS = 8
PIN_REGISTERS = ("MODER", "OTYPER", "OSPEEDR", "PUPDR", "AFR")
OUTPUT_FIELD = re.compile(r"^ODR?(\d+)$")
VALUE_SETTINGS = {"PSC": "prescaler", "ARR": "period"}
COPROCESSOR_ACCESS = 0xE000ED88
UNGATED = ("RCC", "FLASH", "NVIC", "SCB", "STK", "FPU", "FPU_CPACR", "MPU")          # a write to these needs no peripheral clock
CPU = {"cm0": "cortex-m0", "cm0+": "cortex-m0", "cm3": "cortex-m3", "cm4": "cortex-m4", "cm7": "cortex-m7", "cm33": "cortex-m33"}
NOT_ASKED = "the request says not to run the init code"
NO_EMULATOR = "the init code was not run: the emulator (unicorn) is not installed"


def strip_code(text: str) -> tuple[str, list[tuple[int, str]]]:
    out, comments = [], []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            while j > 0 and text[j - 1] == "\\" and j < n:
                j2 = text.find("\n", j + 1)
                j = n if j2 < 0 else j2
            comments.append((i, text[i + 2:j]))
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            comments.append((i, text[i + 2:j - 2]))
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            out.append(c + " " * (min(j, n) - i - 1) + (c if j < n and text[j] == c else ""))
            i = j + 1 if j < n and text[j] == c else j
        else:
            out.append(c)
            i += 1
    return "".join(out), comments


def balanced(text: str, start: int) -> int:
    depth = 0
    for k in range(start, len(text)):
        if text[k] in "([{":
            depth += 1
        elif text[k] in ")]}":
            depth -= 1
            if depth == 0:
                return k
    return -1


def split_top(text: str, sep: str = ",") -> list[str]:
    out, depth, cur = [], 0, []
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [x.strip() for x in out]


def collapse(text: str) -> str:
    return " ".join(text.split())


@dataclass
class Macro:
    name: str
    params: list[str] | None
    body: str
    file: str
    line: int


@dataclass
class SourceFile:
    path: str
    text: str
    code: str
    comments: list[tuple[int, str]]
    macros: list[Macro]
    starts: list[int]

    def line_of(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset)


def condition_true(expr: str, defined: set[str]) -> bool | None:
    expr = expr.strip()
    m = re.fullmatch(r"!?\s*defined\s*\(?\s*(\w+)\s*\)?", expr)
    if m:
        return (m.group(1) in defined) != expr.startswith("!")
    if re.fullmatch(r"\d+", expr):
        return int(expr) != 0
    if re.fullmatch(r"\w+", expr):
        return expr in defined if expr not in ("true", "false") else expr == "true"
    return None


def parse_source(path: str, text: str, defined: set[str]) -> SourceFile:
    code, comments = strip_code(text)
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    macros, stack = [], []
    lines = code.split("\n")
    k, offset = 0, 0
    active = True
    seen = set(defined)
    kept = []
    while k < len(lines):
        start = k
        line = lines[k]
        while line.endswith("\\") and k + 1 < len(lines):
            k += 1
            line = line[:-1] + " " + lines[k]
        c = COND_LINE.match(line)
        if c:
            kind, rest = c.group(1), c.group(2).strip()
            if kind in ("if", "ifdef", "ifndef"):
                if kind == "ifdef":
                    value = rest.split()[0] in seen if rest else None
                elif kind == "ifndef":
                    value = rest.split()[0] not in seen if rest else None
                else:
                    value = condition_true(rest, seen)
                taken = value is not False
                stack.append([active, taken, active and taken])
                active = active and taken
            elif kind == "elif" and stack:
                parent, taken, _ = stack[-1]
                value = condition_true(rest, seen)
                now = parent and not taken and value is not False
                stack[-1] = [parent, taken or now, now]
                active = now
            elif kind == "else" and stack:
                parent, taken, _ = stack[-1]
                active = parent and not taken
                stack[-1] = [parent, True, active]
            elif kind == "endif" and stack:
                active = stack.pop()[0]
            for j in range(start, k + 1):
                kept.append(" " * len(lines[j]))
            k += 1
            continue
        m = DEFINE_LINE.match(line)
        if m and active:
            params = [p.strip() for p in m.group(2)[1:-1].split(",") if p.strip()] if m.group(2) else None
            macros.append(Macro(m.group(1), params, collapse(m.group(3)), path, start + 1))
            seen.add(m.group(1))
        is_directive = line.lstrip().startswith("#")
        for j in range(start, k + 1):
            kept.append(lines[j] if active and not is_directive else " " * len(lines[j]))
        k += 1
    return SourceFile(path, text, "\n".join(kept), comments, macros, starts)


@dataclass
class Layout:
    members: dict[str, tuple[int, int, int]]
    size: int


@dataclass
class Instance:
    name: str
    type: str
    base: int


class Scope:
    def __init__(self, files: list[SourceFile], defines: Mapping[str, str | None], base: "Scope | None" = None):
        self.objects: dict[str, Macro] = dict(base.objects) if base else {}
        self.functions: dict[str, Macro] = dict(base.functions) if base else {}
        self.enums: dict[str, int] = dict(base.enums) if base else {}
        self.layouts: dict[str, Layout] = dict(base.layouts) if base else {}
        self.initializers: dict[str, tuple[str, list[str]]] = dict(base.initializers) if base else {}
        self.struct_members: dict[str, list[str]] = dict(base.struct_members) if base else {}
        self.instances: dict[str, Instance] = dict(base.instances) if base else {}
        self.enum_at: dict[str, tuple[str, int]] = dict(base.enum_at) if base else {}
        self.initializer_at: dict[str, tuple[str, int]] = dict(base.initializer_at) if base else {}
        self.cache: dict[str, int | None] = {}
        if base is None:
            for name, value in defines.items():
                self.objects[name] = Macro(name, None, value if value is not None else "1", "", 0)
        added = []
        for f in files:
            for m in f.macros:
                (self.functions if m.params is not None else self.objects)[m.name] = m
                added.append(m.name)
        for f in files:
            self._structs(f.code)
            self.cache = {}
        for f in files:
            self._enums(f)
            self.cache = {}
        for f in files:
            for m in INITIALIZER.finditer(f.code):
                if m.group(1) in KEYWORDS or m.group(1) == "return":
                    continue
                self.initializers[m.group(2)] = (m.group(1), split_top(m.group(3)))
                self.initializer_at[m.group(2)] = (f.path, f.line_of(m.start(2)), m.start(2))
        for name in (self.objects if base is None else added):
            m = self.objects.get(name)
            c = re.fullmatch(r"\(\s*\(\s*(\w+)\s*\*\s*\)\s*(.+)\)", m.body) if m else None
            if c and c.group(1) in self.layouts:
                addr = self.value(c.group(2))
                if addr is not None:
                    self.instances[name] = Instance(name, c.group(1), addr)
        self.cache = {}

    def _enums(self, f: SourceFile) -> None:
        for m in ENUM.finditer(f.code):
            n = -1
            for item in split_top(m.group(2)):
                if not item:
                    continue
                name, _, expr = item.partition("=")
                name = name.strip()
                if not IDENT.fullmatch(name):
                    continue
                if expr.strip():
                    v = self.value(expr.strip())
                    if v is None:
                        break
                    n = v
                else:
                    n += 1
                if name not in self.enums:
                    self.enums[name] = n
                    self.enum_at[name] = (f.path, f.line_of(m.start(2) + m.group(2).find(name)))

    def _structs(self, code: str) -> None:
        for m in STRUCT.finditer(code):
            name = m.group(3) or m.group(1)
            if not name:
                continue
            members, offset, ok, names = {}, 0, True, []
            for stmt in m.group(2).split(";"):
                stmt = collapse(QUALIFIERS.sub(" ", stmt))
                if not stmt:
                    continue
                mm = re.fullmatch(r"(\w+)\s*(\*?)\s*(\w+)\s*(?:\[\s*([^\]]+)\s*\])?", stmt)
                if not mm:
                    ok = False
                    names = []
                    break
                names.append(mm.group(3))
                if mm.group(2):
                    size = 4
                elif mm.group(1) in TYPE_SIZES:
                    size = TYPE_SIZES[mm.group(1)]
                elif mm.group(1) in self.layouts:
                    size = self.layouts[mm.group(1)].size
                else:
                    ok = False
                    continue
                count = self.value(mm.group(4)) if mm.group(4) else 1
                if count is None:
                    ok = False
                    continue
                align = min(size, 4)
                offset = (offset + align - 1) // align * align
                members[mm.group(3)] = (offset, size, count)
                offset += size * count
            if names:
                self.struct_members.setdefault(name, names)
            if ok and members:
                self.layouts.setdefault(name, Layout(members, offset))

    def expand_object(self, name: str, depth: int = 0) -> str:
        m = self.objects.get(name)
        while m is not None and depth < MAX_EXPAND and IDENT.fullmatch(m.body) and m.body != name:
            name, m, depth = m.body, self.objects.get(m.body), depth + 1
        return name

    def member(self, text: str) -> str | None:
        m = re.fullmatch(r"(\w+)\s*\.\s*(\w+)", text.strip())
        if not m or m.group(1) not in self.initializers:
            return None
        kind, values = self.initializers[m.group(1)]
        names = self.struct_members.get(kind) or []
        if m.group(2) not in names or names.index(m.group(2)) >= len(values):
            return None
        return values[names.index(m.group(2))]

    def value(self, text: str | None, depth: int = 0) -> int | None:
        if text is None or depth > MAX_EXPAND:
            return None
        text = text.strip()
        if text in self.cache:
            return self.cache[text]
        self.cache[text] = None
        result = self._value(text, depth)
        self.cache[text] = result
        return result

    def _value(self, text: str, depth: int) -> int | None:
        text = self.expand_calls(text, depth)
        if text is None:
            return None
        out, pos = [], 0
        tokens = []
        while pos < len(text):
            m = TOKEN.match(text, pos)
            if not m:
                if text[pos:].strip():
                    return None
                break
            tokens.append(m.group(1))
            pos = m.end()
        k = 0
        while k < len(tokens):
            t = tokens[k]
            if t == "(" and k + 2 < len(tokens) and tokens[k + 2] in (")", "*") and IDENT.fullmatch(tokens[k + 1]) and \
                    (tokens[k + 1] in TYPE_SIZES or tokens[k + 1].endswith("_t") or tokens[k + 1] in self.layouts):
                j = k + 2
                while j < len(tokens) and tokens[j] == "*":
                    j += 1
                if j < len(tokens) and tokens[j] == ")":
                    k = j + 1
                    continue
            if NUMBER.match(t):
                out.append(str(int(re.sub(r"[uUlL]+$", "", t), 0) if not t.lower().startswith("0b") else int(re.sub(r"[uUlL]+$", "", t)[2:], 2)))
            elif IDENT.fullmatch(t):
                if k + 2 < len(tokens) and tokens[k + 1] == "." and IDENT.fullmatch(tokens[k + 2]):
                    v = self.value(self.member(f"{t}.{tokens[k + 2]}"), depth + 1)
                    k += 2
                elif t in self.enums:
                    v = self.enums[t]
                elif t in self.instances:
                    v = self.instances[t].base
                elif t in self.objects:
                    v = self.value(self.objects[t].body, depth + 1)
                else:
                    return None
                if v is None:
                    return None
                out.append(f"({v})")
            elif t in ("&&", "||", "!", "?", ":", ".", ",", "[", "]", "->"):
                return None
            elif t == "/":
                out.append("//")
            else:
                out.append(t)
            k += 1
        expr = " ".join(out)
        if not expr or not re.fullmatch(r"[0-9()\s<>=!&|^~+\-*/%]+", expr):
            return None
        try:
            v = eval(expr, {"__builtins__": {}}, {})
        except Exception:
            return None
        if isinstance(v, bool):
            v = int(v)
        return v & 0xFFFFFFFF if isinstance(v, int) else None

    def expand_calls(self, text: str, depth: int = 0, chain: list[str] | None = None, skip: Iterable[str] = ()) -> str | None:
        for _ in range(MAX_EXPAND):
            found = None
            for m in IDENT.finditer(text):
                if m.group(0) in self.functions and m.group(0) not in skip:
                    rest = text[m.end():]
                    if rest.lstrip().startswith("("):
                        found = m
                        break
            if found is None:
                return text
            macro = self.functions[found.group(0)]
            open_at = text.index("(", found.end())
            close = balanced(text, open_at)
            if close < 0:
                return None
            args = split_top(text[open_at + 1:close]) if text[open_at + 1:close].strip() else []
            if len(args) != len(macro.params or []) and not (macro.params == ["..."] or (macro.params and macro.params[-1] == "...")):
                return None
            body = substitute(macro, args)
            if chain is not None:
                chain.append(macro.name)
            text = text[:found.start()] + " " + body + " " + text[close + 1:]
        return None

    def instance(self, base: str) -> Instance | None:
        base = base.strip()
        while base.startswith("(") and balanced(base, 0) == len(base) - 1:
            base = base[1:-1].strip()
        name = self.expand_object(base) if IDENT.fullmatch(base) else None
        if name in self.instances:
            return self.instances[name]
        inner = self.member(base)
        if inner is not None:
            return self.instance(inner)
        c = re.fullmatch(r"\(\s*(\w+)\s*\*\s*\)\s*(.+)", base)
        if c and c.group(1) in self.layouts:
            addr = self.value(c.group(2))
            if addr is not None:
                return Instance(collapse(base), c.group(1), addr)
        return None


def substitute(macro: Macro, args: list[str]) -> str:
    params = macro.params or []
    mapping = {p: a for p, a in zip(params, args) if p != "..."}
    if "..." in params:
        mapping["__VA_ARGS__"] = ", ".join(args[len(params) - 1:])
    body = macro.body
    body = re.sub(r"#\s*([A-Za-z_]\w*)", lambda m: f'"{mapping[m.group(1)]}"' if m.group(1) in mapping and not m.string[max(0, m.start() - 1)] == "#" else m.group(0), body)
    body = re.sub(r"\b([A-Za-z_]\w*)\b", lambda m: mapping.get(m.group(1), m.group(1)), body)
    return re.sub(r"\s*##\s*", "", body)


@dataclass
class Statement:
    text: str
    line: int
    column: int
    chain: list[str]


@dataclass
class SourceFunction:
    name: str
    unit: str
    start: int
    end: int
    line: int
    statements: list[Statement] = field(default_factory=list)


def functions_of(f: SourceFile) -> list[SourceFunction]:
    out = []
    pos = 0
    code = f.code
    while True:
        m = FUNC_DEF.search(code, pos)
        if not m:
            break
        name = m.group(1)
        brace = m.end() - 1
        close = balanced(code, brace)
        if name.split("::")[-1] in KEYWORDS or close < 0:
            pos = m.end()
            continue
        out.append(SourceFunction(name, f.path, brace, close, f.line_of(m.start(1))))
        pos = close + 1
    return out


def split_body(body: str, base: int = 0) -> list[tuple[str, int]]:
    out, cur, depth, start = [], [], 0, base
    for k, ch in enumerate(body):
        if ch == "{" and depth == 0 and collapse("".join(cur)).endswith(("=", ",", "(")):
            depth += 1
        elif ch in "({" and depth > 0 or ch == "(":
            depth += 1
        elif ch in ")}" and depth > 0:
            depth -= 1
            cur.append(ch)
            continue
        if depth == 0 and ch in ";{}":
            text = collapse("".join(cur))
            if text:
                out.append((text, start))
            cur, start = [], base + k + 1
            continue
        if not cur and ch.isspace():
            start = base + k + 1
            continue
        cur.append(ch)
    text = collapse("".join(cur))
    if text:
        out.append((text, start))
    return out


def statements_of(f: SourceFile, fn: SourceFunction) -> list[tuple[str, int]]:
    return split_body(f.code[fn.start + 1:fn.end], fn.start + 1)


@dataclass
class RegWrite:
    order: tuple
    regop: str
    unit: str
    file: str
    line: int
    periph: str
    reg: str
    fields: dict[str, int]
    op: str
    idiom: str | None
    names: tuple[str, ...] = ()


class Reader:
    def __init__(self, ctx: Any, image: Mapping[str, Any]):
        self.ctx, self.image, self.L = ctx, image, ctx.ledger
        self.slug, self.img = ctx.slug, ctx.image_id
        platform = dict(image.get("platform") or {})
        self.fw_name = platform.get("root") or FW_ROOT
        self.platform = platform
        self.fw = Path(ctx.roots[self.fw_name])
        exclude = tuple((ctx.request.get("state") or {}).get("exclude") or ("embarch/",))
        self.tree = Tree(self.fw, exclude)
        self.build = Build(ctx.folder, self.tree)
        self.chip = ctx.hardware.chip if ctx.hardware else image.get("chip")
        self.chip_name = (self.chip or "chip:unknown").split(":", 1)[1]
        self.unit_set: dict[str, str] = {}
        self.file_id: dict[str, str] = {}
        self.symb_key: dict[int, str] = {}
        self.symb_at: dict[str, int] = {}
        self.symb_name: dict[tuple[str, str | None], str] = {}
        self.writes: list[RegWrite] = []
        self.irq_calls: list[tuple[tuple, str, str, Any, str, int, str]] = []
        self.idioms: dict[str, str] = {}
        self.regops: dict[str, int] = {}
        self.order: dict[str, int] = {}

    def unhomed(self, what: str, example: str) -> None:
        self.L.unhome(f"binding.{NAME}", self.slug, what, example)

    def a(self, kind: str, *names: str) -> str:
        return f"{kind}:{self.slug}:" + ":".join(names)

    def fact(self, address: str, v: Mapping[str, Any], cites: list[dict], deps: Iterable[str], prov: str = "deterministic",
             premises: Iterable[str] | None = None) -> dict:
        if st.kind_of(address) in STATEMENTS:
            self.L.read(st.kind_of(address), self.img)
        return self.L.fact(address, v, cites, prov, image=self.img, deps=list(deps), premises=premises)

    def run(self) -> dict:
        self.sources()
        self.elf = Elf(self.ctx.folder / f"{self.build.artifact}.elf")
        self.map = LinkMap(self.ctx.folder / f"{self.build.artifact}.map")
        self.listing = read_listing(self.ctx.folder / f"{self.build.artifact}.list")
        self.units()
        self.symbols()
        self.links()
        self.defines()
        self.call_order()
        self.source_plane()
        self.calls()
        self.not_run = NOT_ASKED if self.image.get("emulate") is False else "" if emulate.available() else NO_EMULATOR
        self.chip_use()
        self.emulated()
        configuration = self.image.get("configuration") or self.ctx.folder.name
        project = self.project_name()
        identity = {"image": self.image["name"], "binding": NAME, "platform": self.platform, "toolchain": self.build.toolchain,
                    "recipe": self.image.get("recipe") or {"by": "project", "steps": [f"the IDE's managed build of {project}/{configuration}"]},
                    "project": project, "configuration": configuration,
                    "defines": sorted({f"{n}={v}" if v is not None else n for u in self.build.units for n, v in u.defines})}
        return {"identity": identity, "built": True, "outputs": sorted(self.outputs), "platform": self.platform}

    def project_name(self) -> str | None:
        p = self.fw / ".project"
        m = PROJECT_NAME.search(read_text(p)) if p.is_file() else None
        return m.group(1).strip() if m else self.build.artifact

    def sources(self) -> None:
        L, b = self.L, self.build
        self.tool = L.source({"id": "src:tool:compiler", "kind": "tool", "role": "compiler", "version": st.digest(b.toolchain),
                              "label": b.toolchain, "path": MAKEFILE, "root": BUILD_ROOT})
        paths = sorted({p for u in b.units for p in u.deps} | ({b.linker} if b.linker else set())
                       | {p for p in PROJECT_FILES if p in self.tree.by_lower.values()})
        for p in paths:
            ext = posixpath.splitext(p)[1] or posixpath.basename(p)
            self.file_id[p] = L.source({"id": f"src:file:{self.fw_name}:{p}", "kind": "file", "role": SOURCE_ROLES.get(ext, "other"),
                                        "path": p, "root": self.fw_name, "version": file_hash(self.fw / p)})
        for u in b.units:
            dirs = {posixpath.dirname(u.src)} | {posixpath.normpath("build/" + i) for i in u.includes if i.startswith("../")}
            self.unit_set[u.src] = L.set_source(f"src:set:unit:{u.src}", "sources", [self.file_id[p] for p in u.deps] + [self.tool],
                                                [f"{self.fw_name}:{d}/*" for d in sorted(dirs) if d and d != "."], u.src)
        members = list(self.unit_set.values()) + [self.tool] + [self.file_id[p] for p in paths if p == b.linker or p in PROJECT_FILES]
        self.all = L.set_source("src:set:all", "all", members, [f"{self.fw_name}:*{e}" for e in (".c", ".cpp", ".s", ".S")], "all")
        folder = self.ctx.folder
        art = b.artifact
        rows = [("src:out:elf", "elf", f"{art}.elf", file_hash(folder / f"{art}.elf")),
                ("src:out:map", "map", f"{art}.map", file_hash(folder / f"{art}.map")),
                ("src:out:listing", "listing", f"{art}.list", file_hash(folder / f"{art}.list")),
                ("src:out:makefile", "compile-commands", MAKEFILE,
                 digest_rows([p, file_hash(folder / p)] for p in [MAKEFILE, OBJECTS] + b.subdirs)),
                ("src:out:deps", "build-info", "*.d",
                 digest_rows([p.relative_to(folder).as_posix(), file_hash(p)] for p in folder.rglob("*.d")))]
        self.outputs = []
        for sid, role, path, raw in rows:
            self.outputs.append(L.output(sid, role, path, self.all, raw or st.digest(""), str(folder)))

    def units(self) -> None:
        self.unit_of_obj = {u.obj: u.src for u in self.build.units}
        for u in self.build.units:
            self.fact(self.a("unit", st.esc(u.src)), {"path": u.src, "linked": True}, [{"src": "src:out:makefile", "key": u.obj}],
                      [self.unit_set[u.src]])
        for obj in sorted(set(self.build.unread)):
            self.L.gap(self.a("unit", st.esc(obj)), {"path": obj}, NO_SOURCE, ["src:out:makefile"], self.img)
        self.L.cover("unit", self.img, ["src:out:makefile"], len(self.build.units) + len(self.build.unread),
                     {NO_SOURCE: len(self.build.unread)})

    def unit_at(self, addr: int) -> str | None:
        placed = self.map.at(addr)
        obj = placed.obj[2:] if placed and placed.obj.startswith("./") else None
        return self.unit_of_obj.get(obj) if obj else None

    def symbols(self) -> None:
        rows = []
        for s in self.elf.symbols:
            if s.kind != "other" and s.name and not s.name.startswith("$") and s.section:
                rows.append((s.name, self.unit_at(s.addr) if s.section != "*ABS*" else None, s, None))
        for p in self.map.discarded:
            m = CODE_SECTION.match(p.name) or DATA_SECTION.match(p.name)
            if not m or not p.obj.startswith("./") or SKIP_SECTION.match(p.name):
                continue
            unit = self.unit_of_obj.get(p.obj[2:])
            if unit:
                rows.append((m.group(1), unit, None, p))
        self.globals = {name for name, _, s, p in rows if (s and s.kind == "object") or (p and DATA_SECTION.match(p.name))}
        owners: dict[str, set] = {}
        for name, unit, _, _ in rows:
            owners.setdefault(name, set()).add(unit)
        seen: dict[str, int] = {}
        for name, unit, s, p in sorted(rows, key=lambda r: (r[0], r[1] or "", r[2].addr if r[2] else -1, r[3].name if r[3] else "")):
            key = st.esc(name) + (f"#{st.esc(unit or 'lib')}" if len(owners[name]) > 1 else "")
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = f"{key}!{seen[key]}"
            address = self.a("symb", key)
            deps = [self.unit_set[unit]] if unit else [self.all]
            v = {"name": name, "type": s.kind if s else "function" if p.name.startswith(".text") else "object",
                 "demangled": demangle(name), "unit": self.a("unit", st.esc(unit)) if unit else None}
            if s:
                v.update(addr=hex_text(s.addr), size=s.size, section=s.section, linked=True)
                cites = [{"src": "src:out:elf", "key": name}]
                if s.kind != "symbol" and s.addr not in self.symb_key:
                    self.symb_key[s.addr] = address
                    self.symb_at[address] = s.addr
            else:
                v.update(section=p.name, linked=False, size=p.size)
                cites = [{"src": "src:out:map", "key": p.name}]
            self.symb_name.setdefault((name, unit), address)
            self.symb_name.setdefault((name, None), address)
            if v["demangled"]:
                self.symb_name.setdefault((v["demangled"], unit), address)
            self.fact(address, v, cites, deps)
        self.L.cover("symb", self.img, ["src:out:elf"], len(rows))

    def links(self) -> None:
        for r in self.map.regions:
            self.fact(self.a("link", st.esc(r["name"])), {"name": r["name"], "what": "region", "state": r["attrs"] or "defined",
                                                           "addr": hex_text(r["addr"]), "size": r["size"]},
                      [{"src": "src:out:map", "key": r["name"]}], [self.all])
        allocated = [s for s in self.elf.sections if s["flags"] & 2 and s["name"]]
        for s in allocated:
            self.fact(self.L.unused(self.a("link", st.esc(s["name"]))), {"name": s["name"], "what": "section", "state": "loaded" if s["type"] == 1 else "allocated",
                                                     "addr": hex_text(s["addr"]), "size": s["size"]},
                      [{"src": "src:out:elf", "key": s["name"]}], [self.all])
        self.L.cover("link", self.img, ["src:out:elf", "src:out:map"], len(self.map.regions) + len(allocated))

    def defines(self) -> None:
        project = [self.file_id[p] for p in PROJECT_FILES if p in self.file_id] or [self.all]
        seen: dict[str, dict[str | None, set[str]]] = {}
        for u in self.build.units:
            for name, value in u.defines:
                seen.setdefault(name, {}).setdefault(value, set()).add(u.src)
        for name, values in sorted(seen.items()):
            if len(values) > 1:
                said = "; ".join(f"{1 if v is None else v} in {', '.join(sorted(us)[:3])}{' and more' if len(us) > 3 else ''}"
                                 for v, us in sorted(values.items(), key=lambda x: str(x[0])))
                self.L.gap(self.a("sym", st.esc(name)), {"name": name, "origin": "define"},
                           f"the compile commands give it more than one value: {said}", ["src:out:makefile"], self.img)
                continue
            value = next(iter(values))
            v = 1 if value is None else (int(value, 0) if NUMBER.match(value) and not value.lower().startswith("0b") else value)
            self.fact(self.a("sym", st.esc(name)), {"name": name, "value": v, "origin": "define"},
                      [{"src": "src:out:makefile", "key": f"-D{name}"}], project)
        self.L.cover("sym", self.img, ["src:out:makefile"], sum(len(u.defines) for u in self.build.units),
                     {"objects whose compile command is not read, their source being outside the tree": len(self.build.unread)})

    def call_order(self) -> None:
        by_name: dict[str, list[int]] = {}
        for addr, fn in self.listing.items():
            by_name.setdefault(fn.name, []).append(addr)
        order: dict[int, int] = {}
        roots = sorted(by_name.get("Reset_Handler", [])) + sorted(self.listing)
        funcs = {s.addr for s in self.elf.symbols if s.kind == "function"}
        starts = sorted(self.listing)
        follow = {a: b for a, b in zip(starts, starts[1:]) if b not in funcs}
        self.reached = 0
        resets = len(by_name.get("Reset_Handler", []))
        for k, root in enumerate(roots):
            if k == resets:
                self.reached = len(order)
            stack = [root]
            while stack:
                addr = stack.pop()
                if addr in order or addr not in self.listing:
                    continue
                order[addr] = len(order)
                after = [c.target for c in self.listing[addr].calls] + ([follow[addr]] if addr in follow else [])
                for target in reversed(after):
                    if target not in order:
                        stack.append(target)
        self.fn_order = order

    def calls(self) -> None:
        for addr in sorted(self.listing):
            fn = self.listing[addr]
            caller = self.symb_key.get(addr)
            unit = self.unit_at(addr)
            if caller is None or unit is None:
                self.unhomed("a function of the listing with no unit of the firmware: its calls are not held", fn.name)
                continue
            seen: dict[str, int] = {}
            for c in fn.calls:
                name = st.esc(c.callee)
                seen[name] = seen.get(name, 0) + 1
                address = self.a("call", caller.split(":", 2)[2] + ">" + name + (f"!{seen[name]}" if seen[name] > 1 else ""))
                v = {"caller": caller, "callee": c.callee}
                seq = self.call_seq.get((addr, c.pc))
                if seq is not None:
                    v["seq"] = seq
                self.fact(address, v, [{"src": "src:out:listing", "key": f"{fn.name}+0x{c.pc - addr:x}"}], [self.unit_set[unit]])

    def source_plane(self) -> None:
        defined = {n: v for u in self.build.units for n, v in u.defines}
        self.parsed: dict[str, SourceFile] = {}
        for p in sorted(self.file_id):
            if posixpath.splitext(p)[1] in (".c", ".cpp", ".cc", ".h", ".hpp"):
                self.parsed[p] = parse_source(p, read_text(self.fw / p), set(defined))
        headers = [f for p, f in sorted(self.parsed.items()) if SOURCE_ROLES.get(posixpath.splitext(p)[1]) == "header"]
        self.base = Scope(headers, defined)
        self.register_map()
        self.clock_facts()
        self.register_members = {m for k, lay in self.base.layouts.items() if k.endswith(("_TypeDef", "_Type")) for m in lay.members}
        self.pin_labels: dict[str, set[str]] = {}
        self.consts(headers)
        self.find_idioms(self.base, headers)
        self.call_seq: dict[tuple[int, int], int] = {}
        for u in self.build.units:
            f = self.parsed.get(u.src)
            if f is None:
                continue
            scope = Scope([f], defined, self.base)
            self.find_idioms(scope, [f])
            self.labels(scope)
            self.oscillator_macros(scope)
            self.local_consts(scope, f)
            for fn in functions_of(f):
                self.read_function(u, f, scope, fn)
                self.remarks_in(u, f, fn)
        for f in headers + [self.parsed[u.src] for u in self.build.units if u.src in self.parsed]:
            self.macro_remarks(f)
        found = sum(len(f.comments) for f in self.parsed.values())
        self.L.cover("remark", self.img, [self.all], found, {
            "comments outside a linked function and off a macro's line, in the CMSIS headers, or of under three letters": found - self.remarks_held})
        own = [m for f in self.parsed.values() if not cmsis_header(f.path) for m in f.macros]
        params = [m for m in own if m.params is not None]
        self.L.cover("const", self.img, [self.all], len(own) - len(params), {
            "macros of the CMSIS headers": sum(len(f.macros) for f in self.parsed.values()) - len(own), "macros that take arguments": len(params),
            "macros with no body": sum(m.params is None and not m.body for m in own), "constants of a function's own": self.locals_left})
        self.L.cover("idiom", self.img, [self.all], len(self.idioms), {
            "macros with arguments the reader does not know a register write in": len({m.name for m in params} - set(self.idioms))})

    def consts(self, headers: list[SourceFile]) -> None:
        bodies: dict[str, dict[str, Macro]] = {}
        files = list(headers) + [self.parsed[u.src] for u in self.build.units if u.src in self.parsed]
        for f in files:
            if cmsis_header(f.path):
                continue
            for m in f.macros:
                if m.params is None and m.body:
                    bodies.setdefault(m.name, {}).setdefault(m.body, m)
        for name, by_body in sorted(bodies.items()):
            for body, m in sorted(by_body.items(), key=lambda kv: kv[1].file):
                key = st.esc(name) + (f"#{st.esc(m.file)}" if len(by_body) > 1 else "")
                address = self.a("const", key)
                if self.L.get(address) is not None:
                    continue
                value = self.base.value(body)
                v = {"name": name, "value": value if value is not None else body, "from": "macro"}
                if value is not None and body != str(value):
                    v["expr"] = body
                if value is None and NUMBER.match(body):
                    self.unhomed("a constant whose number the reader does not evaluate", name)
                    continue
                self.fact(address, v, [{"src": self.file_id[m.file], "line": m.line}], [self.file_id[m.file]])
        self.local_consts(self.base, None)

    def local_consts(self, scope: Scope, f: SourceFile | None) -> None:
        for name, (path, line) in sorted(scope.enum_at.items()):
            if (f is None or path == f.path) and not cmsis_header(path) and path in self.file_id:
                self.const(name, path, line, {"name": name, "value": scope.enums[name], "from": "enum"})
        bodies = [(fn.start, fn.end) for fn in functions_of(f)] if f is not None else []
        for name, (path, line, offset) in sorted(scope.initializer_at.items()):
            if any(s < offset < e for s, e in bodies):
                self.locals_left += 1
                continue
            if (f is None or path == f.path) and not cmsis_header(path) and path in self.file_id:
                kind, values = scope.initializers[name]
                out = []
                for x in values:
                    inst = scope.instance(x) if x else None
                    n = inst.base if inst else scope.value(x)
                    out.append(n if n is not None else collapse(x))
                pins = []
                inst = scope.instance(values[0]) if values else None
                port = GPIO_PERIPH.match(inst.name) if inst else None
                if port and len(out) > 1 and isinstance(out[1], int) and self.L.get(f"pin:{self.chip_name}:P{port.group(1)}{out[1]}"):
                    pins.append(f"pin:{self.chip_name}:P{port.group(1)}{out[1]}")
                self.const(name, path, line, {"name": name, "value": out, "from": "initializer",
                                              "expr": "{" + ", ".join(collapse(x) for x in values) + "}", "refs": pins})

    def const(self, name: str, path: str, line: int, v: dict) -> None:
        address = self.a("const", st.esc(name))
        if self.L.get(address) is not None:
            address = self.a("const", f"{st.esc(name)}#{st.esc(path)}")
            if self.L.get(address) is not None:
                return
        self.fact(address, v, [{"src": self.file_id[path], "line": line}], [self.file_id[path]])

    remarks_held = 0
    locals_left = 0

    def remark(self, path: str, owner: str, text: str, line: int, v: dict, seen: dict[str, int]) -> None:
        text = collapse(text.strip("/*! <").strip())
        if len(re.findall(r"[A-Za-z]", text)) < 3:
            return
        self.remarks_held += 1
        key = f"{st.esc(path)}#{st.esc(owner)}~{st.text_hash(text)}"
        seen[key] = seen.get(key, 0) + 1
        address = self.a("remark", key + (f"!{seen[key]}" if seen[key] > 1 else ""))
        self.fact(address, {"text": text, **v}, [{"src": self.file_id[path], "line": line}], [self.file_id[path]])

    def remarks_in(self, u: Unit, f: SourceFile, fn: SourceFunction) -> None:
        symb = self.symb_name.get((fn.name, u.src)) or self.symb_name.get((fn.name.split("::")[-1], u.src))
        if symb is None:
            return
        name = self.L.facts[symb + "|*"]["v"]["name"]
        seen: dict[str, int] = {}
        for offset, text in f.comments:
            if fn.start < offset < fn.end:
                self.remark(f.path, name, text, f.line_of(offset), {"in": symb}, seen)

    def macro_remarks(self, f: SourceFile) -> None:
        if cmsis_header(f.path):
            return
        lines = {m.line: m.name for m in f.macros}
        seen: dict[str, int] = {}
        for offset, text in f.comments:
            line = f.line_of(offset)
            if line in lines:
                self.remark(f.path, lines[line], text, line, {"on": lines[line]}, seen)

    def find_idioms(self, scope: Scope, files: list[SourceFile]) -> None:
        for f in files:
            if cmsis_header(f.path):
                continue
            for m in f.macros:
                if m.params is None or m.name in self.idioms:
                    continue
                args = self.idiom_args(scope, m)
                if args is None:
                    continue
                address = self.a("idiom", st.esc(m.name))
                self.fact(address, {"name": m.name, "form": "macro", "args": args[0], "sets": args[1]},
                          [{"src": self.file_id[f.path], "line": m.line}], [self.file_id[f.path]], prov="proposed")
                self.idioms[m.name] = address
    def idiom_args(self, scope: Scope, m: Macro) -> tuple[list[dict], list[str]] | None:
        params = [p for p in m.params or [] if p != "..."]
        body = scope.expand_calls(m.body, skip=list(REG_OPS) + [m.name])
        if not body or not params:
            return None
        means: dict[str, set[str]] = {p: set() for p in params}
        sets = set()
        for op, lvalue, value_texts in reg_ops(body):
            base, _, member = lvalue.rpartition("->")
            member_name = (IDENT.match(member.strip()) or [""])[0]
            base_params = [p for p in params if re.search(rf"\b{re.escape(p)}\b", base)]
            if not base_params or not member_name:
                continue
            sets.add(member_name)
            for p in base_params:
                means[p].add("port")
            index = member[len(member_name):]
            for p in params:
                pat = rf"\b{re.escape(p)}\b"
                if re.search(pat, index):
                    means[p].add("pin")
                shifts = [t for t in value_texts if re.search(rf"<<[^,;]*{pat}|{pat}[^,;]*<<\s*\d", t)]
                if any(re.search(rf"<<\s*\(?[^;,]*{pat}", t) for t in value_texts):
                    means[p].add("pin")
                elif any(re.search(pat, t) for t in value_texts) and p not in base_params:
                    means[p].add(member_name)
                del shifts
        if not sets:
            return None
        return [{"name": p, "means": "+".join(sorted(means[p])) or "unused"} for p in params], sorted(sets)

    def read_function(self, u: Unit, f: SourceFile, scope: Scope, fn: SourceFunction) -> None:
        symb = self.symb_name.get((fn.name, u.src)) or self.symb_name.get((fn.name.split("::")[-1], u.src))
        if symb is None:
            self.unhomed("a function of the source with no symbol in the image or its map: its statements are not held", f"{f.path}#{fn.name}")
            return
        fn_addr = self.symb_at.get(symb)
        rank = self.fn_order.get(fn_addr, len(self.fn_order) + (fn_addr or 0))
        items: list[tuple[int, int, str, Any]] = []
        for text, offset in statements_of(f, fn):
            line = f.line_of(offset)
            chain: list[str] = []
            expanded = scope.expand_calls(text, chain=chain, skip=list(REG_OPS))
            if expanded is None:
                self.unhomed("a statement whose macros do not expand", f"{f.path}:{line}")
                continue
            idiom = next((self.idioms[c] for c in chain if c in self.idioms), None)
            for k, sub in enumerate(split_statements(expanded)):
                ops = reg_ops(sub)
                for op, lvalue, values in ops:
                    items.append((line, k, "regop", (op, lvalue, values, text, idiom)))
                found = self.assignment(scope, sub, ops)
                if found:
                    items.append((line, k, "assign", found))
                for call, args in nvic_calls(sub):
                    items.append((line, k, "nvic", (call, args, text)))
        for offset, cond, then, value in guards_in(f.code, fn.start, fn.end):
            items.append((f.line_of(offset), -2, "guard", (collapse(cond), then, value)))
        calls = self.map_calls(f, fn, fn_addr)
        for c_line, c_col, pc in calls:
            items.append((c_line, -1 if c_col < 0 else c_col, "call", pc))
        items.sort(key=lambda x: (x[0], x[1], x[2]))
        seq = 0
        seen: dict[str, int] = {}
        for line, k, kind, data in items:
            seq += 1
            if kind == "call":
                self.call_seq[(fn_addr, data)] = seq
            elif kind == "regop":
                self.write_regop(u, f, scope, symb, rank, line, seq, seen, *data)
            elif kind == "assign":
                self.write_assign(u, f, symb, line, seq, seen, *data)
            elif kind == "guard":
                self.write_guard(u, f, symb, line, seq, seen, *data)
            else:
                call, args, text = data
                self.irq_calls.append(((rank, line, seq), call, scope.expand_object(args[0]) if args else "",
                                       scope.value(args[1]) if len(args) > 1 else None, u.src, f.path, line))

    def assignment(self, scope: Scope, sub: str, ops: list[tuple[str, str, list[str]]]) -> tuple | None:
        body, _ = strip_control(sub)
        d = DECLARATION.match(body)
        if d and d.group(1) not in KEYWORDS and d.group(1) != "return" and balanced_ok(d.group(4)):
            rhs = d.group(4).strip()
            if rhs.startswith("{") and rhs.endswith("}"):
                return (d.group(2), "=", rhs, scope)
            if scope.value(rhs) is not None:
                return (d.group(2), "=", rhs, scope)
            return None
        a = ASSIGNMENT.match(body)
        if not a or not balanced_ok(a.group(1)):
            return None
        target, op, rhs = collapse(a.group(1)), a.group(2), a.group(3).strip()
        if "->" in target:
            base, _, member = target.rpartition("->")
            name = (IDENT.match(member.strip()) or [""])[0]
            if scope.instance(base) is not None or name in self.register_members:
                return None
        root = (IDENT.search(target) or [""])[0]
        if op in BITWISE or root in self.globals:
            return (target, op, rhs, scope)
        return None

    def write_assign(self, u: Unit, f: SourceFile, symb: str, line: int, seq: int, seen: dict[str, int], target: str, op: str, rhs: str,
                     scope: Scope) -> None:
        refs = []
        if rhs.startswith("{") and rhs.endswith("}"):
            members = [x for x in split_top(rhs[1:-1]) if x]
            value: Any = [scope.value(x) if scope.value(x) is not None else collapse(x) for x in members]
            expr = None
        else:
            number = scope.value(rhs)
            value = number if number is not None else collapse(rhs)
            expr = collapse(rhs) if number is not None and collapse(rhs) != str(number) else None
            inst = scope.instance(rhs) if IDENT.fullmatch(rhs) else None
            if inst and self.L.get(f"periph:{self.chip_name}:{inst.name}"):
                refs.append(f"periph:{self.chip_name}:{inst.name}")
        if op != "=":
            expr = f"{op} {collapse(rhs)}"
        key = st.esc(target)
        seen["assign>" + key] = seen.get("assign>" + key, 0) + 1
        n = seen["assign>" + key]
        address = self.a("assign", symb.split(":", 2)[2] + ">" + key + (f"!{n}" if n > 1 else ""))
        v = {"in": symb, "target": target, "value": value, "expr": expr, "refs": refs, "seq": seq}
        if isinstance(value, str) and NUMBER.match(value):
            self.unhomed("an assignment whose number the reader does not evaluate", f"{f.path}:{line}")
            return
        self.fact(address, v, [{"src": self.file_id[f.path], "line": line}], [self.unit_set[u.src]])

    def write_guard(self, u: Unit, f: SourceFile, symb: str, line: int, seq: int, seen: dict[str, int], cond: str, then: str,
                    value: Any) -> None:
        seen["guard>" + then] = seen.get("guard>" + then, 0) + 1
        n = seen["guard>" + then]
        address = self.a("guard", symb.split(":", 2)[2] + ">" + then + (f"!{n}" if n > 1 else ""))
        self.fact(address, {"in": symb, "cond": cond, "then": then, "value": value, "seq": seq},
                  [{"src": self.file_id[f.path], "line": line}], [self.unit_set[u.src]])

    def map_calls(self, f: SourceFile, fn: SourceFunction, fn_addr: int | None) -> list[tuple[int, int, int]]:
        if fn_addr not in self.listing:
            return []
        lines = f.text.split("\n")
        first, last = f.line_of(fn.start), f.line_of(fn.end)
        out, at = [], first
        for c in self.listing[fn_addr].calls:
            found = None
            if c.line_text:
                for n in range(at, last + 1):
                    if collapse(lines[n - 1]) == c.line_text:
                        found = n
                        break
            if found is None:
                continue
            at = found
            name = (demangle(c.callee) or c.callee).split("::")[-1]
            col = lines[found - 1].find(name + "(")
            out.append((found, col if col >= 0 else 10 ** 6, c.pc))
        return out

    def write_regop(self, u: Unit, f: SourceFile, scope: Scope, symb: str, rank: int, line: int, seq: int, seen: dict[str, int],
                    op: str, lvalue: str, values: list[str], text: str, idiom: str | None) -> None:
        base, _, member = lvalue.rpartition("->")
        member = collapse(member)
        member_name = (IDENT.match(member) or [""])[0]
        if not member_name:
            return
        inst = scope.instance(base)
        if inst is None and (op == "read" or member_name not in self.register_members):
            return
        on, typ, via, reg, periph = collapse(lvalue), None, None, None, None
        addr = None
        if inst is not None and inst.type in scope.layouts and member_name in scope.layouts[inst.type].members:
            off, size, count = scope.layouts[inst.type].members[member_name]
            index_text = member[len(member_name):].strip()
            index = scope.value(index_text[1:-1]) if index_text.startswith("[") else 0
            if index is not None and index < count:
                addr = inst.base + off + index * size
                on = f"{inst.name}->{member_name}" + (f"[{index}]" if count > 1 else "")
            typ = inst.type
        else:
            via = collapse(base)
        if addr is not None:
            reg = self.reg_at.get(addr)
            periph = self.L.facts[reg + "|*"]["v"]["periph"] if reg else None
        nums = [scope.value(t) for t in values]
        value, fields = None, {}
        if op == "modify" and len(nums) == 2:
            clear, setv = nums
            if clear is not None and setv is not None:
                fields = self.decode(reg, clear | setv, setv)
                value = setv
        elif op in ("set", "clear") and nums:
            if nums[0] is not None:
                fields = self.decode(reg, nums[0], nums[0] if op == "set" else 0)
                value = nums[0]
        elif op == "write" and nums:
            if nums[0] is not None:
                fields = self.decode(reg, 0xFFFFFFFF, nums[0])
                value = nums[0]
        field_addr = None
        nonzero = {k: x for k, x in fields.items() if op != "write" or x}
        if len(nonzero) == 1:
            field_addr = next(iter(nonzero))
            value = nonzero[field_addr]
        pname = self.L.facts[reg + "|*"]["v"]["name"] if reg else None
        name = f"{periph.split(':')[-1]}.{pname}" if reg and periph else (on.replace("->", ".") if addr is not None else member_name)
        key = st.esc(name)
        seen[key] = seen.get(key, 0) + 1
        address = self.a("regop", symb.split(":", 2)[2] + ">" + key + (f"!{seen[key]}" if seen[key] > 1 else ""))
        pins = self.pins_of(periph, fields)
        v = {"in": symb, "on": on, "type": typ, "via": via, "periph": periph, "reg": reg, "field": field_addr, "op": op,
             "value": value, "refs": sorted(set(pins) | ({idiom} if idiom else set())), "seq": seq}
        if collapse(text) != str(value):
            v["expr"] = collapse(text)
        self.fact(address, v, [{"src": self.file_id[f.path], "line": line}], [self.unit_set[u.src]])
        if reg and periph and op != "read" and fields:
            names: list[str] = []
            for t in values[1:] if op == "modify" else values:
                for ident in IDENT.findall(t):
                    while ident and ident not in names:
                        names.append(ident)
                        body = (scope.objects.get(ident) or Macro(ident, None, "", "", 0)).body
                        ident = body if IDENT.fullmatch(body) else next(iter(IDENT.findall(body)), "") if body else ""
            self.writes.append(RegWrite((rank, line, seq), address, u.src, f.path, line, periph, reg, fields, op, idiom, tuple(names)))

    def decode(self, reg: str | None, mask: int, value: int) -> dict[str, int]:
        out = {}
        for fa in self.fields_of.get(reg or "", []):
            fv = self.L.facts[fa + "|*"]["v"]
            bits = ((1 << fv["width"]) - 1) << fv["lsb"]
            if mask & bits == bits:
                out[fa] = (value & bits) >> fv["lsb"]
        return out

    def pins_of(self, periph: str | None, fields: Mapping[str, int]) -> list[str]:
        port = GPIO_PERIPH.match((periph or "").split(":")[-1])
        if (periph or "").split(":")[-1] == "SYSCFG":
            out = []
            for fa, value in fields.items():
                line = EXTI_LINE.match(fa.split(":")[-1])
                pin = f"pin:{self.chip_name}:P{chr(ord('A') + value)}{line.group(1)}" if line and value < 26 else None
                if pin and self.L.get(pin):
                    out.append(pin)
            return out
        if not port:
            return []
        out = []
        for fa in fields:
            n = pin_number(fa.split(":")[-1])
            if n is not None:
                pin = f"pin:{self.chip_name}:P{port.group(1)}{n}"
                if self.L.get(pin):
                    out.append(pin)
        return out

    def register_map(self) -> None:
        bases = {f["a"]: int(f["v"]["base"], 16) for f in self.L.facts.values() if f["kind"] == "periph" and f["v"].get("base")}
        self.reg_at: dict[int, str] = {}
        self.fields_of: dict[str, list[str]] = {}
        for f in sorted((f for f in self.L.facts.values() if f["kind"] == "reg" and f["v"]["periph"] in bases), key=lambda f: f["a"]):
            self.reg_at.setdefault(bases[f["v"]["periph"]] + int(f["v"]["offset"], 16), f["a"])
        for f in sorted((f for f in self.L.facts.values() if f["kind"] == "field"), key=lambda f: f["a"]):
            self.fields_of.setdefault(f["v"]["reg"], []).append(f["a"])

    def labels(self, scope: Scope) -> None:
        for name, (_, values) in scope.initializers.items():
            if len(values) < 2:
                continue
            inst = scope.instance(values[0])
            n = scope.value(values[1])
            port = GPIO_PERIPH.match(inst.name) if inst else None
            if port and n is not None and n < 16:
                pin = f"pin:{self.chip_name}:P{port.group(1)}{n}"
                if self.L.get(pin):
                    self.pin_labels.setdefault(pin, set()).add(name)

    def chip_use(self) -> None:
        if not self.chip:
            return
        first = Settled(self.reached, lambda r: r[1].order[0])
        for w in sorted(self.writes, key=lambda w: w.order):
            pname = w.periph.split(":")[-1]
            port = GPIO_PERIPH.match(pname)
            for fa, val in sorted(w.fields.items()):
                fname = fa.split(":")[-1]
                if port:
                    kind, n = gpio_kind(fname)
                    if kind is None:
                        continue
                    pin = f"pin:{self.chip_name}:P{port.group(1)}{n}"
                    if kind in ("BS", "BR"):
                        if val != 1 or w.op == "clear":
                            continue
                        kind, val = "level", "high" if kind == "BS" else "low"
                    first.setdefault((pin, kind), (val, w))
                elif fa in self.gate_of:
                    first.setdefault((self.gate_of[fa], "enabled"), (bool(val) and w.op != "clear", w))
                elif fa in self.clock_of:
                    first.setdefault((self.clock_of[fa], "enabled"), (bool(val) and w.op != "clear", w))
                elif fname.endswith("SRC"):
                    source = self.named_clock(w.names)
                    for clk in self.clocks_of_source(fname[:-3]):
                        if source and source != clk:
                            first.setdefault((clk, "source"), (source, w))
        first.settle()
        pins: dict[str, dict[str, tuple[Any, RegWrite]]] = {}
        for (subject, kind), got in first.items():
            pins.setdefault(subject, {})[kind] = got
        lined: dict[tuple[str, str], set[str]] = {}
        for subject, got in sorted(pins.items()):
            if subject.startswith("periph:"):
                gate = f"gate:{self.chip_name}:{subject.split(':', 2)[2]}"
                self.use("periph", subject, "enabled", got["enabled"][0], [got["enabled"][1]], extra=[gate])
                lined.setdefault(("periph", subject), set()).add("enabled")
                continue
            if subject.startswith("clk:"):
                for setting, (value, w) in sorted(got.items()):
                    self.use("clock", subject, setting, value, [w], extra=[subject] + ([value] if setting == "source" else []))
                    lined.setdefault(("clock", subject), set()).add(setting)
                continue
            labels = sorted(self.pin_labels.get(subject) or [])
            mode = got.get("MODER")
            done = lined.setdefault(("pin", subject), set())
            if mode:
                function, direction = MODE[mode[0]]
                self.use("pin", subject, "function", function, [mode[1]], labels[0] if len(labels) == 1 else None)
                done.add("function")
                if direction:
                    self.use("pin", subject, "direction", direction, [mode[1]])
                    done.add("direction")
                if mode[0] in (0, 3):
                    self.use("pin", subject, "drive", "none", [mode[1]])
                    done.add("drive")
            if "OTYPER" in got and "drive" not in done and mode and got["OTYPER"][0] in DRIVE:
                self.use("pin", subject, "drive", DRIVE[got["OTYPER"][0]], [got["OTYPER"][1]])
                done.add("drive")
            if "PUPDR" in got and got["PUPDR"][0] in PULL:
                self.use("pin", subject, "pull", PULL[got["PUPDR"][0]], [got["PUPDR"][1]])
                done.add("pull")
            if mode and mode[0] in (1, 2) and "OSPEEDR" in got:
                self.use("pin", subject, "speed", SPEED[got["OSPEEDR"][0]], [got["OSPEEDR"][1]])
            if mode and mode[0] == 2 and "AFR" in got:
                self.use("pin", subject, "signal", f"AF{got['AFR'][0]}", [got["AFR"][1]])
            if mode and mode[0] == 1 and "level" in got:
                self.use("pin", subject, "initial-level", got["level"][0], [got["level"][1]])
        self.clock_lines(lined)
        self.irq_lines(lined)
        self.handlers(lined)
        self.fill(lined)

    def use(self, aspect: str, subject: str, setting: str, value: Any, ws: list[RegWrite], label: str | None = None,
            cites: list[dict] | None = None, deps: list[str] | None = None, extra: Iterable[str] = ()) -> None:
        idiom = next((w.idiom for w in ws if w.idiom), None)
        premises = sorted({w.regop for w in ws} | ({idiom} if idiom else set()) | {x for x in extra if self.L.get(x)})
        v = {"aspect": aspect, "subject": subject, "setting": setting, "value": value, "basis": "inferred",
             "how": "idiom" if idiom else "init-code", "label": label}
        self.L.fact(self.use_address(aspect, subject, setting), v,
                    cites if cites is not None else [{"src": self.file_id[w.file], "line": w.line} for w in ws], "proposed", image=self.img,
                    deps=deps if deps is not None else sorted({self.unit_set[w.unit] for w in ws}), premises=premises or None)

    def clock_facts(self) -> None:
        clks = sorted((f for f in self.L.facts.values() if f["kind"] == "clk" and f["status"] == "held" and f["v"].get("chip") == self.chip),
                      key=lambda f: f["a"])
        self.clocks = {f["v"]["name"]: f for f in clks}
        self.clock_of = {f["v"]["enable"]: f["a"] for f in clks if f["v"].get("enable")}
        self.gate_of = {f["v"]["field"]: f["v"]["periph"] for f in self.L.facts.values()
                        if f["kind"] == "gate" and f["status"] == "held" and str(f["v"].get("periph", "")).startswith(f"periph:{self.chip_name}:")}
        self.oscillator_values: dict[str, set[tuple[int, str, int]]] = {}

    def named_clock(self, names: Iterable[str]) -> str | None:
        for name in names:
            for clk in sorted(self.clocks, key=len, reverse=True):
                if name.upper().endswith("_" + clk.upper()):
                    return self.clocks[clk]["a"]
        return None

    def clocks_of_source(self, stem: str) -> list[str]:
        return [f["a"] for name, f in sorted(self.clocks.items()) if stem and (name == stem or re.fullmatch(re.escape(stem) + r"\d+", name))]

    def oscillator_macros(self, scope: Scope) -> None:
        for name, f in self.clocks.items():
            macro = scope.objects.get(f"{name}_VALUE")
            if f["v"].get("role") == "oscillator" and macro and macro.file in self.file_id:
                value = scope.value(macro.body)
                if value:
                    self.oscillator_values.setdefault(f["a"], set()).add((value, macro.file, macro.line))

    def clock_lines(self, lined: dict[tuple[str, str], set[str]]) -> None:
        for subject, found in sorted(self.oscillator_values.items()):
            if len({v for v, _, _ in found}) != 1:
                continue
            value, path, line = sorted(found)[0]
            v = {"aspect": "clock", "subject": subject, "setting": "frequency", "quantity": st.quantity(f"{value} Hz"), "basis": "inferred",
                 "how": "macro"}
            self.L.fact(self.use_address("clock", subject, "frequency"), v, [{"src": self.file_id[p], "line": n} for _, p, n in sorted(found)],
                        "proposed", image=self.img, deps=sorted({self.file_id[p] for _, p, _ in found}), premises=[subject])
            lined.setdefault(("clock", subject), set()).add("frequency")

    def use_address(self, aspect: str, subject: str, setting: str) -> str:
        return self.a("use", aspect, subject.split(":", 2)[-1] + "#" + setting)

    def irq_lines(self, lined: dict[tuple[str, str], set[str]]) -> None:
        first = Settled(self.reached, lambda r: r[1][0][0])
        for row in sorted(self.irq_calls, key=lambda r: r[0]):
            order, call, irqn, prio, unit, path, line = row
            name = irqn[:-len(IRQ_SUFFIX)] if irqn.endswith(IRQ_SUFFIX) else None
            subject = f"irq:{self.chip_name}:{st.esc(name)}" if name else None
            if not subject or self.L.get(subject) is None:
                continue
            kind = NVIC_CALLS[call]
            if kind == "priority":
                if prio is not None:
                    first.setdefault((subject, "priority"), (prio, row))
            else:
                first.setdefault((subject, "enabled"), (kind == "enable", row))
        first.settle()
        for (subject, setting), (value, row) in sorted(first.items()):
            _, _, _, _, unit, path, line = row
            v = {"aspect": "irq", "subject": subject, "setting": setting, "value": value, "basis": "inferred", "how": "init-code"}
            self.L.fact(self.use_address("irq", subject, setting), v, [{"src": self.file_id[path], "line": line}], "proposed",
                        image=self.img, deps=[self.unit_set[unit]])
            lined.setdefault(("irq", subject), set()).add(setting)

    def handlers(self, lined: dict[tuple[str, str], set[str]]) -> None:
        vector = next((s for s in self.elf.sections if s["name"] == ".isr_vector"), None)
        if vector is None:
            return
        funcs = {s.addr: s for s in self.elf.symbols if s.kind == "function"}
        counts: dict[int, int] = {}
        words = {}
        for n in range(vector["size"] // 4):
            w = self.elf.word(vector["addr"] + 4 * n)
            if w:
                words[n] = w & ~1
                counts[w & ~1] = counts.get(w & ~1, 0) + 1
        startup = next((self.unit_set[u.src] for u in self.build.units if u.lang == "asm"), self.all)
        for f in sorted((f for f in self.L.facts.values() if f["kind"] == "irq" and f["v"].get("chip") == self.chip), key=lambda f: f["a"]):
            slot = CORE_VECTORS + f["v"]["number"]
            target = words.get(slot)
            handler = funcs.get(target) if target is not None else None
            if handler is None or (counts[target] > 1 and ("irq", f["a"]) not in lined):
                continue
            unit = self.unit_at(handler.addr)
            v = {"aspect": "irq", "subject": f["a"], "setting": "handler", "value": handler.name, "basis": "read", "how": "build-output"}
            self.L.fact(self.use_address("irq", f["a"], "handler"), v, [{"src": "src:out:elf", "key": f".isr_vector+0x{4 * slot:x}"}],
                        "deterministic", image=self.img, deps=sorted({startup} | ({self.unit_set[unit]} if unit else set())))
            lined.setdefault(("irq", f["a"]), set()).add("handler")

    def fill(self, lined: dict[tuple[str, str], set[str]]) -> None:
        frames = st.contract()["frame"]
        part = self.ctx.hardware.part if self.ctx.hardware else None
        for f in self.L.facts.values():
            if f["kind"] == "pad" and f["v"].get("part") == part and f["v"].get("chip_pin") and f["v"].get("net"):
                lined.setdefault(("pin", f["v"]["chip_pin"]), set())
        for (aspect, subject), done in sorted(lined.items()):
            pin_name = subject.split(":", 2)[-1]
            for setting in frames[aspect]["required"]:
                if setting in done:
                    continue
                address = self.use_address(aspect, subject, setting)
                v = {"aspect": aspect, "subject": subject, "setting": setting, "basis": "inferred", "how": "init-code"}
                if aspect == "pin" and not re.fullmatch(r"P[A-K]\d{1,2}", pin_name):
                    self.L.na(address, v, "not a port pin: no GPIO port register configures it", [subject], self.img)
                elif aspect == "periph" and setting == "clock":
                    self.L.gap(address, v, "no clock fact names the bus or kernel clock that feeds this peripheral: the clock muxes are not in the "
                               "silicon plane", [self.all], self.img)
                elif aspect == "clock" and setting == "source" and (self.L.get(subject) or {"v": {}})["v"].get("role") == "oscillator":
                    self.L.na(address, v, "an oscillator is a root of the clock tree: no clock feeds it", [subject], self.img)
                elif aspect == "clock" and setting == "frequency":
                    self.L.gap(address, v, "no macro or register write the reader resolved states this clock's frequency; a PLL's output is a "
                               "formula of its divider and multiplier fields, which the reader does not evaluate", [self.all], self.img)
                elif aspect == "pin" and setting == "direction" and "function" in done:
                    self.L.gap(address, v, "an alternate-function pin's direction is set by its peripheral, which no register field of the port states",
                               [self.all], self.img)
                else:
                    self.L.gap(address, v, f"no statement the reader resolved sets this {aspect}'s {setting}: the writes found are "
                               "runtime-indexed, go through a pointer the source does not fix, or are absent"
                               + (f"; {self.not_run}" if self.not_run else ""), [self.all], self.img)

    def emulated(self) -> None:
        """The registers as the init code leaves them, from running it: they fill the slots the source does not decide."""
        if self.not_run or not self.chip:
            return
        model = self.register_model()
        core = str(self.L.facts[self.chip + "|*"]["v"].get("core") or "")
        cpu = CPU.get(core.lower().replace("cortex-m", "cm"))
        with self.L.timed("emulate", image=self.img):
            try:
                got = emulate.run(self.ctx.folder / f"{self.build.artifact}.elf", model.values(), self.periph_spans(),
                                  [(r["addr"], r["size"]) for r in self.map.regions], cpu=cpu or "cortex-m7")
            except Exception as e:          # an image the emulator cannot load is an image read from its source alone
                self.unhomed("the init code was not run: the emulator failed", f"{type(e).__name__}: {e}")
                return
        self.L.reader("emulate", emulate.VERSION, code_hash(Path(emulate.__file__)), ["binding"])
        names = {a: r.name for a, r in model.items()}
        self.L.output(EMULATOR_LOG, "emulator-log", f"{self.build.artifact}.emulated", self.all, st.digest(st.canon(emulate.log(got, names))),
                      str(self.ctx.folder), "reader")
        self.outputs.append(EMULATOR_LOG)
        self.guessed = emulate.unmodelled(got, model, self.plain_registers(), self.gates())
        if not cpu:
            self.guessed.append(f"the emulator has no model of the core {core or 'of this chip, which is not named'}")
        for why in self.guessed:
            self.unhomed("the emulated registers are proposed, not read", why)
        self.merge_emulated(self.emulated_slots(got, model))

    def plain_registers(self) -> set[int]:
        """The registers that read back what was written: a port's configuration, and those that hold nothing but clock gates."""
        out = {COPROCESSOR_ACCESS}
        for addr, reg in self.reg_at.items():
            fields = self.fields_of.get(reg, [])
            port = GPIO_PERIPH.match(self.L.facts[reg + "|*"]["v"]["periph"].split(":")[-1])
            if fields and (all(gpio_kind(f.split(":")[-1])[0] in PIN_REGISTERS for f in fields) if port else all(f in self.gate_of for f in fields)):
                out.add(addr)
        return out

    def gates(self) -> dict[int, tuple[int, int] | None]:
        """For each register of a peripheral with a clock gate, the word and the mask of the gate; None when the silicon facts name no gate."""
        of: dict[str, tuple[int, int]] = {}
        for field_addr, periph in self.gate_of.items():
            v = self.L.facts[field_addr + "|*"]["v"]
            if v["reg"] in self.reg_addr:
                of[periph] = (self.reg_addr[v["reg"]], ((1 << v["width"]) - 1) << v["lsb"])
        periphs = {addr: self.L.facts[reg + "|*"]["v"]["periph"] for addr, reg in self.reg_at.items()}
        return {addr: of.get(p) for addr, p in periphs.items() if p.split(":")[-1] not in UNGATED}

    def register_model(self) -> dict[int, emulate.Register]:
        self.reg_addr = {reg: addr for addr, reg in self.reg_at.items()}
        model = {}
        for addr, reg in sorted(self.reg_at.items()):
            v = self.L.facts[reg + "|*"]["v"]
            periph = self.L.facts[v["periph"] + "|*"]["v"]
            fields = [emulate.Field(fv["name"], fv["lsb"], fv["width"]) for fv in (self.L.facts[fa + "|*"]["v"] for fa in self.fields_of.get(reg, []))]
            model[addr] = emulate.Register(addr, f"{periph['name']}.{v['name']}", int(str(v.get("reset") or "0x0"), 16), fields)
        return model

    def periph_spans(self) -> list[tuple[int, int]]:
        spans: dict[int, int] = {}
        for addr, reg in self.reg_at.items():
            base = int(self.L.facts[self.L.facts[reg + "|*"]["v"]["periph"] + "|*"]["v"]["base"], 16)
            spans[base] = max(spans.get(base, 0), addr - base + emulate.WORD)
        return sorted(spans.items())

    def emulated_slots(self, got: emulate.Run, model: Mapping[int, emulate.Register]) -> dict[str, dict]:
        per_reg = got.by_register()
        changed: dict[tuple[int, str], emulate.Write] = {}
        for addr, writes in per_reg.items():
            reg = model.get(addr)
            before = reg.reset if reg else 0
            for w in writes:
                for f in reg.fields if reg else []:
                    if emulate.field_of(before, f) != emulate.field_of(w.after, f):
                        changed[(addr, f.name)] = w
                before = w.after
        out: dict[str, dict] = {}

        def put(aspect: str, subject: str, setting: str, value: Any, w: emulate.Write, addr: int | None, extra: Iterable[str] = (),
                key: str | None = None) -> None:
            reg = self.reg_at.get(addr) if addr is not None else None
            by = self.use_address("periph", self.L.facts[reg + "|*"]["v"]["periph"], "parameter." + self.L.facts[reg + "|*"]["v"]["name"]) \
                if reg else None
            out[self.use_address(aspect, subject, setting)] = {"aspect": aspect, "subject": subject, "setting": setting, "value": value,
                                                               "write": w, "by": by, "extra": sorted(set(extra)),
                                                               "key": key or (model[addr].name if addr in model else None)}

        for addr, writes in sorted(per_reg.items()):
            reg = self.reg_at.get(addr)
            if reg is None:
                continue
            v = self.L.facts[reg + "|*"]["v"]
            if st.esc(v["name"]) != v["name"]:
                continue
            put("periph", v["periph"], "parameter." + v["name"], got.values[addr], writes[-1], None, [v["periph"]], model[addr].name)
            if v["name"] in VALUE_SETTINGS:
                put("periph", v["periph"], VALUE_SETTINGS[v["name"]], got.values[addr], writes[-1], addr, [v["periph"]])
        for field_addr, owner in sorted(list(self.gate_of.items()) + list(self.clock_of.items())):
            fv = self.L.facts[field_addr + "|*"]["v"]
            addr = self.reg_addr.get(fv["reg"])
            w = changed.get((addr, fv["name"])) if addr is not None else None
            if w is None:
                continue
            value = bool(emulate.field_of(got.values[addr], emulate.Field(fv["name"], fv["lsb"], fv["width"])))
            if owner.startswith("periph:"):
                put("periph", owner, "enabled", value, w, addr, [f"gate:{self.chip_name}:{owner.split(':', 2)[2]}"])
            else:
                put("clock", owner, "enabled", value, w, addr, [owner])
        self.emulated_pins(got, model, per_reg, changed, put)
        self.emulated_irqs(got, put)
        self.emulated_rates(got, model, changed, put)
        return out

    def emulated_rates(self, got: emulate.Run, model: Mapping[int, emulate.Register], changed: Mapping[tuple[int, str], emulate.Write],
                       put: Any) -> None:
        """Whether an oscillator runs a crystal, and the clock each SPI and I2C master makes of the clock tree the registers leave."""
        at = {reg.name: addr for addr, reg in model.items()}
        value = lambda name: got.values.get(at[name], model[at[name]].reset) if name in at else None

        def field(register: str, name: str) -> int | None:
            f = next((f for f in model[at["RCC." + register]].fields if f.name == name), None) if "RCC." + register in at else None
            return emulate.field_of(value("RCC." + register), f) if f else None

        for name, register in (("HSE", "CR"), ("LSE", "BDCR")):
            w, clk = changed.get((at.get("RCC." + register), name + "ON")), self.clocks.get(name)
            bypass = field(register, name + "BYP")
            if w and clk and field(register, name + "ON") and bypass is not None:
                put("clock", clk["a"], "mode", "bypass" if bypass else "crystal", w, at["RCC." + register], [clk["a"]])
        if not self.chip_name.startswith(clockmath.H743):
            return
        known = {self.L.facts[a + "|*"]["v"]["name"]: next(iter(rows))[0] for a, rows in self.oscillator_values.items() if len({r[0] for r in rows}) == 1}
        by_register = got.by_register()
        for name in sorted(self.L.facts[f["a"] + "|*"]["v"]["name"] for f in list(self.L.facts.values()) if f["kind"] == "periph"
                           and f["v"].get("chip") == self.chip):
            sets = next((r for r in ("CFG1", "TIMINGR") if by_register.get(at.get(f"{name}.{r}"))), None)
            if sets is None or not name.startswith(("SPI", "I2C")):
                continue
            tree = clockmath.Registers(field, known.get)
            kernel = tree.kernel(name)
            registers = {r: value(f"{name}.{r}") for r in ("CFG1", "CFG2", "TIMINGR", "CR1")}
            rate = clockmath.spi_rate(registers, kernel) if sets == "CFG1" else \
                clockmath.i2c_rate(registers["TIMINGR"], kernel, not (registers["CR1"] or 0) >> clockmath.ANFOFF & 1) if kernel else None
            if rate:
                addr = at[f"{name}.{sets}"]
                rcc = [self.use_address("periph", f"periph:{self.chip_name}:RCC", "parameter." + r) for r in sorted(tree.used)]
                put("periph", f"periph:{self.chip_name}:{name}", "speed", st.quantity(clockmath.hertz(rate)), by_register[addr][-1], addr, rcc)

    def emulated_pins(self, got: emulate.Run, model: Mapping[int, emulate.Register], per_reg: Mapping[int, list[emulate.Write]],
                      changed: Mapping[tuple[int, str], emulate.Write], put: Any) -> None:
        pins: dict[str, dict[str, tuple[int, emulate.Write | None, int]]] = {}
        levels: dict[str, tuple[tuple[int, bool], str, emulate.Write, int]] = {}
        where: dict[tuple[str, str], int] = {}
        for addr, reg in sorted(model.items()):
            port = GPIO_PERIPH.match(reg.name.split(".")[0])
            if not port:
                continue
            writes = per_reg.get(addr, [])
            for f in reg.fields:
                kind, n = gpio_kind(f.name)
                level_bit = OUTPUT_FIELD.match(f.name) if reg.name.split(".")[1] == "ODR" else None
                if level_bit:
                    kind, n = "OD", int(level_bit.group(1))
                pin = f"pin:{self.chip_name}:P{port.group(1)}{n}" if kind else None
                if pin is None or self.L.get(pin) is None:
                    continue
                if kind in ("BS", "BR", "OD"):
                    for w in writes:
                        bit = emulate.field_of(w.value << ((w.addr & 3) * BYTE_BITS), f)
                        if kind == "OD" or bit:
                            rank = (w.seq, kind == "BS")
                            level = "high" if kind == "BS" or (kind == "OD" and bit) else "low"
                            if pin not in levels or levels[pin][0] < rank:
                                levels[pin] = (rank, level, w, addr)
                    continue
                if kind in PIN_REGISTERS:
                    where[(pin, kind)] = addr
                    pins.setdefault(pin, {})[kind] = (emulate.field_of(got.values[addr], f), changed.get((addr, f.name)) or (writes[-1] if writes else None),
                                                      addr if (addr, f.name) in changed else -1)
        for pin, got_fields in sorted(pins.items()):
            if all(addr < 0 for _, _, addr in got_fields.values()) or "MODER" not in got_fields:
                continue
            mode, mode_w, _ = got_fields["MODER"]
            if mode_w is None:
                continue

            def setting(kind: str) -> tuple[int, emulate.Write, int]:
                value, w, _ = got_fields[kind]
                return value, w or mode_w, where[(pin, kind)]

            function, direction = MODE[mode]
            m_addr = where[(pin, "MODER")]
            put("pin", pin, "function", function, mode_w, m_addr)
            if direction:
                put("pin", pin, "direction", direction, mode_w, m_addr)
            if mode in (0, 3):
                put("pin", pin, "drive", "none", mode_w, m_addr)
            elif "OTYPER" in got_fields and got_fields["OTYPER"][0] in DRIVE:
                value, w, addr = setting("OTYPER")
                put("pin", pin, "drive", DRIVE[value], w, addr)
            if "PUPDR" in got_fields and got_fields["PUPDR"][0] in PULL:
                value, w, addr = setting("PUPDR")
                put("pin", pin, "pull", PULL[value], w, addr)
            if mode in (1, 2) and "OSPEEDR" in got_fields:
                value, w, addr = setting("OSPEEDR")
                put("pin", pin, "speed", SPEED[value], w, addr)
            if mode == 2 and "AFR" in got_fields:
                value, w, addr = setting("AFR")
                put("pin", pin, "signal", f"AF{value}", w, addr)
            if mode == 1 and pin in levels:
                _, level, w, addr = levels[pin]
                put("pin", pin, "initial-level", level, w, addr)

    def emulated_irqs(self, got: emulate.Run, put: Any) -> None:
        by_number = {f["v"]["number"]: f["a"] for f in self.L.facts.values() if f["kind"] == "irq" and f["v"].get("chip") == self.chip}
        bits = self.base.value(PRIO_BITS)
        for w in got.writes:
            word = w.addr & ~3
            if NVIC_ISER <= word < NVIC_ISER + 4 * NVIC_WORDS or NVIC_ICER <= word < NVIC_ICER + 4 * NVIC_WORDS:
                setting = NVIC_ISER <= word < NVIC_ISER + 4 * NVIC_WORDS
                base = NVIC_ISER if setting else NVIC_ICER
                value = w.value << ((w.addr & 3) * BYTE_BITS)
                for b in range(32):
                    irq = by_number.get(32 * ((word - base) // 4) + b)
                    if value >> b & 1 and irq:
                        put("irq", irq, "enabled", setting, w, None, [irq], f"NVIC.{'ISER' if setting else 'ICER'}{(word - base) // 4}")
            elif NVIC_IPR <= w.addr < NVIC_IPR + NVIC_LINES and bits:
                for k in range(w.size):
                    irq = by_number.get(w.addr - NVIC_IPR + k)
                    if irq:
                        prio = ((w.value >> (BYTE_BITS * k)) & 0xFF) >> (BYTE_BITS - bits)
                        put("irq", irq, "priority", prio, w, None, [irq], f"NVIC.IPR{(w.addr - NVIC_IPR + k) // 4}")

    def emulated_cites(self, slot: Mapping[str, Any]) -> list[dict]:
        w = slot["write"]
        out = [{"src": EMULATOR_LOG, "key": slot["key"]}]
        for path, line in ((w.file, w.line), (w.caller_file, w.caller_line)):
            rel = self.tree.resolve(path) if path else None
            if rel in self.file_id and line and {"src": self.file_id[rel], "line": line} not in out:
                out.append({"src": self.file_id[rel], "line": line})
        return out

    def merge_emulated(self, slots: Mapping[str, Mapping[str, Any]]) -> None:
        """A slot the source left open takes the emulated value; one the source inferred cites the run, and states the value it differs in."""
        certain = not self.guessed and EMULATED not in st.contract()["how"]["inferred_only"]
        basis, prov = ("read", "deterministic") if certain else ("inferred", "proposed")
        why = "; ".join(self.guessed) or "every step was modelled; the contract lists this source as inferred only"
        for address, slot in sorted(slots.items()):
            held = self.L.facts.get(address + "|*")
            cites = self.emulated_cites(slot)
            premises = sorted({x for x in [slot["by"], *slot["extra"]] if x and (x in slots or self.L.get(x))})
            if held is None or held["status"] == "gap":
                self.L.facts.pop(address + "|*", None)
                v = {"aspect": slot["aspect"], "subject": slot["subject"], "setting": slot["setting"],
                     "quantity" if st.is_quantity(slot["value"]) else "value": slot["value"], "basis": basis, "how": EMULATED}
                self.L.fact(address, v, cites, prov, image=self.img, premises=premises or None,
                            basis=None if certain else {"by": "emulate", "text": why})
                continue
            if held["status"] != "held" or held["v"].get("basis") != "inferred" or held["v"].get("how") == EMULATED:
                continue
            held["cites"] += [c for c in cites if c["src"] == EMULATOR_LOG and c not in held["cites"]]
            if slot["by"] and slot["by"] in slots:
                held["premises"] = sorted(set(held.get("premises") or []) | {slot["by"]})
            static = held["v"].get("value", held["v"].get("quantity"))
            if static != slot["value"] and slot["by"] and slot["by"] in slots:
                held["v"]["stated"] = [*(held["v"].get("stated") or []), {"by": slot["by"], "value": slot["value"]}]


class Settled(dict):
    def __init__(self, reached: int, rank: Any):
        super().__init__()
        self.reached, self.rank, self.rows = reached, rank, {}

    def setdefault(self, key: Any, value: Any) -> Any:
        self.rows.setdefault(key, []).append(value)
        return value

    def settle(self) -> "Settled":
        for key, rows in self.rows.items():
            inside = [r for r in rows if self.rank(r) < self.reached]
            self[key] = inside[-1] if inside else rows[0]
        return self


def gpio_kind(name: str) -> tuple[str | None, int | None]:
    for kind, pat in GPIO_FIELDS.items():
        m = pat.match(name)
        if m:
            return kind, int(next(g for g in m.groups() if g is not None))
    return None, None


def pin_number(name: str) -> int | None:
    kind, n = gpio_kind(name)
    return n if kind else None


def split_statements(text: str) -> list[str]:
    return [t for t, _ in split_body(text)]


def strip_control(text: str) -> tuple[str, list[str]]:
    conditions = []
    for _ in range(MAX_EXPAND):
        text = CONTROL.sub("", text).strip()
        m = re.match(r"(?:if|while|for|switch)\s*\(", text)
        if not m:
            break
        close = balanced(text, m.end() - 1)
        if close < 0:
            break
        conditions.append(text[m.end():close])
        text = text[close + 1:].strip()
    return text, conditions


def reg_ops(text: str) -> list[tuple[str, str, list[str]]]:
    out = []
    body, conditions = strip_control(text)
    taken = []
    for m in re.finditer(r"\b(" + "|".join(REG_OPS) + r")\s*\(", body):
        close = balanced(body, m.end() - 1)
        if close < 0:
            continue
        args = split_top(body[m.end():close])
        if not args or "->" not in args[0]:
            continue
        op = REG_OPS[m.group(1)]
        values = args[1:3] if op == "modify" else (["0"] if m.group(1) == "CLEAR_REG" else args[1:2])
        out.append((op, args[0], values))
        taken.append((m.start(), close))
    if not taken:
        a = re.match(r"^([^=;]*?->[^=;]*?)\s*(\|=|&=|\^=|(?<![=!<>])=(?!=))\s*(.+)$", body)
        if a and balanced_ok(a.group(1)):
            lvalue, op, rhs = a.group(1).strip(), a.group(2), a.group(3).strip()
            if op == "=":
                out.append(("write", lvalue, [rhs]))
            elif op == "|=":
                out.append(("set", lvalue, [rhs]))
            elif op == "&=" and rhs.startswith("~"):
                out.append(("clear", lvalue, [rhs[1:]]))
            else:
                out.append(("modify" if op == "&=" else "toggle", lvalue, []))
            body = rhs
    for cond in conditions + [body]:
        for m in re.finditer(r"\b([A-Za-z_]\w*)\s*->\s*([A-Za-z_]\w*(?:\s*\[[^\]]*\])?)", cond):
            if any(s <= m.start() <= e for s, e in taken):
                continue
            out.append(("read", f"{m.group(1)}->{m.group(2)}", []))
    return out


def balanced_ok(text: str) -> bool:
    return text.count("(") == text.count(")") and text.count("{") == text.count("}")


def guards_in(code: str, start: int, end: int) -> list[tuple[int, str, str, Any]]:
    out = []
    for m in IF.finditer(code, start, end):
        close = balanced(code, m.end() - 1)
        if close < 0 or close > end:
            continue
        cond = code[m.end():close]
        k = close + 1
        while k < end and code[k].isspace():
            k += 1
        if k < end and code[k] == "{":
            inner_end = balanced(code, k)
            if inner_end < 0:
                continue
            parts = [p for p in split_top(code[k + 1:inner_end], ";") if p]
            if len(parts) != 1 or "{" in code[k + 1:inner_end]:
                continue
            stmt = collapse(parts[0])
        else:
            semi = k
            depth = 0
            while semi < end and not (code[semi] == ";" and depth == 0):
                depth += code[semi] in "([{"
                depth -= code[semi] in ")]}"
                semi += 1
            stmt = collapse(code[k:semi])
            if "{" in stmt:
                continue
        r = re.fullmatch(r"return\b\s*(.*)", stmt)
        if r:
            text = r.group(1).strip()
            value: Any = int(re.sub(r"[uUlL]+$", "", text), 0) if NUMBER.match(text) and not text.lower().startswith("0b") else (text or None)
            out.append((m.start(), cond, "return", value))
        elif stmt in ("break", "continue"):
            out.append((m.start(), cond, stmt, None))
        elif re.fullmatch(r"goto\s+\w+", stmt):
            out.append((m.start(), cond, "goto", stmt.split()[1]))
        else:
            c = re.fullmatch(r"([A-Za-z_][\w:.]*(?:->\w+)*)\s*\((.*)\)", stmt)
            if c and c.group(1) not in KEYWORDS:
                out.append((m.start(), cond, "call", c.group(1)))
    return out


def nvic_calls(text: str) -> list[tuple[str, list[str]]]:
    out = []
    for m in re.finditer(r"\b(" + "|".join(NVIC_CALLS) + r")\s*\(", text):
        close = balanced(text, m.end() - 1)
        if close > 0:
            out.append((m.group(1), split_top(text[m.end():close])))
    return out


def read(ctx: Any, image: Mapping[str, Any]) -> dict:
    return Reader(ctx, image).run()


def source_versions(sources: Iterable[Mapping[str, Any]], roots: Mapping[str, Path], request: Mapping[str, Any]) -> dict[str, str | None]:
    """The compiler as the build folder names it now; with no build folder it stands as built. This reader takes no other slice."""
    return {s["id"]: tool_version(s, roots) for s in sources if s["kind"] == "tool" and s.get("role") == "compiler"}


def tool_version(source: Mapping[str, Any], roots: Mapping[str, Path]) -> str | None:
    build = roots.get(str(source.get("root") or BUILD_ROOT))
    path = Path(build) / str(source.get("path") or MAKEFILE) if build else None
    if path is not None and path.is_file():
        m = TOOLCHAIN.search(read_text(path))
        return st.digest(m.group(1)) if m else None
    return source.get("version")


def cmsis_header(path: str) -> bool:
    return "/CMSIS/" in f"/{path}"
