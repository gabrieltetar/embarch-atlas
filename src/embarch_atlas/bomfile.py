"""The bill of materials a board is ordered from, read off the spreadsheet the engineer supplied: .xlsx, .xlsm or .csv.

A sheet with a part list has a header row that names a reference column and, beside it, a quantity, a part number, a maker or a fitted
column. Each row under it with a reference is a line. Nothing here knows a board: which list is whose is `factstore/hwbom.py`'s.
`python -m embarch_atlas.bomfile <file>` prints what is read of a file.
"""
from __future__ import annotations

import csv
import io
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Iterator

BOOKS = (".xlsx", ".xlsm")
SUFFIXES = (*BOOKS, ".csv")
HEADER_ROWS = 60            # a header is looked for this far down
MAX_BYTES = 100_000_000     # of one sheet, unpacked
MAX_RANGE = 500
REF_SHARE = 0.5             # of a reference column's cells that read as references

_MAKER = r"(?:manufacturers?|mfrs?|mfgr?|manuf|maker|fabricant|hersteller)"
_PN = r"(?:part ?(?:numbers?|no|num|nr|name)?|p ?n|numbers?|no|ref(?:erence)?|article|teile?nummer|code)"
_N = r"(?: \d+)?"
HEADS: dict[str, tuple[str, ...]] = {       # what a normalised header cell says, the surest first
    "ref": (r"(?:part |component )?ref(?:erence)? ?des(?:ignator)?s?", r"designators?|reference designators?|reperes?|bezeichner",
            r"(?:part |component )?ref(?:erence)?s?|referenz(?:en)?|part designators?|positions?"),
    "qty": (r"(?:qty|quantity|quantite|qte|qnty|menge|anzahl)(?: (?:per|by|par) \w+)?", r"count|total (?:qty|quantity)"),
    "dnp": (r"dn[pifm]|do not (?:populate|place|fit|mount|install)|not (?:fitted|populated|mounted|placed)|no ?(?:pop|fit|mount)|non monte",),
    "fitted": (r"fitted(?: not fitted)?|fitting|fit|populated?|population|mounted|mount|assembled|placed|stuffed|installed|monte|bestuckt",),
    "mpn": (rf"{_MAKER} {_PN}{_N}|mpn{_N}|{_PN} {_MAKER}{_N}", r"part ?(?:number|no|num|nr)|p ?n|order(?:ing)? code"),
    "maker": (rf"{_MAKER}(?: name)?{_N}|brand",),
    "value": (r"value|val|valeur|wert|nominal(?: value)?", r"comment"),
    "description": (r"(?:part |component |item )?(?:description|desc)|designation|beschreibung|bezeichnung|libelle",),
    "library": (r"lib(?:rary)? ?(?:ref(?:erence)?|name|part)?|symbol(?: name)?",)}
HEAD_RES = {k: [re.compile(p) for p in v] for k, v in HEADS.items()}
PLACED = re.compile(r"(?:mid|center|centre|pos|ref|location)? ?[xy]|c[xy]")        # a pick-and-place list is no bill of materials
BUYS = ("qty", "mpn", "maker", "dnp", "fitted")

REF = re.compile(r"[A-Za-z_]{1,8}\d+[A-Za-z0-9]*(?:[._\-][A-Za-z0-9]+)*")
RANGE = re.compile(r"(?<![\w.])([A-Za-z_]+)(\d+(?:\.\d+)?)\s*(?:[-–—~]|\.{2,}|…|\b(?:to|thru|through)\b)\s*([A-Za-z_]*)(\d+(?:\.\d+)?)(?![\w.])")
SPLIT = re.compile(r"[,;&+\s]+|/(?=[A-Za-z_]+\d)")
NOT_FITTED = re.compile(r"(?:not|no|non|un) ?(?:fit(?:ted)?|pop(?:ulated?)?|mount(?:ed)?|placed|installed|monte|bestuckt)|dn[pifm]|nc|nf|"
                        r"do not (?:fit|populate|place|mount|install)")
