"""Which supplied spreadsheet a board is ordered from, and its lines as facts: `bom:<board>:<ref>@ordered`, beside the `bom:<board>:<ref>`
the drawing's own part data gives.

`atlas.toml` names the file (`[[boards]] bom`, `bom_sheet`); else it is the one list that clearly fits the drawing. With several that fit
alike none is taken, and a gap asks which. Every list left out is named in a note.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

from .. import bomfile, boardfiles
from . import store as st
from .ledger import file_hash
from .ordered import ORDERED, plain_number

if TYPE_CHECKING:
    from .hwimport import Importer

FILE = "file"               # the name of the gap that stands for the whole list: `bom:<board>:file@ordered`
BILL = "bill"
FITS = 0.5                  # of a list's references the board draws, and of the board's bought parts the list has
CLEAR = 0.2                 # how much better the best list fits than the next
SAME_BOARD = 0.2            # of the part numbers both give: under this the list is another board's that numbers its parts alike
ENOUGH = 5
NAMED_MAX = 8
COMMA = re.compile(r"(?<=\d),(?=\d)")
TOKEN = re.compile(r"[\s_;,|()/\\-]+")
MIDDLE = re.compile(r"(\d+)([pnuµμ])(\d+)[FH]?")


@dataclass
class Bill:
    """What was found for one drawing of a board: the list taken, or why none is."""
    sheet: bomfile.Sheet | None = None
    path: Path | None = None
    basis: str = ""
    question: str = ""
    asked: list[Path] = field(default_factory=list)         # the files the question is about
    left: list[str] = field(default_factory=list)           # each list and sheet not read, with why


@dataclass
class Fit:
    drawn: float            # of the list's references, those the board draws
    held: float             # of the board's bought parts, those the list has
    other: bool             # its part numbers are not this board's

    @property
    def score(self) -> float:
        return 2 * self.drawn * self.held / (self.drawn + self.held) if self.drawn + self.held else 0

    @property
    def fits(self) -> bool:
        return self.drawn >= FITS and self.held >= FITS and not self.other


def bought(components: Mapping[str, Any]) -> set[str]:
    return {r for r, c in components.items() if not c.get("dni") and (c.get("mpn") or c.get("value"))}


def fit(s: bomfile.Sheet, components: Mapping[str, Any]) -> Fit:
    refs, wanted = s.refs, bought(components)
    pairs = [(components[r]["mpn"], x.mpn) for x in s.lines for r in x.refs if x.mpn and (components.get(r) or {}).get("mpn")]
    alike = sum(plain_number(a) == plain_number(b) for a, b in pairs)
    return Fit(len(refs & set(components)) / len(refs) if refs else 0, len(refs & wanted) / len(wanted) if wanted else 0,
               len(pairs) >= ENOUGH and alike < SAME_BOARD * len(pairs))


def listed(names: list[str]) -> str:
    return "; ".join(names[:NAMED_MAX]) + (f"; and {len(names) - NAMED_MAX} more" if len(names) > NAMED_MAX else "")


def sheets(imp: "Importer", path: Path) -> list[bomfile.Sheet] | str:
    """The sheets of a file, or why it cannot be read. Read once an import."""
    if path not in imp.read_files:
        try:
            imp.read_files[path] = bomfile.read(path)
        except (bomfile.Unreadable, OSError) as e:
            imp.read_files[path] = str(e)
    return imp.read_files[path]


def find(imp: "Importer", label: str, rev: str, components: Mapping[str, Any]) -> Bill:
    folder, latest = imp.fw / imp.sources_dir, imp.revs[label][-1]
    rows = [b for b in imp.config.get("boards") or [] if b.get("label") == label and str(b.get("rev") or latest) == rev]
    row = next((b for b in rows if b.get("bom")), None)
    if row:
        return named(imp, folder, label, str(row["bom"]), row.get("bom_sheet"), components)
    said = rev if rows and rows[-1].get("rev") else bomfile.revision_in(Path(str(rows[-1].get("pdf") or "")).stem) if rows else None
    return Bill() if rev != latest else fitting(imp, folder, label, said, components)


def named(imp: "Importer", folder: Path, label: str, name: str, wanted: Any, components: Mapping[str, Any]) -> Bill:
    path = folder / name
    if not path.is_file():
        return Bill(question=f"atlas.toml names {name} for board {label} and the sources folder has no such file: which file is it?")
    held = sheets(imp, path)
    if isinstance(held, str):
        return Bill(question=f"{name}, which atlas.toml names for board {label}, cannot be read: {held}. Supply it as .xlsx or .csv", asked=[path])
    lists = [s for s in held if s.why is None]
    if wanted:
        lists = [s for s in lists if s.name == str(wanted)]
    if len(lists) == 1:
        return Bill(lists[0], path, "atlas.toml names it", left=[f"{s.title} ({s.why or 'another list'})" for s in held if s is not lists[0]])
    if wanted or not lists:
        on = f" on a sheet named {wanted}" if wanted else ""
        return Bill(question=f"{name} has no part list{on}. Its sheets: "
                             f"{listed([f'{s.name or name} ({s.why or str(len(s.lines)) + " lines"})' for s in held])}. "
                             f"Which one is board {label} ordered from? Say it as `bom` and `bom_sheet` in its [[boards]] entry", asked=[path])
    return chosen(label, [(path, s, fit(s, components)) for s in lists], [f"{s.title} ({s.why})" for s in held if s.why], None, "it is the sheet that fits")


def fitting(imp: "Importer", folder: Path, label: str, rev: str | None, components: Mapping[str, Any]) -> Bill:
    found, left, asked = [], [], []
    for path in bomfile.files(folder):
        if path.is_relative_to(imp.atlas):
            continue
        rel, held = path.relative_to(folder).as_posix(), sheets(imp, path)
        if isinstance(held, str):
            left.append(f"{rel} ({held})")
            continue
        has_list = any(s.why is None for s in held)
        asked += [path] if has_list else []
        for s in held:
            f = fit(s, components)
            if s.why is None and f.fits:
                found.append((path, s, f))
            elif s.why is None:
                left.append(f"{s.title} (" + ("its part numbers are not this board's" if f.other else
                                              f"{f.drawn:.0%} of its references are on the board, and {f.held:.0%} of the board's parts are in it") + ")")
            elif has_list:
                left.append(f"{s.title} ({s.why})")
            else:
                imp.once("board", rel, "spreadsheet (no part list on it)", s.name or rel)
    bill = chosen(label, found, left, rev, "it is the one list that clearly fits the drawing")
    bill.asked = bill.asked or asked
    return bill


def chosen(label: str, found: list[tuple[Path, bomfile.Sheet, Fit]], left: list[str], rev: str | None, basis: str) -> Bill:
    """The one that fits, the one of the drawing's revision, or the one that fits much better than the next."""
    if not found:
        return Bill(left=left, question=f"Which file is board {label} ordered from? No supplied spreadsheet fits it. Say it as "
                                        f"`bom` in its [[boards]] entry of atlas.toml. Looked at: {listed(left)}" if left else "")
    found = sorted(found, key=lambda x: (-x[2].score, x[1].title))
    of_rev = [x for x in found if rev and x[1].revision == rev.upper()]
    if len(found) == 1 or found[0][2].score - found[1][2].score >= CLEAR:
        best = found[0]
    elif len(of_rev) == 1:
        best, basis = of_rev[0], f"it alone is of the drawing's revision, {rev}"
    else:
        names = listed([f"{s.title} ({len(s.refs)} references{f', revision {s.revision}' if s.revision else ''})" for _, s, _ in found])
        return Bill(left=left, asked=[p for p, _, _ in found], question=f"Which list is board {label} ordered from? {len(found)} fit it alike: "
                    f"{names}. Say it as `bom`, and `bom_sheet` for a sheet, in its [[boards]] entry of atlas.toml")
    return Bill(best[1], best[0], f"{basis}: {best[2].drawn:.0%} of its references are drawn",
                left=[f"{x[1].title} (it fits less well or is of another revision)" for x in found if x is not best] + left)


