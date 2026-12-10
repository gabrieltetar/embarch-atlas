from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import docs as D
from . import spec as S

GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
           "GIT_AUTHOR_NAME": "Lumen", "GIT_AUTHOR_EMAIL": "fw@lumen.invalid", "GIT_COMMITTER_NAME": "Lumen",
           "GIT_COMMITTER_EMAIL": "fw@lumen.invalid", "GIT_AUTHOR_DATE": "2026-11-02T10:00:00Z",
           "GIT_COMMITTER_DATE": "2026-11-02T10:00:00Z"}
BOARD_FILE = "boards/lumen/lumen.dts"
OVERLAY_FILE = "app/boards/lumen.overlay"
PRJ_FILE = "app/prj.conf"
DEFCONFIG_FILE = "boards/lumen/lumen_defconfig"
KCONFIG_FILE = "app/Kconfig"
ZEPHYR_VERSION = "4.2.0"
FLAGS = {"ACTIVE_HIGH": 0, "ACTIVE_LOW": 1, "ACTIVE_LOW|PULL_UP": 17}
ZEPHYR_DRIVERS = {"nordic_nrf_twim": "drivers/i2c/i2c_nrfx_twim.c", "nordic_nrf_spim": "drivers/spi/spi_nrfx_spim.c",
                  "nordic_nrf_pwm": "drivers/pwm/pwm_nrfx.c", "nordic_nrf_saadc": "drivers/adc/adc_nrfx_saadc.c",
                  "nordic_nrf_gpio": "drivers/gpio/gpio_nrfx.c", "jedec_spi_nor": "drivers/flash/spi_nor.c",
                  "regulator_fixed": "drivers/regulator/regulator_fixed.c", "gpio_keys": "drivers/input/input_gpio_keys.c",
                  "gpio_leds": "drivers/led/led_gpio.c", "voltage_divider": "drivers/sensor/voltage_divider/voltage.c"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=GIT_ENV).stdout


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, obj) -> None:
    write(path, json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


BLOCK_LABELED = re.compile(r"^\s*(?:(\w+):\s*)?([\w@,.+-]+)\s*\{\s*$")
BLOCK_REF = re.compile(r"^\s*&(\w+)\s*\{\s*$")
BLOCK_ROOT = re.compile(r"^\s*/\s*\{\s*$")
PROP_LINE = re.compile(r"^\s*([\w,#.+-]+)\s*(?:=|;)")


def prop_lines(text: str) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    stack: list[str | None] = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("};"):
            if stack:
                stack.pop()
            continue
        m = BLOCK_REF.match(line)
        if m:
            stack.append(m.group(1))
            continue
        if BLOCK_ROOT.match(line):
            stack.append("/")
            continue
        m = BLOCK_LABELED.match(line)
        if m:
            name = m.group(2)
            stack.append(m.group(1) or (name if name == "zephyr,user" else None))
            continue
        m = PROP_LINE.match(line)
        if m and stack and stack[-1]:
            out.setdefault((stack[-1], m.group(1)), n)
            out[(stack[-1], m.group(1))] = n
    return out


def node_lines(text: str) -> dict[str, int]:
    out = {}
    for n, line in enumerate(text.splitlines(), 1):
        m = BLOCK_LABELED.match(line)
        if m and m.group(1):
            out[m.group(1)] = n
    return out


class Fixture:
    def __init__(self, overlay: str = S.APP_OVERLAY, prj: str = S.PRJ_CONF, props_over: dict | None = None):
        self.board_lines = prop_lines(S.BOARD_DTS)
        self.overlay_lines = prop_lines(overlay)
        self.board_nodes = node_lines(S.BOARD_DTS)
        self.overlay_nodes = node_lines(overlay)
        self.prj = prj
        self.props = {k: dict(v) for k, v in S.DT_PROPS.items()}
        for (label, prop), v in (props_over or {}).items():
            self.props[label][prop] = v
        self.label_path = {label: v[0] for label, v in S.SOC.items()}
        self.label_path.update({n[5]: n[0] for n in S.DT_NODES if n[5]})
        self.label_path["zephyr,user"] = "/zephyr,user"

    def loc(self, label: str, prop: str) -> str:
        if (label, prop) in self.overlay_lines:
            return f"fw:{OVERLAY_FILE}:{self.overlay_lines[(label, prop)]}"
        if (label, prop) in self.board_lines:
            return f"fw:{BOARD_FILE}:{self.board_lines[(label, prop)]}"
        raise KeyError(f"no line sets {label} {prop}")

    def node_loc(self, label: str) -> str:
        if label in self.board_nodes:
            return f"fw:{BOARD_FILE}:{self.board_nodes[label]}"
        return f"fw:{OVERLAY_FILE}:{self.overlay_nodes[label]}"


def netlist(board: str, parts: dict) -> tuple[dict, list[dict]]:
    comps, nets, bom = {}, {}, []
    for ref, (mpn, value, what, page, pins) in parts.items():
        comps[ref] = {"mpn": mpn, "value": value, "dni": False, "pages": [page], "sheets": [f"S{page}"],
                      "pins": {num: {"name": name, "net": net} for num, (name, net) in pins.items()}}
        for num, (name, net) in pins.items():
            if net:
                N = nets.setdefault(net, {"pins": [], "sheets": set(), "labels": 0, "ports": 0, "auto": False})
                N["pins"].append(f"{ref}-{num}")
                N["sheets"].add(f"S{page}")
        bom.append({"ref": ref, "mpn": mpn, "value": value, "dni": False, "description": what or None, "tolerance": None,
                    "voltage": None, "power": None, "datasheet_link": None, "comment": mpn or value, "manufacturer": None,
                    "footprint": None, "in_bom": not ref.startswith("TP"), "pins": len(pins)})
    key = lambda s: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]
    nets_out = {}
    for net in sorted(nets, key=key):
        N = nets[net]
        nets_out[net] = {"pins": sorted(N["pins"], key=key), "sheets": sorted(N["sheets"], key=key), "labels": N["labels"],
                         "ports": N["ports"], "auto": False}
    all_pins = [(r, p) for r, c in comps.items() for p in c["pins"]]
    counts = {"sheets": len(S.SHEETS[board]), "symbol_parts": len(comps), "parts": len(comps), "pins": len(all_pins),
              "pins_on_net": sum(1 for r, p in all_pins if comps[r]["pins"][p]["net"]), "nets": len(nets_out),
              "nets_auto_named": 0, "nets_single_pin": sum(1 for n in nets_out.values() if len(n["pins"]) == 1),
              "parts_with_mpn": sum(1 for c in comps.values() if c["mpn"]), "parts_dni": 0,
              "pins_named": sum(1 for r, p in all_pins if comps[r]["pins"][p]["name"]),
              "pins_on_3plus_pin_parts": sum(1 for r, p in all_pins if len(comps[r]["pins"]) >= 3),
              "pins_named_from_text_layer": 0, "pins_unpaired_text_layer": 0, "popups": len(comps),
              "popups_on_pages": len(comps), "popups_matched": len(comps)}
    sheets = {f"S{p}": {"page": p, "parent": None} for p in S.SHEETS[board]}
    nl = {"board": board, "source": {"file": f"lumen-{board}.pdf", "sha256": "0" * 64}, "method": "synthetic",
          "sheets": sheets, "components": comps, "nets": nets_out, "counts": counts, "issues": []}
    return nl, bom


