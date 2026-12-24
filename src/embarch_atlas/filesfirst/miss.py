from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
from pathlib import Path

from . import render as rd

SERVER = "embarch-atlas"
SHOWN = 8
WORD = re.compile(r"[A-Za-z0-9_.+$@-]+")
INSTRUCTIONS = ("This repository's hardware atlas is a folder of text files, one a thing, written from the fact store for the "
                "checkout in front of you; the map in your prompt says where it is and how a line reads. Read and search it "
                "with your own tools. A line's prov is the label of an answer resting on it; an answer resting on more than "
                "the lines you read is llm-unverified. When the files do not hold what you need, call miss before you answer.")
DESCRIPTION = ("Log something you looked for in the atlas files and did not find, and get the files nearest to it. "
               "Call it when a search of the files finds nothing or the lines found do not answer. `what` names what you "
               "looked for in a few words (a part, a net, a pin, a value, a register); `tried` the searches you made. The "
               "answer lists the nearest INDEX.txt lines; if none holds it, the atlas does not cover it: say so.")


def split_word(word: str) -> list[str]:
    low = word.lower()
    return [p for p in re.split(r"[_.\-]", low) if len(p) > 1 and p != low]


def words(text: str) -> list[str]:
    out = []
    for w in WORD.findall(text or ""):
        out.append(w.lower())
        out += split_word(w)
    return list(dict.fromkeys(x for x in out if len(x) > 1))


def nearest(folder: Path, what: str, shown: int = SHOWN) -> list[str]:
    index = Path(folder) / rd.INDEX
    if not index.is_file():
        return []
    asked = [w.lower() for w in dict.fromkeys(WORD.findall(what or "")) if len(w) > 1]
    if not asked:
        return []
    rows = index.read_text(encoding=rd.UTF8).splitlines()
    tokens = [set(words(r)) for r in rows]
    forms = {w: [w, *split_word(w)] for w in asked}
    df = {f: sum(1 for t in tokens if f in t) for fs in forms.values() for f in fs}
    weight = {f: math.log((len(rows) + 1) / (n + 1)) + 1 for f, n in df.items()}
    ranked = []
    for row, have in zip(rows, tokens):
        s = 0.0
        for w, fs in forms.items():
            if w in have:
                s += weight[w]
            else:
                s += max((weight[p] / 2 for p in fs[1:] if p in have), default=0.0)
        if s > 0:
            ranked.append((-s, len(row), row))
    return [r for _, _, r in sorted(ranked)[:shown]]


def log_miss(log: Path, what: str, tried: str, found: list[str]) -> None:
    row = {"what": what, "tried": tried, "nearest": [r.split(" | ")[0] for r in found],
           "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding=rd.UTF8) as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def answer(folder: Path, log: Path, what: str, tried: str = "") -> str:
    found = nearest(folder, what)
    log_miss(log, what, tried, found)
    out = [f"logged: {what}"]
    if found:
        out.append("nearest files (path | thing | names):")
        out += found
        out.append("end: not covered unless one of these files holds it; read it before you answer")
    else:
        out.append("no file names any of these words")
        out.append(f"end: not covered: the atlas holds nothing on {what!r}; say so, and label anything you add llm-unverified")
    return "\n".join(out)


def build_server(folder: Path, log: Path):
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    server = MCPServer(name=SERVER, instructions=INSTRUCTIONS)

    @server.tool(description=DESCRIPTION, annotations=ToolAnnotations(read_only_hint=False))
    def miss(what: str, tried: str = "") -> str:
        return answer(folder, log, what, tried)

    return server


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.filesfirst.miss",
                                 description="the files-first atlas's one tool, miss, as an MCP server over stdio")
    ap.add_argument("--files", type=Path, required=True, help="the rendered folder")
    ap.add_argument("--log", type=Path, required=True, help="the miss log, one JSON line a miss")
    a = ap.parse_args(argv)
    build_server(a.files, a.log).run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