FITTED = re.compile(r"fit(?:ted)?|populated?|pop|mount(?:ed)?|placed?|installed|assembled|stuffed|monte|bestuckt")
YES, NO = {"yes", "y", "true", "x", "oui", "ja", "ok"}, {"no", "n", "false", "non", "nein"}
SAID_NOT_FITTED = re.compile(r"\b(?:dn[pfm]|do not (?:fit|populate|place|mount)|not (?:fitted|populated|mounted))\b")
REVISION = re.compile(r"(?<![A-Za-z])(?:rev(?:ision)?|indice)[\s._:-]*([A-Za-z]\d{0,2}|\d+(?:\.\d+)*[A-Za-z]?)(?![A-Za-z0-9])", re.I)
VERSION = re.compile(r"(?<![A-Za-z0-9])v(?:er(?:sion)?)?[\s._]*\d+(?:\.\d+)*[._-]?([A-Z])(?![A-Za-z0-9])", re.I)     # "Board v1.4.C Release"
ROUNDED = re.compile(r"\d(?:[.,]\d+)?E\+\d+", re.I)


class Unreadable(ValueError):
    pass


@dataclass
class Line:
    row: int                                    # the sheet's own row number; of a .csv, the line
    refs: list[str]
    odd: list[str]                              # words of the reference cell that read as no reference
    qty: Decimal | None = None
    fitted: bool = True
    mpn: str | None = None
    others: list[str] = field(default_factory=list)     # the second and later part numbers of the line
    maker: str | None = None
    value: str | None = None
    description: str | None = None
    library: str | None = None
    remarks: list[str] = field(default_factory=list)    # what of the line was not taken at its word


@dataclass
class Sheet:
    file: str
    name: str | None                            # None for a .csv
    lines: list[Line] = field(default_factory=list)
    revision: str | None = None                 # the one its name, its title or the file's name gives
    loose: list[int] = field(default_factory=list)      # rows of the list that buy something and name no reference
    boards: int = 1                             # how many boards the quantities are for
    why: str | None = None                      # why it holds no part list

    @property
    def title(self) -> str:
        return self.file if self.name is None else f"{self.file}, sheet {self.name}"

    @property
    def refs(self) -> set[str]:
        return {r for x in self.lines for r in x.refs}

    def at(self, line: Line) -> dict[str, Any]:
        """Where a line is, as a cite says it."""
        return {"line": line.row} if self.name is None else {"key": f"{self.name} row {line.row}"}

    def miscounted(self) -> list[Line]:
        return [x for x in self.lines if x.qty is not None and x.qty != len(x.refs) * self.boards and not (x.qty == 0 and not x.fitted)]


def revision_in(name: str) -> str | None:
    """The revision a file's name gives: `Rev B`, or the letter that ends a version."""
    m = REVISION.search(name) or VERSION.search(name)
    return m.group(1).upper() if m else None


def files(folder: Path) -> list[Path]:
    """The spreadsheets under a folder, an open workbook's lock file left out."""
    folder = Path(folder)
    return sorted(p for p in folder.rglob("*") if p.suffix.lower() in SUFFIXES and not p.name.startswith("~$") and p.is_file()) if folder.is_dir() else []


def plain(text: Any) -> str:
    flat = "".join(c for c in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’]s?\b", "", flat)).split())


# ---------------------------------------------------------------- cells

Row = tuple[int, dict[int, str]]            # its number, and its cells that hold something, by column


def number_text(text: str, width: int = 0) -> str:
    """A numeric cell as the sheet shows it: a whole number has no point and no exponent, and keeps the zeros its format adds."""
    try:
        d = Decimal(text)
    except InvalidOperation:
        return text
    if not d.is_finite():
        return text
    if d == d.to_integral_value():
        return format(d.quantize(Decimal(1)) if abs(d) < Decimal(10) ** 27 else d, "f").zfill(width)
    return format(Decimal(repr(float(d))), "f")


def _tag(e: ET.Element) -> str:
    return e.tag.rpartition("}")[2]


def _named(e: ET.Element, tag: str) -> Iterator[ET.Element]:
    return (x for x in e.iter() if _tag(x) == tag)


def _string(e: ET.Element) -> str:
    """The text of a string item, its runs joined, without the reading aid some languages add."""
    return "".join(t.text or "" for x in e for t in ([x] if _tag(x) == "t" else x if _tag(x) == "r" else []) if _tag(t) == "t")


def _column(ref: str) -> int:
    n = 0
    for c in ref:
        if not c.isalpha():
            break
        n = n * 26 + ord(c.upper()) - 64
    return n - 1


