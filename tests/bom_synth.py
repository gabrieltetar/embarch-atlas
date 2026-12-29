"""Bills of materials made up in the test, as workbooks and .csv files."""
from __future__ import annotations

import csv
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
HEAD = ["Designator", "Quantity", "Fitted", "Description", "Manufacturer", "Manufacturer Part Number 1", "Supplier 1", "Library Reference"]


class Raw(str):
    """A cell's own XML: `<v>` as Excel saved it, with its attributes before a bar."""


def column(n: int) -> str:
    return (column(n // 26 - 1) if n >= 26 else "") + chr(65 + n % 26)


def workbook(path: Path, sheets: dict[str, list[list]]) -> Path:
    """Each sheet's rows, an int or a float as a number, a str as a shared string, None as no cell."""
    shared: list[str] = []

    def cell(x, at: str) -> str:
        if x is None:
            return ""
        if isinstance(x, Raw):
            attrs, _, v = x.partition("|")
            return f'<c r="{at}" {attrs}>{v}</c>'
        if isinstance(x, (int, float)):
            return f'<c r="{at}"><v>{x}</v></c>'
        shared.append(x)
        return f'<c r="{at}" t="s"><v>{len(shared) - 1}</v></c>'
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for n, rows in enumerate(sheets.values(), 1):
            body = "".join(f'<row r="{r}">' + "".join(cell(x, f"{column(c)}{r}") for c, x in enumerate(row)) + "</row>" for r, row in enumerate(rows, 1))
            z.writestr(f"xl/worksheets/sheet{n}.xml", f'<worksheet xmlns="{M}"><sheetData>{body}</sheetData></worksheet>')
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{M}" xmlns:r="{R}"><sheets>' + "".join(
            f'<sheet name="{escape(s)}" sheetId="{n}" r:id="rId{n}"/>' for n, s in enumerate(sheets, 1)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{P}">' + "".join(
            f'<Relationship Id="rId{n}" Target="worksheets/sheet{n}.xml"/>' for n in range(1, len(sheets) + 1)) + "</Relationships>")
        z.writestr("xl/styles.xml", f'<styleSheet xmlns="{M}"><numFmts><numFmt numFmtId="170" formatCode="00000000"/></numFmts>'
                                    '<cellXfs><xf numFmtId="0"/><xf numFmtId="170"/></cellXfs></styleSheet>')
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{M}">' + "".join(f"<si><t>{escape(x)}</t></si>" for x in shared) + "</sst>")
    return path


def table(path: Path, rows: list[list], delimiter: str = ",", encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding=encoding) as f:
        csv.writer(f, delimiter=delimiter).writerows(rows)
    return path


def line(refs: str, mpn, qty=None, fitted: str = "Fitted", description: str = "", library: str = "") -> list:
    return [refs, len(refs.split(",")) if qty is None else qty, fitted, description, "Acme", mpn, "Shop", library]
