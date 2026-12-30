"""The label of an answer, computed from what it cites and what the atlas printed in that session. Package P6.

    label(message, records, question)   the answer of a live session, `records` from its ledger (labelhook.py)
    transcript(lines, atlas_dir)        the answer of a stored run

A trusted label is earned twice: the atlas printed every cite in the session, and the cited rows say what the answer says (support.py)."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from typing import Any, Callable, Container, Iterable, Iterator, Mapping, NamedTuple

from . import support

UNVERIFIED = "llm-unverified"
PREFIX = "mcp__embarch-atlas__"
BOARD_KINDS = ("part", "pad", "net", "bom", "mate")
SHOWN = 4                           # cites or files named on the line before "and n more"
WIDEST = 30                         # pages a range may span; a wider one counts by its two ends
NAME_WORDS = 6
MEMBERS = 500                       # addresses a range such as R1..R9 may span

RECORD_ID = re.compile(r"\bpr-[0-9a-f]{12}\b")
# "p7", "p. 7", "page 7", "pp. 3-4", "pages 3, 4 and 7". A capital P needs its dot or its word: P3 is a connector.
# A single "p" takes a list too, "p8-9,16", but not the number that starts the next words: "p3, 5 V".
SPAN = r"\d+(?:\s*[-–—]\s*[pL]?\d+)?"
LIST = rf"{SPAN}(?:(?:[,/]|(?:,|,?\s+(?:and|&))\s+(?={SPAN}\s*(?:[,;)\]\"'`]|$))){SPAN})*"
PAGE = re.compile(r"(?<![\w.\-])(?:(?:(?i:pages)|[pP]p\.?)\s*(?P<many>\d+(?:\s*(?:,|/|-|–|—|&|and|to)\s*p?\d+)*)"
                  rf"|(?:(?i:page)[\s=]*|(?i:pg)\.?\s*|[pP]\.\s*|p ?)(?P<one>{LIST}))(?!\.?\w)")
PAGE_CITE = re.compile(r"(?:(.+) )?p(\d+)")
RANGE = re.compile(r"(\d+)(?:\s*(?:-|–|—|to)\s*[pL]?(\d+))?")
SAME_DOC = re.compile(r"[\s,;&()`*/+]*(?:and|or)?[\s`*(]*")
# "src/lamp.c:12", "lamp.dts:14-20", "lamp.c#L12", "`lamp.c` line 12", "line 12 of lamp.c". Without a line a file is only mentioned.
FILE_NAME = r"(?<![\w/.+@~\-])(?!//)(?:[\w.+@~\-]*/)*(?:[\w.+@~\-]*\.(?:[a-z]\w{0,9}|S)|Kconfig|[Mm]akefile|Kbuild|\w+_defconfig)"
FILE = re.compile(rf"(?P<file>{FILE_NAME})(?::L?|\#L|[`*)\"]*,?\s+\(?(?:at\s+)?(?:lines?|L)\s*)(?P<lines>{LIST})(?!\.?\w)", re.M)
FILE_AFTER = re.compile(rf"\blines?\s+(?P<lines>{LIST})\s+(?:of|in)\s+(?:the\s+)?`?(?P<file>{FILE_NAME})", re.I)
FILE_CITE = re.compile(r"(\S+):(\d+)(?:-(\d+))?")
FENCE = re.compile(r"```[ \t]*[\w-]*[ \t]*\n(.*?)\n[ \t]*```", re.S)
NEXT_STRING = re.compile(r"\"\s*[,:\]}]")
AFTER = re.compile(r"[\s`*]+(of|in)\s+(?:(?:the|its)\s+)?")

# What may stand between a document's name and its page.
JOIN = re.compile(r"(?:[\s,:(\[#|`*\"'“”]|(?<![\w-])(?:on|at|see))+$")
LOCATOR = re.compile(r"(?:§\s*|\b(?:section|sec\.|table|figure|fig\.|chapter)\s+)[\w.\-]+$", re.I)
KIND = r"data\s?sheet|document|doc|pdf|file"
REVISION = r"(?:rev(?:ision)?|ver(?:sion)?)\b\.?\s*[\w.]+|[vr]\d[\d.]*"
TAIL = re.compile(rf"(?<![\w.\-/@])(?:(?i:{KIND}|{REVISION})|[A-Z])\)?$")
HEAD = re.compile(rf"[\s,(]*((?i:{KIND}|{REVISION}))(?!\w)")
STOP = set("a an and are as at both by for from gives in is its of on or per say says see states that the this to via was with".split())
# The words that say which document of a set is meant, and those that say nothing.
NOUNS = {"schematic": "schematic", "schematics": "schematic", "sch": "schematic", "datasheet": "datasheet", "ds": "datasheet", "manual": "manual",
         "rm": "manual", "um": "manual", "pm": "manual", "note": "note", "notes": "note", "an": "note", "errata": "errata", "erratum": "errata",
         "spec": "spec", "specification": "spec", "guide": "guide", "bom": "bom", "prd": "prd", "report": "report", "drawing": "drawing",
         "document": "document", "doc": "document", "pdf": "document", "file": "document"}
ANY_DOC = {"datasheet", "document"}
FILLER = {"side", "board", "sheet", "reference"}
SIGNAL = re.compile(r"\d[\d.]*[a-z]{0,3}\d{0,2}|0x[0-9a-f]+|P[A-K]\d{1,2}|P\d\.\d+"
                    r"|(?:I2C|I2S|SPI|QSPI|U?S?ART|LPUART|TIM|LPTIM|ADC|DAC|DMA|CAN|FDCAN|GPIO|USB|EXTI)\d*", re.I)
QUOTES = "`*_\"'“”()[]{},;:|"
EXTENSION = re.compile(r"\.(?:pdf|md|txt|html?|docx?|xlsx?|csv|svd)\b")
MARKED = re.compile(r"[\s_.(-]+(?:rev(?:ision)?|ver(?:sion)?)[\s._-]*(\d+(?:\.\d+)*[a-z]?|[a-z])(?![a-z0-9])"
                    r"|[\s_.(-]+[vr](\d+(?:\.\d+)*)[\s)]*$|@([\w.]+)|[\s_-]([a-z])$")


class Label(NamedTuple):
    label: str                      # the weakest cited row's provenance, or llm-unverified
    stale: tuple[str, ...]          # the files that moved under a cited row
    unprinted: tuple[str, ...]      # each cite no reply printed
    notes: tuple[str, ...] = ()     # what else the engineer should know of it
    rows: str | None = None         # the weakest cited row's provenance, where the answer does not get it


# ---- what a message cites

@lru_cache(maxsize=1)
def _addresses() -> re.Pattern:
    from .factstore import store as st
    kinds = "|".join(sorted([*st.contract()["kinds"], "finding"], key=len, reverse=True))
    return re.compile(rf"(?<![\w:/.\-])(?:{kinds}):(?:(?!->|[,/](?:{kinds}):)[\w.+/$,@%#!~>:\-]|[…–](?=\w))+", re.A)


def _find_addresses(text: str) -> list[tuple[int, str]]:
    return [(m.start(), m.group().rstrip(".,:!>#~/")) for m in _addresses().finditer(text)]


def _is_name(word: str) -> bool:
    """A word that names a document by itself: `hull-schematic-a`, `notes.pdf`, `RM0394`."""
    return bool(re.search(r"[^\W\d_]", word) and not SIGNAL.fullmatch(word) and (re.search(r"\w[-_/@.:]+\w", word) or re.search(r"\d", word)))


def _name_before(text: str) -> str:
    """The words right before a page that may name its document: never further off than the sentence or the string they are in."""
    text = NEXT_STRING.split(text)[-1]
    cut = None
    while cut != text:
        cut, text = text, LOCATOR.sub("", JOIN.sub("", text))
    tail: list[str] = []
    while m := TAIL.search(text):
        tail.insert(0, m.group().strip(QUOTES))
        text = JOIN.sub("", text[:m.start()])
    core: list[str] = []
    for word in reversed(text.split()):
        bare = word.strip(QUOTES)
        if not bare or bare.lower() in STOP or word[-1] in ".;!?" or (core and word[-1] in ",:)]") or len(core) == NAME_WORDS:
            break
        core.insert(0, bare)
        if _is_name(bare) or word[0] in "([\"'`“":
            break
    name = " ".join(core + tail)
    return name if any(_is_name(w) or re.search(r"[^\W\d_]{2}", w) for w in name.split()) else ""


def _name_after(text: str) -> str:
    """The document of "page 7 of <document>"."""
    out: list[str] = []
    for m in list(re.finditer(r"\S+", text))[:NAME_WORDS]:
        word = m.group()
        bare = word.strip(QUOTES).rstrip(".")
        if not bare or bare.lower() in STOP:
            break
        out.append(bare)
        if word[-1] in ".,;:!?)":
            break
        if _is_name(bare) or re.fullmatch(rf"(?i:{KIND}|manual|schematic)", bare):
            rest = text[m.end():]
            while more := HEAD.match(rest):
                out.append(more.group(1).rstrip("."))
                rest = rest[more.end():]
            break
    name = " ".join(out)
    return name if re.search(r"[^\W\d_]", name) else ""


def _pages(text: str) -> list[int]:
    out: list[int] = []
    for a, b in RANGE.findall(text):
        first, last = int(a), int(b or a)
        out += range(first, last + 1) if first <= last <= first + WIDEST else [first, last]
    return out


def _prose(message: str) -> list[str]:
    addresses = [(m.start(), m.end()) for m in _addresses().finditer(message)]
    found = _find_addresses(message)
    for m in (*FILE.finditer(message), *FILE_AFTER.finditer(message)):
        if not any(a <= m.start("file") < b for a, b in addresses):
            found += [(m.start(), f"{m.group('file')}:{a}" + (f"-{b}" if b else "")) for a, b in RANGE.findall(m.group("lines"))]
    for line in re.finditer(r"[^\n]+", message):
        text, end, doc = line.group(), 0, ""
        for m in PAGE.finditer(text):
            before, after = text[end:m.start()], AFTER.match(text, m.end())
            named = _name_after(text[after.end():]) if after else ""
            own = _name_before(before)
            if named and (after.group(1) == "of" or not own):
                doc = named
            elif own or not (end and SAME_DOC.fullmatch(before)):
                doc = own
            found += [(line.start() + m.start(), f"{doc} p{n}".strip()) for n in _pages(m.group("many") or m.group("one"))]
            end = m.end()
    return [c for _, c in sorted(found, key=lambda x: x[0])]


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for x in value.values() if isinstance(value, dict) else value:
            yield from _strings(x)


def _structured(text: str) -> list[str] | None:
    """The cites of an answer that is a JSON object: each entry of its `cites`, one that reads as nothing included, and the addresses
    in its other strings. None when the text is no such answer."""
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    if not isinstance(answer, dict) or not {"cites", "answer"} & set(answer):
        return None
    listed = answer.pop("cites", None)
    entries = [x if isinstance(x, str) else json.dumps(x) for x in (listed if isinstance(listed, list) else [listed]) if x not in (None, "")]
    return [c for x in entries for c in _prose(x) or [" ".join(x.split())]] + [a for x in _strings(answer) for _, a in _find_addresses(x)]


def claims(message: str) -> support.Claims:
    """What a final message says of the hardware: the values of its JSON answers, or all its words but its cites."""
    answers, prose, end = [], [], 0
    for m in [None] if _structured(message) is not None else FENCE.finditer(message):
        text = m.group(1) if m else message
        if _structured(text) is not None:
            answers.append(json.loads(text))
            prose.append(message[end:m.start()] if m else "")
            end = m.end() if m else len(message)
    text = "\n".join([*prose, message[end:]])
    for cite in (_addresses(), FILE, FILE_AFTER, PAGE):
        text = cite.sub(" ", text)
    return support.claims(answers, text)


def cites(message: str) -> list[str]:
    """What a final message cites, in order: addresses (`pad:hull:U1:2`), document pages (`hull-schematic-a p6`), lines of a file
    (`src/lamp.c:12`), and whatever else an answer in JSON lists under `cites`."""
    out, end = _structured(message), 0
    if out is None:
        out = []
        for m in FENCE.finditer(message):
            answer = _structured(m.group(1))
            if answer is not None:
                out += _prose(message[end:m.start()]) + answer
                end = m.end()
        out += _prose(message[end:])
    return list(dict.fromkeys(out))


# ---- what a cite is among the printed rows

@lru_cache(maxsize=4096)
def _spelling(name: str) -> tuple[tuple[str, ...], str | None]:
    """A document's name without case, punctuation and file extension, and its revision mark."""
    name = re.sub(r"^src:\w+:", "", name)
    name = EXTENSION.sub("", re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), name).lower())
    name = re.sub(r"\bdata[\s_-]sheet", "datasheet", name)
    m = MARKED.search(name)
    mark = next((g for g in m.groups() if g), None) if m else None
    words = name[:m.start()] + " " + name[m.end():] if m else name
    return tuple(re.findall(r"[^\W\d_]+|\d+", words)), None if mark == "norev" else mark


