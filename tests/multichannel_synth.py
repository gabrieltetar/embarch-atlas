from __future__ import annotations

from pathlib import Path

import pymupdf

from embarch_atlas import smartpdf as sp
from test_smartpdf import add_popups, anchor, visible

CHANNELS = (1, 2, 3)
MCU_PINS = {"1": "VDD", "2": "VSS", "10": "PB0", "11": "PB1", "12": "PB2", "13": "PA0", "14": "PA1", "15": "PA4",
            "20": "PC13", "30": "PB12", "31": "PB13", "32": "PB14"}
ON_PIN = {1: "10", 2: "11", 3: "12"}
SENSE_PIN = {1: "13", 2: "14", 3: "15"}
LED_PIN = {0: "30", 1: "31", 2: "32"}
RELAY = {1: "K5", 2: "K6", 3: "K7"}


def channel_sheet(k: int) -> dict:
    t = f".{k}"
    return {"file": "Valve", "page": 1 + k,
            "components": {f"R12{t}": [f"R12{t}-1", f"R12{t}-2"], f"Q4{t}": [f"Q4{t}-1", f"Q4{t}-2", f"Q4{t}-3"],
                           f"D3{t}": [f"D3{t}-1", f"D3{t}-2"], f"R13{t}": [f"R13{t}-1", f"R13{t}-2"],
                           RELAY[k]: [f"{RELAY[k]}-1", f"{RELAY[k]}-2"]},
            "nets": {f"VLV_ON{t}": {"pins": [f"R12{t}-1"], "ports": [f"VLV_ON{t}"]},
                     f"NetQ4{t}_1": {"pins": [f"R12{t}-2", f"Q4{t}-1"]},
                     f"VLV_DRV{t}": {"pins": [f"Q4{t}-3", f"D3{t}-1", f"R13{t}-1", f"{RELAY[k]}-1"], "labels": ["VLV_DRV"]},
                     f"VLV_SENSE{t}": {"pins": [f"R13{t}-2"], "ports": [f"VLV_SENSE{t}"]},
                     f"VLV_FAULT{t}": {"pins": [f"{RELAY[k]}-2"], "ports": [f"VLV_FAULT{t}"]},
                     "+12V": {"pins": [f"D3{t}-2"]},
                     "GND": {"pins": [f"Q4{t}-2"]}},
            "ports": [f"VLV_ON{t}", f"VLV_SENSE{t}", f"VLV_FAULT{t}"]}


def bus(name: str, first: int, pins: dict[int, list[str]] | None, label: str, ports: bool) -> dict:
    return {f"{name}{i}": {"pins": (pins or {}).get(i, []), "labels": [label, label],
                           "ports": [f"{name}{i}"] if ports else []} for i in range(first, first + 3)}


SHEETS = {
    **{f"Valve{k}": channel_sheet(k) for k in CHANNELS},
    "Ctrl": {"file": "Ctrl", "page": 5,
             "components": {"U7": [f"U7-{p}" for p in MCU_PINS], "R30": ["R30-1", "R30-2"]},
             "nets": {"+3V3": {"pins": ["U7-1", "R30-2"]}, "GND": {"pins": ["U7-2"]},
                      "VLV_FAULT": {"pins": ["U7-20", "R30-1"], "labels": ["VLV_FAULT"], "ports": ["VLV_FAULT"]}},
             "buses": {"VLV_ON[1..3]": bus("VLV_ON", 1, {k: [f"U7-{ON_PIN[k]}"] for k in CHANNELS}, "VLV_ON", True),
                       "VLV_SENSE[1..3]": bus("VLV_SENSE", 1, {k: [f"U7-{SENSE_PIN[k]}"] for k in CHANNELS}, "VLV_SENSE", True),
                       "LED[0..2]": bus("LED", 0, {i: [f"U7-{LED_PIN[i]}"] for i in LED_PIN}, "LED", True)},
             "ports": ["LED0", "LED1", "LED2", "LED[0..2]", "VLV_FAULT", "VLV_ON1", "VLV_ON2", "VLV_ON3", "VLV_ON[1..3]",
                       "VLV_SENSE1", "VLV_SENSE2", "VLV_SENSE3", "VLV_SENSE[1..3]"]},
    "Panel": {"file": "Panel", "page": 6,
              "components": {f"D{10 + i}": [f"D{10 + i}-1", f"D{10 + i}-2"] for i in range(3)},
              "nets": {"GND": {"pins": [f"D{10 + i}-2" for i in range(3)]}},
              "buses": {"LED[0..2]": bus("LED", 0, {i: [f"D{10 + i}-1"] for i in range(3)}, "LED", True)},
              "ports": ["LED0", "LED1", "LED2", "LED[0..2]"]},
}
TOP = {"nets": {"VLV_FAULT": {"labels": ["VLV_FAULT"]}},
       "buses": {"VLV_ON[1..3]": bus("VLV_ON", 1, None, "VLV_ON", False),
                 "VLV_SENSE[1..3]": bus("VLV_SENSE", 1, None, "VLV_SENSE", False),
                 "LED[0..2]": bus("LED", 0, None, "LED", False)}}
