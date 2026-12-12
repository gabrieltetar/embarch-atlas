from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path

from . import common

FILE = "gaps.jsonl"
TYPES = ("name-not-resolved", "missing-record", "no-path", "layer-not-loaded", "outside")
PARTIAL = re.compile(r"(?m)^\s*(.*?(no regulator found upstream|reaches no MCU pin|no part or bus identity found|"
                     r"no peripheral instance or register map found|no fitted part or configured value to compare|"
                     r"requires nothing the devicetree names|no configured value|no code binds or names it|no relation to follow|"
                     r"no supply pin found|no interrupt or alert pin by name).*)$")
NOT_FOUND = re.compile(r"(?i)\b(not found|names nothing|is not a symbol|no node, label|no such|matches no|not in this atlas)\b")
MISSING_RECORD = re.compile(r"(?i)\b(no records?|no facts?|not distilled|no document|has no kconfig\.json|has no dt\.json)\b")


def path(atlas_dir: Path) -> Path:
    return Path(atlas_dir) / FILE


def log(atlas_dir: Path, tool: str, query: str, kind: str, why: str) -> None:
    now = time.time()
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "at": now, "tool": tool, "query": query,
           "type": kind, "why": why[:300]}
    try:
        with open(path(atlas_dir), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


WALK_ASKED = ("about", "trace")
WALK_START = re.compile(r"(?m)^walk \S+ from ")


def own_answer(out: str, tool: str) -> str:
    if tool in WALK_ASKED:
        return out
    m = WALK_START.search(out)
    return out[: m.start()] if m else out


def end_state(out: str, tool: str = "about") -> tuple[str, str | None, str | None]:
    out = own_answer(out, tool)
    if out.startswith("src: none"):
        body = out.split("\n\n", 1)[-1].strip().splitlines()[0] if "\n\n" in out else out
        kind = "missing-record" if MISSING_RECORD.search(out) else ("name-not-resolved" if NOT_FOUND.search(out) else "outside")
        return "not covered", kind, body[:200]
    first_body = out.split("\n\n", 1)[1].strip().splitlines()[0] if "\n\n" in out and out.split("\n\n", 1)[1].strip() else ""
    if NOT_FOUND.search(first_body) and len(out.split("\n\n", 1)[1].strip().splitlines()) <= 2:
        return "not covered", "name-not-resolved", first_body[:200]
    m = PARTIAL.search(out)
    if m:
        return "answered in part", "no-path", m.group(1).strip()[:200]
    return "answered", None, None


def mark(atlas_dir: Path, tool: str, query: str, out: str) -> str:
    state, kind, why = end_state(out, tool)
    if state == "answered":
        return out
    log(atlas_dir, tool, query, kind or "outside", why or "")
    tail = f"end: {state}" + (f" ({why})" if why else "") + " · logged as a coverage gap"
    return out.rstrip("\n") + "\n" + tail + "\n"


def read(atlas_dir: Path) -> list[dict]:
    p = path(atlas_dir)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def ranked(atlas_dir: Path) -> list[tuple[int, str, str, str]]:
    c = Counter((g.get("type", ""), g.get("tool", ""), re.sub(r"\s+", " ", str(g.get("query", "")).lower()).strip())
                for g in read(atlas_dir))
    return [(n, k, t, q) for (k, t, q), n in c.most_common()]


def cmd_gaps(args) -> int:
    ad = common.atlas_dir(args.atlas_dir)
    rows = ranked(ad)
    if not rows:
        print("no coverage gap logged")
        return 0
    for n, kind, tool, q in rows[: args.limit]:
        print(f"{n:4d}  {kind:18s} {tool:12s} {q}")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("gaps", help="coverage gaps the lookups logged, most recurrent first")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(func=cmd_gaps)
