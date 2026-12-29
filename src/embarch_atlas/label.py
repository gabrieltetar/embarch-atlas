"""The label of an answer, computed from what it cites and what the atlas printed in that session. Package P6.

    label(cites(message), records)      the answer of a live session, `records` from its ledger (labelhook.py)
    transcript(lines, atlas_dir)        the answer of a stored run
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple

UNVERIFIED = "llm-unverified"
PREFIX = "mcp__embarch-atlas__"
SHOWN = 4                           # cites or files named on the line before "and n more"
WIDEST = 30                         # pages a range may span; a wider one counts by its two ends
NAME_WORDS = 6

RECORD_ID = re.compile(r"\bpr-[0-9a-f]{12}\b")
# "p7", "p. 7", "page 7", "pp. 3-4", "pages 3, 4 and 7". A capital P needs its dot or its word: P3 is a connector.
PAGE = re.compile(r"(?<![\w.\-])(?:(?:(?i:pages)|[pP]p\.?)\s*(?P<many>\d+(?:\s*(?:,|-|–|—|&|and|to)\s*\d+)*)"
                  r"|(?:(?i:page)[\s=]*|(?i:pg)\.?\s*|[pP]\.\s*|p ?)(?P<one>\d+(?:\s*[-–—]\s*\d+)?))(?!\.?\w)")
PAGE_CITE = re.compile(r"(?:(.+) )?p(\d+)")
RANGE = re.compile(r"(\d+)(?:\s*(?:-|–|—|to)\s*(\d+))?")
SAME_DOC = re.compile(r"[\s,;&()`*]*(?:and|or)?[\s`*(]*")
AFTER = re.compile(r"[\s`*]+(of|in)\s+(?:(?:the|its)\s+)?")

# What may stand between a document's name and its page.
JOIN = re.compile(r"(?:[\s,:(\[#|`*\"'“”]|(?<![\w-])(?:on|at|see))+$")
LOCATOR = re.compile(r"(?:§\s*|\b(?:section|sec\.|table|figure|fig\.|chapter)\s+)[\w.\-]+$", re.I)
KIND = r"data\s?sheet|document|doc|pdf|file"
REVISION = r"(?:rev(?:ision)?|ver(?:sion)?)\b\.?\s*[\w.]+|[vr]\d[\d.]*"
TAIL = re.compile(rf"(?<![\w.\-/@])(?:(?i:{KIND}|{REVISION})|[A-Z])\)?$")
HEAD = re.compile(rf"[\s,(]*((?i:{KIND}|{REVISION}))(?!\w)")
KIND_WORD = re.compile(rf"(?<!\S)(?:{KIND})(?!\S)", re.I)
STOP = set("a an and are as at both by for from gives in is its of on or per say says see states that the this to via was with".split())
QUOTES = "`*_\"'“”()[]{},;:|"
EXTENSION = re.compile(r"\.(?:pdf|md|txt|html?|docx?|xlsx?|csv|svd)\b")
MARKED = re.compile(r"[\s_.(-]+(?:rev(?:ision)?|ver(?:sion)?)[\s._-]*(\d+(?:\.\d+)*[a-z]?|[a-z])(?![a-z0-9])"
                    r"|[\s_.(-]+[vr](\d+(?:\.\d+)*)[\s)]*$|@([\w.]+)|[\s_-]([a-z])$")


class Label(NamedTuple):
    label: str                      # the weakest cited row's provenance, or llm-unverified
    stale: tuple[str, ...]          # the files that moved under a cited row
    unprinted: tuple[str, ...]      # each cite no reply printed
    notes: tuple[str, ...] = ()     # what else the engineer should know of it


# ---- what a message cites

@lru_cache(maxsize=1)
def _addresses() -> re.Pattern:
    from .factstore import store as st
    kinds = "|".join(sorted(st.contract()["kinds"], key=len, reverse=True))
    return re.compile(rf"(?<![\w:/.\-])(?:{kinds}):(?:(?!->|[,/](?:{kinds}):)[\w.+/$,@%#!~>:\-])+", re.A)


def _is_name(word: str) -> bool:
    """A word that names a document by itself: `hull-schematic-a`, `notes.pdf`, `RM0394`."""
    return bool(re.search(r"[^\W\d_]", word) and (re.search(r"\w[-_/@.:]+\w", word) or re.search(r"\d", word)))


def _name_before(text: str) -> str:
    """The document named right before a page, or "": never one named further off, which may be another document."""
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
    # "3.6 V (p. 7)" and "the datasheet, p. 7" name no document.
    return " ".join(core + tail) if re.search(r"[^\W\d_]{2}", " ".join(core)) else ""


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


def cites(message: str) -> list[str]:
    """The addresses and the document pages a final message names, in order: `pad:hull:U1:2`, `hull-schematic-a p6`.
    A page with no document beside it is `p6`, which no reply can have printed."""
    found = [(m.start(), m.group().rstrip(".,:!>#~/")) for m in _addresses().finditer(message)]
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
    return list(dict.fromkeys(c for _, c in sorted(found, key=lambda x: x[0])))


# ---- whether a page is the page a row cites

@lru_cache(maxsize=4096)
def _spelling(name: str) -> tuple[tuple[str, ...], str | None]:
    """A document's name without case, punctuation and file extension, and its revision mark."""
    name = re.sub(r"^src:\w+:", "", name)
    name = EXTENSION.sub("", re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), name).lower())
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
    return any(_same(name, n) for n in _names(src, path)) or bool(path) and name.lower().endswith("/" + path.lower())


