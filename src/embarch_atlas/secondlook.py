"""`second-look queue <atlas>` / `second-look record <atlas> <verdicts.jsonl>`.

The second, independent look happens when an atlas is built, on the facts that
atlas uses (owner decision). A fact is *used* when it is a record of a document
whose part is on the target's boards (by MPN), of an MCU document (reference
manual, errata, the MCU datasheet) for a peripheral in use, or a `conflict`
record of the PRD, which every atlas of the product reads. It *needs* a second
look when an LLM wrote it and it is flagged or high-stakes: figure-only,
`llm-unverified`, a unit that is not in its quoted row (units printed once per
row group), a condition-bearing limit, any limit or timing, a quirk, a conflict,
register semantics, or a strap, passthrough or pin fact the join reads.

The queue carries what to extract and the pages to view, never the first-pass
value. A verdict, once recorded, is frozen in `cache/llm/` under a key over the
record's content and its pages' text, so the next atlas reuses it and only new
or changed facts are queued.

An LLM `conflict` is the one kind a verdict promotes: `doc check` holds it at
`llm-unverified` until a `confirmed` verdict is frozen under its current key
(owner decision, 2026-11-17), and `record` checks its document again so it
becomes `llm-verified` by the same rule.

A schematic pad whose PDF netlist and drawing name different nets is queued too, under the key of
`factstore/padlook.py`. The reader is asked for the net on the drawing and told neither name.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import sys
from pathlib import Path

from embarch_atlas.common import read_json, read_jsonl, write_json, write_jsonl
from embarch_atlas.factstore import padlook

VERSION = "second-look/1"
# The key a verdict is frozen under (DESIGN.md "the second look"): what the reader was asked and the
# compare step checks, per kind, and the text of the cited pages. A field the look does not check
# (a description, a note, a quote) can change without voiding the verdict, so bumping an atlas
# re-reads only the facts that really changed. Verdicts frozen under the older whole-record key are
# still found, and aliased to this one the first time they are.
CHECKED_VERSION = "second-look-checked/1"
CHECKED = {
    "limit": ("param", "sym", "cond", "min", "nom", "typ", "max", "unit"),
    "timing": ("param", "sym", "cond", "min", "nom", "typ", "max", "unit"),
    "field": ("reg", "name", "bits", "reset", "access", "enum"),
    "register": ("name", "addr", "width", "reset", "access"),
    "pin": ("pin", "name", "dir", "type", "active", "io", "flow"),
    "strap": ("pin", "condition", "value"),
    "quirk": ("text",),
    "rule": ("cond", "text", "steps"),
    "figure": ("fig", "caption", "what"),
    "passthrough": ("from_pin", "to_pin", "when"),
    "bus": ("iface", "byte_order", "reg_addr_bytes", "windows"),
    "conflict": ("text", "sources", "refs"),
}
VERDICTS = ("confirmed", "conflict", "unresolved")
SKIP_PROV = ("deterministic", "deterministic+crosschecked", "engineer-declared", "engineer-confirmed", "measured")
CORE = ("RCC", "PWR", "EXTI", "GPIO", "DMA", "DMAMUX", "NVIC", "SYSCFG", "FLASH")
UNIT_ALIASES = {"µ": ("µ", "u", "μ"), "Ω": ("Ω", "ohm", "Ohm")}


def _pages(r: dict) -> list[int]:
    p = r.get("p")
    if isinstance(p, list):
        return [int(x) for x in p if isinstance(x, (int, str)) and str(x).isdigit()]
    return [int(p)] if isinstance(p, (int, str)) and str(p).isdigit() else []


def _unit_in(unit: str, q: str) -> bool:
    variants = {unit}
    for k, alts in UNIT_ALIASES.items():
        if k in unit:
            variants |= {unit.replace(k, a) for a in alts}
    qn = q.replace(" ", "")
    return any(v.replace(" ", "") in qn for v in variants)


def reasons(r: dict, join_kinds: set[str]) -> list[str]:
    """Why this record needs a second look ([] when it does not)."""
    if r.get("prov") in SKIP_PROV:
        return []
    why = []
    kind = r.get("kind")
    if r.get("src") == "figure":
        why.append("figure-only")
    if r.get("prov") == "llm-unverified":
        why.append("llm-unverified")
    if kind in ("limit", "timing"):
        why.append(kind)
        unit, q = r.get("unit"), r.get("q") or ""
        if isinstance(q, list):  # a quote split over several lines (DESIGN.md: q may be a list)
            q = " ".join(str(x) for x in q)
        if unit and q and not _unit_in(str(unit), q):
            why.append("unit not in the quoted row (unit-prefix risk)")
        if r.get("cond"):
            why.append("condition-bearing")
    if kind == "quirk":
        why.append("quirk")
    if kind == "conflict":
        why.append("conflict")
    if kind in ("register", "field"):
        why.append("register semantics")
    if kind == "bus":
        why.append("bus framing read by the live module")
    if kind in join_kinds:
        why.append(f"{kind} fact read by the join")
    return why


def ask(r: dict) -> str:
    """What the fresh reader extracts: the question, never the first-pass answer."""
    k = r.get("kind")
    if k in ("limit", "timing"):
        what = " ".join(x for x in (r.get("param"), f"({r['sym']})" if r.get("sym") else None) if x) or r.get("id")
        cond = f" under the condition '{r['cond']}'" if r.get("cond") else ""
        return f"{what}{cond}: min / typ / max with the unit as printed, and the verbatim row"
    if k == "field":
        return f"register {r.get('reg')} field {r.get('name')}: bit positions, reset value, access, and what each value means"
    if k == "register":
        return f"register {r.get('name')}: address/offset, width, reset value, access"
    if k == "quirk":
        return f"check this claim against the page, quote the text that decides it: {r.get('text')}"
    if k == "conflict":   # the claim is the disagreement; the sources' locations say where to look
        where = "; ".join(str(s).split(": ", 1)[0] for s in r.get("sources") or [] if s)
        return (f"do these passages really disagree, not only in wording or scope{f' ({where})' if where else ''}? "
                f"Quote the text that decides it: {r.get('text')}")
    if k == "strap":
        return f"the device address (or mode) when pin {r.get('pin')} is {r.get('condition')}"
    if k == "passthrough":
        return f"is {r.get('from_pin')} connected through to {r.get('to_pin')}" + (f" when {r['when']}" if r.get("when") else "")
    if k == "figure":   # the caption only: `what` is the first reader's description, values included
        return f"figure {r.get('fig') or ''} ({r.get('caption') or 'no caption'}): what it shows, every value and unit on it".replace("  ", " ")
    if k == "pin":
        io = ", I/O structure as printed (FT, FT_fa, TT_a, RST...)" if r.get("io") else ""
        flow = (", and for a power or supply pin which way power moves through it as the pin table "
                "states it (source, sink, bidir, sense, local)") if r.get("flow") else ""
        return f"pin {r.get('pin')}: name, direction, type (open-drain / push-pull / analog / supply), active level{io}{flow}"
    if k == "rule":
        return f"the behaviour rule on this page about: {r.get('cond') or (r.get('text') or '')[:80]}"
    if k == "bus":
        return (f"the {r.get('iface') or 'serial'} interface: the byte order of a multi-byte register on the bus, "
                "how many register-address bytes the host sends, and which bus address serves which register range")
    return f"re-read record {r.get('id')}"


def _page_text(doc_dir: Path, p: int) -> str | None:
    f = doc_dir / "pages" / f"p{p:03d}.txt"
    if not f.is_file():
        f = doc_dir / "pages" / f"p{p}.txt"
    return f.read_text(encoding="utf-8", errors="replace") if f.is_file() else None


def content_key(r: dict, doc_dir: Path) -> str:
    """sha256 over the record (minus provenance and notes) and the text of its pages."""
    body = {k: v for k, v in r.items() if k not in ("prov", "note", "verdict", "second_look")}
    h = hashlib.sha256()
    h.update(VERSION.encode())
    h.update(json.dumps(body, sort_keys=True, ensure_ascii=False).encode())
    for p in _pages(r):
        t = _page_text(doc_dir, p)
        h.update(f"|p{p}:".encode())
        h.update(hashlib.sha256((t or "").encode()).digest())
    return h.hexdigest()


def checked_key(r: dict, doc_dir: Path) -> str:
    """sha256 over the fields the second look checks for this kind (CHECKED) and the text of the
    record's pages. A kind with no CHECKED entry falls back to the whole record (content_key)."""
    fields = CHECKED.get(r.get("kind") or "")
    if fields is None:
        return content_key(r, doc_dir)
    h = hashlib.sha256()
    h.update(CHECKED_VERSION.encode())
    h.update(str(r.get("kind")).encode())
    h.update(json.dumps({f: r[f] for f in fields if f in r}, sort_keys=True, ensure_ascii=False).encode())
    for p in _pages(r):
        t = _page_text(doc_dir, p)
        h.update(f"|p{p}:".encode())
        h.update(hashlib.sha256((t or "").encode()).digest())
    return h.hexdigest()


