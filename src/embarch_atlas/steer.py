"""The hook that sends a call the atlas answers to the lookup that answers it. Package P7.

`embarch-atlas hand-read-hook` runs before every read, search, shell command, web fetch, edit and lookup. It denies a call once, naming
the lookup; the same call again passes and is logged. The first read of code the image is built from passes, with a line that names the
lookup which holds it. A firmware build by hand is denied every time (`plugin/rules/`), and `relay answer` or `relay waive` is asked of the
engineer every time, with what it would store in their name. It never loads a store: `boundary.json` beside one, made once in the background,
holds the verdict of its check and the names a call can be about. With no such file, or on any error, the call passes."""
from __future__ import annotations

import fnmatch
import hashlib
import itertools
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, NamedTuple

STORES = "states"
BOUNDARY = "boundary.json"
SESSIONS = "session/hook"
MISSES = "misses.jsonl"
RULES = Path(__file__).resolve().parents[2] / "plugin" / "rules"
MARK = "EMBARCH_HAND_BUILD=1"           # in front of a command: build by hand all the same
SERVER = "mcp__embarch-atlas__"
DENIED = "embarch-atlas: denied once"   # the harness counts denials by it

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SAME_CALL = {"Bash": ("command",), "WebFetch": ("url",)}    # what makes two calls one; for other tools, every argument
ASKED = ("thing", "name", "net", "symbol", "text", "scope")
ROLES = {"dts": "devicetree", "conf": "config", "kconfig": "config", "ioc": "ioc", "tu": "init", "header": "init"}
OUTPUTS = {"compiled-devicetree": "devicetree", "resolved-config": "config", "elf": "elf"}
WHOLE = {"devicetree": 'search("node:", plane="binding")', "config": 'search("CONFIG_", plane="binding")',
         "elf": 'search("symb:", plane="code")', "sections": 'search("link:", plane="code")'}
LOCAL_DOCUMENTS = ("schematic", "datasheet")
BINDING_FILES = (".dts", ".dtsi", ".overlay", ".conf", ".ioc", ".config", "_defconfig")
UNITS = (".c", ".cc", ".cpp", ".cxx", ".s")
SEARCH_KINDS = ("dts", "dtsi", "overlay", "conf", "ioc")
ASKED_S = 600           # how long a lookup lets the same agent read by hand
SHOWN = 6               # names in one lookup
INIT_DENSITY = 10       # C code is init code where at least one line in so many states what the binding plane holds
SCANNED = 200           # files looked at to tell that a folder holds binding sources only
FEW = 20                # sources of a folder read to tell which one a search is after
TAIL = 1 << 16
BIG = 8 << 20
PREPARE_S = 600         # a background preparation older than this is taken for dead

WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_,.@+-]*[A-Za-z0-9_]|[A-Za-z0-9_]")
NOT_WORDS = re.compile(r"\\[A-Za-z]|\[[^\]]*\]|[(){}^$*?\\]")
PATH = re.compile(r"[^\s'\"`=,;()\[\]<>|&]+")
SED_RANGE = re.compile(r"^(\d+)(?:,(\d+))?p$")
ASSIGNMENT = re.compile(r"^\w+=")
SCRIPT_WRITES = re.compile(r"(?<!stdout)\.write|['\"][wa]b?\+?['\"]")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2$", re.M | re.S)
SEPARATORS = re.compile(r"[;&|(`\n]")
WRAPPERS = ("sudo", "env", "nohup", "setsid", "exec", "time", "command", "stdbuf", "timeout")
GREPS = ("grep", "egrep", "fgrep", "rg", "pdfgrep")
GREP_VALUES = ("-A", "-B", "-C", "-m", "-f", "-g", "-t", "--glob", "--type", "--include", "--max-count")
READERS = GREPS + ("cat", "head", "tail", "sed", "awk", "less", "more", "bat", "strings", "nl", "cut", "sort", "uniq", "tac",
                   "pdftotext", "pdftoppm", "pdftocairo", "pdfimages", "mutool")
SCRIPTS = ("python", "python3", "perl", "ruby", "node", "bash", "sh")
ELF_READERS = ("nm", "readelf", "objdump", "strings", "size")
DISASSEMBLY = ("-d", "-D", "-S", "--disassemble", "--disassemble-all", "--source")
BUILD_WORDS = re.compile(r"\b(west|make|ninja|cmake|nrfjprog|nrfutil|pyocd|openocd|probe-rs|JLink\w*|STM32_Programmer_CLI|stm32cubeide\w*)\b", re.I)
RUNNERS = ("make", "gmake", "ninja", "cmake")
PRODUCT_TARGETS = ("all", "flash")
ANSWERS = ("answer", "waive")           # the verbs of `relay` that speak for the engineer
INVOKED = re.compile(r"embarch[-_]atlas\b.*?\brelay\b\W+(?:import\W+)?(?:answer|waive)\b|\b(?:relay|waivers)\.(?:answer|waive)\b", re.S)
ANSWER_FILE = re.compile(r"(?:^|/)engineer/(?:answers|waivers|corrections)\.jsonl$|atlas/engineer/?$")
HERE_ROW = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)^\s*\2$", re.M | re.S)
EXPANDED = re.compile(r"\$[A-Za-z_({]|`")
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
QUIET = GREPS + ("cat", "head", "tail", "sed", "less", "echo", "printf", "git", "gh")     # they print the verb or commit it, and run nothing


# ---------------------------------------------------------------- the project, its commit and its store

def project(event: Mapping[str, Any]) -> tuple[Path, Path] | None:
    """The repository the lookups answer for, and its atlas folder: from where the session started, else from where the agent is."""
    for start in (os.environ.get("CLAUDE_PROJECT_DIR"), event.get("cwd")):
        for d in (Path(start), *Path(start).parents) if start else ():
            tops = [d]
            if (d / ".git").is_file():          # a linked worktree: the atlas may be in the main clone only
                tops.append(git_dir(d).parents[2])
            for top in tops:
                if (top / "embarch" / "atlas" / "atlas.toml").is_file():
                    return d, top / "embarch" / "atlas"
    return None


def git_dir(repo: Path) -> Path:
    git = repo / ".git"
    return Path(os.path.normpath(repo / git.read_text().partition("gitdir:")[2].strip())) if git.is_file() else git