# ---------------------------------------------------------------- facts

def stated_values(ref: str, x: bomfile.Line) -> list[dict]:
    """What the description, the value column and the library name each say the part's value is, the one that names the purchase first."""
    from .hwimport import component_value, described_value

    def of(text: str | None, free: bool) -> dict | None:
        text = COMMA.sub(".", str(text or ""))
        got = component_value(ref, text) or described_value(ref, text)
        if got or not free:
            return got
        words = [MIDDLE.sub(r"\1.\3\2", w) for w in TOKEN.split(text) if re.match(r"0?\.?\d", w) and re.search(r"[A-Za-zΩ]", w) and not re.match(r"0\d", w)]
        found = {st.canon(q): q for w in words if (q := component_value(ref, w))}
        return next(iter(found.values())) if len(found) == 1 else None
    return [q for q in (of(x.description, True), of(x.value, True), of(x.library, True)) if q]


def source_id(b: str, rel: str) -> str:
    return f"src:doc:{b}.{re.sub(r'[^A-Za-z0-9_.+-]+', '-', rel)}"


def register(imp: "Importer", b: str, path: Path, role: str, rev: str, said: str | None) -> str:
    """The file as a source. A document of its own a board, since a workbook may hold the lists of several."""
    folder = imp.fw / imp.sources_dir
    rel = path.relative_to(folder).as_posix() if path.is_relative_to(folder) else str(path)
    sid = source_id(b, rel if rel != str(path) else path.name)
    if sid not in imp.main.sources:
        board = {"board": b, "revision": rev} if role == "bom" else {}
        sheet, imp.L = imp.L, imp.main
        try:
            imp.document(sid, role, file_hash(path), rel, said and f"Rev {said}", **board)
        finally:
            imp.L = sheet
    return sid


