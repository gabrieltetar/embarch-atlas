"""Run a Cortex-M image from its reset vector to its main loop and keep every peripheral register it writes.

The peripherals are plain storage: a read gives back what was last written, or the reset value. A poll that never ends that way is
answered with the values that could end it, one after another, and kept as a stub. `unmodelled` says which steps of a run were such
guesses, or rest on hardware the storage does not behave like. No interrupt is ever delivered: the values are what the init code leaves.
"""
from __future__ import annotations

import bisect
import hashlib
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

VERSION = "0.1.0"
PT_LOAD = 1
SHT_SYMTAB = 2
STT_OBJECT = 1
STT_FUNC = 2
PAGE = 0x1000
WORD = 4
SCS_BASE = 0xE000E000
SCS_SIZE = 0x1000
CHUNK = 200_000
BUDGET = 400_000_000
POLL_READS = 3
SMALL_FIELD_BITS = 3
FULL = 0xFFFFFFFF
VECTOR_SECTIONS = (".isr_vector", ".vectors", ".vector_table", "rom_start", ".intvecs")
SCHEDULER_STARTS = ("vTaskStartScheduler", "xPortStartScheduler", "osKernelStart", "tx_kernel_enter", "rt_system_scheduler_start",
                    "k_sched_start", "z_cstart", "OSStart", "chSysInit")
MAIN = "main"
WFI = 0xBF30
WFE = 0xBF20
ABSOLUTE = re.compile(r"^(?:/|[A-Za-z]:[\\/])")

STOP_MAIN_LOOP = "main-loop"
STOP_SCHEDULER = "scheduler-start"
STOP_WFI = "wait-for-interrupt"
STOP_BUDGET = "budget"
STOP_WAITS = "waits"
STOP_FAULT = "fault"
STOPS_AT_WORK = (STOP_MAIN_LOOP, STOP_SCHEDULER, STOP_WFI)
RESETS = re.compile(r"^RCC\.\w*RSTR?\d*$")
STOP_REASONS = (STOP_MAIN_LOOP, STOP_SCHEDULER, STOP_WFI, STOP_BUDGET, STOP_WAITS, STOP_FAULT)


def uleb(data: bytes, i: int) -> tuple[int, int]:
    out, shift = 0, 0
    while True:
        b = data[i]
        i += 1
        out |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return out, i


def sleb(data: bytes, i: int) -> tuple[int, int]:
    out, shift = 0, 0
    while True:
        b = data[i]
        i += 1
        out |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            if b & 0x40:
                out -= 1 << shift
            return out, i


def cstring(data: bytes, i: int) -> tuple[str, int]:
    end = data.index(b"\0", i)
    return data[i:end].decode("utf-8", "replace"), end + 1


def joined(directory: str, name: str) -> str:
    if not directory or ABSOLUTE.match(name):
        return name
    sep = "\\" if "\\" in directory and "/" not in directory else "/"
    return directory.rstrip("/\\") + sep + name


@dataclass
class Symbol:
    name: str
    addr: int
    size: int


@dataclass
class Segment:
    vaddr: int
    paddr: int
    data: bytes
    memsz: int
    offset: int = 0


