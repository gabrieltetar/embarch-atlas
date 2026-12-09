from __future__ import annotations

import os
import re
from pathlib import Path

from .platformview import parse_binding

ALWAYS = {"compatible", "reg", "status", "label", "interrupts", "interrupt-parent", "interrupts-extended", "ranges",
          "pinctrl-names", "clocks", "clock-names", "power-domains", "phandle", "wakeup-source", "zephyr,deferred-init",
          "zephyr,pm-device-runtime-auto", "dmas", "dma-names", "io-channels", "io-channel-names"}
DTS_SUFFIXES = (".dts", ".dtsi", ".overlay")
NOW_IN_SHOWN = 3
_LABELLED = re.compile(r"([A-Za-z_][\w]*)\s*:\s*[\w,.+-]+(?:@[0-9a-fA-Fx]+)?\s*\{")
_COMPAT = re.compile(r'compatible\s*=\s*"([^"]+)"')
_REF_BLOCK = re.compile(r"&([A-Za-z_][\w]*)\s*\{")
_PROP = re.compile(r"\s*([#A-Za-z][\w,.+#-]*)\s*(?:=|$)")


def _strip_comments(text: str) -> str:
    return re.sub(r"//[^\n]*|/\*.*?\*/", " ", text, flags=re.S)


def _block(text: str, start: int) -> str:
    depth, i = 0, start
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    return text[start + 1:]


def _top_props(body: str) -> list[str]:
    flat, depth, out = [], 0, []
    for ch in body:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            flat.append(ch)
    return [m.group(1) for stmt in "".join(flat).split(";") if (m := _PROP.match(stmt)) and not m.group(1).startswith("#")]


def _dts_files(root: Path) -> list[Path]:
    out = []
    for dirpath, _dirs, files in os.walk(root):
        out += [Path(dirpath) / f for f in files if f.endswith(DTS_SUFFIXES)]
    return sorted(out)


def label_compatibles(zephyr_base: Path, files: list[Path] | None = None) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in files if files is not None else _dts_files(zephyr_base / "dts"):
        if not f.is_file():
            continue
        text = _strip_comments(f.read_text(encoding="utf-8", errors="replace"))
        for m in _LABELLED.finditer(text):
            c = _COMPAT.search(_block(text, m.end() - 1))
            if c and m.group(1) not in out:
                out[m.group(1)] = c.group(1)
    return out


def board_settings(board_files: list[Path]) -> list[tuple[str, str, str]]:
    out = []
    for f in board_files:
        text = _strip_comments(f.read_text(encoding="utf-8", errors="replace"))
        for m in _REF_BLOCK.finditer(text):
            for prop in _top_props(_block(text, m.end() - 1)):
                out.append((m.group(1), prop, f.name))
    return out


class Bindings:
    def __init__(self, zephyr_base: Path):
        self.by_file: dict[str, dict] = {}
        self.by_compat: dict[str, dict] = {}
        self.path_of: dict[str, Path] = {}
        for dirpath, _dirs, files in sorted(os.walk(zephyr_base / "dts" / "bindings")):
            for name in sorted(files):
                if name.endswith((".yaml", ".yml")):
                    b = parse_binding((Path(dirpath) / name).read_text(encoding="utf-8", errors="replace"))
                    self.by_file.setdefault(name, b)
                    if b.get("compatible") and str(b["compatible"]) not in self.by_compat:
                        self.by_compat[str(b["compatible"])] = b
                        self.path_of[str(b["compatible"])] = Path(dirpath) / name

    def properties(self, b: dict, seen: frozenset = frozenset()) -> dict:
        props = dict(b.get("properties") or {})
        for inc in b.get("include") or []:
            if inc in seen or inc not in self.by_file:
                continue
            for k, v in self.properties(self.by_file[inc], seen | {inc}).items():
                props.setdefault(k, v)
        return props

    def declared_in(self, prop: str, compatible: str) -> list[str]:
        out = []
        own = self.by_compat.get(compatible) or {}
        if prop in ((own.get("child_binding") or {}).get("properties") or {}):
            out.append(f"child-binding of {compatible}")
        for c, b in sorted(self.by_compat.items()):
            if c != compatible and prop in (b.get("properties") or {}):
                out.append(c)
        return out[:NOW_IN_SHOWN]


def check(zephyr_base: Path, board_files: list[Path], dts_inputs: list[Path] | None = None) -> list[dict]:
    labels = label_compatibles(zephyr_base, dts_inputs)
    bindings = Bindings(zephyr_base)
    out = []
    for label, prop, file in board_settings(board_files):
        compat = labels.get(label)
        b = bindings.by_compat.get(compat or "")
        if not compat or b is None or prop in ALWAYS or prop.endswith(("-gpios", "pinctrl-0", "pinctrl-1")):
            continue
        props = bindings.properties(b)
        if prop not in props:
            out.append({"rule": "dt-property-undeclared", "node": f"&{label}", "property": prop, "compatible": compat,
                        "file": file, "now_in": bindings.declared_in(prop, compat)})
        elif props[prop].get("deprecated"):
            out.append({"rule": "dt-property-deprecated", "node": f"&{label}", "property": prop, "compatible": compat,
                        "file": file, "now_in": []})
    return out


def board_files(worktree: Path, board_dir: str | None, app: str | None) -> list[Path]:
    files = []
    if board_dir and Path(board_dir).is_dir():
        files += [p for p in sorted(Path(board_dir).iterdir()) if p.suffix in DTS_SUFFIXES]
    for base in ([worktree / app, worktree / app / "boards"] if app else []):
        if base.is_dir():
            files += [p for p in sorted(base.iterdir()) if p.suffix == ".overlay"]
    return files


def sentence(f: dict) -> str:
    where = f" (now in {', '.join(f['now_in'])})" if f.get("now_in") else ""
    if f["rule"] == "dt-property-undeclared":
        return f"{f['node']} sets `{f['property']}`, which {f['compatible']} does not declare{where} ({f['file']})"
    return f"{f['node']} sets `{f['property']}`, which {f['compatible']} marks deprecated ({f['file']})"


def emit(L, stamp: dict, ad: Path, atlas: Path | None = None) -> None:
    b = stamp.get("build") or {}
    zb = b.get("zephyr_base")
    ev = (b.get("from_worktree") or {})
    if not stamp.get("platform") or not zb or not Path(zb).is_dir() or not b.get("worktree"):
        return
    from .common import real_ad
    from . import usedfiles as UF
    wt = (real_ad(ad) / b["worktree"]).resolve()
    atlas = atlas if atlas is not None else real_ad(ad) / "atlases" / str(stamp.get("id"))
    dts = [Path(zb) / r["path"] for r in UF.read(atlas / UF.FILE) if r["role"] == "dts" and r["project"] ==
           (stamp["platform"].get("zephyr") or {}).get("project")]
    for f in check(Path(zb), board_files(wt, ev.get("board_dir"), stamp.get("app")), dts or None):
        L.emit(f["rule"], [f"dt:{f['node']}"], sentence(f), variant=f["property"],
               values={"property": f["property"], "compatible": f["compatible"], "now_in": f["now_in"]},
               evidence=[{"src": f["file"], "says": f"{f['property']} set"}])
