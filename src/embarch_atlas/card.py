"""`embarch-atlas card <address>`: one entity as a glance (DESIGN.md "The card"). The text blocks an LLM agent reads in
one cheap call, and with `--json` the same plus a small inert SVG crop cut from positions `graph.json` already holds
(`crop.py`), for EmbArch Chat's preview. Nothing in the Probing block is a runtime claim: it says what is wired and what
the build binds, with cites; a value appears only when a record with a cite gives one."""
from __future__ import annotations

import json
import math
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from . import common
from .addresses import CHANNEL

SCHEMA = 1
WHY_MAX = 5
PINS_MAX = 6
NEARBY = 3
PROBLEMS_MAX = 2
NOTE_MAX = 200
TAGS = {"llm-unverified": "proposed, llm-unverified", "deterministic": "rule"}
SIDE_UNKNOWN = "not known: the atlas has read no board layout"
_GRAPH: dict[str, tuple[Any, dict]] = {}


def _json(p: Path) -> Any:
    try:
        return common.read_json(p)
    except (OSError, ValueError):
        return None


def graph_of(atlas: Path) -> dict:
    p = Path(atlas) / "graph.json"
    st = p.stat()
    sig = (st.st_mtime_ns, st.st_size)
    hit = _GRAPH.get(str(p))
    if hit and hit[0] == sig:
        return hit[1]
    g = common.read_json(p)
    _GRAPH.clear()
    _GRAPH[str(p)] = (sig, g)
    return g


class View:
    def __init__(self, ad: Path, atlas: Path):
        self.ad, self.atlas = Path(ad), Path(atlas)
        self.g = graph_of(atlas)
        self.nodes = {n["id"]: n for n in self.g.get("nodes") or []}
        self.nets = self.g.get("nets") or {}
        self.groups = {x["id"]: x for x in self.g.get("groups") or []}
        self.features = {x["id"]: x for x in self.g.get("features") or []}
        self.entities = {x["id"]: x for x in self.g.get("entities") or []}
        self.problems = {x["id"]: x for x in self.g.get("problems") or []}
        self.fps = {f["id"]: f for f in (self.g.get("map") or {}).get("footprints") or []}
        self._netlists: dict[str, dict] = {}
        self._placement: dict[str, dict | None] = {}

    def netlist(self, board: str) -> dict:
        if board not in self._netlists:
            self._netlists[board] = _json(self.ad / "boards" / board / "netlist.json") or {}
        return self._netlists[board]

    def placement(self, board: str) -> dict | None:
        if board not in self._placement:
            self._placement[board] = _json(self.ad / "boards" / board / "placement.json")
        return self._placement[board]

    def resolve(self, address: str) -> tuple[str | None, str | None]:
        a = address.strip()
        if a in self.nodes:
            return a, None
        if a.startswith("net:"):
            key = a[4:]
            if key in self.nets:
                return a, None
            board, _, name = key.partition(":")
            for k, n in self.nets.items():
                if n.get("board") == board and name in (n.get("aliases") or []):
                    return f"net:{k}", a
            return None, None
        for table in (self.groups, self.features):
            if a in table:
                return a, None
            for k, x in table.items():
                if a in (x.get("aliases") or []):
                    return k, a
        if a in self.entities:
            return a, None
        if a.startswith("prob:") and a[5:] in self.problems:
            return a, None
        m = re.fullmatch(r"(?:hw:)?(?:(\w+):)?([A-Z]+\d+[A-Z]?" + CHANNEL + ")", a)
        if m:
            boards = [m.group(1)] if m.group(1) else sorted({n.get("board") for n in self.nodes.values() if n.get("board")})
            for b in boards:
                if f"hw:{b}:{m.group(2)}" in self.nodes:
                    return f"hw:{b}:{m.group(2)}", None
        return None, None


def _tag(prov: str | None) -> str:
    return TAGS.get(prov or "", prov or "")


def _cite(c: Any) -> str | None:
    if not c:
        return None
    if isinstance(c, dict):
        doc = c.get("doc") or ""
        return f"{doc.replace('sch:', 'sch ')} p{c['p']}" if c.get("p") else doc or None
    return str(c)


