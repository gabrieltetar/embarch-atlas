from __future__ import annotations

import fnmatch
import re
from typing import Any, Callable, Iterable, Mapping

from ..factstore import ordered
from . import byhand, render, walks
from .answer import Answer
from .findings import findings
from .view import Index, addresses, is_address, tail

PAD_TEXT = re.compile(r"^(?:([A-Za-z0-9_]+):)?([A-Za-z]+[0-9]+[A-Za-z]?)[-.]([A-Za-z0-9_+#]+)$")
REG_TEXT = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\.([A-Za-z0-9_]+)(?:\.([A-Za-z0-9_]+))?$")
RANGE_TEXT = re.compile(r"^([A-Za-z]+)([0-9]+)\s*(?:-|\.\.)\s*(?:[A-Za-z]+)?([0-9]+)$")
CHIP_WITHIN = re.compile(r"^([a-z]+):chip:")
GLOB_CHARS = re.compile(r"[*?\[]")
WORD = re.compile(r"[A-Za-z0-9_]+")
ADDRESS_PARTS = re.compile(r"[.:#/>]")
PAGE_TEXT = re.compile(r"^(?:p|page\s*)(\d+)$", re.I)
KIND_ORDER = ["part", "net", "pin", "pad", "node", "sym", "dev", "rep", "periph", "reg", "field", "symb", "const", "type", "treg", "clk", "irq",
              "prop", "use", "unit", "idiom", "req", "limit", "timing", "tpin", "tpass", "quirk", "strap", "std", "says", "note", "trait", "chip",
              "board", "mate", "bom", "assign", "regop", "call", "guard", "remark", "link", "bridge", "gate", "field", "formula", "grp",
              "rw", "feat", "ifc", "mode", "pinfn"]
DOC_KINDS = ("limit", "timing", "tpin", "tpass", "strap", "quirk", "treg", "formula", "says", "trait", "std", "req", "note")
STATEMENT_KINDS = ("assign", "regop", "call", "guard", "remark")
FIRMWARE_KINDS = ("node", "prop", "sym", "dev", "rep", "idiom", "use", "unit", "symb", "const", "assign", "regop", "call", "remark", "guard", "link")
ALSO_KINDS = ("part", "net", "pin", "pad", "node", "sym", "symb", "const", "reg", "field", "periph", "type", "dev", "treg", "clk", "irq",
              "unit", "chip", "board")
BOARD_KINDS = ("part", "pad", "net")       # their address is kind:board:name
ALSO_SHOWN = 4
PLANES = ("silicon", "board", "binding", "code", "product", "knowledge")
RELATED_ROWS = 24
SEARCH_HITS = 200


def kind_rank(kind: str) -> int:
    return KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)


def boards(ix: Index) -> list[str]:
    return sorted(tail(f["a"]) for f in ix.by_kind("board"))


def board_id(ix: Index, board: str | None) -> list[str]:
    known = boards(ix)
    if not board or str(board).lower() in ("all", "*"):
        return known
    b = str(board).lower().removeprefix("board:")
    return [x for x in known if x == b] or [b]


def split_board(text: str, ix: Index) -> tuple[str | None, str]:
    head, sep, rest = text.partition(":")
    if sep and head.lower() in boards(ix):
        return head.lower(), rest
    return None, text


def visible(f: Mapping[str, Any], image: str | None) -> bool:
    return walks.visible(f, image)


