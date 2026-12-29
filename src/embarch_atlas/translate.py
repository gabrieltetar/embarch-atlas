"""What a script translates: a board's drawing into its netlist, a document into its pages, and what of the previous translation still holds.

A netlist names the code that made it (`translator`), so one an older translator made is translated again from the same PDF. The
engineer's files beside it are never written. A document whose file changed keeps every record and section whose pages say the same,
at the pages they are on now; the rest waits for an LLM, which `todo` lists page by page.
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import boardfiles, common, freeze, hw, library, project
from . import records as R
from . import smartpdf as sp
from .check import PAGE_CITE, _CITE_DOC, find_sibling

SAME = "unchanged"
NEW, AGAIN, REDRAWN = "translated", "translated again", "translated from the new drawing"
NO_PDF, FAILED = "not translated again", "not translated"
BEHIND = (NO_PDF, FAILED)
DONE = (NEW, AGAIN, REDRAWN)
SHOWN = 5                               # pads a line names before it counts
CARRIED = "carried.json"                # beside a document: what came over from its previous translation, and the pages left to read
SUPERSEDED = "superseded"               # the translations of a file that was replaced under the same document id
IMAGE_TOKENS = 1500                     # a page viewed as an image
WHOLE_KINDS = ("datasheet", "appnote", "errata", "prd")        # an LLM reads every page once; the others by the section
KINDS = (*WHOLE_KINDS, "standard", "reference-manual")


# ---------------------------------------------------------------- boards

@dataclass
class Board:
    label: str
    rev: str | None
    state: str
    why: str = ""
    moved: list[str] = field(default_factory=list)      # pads on another net than before
    lapsed: list[str] = field(default_factory=list)     # confirmed reworks and second looks that no longer hold

    def line(self) -> str:
        more = f"; {len(self.moved)} pads on another net: {', '.join(self.moved[:SHOWN])}{' ...' if len(self.moved) > SHOWN else ''}" if self.moved else ""
        more += f"; to confirm again: {', '.join(self.lapsed)}" if self.lapsed else ""
        return f"board {self.label}{f' rev {self.rev}' if self.rev else ''}: {self.state}{f' ({self.why})' if self.why else ''}{more}"


def pdf_with(ad: Path, cfg: Mapping[str, Any], sha: str, *near: Path | None) -> Path | None:
    """The PDF with this content: one of `near`, the copy the atlas kept, or any document of the sources folder."""
    kept = sorted((Path(ad) / library.FILES / sha).glob("*")) if sha else []
    listed = [project.board_pdf(ad, dict(cfg), d["file"]) for d in manifest_of(ad).get("documents") or [] if d.get("sha256") == sha]
    return next((p for p in [*near, *kept, *listed] if p is not None and p.is_file() and common.sha256_file(p) == sha), None)


def nets_of(netlist: Mapping[str, Any]) -> dict[str, str | None]:
    return {f"{ref}-{n}": p.get("net") for ref, c in (netlist.get("components") or {}).items() for n, p in (c.get("pins") or {}).items()}


def standing(ad: Path, label: str, rev: str) -> set[str]:
    """What a person or a second look settled on this drawing and still holds."""
    from .factstore import padlook
    out = {r["id"] for r in hw.reworks(ad, label) if str(r.get("base")) == str(rev) and hw.rework_status(ad, r)[0] == "confirmed"}
    netlist, _ = hw.base_board(ad, label, rev)
    return out | {f"second look at {ref}-{n}" for ref, c in netlist["components"].items() for n, p in (c.get("pins") or {}).items()
                  if padlook.is_disputed(p, netlist) and padlook.verdict(ad, netlist, label, rev, ref, n)[0]}


def redraw(ad: Path, label: str, rev: str | None, pdf: Path, state: str, why: str, name: str | None = None) -> Board:
    """Translate one board and say what that changed. A PDF that cannot be read leaves the netlist that was there."""
    held = rev is not None and rev in boardfiles.revisions(ad, label) and boardfiles.file(ad, label, "netlist.json", rev).is_file()
    was, stood = (common.read_json(boardfiles.file(ad, label, "netlist.json", rev)), standing(ad, label, rev)) if held else ({}, set())
    try:
        now = sp.run(ad, pdf, label, rev=rev, name=name)
    except Exception as e:                          # whatever PyMuPDF raises on a file it cannot read
        return Board(label, rev, FAILED, f"{why}; {pdf.name}: {str(e).splitlines()[0] if str(e) else type(e).__name__}")
    before, after = nets_of(was), nets_of(now)
    moved = [f"{pad} {before[pad] or 'no net'} -> {net or 'no net'}" for pad, net in after.items() if pad in before and before[pad] != net]
    disputed = {f"second look at {ref}-{n}" for ref, c in now["components"].items() for n, p in c["pins"].items() if p.get("disputed") or p.get("outline_net")}
    lapsed = [x for x in sorted(stood - standing(ad, label, rev)) if not x.startswith("second look") or x in disputed] if held else []
    return Board(label, rev, state, why, moved, lapsed)


def boards(ad: Path, cfg: Mapping[str, Any], drawings: bool = True) -> list[Board]:
    """Every board made again where its translator is an older one; with `drawings`, also where its PDF is new or not translated yet."""
    ad = Path(ad)
    entries = {b["label"]: b for b in project.board_entries(dict(cfg))}
    out = []
    for label in sorted({*entries, *boardfiles.labels(ad)}):
        entry, revs = entries.get(label) or {}, boardfiles.revisions(ad, label)
        pdf = project.board_pdf(ad, dict(cfg), entry["pdf"]) if entry.get("pdf") else None
        declared = str(entry["rev"]) if entry.get("rev") else revs[-1] if revs else None
        if drawings and entry and declared not in revs:
            if pdf is None or not pdf.is_file():
                out.append(Board(label, declared, FAILED, f"its PDF {entry.get('pdf') or 'has no name in atlas.toml'} is not there"))
            else:
                out.append(redraw(ad, label, declared, pdf, NEW, pdf.name))
        for rev in revs:
            path = boardfiles.file(ad, label, "netlist.json", rev)
            if not path.is_file():
                continue
            held = common.read_json(path)
            source, mine = held.get("source") or {}, pdf if rev == declared else None
            if drawings and mine is not None and mine.is_file() and common.sha256_file(mine) != source.get("sha256"):
                row = redraw(ad, label, rev, mine, REDRAWN, f"{mine.name} is another file than the one it was made from")
                if row.state in DONE:
                    note_source(ad, label, rev)
            elif not str(held.get("method") or "").startswith(sp.METHOD) or held.get("translator") == sp.translator():
                row = Board(label, rev, SAME)
            else:
                same = pdf_with(ad, cfg, source.get("sha256") or "", mine)
                why = "an older translator made its netlist"
                row = redraw(ad, label, rev, same, AGAIN, why, source.get("file")) if same else Board(
                    label, rev, NO_PDF, f"{why}, and the PDF it was made from, {source.get('file')}, is not there: a pad may be on the wrong net")
            out.append(row)
    return out


def note_source(ad: Path, label: str, rev: str) -> None:
    """The revision list names the PDF its netlist was made from."""
    doc = boardfiles.revs_doc(ad, label)
    if doc:
        source = common.read_json(boardfiles.file(ad, label, "netlist.json", rev))["source"]
        for r in doc["revs"]:
            if r["rev"] == rev:
                r["source"] = source
        common.write_json(boardfiles.boards_root(ad) / label / boardfiles.REVS, doc)


# ---------------------------------------------------------------- documents

def manifest_of(ad: Path) -> dict[str, Any]:
    path = Path(ad) / "inventory" / "manifest.json"
    return common.read_json(path) if path.is_file() else {}


def meta_of(docdir: Path) -> dict[str, Any]:
    return common.read_json(docdir / "doc.json") if (docdir / "doc.json").is_file() else {}


def listed(ad: Path) -> list[dict[str, Any]]:
    """The manifest's documents an LLM or a script translates: the newest revision of each, once."""
    return [d for d in manifest_of(ad).get("documents") or [] if d.get("kind") in KINDS and Path(d["file"]).suffix.lower() == ".pdf"
            and not d.get("duplicate_of") and not d.get("superseded_by")]


