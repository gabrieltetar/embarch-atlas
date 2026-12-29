"""`update`: one path that makes an atlas and keeps it current. A script redoes all it can; what is left for an LLM is listed page by page.

It reads the sources folder, the boards, the documents, the chip's SVD and the finished builds the atlas holds, does again only what
changed, and ends with the questions for the engineer and the cost: its own seconds, and the pages and tokens an LLM has still to read.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import time
from argparse import Namespace
from pathlib import Path
from typing import Any, Mapping

from . import common, project, states, translate
from .factstore import store as st

REPORT = "update.json"
LOOKS = "second-look"           # a folder the second-look verbs take as their atlas
PERIPH = re.compile(r'\bperiph:[^:"#\s]+:([A-Za-z0-9_]+)')
CLAUDE_FACTOR = 1.4             # Claude's count over the o200k one, as `common.count_tokens` says


def silent(call, *args, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return call(*args, **kw)


def step(report: dict, name: str, call, *args) -> Any:
    """One step that may fail on its own: its reason is said and the others go on."""
    try:
        return silent(call, *args)
    except (Exception, SystemExit) as e:
        report["failed"].append(f"{name}: {str(e).splitlines()[0] if str(e) else type(e).__name__}")
        return None


# ---------------------------------------------------------------- the chip

def in_use(ad: Path) -> dict[str, Any]:
    """The peripherals the firmware planes name, as the manual's worklist takes them."""
    out: dict[str, dict] = {}
    for store in states.stores_mod.load_all(states.root_of(ad)).values():
        for plane, how in (("binding", "instantiated"), ("code", "touched_by_code")):
            for f in store.select(plane=plane):
                for name in PERIPH.findall(json.dumps(f)):
                    out.setdefault(name, {})[how] = True
    return {"peripherals": out}


def manuals(ad: Path, changed: set[str], svd_changed: bool, report: dict) -> list[dict]:
    """Outline and register vote of a manual whose pages or SVD changed, and the sections in use an LLM has not translated."""
    from . import rm, vote
    from .svd import find_svd_doc
    rows, used = [], in_use(ad)
    for entry in translate.listed(ad):
        docdir = translate.folder_of(ad, entry)
        if entry["kind"] != "reference-manual" or not (docdir / "doc.json").is_file():
            continue
        name, base = docdir.name, {"atlas_dir": str(ad), "rm_doc": docdir.name}
        fresh = name in changed or not (docdir / "outline.json").is_file()
        if fresh:
            from .pdftext import resolve_pdf_path
            pdf = resolve_pdf_path(docdir, translate.meta_of(docdir))
            step(report, f"outline of {name}", rm.cmd_outline, Namespace(**base, pdf=str(pdf) if pdf else None, verbose=False))
        if (fresh or svd_changed) and find_svd_doc(ad):
            last = common.read_json(docdir / "vote.json") if (docdir / "vote.json").is_file() else {}
            header = (last.get("header") or {}).get("file")
            step(report, f"register vote of {name}", vote.cmd_vote,
                 Namespace(**base, svd_doc=None, header=header if header and Path(header).is_file() else None, periph=None))
        if not (docdir / "outline.json").is_file():
            continue
        wl = step(report, f"sections of {name}", worklist, ad, name, used)
        if wl and wl["items"]:
            pages = {p for i in wl["items"] for p in range(i["pages"][0], i["pages"][1] + 1)}
            rows.append({"doc": name, "kind": entry["kind"], "why": "sections of the peripherals in use" if used["peripherals"] else
                         "core sections; those of the peripherals in use follow the first build", "redo": 0, **translate.cost(docdir, pages)})
    return rows


def worklist(ad: Path, name: str, used: dict) -> dict:
    from . import rm
    doc = rm.RmDoc.load(ad, name)
    wl = rm.build_worklist(doc, used, rm._svd(ad, None), rm.default_core(ad), rm.frozen_index(ad, name))
    common.write_json(doc.dir / "worklist.json", wl)
    return wl


# ---------------------------------------------------------------- second looks