class Image:
    def __init__(self, path: Path):
        data = Path(path).read_bytes()
        if data[:4] != b"\x7fELF" or data[4] != 1 or data[5] != 1:
            raise ValueError(f"{path} is not a 32-bit little-endian ELF")
        self.data = data
        self.entry, phoff, shoff = struct.unpack_from("<III", data, 0x18)
        phentsize, phnum, shentsize, shnum, shstrndx = struct.unpack_from("<HHHHH", data, 0x2A)
        self.segments: list[Segment] = []
        for k in range(phnum):
            p_type, offset, vaddr, paddr, filesz, memsz, _, _ = struct.unpack_from("<IIIIIIII", data, phoff + k * phentsize)
            if p_type == PT_LOAD and memsz:
                self.segments.append(Segment(vaddr, paddr, data[offset:offset + filesz], memsz, offset))
        raw = [struct.unpack_from("<IIIIIIIIII", data, shoff + k * shentsize) for k in range(shnum)]
        names = raw[shstrndx] if shnum else None
        self.sections: dict[str, dict] = {}
        for r in raw:
            name = cstring(data, names[4] + r[0])[0] if names else ""
            self.sections[name] = {"type": r[1], "flags": r[2], "addr": r[3], "offset": r[4], "size": r[5], "link": r[6]}
        self.functions: list[Symbol] = []
        self.objects: dict[str, Symbol] = {}
        for r in raw:
            if r[1] != SHT_SYMTAB:
                continue
            strtab = raw[r[6]]
            for k in range(r[5] // 16):
                name_off, value, size, info, _, shndx = struct.unpack_from("<IIIBBH", data, r[4] + 16 * k)
                if info & 0xF not in (STT_FUNC, STT_OBJECT) or not shndx:
                    continue
                name = cstring(data, strtab[4] + name_off)[0]
                if name and info & 0xF == STT_FUNC:
                    self.functions.append(Symbol(name, value & ~1, size))
                elif name:
                    self.objects.setdefault(name, Symbol(name, value, size))
        self.functions.sort(key=lambda s: (s.addr, -s.size, s.name))
        self.starts = [s.addr for s in self.functions]
        self.lines = LineTable(self)

    def section_bytes(self, name: str) -> bytes:
        s = self.sections.get(name)
        return self.data[s["offset"]:s["offset"] + s["size"]] if s and s["type"] != 8 else b""

    def function_at(self, addr: int) -> Symbol | None:
        k = bisect.bisect_right(self.starts, addr) - 1
        while k >= 0:
            s = self.functions[k]
            if s.addr <= addr < s.addr + max(s.size, 1):
                return s
            if s.addr + max(s.size, 1) <= addr and s.size:
                return None
            k -= 1
        return None

    def named(self, name: str) -> list[Symbol]:
        return [s for s in self.functions if s.name == name]

    def file_offset(self, addr: int) -> int | None:
        for seg in self.segments:
            for start in (seg.vaddr, seg.paddr):
                if start <= addr < start + len(seg.data):
                    return seg.offset + addr - start
        return None

    def flash_word(self, addr: int) -> int | None:
        for seg in self.segments:
            if seg.paddr <= addr and addr + WORD <= seg.paddr + len(seg.data):
                return int.from_bytes(seg.data[addr - seg.paddr:addr - seg.paddr + WORD], "little")
        return None

    def code_halfword(self, addr: int) -> int | None:
        for seg in self.segments:
            if seg.vaddr <= addr and addr + 2 <= seg.vaddr + len(seg.data):
                return int.from_bytes(seg.data[addr - seg.vaddr:addr - seg.vaddr + 2], "little")
        return None

    def vector_base(self) -> int:
        for name in VECTOR_SECTIONS:
            s = self.sections.get(name)
            if s and s["size"]:
                return s["addr"]
        return min(seg.paddr for seg in self.segments if seg.data)


class LineTable:
    def __init__(self, image: Image):
        self.rows: list[tuple[int, str | None, int]] = []
        data = image.section_bytes(".debug_line")
        strings = image.section_bytes(".debug_line_str")
        debug_str = image.section_bytes(".debug_str")
        i = 0
        while i + 4 <= len(data):
            try:
                i = self._unit(data, i, strings, debug_str)
            except (IndexError, ValueError, struct.error):
                break
        self.rows.sort(key=lambda r: (r[0], r[1] is not None))
        self.addrs = [r[0] for r in self.rows]

    def _unit(self, data: bytes, i: int, line_str: bytes, debug_str: bytes) -> int:
        length, = struct.unpack_from("<I", data, i)
        offset_size = 4
        i += 4
        if length == 0xFFFFFFFF:
            length, = struct.unpack_from("<Q", data, i)
            offset_size = 8
            i += 8
        end = i + length
        version, = struct.unpack_from("<H", data, i)
        i += 2
        address_size = 4
        if version >= 5:
            address_size = data[i]
            i += 2
        header_length = int.from_bytes(data[i:i + offset_size], "little")
        i += offset_size
        program = i + header_length
        min_inst = data[i]
        i += 1
        if version >= 4:
            i += 1
        line_base = struct.unpack_from("<b", data, i + 1)[0]
        line_range = data[i + 2]
        opcode_base = data[i + 3]
        lengths = list(data[i + 4:i + 4 + opcode_base - 1])
        i += 4 + opcode_base - 1
        if version >= 5:
            dirs, i = self._entries(data, i, offset_size, line_str, debug_str)
            files_raw, i = self._entries(data, i, offset_size, line_str, debug_str)
            directories = [d.get(1, "") for d in dirs]
            files = [joined(directories[f.get(2, 0)] if f.get(2, 0) < len(directories) else "", f.get(1, "")) for f in files_raw]
            first = 0
        else:
            directories = [""]
            while data[i]:
                text, i = cstring(data, i)
                directories.append(text)
            i += 1
            files = []
            while data[i]:
                name, i = cstring(data, i)
                d, i = uleb(data, i)
                _, i = uleb(data, i)
                _, i = uleb(data, i)
                files.append(joined(directories[d] if d < len(directories) else "", name))
            first = 1
        i = program
        address, file_no, line = 0, 1, 1
        while i < end:
            op = data[i]
            i += 1
            if op >= opcode_base:
                adj = op - opcode_base
                address += (adj // line_range) * min_inst
                line += line_base + adj % line_range
                self._row(address, files, file_no - first, line)
            elif op == 0:
                n, i = uleb(data, i)
                sub = data[i]
                if sub == 1:
                    self.rows.append((address, None, 0))
                    address, file_no, line = 0, 1, 1
                elif sub == 2:
                    address = int.from_bytes(data[i + 1:i + 1 + address_size], "little")
                elif sub == 3 and version < 5:
                    name, j = cstring(data, i + 1)
                    d, _ = uleb(data, j)
                    files.append(joined(directories[d] if d < len(directories) else "", name))
                i += n
            elif op == 1:
                self._row(address, files, file_no - first, line)
            elif op == 2:
                n, i = uleb(data, i)
                address += n * min_inst
            elif op == 3:
                n, i = sleb(data, i)
                line += n
            elif op == 4:
                file_no, i = uleb(data, i)
            elif op == 8:
                address += ((255 - opcode_base) // line_range) * min_inst
            elif op == 9:
                address += struct.unpack_from("<H", data, i)[0]
                i += 2
            else:
                for _ in range(lengths[op - 1] if op - 1 < len(lengths) else 0):
                    _, i = uleb(data, i)
        return end

    def _entries(self, data: bytes, i: int, offset_size: int, line_str: bytes, debug_str: bytes) -> tuple[list[dict[int, Any]], int]:
        count = data[i]
        i += 1
        formats = []
        for _ in range(count):
            kind, i = uleb(data, i)
            form, i = uleb(data, i)
            formats.append((kind, form))
        n, i = uleb(data, i)
        out = []
        for _ in range(n):
            row: dict[int, Any] = {}
            for kind, form in formats:
                value, i = self._form(data, i, form, offset_size, line_str, debug_str)
                row[kind] = value
            out.append(row)
        return out, i

    @staticmethod
    def _form(data: bytes, i: int, form: int, offset_size: int, line_str: bytes, debug_str: bytes) -> tuple[Any, int]:
        if form == 0x08:
            return cstring(data, i)
        if form in (0x1F, 0x0E):
            off = int.from_bytes(data[i:i + offset_size], "little")
            return cstring(line_str if form == 0x1F else debug_str, off)[0], i + offset_size
        if form == 0x0F:
            return uleb(data, i)
        sizes = {0x0B: 1, 0x05: 2, 0x06: 4, 0x07: 8, 0x1E: 16}
        if form in sizes:
            return int.from_bytes(data[i:i + sizes[form]], "little"), i + sizes[form]
        if form == 0x09:
            n, i = uleb(data, i)
            return data[i:i + n], i + n
        raise ValueError(f"DWARF form 0x{form:x} in a line table header")

    def _row(self, address: int, files: list[str], index: int, line: int) -> None:
        self.rows.append((address, files[index] if 0 <= index < len(files) else None, line))

    def at(self, addr: int) -> tuple[str | None, int | None]:
        k = bisect.bisect_right(self.addrs, addr) - 1
        if k < 0:
            return None, None
        _, path, line = self.rows[k]
        return (path, line) if path is not None else (None, None)


@dataclass
class Field:
    name: str
    lsb: int
    width: int


@dataclass
class Register:
    addr: int
    name: str
    reset: int = 0
    fields: list[Field] = field(default_factory=list)


@dataclass
class Write:
    seq: int
    addr: int
    size: int
    value: int
    after: int
    pc: int
    function: str | None
    file: str | None
    line: int | None
    caller: str | None = None
    caller_file: str | None = None
    caller_line: int | None = None


@dataclass
class Stub:
    addr: int
    register: str | None
    fields: list[str]
    stored: int
    answer: int
    reads: int
    pc: int
    function: str | None
    file: str | None
    line: int | None
    exhausted: bool = False


@dataclass
class Run:
    stop: str
    detail: str
    pc: int
    function: str | None
    file: str | None
    line: int | None
    instructions: int
    seconds: float
    writes: list[Write]
    stubs: list[Stub]
    values: dict[int, int]
    last_write: dict[int, int]
    unmapped: list[dict]
    reached: list[str]
    reads: list[int] = field(default_factory=list)          # the peripheral words the run read

    def by_register(self) -> dict[int, list[Write]]:
        out: dict[int, list[Write]] = {}
        for w in self.writes:
            out.setdefault(w.addr & ~3, []).append(w)
        return out


def thumb_size(hw: int) -> int:
    return 4 if hw >> 11 in (0b11101, 0b11110, 0b11111) else 2


def sign(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def branch_target(image: Image, at: int) -> tuple[int | None, bool]:
    hw = image.code_halfword(at)
    if hw is None:
        return None, False
    if hw >> 11 == 0b11100:
        return at + 4 + sign((hw & 0x7FF) << 1, 12), True
    if thumb_size(hw) == 4:
        lo = image.code_halfword(at + 2)
        if lo is not None and hw >> 11 == 0b11110 and lo >> 14 == 0b10 and lo & 0x1000:
            s = (hw >> 10) & 1
            j1, j2 = (lo >> 13) & 1, (lo >> 11) & 1
            i1, i2 = 1 - (j1 ^ s), 1 - (j2 ^ s)
            offset = (s << 24) | (i1 << 23) | (i2 << 22) | ((hw & 0x3FF) << 12) | ((lo & 0x7FF) << 1)
            return at + 4 + sign(offset, 25), True
    return None, False


def scan(image: Image, sym: Symbol) -> list[tuple[int, int]]:
    out, at = [], sym.addr
    while at < sym.addr + sym.size:
        hw = image.code_halfword(at)
        if hw is None:
            break
        out.append((at, hw))
        at += thumb_size(hw)
    return out


def loop_heads(image: Image, sym: Symbol) -> list[int]:
    heads = []
    for at, _ in scan(image, sym):
        target, unconditional = branch_target(image, at)
        if unconditional and target is not None and sym.addr <= target <= at:
            heads.append(target)
    return sorted(set(heads))


def sleeps(image: Image) -> list[int]:
    return sorted({at for sym in image.functions if sym.size for at, hw in scan(image, sym) if hw in (WFI, WFE)})


class Peripherals:
    def __init__(self, registers: Iterable[Register], image: Image):
        self.registers = {r.addr: r for r in registers}
        self.image = image
        self.values: dict[int, int] = {a: r.reset & FULL for a, r in self.registers.items()}
        self.writes: list[Write] = []
        self.last_write: dict[int, int] = {}
        self.stubs: list[Stub] = []
        self.sites: dict[tuple[int, int], dict] = {}
        self.entries: dict[int, int] = {}
        self.uc: Any = None
        self.count = 0
        self.reads: set[int] = set()

    def word(self, addr: int) -> int:
        return self.values.get(addr, self.registers[addr].reset if addr in self.registers else 0)

    def where(self) -> tuple[int, str | None, str | None, int | None]:
        import unicorn.arm_const as A
        pc = self.uc.reg_read(A.UC_ARM_REG_PC) & ~1
        sym = self.image.function_at(pc)
        path, line = self.image.lines.at(pc)
        return pc, sym.name if sym else None, path, line

    def read(self, uc: Any, offset: int, size: int, base: int) -> int:
        addr = base + offset
        word = addr & ~3
        self.reads.add(word)
        value = self.word(word)
        pc, fn, path, line = self.where()
        site = self.sites.get((pc, word))
        if site is None:
            site = self.sites[(pc, word)] = {"reads": 0, "cursor": -1, "candidates": None, "fn": fn, "path": path, "line": line,
                                             "stored": value}
        site["reads"] += 1
        self.count += 1
        site["last"] = self.count
        if site["stored"] != value:
            site.update(reads=1, cursor=-1, candidates=None, stored=value)
        if site["reads"] > POLL_READS:
            if site["candidates"] is None:
                site["candidates"] = self.candidates(word, value)
            step = (site["reads"] - 1) // POLL_READS - 1
            site["cursor"] = min(step, len(site["candidates"]) - 1)
            value = site["candidates"][site["cursor"]]
        shift = (addr - word) * 8
        return (value >> shift) & ((1 << (size * 8)) - 1)

    def write(self, uc: Any, offset: int, size: int, value: int, base: int) -> None:
        addr = base + offset
        word = addr & ~3
        shift = (addr - word) * 8
        mask = ((1 << (size * 8)) - 1) << shift
        after = (self.word(word) & ~mask) | ((value << shift) & mask)
        self.values[word] = after & FULL
        pc, fn, path, line = self.where()
        self.close(word)
        self.last_write[word] = len(self.writes)
        caller, caller_path, caller_line = self.caller(pc)
        self.writes.append(Write(len(self.writes), addr, size, value & ((1 << (size * 8)) - 1), after & FULL, pc, fn, path, line, caller,
                                 caller_path, caller_line))

    def caller(self, pc: int) -> tuple[str | None, str | None, int | None]:
        sym = self.image.function_at(pc)
        lr = self.entries.get(sym.addr) if sym else None
        if lr is None:
            return None, None, None
        site = (lr & ~1) - 2
        outer = self.image.function_at(site)
        path, line = self.image.lines.at(site)
        return outer.name if outer else None, path, line

    def close(self, word: int, final: bool = False) -> None:
        for (pc, addr), site in list(self.sites.items()):
            if addr != word:
                continue
            if site["cursor"] >= 0:
                answer = site["candidates"][site["cursor"]]
                reg = self.registers.get(addr)
                changed = [f.name for f in (reg.fields if reg else []) if field_of(answer, f) != field_of(site["stored"], f)]
                exhausted = final and site["cursor"] == len(site["candidates"]) - 1
                self.stubs.append(Stub(addr, reg.name if reg else None, changed, site["stored"], answer, site["reads"], pc, site["fn"],
                                       site["path"], site["line"], exhausted))
            del self.sites[(pc, addr)]

    def finish(self) -> None:
        for word in sorted({a for _, a in self.sites}):
            self.close(word, final=True)

    def candidates(self, word: int, value: int) -> list[int]:
        reg = self.registers.get(word)
        out: list[int] = []
        fields = sorted(reg.fields, key=lambda f: f.lsb) if reg and reg.fields else [Field(str(b), b, 1) for b in range(32)]
        for f in fields:
            mask = ((1 << f.width) - 1) << f.lsb
            if f.width == 1:
                out.append(value ^ mask)
            elif f.width <= SMALL_FIELD_BITS:
                out += [(value & ~mask) | (x << f.lsb) for x in range(1 << f.width) if (x << f.lsb) != value & mask]
        out += [FULL, 0, value ^ FULL]
        unique: list[int] = []
        for x in out:
            if x & FULL != value and x & FULL not in unique:
                unique.append(x & FULL)
        return unique


def field_of(value: int, f: Field) -> int:
    return (value >> f.lsb) & ((1 << f.width) - 1)


def page_blocks(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    pages = sorted({p for start, size in ranges for p in range(start & ~(PAGE - 1), start + size, PAGE)})
    out: list[list[int]] = []
    for p in pages:
        if out and out[-1][0] + out[-1][1] == p:
            out[-1][1] += PAGE
        else:
            out.append([p, PAGE])
    return [(a, s) for a, s in out]


def ram_blocks(image: Image, regions: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    spans = [(s.vaddr, s.memsz) for s in image.segments] + [(s.paddr, max(len(s.data), 1)) for s in image.segments] + list(regions)
    return page_blocks(spans)


def run(elf: Path, registers: Iterable[Register], spaces: Iterable[tuple[int, int]], regions: Iterable[tuple[int, int]] = (),
        budget: int = BUDGET, stop_at: Iterable[str] = SCHEDULER_STARTS, cpu: str = "cortex-m7") -> Run:
    import unicorn as U
    import unicorn.arm_const as A
    started = time.monotonic()
    image = Image(elf)
    periph = Peripherals(registers, image)
    uc = U.Uc(U.UC_ARCH_ARM, U.UC_MODE_THUMB | U.UC_MODE_MCLASS)
    uc.ctl_set_cpu_model(CPU_MODELS[cpu])
    periph.uc = uc
    mmio = page_blocks(list(spaces) + [(SCS_BASE, SCS_SIZE)])
    taken: list[tuple[int, int]] = []
    for base, size in mmio:
        uc.mmio_map(base, size, periph.read, base, periph.write, base)
        taken.append((base, size))
    for base, size in ram_blocks(image, regions):
        for start, length in carve(base, size, taken):
            uc.mem_map(start, length)
            taken.append((start, length))
    for seg in image.segments:
        if seg.data:
            uc.mem_write(seg.paddr, seg.data)
    unmapped: list[dict] = []

    def on_unmapped(uc: Any, access: int, address: int, size: int, value: int, data: Any) -> bool:
        page = address & ~(PAGE - 1)
        if any(b <= page < b + s for b, s in taken):
            return False
        uc.mem_map(page, PAGE)
        taken.append((page, PAGE))
        pc = uc.reg_read(A.UC_ARM_REG_PC) & ~1
        sym = image.function_at(pc)
        unmapped.append({"addr": address, "access": "write" if access == U.UC_MEM_WRITE_UNMAPPED else "read", "pc": pc,
                         "function": sym.name if sym else None})
        return True

    uc.hook_add(U.UC_HOOK_MEM_READ_UNMAPPED | U.UC_HOOK_MEM_WRITE_UNMAPPED, on_unmapped)
    vectors = image.vector_base()
    sp, reset = image.flash_word(vectors) or 0, image.flash_word(vectors + WORD) or image.entry
    uc.reg_write(A.UC_ARM_REG_MSP, sp)
    uc.reg_write(A.UC_ARM_REG_SP, sp)
    exits: dict[int, str] = {}
    for name in stop_at:
        for sym in image.named(name):
            exits.setdefault(sym.addr, f"{STOP_SCHEDULER}:{name}")
    for at in sleeps(image):
        exits.setdefault(at, STOP_WFI)
    for sym in image.named(MAIN):
        for head in loop_heads(image, sym):
            exits.setdefault(head, STOP_MAIN_LOOP)
    uc.ctl_exits_enabled(True)
    uc.ctl_set_exits(sorted(exits) or [0xFFFFFFFE])
    reached: set[str] = set()
    starts = {s.addr: s.name for s in image.functions}

    def on_block(uc: Any, address: int, size: int, data: Any) -> None:
        name = starts.get(address)
        if name is not None:
            reached.add(name)
            periph.entries[address] = uc.reg_read(A.UC_ARM_REG_LR)

    uc.hook_add(U.UC_HOOK_BLOCK, on_block)
    pc, count, stop, detail = reset & ~1, 0, STOP_BUDGET, ""
    seen: dict[tuple, str] = {}
    ram = [(s.vaddr, s.memsz) for s in image.segments]
    while True:
        step = min(CHUNK, budget - count)
        if step <= 0:
            stop, detail = STOP_BUDGET, f"{budget} instructions"
            break
        before, mark = count, periph.count
        try:
            uc.emu_start(pc | 1, 0, 0, step)
        except U.UcError as e:
            pc = uc.reg_read(A.UC_ARM_REG_PC) & ~1
            stop, detail = STOP_FAULT, str(e)
            break
        pc = uc.reg_read(A.UC_ARM_REG_PC) & ~1
        count = before + step
        if pc in exits:
            stop = exits[pc].split(":", 1)[0]
            detail = exits[pc].split(":", 1)[1] if ":" in exits[pc] else ""
            break
        state = (pc,) + tuple(uc.reg_read(r) for r in CORE_REGS)
        if state in seen:
            memory = digest_memory(uc, ram)
            if seen[state] == memory:
                stop, detail = STOP_WAITS, waits_on(periph, mark)
                break
            seen[state] = memory
        else:
            seen[state] = digest_memory(uc, ram) if len(seen) < 4096 else ""
    periph.finish()
    sym = image.function_at(pc)
    path, line = image.lines.at(pc)
    return Run(stop, detail, pc, sym.name if sym else None, path, line, count, round(time.monotonic() - started, 3), periph.writes,
               periph.stubs, dict(sorted(periph.values.items())), dict(periph.last_write), unmapped, sorted(reached), sorted(periph.reads))


def carve(base: int, size: int, taken: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out = [(base, size)]
    for b, s in taken:
        nxt = []
        for start, length in out:
            end = start + length
            if b + s <= start or b >= end:
                nxt.append((start, length))
                continue
            if b > start:
                nxt.append((start, b - start))
            if b + s < end:
                nxt.append((b + s, end - b - s))
        out = nxt
    return out


def digest_memory(uc: Any, spans: list[tuple[int, int]]) -> str:
    h = hashlib.sha256()
    for start, size in spans:
        try:
            h.update(bytes(uc.mem_read(start, size)))
        except Exception:
            h.update(b"?")
    return h.hexdigest()


def waits_on(periph: Peripherals, mark: int) -> str:
    sites = [(p, a) for (p, a), s in periph.sites.items() if s.get("last", 0) > mark]
    if sites:
        names = sorted({periph.registers[a].name if a in periph.registers else f"0x{a:08x}" for _, a in sites})
        return "a peripheral read no tried value ends: " + ", ".join(names)
    return "a loop that reads no peripheral: an interrupt or another context would end it"


def _cpu_models() -> dict[str, int]:
    try:
        import unicorn.arm_const as A
    except ImportError:
        return {}
    return {"cortex-m0": A.UC_CPU_ARM_CORTEX_M0, "cortex-m3": A.UC_CPU_ARM_CORTEX_M3, "cortex-m4": A.UC_CPU_ARM_CORTEX_M4,
            "cortex-m7": A.UC_CPU_ARM_CORTEX_M7, "cortex-m33": A.UC_CPU_ARM_CORTEX_M33}


def _core_regs() -> tuple[int, ...]:
    try:
        import unicorn.arm_const as A
    except ImportError:
        return ()
    return tuple(getattr(A, f"UC_ARM_REG_R{n}") for n in range(13)) + (A.UC_ARM_REG_SP, A.UC_ARM_REG_LR, A.UC_ARM_REG_XPSR)


CPU_MODELS = _cpu_models()
CORE_REGS = _core_regs()


def unmodelled(r: Run, model: Mapping[int, Register], plain: Iterable[int], gates: Mapping[int, tuple[int, int] | None]) -> list[str]:
    """Why the values of a run are not certain, one reason a kind of step; none when the storage behaved as the chip does all the way.

    `plain` are the registers that read back what was written. `gates` gives, for a register whose peripheral has to be clocked before
    a write to it holds, the word and the mask of its clock gate, or None when the gate is not known."""
    name = lambda a: model[a].name if a in model else f"0x{a:08x}"
    named = lambda words: ", ".join(sorted({name(a) for a in words})[:4]) + (" and more" if len({name(a) for a in words}) > 4 else "")
    held = {a: x.reset for a, x in model.items()}
    dark, unknown, resets = set(), set(), set()
    for w in r.writes:
        word = w.addr & ~3
        gate = gates.get(word, ())
        if gate is None:
            unknown.add(word)
        elif gate and held.get(gate[0], 0) & gate[1] != gate[1]:
            dark.add(word)
        if RESETS.search(name(word)):
            resets.add(word)
        held[word] = w.after
    status = set(r.reads) - set(plain)
    return [text for hit, text in (
        (r.stop not in STOPS_AT_WORK, f"the run stopped before the main loop: {r.stop}{f', {r.detail}' if r.detail else ''}"),
        (r.stubs, f"a poll was answered with a guessed value: {named(x.addr for x in r.stubs)}"),
        (status, f"the code read registers the hardware changes by itself: {named(status)}"),
        (r.unmapped, "the code reached memory no peripheral or region of the image holds"),
        (unknown, f"it is not known whether the peripheral was clocked when it was written: {named(unknown)}"),
        (dark, f"the peripheral was written with its clock off: {named(dark)}"),
        (resets, f"the code reset peripherals, which the emulator does not: {named(resets)}")) if hit]


def available() -> bool:
    return bool(CPU_MODELS)


def log(r: Run, names: Mapping[int, str] | None = None) -> dict:
    names = names or {}

    def name(addr: int) -> str:
        return names.get(addr & ~3) or f"0x{addr & ~3:08x}"

    return {"stop": r.stop, "detail": r.detail, "pc": f"0x{r.pc:08x}", "function": r.function, "file": r.file, "line": r.line,
            "instructions_at_most": r.instructions,
            "writes": [{"seq": w.seq, "register": name(w.addr), "addr": f"0x{w.addr:08x}", "size": w.size, "value": f"0x{w.value:x}",
                        "after": f"0x{w.after:x}", "function": w.function, "file": w.file, "line": w.line, "caller": w.caller,
                        "caller_file": w.caller_file, "caller_line": w.caller_line} for w in r.writes],
            "stubs": [{"register": s.register or name(s.addr), "fields": s.fields, "stored": f"0x{s.stored:x}", "answer": f"0x{s.answer:x}",
                       "reads": s.reads, "function": s.function, "file": s.file, "line": s.line, "exhausted": s.exhausted} for s in r.stubs],
            "values": {name(a): f"0x{v:x}" for a, v in r.values.items() if a in r.last_write},
            "unmapped": [{**u, "addr": f"0x{u['addr']:08x}", "pc": f"0x{u['pc']:08x}"} for u in r.unmapped], "reached": r.reached}