def _same(cited: str, printed: str) -> bool:
    (a, x), (b, y) = _spelling(cited), _spelling(printed)
    return bool(a) and a == b and (x is None or y is None or x == y)     # two marks that differ are two documents


@lru_cache(maxsize=4096)
def _names(src: str, path: str) -> tuple[str, ...]:
    """What an answer may call a source: its id, as a row prints it, or its file with any of its folders."""
    parts = [p for p in path.split("/") if p]
    return tuple(dict.fromkeys([src, src.rsplit(":", 1)[-1]] + ["/".join(parts[i:]) for i in range(len(parts))]))


def _is_source(name: str, src: str, path: str) -> bool:
    return any(_same(name, n) for n in _names(src, path)) or "/" in path and name.lower().endswith("/" + path.lower())


def _parts(name: str) -> tuple[set[str], set[str], str | None]:
    words, mark = _spelling(name)
    return set(words) - set(NOUNS) - FILLER, {NOUNS[w] for w in words if w in NOUNS}, mark


def _fits(name: str, nouns: set[str], src: str, path: str, whole: bool) -> bool:
    """Whether words are a document's name, or a shortened one: no word of theirs is missing from it, and what they call it, it is."""
    words, _, mark = _parts(name)
    if "/" in name or not (words or nouns):
        return False
    for printed in _names(src, path.rsplit("/", 1)[-1]):
        has, kinds, its = _parts(printed)
        if (words == has if whole else words <= has) and (nouns <= kinds or not kinds and nouns <= ANY_DOC) \
                and (mark is None or its is None or mark == its):
            return True
    return False