def schematic_pages(board: str, parts: dict) -> dict[int, list[str]]:
    pages: dict[int, list[str]] = {p: [f"Lumen {board} board, sheet {p}: {title}", ""] for p, title in S.SHEETS[board].items()}
    for ref, (mpn, value, what, page, pins) in parts.items():
        head = " ".join(x for x in (ref, mpn or "", value or "", what or "") if x)
        pages[page].append(head)
        for num, (name, net) in pins.items():
            pages[page].append(f"    pin {num}{(' ' + name) if name else ''}: {net or 'not connected'}")
        pages[page].append("")
    if board == "main":
        pages[5] += ["J5 mates with the head board's J1, pin for pin (J5-1 to J1-1 ... J5-8 to J1-8)."]
    else:
        pages[1] += ["J1 mates with the main board's J5, pin for pin."]
    return pages


def doc_pages(doc: dict) -> dict[int, list[str]]:
    pages: dict[int, list[str]] = {p: [doc["title"], f"{p}. {h}", ""] for p, h in doc["pages"].items()}
    for r in doc["records"]:
        lines = pages[r["p"]]
        lines.append(r["q"])
        if r["kind"] == "quirk":
            lines.append(r["text"])
        elif r["kind"] in ("limit", "timing") and r.get("cond"):
            lines.append(f"    condition: {r['cond']}")
        elif r["kind"] == "field" and r.get("enum"):
            lines += [f"    {k}: {v}" for k, v in r["enum"].items()]
        elif r["kind"] == "field" and r.get("desc"):
            lines.append(f"    {r['desc']}")
        elif r["kind"] == "register" and r.get("desc"):
            lines.append(f"    {r['desc']}")
    return pages


