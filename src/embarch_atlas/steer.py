from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

BOUNDARY = "boundary.json"
SESSIONS = "hook"
USAGE = "usage.jsonl"
DENIED = "embarch-atlas: denied once"
READ_TOOLS = ("Read", "Grep", "Glob", "Bash")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
ATLAS_PREFIX = "mcp__embarch-atlas__"
RECENT = 6
HASH_LIMIT = 8 << 20
READERS = re.compile(r"^(cat|head|tail|sed|awk|grep|egrep|fgrep|rg|less|more|strings|xxd|od|nl|cut|sort|uniq|wc|diff|python3?|"
                     r"pdftotext|pdftoppm|pdfinfo|mutool|jq|yq)$")
GIT_READS = ("show", "diff", "log", "grep", "blame", "cat-file")
SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "\n"}
DT_EXT = (".dts", ".dtsi", ".overlay")
DOC_EXT = (".pdf",)
REDIRECT = {
    "devicetree": "`dt_node <node>` gives a node's properties, the file and line that set each one, and whether an edit "
                  "changed it",
    "kconfig": "`config <SYMBOL>` gives a symbol's value, where it is assigned and whether an edit changed it",
    "document": "`part_card <part>`, `find_fact <words>` or `doc_section <doc> <section>` give the document's facts with "
                "their page",
    "internal": "`dt_node <node>` and `config <SYMBOL>` answer from this build, and from the newest build of the working tree "
                "the atlas has loaded, with what an uncommitted edit changed",
}