def _page_rows(doc: str, entries: list[tuple[Mapping, Mapping]]) -> list[Mapping]:
    """The rows behind a page. `entries` are those that cite a page of this number; `doc` is what the answer wrote before it."""
    def which(test: Callable[[str, str], bool]) -> list[Mapping]:
        return [e for e, c in entries if test(str(c.get("src")), str(c.get("path") or ""))]

    hits = [e for e, _ in entries if e["a"] == doc] or which(lambda src, path: _is_source(doc, src, path))
    named = [w for w in doc.split() if _is_name(w)]
    nouns = _parts(doc)[1]
    for name in dict.fromkeys([doc, *named]):       # "LPS22 fast mode" is a document's name and a subject
        for whole in (True, False):
            hits = hits or which(lambda src, path: _fits(name, nouns, src, path, whole))
    one = len({c.get("src") for _, c in entries}) == 1
    return hits or ([e for e, _ in entries] if one and not named and not nouns else [])     # words that name no document: the only one it can be


def _line_rows(name: str, first: int, last: int, entries: list[tuple[Mapping, Mapping]]) -> list[Mapping]:
    """The rows behind lines of a file: none unless the replies printed each of the lines."""
    name = name.removeprefix("./")
    hits, left = [], set(range(first, min(last, first + 5000) + 1))
    for e, c in entries:
        a, b = c["line"], c.get("end") or c["line"]
        paths = {str(c.get("path") or ""), str(c.get("src")).split(":", 2)[-1], str(c.get("src")).rsplit(":", 1)[-1]} - {""}
        if a <= last and b >= first and any(p == name or p.endswith("/" + name) or "/" in p and name.endswith("/" + p) for p in paths):
            hits.append(e)
            left -= set(range(max(a, first), min(b, last) + 1))
    return hits if not left else []