def resolve(ix: Index, thing: str, image: str | None = None) -> list[dict]:
    t = CHIP_WITHIN.sub(r"\1:", str(thing or "").strip().strip("`"))       # `pin:chip:<chip>:<pin>`, made from the chip's own address
    if not t:
        return []
    st = ix.state
    if t in st.by_address:
        return [f for f in st.all(t) if visible(f, image)] or st.all(t)
    if is_address(t):
        low = t.lower()
        hits = [f for a, rows in st.by_address.items() if a.lower() == low or a.lower().startswith(low) for f in rows[:1]]
        if hits:
            return sorted(hits, key=lambda f: f["a"])[:50]
    out: list[dict] = []
    m = PAD_TEXT.match(t)
    if m and not REG_TEXT.match(t):
        b, ref, num = m.group(1), m.group(2), m.group(3)
        for bid in board_id(ix, b):
            pad = st.get(f"pad:{bid}:{ref}:{num}")
            out += [pad] if pad is not None else [p for p in walks.pads_of_part(ix, f"part:{bid}:{ref}")
                                                  if str((p.get("v") or {}).get("name", "")).lower() == num.lower()]
        if out:
            return out
    b, rest = split_board(t, ix)
    if b is not None:
        hits = [f for a in ix.named(rest) for f in st.all(a)[:1] if f["a"].split(":")[1:2] == [b]]
        if hits:
            return sorted(hits, key=lambda f: (kind_rank(f["kind"]), f["a"]))
        t = rest
    m = REG_TEXT.match(t)
    if m:
        for chip in ix.chips():
            c = chip.split(":", 1)[1]
            a = f"field:{c}:{m.group(1)}:{m.group(2)}:{m.group(3)}" if m.group(3) else f"reg:{c}:{m.group(1)}:{m.group(2)}"
            for cand in (a, a.upper()):
                if st.get(cand):
                    out.append(st.get(cand))
                    break
        if out:
            return out
    words = t.split()
    if len(words) >= 2:
        ty = ix.type_of(words[0])
        if ty:
            want = " ".join(words[1:]).lower()
            hits = [f for f in ix.referrers(ty, "of", "treg") if str((f.get("v") or {}).get("name", "")).lower() == want]
            if hits:
                return hits
    hits = [f for a in ix.named(t) for f in st.all(a)[:1] if visible(f, image)]
    if hits:
        return sorted(hits, key=lambda f: (kind_rank(f["kind"]), f["a"]))
    ty = ix.type_of(t)
    if ty and st.get(ty):
        return [st.get(ty)]
    if len(t) >= 3:
        low = t.lower()
        names = sorted(n for n in ix.names if low in n)[:40]
        hits = [f for n in names for a in sorted(ix.names[n]) for f in st.all(a)[:1] if visible(f, image)]
        seen, uniq = set(), []
        for f in sorted(hits, key=lambda f: (kind_rank(f["kind"]), len(f["a"]), f["a"])):
            if f["a"] not in seen:
                seen.add(f["a"])
                uniq.append(f)
        return uniq[:30]
    return []


def nothing(tool: str, args: dict, thing: str, kinds: str = "fact") -> Answer:
    a = Answer(tool, args)
    a.miss(f"no {kinds} is named {thing!r} in the store")
    a.next = f'search("{thing}")'
    return a


def fw_guard(ix: Index, a: Answer) -> bool:
    if ix.state.matched:
        return True
    a.miss(f"no store at {str(ix.state.head or 'HEAD')[:12]}: {ix.state.why}")
    return False


def also(rows: list[dict], first: Mapping[str, Any], shown: Iterable[Any] = ()) -> str | None:
    """The other facts the asked words name. It is a note and not a row, so every page of the answer prints it."""
    printed = {r["a"] for r in shown if isinstance(r, Mapping)}
    others = [f for f in rows if f["a"] != first["a"] and f["kind"] in ALSO_KINDS]
    twins = [f["a"] for f in others if on_another_board(f["a"], first["a"])]
    rest = [f["a"] for f in others if f["a"] not in twins and f["a"] not in printed]
    said = [f"this is {first['a']} only; the same name on another board: {', '.join(twins[:ALSO_SHOWN])}"] if twins else []
    said += [", ".join(rest[:ALSO_SHOWN])] if rest else []
    return "also: " + "; ".join(said) if said else None


def on_another_board(a: str, b: str) -> bool:
    x, y = a.split(":", 2), b.split(":", 2)
    return x[0] in BOARD_KINDS and len(x) == len(y) == 3 and (x[0], x[2]) == (y[0], y[2]) and x[1] != y[1]


def add_walk(ix: Index, a: Answer, w: walks.Walk) -> None:
    seen = {id(r) for r in a.rows if isinstance(r, Mapping)}
    a.rows += [f for f in w.rows if id(f) not in seen]
    if w.fail:
        a.part(f"{w.name} walk: {w.fail}")
    a.walks.append(w)


def held_in(ix: Index, text: str) -> dict | None:
    """The first address a printed line names that the store holds."""
    return next((f for f in (ix.state.get(x) for x in addresses(text)) if f), None)


def walk_under(ix: Index, a: Answer, image: str | None) -> Answer:
    """The walk under an answer that ran none: the default walk of its first fact, as a line that adds no row."""
    if a.walks or not a.rows:
        return a
    f = a.rows[0] if isinstance(a.rows[0], Mapping) else held_in(ix, str(a.rows[0]))
    name = walks.default_walk(ix, f) if f else None
    if name:
        w = walks.WALKS[name](ix, f, image)
        w.under = True
        if walks.line(w.data(), a.end):
            a.walks.append(w)
    elif f:
        add_relations(ix, a, f, image, alone=True)
    return a


def add_relations(ix: Index, a: Answer, f: Mapping[str, Any], image: str | None, alone: bool = False) -> None:
    got = walks.relations(ix, f, shown(a), image, alone)
    if got:
        a.walks.append(got)


def shown(a: Answer) -> set[str]:
    """Every address the answer gives, as a row on any of its pages or in a walk."""
    return {r["a"] for r in a.rows if isinstance(r, Mapping)} | {x for w in a.walks for x in addresses(walks.line(w.data(), a.end) or "")}


