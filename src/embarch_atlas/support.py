"""Whether the rows an answer cites say what the answer says. A cite proves only that a row was printed; this proves the row bears the answer.

    read_reply(text)                          what a reply says beside its addresses: each row's value, its joins, whether it was whole
    unearned(message, question, rows, records)   why the cited rows do not carry the answer, nothing when they do

It is lexical and errs one way: what it cannot find in a cited row is the answer's own word, and the label says so. It cannot tell that a
row was read wrongly when the row holds every word of the answer."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Iterable, Iterator, Mapping, NamedTuple

SHOWN = 4
ADDRESS = re.compile(r"[a-z]+:(?:[^\s|>,;()\[\]]|(?<=\S)>(?=\S))+")
MARK_CELL = re.compile(r"(?:fresh|unknown|stale\(.*\))$")
SIGNAL_WALK = re.compile(r"(?:walk (?:signal|applies): |cross signal: )(.*)")
SUPPLY = re.compile(r"\+|\d+v\d*(?:_|$)|v(?:cc|dd|ss|bat|bus|in)|[adp]?gnd|.*gnd$", re.I)

# Words that link names and say nothing of the hardware by themselves. Any other word must stand in a cited row: `high`, `input`, `disabled`,
# `pull-up` and every name and number are what an answer is about.
LINKING = set("""
a an the this that these those it its they them their there here which who what where when while if then so as and or but also both each all any
every one two is are was were be been being am has have had having do does did done will would can could may might should must of in on at by to
from for with into onto over under between through via across after before per about than because since thus hence therefore i we you your my our
yes same such other more most see note e.g i.e eg ie etc ok so just directly respectively namely
answer atlas row rows fact facts cite cites cited source sources lookup table figure section page pages sheet schematic datasheet manual reference
document documents file line lines code firmware image build built board hardware device part parts component pin pins pad pads ball balls net nets
signal rail terminal side node wire name names named called label labelled labeled value values number figure unit result
connect connects connected connection connecting wired wires tie ties tied join joins joined go goes going lead leads leading reach reaches run runs
land lands sit sits lie lies come comes feed feeds fed carry carries route routes routed attach attached
give gives given say says said state states stated show shows shown list lists listed read reads specify specifies specified define defines defined
set sets use uses used using take takes taken make makes call calls get gets hold holds held return returns select selects selected mean means
yes according correspond corresponds corresponding equal equals
mcu microcontroller chip resistor capacitor inductor connector transistor diode crystal regulator converter module sensor driver switch ic
""".split())
NEGATIVE = re.compile(r"\b(?:no|none|not|never|nothing|neither|nor|without|only|cannot|absent|missing|lacks?|unconnected|unused|unrouted|false)\b|n['’]t\b", re.I)
UNKNOWN = re.compile(r"\W*(?:unknown|undetermined|not (?:known|stated|specified|documented|given)|can(?:not|['’]t) (?:be )?(?:determined?|tell|say))\b", re.I)
# The answer's own word that a step of it is not from a row.
OWN_STEP = re.compile(r"\b(?:inferred|infer|inference|assum(?:e|es|ed|ing|ption|ptions)|guess(?:ed|ing)?|unconfirmed|unverified|"
                      r"not (?:yet )?(?:been )?(?:confirmed|verified|proven))\b", re.I)
HEDGED = re.compile(r"\b(?:presumabl[ey]|presumed|probabl[ey]|likely|i think|i believe|i suspect|only the first \w+)\b", re.I)
# What it says it left out. That is what it is asked to do, so it costs nothing unless the answer rests on it: said in the answer itself.
LEFT_OUT = re.compile(r"\b(?:not|never|n['’]t) (?:\w+ )?(?:confirm|verif[yi]|check|trace|test|open|look|read|investigate|follow)\w*\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
YES = re.compile(r"\W*(?:yes|true)\b\W*", re.I)

SCALE = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
UNITS = {"ohms": "ohm", "ohm": "ohm", "Ohm": "ohm", "Ω": "ohm", "Ω": "ohm", "R": "ohm", "V": "V", "A": "A", "W": "W", "Hz": "Hz", "HZ": "Hz", "F": "F",
         "H": "H", "s": "s", "sec": "s", "%": "%", "ppm": "ppm", "°C": "degC", "degC": "degC", "C": "degC", "dB": "dB", "bit": "bit", "bits": "bit"}
UNIT = "|".join(sorted(map(re.escape, UNITS), key=len, reverse=True))
QUANTITY = re.compile(rf"(?<![\w.])(?P<n>[-−]?\+?\d+(?:\.\d+)?)[ \u00a0\u202f-]?(?:(?P<p>[pnuµμmkKMG]?)(?P<u>{UNIT})|(?P<q>[kKM]))(?![\w])")
KEY_UNITS = {"ohms": "Ω", "ohm": "Ω", "v": "V", "a": "A", "w": "W", "hz": "Hz", "s": "s", "f": "F", "h": "H", "pct": "%", "ppm": "ppm"}
KEY_UNIT = re.compile(r"_(?P<p>[pnumk]|mega)?(?P<u>ohms?|v|a|w|hz|s|f|h|pct|ppm)$")
HEX = re.compile(r"(?<![\w.])(?:0x([0-9a-fA-F]+)|([0-9][0-9a-fA-F]*)h)(?![\w])")
PLAIN = re.compile(r"(?<![\w.])[-−]?\+?\d+(?:\.\d+)?(?![\w]|\.\d)")
WORD = re.compile(r"[+/]?[^\W_][\w.+/\-]*[\w+]|[+/]?[^\W_]")
DIRECTION = re.compile(r"\b([A-Z]{1,3})\s*(?:->|→|\bto\b)\s*([A-Z]{1,3})\b")           # A to B, RX to TX: the sides of a part


# ---- what a reply says

def cells(line: str) -> tuple[str, str] | None:
    """The address and the value of a row, None for a line that is no row."""
    parts = line.split(" | ")
    at = next((i for i in range(len(parts) - 2, 2, -1) if MARK_CELL.match(parts[i + 1])), None)
    return (parts[0], " | ".join(parts[1:at - 1])) if at and ADDRESS.fullmatch(parts[0]) else None


def read_reply(text: str) -> dict:
    """`says`: each row's value. `joins`: the addresses one walk or crossing leads through, in one state. `whole`: every row the lookup
    found is in this reply, and it ended `answered`."""
    says: dict[str, str] = {}
    joins, more, answered = [], False, False
    for line in text.splitlines():
        row = cells(line)
        if row:
            says[row[0]] = row[1]
        elif m := SIGNAL_WALK.match(line):
            path = m.group(1).split(" | ")[0]
            joins.append([a.rstrip(".,:") for a in ADDRESS.findall(path) if not a.startswith("part:") or line.startswith("walk applies")])
        elif line.startswith(("more:", "only the first")):
            more = True
        elif line.startswith("end: "):
            answered = line.startswith("end: answered")
    return {"says": says, "joins": [j for j in joins if len(j) > 1], "whole": answered and not more}


def kept(record: Mapping[str, Any], reply: str) -> dict:
    """A reply's record with what its text says, as the label needs both."""
    said = read_reply(reply)
    printed = [{**e, "says": said["says"][e["a"]]} if isinstance(e, Mapping) and e.get("a") in said["says"] else e for e in record["printed"]]
    return {**record, "printed": printed, "joins": said["joins"], "whole": said["whole"]}