def _members(address: str, known: Container[str]) -> list[str]:
    """The addresses that "part:b:R11..R14", "part:b:R1/R2" and "pin:c:PA0/1" stand for."""
    head, _, last = address.rpartition(":")
    m = re.fullmatch(r"(.*?)(\d+)(?:\.{2,3}|…|–|-)(.*?)(\d+)", last)
    if m and m.group(3) in ("", m.group(1)) and int(m.group(2)) <= int(m.group(4)) <= int(m.group(2)) + MEMBERS:
        return [f"{head}:{m.group(1)}{n}" for n in range(int(m.group(2)), int(m.group(4)) + 1)]
    first, *more = re.split(r"[/,]", last)
    out = [f"{head}:{first}"]
    for part in more:
        ways = [f"{head}:{part}", *(out[0].rpartition(x)[0] + x + part for x in "#>" if x in out[0]), re.sub(r"\d+$", "", out[0]) + part]
        out.append(next((w for w in ways if w in known), ways[0]))
    return [x for a in out for x in (_members(a, known) if a != address and a not in known else [a])]


# ---- the label

def _guessed(asked: Iterable[str], records: Iterable[Any]) -> list[str]:
    """The parts the answer crosses by itself: it cites two sides of one that a reply stopped at because the store pairs no pads there."""
    sides: dict[str, dict[str, set[str]]] = defaultdict(dict)
    for r in records:
        for u in (r.get("uncrossed") or []) if isinstance(r, Mapping) else []:
            sides[u["part"]][u["side"][0]] = set(u["side"])
    cited = set(asked)
    return sorted(part for part, of in sides.items() if any((a - b) & cited and (b - a) & cited for a, b in combinations(of.values(), 2)))