TOP_WORDS = ["Repeat(Valve,1,3)", "Repeat(VLV_ON)", "Repeat(VLV_SENSE)", "VLV_FAULT", "LED[0..2]"]


def net_rows(lvl: int, name: str, N: dict, pg: int) -> list[list]:
    rows = [[lvl, name, pg]]
    for kind, key in (("Pins", "pins"), ("NetLabels", "labels"), ("Ports", "ports")):
        if N.get(key):
            rows.append([lvl + 1, kind, 1])
            rows += [[lvl + 2, x, pg] for x in N[key]]
    return rows


def nets_rows(lvl: int, S: dict, pg: int) -> list[list]:
    rows = [[lvl, "Nets", 1]]
    for b, members in S.get("buses", {}).items():
        rows.append([lvl + 1, b, pg])
        for m, N in members.items():
            rows += net_rows(lvl + 2, m, N, pg)
    for net, N in S.get("nets", {}).items():
        rows += net_rows(lvl + 1, net, N, pg)
    return rows


def outline_rows(sheets: dict = SHEETS, top: dict = TOP) -> list[list]:
    toc = [[1, 'Schematic Prints("All Documents",Physical)', 1], [2, "Top.SchDoc(Top)", 1]]
    for name, S in sheets.items():
        pg = S["page"]
        toc.append([3, f"{S['file']}.SchDoc({name})", pg])
        toc.append([4, "Components", 1])
        for ref, pins in S["components"].items():
            toc.append([5, ref, pg])
            toc += [[6, p, pg] for p in pins]
        toc += nets_rows(4, S, pg)
        toc.append([4, "Ports", 1])
        toc += [[5, p, pg] for p in S["ports"]]
    toc += nets_rows(3, top, 1)
    return toc


def draw_part(page, ref: str, pins: list[str], x: float, y: float, names: dict[str, str] | None = None) -> tuple:
    for i, pin in enumerate(pins):
        xe = anchor(page, x, y + 10 * i, sp.pin_token(ref, pin))
        if names and names.get(pin):
            visible(page, xe + 1.5, y + 10 * i, names[pin])
    anchor(page, x + 10, y - 8, "CO" + sp.enc(ref))
    return (x - 2, y - 10, x + 90, y + 10 * len(pins))


def build(path: Path, top_words: list[str] = TOP_WORDS) -> Path:
    doc = pymupdf.open()
    for _ in range(6):
        doc.new_page(width=600, height=400)
    for i, w in enumerate(top_words):
        visible(doc[0], 60, 40 + 20 * i, w)
    for k in CHANNELS:
        page = doc[k]
        rect = draw_part(page, f"Q4.{k}", ["1", "2", "3"], 100, 100, {"1": "G", "2": "S", "3": "D"})
        add_popups(doc, page, [(rect, {"Comment": "NMOS-SOT23", "Manufacturer Part Number 1": "NMOS-SOT23X",
                                       "Component Kind": "Standard"})])
    ctrl = doc[4]
    rect = draw_part(ctrl, "U7", list(MCU_PINS), 100, 60, MCU_PINS)
    add_popups(doc, ctrl, [(rect, {"Comment": "MCU0-QFP48", "Manufacturer Part Number 1": "MCU0-QFP48",
                                   "Component Kind": "Standard"})])
    doc.set_toc(outline_rows())
    doc.set_metadata({"creator": "Altium Designer"})
    doc.save(path)
    doc.close()
    return path
