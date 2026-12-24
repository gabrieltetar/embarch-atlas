from __future__ import annotations

import argparse
import copy
import re
import json
import shutil
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..factstore import store as st
from . import walks as wk
from .lines import SEP, cites_text, fact_line, scalar_text, source_text, weakest
from .view import HARDWARE_PLANES, View, label_of, parts

VERSION = "0.1.0"
INDEX = "INDEX.txt"
FINDINGS = "findings.txt"
ABSENT = "absent.txt"
STALE = "STALE.txt"
STAMP = ".render.json"
THINGS = "things"
WALKS = "walks"
UTF8 = "utf-8"
NOT_CHECKED = "freshness not checked: no version check ran for this folder\n"
PART_PIN_USES = 4
DEFAULT_WALK = {"pin": "signal", "net": "signal", "periph": "bus", "clk": "clock", "irq": "irq"}


def fname(name: str) -> str:
    text = name.replace("/", "%2F") or st.EMPTY
    return "%2E" + text[1:] if text.startswith(".") else text


def node_path(image: str, path_name: str) -> str:
    raw = st.unesc(path_name).strip("/")
    if not raw:
        return f"{THINGS}/node/{image}/_root.txt"
    return f"{THINGS}/node/{image}/" + "/".join(fname(st.esc(p)) for p in raw.split("/")) + ".txt"


def chip_home(view: View, chip: str) -> str:
    return f"{THINGS}/chip/{fname(chip)}.txt"


def home(view: View, fact: Mapping[str, Any]) -> str:
    a, k, v = str(fact["a"]), fact["kind"], fact.get("v") or {}
    p = parts(a)
    if k == "chip":
        return chip_home(view, p[1])
    if k in ("periph", "gate"):
        return f"{THINGS}/periph/{fname(p[1])}/{fname(p[2])}.txt"
    if k in ("reg", "field"):
        return f"{THINGS}/regs/{fname(p[1])}/{fname(p[2])}.txt"
    if k == "irq":
        periphs = v.get("periphs") or []
        return home(view, {"a": periphs[0], "kind": "periph"}) if periphs else chip_home(view, p[1])
    if k == "clk":
        return f"{THINGS}/clock/{fname(p[1])}/{fname(p[2])}.txt"
    if k == "pin":
        return f"{THINGS}/pin/{fname(p[1])}/{fname(p[2])}.txt"
    if k == "pinfn":
        return home(view, {"a": str(v.get("pin")), "kind": "pin"})
    if k == "trait":
        return f"{THINGS}/doc/{fname(p[1])}/trait.txt"
    if k in ("board", "grp", "note", "rw"):
        return f"{THINGS}/board/{fname(p[1])}.txt"
    if k in ("part", "bom", "pad"):
        return f"{THINGS}/part/{fname(p[1])}/{fname(p[2])}.txt"
    if k == "mate":
        return f"{THINGS}/part/{fname(p[1])}/{fname(p[2])}.txt"
    if k == "net":
        return f"{THINGS}/net/{fname(p[1])}/{fname(p[2])}.txt"
    if k in ("node", "dev"):
        return node_path(p[1], ":".join(p[2:]))
    if k == "prop":
        return node_path(p[1], ":".join(p[2:]).partition("#")[0])
    if k in ("sym", "idiom"):
        return f"{THINGS}/config/{fname(p[1])}.txt"
    if k == "use":
        subject = str(v.get("subject") or "")
        if subject:
            return home(view, view.get(subject) or {"a": subject, "kind": subject.partition(":")[0]})
        return f"{THINGS}/config/{fname(p[1])}.txt"
    if k == "symb":
        if v.get("type") == "function":
            return f"{THINGS}/func/{fname(p[1])}/{fname(':'.join(p[2:]))}.txt"
        return f"{THINGS}/code/{fname(p[1])}/objects.txt"
    if k in ("assign", "regop", "call", "guard") or (k == "remark" and v.get("in")):
        owner = str(v.get("caller") if k == "call" else v.get("in") or "")
        if owner:
            return f"{THINGS}/func/{fname(parts(owner)[1])}/{fname(':'.join(parts(owner)[2:]))}.txt"
        return f"{THINGS}/func/{fname(p[1])}/{fname(':'.join(p[2:]).partition('>')[0])}.txt"
    if k == "remark":
        return f"{THINGS}/code/{fname(p[1])}/remarks.txt"
    if k in ("unit", "const", "link"):
        return f"{THINGS}/code/{fname(p[1])}/{ {'unit': 'units', 'const': 'consts', 'link': 'link'}[k] }.txt"
    if k in ("req", "feat", "ifc", "mode"):
        return f"{THINGS}/product/{k}.txt"
    if k == "type":
        return f"{THINGS}/doc/{fname(p[1])}/type.txt"
    if k == "bridge":
        return f"{THINGS}/bridge.txt"
    return f"{THINGS}/doc/{fname(p[1])}/{k}.txt"


