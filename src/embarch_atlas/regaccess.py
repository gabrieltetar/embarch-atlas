from __future__ import annotations

import re
from collections import defaultdict

HEAD = re.compile(r"^([0-9a-f]+) <(.+)>:$")
WORD = re.compile(r"^\.word$")
REG = r"(?:r\d+|ip|lr|sl|fp|sb)"
LIT = re.compile(rf"^({REG}), \[pc, #(-?\d+)\]\s*[;@]\s*\(([0-9a-f]+)")
IMM = re.compile(rf"^({REG}), #(-?(?:0x[0-9a-f]+|\d+))")
ARITH3 = re.compile(rf"^({REG}), ({REG}), #(-?(?:0x[0-9a-f]+|\d+))")
MOVREG = re.compile(rf"^({REG}), ({REG})$")
MEM = re.compile(rf"\[({REG})(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\](!?)(?:, #(-?(?:0x[0-9a-f]+|\d+)))?")
LOADSTORE = re.compile(r"^(ldr|str)(b|h|sb|sh|d|ex|exb|exh)?(\.w|\.n)?$")
DEST = re.compile(rf"^({REG})\b")
CALL_CLOBBERS = ("r0", "r1", "r2", "r3", "ip", "lr")
NO_DEST = re.compile(r"^(str\w*|cmp|cmn|tst|teq|b(l|x|lx)?(eq|ne|cs|cc|hs|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le|al)?|cbn?z|it\w*|push|nop|dmb|dsb|isb|cpsi[de])$")


def _num(s: str) -> int:
    return int(s, 0)


def _split(line: str) -> tuple[int, str, str] | None:
    parts = [p for p in line.split("\t")]
    if len(parts) < 2 or not parts[0].strip().endswith(":"):
        return None
    try:
        pc = int(parts[0].strip()[:-1], 16)
    except ValueError:
        return None
    rest = parts[1:]
    if len(rest) >= 2 and re.fullmatch(r"[0-9a-f]{2,8}( [0-9a-f]{2,8})?\s*", rest[0]):
        rest = rest[1:]
    return pc, rest[0].strip(), "\t".join(rest[1:]).strip()


def literals(text: str) -> dict[int, int]:
    out = {}
    for line in text.splitlines():
        s = _split(line)
        if s and WORD.match(s[1]):
            try:
                out[s[0]] = int(s[2].split()[0], 16)
            except (ValueError, IndexError):
                continue
    return out


def accesses(text: str) -> dict[str, list[tuple[int, int, str]]]:
    words = literals(text)
    out: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
    fn, regs = None, {}
    for line in text.splitlines():
        m = HEAD.match(line)
        if m:
            fn, regs = m[2], {}
            continue
        s = _split(line) if fn else None
        if not s:
            continue
        pc, op, ops = s
        base = op.split(".")[0]
        lit = LIT.match(ops)
        if base == "ldr" and lit:
            v = words.get(int(lit[3], 16))
            if v is None:
                regs.pop(lit[1], None)
            else:
                regs[lit[1]] = v
            continue
        if LOADSTORE.match(op) and (mm := MEM.search(ops)):
            r = mm[1]
            if r in regs:
                addr = (regs[r] + _num(mm[2] or "0")) & 0xFFFFFFFF
                out[fn].append((pc, addr, op))
                if mm[3]:
                    regs[r] = addr
                elif mm[4]:
                    regs[r] = (regs[r] + _num(mm[4])) & 0xFFFFFFFF
            if op.startswith("ldr") and (d := DEST.match(ops)) and d[1] != r:
                regs.pop(d[1], None)
            continue
        if base in ("movw", "mov", "movs") and (mm := IMM.match(ops)):
            regs[mm[1]] = _num(mm[2]) & 0xFFFFFFFF
            continue
        if base == "movt" and (mm := IMM.match(ops)):
            if mm[1] in regs:
                regs[mm[1]] = ((_num(mm[2]) & 0xFFFF) << 16) | (regs[mm[1]] & 0xFFFF)
            continue
        if base in ("mov", "movs") and (mm := MOVREG.match(ops)):
            if mm[2] in regs:
                regs[mm[1]] = regs[mm[2]]
            else:
                regs.pop(mm[1], None)
            continue
        arith = base.rstrip("sw") if base.startswith(("add", "sub")) else None
        if arith in ("add", "sub"):
            sign = 1 if arith == "add" else -1
            if (mm := ARITH3.match(ops)):
                if mm[2] in regs:
                    regs[mm[1]] = (regs[mm[2]] + sign * _num(mm[3])) & 0xFFFFFFFF
                else:
                    regs.pop(mm[1], None)
                continue
            if (mm := IMM.match(ops)):
                if mm[1] in regs:
                    regs[mm[1]] = (regs[mm[1]] + sign * _num(mm[2])) & 0xFFFFFFFF
                continue
        if base in ("bl", "blx"):
            for r in CALL_CLOBBERS:
                regs.pop(r, None)
            continue
        if base == "pop":
            for r in re.findall(REG, ops):
                regs.pop(r, None)
            continue
        if not NO_DEST.match(base) and (d := DEST.match(ops)):
            regs.pop(d[1], None)
    return dict(out)


def blocks_at(addr: int, blocks: list[dict]) -> list[str]:
    hit = [b for b in blocks if b["base"] <= addr < b["base"] + b["size"]]
    if len(hit) < 2:
        return [b["name"] for b in hit]
    mapped = [b for b in hit if (addr - b["base"]) in set(b.get("regs") or [])]
    return sorted(b["name"] for b in (mapped or hit))


def charge(text: str, blocks: list[dict]) -> dict[str, dict[str, list[int]]]:
    out: dict[str, dict[str, list[int]]] = {}
    if not blocks:
        return out
    lo = min(b["base"] for b in blocks)
    hi = max(b["base"] + b["size"] for b in blocks)
    for fn, accs in accesses(text).items():
        for _pc, addr, _op in accs:
            if lo <= addr < hi:
                for name in blocks_at(addr, blocks):
                    out.setdefault(fn, {}).setdefault(name, [])
                    if addr not in out[fn][name]:
                        out[fn][name].append(addr)
    return out
