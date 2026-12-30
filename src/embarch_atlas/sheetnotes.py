"""The notes printed on a schematic's sheets, read off the PDF's text layer: `boards/<label>/sheet_notes.json`.

A note is a block of printed text that is none of what the drawing itself prints: no designator, value, part number, net, pin name or
rating, and nothing of the title block. Every sheet is read, and the words are kept as printed, never summed up. `parts` says where a
note stands: the parts it names and the chip it is drawn beside. That is a place on the page and no claim about the chip.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import common

FILE = "sheet_notes.json"
MIN_WORDS = 3
CHIP_PINS = 5                  # a note is about a chip and not about the capacitor that stands nearer
REACH_PT = 160.0               # as far as a note is taken to stand beside a chip
LINE_STEP = 1.8                # letter heights from one line to the next: lines closer than that are one note, however the PDF splits them
STACK_STEP = 2.7               # letter heights from the last line of a note to the next note of its column: closer, they stand in one place
REPEATS = 3                    # sheets in the same frame before a place printed on most of them is the title block's
PICTURE_SHARE = 0.01           # of the page: a smaller picture is a symbol or a logo
MIN_LETTERS = 6                # of a text's own words: fewer is a pin's name and number
PLAIN = re.compile(r"[^\W\d_]+(?:[-'’/][^\W\d_]+)*")
RELATION = re.compile(r"[^\W\d_][\w()]*\s*[=<>≤≥≈]\s*[-+±\[(]*\d|\s=\s")
NUMBER = r"[±+-]?\d+(?:[.,/]\d+)?"
RATING = re.compile(rf"(?:{NUMBER}(?i:[pnuµmkKMG]?(?:F|H|V|A|W|Ω|R|Hz|ohms?)?|%|ppm|mil|mm|[RKM]\d+)|NP0|NPO|C0G|COG|[XYZ]\d[A-Z]|±?{NUMBER}(?i:[pnuµm]?[FHVAW%]))")
FIGURE = re.compile(r"(?<![\w.])\d[\d.,]*\s?(?:[pnuµmkMG]?(?:V|A|W|Hz|Ω)|%|°)(?!\w)")
HEX = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{2}h)\b")
UNFIT = re.compile(r"\b(?:not|only|never)\b", re.I)
UNFITTED = {"dnf", "dnp", "dni"}
UNSPACED = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")      # scripts written without spaces
MARGIN, FOOT = 0.05, 0.2       # of the page: a frame's text lies along the edge, the title block at the foot, in the right half
RANGE = re.compile(r"\b([A-Za-z]+)(\d+)\s?(?:-|–|\.\.)\s?\1(\d+)\b")
NOTHING_SAID = re.compile(r"(?:sheet\s+)?\d+ of \d+", re.I)          # which part of a symbol this is

Box = tuple[float, float, float, float]


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def union(boxes: Iterable[Box]) -> Box:
    a, b, c, d = zip(*boxes)
    return min(a), min(b), max(c), max(d)


def gap(a: Box, b: Box) -> float:
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))


def turned(b: Box, d: tuple[float, float]) -> Box:
    """A box in the text's own directions: along the line, then down the page as its reader holds it."""
    xs, ys = zip(*((x * d[0] + y * d[1], y * d[0] - x * d[1]) for x in (b[0], b[2]) for y in (b[1], b[3])))
    return min(xs), min(ys), max(xs), max(ys)


def inside(b: Box, box: Box) -> bool:
    return box[0] <= (b[0] + b[2]) / 2 <= box[2] and box[1] <= (b[1] + b[3]) / 2 <= box[3]


def printed_lines(page) -> list[dict[str, Any]]:
    """The visible lines of a page, without the invisible words an EDA tool lays over its pins."""
    from .smartpdf import page_text_layer
    anchors, words = page_text_layer(page)
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            box = union(s["bbox"] for s in spans) if spans else None
            shown = [w for w in words if inside(w, box)] if box else []
            if not shown:
                continue
            seen = Counter(w[4] for w in shown)
            hidden = Counter(t for t, boxes in anchors.items() for b in boxes if t not in seen and inside(b, box))
            text = " ".join(t for t in "".join(s["text"] for s in line["spans"]).split() if t not in hidden)
            if not text:                    # hidden words over a visible one of another line
                continue
            first, d = next((s for s in spans if s["text"].strip() not in hidden), spans[0]), tuple(round(x, 1) + 0.0 for x in line["dir"])
            box = union(w[:4] for w in shown)
            out.append({"block": block["number"], "box": box, "read": turned(box, d), "text": text, "dir": d,
                        "look": (first["font"], round(first["size"], 1), first["color"])})
    return out


