from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import formats
from . import store as st
from .ledger import Ledger, code_hash, file_hash

VERSION = "0.1.0"
TOOL = "embarch-atlas"
CODE = Path(__file__).resolve()
CONFIG = "atlas.toml"
NETLIST = "netlist.json"
BOM = "bom.json"
PIN_NAMES = "pin_names.json"
SYSTEM = "system.json"
DOC = "doc.json"
PERIPHERALS = "peripherals.json"
MATCHES = "inventory/matches.json"
INVENTORY = "inventory/manifest.json"
DEFAULT_SOURCES = "embarch/hardware"
DEFAULT_REVISION = "A"
MIRROR = "mirror"
OVERLAY = "overlay:"
PROV = {"deterministic": "deterministic", "deterministic+crosschecked": "deterministic", "llm-verified": "llm-verified",
        "llm-unverified": "proposed", None: "proposed", "engineer-declared": "engineer-declared",
        "engineer-confirmed": "engineer-confirmed"}
DOC_ROLES = {"datasheet": "datasheet", "reference-manual": "reference-manual", "svd": "svd", "prd": "prd", "appnote": "note",
             "manual": "manual", "standard": "standard", "note": "note", "notes": "note", "spreadsheet": "note"}
NOTE_DOCS = ("notes", "spreadsheet", "schematic")
NOTE_KEYS = ("text", "board", "line", "topic", "sheet", "cells", "row", "section")
CHIP_DOCS = ("svd", "reference-manual")
GPIO = re.compile(r"^(P[A-Z][0-9]{1,2}|P[0-9]\.[0-9]{2})(?![0-9A-Za-z])")
DESIGNATOR = re.compile(r"^[A-Za-z]+")
VALUE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([pnuµμmkKMG]?)\s*(Ω|Ohm|ohm|OHM|R|F|H|Hz)?\s*$")
RKM = re.compile(r"^\s*([0-9]+)([RrKkMm])([0-9]+)\s*(Ω)?\s*$")
UNIT_BY_CLASS = {"R": "Ohm", "RN": "Ohm", "NTC": "Ohm", "RT": "Ohm", "TH": "Ohm", "C": "F", "L": "H"}
OHM_SIGNS = ("Ω", "Ohm", "ohm", "OHM", "R")
UNIT_WORDS = {"°C": "degC", "Ω": "Ohm", "μ": "µ", "sec": "s", "Bits": "bit", "bits": "bit", "cycles": "cycle", "V/V": "", "°": "deg"}
HEX_SUFFIX = re.compile(r"^([0-9A-Fa-f]+)h$")
INT_TEXT = re.compile(r"^(0[xX][0-9A-Fa-f]+|0[bB][01]+|[0-9]+|[01]+b|[0-9A-Fa-f]+h)$")
ENUM_NAME = re.compile(r"^(\S+?):\s")
LIMIT_KEYS = {"min": "min", "typ": "typ", "nom": "typ", "max": "max"}
RECORD_COMMON = {"id", "kind", "doc", "p", "prov", "src"}
CARD = "card.md"
AKA = re.compile(r"^aka:\s*(.+)$", re.MULTILINE)
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9#._+/-]*")
NOT_MPN = re.compile(r"[^A-Z0-9]")
LINK_EXACT = "mpn"
LINK_PREFIX = "prefix"
MIN_BASE = 4
OSCILLATOR_ON = re.compile(r"^(HSI\d*|HSE|LSI|LSE|CSI|MSI|PLL\d*)ON$")
ENABLE_REGISTER = re.compile(r"^[A-Z0-9]*ENR\d*$")
SLEEP_REGISTER = re.compile(r"(LP|SM)ENR")
SOURCE_TEXT = re.compile(r"^\w+:\s*([0-9.]+\s*[kMG]?Hz)\b.*\(([A-Z][A-Z0-9]+)\)\s*$")
SOURCE_OF = re.compile(r"^Source of (\w+)$")
SOURCE_REGISTER = re.compile(r"^(\w+?)(SRCCOPY|SRC|STAT)$")
CLOCK_PINS = {"OSC_IN": "HSE", "OSC32_IN": "LSE"}
NO_GATE = "no-peripheral-clock-gate"
NO_GATE_TEXT = "the SVD holds no peripheral clock enable register: no peripheral of this chip is gated by an enable bit"
AF_KEY = re.compile(r"^(?:AF)?(\d+)$")
SECTIONS = "s"
STATEMENT = re.compile(r"^\s*(?:[-*]|\d+\.)\s+(.+?)\s*$")
SECTION_CITE = re.compile(r"\[(§[^\]\s]*)?\s*p\.(\d+)(?:-\d+)?\]")
ANY_CITE = re.compile(r"\[[^\]]*\]")
SECTION_PROV = "llm-verified"
MIN_HELD_TEXT = 20
NOTES = "notes.jsonl"
DECLARATION_KINDS = ("part", "confirm", "note", "rework")
DECLARATION_ROOT = "declarations"


@dataclass
class Doc:
    doc_id: str
    folder: Path
    root: str
    meta: dict
    source: str
    about: str
    records: list[tuple[str, dict]] = field(default_factory=list)


@dataclass
class Hardware:
    chip: str | None
    part: str | None
    boards: dict[str, dict]
    documents: list[str]
    readers: list[str]
    config_source: str
    hashes: list[dict] = field(default_factory=list)


def board_id(label: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", label.lower())


def stem(doc_id: str) -> str:
    return st.esc(doc_id.partition("@")[0].lower())


def mpn_key(text: Any) -> str:
    return NOT_MPN.sub("", str(text or "").upper())


def aka_of(card: Path) -> list[str]:
    if not card.is_file():
        return []
    m = AKA.search(card.read_bytes().decode(st.UTF8, "replace"))
    return [x.strip() for x in m.group(1).split(",") if x.strip()] if m else []


def named_like(base: str, texts: Iterable[str]) -> list[str]:
    out: dict[str, str] = {}
    for text in texts:
        for token in TOKEN.findall(text):
            if mpn_key(token).startswith(base):
                out.setdefault(mpn_key(token), token)
    return list(out.values())


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_bytes().decode(st.UTF8))


def read_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_bytes().decode(st.UTF8).splitlines() if line.strip()]


def decimal_of(x: Any) -> Decimal | None:
    if isinstance(x, bool) or not isinstance(x, (int, float, str)):
        return None
    try:
        return Decimal(str(x).strip())
    except InvalidOperation:
        return None


def quantity_of(number: Any, unit: str | None) -> dict | None:
    d = decimal_of(number)
    if d is None or not d.is_finite():
        return None
    text = str(unit or "").strip()
    for word, canon in UNIT_WORDS.items():
        text = text.replace(word, canon)
    try:
        return st.quantity(f"{st.decimal_text(d)} {text}".strip())
    except ValueError:
        return None


def component_value(ref: str, text: Any) -> dict | None:
    if not isinstance(text, str) or not text.strip():
        return None
    unit = UNIT_BY_CLASS.get((DESIGNATOR.match(ref) or [""])[0].upper())
    m = RKM.match(text)
    if m and unit == "Ohm":
        prefix = {"R": "", "r": "", "K": "k", "k": "k", "M": "M", "m": "m"}[m.group(2)]
        return st.quantity(f"{m.group(1)}.{m.group(3)} {prefix}Ohm")
    m = VALUE.match(text)
    if not m or unit is None:
        return None
    number, prefix, sign = m.groups()
    prefix = {"K": "k", "μ": "µ"}.get(prefix, prefix)
    if unit == "Ohm" and sign not in (None,) + OHM_SIGNS:
        return None
    if unit != "Ohm" and sign not in (None, unit):
        return None
    if unit == "Ohm" and prefix == "m" and sign == "R" and Decimal(number) == 0:
        prefix = ""
    try:
        return st.quantity(f"{number} {prefix}{unit}")
    except ValueError:
        return None


def int_of(text: Any) -> int | None:
    if isinstance(text, bool):
        return None
    if isinstance(text, int):
        return text
    s = str(text).strip()
    if not INT_TEXT.match(s):
        return None
    if s[:2] in ("0x", "0X"):
        return int(s, 16)
    if s[:2] in ("0b", "0B"):
        return int(s[2:], 2)
    if s.endswith("h"):
        return int(s[:-1], 16)
    if s.endswith("b"):
        return int(s[:-1], 2)
    return int(s)