def head_of(repo: Path) -> str | None:
    """The commit checked out, read from git's files: a git process costs more than all the rest."""
    try:
        own = git_dir(repo)
        head = (own / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head
        name = head[4:].strip()
        shared = own / "commondir"
        common = own / shared.read_text().strip() if shared.is_file() else own
        for folder in (own, common):
            if (folder / name).is_file():
                return (folder / name).read_text().strip()
        for line in (common / "packed-refs").read_text().splitlines():
            if line.endswith(" " + name):
                return line.split()[0]
    except (OSError, IndexError):
        pass
    return None


def commit_of(store: Path) -> str | None:
    named = re.search(r"@([0-9a-f]{12})(?:\+[0-9a-f]+)?$", store.name)
    if named:
        return named.group(1)
    state = json.loads((store / "store.json").read_bytes()).get("state") or {}
    return next((r.get("commit") for r in state.get("roots") or [] if r.get("role") == "firmware"), None) or state.get("label")


def target_of(store: Path) -> str:
    named, _, _ = store.name.rpartition("@")
    return named or str(json.loads((store / "store.json").read_bytes()).get("target") or "")


def picks(stores: Path, repo: Path) -> list[tuple[Path, bool]]:
    """The store loaded last of each target for the commit checked out, else the store loaded last: its hardware still holds."""
    held = sorted((p.parent for p in stores.glob("*/store.json") if not p.parent.name.startswith(".")),
                  key=lambda s: ((s / "store.json").stat().st_mtime_ns, s.name), reverse=True)
    head = head_of(repo) if held else None
    found: dict[str, Path] = {}
    for store in held if head else ():
        commit = commit_of(store)
        if commit and head.startswith(commit):
            found.setdefault(target_of(store), store)
    return [(store, True) for store in found.values()] or [(store, False) for store in held[:1]]


def pick(stores: Path, repo: Path) -> tuple[Path, bool] | None:
    return next(iter(picks(stores, repo)), None)


# ---------------------------------------------------------------- the boundary: what one store answers for

def stamp(path: str | Path) -> list[int] | None:
    try:
        s = os.stat(path)
        return [s.st_size, s.st_mtime_ns]
    except OSError:
        return None


def signature(store: Path) -> list:
    """The files of a store and the code that judges them, by size and time: another store or another check, another boundary."""
    here = Path(__file__).resolve().parent
    names = ["store.json", "sources.jsonl", "findings.jsonl", *(f"facts/{p}.jsonl" for p in ("silicon", "board", "binding", "code",
                                                                                              "product", "knowledge"))]
    return [stamp(store / n) for n in names] + [stamp(p) for p in (here / "steer.py", here / "factstore" / "store.py",
                                                                  here / "factstore" / "data" / "contract.toml")]


def digest(path: str | Path) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def call_text(lookup: str, *names: str) -> str:
    one = names[0] if len(names) == 1 else list(names)
    return f"{lookup}({json.dumps(one, ensure_ascii=False)})"


def generate(store: Path, repo: Path) -> list[dict]:
    """Four rows: what a decision needs of files, the names of the hardware and the binding, the names of the code, the sources built."""
    from .factstore import readers
    from .factstore import store as st
    from .serve import fresh
    held = st.Store.load(store)
    errors = st.check(held)
    if errors:
        return [{"signature": signature(store), "refused": errors[0]}]
    try:
        roots = fresh.roots_for(held, repo, {}, None)
    except Exception:                   # a tree the build used is gone: what is in the repository can still be told
        roots = {"fw": repo}
    args: dict[str, int] = {}
    names: dict[str, set[int]] = {}
    props: dict[str, set[int]] = {}
    files: dict[str, dict] = {}
    code: dict[str, str] = {}
    units: set[str] = set()

    def last(address: str) -> str:
        return st.unesc(address.rsplit(":", 1)[-1])

    def known(arg: str, *tokens: str | None) -> int:
        n = args.setdefault(arg, len(args))
        for t in tokens:
            if t:
                names.setdefault(t.lower(), set()).add(n)
        return n

    def node(address: str, v: Mapping[str, Any]) -> int:
        path, labels = str(v["path"]), v.get("labels") or []
        name = path.rsplit("/", 1)[-1]
        return known("fw " + (labels[0] if labels else path), path, *labels, name, name.partition("@")[0], *(v.get("compatible") or []))

    def about(f: Mapping[str, Any]) -> int | None:
        v, kind = f["v"], f["kind"]
        if kind in ("sym", "idiom"):
            return known(f"fw {v['name']}", v["name"], v["name"].removeprefix("CONFIG_"))
        if kind == "node":
            return node(f["a"], v)
        if kind == "prop":
            owner = held.get(v["node"])
            n = node(owner["a"], owner["v"]) if owner else None
            if n is not None:
                props.setdefault(v["name"].lower(), set()).add(n)
            return n
        if kind == "use":
            name = last(v["subject"])
            return known(("fw " if v["aspect"] == "periph" else "about ") + name, name)
        return None

    for f in held.facts:
        if f["status"] != "held":
            continue
        if f["plane"] == "binding":
            n = about(f)
            for c in (f.get("cites") or []) if n is not None else ():
                src = held.sources.get(c["src"]) or {}
                for s in [src] if src.get("kind") == "file" else [held.sources[i] for i in src.get("in") or [] if i in held.sources]:
                    if s.get("role") not in ROLES:
                        continue
                    path = readers.resolve(s, roots)
                    key = s["path"] if s.get("root") == "fw" else str(path) if path else None
                    if key:
                        row = files.setdefault(key, {"version": s["version"], "kind": ROLES[s["role"]], "args": set(), "lines": set()})
                        row["args"].add(n)
                        if s is src and c.get("line"):
                            row["lines"].add((c["line"], n))
        elif f["kind"] in ("symb", "const"):
            code.setdefault(f["v"]["name"].lower(), f["v"]["name"])
        elif f["kind"] == "unit" and f["v"].get("linked") is not False:
            units.add(f["v"]["path"])
        elif f["kind"] == "net" and f["v"]["named"]:
            known(f"net {f['v']['name']}", f["v"]["name"])
        elif f["kind"] == "part":
            known(f"about {f['v']['ref']}", f["v"]["ref"])
    folders = {k: Path(o["folder"]) for k, o in (held.build.get("outputs") or {}).items() if o.get("folder")}
    outputs = [{"kind": OUTPUTS[s["role"]], "path": str(folders[s["id"]] / s["path"]), "name": s["path"],
                **seen(folders[s["id"]] / s["path"], held.build["outputs"][s["id"]]["raw"])}
               for s in held.sources.values() if s["kind"] == "output" and s["role"] in OUTPUTS and s["id"] in folders]
    return [{"signature": signature(store), "refused": None, "outputs": outputs, "documents": documents(held, roots),
             "files": {k: {**r, "args": sorted(r["args"]), "lines": sorted(r["lines"])} for k, r in sorted(files.items())}},
            {"args": list(args), "names": {k: sorted(v) for k, v in names.items()}, "props": {k: sorted(v) for k, v in props.items()}},
            code, sorted(units)]


def seen(path: Path | None, version: str) -> dict:
    """A file by its version; by size and time too, when it has that version now, so that a decision does not hash a manual."""
    return {"version": version, "stamp": stamp(path) if path is not None and digest(path) == version else None}


def documents(held: Any, roots: Mapping[str, Path]) -> list[dict]:
    """Each document some fact cites: the words that name it, and the lookup that lists what it states."""
    from .factstore import readers
    cited: dict[str, dict[str, int]] = {}
    for f in held.facts:
        if f["status"] == "held":
            of = str((f["v"] or {}).get("of") or (f["v"] or {}).get("chip") or "")
            for c in f.get("cites") or []:
                src = held.sources.get(c["src"]) or {}
                for d in src.get("of") or [] if src.get("kind") == "translation" else [c["src"]]:
                    counts = cited.setdefault(d, {})
                    counts[of] = counts.get(of, 0) + 1
    fitted: dict[str, list[str]] = {}
    for p in held.by_kind.get("part", []):
        fitted.setdefault(str(p["v"].get("type")), []).append(p["v"]["ref"])
    out = []
    for s in held.sources.values():
        if s["kind"] != "document" or s["id"] not in cited:
            continue
        path = readers.resolve(s, roots) or roots["fw"] / s["path"]
        of = max((x for x in sorted(cited[s["id"]]) if x), key=cited[s["id"]].get, default="")
        thing = ((held.get(of) or {}).get("v") or {}) if of else {}
        words = [os.path.basename(s["path"]), s["id"].rsplit(":", 1)[-1]]
        part, whole = None, f"search({json.dumps(os.path.splitext(words[0])[0], ensure_ascii=False)})"
        if s["role"] in ("schematic", "bom") and s.get("board"):
            whole = f'search("{s["board"]}", plane="board")'
        elif s["role"] == "prd":
            whole = 'search("req:", plane="product")'
        elif thing:
            part = str(thing.get("name") or thing.get("part"))
            whole = call_text("about", part)
            words += [part, *(thing.get("mpn") or []), *fitted.get(of, [])]
        out.append({"role": s["role"], "path": str(path), "words": sorted({w.lower() for w in words}), "part": part,
                    "whole": whole, **seen(path, s["version"])})
    return out


def write_boundary(store: Path, repo: Path) -> dict:
    """Make the boundary of a store, whatever it takes: a store that cannot be read is written down as refused."""
    store = Path(store)
    try:
        rows = generate(store, Path(repo))
    except Exception as e:
        rows = [{"signature": signature(store), "refused": f"it cannot be read: {type(e).__name__}: {e}"}]
    tmp = store / f".{BOUNDARY}.{os.getpid()}"
    tmp.write_text("".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    os.replace(tmp, store / BOUNDARY)
    return rows[0]


def preparing(store: Path, repo: Path) -> tuple[list[str], dict[str, str]]:
    src = str(Path(__file__).resolve().parents[1])
    return ([sys.executable, "-m", "embarch_atlas.steer", "--prepare", str(store), str(repo)],
            {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH")) if p)})


def prepare(store: Path, repo: Path) -> None:
    """Make the boundary in a process of its own; calls pass until it is there."""
    lock = store / f".{BOUNDARY}.lock"
    try:
        if time.time() - lock.stat().st_mtime < PREPARE_S:
            return
        lock.unlink()
    except OSError:
        pass
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except OSError:
        return
    import subprocess
    argv, env = preparing(store, repo)
    subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


class Boundary:
    """A store's boundary. The names are read only when a call needs them."""

    def __init__(self, store: Path, matched: bool):
        self.store, self.matched = store, matched
        with open(store / BOUNDARY, "rb") as f:
            self.head = json.loads(f.readline())
            self.rest = f.read()

    def __getattr__(self, name: str) -> Any:
        if name not in ("args", "names", "props", "code", "units"):
            raise AttributeError(name)
        hardware, code, units, *_ = *self.rest.split(b"\n"), b"[]"       # a boundary of an older version names no sources
        if name == "code":
            self.code = json.loads(code)
        elif name == "units":
            self.units = json.loads(units or b"[]")
        else:
            self.__dict__.update(json.loads(hardware))
        return self.__dict__[name]


# ---------------------------------------------------------------- what a call reads, and what it looks for

class Look(NamedTuple):
    """One read: the files or a folder, the patterns it searches (each a list of words), the lines, and which files of a folder."""
    paths: list[str]
    terms: list[list[str]] = []
    lines: tuple[int, int] | None = None
    only: list[str] = []
    program: str = ""
    script: str = ""        # the whole command, when an interpreter reads
    inline: bool = False    # the script is in the command: a read by hand


class Segment(NamedTuple):
    words: list[str]
    text: str               # as written, without what its quotes hold back
    folder: str
    written: list[str]


def segments(command: str, cwd: str) -> Iterator[Segment]:
    """The simple commands of a shell line, each with its working folder and the files it redirects to. A here-document is not one."""
    command = HEREDOC.sub(r"\3", command)
    lex = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    try:
        tokens = list(lex)
    except ValueError:
        tokens = command.split()
    words, written, folder = [], [], cwd
    tokens = iter([*tokens, ";"])
    for t in tokens:
        if t and set(t) <= set("<>&") and set(t) & set("<>"):
            name = next(tokens, ";")
            if ">" in t:
                written += [] if name.startswith("/dev/") or (t.endswith("&") and name.isdigit()) else [name]
            elif t == "<":
                words.append(name)
        elif t and set(t) <= set("();<>|&\n"):
            text = " ".join(SEPARATORS.sub(" ", w) for w in words)
            words = unwrapped(words)
            if words or written:
                yield Segment(words, text, folder, [at(folder, w) for w in written])
            if len(words) > 1 and words[0] in ("cd", "pushd"):
                folder = at(folder, words[1])
            words, written = [], []
        else:
            words.append(t)


def unwrapped(words: list[str]) -> list[str]:
    while words and (ASSIGNMENT.match(words[0]) or words[0] in WRAPPERS):
        timed, words = words[0] == "timeout", words[1:]
        while words and words[0].startswith("-"):
            words = words[1:]
        words = words[1:] if timed else words
    return words


def at(folder: str, path: str) -> str:
    return os.path.normpath(os.path.join(folder, os.path.expanduser(path)))


def words_of(text: str) -> list[str]:
    return [w.strip(".,-+@") for w in WORD.findall(NOT_WORDS.sub(" ", text)) if len(w.strip(".,-+@")) > 1]


def patterns(*texts: str) -> list[list[str]]:
    return [w for t in texts for alternative in re.split(r"\\?\|", t) if (w := words_of(alternative))]


def expanded(folder: str, path: str) -> list[str]:
    if not re.search(r"[*?\[]", path):
        return [at(folder, path)]
    import glob
    return sorted(glob.glob(at(folder, path)))[:SCANNED]


def grep_look(name: str, args: list[str], folder: str) -> Look:
    given, free, only = [], [], []
    rest = iter(args)
    for a in rest:
        if a in ("-e", "--regexp"):
            given.append(next(rest, ""))
        elif a.startswith("--include=") or a.startswith("--glob="):
            only.append(a.partition("=")[2])
        elif a in GREP_VALUES:
            value = next(rest, "")
            only += [value] if a in ("-g", "--glob", "--include", "-t", "--type") else []
        elif not a.startswith("-"):
            free.append(a)
    pats, paths = (given, free) if given else (free[:1], free[1:])
    recursive = name == "rg" or any(re.match(r"^-\w*[rR]", a) or a == "--recursive" for a in args)
    return Look([p for x in paths for p in expanded(folder, x)] or ([folder] if recursive else []), patterns(*pats), None, only, name)


def shell_looks(command: str, cwd: str) -> tuple[list[Look], list[str]]:
    """What a shell line reads by hand or by script, and the files it writes. What one command prints, the next one searches."""
    looks, written = [], []
    for s in segments(command, cwd):
        written += s.written
        if not s.words:
            continue
        name, args = re.sub(r"^arm-[\w-]+-(?=\w+$)", "", os.path.basename(s.words[0])), s.words[1:]
        files = [p for a in args if not a.startswith("-") for p in expanded(s.folder, a)]
        if name in ("sed", "perl") and any(re.match(r"^-\w*i", a) or a.startswith("--in-place") for a in args):
            written += files
        elif name in ("tee", "touch", "truncate", "patch"):
            written += files
        elif name in ("cp", "mv", "install"):
            written += files[-1:]
        elif re.sub(r"[\d.]+$", "", name) in SCRIPTS or name in SCRIPTS:
            paths = [at(s.folder, p) for p in PATH.findall(command)]
            if SCRIPT_WRITES.search(command):
                written += paths
            inline = "<<" in command or any(a in ("-", "-c", "-e") for a in args)
            looks.append(Look(paths, program=name, script=command, inline=inline))
        elif name in GREPS:
            looks.append(grep_look(name, args, s.folder))
        elif name in ELF_READERS and not (name == "objdump" and any(a.startswith(DISASSEMBLY) for a in args)):
            looks.append(Look(files, program=name))
        elif name in READERS:
            ranges = [m for m in map(SED_RANGE.match, args) if m] if name == "sed" else []
            lines = (int(ranges[0][1]), int(ranges[0][2] or ranges[0][1])) if ranges else None
            if name == "head":
                n = next((m[1] for m in re.finditer(r"-n?\s*(\d+)", " ".join(args))), "10")
                lines = (1, int(n))
            looks.append(Look(files, patterns(*(x for a in args for x in re.findall(r"/([^/]+)/", a))) if name == "awk" else [], lines, [], name))
    terms = [t for x in looks for t in x.terms]
    return [x._replace(terms=terms) if x.paths and not x.script else x for x in looks], written


def looks_of(tool: str, inp: Mapping[str, Any], cwd: str) -> tuple[list[Look], list[str]]:
    if tool == "Bash":
        return shell_looks(str(inp.get("command") or ""), cwd)
    if tool == "Read" and inp.get("file_path"):
        first, count = int(inp.get("offset") or 0), int(inp.get("limit") or 0)
        lines = (max(1, first), max(1, first) + (count or 2000) - 1) if first or count else None
        return [Look([at(cwd, str(inp["file_path"]))], [], lines)], []
    if tool == "Grep":
        only = [str(inp[k]) for k in ("glob", "type") if inp.get(k)]
        return [Look([at(cwd, str(inp.get("path") or "."))], patterns(str(inp.get("pattern") or "")), None, only)], []
    return [], []


# ---------------------------------------------------------------- the lookup that answers a read

class Hit(NamedTuple):
    row: str                # document, web, source or output: the spec's rows
    kind: str
    target: str
    lookup: str
    more: int = 0           # names the lookup leaves out
    doc: dict | None = None


def listed(b: Boundary, found: Iterable[int]) -> tuple[str, int]:
    """One lookup for the names found: `fw` takes a list, the others the first name."""
    rows = [b.args[n].split(" ", 1) for n in dict.fromkeys(found)]
    lookup = "fw" if any(k == "fw" for k, _ in rows) else rows[0][0]
    names = [x for k, x in rows if k == lookup]
    shown = names[:SHOWN] if lookup == "fw" else names[:1]
    return call_text(lookup, *shown), len(names) - len(shown)


def held_names(b: Boundary, words: Iterable[str], allowed: set[int] | None, props: bool = False) -> list[int]:
    out = []
    for w in words:
        w = w.lower()
        out += b.names.get(w) or (b.props.get(w) if props else None) or []
    return [n for n in out if allowed is None or n in allowed]


def searched(b: Boundary, terms: list[list[str]], allowed: set[int]) -> tuple[str, int] | None:
    """The lookup for a search, when the atlas holds a name for every alternative of its pattern."""
    found, begun = [], []
    for words in terms:
        hits = held_names(b, words, allowed, props=True)
        starts = [w for w in words if len(w) > 2 and any(b.args[n].split(" ", 1)[1].lower().startswith(w.lower()) for n in allowed)]
        if not hits and starts and starts[0].upper().startswith("CONFIG_"):
            begun.append(starts[0].upper() + "*")
        elif not hits and starts:
            hits = [n for n in sorted(allowed) if b.args[n].split(" ", 1)[1].lower().startswith(starts[0].lower())]
        if not hits and not begun:
            return None
        found += hits
    if begun:
        return call_text("fw", *[b.args[n].split(" ", 1)[1] for n in found if b.args[n].startswith("fw ")], *begun), 0
    return listed(b, found) if found else None


def in_lines(b: Boundary, row: Mapping[str, Any], text: list[str], lines: tuple[int, int] | None) -> list[int]:
    """The names a stretch of a file states. A stretch that begins inside a devicetree node is about that node."""
    first, last = lines or (1, len(text))
    allowed = set(row["args"])
    if row["kind"] == "init":           # C code: only the lines the binding plane cites, and only where they are most of what is there
        cited = {(k, n) for k, n in row["lines"] if first <= k <= last}
        written = sum(1 for x in text[first - 1:last] if x.strip())
        return [n for _, n in sorted(cited)] if cited and len({k for k, _ in cited}) * INIT_DENSITY >= written else []
    found = [n for k, n in row["lines"] if first <= k <= last]
    found += held_names(b, words_of("\n".join(x for x in text[first - 1:last] if not x.lstrip().startswith(("#", "//", "*")))), allowed)
    if not found and row["kind"] == "devicetree":
        depth = 0
        for x in reversed(text[:first - 1]):
            depth += x.count("}") - x.count("{")
            if depth < 0:
                found = held_names(b, words_of(x), allowed)
                break
    return found


def read_lines(path: str) -> list[str]:
    try:
        if os.path.getsize(path) > BIG:
            return []
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


def same_file(path: str, row: Mapping[str, Any]) -> bool:
    return (row["stamp"] is not None and stamp(path) == row["stamp"]) or digest(path) == row["version"]


def document_hit(b: Boundary, path: str, look: Look) -> Hit | None:
    if not path.lower().endswith(".pdf"):
        return None
    name = os.path.basename(path).lower()
    for d in b.head["documents"]:
        if d["role"] in LOCAL_DOCUMENTS and os.path.basename(d["path"]).lower() == name and same_file(path, d):
            lookup = d["whole"]
            if look.terms:
                words = [w for t in look.terms for w in t]
                named = held_names(b, words, None) if d["role"] == "schematic" else []
                named = [n for n in named if b.args[n].startswith(("net ", "about "))]
                text = " ".join(([d["part"]] if d["part"] else []) + look.terms[0][:SHOWN])
                plane = ', plane="board"' if d["role"] == "schematic" else ""
                lookup = listed(b, named)[0] if named else f"search({json.dumps(text, ensure_ascii=False)}{plane})"
            return Hit("document", d["role"], path, lookup, 0, d)
    return None


def output_hit(b: Boundary, path: str, look: Look, copies: bool = False) -> Hit | None:
    """The lookup for a build output. With `copies`, also for the same output in another folder: its name and its content are the build's."""
    kept = os.path.join(b.store, "build") + os.sep
    for o in b.head["outputs"]:
        copied = copies and path.endswith(os.sep + o["name"])
        if path != o["path"] and path != kept + o["name"] and not (copied and digest(path) == o["version"]):
            continue
        if path == o["path"] and not (o["stamp"] and stamp(path) == o["stamp"]) and digest(path) != o["version"]:
            return None                     # another build wrote over it
        kind = o["kind"]
        whole = WHOLE["sections" if look.program in ("size", "readelf") else kind]
        if kind == "elf":
            if look.program not in ELF_READERS + GREPS + SCRIPTS:
                return None
            words = words_of(look.script) if look.script else [t[0] for t in look.terms]
            named = [b.code[w.lower()] for w in words if w.lower() in b.code]
            return Hit("output", kind, path, call_text("code", (named or words)[0]) if named or look.terms else whole)
        if look.terms:
            asked = [w for t in look.terms for w in t if w.upper().startswith("CONFIG_")]
            found = searched(b, look.terms, set(range(len(b.args))))
            other = call_text("fw", *asked[:SHOWN]) if asked else f'search({json.dumps(" ".join(look.terms[0]))}, plane="binding")'
            lookup, more = found if found and found[0].startswith("fw(") else (other, 0)
        elif look.lines or look.script:
            row = {"kind": kind, "lines": [], "args": range(len(b.args))}
            found = held_names(b, words_of(look.script), None) if look.script else in_lines(b, row, read_lines(path), look.lines)
            found = [n for n in found if b.args[n].startswith("fw ")]
            lookup, more = listed(b, found) if found else (whole, 0)
        else:
            lookup, more = whole, 0
        return Hit("output", kind, path, lookup, more)
    return None


def source_hit(b: Boundary, repo: Path, path: str, look: Look) -> Hit | None:
    if os.path.basename(path).startswith("Kconfig"):
        return None                             # it defines options: their help, type and defaults are in no fact
    files = b.head["files"]
    key = os.path.relpath(path, repo) if path.startswith(f"{repo}{os.sep}") else path
    row = files.get(key)
    if row is None or (look.script and not look.inline) or digest(path) != row["version"]:
        return None
    fresh: dict[str, bool] = {key: True}

    def current(n: int) -> bool:
        """Whether every file that states a thing is as it was built: a node is set in several."""
        for k, r in files.items():
            if n in r["args"] and k not in fresh:
                fresh[k] = digest(k if os.path.isabs(k) else repo / k) == r["version"]
        return all(fresh[k] for k, r in files.items() if n in r["args"])

    if look.terms:
        found = searched(b, look.terms, {n for n in row["args"] if current(n)})
    else:
        named = held_names(b, words_of(look.script), set(row["args"])) if look.script else []
        named = named or in_lines(b, row, read_lines(path), look.lines)
        named = [n for n in dict.fromkeys(named) if current(n)]
        found = listed(b, named) if named else None
    return Hit("source", row["kind"], path, *found) if found else None


def binding_file(name: str) -> bool:
    return name.endswith(BINDING_FILES)


def in_folder(b: Boundary, repo: Path, folder: str, look: Look) -> list[str]:
    """The sources a search of a folder is about, when it looks at binding sources only: by its file filter, or by what is there."""
    if not look.terms:
        return []
    if look.only:
        kinds = [x for g in look.only for x in re.split(r"[*{},/]+", g) if x.strip(".")]
        if not kinds or not all(binding_file(x) or x.strip(".") in SEARCH_KINDS for x in kinds):
            return []
    else:
        n = 0
        for _, dirs, names in os.walk(folder):
            dirs[:] = [d for d in dirs if d != ".git"]
            n += len(names)
            if n > SCANNED or not all(binding_file(x) for x in names):
                return []
    under = folder.rstrip(os.sep) + os.sep
    paths = [k if os.path.isabs(k) else str(repo / k) for k in b.head["files"]]
    return [p for p in paths if p.startswith(under) and binding_file(os.path.basename(p))]


def find(b: Boundary, repo: Path, looks: list[Look]) -> tuple[Hit, Look] | None:
    for look in looks:
        for path in look.paths:
            hit = document_hit(b, path, look)
            if hit is None and b.matched:
                hit = output_hit(b, path, look)
                if hit is None and look.program not in ELF_READERS:
                    inside = in_folder(b, repo, path, look) if os.path.isdir(path) else [path]
                    hit = next((h for p in inside if (h := source_hit(b, repo, p, look))), None)
            if hit:
                return hit, look
    return None


def plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def web_hit(b: Boundary, urls: Iterable[str]) -> Hit | None:
    """A document held, by its file's name or, for a PDF, by the part's."""
    for url in urls:
        name = url.split("?")[0].split("#")[0].rstrip("/").rsplit("/", 1)[-1]
        stem, pdf = plain(re.sub(r"(?i)\.pdf$", "", name)), name.lower().endswith(".pdf")
        for d in b.head["documents"] if stem else ():
            names = {plain(re.sub(r"\.pdf$", "", w)) for w in d["words"] if len(w) > 3}
            if stem in names and (pdf or "datasheet" in url.lower()):
                return Hit("web", d["role"], url, d["whole"], 0, d)
    return None


# ---------------------------------------------------------------- the session: what it edited, asked, missed and was denied

class Session:
    """One file a session, a row an event, each written at once: hooks of parallel calls never lose each other's rows."""

    def __init__(self, atlas: Path, event: Mapping[str, Any]):
        self.path = atlas / SESSIONS / (re.sub(r"[^A-Za-z0-9_-]", "_", str(event.get("session_id") or "none")) + ".jsonl")
        self.agent = event.get("agent_id")

    def rows(self) -> list[dict]:
        out = []
        try:
            for line in self.path.read_bytes().splitlines():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        except OSError:
            pass
        return out

    def add(self, did: str, **row: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"at": now(), "did": did, **({"agent": self.agent} if self.agent else {}), **row}, ensure_ascii=False)
        with open(self.path, "ab", buffering=0) as f:
            f.write(text.encode("utf-8") + b"\n")


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")       # as the server's miss log writes it


def asked_lately(rows: list[dict], agent: str | None) -> bool:
    """Whether this agent asked the atlas a moment ago. What it opens then is what the answer left it wanting; a denial only costs a turn."""
    last = max((r["at"] for r in rows if r["did"] == "lookup" and r.get("agent") == agent), default=None)
    return last is not None and 0 <= time.time() - time.mktime(time.strptime(last, "%Y-%m-%dT%H:%M:%S")) < ASKED_S


def subject(text: Any) -> set[str]:
    words = " ".join(map(str, text)) if isinstance(text, list) else str(text)
    return {w.lower().removeprefix("config_") for w in words_of(words)}


def missed(stores: Path, rows: list[dict]) -> list[tuple[dict, bool]]:
    """The session's lookups that ended in part or not covered, by the server's miss log; whether each is the last one made."""
    asked: dict[str, dict] = {}
    for r in rows:
        if r["did"] == "lookup":
            asked[json.dumps([r["tool"], r["args"]], sort_keys=True)] = r
    if not asked:
        return []
    try:
        with open(stores / MISSES, "rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - TAIL))
            log = f.read().splitlines()
    except OSError:
        return []
    last = [r for r in rows if r["did"] == "lookup"][-1]
    out = []
    for line in log:
        try:
            m = json.loads(line)
            r = asked.get(json.dumps([m["tool"], m["args"]], sort_keys=True))
            if r and m["time"] >= r["at"]:
                out.append((r, r is last))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def released(hit: Hit, look: Look | None, misses: list[tuple[dict, bool]]) -> bool:
    """Whether a read is about what a lookup missed. A read that names no subject is about the subject its file holds, or, right after
    the lookup, the one the lookup named, in a file that could hold it."""
    for r, last in misses:
        text = next((r["args"][k] for k in ASKED if r["args"].get(k)), "")
        about = subject(text)
        if not about:
            continue
        if look and look.terms:
            if any(about <= set(t) or set(t) <= about for t in (subject(t) for t in look.terms)):
                return True
        elif hit.doc:
            names = {plain(w) for w in hit.doc["words"]}
            if any(plain(w) in names for w in about) or (last and hit.kind == "schematic" and r["tool"] in ("net", "about")):
                return True
        else:
            config = "CONFIG_" in str(text)
            fits = {"code": hit.kind in ("elf", "init"), "net": False}.get(r["tool"], hit.kind != "elf" and config == (hit.kind == "config"))
            if (last and fits) or about <= subject("\n".join(read_lines(hit.target))):
                return True
    return False


# ---------------------------------------------------------------- firmware built or flashed by hand

def rule_for(command: str) -> str | None:
    """The message of the rule in `plugin/rules/` a command breaks. The same files serve the suite's rule engine."""
    for path in sorted(RULES.glob("block-*.md")):
        _, front, message = path.read_text(encoding="utf-8").split("---\n", 2)
        pattern = re.search(r"^pattern: (.*)$", front, re.M).group(1)
        if re.search(pattern, command, re.I):
            return message.strip()
    return None


def run_folder(words: list[str], folder: str) -> tuple[str, set[str]]:
    """Where a make, ninja or cmake command builds, and the targets it names."""
    targets, rest = set(), iter(words[1:])
    for w in rest:
        if w in ("-C", "--build", "--directory"):
            folder = at(folder, next(rest, "."))
        elif w.startswith("-C") and len(w) > 2:
            folder = at(folder, w[2:])
        elif w in ("-j", "-f", "--target", "-t"):
            value = next(rest, "")
            targets |= {value} if w == "--target" else set()
        elif not w.startswith("-") and "=" not in w:
            targets.add(w)
    return folder, targets


def declared_build(atlas: Path, repo: Path, command: str, cwd: str) -> bool:
    """Whether a command is the build a target of atlas.toml declares (`build`): nRF5 SDK, STM32Cube and bare CMSIS have no common one."""
    import tomllib
    targets = tomllib.loads((atlas / "atlas.toml").read_text(encoding="utf-8")).get("targets") or []
    for build in [t["build"] for t in targets if t.get("build")]:
        text = build if isinstance(build, str) else shlex.join(build)
        for want in segments(text, str(repo)):
            for s in segments(command, cwd):
                if not s.words or not want.words or os.path.basename(s.words[0]) != os.path.basename(want.words[0]):
                    continue
                if os.path.basename(s.words[0]) in RUNNERS:
                    folder, named = run_folder(s.words, s.folder)
                    declared, theirs = run_folder(want.words, want.folder)
                    if folder == declared and named <= theirs | set(PRODUCT_TARGETS):
                        return True
                elif s.folder == want.folder and set(want.words) <= set(s.words):
                    return True
    return False


def hand_build(atlas: Path, repo: Path, command: str, cwd: str) -> tuple[str, bool] | None:
    """The denial of a firmware build or flash by hand, and whether the command carries the override."""
    if not BUILD_WORDS.search(command):
        return None
    marked = MARK in command
    bare = re.sub(rf"\b{MARK}\s*", "", command)
    message = next((m for s in segments(bare, cwd) if BUILD_WORDS.search(s.text) and (m := rule_for(s.text))), None)
    if message is None and declared_build(atlas, repo, bare, cwd):
        message = rule_for("west build")
    return (message, marked) if message else None


# ---------------------------------------------------------------- the decision

def call_key(tool: str, inp: Mapping[str, Any], agent: str | None) -> str:
    same = {k: inp.get(k) for k in SAME_CALL.get(tool, inp)}
    return hashlib.sha1(json.dumps([tool, same, agent], sort_keys=True).encode()).hexdigest()[:16]


def denial(hit: Hit, tool: str) -> str:
    more = f" ({hit.more} more names in the file)" if hit.more else ""
    return f"{DENIED}; {hit.lookup} answers this{more}. A repeat passes{', to edit it' if hit.row == 'source' and tool == 'Read' else ''}."


def boundaries_of(stores: Path, repo: Path, make: bool = True) -> Iterator[Boundary]:
    """The boundaries to judge by, one a target: none without a store, for one its check refuses, or while it is being made."""
    for store, matched in picks(stores, repo):
        try:
            b = Boundary(store, matched)
            if b.head["signature"] == signature(store):
                if not b.head["refused"]:
                    yield b
                continue
        except (OSError, ValueError, KeyError):
            pass
        if make:
            prepare(store, repo)


def decide(event: Mapping[str, Any], atlas: Path, repo: Path, stores: Path) -> str | None:
    """The reason to deny a call, or None to let it through."""
    tool, inp = str(event.get("tool_name") or ""), event.get("tool_input") or {}
    cwd = str(event.get("cwd") or repo)
    session = Session(atlas, event)
    if tool.startswith(SERVER):
        session.add("lookup", tool=tool[len(SERVER):], args=inp)
        return None
    if tool in EDIT_TOOLS:
        name = inp.get("file_path") or inp.get("notebook_path")
        if name:
            session.add("edit", files=[at(cwd, str(name))])
        return None
    command = str(inp.get("command") or "") if tool == "Bash" else ""
    if command:
        built = hand_build(atlas, repo, command, cwd)
        if built:
            message, marked = built
            session.add("hand build" if marked else "denied build", command=command[:200])
            if not marked:
                return message
    looks, written = looks_of(tool, inp, cwd)
    if written:
        session.add("edit", files=sorted(set(written))[:SCANNED])
    urls = [str(inp.get("url") or "")] if tool == "WebFetch" else re.findall(r"https?://[^\s'\"<>|;)]+", command) \
        if re.search(r"\b(curl|wget)\b", command) else []
    if not looks and not urls:
        return None
    judged, hit, look = False, None, None
    for b in boundaries_of(stores, repo):
        judged = True
        found = find(b, repo, looks)
        hit, look = found if found else (web_hit(b, urls), None)
        if hit:
            break
    if not judged:
        return None
    if hit is None:
        for path in {p for x in looks for p in x.paths if p.lower().endswith(".pdf") and os.path.isfile(p)}:
            session.add("not held", target=path)
        return None
    rows = session.rows()
    if hit.target in {f for r in rows if r["did"] == "edit" for f in r["files"]}:
        return None
    key = call_key(tool, inp, session.agent)
    said = {"row": hit.row, "call": tool, "target": hit.target, "lookup": hit.lookup, "key": key}
    if any(r["did"] == "denied" and r["key"] == key for r in rows):
        session.add("override", **said)
    elif asked_lately(rows, session.agent):
        session.add("after a lookup", **said)
    elif released(hit, look, missed(stores, rows)):
        session.add("after a miss", **said)
    else:
        session.add("denied", **said)
        return denial(hit, tool)
    return None


FUNCTION = re.compile(r"^[A-Za-z_][^;=]*?\b(\w+)\s*\([^;]*$")


def function_of(b: Boundary, text: list[str], found: Mapping[int, set[int]]) -> str | None:
    """The function of the image a read is about: of those its lines are in, the one with most of what is searched, then with most lines.
    A definition begins at the margin, and its body ends at one."""
    inside: dict[str, list[set[int]]] = {}
    for n, which in found.items():
        for k in range(min(n, len(text)) - 1, -1, -1):
            x = text[k]
            m = FUNCTION.match(x)
            if m and m[1].lower() in b.code:
                inside.setdefault(b.code[m[1].lower()], []).append(which)
            if m or (x.startswith("}") and k < n - 1):
                break
    return max(inside, key=lambda f: weight(inside[f]), default=None)


def weight(found: Iterable[set[int]]) -> tuple[int, int]:
    found = list(found)
    return len(set().union(*found)), len(found)


def telling(word: str) -> bool:
    """Whether a word is a name of code and not a word of a sentence: `ucHeap`, `HAL_InitTick`."""
    return len(word) > 3 and ("_" in word.strip("_") or re.search(r"[a-z][A-Z]", word) is not None)


def shared(path: str, folders: Iterable[str]) -> int:
    """How deep the folder is that a path has in common with the nearest of these."""
    parts = Path(path).parts
    return max((sum(1 for _ in itertools.takewhile(lambda x: x[0] == x[1], zip(parts, Path(f).parts))) for f in folders), default=0)


def beside_build(b: Boundary, built: Mapping[str, str], path: str) -> bool:
    """Whether what is no source of the image belongs to it all the same: a header or a folder of them beside its sources, or a file of its
    build, a copy of the build included."""
    if path.lower().endswith(UNITS):
        return False            # a source the image was not built from
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    near = {folder + os.sep, os.path.dirname(folder) + os.sep}
    return any(folder == os.path.dirname(o["path"]) for o in b.head["outputs"]) or \
        any(os.path.dirname(u) + os.sep in near or os.path.dirname(os.path.dirname(u)) + os.sep in near for u in built) or \
        any(digest(os.path.join(folder, os.path.basename(o["name"]))) == o["version"] for o in b.head["outputs"])


def held_by(b: Boundary, built: Mapping[str, str], path: str, look: Look) -> str | None:
    """The name, or the source, by which `code` holds what a read is after."""
    under = [path] if path in built else [p for p in built if look.terms and p.startswith(path.rstrip(os.sep) + os.sep)]
    if not under and not (look.terms and os.path.exists(path) and beside_build(b, built, path)):
        return None
    named = [b.code[w.lower()] for t in look.terms for w in t if w.lower() in b.code and (under or telling(w))]
    if named and (len(look.terms) == 1 or not under):
        return named[0]
    if not under or len(under) > FEW:
        return named[0] if named else None
    found: dict[str, tuple[list[str], dict[int, set[int]]]] = {}       # by source: its text, and which patterns each line has
    for p in sorted(under):
        text, lines = read_lines(p), {}
        if look.terms:
            for n, x in enumerate(text, 1):
                if which := {i for i, t in enumerate(look.terms) if all(w in x for w in t)}:
                    lines[n] = which
        elif look.lines:
            lines = {n: set() for n in range(look.lines[0], min(look.lines[1], len(text)) + 1)}
        if lines or len(under) == 1:
            found[p] = text, lines
    if not found:
        return named[0] if named else None
    source = max(found, key=lambda p: weight(found[p][1].values()))
    return function_of(b, *found[source]) or (named[0] if named else built[source])


def output_within(b: Boundary, folder: str, look: Look) -> str | None:
    """The lookup for a search of a folder that takes in a text output of the build, when a whole name it looks for is held."""
    if not look.terms or not os.path.isdir(folder):
        return None
    words = [w for t in look.terms for w in t if telling(w)]
    wanted, left_out = [g for g in look.only if not g.startswith("!")], [g[1:] for g in look.only if g.startswith("!")]
    for o in b.head["outputs"]:
        name = os.path.basename(o["path"])
        named = [n for n in held_names(b, words, None) if b.args[n].startswith("fw ")]
        if o["kind"] == "elf" or not named or (wanted and not any(fnmatch.fnmatch(name, g.rsplit("/", 1)[-1]) for g in wanted)):
            continue
        own = [o["path"]] if o["path"].startswith(folder.rstrip(os.sep) + os.sep) else []
        for path in [*own, os.path.join(folder, o["name"]), *(os.path.join(d, o["name"]) for d in subfolders(folder))]:
            inside = os.path.relpath(path, folder)
            if not any(fnmatch.fnmatch(inside, g) for g in left_out) and os.path.isfile(path) and digest(path) == o["version"]:
                return listed(b, named)[0]
    return None


def subfolders(folder: str) -> list[str]:
    try:
        with os.scandir(folder) as entries:
            return sorted(e.path for e in itertools.islice(entries, SCANNED) if e.is_dir())
    except OSError:
        return []


def hint(event: Mapping[str, Any], atlas: Path, repo: Path, stores: Path) -> str | None:
    """What to tell an agent that reads code of the build before it asked the atlas anything: the lookup that holds it. Once a session."""
    tool, cwd = str(event.get("tool_name") or ""), str(event.get("cwd") or repo)
    if tool not in ("Read", "Grep", "Bash"):
        return None
    looks, session = looks_of(tool, event.get("tool_input") or {}, cwd)[0], Session(atlas, event)
    rows = session.rows() if looks else []
    if not looks or any(r["did"] in ("lookup", "denied", "hint") and r.get("agent") == session.agent for r in rows):
        return None
    edited = {f for r in rows if r["did"] == "edit" for f in r["files"]}
    judged = [(b, {str(repo / u): u for u in b.units}) for b in boundaries_of(stores, repo, make=False) if b.matched]
    for look in looks:
        for path in look.paths:
            if path in edited or not f"{path}{os.sep}".startswith(f"{repo}{os.sep}") or not os.path.exists(path):
                continue
            # a store a target: a name many images have is asked of the image whose sources are nearest to what is read
            near = sorted(judged, key=lambda x: -shared(path, x[1])) if len(judged) > 1 else judged
            for b, built in near:
                name = held_by(b, built, path, look)
                lookup = call_text("code", name) if name else getattr(output_hit(b, path, look, copies=True), "lookup", None) or \
                    output_within(b, path, look)
                if lookup is None:
                    continue
                if len(judged) > 1:
                    lookup = f"{lookup[:-1]}, image={json.dumps(target_of(b.store))})"
                session.add("hint", call=tool, target=path, lookup=lookup)
                return (f"Before you answer, ask embarch-atlas {lookup}: it holds this as the image was built from it. "
                        "What you read by hand has no address to cite; its rows do.")
    return None


# ---------------------------------------------------------------- an engineer's answer, never stored unseen

class Relayed(NamedTuple):
    action: str
    row: dict | None        # None when the command does not show it
    atlas: Path | None = None       # the one the command names


def relays(command: str, cwd: str) -> list[Relayed]:
    """The answers and waivers a shell line would store. A row counts as shown when it is there word for word: after the verb, in a
    here-document, or echoed into it."""
    if "relay" not in command:
        return []
    out, echoed, hidden = [], None, "$(" in command or "`" in command
    here = [(m[3], bool(m[1])) for m in HERE_ROW.finditer(command)]
    for s in segments(command, cwd):
        name, text = os.path.basename(s.words[0]) if s.words else "", " ".join(s.words)
        at_verb = next((n + 1 for n, w in enumerate(s.words) if w in ANSWERS and "relay" in s.words[:n]), None)
        if name in QUIET:
            echoed = shown_row(command, s.words[1:]) if name in ("echo", "printf") else None
            continue
        if at_verb:
            row = shown_row(command, s.words[at_verb:]) or echoed
            if row is None and here:
                body, quoted = here.pop(0)
                row = as_row(body) if quoted or not EXPANDED.search(body) else None
            given = next((x for n, w in enumerate(s.words) if w.startswith("--atlas-dir") for x in [w.partition("=")[2] or s.words[n + 1]]), None)
            out.append(Relayed(s.words[at_verb - 1], row, Path(at(s.folder, given)) if given else None))
        elif INVOKED.search(text) or (name.rstrip("0123456789.") in SCRIPTS and INVOKED.search(command)):
            out.append(Relayed("answer", None))
        echoed = None
    return out or ([Relayed("answer", None)] if hidden and INVOKED.search(command) else [])


def as_row(text: str) -> dict | None:
    try:
        row = json.loads(text)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def shown_row(command: str, words: Iterable[str]) -> dict | None:
    """The row among a command's words, unless the shell would still change it."""
    return next((row for w in words if (row := as_row(w)) and (f"'{w}'" in command or not EXPANDED.search(w))), None)


def relayed(event: Mapping[str, Any], atlas: Path | None) -> tuple[str, str] | None:
    """What the engineer decides of a call that would store his answer: ("ask", what is stored), or ("deny", how to show it to him)."""
    tool, inp = str(event.get("tool_name") or ""), event.get("tool_input") or {}
    cwd = str(event.get("cwd") or os.getcwd())
    command = str(inp.get("command") or "") if tool == "Bash" else ""
    files = shell_looks(command, cwd)[1] if "engineer" in command else [str(inp.get("file_path") or "")] if tool in EDIT_TOOLS else []
    found = relays(command, cwd)
    if any(r.row is None for r in found):
        return "deny", ("embarch-atlas: the engineer must see the answer he is asked to allow. Run `embarch-atlas relay answer '<row as JSON>'` "
                        "(or `relay waive`) by itself, with the whole row in the command.")
    if found:
        return "ask", "\n\n".join(shown_card(r.atlas or atlas, r) for r in found)
    if any(ANSWER_FILE.search(f) for f in files):
        return "ask", "This writes the engineer's own answers by hand, past the checks of `embarch-atlas relay`."
    return None


def shown_card(atlas: Path | None, r: Relayed) -> str:
    try:
        from . import relay
        return relay.card(atlas, r.action, r.row)
    except Exception:       # no store, or a row the verb will refuse: he sees it as it is
        return f"Store this as the engineer's own answer? relay {r.action} {json.dumps(r.row, ensure_ascii=False)}"


def unquoted(event: Mapping[str, Any]) -> dict:
    """The call without the engineer's words, which may name a build or a file."""
    inp = event["tool_input"]
    return {**event, "tool_input": {**inp, **({"command": QUOTED.sub("''", str(inp["command"]))} if inp.get("command") else {})}}


def reply(decision: str, reason: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                              "permissionDecisionReason": reason}}, ensure_ascii=False)


def beside(text: str) -> str:
    """The call passes, and the agent reads a line beside its result."""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text}}, ensure_ascii=False)