def blob(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def generate(ad: Path, atlas: Path, fw: Path) -> dict:
    from . import usedfiles as UF
    files: dict[str, str] = {}
    for r in UF.read(atlas / UF.FW_FILE):
        if r.get("project") != UF.FW_PROJECT:
            continue
        kind = {"dts": "devicetree", "conf": "kconfig", "kconfig": "kconfig"}.get(r.get("role"), "code")
        if files.get(r["path"]) not in ("devicetree", "kconfig"):
            files[r["path"]] = kind
    docs = []
    for d in sorted((ad / "docs").glob("*/doc.json")):
        try:
            meta = json.loads(d.read_text())
        except (OSError, ValueError):
            continue
        if meta.get("file"):
            docs.append(str(meta["file"]))
    for nl in sorted((ad / "boards").glob("*/netlist.json")):
        try:
            src = (json.loads(nl.read_text()).get("source") or {}).get("file")
        except (OSError, ValueError):
            src = None
        if src:
            docs.append(str(src))
    internal, sizes = {}, set()
    bdir = atlas / "build"
    for name in (".config", "zephyr.dts", "compile_commands.json"):
        p = bdir / name
        if p.is_file() and p.stat().st_size <= HASH_LIMIT:
            internal[blob(p.read_bytes())] = name
            sizes.add(p.stat().st_size)
    stamp = {}
    try:
        stamp = json.loads((atlas / "atlas.json").read_text())
    except (OSError, ValueError):
        pass
    dirs = []
    d = (stamp.get("build") or {}).get("dir")
    if d:
        dirs.append(os.path.normpath(str(ad / d)))
    return {"atlas": atlas.name, "fw": str(fw), "files": dict(sorted(files.items())), "documents": sorted(set(docs)),
            "internal_blobs": internal, "internal_sizes": sorted(sizes), "internal_dirs": dirs, "generated": time.time()}


def boundary_path(atlas: Path) -> Path:
    return Path(atlas) / BOUNDARY


def write_boundary(ad: Path, atlas: Path, fw: Path) -> Path:
    b = generate(ad, atlas, fw)
    p = boundary_path(atlas)
    p.write_text(json.dumps(b, indent=1) + "\n")
    return p


def loaded_build_dirs(ad: Path, fw: str = "") -> list[str]:
    out = []
    for st in sorted(Path(ad).glob("worktrees/*/builds/*/atlas.json")):
        try:
            d = json.loads(st.read_text()).get("build_dir")
        except (OSError, ValueError):
            d = None
        if d:
            out.append(os.path.normpath(d if os.path.isabs(d) else os.path.join(fw or os.getcwd(), d)))
    return out


def under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def file_blob(path: str, sizes: set[int] | None = None) -> str | None:
    try:
        n = os.path.getsize(path)
        if n > HASH_LIMIT or (sizes is not None and n not in sizes):
            return None
        with open(path, "rb") as fh:
            return blob(fh.read())
    except OSError:
        return None


def holds_internal(path: str, blobs: dict, sizes: set[int]) -> bool:
    if not blobs:
        return False
    if os.path.isfile(path):
        return file_blob(path, sizes) in blobs
    if not os.path.isdir(path):
        return False
    try:
        names = os.listdir(path)
    except OSError:
        return False
    return any(os.path.isfile(os.path.join(path, n)) and file_blob(os.path.join(path, n), sizes) in blobs for n in names)


class Boundary:
    def __init__(self, ad: Path, data: dict):
        self.ad, self.data = Path(ad), data
        self.fw = data.get("fw") or ""
        self.files = data.get("files") or {}
        self.docs = {os.path.basename(d) for d in data.get("documents") or []}
        self.blobs = data.get("internal_blobs") or {}
        self.sizes = set(data.get("internal_sizes") or [])
        self.dirs = list(data.get("internal_dirs") or []) + loaded_build_dirs(ad, self.fw)
        self.atlas_dir = os.path.normpath(str(ad))

    def classify(self, path: str) -> str:
        p = os.path.normpath(path)
        if under(p, self.atlas_dir):
            return "atlas"
        if not os.path.exists(p):
            return "outside"
        if any(under(p, d) for d in self.dirs) or holds_internal(p, self.blobs, self.sizes):
            return "internal"
        rel = os.path.relpath(p, self.fw) if self.fw and under(p, self.fw) else None
        if rel is not None and rel in self.files:
            return self.files[rel] if self.files[rel] in ("devicetree", "kconfig") else "code"
        if p.lower().endswith(DOC_EXT) and (os.path.basename(p) in self.docs or "/hardware/" in p):
            return "document"
        if rel is not None and p.endswith(DT_EXT):
            return "devicetree"
        return "outside"


def _tokens(cmd: str) -> list[str]:
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        return list(lex)
    except ValueError:
        return cmd.split()


def bash_targets(cmd: str, cwd: str) -> list[str]:
    out: list[str] = []
    toks = _tokens(cmd)
    i, cur, reading = 0, cwd, False
    start = True
    while i < len(toks):
        t = toks[i]
        if t in SEPARATORS or set(t) <= set(";&|()"):
            start, reading = True, False
            i += 1
            continue
        if start:
            start = False
            if t in ("cd", "pushd") and i + 1 < len(toks):
                cur = os.path.normpath(os.path.join(cur, os.path.expanduser(toks[i + 1])))
                i += 2
                continue
            name = os.path.basename(t)
            reading = bool(READERS.match(name)) or (name == "git" and any(x in GIT_READS for x in toks[i + 1:i + 4]))
            i += 1
            continue
        if reading and not t.startswith("-") and not re.match(r"^[0-9]*[<>]", t):
            p = os.path.normpath(os.path.join(cur, os.path.expanduser(t)))
            if os.path.exists(p):
                out.append(p)
        i += 1
    return out


def targets(tool: str, inp: dict, cwd: str) -> list[str]:
    if tool == "Bash":
        return bash_targets(str(inp.get("command") or ""), cwd)
    if tool == "Read":
        p = inp.get("file_path")
        return [os.path.normpath(os.path.join(cwd, p))] if p else []
    if tool in ("Grep", "Glob"):
        p = inp.get("path") or cwd
        return [os.path.normpath(os.path.join(cwd, p))]
    return []


RANK = {"internal": 5, "devicetree": 4, "kconfig": 4, "document": 4, "code": 2, "atlas": 1, "outside": 0}


def state_path(ad: Path, session: str) -> Path:
    return Path(ad) / SESSIONS / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', session or 'none')}.json"


def load_state(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {"calls": [], "denied": [], "edited": []}


def save_state(p: Path, st: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, p)


def call_key(tool: str, inp: dict) -> str:
    return hashlib.sha1((tool + "\0" + json.dumps(inp, sort_keys=True)).encode()).hexdigest()


def decide(b: Boundary, st: dict, tool: str, inp: dict, cwd: str) -> tuple[str, str | None, list[str]]:
    if tool.startswith(ATLAS_PREFIX):
        st["calls"] = (st["calls"] + ["atlas"])[-RECENT:]
        return "lookup", None, []
    if tool in EDIT_TOOLS:
        p = inp.get("file_path") or inp.get("notebook_path")
        if p:
            st["edited"] = sorted(set(st["edited"]) | {os.path.normpath(os.path.join(cwd, p))})
        return "edit", None, []
    if tool not in READ_TOOLS:
        return "other", None, []
    ts = targets(tool, inp, cwd)
    kinds = [(b.classify(t), t) for t in ts]
    asked = "atlas" in st["calls"]
    st["calls"] = (st["calls"] + ["hand"])[-RECENT:]
    if not kinds:
        return "outside", None, []
    if any(t in st["edited"] for _, t in kinds):
        return "edited", None, [t for _, t in kinds]
    kind, target = max(kinds, key=lambda x: RANK[x[0]])
    if kind in ("outside", "atlas"):
        return kind, None, [target]
    if kind == "code":
        return "straddle", None, [target]
    if kind != "internal" and asked:
        return "verification", None, [target]
    key = call_key(tool, inp)
    if key in st["denied"]:
        return ("internal" if kind == "internal" else "habit") + ", repeated", None, [target]
    st["denied"] = (st["denied"] + [key])[-50:]
    return ("internal" if kind == "internal" else "habit"), message(kind, target, b), [target]


def message(kind: str, target: str, b: Boundary) -> str:
    rel = os.path.relpath(target, b.fw) if b.fw and under(target, b.fw) else target
    what = {"internal": f"{rel} is the atlas's own build output: a copy of what the atlas already holds",
            "devicetree": f"{rel} is a devicetree source inside the hardware atlas's boundary",
            "kconfig": f"{rel} is a configuration fragment inside the hardware atlas's boundary",
            "document": f"{rel} is a hardware document the atlas has distilled"}[kind]
    return (f"{DENIED}: {what}. Ask the atlas instead: {REDIRECT[kind]}. Repeat this exact call if you still need to read "
            "the file by hand; it will pass.")


def log(ad: Path, row: dict) -> None:
    try:
        with open(Path(ad) / USAGE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except OSError:
        pass


def run_hook(ad: Path, raw: str) -> str:
    try:
        ev = json.loads(raw or "{}")
    except ValueError:
        return ""
    tool, inp = str(ev.get("tool_name") or ""), ev.get("tool_input") or {}
    cwd = str(ev.get("cwd") or os.getcwd())
    atlas = current(ad)
    if atlas is None:
        return ""
    try:
        data = json.loads(boundary_path(atlas).read_text())
    except (OSError, ValueError):
        return ""
    b = Boundary(ad, data)
    sp = state_path(ad, str(ev.get("session_id") or ""))
    st = load_state(sp)
    label, deny, ts = decide(b, st, tool, inp, cwd)
    save_state(sp, st)
    if label not in ("lookup", "edit", "other"):
        log(ad, {"tool": "hook", "label": label, "call": tool, "targets": ts[:4], "denied": deny is not None,
                 "session": ev.get("session_id"), "at": time.time()})
    if deny is None:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                              "permissionDecisionReason": deny}})


