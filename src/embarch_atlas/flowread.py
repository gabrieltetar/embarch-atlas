from __future__ import annotations

import gzip
import hashlib
import re
import struct
from pathlib import Path
from typing import Iterable, Iterator

from .dt import Elf

SHT_PROGBITS = 1
SHF_ALLOC = 2
SHF_EXECINSTR = 4
MAX_STR = 256

FN_HEAD_RE = re.compile(r"^([0-9a-fA-F]+) <(.+)>:\s*$")
BRANCH_RE = re.compile(r"\t(?:bl|blx|b|beq|bne|bcs|bcc|bmi|bpl|bhi|bls|bge|blt|bgt|ble|cbz|cbnz)(?:\.w|\.n)?\t"
                       r"(?:\w+,\s*)?([0-9a-fA-F]+) <[^>]+>")
INDIRECT_RE = re.compile(r"\t(?:blx\tr\d+|blx\t(?:ip|sb|sl|fp)|bx\tr(?:[0-9]|1[0-2])\b)")
WORD_RE = re.compile(r"\.word\t0x([0-9a-fA-F]+)")
PC_RE = re.compile(r"^\s*([0-9a-fA-F]+):")

DIE_RE = re.compile(r"^\s*<(\d+)><([0-9a-f]+)>: Abbrev Number: (\d+)(?: \(DW_TAG_(\w+)\))?")
AT_RE = re.compile(r"^\s*<[0-9a-f]+>\s+DW_AT_(\w+)\s*:\s?(.*)$")
REF_RE = re.compile(r"<0x([0-9a-f]+)>")
ADDR_LOC_RE = re.compile(r"\(DW_OP_addr: ([0-9a-f]+)\)\s*$")
PLUS_RE = re.compile(r"DW_OP_plus_uconst: (\d+)")
INDIRECT_NAME_RE = re.compile(r"^\(indirect (?:line )?string, offset: 0x[0-9a-f]+\): (.*)$")

TYPE_TAGS = {"structure_type", "union_type", "typedef", "const_type", "volatile_type", "pointer_type", "array_type",
             "subrange_type", "subroutine_type", "atomic_type", "restrict_type", "member"}
QUAL_TAGS = {"typedef", "const_type", "volatile_type", "atomic_type", "restrict_type"}
ATTRS = {"name": "name", "type": "type", "abstract_origin": "origin", "specification": "spec", "location": "loc",
         "data_member_location": "off", "byte_size": "size", "upper_bound": "ub", "count": "count",
         "low_pc": "lo", "entry_pc": "entry", "inline": "inline", "declaration": "decl", "decl_line": "line"}


class Image:
    def __init__(self, sections: list[dict], is64: bool, end: str, sha16: str, machine: int = 0):
        self.sections = sorted(sections, key=lambda s: s["addr"])
        self.is64 = is64
        self.end = end
        self.sha16 = sha16
        self.machine = machine
        self.p = 8 if is64 else 4

    @classmethod
    def from_elf(cls, path: Path) -> "Image":
        e = Elf(path)
        secs = []
        for s in e.sections:
            if not s["flags"] & SHF_ALLOC or not s["size"]:
                continue
            data = e.data[s["off"]:s["off"] + s["size"]] if s["type"] == SHT_PROGBITS else None
            secs.append({"name": str(s.get("name", "")), "addr": s["addr"], "size": s["size"], "type": s["type"],
                         "flags": s["flags"], "bytes": data})
        machine = struct.unpack_from(e.end + "H", e.data, 18)[0]
        return cls(secs, e.is64, e.end, hashlib.sha256(e.data).hexdigest()[:16], machine)

    @classmethod
    def from_dump(cls, doc: dict) -> "Image":
        secs = []
        for s in doc["sections"]:
            data = bytes.fromhex(s["hex"]) if s.get("hex") is not None else None
            secs.append({**{k: v for k, v in s.items() if k != "hex"}, "bytes": data})
        return cls(secs, doc["bits"] == 64, "<" if doc["endian"] == "little" else ">", doc["sha16"], doc.get("machine", 0))

    def dump(self) -> dict:
        out = []
        for s in self.sections:
            keep = s["bytes"] is not None and not s["flags"] & SHF_EXECINSTR
            out.append({"name": s["name"], "addr": s["addr"], "size": s["size"], "type": s["type"], "flags": s["flags"],
                        "hex": s["bytes"].hex() if keep else None})
        return {"bits": 64 if self.is64 else 32, "endian": "little" if self.end == "<" else "big",
                "machine": self.machine, "sha16": self.sha16, "sections": out}

    def section_at(self, addr: int | None) -> str | None:
        if addr is None:
            return None
        for s in self.sections:
            if s["addr"] <= addr < s["addr"] + s["size"]:
                return s["name"]
        return None

    def read(self, addr: int | None, n: int) -> bytes | None:
        if addr is None:
            return None
        for s in self.sections:
            if s["bytes"] is not None and s["addr"] <= addr and addr + n <= s["addr"] + s["size"]:
                o = addr - s["addr"]
                return s["bytes"][o:o + n]
        return None

    def uint(self, addr: int | None, n: int) -> int | None:
        b = self.read(addr, n)
        if b is None:
            return None
        return int.from_bytes(b, "little" if self.end == "<" else "big")

    def sint(self, addr: int | None, n: int) -> int | None:
        v = self.uint(addr, n)
        if v is None:
            return None
        return v - (1 << (8 * n)) if v >= 1 << (8 * n - 1) else v

    def ptr(self, addr: int | None) -> int | None:
        return self.uint(addr, self.p)

    def cstr(self, addr: int | None) -> str | None:
        if not addr:
            return None
        for s in self.sections:
            if s["bytes"] is not None and s["addr"] <= addr < s["addr"] + s["size"]:
                o = addr - s["addr"]
                raw = s["bytes"][o:o + MAX_STR]
                z = raw.find(b"\0")
                if z < 0:
                    return None
                txt = raw[:z].decode("utf-8", "replace")
                return txt if txt and all(32 <= ord(c) < 127 for c in txt) else None
        return None


