"""`schematic-note-vs-fitted`: a value printed in a schematic note against the part it sized.

Only two note shapes are read: one that names a refdes and gives it a value (`R12 = 220R`), and an LED's current sum
(`(3.3 - 2) / 60 = 5mA`), which sizes a resistor in series with an LED. Such a note belongs to the LED whose pins it sits
nearest on its page, inside a reach (the schematic's own positions in `geometry.json` against the PDF's word boxes):
a note that agrees with one of that LED's resistors takes it, and a note left alone with a resistor left alone is
compared with it. Nothing is matched by name.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from embarch_atlas import boardfiles, project, rctiming
from embarch_atlas.common import read_json
from embarch_atlas.eerules import Ctx, live, part_addr

RULE = "schematic-note-vs-fitted"
NUM = r"(\d+(?:\.\d+)?)"
LED_SUM = re.compile(r"\(\s*" + NUM + r"\s*-\s*" + NUM + r"\s*\)\s*/\s*" + NUM + r"\s*([kKmM]?)\s*(?:Ω|ohms?|R)?\s*=\s*" + NUM + r"\s*mA", re.I)
NAMED = re.compile(r"\b(R\d+)\s*[=:]\s*" + NUM + r"\s*(?:([kKmM])\s*(?:Ω|ohms?)?|Ω|ohms?|R\b)", re.I)
REACH_PT = 160.0
AGREE = 0.05


def note_lines(pdf: Path) -> list[tuple[int, str, tuple[float, float]]]:
    import pymupdf
    out = []
    with pymupdf.open(pdf) as doc:
        for i, page in enumerate(doc, 1):
            lines: dict[tuple[int, int], list] = {}
            for w in page.get_text("words"):
                lines.setdefault((w[5], w[6]), []).append(w)
            for ws in lines.values():
                text = " ".join(w[4] for w in sorted(ws, key=lambda w: w[0]))
                cx = (min(w[0] for w in ws) + max(w[2] for w in ws)) / 2
                cy = (min(w[1] for w in ws) + max(w[3] for w in ws)) / 2
                out.append((i, text, (cx, cy)))
    return out


def pdf_of(C: Ctx, lab: str) -> Path | None:
    V = C.views[lab]
    name = (V.B.nl.get("source") or {}).get("file")
    if not name:
        return None
    try:
        cfg = project.load_config(C.J.ad)
    except FileNotFoundError:
        return None
    p = project.board_pdf(C.J.ad, cfg, name)
    return p if p.is_file() else None


def led_resistors(V) -> dict[str, list[str]]:
    """Per LED part, the resistors in series with it."""
    out: dict[str, list[str]] = {}
    for ref, p in V.parts.items():
        if p.kind != "resistor" or p.dni:
            continue
        nets = [n for n in p.pins.values() if n and not V.ground(n) and not V.J.is_rail(V.label, n)]
        for led in sorted({r for n in nets for r, _pin in live(V, n) if r != ref and V.parts[r].kind == "led"}):
            out.setdefault(led, []).append(ref)
    return out


def nearest(pins: dict, refs: list[str], at: tuple[float, float]) -> tuple[str | None, float]:
    best, d = None, math.inf
    for key, p in pins.items():
        ref = (p or {}).get("part") or key.rsplit("-", 1)[0]
        if ref not in refs or not (p or {}).get("at"):
            continue
        dd = math.dist(at, p["at"])
        if dd < d:
            best, d = ref, dd
    return best, d


def ohms_of(m: re.Match, value: int, mult: int) -> float:
    return float(m[value]) * {"": 1, "k": 1e3, "m": 1e6}[(m[mult] or "").lower()]


def agrees(a: float | None, b: float) -> bool:
    return a is not None and abs(a - b) <= AGREE * b


def pair_led_notes(V, notes: list[tuple[re.Match, str, tuple[float, float]]], pins: dict) -> list[tuple[str, re.Match, str, str]]:
    """Notes beside one LED share its resistors: a note that agrees with one takes it, and a note left alone with a resistor
    left alone is compared with it. -> (resistor, note match, note text, how)."""
    by_led = led_resistors(V)
    clusters: dict[str, list] = {}
    for m, text, at in notes:
        led, d = nearest(pins, sorted(by_led), at)
        if led is not None and d <= REACH_PT:
            clusters.setdefault(led, []).append((m, text, at))
    out = []
    for led, ns in sorted(clusters.items()):
        free = list(by_led[led])
        left = []
        for m, text, at in ns:
            hit = next((r for r in free if agrees(rctiming.parse_resistance(V.parts[r].value), ohms_of(m, 3, 4))), None)
            if hit:
                free.remove(hit)
                out.append((hit, m, text, f"agrees with {hit} beside {led}"))
            else:
                left.append((m, text, at))
        if len(left) == 1 and len(free) == 1:
            out.append((free[0], left[0][0], left[0][1], f"the one note beside {led} no resistor of it agrees with, and {free[0]} the "
                                                         f"one resistor of {led} no note agrees with"))
    return out


def run(C: Ctx) -> None:
    name = "a value in a schematic note is the fitted value"
    C.R.check(name, "the schematic PDF's words and their positions, geometry.json pin positions, BOM values")
    for lab, V in C.views.items():
        pdf = pdf_of(C, lab)
        gp = boardfiles.rev_dir(C.J.ad, lab) / "geometry.json"
        if pdf is None or not gp.is_file():
            continue
        geo = read_json(gp).get("pages") or {}
        led_notes = []
        for page, text, at in note_lines(pdf):
            named = NAMED.search(text)
            if named and named[1] in V.parts:
                check(C, V, lab, pdf, name, named[1], ohms_of(named, 2, 3), None, page, text, f"names {named[1]}")
            elif LED_SUM.search(text):
                led_notes.append((page, LED_SUM.search(text), text, at))
        for page in sorted({n[0] for n in led_notes}):
            pins = (geo.get(str(page)) or {}).get("pins") or {}
            for ref, m, text, how in pair_led_notes(V, [(m, t, a) for p, m, t, a in led_notes if p == page], pins):
                check(C, V, lab, pdf, name, ref, ohms_of(m, 3, 4), m, page, text, how)


def check(C: Ctx, V, lab: str, pdf: Path, name: str, ref: str, want: float, m: re.Match | None, page: int, text: str, how: str) -> None:
    fitted = rctiming.parse_resistance(V.parts[ref].value)
    subj = [part_addr(V, ref)]
    C.R.check(name, "", 1, 0)
    C.R.seen(RULE, subj)
    if fitted is None or agrees(fitted, want):
        C.R.checks[name]["passed"] += 1
        return
    values = {"note_ohms": want, "fitted_ohms": fitted}
    extra = ""
    if m is not None:
        v, vf, ma = float(m[1]), float(m[2]), float(m[5])
        values.update({"note_ma": ma, "fitted_ma": round((v - vf) / fitted * 1000, 2)})
        extra = f"; the note's sum gives {ma:g} mA, the fitted part {values['fitted_ma']:g} mA"
    C.R.cand(RULE, f"{lab}:{ref}", f"a note on page {page} sizes {lab}:{ref} at {want:g} Ω ({text.strip()[:60]}); "
             f"{V.parts[ref].value} is fitted{extra}", [C.cite(V, ref), f"schematic {pdf.name} p{page}: {text.strip()[:80]} ({how})"],
             name, "warning", "the fitted value, or the note", subject=subj, values=values, basis="pdf-text")