def _widths(z: zipfile.ZipFile) -> list[int]:
    """By cell style, how many digits a format of zeros alone (`00000`) pads a number to."""
    if "xl/styles.xml" not in z.namelist():
        return []
    root = ET.fromstring(z.read("xl/styles.xml"))
    codes = {f.get("numFmtId"): f.get("formatCode") or "" for f in _named(root, "numFmt")}
    return [len(code) if re.fullmatch("0+", code := codes.get(x.get("numFmtId"), "")) else 0
            for xfs in _named(root, "cellXfs") for x in xfs if _tag(x) == "xf"]


def _cell(c: ET.Element, shared: list[str], widths: list[int]) -> str:
    kind, v = c.get("t") or "n", next((x.text or "" for x in c if _tag(x) == "v"), "")
    if kind == "inlineStr":
        return "".join(_string(x) for x in c if _tag(x) == "is")
    if kind == "s":
        return shared[int(v)] if v.isdigit() and int(v) < len(shared) else ""
    if kind == "e" or not v:
        return ""
    style = int(c.get("s") or 0)
    return v if kind != "n" else number_text(v, widths[style] if style < len(widths) else 0)


def workbook(path: Path) -> Iterator[tuple[str, list[Row]]]:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            big = [n for n in names if n.endswith(".xml") and z.getinfo(n).file_size > MAX_BYTES]
            if big:
                raise Unreadable(f"{sorted(big)[0]} is over {MAX_BYTES // 1_000_000} MB")
            shared = [_string(x) for x in ET.fromstring(z.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in names else []
            targets = {r.get("Id"): r.get("Target") or "" for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
            widths = _widths(z)
            for s in _named(ET.fromstring(z.read("xl/workbook.xml")), "sheet"):
                target = targets.get(next((v for k, v in s.attrib.items() if k.endswith("}id")), None), "")
                member = target.lstrip("/") if target.startswith("/") else "xl/" + target
                rows: list[Row] = []
                last = 0
                for r in _named(ET.fromstring(z.read(member)), "row") if member in names else []:
                    last, cells, at = int(r.get("r") or last + 1), {}, -1
                    for c in (x for x in r if _tag(x) == "c"):
                        at = _column(c.get("r") or "") if c.get("r") else at + 1
                        text = _cell(c, shared, widths).strip()
                        if text:
                            cells[at] = text
                    rows.append((last, cells))
                yield s.get("name") or "", rows
    except (zipfile.BadZipFile, ET.ParseError, KeyError, ValueError, OSError) as e:
        raise e if isinstance(e, Unreadable) else Unreadable(f"no workbook that can be read ({type(e).__name__})") from e


def csv_rows(path: Path) -> list[Row]:
    data = Path(path).read_bytes()
    if len(data) > MAX_BYTES:
        raise Unreadable(f"over {MAX_BYTES // 1_000_000} MB")
    for name in ("utf-16",) if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(name)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Unreadable("its text encoding is not known")
    told = re.match(r"sep=(.)\r?\n", text)
    head = text.splitlines()[:HEADER_ROWS]
    delimiter = told.group(1) if told else max(",;\t|", key=lambda d: sum(d in x for x in head) * 1000 + sum(x.count(d) for x in head))
    reader, rows, at = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter), [], 1
    try:
        for cells in reader:
            kept = {n: m.group(1) if (m := re.fullmatch(r'="(.*)"', x.strip())) else x.strip() for n, x in enumerate(cells)}
            rows.append((at, {n: x for n, x in kept.items() if x}))
            at = reader.line_num + 1
    except csv.Error as e:
        raise Unreadable(f"no table that can be read ({e})") from e
    return rows


# ---------------------------------------------------------------- references

def span(m: re.Match) -> list[str]:
    """`C1-C4` is four references, `C7.1-C7.3` three channels of one, `C7.1-C9.1` one channel of three. Else none."""
    prefix, low, other, high = m.groups()
    if other and other.upper() != prefix.upper() or ("." in low) != ("." in high):
        return []
    (a, dot, i), (b, _, j) = low.partition("."), high.partition(".")
    first, last, form = (a, b, lambda n: f"{prefix}{n}{dot}{i}") if i == j else (i, j, lambda n: f"{prefix}{a}.{n}")
    if i != j and a != b or not 0 < int(last) - int(first) < MAX_RANGE:
        return []
    return [form(str(n).zfill(len(first) if first.startswith("0") else 0)) for n in range(int(first), int(last) + 1)]


def references(text: str, qty: Decimal | None = None) -> tuple[list[str], list[str]]:
    """The references a cell names, ranges spelled out, and the words of it that are none. `J1-2` is a range unless the quantity says one."""
    def read(whole: bool) -> tuple[list[str], list[str]]:
        spelled = RANGE.sub(lambda m: " ".join(span(m)) or m.group(0) if whole or m.group(3) else re.sub(r"\s", "", m.group(0)), text)
        words = [w for w in SPLIT.split(spelled) if w]
        good = [w for w in words if REF.fullmatch(w) and not ((m := RANGE.fullmatch(w)) and m.group(3))]     # `C4-C1` is neither
        return list(dict.fromkeys(good)), [w for w in words if w not in good]
    refs, odd = read(True)
    if qty is not None and qty != len(refs):
        apart = read(False)
        if qty == len(apart[0]):
            return apart
    return refs, odd


# ---------------------------------------------------------------- a table

def columns(cells: dict[int, str], below: list[dict[int, str]]) -> dict[str, list[int]] | None:
    """The columns of a header row by what they hold, or None when the row is no part list's header."""
    heads = {n: plain(x) for n, x in sorted(cells.items())}
    out: dict[str, list[int]] = {}
    for name, forms in HEAD_RES.items():
        found = [(k, n) for n, h in heads.items() for k, form in enumerate(forms) if form.fullmatch(h)]
        if found:
            best = min(found)[0]
            out[name] = [n for k, n in found if k == best]

    def share(n: int) -> float:
        said = [x[n] for x in below if n in x]
        return sum(bool(references(x)[0]) for x in said) / len(said) if said else 0
    named = [n for n, h in heads.items() if any(f.fullmatch(h) for f in HEAD_RES["ref"])]
    named = sorted((n for n in named if share(n) >= REF_SHARE), key=lambda n: (min(k for k, f in enumerate(HEAD_RES["ref"]) if f.fullmatch(heads[n])), n))
    placed = {h[-1] for h in heads.values() if PLACED.fullmatch(h)} >= {"x", "y"}
    if not named or not any(k in out for k in BUYS) or placed and "qty" not in out:
        return None
    return {**out, "ref": named[:1]}


def is_fitted(text: str | None, head: str) -> bool | None:
    """What a cell of a fitted column (`fitted`) or of a do-not-populate column (`dnp`) says; None when it says neither."""
    said = plain(text)
    if NOT_FITTED.fullmatch(said):
        return False
    if FITTED.fullmatch(said):
        return True
    if not said:
        return True if head == "dnp" else None
    mark = True if said in YES else False if said in NO else Decimal(said) > 0 if said.isdigit() else None
    return mark if head == "fitted" or mark is None else not mark


def _amount(text: str | None) -> Decimal | None:
    m = re.match(r"\s*(\d+(?:[.,]\d+)?)", text or "")
    return Decimal(m.group(1).replace(",", ".")) if m else None


def _line(row: int, cells: dict[int, str], cols: dict[str, list[int]]) -> Line:
    get = lambda name, k=0: cells.get(cols[name][k]) if len(cols.get(name) or []) > k else None
    said_qty = get("qty")
    qty = _amount(said_qty)
    refs, odd = references(cells.get(cols["ref"][0], ""), qty)
    numbers = [" ".join(x.split()) for n in cols.get("mpn") or [] if (x := cells.get(n))]
    x = Line(row, refs, odd, qty, maker=get("maker"), value=get("value"), description=get("description"), library=get("library"))
    if said_qty and qty is None:
        x.remarks.append(f"the quantity {said_qty!r} is no number")
    for n in numbers:
        if ROUNDED.fullmatch(n):
            x.remarks.append(f"the part number {n} was rounded to an exponent when the file was saved")
    numbers = [n for n in numbers if not ROUNDED.fullmatch(n)]
    gone = [n for n in numbers if NOT_FITTED.fullmatch(plain(n))]
    numbers = [n for n in numbers if n not in gone and re.search(r"[A-Za-z0-9]", n) and plain(n) not in ("n a", "na", "tbd", "none")]
    x.mpn, x.others = numbers[0] if numbers else None, [n for n in numbers[1:] if n != numbers[0]]
    head = next((h for h in ("fitted", "dnp") if h in cols), None)
    told = is_fitted(get(head), head) if head else None
    if head and told is None and get(head):
        x.remarks.append(f"{get(head)!r} does not say whether it is fitted: taken as fitted")
    if told is None:
        worded = [t for t in (x.value, x.description) if t and (SAID_NOT_FITTED.search(plain(t)) or NOT_FITTED.fullmatch(plain(t)))]
        told = not (gone or worded or qty == 0)
    x.fitted = told
    return x


def table(file: str, name: str | None, rows: list[Row]) -> Sheet:
    out = Sheet(file, name)
    start, cols = next(((k, c) for k, (_, cells) in enumerate(rows[:HEADER_ROWS])
                        if len(cells) > 1 and (c := columns(cells, [x for _, x in rows[k + 1:k + 200]]))), (0, None))
    said = [name or "", *(" ".join(cells.values()) for _, cells in rows[:start]), Path(file).stem.replace("_", " ")]
    out.revision = next((m.group(1).upper() for x in said if (m := REVISION.search(x))), None)
    if cols is None:
        out.why = "no part list"
        return out
    head = {n: plain(x) for n, x in rows[start][1].items()}
    used = {n for held in cols.values() for n in held}
    at, apart = cols["ref"][0], False
    for row, cells in rows[start + 1:]:
        if len(cells) == 1 and not any(REF.fullmatch(w) for w in SPLIT.split(*cells.values())):     # a title inside the list
            apart = bool(SAID_NOT_FITTED.search(plain(*cells.values())))
            continue
        if at in cells and plain(cells[at]) == head[at]:
            continue        # the header again, at the top of a printed page
        line = _line(row, cells, cols)
        if apart and not {"fitted", "dnp"} & set(cols):
            line.fitted = False
        bought = any(n in cells for k in ("mpn", "description") for n in cols.get(k) or [])
        if not line.refs and not (line.odd and bought):
            if bought:
                out.loose.append(row)
            continue        # else a total
        above = out.lines[-1] if out.lines else None
        if above and line.refs and not (used - {at}) & set(cells) and above.qty is not None and above.qty > len(above.refs):
            above.refs += [r for r in line.refs if r not in above.refs]     # the reference cell of the line above, wrapped
            above.odd += line.odd
        else:
            out.lines.append(line)
    if not out.refs:
        out.lines, out.why = [], "a header and no part under it"
        return out
    each = {x.qty / len(x.refs) for x in out.lines if x.refs and x.qty}
    if len(each) == 1 and len(out.lines) > 1 and (k := each.pop()) == int(k):
        out.boards = int(k)
    return out


def read(path: Path, file: str | None = None) -> list[Sheet]:
    """Every sheet of a file, one with no part list too. Raises Unreadable."""
    path = Path(path)
    file = file or path.name
    if path.suffix.lower() in BOOKS:
        return [table(file, name, rows) for name, rows in workbook(path)]
    return [table(file, None, csv_rows(path))]


def described(s: Sheet) -> list[str]:
    if s.why:
        return [f"{s.title}: {s.why}"]
    out = [f"{s.title}: {len(s.lines)} lines, {len(s.refs)} references, {sum(len(x.refs) for x in s.lines if not x.fitted)} not fitted"
           + (f", revision {s.revision}" if s.revision else "") + (f", quantities for {s.boards} boards" if s.boards > 1 else "")]
    out += [f"  row {x.row}: quantity {x.qty}, {len(x.refs)} references ({', '.join(x.refs[:6])})" for x in s.miscounted()]
    out += [f"  row {x.row}: {r}" for x in s.lines for r in x.remarks] + [f"  row {x.row}: not read as references: {' '.join(x.odd)}" for x in s.lines if x.odd]
    return out + ([f"  rows that name no reference: {', '.join(map(str, s.loose))}"] if s.loose else [])


def main(argv: Iterable[str]) -> int:
    args = list(argv)
    full = "--lines" in args
    for path in [a for a in args if a != "--lines"]:
        try:
            for s in read(Path(path)):
                print("\n".join(described(s)))
                for x in s.lines if full else []:
                    print(f"  {x.row}: {','.join(x.refs)} | {x.mpn} | {x.value or x.description or x.library} | {'fitted' if x.fitted else 'not fitted'}")
        except (Unreadable, OSError) as e:
            print(f"{path}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