def label(message: str, records: Iterable[Any], question: str | None = None) -> Label:
    """The label of an answer: `records` are the `printed` records of its session's ledger, None for one that is lost. `question` is what
    the engineer asked, None where it is not on record."""
    from .factstore import store as st
    cited, records = cites(message), list(records)
    rows, hops, last = defaultdict(list), defaultdict(list), {}
    held, lost = 0, 0
    for n, record in enumerate(records):
        printed = record.get("printed") if isinstance(record, Mapping) else None
        if not isinstance(printed, list) or not all(isinstance(e, Mapping) and isinstance(e.get("a"), str) for e in printed):
            lost += 1
            continue
        held += 1
        for e in printed:
            (hops if e.get("how") == "hop" else rows)[e["a"]].append(e)
            if last.get(e["a"], (None,))[0] != n:
                last[e["a"]] = (n, [])
            last[e["a"]][1].append(e)       # after a rebuild the row printed last says what is stale
    of = {**hops, **rows}                   # a hop counts only where no row states the address
    on_page, on_line = defaultdict(list), []
    for e in (e for es in of.values() for e in es):
        for c in e.get("cites") or []:
            if isinstance(c, Mapping) and c.get("page"):
                on_page[c["page"]].append((e, c))
            elif isinstance(c, Mapping) and isinstance(c.get("line"), int):
                on_line.append((e, c))

    asked = list(dict.fromkeys(x for c in cited for x in ([c] if c in of else cites(c) or [c])))
    backing: list[Mapping] = []
    stated: list[Mapping] = []              # the rows cited by their address: a page of a schematic is half the board
    unprinted = []
    for c in asked:
        if c in of:
            backing += of[c]
            stated += of[c]
        elif _addresses().fullmatch(c):
            members = _members(c, of)
            missing = [x for x in members if x not in of]
            backing += [e for x in members for e in of.get(x, ())]
            stated += [e for x in members for e in of.get(x, ())]
            unprinted += [c] if len(missing) == len(members) else missing
        else:
            page, lines = PAGE_CITE.fullmatch(c), FILE_CITE.fullmatch(c)
            hits = _page_rows(page.group(1) or "", on_page[int(page.group(2))]) if page else \
                _line_rows(lines.group(1), int(lines.group(2)), int(lines.group(3) or lines.group(2)), on_line) if lines else []
            backing += hits
            unprinted += [] if hits else [c]
    stated += [e for e in backing if not stated or e["a"].split(":")[0] not in BOARD_KINDS]

    parts = {"part:" + e["a"].partition(":")[2].rpartition(":")[0] for e in stated if e["a"].startswith("pad:")} - {e["a"] for e in stated}
    of_pads = [e for a in sorted(parts) for e in rows.get(a, ()) if e.get("prov") not in (None, "proposed")]    # whose pad it is: 0R, 4K7
    stated += of_pads
    backing += of_pads

    provs = {e.get("prov") for e in backing}
    sure = backing and not unprinted and not lost and provs <= set(st.contract()["provenance"])
    marks = [e for a in dict.fromkeys(e["a"] for e in backing) for e in last[a][1]]
    stale = {f for e in marks if e.get("mark") == "stale" for f in e.get("files") or [e["a"]]}
    unknown = len({e["a"] for e in marks if e.get("mark") not in ("fresh", "stale")})
    unearned = []
    if sure:
        unearned = ["a file changed under a cited row"] if stale else []
        unearned += support.unearned(claims(message), question, stated, records)
    guessed = _guessed([x for c in asked for x in (_members(c, of) if _addresses().fullmatch(c) else ())], records)
    notes = [text for text, holds in (
        ("the answer cites nothing", not asked),
        ("no reply is on record for this session", not held and not lost),
        (f"{lost} of the session's records {'is' if lost == 1 else 'are'} missing or damaged", lost),
        ("a cited row has no provenance", bool(backing) and not provs <= set(st.contract()["provenance"])),
        (f"the atlas holds no path through {_some(tuple(guessed))}: the answer's own step", guessed),
        (f"freshness not known for {unknown} cited", unknown)) if holds]
    if not sure:
        return Label(UNVERIFIED, tuple(sorted(stale)), tuple(unprinted), tuple(notes))
    weakest = st.weakest([*provs, *(["proposed"] if guessed else [])])
    held_back = unearned and weakest != "proposed"
    return Label(UNVERIFIED if held_back else weakest, tuple(sorted(stale)), tuple(unprinted), (*notes, *(unearned if held_back else ())),
                 weakest if held_back else None)