def _why(v: View, addr: str) -> list[dict]:
    rungs = (v.g.get("why") or {}).get(addr) or []
    full = [r for r in rungs if not r.get("empty")]
    pick = full[:WHY_MAX] if full else rungs[:1]
    return [{"rung": r.get("rung"), "text": r.get("text") or "", "prov": r.get("prov"), "cite": _cite(r.get("cite"))}
            for r in pick]


def _kind(addr: str, v: View) -> str:
    head = addr.split(":", 1)[0]
    return {"hw": "part", "net": "net", "grp": "group", "feat": "feature", "periph": "peripheral", "pin": "mcu-pin",
            "dt": "devicetree", "req": "requirement", "prob": "problem", "code": "module", "ext": "external",
            "flight": "flight"}.get(head, head)


def _label(v: View, addr: str) -> str:
    if addr in v.nodes:
        n = v.nodes[addr]
        return n.get("ref") or n.get("label") or addr
    if addr.startswith("net:"):
        return addr.split(":", 2)[2]
    for t in (v.groups, v.features):
        if addr in t:
            return t[addr].get("name") or addr
    if addr.startswith("prob:"):
        return addr[5:]
    return addr.split(":", 1)[-1]


def _part_nets(n: dict) -> list[str]:
    out = []
    for p in (n.get("sym") or {}).get("pins") or []:
        if p.get("net") and p["net"] not in out:
            out.append(p["net"])
    return out


def _signal(v: View, key: str) -> bool:
    n = v.nets.get(key) or {}
    return not n.get("ground") and not n.get("rail")


def _pin_role(v: View, board: str, ref: str, pin: str) -> str:
    node = v.nodes.get(f"hw:{board}:{ref}") or {}
    comp = ((v.netlist(board).get("components") or {}).get(ref) or {})
    name = ((comp.get("pins") or {}).get(pin) or {}).get("name")
    role = (node.get("role") or {}).get("text")
    if node.get("sym_kind") == "ic" or len((node.get("sym") or {}).get("pins") or []) > 2:
        return f"pin {pin}" + (f" ({name})" if name else "")
    return role or (f"pin {pin} ({name})" if name else f"pin {pin}")


def _mcu_reach(v: View, net_key: str) -> list[dict]:
    out = []
    for n in v.nodes.values():
        if n.get("kind") == "pin" and n.get("net") == net_key:
            out.append(_pin_use(v, n, "current"))
    if out:
        return out
    seen = set()
    net = v.nets.get(net_key) or {}
    for gid in net.get("groups") or []:
        g = v.groups.get(gid) or {}
        for port in g.get("ports") or []:
            if port.get("dir") == "power":
                continue
            for to in port.get("to") or []:
                if to.startswith("pin:") and to in v.nodes and to not in seen:
                    seen.add(to)
                    out.append(_pin_use(v, v.nodes[to], f"via {gid}"))
    return out[:3]


def _pin_use(v: View, pin: dict, via: str) -> dict:
    uses = pin.get("uses") or []
    use = next((u for u in uses if u.get("func")), uses[0] if uses else {})
    func = use.get("func") or pin.get("sub")
    periph = None
    if func:
        m = re.match(r"([A-Z]+\d*)_", func)
        if m and f"periph:{m.group(1)}" in v.nodes:
            periph = f"periph:{m.group(1)}"
    node = f"dt:{use['label']}" if use.get("label") else None
    return {"pin": pin["id"], "periph": periph, "use": func, "node": node, "from": via}


def _xy(v: View, addr: str) -> tuple[float, float] | None:
    n = v.nodes.get(addr)
    if n and n.get("x") is not None:
        return float(n["x"]), float(n["y"])
    return None


def _ground_tp(v: View, near: tuple[float, float] | None, board: str) -> dict | None:
    best = None
    for n in v.nodes.values():
        if n.get("sym_kind") != "testpoint" or n.get("board") != board:
            continue
        nets = _part_nets(n)
        g = next((k for k in nets if (v.nets.get(k) or {}).get("ground")), None)
        if not g:
            continue
        d = math.dist(near, (n["x"], n["y"])) if near else 0.0
        if best is None or d < best[0]:
            best = (d, {"part": n["id"], "net": f"net:{g}"})
    return best[1] if best else None