def parse_disasm(text: str) -> dict[int, dict]:
    fns: dict[int, dict] = {}
    cur = None
    for line in text.splitlines():
        m = FN_HEAD_RE.match(line)
        if m:
            cur = fns.setdefault(int(m[1], 16), {"name": m[2], "calls": [], "sites": [], "words": [], "indirect": 0})
            continue
        if cur is None:
            continue
        b = BRANCH_RE.search(line)
        if b:
            t = int(b[1], 16)
            if t not in cur["calls"]:
                cur["calls"].append(t)
            pc = PC_RE.match(line)
            if pc:
                cur["sites"].append((int(pc[1], 16), t))
            continue
        w = WORD_RE.search(line)
        if w:
            v = int(w[1], 16)
            if v not in cur["words"]:
                cur["words"].append(v)
            continue
        if INDIRECT_RE.search(line):
            cur["indirect"] += 1
    return fns


def open_text(path: Path) -> Iterator[str]:
    p = Path(path)
    if p.suffix == ".gz":
        with gzip.open(p, "rt", encoding="utf-8") as f:
            yield from f
    else:
        with open(p, encoding="utf-8") as f:
            yield from f


def _value(key: str, v: str):
    if key == "name":
        m = INDIRECT_NAME_RE.match(v)
        return (m[1] if m else v).strip()
    if key in ("type", "origin", "spec"):
        m = REF_RE.search(v)
        return int(m[1], 16) if m else None
    if key == "loc":
        m = ADDR_LOC_RE.search(v)
        return int(m[1], 16) if m else None
    if key == "off":
        v = v.strip()
        if v.isdigit():
            return int(v)
        m = PLUS_RE.search(v)
        return int(m[1]) if m else None
    if key in ("size", "ub", "count", "line"):
        try:
            return int(v.split()[0], 0)
        except (ValueError, IndexError):
            return None
    if key in ("lo", "entry"):
        try:
            return int(v.split()[0], 16)
        except (ValueError, IndexError):
            return None
    if key in ("inline", "decl"):
        try:
            return int(v.split()[0])
        except (ValueError, IndexError):
            return 1
    return v


