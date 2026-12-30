"""The drawing against the list the board is ordered from: `part` facts and `bom:<board>:<ref>@ordered`.

Parts that differ alike are one difference. Where a board has more than `MANY`, those of its resistors and capacitors are one finding that
counts them, and the lookup lists them; a chip, a connector or an inductor stays a finding of its own, unless those too are a page or more. Part numbers that differ in punctuation or an order suffix only are one finding a board.
What is compared is the sheet as drawn: a rework or a variant that changes a part is no fault of the order, and one may fix it.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..bomfile import revision_in
from . import probe
from . import store as st
from .circuit import fitted, plain
from .evaluation import absent_side, evaluation, not_run, side

ORDERED = "@ordered"
RULE = "bom-vs-schematic:ordered"
FORM = "mpn-form"
MANY = 12                   # differences a board lists one by one: a page of the lookup
SUFFIX = 4                  # letters and digits an order suffix has at most: TR, T1E3, NOPB
STEM = 6
PASSIVE = re.compile(r"(?:R|RN|RV|C|L|FB)\d")     # listed after the chips, connectors and the rest, whose faults matter most
SMALL = re.compile(r"(?:R|RN|RV|C)\d")            # folded into one finding where there are many
NO_CHIP = re.compile(r"(?:R|RN|RV|C|L|FB|F|D|LED|J|JP|P|CN|CON|X|Y|Q|S|SW|K|BT|TP|FID|MH|H|M)\d")
NAMED = 12
KINDS = {"mpn": "part number", "value": "value", "fitted": "fitted or not", "not-ordered": "drawn and not ordered", "not-drawn": "ordered and not drawn",
         FORM: "part number, in punctuation or an order suffix only"}


@dataclass
class Difference:
    """Parts that differ alike. `drawn` or `line` is empty where one side lacks the part."""
    kind: str
    a: Any
    b: Any
    refs: list[str]
    parts: list[dict] = field(default_factory=list)
    drawn: list[dict] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)


def natural(text: str) -> list:
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", text) if x]


def plain_number(text: Any) -> str:
    return "".join(str(text or "").upper().split())


def same_form(a: Any, b: Any) -> bool:
    """Whether two part numbers that are not the same differ in punctuation, or in an ending a packaging suffix could be, and in nothing
    else. A number that goes on (`..100`, `..1001`) is another part."""
    x, y = sorted((plain(a), plain(b)), key=len)
    more = y[len(x):]
    return bool(x) and (x == y or len(x) >= STEM and y.startswith(x) and len(more) <= SUFFIX and not (x[-1].isdigit() and more[0].isdigit()))


def worded(x: Any, mpn: Any = None) -> str:
    return " ".join(filter(None, [f"{x['n']} {x['u']}" if st.is_quantity(x) else x and str(x), mpn and f"({mpn})"]))


def compared(part: Mapping[str, Any], line: Mapping[str, Any]) -> tuple[str, Any, Any] | None:
    """How a part's line differs from it: what differs, and the two values; the first that explains the rest."""
    p, x, declared = part["v"], line["v"], part["v"].get("replaced") or {}
    if fitted(part) != fitted(line):
        return None if "fitted" in declared else ("fitted", *("fitted" if fitted(f) else "not fitted" for f in (part, line)))
    if not fitted(part):
        return None
    numbers = None if "mpn" in declared or not p.get("mpn") or not x.get("mpn") or plain_number(p["mpn"]) == plain_number(x["mpn"]) else (p["mpn"], x["mpn"])
    if "value" not in declared and p.get("value") is not None and x.get("value") is not None and p["value"] != x["value"]:
        return ("value", worded(p["value"], numbers and numbers[0]), worded(x["value"], numbers and numbers[1]))
    return numbers and (FORM if same_form(*numbers) else "mpn", *numbers)


def is_bought(part: Mapping[str, Any]) -> bool:
    return fitted(part) and bool(part["v"].get("mpn") or part["v"].get("value") or part["v"].get("text"))


def tail(address: str) -> str:
    return address.partition(":")[2]