@dataclass
class Thing:
    path: str
    address: str
    facts: list[dict] = field(default_factory=list)
    walks: list[wk.Walk] = field(default_factory=list)
    extra: list[dict] = field(default_factory=list)
    names: set[str] = field(default_factory=set)


def title_address(view: View, path: str, facts: list[dict]) -> str:
    for kind in PRIMARY[:12]:
        hit = next((f["a"] for f in facts if f["kind"] == kind), None)
        if hit:
            return hit
    return path[len(THINGS) + 1:-len(".txt")]


def names_of(view: View, fact: Mapping[str, Any]) -> set[str]:
    v = fact.get("v") or {}
    out = {st.unesc(parts(str(fact["a"]))[-1].partition("#")[0])}
    for key in ("name", "ref", "mpn", "text", "path", "signal", "label", "driver", "type"):
        x = v.get(key)
        if isinstance(x, str) and x and len(x) <= 64:
            out.add(x)
    for key in ("labels", "compatible", "mpn"):
        for x in v.get(key) if isinstance(v.get(key), list) else []:
            if isinstance(x, str):
                out.add(x)
    if fact["kind"] == "use" and v.get("setting") in ("signal", "handler") and isinstance(v.get("value"), str):
        out.add(v["value"])
    if fact["kind"] == "part" and v.get("value") and st.is_quantity(v["value"]):
        out.add(scalar_text(v["value"]).replace(" ", ""))
    return {n for n in out if n}


PRIMARY = ("part", "net", "pin", "node", "periph", "clk", "chip", "board", "type", "symb", "dev", "bom", "gate", "irq")
NUMBER = re.compile(r"(\d+)")


def natural(text: str) -> tuple:
    return tuple(int(x) if x.isdigit() else x for x in NUMBER.split(text))


def fact_order(fact: Mapping[str, Any]) -> tuple:
    kind = fact["kind"]
    seq = (fact.get("v") or {}).get("seq")
    rank = PRIMARY.index(kind) if kind in PRIMARY else len(PRIMARY)
    in_code = kind in ("assign", "regop", "call", "guard", "remark")
    return (rank, 0 if in_code else 1, seq if in_code and isinstance(seq, int) else 1 << 30, natural(str(fact["a"])))


def collect(view: View) -> dict[str, Thing]:
    things: dict[str, Thing] = {}
    for f in view.facts:
        path = home(view, f)
        t = things.setdefault(path, Thing(path, ""))
        t.facts.append(f)
        if f["kind"] not in ("pad", "use", "prop", "field", "assign", "regop", "call", "guard", "remark", "says", "trait",
                             "limit", "timing", "tpin", "treg", "quirk", "strap", "formula", "std", "sym", "const", "unit",
                             "link", "req", "bridge", "note", "mate", "pinfn"):
            t.names |= names_of(view, f)
        elif f["kind"] == "use":
            t.names |= {n for n in names_of(view, f) if f["v"].get("setting") in ("signal", "handler")}
    for t in things.values():
        t.facts.sort(key=fact_order)
        group = group_title(t.path)
        t.address = group or title_address(view, t.path, t.facts)
        if group:
            t.names = set()
    return things


GROUP_FILES = {"objects": "data symbols", "consts": "constants and macros", "units": "translation units",
               "link": "linker sections and symbols", "remarks": "comments outside a function"}