class Dwarf:
    def __init__(self):
        self.dies: dict[int, dict] = {}
        self.inlines: list[tuple[int, int]] = []
        self.var_at: dict[int, int] = {}
        self.vars_by_name: dict[str, list[int]] = {}
        self.structs: dict[str, int] = {}
        self.concrete: dict[int, int] = {}
        self.cus = 0

    @classmethod
    def parse(cls, lines: Iterable[str]) -> "Dwarf":
        d = cls()
        dies = d.dies
        stack: list[tuple[int, str | None, bool]] = []
        cur: dict | None = None
        for line in lines:
            m = DIE_RE.match(line)
            if m:
                depth, off, tag = int(m[1]), int(m[2], 16), m[4]
                del stack[depth:]
                if tag is None:
                    cur = None
                    continue
                parent = stack[-1] if stack else None
                keep = d._keep(tag, depth, parent)
                stack.append((off, tag, keep))
                if keep:
                    cur = {"t": tag, "p": parent[0] if parent else None, "d": depth}
                    dies[off] = cur
                else:
                    cur = None
                if tag == "compile_unit":
                    d.cus += 1
                continue
            if cur is None:
                continue
            a = AT_RE.match(line)
            if a and a[1] in ATTRS:
                key = ATTRS[a[1]]
                val = _value(key, a[2])
                if val is not None:
                    cur[key] = val
        d._index()
        return d

    def _keep(self, tag: str, depth: int, parent: tuple | None) -> bool:
        if tag in TYPE_TAGS or tag in ("compile_unit", "subprogram", "inlined_subroutine"):
            if parent and parent[1] == "inlined_subroutine" and tag != "inlined_subroutine":
                return False
            return parent is None or parent[2] or tag in ("subprogram", "inlined_subroutine") or tag in TYPE_TAGS
        if tag in ("variable", "formal_parameter"):
            if depth <= 1:
                return True
            if parent and parent[1] == "subprogram" and parent[2]:
                p = self.dies.get(parent[0]) or {}
                return bool(p.get("inline"))
            return False
        return False

    def _index(self) -> None:
        for off, die in self.dies.items():
            t = die["t"]
            if t == "inlined_subroutine":
                pc = die.get("lo") if die.get("lo") is not None else die.get("entry")
                if die.get("origin") is not None:
                    self.inlines.append((pc, die["origin"]))
            elif t == "variable":
                if die.get("loc") is not None:
                    tp = self._attr(off, "type")
                    if tp is not None:
                        self.var_at[die["loc"]] = tp
                name = self._attr(off, "name")
                if name and die.get("d", 0) <= 1:
                    self.vars_by_name.setdefault(name, []).append(off)
            elif t in ("structure_type", "union_type") and die.get("name") and not die.get("decl"):
                self.structs.setdefault(die["name"], off)
            elif t == "subprogram" and die.get("lo") is not None:
                self.concrete[die["lo"]] = off

    def _attr(self, off: int, key: str, depth: int = 0):
        die = self.dies.get(off)
        if die is None or depth > 4:
            return None
        if key in die:
            return die[key]
        for via in ("spec", "origin"):
            if die.get(via) is not None:
                v = self._attr(die[via], key, depth + 1)
                if v is not None:
                    return v
        return None

    def name(self, off: int | None) -> str | None:
        return self._attr(off, "name") if off is not None else None

    def strip(self, off: int | None) -> int | None:
        seen = 0
        while off is not None and seen < 16:
            die = self.dies.get(off)
            if die is None or die["t"] not in QUAL_TAGS:
                return off
            off = die.get("type")
            seen += 1
        return off

    def tag(self, off: int | None) -> str | None:
        die = self.dies.get(off) if off is not None else None
        return die["t"] if die else None

    def struct_name(self, off: int | None) -> str | None:
        off = self.strip(off)
        die = self.dies.get(off) if off is not None else None
        if die and die["t"] in ("structure_type", "union_type"):
            return die.get("name")
        return None

    def pointee(self, off: int | None) -> int | None:
        off = self.strip(off)
        die = self.dies.get(off) if off is not None else None
        if die and die["t"] == "pointer_type":
            return self.strip(die.get("type"))
        return None

    def pointee_struct(self, off: int | None) -> str | None:
        return self.struct_name(self.pointee(off))

    def is_fn_ptr(self, off: int | None) -> bool:
        p = self.pointee(off)
        return self.tag(p) == "subroutine_type"

    def array(self, off: int | None) -> tuple[int | None, int | None]:
        off = self.strip(off)
        die = self.dies.get(off) if off is not None else None
        if not die or die["t"] != "array_type":
            return None, None
        n = None
        for o, c in self.children(off):
            if c["t"] == "subrange_type":
                n = c["count"] if c.get("count") is not None else (c["ub"] + 1 if c.get("ub") is not None and c["ub"] < 1 << 30 else None)
                break
        return self.strip(die.get("type")), n

    def children(self, off: int) -> list[tuple[int, dict]]:
        idx = getattr(self, "_kids", None)
        if idx is None:
            idx = {}
            for o, die in self.dies.items():
                if die.get("p") is not None:
                    idx.setdefault(die["p"], []).append(o)
            for v in idx.values():
                v.sort()
            self._kids = idx
        return [(o, self.dies[o]) for o in idx.get(off, [])]

    def size(self, off: int | None) -> int | None:
        off = self.strip(off)
        die = self.dies.get(off) if off is not None else None
        if not die:
            return None
        if die.get("size") is not None:
            return die["size"]
        if die["t"] == "array_type":
            el, n = self.array(off)
            es = self.size(el)
            return es * n if es is not None and n is not None else None
        return None

    def members(self, off: int | None, base: int = 0, prefix: str = "", depth: int = 0) -> list[tuple[str, int, int | None]]:
        off = self.strip(off)
        die = self.dies.get(off) if off is not None else None
        if not die or die["t"] not in ("structure_type", "union_type") or depth > 4:
            return []
        out = []
        for _o, c in self.children(off):
            if c["t"] != "member":
                continue
            moff = base + (c.get("off") or 0)
            tp = c.get("type")
            nm = c.get("name")
            if nm is None:
                out += self.members(tp, moff, prefix, depth + 1)
                continue
            out.append((prefix + nm, moff, tp))
            inner = self.strip(tp)
            if self.tag(inner) in ("structure_type", "union_type"):
                out += self.members(inner, moff, prefix + nm + ".", depth + 1)
        return out

    def member_offset(self, struct: str, path: str) -> int | None:
        off = self.structs.get(struct)
        for nm, o, _t in self.members(off):
            if nm == path:
                return o
        return None

    def type_at(self, addr: int, name: str | None = None) -> int | None:
        tp = self.var_at.get(addr)
        if tp is None and name:
            offs = self.vars_by_name.get(name) or []
            types = {self._attr(o, "type") for o in offs} - {None}
            if len(types) == 1:
                tp = types.pop()
        return tp


def symbol_lines(syms: list[dict]) -> dict[int, tuple[str, int]]:
    return {s["addr"]: (s["file"], s["line"]) for s in syms if s.get("file") and s.get("line")}