def second_looks(ad: Path) -> dict[str, Any]:
    """The disputed pads and unsettled document conflicts, batched by page: the facts a blind second reader can still settle."""
    from . import secondlook as S
    folder = ad / LOOKS
    docs = sorted(p.parent.name for p in (ad / "docs").glob("*/doc.json"))
    common.write_json(folder / "atlas.json", {"id": LOOKS})
    common.write_json(folder / "pins.json", {"part_docs": {LOOKS: docs}})
    queue, _ = S.build_queue(ad, folder)
    queue = [q for q in queue if q["kind"] in (S.padlook.KIND, "conflict")]
    common.write_jsonl(folder / "second_look_queue.jsonl", queue)
    batches = S.batches(queue, len(queue)) if queue else []
    common.write_json(folder / "second_look_batches.json", batches)
    pages = {(b["doc"], p) for b in batches for p in b["pages"]}
    return {"facts": len(queue), "batches": len(batches), "pages": len(pages), "tokens": translate.IMAGE_TOKENS * len(pages)}


# ---------------------------------------------------------------- builds

def builds(ad: Path, cfg: Mapping[str, Any], repo: Path) -> list[str]:
    """Load again each finished build whose hardware side changed since, where its folder and tree are still what they were."""
    held = states.stores_mod.load_manifests(states.root_of(ad))
    said, now, seen = [], states.hardware_key(ad), set()
    for name, store in sorted(held.items()):
        loaded = st.read_json(store.root / states.LOADED)
        target = loaded.get("target") or name.rpartition("@")[0]
        seen.add(states.slug(target))
        if loaded.get("hardware") == now:
            continue
        if name.endswith("@" + states.HARDWARE):
            said.append(made(ad, repo, lambda t=target: states.hardware(ad, t), name))
            continue
        tree, folder = Path(loaded.get("fw") or repo), Path(str(loaded.get("build_dir") or ""))
        if loaded.get("build_dir") and folder.is_dir() and tree.is_dir() and name == f"{states.slug(target)}@{states.stores_mod.tree_key(tree)}":
            said.append(made(ad, repo, lambda t=target, f=folder, w=tree: states.load(ad, f, w, t), name))
        else:
            said.append(f"{name}: older than the boards and documents, and its build is gone: what changed reads stale until that state is built again")
    chip = (cfg.get("mcu") or {}).get("part")
    for row in cfg.get("targets") or []:
        if chip and row.get("name") and states.slug(row["name"]) not in seen:
            said.append(made(ad, repo, lambda t=row["name"]: states.hardware(ad, t), f"{states.slug(row['name'])}@{states.HARDWARE}"))
    return said


def made(ad: Path, repo: Path, make, name: str) -> str:
    try:
        store = make()
        return f"{store.name}: {states.after_load(ad, store, repo)}"
    except (states.Refused, OSError, ValueError, LookupError) as e:
        return f"{name}: not loaded again: {str(e).splitlines()[0] if str(e) else type(e).__name__}"


def covered(ad: Path, repo: Path) -> str:
    """Whether a store answers for the working tree as it is."""
    if states.stores_mod.commit_of(repo) is None:
        return "the firmware folder has no commit yet"
    p = states.stores_mod.pick(states.stores_mod.load_manifests(states.root_of(ad)), repo)
    if p is not None and p.matched and not all(n.endswith("@" + states.HARDWARE) for n in p.names):
        return f"the working tree is answered from {', '.join(p.names)}"
    return "no build of the working tree's commit is loaded: build it with the EmbArch build tool, or `states build <commit>` for a commit"


# ---------------------------------------------------------------- the engineer