def write_pdf(path: Path, title: str, pages: dict[int, list[str]], outline: bool = True) -> None:
    import pymupdf
    doc = pymupdf.open()
    toc = []
    for p in sorted(pages):
        page = doc.new_page(width=595, height=842)
        text = "\n".join(pages[p])
        page.insert_textbox(pymupdf.Rect(48, 48, 547, 800), text, fontsize=8.5, fontname="cour")
        if outline:
            toc.append([1, pages[p][1] if len(pages[p]) > 1 and pages[p][1] else pages[p][0], p])
    doc.set_metadata({"title": title, "creationDate": "D:20261102100000", "modDate": "D:20261102100000"})
    if outline and toc:
        doc.set_toc(toc)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path), garbage=3, deflate=True, no_new_id=True)


def dt_json(fx: Fixture, aid: str) -> dict:
    nodes = {}
    ordinal = 10
    for label, (path, compat, addr, size, _name) in S.SOC.items():
        props = {}
        for p, v in fx.props.get(label, {}).items():
            props[p] = {"val": v, "loc": fx.loc(label, p)}
        nodes[path] = {"labels": [label], "compats": [compat], "okay": label not in S.SOC_DISABLED, "ordinal": ordinal,
                       "regs": [[addr, size]], "parent": "/soc", "props": props, "binding": True,
                       "refs": [{"prop": p, "node": fx.label_path[t]} for p, t in S.PHANDLE_PROPS.get(label, {}).items()]}
        ordinal += 1
    nodes["/zephyr,user"] = {"labels": [], "compats": [], "okay": True, "ordinal": ordinal, "regs": [], "parent": "/",
                             "props": {}, "binding": False}
    ordinal += 1
    for path, labels, compats, parent, _file, label in S.DT_NODES:
        props = {}
        for p, v in (fx.props.get(label, {}) if label else {}).items():
            props[p] = {"val": v, "loc": fx.loc(label, p)}
        refs = [{"prop": p, "node": fx.label_path[t]} for p, t in S.PHANDLE_PROPS.get(label or "", {}).items()]
        regs = []
        if label and "reg" in fx.props.get(label, {}):
            r = fx.props[label]["reg"]
            regs = [[r[0], r[1] if len(r) > 1 else None]]
        nodes[path] = {"labels": labels, "compats": compats, "okay": True, "ordinal": ordinal, "regs": regs,
                       "parent": parent, "props": props, "binding": bool(compats), "refs": refs}
        ordinal += 1
    uses = []
    for pin, label, kind, prop, func, flags in S.DT_USES:
        path = fx.label_path[label]
        n = nodes[path]
        compat = (n["compats"] or [None])[0]
        u = {"pin": pin, "node": path, "kind": kind, "prop": prop, "labels": list(n["labels"]), "compat": compat,
             "compats": list(n["compats"]), "index": 0, "loc": fx.loc(label if label != "zephyr,user" else "zephyr,user", prop)}
        if func:
            u["func"] = func
        if flags:
            u["flags"] = flags
        uses.append(u)
    devices = []
    for path, n in nodes.items():
        parent = n.get("parent")
        if parent in (S.SOC["i2c1"][0], S.SOC["spi0"][0]) and n["regs"]:
            bus_label = "i2c1" if parent == S.SOC["i2c1"][0] else "spi0"
            devices.append({"node": path, "labels": n["labels"], "compat": n["compats"][0], "bus": parent,
                            "bus_labels": [bus_label], "bus_kind": ["i2c" if bus_label == "i2c1" else "spi"],
                            "reg": n["regs"][0][0], "ordinal": n["ordinal"], "loc": fx.node_loc(n["labels"][0])})
    drivers = {k: [f"fw:{v}"] for k, v in S.DRIVERS.items()}
    drivers.update({k: [f"zephyr:{v}"] for k, v in ZEPHYR_DRIVERS.items()})
    gpio = {S.SOC[f"gpio{i}"][0]: str(i) for i in range(3)}
    return {"atlas": aid, "gpio_controllers": gpio, "stm32": False, "pin_decoder": "nordic", "nodes": nodes, "uses": uses,
            "devices": devices, "chosen": {"zephyr,flash-controller": fx.label_path["flash0"]}, "aliases": {},
            "exti_lines": {}, "drivers": drivers, "drivers_not_built": {},
            "consumers": {k: [f"fw:{f}" for f in v] for k, v in S.CONSUMERS.items()},
            "armed": {"lumen_chg4057": ["int-gpios"], "lumen_fga210": ["alert-gpios"], "lumen_imx330": ["int1-gpios"],
                      "lumen_als17": ["int-gpios"], "gpio_keys": ["gpios"]},
            "instantiated_ordinals": sorted(n["ordinal"] for n in nodes.values() if n["okay"] and n["compats"]),
            "mmio": {}, "n_tus": len(S.TUS), "svd": False}