def hex_of(text: Any) -> str | None:
    n = int_of(text)
    return None if n is None else f"0x{n:x}"


def pages_of(rec: Mapping[str, Any]) -> list[int]:
    p = rec.get("p")
    items = p if isinstance(p, list) else [p]
    return sorted({int(x) for x in items if isinstance(x, int) and not isinstance(x, bool) and x >= 1})


def cites_of(source: str, rec: Mapping[str, Any], label: str | None = None, key: str | None = None) -> list[dict]:
    pages = pages_of(rec)
    if pages:
        return [{"src": source, "page": n, **({"label": label} if label else {})} for n in pages]
    lines = [x for x in (rec.get("line") if isinstance(rec.get("line"), list) else [rec.get("line")])
             if isinstance(x, int) and not isinstance(x, bool) and x >= 1]
    if lines:
        return [{"src": source, "line": min(lines), **({"end": max(lines)} if max(lines) > min(lines) else {})}]
    if rec.get("sheet") and rec.get("cells"):
        return [{"src": source, "key": f"{rec['sheet']}!{rec['cells']}"}]
    return [{"src": source, "key": key or str(rec.get("id"))}]


def plain_text(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def statements(text: str) -> list[tuple[str, list[tuple[int, str | None]]]]:
    out = []
    for line in text.splitlines():
        m = STATEMENT.match(line)
        if not m:
            continue
        cites = [(int(p), section or None) for section, p in SECTION_CITE.findall(m.group(1))]
        said = re.sub(r"\s+([.,;:])", r"\1", " ".join(ANY_CITE.sub(" ", m.group(1)).split()))
        if cites and said:
            out.append((said, cites))
    return out


def pin_text(pin: Any) -> str:
    return "" if pin is None or isinstance(pin, bool) else str(pin).strip()


def basis_of(rec: Mapping[str, Any], prov: str) -> dict | None:
    if not prov.startswith("engineer-"):
        return None
    return {"by": "engineer", "on": str(rec.get("declared") or ""), "text": str(rec.get("note") or rec.get("basis") or "as the translation recorded it")}


class Importer:
    def __init__(self, ledger: Ledger, request: Mapping[str, Any]):
        self.L = ledger
        self.req = request
        self.atlas = Path(request["atlas"])
        self.config = tomllib.loads((self.atlas / CONFIG).read_bytes().decode(st.UTF8))
        self.fw_root = request.get("fw_root", "fw")
        self.fw = Path(request.get("fw_path") or self.config.get("project", {}).get("fw") or self.atlas.parents[1])
        self.sources_dir = (self.config.get("project") or {}).get("sources") or DEFAULT_SOURCES
        self.notes = dict(request.get("tool_notes") or {})
        self.code = code_hash(CODE)
        self.inventory = self._inventory()
        self.by_name: dict[str, list[str]] | None = None
        self.chip: str | None = None
        self.mcu_part: str | None = None
        self.types: dict[str, str] = {}
        self.parts_by_mpn: dict[str, list[str]] = {}
        self.type_base: dict[str, str] = {}
        self.enable_registers: set[str] = set()
        self.clock_names: dict[str, str] = {}
        self.board_labels: dict[str, str] = {}
        self.schematic_of: dict[str, str] = {}
        self.applied: set[str] = set()
        self.declaration_source: str | None = None
        self.declarations = self.load_declarations()
        self.part_rows: dict[tuple[str, str], list[dict]] = {}
        for row in self.declarations:
            if row["kind"] == "part":
                label, _, ref = str(row["part"]).partition(":")
                self.part_rows.setdefault((board_id(label), ref), []).append(row)

    def _inventory(self) -> dict[str, str]:
        p = self.atlas / INVENTORY
        if not p.is_file():
            return {}
        return {d["sha256"]: d["file"] for d in read_json(p).get("documents") or [] if d.get("sha256") and d.get("file")}

    def translation(self, root: str, folder: Path, rel: str, role: str, of: Iterable[str]) -> str:
        path = folder / rel
        version = file_hash(path)
        if version is None:
            raise FileNotFoundError(path)
        notes = sorted((k for k in self.notes if f"{root}:{rel}".startswith(k)), key=len)
        tool = self.notes[notes[-1]] if notes else TOOL
        sid = f"src:tr:{root}:{st.esc(rel)}"
        self.L.source({"id": sid, "kind": "translation", "role": role, "path": rel, "root": root, "version": version, "of": sorted(set(of)),
                       "label": tool})
        return sid

    def supplied(self) -> dict[str, list[str]]:
        if self.by_name is None:
            folder = self.fw / self.sources_dir
            self.by_name = {}
            for p in sorted(folder.rglob("*")) if folder.is_dir() else []:
                if p.is_file():
                    self.by_name.setdefault(p.name, []).append(p.relative_to(folder).as_posix())
        return self.by_name

    def located(self, sha: str, file_name: str) -> str:
        if self.inventory.get(sha):
            return self.inventory[sha]
        folder = self.fw / self.sources_dir
        if file_hash(folder / file_name) == sha:
            return file_name
        named = self.supplied().get(Path(file_name).name, [])
        same = [rel for rel in named if file_hash(folder / rel) == sha]
        if same:
            return same[0]
        suffix = Path(file_name).suffix.lower()
        moved = [rel for rels in self.supplied().values() for rel in rels
                 if Path(rel).suffix.lower() == suffix and file_hash(folder / rel) == sha]
        if moved:
            return sorted(moved)[0]
        if (folder / file_name).is_file() or len(named) != 1:
            return file_name
        return named[0]

    def document(self, sid: str, role: str, sha: str, file_name: str, label: str | None, board: str | None = None,
                 revision: str | None = None) -> str:
        if Path(file_name).is_absolute() and not self.inventory.get(sha):
            path, root, on_disk = file_name, None, file_hash(Path(file_name))
        else:
            path, root = f"{self.sources_dir}/{self.located(sha, file_name)}", self.fw_root
            on_disk = file_hash(self.fw / path)
        self.L.hashes.append({"source": sid, "path": path, "recorded": sha, "on_disk": on_disk, "same": on_disk == sha})
        return self.L.source({"id": sid, "kind": "document", "role": role, "path": path, "root": root, "version": sha, "label": label,
                              "board": board, "revision": revision})

    def run(self) -> Hardware:
        boards = self.target_boards()
        schematics = {}
        for label in boards:
            netlist = read_json(self.atlas / "boards" / label / NETLIST)
            src = netlist.get("source") or {}
            schematics[label] = self.document(f"src:doc:{board_id(label)}.schematic", "schematic", src["sha256"], src["file"], None,
                                              board_id(label), self.revision(label))
        config_tr = self.translation("atlas", self.atlas, CONFIG, "config", schematics.values())
        self.board_labels = {board_id(b): b for b in boards}
        self.schematic_of = {board_id(b): s for b, s in schematics.items()}
        docs = self.load_docs(schematics)
        self.import_chip(docs, config_tr, schematics)
        self.import_types(docs)
        for d in sorted(docs, key=lambda d: d.meta.get("kind") != "svd"):
            self.import_doc(d)
        for label in boards:
            self.import_board(label, schematics[label])
        self.import_interfaces(boards, schematics)
        self.apply_declarations()
        readers = self.register_readers()
        return Hardware(self.chip, self.mcu_part, {board_id(b): {"label": b, "revision": self.revision(b), "schematic": schematics[b]}
                                                  for b in boards},
                        sorted(s["id"] for s in self.L.sources.values() if s["kind"] == "document"), readers, config_tr,
                        list(self.L.hashes))

    def load_declarations(self) -> list[dict]:
        path = self.req.get("declarations")
        if not path:
            return []
        path = Path(path)
        self.declaration_source = self.L.source({"id": f"src:decl:declarations:{st.esc(path.name)}", "kind": "declaration", "role": "answer",
                                                 "root": DECLARATION_ROOT, "path": path.name, "version": file_hash(path)})
        rows, seen = [], set()
        for n, line in enumerate(path.read_bytes().decode(st.UTF8).splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                self.L.unhome("declarations", path.name, "declaration (not JSON)", f"line {n}")
                continue
            reason = self.declaration_error(row, seen)
            if reason:
                self.L.unhome("declarations", path.name, f"declaration ({reason})", row.get("id") if isinstance(row, dict) else f"line {n}")
                continue
            seen.add(row["id"])
            rows.append(row)
        return rows

    def declaration_error(self, row: Any, seen: set[str]) -> str | None:
        if not isinstance(row, dict):
            return "not an object"
        if not isinstance(row.get("id"), str) or not row["id"] or row["id"] in seen:
            return "no id, or an id an earlier row uses"
        if row.get("kind") not in DECLARATION_KINDS:
            return f"kind is one of {', '.join(DECLARATION_KINDS)}"
        return formats.answer_error(row)

    def declaration_cites(self, row: Mapping[str, Any], b: str) -> list[dict]:
        out = [{"src": self.declaration_source, "key": row["id"]}]
        for c in row.get("cites") or []:
            if not isinstance(c, dict) or not isinstance(c.get("page"), int):
                continue
            if c.get("doc"):
                src = next((s["id"] for s in self.L.sources.values() if s["kind"] == "document" and Path(str(s["path"])).name == c["doc"]), None)
            else:
                src = self.schematic_of.get(b)
            if src is None:
                self.L.unhome("declarations", str(self.req.get("declarations")), "declaration cite (no such document)", f"{row['id']} {c}")
                continue
            out.append({"src": src, "page": c["page"]})
        return out

    def declaration_basis(self, rows: list[Mapping[str, Any]]) -> dict:
        return {"by": ", ".join(sorted({r["by"] for r in rows})), "on": max(r["on"] for r in rows), "text": "; ".join(r["text"] for r in rows),
                "src": self.declaration_source}

    def apply_declarations(self) -> None:
        name = Path(str(self.req.get("declarations") or "")).name
        for row in self.declarations:
            kind = row["kind"]
            if kind == "part":
                if row["id"] not in self.applied:
                    self.L.unhome("declarations", name, "declaration (names a part the import does not hold)", row["id"])
                continue
            if kind == "confirm":
                fact = self.L.get(str(row["fact"]))
                if fact is None or fact.get("status") != "held":
                    self.L.unhome("declarations", name, "declaration (confirms a fact the import does not hold)", row["id"])
                    continue
                fact["prov"] = "engineer-confirmed"
                fact["basis"] = self.declaration_basis([row])
                fact["cites"] = fact["cites"] + [c for c in self.declaration_cites(row, str(fact["a"]).split(":")[1]) if c not in fact["cites"]]
                fact["deps"] = sorted(set(fact.get("deps") or []) | {self.declaration_source})
                continue
            b = board_id(str(row["board"]))
            if b not in self.board_labels:
                self.L.unhome("declarations", name, "declaration (names a board the target does not have)", row["id"])
                continue
            cites = self.declaration_cites(row, b)
            if kind == "note":
                about = [a for a in row.get("about") or [] if self.L.get(str(a))]
                if len(about) != len(row.get("about") or []):
                    self.L.unhome("declarations", name, "declaration about (a fact the import does not hold)", row["id"])
                self.L.fact(f"note:{b}:{st.esc(row['id'])}", {"text": row["text"], "about": about}, cites, "engineer-declared",
                            deps=[self.declaration_source], basis=self.declaration_basis([row]))
            else:
                self.L.fact(f"rw:{b}:{st.esc(row['id'])}", {"revision": str(row["revision"]), "ops": row["ops"], "confirmed": row["confirmed"]},
                            cites, "engineer-declared", deps=[self.declaration_source], basis=self.declaration_basis([row]))

    def target_boards(self) -> list[str]:
        if self.req.get("boards"):
            return list(self.req["boards"])
        target = next((t for t in self.config.get("targets") or [] if t.get("name") == self.req.get("target")), None)
        if target and target.get("schematic_boards"):
            return list(target["schematic_boards"])
        return [b["label"] for b in self.config.get("boards") or []]

    def revision(self, label: str) -> str:
        revs = [str(b["rev"]) for b in self.config.get("boards") or [] if b.get("label") == label and b.get("rev")]
        return revs[-1] if revs else DEFAULT_REVISION

    def load_docs(self, schematics: Mapping[str, str]) -> list[Doc]:
        out = []
        folders = [("atlas", self.atlas, None)] + [(s["name"], Path(s["atlas"]), set(s["docs"])) for s in self.req.get("shared") or []]
        mine = {p.name for p in (self.atlas / "docs").glob("*") if (p / DOC).is_file()}
        drawn = {self.L.sources[s]["version"]: (board_id(label), s) for label, s in schematics.items()}
        for root, folder, only in folders:
            for d in sorted((folder / "docs").glob("*")):
                if not (d / DOC).is_file() or (only is not None and d.name not in only) or (only is None and d.name not in mine):
                    continue
                if root != "atlas" and d.name in mine:
                    continue
                meta = read_json(d / DOC)
                role = DOC_ROLES.get(meta.get("kind"), "note")
                if meta.get("kind") == "schematic" and meta.get("sha256") in drawn:
                    b, sid = drawn[meta["sha256"]]
                    out.append(Doc(d.name, d, root, meta, sid, f"board:{b}"))
                    continue
                sid = self.document(f"src:doc:{st.esc(d.name)}", role, meta["sha256"], meta.get("file") or d.name,
                                    str(meta.get("rev") or "") or None)
                about = ("chip" if self.is_chip_doc(meta) else "product" if role == "prd" else "notes" if meta.get("kind") in NOTE_DOCS
                         else "type")
                out.append(Doc(d.name, d, root, meta, sid, about))
        return out

    def is_chip_doc(self, meta: Mapping[str, Any]) -> bool:
        part = str((self.config.get("mcu") or {}).get("part") or "").upper()
        if meta.get("kind") in CHIP_DOCS:
            return True
        return bool(part) and meta.get("kind") == "datasheet" and str(meta.get("part") or "").upper().startswith(part)

    def doc_translation(self, d: Doc, rel: str, role: str) -> str:
        return self.translation(d.root, d.folder.parents[1], f"docs/{d.doc_id}/{rel}", role, [d.source])

    def import_chip(self, docs: list[Doc], config_tr: str, schematics: Mapping[str, str]) -> None:
        mcu = self.config.get("mcu") or {}
        part = mcu.get("part")
        if not part:
            return
        self.chip = f"chip:{st.esc(part.lower())}"
        svd = next((d for d in docs if d.meta.get("kind") == "svd" and d.about == "chip"), None)
        v = {"part": part, "family": part}
        cites, deps = [], [config_tr]
        if svd is not None:
            periph_tr = self.doc_translation(svd, PERIPHERALS, "svd-peripherals")
            peripherals = read_json(svd.folder / PERIPHERALS)
            v["family"] = peripherals.get("device") or part
            v["core"] = (peripherals.get("cpu") or {}).get("name")
            cites = [{"src": svd.source, "key": "device"}]
            deps += [svd.source, periph_tr]
            self.import_svd_peripherals(svd, peripherals, periph_tr)
        else:
            cites = [{"src": s, "page": 1} for s in schematics.values()]
            deps += list(schematics.values())
        self.L.fact(self.chip, v, cites, "deterministic", deps=deps, imported={"src": config_tr, "key": "mcu.part"})
        self.L.unhome("silicon", CONFIG, "mcu.svd (a local path, the SVD document is the source)")

    def import_svd_peripherals(self, svd: Doc, peripherals: Mapping[str, Any], tr: str) -> None:
        chip = self.chip.split(":", 1)[1]
        for name, p in sorted((peripherals.get("peripherals") or {}).items()):
            self.L.fact(f"periph:{chip}:{st.esc(name)}", {"chip": self.chip, "name": name, "type": p.get("group"), "base": hex_of(p.get("base"))},
                        [{"src": svd.source, "key": name}], "deterministic", deps=[svd.source, tr],
                        imported={"src": tr, "key": f"peripherals.{name}"})
            for k in ("derived_from", "desc", "size", "slice"):
                if p.get(k) is not None:
                    self.L.unhome("silicon", PERIPHERALS, f"peripherals.*.{k}", p[k])
        for irq in peripherals.get("interrupts") or []:
            periphs = [f"periph:{chip}:{st.esc(x)}" for x in irq.get("peripherals") or []]
            for name in irq.get("names") or []:
                self.L.fact(f"irq:{chip}:{st.esc(name)}", {"chip": self.chip, "name": name, "number": irq["value"],
                                                           "periphs": [x for x in periphs if self.L.get(x)]},
                            [{"src": svd.source, "key": name}], "deterministic", deps=[svd.source, tr],
                            imported={"src": tr, "key": f"interrupts.{name}"}, merge=True)
                if irq.get("desc"):
                    self.L.unhome("silicon", PERIPHERALS, "interrupts.*.desc", irq["desc"][0])
        self.L.cover("periph", self.chip, [svd.source, tr], len(peripherals.get("peripherals") or {}))
        self.L.cover("irq", self.chip, [svd.source, tr], sum(len(i.get("names") or []) for i in peripherals.get("interrupts") or []))

    def import_types(self, docs: list[Doc]) -> None:
        matches = self.atlas / MATCHES
        rows = read_json(matches).get("matches") or {} if matches.is_file() else {}
        by_sha: dict[str, set[str]] = {}
        for mpn, found in rows.items():
            for m in found or []:
                if m.get("covered"):
                    by_sha.setdefault(m["sha256"], set()).add(mpn)
        typed = [d for d in docs if d.about == "type"]
        matches_tr = None
        if any(by_sha.get(d.meta["sha256"]) for d in typed):
            matches_tr = self.translation("atlas", self.atlas, MATCHES, "matches",
                                          [d.source for d in typed if by_sha.get(d.meta["sha256"])])
        for d in typed:
            address = f"type:{stem(d.doc_id)}"
            covered = sorted(by_sha.get(d.meta["sha256"]) or [])
            doc_tr = self.doc_translation(d, DOC, "card")
            deps = [d.source, doc_tr] + ([matches_tr] if covered else [])
            base = mpn_key(d.doc_id.partition("@")[0])
            aka = aka_of(d.folder / CARD)
            said = [str(d.meta.get("part") or ""), Path(str(d.meta.get("file") or "")).stem, str(d.meta.get("title") or "")]
            named = named_like(base, said + aka) if len(base) >= MIN_BASE else []
            if named and set(named) - set(named_like(base, said)):
                deps.append(self.doc_translation(d, CARD, "card"))
            name = next((x for x in named if mpn_key(x) == base), None) or next((x for x in named), None) or d.meta.get("part") or d.doc_id
            mpns = sorted({mpn_key(x): x for x in [*named, *covered]}.values())
            self.L.fact(address, {"name": name, "mpn": mpns}, [{"src": d.source, "page": 1}], "deterministic",
                        deps=deps, imported={"src": doc_tr, "key": "part"})
            self.types[d.doc_id] = address
            if len(base) >= MIN_BASE:
                self.type_base[address] = base
            for mpn in mpns:
                self.parts_by_mpn.setdefault(mpn_key(mpn), []).append(address)

    def type_of(self, mpn: str | None) -> tuple[list[str], str | None]:
        key = mpn_key(mpn)
        if not key:
            return [], None
        exact = sorted(set(self.parts_by_mpn.get(key) or []))
        if exact:
            return exact, LINK_EXACT
        prefixed = sorted((len(base), t) for t, base in self.type_base.items() if key.startswith(base))
        longest = [t for n, t in prefixed if n == prefixed[-1][0]] if prefixed else []
        return longest, LINK_PREFIX if longest else None

    def mcu_ref(self, label: str, components: Mapping[str, Any]) -> str | None:
        mcu = self.config.get("mcu") or {}
        ref = mcu.get("ref")
        if ref:
            board, _, name = str(ref).partition(":")
            return name if board == label else None
        part = str(mcu.get("part") or "").upper()
        hits = [r for r, c in components.items() if part and str(c.get("mpn") or "").upper().startswith(part)]
        return hits[0] if len(hits) == 1 else None

    def import_board(self, label: str, schematic: str) -> None:
        b = board_id(label)
        folder = self.atlas / "boards" / label
        tr = self.translation("atlas", self.atlas, f"boards/{label}/{NETLIST}", "netlist", [schematic])
        netlist = read_json(folder / NETLIST)
        deps = [schematic, tr]
        self.L.fact(f"board:{b}", {"name": label, "revision": self.revision(label)}, [{"src": schematic, "page": 1}], "deterministic",
                    deps=deps, imported={"src": tr, "key": "board"})
        sheets = {name: s.get("page") for name, s in (netlist.get("sheets") or {}).items()}
        for k in ("counts", "issues", "method"):
            if netlist.get(k):
                self.L.unhome("board", f"boards/*/{NETLIST}", k, netlist[k] if k != "counts" else None)
        for name, net in sorted((netlist.get("nets") or {}).items()):
            pages = sorted({sheets[s] for s in net.get("sheets") or [] if isinstance(sheets.get(s), int)})
            cites = [{"src": schematic, "page": p} for p in pages] or [{"src": schematic, "key": name}]
            self.L.fact(f"net:{b}:{st.esc(name)}", {"name": name, "named": not net.get("auto")}, cites, "deterministic", deps=deps,
                        imported={"src": tr, "key": f"nets.{name}"})
            for k in ("labels", "ports", "aliases"):
                if net.get(k):
                    self.L.unhome("board", f"boards/*/{NETLIST}", f"nets.*.{k}", net[k])
            if net.get("crosscheck") not in (None, "agree"):
                self.L.unhome("board", f"boards/*/{NETLIST}", f"nets.*.crosscheck={net['crosscheck']}", name)
        components = netlist.get("components") or {}
        mcu = self.mcu_ref(label, components)
        names = self.pin_names(label, schematic)
        bom = self.bom_rows(label, schematic)
        for ref, comp in sorted(components.items()):
            self.import_part(b, label, ref, comp, schematic, tr, ref == mcu, names, bom)
        self.import_board_notes(b, label, schematic)
        for kind, records in (("part", len(components)), ("pad", sum(len(c.get("pins") or {}) for c in components.values())),
                              ("net", len(netlist.get("nets") or {}))):
            self.L.cover(kind, f"board:{b}", deps, records)

    def import_board_notes(self, b: str, label: str, schematic: str) -> None:
        path = self.atlas / "boards" / label / NOTES
        if not path.is_file():
            return
        tr = self.translation("atlas", self.atlas, f"boards/{label}/{NOTES}", "records", [schematic])
        for rec in read_records(path):
            if rec.get("text") and rec.get("kind", "note") == "note":
                self.L.read("note", tr)
            prov = PROV.get(rec.get("prov"))
            if prov is None or not rec.get("text") or rec.get("kind", "note") != "note":
                self.L.unhome("board", f"boards/*/{NOTES}", "note (no text, another kind, or an unknown provenance)", rec.get("id"))
                continue
            about = [f"part:{b}:{st.esc(str(r))}" for r in rec.get("refs") or []]
            self.L.fact(f"note:{b}:{st.esc(str(rec.get('id')))}", {"text": rec["text"], "about": [a for a in about if self.L.get(a)]},
                        cites_of(schematic, rec), prov, deps=[schematic, tr], imported={"src": tr, "key": str(rec.get("id"))},
                        basis=basis_of(rec, prov))

    def import_part(self, b: str, label: str, ref: str, comp: Mapping[str, Any], schematic: str, tr: str, is_mcu: bool,
                    names: Mapping[tuple[str, str], tuple[str, dict]], bom: Mapping[str, tuple[str, dict]]) -> None:
        part = f"part:{b}:{st.esc(ref)}"
        cites = [{"src": schematic, "page": p} for p in comp.get("pages") or [] if isinstance(p, int)] or [{"src": schematic, "key": ref}]
        deps = [schematic, tr]
        text = comp.get("value")
        line = bom.get(ref)
        if line and not text and line[1].get("comment"):
            text = line[1]["comment"]
            deps.append(line[0])
        elif line and line[1].get("comment") and line[1]["comment"] != text:
            self.L.unhome("board", f"boards/*/{BOM}", "comment (the netlist's value is the part's text)", line[1]["comment"])
        mpn, fitted = comp.get("mpn"), not comp.get("dni")
        rows = self.part_rows.get((b, ref)) or []
        replaced: dict[str, Any] = {}
        for row in rows:
            replaced[row["field"]] = {"mpn": mpn, "text": text, "value": text, "fitted": fitted}[row["field"]]
            if row["field"] == "mpn":
                mpn = row["value"]
            elif row["field"] == "fitted":
                fitted = row["value"]
            else:
                text = row["value"]
            self.applied.add(row["id"])
            cites = cites + [c for c in self.declaration_cites(row, b) if c not in cites]
        if rows:
            deps.append(self.declaration_source)
        types, link = self.type_of(mpn)
        if is_mcu and link == LINK_PREFIX:
            types, link = [], None
        v = {"ref": ref, "value": component_value(ref, text), "text": text, "mpn": mpn, "fitted": fitted,
             "type": types[0] if len(types) == 1 else None, "type_by": link if len(types) == 1 else None,
             "chip": self.chip if is_mcu else None, "replaced": replaced or None}
        if v["type"]:
            deps += [self.L.facts[v["type"] + "|*"]["imported"]["src"]]
        if text and v["value"] is None and UNIT_BY_CLASS.get((DESIGNATOR.match(ref) or [""])[0].upper()):
            self.L.unhome("board", f"boards/*/{NETLIST}", "components.*.value (not a plain quantity, kept as text)", text)
        if len(types) > 1:
            self.L.unhome("board", MATCHES, "matches (one MPN covered by several documents)", mpn)
        prov = "proposed" if v["type_by"] == LINK_PREFIX else "engineer-declared" if rows else "deterministic"
        self.L.fact(part, v, cites, prov, deps=deps, imported={"src": tr, "key": f"components.{ref}"},
                    basis=self.declaration_basis(rows) if prov == "engineer-declared" else None)
        if is_mcu:
            self.mcu_part = part
        for k in ("parts", "sheets", "dni_evidence"):
            if comp.get(k) and not (k == "parts" and comp[k] == [ref]):
                self.L.unhome("board", f"boards/*/{NETLIST}", f"components.*.{k}", comp[k])
        for number, pin in sorted((comp.get("pins") or {}).items()):
            net = pin.get("net")
            net_address = f"net:{b}:{st.esc(net)}" if net else None
            if net_address and self.L.get(net_address) is None:
                self.L.unhome("board", f"boards/*/{NETLIST}", "components.*.pins.*.net (no such net in nets)", net)
                net_address = None
            name = pin.get("name")
            source = str(pin.get("name_source") or "")
            prov = PROV.get(source.partition(":")[2], "proposed") if source.startswith(OVERLAY) else "deterministic"
            deps, mark = [schematic, tr], {"src": tr, "key": f"components.{ref}.pins.{number}"}
            overlay = names.get((ref, str(number)))
            if overlay and not name and overlay[1].get("name"):
                name, prov = overlay[1]["name"], PROV.get(overlay[1].get("prov"), "proposed")
                deps.append(overlay[0])
            elif overlay and overlay[1].get("name") != name:
                self.L.unhome("board", f"boards/*/{PIN_NAMES}", "pins (a name other than the netlist's, the netlist's kept)",
                              f"{ref}-{number}={overlay[1].get('name')}")
            v = {"part": part, "number": str(number), "name": name, "net": net_address}
            if pin.get("no_connect") is True:
                v["no_connect"] = True
            if is_mcu and name:
                v["chip_pin"] = self.chip_pin(name, schematic, cites, prov, tr, ref, number)
            if pin.get("disputed") or pin.get("outline_net"):   # the netlist and the drawing disagree on the pad's net
                prov = st.weakest([prov, "proposed"])
            basis = basis_of(overlay[1] if overlay else {}, prov)
            if basis and overlay and overlay[0] not in deps:
                deps.append(overlay[0])
            self.L.fact(f"pad:{b}:{st.esc(ref)}:{st.esc(str(number))}", v, cites, prov, deps=deps, imported=mark, basis=basis)
            if pin.get("outline_net"):
                self.L.unhome("board", f"boards/*/{NETLIST}", "components.*.pins.*.outline_net (the drawing's net kept, as proposed)",
                              f"{ref}-{number}={pin['outline_net']}")
            if pin.get("crosscheck") not in (None, "agree"):
                self.L.unhome("board", f"boards/*/{NETLIST}", f"components.*.pins.*.crosscheck={pin['crosscheck']}", f"{ref}-{number}")

    def chip_pin(self, name: str, schematic: str, cites: list[dict], prov: str, tr: str, ref: str, number: str) -> str | None:
        chip = self.chip.split(":", 1)[1]
        token = gpio_token(name)
        if self.pin_table:
            index = self.pin_index()
            found = index.get(name.upper()) or index.get(token.upper())
            if found is None:
                self.L.unhome("board", f"boards/*/{NETLIST}", "components.*.pins.*.name (no pin of that name in the chip's pin table)",
                              f"{ref}-{number}={name}")
            return found
        address = f"pin:{chip}:{st.esc(token)}"
        self.L.fact(address, {"chip": self.chip, "name": token}, cites, st.weakest([prov, "deterministic"]), deps=[schematic, tr],
                    imported={"src": tr, "key": f"components.{ref}.pins.{number}.name"}, merge=True)
        return address

    pin_table = False

    def pin_index(self) -> dict[str, str]:
        if not hasattr(self, "_pins"):
            pins = [f for f in self.L.facts.values() if f["kind"] == "pin" and f["v"]["chip"] == self.chip]
            self._pins = {}
            for f in sorted(pins, key=lambda f: f["a"]):
                self._pins.setdefault(str(f["v"]["name"]).upper(), f["a"])
            for f in sorted(pins, key=lambda f: f["a"]):
                self._pins.setdefault(gpio_token(str(f["v"]["name"])).upper(), f["a"])
        return self._pins

    def bom_rows(self, label: str, schematic: str) -> dict[str, tuple[str, dict]]:
        path = self.atlas / "boards" / label / BOM
        if not path.is_file():
            return {}
        tr = self.translation("atlas", self.atlas, f"boards/{label}/{BOM}", "bom", [schematic])
        rows = {}
        for row in read_json(path):
            rows[str(row.get("ref"))] = (tr, row)
            for k, x in row.items():
                if k not in ("ref", "mpn", "value", "dni", "pins", "comment") and x not in (None, "", False, True):
                    self.L.unhome("board", f"boards/*/{BOM}", k, x)
        return rows

    def pin_names(self, label: str, schematic: str) -> dict[tuple[str, str], tuple[str, dict]]:
        path = self.atlas / "boards" / label / PIN_NAMES
        if not path.is_file():
            return {}
        tr = self.translation("atlas", self.atlas, f"boards/{label}/{PIN_NAMES}", "pin-names", [schematic])
        rows = {(ref, str(number)): (tr, row) for ref, pins in (read_json(path).get("pins") or {}).items() for number, row in pins.items()}
        for _, row in rows.values():
            if row.get("note"):
                self.L.unhome("board", f"boards/*/{PIN_NAMES}", "pins.*.*.note", row["note"])
        return rows

    def import_interfaces(self, boards: list[str], schematics: Mapping[str, str]) -> None:
        path = self.atlas / "boards" / SYSTEM
        if not path.is_file():
            return
        system = read_json(path)
        tr = self.translation("atlas", self.atlas, f"boards/{SYSTEM}", "interfaces", schematics.values())
        for k in ("power_feeds", "name_check", "proposed"):
            for row in system.get(k) or []:
                self.L.unhome("board", f"boards/{SYSTEM}", k, row.get("id") or row.get("net") if isinstance(row, dict) else row)
        for i in system.get("interfaces") or []:
            (la, ra), (lb, rb) = (str(i["a"]).split(":", 1), str(i["b"]).split(":", 1))
            if la not in schematics or lb not in schematics or i.get("rule") != MIRROR:
                self.L.unhome("board", f"boards/{SYSTEM}", f"interfaces (rule {i.get('rule')})", i.get("id"))
                continue
            self.L.read("mate", tr)
            pa = self.numbered(la, ra)
            pb = self.numbered(lb, rb)
            if not pa or len(pa) != len(pb):
                self.L.unhome("board", f"boards/{SYSTEM}", "interfaces (pin counts differ)", i.get("id"))
                continue
            prov = PROV.get(i.get("prov"), "proposed")
            top = max(pa)
            for n in pa:
                other = top + 1 - n
                if other not in pb:
                    continue
                a_pad, b_pad = f"pad:{board_id(la)}:{st.esc(ra)}:{n}", f"pad:{board_id(lb)}:{st.esc(rb)}:{other}"
                self.L.fact(f"mate:{board_id(la)}:{st.esc(ra)}:{n}", {"pad": a_pad, "to": b_pad}, [{"src": tr, "key": i["id"]}], prov,
                            deps=[schematics[la], schematics[lb], tr], imported={"src": tr, "key": f"interfaces.{i['id']}"},
                            basis=basis_of(i, prov))

    def numbered(self, label: str, ref: str) -> list[int]:
        b = board_id(label)
        return sorted(int(p["v"]["number"]) for p in self.L.facts.values()
                      if p["kind"] == "pad" and p["v"]["part"] == f"part:{b}:{st.esc(ref)}" and str(p["v"]["number"]).isdigit())

    def twins(self, d: Doc) -> list[tuple[str, dict]]:
        kept: dict[str, tuple[str, dict]] = {}
        order = []
        for f in sorted((d.folder / "records").glob("*.jsonl")):
            for rec in read_records(f):
                rid = str(rec.get("id"))
                if rid not in kept:
                    kept[rid] = (f.name, rec)
                    order.append(rid)
                    continue
                held_file, held = kept[rid]
                mine, theirs = st.rank(PROV.get(rec.get("prov"), "proposed")), st.rank(PROV.get(held.get("prov"), "proposed"))
                loser, loser_file = (held, held_file) if mine > theirs else (rec, f.name)
                if mine > theirs:
                    kept[rid] = (f.name, rec)
                self.L.unhome("knowledge" if d.about != "chip" else "silicon", f"docs/*/records/{loser_file}",
                              f"{loser.get('kind')} (a twin of the same id with a weaker or equal provenance)", rid)
        return [kept[r] for r in order]

    def import_doc(self, d: Doc) -> None:
        records = self.twins(d)
        trs = {name: self.doc_translation(d, f"records/{name}", "records") for name in sorted({n for n, _ in records})}
        if d.meta.get("kind") == "svd":
            self.import_svd(d, records, trs)
            return
        fields: dict[str, list[tuple[str, dict]]] = {}
        for name, rec in records:
            if rec.get("kind") == "field":
                fields.setdefault(str(rec.get("reg")), []).append((name, rec))
        for name, rec in records:
            home = self.home_of(d, rec)
            if home:
                self.L.read(home, d.source)
            self.import_record(d, name, rec, trs[name], fields)
        for reg, rows in sorted(fields.items()):
            if self.L.get(f"treg:{stem(d.doc_id)}:{st.esc(reg)}") is None:
                for fname, f in rows:
                    self.L.unhome("knowledge", f"docs/*/records/{fname}", "field (its register is not a held register record)", f.get("id"))
        if d.about == "chip" and any(r.get("kind") == "pin" for _, r in records):
            pins = [n for n, r in records if r.get("kind") == "pin"]
            self.L.cover("pin", self.chip, [d.source] + [trs[n] for n in pins], len(pins))
        self.import_sections(d, records)

    def import_sections(self, d: Doc, records: list[tuple[str, dict]]) -> None:
        folder = d.folder / SECTIONS
        if not folder.is_dir():
            return
        held: dict[int, set[str]] = {}
        for _, r in records:
            for k in ("text", "q"):
                if len(plain_text(r.get(k))) >= MIN_HELD_TEXT:
                    for p in pages_of(r):
                        held.setdefault(p, set()).add(plain_text(r.get(k)))
        of = self.of(d)
        base = stem(d.doc_id) if d.about != "chip" else self.chip.split(":", 1)[1]
        for path in sorted(folder.glob("*.md")):
            found = statements(path.read_bytes().decode(st.UTF8, "replace"))
            fresh = [(said, cites) for said, cites in found
                     if not any(text in plain_text(said) for p, _ in cites for text in held.get(p, ()))]
            if not fresh:
                continue
            tr = self.doc_translation(d, f"{SECTIONS}/{path.name}", "section")
            for said, cites in fresh:
                key = f"{path.stem}.{st.text_hash(said)}"
                self.L.fact(f"says:{base}:{st.esc(key)}", {"text": said, "about": [of] if of else []},
                            [{"src": d.source, "page": p, **({"label": s} if s else {})} for p, s in cites], SECTION_PROV,
                            deps=[d.source, tr], imported={"src": tr, "key": f"{SECTIONS}/{path.name}#{st.text_hash(said)}"}, merge=True)

    def plane_reader(self, name: str) -> str:
        return "silicon" if name.startswith(("rule", "quirk")) else "knowledge"

    def of(self, d: Doc) -> str | None:
        return self.chip if d.about == "chip" else self.types.get(d.doc_id)

    def note_board(self, d: Doc, rec: Mapping[str, Any]) -> str | None:
        return (board_id(str(rec["board"])) if rec.get("board") else d.about.partition(":")[2] if d.about.startswith("board:")
                else next(iter(self.board_labels)) if len(self.board_labels) == 1 else None)

    def home_of(self, d: Doc, rec: Mapping[str, Any]) -> str | None:
        """The kind of fact a document record becomes, or None where the contract has no home for it or it says nothing."""
        kind = rec.get("kind")
        if kind == "figure":
            return "says" if rec.get("what") or rec.get("caption") else None
        if kind == "note":
            return "note" if self.note_board(d, rec) in self.board_labels else "says"
        if kind == "requirement":
            return "req" if d.about == "product" else "std"
        if d.about == "chip":
            return {"limit": "limit", "timing": "timing", "pin": "pin", "quirk": "quirk", "conflict": "quirk", "rule": "trait"}.get(kind)
        if self.of(d):
            return {"limit": "limit", "timing": "timing", "pin": "tpin", "register": "treg", "strap": "strap", "passthrough": "tpass",
                    "quirk": "quirk", "conflict": "quirk", "rule": "says"}.get(kind)
        return "says" if kind in ("rule", "quirk", "conflict") else None

    def import_record(self, d: Doc, name: str, rec: dict, tr: str, fields: Mapping[str, list[tuple[str, dict]]]) -> None:
        kind = rec.get("kind")
        prov = PROV.get(rec.get("prov"))
        reader = self.plane_reader(name) if d.about == "chip" else ("product" if d.about == "product" else "knowledge")
        where = f"docs/*/records/{name}"
        if prov is None:
            self.L.unhome(reader, where, f"prov={rec.get('prov')}", rec.get("id"))
            return
        rid = str(rec.get("id"))
        deps = [d.source, tr]
        mark = {"src": tr, "key": rid}
        of = self.of(d)
        about = [of] if of else []
        sub = st.esc(rid)
        base = stem(d.doc_id) if d.about != "chip" else self.chip.split(":", 1)[1]
        basis = basis_of(rec, prov)
        used = set(RECORD_COMMON)

        def put(address: str, v: dict, label: str | None = None, keys: Iterable[str] = ()) -> None:
            used.update(keys)
            self.L.fact(address, v, cites_of(d.source, rec, label), prov, deps=deps, imported=mark, basis=basis)

        if kind in ("limit", "timing") and of:
            v = {"of": of, "param": rec.get("param") or rec.get("sym") or rid, "conditions": rec.get("cond"),
                 "clock": self.clock_of(rec) if d.about == "chip" else None}
            for k, target in LIMIT_KEYS.items():
                if rec.get(k) is not None:
                    q = quantity_of(rec[k], rec.get("unit"))
                    if q is None:
                        self.L.unhome(reader, where, f"{k} (no quantity in the contract's units)", f"{rec[k]} {rec.get('unit')}")
                    elif v.get(target) is None:
                        v[target] = q
                    else:
                        self.L.unhome(reader, where, f"{k} (typ already held)", f"{rec[k]} {rec.get('unit')}")
                    used.add(k)
            put(f"{kind}:{base}:{sub}", v, keys=("param", "cond", "unit") if rec.get("param") else ("sym", "cond", "unit"))
        elif kind == "pin" and d.about == "chip":
            numbers = rec.get("pin") if isinstance(rec.get("pin"), list) else [rec.get("pin")]
            put(f"pin:{base}:{st.esc(str(rec.get('name')))}", {"chip": self.chip, "name": rec.get("name"),
                                                              "position": {"numbers": [str(n) for n in numbers if n is not None]}},
                keys=("name", "pin", "af"))
            self.pin_table = True
            self.import_pinfn(d, rec, prov, deps, mark, basis)
        elif kind == "pin" and of:
            numbers = rec.get("pin") if isinstance(rec.get("pin"), list) else [rec.get("pin")]
            put(f"tpin:{base}:{sub}", {"of": of, "name": rec.get("name"), "numbers": [str(n) for n in numbers if n is not None],
                                       "function": rec.get("desc") or rec.get("name"), "direction": rec.get("dir"), "active": rec.get("active")},
                keys=("name", "pin", "desc", "dir", "active"))
        elif kind == "register" and of and d.about != "chip":
            self.put_treg(d, rec, fields.get(rid) or [], of, base, sub, tr, deps, reader, where, used)
        elif kind == "field" and d.about != "chip":
            return
        elif kind == "strap" and of and d.about != "chip":
            put(f"strap:{base}:{sub}", {"of": of, "pin": rec.get("pin") or "", "condition": rec.get("condition") or "",
                                        "selects": {"value": rec.get("value")}}, keys=("pin", "condition", "value"))
        elif kind == "passthrough" and of and d.about != "chip":
            ends = [pin_text(rec.get(k)) for k in ("from_pin", "to_pin")]
            if not all(ends):
                self.L.unhome(reader, where, "passthrough (an end that names no pin)", rid)
                return
            put(f"tpass:{base}:{sub}", {"of": of, "from": ends[0], "to": ends[1], "when": str(rec.get("when") or "").strip() or None},
                keys=("from_pin", "to_pin", "when"))
        elif kind == "quirk" and of:
            put(f"quirk:{base}:{sub}", {"of": of, "text": rec.get("text")}, keys=("text",))
        elif kind == "conflict" and of:
            put(f"quirk:{base}:{sub}", {"of": of, "text": rec.get("text")}, keys=("text",))
        elif kind == "rule" and d.about == "chip":
            put(f"trait:{base}:{sub}", {"chip": self.chip, "text": rec.get("text")}, keys=("text",))
        elif kind in ("rule", "quirk", "conflict"):
            put(f"says:{base}:{sub}", {"text": rec.get("text"), "about": about}, keys=("text",))
        elif kind == "figure" and not (rec.get("what") or rec.get("caption")):
            self.L.unhome(reader, where, "figure (no text: the figure was not read)", rid)
            return
        elif kind == "figure":
            put(f"says:{base}:{sub}", {"text": rec.get("what") or rec.get("caption"), "about": about}, label=rec.get("fig"),
                keys=("what", "fig"))
        elif kind == "note":
            b = self.note_board(d, rec)
            put(f"note:{b}:{sub}" if b in self.board_labels else f"says:{base}:{sub}", {"text": rec.get("text"), "about": about},
                keys=NOTE_KEYS)
        elif kind == "requirement" and d.about == "product":
            put(f"req:{st.esc(str(rec.get('rid') or rid))}", {"text": rec.get("text")}, keys=("text", "rid"))
        elif kind == "requirement":
            put(f"std:{base}:{sub}", {"standard": d.meta.get("title") or d.meta.get("part") or d.doc_id, "text": rec.get("text")},
                keys=("text",))
        else:
            self.L.unhome(reader, where, f"{kind} (no kind of the contract holds it)", rid)
            return
        for k, x in rec.items():
            if k not in used and x not in (None, "", [], {}):
                self.L.unhome(reader, where, f"{kind}.{k}", x)

    def import_pinfn(self, d: Doc, rec: Mapping[str, Any], prov: str, deps: list[str], mark: Mapping[str, str], basis: Any) -> None:
        af = rec.get("af")
        if not isinstance(af, dict):
            if af not in (None, "", [], {}):
                self.L.unhome("silicon", "docs/*/records/pin.jsonl", "af (not a map from function number to signal)", rec.get("id"))
            return
        chip = self.chip.split(":", 1)[1]
        pin = f"pin:{chip}:{st.esc(str(rec.get('name')))}"
        for key, signals in sorted(af.items()):
            number = AF_KEY.match(str(key))
            for signal in signals if isinstance(signals, list) else [signals]:
                self.L.read("pinfn", d.source)
                if number is None or not isinstance(signal, str) or not signal.strip():
                    self.L.unhome("silicon", "docs/*/records/pin.jsonl", "af (a key that is no function number or an empty signal)",
                                  f"{rec.get('id')} {key}")
                    continue
                periph = f"periph:{chip}:{st.esc(signal.split('_')[0])}"
                self.L.fact(f"pinfn:{chip}:{st.esc(str(rec.get('name')))}:{st.esc(signal)}",
                            {"pin": pin, "signal": signal, "select": int(number.group(1)), "periph": periph if self.L.get(periph) else None},
                            cites_of(d.source, rec), prov, deps=deps, imported=dict(mark), basis=basis)

    def put_treg(self, d: Doc, rec: dict, fields: list[tuple[str, dict]], of: str, base: str, sub: str, tr: str, deps: list[str],
                 reader: str, where: str, used: set[str]) -> None:
        address = hex_of(rec.get("addr"))
        if address is None:
            self.L.unhome(reader, where, "register (an address that is not one number)", f"{rec.get('id')} {rec.get('addr')}")
            return
        out: dict[str, dict] = {}
        provs = [PROV.get(rec.get("prov"), "proposed")]
        more_deps = set(deps)
        for fname, f in fields:
            bits = [b for b in f.get("bits") or [] if isinstance(b, int)]
            if len(bits) != 2:
                self.L.unhome(reader, f"docs/*/records/{fname}", "field (bits are not two numbers)", f.get("id"))
                continue
            row = {"lsb": min(bits), "width": abs(bits[0] - bits[1]) + 1}
            for k, target in (("access", "access"), ("reset", "reset"), ("desc", "text")):
                if isinstance(f.get(k), str) and f[k]:
                    row[target] = f[k]
            values = enum_values(f.get("enum"))
            if values:
                row["values"] = values
            out[str(f.get("name"))] = row
            provs.append(PROV.get(f.get("prov"), "proposed"))
            more_deps.add(self.doc_translation(d, f"records/{fname}", "records"))
            for k, x in f.items():
                if k not in RECORD_COMMON | {"bits", "access", "reset", "desc", "enum", "reg", "name"} and x not in (None, "", [], {}):
                    self.L.unhome(reader, f"docs/*/records/{fname}", f"field.{k}", x)
        v = {"of": of, "name": rec.get("name"), "address": address, "reset": hex_of(rec.get("reset")), "fields": out or None}
        if rec.get("reset") is not None and v["reset"] is None:
            self.L.unhome(reader, where, "register.reset (not one number)", rec.get("reset"))
        used.update(("name", "addr", "reset"))
        prov = st.weakest(provs)
        self.L.fact(f"treg:{base}:{sub}", v, cites_of(d.source, rec), prov, deps=sorted(more_deps), imported={"src": tr, "key": str(rec.get("id"))},
                    basis=basis_of(rec, prov))

    def import_svd(self, d: Doc, records: list[tuple[str, dict]], trs: Mapping[str, str]) -> None:
        chip = self.chip.split(":", 1)[1]
        periphs = {p["v"]["name"]: p for p in self.L.facts.values() if p["kind"] == "periph"}
        regs: dict[str, str] = {}
        dropped: set[str] = set()
        held = {kind: sum(rec.get("kind") == word for _, rec in records) for kind, word in (("reg", "register"), ("field", "field"))}
        for name, rec in records:
            if rec.get("kind") != "register":
                continue
            rid = str(rec.get("id"))
            # `<device slug>.reg.<PERIPH>.<REG>`: the slug holds no dot and need not equal the document's `part`.
            pname = rid.partition(".reg.")[2].split(".")[0]
            periph = periphs.get(pname)
            addr, base = int_of(rec.get("addr")), int_of((periph or {"v": {}})["v"].get("base"))
            if periph is None or addr is None or base is None:
                self.L.unhome("silicon", f"docs/*/records/{name}", "register (no peripheral or address)", rid)
                dropped.add("reg")
                continue
            address = f"reg:{chip}:{st.esc(pname)}:{st.esc(str(rec['name']))}"
            self.L.fact(address, {"periph": periph["a"], "name": rec["name"], "offset": f"0x{addr - base:x}", "reset": hex_of(rec.get("reset")),
                                  "width": rec.get("width") if isinstance(rec.get("width"), int) else None},
                        [{"src": d.source, "key": f"{pname}.{rec['name']}"}], PROV.get(rec.get("prov"), "proposed"), deps=[d.source, trs[name]],
                        imported={"src": trs[name], "key": rid})
            regs[rid] = address
            for k in ("desc", "access"):
                if rec.get(k):
                    self.L.unhome("silicon", f"docs/*/records/{name}", f"register.{k}", rec[k])
        for name, rec in records:
            if rec.get("kind") != "field":
                if rec.get("kind") != "register":
                    self.L.unhome("silicon", f"docs/*/records/{name}", f"{rec.get('kind')} (no kind of the contract holds it)", rec.get("id"))
                continue
            reg = regs.get(str(rec.get("reg")))
            bits = [b for b in rec.get("bits") or [] if isinstance(b, int)]
            if reg is None or len(bits) != 2:
                self.L.unhome("silicon", f"docs/*/records/{name}", "field (no register or bits)", rec.get("id"))
                dropped.add("field")
                continue
            address = f"field:{reg.split(':', 1)[1]}:{st.esc(str(rec['name']))}"
            self.L.fact(address,
                        {"reg": reg, "name": rec["name"], "lsb": min(bits), "width": abs(bits[0] - bits[1]) + 1,
                         "values": enum_values(rec.get("enum")) or None},
                        [{"src": d.source, "key": f"{reg.split(':', 2)[2].replace(':', '.')}.{rec['name']}"}], PROV.get(rec.get("prov"), "proposed"),
                        deps=[d.source, trs[name]], imported={"src": trs[name], "key": str(rec.get("id"))})
            self.clock_field(d, address, rec, trs[name])
            for k in ("desc", "access", "reset"):
                if rec.get(k):
                    self.L.unhome("silicon", f"docs/*/records/{name}", f"field.{k}", rec[k])
        # Coverage lets a reader answer "it does not exist", so one dropped record of a kind withholds that kind's row.
        for kind in ("reg", "field"):
            if kind not in dropped:
                self.L.cover(kind, self.chip, [d.source] + list(trs.values()), held[kind])
            else:
                self.L.read(kind, self.chip, held[kind])
        if not dropped and not self.enable_registers:
            self.L.fact(f"trait:{chip}:{NO_GATE}", {"chip": self.chip, "text": NO_GATE_TEXT}, [{"src": d.source, "key": "RCC"}],
                        "deterministic", deps=[d.source] + list(trs.values()))
            self.L.cover("gate", self.chip, [d.source] + list(trs.values()), 0)

    def clock_field(self, d: Doc, address: str, rec: Mapping[str, Any], tr: str) -> None:
        chip = self.chip.split(":", 1)[1]
        reg_id = str(rec.get("reg"))
        periph_name, reg_name, name = reg_id.split(".")[-2], reg_id.split(".")[-1], str(rec.get("name"))
        cites = [{"src": d.source, "key": f"{periph_name}.{reg_name}.{name}"}]
        prov = PROV.get(rec.get("prov"), "proposed")
        mark = {"src": tr, "key": str(rec.get("id"))}
        deps = [d.source, tr]
        desc = str(rec.get("desc") or "")
        if periph_name == "RCC" and ENABLE_REGISTER.match(reg_name) and not SLEEP_REGISTER.search(reg_name) and name.endswith("EN"):
            self.enable_registers.add(reg_name)
            self.L.read("gate", self.chip)
            periph = f"periph:{chip}:{st.esc(name[:-2])}"
            gate = f"gate:{chip}:{st.esc(name[:-2])}"
            if self.L.get(periph) is None:
                self.L.unhome("silicon", "docs/*/records/field.jsonl", "field (an enable bit that names no peripheral of the SVD)", rec.get("id"))
            elif self.L.get(gate) is not None:
                self.L.unhome("silicon", "docs/*/records/field.jsonl", "field (a second enable bit of one peripheral)", rec.get("id"))
            else:
                self.L.fact(gate, {"periph": periph, "field": address}, cites, prov, deps=deps, imported=mark)
        on = OSCILLATOR_ON.match(name)
        if periph_name == "RCC" and on:
            stem = on.group(1)
            word = desc.split(" ")[0] if desc else ""
            clock = word if word.startswith(stem) and word != name and re.fullmatch(r"[A-Z0-9]+", word) else stem
            self.L.fact(f"clk:{chip}:{st.esc(clock)}", {"chip": self.chip, "name": clock, "role": "pll" if stem.startswith("PLL") else "oscillator",
                                                      "enable": address}, cites, prov, deps=deps, imported=mark)
            self.clock_names.setdefault(stem, f"clk:{chip}:{st.esc(clock)}")
            self.clock_names[clock] = f"clk:{chip}:{st.esc(clock)}"
        parent = SOURCE_OF.match(desc) or (SOURCE_REGISTER.match(reg_name) if name == "SRC" else None)
        if parent and isinstance(rec.get("enum"), dict):
            sources = []
            for text in rec["enum"].values():
                m = SOURCE_TEXT.match(str(text))
                if not m:
                    continue
                q = st.quantity(m.group(1).replace(" ", ""))
                source = f"clk:{chip}:{st.esc(m.group(2))}"
                self.L.fact(source, {"chip": self.chip, "name": m.group(2), "role": "synthesized" if "synthesized" in str(text) else "oscillator",
                                     "frequency": q}, cites, prov, deps=deps, imported=mark, merge=True)
                self.clock_names[m.group(2)] = source
                sources.append(source)
            if sources:
                top = parent.group(1)
                self.L.fact(f"clk:{chip}:{st.esc(top)}", {"chip": self.chip, "name": top, "role": "clock", "sources": sorted(sources)}, cites, prov,
                            deps=deps, imported=mark, merge=True)
                self.clock_names[top] = f"clk:{chip}:{st.esc(top)}"

    def clock_of(self, rec: Mapping[str, Any]) -> str | None:
        sym, param = str(rec.get("sym") or ""), str(rec.get("param") or "")
        names = {**{pin: self.clock_names[c] for pin, c in CLOCK_PINS.items() if c in self.clock_names}, **self.clock_names}
        hits = set()
        for name in sorted(names, key=len, reverse=True):
            if name in sym or re.search(rf"\b{re.escape(name)}\b", param):
                hits.add(names[name])
                sym, param = sym.replace(name, " "), re.sub(rf"\b{re.escape(name)}\b", " ", param)
        return hits.pop() if len(hits) == 1 else None

    def register_readers(self) -> list[str]:
        files: dict[str, set[str]] = {}
        for f in self.L.facts.values():
            for s in f.get("deps") or []:
                if self.L.sources[s]["kind"] == "translation":
                    files.setdefault(f["plane"], set()).add(s)
        folders = {"atlas": str(self.atlas), **{s["name"]: str(s["atlas"]) for s in self.req.get("shared") or []}}
        for plane, ids in sorted(files.items()):
            rows = [self.L.sources[s] for s in sorted(ids)]
            roots = sorted({r["root"] for r in rows})
            tools = sorted({r["label"] for r in rows})
            self.L.reader(plane, VERSION, self.code, [plane],
                          {"from": " + ".join(folders[r] for r in roots), "version": st.digest(st.canon([[r["id"], r["version"]] for r in rows])),
                           "tool": "; ".join(tools)})
            self.L.charge(plane, "imported")
        return sorted(files)


def gpio_token(name: str) -> str:
    m = GPIO.match(name)
    return m.group(1) if m else name


def enum_values(enum: Any) -> dict[str, int]:
    if not isinstance(enum, dict):
        return {}
    out = {}
    for key, text in enum.items():
        n = int_of(key)
        if n is None:
            continue
        m = ENUM_NAME.match(str(text)) if isinstance(text, str) else None
        out[m.group(1) if m else str(text)] = n
    return out


def import_hardware(ledger: Ledger, request: Mapping[str, Any]) -> Hardware:
    return Importer(ledger, request).run()