def folder_of(ad: Path, entry: Mapping[str, Any]) -> Path:
    """The translation of a file: under its document id, else under the id it was prepped with."""
    docs = Path(ad) / "docs"
    if not (docs / entry["doc_id"] / "doc.json").is_file():
        for p in sorted(docs.glob("*/doc.json")):
            if common.read_json(p).get("sha256") == entry["sha256"]:
                return p.parent
    return docs / entry["doc_id"]


def written(docdir: Path) -> list[tuple[str, dict]]:
    """A document's records no template parser wrote."""
    return [(name, r) for name, r in R.load_records(docdir) if name not in freeze.PRODUCER_FILES and not isinstance(r, R.RawLine)]


def translated(docdir: Path) -> bool:
    return bool(written(docdir)) or (docdir / "card.md").is_file() or any((docdir / "s").glob("*.md"))


def replaced(ad: Path, entry: Mapping[str, Any]) -> list[Path]:
    """The translations this file replaces, the one to carry over from first: its own id's, an older revision's, an older copy's."""
    manifest = manifest_of(ad).get("documents") or []
    older, live = {d["doc_id"] for d in manifest if d.get("superseded_by") == entry["file"]}, {d["sha256"] for d in listed(ad)}
    out = []
    for p in (Path(ad) / "docs").glob("*/doc.json"):
        meta, name = common.read_json(p), p.parent.name
        same = meta.get("kind") == entry["kind"] and meta.get("sha256") not in live and (
            name.split("@")[0] == entry["doc_id"].split("@")[0] or Path(str(meta.get("file") or "")).name == Path(entry["file"]).name)
        if name == entry["doc_id"] or name in older or same:
            out.append(p.parent)
    return sorted(out, key=lambda d: (translated(d), d.name == entry["doc_id"], sp.natural_key(d.name)), reverse=True)