def frozen_key(ad: Path, r: dict, doc_dir: Path) -> tuple[str, bool]:
    """(the key to use, whether a verdict is frozen under it). A verdict frozen under the older
    whole-record key is copied to the checked key the first time it is found, so it survives a later
    change to a field the look does not check."""
    key = checked_key(r, doc_dir)
    if cache_path(ad, key).is_file():
        return key, True
    legacy = content_key(r, doc_dir)
    if legacy != key and cache_path(ad, legacy).is_file():
        e = read_json(cache_path(ad, legacy))
        write_json(cache_path(ad, key), {**e, "key": key, "alias_of": legacy})
        return key, True
    return key, False


def frozen_verdict(ad: Path, r: dict, doc_dir: Path) -> str | None:
    """The verdict frozen for this record as it is now, under its checked key or the older
    whole-record key; None when there is none. Read-only: unlike frozen_key it writes no alias, so
    `doc check` can ask it."""
    for key in dict.fromkeys((checked_key(r, doc_dir), content_key(r, doc_dir))):
        f = cache_path(ad, key)
        if f.is_file():
            try:
                return read_json(f).get("verdict")
            except (OSError, ValueError):
                return None
    return None


def cache_path(ad: Path, key: str) -> Path:
    return ad / "cache" / "llm" / f"sl-{key}.json"


def _pdf(ad: Path, doc: dict) -> str | None:
    """The source PDF for `Read(pages=)`: doc.json `path` (relative to the atlas dir), else `file` in sources."""
    if doc.get("path"):
        p = Path(doc["path"])
        p = p if p.is_absolute() else (ad / p).resolve()
        if p.exists():
            return str(p)
    f = doc.get("file")
    if not f:
        return None
    p = Path(f)
    if p.is_absolute():
        return str(p)
    try:
        from embarch_atlas.project import load_config, sources_dir
        src = sources_dir(ad, load_config(ad))
        if (src / p).exists():
            return str(src / p)
    except Exception:  # noqa: BLE001  (no atlas.toml: fall back to the manifest-relative guess)
        pass
    from embarch_atlas.common import real_ad
    rad = real_ad(ad)
    return str(rad.parent / "hardware" / p) if (rad.parent / "hardware" / p).exists() else f


def _family(name: str) -> str:
    f = re.sub(r"\d+$", "", name)
    m = re.fullmatch(r"(GPIO)([A-Z])", f)
    return m[1] if m else f


def mcu_record_used(r: dict, used_periph: set[str], chapter_pages: list[tuple[int, int]]) -> bool:
    ps = _pages(r)
    if chapter_pages and ps and any(lo <= p <= hi for p in ps for lo, hi in chapter_pages):
        return True
    toks = set(re.findall(r"[A-Za-z][A-Za-z0-9]*", " ".join(str(r.get(k) or "") for k in ("id", "name", "reg", "sym"))))
    toks = {t.upper() for t in toks}
    return bool(toks & used_periph) or bool({_family(t) for t in toks} & {_family(p) for p in used_periph})


# How much a wrong reading would hurt, per reason: facts the join reads feed every pin and
# identity check; figure and unverified facts have no deterministic check at all.
WEIGHTS = [("strap fact read by the join", 100), ("pin fact read by the join", 80),
           ("the PDF's netlist and its drawing disagree", 80), ("figure-only", 60),
           ("llm-unverified", 50), ("unit not in the quoted row", 40), ("quirk", 30), ("conflict", 30),
           ("register semantics", 20),
           ("condition-bearing", 15), ("limit", 10), ("timing", 10)]


def priority(why: list[str]) -> int:
    """Rank a queue item: the heaviest reason, plus 5 per extra reason."""
    ws = [w for reason in why for key, w in WEIGHTS if reason.startswith(key)]
    return (max(ws) if ws else 1) + 5 * max(0, len(why) - 1)


def owed_by(prev: Path | None) -> set | None:
    """The `(id, key)` pairs `prev`'s queue already held (its backlog); None when it has no queue to
    tell by. A fact that kept its id but changed a checked field has a new key, so it is not owed. A
    queue written before keys existed holds `(id, None)`, which owes the id whatever its key."""
    pq = prev / "second_look_queue.jsonl" if prev else None
    if not pq or not pq.is_file():
        return None
    return {(q.get("id"), q.get("key")) for q in read_jsonl(pq)}


def is_owed(item: dict, owed: set) -> bool:
    return (item.get("id"), item.get("key")) in owed or (item.get("id"), None) in owed


def split_diff(items: list[dict], owed: set | None) -> tuple[list[dict], int]:
    """(the items the previous atlas did not owe under this key, how many of those it owed under another)."""
    owed = owed or set()
    ids = {i for i, _ in owed}
    diff = [it for it in items if not is_owed(it, owed)]
    return diff, sum(1 for it in diff if it.get("id") in ids)


def batches(queue: list[dict], top: int, per_batch: int = 8) -> list[dict]:
    """The `top` highest-priority items, grouped by (document, pages) so one fresh subagent reads
    each page once. Order: the batch holding the highest priority first."""
    groups: dict[tuple, list[dict]] = {}
    for it in queue[:top]:
        groups.setdefault((it["doc"], tuple(it["p"] or []), it.get("pdf") or ""), []).append(it)
    out = []
    for (doc, pages, _), items in groups.items():
        for i in range(0, len(items), per_batch):
            chunk = items[i:i + per_batch]
            out.append({"doc": doc, "pages": list(pages), "pdf": chunk[0].get("pdf"),
                        "priority": max(x["priority"] for x in chunk),
                        "items": [{"id": x["id"], "ask": x["ask"], "key": x["key"]} for x in chunk]})
    out.sort(key=lambda b: (-b["priority"], b["doc"], b["pages"]))
    return out