def _nearby_sheet(v: View, addr: str) -> list[str]:
    n = v.nodes.get(addr)
    if not n or n.get("x") is None:
        return []
    cands = [(math.dist((n["x"], n["y"]), (m["x"], m["y"])), m["id"]) for m in v.nodes.values()
             if m.get("kind") == "part" and m["id"] != addr and m.get("board") == n.get("board")
             and m.get("sheet") == n.get("sheet") and m.get("x") is not None]
    return [i for _d, i in sorted(cands)[:NEARBY]]


def _records(v: View, words: list[str]) -> list[dict]:
    out = []
    if not words:
        return out
    rx = re.compile(r"(?<![\w])(" + "|".join(re.escape(w) for w in words if w) + r")(?![\w])")
    for f in sorted((v.ad / "docs").glob("*/records/*.jsonl")):
        if f.stem not in ("quirk", "limit"):
            continue
        try:
            rows = common.read_jsonl(f)
        except (OSError, ValueError):
            continue
        for r in rows:
            text = r.get("text") or r.get("summary") or ""
            if rx.search(text):
                out.append({"kind": r.get("kind") or f.stem, "text": text[:160], "cite": _cite({"doc": r.get("doc") or f.parent.parent.name, "p": r.get("p")})})
                if len(out) >= 3:
                    return out
    return out


def placement_of(v: View, addr: str) -> dict | None:
    n = v.nodes.get(addr)
    if not n or not n.get("board"):
        return None
    pl = v.placement(n["board"])
    if not pl:
        return None
    me = (pl.get("parts") or {}).get(n.get("ref"))
    if not me:
        return {"side": None, "x_mm": None, "y_mm": None, "nearby": [], "board": n["board"],
                "note": f"{n.get('ref')} is not in the placement file"}
    near = []
    for ref, p in (pl.get("parts") or {}).items():
        if ref == n.get("ref") or p.get("side") != me.get("side"):
            continue
        near.append((math.dist((me["x_mm"], me["y_mm"]), (p["x_mm"], p["y_mm"])), ref))
    near.sort()
    return {"side": me["side"], "x_mm": me["x_mm"], "y_mm": me["y_mm"], "rot": me.get("rot"), "board": n["board"],
            "nearby": [{"part": f"hw:{n['board']}:{r}", "mm": round(d, 1)} for d, r in near[:NEARBY]],
            "outline": pl.get("bbox"), "source": pl.get("source", {}).get("file")}


def _probe(v: View, addr: str, marks: list[str]) -> dict | None:
    kind = _kind(addr, v)
    if kind not in ("part", "net", "mcu-pin"):
        return None
    if kind == "net":
        net_key = addr[4:]
        board = (v.nets.get(net_key) or {}).get("board")
        focus_xy = None
    elif kind == "mcu-pin":
        net_key = v.nodes[addr].get("net")
        board = (v.nets.get(net_key or "") or {}).get("board")
        focus_xy = _xy(v, addr)
    else:
        n = v.nodes[addr]
        board = n.get("board")
        nets = [k for k in _part_nets(n) if _signal(v, k)] or _part_nets(n)
        wanted = [m[4:] for m in marks if m.startswith("net:") and m[4:] in nets]
        role_net = ((n.get("role") or {}).get("net") or "").replace("net:", "", 1)
        net_key = (wanted or ([role_net] if role_net in nets else []) or nets or [None])[0]
        focus_xy = _xy(v, addr)
    out: dict[str, Any] = {"net": None, "firmware": [], "ground": None, "nearby_sheet": [], "placement": None,
                           "records": [], "measured": []}
    if net_key and net_key in v.nets:
        net = v.nets[net_key]
        pins = []
        for p in net.get("pins") or []:
            ref, _, pin = p.rpartition("-")
            if kind == "part" and f"hw:{board}:{ref}" == addr:
                continue
            pins.append({"part": f"hw:{board}:{ref}", "pin": pin, "role": _pin_role(v, board, ref, pin)})
        kind_word = "ground" if net.get("ground") else "rail" if net.get("rail") else "signal"
        out["net"] = {"id": f"net:{net_key}", "kind": kind_word, "pins": pins[:PINS_MAX], "more": max(0, len(pins) - PINS_MAX)}
        out["firmware"] = _mcu_reach(v, net_key)
        words = [net.get("name") or net_key.split(":", 1)[-1]] + ([v.nodes[addr].get("ref")] if kind == "part" else [])
        out["records"] = _records(v, words)
    if board:
        out["ground"] = _ground_tp(v, focus_xy, board)
    if kind == "part":
        out["nearby_sheet"] = _nearby_sheet(v, addr)
        out["placement"] = placement_of(v, addr)
    return out


