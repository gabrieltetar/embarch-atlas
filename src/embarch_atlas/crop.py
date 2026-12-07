"""The card's picture (DESIGN.md "The card"): one small self-contained SVG cut from positions `graph.json` already holds
(part centres, symbol pins, footprints), moved by one scale and one offset. The crop computes no layout and draws a
closed list of tokens; it holds only plain shape and text elements, every string escaped, so a page can show it as an
inert image from a `data:` address."""
from __future__ import annotations

import math
from typing import Any

W, H = 320.0, 200.0
PAD = 14.0
MAX_PARTS = 12
MAX_BYTES = 16384
CHIP_H = 12.0
INSET_W, INSET_H = 56.0, 34.0
TOKENS = ("box", "two-pin", "tp-dot", "net-label", "stub", "group-outline", "edge-chip", "focus-ring", "mark-ring",
          "locator", "board-inset", "hatch")
ELEMENTS = ("svg", "g", "rect", "circle", "line", "path", "text", "tspan", "defs", "pattern")
PALETTES = {
    "dark": {"bg": "#1e1f22", "ink": "#d4d4d4", "dim": "#8b8b8b", "line": "#6a9955", "group": "#3a3d41", "focus": "#e5c07b",
             "mark": "#61afef", "chip": "#2c313a", "flight": "#c678dd", "board": "#2d4a3e"},
    "light": {"bg": "#ffffff", "ink": "#1f1f1f", "dim": "#6e6e6e", "line": "#2e7d32", "group": "#e3e6ea", "focus": "#b8860b",
              "mark": "#1565c0", "chip": "#eef1f5", "flight": "#8e24aa", "board": "#d7eadf"},
}


def esc(s: Any) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("'", "&#39;"))


def f1(x: float) -> str:
    s = f"{x:.1f}"
    return s[:-2] if s.endswith(".0") else s


class Frame:
    def __init__(self, box: tuple[float, float, float, float]):
        x0, y0, x1, y1 = box
        bw, bh = max(x1 - x0, 1.0), max(y1 - y0, 1.0)
        self.s = min((W - 2 * PAD) / bw, (H - 2 * PAD - CHIP_H) / bh)
        self.x0, self.y0 = x0, y0
        self.ox = PAD + ((W - 2 * PAD) - bw * self.s) / 2
        self.oy = PAD + ((H - 2 * PAD - CHIP_H) - bh * self.s) / 2

    def p(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.x0) * self.s + self.ox, (y - self.y0) * self.s + self.oy

    def view(self) -> dict:
        return {"scale": round(self.s, 6), "x0": self.x0, "y0": self.y0, "ox": round(self.ox, 4), "oy": round(self.oy, 4)}


def _part_box(n: dict) -> tuple[float, float, float, float]:
    sym = n.get("sym") or {}
    w, h = float(sym.get("w") or 10), float(sym.get("h") or 10)
    xs = [n["x"] - w / 2, n["x"] + w / 2] + [n["x"] + p["x"] for p in sym.get("pins") or []]
    ys = [n["y"] - h / 2, n["y"] + h / 2] + [n["y"] + p["y"] for p in sym.get("pins") or []]
    return min(xs), min(ys), max(xs), max(ys)


def _union(boxes: list[tuple]) -> tuple[float, float, float, float]:
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def _fp_box(f: dict) -> tuple[float, float, float, float]:
    return f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]


def _parts_of(v, ids: list[str]) -> list[dict]:
    return [v.nodes[i] for i in ids if i in v.nodes and v.nodes[i].get("x") is not None and v.nodes[i].get("kind") == "part"]