def select(queue: list[dict], why: str | None = None, doc: str | None = None) -> list[dict]:
    """The queue items a round targets, rank kept: `why` is comma-separated reason substrings (any
    matches, `llm-unverified,unit`), `doc` comma-separated doc ids."""
    ws = [w.strip() for w in (why or "").split(",") if w.strip()]
    ds = {d.strip() for d in (doc or "").split(",") if d.strip()}
    return [q for q in queue if (not ws or any(w in r for r in q["why"] for w in ws))
            and (not ds or q["doc"] in ds)]


USED_BY = ("find_fact", "register", "part_card")   # the lookups whose answers return facts (find_text returns pages)


def used_counts(log: Path) -> tuple[dict, dict, int]:
    """From a usage log (`<atlas dir>/usage.jsonl`): how often each record id was returned by `find_fact` or
    `register`, how often each (doc, page) was cited by a returned `part_card`, and the lines read. A line that
    is not JSON, or from another lookup, is skipped."""
    ids: dict[str, int] = {}
    pages: dict[tuple[str, int], int] = {}
    n = 0
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ids, pages, 0
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("tool") not in USED_BY:
            continue
        n += 1
        if row.get("id"):
            ids[row["id"]] = ids.get(row["id"], 0) + 1
        elif row.get("doc") and isinstance(row.get("page"), int):
            k = (row["doc"], row["page"])
            pages[k] = pages.get(k, 0) + 1
    return ids, pages, n


def rank_used(queue: list[dict], ids: dict, pages: dict) -> list[dict]:
    """The queue items sessions' answers returned, with `uses` (id hits plus card hits on their pages), most
    used first, then by priority. The rest of the queue (the backlog no answer touched) is left out."""
    out = []
    for q in queue:
        n = ids.get(q.get("id"), 0) + sum(pages.get((q.get("doc"), p), 0) for p in q.get("p") or [])
        if n:
            out.append({**q, "uses": n})
    out.sort(key=lambda q: (-q["uses"], -q["priority"], q["doc"], str(q["id"])))
    return out


def pad_record(ad: Path, it: dict) -> dict | None:
    """What the netlist holds of a queued pad (`value` is its net), or None when the netlist or the drawing
    changed since the pad was queued."""
    from embarch_atlas import boardfiles, hw
    for label in boardfiles.labels(ad):
        for rev in boardfiles.revisions(ad, label):
            if not str(it["id"]).startswith(padlook.pad_id(label, rev, "", "")[:-1]) \
                    or not boardfiles.file(ad, label, "netlist.json", rev).is_file():
                continue
            netlist, _ = hw.base_board(ad, label, rev)
            for ref, comp in netlist["components"].items():
                for number, pin in (comp.get("pins") or {}).items():
                    if padlook.pad_id(label, rev, ref, number) == it["id"] \
                            and padlook.pad_key(netlist, label, rev, ref, number) == it["key"]:
                        return {"id": it["id"], "kind": padlook.KIND, "value": pin.get("net"), "name": pin.get("name"),
                                "outline_net": pin.get("outline_net"), "p": list(comp.get("pages") or [])}
    return None


def queue_pads(ad: Path, queue: list[dict], stats: dict) -> None:
    """Append the disputed pads. One a verdict left disputed stays `proposed`; it is not asked again until its key changes."""
    for it in padlook.disputed_pads(ad):
        stats["needs_look"] += 1
        if cache_path(ad, it["key"]).is_file():
            stats["frozen"] += 1
            stats["frozen_keys"].append((it["id"], it["key"]))
            continue
        pad = pad_record(ad, it) or {}
        if pad.get("name") and pad["name"] in (pad["value"], pad["outline_net"]):   # the pin's name would give a net away
            it["ask"] = it["ask"].replace(f" ({pad['name']})", "", 1)
        for w in it["why"]:
            stats["by_reason"][w] = stats["by_reason"].get(w, 0) + 1
        stats["docs"][it["doc"]] = stats["docs"].get(it["doc"], 0) + 1
        queue.append({**it, "pdf": _pdf(ad, {"file": it["pdf"]})})


def build_queue(ad: Path, atlas: Path) -> tuple[list[dict], dict]:
    from embarch_atlas.join import Docs
    stamp = read_json(atlas / "atlas.json")
    pins = read_json(atlas / "pins.json") if (atlas / "pins.json").is_file() else {}
    in_use = read_json(atlas / "in_use.json") if (atlas / "in_use.json").is_file() else {}
    docs = Docs(ad)
    part_docs = {d for ds in (pins.get("part_docs") or {}).values() for d in ds}
    mcu_key = (pins.get("mcu") or {}).get("key")
    mcu_docs = set((pins.get("part_docs") or {}).get(mcu_key, [])) if mcu_key else set()
    for d, v in docs.docs.items():
        if (v["doc"].get("kind") or "") in ("reference-manual", "errata"):
            mcu_docs.add(d)
    used_periph = {n.upper() for n, p in (in_use.get("peripherals") or {}).items()
                   if p.get("instantiated") or p.get("touched_by_code")} | set(CORE)
    queue, stats = [], {"used_records": 0, "needs_look": 0, "frozen": 0, "by_reason": {}, "docs": {}, "frozen_keys": []}
    for d, v in sorted(docs.docs.items()):
        is_mcu = d in mcu_docs
        # the PRD is tied to no part, and every atlas of the product reads it: its conflicts are used
        prd_only = d not in part_docs and not is_mcu and (v["doc"].get("kind") or "") == "prd"
        if d not in part_docs and not is_mcu and not prd_only:
            continue
        chapter_pages = []
        wl = v["dir"] / "worklist.json"
        if is_mcu and wl.is_file():
            try:
                chapter_pages = [tuple(c["pages"]) for c in read_json(wl).get("chapters", [])]
            except (OSError, ValueError, KeyError, TypeError):
                chapter_pages = []
        pdf = _pdf(ad, v["doc"])
        for kind, recs in sorted(v["records"].items()):
            for r in recs:
                if is_mcu and d not in part_docs and not mcu_record_used(r, used_periph, chapter_pages):
                    continue
                if prd_only and r.get("kind") != "conflict":
                    continue
                stats["used_records"] += 1
                why = reasons(r, {"strap", "passthrough", "pin"} if d in part_docs else set())
                if not why:
                    continue
                stats["needs_look"] += 1
                key, frozen = frozen_key(ad, r, v["dir"])
                if frozen:
                    stats["frozen"] += 1
                    stats["frozen_keys"].append((r.get("id"), key))
                    continue
                for w in why:
                    stats["by_reason"][w] = stats["by_reason"].get(w, 0) + 1
                stats["docs"][d] = stats["docs"].get(d, 0) + 1
                queue.append({"id": r.get("id"), "doc": r.get("doc") or d, "kind": r.get("kind") or kind,
                              "p": _pages(r), "pdf": pdf, "src": r.get("src"), "why": why, "ask": ask(r), "key": key})
    queue_pads(ad, queue, stats)
    for q in queue:
        q["priority"] = priority(q["why"])
    queue.sort(key=lambda q: (-q["priority"], q["doc"], (q["p"] or [0])[0], str(q["id"])))
    stats["queued"] = len(queue)
    stats["atlas"] = stamp["id"]
    return queue, stats