def hook(raw: str, atlas_dir: str | None = None, stores_dir: str | None = None) -> str:
    """The hook's reply to one event. Whatever goes wrong, the call passes and the error is in the session's file; an engineer's answer
    is asked for all the same."""
    atlas, event, asked, told = None, {}, None, None
    try:
        event = json.loads(raw or "{}")
        given = Path(atlas_dir) if atlas_dir else Path(stores_dir).parent if stores_dir else None
        where = project(event)
        repo, atlas = where if where else (Path(str(event.get("cwd") or os.getcwd())), given)
        atlas = given or atlas
        asked = relayed(event, atlas)
        if atlas is None:
            return reply(*asked) if asked else ""
        reason = decide(unquoted(event) if asked else event, atlas, Path(repo), Path(stores_dir) if stores_dir else atlas / STORES)
        if not asked and not reason:
            told = hint(event, atlas, Path(repo), Path(stores_dir) if stores_dir else atlas / STORES)
        if asked and not reason:
            Session(atlas, event).add("asked" if asked[0] == "ask" else "hidden answer", tool=event.get("tool_name"))
    except Exception as e:
        try:
            Session(atlas, event).add("error", why=f"{type(e).__name__}: {e}")
        except Exception:
            print(f"embarch-atlas hand-read-hook: {type(e).__name__}: {e}", file=sys.stderr)
        if asked is None and isinstance(event, dict) and INVOKED.search(str((event.get("tool_input") or {}).get("command") or "")):
            asked = "ask", "This may store an answer in the engineer's name, and the hook could not read it."
        reason = None
    return reply("deny", reason) if reason else reply(*asked) if asked else beside(told) if told else ""


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--prepare"]:
        write_boundary(Path(argv[1]), Path(argv[2]))
        (Path(argv[1]) / f".{BOUNDARY}.lock").unlink(missing_ok=True)
        return 0
    given = dict(zip(argv[::2], argv[1::2]))
    out = hook(sys.stdin.read(), given.get("--atlas-dir"), given.get("--stores"))
    if out:
        print(out)
    return 0


