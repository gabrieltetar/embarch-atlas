from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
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
MODES = ("deny-once", "log-only")
MODE_ENV = "EMBARCH_ATLAS_HOOK_MODE"
GAP_TAIL_BYTES = 16384
SOURCE_EXT = (".pdf", ".dts", ".dtsi", ".overlay", ".conf", ".kicad_sch", ".sch", ".net")
WRITERS = re.compile(r"^(tee|touch|truncate|cp|mv|install|patch)$")
INPLACE = {"sed": ("-i", "--in-place"), "perl": ("-i", "-pi", "-pi.bak"), "ruby": ("-i",)}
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


NODE_HEAD = re.compile(r"^\s*(?:([A-Za-z_]\w*)\s*:\s*)?(/[\w,.+@/-]*|[\w,.+-]+(?:@[\w,.]+)?)\s*\{")
REF_HEAD = re.compile(r"^\s*&([A-Za-z_]\w*)\s*\{")
PROP_LINE = re.compile(r"^\s*([A-Za-z#][\w,.#+-]*)\s*[=;]")
CONF_LINE = re.compile(r"\bCONFIG_([A-Z0-9_]+)\b")
TERM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_,.+-]*[A-Za-z0-9_]|[A-Za-z0-9_]")
REGEX_JUNK = re.compile(r"\\[A-Za-z]|\[[^\]]*\]|[(){}^$*?]")
GREP_LIKE = ("grep", "egrep", "fgrep", "rg")
GREP_ARG_OPTS = {"-e", "-A", "-B", "-C", "-m", "-f", "--max-count", "--regexp", "-g", "--glob", "-t", "--type"}
SED_RANGE = re.compile(r"^(\d+)(?:,(\d+))?p$")
SUGGEST_MAX = 4
PLAIN_PROPS = {"compatible", "status", "phandle"}
READ_DEFAULT_LINES = 2000
WHOLE_FILE = (1, 1 << 30)
MIN_TERM = 3


def nodes_of(atlas: Path) -> list[dict]:
    try:
        dt = json.loads((Path(atlas) / "dt.json").read_text())
    except (OSError, ValueError):
        return []
    return [{"path": p, "labels": list(n.get("labels") or []), "compats": list(n.get("compats") or []),
             "props": sorted((n.get("props") or {}).keys())} for p, n in sorted((dt.get("nodes") or {}).items())]


def symbols_of(atlas: Path) -> list[str]:
    try:
        return sorted((json.loads((Path(atlas) / "kconfig.json").read_text()).get("symbols") or {}).keys())
    except (OSError, ValueError):
        return []


def sources_of(ad: Path, atlas: Path) -> dict[str, list[list]]:
    from . import claims
    try:
        con = claims.connect(claims.ensure(ad, atlas))
    except (OSError, RuntimeError, ValueError):
        return {}
    out: dict[str, set] = {}
    try:
        for row in con.execute("SELECT s, src FROM claims WHERE s LIKE 'dt:%' OR s LIKE 'cfg:%'"):
            for s in json.loads(row["src"] or "[]"):
                path = str(s.get("path") or "")
                if s.get("kind") == "file" and path.startswith("fw:") and s.get("line"):
                    out.setdefault(path[3:], set()).add((int(s["line"]), row["s"]))
    except (ValueError, KeyError):
        return {}
    finally:
        con.close()
    return {k: [list(x) for x in sorted(v)] for k, v in sorted(out.items())}


def doc_parts_of(ad: Path) -> dict[str, str]:
    out = {}
    for d in sorted((Path(ad) / "docs").glob("*/doc.json")):
        try:
            meta = json.loads(d.read_text())
        except (OSError, ValueError):
            continue
        if meta.get("file") and meta.get("part"):
            out[os.path.basename(str(meta["file"]))] = str(meta["part"])
    return out


def _split_terms(patterns: list[str]) -> list[str]:
    out: list[str] = []
    for p in patterns:
        for alt in re.split(r"\\?\|", p):
            for t in TERM.findall(REGEX_JUNK.sub(" ", alt)):
                t = t.strip(".,-+")
                if len(t) >= MIN_TERM and t.lower() not in {x.lower() for x in out}:
                    out.append(t)
    return out