def questions(ad: Path, cfg: Mapping[str, Any], missing: Mapping[str, Any] | None) -> list[str]:
    out = []
    docs = translate.manifest_of(ad).get("documents") or []
    entries = project.board_entries(dict(cfg))
    if not (cfg.get("mcu") or {}).get("part"):
        out.append("which MCU part is it? ([mcu] part in atlas.toml)")
    named = {Path(b.get("pdf") or "").as_posix() for b in entries}
    for d in docs:
        if d.get("kind") == "schematic" and not d.get("duplicate_of") and not d.get("superseded_by"):
            if d["file"] not in named:
                out.append(f"which board does {d['file']} draw, and which revision? ([[boards]] in atlas.toml, or `schematic --rev` for "
                           "another revision of a board)")
            if d.get("net_info") is False:
                out.append(f"{d['file']} holds no net information: export it again with net information and component parameters on")
        if d.get("kind") == "other" and Path(d["file"]).suffix.lower() == ".pdf" and d.get("pages"):
            out.append(f"what kind of document is {d['file']}? (`missing --kind <file> <kind>`)")
        if d.get("needs_export"):
            out.append(f"export {d['file']} to PDF")
        if Path(d["file"]).suffix.lower() == ".svd" and not (cfg.get("mcu") or {}).get("svd"):
            out.append(f"is {d['file']} the MCU's SVD? ([mcu] svd in atlas.toml)")
    if not cfg.get("targets"):
        out.append("which firmware targets are built, each of which boards? ([[targets]] in atlas.toml)")
    if missing:
        open_rows = [r for r in missing["rows"] if not r["covered_by"] and not r["answer"] and r["category"] == "active"]
        offered = sum(1 for r in open_rows if r["proposals"])
        if open_rows:
            out.append(f"{len(open_rows)} active parts have no document ({offered} with a file proposed): inventory/missing.md")
    system = ad / "boards" / "system.json"
    if system.is_file():
        data = common.read_json(system)
        settled = {x for e in data.get("interfaces") or [] for x in (e.get("a"), e.get("b"))}
        offers = [e for e in data.get("proposed") or [] if e.get("kind") == "board-to-board" and not settled & {e.get("a"), e.get("b")}]
        if offers:
            out.append("which connectors mate? proposed: " + ", ".join(f"{e['a']} with {e['b']} ({e.get('rule')}, {e.get('score')})" for e in offers[:5]))
    return out


# ---------------------------------------------------------------- the path

def run(ad: Path, sources: Path | None = None) -> dict[str, Any]:
    """Bring the atlas in line with the sources folder and the repository. Asks no LLM; the report says what one has to read."""
    from . import interfaces, inventory, mapcli, missing
    t0, ad = time.monotonic(), Path(ad).resolve()
    cfg = project.load_config(ad)
    repo = project.fw_dir(ad, cfg).resolve()
    report: dict[str, Any] = {"failed": []}
    with states.one_at_a_time(ad):
        before = translate.manifest_of(ad).get("documents")
        folder = Path(sources) if sources else project.sources_dir(ad, cfg)
        if not folder.is_dir():
            raise FileNotFoundError(f"the sources folder {folder} is not there")
        now = silent(inventory.run, ad, folder)
        diff = inventory.diff_manifests(before or [], now["documents"])
        report["files"] = {k: diff[k] for k in ("added", "changed", "removed")}
        drawn = translate.boards(ad, cfg)
        redone = any(b.state in translate.DONE for b in drawn)
        report["boards"] = [b.line() for b in drawn if b.state != translate.SAME]
        if redone:                                  # a library's datasheet enters the list by the parts of the boards
            now = silent(inventory.run, ad, folder)
        report["failed"] += [f"{d['file']}: no page of it could be read" for d in now["documents"]
                             if Path(d["file"]).suffix.lower() == ".pdf" and not d.get("pages")]
        report["documents"] = translate.documents(ad)
        report["svd"] = step(report, "SVD", translate.svd, ad, cfg)
        if redone:
            if len(states.boards_of(ad)) > 1:
                step(report, "connector proposals", interfaces.run, ad)
            step(report, "circuit groups", mapcli.cmd_rules, Namespace(atlas_dir=str(ad), atlas=None))
        asked = step(report, "missing documents", missing.run, ad) if states.boards_of(ad) else None
    report["builds"] = builds(ad, cfg, repo) if states.boards_of(ad) else []
    report["working_tree"] = covered(ad, repo)
    changed = {d["doc"] for d in report["documents"]}
    rows, skipped = translate.todo(ad, [d["file"] for d in (asked or {}).get("unused") or []])
    report["read"] = rows + manuals(ad, changed, bool(report["svd"]), report)
    report["unused"] = skipped
    report["second_look"] = step(report, "second looks", second_looks, ad)
    report["questions"] = questions(ad, cfg, asked)
    report["cost"] = {"seconds": round(time.monotonic() - t0, 1), "pages": sum(len(r["pages"]) for r in report["read"]),
                      "images": sum(len(r["images"]) for r in report["read"]), "tokens": sum(r["tokens"] for r in report["read"])}
    common.write_json(ad / REPORT, report)
    return report