def cmd_queue(args) -> int:
    from embarch_atlas.build import resolve_atlas, resolve_atlas_dir
    ad = resolve_atlas_dir(args)
    atlas = resolve_atlas(ad, args.atlas)
    q, st = build_queue(ad, atlas)
    write_jsonl(atlas / "second_look_queue.jsonl", q)
    carried = carry_frozen(ad, atlas, st["frozen_keys"])
    if getattr(args, "used", None):
        log = Path(args.used)
        if not log.is_file():
            print(f"second-look queue: no usage log at {log}", file=sys.stderr)
            return 2
        ids, pages, n = used_counts(log)
        used = rank_used(select(q, getattr(args, "why", None), getattr(args, "doc", None)), ids, pages)
        top = args.top or len(used)
        bs = batches(used, top) if used else []
        uses = {it["id"]: it["uses"] for it in used}
        for b in bs:
            b["uses"] = sum(uses.get(it["id"], 0) for it in b["items"])
        bs.sort(key=lambda b: (-b["uses"], -b["priority"], b["doc"], b["pages"]))
        write_json(atlas / "second_look_batches.json", bs)
        print(f"{len(used)} of {len(q)} queued items were returned by answers in {log} ({n} lookups read); "
              f"the {min(top, len(used))} most used in {len(bs)} page batches -> {atlas / 'second_look_batches.json'}")
        for it in used[:10]:
            print(f"  {it['uses']:4}x {it['id']} ({it['doc']} p{','.join(map(str, it['p'] or []))})")
    elif getattr(args, "diff_from", None):
        prev = resolve_atlas(ad, args.diff_from)
        owed = owed_by(prev)
        if owed is None:
            print(f"second-look queue: {prev.name} has no second_look_queue.jsonl to tell the diff by", file=sys.stderr)
            return 2
        diff, changed = split_diff(select(q, getattr(args, "why", None), getattr(args, "doc", None)), owed)
        bs = batches(diff, args.top or len(diff)) if diff else []
        write_json(atlas / "second_look_batches.json", bs)
        print(f"{len(diff)} items new or changed since {prev.name} ({f'{changed} changed under a new key, ' if changed else ''}"
              f"{len(q) - len(diff)} queued there already), "
              f"{min(args.top or len(diff), len(diff))} in {len(bs)} page batches -> {atlas / 'second_look_batches.json'}")
    elif getattr(args, "top", None):
        bs = batches(select(q, getattr(args, "why", None), getattr(args, "doc", None)), args.top)
        write_json(atlas / "second_look_batches.json", bs)
        print(f"top {min(args.top, len(q))} items in {len(bs)} page batches -> {atlas / 'second_look_batches.json'}")
    pages = {}
    for it in q:
        pages.setdefault(it["doc"], set()).update(it["p"])
    print(f"{st['atlas']}: {st['used_records']} records used, {st['needs_look']} need a second look, "
          f"{st['frozen']} reuse a frozen verdict ({carried} carried into second_look.jsonl), "
          f"{st['queued']} queued -> {atlas / 'second_look_queue.jsonl'}")
    for w, n in sorted(st["by_reason"].items(), key=lambda x: -x[1]):
        print(f"  {n:4} {w}")
    for d, ps in sorted(pages.items()):
        print(f"  {d}: pages {','.join(str(p) for p in sorted(ps))}")
    return 0