def _problems(v: View, addr: str) -> list[dict]:
    out = []
    for pid, p in v.problems.items():
        if addr in (p.get("marks") or []) or f"prob:{pid}" == addr:
            out.append({"id": f"prob:{pid}", "sev": p.get("sev"), "text": (p.get("title") or p.get("summary") or p.get("text") or "")[:160]})
    return out[:PROBLEMS_MAX]


def _flight(ad: Path, atlas: Path, addr: str) -> list[dict]:
    from . import flight as flightmod, flightq
    doc = flightmod.load(atlas)
    if not doc:
        return []
    feat = None
    out = []
    for r in doc.get("refs") or []:
        for e in r["entities"]:
            if e["class"] != "product":
                continue
            if e["id"] == addr or (addr.startswith("feat:") and e["feature"] == addr):
                out.append({"ref": r["ref"], "tip": r["tip"], "entity": e["id"], "change": e["change"],
                            "evidence": e["evidence"], "text": f"{e['name']} {e['change']} {flightq.tag(r, e['evidence'])}"})
    return out[:4] if not feat else out


def _board_entry(v: View, addr: str) -> dict | None:
    kind = _kind(addr, v)
    if kind == "part":
        board, ref = addr.split(":")[1:3]
    elif kind == "net":
        board, ref = addr.split(":")[1:3]
    else:
        return None
    want = re.compile(rf"(^|[^\w]){re.escape(ref)}([^\w]|$)")
    for name in ("nets.md", "parts.md"):
        f = v.ad / "boards" / board / name
        try:
            lines = f.read_text(encoding="utf-8").split("\n")
        except OSError:
            continue
        for i, line in enumerate(lines):
            if want.search(line):
                return {"file": f"boards/{board}/{name}", "line": i + 1}
    return None


def _state(ad: Path, atlas: Path, g: dict) -> tuple[list[str], dict]:
    from . import stale
    try:
        why = stale.reasons(ad, atlas)[0]
    except Exception:
        why = []
    planes = {}
    for p in g.get("planes") or []:
        src = p.get("source")
        if src in ("hardware", "firmware") and src not in planes:
            planes[src] = p.get("state")
    return why, planes


def _title(v: View, addr: str, kind: str, why: list[dict]) -> str:
    if kind == "part":
        n = v.nodes[addr]
        return (n.get("role") or {}).get("text") or " ".join(x for x in (n.get("mpn"), n.get("desc")) if x) or _label(v, addr)
    if kind in ("group", "feature"):
        x = (v.groups if kind == "group" else v.features)[addr]
        purpose = x.get("purpose") or ""
        tag = "" if x.get("prov") in ("engineer-confirmed", "engineer-declared") else " (proposed)"
        return (purpose[:120] + tag) if purpose else f"{kind} {_label(v, addr)}"
    if kind == "net":
        n = v.nets.get(addr[4:]) or {}
        word = "ground" if n.get("ground") else "rail" if n.get("rail") else "signal"
        return f"{word} net, {len(n.get('pins') or [])} pins, {len(n.get('groups') or [])} groups"
    if kind == "mcu-pin":
        n = v.nodes[addr]
        return f"MCU pin {n.get('label')}" + (f" ({n['sub']})" if n.get("sub") else "")
    return (why[0]["text"] if why else "") or _label(v, addr)


def open_fragment(focus: str, marks: list[str], atlas_id: str | None, note: str | None, flight: str | None = None) -> str:
    params = [("focus", focus)]
    if marks:
        params.append(("mark", ",".join(marks)))
    if atlas_id:
        params.append(("atlas", atlas_id))
    if note:
        params.append(("note", note[:NOTE_MAX]))
    if flight:
        params.append(("flight", flight))
    return "#atlas?" + "&".join(f"{k}={urllib.parse.quote(v, safe='')}" for k, v in params)


