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
RELATION = re.compile(r"\s[=<>≤≥≈]\s*[-+±]?\d|=\s")
NUMBER = r"[±+-]?\d+(?:[.,/]\d+)?"
RATING = re.compile(rf"(?:{NUMBER}(?:[pnuµmkKMG]?(?:F|H|V|A|W|Ω|R|Hz|ohms?)?|%|ppm|mil|mm|[RKM]\d+)|[XYCN][0-9PO][A-Z0-9]|±?{NUMBER}[pnuµm]?[FHVAW%])", re.I)
NOTHING_SAID = re.compile(r"\d+ of \d+", re.I)          # which part of a symbol this is

Box = tuple[float, float, float, float]


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def union(boxes: Iterable[Box]) -> Box:
    a, b, c, d = zip(*boxes)
    return min(a), min(b), max(c), max(d)


def gap(a: Box, b: Box) -> float:
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))


def printed_lines(page) -> list[dict[str, Any]]:
    """The visible lines of a page. The invisible words an EDA tool lays over its pins are left out."""
    from .smartpdf import page_text_layer
    shown = [(w[4], (w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for w in page_text_layer(page)[1]]
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = re.sub(r"\s+", " ", "".join(s["text"] for s in line["spans"])).strip()
            first = spans[0]
            out.append({"block": block["number"], "box": tuple(union(s["bbox"] for s in spans)), "text": text, "dir": tuple(round(x, 1) for x in line["dir"]),
                        "look": (first["font"], round(first["size"], 1), first["color"])})
    return [x for x in out if any(x["box"][0] <= cx <= x["box"][2] and x["box"][1] <= cy <= x["box"][3] and w in x["text"] for w, cx, cy in shown)]


def follows(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Whether a line goes on with another's text: set right under it, or on the same line a letter's width away."""
    if a["dir"] != b["dir"] or a["dir"] != (1.0, 0.0):
        return False
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1), size = a["box"], b["box"], a["look"][1]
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
    for r in sorted(rows, key=lambda r: (r["box"][1], r["box"][0])):
        group = next((g for g in out if g[-1]["look"] == r["look"] and abs(g[-1]["box"][0] - r["box"][0]) < 2
                      and 0 < r["last"] - g[-1]["last"] and r["box"][1] - g[-1]["last"] <= STACK_STEP * r["look"][1]), None)
        if group is None:
            out.append([r])
        else:
            group.append(r)
    return out


def frame(pages: Mapping[int, tuple[tuple, list[dict[str, Any]]]]) -> set[tuple]:
    """The places printed on most sheets of one size, whatever they say there: the title block and the page's frame."""
    by_size, count = Counter(size for size, _ in pages.values()), Counter()
    for size, lines in pages.values():
        count.update({(size, place(x)) for x in lines})
    return {k for k, n in count.items() if by_size[k[0]] >= REPEATS and n >= REPEATS and n * 2 > by_size[k[0]]}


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
    if len(text.split()) < MIN_WORDS or of_the_drawing(text, texts, names) or NOTHING_SAID.fullmatch(text):
        return False
    said = told(text, names)
    return sum(len(w) for w in said if PLAIN.fullmatch(w)) >= MIN_LETTERS or bool(RELATION.search(text))


def named(text: str, nl: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """The parts and nets a note names. A net is taken only by a name no plain word has: with a digit or an underscore."""
    words = {w.strip(".,;:()[]'\"") for w in re.split(r"[\s/=]+", text)}
    parts = [r for r in nl.get("components") or {} if r in words and any(c.isdigit() for c in r)]
    nets = [n for n in nl.get("nets") or {} if n in words and len(n) > 3 and re.search(r"[\d_]", n) and re.search(r"[A-Za-z]", n)]
    return sorted(parts), sorted(nets)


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
        if x["text"] in symbol and symbol[x["text"]] not in out:
            out[symbol[x["text"]]].append(x["box"])
    return out


def beside(box: Box, drawn: Mapping[str, list[Box]]) -> str | None:
    near = sorted((min(gap(box, b) for b in boxes), ref) for ref, boxes in drawn.items())
    return near[0][1] if near and near[0][0] <= REACH_PT else None


def pictures(page, doc_repeats: Mapping[int, int]) -> int:
    """The pictures pasted on a sheet, whose words no script reads. One on several sheets is a logo."""
    area = abs(page.rect.width * page.rect.height) or 1.0
    return sum(1 for i in page.get_image_info(xrefs=True)
               if doc_repeats.get(i["xref"], 1) < 2 and abs((i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1])) >= PICTURE_SHARE * area)


def read(pdf: Path, nl: Mapping[str, Any], bom: list[dict[str, Any]], geo: Mapping[str, Any] | None) -> dict[str, Any]:
    import pymupdf
    texts, names = drawn_words(nl, bom)
    out: dict[str, Any] = {"board": nl.get("board"), "source": nl.get("source"), "pages": {}}
    with pymupdf.open(pdf) as doc:
        pages = {n: ((round(p.rect.width), round(p.rect.height)), printed_lines(p)) for n, p in enumerate(doc, 1)}
        repeated, on = frame(pages), Counter(x for p in doc for x in {i[0] for i in p.get_images()})
        for n, page in enumerate(doc, 1):
            size, lines = pages[n]
            drawn, rows, seen = chips(nl, n, geo, lines), [], Counter()
            for group in blocks([x for x in lines if (size, place(x)) not in repeated]):
                group = trimmed(group, lambda t: of_the_drawing(t, texts, names))
                text = " ".join(x["text"] for x in group)
                if says_something(text, texts, names):
                    rows.append({"text": text, "box": union(x["box"] for x in group), "look": group[0]["look"], "last": group[-1]["box"][1]})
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
            out["pages"][str(n)] = {"notes": notes, "pictures": pictures(page, on)}
    return out
