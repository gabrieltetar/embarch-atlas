"""What the `findings` lookup says beside its findings: where a held document contradicts itself, and what no rule compared, so that a page
without a finding is not taken for a review that found none."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..factstore import store as st
from . import render
from .stores import ATLAS_FOLDER, git
from .view import Index, tail

IDLE = "not-run"                # the scope that lists the rules with nothing to compare
TEXT_CHARS = 420
NAMED = 8
SHOWN = 8                      # of a document's contradictions, for a part that is of its type
CHIP_PADS = 5
NOTES_SHOWN = 10               # of a sheet's notes, those about the thing asked for first
NOTES_BESIDE = 6               # with a chip's pads
SHEETS = 4                     # pages named of one drawing
DISAGREES = re.compile(r"\b(disagree|contradict|conflict|inconsisten)", re.I)
FIGURE = re.compile(r"(?<![\w.])\d[\d.,]*\s?(?:[pnuµmkMG]?(?:V|A|W|F|H|Hz|Ω|s)\b|%|[Oo]hms?\b|°|C\b)")
UNIT = re.compile(r"\.\d+$")               # one of the same circuits a sheet repeats
NO_CHIP = re.compile(r"(?:J|JP|P|CN|CON|X|K|S|SW|TP|H|MH|R|C|L)\w*\d")
WORDS = re.compile(r"[a-z]{3,}|\d+[a-z]+", re.I)
UNIT_WORDS = {"microvolt", "millivolt", "microamp", "milliamp", "millivolts", "status", "compatible", "reg", "the", "and", "for", "max", "min"}
DOCUMENT = re.compile(r"\.(pdf|md|txt|docx?|xlsx?|csv|rst)$", re.I)
ABOUT_HARDWARE = re.compile(r"spec|datasheet|require|\bprd|hardware|(^|/)hw|pinout|schematic|\bbom\b|board|power|battery|design", re.I)
HOUSEKEEPING = re.compile(r"(^|/)(readme|license|licence|changelog|contributing|claude|agents|cmakelists|requirements)[^/]*$", re.I)


def pages(f: Mapping[str, Any]) -> set:
    return {c.get("page") for c in f.get("cites") or [] if c.get("page")}


def is_contradiction(f: Mapping[str, Any]) -> bool:
    """A checked remark on a document that says it disagrees with itself, or was read off two of its pages: two places held against each other."""
    return f.get("status") == "held" and f.get("prov") not in (None, "proposed") and (len(pages(f)) > 1 or disagrees(f))


def disagrees(f: Mapping[str, Any]) -> bool:
    return f.get("prov") != "deterministic" and bool(DISAGREES.search(f["a"].rpartition(":")[2].replace("_", " ") + " " + f["v"]["text"]))


def documents_of(ix: Index, targets: Iterable[str]) -> set[str]:
    """The part types and chips whose documents bear on what was asked for: its own, that of the part a pad is of, of the device's part."""
    out = set()
    for a in targets:
        f = ix.state.get(a)
        v = (f or {}).get("v") or {}
        kind = st.kind_of(a)
        if kind in ("type", "chip"):
            out.add(a)
        elif kind in ("limit", "timing", "treg", "tpin", "strap", "quirk", "tpass"):
            out.add(v.get("of"))
        part = v if kind == "part" else ((ix.state.get(v.get("part") or "") or {}).get("v") or {}) if kind == "pad" else {}
        out.add(part.get("type") or (part.get("chip") if kind == "part" else None))
        if kind in ("node", "dev"):
            dev = "dev:" + a.partition(":")[2]
            for rep in ix.by_kind("rep"):
                if rep["v"].get("dev") == dev:
                    out.add(((ix.state.get(rep["v"].get("part") or "") or {}).get("v") or {}).get("type"))
    return {x for x in out if x}