def build(ad: Path, atlas: Path, address: str, marks: list[str] | None = None, theme: str = "dark",
          with_svg: bool = True, note: str | None = None, wanted_atlas: str | None = None) -> dict:
    v = View(ad, atlas)
    stamp = _json(Path(atlas) / "atlas.json") or {}
    addr, was = v.resolve(address)
    flight_ref = None
    if addr is None:
        from . import flight as flightmod, flightq
        fl = flightmod.load(atlas)
        hit = flightq.is_flight_address(fl, address)
        if hit:
            return _flight_card(v, stamp, address, hit, fl, theme, with_svg, note)
        raise KeyError(address)
    good_marks = []
    for m in marks or []:
        r, _w = v.resolve(m)
        if r and r != addr:
            good_marks.append(r)
    why_state, planes = _state(ad, atlas, v.g)
    kind = _kind(addr, v)
    why = _why(v, addr)
    title = _title(v, addr, kind, why)
    if kind == "problem":
        p = v.problems[addr[5:]]
        title = (p.get("title") or p.get("summary") or p.get("text") or addr)[:120]
    mark = ""
    nrow = (v.g.get("near") or {}).get(addr) or {}
    if nrow:
        mark = nrow.get("mark") or ""
    card = {
        "schema": SCHEMA, "address": addr, "was": was, "marks": good_marks,
        "atlas": {"id": Path(atlas).name, "commit": (stamp.get("commit") or "")[:12], "current": True,
                  "asked": wanted_atlas, "stale": why_state, "planes": planes},
        "label": _label(v, addr), "kind": kind, "mark": mark, "title": title,
        "why": why, "probe": _probe(v, addr, good_marks), "flight": _flight(ad, atlas, addr), "problems": _problems(v, addr),
        "open": open_fragment(addr, good_marks, Path(atlas).name, note, flight_ref),
        "board_entry": _board_entry(v, addr), "svg": None, "svg_view": None,
    }
    if wanted_atlas and wanted_atlas != Path(atlas).name:
        card["atlas"]["current"] = False
    if with_svg:
        from . import crop
        card["svg"], card["svg_view"] = crop.crop(v, card, theme)
    return card


def _flight_card(v: View, stamp: dict, address: str, ref_id: str, fl: dict, theme: str, with_svg: bool, note: str | None) -> dict:
    from . import flightq
    r = flightq.find_ref(fl, ref_id)
    e = next((x for x in r["entities"] if x["id"] == address), None)
    lines = flightq.ref_answer(fl, r) if address == ref_id else [f"{e['name']} {e['change']} {flightq.tag(r, e['evidence'])}"]
    card = {"schema": SCHEMA, "address": address, "was": None, "marks": [],
            "atlas": {"id": v.atlas.name, "commit": (stamp.get("commit") or "")[:12], "current": True, "asked": None,
                      "stale": [], "planes": {}},
            "label": r["ref"] if address == ref_id else e["name"], "kind": "flight", "mark": "",
            "title": f"in flight on {r['ref']}, not in the built commit",
            "why": [], "probe": None,
            "flight": [{"ref": r["ref"], "tip": r["tip"], "entity": address, "change": (e or {}).get("change", "in-flight"),
                        "evidence": (e or r)["evidence"], "text": t} for t in lines[:6]],
            "problems": [], "open": open_fragment((e or {}).get("feature") or address, [], v.atlas.name, note, ref_id.split(":", 1)[1]),
            "board_entry": None, "svg": None, "svg_view": None}
    return card