def order_row(ix: Index, part: Mapping[str, Any], a: Answer) -> None:
    """What the board's bill of materials orders for a part, where that is not what the sheet draws."""
    board = part["a"].split(":")[1]
    address = "bom:" + ordered.tail(part["a"]) + ordered.ORDERED
    line = ix.state.get(address)
    if line and (got := ordered.compared(part, line)):
        what = ordered.KINDS[got[0]]
        a.rows.append(line)
        a.extra[id(line)] = (f"ordered: not as drawn in {what}", part.get("prov"))
    elif line is None and ordered.is_bought(part) and ix.state.get(f"note:{board}:bill") and ix.state.primary.covered("bom", f"board:{board}"):
        a.absent.append(f"{address} searched in the board's ordered list, none: the part is drawn and not ordered")


def part_rows(ix: Index, part: Mapping[str, Any], a: Answer) -> None:
    a.rows.append(part)
    order_row(ix, part, a)
    t = walks.type_of_part(ix, part)
    if t and ix.state.get(t):
        a.rows.append(ix.state.get(t))
    if gaps := byhand.beside(ix, part):
        a.rows.append(gaps)
    if byhand.is_chip(ix, part):        # a small part's notes are in its relations
        a.rows += byhand.notes_about(ix, [part["a"]])[:byhand.NOTES_BESIDE]
    pads = walks.pads_of_part(ix, part["a"])
    a.rows += pads
    a.rows += list({tp["a"]: tp for p in pads if (tp := walks.tpin_for(ix, p))}.values())       # each with its own page and provenance


def expand_refs(refs: Any) -> list[str]:
    items = refs if isinstance(refs, list) else re.split(r"[\s,]+", str(refs or ""))
    out = []
    for r in items:
        r = str(r).strip()
        if not r:
            continue
        m = RANGE_TEXT.match(r)
        if m and int(m.group(3)) >= int(m.group(2)) and int(m.group(3)) - int(m.group(2)) < 200:
            out += [f"{m.group(1)}{n}" for n in range(int(m.group(2)), int(m.group(3)) + 1)]
        else:
            out.append(r)
    return out


def part(ix: Index, refs: Any = None, board: str | None = None, image: str | None = None) -> Answer:
    a = Answer("part", {"refs": refs, "board": board})
    wanted = expand_refs(refs)
    if not wanted:
        return a.miss("no reference was given")
    missing = []
    for r in wanted:
        b, ref = split_board(r, ix)
        found = False
        for bid in board_id(ix, b or board):
            f = ix.state.get(f"part:{bid}:{ref}")
            if f is None:
                f = next((g for g in ix.state.all(f"part:{bid}:{ref.upper()}")), None)
            if f is not None:
                found = True
                part_rows(ix, f, a)
        if not found:
            hits = [f for f in resolve(ix, ref) if f["kind"] == "part"]
            if hits and len(wanted) == 1:
                found = True
                for f in hits[:3]:
                    part_rows(ix, f, a)
        if not found:
            missing.append(ref)
    for ref in missing:
        held = [bid for bid in board_id(ix, board) if ix.state.primary and ix.state.primary.covered("part", f"board:{bid}")]
        if held:
            a.absent.append(f"part {ref} searched in full for " + ", ".join(f"board:{b}" for b in held) + ", none")
        else:
            a.part(f"{ref} is not a part the store holds, and no board's parts are marked complete")
    if missing and not a.rows and not a.absent:
        a.miss(f"no part {', '.join(missing)} on " + ", ".join(board_id(ix, board)))
    nets = [p["v"]["net"] for p in a.rows if isinstance(p, Mapping) and p["kind"] == "pad" and (p.get("v") or {}).get("net")]
    a.next = f'net("{nets[0]}")' if nets else None
    return a


def net_rows(ix: Index, nets: list[dict], image: str | None, a: Answer) -> None:
    for n in nets:
        w = walks.signal(ix, n, image)
        add_walk(ix, a, w)