def runs(pages: list[int]) -> str:
    from .pdftext import _page_runs
    return _page_runs(pages)


def render(report: Mapping[str, Any]) -> str:
    L = []
    files = report["files"]
    L.append("sources: " + ("; ".join(f"{k} {', '.join(v)}" for k, v in files.items() if v) or "no file changed"))
    L += report["boards"] or ["boards: unchanged"]
    for d in report["documents"]:
        L.append(f"docs/{d['doc']}: {d['state']}, from {d['file']}"
                 + (f"; {d['kept']} records and sections kept, {d['redo']} to redo; the old ones are in {d['from']}" if d.get("from") else ""))
    L += [x for x in [report["svd"]] if x] + [f"build {b}" for b in report["builds"]] + [report["working_tree"]]
    L += [f"failed: {x}" for x in report["failed"]]
    L += ["", "an LLM has to read:" if report["read"] else "an LLM has nothing to read"]
    for r in report["read"]:
        view = f", {len(r['images'])} viewed as images: {runs(r['images'])}" if r["images"] else ""
        L.append(f"  {r['doc']} ({r['kind']}): pages {runs(r['pages']) or 'none'}{view}; {r['tokens']} tokens; {r['why']}")
    if report["unused"]:
        L.append(f"  left out, no part of the boards is theirs: {', '.join(report['unused'])} (inventory/missing.md)")
    look = report["second_look"]
    if look and look["facts"]:
        L.append(f"second look: {look['facts']} facts in {look['batches']} batches, {look['pages']} pages viewed, about {look['tokens']} tokens")
    if report["questions"]:
        L += ["", "for the engineer:"] + [f"  {q}" for q in report["questions"]]
    c = report["cost"]
    L += ["", f"cost: {c['seconds']} s without an LLM; {c['pages']} pages to read, {c['images']} of them as images, {c['tokens']} tokens "
              f"(about {round(c['tokens'] * CLAUDE_FACTOR)} by Claude's count)"]
    return "\n".join(L)


def main(args) -> int:
    from . import bump
    if args.fw:
        fw = Path(args.fw).resolve()
        ad = Path(args.atlas_dir).resolve() if args.atlas_dir else fw / "embarch" / "atlas"
    else:
        ad = common.atlas_dir(args.atlas_dir)
        fw = ad.parents[1]
    if not (ad / project.CONFIG_NAME).is_file():
        if not fw.is_dir():
            print(f"update: {fw} is not a folder", file=sys.stderr)
            return 2
        path, _ = project.init(fw, ad, str(Path(args.sources).resolve()) if args.sources else project.DEFAULT_SOURCES)
        print(f"wrote {path}: the questions below fill it in", file=sys.stderr)
    lock = bump.try_lock(ad, bump.UPDATE_LOCK)
    if lock is None:
        print(f"update: refused, one at a time: {bump.busy(ad)}", file=sys.stderr)
        return 3
    try:
        report = run(ad, Path(args.sources) if args.sources else None)
    except (FileNotFoundError, ValueError) as e:
        print(f"update: {e}", file=sys.stderr)
        return 2
    finally:
        bump.release(lock)
    print(json.dumps(report, indent=1, sort_keys=True) if args.json else render(report))
    return 1 if report["failed"] else 0