def follows(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Whether a line goes on with another's text: set right under it, or on the same line a letter's width away."""
    if a["dir"] != b["dir"]:
        return False
    (ax0, ay0, ax1, _), (bx0, by0, bx1, _), size = a["read"], b["read"], a["look"][1]
    if abs(ay0 - by0) < 1:
        return a["look"] == b["look"] and 0 <= bx0 - ax1 <= size
    return (a["look"] == b["look"] or a["block"] == b["block"]) and 0 < by0 - ay0 <= LINE_STEP * size and min(ax1, bx1) > max(ax0, bx0)


def blocks(lines: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The lines that make one text, wherever the PDF cuts its blocks."""
    out: list[list[dict[str, Any]]] = []
    for x in lines:
        group = next((g for g in reversed(out) if follows(g[-1], x)), None)
        if group is None:
            out.append([x])
        else:
            group.append(x)
    return out


def trimmed(group: list[dict[str, Any]], drawing) -> list[dict[str, Any]]:
    """A text without the designator, value or label that happens to stand right over or under it, in other letters than its own."""
    main = Counter(x["look"] for x in group for _ in x["text"]).most_common(1)[0][0]
    while group and group[0]["look"] != main and drawing(group[0]["text"]):
        group = group[1:]
    while group and group[-1]["look"] != main and drawing(group[-1]["text"]):
        group = group[:-1]
    return group


def stacks(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Notes set one under another in one column, a blank line between them: one annotation, which stands in one place."""
    out: list[list[dict[str, Any]]] = []
    for r in sorted(rows, key=lambda r: (r["read"][1], r["read"][0])):
        group = next((g for g in out if (g[-1]["look"], g[-1]["dir"]) == (r["look"], r["dir"]) and abs(g[-1]["read"][0] - r["read"][0]) < 2
                      and 0 < r["read"][1] - g[-1]["last"] <= STACK_STEP * r["look"][1]), None)
        if group is None:
            out.append([r])
        else:
            group.append(r)
    return out


def frame(pages: Mapping[int, tuple[tuple, list[dict[str, Any]]]]) -> set[tuple]:
    """The places printed on most sheets of one size, whatever they say there, along the page's edge or in the corner of the title block.
    What repeats in the middle of the sheets is a note each of them carries."""
    by_size, count = Counter(size for size, _ in pages.values()), Counter()
    for size, lines in pages.values():
        count.update({(size, place(x)) for x in lines if x["edge"]})
    return {k for k, n in count.items() if by_size[k[0]] >= REPEATS and n >= REPEATS and n * 2 > by_size[k[0]]}


def at_the_edge(page, box: Box) -> bool:
    import pymupdf
    b, (w, h) = pymupdf.Rect(box) * page.rotation_matrix, (page.rect.width or 1.0, page.rect.height or 1.0)
    x, y = (b.x0 + b.x1) / 2 / w, (b.y0 + b.y1) / 2 / h
    return min(x, y, 1 - x, 1 - y) < MARGIN or x > 0.5 and y > 1 - FOOT


def place(line: Mapping[str, Any]) -> tuple:
    return round(line["box"][0]), round(line["box"][1]), line["look"]


def drawn_words(nl: Mapping[str, Any], bom: Iterable[Mapping[str, Any]]) -> tuple[set[str], set[str]]:
    """(the texts the drawing prints beside its symbols, the names it uses)."""
    texts, names = set(), set()
    for row in bom:
        texts |= {squash(str(v)) for k, v in row.items() if isinstance(v, str)}
    for ref, c in (nl.get("components") or {}).items():
        names |= {ref, *(c.get("parts") or [])}
        texts |= {squash(str(c[k])) for k in ("value", "mpn") if c.get(k)}
        names |= {str(p["name"]) for p in c["pins"].values() if p.get("name")}
    names |= {x for n, v in (nl.get("nets") or {}).items() for x in (n, *(v.get("aliases") or []))}
    return texts | {squash(n) for n in names}, {squash(n) for n in names}


def of_the_drawing(text: str, texts: set[str], names: set[str]) -> bool:
    """Whether a text is only what a symbol, a wire or a pin prints."""
    return squash(text) in texts or not told(text, names)


def told(text: str, names: set[str]) -> list[str]:
    """The words of a text that are no name and no rating of the drawing."""
    return [w for w in (w.strip(".,;:()") for w in text.split()) if w and squash(w) not in names and not RATING.fullmatch(w)]


def says_something(text: str, texts: set[str], names: set[str]) -> bool:
    """Whether a text is a note. Three words of prose are; so is less where it gives a figure, an address or says what not to do."""
    if of_the_drawing(text, texts, names) or NOTHING_SAID.fullmatch(text):
        return False
    if len(UNSPACED.findall(text)) >= 4 or RELATION.search(text):
        return True
    said = [w for w in told(text, names) if PLAIN.fullmatch(w)]
    if len(text.split()) < 2 or not said:
        return False
    return len(text.split()) >= MIN_WORDS and sum(map(len, said)) >= MIN_LETTERS or bool(HEX.search(text)) \
        or bool(FIGURE.search(text)) and any(len(w) > 2 and w.lower() not in UNFITTED for w in said) or len(said) > 1 and bool(UNFIT.search(text))


def named(text: str, nl: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """The parts and nets a note names, `R1-R4` as the four and `U1-3` as U1. A net is taken only by a name no plain word has: with a digit
    or an underscore."""
    words = {w.strip(".:()[]'\"") for w in re.split(r"[\s/=,;]+", text)}
    parts = words | {w.partition("-")[0] for w in words}
    for m in RANGE.finditer(text):
        a, b = int(m[2]), int(m[3])
        parts |= {f"{m[1]}{n}" for n in range(a, b + 1)} if 0 <= b - a < 200 else {f"{m[1]}{b}"}
    nets = [n for n in nl.get("nets") or {} if n in words and len(n) > 3 and re.search(r"[\d_]", n) and re.search(r"[A-Za-z]", n)]
    return sorted(r for r in nl.get("components") or {} if r in parts and any(c.isdigit() for c in r)), sorted(nets)


def chips(nl: Mapping[str, Any], page: int, geo: Mapping[str, Any] | None, lines: list[dict[str, Any]]) -> dict[str, list[Box]]:
    """Where each chip is drawn on a page: the box of each symbol's pins, or its printed designator where no pin was placed."""
    refs = {r: c for r, c in (nl.get("components") or {}).items() if len(c.get("pins") or {}) >= CHIP_PINS and page in (c.get("pages") or [])}
    symbol = {s: r for r, c in refs.items() for s in (r, *(c.get("parts") or []))}
    at: dict[str, list[Box]] = defaultdict(list)
    for key, p in (((geo or {}).get("pages") or {}).get(str(page)) or {}).get("pins", {}).items():
        s = (p or {}).get("part") or key.rsplit("-", 1)[0]
        if s in symbol and (p or {}).get("at"):
            at[s].append((*p["at"], *p["at"]))
    out: dict[str, list[Box]] = defaultdict(list)
    for s, boxes in at.items():
        out[symbol[s]].append(union(boxes))
    for x in lines:
        if x["text"] in symbol and x["text"] not in at:
            out[symbol[x["text"]]].append(x["box"])
    return out


def beside(box: Box, drawn: Mapping[str, list[Box]]) -> str | None:
    near = sorted((min(gap(box, b) for b in boxes), ref) for ref, boxes in drawn.items())
    return near[0][1] if near and near[0][0] <= REACH_PT else None


def pasted(page) -> set[int]:
    """The pictures drawn on a sheet that are large enough to hold words."""
    area = abs(page.rect.width * page.rect.height) or 1.0
    return {i["xref"] or -n for n, i in enumerate(page.get_image_info(xrefs=True), 1)
            if abs((i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1])) >= PICTURE_SHARE * area}


def read(pdf: Path, nl: Mapping[str, Any], bom: list[dict[str, Any]], geo: Mapping[str, Any] | None) -> dict[str, Any]:
    """Per page `notes`, `pictures` whose words nobody read (one on most sheets is a logo), and `text`: whether the page has any to read."""
    import pymupdf
    texts, names = drawn_words(nl, bom)
    out: dict[str, Any] = {"board": nl.get("board"), "source": nl.get("source"), "pages": {}}
    pages, on = {}, {}
    with pymupdf.open(pdf) as doc:
        for n, page in enumerate(doc, 1):
            lines = printed_lines(page)
            for x in lines:
                x["edge"] = at_the_edge(page, x["box"])
            pages[n], on[n] = ((round(page.rect.width), round(page.rect.height)), lines), pasted(page)
    repeated, times = frame(pages), Counter(x for xs in on.values() for x in xs if x > 0)
    logos = {x for x, k in times.items() if k >= REPEATS and k * 2 > len(pages)}
    for n, (size, lines) in pages.items():
        drawn, rows, seen = chips(nl, n, geo, lines), [], Counter()
        for group in blocks(lines):
            if all(x["edge"] and (size, place(x)) in repeated for x in group):
                continue
            group = trimmed(group, lambda t: of_the_drawing(t, texts, names))
            text = " ".join(x["text"] for x in group)
            if says_something(text, texts, names):
                rows.append({"text": text, "box": union(x["box"] for x in group), "read": union(x["read"] for x in group), "dir": group[0]["dir"],
                             "look": group[0]["look"], "last": group[-1]["read"][1]})
        notes = []
        for stack in stacks(rows):
            near = beside(union(r["box"] for r in stack), drawn)
            for r in stack:
                parts, nets = named(r["text"], nl)
                key = common.sha256_text(r["text"])[:8]
                seen[key] += 1
                notes.append({"id": f"p{n}.{key}" + (f".{seen[key]}" if seen[key] > 1 else ""), "text": r["text"], "at": [round(v, 1) for v in r["box"]],
                              "parts": sorted({*parts, *([near] if near else [])}), "nets": nets})
        notes.sort(key=lambda r: (r["at"][1], r["at"][0]))
        out["pages"][str(n)] = {"notes": notes, "pictures": len(on[n] - logos), "text": bool(lines)}
    return out


def unread(sheet: Mapping[str, Any]) -> str | None:
    """What of a sheet no script could read, in words."""
    if not sheet["text"]:
        return "this sheet has no text a script can read: its notes were not read"
    return f"{sheet['pictures']} picture(s) pasted on this sheet: the words in them were not read" if sheet["pictures"] else None
