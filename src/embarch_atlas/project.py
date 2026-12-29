"""Project config and atlas bookkeeping: `init <fw>` and `status`.

`init` writes `<fw>/embarch/atlas/atlas.toml` (DESIGN.md "atlas.toml") and never
overwrites one that exists. What it cannot know (schematic board labels, the
Zephyr board and app of each target, the MCU part) is left as commented
examples, with the candidates it found listed beside them: the labels and the
target list are the engineer's call.

`status` lists `atlases/*/atlas.json`, says which one matches the firmware
repo's HEAD (recorded in `current.json`) and which are stale: an atlas is stale
when HEAD differs from its commit, or `inventory/manifest.json` or a board PDF
no longer hashes to what its stamp recorded.

`load_config(atlas_dir)` is the one reader of `atlas.toml` for every module.
"""
from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

from . import common

CONFIG_NAME = "atlas.toml"
DEFAULT_SOURCES = "embarch/hardware"
# An EDA tool named as a word in the PDF's Creator or Producer. `Acrobat Web Capture` is not OrCAD Capture and
# `Allegro MicroSystems` is a chip vendor; a substring match took a 4-page application note for a schematic.
EDA_TOOL = re.compile(r"\b(?:altium|orcad|eeschema|kicad|xpedition|pads|allegro\b(?!\s*micro)|"
                      r"(?<!web\s)(?<!screen\s)capture)\b", re.I)


# --------------------------------------------------------------------------- config

def load_config(atlas_dir: Path) -> dict[str, Any]:
    """Parse `<atlas_dir>/atlas.toml`. Raises FileNotFoundError with the fix in the message."""
    path = Path(atlas_dir) / CONFIG_NAME
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found; run `embarch-atlas init <fw>` first")
    with open(path, "rb") as f:
        return tomllib.load(f)


FW_ENV = "EMBARCH_ATLAS_FW"


def configured_fw(atlas_dir: Path, cfg: dict[str, Any]) -> Path:
    """The firmware repo `atlas.toml` names: `[project] fw`, else the atlas dir's grandparent (`<fw>/embarch/atlas`)."""
    fw = (cfg.get("project") or {}).get("fw")
    return Path(fw) if fw else Path(atlas_dir).resolve().parents[1]