def bash_terms(cmd: str) -> tuple[list[str], tuple[int, int] | None]:
    pats: list[str] = []
    rng = None
    seg: list[str] = []
    for t in _tokens(cmd) + [";"]:
        if t not in SEPARATORS and not set(t) <= set(";&|()"):
            seg.append(t)
            continue
        if seg:
            name = os.path.basename(seg[0])
            args = seg[1:]
            if name in GREP_LIKE:
                given, free, i = [], [], 0
                while i < len(args):
                    a = args[i]
                    if a in ("-e", "--regexp") and i + 1 < len(args):
                        given.append(args[i + 1])
                        i += 2
                        continue
                    if a in GREP_ARG_OPTS:
                        i += 2
                        continue
                    if not a.startswith("-"):
                        free.append(a)
                    i += 1
                pats += given or free[:1]
            elif name == "sed":
                ranges = [m for m in (SED_RANGE.match(a.strip("'\"")) for a in args) if m]
                files = [a for a in args if not a.startswith("-") and not SED_RANGE.match(a.strip("'\""))]
                if ranges and files:
                    rng = (int(ranges[0].group(1)), int(ranges[0].group(2) or ranges[0].group(1)))
            elif name == "head":
                count, files, i = None, [], 0
                while i < len(args):
                    a = args[i]
                    if a == "-n" and i + 1 < len(args):
                        count, i = args[i + 1], i + 2
                        continue
                    if re.match(r"^-\d+$", a):
                        count = a[1:]
                    elif not a.startswith("-"):
                        files.append(a)
                    i += 1
                if count and count.isdigit() and files:
                    rng = (1, int(count))
        seg = []
    return pats, rng


def call_terms(tool: str, inp: dict) -> tuple[list[str], tuple[int, int] | None]:
    if tool == "Grep":
        return _split_terms([str(inp.get("pattern") or "")]), None
    if tool == "Read":
        off, lim = int(inp.get("offset") or 0), int(inp.get("limit") or 0)
        if not (off or lim):
            return [], None
        start = max(1, off)
        return [], (start, start + (lim or READ_DEFAULT_LINES) - 1)
    if tool == "Bash":
        pats, rng = bash_terms(str(inp.get("command") or ""))
        return _split_terms(pats), rng
    return [], None


def node_text(n: dict, props: list[str] | None = None) -> str:
    about = ", ".join(x for x in ((n["labels"] or [""])[0], (n["compats"] or [""])[0]) if x)
    shown = [p for p in props or [] if p not in PLAIN_PROPS][:SUGGEST_MAX]
    return (f"`dt_node {n['path']}`" + (f" ({about})" if about else "")
            + (f", propert{'y' if len(shown) == 1 else 'ies'} " + ", ".join(f"`{p}`" for p in shown) if shown else ""))


def node_hits(b: "Boundary", terms: list[str]) -> list[tuple]:
    out = []
    for ti, term in enumerate(terms):
        t = term.lower().lstrip("&").rstrip("@")
        for n in b.nodes:
            name = n["path"].rsplit("/", 1)[-1].lower()
            base = name.split("@")[0]
            labels = [x.lower() for x in n["labels"]]
            compats = [c.lower() for c in n["compats"]]
            props = [p for p in n["props"] if p.lower() == t or (len(t) >= 5 and t in p.lower())]
            if t in labels:
                score = 0
            elif t in (name, base) or any(t in (c, c.split(",")[-1]) for c in compats):
                score = 1
            elif any(t in x for x in labels + [base] + compats):
                score = 2
            elif props:
                score = 3
            else:
                continue
            out.append((score, ti, n, props[0] if props and score == 3 else None))
    return out


def symbol_hits(b: "Boundary", terms: list[str]) -> list[tuple]:
    out = []
    for ti, term in enumerate(terms):
        t = term.upper().removeprefix("CONFIG_")
        for s in b.symbols:
            if s == t:
                out.append((0, ti, None, f"`config CONFIG_{s}`"))
            elif len(t) >= 4 and t in s:
                out.append((2, ti, None, f"`config CONFIG_{s}`"))
    return out


