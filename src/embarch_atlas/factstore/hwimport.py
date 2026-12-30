from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping

from .. import answers, boardfiles, bomfile, hw, interfaces, overlay, sheetnotes
from . import formats, hwaccount, hwbom, hwconfigs, hwproduct, ordered, padlook, settled
from . import store as st
from .ledger import Ledger, code_hash, file_hash

VERSION = "0.2.0"
TOOL = "embarch-atlas"
CODE = tuple(Path(m.__file__).resolve() for m in (bomfile, hwaccount, hwbom, hwconfigs, hwproduct, ordered, padlook, settled)) + (Path(__file__).resolve(),)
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
OVERLAY = "overlay:"
PROV = {"deterministic": "deterministic", "deterministic+crosschecked": "deterministic", "llm-verified": "llm-verified",
        "llm-unverified": "proposed", None: "proposed", "engineer-declared": "engineer-declared",
        "engineer-confirmed": "engineer-confirmed"}
DOC_ROLES = {"datasheet": "datasheet", "reference-manual": "reference-manual", "svd": "svd", "prd": "prd", "appnote": "note",
             "manual": "manual", "standard": "standard", "note": "note", "notes": "note", "spreadsheet": "note"}
NOTE_DOCS = ("notes", "spreadsheet", "schematic")
NOTE_KEYS = ("text", "board", "line", "topic", "sheet", "cells", "row", "section")
CHIP_DOCS = ("svd", "reference-manual")
RAIL_VOLTS = re.compile(r"(?<![0-9A-Za-z.])(?:VDD|VCC|[VP+])?(?:(\d{1,2})V(\d{0,2})|(\d{1,2})\.(\d{1,2})V)(?![0-9A-Za-z])", re.I)
QUANTITIES = re.compile(r"(?<![\w.\-])(-?\d+(?:\.\d+)?)\s?((?:[mµuk]?A|[mµuk]?V|[kMG]?Hz|[mµun]?s|[mµu]?W|mAh|°C|k?Ω|k?Ohm))(?![\w/])")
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
DECLARATION_KINDS = ("part", "confirm", "note", "rework", "draft")
DECLARATION_ROOT = "declarations"
MIN_CHIP_NAME = 6       # letters and digits two part names share before one is read as the other's order code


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
    configs: list[dict] = field(default_factory=list)       # the manifest's hardware rows, the target's own first
    account: list[dict] = field(default_factory=list)       # a row a record of the atlas: held where, or left why
    settled: list[settled.Settled] = field(default_factory=list)   # what an engineer said of the firmware's devices, and his bridges
    confirms: list[settled.Settled] = field(default_factory=list)  # his answers that confirm facts: a reader's own are not there yet