def set_words(ix: Index, of: str) -> set[str]:
    """The words of what the firmware sets of a part type: a contradiction about one of those comes first."""
    parts = {p["a"] for p in ix.by_kind("part") if p["v"].get("type") == of}
    nodes = {"node:" + r["v"]["dev"].partition(":")[2] for r in ix.by_kind("rep") if r["v"].get("part") in parts}
    return {w.lower() for p in ix.by_kind("prop") if p["v"]["node"] in nodes and p["v"].get("quantity") for w in WORDS.findall(p["v"]["name"])} - UNIT_WORDS


def board_own(ix: Index, of: str) -> bool:
    """Whether a document is the board's own, as its user manual is, and no chip's, part's or standard's."""
    f = ix.state.get(of)
    roles = {(ix.state.store_of(f).sources.get(c["src"]) or {}).get("role") for c in f.get("cites") or []} if f and of.startswith("type:") else {None}
    return not roles & {None, "datasheet", "reference-manual", "svd", "standard", "family-table"} and not any(p["v"].get("type") == of for p in ix.by_kind("part"))


def text_row(f: Mapping[str, Any]) -> str:
    text = " ".join(f["v"]["text"].split())
    cites = "; ".join(render.cite_text(c) for c in f["cites"][:4])
    return f"{f['a']} | {text[:TEXT_CHARS]}{'...' if len(text) > TEXT_CHARS else ''} | {cites} | {f['prov']}"


def contradictions(ix: Index, scope: str, targets: set[str]) -> tuple[list[str], list[str]]:
    """The rows for what was asked about, and a note that counts the rest. A board's own manual is about every part of the board, so its
    rows need no scope."""
    held: dict[str, list[dict]] = {}
    for f in ix.by_kind("quirk"):
        if is_contradiction(f):
            held.setdefault(f["v"]["of"], []).append(f)
    about = documents_of(ix, targets) if scope else set()
    word = re.compile(rf"(?<![A-Za-z0-9]){re.escape(scope)}(?![A-Za-z0-9])", re.I) if len(scope) > 2 else None
    rows, counted = [], {}
    for of, facts in sorted(held.items()):
        own, name = board_own(ix, of), tail(of)
        mine = [f for f in facts if of in about or word and word.search(f["v"]["text"])] if scope else facts if own else []
        wanted = set_words(ix, of) if mine else set()
        weight = {f["a"]: 2 * disagrees(f) + len(wanted & {w.lower() for w in WORDS.findall(f["a"] + " " + f["v"]["text"])}) for f in mine}
        mine.sort(key=lambda f: (-weight[f["a"]], f["a"]))
        whole = own or scope.lower() in (of.lower(), name.lower()) or of not in about
        shown = mine if whole else [f for f in mine if weight[f["a"]]][:SHOWN]
        if mine:
            rows += [f"where {name}'s documents contradict or correct themselves" + (":" if len(shown) == len(mine) else
                     f', {len(shown)} of {len(mine)}, the rest with findings("{name}")' + (":" if shown else "")), *map(text_row, shown)]
        if not scope and not own:
            counted[of] = len(facts)
    notes = []
    if counted:
        most = sorted(counted.items(), key=lambda x: (-x[1], x[0]))
        notes.append("places where a held datasheet contradicts itself are listed by part: "
                     + ", ".join(f'findings("{tail(of)}") {n}' for of, n in most[:NAMED]))
    return rows, notes


def undocumented(ix: Index, only: set[str] | None = None) -> list[str]:
    """The fitted chips no datasheet of the atlas is of, one name a part number."""
    pads = Counter(p["v"]["part"] for p in ix.by_kind("pad"))
    by: dict[str, set[str]] = {}
    for p in ix.by_kind("part"):
        v = p["v"]
        if v.get("fitted") is False or v.get("type") or v.get("chip") or pads[p["a"]] < CHIP_PADS or NO_CHIP.fullmatch(str(v.get("ref"))) \
                or only is not None and p["a"] not in only:
            continue
        by.setdefault(str(v.get("mpn") or v.get("text") or "no part number"), set()).add(UNIT.sub("", str(v.get("ref"))))
    return [f"{', '.join(sorted(refs))} {name}" for name, refs in sorted(by.items(), key=lambda x: sorted(x[1]))]