def group_title(path: str) -> str | None:
    p = path[len(THINGS) + 1:-len(".txt")].split("/")
    if p[0] == "code" and len(p) == 3:
        return f"{GROUP_FILES.get(p[2], p[2])} of image {p[1]}, one a line"
    if p[0] == "config":
        return f"config symbols and pin idioms of image {p[1]}, one a line"
    if p[0] == "product":
        return f"{p[1]} facts of the product documents, one a line"
    if p[0] == "bridge":
        return "bridges, the premises of the cross-source rules, one a line"
    if p[0] == "doc" and len(p) == 3 and p[2] != "type":
        return f"{p[2]} facts of {st.unesc(p[1])} from its documents, one a line"
    return None


def attach(view: View, things: dict[str, Thing]) -> None:
    for t in things.values():
        kind = t.address.partition(":")[0]
        walk = DEFAULT_WALK.get(kind)
        if walk:
            t.walks.append(wk.RUN[walk](view, t.address))
            if kind == "periph":
                add_periph(view, t)
            if kind == "net" and any(f["kind"] == "net" and wk.is_rail(view, f) for f in t.facts):
                t.walks.append(wk.power(view, t.address))
        elif kind == "part":
            add_part(view, t)
        elif kind == "type":
            for p in view.parts_of_type.get(t.address, []):
                t.extra.append(p)
                t.names.add(str(p["v"].get("ref")))
        elif kind == "node":
            add_node(view, t)
        elif kind == "symb":
            add_func(view, t)
        for f in list(t.facts):
            for n in view.notes_about.get(f["a"], []):
                t.extra.append(n)


def add_periph(view: View, t: Thing) -> None:
    t.walks.append(wk.clock(view, t.address))
    for irq in sorted({f["a"] for f in t.facts if f["kind"] == "irq"}):
        t.walks.append(wk.irq(view, irq))
    periph = view.get(t.address)
    w = wk.Walk("links", t.address)
    if view.regs_of.get(t.address):
        w.next.append(home(view, view.regs_of[t.address][0]))
    for node in view.nodes_at((periph or {}).get("v", {}).get("base")):
        w.add(node)
        w.next.append(home(view, node))
        t.names |= set(node["v"].get("labels") or [])
    if w.next:
        t.walks.append(w)


def add_part(view: View, t: Thing) -> None:
    part = view.get(t.address)
    if part is None:
        return
    w = wk.Walk("signal", t.address)
    pins_of = {p["v"]["chip_pin"] for p in view.pads_of_part.get(t.address, []) if p["v"].get("chip_pin")}
    for pad in sorted(view.pads_of_part.get(t.address, []), key=lambda p: natural(p["a"])):
        net = pad["v"].get("net")
        if not net:
            continue
        tp = wk.tpin_of(view, part, str(pad["v"].get("number")))
        w.add(tp)
        pins = wk.chip_pins_on(view, net)
        others = [p for p in view.pads_on_net.get(net, []) if p["v"].get("part") != t.address]
        w.hop(pad["a"], net, wk.joined([*pins, *(str(p["v"].get("part")) for p in others)]) or "no other pad")
        for pin in pins:
            w.add(view.get(pin))
            if len(pins_of) <= PART_PIN_USES:
                for u in view.uses_of.get(pin, []):
                    if u["v"].get("setting") in ("function", "signal"):
                        w.add(u)
            else:
                w.next.append(home(view, view.get(pin) or {"a": pin, "kind": "pin"}))
        for m in view.mates_of_pad.get(pad["a"], []):
            w.add(m)
    if part["v"].get("type"):
        w.add(view.get(part["v"]["type"]))
        w.next.append(home(view, {"a": part["v"]["type"], "kind": "type"}))
    for d in view.kind("dev"):
        if d["v"].get("represents") == t.address:
            w.add(d)
            w.next.append(home(view, d))
    t.walks.append(w)


def add_node(view: View, t: Thing) -> None:
    w = wk.Walk("signal", t.address)
    for prop in view.props_of.get(t.address, []):
        for ref in prop["v"].get("refs") or []:
            if ref.startswith("pin:"):
                s = wk.signal(view, ref)
                for f in s.facts:
                    if f["kind"] in ("pin", "pad", "net", "part"):
                        w.add(f)
                w.chain += s.chain
            elif view.get(ref):
                w.next.append(home(view, view.get(ref)))
    for c in view.children_of.get(t.address, []):
        w.next.append(home(view, c))
    node = view.get(t.address)
    unit = str((node or {}).get("v", {}).get("path") or "").rpartition("@")[2]
    if unit:
        for p in view.kind("periph"):
            if [n["a"] for n in view.nodes_at(p["v"].get("base"))].count(t.address):
                w.add(p)
                w.next.append(home(view, p))
    if w.facts or w.next:
        t.walks.append(w)