def net(ix: Index, net: str = "", board: str | None = None, image: str | None = None) -> Answer:
    a = Answer("net", {"net": net, "board": board}, image=image)
    text = str(net or "").strip()
    if not text:
        return a.miss("no net was given")
    b, name = split_board(text, ix)
    bids = board_id(ix, b or board)
    m = PAD_TEXT.match(text)
    if m and not GLOB_CHARS.search(text):
        pads = [f for f in resolve(ix, text) if f["kind"] == "pad"]
        if pads:
            a.rows += pads
            nets = [ix.state.get(p["v"]["net"]) for p in pads if (p.get("v") or {}).get("net")]
            nets = [x for x in nets if x]
            if not nets:
                unmarked = [p for p in pads if not walks.marked_no_connect(p)]
                return a.part(f"{unmarked[0]['a']} is on no net") if unmarked else a
            net_rows(ix, nets, image, a)
            a.next = f'about("{nets[0]["a"]}", via="power")'
            return a
    if GLOB_CHARS.search(name):
        pat = name.lower()
        hits = [f for f in ix.by_kind("net") if f["a"].split(":")[1] in bids and fnmatch.fnmatchcase(str(f["v"].get("name", "")).lower(), pat)]
        if not hits:
            pads = [p for p in ix.by_kind("pad") if p["a"].split(":")[1] in bids and fnmatch.fnmatchcase(str(p["v"].get("name") or "").lower(), pat)]
            if pads:        # a signal the sheet names at the pin and not on the net
                a.rows += sorted(pads, key=lambda f: walks.natural(f["a"]))
                return a.part(f"no net matches {name!r}; these pads' names do")
            return a.miss(f"no net on {', '.join(bids)} matches {name!r}")
        for f in sorted(hits, key=lambda f: f["a"]):
            a.rows.append(f)
        for f in hits:
            pads = walks.pads_on_net(ix, f["a"])
            text = f"{len(pads)} pads: " + " ".join(tail(p["a"]).split(":", 1)[-1].replace(":", "-") for p in pads[:8])
            a.extra[id(f)] = (text, render.weakest(pads))
        a.next = f'net("{hits[0]["a"]}")'
        return a
    nets = [f for f in (ix.state.get(f"net:{bid}:{name}") for bid in bids) if f]
    if not nets:
        nets = [f for f in resolve(ix, text) if f["kind"] == "net" and f["a"].split(":")[1] in bids]
    if not nets:
        cands = [f for f in resolve(ix, text) if f["kind"] in ("pin", "pad", "part")]
        if cands:
            f = cands[0]
            if f["kind"] == "part":
                a = part(ix, [tail(f["a"]).split(":", 1)[1]], f["a"].split(":")[1], image)
            else:
                a.rows.append(f)
                add_walk(ix, a, walks.signal(ix, f, image))
            note = also(cands, f, a.rows)
            a.notes += [note] if note else []
            return a
        hits = [f for f in ix.by_kind("net") if name.lower() in str(f["v"].get("name", "")).lower()]
        if hits:
            a.rows += sorted(hits, key=lambda f: f["a"])
            return a.part(f"no net is named {name!r}; these nets contain it")
        return nothing("net", a.args, text, "net")
    net_rows(ix, nets, image, a)
    a.next = f'about("{nets[0]["a"]}", via="power")'
    return a


def pins_of_signal(ix: Index, signal: str, image: str | None) -> list[dict]:
    """The MCU pins a peripheral signal is on: where the image puts it, then where the chip can."""
    low = signal.lower()
    subjects = [u["v"].get("subject") for u in ix.by_kind("use")
                if u["v"].get("setting") == "signal" and str(u["v"].get("value", "")).lower() == low and visible(u, image)]
    subjects += [f["v"].get("pin") for f in ix.by_kind("pinfn") if str(f["v"].get("signal", "")).lower() == low]
    return [p for p in (ix.state.get(str(x)) for x in dict.fromkeys(subjects)) if p]


def pin(ix: Index, pin: str = "", image: str | None = None) -> Answer:
    a = Answer("pin", {"pin": pin}, image=image)
    text = str(pin or "").strip()
    if not text:
        return a.miss("no pin was given")
    pins = []
    for chip in ix.chips():
        f = ix.state.get(f"pin:{chip.split(':', 1)[1]}:{text}") or ix.state.get(f"pin:{chip.split(':', 1)[1]}:{text.upper()}")
        if f:
            pins.append(f)
    if not pins:
        if text.startswith("pin:") and ix.state.get(text):
            pins = [ix.state.get(text)]
    if not pins:
        pins = pins_of_signal(ix, text, image)
    if not pins:
        cands = [f for f in resolve(ix, text) if f["kind"] in ("net", "pad")]
        if cands:
            return net(ix, cands[0]["a"], None, image)
        return nothing("pin", a.args, text, "MCU pin or signal")
    for p in pins:
        a.rows.append(p)
        add_walk(ix, a, walks.signal(ix, p, image))
    a.next = f'about("{pins[0]["a"]}", via="irq")'
    return a


def node_rows(ix: Index, node: Mapping[str, Any], a: Answer) -> None:
    a.rows.append(node)
    for d in ix.referrers(node["a"], "premises", "dev"):
        a.rows += [d, *ix.referrers(d["a"], "dev", "rep")]
    for p in sorted(ix.referrers(node["a"], "node", "prop"), key=lambda f: f["a"]):
        a.rows.append(p)


def periph_rows(ix: Index, periph: Mapping[str, Any], image: str | None, a: Answer) -> None:
    a.rows.append(periph)
    a.rows += walks.uses_of(ix, periph["a"], image)
    for g in ix.referrers(periph["a"], "periph", "gate"):
        a.rows.append(g)
    for q in ix.referrers(periph["a"], "periphs", "irq"):
        a.rows.append(q)
        a.rows += walks.uses_of(ix, q["a"], image)
    a.rows += walks.signal_uses(ix, periph["a"], image)