def documents(ad: Path) -> list[dict[str, Any]]:
    """Prep each document whose file is new or changed, and carry over what still holds: [{doc, file, state, kept, redo, from}]."""
    ad, manifest, out = Path(ad), manifest_of(ad), []
    from .inventory import doc_path
    for entry in listed(ad):
        docdir, manual = folder_of(ad, entry), entry["kind"] == "reference-manual"
        if meta_of(docdir).get("sha256") == entry["sha256"]:
            continue
        old = [] if manual else replaced(ad, entry)             # a manual's sections are kept by the content of their pages, in place
        row = {"doc": docdir.name, "file": entry["file"], "state": "changed" if old or meta_of(docdir) else "new"}
        aside = [(d, set_aside(ad, d)) for d in old]
        try:
            quiet_prep(doc_path(ad, entry, manifest), ad, docdir.name, entry["kind"])
            if not manual:
                row.update(carry(ad, docdir, aside[0][1] if aside else None))
        except Exception as e:                      # one unreadable file does not stop the others, and leaves what was there
            if docdir.exists() and not manual:
                shutil.rmtree(docdir)
            for was, now in aside:
                now.rename(was)
            row["state"] = f"not read: {str(e).splitlines()[0] if str(e) else type(e).__name__}"
        out.append(row)
    return out


def set_aside(ad: Path, docdir: Path) -> Path:
    """Move a replaced translation out of what the atlas serves; it stays as the draft its changed pages are translated from."""
    to = Path(ad) / SUPERSEDED / f"{docdir.name}-{str(meta_of(docdir).get('sha256'))[:12]}"
    if to.exists():
        shutil.rmtree(to)
    to.parent.mkdir(parents=True, exist_ok=True)
    docdir.rename(to)
    return to


def quiet_prep(pdf: Path, ad: Path, doc_id: str, kind: str | None) -> Path:
    from .pdftext import prep
    return prep(pdf, ad, doc_id=doc_id, kind=kind, log=lambda *_: None)


def contents(docdir: Path) -> list[str] | None:
    """What each page says, in order. A document prepped before pages had it is read again from its PDF; None without one."""
    from .pdftext import resolve_pdf_path
    path = docdir / "pages" / "pages.json"
    rows = common.read_json(path) if path.is_file() else []
    if rows and all("content" in p for p in rows):
        return [p["content"] for p in rows]
    meta = meta_of(docdir)
    kept = sorted((docdir.parent.parent / library.FILES / str(meta.get("sha256"))).glob("*"))
    pdf = next((p for p in [*kept, resolve_pdf_path(docdir, meta)] if p and p.is_file() and common.sha256_file(p) == meta.get("sha256")), None)
    if pdf is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        again = quiet_prep(pdf, Path(tmp), "again@1", meta.get("kind"))
        return [p["content"] for p in common.read_json(again / "pages" / "pages.json")]


def texts(docdir: Path) -> list[str]:
    return [p["sha256"] for p in common.read_json(docdir / "pages" / "pages.json")]


def page_moves(old: list[str], new: list[str]) -> dict[int, int]:
    """Each old page that is still there, and the page it is now; pages keep their order."""
    return {b.a + i + 1: b.b + i + 1 for b in SequenceMatcher(a=old, b=new, autojunk=False).get_matching_blocks() for i in range(b.size)}