# ---- what an answer claims

class Claims(NamedTuple):
    texts: list[str]                # what the answer says of the hardware
    keyed: list[tuple[str, Any]]    # the fields of an answer that names several
    says: list[str]                 # the answer with the line that says what it rests on
    prose: str = ""                 # what a message with a JSON answer says around it


def leaves(value: Any) -> Iterator[Any]:
    if isinstance(value, Mapping):
        value = list(value.values())
    if isinstance(value, list):
        for x in value:
            yield from leaves(x)
    elif value is not None and value != "":
        yield value


def with_key(key: str, value: Any) -> Any:
    """A field's value with what its name adds: `on_rail: true` says "on rail", and `load_ma: 3` says 3 mA."""
    if value is True:
        return key.replace("_", " ")
    unit = KEY_UNIT.search(key)
    if unit and isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value} {unit['p'] or ''}{KEY_UNITS[unit['u']]}".replace(" mega", " M")
    return value


def claims(answers: list[dict], prose: str) -> Claims:
    """`answers` are a message's JSON answers, `prose` is the rest of it without its cites."""
    if not answers:
        told = [x for x in SENTENCE.split(prose) if re.search(r"\w", x) and not (LEFT_OUT.search(x) and re.search(r"\bi\b", x, re.I))]
        return Claims(told, [], told)
    texts, keyed, basis = [], [], []
    for a in answers:
        items = a.get("items")
        if isinstance(items, Mapping):
            keyed += items.items()
            items = [with_key(key, x) for key, x in items.items()]
        values = [a.get("answer"), items]
        if a.get("value") not in (None, ""):
            values.append(f"{a['value']} {a.get('unit') or ''}".strip())
        texts += [{True: "yes", False: "no"}[x] if isinstance(x, bool) else str(x) for x in leaves(values)]
        basis += [str(x) for x in leaves(a.get("basis"))]
    if not texts and any("answer" in a for a in answers):
        texts = ["unknown"]
    texts = list(dict.fromkeys(texts))
    return Claims(texts, keyed, texts + basis, prose)