def fw(ix: Index, name: Any = None, image: str | None = None) -> Answer:
    a = Answer("fw", {"name": name}, image=image)
    names = name if isinstance(name, list) else [x for x in re.split(r"[\s,]+", str(name or "")) if x]
    if not names:
        return a.miss("no name was given")
    if not fw_guard(ix, a):
        return a
    misses = []
    for n in names:
        n = str(n).strip()
        got = False
        sym = n if n.startswith("CONFIG_") else f"CONFIG_{n}"
        if GLOB_CHARS.search(n):
            pat = sym.lower()
            hits = [f for f in ix.by_kind("sym") if fnmatch.fnmatchcase(str(f["v"].get("name", "")).lower(), pat) and visible(f, image)]
            a.rows += sorted(hits, key=lambda f: f["a"])
            got = bool(hits)
        if not got:
            hits = [f for f in ix.by_kind("sym") if f["v"].get("name") == sym and visible(f, image)]
            if hits:
                a.rows += hits
                got = True
        if not got and n.startswith("/"):
            hits = [f for f in ix.by_kind("node") if f["v"].get("path") == n and visible(f, image)]
            for f in hits:
                node_rows(ix, f, a)
            got = bool(hits)
        if not got and "," in n:
            hits = [f for f in ix.by_kind("node") if n in (f["v"].get("compatible") or []) and visible(f, image)]
            for f in hits:
                node_rows(ix, f, a)
            got = bool(hits)
        if not got:
            labelled = [f for f in ix.by_kind("node") if n in (f["v"].get("labels") or []) and visible(f, image)]
            for f in labelled:
                node_rows(ix, f, a)
            got = bool(labelled)
        if not got:
            for chip in ix.chips():
                pf = ix.state.get(f"periph:{chip.split(':', 1)[1]}:{n.upper()}")
                if pf:
                    periph_rows(ix, pf, image, a)
                    got = True
        if not got:
            cands = [f for f in resolve(ix, n, image) if f["kind"] in ("node", "prop", "sym", "dev", "idiom", "use")]
            for f in cands[:3]:
                if f["kind"] == "node":
                    node_rows(ix, f, a)
                else:
                    a.rows.append(f)
            got = bool(cands)
        if not got:
            misses.append(n)
    if misses:
        held = [i for i in ix.state.image_ids() if image in (None, i)]
        for n in misses:
            if any(ix.state.primary and s.covered("sym", i) for s in ix.state.stores for i in held) and not n.startswith("/"):
                a.absent.append(f"sym CONFIG_{n.removeprefix('CONFIG_')} searched in full for " + ", ".join(held) + ", none")
        if not a.rows and not a.absent:
            return a.miss(f"the image's configuration names none of {', '.join(misses)}")
        if not a.absent:
            a.part(f"not found: {', '.join(misses)}")
    a.next = 'findings("' + names[0] + '")'
    return a


def statements(ix: Index, symb: str, image: str | None) -> list[dict]:
    rows = [f for f in ix.referrers(symb, "in") + ix.referrers(symb, "caller") if f["kind"] in STATEMENT_KINDS and visible(f, image)]
    seen, out = set(), []
    for f in sorted(rows, key=lambda f: ((f.get("v") or {}).get("seq") if (f.get("v") or {}).get("seq") is not None else 10 ** 6, f["a"])):
        if id(f) not in seen:
            seen.add(id(f))
            out.append(f)
    return out


def code(ix: Index, symbol: str = "", image: str | None = None) -> Answer:
    a = Answer("code", {"symbol": symbol}, image=image)
    text = str(symbol or "").strip()
    if not text:
        return a.miss("no symbol was given")
    if not fw_guard(ix, a):
        return a
    found = False
    for img in ix.state.image_ids():
        if image not in (None, img):
            continue
        slug = img.split(":", 1)[1]
        for kind in ("symb", "const"):
            f = ix.state.get(f"{kind}:{slug}:{text}")
            if f:
                found = True
                a.rows.append(f)
                if kind == "symb":
                    a.rows += statements(ix, f["a"], image)
        u = ix.state.get(f"unit:{slug}:{text}")
        if u:
            found = True
            a.rows.append(u)
            a.rows += sorted(ix.referrers(u["a"], "unit", "symb"), key=lambda f: f["a"])
    if not found:
        cands = [f for f in resolve(ix, text, image) if f["kind"] in ("symb", "const", "unit", "assign", "call", "regop", "guard", "link")]
        for f in cands[:3]:
            a.rows.append(f)
            if f["kind"] == "symb":
                a.rows += statements(ix, f["a"], image)
        found = bool(cands)
    if not found:
        held = [i for i in ix.state.image_ids() if image in (None, i)]
        for kind in ("symb", "call"):
            full = [i for i in held if any(s.covered(kind, i) for s in ix.state.stores)]
            if full:
                a.absent.append(f"{kind} {text} searched in full for " + ", ".join(full) + ", none")
        if a.absent:
            return a
        return nothing("code", a.args, text, "C symbol")
    a.next = f'search("{text}", plane="code")'
    return a