def select(v, card: dict) -> dict:
    addr, kind = card["address"], card["kind"]
    focus_net = ((card.get("probe") or {}).get("net") or {}).get("id")
    sel: dict[str, Any] = {"parts": [], "focus": [], "marks": list(card.get("marks") or []), "group": None, "nets": set(),
                           "chips": [], "blocks": [], "tile": None}
    if kind == "problem":
        p = v.problems.get(addr[5:]) or {}
        marks = [m for m in p.get("marks") or [] if m in v.nodes or m in v.groups or m in v.features]
        if marks:
            sub = dict(card, address=marks[0], kind="part" if marks[0].startswith("hw:") else
                       "group" if marks[0].startswith("grp:") else "feature" if marks[0].startswith("feat:") else "other")
            sel = select(v, sub)
            sel["marks"] += marks[1:]
        return sel
    if kind == "part":
        n = v.nodes[addr]
        sel["focus"] = [addr]
        sel["group"] = n.get("group")
        nets = [k for k in _nets(n) if not (v.nets.get(k) or {}).get("ground") and not (v.nets.get(k) or {}).get("rail")]
        sel["nets"] = set(nets[:2])
        mates = []
        for k in nets[:3]:
            for p in (v.nets.get(k) or {}).get("pins") or []:
                ref = p.rpartition("-")[0]
                pid = f"hw:{n['board']}:{ref}"
                m = v.nodes.get(pid)
                if m and pid != addr and (not sel["group"] or m.get("group") == sel["group"]):
                    mates.append(pid)
        mates = sorted(set(mates), key=lambda i: math.dist((n["x"], n["y"]), (v.nodes[i]["x"], v.nodes[i]["y"])))
        sel["parts"] = [addr] + mates[:MAX_PARTS - 1]
        sel["chips"] = _chips(v, sel["group"], sel["nets"])
    elif kind == "net":
        key = addr[4:]
        net = v.nets.get(key) or {}
        board = net.get("board")
        ids = sorted({f"hw:{board}:{p.rpartition('-')[0]}" for p in net.get("pins") or []})
        sel["parts"] = ids[:MAX_PARTS]
        sel["focus"] = []
        sel["nets"] = {key}
        sel["group"] = net.get("group") or ((net.get("groups") or [None])[0])
        sel["chips"] = [{"text": f"→ {v.groups[g].get('name') or g}", "to": g} for g in net.get("groups") or []
                        if g != sel["group"] and g in v.groups][:4]
    elif kind == "group":
        g = v.groups[addr]
        sel["group"] = addr
        sel["focus"] = []
        ids = [m.get("id") or f"hw:{g['board']}:{m['ref']}" for m in g.get("members") or [] if not m.get("missing")]
        sel["parts"] = ids
        sel["chips"] = _chips(v, addr, {p["net"][4:] for p in g.get("ports") or [] if p.get("dir") != "power"})
    elif kind == "feature":
        sel["tile"] = addr
        sel["blocks"] = [f for f in v.fps.values() if f.get("parent") == addr]
    elif kind in ("peripheral", "mcu-pin", "devicetree"):
        node = v.nodes.get(addr)
        fp = v.fps.get(addr)
        if fp:
            sel["blocks"] = [fp]
            sel["focus"] = [addr]
        elif node and node.get("x") is not None:
            sel["focus"] = [addr]
            sel["parts"] = []
            sel["point"] = (node["x"], node["y"], node.get("label") or addr)
        reach = ((card.get("probe") or {}).get("net") or {}).get("id")
        if reach:
            net = v.nets.get(reach[4:]) or {}
            if net.get("groups"):
                sel["group"] = net["groups"][0]
    sel["focus_net"] = focus_net
    return sel


def _nets(n: dict) -> list[str]:
    out = []
    for p in (n.get("sym") or {}).get("pins") or []:
        if p.get("net") and p["net"] not in out:
            out.append(p["net"])
    return out


def _chips(v, gid: str | None, nets: set[str]) -> list[dict]:
    if not gid or gid not in v.groups:
        return []
    out = []
    for port in v.groups[gid].get("ports") or []:
        if port["net"][4:] not in nets:
            continue
        for to in port.get("to") or []:
            if to.startswith("pin:"):
                n = v.nodes.get(to) or {}
                out.append({"text": f"→ {n.get('label') or to[4:]}" + (f" · {n['sub']}" if n.get("sub") else ""), "to": to})
            elif to in v.groups:
                out.append({"text": f"→ {v.groups[to].get('name') or to}", "to": to})
    seen, uniq = set(), []
    for c in out:
        if c["text"] not in seen:
            seen.add(c["text"])
            uniq.append(c)
    return uniq[:4]


