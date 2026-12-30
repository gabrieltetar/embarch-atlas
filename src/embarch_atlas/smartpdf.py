"""`schematic <pdf> --board <label>`: the netlist an Altium Smart PDF already embeds.

Rung 2 of the schematic ingest ladder (DESIGN.md). An Altium "Smart PDF"
exported with *net information* and *component parameters* on carries, read here:

- **the outline** (bookmarks): per sheet, `Components > REF > REF-PIN` and
  `Nets > NET > Pins / Ports / NetLabels > item`. This is the netlist, exactly:
  every pin, every net, auto-named nets (`NetR5_1`) and power nets included.
- **invisible anchor words** (text render mode 3): `PI<ref>0<pin>` on each pin,
  `CO<ref>` on each designator, `NL<net>` on each net label, `PO<net>` on each
  port, with every non-alphanumeric written as `0`. A pin anchor spans its pin
  line, so it gives the pin's position and direction. The decoding
  `PI` + enc(ref) + `0` + enc(pin) is ambiguous in principle (`U1-01` and
  `U10-1` both give `PIU1001`), so tokens are resolved against the outline's own
  pin list, never parsed on their own.
- **component parameters**: one Link annotation per placed part whose JavaScript
  action calls `ShowCompProps_<GUID>()`; the document-level JavaScript defines
  that function as an `app.popUpMenu("Key: value", ...)` listing every parameter
  (MPN, value, description, footprint, datasheet links). A popup is mapped to a
  part by which part's pin anchors its rectangle holds.

Derived here, with the rule stated where it is applied:

- multi-part symbols (`U4A`, `U4B`) fold into one physical part (`U4`), because
  their pin bookmarks and every net already use the physical designator;
- pin names are the visible word just past the body end of a pin's anchor, on
  the pin's axis, for parts with 3 or more pins (the outline has no pin names);
- a part is not fitted (`dni`) when a parameter says so (`DNI`, `DNP`, ...) or the
  print draws it crossed out; the evidence is kept;
- a 1-pin part (test point, spring-contact pad) never takes a popup whose rectangle holds
  another part's pins: that was the one assignment error class the spikes found.

Rung 3 (`geom.py`, geometry traced from the drawing) runs after this one as its
independent cross-check: every net and pin gets `crosscheck`, disagreements go
to `issues`, and `method` gains `+geometry` when a net agrees and none
disagrees. It also reads the drawing's no-connect markers: a pin left open by one
gets `no_connect: true`.

A PDF without net bookmarks is refused: the geometric rung does not yet run on
its own (it names pins from the anchors and the outline's pin list), the vision
rung is not built yet, and a re-export with net information on turns the
problem into a parse.
"""
from __future__ import annotations

import functools
import math
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from . import bomvals, common, pinnames, project, sheetnotes

METHOD = "smartpdf-outline"
SECTIONS = ("Components", "Nets", "Ports")
NET_KINDS = {"Pins": "pins", "Ports": "ports", "NetLabels": "labels"}
MPN_KEYS = ("Manufacturer Part Number 1", "Manufacturer Part Number", "Manufacturer_Part_Number", "MPN",
            "Mfr Part Number", "Manufacturer Part #", "Part Number")
MFR_KEYS = ("Manufacturer 1", "Manufacturer", "Mfr")
VALUE_KEYS = ("Value", "Resistance", "Capacitance", "Inductance")
EMPTY_VALUES = {"", "n/a", "na", "-", "none", "~", "*"}
DNI_VALUES = {"dni", "dnp", "dnf", "nf", "np", "nopop", "no pop", "not fitted", "not placed", "do not populate",
              "do not install", "no stuff"}
RED_MIN_WIDTH = 1.0      # pt; Altium's not-fitted cross is ~2 pt, a no-ERC mark ~0.25 pt
PIN_NAME_GAP = 6.0       # pt past the anchor's body end where a pin name may start
PIN_NAME_AXIS = 3.2      # pt off the pin axis a pin-name word may sit
RECT_SLACK = 3.0         # pt of slack when testing a point against a popup rectangle
TEXT_LAYER = "text-layer"  # name_source of a pad name paired from rotated or off-axis words (recover_pad_names)
PAD_NUMBER_REACH = 20.0  # pt (|dx|+|dy|) from a pad's anchor where its printed number is looked for
MIN_NAMED_PINS = 3       # parts with fewer pins get no pin names (their text is values, not names)
DESIGNATOR_REACH = 40.0
TRANSLATOR_CODE = ("bomvals.py", "geom.py", "pinnames.py", "sheetnotes.py", "smartpdf.py")  # with PyMuPDF, what decides a netlist
NO_GEOMETRY = "without-geometry"      # the translator of a netlist nothing checked against the drawing
PRINTED_DNI_WORDS = {"dnf", "dnp", "dni"}
BIG_NET = 40             # nets.md lists only 3+-pin parts' pins for nets at least this big


@functools.cache
def translator() -> str:
    """The code that decides what a netlist says, as a digest: a netlist that names another one is translated again."""
    import pymupdf
    here = Path(__file__).parent
    rows = [f"{name} {common.sha256_file(here / name)}" for name in TRANSLATOR_CODE]
    return common.sha256_text("\n".join([*rows, f"pymupdf {pymupdf.__version__}"]))[:16]


class NoNetInfo(RuntimeError):
    """The PDF has no net bookmarks, so this rung cannot read it."""


NO_NET_INFO_MSG = (
    "{pdf}: no net bookmarks in the PDF outline, so the embedded-netlist rung cannot read it. "
    "The geometric rung runs only as a cross-check of an embedded netlist, and the vision rung is not built yet. "
    "Ask the EE to re-export the schematic PDF with \"net information\" and \"component parameters\" "
    "turned on (Altium Smart PDF wizard; OrCAD: \"Create Net and Part Bookmarks\")."
)


# ---------------------------------------------------------------- naming helpers

def enc(s: str) -> str:
    """Altium's anchor encoding: every non-alphanumeric becomes `0`."""
    return re.sub(r"[^A-Za-z0-9]", "0", s)


def pin_token(ref: str, pin: str) -> str:
    return "PI" + enc(ref) + "0" + enc(pin)


def natural_key(s: str) -> tuple:
    """Designators and pin numbers in human order: C2 < C10 < R1; 2 < 10 < A1."""
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", s) if t != "")


def ref_prefix(ref: str) -> str:
    m = re.match(r"[A-Za-z_]+", ref)
    return m.group(0).upper() if m else ""


def split_pin_id(pid: str, refs: Iterable[str] | None = None) -> tuple[str, str]:
    """`U1-12` -> (`U1`, `12`); with `refs`, prefer the split whose left side is a known designator."""
    if refs is not None:
        idx = [i for i, c in enumerate(pid) if c == "-"]
        for i in reversed(idx):
            if pid[:i] in refs:
                return pid[:i], pid[i + 1:]
    if "-" in pid:
        a, b = pid.rsplit("-", 1)
        return a, b
    return pid, ""


def physical_ref(comp_title: str, pin_title: str) -> tuple[str, str]:
    """The physical designator and pin a pin bookmark names under a (possibly multi-part) component.

    `U4A` / `U4-3` -> (`U4`, `3`): the longest prefix of the component title
    that the pin bookmark starts with, followed by `-`.
    """
    for k in range(len(comp_title), 0, -1):
        if pin_title.startswith(comp_title[:k] + "-"):
            return comp_title[:k], pin_title[k + 1:]
    return split_pin_id(pin_title)


def sheet_name(title: str) -> str:
    m = re.match(r"^(.*?)\.SchDoc\((.*)\)$", title, re.I)
    if m:
        return m.group(2) or m.group(1)
    return re.sub(r"\.SchDoc$", "", title, flags=re.I)


def is_auto_net(name: str, pins: list[str]) -> bool:
    """Altium names an unlabelled net after one of its pins: `Net` + ref + `_` + pin."""
    if not name.startswith("Net"):
        return False
    rest = name[3:]
    if pins:
        return any(rest == f"{r}_{p}" for r, p in (split_pin_id(x) for x in pins))
    return bool(re.fullmatch(r"[A-Za-z0-9_]+_[A-Za-z0-9]+", rest))


# ---------------------------------------------------------------- outline

def outline_tree(toc: list) -> list[dict[str, Any]]:
    """PyMuPDF `get_toc(simple=True)` rows -> nested nodes {title, page, children}."""
    root: list[dict[str, Any]] = []
    stack: list[tuple[int, list]] = [(0, root)]
    for lvl, title, page, *_ in toc:
        node = {"title": title, "page": page if page and page > 0 else None, "children": []}
        while stack and stack[-1][0] >= lvl:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((lvl, node["children"]))
    return root