def _some(items: tuple[str, ...]) -> str:
    more = len(items) - SHOWN
    return ", ".join(items[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def line(result: Label) -> str:
    """The one line the engineer sees after the answer."""
    out = [f"atlas label: {result.label}" + (f" (the rows it cites: {result.rows})" if result.rows else "")]
    if result.stale:
        out.append("stale: " + _some(result.stale))
    if result.unprinted:
        out.append("cited but not printed by the atlas in this session: " + _some(result.unprinted))
    return " ".join("; ".join(out + list(result.notes)).split())


# ---- a stored transcript

def text_of(content: Any) -> str:
    """The text of a tool's reply, however it is wrapped: a string, a content block or a list of them."""
    if isinstance(content, str):
        return content
    if isinstance(content, Mapping):
        return text_of(content.get("text") or content.get("content") or "")
    return "\n".join(text_of(x) for x in content) if isinstance(content, list) else ""


def record_id(reply: str) -> str | None:
    """The id of the reply's record, from its footer: its last line. A row may hold anything, an id included."""
    lines = reply.strip().splitlines()
    found = RECORD_ID.findall(lines[-1]) if lines else []
    return found[-1] if found else None


class Turn(NamedTuple):
    called: bool                    # an atlas call since the last prompt
    message: str                    # the final message
    replies: list[str]              # every atlas reply of the session, a subagent's included
    prompt: str | None = None       # what the engineer asked, where the transcript holds it


def read_turn(lines: Iterable[str]) -> Turn:
    """The last turn of a transcript: `claude -p --output-format stream-json`, or the file Claude Code keeps of a session."""
    called, message, message_id, prompt = False, "", None, None
    calls: set[str] = set()
    replies: list[str] = []
    for raw in lines:
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "result" and isinstance(event.get("result"), str):
            message = event["result"]
        said = event.get("message")
        if event.get("type") not in ("user", "assistant") or not isinstance(said, dict):
            continue
        content = said.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else [{"type": "text", "text": content}]
        inner = bool(event.get("parent_tool_use_id") or event.get("isSidechain"))
        if event["type"] == "user" and not inner and not event.get("isMeta") and any(b.get("type") == "text" for b in blocks) \
                and not any(b.get("type") == "tool_result" for b in blocks) and "<task-notification>" not in text_of(content):
            called, message, prompt = False, "", text_of(content)       # a report from a background subagent goes on with the turn that asked for it
        for b in blocks:
            if b.get("type") == "tool_use" and str(b.get("name")).startswith(PREFIX):
                called = True
                calls.add(str(b.get("id")))
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                replies.append(text_of(b.get("content")))
            elif b.get("type") == "text" and event["type"] == "assistant" and not inner:
                same = said.get("id") is not None and said.get("id") == message_id
                message, message_id = (message + "\n" if same else "") + str(b.get("text")), said.get("id")
    return Turn(called, message, replies, prompt)


def read_record(atlas_dir: Path, rid: str) -> dict | None:
    """The record the server wrote for one reply, or None when it is gone or damaged."""
    try:
        record = json.loads((Path(atlas_dir) / "session" / "printed" / f"{rid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and record.get("id") == rid and isinstance(record.get("printed"), list) else None


def record_from_text(reply: str) -> dict:
    """What a reply printed, read back from its text, for a run stored before the server kept records. A row is
    `address | value | cites | provenance | freshness`; an address in a walk or crossing line is a hop."""
    from .factstore import store as st
    known = set(st.contract()["provenance"])
    lines = reply.strip().splitlines()
    foot = dict(re.findall(r"\b(walk|weakest): ([a-z-]+)", lines[-1])) if lines else {}
    weakest = foot.get("walk") or foot.get("weakest")
    printed = []
    for text in lines:
        cells = text.split(" | ")
        at = next((i for i in range(len(cells) - 2, 2, -1) if re.match(r"(?:fresh|unknown|stale\(.*\))$", cells[i + 1])), None)
        if at and _addresses().fullmatch(cells[0]):
            mark, _, files = cells[at + 1].partition("(")
            cited = cells[at - 1].split("; ")
            pages, places = [re.match(r"(\S+) p(\d+)\b", c) for c in cited], [FILE_CITE.fullmatch(c) for c in cited]
            printed.append({"a": cells[0], "how": "row", "prov": cells[at] if cells[at] in known else None, "mark": mark,
                            "files": [f for f in files.rstrip(")").split(",") if f],
                            "cites": [{"src": f"src:doc:{m.group(1)}", "page": int(m.group(2))} for m in pages if m]
                            + [{"src": f"src:fw:{m.group(1)}", "path": m.group(1), "line": int(m.group(2)),
                                "end": int(m.group(3) or m.group(2))} for m in places if m]})
        elif re.match(r"(?:walk|crosse[sd]|stop)\b", text):
            printed += [{"a": a, "how": "hop", "prov": weakest if weakest in known else None, "mark": "fresh", "files": [], "cites": []}
                        for _, a in _find_addresses(text)]
    return {"printed": printed}


def transcript(lines: Iterable[str], atlas_dir: Path | None = None, message: str | None = None, question: str | None = None) -> Label | None:
    """The label of a stored run's answer, None when its last turn made no atlas call. `lines` are the transcript's; `atlas_dir` is where
    its server wrote the records, and a reply whose record is not there is read from its text; `message` replaces the final message, and
    `question` is what was asked, where the transcript does not hold it."""
    turn = read_turn(lines)
    if not turn.called:
        return None
    records = []
    for reply in turn.replies:
        rid = record_id(reply)
        records.append(support.kept((read_record(atlas_dir, rid) if atlas_dir and rid else None) or record_from_text(reply), reply))
    return label(turn.message if message is None else message, records, turn.prompt or question)