def add_func(view: View, t: Thing) -> None:
    w = wk.Walk("calls", t.address)
    image = parts(t.address)[1]
    for f in t.facts:
        if f["kind"] == "call":
            for s in view.symb_named.get((image, str(f["v"].get("callee"))), []):
                if s["v"].get("type") == "function":
                    w.next.append(home(view, s))
    if w.next:
        t.walks.append(w)


def walk_block(view: View, w: wk.Walk, marks: Mapping[str, dict] | None, shown: set[str] | None = None) -> list[str]:
    out = [f"== walk {w.name} from {w.start}"]
    out += [f"chain: {c}" for c in w.chain]
    for f in w.facts:
        if shown is None or st.fact_key(f) not in shown:
            out.append(fact_line(view, f, (marks or {}).get(st.fact_key(f))))
    out += [f"hop failed: {x}" for x in w.failed]
    nxt = sorted(set(w.next))
    if nxt:
        out.append("read next: " + ", ".join(nxt))
    return out


def footer(view: View, facts: list[dict], image: str | None, stale: int | None) -> str:
    fresh = "STALE.txt" if stale is None else ("none" if stale == 0 else f"{stale} stale facts here, see STALE.txt")
    return SEP.join(["-- weakest: " + weakest(facts), f"config {view.config or '-'}", f"image {image or '-'}",
                     f"state {view.label}", f"stale: {fresh}"])


def image_of(facts: Iterable[Mapping[str, Any]]) -> str | None:
    images = sorted({(f.get("scope") or {}).get("image") for f in facts} - {None})
    return ", ".join(images) if images else None


def thing_text(view: View, t: Thing, marks: Mapping[str, dict] | None) -> str:
    marks = marks or {}
    stale = [f for f in t.facts + t.extra if marks.get(st.fact_key(f), {}).get("mark") == "stale"]
    head = f"thing {t.address}"
    if stale:
        changed = sorted({p for f in stale for p in marks[st.fact_key(f)].get("files") or []})
        head += f" | STALE: {len(stale)} facts, changed {', '.join(changed)}"
    lines = [head]
    lines += [fact_line(view, f, marks.get(st.fact_key(f))) for f in t.facts]
    shown = {st.fact_key(f) for f in t.facts}
    if t.extra:
        lines.append("== joined")
        for f in t.extra:
            if st.fact_key(f) not in shown:
                shown.add(st.fact_key(f))
                lines.append(fact_line(view, f, marks.get(st.fact_key(f))))
    every = list(t.facts) + list(t.extra)
    for w in t.walks:
        lines += walk_block(view, w, marks, shown)
        shown |= {st.fact_key(f) for f in w.facts}
        every += w.facts
    lines.append(footer(view, every, image_of(t.facts), len(stale) if marks else None))
    return "\n".join(lines) + "\n"


def walk_files(view: View, marks: Mapping[str, dict] | None) -> dict[str, str]:
    out = {}
    for name, starts in wk.STARTS.items():
        for start in starts(view):
            w = wk.RUN[name](view, start)
            body = walk_block(view, w, marks)
            body.append(footer(view, w.facts, image_of(w.facts), None if marks is None else
                               sum(1 for f in w.facts if (marks or {}).get(st.fact_key(f), {}).get("mark") == "stale")))
            out[f"{WALKS}/{name}/{fname(':'.join(parts(start)[1:]))}.txt"] = "\n".join(body) + "\n"
    return out