def in_use_json() -> dict:
    out = {}
    for label, (path, compat, _a, _s, name) in S.SOC.items():
        on = label not in S.SOC_DISABLED
        out[name] = {"dt_okay": on, "instantiated": on, "touched_by_code": on, "compatible": compat, "node": path}
    return {"peripherals": out}


def conf_values(text: str) -> dict[str, tuple[str, int]]:
    out = {}
    for n, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^CONFIG_(\w+)=(.*)$", line.strip())
        if m:
            out[m.group(1)] = (m.group(2), n)
    return out


def kconfig_symbols(prj: str) -> tuple[dict, dict[str, str]]:
    syms: dict[str, dict] = {}
    values: dict[str, str] = {}
    frag_vals = [(f"fw:{DEFCONFIG_FILE}", conf_values(S.DEFCONFIG)), (f"fw:{PRJ_FILE}", conf_values(prj))]
    for name, (typ, val) in S.KCONFIG_ZEPHYR.items():
        e = {"t": typ, "v": val, "at": [f"zephyr:Kconfig.{name.lower()}:1"]}
        syms[name] = e
        values[name] = val
    kc_lines = S.APP_KCONFIG.splitlines()
    for i, line in enumerate(kc_lines, 1):
        m = re.match(r"^config (\w+)$", line)
        if not m:
            continue
        name = m.group(1)
        prompt = re.match(r'^\s*int "(.*)"$', kc_lines[i]).group(1)
        default = re.match(r"^\s*default (\S+)$", kc_lines[i + 1]).group(1)
        e = {"t": "int", "v": default, "at": [f"fw:{KCONFIG_FILE}:{i}"], "p": prompt, "def": [[default, "y"]]}
        syms[name] = e
        values[name] = default
    for frag, vals in frag_vals:
        for name, (v, ln) in vals.items():
            e = syms.setdefault(name, {"t": "bool", "v": v, "at": [f"zephyr:Kconfig.{name.lower()}:1"]})
            e.setdefault("asg", []).append([frag, ln, v])
            e["v"] = v
            values[name] = v
    return {"zephyr": ZEPHYR_VERSION, "app": "1.0.0", "fragments": [f for f, _ in frag_vals], "symbols": syms}, values


def dotconfig(values: dict[str, str]) -> str:
    lines = []
    for name in sorted(values):
        v = values[name]
        lines.append(f"# CONFIG_{name} is not set" if v == "n" else f"CONFIG_{name}={v}")
    return "\n".join(lines) + "\n"