def sheets_of(ix: Index, targets: Iterable[str]) -> list[dict]:
    """The schematic pages the things asked for are drawn on: a part's, those of every part of a type, of a pad's, a circuit's or a device's parts."""
    drawn: dict[str, dict] = {}

    def add(a: str | None) -> None:
        f = ix.state.get(a or "")
        if f and f["kind"] in ("part", "net"):
            drawn.setdefault(a, f)
    for a in targets:
        v = (ix.state.get(a) or {}).get("v") or {}
        kind = st.kind_of(a)
        for x in {"pad": [v.get("part")], "grp": v.get("members") or [], "type": [p["a"] for p in ix.referrers(a, "type", "part")],
                  "node": represented(ix, a), "dev": represented(ix, a)}.get(kind, [a]):
            add(x)
    pages_seen = {(c["src"], c["page"]): c for f in drawn.values() for c in f.get("cites") or [] if c.get("page") and c["src"].startswith("src:doc:")}
    return [pages_seen[k] for k in sorted(pages_seen)]


def represented(ix: Index, a: str) -> list[str]:
    dev = "dev:" + a.partition(":")[2]
    return [r["v"].get("part") for r in ix.by_kind("rep") if r["v"].get("dev") == dev]


def unread_sheets(ix: Index, targets: Iterable[str]) -> str:
    """Those of the pages whose notes nobody read, or not all of them, as file and page. A board translated with `sheetnotes` had every sheet read; of another
    one, the pages some note is cited from."""
    read = {(c["src"], c.get("page")) for n in ix.by_kind("note") for c in n.get("cites") or []}
    partly = {(c["src"], c["page"]) for n in ix.by_kind("note") if unread_note(n) for c in n["cites"]}
    whole = {src for src, _ in partly} | {src for s in ix.state.stores for row in s.manifest.get("coverage") or [] if row["kind"] == "note" for src in row["sources"]}
    by: dict[str, list] = {}
    for c in sheets_of(ix, targets):
        if (c["src"], c["page"]) in partly or c["src"] not in whole and (c["src"], c["page"]) not in read:
            by.setdefault(document(ix, c["src"]), []).append(c["page"])
    return ", ".join(f"{name} " + " ".join(f"p{n}" for n in got[:SHEETS]) + (f" (+{len(got) - SHEETS} pages)" if len(got) > SHEETS else "")
                     for name, got in by.items())


def unread_note(n: Mapping[str, Any]) -> bool:
    return render.SHEET_NOTE in n["a"] and n["a"].endswith(".unread")


def notes_about(ix: Index, targets: Iterable[str]) -> list[dict]:
    """The notes printed beside the things asked for, or that name them, those that state a figure first: it can be checked."""
    found = {n["a"]: n for t in sorted(targets) for n in ix.referrers(t, "about", "note") if n["status"] == "held"}
    return sorted(found.values(), key=figures_first)


def figures_first(n: Mapping[str, Any]) -> tuple:
    return not FIGURE.search(n["v"]["text"]), n["cites"][0].get("page") or 0, n["a"]


def sheet_notes(ix: Index, targets: set[str]) -> list[str | dict]:
    """What the sheets a chip is drawn on say in words: its own notes first, then the others of the sheet, since a note's place is all that
    ties it to a chip. No rule reads them, so the reader holds each against the datasheet and the parts drawn. A small part's are in its
    relations."""
    drawn = set(targets)
    for t in targets:
        drawn |= {p["a"] for p in ix.referrers(t, "type", "part")} | set(represented(ix, t) if st.kind_of(t) in ("node", "dev") else ())
    chips = [t for t in sorted(x for x in drawn if x and st.kind_of(x) == "part") if (p := ix.state.get(t)) and is_chip(ix, p)]
    own = notes_about(ix, chips)
    pages_on = {(c["src"], c["page"]) for c in sheets_of(ix, chips)}
    seen = {n["a"] for n in own}
    rest = sorted((n for n in ix.by_kind("note") if n["a"] not in seen and render.SHEET_NOTE in n["a"] and any((c["src"], c.get("page")) in pages_on for c in n["cites"])),
                  key=figures_first)
    found = own + rest
    if not found:
        return []
    lost = [n for n in rest if unread_note(n)]
    found = [n for n in found if n not in lost]
    more = f", {NOTES_SHOWN} of {len(found)}" if len(found) > NOTES_SHOWN else ""
    return [f"notes about it and on its sheet, which no rule compared: hold each figure against the datasheet and the parts drawn{more}:", *found[:NOTES_SHOWN], *lost]