# ---------------------------------------------------------------- the verbs

def cmd_boundary(args) -> int:
    """The boundary of every target's store at the commit checked out: the hook judges by all of them."""
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    from . import common, project as pj
    atlas = common.atlas_dir(args.atlas_dir)
    repo = Path(args.repo) if args.repo else pj.fw_dir(atlas, pj.load_config(atlas))
    picked = [store for store, _ in picks(atlas / STORES, repo)]
    if not picked:
        print("boundary: no store")
        return 2
    with ThreadPoolExecutor(max(1, min(len(picked) - 1, os.cpu_count() or 1))) as pool:     # a process each beside this one
        others = [pool.submit(subprocess.run, preparing(store, repo)[0], env=preparing(store, repo)[1], check=True) for store in picked[1:]]
        heads = [write_boundary(picked[0], repo)]
        for store, other in zip(picked[1:], others):
            other.result()
            heads.append(Boundary(store, True).head)
    for store, head in zip(picked, heads):
        print(f"{store.name}: " + (f"refused, so nothing is blocked: {head['refused']}" if head["refused"] else
                                   f"{len(head['files'])} binding sources, {len(head['documents'])} documents, {len(head['outputs'])} build outputs"))
    return 0


def cmd_bypass(args) -> int:
    from . import common
    counts: dict[str, int] = {}
    asked = sessions = 0
    for path in sorted((common.atlas_dir(args.atlas_dir) / SESSIONS).glob("*.jsonl")):
        rows = [r for r in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if r["at"] >= (args.since or "")]
        sessions += bool(rows)
        for r, after in zip(rows, [*rows[1:], {}]):
            counts[r["did"]] = counts.get(r["did"], 0) + 1
            asked += r["did"] == "denied" and after.get("did") == "lookup"
    print(f"{sessions} sessions")
    for did, n in sorted(counts.items()):
        print(f"  {did:14s} {n}" + (f", {asked} followed by a lookup" if did == "denied" else ""))
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("boundary", help="make the hook's boundary of each target's store that answers now: what it may block, or why nothing is")
    p.add_argument("--repo", help="the firmware checkout whose commit picks the store (default: the configured one)")
    p.set_defaults(func=cmd_boundary)
    h = sub.add_parser("hand-read-hook", help="the plugin's hook: reads one call on stdin and denies it once when a lookup answers it")
    h.set_defaults(func=lambda args: main([]))
    u = sub.add_parser("bypass", help="what the hook did, over all sessions: denials, overrides, builds by hand, errors")
    u.add_argument("--since", help="only from this date on (YYYY-MM-DD)")
    u.set_defaults(func=cmd_bypass)


if __name__ == "__main__":
    sys.exit(main())
