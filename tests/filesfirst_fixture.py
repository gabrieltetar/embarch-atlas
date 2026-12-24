from __future__ import annotations

from pathlib import Path

from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.ledger import file_hash

CHIP = "stm32l010"
IMAGE = "pump"
BOARD = "deck"
CONFIG = "hwc:deck-a"
PUMP_C = "app/src/pump.c"
PUMP_SRC = "src:fw:" + PUMP_C
DOC = "src:doc:deck-schematic"
DOC_PATH = "hw/deck-schematic.pdf"
PUMP_TEXT = "void pump_on(void)\n{\n\tgpio_pin_set(pump, 1);\n}\n"
DOC_TEXT = "%PDF-1.4 deck schematic, invented\n"
LABEL = "c0ffee000001"


def fact(a: str, v: dict, cites: list[dict], deps: list[str], prov: str = "deterministic", image: str | None = None,
         status: str = "held", **extra) -> dict:
    row = {"a": a, "kind": a.partition(":")[0], "plane": st.contract()["kinds"][a.partition(":")[0]]["plane"], "status": status,
           "prov": prov, "scope": {"image": f"img:{image}" if image else None, "configs": None}, "cites": cites, "deps": deps, "v": v}
    row.update(extra)
    return row


def doc_page(n: int) -> dict:
    return {"src": DOC, "page": n}


def code_line(n: int) -> dict:
    return {"src": PUMP_SRC, "line": n}


def facts() -> list[dict]:
    pin = f"pin:{CHIP}:PA3"
    hw = [DOC]
    fw = [PUMP_SRC]
    rows = [
        fact(f"chip:{CHIP}", {"part": "STM32L010F4", "family": "STM32L0"}, [doc_page(1)], hw),
        fact(pin, {"chip": f"chip:{CHIP}", "name": "PA3"}, [doc_page(1)], hw, prov="llm-verified"),
        fact(f"periph:{CHIP}:USART2", {"chip": f"chip:{CHIP}", "name": "USART2", "type": "USART", "base": "0x40004400"}, [doc_page(1)], hw),
        fact(f"irq:{CHIP}:USART2", {"chip": f"chip:{CHIP}", "name": "USART2", "number": 28, "periphs": [f"periph:{CHIP}:USART2"]},
             [doc_page(1)], hw),
        fact(f"board:{BOARD}", {"name": "Deck board", "revision": "A"}, [doc_page(1)], hw),
        fact(f"part:{BOARD}:U1", {"ref": "U1", "mpn": "STM32L010F4P6", "fitted": True, "chip": f"chip:{CHIP}"}, [doc_page(2)], hw),
        fact(f"part:{BOARD}:R5", {"ref": "R5", "value": st.quantity("10kOhm"), "text": "10k", "fitted": True}, [doc_page(2)], hw),
        fact(f"part:{BOARD}:Q2", {"ref": "Q2", "mpn": "BSS138", "fitted": True}, [doc_page(2)], hw),
        fact(f"net:{BOARD}:PUMP_EN", {"name": "PUMP_EN", "named": True}, [doc_page(2)], hw),
        fact(f"net:{BOARD}:VDD_PUMP", {"name": "VDD_PUMP", "named": True}, [doc_page(2)], hw),
        fact(f"pad:{BOARD}:U1:9", {"part": f"part:{BOARD}:U1", "number": "9", "name": "PA3", "net": f"net:{BOARD}:PUMP_EN",
                                   "chip_pin": pin}, [doc_page(2)], hw),
        fact(f"pad:{BOARD}:R5:1", {"part": f"part:{BOARD}:R5", "number": "1", "net": f"net:{BOARD}:PUMP_EN"}, [doc_page(2)], hw),
        fact(f"pad:{BOARD}:R5:2", {"part": f"part:{BOARD}:R5", "number": "2", "net": f"net:{BOARD}:VDD_PUMP"}, [doc_page(2)], hw),
        fact(f"pad:{BOARD}:Q2:1", {"part": f"part:{BOARD}:Q2", "number": "1", "net": f"net:{BOARD}:PUMP_EN"}, [doc_page(2)], hw),
        fact(f"use:{IMAGE}:pin:PA3#function", {"aspect": "pin", "subject": pin, "setting": "function", "value": "gpio",
                                                "basis": "read", "how": "init-code"}, [code_line(3)], fw, image=IMAGE),
        fact(f"use:{IMAGE}:pin:PA3#pull", {"aspect": "pin", "subject": pin, "setting": "pull", "basis": "read", "how": "init-code"},
             [], [], image=IMAGE, status="gap", prov=None, gap={"reason": "the pull is computed at run time", "searched": fw}),
        fact(f"use:{IMAGE}:irq:USART2#enabled", {"aspect": "irq", "subject": f"irq:{CHIP}:USART2", "setting": "enabled",
                                                 "value": False, "basis": "read", "how": "init-code"}, [code_line(1)], fw, image=IMAGE),
        fact(f"symb:{IMAGE}:pump_on", {"name": "pump_on", "type": "function", "addr": "0x08000120", "size": 16}, [code_line(1)], fw,
             image=IMAGE),
        fact(f"call:{IMAGE}:pump_on>gpio_pin_set", {"caller": f"symb:{IMAGE}:pump_on", "callee": "gpio_pin_set",
                                                     "args": ["pump", "1"], "seq": 1}, [code_line(3)], fw, image=IMAGE),
        fact(f"assign:{IMAGE}:pump_on>state", {"in": f"symb:{IMAGE}:pump_on", "target": "state", "value": 1, "seq": 0},
             [code_line(2)], fw, image=IMAGE),
        fact(f"use:{IMAGE}:pin:PA7#function", {"aspect": "pin", "subject": f"pin:{CHIP}:PA7", "setting": "function",
                                                "basis": "read", "how": "init-code"}, [], [], image=IMAGE, status="absent",
             absent={"searched": fw}),
    ]
    return rows