def document(ix: Index, src: str) -> str:
    path = next((s.sources[src].get("path") for s in ix.state.stores if src in s.sources), None)
    return Path(str(path or src)).name


def is_chip(ix: Index, part: Mapping[str, Any]) -> bool:
    return not NO_CHIP.fullmatch(str(part["v"].get("ref"))) and len(ix.referrers(part["a"], "part", "pad")) >= CHIP_PADS


def beside(ix: Index, part: Mapping[str, Any]) -> str | None:
    """What the atlas does not hold of a chip, said where the chip is looked up: a list of its pads reads as all there is."""
    if not is_chip(ix, part):
        return None
    v, sheet = part["v"], unread_sheets(ix, [part["a"]])
    lacks = [] if v.get("type") or v.get("chip") or v.get("fitted") is False else [f"the datasheet of {v.get('mpn') or v.get('text') or v['ref']}, with its limits, timing and modes"]
    lacks += [f"the notes written on its sheet, {sheet}"] if sheet else []
    return "not in the atlas, read by hand: " + "; ".join(lacks) if lacks else None


def left_to_read(ix: Index, scope: str, targets: set[str], found: bool) -> list[str]:
    """What the reader has to open: the datasheets nobody gave the atlas, and for a thing with no finding the documents that are held."""
    out = []
    lacking = undocumented(ix, {t for t in targets if t.startswith("part:")} if scope else None)
    if lacking:
        more = f" (+{len(lacking) - NAMED})" if len(lacking) > NAMED else ""
        out.append("nothing was compared with the datasheet of: " + "; ".join(lacking[:NAMED]) + more + ". The atlas has none: look for it among the documents and read it")
    if scope and not found:
        docs = []
        for of in sorted(documents_of(ix, targets)):
            f = ix.state.get(of)
            store = ix.state.store_of(f) if f else None
            docs += [str((store.sources.get(c["src"]) or {}).get("path") or c["src"]) for c in (f.get("cites") or [])[:1]] if f else []
        sheet = unread_sheets(ix, targets)
        out.append("no finding is not a pass: the rules compare only what both sides state as facts. Read by hand what they cannot, the notes on the sheet"
                   + (f" (the atlas holds none of {sheet})" if sheet else "") + ", the ordered list and the comments in the code" + (", and " + ", ".join(sorted(set(Path(d).name for d in docs))) if docs else ""))
    return out


def unread(repo: Path, held: Iterable[Mapping[str, Any]]) -> list[str]:
    """Documents about the hardware that lie in the repository and that the atlas was never given."""
    known = {Path(str(s.get("path") or "")).name.lower() for s in held if s.get("path")}
    files = [n for n in (git(repo, "ls-files", "-z") or "").split("\0") if DOCUMENT.search(n) and ABOUT_HARDWARE.search(n) and not HOUSEKEEPING.search(n)
             and not n.startswith(ATLAS_FOLDER) and Path(n).name.lower() not in known]
    if not files:
        return []
    files.sort(key=lambda n: (n.count("/"), n))
    return ["in the repository and not in the atlas, so compared with nothing: " + ", ".join(files[:NAMED]) + (f" (+{len(files) - NAMED})" if len(files) > NAMED else "")
            + ". Read the ones that bear on what you review"]