def crop(v, card: dict, theme: str = "dark") -> tuple[str | None, dict | None]:
    pal = PALETTES.get(theme, PALETTES["dark"])
    sel = select(v, card)
    parts = _parts_of(v, sel["parts"])
    boxes = [_part_box(n) for n in parts]
    gfp = v.fps.get(sel["group"]) if sel.get("group") else None
    tile = v.fps.get(sel["tile"]) if sel.get("tile") else None
    if tile:
        boxes.append(_fp_box(tile))
    for b in sel["blocks"]:
        boxes.append(_fp_box(b))
    if sel.get("point"):
        x, y, _l = sel["point"]
        boxes.append((x - 20, y - 12, x + 20, y + 12))
    if not boxes and gfp:
        boxes.append(_fp_box(gfp))
    if not boxes:
        return None, None
    fr = Frame(_union(boxes))
    used: list[str] = []
    out: list[str] = []

    def use(tok: str) -> None:
        if tok not in used:
            used.append(tok)

    if gfp and not tile and len(parts) > 1:
        x0, y0 = fr.p(gfp["x"], gfp["y"])
        x1, y1 = fr.p(gfp["x"] + gfp["w"], gfp["y"] + gfp["h"])
        x0, y0, x1, y1 = max(x0, 1), max(y0, 1), min(x1, W - 1), min(y1, H - CHIP_H - 1)
        if x1 > x0 and y1 > y0:
            name = (v.groups.get(sel["group"]) or {}).get("name") or ""
            out.append(f'<rect x="{f1(x0)}" y="{f1(y0)}" width="{f1(x1 - x0)}" height="{f1(y1 - y0)}" rx="4" fill="none" '
                       f'stroke="{pal["group"]}" stroke-width="1.5"/>')
            out.append(f'<text x="{f1(x0 + 4)}" y="{f1(y0 + 10)}" font-size="8" fill="{pal["dim"]}">{esc(name[:40])}</text>')
            use("group-outline")
    if tile:
        x0, y0 = fr.p(tile["x"], tile["y"])
        x1, y1 = fr.p(tile["x"] + tile["w"], tile["y"] + tile["h"])
        name = (v.features.get(sel["tile"]) or {}).get("name") or sel["tile"]
        out.append(f'<rect x="{f1(x0)}" y="{f1(y0)}" width="{f1(x1 - x0)}" height="{f1(y1 - y0)}" rx="6" fill="none" '
                   f'stroke="{pal["focus"]}" stroke-width="2"/>')
        out.append(f'<text x="{f1(x0 + 5)}" y="{f1(y0 + 12)}" font-size="10" fill="{pal["ink"]}">{esc(name[:40])}</text>')
        use("group-outline")
    for b in sel["blocks"]:
        x0, y0 = fr.p(b["x"], b["y"])
        x1, y1 = fr.p(b["x"] + b["w"], b["y"] + b["h"])
        label = (v.groups.get(b["id"]) or {}).get("name") or (v.nodes.get(b.get("of") or b["id"]) or {}).get("label") or b["id"].split(":")[-1]
        out.append(f'<g data-id="{esc(b["id"])}"><rect x="{f1(x0)}" y="{f1(y0)}" width="{f1(max(x1 - x0, 2))}" height="{f1(max(y1 - y0, 2))}" '
                   f'rx="3" fill="{pal["chip"]}" stroke="{pal["dim"]}"/>'
                   f'<text x="{f1(x0 + 3)}" y="{f1(y0 + 9)}" font-size="7" fill="{pal["ink"]}">{esc(label[:28])}</text></g>')
        use("box")
        if b["id"] in sel["focus"]:
            out.append(f'<rect x="{f1(x0 - 3)}" y="{f1(y0 - 3)}" width="{f1(x1 - x0 + 6)}" height="{f1(y1 - y0 + 6)}" rx="4" '
                       f'fill="none" stroke="{pal["focus"]}" stroke-width="2"/>')
            use("focus-ring")
    nets = {k for k in sel["nets"]}
    for n in parts:
        out.append(_symbol(n, fr, pal, nets, use))
        cx, cy = fr.p(n["x"], n["y"])
        if n["id"] in sel["focus"] or n["id"] in sel["marks"]:
            sym = n.get("sym") or {}
            r = max(float(sym.get("w") or 8), float(sym.get("h") or 8)) * fr.s / 2 + 5
            color = pal["focus"] if n["id"] in sel["focus"] else pal["mark"]
            out.append(f'<circle cx="{f1(cx)}" cy="{f1(cy)}" r="{f1(min(r, 40))}" fill="none" stroke="{color}" stroke-width="2"/>')
            use("focus-ring" if n["id"] in sel["focus"] else "mark-ring")
    if sel.get("point"):
        x, y, label = sel["point"]
        cx, cy = fr.p(x, y)
        out.append(f'<g data-id="{esc(card["address"])}" transform="translate({f1(cx)},{f1(cy)})"><circle r="5" fill="{pal["focus"]}"/>'
                   f'<text x="8" y="3" font-size="9" fill="{pal["ink"]}">{esc(label)}</text></g>')
        use("focus-ring")
    cx = 4.0
    for c in sel["chips"]:
        text = c["text"][:34]
        w = 6 + len(text) * 4.6
        if cx + w > W - INSET_W - 8:
            break
        out.append(f'<g><rect x="{f1(cx)}" y="{f1(H - CHIP_H - 3)}" width="{f1(w)}" height="{f1(CHIP_H)}" rx="3" fill="{pal["chip"]}" '
                   f'stroke="{pal["line"]}"/><text x="{f1(cx + 3)}" y="{f1(H - 6)}" font-size="8" fill="{pal["ink"]}">{esc(text)}</text></g>')
        cx += w + 4
        use("edge-chip")
    out.append(_locator(v, sel, pal, use))
    inset = _board_inset(card, pal, use)
    if inset:
        out.append(inset)
    body = "".join(x for x in out if x)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(W)}" height="{int(H)}" viewBox="0 0 {int(W)} {int(H)}" '
           f'font-family="sans-serif"><rect width="{int(W)}" height="{int(H)}" fill="{pal["bg"]}"/>{body}</svg>')
    if len(svg.encode()) > MAX_BYTES:
        svg = svg[:0]
        return None, {"w": W, "h": H, "tokens": [], "dropped": "over the size cap", **fr.view()}
    return svg, {"w": int(W), "h": int(H), "tokens": used, **fr.view()}