def sources() -> list[dict]:
    return [{"id": PUMP_SRC, "kind": "file", "role": "tu", "root": "fw", "path": PUMP_C, "version": st.digest(PUMP_TEXT)},
            {"id": DOC, "kind": "document", "role": "schematic", "root": "hw", "path": DOC_PATH, "board": BOARD, "revision": "A",
             "version": st.digest(DOC_TEXT)}]


def manifest(label: str = LABEL) -> dict:
    boards = [{"board": BOARD, "revision": "A", "reworks": []}]
    roots = [{"name": "fw", "role": "firmware", "commit": None, "tree": st.digest("kelpmeter tree"), "dirty": [], "untracked": []}]
    image = {"id": f"img:{IMAGE}", "name": IMAGE, "role": "application", "binding": "zephyr", "built": True, "chip": f"chip:{CHIP}",
             "pairing": {"configs": [CONFIG], "default": CONFIG, "documents": [DOC], "prov": "deterministic",
                         "basis": {"by": "importer", "text": "invented"}},
             "identity": {"image": IMAGE}, "ic": "ic-000000000001", "outputs": []}
    return {"contract": st.VERSION, "project": "kelpmeter", "target": "deck",
            "state": {"id": "fs-000000000001", "label": label, "roots": roots}, "images": [image],
            "hardware": [{"id": CONFIG, "boards": boards, "variant": "default", "key": st.hardware_key(boards, "default")}],
            "readers": [], "coverage": [{"kind": "part", "of": f"board:{BOARD}", "sources": [DOC]}]}


def finding() -> dict:
    return {"key": f"use-vs-stated|{CONFIG}|img:{IMAGE}|*|pin:{CHIP}:PA3", "rule": "use-vs-stated", "config": CONFIG,
            "image": f"img:{IMAGE}", "state": "raised", "subject": [f"pin:{CHIP}:PA3"], "prov": "deterministic",
            "sides": [{"side": "firmware", "fact": f"use:{IMAGE}:pin:PA3#function", "value": "gpio", "cites": [code_line(3)]},
                      {"side": "schematic", "fact": f"pad:{BOARD}:U1:9", "value": "PUMP_EN", "cites": [doc_page(2)]}]}


def write_store(root: Path, label: str = LABEL) -> st.Store:
    st.write(root, manifest(label), sources(), facts(), [finding()], {}, {})
    return st.Store.load(root)


def write_tree(repo: Path) -> Path:
    (repo / "app" / "src").mkdir(parents=True, exist_ok=True)
    (repo / "hw").mkdir(parents=True, exist_ok=True)
    (repo / PUMP_C).write_text(PUMP_TEXT)
    (repo / DOC_PATH).write_text(DOC_TEXT)
    assert file_hash(repo / PUMP_C) == st.digest(PUMP_TEXT)
    return repo
