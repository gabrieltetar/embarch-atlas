"""Pick-and-place ingest (DESIGN.md "The side of the board"): the centroid export every EDA tool writes (designator,
layer, x, y, rotation) becomes `boards/<label>/placement.json`, so a card can say which side of the board a part sits
on and what is beside it there. The file is named in `atlas.toml` (`[[boards]] placement = "<file>"`, relative to the
sources folder unless absolute) and read again whenever its hash moves; `placement --board <label> --file <csv>` reads
one by hand. A designator in one file and not the other is reported, never guessed."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import sys
from pathlib import Path

from . import common
from .common import read_json, write_json

SCHEMA = 1
REF_COLS = ("designator", "ref", "refdes", "reference", "ref des", "part", "component", "name")
SIDE_COLS = ("layer", "side", "tb", "top/bottom", "mirror", "board side")
X_COLS = ("mid x", "center-x", "center x", "centre x", "posx", "pos x", "x", "ref x", "ref-x", "location x", "cx")
Y_COLS = ("mid y", "center-y", "center y", "centre y", "posy", "pos y", "y", "ref y", "ref-y", "location y", "cy")
ROT_COLS = ("rotation", "rot", "angle", "orientation")
TOP = {"top", "t", "toplayer", "top layer", "f.cu", "front", "component", "comp", "f", "0", "no"}
BOTTOM = {"bottom", "b", "bot", "bottomlayer", "bottom layer", "b.cu", "back", "solder", "1", "yes"}
UNIT_MM = {"mm": 1.0, "mil": 0.0254, "mils": 0.0254, "in": 25.4, "inch": 25.4, "th": 0.0254}


def _norm(h: str) -> tuple[str, str | None]:
    s = h.strip().strip('"').lower()
    unit = None
    m = re.search(r"\(([a-z]+)\)|\[([a-z]+)\]", s)
    if m:
        unit = m.group(1) or m.group(2)
        s = re.sub(r"\s*[\(\[][a-z]+[\)\]]", "", s)
    return re.sub(r"[_]+", " ", s).strip(), unit


def _col(heads: list[tuple[str, str | None]], names: tuple[str, ...]) -> int | None:
    for want in names:
        for k, (h, _u) in enumerate(heads):
            if h == want:
                return k
    return None


def _num(text: str, unit: str | None, default: str) -> float | None:
    t = text.strip().strip('"').lower()
    m = re.fullmatch(r"([-+]?\d+(?:\.\d+)?)\s*([a-z]*)", t)
    if not m:
        return None
    u = m.group(2) or unit or default
    return float(m.group(1)) * UNIT_MM.get(u, 1.0)


def _side(text: str) -> str | None:
    t = text.strip().strip('"').lower()
    if t in TOP:
        return "top"
    if t in BOTTOM:
        return "bottom"
    return None


def _rows(text: str) -> tuple[list[list[str]], str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    unit = "mm"
    for ln in lines[:30]:
        m = re.search(r"unit\s*=\s*(mm|mils?|in(?:ch)?)", ln, re.I)
        if m:
            unit = m.group(1).lower()
        elif re.search(r"\bunits?\b[^\n]*\bmils?\b", ln, re.I):
            unit = "mil"
    kicad = [ln for ln in lines if ln.startswith("#") and re.search(r"\bref\b", ln, re.I) and re.search(r"posx", ln, re.I)]
    if kicad:
        head = kicad[0].lstrip("#").split()
        body = [ln.split() for ln in lines if ln.strip() and not ln.startswith("#")]
        return [head] + body, unit
    sample = "\n".join(lines[:60])
    delim = max([",", ";", "\t"], key=lambda d: sample.count(d))
    if sample.count(delim) == 0:
        return [ln.split() for ln in lines if ln.strip()], unit
    return [r for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)], unit


def parse(text: str) -> tuple[dict[str, dict], list[str]]:
    rows, unit = _rows(text)
    warn: list[str] = []
    start = None
    for k, r in enumerate(rows[:80]):
        heads = [_norm(c) for c in r]
        if _col(heads, REF_COLS) is not None and _col(heads, X_COLS) is not None and _col(heads, Y_COLS) is not None:
            start = k
            break
    if start is None:
        raise ValueError("no header row with a designator, an x and a y column")
    heads = [_norm(c) for c in rows[start]]
    ci, xi, yi = _col(heads, REF_COLS), _col(heads, X_COLS), _col(heads, Y_COLS)
    si, ri = _col(heads, SIDE_COLS), _col(heads, ROT_COLS)
    xu, yu = heads[xi][1], heads[yi][1]
    out: dict[str, dict] = {}
    for r in rows[start + 1:]:
        if len(r) <= max(ci, xi, yi):
            continue
        ref = r[ci].strip().strip('"')
        if not ref:
            continue
        x, y = _num(r[xi], xu, unit), _num(r[yi], yu, unit)
        if x is None or y is None:
            warn.append(f"{ref}: x or y is not a number")
            continue
        side = _side(r[si]) if si is not None and si < len(r) else None
        if si is None:
            side = "top"
        rot = None
        if ri is not None and ri < len(r):
            try:
                rot = float(r[ri].strip().strip('"'))
            except ValueError:
                rot = None
        if side is None:
            warn.append(f"{ref}: side {r[si]!r} is neither top nor bottom")
        out[ref] = {"side": side, "x_mm": round(x, 4), "y_mm": round(y, 4), "rot": rot}
    if si is None:
        warn.append("no layer or side column: every part is taken as top")
    return out, warn


def _netlist_refs(ad: Path, label: str) -> set[str]:
    try:
        nl = read_json(Path(ad) / "boards" / label / "netlist.json")
    except (OSError, ValueError):
        return set()
    return set((nl.get("components") or {}).keys())


def ingest(ad: Path, label: str, file: Path) -> dict:
    raw = Path(file).read_bytes()
    parts, warn = parse(raw.decode("utf-8", errors="replace"))
    xs = [p["x_mm"] for p in parts.values()]
    ys = [p["y_mm"] for p in parts.values()]
    refs = _netlist_refs(ad, label)
    doc = {"schema": SCHEMA, "board": label,
           "source": {"file": Path(file).name, "path": str(file), "sha256": hashlib.sha256(raw).hexdigest()},
           "units": "mm", "parts": dict(sorted(parts.items())),
           "bbox": [min(xs), min(ys), max(xs), max(ys)] if parts else None,
           "not_in_netlist": sorted(set(parts) - refs) if refs else [],
           "not_placed": sorted(refs - set(parts)) if refs else [],
           "warnings": warn}
    write_json(Path(ad) / "boards" / label / "placement.json", doc)
    return doc


def configured(ad: Path) -> list[tuple[str, Path]]:
    from . import project
    try:
        cfg = project.load_config(ad)
    except (FileNotFoundError, OSError, ValueError):
        return []
    out = []
    for b in project.board_entries(cfg):
        if not b.get("placement"):
            continue
        p = Path(b["placement"])
        if not p.is_absolute():
            p = project.sources_dir(ad, cfg) / p
        out.append((b["label"], p))
    return out


def refresh(ad: Path, log=print) -> list[dict]:
    done = []
    for label, p in configured(ad):
        cur = Path(ad) / "boards" / label / "placement.json"
        if not p.is_file():
            log(f"placement: {label}: {p} not found (atlas.toml [[boards]] placement)")
            continue
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        try:
            if cur.is_file() and read_json(cur).get("source", {}).get("sha256") == sha:
                continue
        except (OSError, ValueError):
            pass
        try:
            done.append(ingest(ad, label, p))
            log(f"placement: {label}: {len(done[-1]['parts'])} parts from {p.name}")
        except ValueError as e:
            log(f"placement: {label}: {p.name}: {e}")
    return done


def cmd_placement(args) -> int:
    from .build import resolve_atlas_dir
    ad = resolve_atlas_dir(args)
    if args.file:
        if not args.board:
            print("placement: --file needs --board", file=sys.stderr)
            return 2
        try:
            doc = ingest(ad, args.board, Path(args.file))
        except (OSError, ValueError) as e:
            print(f"placement: {e}", file=sys.stderr)
            return 2
        docs = [doc]
    else:
        docs = refresh(ad, log=lambda m: print(m, file=sys.stderr))
        if not configured(ad):
            print("placement: no board names a placement file (atlas.toml [[boards]] placement = \"<file>\")", file=sys.stderr)
    for d in docs:
        sides = {s: sum(1 for p in d["parts"].values() if p["side"] == s) for s in ("top", "bottom")}
        print(f"{d['board']}: {len(d['parts'])} parts ({sides['top']} top, {sides['bottom']} bottom) from {d['source']['file']}"
              + (f"; not in the netlist: {', '.join(d['not_in_netlist'][:6])}" if d["not_in_netlist"] else "")
              + (f"; not placed: {', '.join(d['not_placed'][:6])}" if d["not_placed"] else ""))
        for w in d["warnings"][:5]:
            print(f"  warning: {w}")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("placement", help="read a board's pick-and-place (centroid) export into boards/<label>/placement.json")
    p.add_argument("--board", help="the board label")
    p.add_argument("--file", help="the CSV or .pos file (default: every [[boards]] placement in atlas.toml)")
    p.set_defaults(func=cmd_placement)
