from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

PROJECT = "kelpmeter"
MCU = "STM32L432"
MCU_MPN = "STM32L431KBU6"
SENSOR_MPN = "QX7781-TR"
TOOL = {"embarch-atlas": "0.1.0", "pdftotext": "pdftotext version 1.0"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put(path: Path, obj) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def lines(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def document(hardware: Path, name: str, body: str) -> str:
    path = hardware / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body.encode("utf-8"))
    return sha(path.read_bytes())


def pin(name, net, source=None, crosscheck="agree"):
    row = {"crosscheck": crosscheck, "name": name, "net": net}
    if source:
        row["name_source"] = source
    return row


def netlist(board: str, file: str, digest: str, components: dict, nets: dict) -> dict:
    return {"board": board, "components": components, "counts": {"nets": len(nets), "geometry": {"pins_disputed": 0}}, "issues": [f"{board}: one invented issue"],
            "method": "smartpdf-outline", "nets": nets, "sheets": {"Main": {"page": 2, "parent": None}, "Power": {"page": 3, "parent": "Main"}},
            "source": {"file": file, "sha256": digest}}


def component(pins: dict, mpn=None, value=None, dni=False, pages=(2,), **extra) -> dict:
    return {"dni": dni, "mpn": mpn, "pages": list(pages), "parts": [], "pins": pins, "sheets": ["Main"], "value": value, **extra}


def net(pins: list[str], auto=False, sheets=("Main",), **extra) -> dict:
    return {"auto": auto, "crosscheck": "agree", "labels": 1, "pins": pins, "ports": 0, "sheets": list(sheets), **extra}


def record(doc: str, kind: str, key: str, prov: str = "llm-verified", p=4, **fields) -> dict:
    return {"doc": doc, "id": key, "kind": kind, "p": p, "prov": prov, "q": f"quoted {key}", "src": "table", **fields}


def make(root: Path, shared: bool = False) -> dict:
    fw = root / "fw"
    hardware = fw / "embarch" / "hardware"
    atlas = fw / "embarch" / "atlas"
    top_sha = document(hardware, "Kelp Top Rev2.pdf", "top schematic")
    base_sha = document(hardware, "Kelp Base Rev2.pdf", "base schematic")
    ds_sha = document(hardware, "datasheets/qx7781.pdf", "sensor datasheet")
    svd_sha = document(hardware, "STM32L432.svd", "svd")
    rm_sha = document(hardware, "datasheets/rm0394.pdf", "reference manual")
    prd_sha = document(hardware, "Kelpmeter PRD.pdf", "product requirements")
    (atlas / "atlas.toml").parent.mkdir(parents=True, exist_ok=True)
    (atlas / "atlas.toml").write_text(
        f'[project]\nfw = "{fw}"\nsources = "embarch/hardware"\n\n[mcu]\npart = "{MCU}"\nref = "Top:U1"\nsvd = "{hardware / "STM32L432.svd"}"\n\n'
        '[[boards]]\nlabel = "Top"\npdf = "Kelp Top Rev2.pdf"\n\n[[boards]]\nlabel = "Base"\npdf = "Kelp Base Rev2.pdf"\n\n'
        '[[targets]]\nname = "probe"\nschematic_boards = ["Top", "Base"]\n', encoding="utf-8")
    docs = [("Kelp Top Rev2.pdf", top_sha, "schematic"), ("Kelp Base Rev2.pdf", base_sha, "schematic"),
            ("datasheets/qx7781.pdf", ds_sha, "datasheet"), ("STM32L432.svd", svd_sha, "other"),
            ("datasheets/rm0394.pdf", rm_sha, "reference-manual"), ("Kelpmeter PRD.pdf", prd_sha, "prd")]
    put(atlas / "inventory" / "manifest.json", {"documents": [{"file": f, "sha256": s, "kind": k} for f, s, k in docs]})
    put(atlas / "inventory" / "matches.json", {"key": "k", "matches": {
        SENSOR_MPN: [{"covered": True, "file": "qx7781.pdf", "kind": "datasheet", "mpn": SENSOR_MPN, "rung": "exact", "sha256": ds_sha}],
        "QX7781-ALT": [{"covered": False, "file": "qx7781.pdf", "kind": "datasheet", "mpn": "QX7781-ALT", "rung": "exact", "sha256": ds_sha}],
        "CAP-0402": []}})
    top = {
        "U1": component({"1": pin("PA0", "SENSE"), "2": pin("PB3-SWO", "SWO"), "3": pin("VDD", "VCC"), "4": pin(None, "GND"),
                         "5": pin("PC14", "XTAL", "overlay:llm-unverified", "geometry-missing")}, mpn=MCU_MPN),
        "U2": component({"1": pin("OUT", "SENSE"), "2": pin("VDD", "VCC"), "3": pin("GND", "GND", crosscheck="disagree")}, mpn=SENSOR_MPN),
        "R1": component({"1": pin(None, "VCC"), "2": pin(None, "NetR1_2")}, value="4K7"),
        "C1": component({"1": pin(None, "VCC"), "2": pin(None, "GND")}, value="100nF", mpn="CAP-0402", pages=(3,)),
        "F1": component({"1": pin(None, "VCC"), "2": pin(None, "VBUS")}, value="750mR"),
        "Y1": component({"1": pin(None, "XTAL"), "2": pin(None, "GND")}, value="KX-7 32.768KHz", dni=True, dni_evidence=["drawn-cross"]),
        "J1": component({str(n): pin(None, x) for n, x in enumerate(["VCC", "SENSE", "SWO", "GND"], 1)}),
        "Y2": component({"1": pin(None, "XTAL"), "2": pin(None, "GND")}),
    }
    top_nets = {"SENSE": net(["U1-1", "U2-1", "J1-2"]), "SWO": net(["U1-2", "J1-3"]), "VCC": net(["U1-3", "U2-2"], sheets=("Main", "Power")),
                "GND": net(["U1-4", "U2-3"], crosscheck="geometry-missing"), "XTAL": net(["U1-5", "Y1-1"]),
                "NetR1_2": net(["R1-2"], auto=True), "VBUS": net(["F1-2"])}
    base = {"J2": component({str(n): pin(None, x) for n, x in enumerate(["GND", "PROBE", "LINK", "VIN"], 1)})}
    base_nets = {x: net([]) for x in ("GND", "PROBE", "LINK", "VIN")}
    put(atlas / "boards" / "Top" / "netlist.json", netlist("Top", "Kelp Top Rev2.pdf", top_sha, top, top_nets))
    put(atlas / "boards" / "Base" / "netlist.json", netlist("Base", "Kelp Base Rev2.pdf", base_sha, base, base_nets))
    put(atlas / "boards" / "Top" / "bom.json", [{"ref": "C1", "mpn": "CAP-0402", "value": "100nF", "dni": False, "pins": 2, "comment": "100n X7R",
                                                 "description": "CAP 100N 16V", "footprint": "C0402", "manufacturer": "Acme", "in_bom": True},
                                                {"ref": "Y2", "mpn": None, "value": None, "dni": False, "pins": 2, "comment": "32.768kHz"}])
    put(atlas / "boards" / "Top" / "pin_names.json", {"board": "Top", "pins": {"U1": {"5": {"name": "PC14", "prov": "llm-unverified"},
                                                                               "4": {"name": "VSS", "prov": "llm-unverified"}}}})
    put(atlas / "boards" / "system.json", {"inputs": {}, "interfaces": [
        {"a": "Top:J1", "b": "Base:J2", "declared": "2031-05-06", "id": "Top:J1~Base:J2", "kind": "board-to-board",
         "note": "owner confirmed: mated n <-> 5-n", "prov": "engineer-declared", "rule": "mirror"}],
        "power_feeds": [{"net": "Top:VCC", "from": "Base"}], "name_check": {}, "proposed": []})
    svd = atlas / "docs" / "stm32l432-svd"
    put(svd / "doc.json", {"doc_id": "stm32l432-svd", "file": str(hardware / "STM32L432.svd"), "kind": "svd", "part": "stm32l432",
                           "rev": "1.2", "sha256": svd_sha, "tool": "embarch-atlas 0.1.0 mcu svd"})
    put(svd / "peripherals.json", {"device": "STM32L432", "cpu": {"name": "CM4"}, "doc": "stm32l432-svd",
                                   "interrupts": [{"desc": ["timer 2"], "names": ["TIM2"], "peripherals": ["TIM2"], "value": 28}],
                                   "peripherals": {"TIM2": {"base": "0x40000000", "derived_from": None, "desc": "timer", "group": "TIM",
                                                            "irqs": [], "registers": 1, "size": "0x400", "slice": "s/TIM2.md"},
                                                   "RCC": {"base": "0x40021000", "derived_from": None, "desc": "clocks", "group": "RCC",
                                                           "irqs": [], "registers": 1, "size": "0x400", "slice": "s/RCC.md"}}})
    lines(svd / "records" / "register.jsonl", [
        record("stm32l432-svd", "register", "stm32l432.reg.TIM2.PSC", "deterministic", None, addr="0x40000028", name="PSC", reset="0x00000000",
               width=32, desc="prescaler", src="svd", note=None, q=None),
        record("stm32l432-svd", "register", "stm32l432.reg.RCC.APB1ENR1", "deterministic", None, addr="0x40021058", name="APB1ENR1",
               reset="0x00000400", width=32, desc="enable", src="svd", note=None, q=None)])
    lines(svd / "records" / "field.jsonl", [
        record("stm32l432-svd", "field", "stm32l432.reg.TIM2.PSC.PSC", "deterministic", None, reg="stm32l432.reg.TIM2.PSC", name="PSC",
               bits=[15, 0], enum=None, access="rw", reset="0x0", desc="prescaler value", src="svd", note=None, q=None),
        record("stm32l432-svd", "field", "stm32l432.reg.RCC.APB1ENR1.TIM2EN", "deterministic", None, reg="stm32l432.reg.RCC.APB1ENR1",
               name="TIM2EN", bits=[0, 0], enum={"0": "B_0x0: disabled", "1": "B_0x1: enabled"}, access="rw", reset="0x0", desc="timer 2 enable",
               src="svd", note=None, q=None)])
    ds = atlas / "docs" / "qx7781@B"
    put(ds / "doc.json", {"doc_id": "qx7781@B", "file": "qx7781.pdf", "kind": "datasheet", "part": "QX7781", "rev": "B", "sha256": ds_sha,
                          "title": "QX7781 sensor", "tool": TOOL})
    lines(ds / "records" / "limit.jsonl", [
        record("qx7781@B", "limit", "qx7781.abs.VDD", group="abs", sym="VDD", param="Supply voltage", min=-0.3, max=4.2, unit="V"),
        record("qx7781@B", "limit", "qx7781.ec.IDD", group="ec", sym="IDD", param="Supply current", typ=12.5, unit="µA", cond="25 °C"),
        record("qx7781@B", "limit", "qx7781.ec.THETA", group="ec", sym="RthJA", param="Thermal resistance", typ=40, unit="°C/W"),
        record("qx7781@B", "limit", "qx7781.ec.DRIFT", group="ec", param="Output drift", max=8, unit="ppm/°C", prov="llm-unverified")])
    lines(ds / "records" / "timing.jsonl", [record("qx7781@B", "timing", "qx7781.i2c.tr", group="i2c", sym="tr", param="SCL rise time",
                                                   max=300, unit="ns")])
    lines(ds / "records" / "pin.jsonl", [record("qx7781@B", "pin", "qx7781.pin.OUT", name="OUT", pin=1, dir="out", desc="sensor output",
                                                type="analog")])
    lines(ds / "records" / "register.jsonl", [record("qx7781@B", "register", "qx7781.reg.CTRL", addr="0x10", name="CTRL", reset="0b00000001",
                                                     width=8, desc="control")])
    lines(ds / "records" / "regparse.jsonl", [
        record("qx7781@B", "register", "qx7781.reg.CTRL", "deterministic", addr="0x10", name="CTRL", reset="0b00000001", width=8,
               summary={"name": "CTRL"}),
        record("qx7781@B", "field", "qx7781.reg.CTRL.MODE", "deterministic", reg="qx7781.reg.CTRL", name="MODE", bits=[2, 0], access="rw",
               reset="0b001", desc="operating mode", enum={"0": "off", "1": "single", "0b10": "continuous"})])
    lines(ds / "records" / "field.jsonl", [record("qx7781@B", "field", "qx7781.reg.CTRL.MODE", reg="qx7781.reg.CTRL", name="MODE",
                                                  bits=[2, 0], access="rw", reset="0b001", desc="mode")])
    lines(ds / "records" / "quirk.jsonl", [record("qx7781@B", "quirk", "qx7781.quirk.ctrl_reset", text="CTRL reads 1 after reset",
                                                  why="drivers assume 0", refs=["qx7781.reg.CTRL"], **{"class": "table-vs-text"})])
    lines(ds / "records" / "rule.jsonl", [record("qx7781@B", "rule", "qx7781.rule.boot", text="wait 2 ms after power-up", cond="power-up")])
    lines(ds / "records" / "figure.jsonl", [
        record("qx7781@B", "figure", "qx7781.fig.f1", "llm-unverified", fig="Figure 1", caption="pinout", what="three pins, OUT on pin 1"),
        record("qx7781@B", "figure", "qx7781.fig.f2", "llm-unverified", fig="Figure 2", caption=None, what=None)])
    lines(ds / "records" / "check.jsonl", [record("qx7781@B", "check", "qx7781.check.one", expr="R['a'].max > 0", expect="pass")])
    lines(ds / "records" / "bus.jsonl", [record("qx7781@B", "bus", "qx7781.bus.i2c", iface="i2c", byte_order="msb-first")])
    lines(ds / "records" / "strap.jsonl", [record("qx7781@B", "strap", "qx7781.strap.ADDR.low", pin="ADDR", condition="low", value="0x48")])
    rm = (root / "other-atlas" if shared else atlas) / "docs" / "rm0394@1"
    put(rm / "doc.json", {"doc_id": "rm0394@1", "file": "rm0394.pdf", "kind": "reference-manual", "part": "STM32L4x2", "rev": "1",
                          "sha256": rm_sha, "title": "reference manual", "tool": TOOL})
    lines(rm / "records" / "rule.jsonl", [record("rm0394@1", "rule", "rm0394.rule.tim.psc", "deterministic", 900,
                                                 text="The counter clock is the prescaler input divided by PSC + 1", cond=None, note="§28")])
    lines(rm / "records" / "quirk.jsonl", [record("rm0394@1", "quirk", "rm0394.quirk.one", p=[901, 902], text="a quirk of the timer")])
    prd = atlas / "docs" / "kelpmeter-prd@2"
    put(prd / "doc.json", {"doc_id": "kelpmeter-prd@2", "file": "Kelpmeter PRD.pdf", "kind": "prd", "part": "Kelpmeter PRD", "rev": "2",
                           "sha256": prd_sha, "title": "Kelpmeter PRD", "tool": TOOL})
    lines(prd / "records" / "requirement.jsonl", [record("kelpmeter-prd@2", "requirement", "kelpmeter-prd.req.sample-rate", rid="prd.sample-rate",
                                                         text="The probe samples once a minute", fw_relevant=True)])
    request = {"project": PROJECT, "target": "probe", "label": "head", "roots": {"fw": "firmware"},
               "hardware": {"atlas": str(atlas), "fw_root": "fw", "target": "probe",
                            "tool_notes": {"atlas:boards/Base/": "embarch-atlas 0.1.0, schematic run from a branch"}},
               "images": [{"name": "probe", "binding": "cmsis", "role": "application", "target": "probe",
                           "platform": {"name": "CMSIS", "version": "5.9.0", "root": "fw"}, "unbuilt": "hardware planes only"}]}
    roots = {"fw": fw, "atlas": atlas}
    if shared:
        request["hardware"]["shared"] = [{"name": "atlas-other", "atlas": str(root / "other-atlas"), "docs": ["rm0394@1"]}]
        roots["atlas-other"] = root / "other-atlas"
    subprocess.run(["git", "init", "-q", str(fw)], check=True)
    subprocess.run(["git", "-C", str(fw), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "start"],
                   check=True)
    return {"fw": fw, "atlas": atlas, "hardware": hardware, "request": request, "roots": roots}