def recite(text: str, moves: Mapping[int, int], known) -> str:
    """The text with its cites of this document's pages at the pages they are now."""
    def put(m) -> str:
        named = _CITE_DOC.search(text[:m.start()])
        if named and known(named.group(1)):
            return m.group(0)
        got = m.group(0)
        for g in (2, 1):
            if m.group(g):
                a, b = m.start(g) - m.start(), m.end(g) - m.start()
                got = got[:a] + str(moves.get(int(m.group(g)), int(m.group(g)))) + got[b:]
        return got
    return PAGE_CITE.sub(put, text)


def carry(ad: Path, docdir: Path, old: Path | None) -> dict[str, Any]:
    """Bring over each record and section of `old` whose pages all say the same, and list the pages that do not."""
    out: dict[str, Any] = {"sha256": meta_of(docdir)["sha256"], "from": None, "kept": 0, "redo": [], "read": every_page(docdir)}
    if old is not None and translated(old):
        was = contents(old)
        moves = page_moves(was, contents(docdir)) if was else page_moves(texts(old), texts(docdir))
        every = every_page(old)
        own = meta_of(old).get("doc_id")
        known = lambda name: name != own and find_sibling(docdir, name, docdir.name) is not None
        files: dict[str, list[dict]] = {}

        def holds(unit: str, file: str, pages: Iterable[int]) -> bool:
            pages = sorted(set(pages)) or every
            gone = [p for p in pages if p not in moves]
            if gone:
                out["redo"].append({"unit": unit, "file": file, "pages": pages, "changed": gone})
            return not gone
        for name, rec in written(old):
            if holds(f"rec:{rec.get('id')}", f"records/{name}", R.pages(rec)):
                rec = {k: v for k, v in rec.items() if k != "prov" or v not in R.LLM}      # `doc check` gives an LLM's record its provenance
                rec["doc"] = docdir.name
                if rec.get("p") is not None:
                    rec["p"] = moves[rec["p"]] if isinstance(rec["p"], int) else [moves[p] for p in rec["p"]]
                if isinstance(rec.get("sources"), list):
                    rec["sources"] = [recite(s, moves, known) if isinstance(s, str) else s for s in rec["sources"]]
                files.setdefault(name, []).append(rec)
        for name, rows in files.items():
            common.write_jsonl(R.records_dir(docdir) / name, rows)
        kept = sum(map(len, files.values()))
        for uid, u in freeze.units(old, len(every)).items():
            if u["type"] != "record" and holds(uid, u["file"], u["pages"]):
                common.write_text(docdir / u["file"], recite(u["content"], moves, known).replace(str(own), docdir.name))
                kept += 1
        parsers(old, docdir)
        if (old / "worklist.json").is_file() and meta_of(docdir).get("kind") == "standard":
            asked(ad, old, docdir)
        out.update({"from": os.path.relpath(old, ad), "kept": kept, "read": [p for p in out["read"] if p not in moves.values()],
                    "pages": {str(a): b for a, b in moves.items() if a != b}})
    out["read"] = cost(docdir, out["read"])["pages"]
    common.write_json(docdir / CARRIED, out)
    if out["from"]:
        settle(ad, docdir, out)
    return {k: out[k] for k in ("from", "kept")} | {"redo": len(out["redo"])}


def every_page(docdir: Path) -> list[int]:
    return list(range(1, int(meta_of(docdir)["pages"]) + 1))


def parsers(old: Path, docdir: Path) -> None:
    """The register map a vendor template gave is parsed again, by the template that reads it."""
    from . import regparse
    if not (R.records_dir(old) / regparse.OUT_FILE).is_file():
        return
    found = {}
    for template in sorted(regparse.TEMPLATES):
        with contextlib.suppress(ValueError):
            found[template] = regparse.run(docdir, template)["registers"]
    if found:
        regparse.run(docdir, max(found, key=lambda t: found[t]))


def asked(ad: Path, old: Path, docdir: Path) -> None:
    """The sections of a standard someone asked for, in its new revision."""
    from . import standard
    for s in standard.load(old).get("sections") or []:
        standard.add(ad, docdir.name, [s["id"]], "; ".join(s.get("why") or []) or "asked for in the previous revision")