def zephyr_dts(fx: Fixture, dt: dict) -> str:
    def fmt(v):
        if isinstance(v, str) and v.startswith("/"):
            return f"<&{next((l for l, p in fx.label_path.items() if p == v), v)}>"
        if isinstance(v, str):
            return f'"{v}"'
        if isinstance(v, list):
            return "<" + " ".join(hex(x) for x in v) + ">"
        return f"<{v}>"
    uses: dict[str, list[str]] = {}
    for u in dt["uses"]:
        if u["kind"] == "gpio":
            port, pin = u["pin"][1:].split(".")
            uses.setdefault(u["node"], []).append(f"\t{u['prop']} = <&gpio{port} {int(pin)} {FLAGS[u.get('flags', 'ACTIVE_HIGH')]}>;")
    out = ["/dts-v1/;", "", "/ {", '\tmodel = "Lumen bike light";', '\tcompatible = "lumen,lumen";']
    for path in sorted(dt["nodes"]):
        n = dt["nodes"][path]
        labels = ", ".join(n["labels"])
        out.append("")
        out.append(f"\t{(labels + ': ') if labels else ''}{path} {{")
        if n["compats"]:
            out.append(f"\t\tcompatible = {', '.join(json.dumps(c) for c in n['compats'])};")
        if n["regs"] and "reg" not in n["props"]:
            out.append(f"\t\treg = <{' '.join(hex(x) for x in n['regs'][0] if x is not None)}>;")
        out.append(f"\t\tstatus = \"{'okay' if n['okay'] else 'disabled'}\";")
        for k in sorted(n["props"]):
            out.append(f"\t\t{k} = {fmt(n['props'][k]['val'])};")
        for r in n.get("refs") or []:
            out.append(f"\t\t{r['prop']} = {fmt(r['node'])};")
        out += ["\t" + x for x in uses.get(path, [])]
        out.append("\t};")
    out.append("};")
    return "\n".join(out) + "\n"


def compile_commands(fw: Path) -> list[dict]:
    bdir = fw / "build"
    return [{"directory": str(bdir), "file": str(fw / f),
             "command": f"arm-zephyr-eabi-gcc -DKERNEL -I{fw}/app/src -Os -c {fw / f} -o {Path(f).stem}.c.obj"}
            for f in S.TUS]


def fw_ledger_rows(fw: Path) -> list[dict]:
    from embarch_atlas import usedfiles as UF
    from embarch_atlas.treehash import blob_id
    roles = [(BOARD_FILE, "dts"), (OVERLAY_FILE, "dts"), (DEFCONFIG_FILE, "conf"), (PRJ_FILE, "conf"),
             (KCONFIG_FILE, "kconfig"), ("app/src/lumen.h", "header")] + [(t, "tu") for t in S.TUS]
    rows = [{"image": UF.APP, "project": UF.FW_PROJECT, "path": rel, "blob": blob_id((fw / rel).read_bytes()), "role": role,
             "after_build": False} for rel, role in roles]
    for kind, files in (("devicetree", [BOARD_FILE, OVERLAY_FILE]), ("kconfig", [DEFCONFIG_FILE, PRJ_FILE])):
        names = [f"fw:{f}" for f in files]
        rows.append({"image": UF.APP, "project": UF.LIST_PROJECT, "path": kind, "role": "list", "files": names,
                     "blob": blob_id("\n".join(names).encode()), "after_build": False})
    return sorted(rows, key=lambda r: (r["image"], r["project"], r["path"], r["role"]))


def card_md(doc: dict, recs: list[dict]) -> str:
    lines = [f"# {doc['part']}: {doc['title']}", "", f"Document `{doc['doc_id']}`, {len(doc['pages'])} pages.", ""]
    lim = [r for r in recs if r["kind"] in ("limit", "timing")]
    if lim:
        lines += ["## Key limits", ""]
        for r in lim:
            vals = " ".join(f"{k} {r[k]}" for k in ("min", "typ", "max") if k in r)
            lines.append(f"- {r['sym']} {r.get('param', '')}: {vals} {r.get('unit', '')} (p{r['p']}, {r['id']})")
        lines.append("")
    regs = [r for r in recs if r["kind"] == "register"]
    if regs:
        lines += ["## Registers", ""] + [f"- {r['name']} at {r['addr']} (p{r['p']})" for r in regs] + [""]
    lines += ["## Sections", ""] + [f"- p{p}: {h}" for p, h in doc["pages"].items()]
    return "\n".join(lines) + "\n"


def atlas_toml(fw: Path, ws: Path) -> str:
    return (f'[project]\nfw = "{fw}"\nwest_topdir = "{ws}"\nsources = "embarch/hardware"\n\n'
            f'[mcu]\npart = "{S.MCU}"\nref = "main:U1"\n\n'
            '[[boards]]\nlabel = "main"\npdf = "lumen-main.pdf"\n\n[[boards]]\nlabel = "head"\npdf = "lumen-head.pdf"\n\n'
            f'[[targets]]\nname = "{S.TARGET}"\nboard = "lumen"\napp = "app"\nschematic_boards = ["main", "head"]\n')