def bring(imp: "Importer", b: str, label: str, rev: str, components: Mapping[str, Any]) -> None:
    """The facts of the ordered list of one drawing. `components` are the bare drawing's: no rework changes which file is ordered."""
    if (label, rev) not in imp.bills:
        imp.bills[(label, rev)] = find(imp, label, rev, components)
    bill, L = imp.bills[(label, rev)], imp.L
    address = f"bom:{b}:{FILE}{ORDERED}"
    if bill.sheet is None:
        if bill.question:
            from .hwimport import CONFIG
            asked = [register(imp, b, p, "note", rev, None) for p in sorted(set(bill.asked))]
            L.gap(address, {"ref": FILE}, bill.question, asked or [f"src:tr:atlas:{CONFIG}"])
        return
    s = bill.sheet
    source = register(imp, b, bill.path, "bom", rev, s.revision)
    lines: dict[str, list[bomfile.Line]] = {}
    odd = 0
    for x in s.lines:
        known = [w for w in x.odd if w in components]       # a designator with no number, such as `ANT`
        odd += len(x.odd) - len(known)
        for ref in [*x.refs, *known]:
            lines.setdefault(ref, []).append(x)
    note = lambda name, text, about, at: L.fact(f"note:{b}:{BILL}{name}", {"text": text, "about": [a for a in about if L.get(a)]}, [{"src": source, **at}],
                                                "deterministic", deps=[source])
    part = lambda refs: [f"part:{b}:{st.esc(r)}" for r in refs]
    top = {"line": 1} if s.name is None else {"key": f"sheet {s.name}"}
    first: dict[int, list[str]] = {}
    for ref, on in sorted(lines.items()):
        fitted = [x for x in on if x.fitted]
        x = (fitted or on)[0]
        if len(fitted) > 1 or len(on) > 1 and not fitted:
            first.setdefault(x.row, []).append(f"{ref} is also on row {', '.join(str(y.row) for y in on if y is not x)}")
        values = stated_values(ref, x)
        if len({st.canon(v) for v in values}) > 1:
            first.setdefault(x.row, []).append(f"the line states two values for {ref}, " + " and ".join(f"{v['n']} {v['u']}" for v in values))
        text = " | ".join([t for t in (x.description or x.value or x.library, *(f"or {n}" for n in x.others)) if t]) or None
        L.fact(f"bom:{b}:{st.esc(ref)}{ORDERED}", {"ref": ref, "value": values[0] if values else None, "text": text, "mpn": x.mpn, "fitted": x.fitted},
               [{"src": source, **s.at(x)}], "deterministic", deps=[source])
    whole = {"words of a reference column that read as no reference": odd,
             "the list has under half of the board's bought parts": len(bought(components)) if fit(s, components).held < FITS else 0}
    L.cover("bom", f"board:{b}", [source], len(lines), whole)
    wrong = {x.row: f"quantity {x.qty} for {len(x.refs)} references" + (f" on each of {s.boards} boards" if s.boards > 1 else "") for x in s.miscounted()}
    for x in s.lines:
        says = [wrong[x.row]] if x.row in wrong else []
        says += x.remarks + ([f"not read as references: {' '.join(x.odd)}"] if x.odd and not set(x.odd) <= set(components) else [])
        says += list(dict.fromkeys(re.sub(r" for \S+,", ",", t) if "two values" in t else t for t in first.get(x.row, [])))
        if says:
            note(f".row-{x.row}", f"row {x.row} of the ordered list ({', '.join(x.refs[:6])}{', ...' if len(x.refs) > 6 else ''}): {'; '.join(says)}", part(x.refs), s.at(x))
    bad = len(wrong)
    note("", f"Ordered from {s.title}: {bill.basis}. {len(s.lines)} lines, {len(lines)} references, {sum(not any(y.fitted for y in on) for on in lines.values())} "
             f"not fitted" + (f"; {bad} line(s) whose quantity is not the number of references" if bad else "; every quantity is the number of references")
         + (f"; {len(s.loose)} line(s) name no reference, the first on row {s.loose[0]}" if s.loose else ""), [f"board:{b}"], top)
    if bill.left:
        note(".not-read", f"Not read for board {label}: {listed(bill.left)}", [f"board:{b}"], top)
