"""The census of an existing atlas: every record of its files, with the fact that holds it or the reason none does.

The importer says, record by record, what it held (`hold`, or a fact's `imported` mark) and what it left (`leave`). This module lists
the records again, straight from the files, and sets one against the other: a record neither held nor left is listed as read by
nothing. Files a build derives from others (geometry, the graph, the per-commit atlases, the page texts) hold no records.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator

from .. import answers as an
from .. import boardfiles, hw, hwissues, measured, sheetnotes, waivers
from . import hwproduct

if TYPE_CHECKING:
    from .hwimport import Importer

UNREAD = "nothing reads this record"
OTHER_BOARD = "a board the target does not have"
AGAIN = "a second record of the same id"
DERIVED = ("geometry.json", "placement.json", "map_layout.json", "netlist.json", "bom.json", "pin_names.json")
UNREAD_FILE = "file (nothing reads it)"
# rows no kind of the contract holds, or another package reads: file -> (the list in it, the key of a row, why)
LISTED = {
    waivers.FILE: ("waivers", "a waiver is read by the rules, not by the import"),
    f"boards/{hw.UNITS}": ("units", "no kind of the contract holds a bench unit; its configuration is one of the store's"),
    f"boards/{hw.CONFIGS}": ("configs", "a name for a configuration: the configuration is one of the store's, its name has no home"),
}


def records(imp: "Importer") -> Iterator[tuple[str, str]]:
    """(file, key) of every record, read from the files and not from what the importer made of them. A file is `<root>:<path>`."""
    from .hwimport import CONFIG, DOC, NETLIST, NOTES, PERIPHERALS, SECTIONS, SYSTEM, read_records, statements
    from .store import text_hash
    ad = imp.atlas
    for root, folder, only in imp.doc_folders():
        for d in sorted((folder / "docs").glob("*")):
            if not (d / DOC).is_file() or (only is not None and d.name not in only):
                continue
            at = f"{root}:docs/{d.name}"
            for f in sorted((d / "records").glob("*.jsonl")):
                for rec in read_records(f):
                    yield f"{at}/records/{f.name}", str(rec.get("id"))
            if (d / PERIPHERALS).is_file():
                doc = imp.json(d / PERIPHERALS)
                for name in doc.get("peripherals") or {}:
                    yield f"{at}/{PERIPHERALS}", f"peripherals.{name}"
                for name in sorted({n for i in doc.get("interrupts") or [] for n in i.get("names") or []}):
                    yield f"{at}/{PERIPHERALS}", f"interrupts.{name}"
            for f in sorted((d / SECTIONS).glob("*.md")):
                for said in sorted({text_hash(s) for s, _ in statements(f.read_text(encoding="utf-8", errors="replace"))}):
                    yield f"{at}/{SECTIONS}/{f.name}", f"{SECTIONS}/{f.name}#{said}"
    for label in boardfiles.labels(ad):
        for rev in boardfiles.revisions(ad, label):
            folder = boardfiles.rev_dir(ad, label, rev)
            at = f"atlas:{folder.relative_to(ad).as_posix()}"
            if not (folder / NETLIST).is_file():
                yield f"{at}/{NETLIST}", NETLIST
                continue
            netlist, bom = hw.base_board(ad, label, rev)
            for ref, c in netlist["components"].items():
                yield f"{at}/{NETLIST}", f"components.{ref}"
                for number in c.get("pins") or {}:
                    yield f"{at}/{NETLIST}", f"components.{ref}.pins.{number}"
            for name in netlist.get("nets") or {}:
                yield f"{at}/{NETLIST}", f"nets.{name}"
            for row in bom:
                yield f"{at}/bom.json", f"rows.{row.get('ref')}"
            for ref, pins in (_doc(imp, folder / "pin_names.json").get("pins") or {}).items():
                for number in pins:
                    yield f"{at}/pin_names.json", f"pins.{ref}.{number}"
            for rec in read_records(folder / NOTES) if (folder / NOTES).is_file() else []:
                yield f"{at}/{NOTES}", str(rec.get("id"))
            for page, sheet in (_doc(imp, folder / sheetnotes.FILE).get("pages") or {}).items():
                for key in [n["id"] for n in sheet["notes"]] + ([f"p{page}.unread"] if sheetnotes.unread(sheet) else []):
                    yield f"{at}/{sheetnotes.FILE}", key
            for g in _doc(imp, folder / hwproduct.GROUPS).get("groups") or []:
                yield f"{at}/{hwproduct.GROUPS}", g["id"]
            for ref in _doc(imp, folder / "roles.json").get("roles") or {}:
                yield f"{at}/roles.json", ref
        for r in (boardfiles.revs_doc(ad, label) or {}).get("revs") or []:
            yield f"atlas:boards/{label}/{boardfiles.REVS}", r["rev"]
        for r in hw.reworks(ad, label):
            yield f"atlas:boards/{label}/{boardfiles.REWORKS}", r["id"]
    for v in hw.variants_doc(ad).get("variants") or []:
        yield f"atlas:boards/{hw.VARIANTS}", v["id"]
    for i in _doc(imp, hwissues.path(ad)).get("issues") or []:
        yield f"atlas:boards/{hwissues.FILE}", i["id"]
    system = _doc(imp, ad / "boards" / SYSTEM)
    for i in system.get("interfaces") or []:
        yield f"atlas:boards/{SYSTEM}", f"interfaces.{i.get('id')}"
    for f in system.get("power_feeds") or []:
        yield f"atlas:boards/{SYSTEM}", hwproduct.feed_key(f)
    for name in ("name_check", "proposed"):
        for n, _ in enumerate(system.get(name) or []):
            yield f"atlas:boards/{SYSTEM}", f"{name}.{n}"
    for file, (rows, _) in LISTED.items():
        for n, row in enumerate(_doc(imp, ad / file).get(rows) or []):
            yield f"atlas:{file}", str(row.get("id") or n)
    for name, x in _doc(imp, ad / hwproduct.BINDINGS).items():
        for key in x if isinstance(x, (dict, list)) else [""]:
            yield f"atlas:{hwproduct.BINDINGS}", f"{name}.{key}"
    for file in ("boards/straps.jsonl", measured.FILE):
        for n, _ in enumerate(read_records(ad / file) if (ad / file).is_file() else []):
            yield f"atlas:{file}", str(n)
    for mpn in an.load(ad):
        yield f"atlas:{hwproduct.ANSWERS}", f"parts.{mpn}"
    for sha in an.load_documents(ad):
        yield f"atlas:{hwproduct.ANSWERS}", f"documents.{sha}"
    for f in _doc(imp, ad / hwproduct.FEATURES).get("features") or []:
        yield f"atlas:{hwproduct.FEATURES}", f["id"]
    story, at = _doc(imp, ad / hwproduct.STORY), f"atlas:{hwproduct.STORY}"
    if story.get("purpose"):
        yield at, "purpose"
    for side in ("inputs", "outputs"):
        yield from ((at, f"{side}.{x['id']}") for x in story.get(side) or [])
    yield from ((at, x["id"]) for k in ("modes", "chains") for x in story.get(k) or [])
    yield from ((at, f"{k}.{x}") for k in ("answers", "tiers") for x in story.get(k) or {})


def _doc(imp: "Importer", path: Path) -> dict:
    return imp.json(path) if path.is_file() else {}


def leave_listed(imp: "Importer") -> None:
    """The records no importer step looks at, each with why."""
    from .hwimport import NETLIST, SYSTEM
    ad = imp.atlas

    def left(file: str, key: str, field: str) -> None:
        imp.leave("board", file, key, field, key)

    for file, (rows, why) in LISTED.items():
        for n, row in enumerate(_doc(imp, ad / file).get(rows) or []):
            left(file, str(row.get("id") or n), f"{rows} ({why})")
    for name, x in _doc(imp, ad / hwproduct.BINDINGS).items():
        for key in x if isinstance(x, (dict, list)) else [""]:
            why = ("read for the circuit claims, no fact of its own" if name == "packages"
                   else "read by the 0.x join, no kind of the contract holds it")
            left(hwproduct.BINDINGS, f"{name}.{key}", f"{name} ({why})")
    for file, why in (("boards/straps.jsonl", "a strap of a part with no document: the contract ties a strap to a type"),
                      (measured.FILE, "no kind of the contract holds a bench measurement")):
        for n in range(sum(1 for x in (ad / file).read_text(encoding="utf-8").splitlines() if x.strip()) if (ad / file).is_file() else 0):
            left(file, str(n), f"row ({why})")
    system = _doc(imp, ad / "boards" / SYSTEM)
    for name, why in (("name_check", "a count the 0.x interface pass derives"), ("proposed", "a pairing no engineer declared")):
        for n, _ in enumerate(system.get(name) or []):
            left(f"boards/{SYSTEM}", f"{name}.{n}", f"{name} ({why})")
    for label in imp.revs:
        for rev in boardfiles.revisions(ad, label):
            folder = boardfiles.rev_dir(ad, label, rev)
            at = folder.relative_to(ad).as_posix()
            if not (folder / NETLIST).is_file():
                left(f"{at}/{NETLIST}", NETLIST, "revision (declared, with no netlist translated)")
            for ref in _doc(imp, folder / "roles.json").get("roles") or {}:
                left(f"{at}/roles.json", ref, "roles (a rule's guess, partly from names: only a role an engineer confirmed in a group makes a claim)")


def account(imp: "Importer") -> list[dict]:
    """A row a record: `{file, key, held}` with the addresses of its facts, or `{file, key, why}`."""
    held: dict[tuple[str, str], set[str]] = {k: set(v) for k, v in imp.held.items()}
    for f in imp.L.facts.values():
        said = [c for c in f.get("cites") or [] if c.get("key") and imp.L.sources[c["src"]]["kind"] == "declaration"]
        for mark in [*said, *([f["imported"]] if f.get("imported") else [])]:
            held.setdefault((imp.file_of(mark["src"]), mark["key"]), set()).add(f["a"])
    out, seen = [], set()
    for file, key in records(imp):
        row = {"file": file, "key": key}
        if (file, key) in seen:
            row["why"] = AGAIN
            imp.L.unhome("board", file, f"record ({AGAIN})", key)
        elif held.get((file, key)):
            row["held"] = sorted(held[(file, key)])
        else:
            parts = file.split(":", 1)[1].split("/")
            other = parts[0] == "boards" and len(parts) > 2 and parts[1] not in imp.revs
            row["why"] = imp.left.get((file, key)) or (OTHER_BOARD if other else UNREAD)
            if (file, key) not in imp.left:
                imp.L.unhome("board", file, f"record ({row['why']})", key)
        seen.add((file, key))
        out.append(row)
    known = {file.split(":", 1)[1] for file, _ in seen} | {imp.rel(p) for p in imp.read_files}
    for p in sorted([*imp.atlas.glob("*.json*"), *(imp.atlas / "boards").rglob("*.json*")]):
        name = p.relative_to(imp.atlas).as_posix()
        if name not in known and p.name not in DERIVED:
            imp.L.unhome("board", name, UNREAD_FILE)
    return out