def register(ix: Index, name: str = "", image: str | None = None) -> Answer:
    a = Answer("register", {"name": name}, image=image)
    text = str(name or "").strip()
    if not text:
        return a.miss("no register was given")
    words = text.replace(".", " ").split() if not REG_TEXT.match(text) or ix.type_of(text.split(".")[0]) else []
    if len(words) >= 2 and ix.type_of(words[0]):
        ty = ix.type_of(words[0])
        want = "_".join(words[1:]).lower()
        hits = [f for f in ix.referrers(ty, "of", "treg") if str(f["v"].get("name", "")).lower() in (want, " ".join(words[1:]).lower())]
        if not hits:
            hits = [f for f in ix.referrers(ty, "of", "treg") if want in str(f["v"].get("name", "")).lower()
                    or want in " ".join((f["v"].get("fields") or {}).keys()).lower()]
        if hits:
            a.rows += hits[:6]
            a.next = f'search("{words[0]} {" ".join(words[1:])}")'
            return a
        return a.miss(f"no register {' '.join(words[1:])!r} of {ty} is held")
    m = REG_TEXT.match(text)
    regs, fields = [], []
    if m:
        for chip in ix.chips():
            c = chip.split(":", 1)[1]
            if m.group(3):
                f = ix.state.get(f"field:{c}:{m.group(1).upper()}:{m.group(2).upper()}:{m.group(3).upper()}")
                if f:
                    fields.append(f)
            r = ix.state.get(f"reg:{c}:{m.group(1).upper()}:{m.group(2).upper()}")
            if r and not m.group(3):
                regs.append(r)
    if not regs and not fields:
        for chip in ix.chips():
            pf = ix.state.get(f"periph:{chip.split(':', 1)[1]}:{text.upper()}")
            if pf:
                a.rows.append(pf)
                a.rows += sorted(ix.referrers(pf["a"], "periph", "reg"), key=lambda f: f["a"])
                return a
        cands = [f for f in resolve(ix, text) if f["kind"] in ("reg", "field", "treg")]
        regs = [f for f in cands if f["kind"] == "reg"][:2]
        fields = [f for f in cands if f["kind"] == "field"][:2]
        a.rows += [f for f in cands if f["kind"] == "treg"][:4]
    for r in regs:
        a.rows.append(r)
        flds = sorted(ix.referrers(r["a"], "reg", "field"), key=lambda f: -int((f.get("v") or {}).get("lsb") or 0))
        a.rows += flds
        ops = [o for o in ix.referrers(r["a"], "reg", "regop") if visible(o, image)]
        for fl in flds:
            ops += [o for o in ix.referrers(fl["a"], "field", "regop") if visible(o, image)]
            a.rows += ix.referrers(fl["a"], "field", "gate")
        a.rows += ops
        if not ops and ix.state.matched:
            a.absent.append(f"regop on {r['a']} searched in the image's code facts, none")
    for fl in fields:
        a.rows.append(fl)
        a.rows += [o for o in ix.referrers(fl["a"], "field", "regop") if visible(o, image)]
        a.rows += ix.referrers(fl["a"], "field", "gate")
    if not a.rows:
        return nothing("register", a.args, text, "register")
    a.rows = list({id(f): f for f in a.rows}.values())
    return a


def score(words: list[str], text: str) -> float:
    low = text.lower()
    return sum(1.0 for w in words if w in low) + sum(0.5 for w in words if re.search(r"\b" + re.escape(w) + r"\b", low))


def doc_facts(ix: Index, target: str | None) -> list[dict]:
    if target is None:
        return [f for k in DOC_KINDS for f in ix.by_kind(k)]
    if target == "product":
        return list(ix.by_kind("req")) + list(ix.by_kind("feat")) + list(ix.by_kind("mode")) + list(ix.by_kind("ifc"))
    rows = [f for f in ix.referrers(target, "of") if f["kind"] in DOC_KINDS + ("formula",)]
    rows += [f for f in ix.referrers(target, "about") if f["kind"] in ("says", "note", "req")]
    if target.startswith("chip:"):
        rows += ix.referrers(target, "chip", "trait")
    return rows