def _page_rows(doc: str, entries: list[tuple[Mapping, Mapping]]) -> list[Mapping]:
    for name in dict.fromkeys([doc, " ".join(KIND_WORD.sub(" ", doc).split())]):       # "x datasheet" is x when no x-datasheet is
        hits = [e for e, c in entries if e["a"] == name or _is_source(name, str(c.get("src")), str(c.get("path") or ""))]
        if name and hits:
            return hits
    return []


# ---- the label

def label(cited: Iterable[str], records: Iterable[Any]) -> Label:
    """The label of an answer: `records` are the `printed` records of its session's ledger, None for one that is lost."""
    from .factstore import store as st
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
    on_page = defaultdict(list)
    for e in (e for es in of.values() for e in es):
        for c in e.get("cites") or []:
            if isinstance(c, Mapping) and c.get("page"):
                on_page[c["page"]].append((e, c))

    asked = list(dict.fromkeys(x for c in cited for x in ([c] if c in of else cites(c) or [c])))
    backing: list[Mapping] = []
    unprinted = []
    for c in asked:
        doc = PAGE_CITE.fullmatch(c)
        hits = of.get(c) or (_page_rows(doc.group(1) or "", on_page[int(doc.group(2))]) if doc else [])
        backing += hits
        if not hits:
            unprinted.append(c)

    provs = {e.get("prov") for e in backing}
    sure = backing and not unprinted and not lost and provs <= set(st.contract()["provenance"])
    marks = [e for a in dict.fromkeys(e["a"] for e in backing) for e in last[a][1]]
    stale = {f for e in marks if e.get("mark") == "stale" for f in e.get("files") or [e["a"]]}
    unknown = len({e["a"] for e in marks if e.get("mark") not in ("fresh", "stale")})
    notes = [text for text, holds in (
        ("the answer cites no address or document page", not asked),
        ("no reply is on record for this session", not held and not lost),
        (f"{lost} of the session's records {'is' if lost == 1 else 'are'} missing or damaged", lost),
        ("a cited row has no provenance", bool(backing) and not provs <= set(st.contract()["provenance"])),
        (f"freshness not known for {unknown} cited", unknown)) if holds]
    return Label(st.weakest(provs) if sure else UNVERIFIED, tuple(sorted(stale)), tuple(unprinted), tuple(notes))


def _some(items: tuple[str, ...]) -> str:
    more = len(items) - SHOWN
    return ", ".join(items[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def line(result: Label) -> str:
    """The one line the engineer sees after the answer."""
    out = [f"atlas label: {result.label}"]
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


def read_turn(lines: Iterable[str]) -> Turn:
    """The last turn of a transcript: `claude -p --output-format stream-json`, or the file Claude Code keeps of a session."""
    called, message, message_id = False, "", None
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
            called, message = False, ""     # a report from a background subagent goes on with the turn that asked for it
        for b in blocks:
            if b.get("type") == "tool_use" and str(b.get("name")).startswith(PREFIX):
                called = True
                calls.add(str(b.get("id")))
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                replies.append(text_of(b.get("content")))
            elif b.get("type") == "text" and event["type"] == "assistant" and not inner:
                same = said.get("id") is not None and said.get("id") == message_id
                message, message_id = (message + "\n" if same else "") + str(b.get("text")), said.get("id")
    return Turn(called, message, replies)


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
            pages = [re.match(r"(\S+) p(\d+)\b", c) for c in cells[at - 1].split("; ")]
            printed.append({"a": cells[0], "how": "row", "prov": cells[at] if cells[at] in known else None, "mark": mark,
                            "files": [f for f in files.rstrip(")").split(",") if f],
                            "cites": [{"src": f"src:doc:{m.group(1)}", "page": int(m.group(2))} for m in pages if m]})
        elif re.match(r"(?:walk|crosse[sd]|stop)\b", text):
            printed += [{"a": m.group().rstrip(".,:"), "how": "hop", "prov": weakest if weakest in known else None, "mark": "fresh",
                         "files": [], "cites": []} for m in _addresses().finditer(text)]
    return {"printed": printed}


def transcript(lines: Iterable[str], atlas_dir: Path | None = None, message: str | None = None) -> Label | None:
    """The label of a stored run's answer, None when its last turn made no atlas call. `lines` are the transcript's; `atlas_dir` is where
    its server wrote the records, and a reply whose record is not there is read from its text; `message` replaces the final message."""
    turn = read_turn(lines)
    if not turn.called:
        return None
    records = []
    for reply in turn.replies:
        rid = record_id(reply)
        records.append((read_record(atlas_dir, rid) if atlas_dir and rid else None) or record_from_text(reply))
    return label(cites(turn.message if message is None else message), records)