class Board:
    """One board of a configuration: its parts as the sheet draws them, the drawing's own part data, and the ordered lines."""

    def __init__(self, store: st.Store, config: str, board: str):
        self.store, self.config, self.board = store, config, board
        rev = {h["id"]: b["revision"] for h in store.manifest["hardware"] for b in h["boards"] if b["board"] == board}
        self.revision = rev[config]
        self.alike = [h for h, r in rev.items() if r == rev[config]]
        self.lines = {k.removesuffix(ORDERED): f for k, f in self.held("bom", config).items() if k.endswith(ORDERED)}
        self.own = {k: f for k, f in self.held("bom", config).items() if not k.endswith(ORDERED)}
        self.now = self.held("part", config)
        self.parts = {k: f for h in self.alike for k, f in self.held("part", h).items() if not self.changed(f)} if self.lines else {}

    def held(self, kind: str, config: str) -> dict[str, dict]:
        return {tail(f["a"]): f for f in self.store.select(kind=kind, config=config, held=True) if f["a"].split(":")[1] == self.board}

    def changed(self, fact: Mapping[str, Any]) -> bool:
        """Whether a rework or a variant, not the sheet, makes the part what it is."""
        return any(p.startswith("rw:") for p in fact.get("premises") or []) or \
            any((self.store.sources.get(d) or {}).get("role") == "rework" for d in fact.get("deps") or [])

    def drawn(self, ref: str) -> dict:
        """The fact that states the sheet's side. A part that is proposed for the datasheet it was tied to is as well stated by the
        drawing's own part data, where that gives the same number."""
        part, own = self.parts[ref], self.own.get(ref)
        same = own is not None and own["prov"] != "proposed" and own["v"].get("mpn") == part["v"].get("mpn") and fitted(own) == fitted(part)
        return own if part["prov"] == "proposed" and same and not self.changed(own) else part

    def differences(self) -> list[Difference]:
        out: dict[str, Difference] = {}

        def add(kind: str, a: Any, b: Any, ref: str, part: dict | None, drawn: dict | None, line: dict | None, alike: Any = None) -> None:
            d = out.setdefault(st.canon([kind, a, b, alike]), Difference(kind, a, b, []))
            d.refs.append(tail(ref))
            d.parts += [part] if part else []
            d.drawn += [drawn] if drawn else []
            d.lines += [line] if line else []
        for ref in sorted({*self.parts, *self.lines}, key=natural):
            part, line = self.parts.get(ref), self.lines.get(ref)
            if part and line:
                got = compared(part, line)
                if got:
                    drawn = part if got[0] == "value" else self.drawn(ref)
                    add(*got, ref, part, drawn, line, drawn["prov"] == "proposed")      # kept apart: nothing is asserted from it
            elif part and is_bought(part) and fitted(self.own.get(ref) or part):
                add("not-ordered", part["v"].get("mpn") or part["v"].get("text") or worded(part["v"]["value"]), None, ref, part, self.drawn(ref), None)
            elif line and fitted(line) and ref not in self.now:
                add("not-drawn", None, line["v"].get("mpn") or line["v"].get("text") or tail(ref), ref, None, None, line, line["cites"])
        return sorted(out.values(), key=lambda d: (bool(PASSIVE.match(d.refs[0])), list(KINDS).index(d.kind), natural(d.refs[0])))


def swapped(b: Board, real: list[Difference]) -> tuple[list[Difference], list[Difference]]:
    """Chips the sheet draws and the order lacks beside chips the order has and the sheet lacks: one fault, two designs, and it reads as an
    ordering slip when its halves stand apart. What is no chip is told by its reference or its few pads."""
    pads = Counter(f["v"]["part"] for f in b.store.select(kind="pad", config=b.config, held=True))
    chips = [d for d in real if not NO_CHIP.match(d.refs[0]) and all(pads[p["a"]] > 4 for p in d.parts)]
    a, c = ([d for d in chips if d.kind == kind] for kind in ("not-ordered", "not-drawn"))
    return (a, c) if a and c else ([], [])


def folded(real: list[Difference]) -> list[Difference]:
    """The differences one finding counts instead of standing alone."""
    small = [d for d in real if SMALL.match(d.refs[0])]
    if len(real) <= MANY:
        return []
    return real if len(real) - len(small) > 2 * MANY else small if len(small) > 1 else []


def boards(store: st.Store, config: str) -> list[Board]:
    return [Board(store, config, b["board"]) for b in (store.config(config) or {}).get("boards") or []]