def settle(ad: Path, docdir: Path, carried: Mapping[str, Any]) -> None:
    """Check what came over, and freeze it when no page is left to read."""
    from .check import run_check
    with contextlib.redirect_stdout(io.StringIO()):
        run_check(docdir)
        if not carried["read"] and not carried["redo"]:
            freeze.freeze(ad, docdir.name, note=f"carried over from {carried['from']}: no page changed")


def svd(ad: Path, cfg: Mapping[str, Any]) -> str | None:
    """The chip's SVD, read again when its file is another one than the last."""
    from .svd import find_svd_doc, write_svd_doc
    path = Path(str((cfg.get("mcu") or {}).get("svd") or ""))
    if not path.name:
        return None
    if not path.is_file():
        return f"the SVD {path.name} atlas.toml names is not there"
    same = [p.parent.name for p in sorted((ad / "docs").glob("*/doc.json"))
            if (m := common.read_json(p)).get("kind") == "svd" and Path(str(m.get("file") or "")).name == path.name]
    doc_id = same[0] if same else find_svd_doc(ad) or common_slug(path.stem) + "-svd"
    if meta_of(ad / "docs" / doc_id).get("sha256") == common.sha256_file(path):
        return None
    write_svd_doc(path, doc_id, ad)
    return f"docs/{doc_id}: read from {path.name}"


def common_slug(name: str) -> str:
    from .pdftext import common_slug as slug
    return slug(name)


# ---------------------------------------------------------------- what is left for an LLM

def cost(docdir: Path, pages: Iterable[int]) -> dict[str, Any]:
    """The pages worth reading of those given, with the tokens of their text and of the ones that must be viewed."""
    from .pdftext import image_read_reasons
    from .rm import tokens
    rows = {p["page"]: p for p in common.read_json(docdir / "pages" / "pages.json")}
    pages = [p for p in sorted(set(pages)) if p in rows and "blank" not in rows[p]["classes"]]
    images = [p for p in pages if image_read_reasons(rows[p])]
    text = sum(rows[p]["tokens"] if rows[p]["tokens"] is not None else tokens(freeze.page_file(docdir, p).read_text(encoding="utf-8")) for p in pages)
    return {"pages": pages, "images": images, "tokens": text + IMAGE_TOKENS * len(images)}


def left_of(ad: Path, docdir: Path, kind: str) -> tuple[list[int], str]:
    """The pages of one document an LLM still has to read, and why."""
    carried = common.read_json(docdir / CARRIED) if (docdir / CARRIED).is_file() else None
    entries = freeze.frozen_entries(ad, docdir.name)
    if kind == "standard":
        from . import standard
        todo = [s for s in standard.listing(ad, docdir.name) if s["status"] == "redo" or not (docdir / standard.section_file(s["id"])).is_file()]
        whole = [p for s in todo for p in range(s["pages"][0], s["pages"][1] + 1)]
        return [p for p in whole if carried and p in carried["read"]] or whole, "sections asked for: " + ", ".join(s["id"] for s in todo) if todo else ""
    if entries and entries[0][1].get("pdf_sha256") == meta_of(docdir).get("sha256"):
        return [], ""
    if carried and carried["sha256"] == meta_of(docdir).get("sha256"):
        redo = f"; {len(carried['redo'])} records and sections of {carried['from']} rest on them" if carried["redo"] else ""
        return carried["read"], ("changed since the translation" + redo) if carried["from"] else "not translated yet"
    if not translated(docdir):
        return every_page(docdir), "not translated yet"
    redo = freeze.thaw_check(ad, docdir.name).get("redo") or []         # prepped by hand on a newer file
    return sorted({p for r in redo for p in r["changed"]}), "changed since the translation" if redo else ""


def todo(ad: Path, unused: Iterable[str] = ()) -> tuple[list[dict[str, Any]], list[str]]:
    """What an LLM has to read, document by document, and the files left out because no part of the boards is theirs."""
    rows, skipped, unused = [], [], set(unused)
    for entry in listed(ad):
        docdir = folder_of(ad, entry)
        if entry["kind"] == "reference-manual" or not (docdir / "pages" / "pages.json").is_file():
            continue
        pages, why = left_of(ad, docdir, entry["kind"])
        carried = common.read_json(docdir / CARRIED) if (docdir / CARRIED).is_file() else {}
        if not why:
            continue
        if entry["file"] in unused and not translated(docdir):
            skipped.append(entry["file"])
            continue
        rows.append({"doc": docdir.name, "kind": entry["kind"], "why": why, "redo": len(carried.get("redo") or []), **cost(docdir, pages)})
    return rows, skipped
