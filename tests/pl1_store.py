"""The public PL-1 board as a store: the hardware import of its translation, and a small firmware plane written for the rules."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import factstore_translation as tl
from embarch_atlas.factstore import readers
from embarch_atlas.factstore import store as st
from pl1_board import PL1, fixture_json

MCU = "STM32WB55CGU6"
DTS = "src:fw:boards/pl1/pl1.dts"
FLASH = "/soc/spi@40013000/flash@0"


def build(root: Path) -> st.Store:
    """The hardware planes, as the import writes them. The two documents are stand-ins: the fixture holds no PDF."""
    fw = root / "fw"
    hardware, atlas = fw / "embarch" / "hardware", fw / "embarch" / "atlas"
    sch, prd = (tl.document(hardware, name, name) for name in ("pl1-main-schematic.pdf", "pl1-prd.pdf"))
    svd = tl.document(hardware, "stm32wb55.svd", "svd")
    for part in ("boards", "docs"):
        shutil.copytree(PL1 / part, atlas / part)
    shutil.copy(PL1 / "features.json", atlas / "features.json")
    net = atlas / "boards" / "main" / "netlist.json"
    tl.put(net, {**(n := json.loads(net.read_text())), "source": {**n["source"], "sha256": sch}})
    doc = atlas / "docs" / "pl1-prd@1.2" / "doc.json"
    tl.put(doc, {**json.loads(doc.read_text()), "sha256": prd, "file": "pl1-prd.pdf"})
    (atlas / "atlas.toml").write_text(f'[project]\nfw = "{fw}"\nsources = "embarch/hardware"\n\n[mcu]\npart = "{MCU}"\nref = "main:U1"\n'
                                      f'svd = "{hardware / "stm32wb55.svd"}"\n\n[[boards]]\nlabel = "main"\npdf = "pl1-main-schematic.pdf"\n\n'
                                      '[[targets]]\nname = "pl1"\nschematic_boards = ["main"]\n')
    tl.put(atlas / "inventory" / "manifest.json", {"documents": [{"file": "pl1-main-schematic.pdf", "sha256": sch, "kind": "schematic"},
                                                                 {"file": "pl1-prd.pdf", "sha256": prd, "kind": "prd"}, {"file": "stm32wb55.svd", "sha256": svd, "kind": "other"}]})
    tl.put(atlas / "inventory" / "matches.json", {"key": "k", "matches": {}})
    d = atlas / "docs" / "stm32wb55-svd"
    tl.put(d / "doc.json", {"doc_id": "stm32wb55-svd", "file": str(hardware / "stm32wb55.svd"), "kind": "svd", "part": "stm32wb55", "rev": "1", "sha256": svd,
                            "tool": "embarch-atlas 0.1.0 mcu svd"})
    tl.put(d / "peripherals.json", {"device": "STM32WB55", "cpu": {"name": "CM4"}, "doc": "stm32wb55-svd", "interrupts": [], "peripherals": {}})
    request = {"project": "pl1", "target": "pl1", "label": "head", "roots": {"fw": "firmware"}, "hardware": {"atlas": str(atlas), "fw_root": "fw", "target": "pl1"},
               "images": [{"name": "pl1", "binding": "cmsis", "role": "application", "target": "pl1", "platform": {"name": "CMSIS", "version": "5.9.0", "root": "fw"},
                           "unbuilt": "hardware planes only"}]}
    subprocess.run(["git", "init", "-q", str(fw)], check=True)
    subprocess.run(["git", "-C", str(fw), "commit", "-q", "--allow-empty", "-m", "start"], check=True)
    return readers.build({"fw": fw, "atlas": atlas}, request, root / "store")


def with_firmware(store: st.Store) -> st.Store:
    """The same store with the pin uses the PL-1 graph records, as a devicetree reader would write them, and the pins it leaves alone."""
    chip = store.manifest["images"][0]["chip"].partition(":")[2]
    facts, n = list(store.facts), 0

    def add(address: str, v: dict, status: str = "held") -> None:
        nonlocal n
        n += 1
        kind = st.kind_of(address)
        end = {"cites": [{"src": DTS, "line": n}], "prov": "deterministic"} if status == "held" else {"absent": {"searched": [DTS]}, "prov": "deterministic"}
        facts.append({"a": address, "kind": kind, "plane": "binding", "v": v, "scope": {"image": "img:pl1", "configs": None}, "status": status, **end})

    for node in fixture_json("graph.v4.json")["nodes"]:
        if node["kind"] == "pin":
            use = next(iter(node["uses"]), None)
            signal = use and use["func"]
            settings = {"function": None} if use is None else {"function": "analog" if signal.startswith("ADC") else "alternate", "signal": signal} if signal \
                else {"function": "gpio"}
            for setting, value in settings.items():
                add(f"use:pl1:pin:{node['label']}#{setting}", {"aspect": "pin", "subject": f"pin:{chip}:{node['label']}", "setting": setting, "basis": "read",
                    "how": "devicetree", **({"value": value, "label": use["label"]} if use else {})}, "held" if use else "absent")
    add(f"dev:pl1:{FLASH}", {"name": "flash@0", "driver": "jedec,spi-nor", "bus": f"periph:{chip}:SPI1", "address": "0x0", "select": f"pin:{chip}:PA4",
                             "interrupts": []})
    add(f"rep:pl1:{FLASH}", {"dev": f"dev:pl1:{FLASH}", "part": "part:main:U6"})
    images = [dict(i, built=True) for i in store.manifest["images"]]
    sources = [*store.sources.values(), {"id": DTS, "kind": "file", "role": "dts", "root": "fw", "path": "boards/pl1/pl1.dts", "version": st.digest("pl1.dts")}]
    return st.Store(dict(store.manifest, images=images), sources, facts)