def current(ad: Path) -> Path | None:
    try:
        c = json.loads((Path(ad) / "current.json").read_text())
        for m in c.get("matches") or []:
            p = Path(ad) / "atlases" / m.get("atlas", "")
            if (p / BOUNDARY).is_file():
                return p
    except (OSError, ValueError):
        pass
    found = sorted(Path(ad).glob(f"atlases/*/{BOUNDARY}"), key=lambda p: p.stat().st_mtime)
    return found[-1].parent if found else None


def cmd_hook(args) -> int:
    from . import common
    out = run_hook(common.atlas_dir(args.atlas_dir), sys.stdin.read())
    if out:
        print(out)
    return 0


def cmd_boundary(args) -> int:
    from . import common, project
    from .query import current_atlas
    ad = common.atlas_dir(args.atlas_dir)
    atlas = current_atlas(ad, args.atlas)
    if atlas is None:
        print("boundary: no atlas")
        return 2
    p = write_boundary(ad, atlas, project.fw_dir(ad, project.load_config(ad)))
    b = json.loads(p.read_text())
    print(f"{p}: {len(b['files'])} firmware files, {len(b['documents'])} documents, {len(b['internal_blobs'])} build outputs")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("boundary", help="write the hand-read hook's boundary file: the firmware files, documents and build "
                                        "outputs the atlas answers for")
    p.add_argument("--atlas", help="atlas id (default: current)")
    p.set_defaults(func=cmd_boundary)
    h = sub.add_parser("hand-read-hook", help="the hand-read hook (PreToolUse): reads the call on stdin, denies a habit read once "
                                    "with the lookup to make instead")
    h.set_defaults(func=cmd_hook)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m embarch_atlas.steer")
    p.add_argument("--atlas-dir", required=True)
    a = p.parse_args(argv)
    out = run_hook(Path(a.atlas_dir), sys.stdin.read())
    if out:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