def compare(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
    evaluations, skipped = [], []
    for b in boards(store, config):
        subject = f"board:{b.board}"
        if not b.lines:
            asked = next((f for f in store.select(kind="bom", config=config) if f["a"] == f"bom:{b.board}:file{ORDERED}" and f["status"] == "gap"), None)
            listed = any((store.sources.get(c["src"]) or {}).get("role") == "bom" for f in b.own.values() for c in f["cites"])
            if asked or b.own and not listed:
                skipped.append(not_run(RULE, [subject], asked["gap"]["reason"] if asked else
                                       "the drawing was held against its own part data only: no bill of materials file of the board is supplied", field="ordered"))
            continue
        found = b.differences()
        forms, real = [d for d in found if d.kind == FORM], [d for d in found if d.kind != FORM]
        for kind in ("bom", "part"):
            if store.covered(kind, subject) is None:
                lack = {"bom": "not-ordered", "part": "not-drawn"}[kind]
                if any(d.kind == lack for d in real):
                    skipped.append(not_run(f"{RULE}-present", [subject], f"nothing says every {kind} of the board was read", field="present"))
                real = [d for d in real if d.kind != lack]
        whole = next((f for f in store.select(kind="note", config=config, held=True) if f["a"] == f"note:{b.board}:bill"), None)
        held = next((f for f in store.select(kind="board", config=config, held=True) if f["a"] == subject), None)
        weak = [d for d in [*forms, *real] if any(f["prov"] == "proposed" for f in d.drawn)]
        forms, real = ([d for d in ds if d not in weak] for ds in (forms, real))
        for d in weak:
            evaluations += judged(b, d, config)
        if forms and whole and held:
            n = sum(len(d.refs) for d in forms)
            evaluations.append(told(RULE + "-" + FORM, FORM, [subject], held, whole, f"{n} part number(s) as drawn", listed_forms(forms), forms,
                                    "the numbers differ in punctuation or an order suffix only: perhaps the same part, not taken as such"))
        many = folded(real) if whole and held else []
        if many:
            evaluations.append(told(RULE, "ordered", [subject], held, whole, *counted(b, many), many, cause(b, whole)))
            real = [d for d in real if d not in many]
        gone, extra = swapped(b, real)
        one, two = ([e for d in ds for e in judged(b, d, config)] for ds in (gone, extra))
        if one and two:
            says = lambda ds: "; ".join(f"{', '.join(d.refs)} {d.a or d.b}" for d in ds)
            e = evaluation(f"{RULE}-other-chips", "present", [x for e in (*one, *two) for x in e["subject"]],
                           [side(gone[0].drawn[0], f"not ordered: {says(gone)}"), side(extra[0].lines[0], f"not drawn: {says(extra)}")],
                           True, None, [f for d in (*gone, *extra) for f in [*d.drawn, *d.lines]])
            evaluations.append({**e, "reason": "each has chips the other lacks: two designs"})
            real = [d for d in real if d not in gone + extra]
        for d in real:
            evaluations += judged(b, d, config)
    return evaluations, skipped


def told(rule: str, field: str, subject: list[str], held: dict, whole: dict, a: str, b: str, rows: list[Difference], why: str) -> dict:
    read = [f for d in rows for f in [*d.drawn, *d.lines]]
    e = evaluation(rule, field, subject, [side(held, a), side(whole, b)], True, None, [held, whole, *read])
    return {**e, "reason": why}


def listed_forms(forms: list[Difference]) -> str:
    return ", ".join(f"{d.a} / {d.b}" for d in forms[:3]) + (f" and {len(forms) - 3} more" if len(forms) > 3 else "")


def counted(b: Board, real: list[Difference]) -> tuple[str, str]:
    n = {k: sum(len(d.refs) for d in real if d.kind == k) for k in KINDS}
    drawn = sum(is_bought(f) for f in b.parts.values())
    return f"{sum(n.values())} differences over {drawn} drawn parts", ", ".join(f"{x} {KINDS[k]}" for k, x in n.items() if x) + others(real)


def others(real: list[Difference]) -> str:
    refs = [r for d in real for r in d.refs if not PASSIVE.match(r)]
    return f"; besides resistors, capacitors and inductors: {', '.join(refs[:NAMED])}" + (f" (+{len(refs) - NAMED})" if len(refs) > NAMED else "") if refs else ""


def cause(b: Board, whole: Mapping[str, Any]) -> str:
    """What the two files say of their revisions. The differences stand whatever the cause, so none is offered as a reason to pass over them."""
    said = next((x for c in whole["cites"] if (x := (b.store.sources.get(c["src"]) or {}).get("label"))), None)
    drawing = next((s for f in b.parts.values() for c in f["cites"] if (s := b.store.sources.get(c["src"]) or {}).get("role") == "schematic"), {})
    named = revision_in(Path(str(drawing.get("path") or "")).stem)
    if not said:
        return "each difference stands: this is the list the board is ordered from"
    return f"each difference stands: the board is ordered from a file that says {said}, and " + \
        (f"the drawing's file says Rev {named}" if named else f"the drawing is held as revision {b.revision}")


def judged(b: Board, d: Difference, config: str) -> Iterable[dict]:
    field = "present" if d.kind.startswith("not-") else d.kind
    if d.kind == "not-drawn":
        line = d.lines[0]
        found = probe.absence(b.store, {"kind": "part", "a": f"part:{b.board}:{st.esc(line['v']['ref'])}"}, {}, None, config)
        sides, subject = [side(line, d.b), absent_side("part", found)], [f["a"] for f in d.lines]
        return [evaluation(f"{RULE}-present", field, subject, sides, True, None, d.lines)] if found["state"] == "absent" else []
    now = [b.now.get(tail(p["a"])) for p in d.parts]
    subject = [p["a"] for p in d.parts]
    if all(f is None or b.changed(f) for f in now):         # a rework or a variant changed them all: it fixed the fault, or left no part
        here = [f for f in now if f]
        return [evaluation(f"{RULE}-{field}", field, subject, [side(here[0], here[0]["v"].get("mpn")), side(d.lines[0], d.b)], False, None,
                           [*here, *d.lines])] if here and d.lines else []
    if d.kind == "not-ordered":
        found = probe.absence(b.store, {"kind": "bom", "a": f"bom:{b.board}:{st.esc(d.parts[0]['v']['ref'])}{ORDERED}"}, {}, None, config)
        if found["state"] != "absent":
            return []
        other = absent_side("bom", found)
    else:
        other = side(d.lines[0], d.b)
    return [evaluation(f"{RULE}-{field}", field, subject, [side(d.drawn[0], d.a), other], True, None, [*d.drawn, *d.lines])]