def make_repo(fw: Path, overlay: str = S.APP_OVERLAY, prj: str = S.PRJ_CONF) -> str:
    fw.mkdir(parents=True, exist_ok=True)
    for rel, text in S.SOURCES.items():
        write(fw / rel, text)
    write(fw / BOARD_FILE, S.BOARD_DTS)
    write(fw / DEFCONFIG_FILE, S.DEFCONFIG)
    write(fw / OVERLAY_FILE, overlay)
    write(fw / PRJ_FILE, prj)
    write(fw / KCONFIG_FILE, S.APP_KCONFIG)
    subprocess.run(["git", "init", "-q", "-b", "main", str(fw)], check=True, env=GIT_ENV)
    git(fw, "add", "-A")
    git(fw, "commit", "-q", "-m", "Lumen firmware: board, app and drivers")
    (fw / ".git" / "info").mkdir(parents=True, exist_ok=True)
    (fw / ".git" / "info" / "exclude").write_text("embarch\nCLAUDE.local.md\n")
    write(fw / "CLAUDE.local.md", "@embarch/atlas/MAP.md\n")
    return git(fw, "rev-parse", "HEAD").strip()


def make_docs(fw: Path, ad: Path, pdfs: bool) -> None:
    from embarch_atlas import pdftext, render
    hw = fw / "embarch" / "hardware"
    for doc in D.DOCS:
        recs = D.records(doc)
        pdf = hw / doc["file"]
        if pdfs:
            write_pdf(pdf, doc["title"], doc_pages(doc))
            dd = pdftext.prep(pdf, ad, doc_id=doc["doc_id"], kind="datasheet", log=lambda *a: None)
        else:
            dd = ad / "docs" / doc["doc_id"]
            write_json(dd / "doc.json", {"doc_id": doc["doc_id"], "kind": "datasheet", "file": doc["file"],
                                         "pages": len(doc["pages"]), "sha256": "0" * 64})
            for p, lines in doc_pages(doc).items():
                write(dd / "pages" / f"p{p:03d}.txt", "\n".join(lines) + "\n")
        meta = json.loads((dd / "doc.json").read_text())
        meta.update({"part": doc["part"], "title": doc["title"]})
        write_json(dd / "doc.json", meta)
        by_kind: dict[str, list[dict]] = {}
        for r in recs:
            by_kind.setdefault(r["kind"], []).append(r)
        for kind, rows in by_kind.items():
            write(dd / "records" / f"{kind}.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        write(dd / "card.md", card_md(doc, recs))
        render.render_doc(dd)
    if pdfs:
        for board, parts in (("main", S.MAIN), ("head", S.HEAD)):
            write_pdf(hw / f"lumen-{board}.pdf", f"Lumen {board} board schematic", schematic_pages(board, parts))


def make_atlas(root: Path, fw: Path, ws: Path, head: str, pdfs: bool = True, run_join: bool = True) -> tuple[Path, str]:
    from embarch_atlas import join as J
    from embarch_atlas import smartpdf
    ad = fw / "embarch" / "atlas"
    write(ad / "atlas.toml", atlas_toml(fw, ws))
    for board, parts in (("main", S.MAIN), ("head", S.HEAD)):
        nl, bom = netlist(board, parts)
        bd = ad / "boards" / board
        write_json(bd / "netlist.json", nl)
        write_json(bd / "bom.json", bom)
        write(bd / "nets.md", smartpdf.render_nets_md(nl))
        write(bd / "parts.md", smartpdf.render_parts_md(nl, bom))
        write(bd / "issues.md", smartpdf.render_issues_md(nl))
    write_json(ad / "boards" / "system.json", {"interfaces": [
        {"id": "main:J5~head:J1", "a": "main:J5", "b": "head:J1", "rule": "identity", "prov": "engineer-declared"}]})
    make_docs(fw, ad, pdfs)
    for board in S.BOARDS:
        pdf = fw / "embarch" / "hardware" / f"lumen-{board}.pdf"
        if not pdfs:
            write(pdf, f"%PDF-1.4 Lumen {board} board placeholder\n")
        nlp = ad / "boards" / board / "netlist.json"
        nl = json.loads(nlp.read_text())
        nl["source"] = {"file": pdf.name, "sha256": sha256(pdf)}
        write_json(nlp, nl)
    aid = f"{S.TARGET}@{head[:12]}"
    at = ad / "atlases" / aid
    fx = Fixture()
    dt = dt_json(fx, aid)
    kc, values = kconfig_symbols(S.PRJ_CONF)
    write_json(at / "dt.json", dt)
    write_json(at / "in_use.json", in_use_json())
    write_json(at / "kconfig.json", kc)
    write(at / "build" / ".config", dotconfig(values))
    write(at / "build" / "zephyr.dts", zephyr_dts(fx, dt))
    write_json(at / "build" / "compile_commands.json", compile_commands(fw))
    from embarch_atlas import usedfiles as UF
    UF.write(at / UF.FW_FILE, fw_ledger_rows(fw))
    stamp = {"id": aid, "target": S.TARGET, "board": "lumen", "app": "app", "schematic_boards": list(S.BOARDS),
             "commit": head, "dirty": False, "west": [], "schematics": {},
             "mcu": {"part": S.MCU, "svd": None, "ref": "main:U1"},
             "tool": {"name": "embarch-atlas", "version": "0", "git": None}, "skill_versions": {},
             "created": "2026-11-02T10:30:00Z",
             "build": {"fw": str(fw), "worktree": str(Path("..") / ".."), "dir": None,
                       "from_worktree": {"dts_inputs_in_worktree": [BOARD_FILE, OVERLAY_FILE]}}}
    write_json(at / "atlas.json", stamp)
    if run_join:
        J.run(ad, at, log=lambda *a: None)
    return ad, aid


def make_dirty(root: Path) -> Path:
    d = root / "dirty"
    write(d / OVERLAY_FILE, S.DIRTY_OVERLAY)
    write(d / PRJ_FILE, S.DIRTY_PRJ_CONF)
    return d


BENCH = "bench"
BENCH_NAME = "build"
EDT_STAND_IN = b"Lumen fixture: stands in for a build's edt.pickle; its extraction sits in the atlas's cache\n"


def edited_props(overlay: str) -> dict[tuple[str, str], int]:
    lines = overlay.splitlines()
    out = {}
    for (label, prop), n in prop_lines(overlay).items():
        m = re.search(r"<(\d+)>", lines[n - 1])
        if m and S.DT_PROPS.get(label, {}).get(prop) not in (None, int(m.group(1))):
            out[(label, prop)] = int(m.group(1))
    return out


def build_info_yml(fw: Path) -> str:
    return ("cmake:\n  application:\n    source-dir: '" + str(fw / "app") + "'\n  board:\n    name: lumen\n"
            "  devicetree:\n    files:\n      - '" + str(fw / BOARD_FILE) + "'\n    user-files:\n      - '"
            + str(fw / OVERLAY_FILE) + "'\n  kconfig:\n    files:\n      - '" + str(fw / DEFCONFIG_FILE) + "'\n      - '"
            + str(fw / PRJ_FILE) + "'\nwest:\n  command: 'west build -b lumen app'\n")


def menuconfig_ninja(fw: Path, ws: Path, bdir: Path) -> str:
    return (f"build menuconfig: CUSTOM_COMMAND\n  COMMAND = cd {bdir / 'zephyr' / 'kconfig'} && /usr/bin/cmake -E env "
            f"ZEPHYR_BASE={ws / 'zephyr'} APPLICATION_SOURCE_DIR={fw / 'app'} KCONFIG_CONFIG={bdir / 'zephyr' / '.config'} "
            f"/usr/bin/python3 {ws / 'zephyr' / 'scripts' / 'kconfig' / 'menuconfig.py'} {ws / 'zephyr' / 'Kconfig'}\n")


def make_bench(root: Path, finished: float | None = None) -> Path:
    from embarch_atlas import buildq
    from embarch_atlas import load as LD
    root = Path(root)
    ws, dirty = root / "ws", root / "dirty"
    fw = ws / "lumen-fw"
    ad = fw / "embarch" / "atlas"
    aid = json.loads((ad / "current.json").read_text())["matches"][0]["atlas"] if (ad / "current.json").is_file() else None
    aid = aid or next(p.name for p in sorted((ad / "atlases").iterdir()) if (p / "atlas.json").is_file())
    overlay, prj = (dirty / OVERLAY_FILE).read_text(), (dirty / PRJ_FILE).read_text()
    fx = Fixture(overlay, prj, edited_props(overlay))
    dt = dt_json(fx, aid)
    kc, values = kconfig_symbols(prj)
    bdir = root / BENCH / BENCH_NAME
    if bdir.exists():
        shutil.rmtree(bdir)
    z = bdir / "zephyr"
    write(z / "zephyr.dts", zephyr_dts(fx, dt))
    write(z / ".config", dotconfig(values))
    z.joinpath("edt.pickle").write_bytes(EDT_STAND_IN)
    write(z / "zephyr.dts.d", f"zephyr.dts: {fw / BOARD_FILE} {fw / OVERLAY_FILE}\n")
    write(z / "kconfig" / "sources.txt", f"{fw / KCONFIG_FILE}\n")
    write_json(bdir / "compile_commands.json", [{**c, "directory": str(bdir)} for c in compile_commands(fw)])
    write(bdir / "build_info.yml", build_info_yml(fw))
    write(bdir / "build.ninja", menuconfig_ninja(fw, ws, bdir))
    write_json(bdir / "target.json", {"project": "lumen", "board": "lumen", "soc": S.MCU.lower(), "cpucluster": None,
                                      "variant": None, "revision": None, "app": "app", "snippets": [], "extra_args": []})
    write_json(bdir / "embarch-build.json", {"success": True, "memory": {}, "finished_at": int(finished or 0) or None})
    stamp_bench(bdir, finished)
    cache = ad / "cache"
    write_json(cache / "dt" / f"{buildq._key(EDT_STAND_IN)}.json", dt)
    frags = [S.DEFCONFIG.encode(), prj.encode()]
    write_json(cache / "kconfig" / f"{buildq._key((z / '.config').read_bytes(), b'', *frags)}.json", kc)
    at = ad / "atlases" / aid
    stamp = json.loads((at / "atlas.json").read_text())
    stamp.setdefault("build", {})["identity"] = LD.identity(bdir, fw)
    write_json(at / "atlas.json", stamp)
    return bdir


def stamp_bench(bdir: Path, finished: float | None = None) -> float:
    import time
    t = float(finished) if finished else time.time() + 2
    for f in Path(bdir).rglob("*"):
        if f.is_file():
            os.utime(f, (t - 1, t - 1))
    rec = Path(bdir) / "embarch-build.json"
    rec.write_text(json.dumps({**json.loads(rec.read_text()), "finished_at": int(t)}, indent=1) + "\n")
    os.utime(rec, (t - 1, t - 1))
    return t


def build(root: Path, pdfs: bool = True, run_join: bool = True) -> dict:
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    ws = root / "ws"
    fw = ws / "lumen-fw"
    write(ws / "zephyr" / "VERSION", "VERSION_MAJOR = 4\nVERSION_MINOR = 2\nPATCHLEVEL = 0\n")
    head = make_repo(fw)
    ad, aid = make_atlas(root, fw, ws, head, pdfs, run_join)
    dirty = make_dirty(root)
    bench = make_bench(root)
    from . import questions as Q
    view = Q.View(ad, aid, fw)
    gold = Q.golden(view)
    gdir = root / "golden"
    write(gdir / "multihop.jsonl", "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in gold))
    dview = Q.View(ad, aid, fw, dirty=dirty)
    dgold = Q.golden_dirty(dview)
    ddir = root / "golden-dirty"
    write(ddir / "dirty.jsonl", "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in dgold))
    ndir = root / "golden-dirty-nohint"
    write(ndir / "dirty.jsonl", "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in Q.golden_dirty_no_hint(dview)))
    return {"root": root, "ws": ws, "fw": fw, "atlas_dir": ad, "atlas": aid, "commit": head, "dirty": dirty, "bench": bench,
            "golden": gdir / "multihop.jsonl", "golden_dirty": ddir / "dirty.jsonl",
            "golden_dirty_nohint": ndir / "dirty.jsonl"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="build the invented Lumen product: firmware repo, documents, atlas, golden sets")
    p.add_argument("root")
    p.add_argument("--no-pdf", action="store_true")
    p.add_argument("--no-join", action="store_true")
    p.add_argument("--bench-only", action="store_true", help="add the bench build of the edited tree to a root already built")
    a = p.parse_args(argv)
    if a.bench_only:
        print(make_bench(Path(a.root)))
        return 0
    out = build(Path(a.root), not a.no_pdf, not a.no_join)
    print(json.dumps({k: str(v) for k, v in out.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