def _git_path(cwd: str, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--path-format=absolute", *args],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return os.path.realpath(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


@functools.lru_cache(maxsize=64)
def _worktree_top(configured: str, cwd: str) -> str | None:
    common_dir = _git_path(cwd, "--git-common-dir")
    if common_dir is None or common_dir != _git_path(configured, "--git-common-dir"):
        return None
    return _git_path(cwd, "--show-toplevel")


def resolve_fw(configured: Path, cwd: Path | None = None) -> Path:
    """The firmware checkout this process works on. `EMBARCH_ATLAS_FW`, when set, wins. Otherwise, when the
    working directory is inside a git worktree of the configured repo (same `git rev-parse --git-common-dir`),
    that worktree's top; anywhere else, the configured repo unchanged. `atlas.toml` is never edited."""
    env = os.environ.get(FW_ENV)
    if env:
        return Path(env)
    top = _worktree_top(str(configured), str(cwd or Path.cwd()))
    return Path(top) if top else configured


def fw_dir(atlas_dir: Path, cfg: dict[str, Any]) -> Path:
    """The firmware checkout for this process: the configured repo, or the worktree the process runs in (`resolve_fw`)."""
    return resolve_fw(configured_fw(atlas_dir, cfg))


def sources_dir(atlas_dir: Path, cfg: dict[str, Any]) -> Path:
    """Where the engineer drops documents: `[project] sources`, relative to fw unless absolute."""
    src = Path((cfg.get("project") or {}).get("sources") or DEFAULT_SOURCES)
    return src if src.is_absolute() else fw_dir(atlas_dir, cfg) / src


def board_pdf(atlas_dir: Path, cfg: dict[str, Any], name: str) -> Path:
    """A board's PDF: absolute as given, else in the sources folder, else (when the file is not there) in the
    library; the sources folder's path when neither has it."""
    p = Path(name or "")
    if p.is_absolute():
        return p
    here = sources_dir(atlas_dir, cfg) / p
    if here.is_file():
        return here
    from . import library
    lib = library.library_dir(atlas_dir, cfg)
    return lib / p if lib is not None and (lib / p).is_file() else here


def board_entries(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for b in cfg.get("boards") or [] if b.get("label")]


# --------------------------------------------------------------------------- init

def find_west_topdir(start: Path) -> Path | None:
    """Nearest directory at or above `start` holding `.west/`."""
    start = start.resolve()
    for d in (start, *start.parents):
        if (d / ".west").is_dir():
            return d
    return None


def _pdf_creator(path: Path) -> str:
    """The PDF's Creator and Producer, space separated."""
    try:
        out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, errors="replace", timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return " ".join(line.split(":", 1)[1].strip() for line in out.splitlines() if line.startswith(("Creator:", "Producer:")))


def _pdf_head(path: Path) -> str:
    """The text of the first three pages."""
    try:
        return subprocess.run(["pdftotext", "-l", "3", "-enc", "UTF-8", str(path), "-"], capture_output=True, text=True,
                              errors="replace", timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def pdf_has_net_info(path: Path) -> bool:
    """True when the outline carries a `Nets` section (an Altium/OrCAD Smart PDF with net information)."""
    try:
        import pymupdf
        with pymupdf.open(path) as doc:
            return any(title.strip() == "Nets" for _, title, _ in doc.get_toc(simple=True))
    except Exception:  # noqa: BLE001 - a PDF PyMuPDF cannot open simply has no net info
        return False


def schematic_evidence(path: Path, creator: str | None = None, head: str | None = None) -> str | None:
    """What makes this PDF a schematic, or None. The one test, for `inventory` and for `init`'s board hint:
    an EDA tool named as a word in the Creator or Producer, `.SchDoc` in the first pages' text, or net
    information in the outline. `creator` and `head` are read from the file when not given."""
    m = EDA_TOOL.search(_pdf_creator(path) if creator is None else creator)
    if m:
        return f"EDA tool {m.group(0)!r} in the PDF creator"
    if ".schdoc" in (_pdf_head(path) if head is None else head).lower():
        return ".SchDoc in the text"
    return "net information in the outline" if pdf_has_net_info(path) else None


def _schematic_candidates(sources: Path) -> list[str]:
    """PDFs in the sources dir that show schematic evidence (a hint for [[boards]], not a decision)."""
    if not sources.is_dir():
        return []
    found = []
    for p in sorted(sources.rglob("*.pdf")):
        if any(part.startswith(".") for part in p.relative_to(sources).parts):
            continue
        if schematic_evidence(p):
            found.append(p.relative_to(sources).as_posix())
    return found


def _app_candidates(fw: Path) -> list[str]:
    """Directories (up to three levels down) holding a `prj.conf`: likely Zephyr apps."""
    out = []
    for depth in ("*/prj.conf", "*/*/prj.conf", "*/*/*/prj.conf"):
        for p in fw.glob(depth):
            rel = p.parent.relative_to(fw)
            if any(part.startswith(".") or part in ("build", "embarch") for part in rel.parts):
                continue
            out.append(rel.as_posix())
    return sorted(set(out))


def _board_candidates(fw: Path) -> list[str]:
    """Zephyr board names defined in this repo (`boards/**/board.yml`)."""
    names = []
    for p in sorted((fw / "boards").glob("**/board.yml")) if (fw / "boards").is_dir() else []:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("name:"):
                names.append(s.split(":", 1)[1].strip().strip("'\""))
                break
    return sorted(set(names))


def _q(s: str) -> str:
    """A TOML basic string (JSON's escapes are a subset of TOML's)."""
    return json.dumps(s, ensure_ascii=False)


def render_config(fw: Path, west_topdir: Path | None, sources_rel: str, sources_exists: bool,
                  schematics: list[str], apps: list[str], zboards: list[str]) -> str:
    L = [
        "# embarch-atlas project config (DESIGN.md \"atlas.toml\"). Written by `embarch-atlas init`; edit freely.",
        "# Paths are local to this machine. Nothing here is ever fetched.",
        "",
        "[project]",
        f"fw = {_q(str(fw))}  # the firmware git repo",
    ]
    if west_topdir:
        L.append(f"west_topdir = {_q(str(west_topdir))}  # the west workspace holding .west/")
    else:
        L.append("# west_topdir = \"/abs/path/to/ws\"  # no .west/ found above fw: set the west workspace here")
    note = "" if sources_exists else " (does not exist yet: create it and drop the documents there)"
    L += [
        f"sources = {_q(sources_rel)}  # where the engineer drops documents, relative to fw{note}",
        "",
        "[mcu]",
        "# part = \"<MPN prefix>\"            # family: picks SVD/RM and finds the MCU on the schematic by MPN prefix",
        "# svd = \"/abs/path/to/part.svd\"    # local file, never fetched",
        "# cubemx_db = \"/abs/path/to/db/mcu\" # optional, the engineer's local install",
        "",
        "# One [[boards]] per schematic PDF; the label is the engineer's name for the board (\"A\", \"B\", \"main\").",
    ]
    L.append("# Schematic PDFs found in sources: " + (", ".join(schematics) if schematics else "none"))
    L += [
        "# [[boards]]",
        "# label = \"A\"",
        "# pdf = \"<file in sources>\"",
        "",
        "# One [[targets]] per firmware build an atlas can be pinned to.",
    ]
    L.append("# Apps found (dirs with prj.conf): " + (", ".join(apps) if apps else "none"))
    L.append("# Zephyr boards defined in this repo: " + (", ".join(zboards) if zboards else "none"))
    L += [
        "# [[targets]]",
        "# name = \"core\"",
        "# board = \"<zephyr board>\"",
        "# app = \"apps/<app>\"",
        "# schematic_boards = [\"A\", \"B\"]    # which schematic boards make up this product",
        "# extra_args = []                    # extra `west build` arguments",
        "",
    ]
    return "\n".join(L)


NO_ATLAS_HEAD = "# No hardware atlas is built yet"
NO_ATLAS_MAP = (
    NO_ATLAS_HEAD + "\n\n"
    "`CLAUDE.local.md` imports this file, and `embarch-atlas join` replaces it with the real map once an atlas's\n"
    "commit is HEAD. Until then there is no atlas: do not answer a hardware question (pin, net, part, register,\n"
    "limit, timing) from memory; say there is no atlas and ask the engineer.\n\n"
    "Next: `/atlas-translate-docs` turns the hardware documents under the sources dir into distillations, then\n"
    "`/atlas-build` builds the atlas for HEAD and joins it. First fill in `atlas.toml` (`[mcu]`, `[[boards]]`, `[[targets]]`).\n"
)


# What a 1.0 session loads: each load writes it from the store it made. `MAP.md` is atlas 0.x's and stays as 0.x left it.
STORE_MAP = "STORES.md"
NO_STORE_MAP = (
    NO_ATLAS_HEAD + "\n\n"
    "Do not answer a hardware question (pin, net, part, register, limit, timing) from memory: say there is no atlas.\n"
    "Next: `/atlas-build`.\n"
)


def init(fw: Path, atlas_dir: Path | None = None, sources_rel: str = DEFAULT_SOURCES) -> tuple[Path, bool]:
    """Write atlas.toml unless it exists, and placeholder maps where there are none, so a session before the first
    atlas is told there is none. Returns (path, written)."""
    fw = fw.resolve()
    adir = Path(atlas_dir).resolve() if atlas_dir else fw / "embarch" / "atlas"
    path = adir / CONFIG_NAME
    if not (adir / "MAP.md").exists():
        common.write_text(adir / "MAP.md", NO_ATLAS_MAP)
    if not (adir / STORE_MAP).exists():
        from . import states
        if states.stores_mod.store_dirs(states.root_of(adir)):
            states.write_map(adir)
        else:
            common.write_text(adir / STORE_MAP, NO_STORE_MAP)
    if path.exists():
        return path, False
    sources = fw / sources_rel
    text = render_config(fw, find_west_topdir(fw), sources_rel, sources.is_dir(),
                         _schematic_candidates(sources), _app_candidates(fw), _board_candidates(fw))
    tomllib.loads(text)  # never write a file we cannot read back
    common.write_text(path, text)
    return path, True


def _git_ignored(fw: Path, path: Path) -> bool | None:
    try:
        r = subprocess.run(["git", "-C", str(fw), "check-ignore", "-q", str(path)], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(r.returncode)


IMPORT_LINE = f"@embarch/atlas/{STORE_MAP}"
OLD_IMPORT = "@embarch/atlas/MAP.md"        # atlas 0.x's
LOCAL_MEMORY = "CLAUDE.local.md"


def wire_session_map(fw: Path) -> list[str]:
    """Make every Claude Code session in `fw` load the current atlas map, touching no tracked file.

    `<fw>/CLAUDE.local.md` gets the import line (in the place of atlas 0.x's, appended, or in a new file), and the
    file is added to `.git/info/exclude` unless git already ignores it. Returns what changed.
    """
    fw = fw.resolve()
    changed: list[str] = []
    mem = fw / LOCAL_MEMORY
    text = mem.read_text(encoding="utf-8") if mem.is_file() else ""
    if OLD_IMPORT in text.split():
        mem.write_text(re.sub(rf"(?<!\S){re.escape(OLD_IMPORT)}(?!\S)", IMPORT_LINE, text), encoding="utf-8")
        changed.append(f"{mem}: import {IMPORT_LINE} in the place of {OLD_IMPORT}")
    elif IMPORT_LINE not in text.split():
        head = "" if text else "# Local only (git-excluded). Loads the hardware atlas map every session; written by embarch-atlas.\n"
        sep = "" if not text or text.endswith("\n") else "\n"
        mem.write_text(text + sep + head + IMPORT_LINE + "\n", encoding="utf-8")
        changed.append(f"{mem}: import {IMPORT_LINE}")
    if _git_ignored(fw, mem) is False:
        exclude = fw / ".git" / "info" / "exclude"
        if exclude.parent.is_dir():
            with open(exclude, "a", encoding="utf-8") as f:
                f.write("# added by embarch-atlas: loads the atlas map every session\n" + LOCAL_MEMORY + "\n")
            changed.append(f"{exclude}: {LOCAL_MEMORY}")
    return changed


MCP_FILE = ".mcp.json"
MCP_NAME = "embarch-atlas"


def wire_mcp(fw: Path, command: str = "embarch-atlas") -> list[str]:
    """Register the atlas MCP server for sessions in `fw` through a git-excluded `.mcp.json`.

    Merges into an existing `.mcp.json` (other servers are kept), sets `alwaysLoad` so the
    atlas tools skip deferred tool search, and excludes the file unless git ignores it or
    already tracks it (a tracked one is edited in place and reported, never excluded).
    Claude Code asks the engineer to approve a project server on first use.
    """
    fw = fw.resolve()
    changed: list[str] = []
    path = fw / MCP_FILE
    data = {}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8")) or {}
        except ValueError:
            return [f"{path}: not valid JSON, left untouched"]
    servers = data.setdefault("mcpServers", {})
    want = {"type": "stdio", "command": command,
            "args": ["--atlas-dir", str(fw / "embarch" / "atlas"), "mcp"], "alwaysLoad": True}
    if servers.get(MCP_NAME) != want:
        servers[MCP_NAME] = want
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        changed.append(f"{path}: server {MCP_NAME} (alwaysLoad)")
    tracked = subprocess.run(["git", "-C", str(fw), "ls-files", "--error-unmatch", MCP_FILE],
                             capture_output=True).returncode == 0
    if tracked:
        changed.append(f"{path} is tracked by git: the server entry is a local edit to review")
    elif _git_ignored(fw, path) is False:
        exclude = fw / ".git" / "info" / "exclude"
        if exclude.parent.is_dir():
            with open(exclude, "a", encoding="utf-8") as f:
                f.write("# added by embarch-atlas: the atlas MCP server for local sessions\n" + MCP_FILE + "\n")
            changed.append(f"{exclude}: {MCP_FILE}")
    return changed


# --------------------------------------------------------------------------- status

def git_head(fw: Path) -> tuple[str | None, bool]:
    """(HEAD sha, working tree dirty) of the fw repo; (None, False) when it is not a git repo."""
    try:
        head = subprocess.run(["git", "-C", str(fw), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30)
        if head.returncode != 0:
            return None, False
        dirty = subprocess.run(["git", "-C", str(fw), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=60)
        return head.stdout.strip(), bool(dirty.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return None, False


def _current_schematic_shas(atlas_dir: Path, cfg: dict[str, Any]) -> dict[str, str | None]:
    """label -> sha256 of the board PDF today (None when the file is gone)."""
    out: dict[str, str | None] = {}
    for b in board_entries(cfg):
        p = board_pdf(atlas_dir, cfg, b.get("pdf") or "")
        out[b["label"]] = common.sha256_file(p) if p.is_file() else None
    return out


def joined_stamp(atlas: Path, stamp: dict[str, Any]) -> dict[str, Any]:
    """The stamp, with the documents and schematics the atlas's last `join` read (`inputs.json`) in
    place of the build's: a join after a document or schematic change makes the atlas fresh again,
    and `atlas.json` itself is never edited."""
    try:
        inp = common.read_json(atlas / "inputs.json")
    except (OSError, ValueError):
        return stamp
    out = dict(stamp)
    if "sources" in inp:
        out["sources"] = inp["sources"]
    if "answers" in inp:
        out["answers"] = inp["answers"]
    if inp.get("schematics"):
        out["schematics"] = {**(stamp.get("schematics") or {}), **inp["schematics"]}
    if inp.get("missing_boards"):
        out["missing_boards"] = list(inp["missing_boards"])
    return out


def target_board(cfg: dict[str, Any], target: str | None) -> str | None:
    """The Zephyr board `atlas.toml` now names for `target` (None: none named, or `no_board`)."""
    for t in cfg.get("targets") or []:
        if t.get("name") == target and not t.get("no_board"):
            return t.get("board") or None
    return None


def atlas_state(atlas_dir: Path, stamp: dict[str, Any], head: str | None,
                manifest_sha: str | None, schematic_shas: dict[str, str | None],
                cfg: dict[str, Any] | None = None) -> list[str]:
    """Reasons an atlas is stale; empty when it is fresh. `cfg` (atlas.toml) lets an atlas that has no
    build see that its target has since gained a board."""
    from . import coverage
    why = []
    if head and stamp.get("commit") != head:
        why.append("commit differs from HEAD")
    if common.no_build(stamp) and cfg:
        board = target_board(cfg, stamp.get("target"))
        if board:
            why.append(f"this atlas has no build and target {stamp.get('target')} now names board {board}: "
                       "run `embarch-atlas build` (it supersedes this atlas)")
    if "sources" in stamp and stamp.get("sources") != manifest_sha:
        if not manifest_sha:
            why.append("inventory/manifest.json missing")
        elif stamp.get("sources") is None:
            why.append("built before inventory/manifest.json existed")
        else:
            why.append("inventory/manifest.json changed")
    if stamp.get("answers") != coverage.answers_fingerprint(atlas_dir):
        why.append("a document was confirmed or rejected since the last join (inventory/answers.toml): run `embarch-atlas join`")
    for label, sha in sorted((stamp.get("schematics") or {}).items()):
        if label in schematic_shas and schematic_shas[label] != sha:
            why.append(f"board {label} PDF changed")
    for label in stamp.get("missing_boards") or []:
        why.append(f"board {label} is declared but has no netlist, so the atlas does not cover it "
                   f"(embarch-atlas schematic <pdf> --board {label}, then join)")
    if why:
        from . import bump                       # why the atlas did not follow HEAD: a bump running, stopped or failed
        b = bump.stale_reason(atlas_dir, stamp.get("target"), head)
        if b:
            why.append(b)
    return why


def status(atlas_dir: Path) -> dict[str, Any]:
    """Collect the atlas list and update current.json. Returns what it found."""
    atlas_dir = Path(atlas_dir)
    try:
        cfg = load_config(atlas_dir)
    except FileNotFoundError:
        cfg = {}
    main_fw = configured_fw(atlas_dir, cfg)
    fw = resolve_fw(main_fw)
    head, dirty = git_head(fw)
    man = atlas_dir / "inventory" / "manifest.json"
    manifest_sha = common.sources_fingerprint(man)
    sch = _current_schematic_shas(atlas_dir, cfg) if cfg else {}
    from . import bump
    rows = []
    for stamp_path in sorted((atlas_dir / "atlases").glob("*/atlas.json")):
        try:
            stamp = joined_stamp(stamp_path.parent, common.read_json(stamp_path))
        except (OSError, ValueError) as e:
            rows.append({"atlas": stamp_path.parent.name, "error": str(e)})
            continue
        joining = bump.joining(atlas_dir, stamp_path.parent, stamp)   # the previous atlas stays current meanwhile
        rows.append({
            "atlas": stamp_path.parent.name,
            "board": stamp.get("board"),
            "commit": stamp.get("commit"),
            "matches_head": bool(head) and stamp.get("commit") == head and not joining,
            "joining": joining,
            "stale": atlas_state(atlas_dir, stamp, head, manifest_sha, sch, cfg),
            "no_build": common.no_build(stamp),
        })
    current = {"commit": head, "matches": [{"atlas": r["atlas"], "board": r["board"], "stale": r["stale"]}
                                           for r in rows if r.get("matches_head")]}
    cur_path = atlas_dir / "current.json"
    old = common.read_json(cur_path) if cur_path.is_file() else None
    if head and old != current:
        common.write_json(cur_path, current)
    if head:
        mark_map(atlas_dir, head, rows)
    return {"fw": str(fw), "fw_configured": str(main_fw), "fw_is_worktree": fw.resolve() != Path(main_fw).resolve(),
            "head": head, "dirty": dirty, "manifest_sha256": manifest_sha, "atlases": rows,
            "current": current, "bump": {"hooks": bump.installed(atlas_dir, main_fw), "last": bump.read_state(atlas_dir)}}


STALE_MARK = "> **Stale:**"
MAP_HEAD = re.compile(r"^# (\S+@[0-9a-f]{12}): hardware atlas")


def mark_map(atlas_dir: Path, head: str, rows: list[dict[str, Any]]) -> bool:
    """Keep the session's `<atlas_dir>/MAP.md` honest: while the atlas it describes is stale (HEAD moved
    past its commit, or a source changed), its first line says so and names /atlas-update; the line
    goes again once that atlas is fresh. Only that line changes, so the rest stays byte-stable.
    Returns whether the file was rewritten."""
    path = Path(atlas_dir) / "MAP.md"
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    body = lines[1:] if lines and lines[0].startswith(STALE_MARK) else lines
    m = MAP_HEAD.match(body[0]) if body else None
    if not m:
        return False
    row = next((r for r in rows if r.get("atlas") == m.group(1)), None)
    why = (row or {}).get("stale") or ([] if row else ["no stamp for this atlas in atlases/"])
    new = body
    if why:
        new = [f"{STALE_MARK} {'; '.join(why)} (HEAD `{head[:12]}`); this map describes `{m.group(1)}`. "
               f"Say so when you use it, and run `/atlas-update` for the current commit.\n"] + body
    if new == lines:
        return False
    common.write_text(path, "".join(new))
    return True


# --------------------------------------------------------------------------- CLI

def _cmd_init(args) -> int:
    fw = Path(args.fw)
    if not fw.is_dir():
        print(f"init: {fw} is not a directory", file=sys.stderr)
        return 2
    path, written = init(fw, Path(args.atlas_dir) if args.atlas_dir else None, args.sources)
    for line in wire_session_map(fw) + wire_mcp(fw):
        print(f"wired: {line}")
    if not written:
        print(f"{path} exists; left untouched")
        return 0
    print(f"wrote {path}")
    cfg = load_config(path.parent)
    wt = (cfg.get("project") or {}).get("west_topdir")
    print(f"  west_topdir: {wt or 'not found (set it by hand)'}")
    print("  next: set [mcu] part, add one [[boards]] per schematic PDF and one [[targets]] per build")
    print("  then, optional: `embarch-atlas hook install <target>` bumps the atlas after every commit, checkout, "
          "merge or rebase, once HEAD has been quiet a while (log embarch/atlas/bump/log)")
    if _git_ignored(fw.resolve(), path.parent) is False:
        print(f"  warning: {path.parent} is not git-ignored in {fw}; add it to .git/info/exclude", file=sys.stderr)
    return 0


def _cmd_status(args) -> int:
    adir = common.atlas_dir(args.atlas_dir)
    st = status(adir)
    head = st["head"]
    print(f"atlas dir: {adir}")
    wt = f" (worktree; atlas.toml names {st['fw_configured']})" if st["fw_is_worktree"] else ""
    print(f"fw: {st['fw']}{wt}  HEAD {head[:12] if head else '(not a git repo)'}{'  (working tree dirty: not in any atlas)' if st['dirty'] else ''}")
    print(f"inventory/manifest.json: {st['manifest_sha256'][:12] if st['manifest_sha256'] else 'missing'}")
    if not st["atlases"]:
        print("no atlases yet (atlases/*/atlas.json)")
    for r in st["atlases"]:
        if "error" in r:
            print(f"  {r['atlas']}: unreadable stamp: {r['error']}")
            continue
        tag = "current" if r["matches_head"] else "joining" if r.get("joining") else "       "
        state = "stale: " + "; ".join(r["stale"]) if r["stale"] else "fresh"
        print(f"  {tag} {r['atlas']}  board={r['board'] or 'none (no build)'}  {state}")
        if r.get("no_build"):
            print(f"          no build: {r['no_build']}")
            print("          absent for that reason: " + "; ".join(n for n, _ in common.NO_BUILD_ABSENT))
            print("          reduced, empty is absence not a pass: " + "; ".join(n for n, _ in common.NO_BUILD_DEGRADED))
    if head:
        m = st["current"]["matches"]
        print("current.json: " + (", ".join(x["atlas"] for x in m) if m else "no atlas matches HEAD"))
    from .platform import status_lines
    for line in status_lines(adir):
        print(line)
    b = st["bump"]
    print("bump on HEAD moves: " + (f"hooks {', '.join(b['hooks'])}" if b["hooks"] else
                                    "off (`embarch-atlas hook install <target>` turns it on)"))
    for t, s in sorted(b["last"].items()):
        print(f"  last bump of {t}: {s.get('result')} at {str(s.get('head') or '?')[:12]} "
              f"({s.get('finished') or 'since ' + str(s.get('started'))}, {s.get('via')})"
              + (f": {s['reason']}" if s.get("reason") else ""))
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("init", help="write <fw>/embarch/atlas/atlas.toml with defaults (never overwrites)")
    p.add_argument("fw", help="the firmware git repo")
    p.add_argument("--sources", default=DEFAULT_SOURCES, help=f"documents dir, relative to fw (default {DEFAULT_SOURCES})")
    p.set_defaults(func=_cmd_init)
    p = sub.add_parser("status", help="atlases, which one matches HEAD (current.json), which are stale")
    p.set_defaults(func=_cmd_status)