def outline_pin_titles(nodes: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for node in nodes:
        if node["title"] == "Components":
            out |= {p["title"] for comp in node["children"] for p in comp["children"]}
        out |= outline_pin_titles(node["children"])
    return out


def flat_pins(net_node: dict[str, Any], pin_titles: set[str]) -> list[str]:
    """Pins listed right under a net, with no `Pins` group: a layout page's view of the net, never read into the netlist."""
    return [c["title"] for c in net_node["children"] if not c["children"] and c["title"] in pin_titles]


def bus_members(net_node: dict[str, Any], pin_titles: set[str] = frozenset()) -> list[dict[str, Any]]:
    flat = set(flat_pins(net_node, pin_titles))
    return [c for c in net_node["children"] if c["title"] not in NET_KINDS and c["title"] not in flat]


def read_net(N: dict[str, Any], net_node: dict[str, Any]) -> None:
    for kind in net_node["children"]:
        key = NET_KINDS.get(kind["title"])
        if key == "pins":
            N["pins"] += [c["title"] for c in kind["children"]]
        elif key:
            N[key] += len(kind["children"])
            if key == "ports":
                N["port_names"] += [c["title"] for c in kind["children"]]


def read_outline(toc: list) -> dict[str, dict[str, Any]]:
    """Sheets -> {page, parent, components {sheet_ref: [(phys_ref, pin)]}, nets {net: {pins, labels, ports, port_names}}, ports}.

    A sheet is any outline node with a `Components`, `Nets` or `Ports` child;
    its parent is the nearest ancestor sheet.
    """
    sheets: dict[str, dict[str, Any]] = {}
    tree = outline_tree(toc)
    pin_titles = outline_pin_titles(tree)

    def visit(nodes, parent_sheet):
        for node in nodes:
            secs = {c["title"]: c for c in node["children"] if c["title"] in SECTIONS}
            this = parent_sheet
            if secs:
                name = sheet_name(node["title"])
                base, n = name, 2
                while name in sheets:
                    name, n = f"{base}#{n}", n + 1
                S = {"page": node["page"], "parent": parent_sheet, "components": {}, "nets": {}, "ports": [], "buses": {},
                     "unread_pins": {}}
                sheets[name] = S
                for comp in (secs.get("Components") or {"children": []})["children"]:
                    S["components"][comp["title"]] = [physical_ref(comp["title"], p["title"]) for p in comp["children"]]
                for net in (secs.get("Nets") or {"children": []})["children"]:
                    for entry in (net, *(c for c in net["children"] if c["title"] not in NET_KINDS)):
                        flat = flat_pins(entry, pin_titles)
                        if flat:
                            S["unread_pins"].setdefault(entry["title"], []).extend(flat)
                    members = bus_members(net, pin_titles)
                    if not members:
                        read_net(S["nets"].setdefault(net["title"], {"pins": [], "labels": 0, "ports": 0, "port_names": []}), net)
                        continue
                    S["buses"][net["title"]] = [m["title"] for m in members]
                    for m in members:
                        N = S["nets"].setdefault(m["title"], {"pins": [], "labels": 0, "ports": 0, "port_names": []})
                        N["bus"] = net["title"]
                        read_net(N, m)
                S["ports"] = sorted(p["title"] for p in (secs.get("Ports") or {"children": []})["children"])
                this = name
            visit([c for c in node["children"] if c["title"] not in SECTIONS or not secs], this)

    visit(tree, None)
    return sheets


# ---------------------------------------------------------------- multi-channel sheets

REPEAT_SHEET = re.compile(r"^Repeat\(([^,()\s]+),(\d+),(\d+)\)$")
REPEAT_ENTRY = re.compile(r"^Repeat\(([^,()\s]+)\)$")
BUS_NAME = re.compile(r"^(.+)\[(\d+)\.\.(\d+)\]$")
CHANNEL_SEPS = (".", "_")


def page_repeats(words: Iterable[str]) -> tuple[dict[str, tuple[int, int]], set[str]]:
    symbols: dict[str, tuple[int, int]] = {}
    entries: set[str] = set()
    for t in words:
        m = REPEAT_SHEET.match(t)
        if m:
            symbols[m[1]] = (int(m[2]), int(m[3]))
            continue
        m = REPEAT_ENTRY.match(t)
        if m:
            entries.add(m[1])
    return symbols, entries


def sheet_repeats(doc, sheets: dict[str, dict[str, Any]]) -> dict[str, tuple[dict[str, tuple[int, int]], set[str]]]:
    parents = {S["parent"] for S in sheets.values() if S["parent"] in sheets}
    out = {}
    for name in parents:
        pg = sheets[name]["page"]
        if pg and pg <= doc.page_count:
            symbols, entries = page_repeats(w[4] for w in doc[pg - 1].get_text("words"))
            if symbols:
                out[name] = (symbols, entries)
    return out


def channel_tag(names: list[str], index: int, room: str) -> str | None:
    if not names:
        return None
    for sep in CHANNEL_SEPS:
        for tag in (f"{sep}{index}", f"{sep}{room}"):
            if all(n.endswith(tag) and len(n) > len(tag) for n in names):
                return tag
    return None


def read_channels(sheets: dict[str, dict[str, Any]], repeats: dict[str, tuple[dict[str, tuple[int, int]], set[str]]],
                  issues: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for parent in sorted(repeats, key=natural_key):
        symbols, entries = repeats[parent]
        for sym, (first, last) in sorted(symbols.items()):
            idx = list(range(min(first, last), max(first, last) + 1))
            for pos, i in enumerate(idx):
                room = f"{sym}{i}"
                S = sheets.get(room)
                if S is None or S["parent"] != parent:
                    issues.append(f"channel {room} of Repeat({sym},{first},{last}) on sheet {parent} is not in the outline")
                    continue
                tag = channel_tag(S["ports"], i, room)
                if S["ports"] and tag is None:
                    issues.append(f"channel {room}: its ports share no channel suffix, so none joins the parent sheet")
                    continue
                out[room] = {"of": sym, "index": i, "position": pos, "count": len(idx), "tag": tag, "parent": parent,
                             "entries": entries}
    return out


def channel_links(sheets: dict[str, dict[str, Any]], channels: dict[str, dict[str, Any]],
                  issues: list[str]) -> list[tuple[str, str]]:
    links: list[tuple[str, str]] = []
    for room in sorted(channels, key=natural_key):
        C = channels[room]
        S, P = sheets[room], sheets[C["parent"]]
        port_net = {p: net for net, N in S["nets"].items() for p in N.get("port_names", [])}
        for port in S["ports"]:
            entry = port[:-len(C["tag"])]
            net = port_net.get(port)
            if net is None:
                continue
            if entry in C["entries"]:
                buses = [b for b in P["buses"] if (m := BUS_NAME.match(b)) and m[1] == entry]
                spans = {b: BUS_NAME.match(b) for b in buses}
                fit = [b for b, m in spans.items() if abs(int(m[3]) - int(m[2])) + 1 == C["count"]]
                if len(fit) != 1:
                    issues.append(f"channel {room}: repeated entry {entry} meets no bus {entry}[..] of {C['count']} "
                                  f"members on sheet {C['parent']}, so net {net} joins nothing there")
                    continue
                m = spans[fit[0]]
                member = f"{entry}{min(int(m[2]), int(m[3])) + C['position']}"
                if member not in P["buses"][fit[0]]:
                    issues.append(f"channel {room}: bus {fit[0]} on sheet {C['parent']} has no member {member}")
                    continue
                links.append((net, member))
            elif entry in P["nets"]:
                links.append((net, entry))
            else:
                issues.append(f"channel {room}: entry {entry} is no net on sheet {C['parent']}, so net {net} joins nothing there")
    return links


def sheet_entry(S: dict[str, Any], channel: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"page": S["page"], "parent": S["parent"]}
    if channel:
        out["channel"] = {"of": channel["of"], "index": channel["index"], "tag": channel["tag"]}
    return out


def join_board_nets(sheets: dict[str, dict[str, Any]], issues: list[str], links: Iterable[tuple[str, str]] = ()
                    ) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    """Board nets from the sheets' nets: same name is one net (Altium joins those through ports, sheet
    entries and power ports), and so are nets that carry a port of the same name on different sheets,
    whatever each sheet calls the net. The joined net takes the first name that is not auto-named, in
    natural order, else the first name; the others go to `aliases`. A port with no partner on another
    sheet (no port or sheet-level port of that name, and no net of that name) goes to `issues`.
    """
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    port_nets: dict[str, set[str]] = defaultdict(set)  # port name -> net names carrying it
    port_sheets: dict[str, set[str]] = defaultdict(set)
    net_sheets: dict[str, set[str]] = defaultdict(set)
    for sname in sorted(sheets, key=natural_key):
        S = sheets[sname]
        for p in S["ports"]:
            port_sheets[p].add(sname)
        for net, N in S["nets"].items():
            find(net)
            net_sheets[net].add(sname)
            for p in N.get("port_names", []):
                port_nets[p].add(net)
                port_sheets[p].add(sname)
    for nets_of in port_nets.values():
        first, *rest = sorted(nets_of)
        for n in rest:
            parent[find(n)] = find(first)
    linked: set[str] = set()
    for a, b in links:
        if a in net_sheets and b in net_sheets:
            parent[find(a)] = find(b)
            linked.add(a)
    for p, nets_of in sorted(port_nets.items()):
        if nets_of <= linked:
            continue
        if len(port_sheets[p]) < 2 and not (net_sheets.get(p, set()) - port_sheets[p]):
            sh = ", ".join(sorted(port_sheets[p], key=natural_key))
            issues.append(f"port {p} on sheet {sh} (net {', '.join(sorted(nets_of))}) has no partner on another sheet")

    members: dict[str, list[str]] = defaultdict(list)
    for net in net_sheets:
        members[find(net)].append(net)
    name_of: dict[str, str] = {}
    aliases: dict[str, list[str]] = {}
    for names in members.values():
        names.sort(key=natural_key)
        pins = {pid for n in names for sn in net_sheets[n] for pid in sheets[sn]["nets"][n]["pins"]}
        pick = next((n for n in names if not is_auto_net(n, sorted(pins))), names[0])
        for n in names:
            name_of[n] = pick
        if len(names) > 1:
            aliases[pick] = [n for n in names if n != pick]
    nets: dict[str, dict[str, Any]] = {}
    label_only: dict[str, list[str]] = defaultdict(list)
    for sname in sorted(sheets, key=natural_key):
        for net, N in sheets[sname]["nets"].items():
            b = name_of[net]
            B = nets.setdefault(b, {"pins": set(), "sheets": set(), "labels": 0, "ports": 0,
                                    "aliases": aliases.get(b, [])})
            B["pins"] |= set(N["pins"])
            B["sheets"].add(sname)
            B["labels"] += N["labels"]
            B["ports"] += N["ports"]
            if N["labels"] and not N["ports"] and not N.get("bus"):
                label_only[b].append(sname)
    return nets, label_only


# ---------------------------------------------------------------- page layer

def _glyph(c: str, at: tuple[float, float]) -> tuple[str, float, float]:
    return c, round(at[0], 2), round(at[1], 2)


def _restored(chars: list[dict], where: dict[tuple, tuple[int, int]], drawn: list[list[tuple]], read: set[tuple]) -> list[tuple]:
    """The (char, box) of each glyph `rawdict` dropped from an anchor word, with the word's own glyphs, in drawing order.

    MuPDF takes a glyph drawn closer to an equal one before it than about a tenth of the font size for fake bold, and
    drops it. In an anchor squashed to a few hundredths of its height every glyph is that close, so `11` reads `1`.
    `texttrace` keeps each glyph drawn (`drawn`, one list a span), so the word is its run there, and any dropped glyph
    right after it. Every glyph of the run must move on by at least half its width: a second print of a glyph, real fake
    bold, lies almost on the first. If the run is not that plain, the word stays as it was read.
    """
    plain = [(ch["c"], tuple(ch["bbox"])) for ch in chars]
    spots = [where.get(_glyph(ch["c"], ch["origin"])) for ch in chars]
    if None in spots or len({si for si, _ in spots}) != 1:
        return plain
    span, idx = drawn[spots[0][0]], [i for _, i in spots]

    def moves_on(i: int) -> bool:
        (_, was, _, _), (_, at, box, d) = span[i - 1], span[i]
        width = abs(d[0]) * (box[2] - box[0]) + abs(d[1]) * (box[3] - box[1])
        return (at[0] - was[0]) * d[0] + (at[1] - was[1]) * d[1] >= width / 2 > 0

    end = idx[-1]
    while end + 1 < len(span) and span[end + 1][0] == span[end][0] and moves_on(end + 1) \
            and _glyph(*span[end + 1][:2]) not in read:
        end += 1
    run = list(range(idx[0], end + 1))
    if len(run) <= len(idx) or [i for i in run if i in idx] != idx or not all(moves_on(i) for i in run[1:]):
        return plain
    own = dict(zip(idx, plain))
    return [own.get(i) or (span[i][0], tuple(span[i][2])) for i in run]


def page_text_layer(page) -> tuple[dict[str, list[tuple]], list[tuple]]:
    """(invisible anchor words -> boxes, visible words as (x0, y0, x1, y1, text, rgb, dir)).

    Boxes come from `rawdict`, whose character boxes follow the full glyph
    matrix: a squashed anchor on a vertical pin gets a tall thin box that spans
    the pin line (`texttrace` boxes do not). Invisibility (render mode 3) comes
    from `texttrace`, matched to `rawdict` characters by glyph origin, and so do
    the glyphs `rawdict` drops from a squashed anchor (`_restored`). `dir` is
    the line's writing direction, (1, 0) for normal text, (0, -1) rotated 90° CCW.
    """
    hidden = set()
    drawn: list[list[tuple]] = []                 # an invisible span's glyphs: (char, origin, box, direction)
    where: dict[tuple, tuple[int, int]] = {}      # glyph -> its span and place there
    for sp in page.get_texttrace():
        if sp.get("type") == 3:
            drawn.append([(chr(ch[0]), ch[2], ch[3], sp["dir"]) for ch in sp["chars"]])
            for i, (c, at, _, _) in enumerate(drawn[-1]):
                hidden.add((c, round(at[0], 1), round(at[1], 1)))
                where.setdefault(_glyph(c, at), (len(drawn) - 1, i))
    anchors: dict[str, list[tuple]] = defaultdict(list)
    words = []
    lines = [line for blk in page.get_text("rawdict")["blocks"] for line in blk.get("lines", [])]
    read = {_glyph(ch["c"], ch["origin"]) for line in lines for sp in line["spans"] for ch in sp["chars"]}
    for line in lines:
        wdir = (round(line["dir"][0], 2) + 0.0, round(line["dir"][1], 2) + 0.0)
        for sp in line["spans"]:
            col = sp.get("color", 0)
            rgb = (round(((col >> 16) & 255) / 255, 3), round(((col >> 8) & 255) / 255, 3), round((col & 255) / 255, 3))
            word: list[dict] = []
            for ch in list(sp["chars"]) + [{"c": " "}]:
                if not ch["c"].isspace():
                    word.append(ch)
                    continue
                if not word:
                    continue
                inv = sum((c["c"], round(c["origin"][0], 1), round(c["origin"][1], 1)) in hidden for c in word)
                invisible = inv * 2 > len(word)
                got = _restored(word, where, drawn, read) if invisible else [(c["c"], c["bbox"]) for c in word]
                text = "".join(c for c, _ in got)
                b = tuple(round(f(r[k] for _, r in got), 2) for k, f in enumerate((min, min, max, max)))
                if not invisible:
                    words.append((*b, text, rgb, wdir))
                elif b not in anchors[text]:
                    anchors[text].append(b)
                word = []
    return anchors, words


def js_unescape(s: str) -> str:
    out, i = [], 0
    simple = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
    while i < len(s):
        c = s[i]
        if c != "\\" or i + 1 >= len(s):
            out.append(c)
            i += 1
            continue
        n = s[i + 1]
        if n == "u" and re.fullmatch(r"[0-9A-Fa-f]{4}", s[i + 2:i + 6]):
            out.append(chr(int(s[i + 2:i + 6], 16)))
            i += 6
        elif n == "x" and re.fullmatch(r"[0-9A-Fa-f]{2}", s[i + 2:i + 4]):
            out.append(chr(int(s[i + 2:i + 4], 16)))
            i += 4
        else:
            out.append(simple.get(n, n))
            i += 2
    return "".join(out)


def js_string_args(js: str, call: str = "popUpMenu") -> list[str]:
    """The string literals passed to `call(...)`, in order (nested arrays flattened)."""
    at = js.find(call + "(")
    if at < 0:
        return []
    i, depth, out = at + len(call) + 1, 1, []
    while i < len(js) and depth:
        c = js[i]
        if c in "\"'":
            j, buf = i + 1, []
            while j < len(js) and js[j] != c:
                if js[j] == "\\" and j + 1 < len(js):
                    buf.append(js[j:j + 2])
                    j += 2
                    continue
                buf.append(js[j])
                j += 1
            out.append(js_unescape("".join(buf)))
            i = j + 1
            continue
        depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(c, 0)
        i += 1
    return out


def parse_props(js_body: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for s in js_string_args(js_body):
        if ": " in s:
            k, v = s.split(": ", 1)
        elif s.endswith(":"):
            k, v = s[:-1], ""
        else:
            continue
        props.setdefault(k.strip(), v.strip())
    return props


def _xref_of(val: tuple[str, str]) -> int | None:
    return int(val[1].split()[0]) if val[0] == "xref" else None


def _js_text(doc, xref: int, key: str = "JS") -> str:
    t, v = doc.xref_get_key(xref, key)
    if t == "xref":
        try:
            return doc.xref_stream(int(v.split()[0])).decode("latin-1")
        except Exception:  # noqa: BLE001 - not a stream: no JS
            return ""
    return v if t == "string" else ""


def document_js(doc) -> dict[str, str]:
    """Document-level JavaScript (the catalog's Names > JavaScript name tree): name -> source."""
    out: dict[str, str] = {}
    names = _xref_of(doc.xref_get_key(doc.pdf_catalog(), "Names"))
    if names is None:
        return out
    tree = _xref_of(doc.xref_get_key(names, "JavaScript"))
    seen: set[int] = set()
    todo = [tree] if tree is not None else []
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        t, v = doc.xref_get_key(x, "Names")
        if t == "array":
            for nm, ref in re.findall(r"\(((?:[^()\\]|\\.)*)\)\s*(\d+) 0 R", v):
                out[nm] = _js_text(doc, int(ref))
        t, v = doc.xref_get_key(x, "Kids")
        if t == "array":
            todo += [int(r) for r in re.findall(r"(\d+) 0 R", v)]
    return out


def page_popups(doc, page, funcs: dict[str, str]) -> list[tuple[tuple, dict[str, str]]]:
    """Link annotations calling ShowCompProps_<GUID>() -> [(rect in page coords, parameters)]."""
    import pymupdf

    res = []
    t, v = doc.xref_get_key(page.xref, "Annots")
    if t != "array":
        return res
    mat = page.transformation_matrix
    for x in map(int, re.findall(r"(\d+) 0 R", v)):
        js = _js_text(doc, x, "A/JS")
        m = re.search(r"(ShowCompProps_\w+)\s*\(", js)
        if not m or m.group(1) not in funcs:
            continue
        rt, rv = doc.xref_get_key(x, "Rect")
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", rv)] if rt == "array" else []
        if len(nums) != 4:
            continue
        r = pymupdf.Rect(nums) * mat
        r.normalize()
        res.append(((round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)), parse_props(funcs[m.group(1)])))
    return res


def red_diagonals(page) -> list[tuple[float, float, float, float]]:
    """Red stroked diagonal segments at least RED_MIN_WIDTH wide: the strokes of a not-fitted cross."""
    segs = []
    for g in page.get_drawings():
        col = g.get("color")
        if not col or g.get("type") not in ("s", "fs") or (g.get("width") or 0) < RED_MIN_WIDTH:
            continue
        if not (col[0] >= 0.8 and col[1] <= 0.25 and col[2] <= 0.25):
            continue
        for it in g["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.x - b.x) > 0.5 and abs(a.y - b.y) > 0.5:
                    segs.append((a.x, a.y, b.x, b.y))
    return segs


# ---------------------------------------------------------------- geometry rules

def centre(b: tuple) -> tuple[float, float]:
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def in_rect(pt: tuple[float, float], r: tuple, slack: float = RECT_SLACK) -> bool:
    return r[0] - slack <= pt[0] <= r[2] + slack and r[1] - slack <= pt[1] <= r[3] + slack


def resolve_pin_boxes(parts: dict[str, list[tuple[str, str]]], anchors: dict[str, list[tuple]]) -> tuple[dict, list[str]]:
    """(sheet_ref, pin) -> anchor box, resolving tokens that several outline pins encode to.

    A token shared by k pins with k boxes gives each box to the pin whose part's
    other (unambiguous) pins lie nearest; anything left over has no box.
    """
    want: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for sref, pins in parts.items():
        for phys, pin in pins:
            want[pin_token(phys, pin)].append((sref, pin))
    boxes: dict[tuple[str, str], tuple] = {}
    issues = []
    ambiguous = []
    for tok, owners in want.items():
        found = anchors.get(tok) or []
        if len(owners) == 1 and found:
            boxes[owners[0]] = found[0]
        elif len(owners) > 1:
            ambiguous.append((tok, owners, found))
    for tok, owners, found in ambiguous:
        pts = {}
        for o in owners:
            mine = [centre(b) for (s, p), b in boxes.items() if s == o[0]]
            if mine:
                pts[o] = (sum(x for x, _ in mine) / len(mine), sum(y for _, y in mine) / len(mine))
        pairs = sorted(((abs(centre(b)[0] - pts[o][0]) + abs(centre(b)[1] - pts[o][1]), i, o)
                        for o in owners if o in pts for i, b in enumerate(found)), key=lambda t: (t[0], t[1], t[2]))
        used_b, used_o = set(), set()
        for _, i, o in pairs:
            if i not in used_b and o not in used_o:
                boxes[o] = found[i]
                used_b.add(i)
                used_o.add(o)
        left = [f"{s}:{p}" for s, p in owners if (s, p) not in boxes]
        if left:
            issues.append(f"anchor {tok} is shared by pins {', '.join(f'{s}-{p}' for s, p in owners)}; "
                          f"no position for {', '.join(left)}")
    return boxes, issues


def plausible(npins: int, inside: Counter, ref: str) -> bool:
    """The pin-count rule: a 1-pin part (test point, spring-contact pad) cannot own a popup whose rectangle
    holds 2+ pins of another part; that rectangle is the other part's body.

    The popup's own "Number of Pins" is no evidence either way: the outline lists
    only a part's connected pins, so a 2-pin resistor with one pin open shows 1.
    """
    return npins != 1 or not any(n >= 2 for r, n in inside.items() if r != ref)


def match_popups(parts: dict[str, list[tuple[str, str]]], pin_boxes: dict, co_boxes: dict[str, tuple],
                 popups: list[tuple[tuple, dict]]) -> dict[str, int]:
    """sheet_ref -> index into `popups`, one-to-one.

    Greedy on (pins of the part inside the rectangle, desc; rectangle area, asc):
    a part's own body rectangle holds all its pins and is the smallest that does.
    A part with no pin inside any free rectangle falls back to the rectangle
    holding its designator anchor. Every assignment passes `plausible`.
    """
    npins = {s: len(p) for s, p in parts.items()}
    inside_by_rect: list[Counter] = []
    for rect, _ in popups:
        c: Counter = Counter()
        for (sref, _pin), b in pin_boxes.items():
            if in_rect(centre(b), rect):
                c[sref] += 1
        inside_by_rect.append(c)
    cands = []
    for i, (rect, _) in enumerate(popups):
        area = (rect[2] - rect[0]) * (rect[3] - rect[1])
        for sref, n in inside_by_rect[i].items():
            cands.append((-n, area, sref, i))
    cands.sort()
    got: dict[str, int] = {}
    used: set[int] = set()
    for _, _, sref, i in cands:
        if sref in got or i in used:
            continue
        if not plausible(npins.get(sref, 0), inside_by_rect[i], sref):
            continue
        got[sref] = i
        used.add(i)
    for sref in sorted(parts, key=natural_key):
        if sref in got or sref not in co_boxes:
            continue
        pt = centre(co_boxes[sref])
        free = sorted(((popups[i][0][2] - popups[i][0][0]) * (popups[i][0][3] - popups[i][0][1]), i)
                      for i in range(len(popups)) if i not in used and in_rect(pt, popups[i][0], 1.0))
        for _, i in free:
            if plausible(npins.get(sref, 0), inside_by_rect[i], sref):
                got[sref] = i
                used.add(i)
                break
    return got


def point_to_rect(pt: tuple[float, float], r: tuple) -> float:
    return math.hypot(max(r[0] - pt[0], pt[0] - r[2], 0.0), max(r[1] - pt[1], pt[1] - r[3], 0.0))


def least_total_pairs(cost: list[list[float]], limit: float = math.inf) -> list[tuple[int, int]]:
    n = len(cost)
    m = len(cost[0]) if n else 0
    size = max(n, m)
    if not n or not m:
        return []
    allowed = [c for row in cost for c in row if c <= limit]
    barred = sum(allowed) + 1.0
    a = [[cost[i][j] if i < n and j < m and cost[i][j] <= limit else barred for j in range(size)] for i in range(size)]
    u, v = [0.0] * (size + 1), [0.0] * (size + 1)
    owner, way = [0] * (size + 1), [0] * (size + 1)
    for i in range(1, size + 1):
        owner[0], j0 = i, 0
        minv, used = [math.inf] * (size + 1), [False] * (size + 1)
        while owner[j0]:
            used[j0] = True
            i0, delta, j1 = owner[j0], math.inf, 0
            for j in range(1, size + 1):
                if not used[j]:
                    cur = a[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(size + 1):
                if used[j]:
                    u[owner[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
        while j0:
            j1 = way[j0]
            owner[j0] = owner[j1]
            j0 = j1
    return sorted((owner[j] - 1, j - 1) for j in range(1, size + 1)
                  if owner[j] - 1 < n and j - 1 < m and cost[owner[j] - 1][j - 1] <= limit)


def printed_designators(srefs: Iterable[str], words: list[tuple]) -> dict[str, list[tuple]]:
    boxes: dict[str, list[tuple]] = {}
    for w in words:
        if w[4] in srefs:
            boxes.setdefault(w[4], []).append(tuple(w[:4]))
    return boxes


def match_popups_by_designator(printed: dict[str, list[tuple]], popups: list[tuple[tuple, dict]], used: set[int]
                               ) -> tuple[dict[str, int], dict[str, tuple[float, float]]]:
    rows = sorted(printed, key=natural_key)
    cols = [i for i in range(len(popups)) if i not in used]
    dist = {(s, i): min(point_to_rect(centre(b), popups[i][0]) for b in printed[s])
            for s in rows for i in range(len(popups))}
    pairs = least_total_pairs([[dist[(s, i)] for i in cols] for s in rows], DESIGNATOR_REACH)
    got = {rows[r]: cols[c] for r, c in pairs}
    as_near: dict[str, tuple[float, float]] = {}
    for s, i in got.items():
        other = min((dist[(s, j)] for j in range(len(popups)) if j != i), default=math.inf)
        if other <= dist[(s, i)]:
            as_near[s] = (dist[(s, i)], other)
    return got, as_near


def printed_dni_marks(words: list[tuple], popups: list[tuple[tuple, dict]]) -> dict[int, list[str]]:
    marks: dict[int, list[str]] = defaultdict(list)
    for w in words:
        if w[4].strip("()[]*").lower() not in PRINTED_DNI_WORDS:
            continue
        pt = centre(w[:4])
        holders = sorted(((r[2] - r[0]) * (r[3] - r[1]), i) for i, (r, _) in enumerate(popups) if in_rect(pt, r, 0.0))
        if holders:
            marks[holders[0][1]].append(w[4])
    return marks


def pin_name_for(box: tuple, words: list[tuple], body: tuple[float, float] | None, pin: str,
                 exclude: set[str] = frozenset()) -> str | None:
    """The visible word just past the body end of a pin anchor, on the pin's axis, toward the body.

    Numbers (neighbouring pins' numbers) and `exclude` (designators, the part's own
    comment, MPN and value, all printed inside or beside the body) are never names.
    """
    if body is None:
        return None
    x0, y0, x1, y1 = box
    horiz = (x1 - x0) >= (y1 - y0)
    cx, cy = centre(box)
    bx, by = body
    cands = []
    for w in words:
        wx0, wy0, wx1, wy1, t = w[:5]
        if t == pin or t.isdigit() or t in exclude:
            continue
        wcx, wcy = (wx0 + wx1) / 2, (wy0 + wy1) / 2
        if horiz:
            if abs(wcy - cy) > PIN_NAME_AXIS:
                continue
            if bx > cx and 0 <= wx0 - x1 <= PIN_NAME_GAP:
                cands.append((wx0 - x1, t))
            elif bx < cx and 0 <= x0 - wx1 <= PIN_NAME_GAP:
                cands.append((x0 - wx1, t))
        else:
            if abs(wcx - cx) > PIN_NAME_AXIS:
                continue
            if by > cy and 0 <= wy0 - y1 <= PIN_NAME_GAP:
                cands.append((wy0 - y1, t))
            elif by < cy and 0 <= y0 - wy1 <= PIN_NAME_GAP:
                cands.append((y0 - wy1, t))
    cands.sort()
    return cands[0][1] if cands else None


def _pad_number_word(box: tuple, words: list[tuple], pin: str) -> tuple | None:
    """The visible word equal to the pad's number nearest its anchor, within PAD_NUMBER_REACH, or None."""
    cx, cy = centre(box)
    best = None
    for w in words:
        if w[4] != pin:
            continue
        wx, wy = centre(w[:4])
        d = abs(wx - cx) + abs(wy - cy)
        if d <= PAD_NUMBER_REACH and (best is None or d < best[0]):
            best = (d, w)
    return best[1] if best else None


def recover_pad_names(pins: list[tuple[str, tuple]], words: list[tuple], region: tuple | None,
                      exclude: set[str]) -> tuple[dict[str, str], dict[str, str]]:
    """({pin: name}, {pin: why not}) for pads `pin_name_for` left unnamed, from the page's text layer.

    A module symbol prints its pad names inside the outline, often as rotated text in a row beside the row of
    pad numbers, so the name is not the word just past the anchor. Words stay inside `region` (the symbol's
    outline), and a number, a designator, the part's own comment, MPN or value, and another pad's number are
    never a name. Exactly one candidate is a
    name; none or several leave the pad out, with the reason.
    """
    got: dict[str, str] = {}
    why: dict[str, str] = {}
    if region is None:
        return got, {p: "no symbol outline to read inside" for p, _ in pins}
    rx0, ry0, rx1, ry1 = region
    skip = exclude | {p for p, _ in pins}
    for pin, box in pins:
        x0, y0, x1, y1 = box
        vertical = (x1 - x0) < (y1 - y0)
        num = _pad_number_word(box, words, pin)
        cx, cy = centre(num[:4]) if num else centre(box)
        bx, by = centre(box)
        mid = ((rx0 + rx1) / 2, (ry0 + ry1) / 2)
        cands = []
        for w in words:
            t = w[4]
            if t in skip or t.isdigit():
                continue
            wx, wy = centre(w[:4])
            if not (rx0 - RECT_SLACK <= wx <= rx1 + RECT_SLACK and ry0 - RECT_SLACK <= wy <= ry1 + RECT_SLACK):
                continue
            rotated = abs(w[6][1]) > abs(w[6][0])
            if vertical:
                on_column = abs(wx - cx) <= PIN_NAME_AXIS or abs(wx - bx) <= PIN_NAME_AXIS
                if rotated and on_column and (wy - mid[1]) * (by - mid[1]) > 0:
                    cands.append(t)
            elif not rotated and abs(wy - cy) <= PIN_NAME_AXIS and (wx - mid[0]) * (bx - mid[0]) > 0:
                cands.append(t)
        cands = sorted(set(cands))
        if len(cands) == 1:
            got[pin] = cands[0]
        else:
            where = f"column x={cx:.1f}" if vertical else f"row y={cy:.1f}"
            why[pin] = (f"no word in its {where}" if not cands
                        else f"{len(cands)} candidate words in its {where}: {', '.join(cands)}")
    return got, why


def _is_grey(rgb: tuple) -> bool:
    return len(rgb) == 3 and all(0.55 <= c <= 0.85 for c in rgb) and max(rgb) - min(rgb) <= 0.05


def drawn_dni(sref: str, body: tuple | None, co_box: tuple | None, words: list[tuple], reds: list[tuple]) -> list[str]:
    ev = []
    if body:
        inside = [s for s in reds if in_rect((s[0], s[1]), body, 2.0) and in_rect((s[2], s[3]), body, 2.0)]
        slopes = {((s[3] - s[1]) * (s[2] - s[0])) > 0 for s in inside}
        if len(inside) >= 2 and len(slopes) == 2:
            ev.append("drawn-cross")
    if co_box:
        for w in words:
            if w[4] == sref and abs(w[0] - co_box[0]) < 4 and abs(w[1] - co_box[1]) < 6:
                if _is_grey(w[5]):
                    ev.append("drawn-grey")
                break
    return ev


# ---------------------------------------------------------------- component parameters

def _first(props: dict[str, str], keys: Iterable[str]) -> str | None:
    for k in keys:
        v = (props.get(k) or "").strip()
        if v and v.lower() not in EMPTY_VALUES:
            return v
    return None


def datasheet_link(props: dict[str, str]) -> str | None:
    links = []
    for k, v in props.items():
        m = re.fullmatch(r"ComponentLink(\d+)URL", k)
        if m and v.strip():
            desc = props.get(f"ComponentLink{m.group(1)}Description", "")
            links.append((0 if "datasheet" in desc.lower() else 1, int(m.group(1)), v.strip()))
    if links:
        return sorted(links)[0][2]
    for k in ("Datasheet", "Datasheet URL", "HelpURL"):
        v = (props.get(k) or "").strip()
        if v.lower().startswith(("http://", "https://")):
            return v
    return None


def summarize_props(props: dict[str, str]) -> dict[str, Any]:
    value = _first(props, VALUE_KEYS)
    dni_ev = []
    for k in ("Value", "Comment", "Fitted", "Variant", "Populate"):
        v = (props.get(k) or "").strip().lower()
        if v in DNI_VALUES:
            dni_ev.append(f"parameter {k}={props[k].strip()}")
    if value and value.lower() in DNI_VALUES:
        value = _first({k: v for k, v in props.items() if k != "Value"}, VALUE_KEYS)
    kind = props.get("Component Kind", "")
    rated = bomvals.from_props(props, _first(props, ("Description",)), _first(props, ("Comment",)))
    return {
        **rated,
        "mpn": _first(props, MPN_KEYS),
        "manufacturer": _first(props, MFR_KEYS),
        "value": value,
        "comment": _first(props, ("Comment",)),
        "description": _first(props, ("Description",)),
        "footprint": _first(props, ("Footprint",)),
        "datasheet_link": datasheet_link(props),
        "in_bom": "no bom" not in kind.lower(),
        "dni_evidence": dni_ev,
    }


# ---------------------------------------------------------------- the parse

def parse(pdf: Path, board: str, source_file: str | None = None,
          geometry: bool = True) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """-> (netlist.json, bom.json) in DESIGN.md's shape. Raises NoNetInfo when the outline has no nets."""
    nl, bom, _geo = parse_all(pdf, board, source_file, geometry)
    return nl, bom


def parse_all(pdf: Path, board: str, source_file: str | None = None, geometry: bool = True
              ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
    """-> (netlist.json, bom.json, geometry.json or None). With `geometry`, rung 3 cross-checks the netlist."""
    import pymupdf

    pdf = Path(pdf)
    doc = pymupdf.open(pdf)
    sheets = read_outline(doc.get_toc(simple=True))
    if not any(S["nets"] for S in sheets.values()):
        raise NoNetInfo(NO_NET_INFO_MSG.format(pdf=pdf.name))
    funcs = {k: v for k, v in document_js(doc).items() if k.startswith("ShowCompProps_")}
    issues: list[str] = []

    # symbol parts (sheet-local, possibly U4A) -> physical parts (U4)
    phys: dict[str, dict[str, Any]] = {}
    sym_count = 0
    for sname in sorted(sheets, key=natural_key):
        S = sheets[sname]
        for sref, pins in S["components"].items():
            sym_count += 1
            prefs = sorted({p for p, _ in pins})
            pref = prefs[0] if prefs else sref
            if len(prefs) > 1:
                issues.append(f"{sref} on {sname}: pin bookmarks name several designators {prefs}")
            P = phys.setdefault(pref, {"parts": set(), "pins": {}, "pages": set(), "sheets": set(), "sym": []})
            P["parts"].add(sref)
            P["sheets"].add(sname)
            if S["page"]:
                P["pages"].add(S["page"])
            P["sym"].append((sname, sref))
            for _, pin in pins:
                P["pins"].setdefault(pin, {"name": None, "net": None})

    tr = None
    moved: dict[str, str] = {}
    if geometry:
        from . import geom

        tr = geom.trace(doc, sheets)
        moves = geom.power_port_moves(sheets, tr)
        moved = geom.move_pins(sheets, moves)
        issues += [geom.move_issue(m) for m in moves]

    # board nets: one per name, then nets that meet through the same off-sheet port are one net
    refs = set(phys)
    channels = read_channels(sheets, sheet_repeats(doc, sheets), issues)
    nets, label_only = join_board_nets(sheets, issues, channel_links(sheets, channels, issues))
    for sname in sorted(sheets, key=natural_key):
        unread = sheets[sname]["unread_pins"]
        if unread:
            issues.append(f"{sname}: {sum(map(len, unread.values()))} pin(s) listed flat under {len(unread)} net(s), "
                          "with no Pins group, are not read into the netlist (the layout's view of each net, as on a "
                          "PCB assembly page; the sheets' Pins groups are the netlist)")
    for net, shs in sorted(label_only.items()):
        if len(nets[net]["sheets"]) > 1 and shs:
            issues.append(f"net {net} reaches sheet(s) {', '.join(sorted(shs, key=natural_key))} only through a net label "
                          "(no port): joined by name, which holds only for a global net-identifier scope")
    for net, B in nets.items():
        for pid in B["pins"]:
            ref, pin = split_pin_id(pid, refs)
            if ref in phys and pin in phys[ref]["pins"]:
                cur = phys[ref]["pins"][pin]["net"]
                if cur and cur != net:
                    issues.append(f"pin {ref}-{pin} is on two nets: {cur}, {net}")
                    continue
                phys[ref]["pins"][pin]["net"] = net
                if pid in moved:
                    phys[ref]["pins"][pin]["outline_net"] = moved[pid]
            else:
                issues.append(f"net {net} lists pin {pid}, which no component lists")

    # page layer: anchors, visible words, popups, not-fitted strokes
    props_of: dict[tuple[str, str], dict[str, Any]] = {}
    body_of: dict[tuple[str, str], tuple] = {}
    names_of: dict[tuple[str, str, str], str] = {}
    recovered: set[tuple[str, str]] = set()
    unpaired: dict[tuple[str, str], str] = {}
    dni_of: dict[tuple[str, str], list[str]] = {}
    popups_total = popups_matched = 0
    for sname in sorted(sheets, key=natural_key):
        S = sheets[sname]
        if not S["page"] or not S["components"] or S["page"] > doc.page_count:
            continue
        page = doc[S["page"] - 1]
        anchors, words = page_text_layer(page)
        pin_boxes, amb = resolve_pin_boxes(S["components"], anchors)
        issues += [f"{sname}: {a}" for a in amb]
        co_boxes = {sref: anchors["CO" + enc(sref)][0] for sref in S["components"] if anchors.get("CO" + enc(sref))}
        pops = page_popups(doc, page, funcs) if funcs else []
        popups_total += len(pops)
        got = match_popups(S["components"], pin_boxes, co_boxes, pops)
        anchored = set(co_boxes) | {s for s, _ in pin_boxes}
        printed = printed_designators({s for s in S["components"] if s not in anchored}, words)
        by_name, as_near = match_popups_by_designator({s: b for s, b in printed.items() if s not in got}, pops,
                                                      set(got.values()))
        got.update(by_name)
        popups_matched += len(got)
        for sref, (own, other) in sorted(as_near.items(), key=lambda kv: natural_key(kv[0])):
            issues.append(f"{sname}: popup for {sref} is matched by its printed designator, which sits as near another "
                          f"popup's rectangle ({other:.1f} pt) as its own ({own:.1f} pt)")
        if len(got) < len(pops):
            bare = ", ".join(s for s in sorted(S["components"], key=natural_key) if s not in got) or "none"
            issues.append(f"{sname}: {len(pops) - len(got)} of {len(pops)} popup(s) on page {S['page']} matched no part; "
                          f"parts with no popup, so no value, MPN or DNI parameter: {bare}")
        marks = printed_dni_marks(words, pops)
        reds = red_diagonals(page)
        designators = set(S["components"]) | {p for pins in S["components"].values() for p, _ in pins}
        for sref, pins in S["components"].items():
            rect = pops[got[sref]][0] if sref in got else None
            if sref in got:
                props_of[(sname, sref)] = summarize_props(pops[got[sref]][1])
                body_of[(sname, sref)] = rect
            mine = [pin_boxes[(sref, p)] for _, p in pins if (sref, p) in pin_boxes]
            body = centre(rect) if rect else (
                (sum(centre(b)[0] for b in mine) / len(mine), sum(centre(b)[1] for b in mine) / len(mine))
                if len(mine) >= 2 else None)
            pref = sorted({p for p, _ in pins})[0] if pins else sref
            total_pins = len(phys[pref]["pins"]) if pref in phys else len(pins)
            own = props_of.get((sname, sref)) or {}
            exclude = designators | {v for v in (own.get("comment"), own.get("mpn"), own.get("value")) if v}
            for ph, pin in pins:
                b = pin_boxes.get((sref, pin))
                if b is not None and total_pins >= MIN_NAMED_PINS:
                    nm = pin_name_for(b, words, body, pin, exclude)
                    if nm:
                        names_of[(ph, pin, sref)] = nm
            if total_pins >= MIN_NAMED_PINS:
                open_pads = [(pin, pin_boxes[(sref, pin)]) for _, pin in pins
                             if (sref, pin) in pin_boxes and not any(k[1] == pin and k[2] == sref for k in names_of)]
                if open_pads:
                    region = rect or (None if len(mine) < 2 else (min(b[0] for b in mine), min(b[1] for b in mine),
                                                                  max(b[2] for b in mine), max(b[3] for b in mine)))
                    found, why = recover_pad_names(open_pads, words, region, exclude | set(phys[pref]["pins"]))
                    for pin, nm in found.items():
                        names_of[(pref, pin, sref)] = nm
                        recovered.add((pref, pin))
                    for pin, reason in why.items():
                        unpaired[(pref, pin)] = f"{sname}: pad {pref}-{pin} has no name: {reason}"
            co_box = co_boxes.get(sref) or (printed[sref][0] if sref in printed else None)
            dni_of[(sname, sref)] = drawn_dni(sref, rect, co_box, words, reds) + (
                [f"printed {t}" for t in marks.get(got[sref], [])] if sref in got else [])

    issues += [msg for key, msg in sorted(unpaired.items(), key=lambda kv: natural_key(kv[0][0] + "-" + kv[0][1]))
               if (key[0], key[1]) not in recovered]
    # fold parameters and evidence onto physical parts
    components: dict[str, Any] = {}
    bom: list[dict[str, Any]] = []
    for ref in sorted(phys, key=natural_key):
        P = phys[ref]
        props = None
        ev: list[str] = []
        for key in sorted(P["sym"], key=lambda t: (natural_key(t[1]), natural_key(t[0]))):
            pr = props_of.get(key)
            if pr and props is None:
                props = pr
            elif pr and props and pr["mpn"] != props["mpn"]:
                issues.append(f"{ref}: its symbol parts disagree on the MPN ({props['mpn']} vs {pr['mpn']})")
            if pr:
                ev += pr["dni_evidence"]
            ev += dni_of.get(key, [])
        for (ph, pin, _sref), nm in names_of.items():
            if ph == ref and pin in P["pins"]:
                P["pins"][pin]["name"] = nm
                if (ref, pin) in recovered:
                    P["pins"][pin]["name_source"] = TEXT_LAYER
        props = props or {}
        ev = sorted(set(ev))
        components[ref] = {
            "mpn": props.get("mpn"),
            "value": props.get("value"),
            "dni": bool(ev),
            "pins": {p: P["pins"][p] for p in sorted(P["pins"], key=natural_key)},
            "pages": sorted(P["pages"]),
            "parts": sorted(P["parts"], key=natural_key),
            "sheets": sorted(P["sheets"], key=natural_key),
        }
        if ev:
            components[ref]["dni_evidence"] = ev
        bom.append({
            "ref": ref, "mpn": props.get("mpn"), "value": props.get("value"), "dni": bool(ev),
            "description": props.get("description"),
            "tolerance": props.get("tolerance"), "voltage": props.get("voltage"), "power": props.get("power"),
            "datasheet_link": props.get("datasheet_link"),
            "comment": props.get("comment"), "manufacturer": props.get("manufacturer"),
            "footprint": props.get("footprint"), "in_bom": props.get("in_bom", True) if props else None,
            "pins": len(P["pins"]),
        })
        if props and comment_conflicts(props.get("comment"), props.get("mpn")):
            issues.append(f"{ref}: printed Comment {props['comment']} differs from its MPN parameter {props['mpn']}")

    net_out = {}
    for net in sorted(nets, key=natural_key):
        B = nets[net]
        pins = sorted(B["pins"], key=natural_key)
        net_out[net] = {"pins": pins, "sheets": sorted(B["sheets"], key=natural_key),
                        "labels": B["labels"], "ports": B["ports"], "auto": is_auto_net(net, pins)}
        if B["aliases"]:
            net_out[net]["aliases"] = B["aliases"]

    all_pins = [(r, p) for r, c in components.items() for p in c["pins"]]
    counts = {
        "sheets": len(sheets),
        "symbol_parts": sym_count,
        "parts": len(components),
        "pins": len(all_pins),
        "pins_on_net": sum(1 for r, p in all_pins if components[r]["pins"][p]["net"]),
        "nets": len(net_out),
        "nets_auto_named": sum(1 for n in net_out.values() if n["auto"]),
        "nets_single_pin": sum(1 for n in net_out.values() if len(n["pins"]) == 1),
        "parts_with_mpn": sum(1 for c in components.values() if c["mpn"]),
        "parts_dni": sum(1 for c in components.values() if c["dni"]),
        "pins_named": sum(1 for r, p in all_pins if components[r]["pins"][p]["name"]),
        "pins_on_3plus_pin_parts": sum(1 for r, p in all_pins if len(components[r]["pins"]) >= MIN_NAMED_PINS),
        "pins_named_from_text_layer": len(recovered),
        "pins_unpaired_text_layer": sum(1 for k in unpaired if k not in recovered),
        "popups": len(funcs),
        "popups_on_pages": popups_total,
        "popups_matched": popups_matched,
    }
    if not funcs:
        issues.append("no component-parameter popups (ShowCompProps): MPN, value and DNI are unknown; "
                      "ask the EE to re-export with \"component parameters\" on")
    netlist = {
        "board": board,
        "source": {"file": source_file or pdf.name, "sha256": common.sha256_file(pdf)},
        "method": METHOD,
        "translator": translator() if geometry else NO_GEOMETRY,
        "sheets": {s: sheet_entry(sheets[s], channels.get(s)) for s in sorted(sheets, key=natural_key)},
        "components": components,
        "nets": net_out,
        "counts": counts,
        "issues": sorted(set(issues), key=natural_key),
    }
    geo = None
    if tr is not None:
        xc = geom.crosscheck(sheets, tr)
        geom.apply(netlist, xc, tr)
        marked, on_net = geom.no_connects(netlist, tr)
        for pid in marked:
            ref, pin = split_pin_id(pid, refs)
            phys[ref]["pins"][pin]["no_connect"] = True
        counts["geometry"]["pins_no_connect"] = len(marked)
        netlist["issues"] = sorted(set(netlist["issues"]) | set(on_net), key=natural_key)
        geo = geom.report(tr, xc, board, netlist["source"])
    doc.close()
    return netlist, bom, geo


def _norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _looks_like_mpn(s: str) -> bool:
    """A part number, not a description: 6+ characters, 2+ digits, a letter, no plain word of 5+ letters."""
    n = _norm(s)
    words = re.split(r"[^A-Za-z0-9]+", s)
    return (len(n) >= 6 and sum(c.isdigit() for c in n) >= 2 and any(c.isalpha() for c in n)
            and not any(len(w) >= 5 and w.isalpha() for w in words))


def comment_conflicts(comment: str | None, mpn: str | None) -> bool:
    """The printed Comment names a different part than the MPN parameter (neither is a prefix of the other)."""
    if not comment or not mpn or not _looks_like_mpn(comment):
        return False
    a, b = _norm(comment), _norm(mpn)
    return not (a.startswith(b) or b.startswith(a))


# ---------------------------------------------------------------- line formats for the LLM

def _pin_ref(board: str, ref: str, pin: str, comp: dict[str, Any] | None) -> str:
    s = f"{board}:{ref}-{pin}"
    name = (comp or {}).get("pins", {}).get(pin, {}).get("name")
    return s + (f"/{name}" if name and name != pin else "")


def _net_str(board: str, net: str | None, nets: dict[str, Any]) -> str:
    if not net:
        return "NC"
    return ("~" if nets.get(net, {}).get("auto") else "") + net


def render_nets_md(nl: dict[str, Any]) -> str:
    b, comps, nets = nl["board"], nl["components"], nl["nets"]
    c = nl["counts"]
    L = [f"# Nets, board {b}", "",
         f"From `{nl['source']['file']}` ({nl['method']}, sha256 {nl['source']['sha256'][:12]}): "
         f"{c['nets']} nets, {c['pins']} pins, {c['pins_on_net']} on a net.",
         f"Line: `{b}:<net> <pin> <pin> ...`, pin = `{b}:<ref>-<pin>[/<pin name>]`. `~` marks a net Altium auto-named "
         f"after one of its pins. Nets with {BIG_NET}+ pins list only pins on parts with 3+ pins (every membership is in "
         "parts.md and netlist.json).", ""]
    for net, N in nets.items():
        pins = N["pins"]
        head = f"{b}:{'~' if N['auto'] else ''}{net}"
        if len(pins) >= BIG_NET:
            keep = [p for p in pins if len(comps.get(split_pin_id(p, comps)[0], {}).get("pins", {})) >= MIN_NAMED_PINS]
            head += f" ({len(pins)} pins, {len(pins) - len(keep)} on 1-2-pin parts not listed)"
            pins = keep
        L.append(head + "".join(" " + _pin_ref(b, *split_pin_id(p, comps), comps.get(split_pin_id(p, comps)[0])) for p in pins))
    return "\n".join(L) + "\n"


def render_parts_md(nl: dict[str, Any], bom: list[dict[str, Any]]) -> str:
    b, comps, nets = nl["board"], nl["components"], nl["nets"]
    by_ref = {e["ref"]: e for e in bom}
    c = nl["counts"]
    L = [f"# Parts, board {b}", "",
         f"From `{nl['source']['file']}`: {c['parts']} physical parts ({c['symbol_parts']} symbol parts), "
         f"{c['parts_with_mpn']} with an MPN, {c['parts_dni']} not fitted.",
         f"Line: `{b}:<ref> <mpn or comment> [<value>] [tol=<tolerance>] [DNI] [no-BOM] p<page> | <pin>[/<name>]=<net> ...`; "
         "`~` = auto-named net, `NC` = no net.", ""]
    for ref, C in comps.items():
        e = by_ref.get(ref, {})
        ident = C["mpn"] or e.get("comment") or "-"
        bits = [f"{b}:{ref}", ident.replace(" ", "_")]
        if C["value"] and C["value"] != ident:
            bits.append(C["value"].replace(" ", ""))
        if e.get("tolerance"):
            bits.append("tol=" + e["tolerance"].replace(" ", ""))
        if C["dni"]:
            bits.append("DNI")
        if e.get("in_bom") is False:
            bits.append("no-BOM")
        bits.append("p" + ",".join(map(str, C["pages"])) if C["pages"] else "p?")
        pins = [f"{p}{('/' + P['name']) if P['name'] and P['name'] != p else ''}={_net_str(b, P['net'], nets)}"
                for p, P in C["pins"].items()]
        L.append(" ".join(bits) + (" | " + " ".join(pins) if pins else ""))
    return "\n".join(L) + "\n"


_ISSUE_PATTERNS = (   # (kind, regex with optional net / sheets / page groups), first match wins
    ("geometry-disagrees", re.compile(r"^geometry disagrees on net (?P<net>.+?), sheet (?P<sheets>.+?) page (?P<page>\d+): ")),
    ("geometry-power-port", re.compile(r"^geometry power port .+? on net (?P<net>.+?), sheet (?P<sheets>.+?) page (?P<page>\d+): ")),
    ("no-connect-on-net", re.compile(r"^geometry no-connect marker on net (?P<net>.+?), sheet (?P<sheets>.+?) page (?P<page>\d+): ")),
    ("geometry-unanchored", re.compile(r"^geometry: \d+ pin\(s\) on page (?P<page>\d+) have no anchor word")),
    ("port-no-partner", re.compile(r"^port .+? on sheet (?P<sheets>.+?) \(net (?P<net>.+?)\) has no partner")),
    ("label-only-join", re.compile(r"^net (?P<net>.+?) reaches sheet\(s\) (?P<sheets>.+?) only through a net label")),
    ("pin-on-two-nets", re.compile(r"^pin .+? is on two nets: (?P<net>.+)$")),
    ("pin-without-part", re.compile(r"^net (?P<net>.+?) lists pin ")),
    ("pad-name-unpaired", re.compile(r"^(?P<sheets>.+?): pad \S+ has no name: ")),
    ("pin-bookmark-designators", re.compile(r"^.+? on (?P<sheets>.+?): pin bookmarks name several designators")),
    ("channel-unjoined", re.compile(r"^channel (?P<sheets>[^\s:]+)[: ]")),
    ("net-pins-unread", re.compile(r"^(?P<sheets>.+?): \d+ pin\(s\) listed flat under \d+ net\(s\)")),
    ("popup-unmatched", re.compile(r"^(?P<sheets>.+?): \d+ of \d+ popup\(s\) on page (?P<page>\d+) matched no part")),
    ("popup-ambiguous", re.compile(r"^(?P<sheets>.+?): popup for \S+ is matched by its printed designator")),
)


def classify_issue(text: str, sheets: dict[str, Any]) -> dict[str, str]:
    """One extractor issue as `kind`, `net`, `sheet`, `page`; "-" where the kind carries none of that."""
    kind, net, sheet, page = "other", "-", "-", "-"
    for k, rx in _ISSUE_PATTERNS:
        m = rx.match(text)
        if m:
            g = m.groupdict()
            kind, net, sheet, page = k, g.get("net") or "-", g.get("sheets") or "-", g.get("page") or "-"
            break
    else:
        for sname in sorted(sheets, key=len, reverse=True):   # "<sheet>: anchor ... is shared by pins"
            if text.startswith(sname + ": "):
                kind, sheet = "pin-anchor-shared", sname
                break
    if page == "-" and sheet != "-":
        pages = sorted({str(sheets[x.strip()]["page"]) for x in sheet.split(",") if sheets.get(x.strip(), {}).get("page")},
                       key=natural_key)
        page = ",".join(pages) or "-"
    return {"kind": kind, "net": net.replace(" ", "") if "," in net else net, "sheet": sheet, "page": page}


def render_issues_md(nl: dict[str, Any]) -> str:
    b, sheets = nl["board"], nl["sheets"]
    L = [f"# Extraction issues, board {b}", "",
         f"From `{nl['source']['file']}`: {len(nl['issues'])} issues the extractor flagged (also `issues` in netlist.json).",
         f"Line: `{b}: <kind> net=<net(s)> sheet=<sheet(s)> page=<page(s)> | <text>`; `-` = this kind of issue carries "
         "none (the part-level kinds name a part, not a net, sheet or page).", ""]
    for text in nl["issues"]:
        c = classify_issue(text, sheets)
        L.append(f"{b}: {c['kind']} net={c['net']} sheet={c['sheet']} page={c['page']} | {text}")
    if not nl["issues"]:
        L.append("none")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- CLI

def run(atlas_dir: Path, pdf: Path, board: str, geometry: bool = True, rev: str | None = None, name: str | None = None) -> dict[str, Any]:
    """Translate one board. `name`: what the netlist calls its source, when `pdf` is a kept copy of it."""
    atlas_dir = Path(atlas_dir)
    cfg = project.load_config(atlas_dir) if (atlas_dir / project.CONFIG_NAME).is_file() else {}
    src = project.sources_dir(atlas_dir, cfg) if cfg else None
    try:
        rel = Path(pdf).resolve().relative_to(src.resolve()).as_posix() if src else None
    except ValueError:
        rel = None
    nl, bom, geo = parse_all(pdf, board, name or rel or str(Path(pdf).resolve()), geometry)
    from . import library
    library.keep_copy(atlas_dir, pdf)       # the file this netlist was read from, kept under its sha256
    try:
        notes = sheetnotes.read(pdf, nl, bom, geo)
    except Exception as e:                          # the netlist stands without its notes, and a board without the file reads as unread
        notes = None
        print(f"{board}: the notes on its sheets were not read: {type(e).__name__}: {e}", file=sys.stderr)
    out = revision_folder(atlas_dir, board, rev, pdf, nl)
    pinnames.apply(nl, pinnames.load(out / pinnames.OVERLAY))   # the engineer's names stay in effect across a re-run
    common.write_json(out / "netlist.json", nl)
    common.write_json(out / "bom.json", bom)
    if geo is not None:
        common.write_json(out / "geometry.json", geo)
    else:
        (out / "geometry.json").unlink(missing_ok=True)  # never leave a trace of an older run beside this netlist
    if notes is None:
        (out / sheetnotes.FILE).unlink(missing_ok=True)
    else:
        common.write_json(out / sheetnotes.FILE, notes)
    common.write_text(out / "nets.md", render_nets_md(nl))
    common.write_text(out / "parts.md", render_parts_md(nl, bom))
    common.write_text(out / "issues.md", render_issues_md(nl))
    return nl


def revision_folder(atlas_dir: Path, board: str, rev: str | None, pdf: Path, nl: dict) -> Path:
    from . import boardfiles
    if not boardfiles.revisions(atlas_dir, board):
        return atlas_dir / "boards" / board
    if rev is None or rev in boardfiles.revisions(atlas_dir, board):
        return boardfiles.rev_dir(atlas_dir, board, rev)
    src = nl.get("source") or {}
    return boardfiles.add_revision(atlas_dir, board, rev, {"file": src.get("file") or Path(pdf).name, "sha256": src.get("sha256") or ""})


def _resolve_pdf(adir: Path, pdf: str | None, board: str) -> Path:
    cfg = project.load_config(adir) if (adir / project.CONFIG_NAME).is_file() else {}
    if pdf is None:
        for b in project.board_entries(cfg):
            if b["label"] == board and b.get("pdf"):
                pdf = b["pdf"]
                break
        else:
            raise FileNotFoundError(f"no PDF given and no [[boards]] entry with label {board!r} in atlas.toml")
    p = Path(pdf)
    if not p.is_file() and cfg and not p.is_absolute():
        p = project.board_pdf(adir, cfg, pdf)
    if not p.is_file():
        raise FileNotFoundError(f"{pdf}: no such file")
    return p


def _cmd(args) -> int:
    adir = common.atlas_dir(args.atlas_dir)
    t0 = time.time()
    try:
        pdf = _resolve_pdf(adir, args.pdf, args.board)
        nl = run(adir, pdf, args.board, geometry=not args.no_geometry, rev=args.rev)
    except (FileNotFoundError, NoNetInfo, ValueError) as e:
        print(f"schematic: {e}", file=sys.stderr)
        return 2
    c = nl["counts"]
    g = c.get("geometry")
    xc = (f"geometry cross-check: sheet nets {g['sheet_nets_agree']} agree / {g['sheet_nets_disagree']} disagree / "
          f"{g['sheet_nets_geometry_missing']} geometry-missing of {g['sheet_nets']}, board nets {g['nets_agree']}/"
          f"{g['nets_disagree']}/{g['nets_geometry_missing']}, false pin pairs {g['false_pairs']}, missed "
          f"{g['missed_pairs']}, method {nl['method']}; ") if g else ""
    print(f"{args.board}: {c['parts']} parts ({c['symbol_parts']} symbol parts), {c['pins']} pins "
          f"({c['pins_on_net']} on a net), {c['nets']} nets ({c['nets_auto_named']} auto-named), "
          f"{c['parts_with_mpn']} with MPN, {c['parts_dni']} DNI, popups {c['popups_matched']}/{c['popups_on_pages']}, "
          f"{c['pins_named']}/{c['pins_on_3plus_pin_parts']} pin names "
          f"({c['pins_named_from_overlay']} from pin_names.json, {c['pins_named_from_text_layer']} from the text layer, {c['pins_unnamed_on_3plus_pin_parts']} still unnamed "
          f"on 3+-pin parts); {xc}{len(nl['issues'])} issues "
          f"({adir / 'boards' / args.board / 'issues.md'}) -> {adir / 'boards' / args.board} in {time.time() - t0:.1f} s")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("schematic", help="netlist.json, bom.json, nets.md, parts.md, issues.md (+ geometry.json) from an Altium Smart PDF")
    p.add_argument("pdf", nargs="?", help="the board's schematic PDF (default: its [[boards]] entry in atlas.toml)")
    p.add_argument("--board", required=True, help="board label, as in atlas.toml [[boards]]")
    p.add_argument("--no-geometry", action="store_true",
                   help="skip the geometric cross-check (rung 3) and write no geometry.json")
    p.add_argument("--rev", help="the board revision this PDF is: a new one moves a one-revision board into rev-<rev>/ "
                                 "folders once and carries groups.json and pin_names.json forward")
    p.set_defaults(func=_cmd)