def render(c: dict) -> str:
    L = []
    st = c["atlas"]
    state = "fresh" if not st["stale"] else "stale: " + "; ".join(st["stale"])[:120]
    L.append(f"{c['label']} · {c['title']}   {st['id']} · {state}" + (f" · was {c['was']}" if c.get("was") else ""))
    if not st["current"] and st.get("asked"):
        L.append(f"written for {st['asked']}; showing {st['id']}")
    for w in c["why"]:
        L.append(f"  {w['text']}  [{_tag(w['prov'])}" + (f" · {w['cite']}" if w.get("cite") else "") + "]")
    p = c.get("probe")
    if p:
        if p["net"]:
            pins = ", ".join(f"{x['part'].split(':')[-1]} {x['role']}" for x in p["net"]["pins"])
            more = f", +{p['net']['more']}" if p["net"]["more"] else ""
            L.append(f"Net {p['net']['id'].split(':')[-1]} ({p['net']['kind']}): {pins}{more}")
        for f in p["firmware"]:
            L.append(f"Firmware: {f['use'] or '?'} on {f['pin'].split(':')[-1]}" + (f", {f['periph'].split(':')[-1]}" if f.get("periph") else "")
                     + (f", node {f['node'].split(':')[-1]}" if f.get("node") else "") + ("" if f["from"] == "current" else f" ({f['from']})"))
        if p["ground"]:
            L.append(f"Reference: nearest ground test point {p['ground']['part'].split(':')[-1]} ({p['ground']['net'].split(':')[-1]})")
        elif p["net"]:
            L.append("Reference: no test point on a ground net on this board")
        if p["nearby_sheet"]:
            L.append("Nearby on the sheet: " + ", ".join(x.split(":")[-1] for x in p["nearby_sheet"]))
        pl = p.get("placement")
        if pl and pl.get("side"):
            near = ", ".join(f"{x['part'].split(':')[-1]} ({x['mm']} mm)" for x in pl["nearby"])
            L.append(f"Side: {pl['side']}" + (f"; nearby on the board, same side: {near}" if near else ""))
        elif pl and pl.get("note"):
            L.append(f"Side: not known: {pl['note']}")
        elif c["kind"] == "part":
            L.append(f"Side: {SIDE_UNKNOWN}")
        for r in p["records"]:
            L.append(f"{r['kind']}: {r['text']}" + (f" [{r['cite']}]" if r.get("cite") else ""))
    for f in c["flight"]:
        L.append(f"In flight: {f['text']}")
    for pr in c["problems"]:
        L.append(f"Problem {pr['id']}: {pr['text']}")
    L.append(f"open: {c['open']}" + (f" · board entry {c['board_entry']['file']}:{c['board_entry']['line']}" if c.get("board_entry") else ""))
    return "\n".join(L) + "\n"


def cmd_card(args) -> int:
    from .build import resolve_atlas_dir
    from .query import current_atlas
    ad = resolve_atlas_dir(args)
    atlas = current_atlas(ad, args.atlas)
    if atlas is None or not (atlas / "graph.json").is_file():
        print("card: no built atlas with a graph.json here", file=sys.stderr)
        return 2
    marks = [m for ms in (args.mark or []) for m in ms.split(",") if m]
    try:
        c = build(ad, atlas, args.address, marks, args.theme, with_svg=args.json or args.svg_only, note=args.note,
                  wanted_atlas=args.for_atlas)
    except KeyError:
        if args.json:
            print(json.dumps({"schema": SCHEMA, "address": args.address, "error": "not in this atlas"}))
        else:
            print(f"card: {args.address} is not in this atlas", file=sys.stderr)
        return 3
    if args.svg_only:
        print(c["svg"] or "")
    elif args.json:
        print(json.dumps(c, ensure_ascii=False, separators=(",", ":")))
    else:
        print(render(c), end="")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("card", help="one entity as a glance: why it is here, how to probe it, an SVG crop with --json")
    p.add_argument("address", help="an atlas address (hw:main:TP1, net:main:PH_BUF, grp:..., feat:..., prob:M1) or a refdes")
    p.add_argument("--mark", action="append", help="addresses to mark beside the focus (repeat or comma-separate)")
    p.add_argument("--json", action="store_true", help="the card as JSON with the SVG crop (schemas/card.schema.json)")
    p.add_argument("--svg-only", action="store_true", dest="svg_only", help="print the SVG crop only")
    p.add_argument("--theme", choices=["dark", "light"], default="dark")
    p.add_argument("--note", help="a note to carry into the open link (cut at 200 characters)")
    p.add_argument("--for-atlas", dest="for_atlas", help="the atlas id the link named; the card says when it shows another")
    p.add_argument("--atlas", help="atlas id (default: current)")
    p.set_defaults(func=cmd_card)