def finding_block(view: View, f: Mapping[str, Any]) -> list[str]:
    head = SEP.join([f"finding {f.get('rule')}", str(f.get("state")), f"config {f.get('config')}", f"image {f.get('image') or '-'}",
                     str(f.get("prov") or "-")])
    out = [head]
    if f.get("subject"):
        out.append("subject: " + ", ".join(f["subject"]))
    if f.get("field"):
        out.append(f"field: {f['field']}")
    for s in f.get("sides") or []:
        out.append(SEP.join([f"side {s.get('side')}", str(s.get("fact") or "absent"), scalar_text(s.get("value")),
                             cites_text(view, s)]))
    if f.get("reason"):
        out.append(f"why not run: {f['reason']}")
    if f.get("premises"):
        out.append("premises: " + ", ".join(f["premises"]))
    return out


def findings_text(view: View) -> str:
    order = {"raised": 0, "fixed": 1, "not-run": 2}
    rows = sorted(view.findings, key=lambda f: (order.get(str(f.get("state")), 3), str(f.get("rule")), f["key"]))
    counts = defaultdict(int)
    for f in rows:
        counts[str(f.get("state"))] += 1
    out = ["findings: " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) if rows else "findings: none"]
    for f in rows:
        out += finding_block(view, f)
    out.append(footer(view, [], None, None))
    return "\n".join(out) + "\n"


def absent_text(view: View) -> str:
    out = ["searched in full: a name of this kind that is not in INDEX.txt is not there"]
    for row in view.coverage:
        out.append(SEP.join([f"{row['kind']} of {row['of']}", "searched in full",
                             ", ".join(source_text(view, s) for s in row.get("sources") or [])]))
    absent = [f for f in view.facts if f.get("status") == "absent"]
    out.append(f"absent facts: {len(absent)}")
    out += [fact_line(view, f) for f in absent]
    out.append(footer(view, absent, None, None))
    return "\n".join(out) + "\n"


def index_text(things: Mapping[str, Thing], walked: Iterable[str]) -> str:
    out = []
    for path in sorted(things):
        t = things[path]
        names = sorted(n for n in t.names if n and n != t.address)
        out.append(SEP.join([path, t.address, " ".join(" ".join(n.split()) for n in names)]))
    for path in sorted(walked):
        out.append(SEP.join([path, "walk " + path.split("/")[1], path.rsplit("/", 1)[-1][:-len(".txt")]]))
    return "\n".join(out) + "\n"


def render(view: View, marks: Mapping[str, dict] | None = None) -> dict[str, str]:
    things = collect(view)
    attach(view, things)
    files = {path: thing_text(view, t, marks) for path, t in things.items()}
    walked = walk_files(view, marks)
    files.update(walked)
    files[FINDINGS] = findings_text(view)
    files[ABSENT] = absent_text(view)
    files[INDEX] = index_text(things, walked)
    return files


def stamp(view: View) -> dict:
    return {"renderer": VERSION, "contract": st.VERSION, "label": view.label, "state": view.state_id,
            "stores": sorted(s.manifest.get("content") or "" for s in view.stores), "config": view.config,
            "images": [i["id"] for i in view.images]}


def write(files: Mapping[str, str], out: Path, meta: Mapping[str, Any] | None = None, stale_text: str | None = None) -> None:
    out = Path(out)
    if out.is_symlink():
        out.unlink()
    elif out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for rel, text in files.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode(UTF8))
    (out / STALE).write_bytes((stale_text or NOT_CHECKED).encode(UTF8))
    if meta is not None:
        (out / STAMP).write_bytes((json.dumps(meta, sort_keys=True, indent=1) + "\n").encode(UTF8))


def load_view(store_dirs: Iterable[Path]) -> View:
    return View([st.Store.load(p) for p in store_dirs])


def hardware_only(view: View) -> View:
    out = copy.copy(view)
    out.facts = [f for f in view.facts if f.get("plane") in HARDWARE_PLANES]
    out.findings = []
    out._index()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.filesfirst.render",
                                 description="render one firmware state's fact stores into a folder of small text files")
    ap.add_argument("--store", type=Path, action="append", required=True, help="a store folder; repeat for stores of one state")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    started = time.monotonic()
    view = load_view(a.store)
    files = render(view)
    write(files, a.out, stamp(view))
    sys.stdout.write(json.dumps({"state": view.label, "files": len(files), "seconds": round(time.monotonic() - started, 2),
                                 "bytes": sum(len(t.encode(UTF8)) for t in files.values())}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