def _lines(path: str) -> list[str]:
    try:
        if os.path.getsize(path) > HASH_LIMIT:
            return []
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()
    except OSError:
        return []


def _node_by(b: "Boundary", key: str) -> dict | None:
    for n in b.nodes:
        if key in n["labels"] or n["path"] == key:
            return n
    for n in b.nodes:
        if n["path"].rsplit("/", 1)[-1] == key:
            return n
    return None


def range_hits(b: "Boundary", target: str, rng: tuple[int, int]) -> list[tuple]:
    rel = os.path.relpath(target, b.fw) if b.fw and under(target, b.fw) else None
    out = []
    if rel in b.sources:
        for line, subject in b.sources[rel]:
            if rng[0] <= line <= rng[1]:
                if subject.startswith("cfg:"):
                    out.append((1, line, None, f"`config CONFIG_{subject[4:]}`"))
                    continue
                node, _, prop = subject[3:].partition("#")
                n = _node_by(b, node)
                if n:
                    out.append((1, line, n, prop or None))
        return out
    stack: list[str] = []
    for i, ln in enumerate(_lines(target), 1):
        if i > rng[1]:
            break
        head = REF_HEAD.match(ln) or NODE_HEAD.match(ln)
        if head:
            stack.append((head.group(1) or head.group(2)) if head.re is NODE_HEAD else head.group(1))
        elif "}" in ln and stack:
            stack.pop()
        if i >= rng[0]:
            for m in CONF_LINE.finditer(ln):
                if m.group(1) in b.symbol_set:
                    out.append((1, i, None, f"`config CONFIG_{m.group(1)}`"))
            prop = PROP_LINE.match(ln)
            n = _node_by(b, stack[-1]) if stack else None
            if n and (head or prop):
                out.append((1, i, n, prop.group(1) if prop and not head else None))
    return out


def doc_hits(b: "Boundary", target: str, terms: list[str]) -> list[tuple]:
    part = b.doc_parts.get(os.path.basename(target))
    if not part:
        return []
    return [(0, 0, None, f"`part_card {part}`")] + ([(1, 0, None, f"`find_fact {' '.join(terms[:4])}` with part={part}")]
                                                    if terms else [])


def wants(kind: str, target: str) -> str:
    if kind != "internal":
        return kind
    name = os.path.basename(target)
    if name.endswith(DT_EXT) or name.startswith("zephyr.dts"):
        return "devicetree"
    if name == ".config" or name.endswith(".conf"):
        return "kconfig"
    return "both"


def suggest(b: "Boundary", kind: str, target: str, tool: str, inp: dict) -> tuple[list[str], list[str]]:
    terms, rng = call_terms(tool, inp)
    want = wants(kind, target)
    if not terms and not rng and kind in ("devicetree", "kconfig") and tool != "Glob":
        rng = WHOLE_FILE
    hits: list[tuple] = []
    if want == "document":
        hits += doc_hits(b, target, terms)
    if want in ("devicetree", "both"):
        hits += node_hits(b, terms)
    if want in ("kconfig", "both"):
        hits += symbol_hits(b, terms)
    if rng and want != "document" and os.path.isfile(target):
        hits += range_hits(b, target, rng)
    order: list[str] = []
    nodes: dict[str, tuple[dict, list[str]]] = {}
    for _, _, n, x in sorted(hits, key=lambda h: (h[0], h[1])):
        key = n["path"] if n else x
        if key not in order:
            order.append(key)
        if n:
            props = nodes.setdefault(key, (n, []))[1]
            if x and x not in props:
                props.append(x)
    return [node_text(*nodes[k]) if k in nodes else k for k in order[:SUGGEST_MAX]], terms


