from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable

from ..factstore import store as st
from . import stores as stores_mod
from .view import tail

CHARS_PER_TOKEN = 4
BUDGET_TOKENS = {"small": 600, "4k": 4000}
ROLE_ORDER = ["schematic", "bom", "datasheet", "reference-manual", "svd", "manual", "prd", "standard", "note", "family-table"]
PART_FIRST = re.compile(r"^(U|J|P|Q|D|Y|X|K|F|L|SW|BT|IC|CN)\d", re.I)
ADDRESS_FORMS = (
    "part:<board>:<ref>", "pad:<board>:<ref>:<pad>", "net:<board>:<net>", "mate:<board>:<ref>:<pad>", "pin:<chip>:<pin>",
    "periph:<chip>:<periph>", "reg:<chip>:<periph>:<reg>", "field:<chip>:<periph>:<reg>:<field>", "irq:<chip>:<name>",
    "use:<image>:pin|periph|clock|irq:<name>#<setting>", "node:<image>:<path>", "prop:<image>:<path>#<property>",
    "sym:<image>:CONFIG_<name>", "dev:<image>:<path>", "symb:<image>:<symbol>", "const:<image>:<name>",
    "type:<part type>", "limit|timing|tpin|tpass|treg|quirk|strap:<type>:<id>", "req:<id>", "std:<standard>:<id>",
)


def natural(text: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", text)]


def newest(stores: dict[str, st.Store]) -> st.Store:
    return stores[stores_mod.newest(stores)[0]]


def documents(s: st.Store) -> list[str]:
    by_role: dict[str, list[str]] = {}
    for src in s.sources.values():
        if src["kind"] == "document":
            name = src["id"].split(":", 2)[2]
            by_role.setdefault(src.get("role") or "document", []).append(name)
    out = []
    for role in sorted(by_role, key=lambda r: ROLE_ORDER.index(r) if r in ROLE_ORDER else 99):
        out.append(f"{role} " + ", ".join(sorted(by_role[role])))
    return out


def images(stores: Iterable[st.Store]) -> list[str]:
    seen = {}
    for s in stores:
        for i in s.manifest.get("images") or []:
            plat = (i.get("platform") or {}).get("name")
            what = i.get("binding") if plat in (None, i.get("binding")) else f"{i.get('binding')} on {plat}"
            seen[i["id"]] = f"{i['id']} ({what}{', not built' if not i.get('built') else ''})"
    return [seen[k] for k in sorted(seen)]


def part_types(s: st.Store) -> list[str]:
    refs: dict[str, list[str]] = {}
    for f in s.by_kind.get("part", []):
        t = (f.get("v") or {}).get("type")
        if t:
            refs.setdefault(t, []).append(tail(f["a"]))
    return [f"{tail(t)} ({', '.join(sorted(r, key=natural))})" for t, r in sorted(refs.items())]


def small(stores: dict[str, st.Store]) -> list[str]:
    s = newest(stores)
    m = s.manifest
    boards = [f"{tail(f['a'])} (rev {(f.get('v') or {}).get('revision')})" for f in s.by_kind.get("board", [])]
    chips = [f"{(f.get('v') or {}).get('part')} ({f['a']})" for f in s.by_kind.get("chip", [])]
    mcu = sorted({i.get("part") for i in m.get("images") or [] if i.get("part")})
    configs = [c["id"] for c in m.get("hardware") or []]
    lines = [
        f"# Hardware atlas map: {m.get('project')}",
        "",
        "The `embarch-atlas` server answers from a fact store built for the commit at HEAD; this map names what it holds.",
        "",
        f"- Boards: {', '.join(boards) or 'none'}; hardware configuration {', '.join(configs) or 'none'}.",
        f"- MCU: {', '.join(chips) or 'none'}" + (f", fitted as {', '.join(mcu)}." if mcu else "."),
        f"- Images: {', '.join(images(stores.values()))}.",
        f"- Part types with a datasheet: {'; '.join(part_types(s)) or 'none'}.",
        "- Documents: " + "; ".join(documents(s)) + ".",
        "- Address forms: " + ", ".join(f"`{x}`" for x in ADDRESS_FORMS) + ".",
    ]
    return lines


def wide(stores: dict[str, st.Store], budget_chars: int) -> list[str]:
    lines = small(stores)
    s = newest(stores)
    used = sum(len(x) + 1 for x in lines)
    pins = []
    mcu = {i.get("part") for i in s.manifest.get("images") or [] if i.get("part")}
    for p in s.by_kind.get("pad", []):
        v = p.get("v") or {}
        if v.get("part") in mcu and v.get("net"):
            name = v.get("name") or tail(v.get("chip_pin") or "").split(":")[-1] or v.get("number")
            pins.append((natural(str(name)), f"{name} {tail(v['net']).split(':', 1)[-1]}"))
    pin_line = "- MCU pins and nets: " + ", ".join(x for _, x in sorted(pins)) + "."
    lines.append(pin_line)
    used += len(pin_line) + 1
    by_board: dict[str, list[tuple]] = {}
    for f in s.by_kind.get("part", []):
        v = f.get("v") or {}
        b, ref = f["a"].split(":")[1], str(v.get("ref") or tail(f["a"]))
        value = str(v.get("text") or v.get("mpn") or "")
        if v.get("fitted") is False:
            value += " not fitted"
        by_board.setdefault(b, []).append((0 if PART_FIRST.match(ref) else 1, natural(ref), f"{ref} {value}".strip()))
    for b in sorted(by_board):
        rows = sorted(by_board[b])
        head = f"- Parts on board {b}: "
        kept = []
        for _, _, text in rows:
            if used + len(head) + sum(len(k) + 2 for k in kept) + len(text) > budget_chars:
                break
            kept.append(text)
        if kept:
            line = head + ", ".join(kept) + ("." if len(kept) == len(rows) else f", and {len(rows) - len(kept)} more (`about`).")
            lines.append(line)
            used += len(line) + 1
    return lines


def render(stores: dict[str, st.Store], size: str) -> str:
    budget = BUDGET_TOKENS[size] * CHARS_PER_TOKEN
    lines = small(stores) if size == "small" else wide(stores, budget)
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m embarch_atlas.serve.maps")
    p.add_argument("--stores", required=True, type=Path)
    p.add_argument("--size", choices=sorted(BUDGET_TOKENS), default="small")
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)
    text = render(stores_mod.load_all(a.stores), a.size)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    sys.stderr.write(f"{len(text)} chars, about {len(text) // CHARS_PER_TOKEN} tokens\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