def carry_frozen(ad: Path, atlas: Path, frozen: list[tuple]) -> int:
    """Append to this atlas's second_look.jsonl the frozen verdicts its records reuse.

    A frozen verdict is keyed by the record's content, so it holds for every atlas that uses the
    same record; without this a new atlas would skip them in the queue and then report the second
    look as never run. Each carried line is the cache entry as recorded, less its cache version."""
    out_f = atlas / "second_look.jsonl"
    have = {(e.get("id"), e.get("key")) for e in read_jsonl(out_f)} if out_f.is_file() else set()
    rows = []
    for rid, key in frozen:
        if (rid, key) in have:
            continue
        try:
            e = read_json(cache_path(ad, key))
        except (OSError, ValueError):
            continue
        e.pop("version", None)
        rows.append(e)
        have.add((rid, key))
    if rows:
        with open(out_f, "a", encoding="utf-8") as f:
            for e in rows:
                f.write(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n")
    return len(rows)


# ---------------------------------------------------------------- record

def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def validate(v: dict, queued: dict[str, dict]) -> list[str]:
    errs = []
    if not v.get("id"):
        errs.append("missing id")
    elif str(v["id"]) not in queued:
        errs.append(f"id {v['id']!r} is not in second_look_queue.jsonl")
    if v.get("verdict") not in VERDICTS:
        errs.append(f"verdict {v.get('verdict')!r} not one of {VERDICTS}")
    if v.get("reader") != "second-look":
        errs.append("reader must be 'second-look'")
    p = v.get("p")
    if p is not None and not (isinstance(p, int) or (isinstance(p, list) and all(isinstance(x, int) for x in p))):
        errs.append("p must be an int or a list of ints")
    it = queued.get(str(v.get("id")))
    if v.get("verdict") in ("confirmed", "conflict") and it and it.get("src") != "figure" and not v.get("q"):
        errs.append("q (a verbatim quote) is required unless the fact is figure-only or unresolved")
    return errs


def record(ad: Path, atlas: Path, verdicts_path: Path) -> dict:
    from embarch_atlas.join import Docs
    qf = atlas / "second_look_queue.jsonl"
    if not qf.is_file():
        raise SystemExit(f"{qf} missing: run `second-look queue` first")
    queued = {str(q["id"]): q for q in read_jsonl(qf)}
    rows = list(read_jsonl(verdicts_path))
    errors = []
    for i, v in enumerate(rows, 1):
        errors += [f"{verdicts_path}:{i}: {e}" for e in validate(v, queued)]
    if errors:
        raise SystemExit("verdicts rejected, nothing recorded:\n  " + "\n  ".join(errors))
    docs = Docs(ad)
    out_f = atlas / "second_look.jsonl"
    have = {(e.get("id"), e.get("key")) for e in read_jsonl(out_f)} if out_f.is_file() else set()
    added, warnings = [], []
    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for v in rows:
        it = queued[str(v["id"])]
        if (it["id"], it["key"]) in have:
            continue
        ddir = docs.docs.get(it["doc"], {}).get("dir")
        pages = v["p"] if isinstance(v.get("p"), list) else ([v["p"]] if v.get("p") else it["p"])
        q_on_page = None
        if v.get("q") and ddir:
            texts = [t for t in (_page_text(ddir, p) for p in pages) if t]
            if texts:
                q_on_page = _norm_ws(v["q"]) in _norm_ws(" ".join(texts))
                if not q_on_page and it.get("src") != "figure":
                    warnings.append(f"{it['id']}: the second-look quote is not on p{pages} (paraphrase?)")
        first = first_reading(ad, docs, it) or {}
        entry = {**{k: v.get(k) for k in ("id", "verdict", "value", "unit", "cond", "q", "p", "reader", "why")},
                 "doc": it["doc"], "kind": it["kind"], "key": it["key"], "q_on_page": q_on_page, "recorded": now,
                 "first": {k: first.get(k) for k in ("min", "typ", "max", "nom", "unit", "cond", "reset", "value", "text")
                           if first.get(k) is not None}}
        added.append(entry)
        write_json(cache_path(ad, it["key"]), {"kind": "second-look", "version": VERSION, **entry})
    if added:
        with open(out_f, "a", encoding="utf-8") as f:
            for e in added:
                f.write(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n")
    promoted, held = promote_conflicts(docs, added)
    return {"added": len(added), "skipped": len(rows) - len(added), "warnings": warnings,
            "by_verdict": {k: sum(1 for e in added if e["verdict"] == k) for k in VERDICTS},
            "promoted": promoted, "held": held}


def promote_conflicts(docs, added: list[dict]) -> tuple[list[str], list[str]]:
    """Check again each document that just gained a `confirmed` verdict on a conflict record, so
    `doc check`'s own rule (check.new_prov) makes the conflict `llm-verified`. (promoted ids, ids
    still `llm-unverified`: a check of their own fails, or a figure is on one side.)"""
    by_doc: dict[str, list[str]] = {}
    for e in added:
        if e["verdict"] == "confirmed" and e["kind"] == "conflict":
            by_doc.setdefault(e["doc"], []).append(str(e["id"]))
    promoted, held = [], []
    if not by_doc:
        return promoted, held
    from embarch_atlas import check
    for d, ids in sorted(by_doc.items()):
        ddir = docs.docs.get(d, {}).get("dir")
        prov = {}
        if ddir is not None and (ddir / "doc.json").is_file():
            prov = {x["id"]: x["prov"] for x in check.run_check(ddir)["records"]}
        for i in ids:
            (promoted if prov.get(i) == "llm-verified" else held).append(i)
    return promoted, held


# ---------------------------------------------------------------- blind readers

READER_RULES = """You are a second, independent reader of a hardware datasheet. You have NOT seen anyone
else's reading and must not guess what it was. For each item, open the page(s) with the Read
tool (`pages=`), find the fact, and report what the page itself shows. Copy numbers and units
exactly as printed. If the page does not show the fact, say so (found: false): never infer,
never compute, never use outside knowledge. Quote the text you read verbatim (the line with the
values for a table row).

Return JSON Lines, one object per item:
{"id": "<item id>", "reader": "second-look", "found": true|false, "p": <page>,
 "q": "<verbatim text>", "values": {...}, "claim": "supports"|"contradicts"|"not-found"}
values by kind: limit/timing {"min","typ","max","nom","unit","cond"}; strap {"value","condition"} (condition: only the pin state, e.g. GND, VDD, SDA, floating, or fixed; no commentary);
pin {"name","dir","type","active","io","flow"} (dir: in/out/io/supply/ground/nc; type: od, pp, analog, supply,
or "unstated"; an overlined name gets a -bar suffix; flow only when asked: source (delivers power to a rail
other parts use: a regulator or switch output), sink (draws power: a supply or switch input), bidir (either
way by mode), sense (only measures a rail), local (a node of the part's own: a switching node, a bootstrap,
an internal regulator output that only takes a bypass capacitor), or "unstated"); field {"bits":[hi,lo],"reset","access"};
register {"addr","width","reset","access"}; figure {"numbers":[every number on it with its unit]};
bus {"byte_order": "lsb-first"|"msb-first"|"unstated", "reg_addr_bytes", "windows": [{"from","to","addr"}]}
(addr as a 7-bit hex address; when the part answers at more than one bus address, one window per register
range with the address that serves it, every range included; else no windows);
pad {"net"} (a pin on a schematic sheet: follow the wire from that pin and copy the net name printed on it, letter for
letter; null when the wire carries no printed name; a pin's own name inside the symbol is not a net name).
"claim" is only for quirk, rule and conflict items: does the page support or contradict the statement?
For a conflict item, "supports" means the passages really disagree; passages that differ only in
wording, or that speak of different conditions, "contradict" it."""


def reader_prompt(batch: dict) -> str:
    lines = [READER_RULES, "", f"Document: {batch.get('pdf')}", f"Pages: {batch.get('pages')}", "", "Items:"]
    for it in batch["items"]:
        lines.append(f"- id {it['id']}: {it['ask']}")
    return "\n".join(lines) + "\n"


def cmd_prompt(args) -> int:
    from embarch_atlas.build import resolve_atlas, resolve_atlas_dir
    ad = resolve_atlas_dir(args)
    atlas = resolve_atlas(ad, args.atlas)
    bs = read_json(atlas / "second_look_batches.json")
    if not 0 <= args.batch < len(bs):
        raise SystemExit(f"batch {args.batch} out of range 0..{len(bs) - 1}")
    print(reader_prompt(bs[args.batch]), end="")
    return 0


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("−", "-").replace(",", "")
    m = re.fullmatch(r"[+]?(-?\d+(?:\.\d+)?)(?:e(-?\d+))?", s, re.I)
    if m:
        return float(m[1]) * (10 ** int(m[2]) if m[2] else 1)
    m = re.fullmatch(r"0x([0-9a-f]+)|([0-9a-f]+)h|0b([01]+)|([01]+)b", s, re.I)
    if m:
        return float(int(m[1] or m[2], 16) if (m[1] or m[2]) else int(m[3] or m[4], 2))
    return None


def _unit(u) -> str:
    u = (u or "").strip()
    for k, alts in UNIT_ALIASES.items():
        for a in alts:
            u = u.replace(a, k)
    return u.replace(" ", "")


def _addr(v):
    s = str(v or "").strip()
    m = re.search(r"0b([01]+)|\b([01]{7,8})b?\b", s)
    if m:  # binary as printed in address tables (7 or 8 bits)
        return int(m[1] or m[2], 2)
    m = re.search(r"0x([0-9a-f]+)|\b([0-9a-f]+)h\b", s, re.I)
    return int(m[1] or m[2], 16) if m else _num(v)


def bus_windows(ws) -> list[tuple]:
    """(from, to, addr) per window, sorted, with adjacent ranges at one address merged: a table that
    splits one address's range by protocol (SMBus, then I2C) states the same mapping."""
    rows = sorted((_addr(w.get("from")), _addr(w.get("to")), _addr(w.get("addr"))) for w in ws or [])
    out: list[list] = []
    for f, to, a in rows:
        if out and a == out[-1][2] and None not in (f, out[-1][1]) and f == out[-1][1] + 1:
            out[-1][1] = to
        else:
            out.append([f, to, a])
    return [tuple(x) for x in out]


def _same_address(a: int, b: int) -> bool:
    """Equal, or one is the 8-bit (shifted) form of the other's 7-bit address."""
    return a == b or a == b << 1 or b == a << 1 or (a | 1) == (b << 1 | 1) or (b | 1) == (a << 1 | 1)


STOP = {"the", "and", "for", "with", "when", "to", "of", "a", "an", "is", "in", "on", "or", "by", "as"}


UNITS = ("V", "mV", "µV", "uV", "kV", "A", "mA", "µA", "uA", "nA", "W", "mW", "µW", "Ω", "kΩ", "MΩ", "mΩ",
         "ohm", "ohms", "kohm", "mohm", "Hz", "kHz", "MHz", "GHz", "s", "ms", "µs", "us", "ns", "°C", "C", "%",
         "F", "mF", "µF", "uF", "nF", "pF", "H", "mH", "µH", "uH", "nH", "dB", "ppm", "oz", "bit", "bits", "B",
         "V/µs", "V/us", "A/µs", "mV/°C", "°C/W")
_UNIT_RE = "|".join(sorted((re.escape(u) for u in UNITS), key=len, reverse=True))
_QTY = re.compile(r"(?<![A-Za-z0-9.])(-?\d+(?:\.\d+)?)\s*(" + _UNIT_RE + r")(?![A-Za-z0-9])")


def _quantities(s: str) -> set[tuple[float, str]]:
    """Number + unit pairs (a known unit, standing alone): `200 Ω`, `35ms`, `-40 °C`."""
    s = str(s or "").replace("μ", "µ").replace("Ohm", "Ω").replace("ohm", "Ω")
    return {(float(m[1]), _unit(m[2]).lower()) for m in _QTY.finditer(s)}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", re.sub(r"[-_]", " ", str(s or "").lower())) if w not in STOP}


def text_value_verdict(first: str, second: str) -> tuple[str, str]:
    """A printed mode or setting read twice. Quantities (number + unit) decide when both have
    them; otherwise the second reader's words must mostly appear in the first reading.
    Ambiguous overlap is `unresolved`, never `conflict`: two readers answering different
    aspects of one row is not a disagreement."""
    if not second:
        return "unresolved", "no second value"
    qf, qs = _quantities(first), _quantities(second)
    if qf and qs:
        if qs <= qf or qf <= qs:
            return "confirmed", "same quantities"
        return "conflict", "quantities differ"
    ws, wf = _words(second), _words(first)
    if not ws:
        a, b = re.sub(r"\W", "", str(first).lower()), re.sub(r"\W", "", str(second).lower())
        if b and (a == b or a.startswith(b)):
            return "confirmed", "same text"
        ta, tb = re.findall(r"[a-z0-9]+", str(first).lower()), re.findall(r"[a-z0-9]+", str(second).lower())
        if ta and tb and ta[0] != tb[0] and re.search(r"\d", ta[0]) and re.search(r"\d", tb[0]):
            return "conflict", "different codes"  # "2S" vs "3S"
        return "unresolved", "nothing comparable"
    r = len(ws & wf) / len(ws)
    if r >= 2 / 3:
        return "confirmed", f"{r:.0%} word overlap"
    if r <= 1 / 3 and not (qf & qs):
        return "conflict", f"{r:.0%} word overlap"
    return "unresolved", f"{r:.0%} word overlap"


def pin_name_norm(s) -> str:
    """Pin names with the overline spelled one way: combining U+0305, `-bar`, `_N`/`#` suffixes."""
    from embarch_atlas.join import pin_norm
    s = str(s or "")
    bar = "\u0305" in s or re.search(r"(-|_)?bar$|#$", s, re.I) is not None
    s = re.sub(r"\u0305", "", s)
    s = re.sub(r"(-|_)?bar$|#$", "", s, flags=re.I)
    return (pin_norm(s) + ("~" if bar else "")) if s else ""


def dir_class(s):
    s = str(s or "").strip().lower()
    if not s:
        return None
    if s in ("power", "supply", "ground", "gnd", "pwr", "p", "g"):
        return "power"
    if s in ("in", "i", "input"):
        return "in"
    if s in ("out", "o", "output"):
        return "out"
    if s in ("io", "i/o", "inout", "bidir", "bidirectional"):
        return "io"
    if s in ("nc", "n/c", "none"):
        return "nc"
    return s


def is_od(s):
    s = str(s or "").strip().lower()
    if not s or s in ("digital", "logic", "unknown", "unstated"):
        return None  # the reader's "not stated"
    return s in ("od", "open-drain", "open drain", "opendrain")


PM = re.compile(r"^\s*[±\u00b1]\s*([0-9]+(?:\.[0-9]+)?)\s*$")


def expand_pm(vals: dict, first: dict) -> dict:
    """A reader's `±X` in a single Value column (put under nom, typ, min or max) is `min: -X, max: X`,
    the procedure's form, unless the first pass kept that column's `±X` as printed text (a TYP ±X)."""
    out = dict(vals)
    for f in ("nom", "typ", "min", "max"):
        m = PM.match(str(vals.get(f) or ""))
        if not m or (isinstance(first.get(f), str) and PM.match(first[f])):
            continue
        x = float(m.group(1))
        out[f] = None
        if out.get("min") in (None, "") or out.get("min") == vals.get(f):
            out["min"] = -x
        if out.get("max") in (None, "") or out.get("max") == vals.get(f):
            out["max"] = x
    return out


PAIR = re.compile(r"^\s*([-\u2212]?[0-9]+(?:\.[0-9]+)?)\s*/\s*([-\u2212]?[0-9]+(?:\.[0-9]+)?|[A-Za-z]+)\s*(?:\(\d+\))?\s*$")


def expand_pair(vals: dict, first: dict) -> dict:
    """A reader's one-cell pair `A / B` (a table printing a negative / positive limit in one Max cell,
    `-5 / NA`) is `min: A, max: B`, the form the first pass stores it in, when the first pass has both."""
    if first.get("min") is None or first.get("max") is None:
        return vals
    out = dict(vals)
    for f in ("max", "nom", "typ", "min"):
        m = PAIR.match(str(vals.get(f) or "").replace("\u2212", "-"))
        if not m:
            continue
        lo, hi = m.group(1), m.group(2)
        out[f] = None
        out["min"] = float(lo)
        out["max"] = float(hi) if re.fullmatch(r"-?[0-9.]+", hi) else hi
        break
    return out


def _condition(first, second, name: str, diffs: list, soft: list) -> None:
    """The condition a value holds under, compared by meaning (`text_value_verdict`). A reader that
    states none says nothing, and stays silent. A condition that reads as another one is a conflict
    only when its words and quantities clearly differ; an ambiguous overlap is unresolved."""
    if not str(first or "").strip() or not str(second or "").strip():
        return
    v, why = text_value_verdict(str(first), str(second))
    if v == "conflict":
        diffs.append(f"{name}: first {first!r} vs second {second!r} ({why})")
    elif v == "unresolved":
        soft.append(f"{name}: first {first!r} vs second {second!r} ({why})")


_PIN_STATES = {"fixed": {"fixed"}, "gnd": {"gnd", "ground", "vss", "low"},
               "vdd": {"vdd", "vcc", "vin", "supply", "high"}, "sda": {"sda"}, "scl": {"scl"},
               "float": {"float", "floating", "open", "unconnected", "nc"}}


_HIZ = re.compile(r"\b(?:high|hi)[\s_-]*(?:impedance|z)\b")
_OPEN_OUTPUT = re.compile(r"\bopen[\s_-]*(?:drain|collector|emitter)\b")
_NEGATED = re.compile(r"\b(?:not|no|never|isn't|is not)\s+(?:be\s+|left\s+|tied\s+|driven\s+)*[a-z0-9]+")


def pin_states(s) -> set[str]:
    """The pin states a strap condition names (`fixed`, `gnd`, `vdd`, `sda`, `scl`, `float`). A
    condition that says the address is fixed names only that, whatever else it remarks on.
    High-impedance, hi-z and high-Z name `float`; open-drain names nothing; a negated word is dropped."""
    text = str(s or "").lower()
    text = _HIZ.sub(" floating ", text)       # high-impedance is a floating pin, not VDD
    text = _OPEN_OUTPUT.sub(" ", text)        # an output type, not a pin state
    text = _NEGATED.sub(" ", text)            # "not floating" is not floating
    toks = set(re.findall(r"[a-z0-9]+", text))
    found = {k for k, words in _PIN_STATES.items() if toks & words}
    return {"fixed"} if "fixed" in found else found


def _strap_condition(first, second, diffs: list, soft: list, address: bool) -> None:
    """A strap's condition: the pin state it names, not its wording. Both naming a state: the same
    one matches and another is a conflict. When either names none, an address strap whose value
    agrees is only 'wording differs' (unresolved, never a conflict); a mode strap keeps the
    word-overlap rule."""
    if not str(first or "").strip() or not str(second or "").strip():
        return
    a, b = pin_states(first), pin_states(second)
    if a and b:
        if not a & b:
            diffs.append(f"condition: first {first!r} vs second {second!r} (different pin state)")
        return
    if not address:
        _condition(first, second, "condition", diffs, soft)
        return
    tmp: list = []
    _condition(first, second, "condition", tmp, tmp)
    if tmp:
        soft.append("values agree, wording differs: " + tmp[0])


def compare_pad(first: dict, reading: dict) -> tuple[str, list[str]]:
    """The net read off the sheet against the pad's net. Only the exact name confirms it; a name that differs in
    spelling alone settles nothing."""
    net, read = str(first.get("value") or "").strip(), str((reading.get("values") or {}).get("net") or "").strip()
    pages = reading["p"] if isinstance(reading.get("p"), list) else [reading.get("p")]
    if not net:
        return "unresolved", ["the netlist or the drawing changed since the pad was queued, or the netlist names no net for it"]
    if not read:
        return "unresolved", ["the second reader found no net name printed on the wire"]
    if not pages or not all(type(p) is int and p in first["p"] for p in pages):
        return "unresolved", [f"read on page {reading.get('p')}, but the part is drawn on {first['p']}"]
    if read == net:
        return "confirmed", []
    letters = lambda s: re.sub(r"[\W_]+", "", s).lower()   # noqa: E731
    if letters(read) == letters(net) and read != first.get("outline_net"):
        return "unresolved", [f"the netlist holds {net!r}, the second reader spells it {read!r}"]
    return "conflict", [f"the drawing disagrees: the netlist holds {net!r}, the second reader sees {read!r} on the wire"]


def compare_one(first: dict, reading: dict) -> tuple[str, list[str]]:
    """confirmed / conflict / unresolved, and why. Deterministic: no judgment here."""
    if not reading.get("found", True):
        return "unresolved", ["the second reader did not find it on the page"]
    k = first.get("kind")
    if k == padlook.KIND:
        return compare_pad(first, reading)
    vals = reading.get("values") or {}
    diffs, soft = [], []
    if k in ("quirk", "rule", "conflict"):
        c = reading.get("claim")
        if c == "supports":
            return "confirmed", []
        if c == "contradicts":
            return "conflict", ["the page contradicts the statement"]
        return "unresolved", ["no supports/contradicts claim"]
    if k in ("limit", "timing"):
        vals = expand_pair(expand_pm(vals, first), first)
        for f in ("min", "nom", "typ", "max"):
            a, b = _num(first.get(f)), _num(vals.get(f))
            if a is None and b is None:
                continue
            if isinstance(first.get(f), str) and a is None:
                continue  # an expression kept as text: not compared
            if a is None or b is None or abs(a - b) > 1e-9 * max(1.0, abs(a)):
                diffs.append(f"{f}: first {first.get(f)!r} vs second {vals.get(f)!r}")
        if first.get("unit") and vals.get("unit") and _unit(first["unit"]) != _unit(vals["unit"]):
            diffs.append(f"unit: first {first['unit']!r} vs second {vals['unit']!r}")
        _condition(first.get("cond"), vals.get("cond"), "cond", diffs, soft)
    elif k == "strap":
        fv, sv = first.get("value"), vals.get("value")
        a, b = _addr(fv), _addr(sv)
        if a is not None and b is not None:
            if not _same_address(a, b):
                diffs.append(f"value: first {fv!r} vs second {sv!r}")
            _strap_condition(first.get("condition"), vals.get("condition"), diffs, soft, address=True)
        else:  # a mode strap ("2S", "2.2 µH ..."): compare meaning, not wording
            v, why = text_value_verdict(fv, sv)
            if v != "confirmed":
                return v, [f"value: first {fv!r} vs second {sv!r} ({why})"]
            _strap_condition(first.get("condition"), vals.get("condition"), diffs, soft, address=False)
    elif k == "pin":
        # Compare what the join reads: the name (overline included), the direction class, whether
        # the output is open-drain, and the active level. Free-form type words (analog, logic,
        # supply) are vocabulary, not facts the join depends on.
        a, b = pin_name_norm(first.get("name")), pin_name_norm(vals.get("name"))
        if a and b and a != b:
            diffs.append(f"name: first {first.get('name')!r} vs second {vals.get('name')!r}")
        a, b = dir_class(first.get("dir")), dir_class(vals.get("dir"))
        if a and b and a != b:
            msg = f"dir: first {first.get('dir')!r} vs second {vals.get('dir')!r}"
            if "power" in (a, b) and {a, b} - {"power"} <= {"in", "out", "io"}:
                soft.append(msg + " (a power-path pin: the direction class is ambiguous)")
            else:
                diffs.append(msg)
        a, b = is_od(first.get("type")), is_od(vals.get("type"))
        if a is not None and b is not None and a != b:
            diffs.append(f"open-drain: first {first.get('type')!r} vs second {vals.get('type')!r}")
        a, b = str(first.get("active") or "").lower(), str(vals.get("active") or "").lower()
        if a and b and a != b:
            diffs.append(f"active: first {first.get('active')!r} vs second {vals.get('active')!r}")
        fl = lambda x: {"bidirectional": "bidir", "input": "sink", "output": "source"}.get(
            str(x or "").strip().lower(), str(x or "").strip().lower())
        a, b = fl(first.get("flow")), fl(vals.get("flow"))
        if a and b and b != "unstated" and a != b:
            diffs.append(f"flow: first {first.get('flow')!r} vs second {vals.get('flow')!r}")
        elif a and b == "unstated":
            soft.append(f"flow: first {first.get('flow')!r}, the second reader found it unstated")
        squash = lambda x: re.sub(r"[\s,]+", "", str(x or "")).upper()
        if first.get("io") and vals.get("io") and squash(first["io"]) != squash(vals["io"]):
            diffs.append(f"io: first {first['io']!r} vs second {vals['io']!r}")
    elif k in ("field", "register"):
        if k == "field" and first.get("bits") and vals.get("bits") and sorted(first["bits"]) != sorted(vals["bits"]):
            diffs.append(f"bits: first {first['bits']} vs second {vals['bits']}")
        if k == "register" and first.get("addr") is not None and vals.get("addr") is not None \
                and _addr(first["addr"]) != _addr(vals["addr"]):
            diffs.append(f"addr: first {first['addr']!r} vs second {vals['addr']!r}")
        if k == "register":
            a, b = _num(first.get("width")), _num(vals.get("width"))
            if a is not None and b is not None and a != b:
                diffs.append(f"width: first {first.get('width')!r} vs second {vals.get('width')!r}")
        a, b = _num(first.get("reset")), _num(vals.get("reset"))
        if a is not None and b is not None and a != b:
            diffs.append(f"reset: first {first.get('reset')!r} vs second {vals.get('reset')!r}")
        acc = lambda x: re.sub(r"[^a-z0-9]", "", str(x or "").lower()).replace("rw", "rw")
        if first.get("access") and vals.get("access") and acc(first["access"]) != acc(vals["access"]):
            diffs.append(f"access: first {first['access']!r} vs second {vals['access']!r}")
    elif k == "bus":
        a, b = str(first.get("byte_order") or ""), str(vals.get("byte_order") or "")
        if b == "unstated" or not b:
            soft.append(f"byte_order: first {a!r}, the second reader found it unstated")
        elif a != b:
            diffs.append(f"byte_order: first {a!r} vs second {b!r}")
        if first.get("reg_addr_bytes") is not None and vals.get("reg_addr_bytes") is not None \
                and _num(first["reg_addr_bytes"]) != _num(vals["reg_addr_bytes"]):
            diffs.append(f"reg_addr_bytes: first {first['reg_addr_bytes']!r} vs second {vals['reg_addr_bytes']!r}")
        fw, sw = bus_windows(first.get("windows")), bus_windows(vals.get("windows"))
        if len(fw) != len(sw) or any(a[:2] != b[:2] or None in (a[2], b[2]) or not _same_address(a[2], b[2])
                                     for a, b in zip(fw, sw)):
            diffs.append(f"windows: first {first.get('windows')} vs second {vals.get('windows')}")
    elif k == "figure":
        # Only quantities with a unit are figure facts; bare numbers in a description are mostly
        # figure, table, pin or part numbers. Axis ticks and labels are read exactly, so overlap
        # decides: most of the first reading's quantities seen again -> confirmed, few -> conflict.
        firsts = {q for q in _quantities(first.get("what") or "") if q[1]}
        seconds = set()
        for x in vals.get("numbers") or []:
            seconds |= {q for q in _quantities(str(x)) if q[1]}
        if not firsts:
            return "unresolved", ["the first reading states no quantity with a unit to compare"]
        seen = len(firsts & seconds) / len(firsts)
        missing = sorted(f"{v:g} {u}" for v, u in firsts - seconds)
        if seen >= 2 / 3:
            return "confirmed", []
        if seen == 0:
            diffs.append(f"{seen:.0%} of the first reading's quantities seen again; missing {missing[:10]}")
        else:
            soft.append(f"{seen:.0%} of the first reading's quantities seen again; missing {missing[:10]}")
    else:
        return "unresolved", [f"kind {k} has no deterministic comparison"]
    if diffs:
        return "conflict", diffs + soft
    return ("unresolved", soft) if soft else ("confirmed", [])


def first_reading(ad: Path, docs, it: dict) -> dict | None:
    if it["kind"] == padlook.KIND:
        return pad_record(ad, it)
    return next((r for r in docs.docs.get(it["doc"], {}).get("records", {}).get(it["kind"], []) if r.get("id") == it["id"]), None)


def compare(ad: Path, atlas: Path, readings_path: Path) -> list[dict]:
    from embarch_atlas.join import Docs
    queued = {str(q["id"]): q for q in read_jsonl(atlas / "second_look_queue.jsonl")}
    docs = Docs(ad)
    out = []
    for rd in read_jsonl(readings_path):
        it = queued.get(str(rd.get("id")))
        if not it:
            continue
        first = first_reading(ad, docs, it) or {"kind": it["kind"]}
        verdict, why = compare_one(first, rd)
        vals = rd.get("values") or {}
        value = next((vals.get(f) for f in ("net", "value", "typ", "max", "min", "reset") if vals.get(f) is not None), None)
        out.append({"id": it["id"], "verdict": verdict, "reader": "second-look", "p": rd.get("p"), "q": rd.get("q"),
                    "value": value, "unit": vals.get("unit"), "cond": vals.get("cond"), "why": why})
    return out


def cmd_compare(args) -> int:
    from embarch_atlas.build import resolve_atlas, resolve_atlas_dir
    ad = resolve_atlas_dir(args)
    atlas = resolve_atlas(ad, args.atlas)
    rows = compare(ad, atlas, Path(args.readings))
    write_jsonl(Path(args.out), rows)
    n = {v: sum(1 for r in rows if r["verdict"] == v) for v in VERDICTS}
    print(f"{len(rows)} readings compared: {n} -> {args.out}")
    for r in rows:
        if r["verdict"] == "conflict":
            print(f"  conflict {r['id']}: {'; '.join(r['why'])}")
    return 0


def cmd_record(args) -> int:
    from embarch_atlas.build import resolve_atlas, resolve_atlas_dir
    ad = resolve_atlas_dir(args)
    atlas = resolve_atlas(ad, args.atlas)
    res = record(ad, atlas, Path(args.verdicts))
    print(f"recorded {res['added']} verdicts ({res['by_verdict']}), {res['skipped']} already recorded -> {atlas / 'second_look.jsonl'}")
    if res["promoted"]:
        print(f"  {len(res['promoted'])} confirmed conflicts are now llm-verified (doc check ran again on their "
              f"documents): {', '.join(res['promoted'][:8])}" + (" ..." if len(res["promoted"]) > 8 else ""))
    if res["held"]:
        print(f"  {len(res['held'])} confirmed conflicts stay llm-unverified (a check of their own fails, or a figure "
              f"is on one side; see the document's checks.json): {', '.join(res['held'][:8])}"
              + (" ..." if len(res["held"]) > 8 else ""))
    for w in res["warnings"]:
        print(f"  warning: {w}", file=sys.stderr)
    return 0


def register(sub, groups) -> None:
    from embarch_atlas.common import verb_group
    g = verb_group(sub, groups, "second-look", "facts this atlas uses that need a second look; record verdicts")
    p = g.add_parser("queue", help="write second_look_queue.jsonl, ranked (skips frozen verdicts)")
    p.add_argument("atlas")
    p.add_argument("--top", type=int, help="also group the N highest-priority items into page batches "
                                           "(second_look_batches.json), one fresh subagent per batch")
    how = p.add_mutually_exclusive_group()
    how.add_argument("--diff-from", metavar="ATLAS", help="batch only the items that atlas's queue did not hold "
                                                          "(new or changed facts), as `update` does; --top caps them")
    how.add_argument("--used", metavar="LOG", help="batch only the items sessions' answers returned (find_fact, "
                                                   "register, part_card lines of the usage log, <atlas dir>/usage.jsonl), "
                                                   "most used first; --top caps them")
    p.add_argument("--why", help="with --top, --diff-from or --used: only items whose reasons contain one of these "
                                 "(comma-separated, e.g. llm-unverified,unit)")
    p.add_argument("--doc", help="with --top, --diff-from or --used: only these doc ids (comma-separated)")
    p.set_defaults(func=cmd_queue)
    p = g.add_parser("prompt", help="print the blind reader's instructions for one page batch")
    p.add_argument("atlas")
    p.add_argument("batch", type=int)
    p.set_defaults(func=cmd_prompt)
    p = g.add_parser("compare", help="readings.jsonl from blind readers -> verdicts.jsonl (deterministic)")
    p.add_argument("atlas")
    p.add_argument("readings")
    p.add_argument("-o", "--out", required=True)
    p.set_defaults(func=cmd_compare)
    p = g.add_parser("record", help="validate verdicts.jsonl, append to second_look.jsonl and freeze in cache/llm/; "
                                    "doc check runs again on a document whose conflict was confirmed")
    p.add_argument("atlas")
    p.add_argument("verdicts")
    p.set_defaults(func=cmd_record)