def board_id(label: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", label.lower())


def stem(doc_id: str) -> str:
    return st.esc(doc_id.partition("@")[0].lower())


def mpn_key(text: Any) -> str:
    return NOT_MPN.sub("", str(text or "").upper())


def same_chip(a: Any, b: Any) -> bool:
    """Whether one part name is the other, its order code or its family's: an `x` in either stands for any character."""
    x, y = mpn_key(a), mpn_key(b)
    n = min(len(x), len(y))
    alike = [p == q for p, q in zip(x, y)]
    return n >= MIN_CHIP_NAME and sum(alike) >= MIN_CHIP_NAME and all(ok or "X" in (p, q) for ok, p, q in zip(alike, x, y))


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


def described_value(ref: str, text: Any) -> dict | None:
    """The one quantity of a part's own unit in a purchase description, `CAP CER 0.1UF 16V X7R 0402`. A capital M is mega or milli."""
    unit = UNIT_BY_CLASS.get((DESIGNATOR.match(ref) or [""])[0].upper())
    sign = {"Ohm": "(?:OHMS?|Ω|Ω)", "F": "F", "H": "H"}.get(unit)
    found = re.findall(rf"(?<![\w./])(\d+(?:\.\d+)?)\s?([pnuµmkM]?)\s?{sign}(?![\w/])", str(text or ""), re.I) if sign else []
    if len(found) != 1 or found[0][1] in ("M", "m") and unit != "Ohm" or found[0][1] == "M" and "MOHM" in str(text):
        return None
    number, prefix = found[0]
    return st.quantity(f"{number} {prefix if prefix == 'M' else prefix.lower()}{unit}")


def printed_voltage(name: str) -> dict | None:
    """The one voltage a rail's name prints: `3V3_SNS`, `VDD_1V8`, `+3.3V`."""
    found = {(a or c, b or d or "0") for a, b, c, d in RAIL_VOLTS.findall(name)}
    return st.quantity("{}.{} V".format(*found.pop())) if len(found) == 1 else None


def role_of_record(rec: Mapping[str, Any]) -> str | None:
    if rec.get("type") == "ground":
        return "ground"
    return "rail" if rec.get("type") == "supply" and rec.get("flow") in ("sink", "source") else None


def stated_quantity(text: Any) -> dict | None:
    """The quantity of a requirement whose words give just one. Whether it is a floor or a ceiling is for a reader of the words."""
    found = QUANTITIES.findall(str(text or ""))
    return quantity_of(*found[0]) if len(found) == 1 else None


def stated_level(text: Any) -> str | None:
    """The one active level a pin's description gives. A level that can be programmed is none."""
    found = {x.lower() for x in re.findall(r"\bactive[- ](low|high)\b", str(text or ""), re.I)}
    return found.pop() if len(found) == 1 and not re.search(r"program|configur|select|default|polarity", str(text), re.I) else None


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
    return {"by": "engineer", "on": str(rec.get("declared") or ""), 
            "text": str(rec.get("note") or rec.get("basis") or "as the translation recorded it")}


class Importer:
    def __init__(self, ledger: Ledger, request: Mapping[str, Any]):
        self.L = self.main = ledger
        self.req = request
        self.atlas = Path(request["atlas"])
        self.config = tomllib.loads((self.atlas / CONFIG).read_bytes().decode(st.UTF8))
        self.fw_root = request.get("fw_root", "fw")
        self.fw = Path(request.get("fw_path") or self.config.get("project", {}).get("fw") or self.atlas.parents[1])
        self.sources_dir = (self.config.get("project") or {}).get("sources") or DEFAULT_SOURCES
        self.notes = dict(request.get("tool_notes") or {})
        self.code = code_hash(*CODE)
        self.inventory = self._inventory()
        self.by_name: dict[str, list[str]] | None = None
        self.chip: str | None = None
        self.mcu_part: str | None = None
        self.types: dict[str, str] = {}
        self.parts_by_mpn: dict[str, list[str]] = {}
        self.type_base: dict[str, str] = {}
        self.answered_type: dict[str, str] = {}                 # an MPN -> the type whose document the engineer said is its
        self.refused_types: dict[str, set[str]] = {}
        self.enable_registers: set[str] = set()
        self.clock_names: dict[str, str] = {}
        self.target = request.get("target")
        self.config_file = CONFIG
        self.revs: dict[str, list[str]] = {}                    # board label -> its revisions that have a netlist, the latest last
        self.bindings: dict[str, Any] = {}
        self.answers = answers.load(self.atlas)
        self.answered_docs = answers.load_documents(self.atlas)
        self.pin_said: dict[str, list[dict]] = {}               # a type or the chip -> its pin records
        self.rework_state: dict[str, str] = {}
        self.overlay_of: dict[str, dict] = {}                   # an overlay's id -> what a fact it changes rests on
        self.addresses: set[str] = set()                        # every board address, in any configuration
        self.held: dict[tuple[str, str], list[str]] = {}
        self.left: dict[tuple[str, str], str] = {}
        self.said: set[tuple[str, str, str]] = set()
        self.read_files: dict[Path, Any] = {}
        self.fields_set: set[tuple[str, str]] = set()           # (part, declared field) an overlay set in the drawing at hand
        self.declared: list[tuple[str, dict]] = []              # (board label, row) of the declarations file's reworks that give a configuration
        self.bills: dict[tuple[str, str], hwbom.Bill] = {}      # (board label, revision) -> the list it is ordered from, as found
        self.product = hwproduct.Product(self)
        self.board_labels: dict[str, str] = {}
        self.schematic_of: dict[str, str] = {}
        self.applied: set[str] = set()
        self.confirmed: set[tuple[str, str]] = set()            # (an answer's id, a fact it confirmed)
        self.name_prov: dict[str, str] = {}                     # a pad whose net is disputed -> how its name is known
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

    # ---------------------------------------------------------------- what was read, held and left

    @property
    def quiet(self) -> bool:
        """A board drawn again for a rework or a variant: the bare drawing has said what is not held."""
        return getattr(self.L, "quiet", False)

    def json(self, path: Path) -> Any:
        if path not in self.read_files:
            self.read_files[path] = read_json(path)
        return self.read_files[path]

    def rel(self, path: Path) -> str:
        return path.relative_to(self.atlas).as_posix() if path.is_relative_to(self.atlas) else str(path)

    def file_of(self, file: str) -> str:
        """`<root>:<path>` of a source, of a path that already says its root, or of one in the project's atlas."""
        s = self.L.sources.get(file)
        return f"{s['root']}:{s['path']}" if s else file if ":" in file else f"atlas:{file}"

    def hold(self, file: str, key: str, address: str) -> None:
        if not self.quiet:
            self.held.setdefault((self.file_of(file), key), []).append(address)

    def leave(self, reader: str, file: str, key: str, field: str, example: Any = None, where: str | None = None) -> None:
        """A whole record that becomes no fact: listed with why, and counted in the account."""
        self.L.unhome(reader, where or self.file_of(file).split(":", 1)[1], field, key if example is None else example)
        if not self.quiet:
            self.left.setdefault((self.file_of(file), key), field)

    def once(self, reader: str, where: str, field: str, example: str) -> None:
        """A remark several configurations would repeat."""
        if (where, field, example) not in self.said:
            self.said.add((where, field, example))
            self.main.unhome(reader, where, field, example)

    def declaration(self, rel: str, role: str) -> str:
        """A file the engineer owns in the project's atlas, as the source its facts cite."""
        return self.L.source({"id": f"src:decl:atlas:{st.esc(rel)}", "kind": "declaration", "role": role, "root": "atlas", "path": rel,
                              "version": file_hash(self.atlas / rel), "label": TOOL})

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
        self.find_revisions()
        schematics = {}
        for label, revs in self.revs.items():
            for rev in revs:
                src = self.json(self.board_file(label, NETLIST, rev)).get("source") or {}
                name = board_id(label) if rev == revs[-1] else f"{board_id(label)}.{st.esc(rev)}"
                schematics[(label, rev)] = self.document(f"src:doc:{name}.schematic", "schematic", src["sha256"], src["file"], None,
                                                         board_id(label), rev)
        self.schematics = schematics
        config_tr = self.translation("atlas", self.atlas, CONFIG, "config", schematics.values())
        self.board_labels = {board_id(b): b for b in self.revs}
        self.schematic_of = {board_id(b): schematics[(b, revs[-1])] for b, revs in self.revs.items()}
        bindings = self.atlas / hwproduct.BINDINGS
        self.bindings = self.json(bindings) if bindings.is_file() else {}
        docs = self.load_docs(schematics)
        self.import_chip(docs, config_tr, self.schematic_of)
        self.import_types(docs)
        for d in sorted(docs, key=lambda d: d.meta.get("kind") != "svd"):
            self.import_doc(d)
        self.import_overlays()
        configs = hwconfigs.plan(self)
        rows = hwconfigs.scope(self.L, hwconfigs.draw(self, configs))
        manifest = hwconfigs.manifest(self, configs)
        self.addresses = {a for held in rows.values() for a in held}
        self.hold_variants(manifest)
        self.product.product()
        self.product.issues()
        self.import_feeds()
        self.product.answers(rows)
        base = manifest[0].get("base") or manifest[0]["id"]
        self.settle(rows[base], base)
        self.apply_declarations(rows[base])
        hwaccount.leave_listed(self)
        readers = self.register_readers()
        return Hardware(self.chip, self.mcu_part, {board_id(b): {"label": b, "revision": revs[-1], "schematic": schematics[(b, revs[-1])]}
                                                  for b, revs in self.revs.items()},
                        sorted(s["id"] for s in self.L.sources.values() if s["kind"] == "document"), readers, config_tr,
                        list(self.L.hashes), manifest, hwaccount.account(self),
                        [s for s in self.settled if "bridge" in s.draft or s.draft["claim"]["predicate"] == settled.REPRESENTS],
                        [settled.Settled(r, True, b, [{"src": b["src"], "key": r["id"]}]) for r in self.declarations if r["kind"] == "confirm"
                         for b in [self.declaration_basis([r])]])

    def find_revisions(self) -> None:
        for label in self.target_boards():
            drawn = [r for r in boardfiles.revisions(self.atlas, label) if self.board_file(label, NETLIST, r).is_file()]
            if not drawn:
                raise FileNotFoundError(self.atlas / "boards" / label / NETLIST)
            self.revs[label] = drawn
            file = f"boards/{label}/{boardfiles.REVS}"
            for r in (boardfiles.revs_doc(self.atlas, label) or {}).get("revs") or []:
                if r["rev"] in drawn:
                    self.hold(file, r["rev"], f"board:{board_id(label)}")
                else:
                    self.leave("board", file, r["rev"], "revs (no netlist of this revision is translated)")
                self.product.rest("board", file, "revs", r, ("rev", "source"))

    def board_file(self, label: str, name: str, rev: str) -> Path:
        return boardfiles.file(self.atlas, label, name, rev)

    # ---------------------------------------------------------------- reworks, variants and the drawings they give

    def import_overlays(self) -> None:
        """Every declared rework is a fact, applied or not; a variant is the configuration it names."""
        for label in self.revs:
            file = f"boards/{label}/{boardfiles.REWORKS}"
            for r in hw.reworks(self.atlas, label):
                state, _ = hw.rework_status(self.atlas, r)
                self.rework_state[r["id"]] = state
                source, address = self.declaration(file, "rework"), hwconfigs.rw_address(r["id"])
                prov = "proposed" if state == "proposed" else PROV.get(r.get("prov"), "proposed")
                origin = r.get("origin") or {}
                basis = {"by": "engineer", "on": str(origin.get("confirmed") or ""), "text": str(r.get("basis") or r["name"]), "src": source}
                self.L.fact(address, {"revision": r["base"], "ops": r["ops"], "confirmed": state == "confirmed"},
                            [{"src": source, "key": r["id"]}], prov, deps=[source], basis=basis if prov.startswith("engineer-") else None)
                self.overlay_of[r["id"]] = {"rw": address, "src": source, "key": r["id"], "prov": prov}
                if state != "confirmed":
                    self.L.unhome("board", file, f"reworks ({state}: held, with no configuration of its own)", r["id"])
                for k, x in r.items():
                    if k not in ("id", "base", "ops", "status", "prov", "basis", "fp") and x not in (None, "", [], {}):
                        self.L.unhome("board", file, f"reworks.{k}", x)
        for v in hw.variants_doc(self.atlas).get("variants") or []:
            prov = "proposed" if v.get("status") == "proposed" else PROV.get(v.get("prov"), "proposed")
            self.overlay_of[v["id"]] = {"rw": None, "src": self.declaration(f"boards/{hw.VARIANTS}", "rework"), "key": v["id"], "prov": prov}
        name = Path(str(self.req.get("declarations") or "")).name
        held = {hwconfigs.rw_address(r) for r in self.rework_state}
        for row in [r for r in self.declarations if r["kind"] == "rework"]:
            label = self.board_labels.get(board_id(str(row["board"])))
            if label is None:
                self.L.unhome("declarations", name, "declaration (names a board the target does not have)", row["id"])
                continue
            address = hwconfigs.rw_address(f"rw:{label}:{row['id']}")
            if address in held:
                self.L.unhome("declarations", name, "declaration (a rework of that id is declared in the atlas)", row["id"])
                continue
            self.L.fact(address, {"revision": str(row["revision"]), "ops": row["ops"], "confirmed": row["confirmed"]},
                        self.declaration_cites(row, board_id(label)), "engineer-declared", deps=[self.declaration_source],
                        basis=self.declaration_basis([row]))
            self.overlay_of[f"rw:{label}:{row['id']}"] = {"rw": address, "src": self.declaration_source, "key": row["id"],
                                                             "prov": "engineer-declared"}
            why = ("it is not confirmed" if not row["confirmed"] else "its revision has no netlist" if str(row["revision"]) not in self.revs[label]
                   else self.ops_error(label, str(row["revision"]), row["ops"]))
            if why:
                self.L.unhome("declarations", name, f"declaration (a rework with no configuration: {why})", row["id"])
            else:
                self.declared.append((label, row))

    def ops_error(self, label: str, rev: str, ops: list[Any]) -> str | None:
        try:
            unknown = [op for op in ops if op["op"] not in overlay.OPS]
            overlay.apply(*hw.base_board(self.atlas, label, rev), [("rw", ops)])
        except (KeyError, TypeError, AttributeError, ValueError):
            unknown = ops
        return "an operation the overlay format does not have" if unknown else None

    def hold_variants(self, manifest: list[dict]) -> None:
        for v in hw.variants_doc(self.atlas).get("variants") or []:
            file = f"boards/{hw.VARIANTS}"
            on = [c["id"] for c in manifest if f"var:{c['variant']}" == v["id"]]
            for c in on:
                self.hold(file, v["id"], c)
            if not on:
                self.leave("board", file, v["id"], "variants (proposed: it has no configuration)")
            self.product.rest("board", file, "variants", v, ("id", "status", "prov", "boards"))

    def draw(self, label: str, rev: str, netlist: Mapping[str, Any], bom: list[dict], quiet: bool = False,
             fields: Iterable[tuple[str, str]] = (), bare: Mapping[str, Any] | None = None) -> dict[str, dict]:
        """The board facts of one drawing, by address, and nothing of them in the store yet."""
        self.L, self.fields_set = hwconfigs.Sheet(self.main, quiet), set(fields)
        try:
            self.import_board(label, rev, netlist, bom, bare or netlist)
            return self.L.rows()
        finally:
            self.L, self.fields_set = self.main, set()

    def derived(self, rows: dict[str, dict], bare: Mapping[str, dict]) -> dict[str, dict]:
        """What one configuration's parts and pads give together: mated contacts and circuit claims."""
        sheet = hwconfigs.Sheet(self.main, quiet=True)
        self.import_interfaces(sheet, rows)
        self.product.claims(sheet, rows, bare)
        self.main.refused += [x for x in sheet.refused if x not in self.main.refused]
        return sheet.rows()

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

    def apply_declarations(self, base: Mapping[str, dict]) -> None:
        """Confirmations and notes. A confirmation is of the board as drawn: a rework's own version of the fact keeps its strength."""
        self.confirm(base)
        name = Path(str(self.req.get("declarations") or "")).name
        for row in self.declarations:
            kind = row["kind"]
            if kind == "part":
                if row["id"] not in self.applied:
                    self.L.unhome("declarations", name, "declaration (names a part the import does not hold)", row["id"])
                continue
            if kind != "note":
                continue
            b = board_id(str(row["board"]))
            if b not in self.board_labels:
                self.L.unhome("declarations", name, "declaration (names a board the target does not have)", row["id"])
                continue
            cites = self.declaration_cites(row, b)
            about = [a for a in row.get("about") or [] if str(a) in self.addresses or self.L.get(str(a))]
            if len(about) != len(row.get("about") or []):
                self.L.unhome("declarations", name, "declaration about (a fact the import does not hold)", row["id"])
            self.L.fact(f"note:{b}:{st.esc(row['id'])}", {"text": row["text"], "about": about}, cites, "engineer-declared",
                        deps=[self.declaration_source], basis=self.declaration_basis([row]))

    def confirm(self, base: Mapping[str, dict], last: bool = True) -> None:
        """The facts an engineer confirmed. A reader's are for `settled.confirm_image`."""
        for row in [r for r in self.declarations if r["kind"] == "confirm"]:
            for a in formats.listed(row["fact"]):
                fact = base.get(a) or (self.L.get(a) if last else None)
                if (row["id"], a) in self.confirmed or settled.of_firmware(a) or (fact is None and not last):
                    continue
                why = settled.confirm(fact, settled.Settled(row, True, self.declaration_basis([row]), self.declaration_cites(row, a.split(":")[1])))
                if why is None:
                    self.confirmed.add((row["id"], a))
                elif last:
                    self.L.unhome("declarations", Path(str(self.req.get("declarations"))).name, f"declaration ({why})", row["id"])

    def settle_fields(self, base: dict[str, dict], config: str) -> None:
        """The confirmed claims a board fact's own field states, before anything is worked out from the drawing."""
        self.settled = self.settled_drafts()
        for s in self.settled:
            c = s.draft.get("claim")
            if c and s.confirmed and c["subject"] in base and settled.field_of(c) and settled.refusal(self, s, base, config) is None:
                settled.fill(self, s, base)
                self.applied.add(s.draft["id"])
        self.confirm(base, last=False)

    def settle(self, base: Mapping[str, dict], config: str) -> None:
        """The other settled claims of the boards and the documents; each that has no place in them is listed with why."""
        for s in self.settled:
            c = s.draft.get("claim")
            if not c or c["predicate"] == settled.REPRESENTS or s.draft["id"] in self.applied:
                continue
            why = settled.refusal(self, s, base, config)
            if why:
                self.L.unhome("declarations", Path(str(self.req.get("declarations"))).name, f"draft ({why})", s.draft["id"])
            else:
                (settled.refuse if not s.confirmed else settled.fill if settled.field_of(c) else settled.link)(self, s, base)

    def settled_drafts(self) -> list[settled.Settled]:
        """The drafts of the worklist an answer names. A cite of a source this store does not have is left out and listed."""
        out, name = [], Path(str(self.req.get("declarations") or "")).name
        answered = [r for r in self.declarations if r["kind"] == "draft"]
        drafts = {d["id"]: d for d in formats.rows(self.atlas, "worklist")} if answered else {}
        for row, ident in [(r, i) for r in answered for i in formats.listed(r["draft"])]:
            d = drafts.get(ident)
            if d is None or formats.draft_id(d) != ident:
                self.L.unhome("declarations", name, "draft (not on the worklist)" if d is None else "draft (changed since it was answered)", row["id"])
                continue
            basis = self.declaration_basis([row])
            known = [c for c in d["cites"] if c["src"] in self.L.sources]
            if len(known) < len(d["cites"]):
                self.L.unhome("declarations", name, "draft cite (no document of this store)", d["id"])
            out.append(settled.Settled(d, row["verdict"] == "confirmed", basis, [{"src": basis["src"], "key": row["id"]}, *known]))
        return out

    def target_boards(self) -> list[str]:
        if self.req.get("boards"):
            return list(self.req["boards"])
        target = next((t for t in self.config.get("targets") or [] if t.get("name") == self.req.get("target")), None)
        if target and target.get("schematic_boards"):
            return list(target["schematic_boards"])
        return [b["label"] for b in self.config.get("boards") or []]

    def doc_folders(self) -> list[tuple[str, Path, set[str] | None]]:
        """(root, atlas folder, the documents taken from it): a shared atlas gives only the ones this project does not translate itself."""
        mine = {p.name for p in (self.atlas / "docs").glob("*") if (p / DOC).is_file()}
        return [("atlas", self.atlas, None)] + [(s["name"], Path(s["atlas"]), set(s["docs"]) - mine) for s in self.req.get("shared") or []]

    def load_docs(self, schematics: Mapping[tuple[str, str], str]) -> list[Doc]:
        found = []
        for root, folder, only in self.doc_folders():
            for d in sorted((folder / "docs").glob("*")):
                if (d / DOC).is_file() and (only is None or d.name in only):
                    meta = read_json(d / DOC)
                    said = self.answered_docs.get(str(meta.get("sha256"))[:12]) or {}
                    found.append((root, d, {**meta, "kind": said.get("kind") or meta.get("kind")}, bool(said.get("not_reference_manual"))))
        drawn = {self.L.sources[s]["version"]: (board_id(label), s) for (label, _), s in reversed(schematics.items())}
        self.chip_svd = self.configured_svd([(d, meta) for _, d, meta, _ in found if meta.get("kind") == "svd"])
        others = [self.device(d) for _, d, meta, _ in found if meta.get("kind") == "svd" and d != self.chip_svd]
        out = []
        for root, d, meta, refused in found:
            role = DOC_ROLES.get(meta.get("kind"), "note")
            if meta.get("kind") == "schematic" and meta.get("sha256") in drawn:
                b, sid = drawn[meta["sha256"]]
                out.append(Doc(d.name, d, root, meta, sid, f"board:{b}"))
                continue
            sid = self.document(f"src:doc:{st.esc(d.name)}", role, meta["sha256"], meta.get("file") or d.name, str(meta.get("rev") or "") or None)
            about = ("other-chip" if meta.get("kind") == "svd" and d != self.chip_svd
                     else "chip" if not refused and self.is_chip_doc(meta, others) else "product" if role == "prd"
                     else "notes" if meta.get("kind") in NOTE_DOCS else "type")
            out.append(Doc(d.name, d, root, meta, sid, about))
        return out

    def chip_names(self) -> list[str]:
        """The configured part, and the device its SVD describes."""
        return [x for x in ((self.config.get("mcu") or {}).get("part"), self.device(self.chip_svd) if self.chip_svd else None) if x]

    def device(self, folder: Path) -> str | None:
        return self.json(folder / PERIPHERALS).get("device") if (folder / PERIPHERALS).is_file() else None

    def configured_svd(self, svds: list[tuple[Path, dict]]) -> Path | None:
        """The SVD `mcu.svd` names, else the one whose device is the configured part, else the only one there is."""
        mcu = self.config.get("mcu") or {}
        name = Path(str(mcu.get("svd") or "")).name.lower()
        for hits in ([d for d, m in svds if name and Path(str(m.get("file") or "")).name.lower() == name],
                     [d for d, m in svds if same_chip(self.device(d) or m.get("part"), mcu.get("part"))], [d for d, _ in svds]):
            if len(hits) == 1:
                return hits[0]
        if svds:
            self.L.unhome("silicon", CONFIG, "mcu.svd (several SVDs and none is the configured part's: none imported)", len(svds))
        return None

    def is_chip_doc(self, meta: Mapping[str, Any], others: Iterable[str | None] = ()) -> bool:
        mine = any(same_chip(meta.get("part"), x) for x in self.chip_names())
        if meta.get("kind") == "reference-manual":
            return mine or not any(same_chip(meta.get("part"), x) for x in others)
        return meta.get("kind") == "svd" or (meta.get("kind") == "datasheet" and mine)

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
            for mpn, a in self.answers.items():
                if a.get("answer") == "document" and a.get("sha256") == d.meta["sha256"]:
                    self.answered_type[mpn_key(mpn)] = address
                if any(x["sha256"] == d.meta["sha256"] for x in a.get("rejected") or []):
                    self.refused_types.setdefault(mpn_key(mpn), set()).add(address)

    def type_of(self, mpn: str | None) -> tuple[list[str], str | None]:
        key = mpn_key(mpn)
        if not key:
            return [], None
        if key in self.answered_type:
            return [self.answered_type[key]], LINK_EXACT
        refused = self.refused_types.get(key, set())
        exact = sorted(set(self.parts_by_mpn.get(key) or []) - refused)
        if exact:
            return exact, LINK_EXACT
        prefixed = sorted((len(base), t) for t, base in self.type_base.items() if key.startswith(base) and t not in refused)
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

    def import_board(self, label: str, rev: str, netlist: Mapping[str, Any], bom_rows: list[dict], bare: Mapping[str, Any]) -> None:
        b, schematic = board_id(label), self.schematics[(label, rev)]
        file = self.rel(self.board_file(label, NETLIST, rev))
        tr = self.translation("atlas", self.atlas, file, "netlist", [schematic])
        deps = [schematic, tr]
        self.L.fact(f"board:{b}", {"name": label, "revision": rev}, [{"src": schematic, "page": 1}], "deterministic",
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
        names = self.pin_names(label, rev, schematic)
        bom = self.bom_rows(label, rev, schematic, bom_rows)
        for ref, comp in sorted(components.items()):
            self.import_part(b, label, rev, ref, comp, schematic, tr, ref == mcu, names, bom, bare)
        for ref, (source, _) in bom.items():
            if ref not in components:
                self.leave("board", source, f"rows.{ref}", "row (a part the netlist does not draw)")
        for (ref, number), (source, _) in names.items():
            if number not in ((components.get(ref) or {}).get("pins") or {}):
                self.leave("board", source, f"pins.{ref}.{number}", "pins (a pin the netlist does not draw)")
        self.net_roles(b)
        self.import_board_notes(b, label, rev, schematic)
        self.import_sheet_notes(b, label, rev, schematic)
        self.product.groups(self.L, b, label, rev)
        hwbom.bring(self, b, label, rev, bare.get("components") or {})
        for kind, records in (("part", len(components)), ("pad", sum(len(c.get("pins") or {}) for c in components.values())),
                              ("net", len(netlist.get("nets") or {}))):
            self.L.cover(kind, f"board:{b}", deps, records)

    def net_roles(self, b: str) -> None:
        """What a net is by the datasheets of the parts on it: a rail where a supply pin takes from it or feeds it, the ground where the
        ground pins of two parts are. A rail's voltage is the one its printed name gives. A net two records disagree on has no role, and
        neither has one only proposed records speak of."""
        said: dict[str, dict[str, list[tuple[dict, dict]]]] = {}
        parts = [f for f in self.L.rows().values() if f["kind"] == "part" and f["v"]["fitted"] and f["prov"] != "proposed"]
        pads: dict[str, list[dict]] = {}
        for f in self.L.rows().values():
            if f["kind"] == "pad" and f["v"].get("net") and f["prov"] != "proposed":
                pads.setdefault(f["v"]["part"], []).append(f)
        for part in parts:
            for pad, records in self.product.pin_records(part, pads.get(part["a"], [])):
                roles = {role_of_record(s["rec"]) for s in records if s["prov"] != "proposed"}
                if len(roles) == 1 and None not in roles:
                    said.setdefault(pad["v"]["net"], {}).setdefault(roles.pop(), []).append((pad, records[0]))
        for address, roles in sorted(said.items()):
            [role, *more] = roles
            grounded = {pad["v"]["part"] for pad, _ in roles.get("ground", [])}
            if more or role == "ground" and len(grounded) < 2:
                continue
            net = self.L.get(address)
            by = roles[role][:1] if role == "rail" else [next(x for x in roles[role] if x[0]["v"]["part"] == p) for p in sorted(grounded)[:2]]
            net["v"]["role"] = role
            if role == "rail" and (q := printed_voltage(net["v"]["name"])):
                net["v"]["voltage"] = q
            net["cites"] += [c for _, s in by for c in s["cites"] if c not in net["cites"]]
            net["deps"] = sorted({*net["deps"], *(d for _, s in by for d in s["deps"])})
            net["prov"] = st.weakest([net["prov"], *(x for pad, s in by for x in (pad["prov"], s["prov"]))])
            if net["prov"].startswith("engineer-"):
                net["prov"] = "deterministic"

    def import_board_notes(self, b: str, label: str, rev: str, schematic: str) -> None:
        path = self.board_file(label, NOTES, rev)
        if not path.is_file():
            return
        tr = self.translation("atlas", self.atlas, self.rel(path), "records", [schematic])
        for rec in read_records(path):
            if rec.get("text") and rec.get("kind", "note") == "note":
                self.L.read("note", tr)
            prov = PROV.get(rec.get("prov"))
            if prov is None or not rec.get("text") or rec.get("kind", "note") != "note":
                self.leave("board", tr, str(rec.get("id")), "note (no text, another kind, or an unknown provenance)", where=f"boards/*/{NOTES}")
                continue
            about = [f"part:{b}:{st.esc(str(r))}" for r in rec.get("refs") or []]
            self.L.fact(f"note:{b}:{st.esc(str(rec.get('id')))}", {"text": rec["text"], "about": [a for a in about if self.L.get(a)]},
                        cites_of(schematic, rec), prov, deps=[schematic, tr], imported={"src": tr, "key": str(rec.get("id"))},
                        basis=basis_of(rec, prov))

    def import_sheet_notes(self, b: str, label: str, rev: str, schematic: str) -> None:
        """The notes a script read off every sheet, as printed. A sheet it could not read whole is a note that says so, and withholds that
        the board's notes are all held, as does a revision whose sheets nobody read."""
        path = self.board_file(label, sheetnotes.FILE, rev)
        if not path.is_file():
            return
        tr, held, left = self.translation("atlas", self.atlas, self.rel(path), "records", [schematic]), 0, 0
        deps = [schematic, tr]
        for page, sheet in sorted((self.json(path).get("pages") or {}).items(), key=lambda x: int(x[0])):
            for n in sheet["notes"]:
                about = [f"part:{b}:{st.esc(r)}" for r in n["parts"]] + [f"net:{b}:{st.esc(x)}" for x in n["nets"]]
                self.L.fact(f"note:{b}:sheet.{n['id']}", {"text": n["text"], "about": [a for a in about if self.L.get(a)]},
                            [{"src": schematic, "page": int(page)}], "deterministic", deps=deps, imported={"src": tr, "key": n["id"]})
                held += 1
            if why := sheetnotes.unread(sheet):
                self.L.fact(f"note:{b}:sheet.p{page}.unread", {"text": why}, [{"src": schematic, "page": int(page)}], "deterministic", deps=deps,
                            imported={"src": tr, "key": f"p{page}.unread"})
        for r in boardfiles.revisions(self.atlas, label) or [rev]:
            mine = self.board_file(label, sheetnotes.FILE, r)
            left += 1 if not mine.is_file() else sum(1 for x in (self.json(mine).get("pages") or {}).values() if sheetnotes.unread(x))
        self.L.cover("note", f"board:{b}", deps, held, {"sheets, or a revision's, whose words were not all read": left})

    def import_part(self, b: str, label: str, rev: str, ref: str, comp: Mapping[str, Any], schematic: str, tr: str, is_mcu: bool,
                    names: Mapping[tuple[str, str], tuple[str, dict]], bom: Mapping[str, tuple[str, dict]], bare: Mapping[str, Any]) -> None:
        part = f"part:{b}:{st.esc(ref)}"
        cites = [{"src": schematic, "page": p} for p in comp.get("pages") or [] if isinstance(p, int)] or [{"src": schematic, "key": ref}]
        deps = [schematic, tr]
        text = comp.get("value")
        line = bom.get(ref)
        if line:
            self.hold(line[0], f"rows.{ref}", part)
        if line and not text and line[1].get("comment"):
            text = line[1]["comment"]
            deps.append(line[0])
        elif line and line[1].get("comment") and line[1]["comment"] != text:
            self.L.unhome("board", f"boards/*/{BOM}", "comment (the netlist's value is the part's text)", line[1]["comment"])
        mpn, fitted = comp.get("mpn"), not comp.get("dni")
        rows = [r for r in self.part_rows.get((b, ref)) or [] if self.applies(r, label, rev)]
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
            deps += [self.L.get(v["type"])["imported"]["src"]]
            if mpn_key(mpn) in self.answered_type:      # the engineer said which document is this part's
                deps.append(self.declaration(hwproduct.ANSWERS, "answer"))
        if text and v["value"] is None and UNIT_BY_CLASS.get((DESIGNATOR.match(ref) or [""])[0].upper()):
            self.L.unhome("board", f"boards/*/{NETLIST}", "components.*.value (not a plain quantity, kept as text)", text)
        if len(types) > 1:
            self.L.unhome("board", MATCHES, "matches (one MPN covered by several documents)", mpn)
        if line:
            self.bom_line(b, ref, line[1], schematic, line[0])
        prov = "proposed" if v["type_by"] == LINK_PREFIX else "engineer-declared" if rows else "deterministic"
        self.L.fact(part, v, cites, prov, deps=deps, imported={"src": tr, "key": f"components.{ref}"},
                    basis=self.declaration_basis(rows) if prov == "engineer-declared" else None)
        if is_mcu and self.mcu_part is None:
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
            address = f"pad:{b}:{st.esc(ref)}:{st.esc(str(number))}"
            if overlay and overlay[1].get("name") != name:
                self.leave("board", overlay[0], f"pins.{ref}.{number}", "pins (a name other than the netlist's, the netlist's kept)",
                           f"{ref}-{number}={overlay[1].get('name')}", f"boards/*/{PIN_NAMES}")
            elif overlay:
                self.hold(overlay[0], f"pins.{ref}.{number}", address)
            v = {"part": part, "number": str(number), "name": name, "net": net_address}
            if pin.get("no_connect") is True:
                v["no_connect"] = True
            if is_mcu and name:
                v["chip_pin"] = self.chip_pin(name, schematic, cites, prov, tr, ref, number)
            pad_cites = cites
            if padlook.is_disputed(pin, bare):        # the netlist and the drawing disagree on the pad's net
                self.name_prov.setdefault(address, prov)
                prov, pad_cites = self.second_look(label, rev, ref, str(number), bare, prov, cites, deps, schematic)
            basis = basis_of(overlay[1] if overlay else {}, prov)
            if basis and overlay and overlay[0] not in deps:
                deps.append(overlay[0])
            self.L.fact(address, v, pad_cites, prov, deps=deps, imported=mark, basis=basis)
            if pin.get("outline_net"):
                self.L.unhome("board", f"boards/*/{NETLIST}", "components.*.pins.*.outline_net (the drawing's net kept, as proposed)",
                              f"{ref}-{number}={pin['outline_net']}")
            if pin.get("crosscheck") not in (None, "agree"):
                self.L.unhome("board", f"boards/*/{NETLIST}", f"components.*.pins.*.crosscheck={pin['crosscheck']}", f"{ref}-{number}")

    def bom_line(self, b: str, ref: str, row: Mapping[str, Any], schematic: str, tr: str) -> None:
        """What is ordered for a designator: its number, and the value its description states, which the sheet's printed value may not be."""
        said = str(row.get("description") or row.get("comment") or "") or None
        self.L.read("bom", tr)
        self.L.fact(f"bom:{b}:{st.esc(ref)}", {"ref": ref, "value": described_value(ref, row.get("description")), "text": said, "mpn": row.get("mpn"),
                                              "fitted": not row.get("dni") and row.get("in_bom") is not False},
                    [{"src": schematic, "key": f"BOM {ref}"}], "deterministic", deps=[schematic, tr], imported={"src": tr, "key": f"rows.{ref}"})

    def applies(self, row: Mapping[str, Any], label: str, rev: str) -> bool:
        """A declared field names no revision: it is said of the latest. One a rework sets is the rework's in its configurations."""
        ref, name = str(row["part"]).partition(":")[2], Path(str(self.req.get("declarations"))).name
        if rev != self.revs[label][-1]:
            self.once("declarations", name, "declaration (names no revision: applied to the latest, not to the ones before)", row["id"])
            return False
        if (ref, row["field"]) in self.fields_set:
            self.once("declarations", name, "declaration (a rework or a variant sets the same field: its value stands there)", row["id"])
            return False
        return True

    def second_look(self, label: str, rev: str, ref: str, number: str, bare: Mapping[str, Any], prov: str, cites: list[dict], deps: list[str],
                    schematic: str) -> tuple[str, list[dict]]:
        """A disputed pad is proposed, or as strong as the second look that read its net off the sheet."""
        known = number in ((bare["components"].get(ref) or {}).get("pins") or {})
        found, why = padlook.verdict(self.atlas, bare, label, rev, ref, number) if known else (None, "a pad of a rework")
        if found is None:
            self.L.unhome("board", f"boards/*/{NETLIST}", f"components.*.pins.*.disputed ({why}: proposed)", f"{ref}-{number}")
            return st.weakest([prov, "proposed"]), cites
        deps.append(self.translation("atlas", self.atlas, found["path"], "records", [schematic]))
        read = [{"src": schematic, "page": p, "label": "second look"} for p in found["pages"]]
        return st.weakest([prov, "llm-verified"]), [c for c in cites if c.get("page") not in found["pages"]] + read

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
            pins = [f for f in self.main.facts.values() if f["kind"] == "pin" and f["v"]["chip"] == self.chip]
            self._pins = {}
            for f in sorted(pins, key=lambda f: f["a"]):
                self._pins.setdefault(str(f["v"]["name"]).upper(), f["a"])
            for f in sorted(pins, key=lambda f: f["a"]):
                self._pins.setdefault(gpio_token(str(f["v"]["name"])).upper(), f["a"])
        return self._pins

    def bom_rows(self, label: str, rev: str, schematic: str, drawn: list[dict]) -> dict[str, tuple[str, dict]]:
        path = self.board_file(label, BOM, rev)
        if not path.is_file():
            return {}
        tr = self.translation("atlas", self.atlas, self.rel(path), "bom", [schematic])
        rows = {}
        for row in drawn:
            rows[str(row.get("ref"))] = (tr, row)
            for k, x in row.items():
                if k not in ("ref", "mpn", "value", "dni", "pins", "comment", "description", "in_bom") and x not in (None, "", False, True):
                    self.L.unhome("board", f"boards/*/{BOM}", k, x)
        return rows

    def pin_names(self, label: str, rev: str, schematic: str) -> dict[tuple[str, str], tuple[str, dict]]:
        path = self.board_file(label, PIN_NAMES, rev)
        if not path.is_file():
            return {}
        tr = self.translation("atlas", self.atlas, self.rel(path), "pin-names", [schematic])
        rows = {(ref, str(number)): (tr, row) for ref, pins in (read_json(path).get("pins") or {}).items() for number, row in pins.items()}
        for _, row in rows.values():
            if row.get("note"):
                self.L.unhome("board", f"boards/*/{PIN_NAMES}", "pins.*.*.note", row["note"])
        return rows

    def import_feeds(self) -> None:
        path = self.atlas / "boards" / SYSTEM
        if path.is_file():
            self.product.feeds(self.json(path), f"boards/{SYSTEM}")

    def import_interfaces(self, sheet: Ledger, rows: Mapping[str, dict]) -> None:
        """The mated contacts of one configuration: each interface an entry of system.json gives a rule or a pin map for."""
        path = self.atlas / "boards" / SYSTEM
        file = f"boards/{SYSTEM}"
        for i in (self.json(path).get("interfaces") or []) if path.is_file() else []:
            tr = self.translation("atlas", self.atlas, file, "interfaces", self.schematics.values())
            (la, ra), (lb, rb) = (str(i["a"]).split(":", 1), str(i["b"]).split(":", 1))
            pairs, why = [], f"rule {i.get('rule')}"
            if la in self.revs and lb in self.revs:
                pa, pb = self.contacts(rows, la, ra), self.contacts(rows, lb, rb)
                na, nb = ([int(p) for p in x if p.isdigit()] for x in (pa, pb))
                if i.get("pin_map"):
                    pairs, why = [(a, b) for a, b in sorted(i["pin_map"].items()) if a in pa and b in pb], "its pin map names no contact"
                elif i.get("rule") in interfaces.RULE_ORDER and (not na or len(na) != len(nb)):
                    why = "pin counts differ"
                elif i.get("rule") in interfaces.RULE_ORDER:
                    to = interfaces.rule_map(i["rule"], max(na)) or {}
                    pairs = [(str(n), str(to[n])) for n in sorted(na) if to.get(n) in nb]
            if not pairs:
                if (file, i.get("id")) not in self.said:
                    self.said.add((file, i.get("id")))
                    self.leave("board", file, f"interfaces.{i.get('id')}", f"interfaces ({why})", i.get("id"))
                continue
            if (file, "read", i.get("id")) not in self.said:
                self.said.add((file, "read", i.get("id")))
                self.L.read("mate", tr)
            prov = PROV.get(i.get("prov"), "proposed")
            for a, b in pairs:
                end = f"{board_id(la)}:{st.esc(ra)}:{st.esc(a)}"
                sheet.fact(f"mate:{end}", {"pad": f"pad:{end}", "to": f"pad:{board_id(lb)}:{st.esc(rb)}:{st.esc(b)}"},
                           [{"src": tr, "key": i["id"]}], prov, deps=[*(self.schematic_at(rows, x) for x in (la, lb)), tr],
                           imported={"src": tr, "key": f"interfaces.{i['id']}"}, basis=basis_of(i, prov))

    def contacts(self, rows: Mapping[str, dict], label: str, ref: str) -> set[str]:
        prefix = f"pad:{board_id(label)}:{st.esc(ref)}:"
        return {str(f["v"]["number"]) for a, f in rows.items() if a.startswith(prefix)}

    def schematic_at(self, rows: Mapping[str, dict], label: str) -> str:
        return self.schematics[(label, rows[f"board:{board_id(label)}"]["v"]["revision"])]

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
                field = f"{loser.get('kind')} (a twin of the same id with a weaker or equal provenance)"
                self.L.unhome("knowledge" if d.about != "chip" else "silicon", f"docs/*/records/{loser_file}", field, rid)
                if held_file != f.name:         # two records of one id in one file: the account counts the second itself
                    self.left[(f"{d.root}:docs/{d.doc_id}/records/{loser_file}", rid)] = field
        return [kept[r] for r in order]

    def import_doc(self, d: Doc) -> None:
        records = self.twins(d)
        trs = {name: self.doc_translation(d, f"records/{name}", "records") for name in sorted({n for n, _ in records})}
        if d.about == "other-chip":
            self.leave_document(d, records, trs)
            return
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
                    self.leave("knowledge", trs[fname], str(f.get("id")), "field (its register is not a held register record)",
                               where=f"docs/*/records/{fname}")
        if d.about == "chip" and any(r.get("kind") == "pin" for _, r in records):
            pins = [n for n, r in records if r.get("kind") == "pin"]
            self.L.cover("pin", self.chip, [d.source] + [trs[n] for n in pins], len(pins))
        self.import_sections(d, records)

    def leave_document(self, d: Doc, records: list[tuple[str, dict]], trs: Mapping[str, str]) -> None:
        """An SVD of a chip that is not the configured one: the store holds one chip."""
        why = "(an SVD of another chip than the configured one)"
        for name, rec in records:
            self.leave("silicon", trs[name], str(rec.get("id")), f"{rec.get('kind')} {why}", where=f"docs/*/records/{name}")
        path = d.folder / PERIPHERALS
        doc = self.json(path) if path.is_file() else {}
        lines = sorted({x for i in doc.get("interrupts") or [] for x in i.get("names") or []})
        for key in [*(f"peripherals.{x}" for x in doc.get("peripherals") or {}), *(f"interrupts.{x}" for x in lines)]:
            self.leave("silicon", f"{d.root}:docs/{d.doc_id}/{PERIPHERALS}", key, f"{key.partition('.')[0]} {why}", where=PERIPHERALS)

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
            for said, _ in found:
                if all(said != x for x, _ in fresh):
                    self.leave("knowledge", f"{d.root}:docs/{d.doc_id}/{SECTIONS}/{path.name}", f"{SECTIONS}/{path.name}#{st.text_hash(said)}",
                               "statement (a record of the same page holds its words)", said, f"docs/*/{SECTIONS}")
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
            self.leave(reader, tr, str(rec.get("id")), f"prov={rec.get('prov')}", where=where)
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
            self.pin_says(d, rec, f"pin:{base}:{st.esc(str(rec.get('name')))}", tr, prov)
            self.import_pinfn(d, rec, prov, deps, mark, basis)
        elif kind == "pin" and of:
            numbers = rec.get("pin") if isinstance(rec.get("pin"), list) else [rec.get("pin")]
            put(f"tpin:{base}:{sub}", {"of": of, "name": rec.get("name"), "numbers": [str(n) for n in numbers if n is not None],
                                       "function": rec.get("desc") or rec.get("name"), "direction": rec.get("dir"), "active": rec.get("active") or stated_level(rec.get("desc"))},
                keys=("name", "pin", "desc", "dir", "active"))
            self.pin_says(d, rec, f"tpin:{base}:{sub}", tr, prov)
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
                self.leave(reader, tr, str(rec.get("id")), "passthrough (an end that names no pin)", where=where)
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
            self.leave(reader, tr, str(rec.get("id")), "figure (no text: the figure was not read)", where=where)
            return
        elif kind == "figure":
            put(f"says:{base}:{sub}", {"text": rec.get("what") or rec.get("caption"), "about": about}, label=rec.get("fig"),
                keys=("what", "fig"))
        elif kind == "note":
            b = self.note_board(d, rec)
            put(f"note:{b}:{sub}" if b in self.board_labels else f"says:{base}:{sub}", {"text": rec.get("text"), "about": about},
                keys=NOTE_KEYS)
        elif kind == "requirement" and d.about == "product":
            put(f"req:{st.esc(str(rec.get('rid') or rid))}", {"text": rec.get("text"), "quantity": stated_quantity(rec.get("text"))}, keys=("text", "rid"))
        elif kind == "requirement":
            put(f"std:{base}:{sub}", {"standard": d.meta.get("title") or d.meta.get("part") or d.doc_id, "text": rec.get("text")},
                keys=("text",))
        else:
            self.leave(reader, tr, str(rec.get("id")), f"{kind} (no kind of the contract holds it)", where=where)
            return
        for k, x in rec.items():
            if k not in used and x not in (None, "", [], {}):
                self.L.unhome(reader, where, f"{kind}.{k}", x)

    def pin_says(self, d: Doc, rec: Mapping[str, Any], fact: str, tr: str, prov: str) -> None:
        """A pin record, kept for the circuit claims its `flow` and `dir` state of the pads it names."""
        numbers = rec.get("pin") if isinstance(rec.get("pin"), list) else [rec.get("pin")]
        self.pin_said.setdefault(str(self.of(d)), []).append({"rec": rec, "numbers": {str(n) for n in numbers if n is not None}, "facts": [fact],
                                                              "cites": cites_of(d.source, rec), "deps": [d.source, tr], "prov": prov})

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
            self.leave(reader, tr, str(rec.get("id")), "register (an address that is not one number)", f"{rec.get('id')} {rec.get('addr')}", where)
            return
        out: dict[str, dict] = {}
        provs = [PROV.get(rec.get("prov"), "proposed")]
        more_deps = set(deps)
        for fname, f in fields:
            source = self.doc_translation(d, f"records/{fname}", "records")
            bits = [b for b in f.get("bits") or [] if isinstance(b, int)]
            if len(bits) != 2:
                self.leave(reader, source, str(f.get("id")), "field (bits are not two numbers)", where=f"docs/*/records/{fname}")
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
            more_deps.add(source)
            self.hold(source, str(f.get("id")), f"treg:{base}:{sub}")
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
                self.leave("silicon", trs[name], rid, "register (no peripheral or address)", where=f"docs/*/records/{name}")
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
                    self.leave("silicon", trs[name], str(rec.get("id")), f"{rec.get('kind')} (no kind of the contract holds it)",
                               where=f"docs/*/records/{name}")
                continue
            reg = regs.get(str(rec.get("reg")))
            bits = [b for b in rec.get("bits") or [] if isinstance(b, int)]
            if reg is None or len(bits) != 2:
                self.leave("silicon", trs[name], str(rec.get("id")), "field (no register or bits)", where=f"docs/*/records/{name}")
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
        if not dropped and all(held.values()) and not self.enable_registers:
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
        folders = {"atlas": str(self.atlas), **{s["name"]: str(s["atlas"]) for s in self.req.get("shared") or []}}
        for f in self.L.facts.values():
            for s in f.get("deps") or []:
                if self.L.sources[s].get("root") in folders and self.L.sources[s]["kind"] in ("translation", "declaration"):
                    files.setdefault(f["plane"], set()).add(s)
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


def hardware_configs(request: Mapping[str, Any], hw: Hardware | None) -> list[dict]:
    """The manifest's hardware rows: the target's own configuration first."""
    return hw.configs if hw else []


def import_hardware(ledger: Ledger, request: Mapping[str, Any]) -> Hardware:
    return Importer(ledger, request).run()