def doc(ix: Index, part: str | None = None, query: str | None = None, kind: str | None = None, page: int | None = None) -> Answer:
    a = Answer("doc", {"part": part, "query": query, "kind": kind})
    target = None
    p = str(part or "").strip()
    if p:
        if p.lower() in ("product", "prd", "requirements"):
            target = "product"
        else:
            target = ix.type_of(p)
            if target is None:
                for f in resolve(ix, p):
                    if f["kind"] == "part" and walks.type_of_part(ix, f):
                        target = walks.type_of_part(ix, f)
                        break
                    if f["kind"] in ("type", "chip"):
                        target = f["a"]
                        break
            if target is None:
                low = p.lower().split("@")[0]
                chips = [c for c in ix.chips() if low in c.lower()]
                stds = [f for f in ix.by_kind("std") if low in str((f.get("v") or {}).get("standard", "")).lower() or low in f["a"].lower()]
                if chips:
                    target = chips[0]
                elif stds:
                    rows = stds
                    target = "std"
    if p and target is None:
        a.miss(f"no document of {p!r} is held")
        a.next = f'search("{p}")'
        return a
    rows = [f for f in ix.by_kind("std") if p.lower().split("@")[0] in (str((f.get("v") or {}).get("standard", "")) + f["a"]).lower()] \
        if target == "std" else doc_facts(ix, target)
    if kind:
        rows = [f for f in rows if f["kind"] == kind]
    q = str(query or "").strip()
    pm = PAGE_TEXT.match(q) if q else None
    if page is not None or pm:
        n = int(page if page is not None else pm.group(1))
        rows = [f for f in rows if any(c.get("page") == n for c in f.get("cites") or [])]
        q = ""
    words = [w.lower() for w in WORD.findall(q)]
    if words:
        scored = [(score(words, " ".join(str(x) for x in walk_text(f))), f) for f in rows]
        scored = [(s, f) for s, f in scored if s > 0]
        scored.sort(key=lambda sf: (-sf[0], kind_rank(sf[1]["kind"]), sf[1]["a"]))
        rows = [f for _, f in scored]
    else:
        rows = sorted(rows, key=lambda f: (DOC_KINDS.index(f["kind"]) if f["kind"] in DOC_KINDS else 99, f["a"]))
    if target and target.startswith("type:") and ix.state.get(target) and not words:
        rows.insert(0, ix.state.get(target))
    if not rows:
        what = f"{kind or 'fact'}s of {target or 'any document'}" + (f" about {q!r}" if q else "")
        a.miss(f"no {what} are held")
        a.next = f'search("{q or p}")'
        return a
    a.rows = rows
    a.next = f'findings("{p}")' if p else None
    return a


def walk_text(f: Mapping[str, Any]) -> list[str]:
    from .view import walk_strings
    return [f["a"]] + [s for _, s in walk_strings(f.get("v") or {})]


def search(ix: Index, text: str = "", plane: str | None = None, image: str | None = None) -> Answer:
    a = Answer("search", {"text": text, "plane": plane}, image=image)
    t = str(text or "").strip()
    if not t:
        return a.miss("no text was given")
    words = t.split()
    if plane in (None, "knowledge") and words:
        ty = ix.type_of(words[0])
        if ty and (len(words) > 1 or ix.state.get(ty)):
            d = doc(ix, words[0], " ".join(words[1:]) or None)
            d.tool, d.args = "search", a.args
            if d.rows:
                return d
    try:
        rx = re.compile(t, re.I)
    except re.error:
        rx = re.compile(re.escape(t), re.I)
    low = t.lower()
    hits = []
    for f, hay in ix.text:
        if plane and f["plane"] != plane:
            continue
        if not visible(f, image):
            continue
        if rx.search(hay):
            exact = low in {n.lower() for n in ix.names_for(f)}
            symbol = low in ADDRESS_PARTS.split(f["a"].lower())     # a datasheet's symbol stands inside its row's address: `ec.fADC.range1`
            hits.append((0 if exact else 1 if symbol else 2, kind_rank(f["kind"]), f["a"], f))
            if len(hits) > SEARCH_HITS * 5:
                break
    if not hits and len(words) > 1:
        ws = [w.lower() for w in WORD.findall(t)]
        for f, hay in ix.text:
            if plane and f["plane"] != plane:
                continue
            s = score(ws, hay)
            if s >= max(1.5, len(ws) * 0.75):
                hits.append((-s, kind_rank(f["kind"]), f["a"], f))
    hits.sort(key=lambda h: h[:3])
    a.rows = [h[3] for h in hits[:SEARCH_HITS]]
    if len(hits) > SEARCH_HITS:
        a.notes.append(f"only the first {SEARCH_HITS} hits are listed: narrow the text or name a plane")
    if not a.rows:
        where = f"the {plane} plane" if plane else "every plane"
        return a.miss(f"nothing in {where} matches {t!r}")
    a.next = f'about("{a.rows[0]["a"]}")'
    return a