def blob(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def generate(ad: Path, atlas: Path, fw: Path) -> dict:
    from . import usedfiles as UF
    files: dict[str, str] = {}
    blobs: dict[str, str] = {}
    for r in UF.read(atlas / UF.FW_FILE):
        if r.get("project") != UF.FW_PROJECT:
            continue
        kind = {"dts": "devicetree", "conf": "kconfig", "kconfig": "kconfig"}.get(r.get("role"), "code")
        if files.get(r["path"]) not in ("devicetree", "kconfig"):
            files[r["path"]] = kind
        if r.get("blob") and kind in ("devicetree", "kconfig"):
            blobs[r["path"]] = r["blob"]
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
    return {"atlas": atlas.name, "fw": str(fw), "files": dict(sorted(files.items())), "blobs": dict(sorted(blobs.items())),
            "documents": sorted(set(docs)),
            "internal_blobs": internal, "internal_sizes": sorted(sizes), "internal_dirs": dirs,
            "nodes": nodes_of(atlas), "symbols": symbols_of(atlas), "sources": sources_of(ad, atlas),
            "doc_parts": doc_parts_of(ad), "generated": time.time()}


def boundary_path(atlas: Path) -> Path:
    return Path(atlas) / BOUNDARY


def write_boundary(ad: Path, atlas: Path, fw: Path) -> Path:
    b = generate(ad, atlas, fw)
    p = boundary_path(atlas)
    p.write_text(json.dumps(b, indent=1) + "\n")
    return p


def loaded_blobs(ad: Path, rel: str) -> set[str]:
    from . import usedfiles as UF
    out = set()
    for led in sorted(Path(ad).glob(f"worktrees/*/builds/*/{UF.FW_FILE}")):
        try:
            out |= {r["blob"] for r in UF.read(led) if r.get("path") == rel and r.get("blob")}
        except (OSError, ValueError, KeyError):
            continue
    return out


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
        self.nodes = list(data.get("nodes") or [])
        self.symbols = list(data.get("symbols") or [])
        self.symbol_set = set(self.symbols)
        self.sources = {k: [tuple(x) for x in v] for k, v in (data.get("sources") or {}).items()}
        self.doc_parts = dict(data.get("doc_parts") or {})
        self.built_blobs = dict(data.get("blobs") or {})

    def rel(self, path: str) -> str | None:
        p = os.path.normpath(path)
        return os.path.relpath(p, self.fw) if self.fw and under(p, self.fw) else None

    def changed_since_build(self, path: str) -> bool:
        rel = self.rel(path)
        built = self.built_blobs.get(rel or "")
        if not built or not os.path.isfile(path):
            return False
        now = file_blob(path)
        return now is not None and now != built and now not in loaded_blobs(self.ad, rel or "")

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


def bash_writes(cmd: str, cwd: str) -> list[str]:
    out: list[str] = []
    toks = _tokens(cmd)
    cur = cwd
    seg: list[str] = []

    def path(t: str) -> str:
        return os.path.normpath(os.path.join(cur, os.path.expanduser(t)))

    for i, t in enumerate(toks + [";"]):
        if t in (">", ">>", "&>", "1>", "2>") and i + 1 < len(toks) and toks[i + 1] not in SEPARATORS:
            if toks[i + 1] not in ("/dev/null", "&1", "&2"):
                out.append(path(toks[i + 1]))
            continue
        if t not in SEPARATORS and not set(t) <= set(";&|()<>"):
            seg.append(t)
            continue
        if seg:
            name = os.path.basename(seg[0])
            args = [a for a in seg[1:] if not a.startswith("-")]
            if name in ("cd", "pushd") and args:
                cur = path(args[0])
            elif name in INPLACE and any(a in INPLACE[name] or a.startswith("-i") for a in seg[1:]):
                out += [path(a) for a in args[1:]] if name == "sed" and not any(a.startswith("-e") for a in seg[1:]) else [path(a) for a in args]
            elif WRITERS.match(name) and args:
                out += [path(a) for a in (args[-1:] if name in ("cp", "mv", "install") else args)]
            elif name == "git" and seg[1:2] in (["checkout"], ["restore"], ["apply"]) and args[1:]:
                out += [path(a) for a in args[1:]]
        seg = []
    return out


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


def mode(ad: Path) -> str:
    env = os.environ.get(MODE_ENV, "")
    if env in MODES:
        return env
    try:
        import tomllib
        with open(Path(ad) / "atlas.toml", "rb") as fh:
            m = str((tomllib.load(fh).get("hook") or {}).get("mode") or "")
        return m if m in MODES else MODES[0]
    except (OSError, ValueError):
        return MODES[0]


def missed_since(ad: Path, at: float) -> bool:
    p = Path(ad) / "gaps.jsonl"
    try:
        with open(p, "rb") as fh:
            fh.seek(max(0, p.stat().st_size - GAP_TAIL_BYTES))
            tail = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return False
    for ln in reversed(tail):
        try:
            row = json.loads(ln)
            when = float(row["at"])
        except (ValueError, TypeError, KeyError):
            continue
        if row.get("tool") in READ_TOOLS:
            continue
        return when >= at
    return False


def source_like(path: str) -> bool:
    name = os.path.basename(path)
    return name.lower().endswith(SOURCE_EXT) or name.startswith("Kconfig")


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
        st["atlas_at"] = time.time()
        return "lookup", None, []
    if tool in EDIT_TOOLS:
        p = inp.get("file_path") or inp.get("notebook_path")
        if p:
            st["edited"] = sorted(set(st["edited"]) | {os.path.normpath(os.path.join(cwd, p))})
        return "edit", None, []
    if tool not in READ_TOOLS:
        return "other", None, []
    if tool == "Bash":
        wrote = bash_writes(str(inp.get("command") or ""), cwd)
        if wrote:
            st["edited"] = sorted(set(st["edited"]) | set(wrote))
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
        if kind == "outside" and source_like(target) and os.path.isfile(target):
            from . import gaps
            gaps.log(b.ad, tool, target, "missing-source", "a hardware source the atlas does not hold was read by hand")
        return kind, None, [target]
    if kind == "code":
        return "straddle", None, [target]
    if kind in ("devicetree", "kconfig") and b.changed_since_build(target):
        return "fresh", None, [target]
    if kind != "internal" and asked and missed_since(b.ad, float(st.get("atlas_at") or 0)):
        return "fallback", None, [target]
    if kind != "internal" and asked:
        return "verification", None, [target]
    key = call_key(tool, inp)
    if key in st["denied"]:
        return ("internal" if kind == "internal" else "habit") + ", repeated", None, [target]
    st["denied"] = (st["denied"] + [key])[-50:]
    sugg, terms = suggest(b, kind, target, tool, inp)
    return ("internal" if kind == "internal" else "habit"), message(kind, target, b, sugg, terms), [target]


def message(kind: str, target: str, b: Boundary, sugg: list[str] | None = None, terms: list[str] | None = None) -> str:
    rel = os.path.relpath(target, b.fw) if b.fw and under(target, b.fw) else target
    what = {"internal": f"{rel} is the atlas's own build output: a copy of what the atlas already holds",
            "devicetree": f"{rel} is a devicetree source inside the hardware atlas's boundary",
            "kconfig": f"{rel} is a configuration fragment inside the hardware atlas's boundary",
            "document": f"{rel} is a hardware document the atlas has distilled"}[kind]
    asked = ", ".join(repr(t) for t in (terms or [])[:SUGGEST_MAX])
    if sugg and not terms and kind in ("devicetree", "kconfig"):
        ask = f"This file sets, first: {'; '.join(sugg)}. Ask the atlas for the one you need"
    elif sugg:
        ask = f"Ask the atlas for exactly this: {'; '.join(sugg)}" + (f" (what this call searched for: {asked})" if asked else "")
    else:
        ask = (f"No node, property or symbol of this atlas matches {asked}" if asked else
               "This call names no node, property or symbol the atlas could match") + "; ask the atlas instead"
    return (f"{DENIED}: {what}. {ask}. {REDIRECT[kind][0].upper()}{REDIRECT[kind][1:]}; `about <name>` resolves any name. "
            "Repeat this exact call if you still need to read the file by hand; it will pass.")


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
    m = mode(ad)
    if label == "lookup":
        log(ad, {"tool": "hook", "label": "lookup", "call": tool[len(ATLAS_PREFIX):], "session": ev.get("session_id"),
                 "at": time.time()})
    if label not in ("lookup", "edit", "other"):
        kind = b.classify(ts[0]) if ts else "outside"
        log(ad, {"tool": "hook", "label": label, "kind": kind, "call": tool, "targets": ts[:4],
                 "denied": deny is not None and m == "deny-once", "would_deny": deny is not None, "mode": m,
                 "session": ev.get("session_id"), "at": time.time()})
    if deny is None or m != "deny-once":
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


def atlas_for(explicit: str | None, raw: str) -> Path | None:
    from . import common
    if explicit:
        return Path(explicit)
    try:
        cwd = Path(str(json.loads(raw or "{}").get("cwd") or os.getcwd()))
        ad = common.atlas_dir(None, start=cwd)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None
    return ad if (ad / "atlas.toml").is_file() else None


def hook(explicit: str | None, raw: str) -> str:
    try:
        ad = atlas_for(explicit, raw)
        return run_hook(ad, raw) if ad is not None else ""
    except Exception as e:
        return json.dumps({"systemMessage": f"embarch-atlas hand-read hook: error, call let through: {e}"})


def cmd_hook(args) -> int:
    out = hook(args.atlas_dir, sys.stdin.read())
    if out:
        print(out)
    return 0


INSIDE = ("habit", "verification", "fallback", "fresh", "straddle", "edited")


def read_usage(ad: Path, since: float = 0.0) -> list[dict]:
    try:
        lines = (Path(ad) / USAGE).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("tool") == "hook" and float(r.get("at") or 0) >= since:
            out.append(r)
    return out


def split(rows: list[dict]) -> dict:
    by: dict[str, int] = {}
    for r in rows:
        by[r["label"]] = by.get(r["label"], 0) + 1
    redirected = 0
    sessions: dict[str, list[dict]] = {}
    for r in rows:
        sessions.setdefault(str(r.get("session")), []).append(r)
    for rs in sessions.values():
        for i, r in enumerate(rs):
            if r.get("denied") and i + 1 < len(rs) and rs[i + 1]["label"] == "lookup":
                redirected += 1
    hand = sum(n for k, n in by.items() if k != "lookup")
    passed_habit = by.get("habit, repeated", 0) + sum(1 for r in rows if r["label"] == "habit" and not r.get("denied"))
    inside = sum(1 for r in rows if r["label"] in INSIDE + ("habit, repeated",) and not r.get("denied"))
    return {"lookups": by.get("lookup", 0), "hand_calls": hand, "by_label": dict(sorted(by.items())),
            "denied": sum(1 for r in rows if r.get("denied")), "redirected": redirected,
            "habit_bypass": passed_habit, "inside": inside, "sessions": len(sessions),
            "gap_reads": sum(1 for r in rows if r["label"] == "outside" and any(source_like(t) for t in r.get("targets") or []))}


def cmd_bypass(args) -> int:
    from . import common
    ad = common.atlas_dir(args.atlas_dir)
    since = time.mktime(time.strptime(args.since, "%Y-%m-%d")) if args.since else 0.0
    sp = split(read_usage(ad, since))
    print(f"{sp['sessions']} sessions, {sp['lookups']} atlas lookups, {sp['hand_calls']} hand calls the hook saw")
    for k, n in sp["by_label"].items():
        if k != "lookup":
            print(f"  {k:22s} {n}")
    print(f"denied once: {sp['denied']}, followed by an atlas lookup: {sp['redirected']}")
    print(f"habit bypass that read a file: {sp['habit_bypass']} of {sp['inside']} hand reads inside the boundary")
    print(f"hardware sources read outside the boundary (gap lines): {sp['gap_reads']}")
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
    u = sub.add_parser("bypass", help="the hand-read hook's labelled usage log: hand reads by label, denials, habit bypass")
    u.add_argument("--since", help="only calls from this date on (YYYY-MM-DD)")
    u.set_defaults(func=cmd_bypass)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m embarch_atlas.steer")
    p.add_argument("--atlas-dir")
    a = p.parse_args(argv)
    out = hook(a.atlas_dir, sys.stdin.read())
    if out:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