def _symbol(n: dict, fr: Frame, pal: dict, nets: set[str], use) -> str:
    sym = n.get("sym") or {}
    kind = n.get("sym_kind") or "ic"
    cx, cy = fr.p(n["x"], n["y"])
    w, h = float(sym.get("w") or 8) * fr.s, float(sym.get("h") or 8) * fr.s
    parts = [f'<g data-id="{esc(n["id"])}" transform="translate({f1(cx)},{f1(cy)})">']
    if kind == "testpoint":
        parts.append(f'<circle r="{f1(max(2.5, min(w, h) / 2))}" fill="{pal["focus"]}"/>')
        use("tp-dot")
    elif kind in ("ic", "connector") or len(sym.get("pins") or []) > 2:
        parts.append(f'<rect x="{f1(-w / 2)}" y="{f1(-h / 2)}" width="{f1(w)}" height="{f1(h)}" fill="{pal["chip"]}" stroke="{pal["ink"]}"/>')
        use("box")
    else:
        parts.append(f'<rect x="{f1(-w / 2)}" y="{f1(-h / 2)}" width="{f1(max(w, 3))}" height="{f1(max(h, 3))}" rx="1" fill="none" stroke="{pal["ink"]}"/>')
        use("two-pin")
    for p in sym.get("pins") or []:
        px, py = p["x"] * fr.s, p["y"] * fr.s
        ex, ey = _edge(px, py, w, h, p.get("s"))
        if (abs(px - ex) + abs(py - ey)) > 0.5:
            parts.append(f'<line x1="{f1(ex)}" y1="{f1(ey)}" x2="{f1(px)}" y2="{f1(py)}" stroke="{pal["line"]}"/>')
            use("stub")
        if p.get("net") in nets:
            anchor = "end" if p.get("s") == "l" else "start"
            dx = -2 if anchor == "end" else 2
            parts.append(f'<text x="{f1(px + dx)}" y="{f1(py - 2)}" font-size="7" text-anchor="{anchor}" fill="{pal["line"]}">'
                         f'{esc(p["net"].split(":", 1)[-1][:24])}</text>')
            use("net-label")
    ref = n.get("ref") or ""
    parts.append(f'<text x="{f1(w / 2 + 2)}" y="{f1(-h / 2 - 1)}" font-size="8" fill="{pal["ink"]}">{esc(ref)}</text>')
    parts.append("</g>")
    return "".join(parts)