# ---- words, names and numbers

ONE_WORD = {"typical": "typ", "minimum": "min", "maximum": "max", "installed": "fitted"}


def stem(word: str) -> str:
    word = ONE_WORD.get(word.lower(), word.lower())
    for end in ("ings", "ing", "ies", "ied", "ed", "es", "s", "e"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            return word[:-len(end)]
    return word


def number(text: str) -> float:
    return float(text.replace("−", "-").replace("+", ""))


class Said:
    """The words and numbers of some text, to look a claim up in."""

    def __init__(self, texts: Iterable[str], documents: Iterable[str] = ()):
        self.texts = list(texts)
        self.documents = {flat(x) for d in documents for x in (d.rsplit(":", 1)[-1], d.rsplit("/", 1)[-1], d.rsplit("/", 1)[-1].rsplit(".", 1)[0])}
        self.names: set[str] = set()
        self.stems: set[str] = set()
        self.letters: set[str] = set()
        self.quantities: list[tuple[float, str]] = []
        self.numbers: list[float] = []
        for t in self.texts:
            for w in re.split(r"[\s:=|,;()\[\]{}\"'`<>]+", t):
                pieces = [w, *re.split(r"[_/.#@!%\-]+", w)]
                self.names |= {p.lower().strip(".+") for p in pieces if p} | {w.lower()}
                self.stems |= {stem(p) for p in pieces if p.isalpha()}
                self.letters |= {p for p in pieces if len(p) == 1}
            for m in QUANTITY.finditer(re.sub(r"\b(\d+)([kKMR])(\d+)\b", r"\1.\3\2", t)):       # 4K7
                self.quantities.append((number(m["n"]) * SCALE[m["p"] or m["q"] or ""], UNITS.get(m["u"] or "", "")))
            self.numbers += [float(int(a or b, 16)) for a, b in HEX.findall(t)]
            self.numbers += [number(x) for x in PLAIN.findall(re.sub(r"[:=#,]", " ", t))]
        self.apart = [(number(x), UNITS[u]) for t in self.texts for u in re.findall(rf"[\])] ?({UNIT})(?!\w)", t) for x in PLAIN.findall(t)]
        self.assigned = [number(x) for t in self.texts for x in re.findall(r"= ?(-?\d+(?:\.\d+)?)(?![\w.])", t)]

    def quantity(self, n: float, unit: str) -> bool:
        return any(near(n, x) and (u == unit or not u or not unit) for x, u in self.quantities) or any(near(n, x) for x in self.assigned) \
            or any(near(n, x) and u == unit for x, u in self.apart)

    def plain(self, n: float) -> bool:
        return any(near(n, x) for x in self.numbers) or any(near(n, x) for x, _ in self.quantities)

    def name(self, word: str) -> bool:
        w = word.lower()
        return flat(w) in self.documents or w in self.names or w.strip(".+") in self.names or w.strip("/.") in self.names


def near(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-15)


def is_name(word: str) -> bool:
    return bool(re.search(r"[\d_]", word) or len(word) == 1 and word.isupper() or word.isupper() and len(word) > 1 or re.search(r"[a-z][A-Z]", word)
                or word[0] in "+/")


def missing(text: str, said: Said) -> list[str]:
    """What a text says that no cited row does: numbers with their unit, names, and every word that is not a linking one."""
    out = []

    def take(pattern: re.Pattern, holds) -> None:
        nonlocal text
        for m in pattern.finditer(text):
            if not holds(m):
                out.append(m.group().strip())
        text = pattern.sub(" ", text)

    take(HEX, lambda m: said.plain(int(m[1] or m[2], 16)))
    take(QUANTITY, lambda m: said.name(m.group().replace(" ", "")) or
         said.quantity(number(m["n"]) * SCALE[m["p"] or m["q"] or ""], UNITS.get(m["u"] or "", "")))
    take(PLAIN, lambda m: said.plain(number(m.group())))
    for m in WORD.finditer(re.sub(r"['’]s\b", "", text)):
        w = m.group().rstrip(".-/")
        if not w or w.lower() in LINKING and not (len(w) == 1 and w.isupper()):
            continue
        if len(w) == 1 and w.isupper():
            ok = w in said.letters
        elif is_name(w):
            ok = said.name(w)
        else:
            ok = said.name(w) or all(p.lower() in LINKING or stem(p) in said.stems for p in re.split(r"[-/.]", w) if p)
        if not ok:
            out.append(w)
    return list(dict.fromkeys(out))


# ---- which rows belong together

def address_name(address: str) -> str:
    """The name an answer writes for an address: `LAMP_EN` for net:hull:LAMP_EN, `U1:2` for a pad."""
    from .factstore import store as st
    head = address.split("#", 1)[0]
    parts = head.split(":", 2)
    return st.unesc(parts[-1])


class Joins:
    """The nets, pads and pins the replies join. A part of more than two pads joins nothing unless a walk went through it, and a supply
    net ends a path: half the board is on it."""

    def __init__(self, records: Iterable[Mapping[str, Any]]):
        self.next: dict[str, set[str]] = defaultdict(set)
        self.pads: dict[str, set[str]] = defaultdict(set)       # by part
        self.on: dict[str, set[str]] = defaultdict(set)         # the pads a net's own whole reply lists
        self.whole: set[str] = set()
        for r in records:
            here = [e for e in r.get("printed") or [] if e.get("says") is not None]
            for e in here:
                a, says = e["a"], e["says"]
                if a.startswith("pad:"):
                    self.pads[a.rpartition(":")[0]].add(a)
                    for key in ("net", "pin"):
                        if m := re.search(rf"\b{key}=({key}:\S+)", says):
                            self.link(a, m.group(1))
                            if key == "net":
                                self.on[m.group(1)].add(a)
                elif a.startswith("use:") and ":pin:" in a:
                    self.link(a, "pin:" + a.split(":pin:", 1)[1].split("#")[0])
            nets = [e["a"] for e in here if e["a"].startswith("net:")]
            if r.get("whole") and r.get("tool", "net") == "net" and len(nets) == 1:
                self.whole.add(nets[0])
            for path in r.get("joins") or []:
                wire = [a for a in path if a.split(":")[0] in ("net", "pad", "pin")]
                ends = path if any(a.startswith(("type:", "chip:")) for a in path) else wire
                for a, b in zip(ends, ends[1:]):
                    self.link(a, b)
        for pads in self.pads.values():
            if len(pads) == 2 and {p.rpartition(":")[2] for p in pads} in ({"1", "2"}, {"A", "K"}, {"A", "C"}):
                self.link(*pads)

    def link(self, a: str, b: str) -> None:
        a, b = self.key(a), self.key(b)
        self.next[a].add(b)
        self.next[b].add(a)

    @staticmethod
    def key(a: str) -> str:
        return "pin:" + a.rpartition(":")[2].lower() if a.startswith("pin:") else a

    def reach(self, starts: Iterable[str]) -> set[str]:
        starts = {self.key(a) for a in starts}
        seen, todo = set(starts), list(starts)
        while todo:
            a = todo.pop()
            if a.startswith("net:") and a not in starts and SUPPLY.match(address_name(a)):
                continue
            new = self.next[a] - seen
            seen |= new
            todo += new
        return seen

    def dead_end(self, net: str) -> bool:
        """Whether the whole list of a net's pads shows that it goes nowhere: one part on it, test points aside."""
        parts = {p.rpartition(":")[0] for p in self.on[net] if not re.match(r"(?:TP|PT)\d", address_name(p.rpartition(":")[0]))}
        return net in self.whole and len(parts) == 1


def flat(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def named_in(text: str, addresses: Iterable[str]) -> set[str]:
    """The nets, pads and pins a text names, a part standing for its pads."""
    words = {w.lower().strip(".") for w in re.split(r"[\s,;:=|()\[\]{}\"'`<>?]+", text)}
    words |= {p for w in words for p in re.split(r"[-/]", w)} | {w.strip("/+") for w in words}
    out = set()
    for a in addresses:
        kind, name = a.split(":")[0], address_name(a).lower()
        if name in words or kind == "pad" and (name.rpartition(":")[0] in words or name.replace(":", "-") in words):
            out.add(a)
    return out


# ---- the verdict

def some(items: Iterable[str]) -> str:
    items = list(items)
    return ", ".join(items[:SHOWN]) + (f" and {len(items) - SHOWN} more" if len(items) > SHOWN else "")


def unearned(claim: Claims, question: str | None, rows: list[Mapping[str, Any]], records: list[Mapping[str, Any]]) -> list[str]:
    """Why the label of the cited `rows` is not the answer's; empty when each thing the answer says stands in them."""
    if not claim.texts:
        return []
    if any(e.get("how") != "hop" and e.get("says") is None for e in rows):
        return ["what a cited row says is not on record"]
    if any(UNKNOWN.match(t) for t in claim.texts):
        return ["the answer says it is not known: no cited row shows that nothing else tells"]
    if m := next((m for t in claim.says for x in (OWN_STEP, HEDGED, LEFT_OUT) if (m := x.search(t))), None) or own_step(claim):
        return [f"the answer says of itself: \"{m.group()}\""]
    says = {e["a"]: f"{e['a']} {e.get('says') or ''}" for e in rows}
    documents = {str(c.get(k) or "") for e in rows for c in e.get("cites") or [] for k in ("src", "path")}
    said, joins, out = Said(says.values(), documents), Joins(records), []

    texts = list(claim.texts)
    if any(YES.match(t) for t in texts):            # a yes says what the question asks
        texts = [t for x in texts if (t := YES.sub("", x))]
        if question:
            texts.append(question)
        else:
            out.append("the answer is a yes, and the question is not on record")
    absent = [t for t in texts if NEGATIVE.search(t)]
    if absent and not all(shown_absent(t, says.values()) for t in absent):
        cited_nets = {a for a in says if a.startswith("net:")}
        ends = cited_nets and all(joins.dead_end(n) for n in cited_nets) and all(NEGATIVE.fullmatch(t.strip(" .")) for t in absent)
        if not ends:
            out.append("the answer says something is absent, and no cited row shows it")
    lost = [w for t in texts for w in missing(NEGATIVE.sub(" ", t), said)]
    if lost:
        out.append("not in the cited rows: " + some(dict.fromkeys(lost)))
    turned = [m.group() for t in texts for m in DIRECTION.finditer(t) if not directed(m, says.values(), joins)]
    if turned:
        out.append("no cited row gives the direction " + some(turned))
    out += misplaced(claim.keyed, says, joins)
    out += other_bound(question or "", texts, says.values())
    if question:
        out += other_image(question, says, records)
        out += beside(question, texts, says, joins)
    return out


def own_step(claim: Claims) -> re.Match | None:
    """Where the text around a JSON answer calls inferred what the answer gives."""
    given = {w.lower() for t in claim.texts for w in WORD.findall(t) if is_name(w)}
    for sentence in SENTENCE.split(claim.prose):
        if (m := OWN_STEP.search(sentence)) and given & {w.lower().rstrip(".") for w in WORD.findall(sentence)}:
            return m
    return None


def shown_absent(text: str, rows: Iterable[str]) -> bool:
    """Whether one cited row has the negative of a text, and with it all else the text says."""
    for m in NEGATIVE.finditer(text):
        after = [ONE_WORD.get(x.lower(), x) for x in re.findall(r"[\w-]+", text[m.end():])[:1]]
        phrase = " ".join([m.group(), *after]).lower()
        if not after or not any(phrase in r.lower() for r in rows):
            return False
    return True


def directed(m: re.Match, rows: Iterable[str], joins: Joins) -> bool:
    """`A to B` must stand so in a row: that a row names both sides says nothing of the way between them. Two nets are a path, which has
    its own check."""
    a, b = m.group(1), m.group(2)
    nets = {address_name(x) for x in joins.next if x.startswith("net:")}
    if a in nets and b in nets:
        return True
    want = re.compile(rf"\b{re.escape(a)}\s*(?:->|→|to)\s*{re.escape(b)}\b")
    return any(want.search(r) for r in rows)


def misplaced(keyed: list[tuple[str, Any]], says: Mapping[str, str], joins: Joins) -> list[str]:
    """A field named after a thing (`r1`, `u12_dir_pin`) takes its value from a row of that thing, or from one the replies join to it."""
    out = []
    for key, value in keyed:
        things = [flat(m) for m in re.findall(r"(?:^|_)([a-zA-Z]+\d+(?:_\d+)?)(?=_|$)", key)]
        things = [t for t in things if any(t in flat(r) for r in says.values())]
        for thing in things[:1]:
            own = {a for a, r in says.items() if thing in flat(r)}
            near_by = joins.reach(own)
            rows = [r for a, r in says.items() if a in own or joins.key(a) in near_by]
            said = Said(rows)
            for x in leaves(value):
                if not isinstance(x, bool) and missing(NEGATIVE.sub(" ", str(x)), said):
                    out.append(f"{x} is cited, but not of {key}")
    return out


BOUND = re.compile(r"\b(min|max|typ)(?:imum|ical(?:ly)?)?\b", re.I)


def other_bound(question: str, texts: list[str], rows: Iterable[str]) -> list[str]:
    """A row that has a minimum, a typical value and a maximum backs the one the answer calls it, or else the one asked for."""
    fields = [{k: Said([v]) for k, v in re.findall(r"\b(min|typ|max)=(\S+(?: [^\s=]+)?)(?= |$)", r)} for r in rows]
    fields = [f for f in fields if f]
    out = []
    for t in texts if fields else ():
        called = {b.lower() for b in BOUND.findall(t)} or {b.lower() for b in BOUND.findall(question)}
        numbers = [(number(m["n"]) * SCALE[m["p"] or m["q"] or ""], UNITS.get(m["u"] or "", ""), m.group()) for m in QUANTITY.finditer(t) if m["u"]]
        for n, unit, shown in numbers if len(called) == 1 else ():
            [bound] = called
            holds = [k for f in fields for k, said in f.items() if said.quantity(n, unit)]
            if holds and bound not in holds:
                out.append(f"{shown} is the {holds[0]} of a cited row, not its {bound}")
    return list(dict.fromkeys(out))


IMAGE_KINDS = ("use", "sym", "prop", "node", "dev", "symb", "regop", "call", "assign", "guard", "const", "unit", "idiom", "link")


def other_image(question: str, says: Mapping[str, str], records: Iterable[Mapping[str, Any]]) -> list[str]:
    """Where the question names one of the images the replies hold, a cited row of the firmware is of that image."""
    def images(addresses: Iterable[str]) -> set[str]:
        return {a.split(":")[1] for a in addresses if a.split(":")[0] in IMAGE_KINDS and a.count(":") > 1}
    held = images(e["a"] for r in records for e in r.get("printed") or [])
    asked = {i for i in held if len(flat(i)) > 3 and flat(i) in flat(question)}
    cited = images(says)
    return [f"the cited firmware rows are of {some(sorted(cited))}, not of {some(sorted(asked))}"] if asked and cited and not asked & cited else []


def beside(question: str, texts: list[str], says: Mapping[str, str], joins: Joins) -> list[str]:
    """What the question names must be in the cited rows, and a net or a pin the answer gives must be joined to it."""
    asked = [w for w in (m.group().rstrip(".-/") for m in WORD.finditer(question)) if re.search(r"[\d_/]", w) and re.search(r"[A-Za-z]", w)
             and not QUANTITY.fullmatch(w) and not HEX.fullmatch(w)]
    body = [flat(r) for r in says.values()]
    if asked and not any(flat(w) in r for w in asked for r in body):
        return ["no cited row is about " + some(dict.fromkeys(asked))]
    if other := of_another(asked, texts, says, joins):
        return other
    nodes = [a for a in says if a.split(":")[0] in ("net", "pad", "pin")]
    nodes += [m for r in says.values() for m in re.findall(r"\bnet:[^\s|]+|\bpin:[^\s|#]+", r)]
    starts = named_in(question, {*nodes, *(p for ps in joins.pads.values() for p in ps)})
    given = {a for t in texts for a in named_in(t, [n for n in nodes if not n.startswith("pad:")])} - starts
    if not starts or not given:
        return []
    reached = joins.reach(starts)
    lone = sorted(address_name(a) for a in given if joins.key(a) not in reached)
    return [f"no reply joins {some(dict.fromkeys(lone))} to what the question names"] if lone else []


def of_another(asked: list[str], texts: list[str], says: Mapping[str, str], joins: Joins) -> list[str]:
    """What the answer gives must stand in a cited row of a thing the question names, or of one the replies join to it: the value of the
    part next to it is a true row too."""
    names = {flat(w) for w in asked}
    own = {a for a, r in says.items() if names & {flat(x) for w in re.split(r"[\s:=|,;()\[\]{}\"'`<>]+", r) for x in (w, *re.split(r"[_/.#@!\-]+", w))}}
    if not own:
        return []
    reached = joins.reach(own | {p for a in own for p in joins.pads.get("pad" + a[4:], ())})
    near_by = [r for a, r in says.items() if a in own or joins.key(a) in reached or "pad" + a[4:] in {p.rpartition(":")[0] for p in reached}]

    def lacks(rows: Iterable[str]) -> set[str]:
        said = Said(rows)
        return {w for t in texts for w in missing(NEGATIVE.sub(" ", t), said)}

    lost = lacks(near_by) - lacks(says.values())
    return [f"cited, but of no thing the question names: {some(sorted(lost))}"] if lost else []