def summary(ix: Index, a: Answer) -> Answer:
    a.rows += list(ix.by_kind("board")) + list(ix.by_kind("chip")) + list(ix.by_kind("type"))
    imgs = ", ".join(ix.state.image_ids()) or "none at HEAD"
    a.rows.append(f"images: {imgs}")
    a.next = 'search("<words>")'
    return a


def related(ix: Index, f: Mapping[str, Any], image: str | None) -> list[dict]:
    rows = [g for g in ix.referrers(f["a"]) if visible(g, image)]
    rows.sort(key=lambda g: (kind_rank(g["kind"]), g["a"]))
    return rows[:RELATED_ROWS]


def about(ix: Index, thing: str = "", via: str | None = None, image: str | None = None) -> Answer:
    a = Answer("about", {"thing": thing, "via": via}, image=image)
    t = str(thing or "").strip()
    if not t:
        return summary(ix, a)
    if t.startswith("finding:"):
        found = findings(ix, t, image)
        found.tool, found.args = "about", a.args
        return found
    cands = resolve(ix, t, image)
    if not cands or cands[0]["kind"] == "pinfn" and not is_address(t):
        named = pins_of_signal(ix, t, image)      # a peripheral signal no net is named after
        cands = named or cands
    if not cands:
        return nothing("about", a.args, t)
    f = cands[0]
    via = walks.VIA_ALIASES.get(str(via or "").lower(), str(via or "").lower()) or None
    if via:
        if via not in walks.WALKS:
            return a.miss(f"no walk named {via!r}; walks are {', '.join(walks.WALK_NAMES)}")
        a.rows.append(f)
        add_walk(ix, a, walks.WALKS[via](ix, f, image))
    else:
        k = f["kind"]
        if k == "part":
            sub = part(ix, [tail(f["a"]).split(":", 1)[1]], f["a"].split(":")[1], image)
            sub.tool, sub.args = "about", a.args
            a = sub
        elif k in ("pad", "net"):
            a.rows.append(f)
            add_walk(ix, a, walks.signal(ix, f, image))
        elif k == "pin":
            sub = pin(ix, f["a"], image)
            sub.tool, sub.args = "about", a.args
            a = sub
        elif k in ("reg", "field", "treg"):
            sub = register(ix, t if k != "treg" else f["a"], image) if k != "treg" else Answer("about", a.args, rows=[f])
            if k != "treg":
                sub.tool, sub.args = "about", a.args
            a = sub
        elif k == "periph":
            periph_rows(ix, f, image, a)
            dw = walks.default_walk(ix, f)
            if dw:
                add_walk(ix, a, walks.WALKS[dw](ix, f, image))
        elif k == "node":
            node_rows(ix, f, a)
            dw = walks.default_walk(ix, f)
            if dw == "bus":
                add_walk(ix, a, walks.WALKS[dw](ix, f, image))
        elif k == "symb":
            a.rows.append(f)
            a.rows += statements(ix, f["a"], image)
        elif k == "type":
            a.rows.append(f)
            parts = [g for g in ix.referrers(f["a"], "type", "part")]
            a.rows += parts
            facts = doc_facts(ix, f["a"])
            counts: dict[str, int] = {}
            for g in facts:
                counts[g["kind"]] = counts.get(g["kind"], 0) + 1
            a.rows.append("held: " + ", ".join(f"{n} {k2}" for k2, n in sorted(counts.items())))
            a.rows += sorted(facts, key=lambda g: (DOC_KINDS.index(g["kind"]) if g["kind"] in DOC_KINDS else 99, g["a"]))
            a.next = f'search("{tail(f["a"])} <words>")'
        elif k in ("clk", "irq", "dev"):
            a.rows.append(f)
            dw = walks.default_walk(ix, f) or ("clock" if k == "clk" else "irq" if k == "irq" else None)
            if dw:
                add_walk(ix, a, walks.WALKS[dw](ix, f, image))
            a.rows += [g for g in related(ix, f, image) if g not in a.rows]
        else:
            a.rows.append(f)
            for p in f.get("premises") or []:
                if ix.state.get(p):
                    a.rows.append(ix.state.get(p))
            a.rows += [g for g in related(ix, f, image) if g not in a.rows]
    walk_under(ix, a, image)
    if not via and not any(w.name == walks.RELATIONS for w in a.walks):
        add_relations(ix, a, f, image)
    note = also(cands, f, a.rows)
    if note:
        a.notes.append(note)
    if a.next is None:
        dw = walks.default_walk(ix, f)
        a.next = f'about("{f["a"]}", via="{dw}")' if dw in walks.WALK_NAMES and not via else f'findings("{f["a"]}")'
    if f["kind"] in FIRMWARE_KINDS and not ix.state.matched:
        a.part("no store at HEAD; this firmware fact is not served")
    return a


LOOKUPS: dict[str, Callable[..., Answer]] = {"about": about, "net": net, "fw": fw, "code": code, "search": search, "findings": findings}