def _edge(px: float, py: float, w: float, h: float, side: str | None) -> tuple[float, float]:
    if side == "l":
        return -w / 2, py
    if side == "r":
        return w / 2, py
    if side == "t":
        return px, -h / 2
    if side == "b":
        return px, h / 2
    return px, py


def _locator(v, sel: dict, pal: dict, use) -> str:
    m = v.g.get("map") or {}
    mw, mh = float(m.get("w") or 0), float(m.get("h") or 0)
    if mw <= 0 or mh <= 0:
        return ""
    s = min(INSET_W / mw, INSET_H / mh)
    x0, y0 = W - INSET_W - 4, 4.0
    target = None
    for i in sel["focus"] + sel["parts"]:
        n = v.nodes.get(i)
        if n and n.get("x") is not None:
            target = (n["x"], n["y"])
            break
    if target is None:
        f = v.fps.get(sel.get("tile") or sel.get("group") or "")
        if f:
            target = (f["x"] + f["w"] / 2, f["y"] + f["h"] / 2)
    if target is None:
        return ""
    use("locator")
    return (f'<g><rect x="{f1(x0)}" y="{f1(y0)}" width="{f1(mw * s)}" height="{f1(mh * s)}" fill="none" stroke="{pal["dim"]}"/>'
            f'<circle cx="{f1(x0 + target[0] * s)}" cy="{f1(y0 + target[1] * s)}" r="2" fill="{pal["focus"]}"/></g>')


def _board_inset(card: dict, pal: dict, use) -> str:
    pl = ((card.get("probe") or {}).get("placement") or {})
    box = pl.get("outline")
    if not pl.get("side") or not box:
        return ""
    bw, bh = max(box[2] - box[0], 1e-6), max(box[3] - box[1], 1e-6)
    s = min(INSET_W / bw, INSET_H / bh)
    x0, y0 = W - INSET_W - 4, 4.0 + INSET_H + 6
    px = x0 + (pl["x_mm"] - box[0]) * s
    py = y0 + (box[3] - pl["y_mm"]) * s
    use("board-inset")
    return (f'<g><rect x="{f1(x0)}" y="{f1(y0)}" width="{f1(bw * s)}" height="{f1(bh * s)}" rx="2" fill="{pal["board"]}" stroke="{pal["dim"]}"/>'
            f'<circle cx="{f1(px)}" cy="{f1(py)}" r="2.5" fill="{pal["focus"]}"/>'
            f'<text x="{f1(x0)}" y="{f1(y0 + bh * s + 9)}" font-size="8" fill="{pal["ink"]}">{esc(pl["side"])}</text></g>')
