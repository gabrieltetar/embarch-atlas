from __future__ import annotations

import difflib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import common
from . import usedfiles as UF
from .treehash import blob_id

FRESH, STALE, UNKNOWN = "fresh", "stale", "unknown"
DTS_SUFFIXES = (".dts", ".dtsi", ".overlay")
CONF_ROLES = ("conf",)
SCOPE_OF_ROLE = {"dts": "devicetree", "conf": "kconfig", "kconfig": "kconfig", "tu": "code", "header": "code"}
LOC = re.compile(r"\bfw:([^\s:()\[\],]+):(\d+)")
_STAT: dict[str, tuple[tuple[int, int], str | None]] = {}
_BLOBS: dict[tuple[str, str], str | None] = {}

BLOCK_OPEN = re.compile(r"^\s*(?:(\w+)\s*:\s*)?(&\w+|&\{[^}]*\}|/|[\w@,.+-]+)\s*\{")
PROP = re.compile(r"^\s*([\w,#.+?-]+)\s*(=\s*(.*?))?;\s*$")
BROAD = re.compile(r"^\s*(#\s*(include|define|undef|if|ifdef|ifndef|else|elif|endif)\b|/delete-node/|/delete-property/|/include/)")
CONF_LINE = re.compile(r"^\s*(?:CONFIG_(\w+)=(.*)|#\s*CONFIG_(\w+) is not set)\s*$")


def _stat_key(p: Path) -> tuple[int, int] | None:
    try:
        s = p.stat()
    except OSError:
        return None
    return (s.st_mtime_ns, s.st_size)


def current_blob(path: Path) -> str | None:
    key = _stat_key(path)
    if key is None:
        return None
    hit = _STAT.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    try:
        b = blob_id(path.read_bytes())
    except OSError:
        b = None
    _STAT[str(path)] = (key, b)
    return b


def blob_text(fw: Path, oid: str | None) -> str | None:
    if not oid:
        return None
    k = (str(fw), oid)
    if k not in _BLOBS:
        try:
            r = subprocess.run(["git", "-C", str(fw), "cat-file", "blob", oid], capture_output=True, timeout=20)
            _BLOBS[k] = r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            _BLOBS[k] = None
    return _BLOBS[k]


@dataclass
class DtsParse:
    keys: dict[tuple[str, str], str] = field(default_factory=dict)
    at_line: dict[int, tuple[str, str]] = field(default_factory=dict)
    broad: set[str] = field(default_factory=set)
    ok: bool = True


def parse_dts(text: str) -> DtsParse:
    out = DtsParse()
    stack: list[str] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"//.*$", "", raw)
        if BROAD.match(line):
            out.broad.add(line.strip())
            continue
        s = line.strip()
        if not s:
            continue
        m = BLOCK_OPEN.match(line)
        if m:
            label, name = m.group(1), m.group(2)
            key = label or (name[1:] if name.startswith("&") else name.split("@")[0] if name != "/" else "/")
            stack.append(key)
            rest = line[m.end():].strip()
            if rest.startswith("};"):
                stack.pop()
            continue
        if s.startswith("};") or s == "}":
            if stack:
                stack.pop()
            else:
                out.ok = False
            continue
        m = PROP.match(line)
        if m and stack:
            k = (stack[-1], m.group(1))
            out.keys[k] = (m.group(3) or "").strip()
            out.at_line[n] = k
    if stack:
        out.ok = False
    return out


def parse_conf(text: str) -> tuple[dict[str, str], dict[int, str]]:
    vals, at = {}, {}
    for n, line in enumerate(text.splitlines(), 1):
        m = CONF_LINE.match(line)
        if m:
            sym = m.group(1) or m.group(3)
            vals[sym] = m.group(2) if m.group(1) else "n"
            at[n] = sym
    return vals, at


def changed_lines(old: str, new: str) -> set[int]:
    out: set[int] = set()
    sm = difflib.SequenceMatcher(a=old.splitlines(), b=new.splitlines(), autojunk=False)
    for tag, i1, i2, _j1, _j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            out.update(range(i1 + 1, i2 + 1))
    return out


@dataclass
class Change:
    path: str
    roles: set[str]
    why: str
    old: str | None = None
    new: str | None = None


class Freshness:

    def __init__(self, atlas_dir: Path, atlas: Path, fw: Path | None = None):
        self.atlas_dir, self.atlas = Path(atlas_dir), Path(atlas)
        path = self.atlas / UF.FW_FILE
        self.known = path.is_file()
        rows = UF.read(path) if self.known else []
        self.rows = rows
        self.files: dict[str, dict] = {}
        for r in rows:
            if r.get("project") == UF.FW_PROJECT:
                e = self.files.setdefault(r["path"], {"blob": r.get("blob"), "roles": set(), "after_build": False})
                e["roles"].add(r["role"])
                e["after_build"] = e["after_build"] or bool(r.get("after_build"))
        self.lists = {r["path"]: r for r in rows if r.get("project") == UF.LIST_PROJECT and r.get("image") == UF.APP}
        if fw is None:
            from . import project
            try:
                cfg = project.load_config(self.atlas_dir)
            except (FileNotFoundError, OSError, ValueError):
                cfg = {}
            fw = project.fw_dir(self.atlas_dir, cfg)
        self.fw = Path(fw)
        self._changes: dict[str, Change] | None = None
        self._dts: dict[str, tuple[DtsParse | None, DtsParse | None]] = {}
        self._kc_closure: dict[str, str] | None = None
        self._kc_direct: dict[str, str] | None = None
        self._stamp: dict | None = None

    def stamp(self) -> dict:
        if self._stamp is None:
            try:
                self._stamp = common.read_json(self.atlas / "atlas.json")
            except (OSError, ValueError):
                self._stamp = {}
        return self._stamp

    def changes(self) -> dict[str, Change]:
        if self._changes is None:
            out = {}
            for rel, e in sorted(self.files.items()):
                now = current_blob(self.fw / rel)
                if e["after_build"]:
                    out[rel] = Change(rel, e["roles"], "edited after the build read it")
                elif now is None and e["blob"] is not None:
                    out[rel] = Change(rel, e["roles"], "deleted")
                elif now != e["blob"]:
                    out[rel] = Change(rel, e["roles"], "edited, not built")
            for rel in self.picked_by_name():
                out[rel] = Change(rel, {"dts" if rel.endswith(DTS_SUFFIXES) else "conf"}, "new, picked up by name, not built")
            self._changes = out
        return self._changes

    def picked_by_name(self) -> list[str]:
        st = self.stamp()
        board, app = st.get("board"), st.get("app")
        if not board or not self.known:
            return []
        b = str(board).split("/")[0].split("@")[0]
        quals = str(board).replace("/", "_").replace("@", "_")
        app = app or "."
        cands = [f"{app}/app.overlay", f"{app}/{b}.overlay", f"{app}/boards/{b}.overlay", f"{app}/boards/{quals}.overlay",
                 f"{app}/boards/{b}.conf", f"{app}/boards/{quals}.conf", f"{app}/prj_{b}.conf", f"{app}/{b}.conf"]
        out = []
        for c in cands:
            rel = os.path.normpath(c)
            if rel not in self.files and (self.fw / rel).is_file():
                out.append(rel)
        return out

    def _texts(self, rel: str) -> tuple[str | None, str | None]:
        e = self.files.get(rel)
        old = blob_text(self.fw, e["blob"]) if e and not e["after_build"] else None
        try:
            new = (self.fw / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            new = None
        if e and old is None and not e["after_build"] and current_blob(self.fw / rel) == e["blob"]:
            old = new
        return old, new

    def _dts_pair(self, rel: str) -> tuple[DtsParse | None, DtsParse | None]:
        if rel not in self._dts:
            old, new = self._texts(rel)
            self._dts[rel] = (parse_dts(old) if old is not None else None, parse_dts(new) if new is not None else None)
        return self._dts[rel]

    def dts_touched(self) -> tuple[dict[tuple[str, str], str], list[str]]:
        touched: dict[tuple[str, str], str] = {}
        broad: list[str] = []
        for rel, ch in self.changes().items():
            if not rel.endswith(DTS_SUFFIXES):
                continue
            old, new = self._dts_pair(rel)
            if new is None and old is None:
                broad.append(rel)
                continue
            if old is None or new is None or not old.ok or not new.ok or old.broad != new.broad:
                if old is None and new is not None and new.ok and not new.broad:
                    for k in new.keys:
                        touched.setdefault(k, rel)
                    continue
                broad.append(rel)
                continue
            for k in set(old.keys) | set(new.keys):
                if old.keys.get(k) != new.keys.get(k):
                    touched.setdefault(k, rel)
        return touched, broad

    def kconfig_touched(self) -> dict[str, str]:
        if self._kc_closure is not None:
            return self._kc_closure
        direct: dict[str, str] = {}
        whole: list[str] = []
        for rel, ch in self.changes().items():
            if "conf" not in ch.roles and not rel.endswith(".conf"):
                if "kconfig" in ch.roles:
                    whole.append(rel)
                continue
            old, new = self._texts(rel)
            if old is None or new is None:
                whole.append(rel)
                continue
            a, _ = parse_conf(old)
            b, _ = parse_conf(new)
            for s in set(a) | set(b):
                if a.get(s) != b.get(s):
                    direct.setdefault(s, rel)
        syms = (common.read_json(self.atlas / "kconfig.json").get("symbols") or {}) if (self.atlas / "kconfig.json").is_file() else {}
        for rel in whole:
            for s, e in syms.items():
                if any(str(at).startswith(f"fw:{rel}:") for at in e.get("at") or []):
                    direct.setdefault(s, rel)
        out = dict(direct)
        rev: dict[str, set[str]] = {}
        for s, e in syms.items():
            names = set(re.findall(r"\b[A-Z][A-Z0-9_]+\b", " ".join(
                [str(e.get("dep") or "")] + [" ".join(map(str, x)) for k in ("sel", "imp", "def") for x in e.get(k) or []])))
            for n in names:
                rev.setdefault(n, set()).add(s)
        todo = list(direct)
        while todo:
            s = todo.pop()
            for t in rev.get(s, ()):
                if t not in out:
                    out[t] = out[s]
                    todo.append(t)
        self._kc_direct = direct
        self._kc_closure = out
        return out

    def edits(self) -> list[str]:
        if not self.known:
            return []
        touched, broad = self.dts_touched()
        self.kconfig_touched()
        direct = self._kc_direct or {}
        out = []
        for rel, c in sorted(self.changes().items()):
            if rel.endswith(DTS_SUFFIXES):
                what = (["every devicetree fact: an include, macro or delete directive changed"] if rel in broad
                        else [f"{k[0]} {k[1]}" for k, r in sorted(touched.items()) if r == rel])
            elif "conf" in c.roles or rel.endswith(".conf"):
                what = [f"CONFIG_{s}" for s, r in sorted(direct.items()) if r == rel]
            elif "kconfig" in c.roles:
                what = ["Kconfig definitions"]
            else:
                what = ["code"]
            out.append(f"{rel} ({', '.join(what) if what else c.why})")
        return out

    def loc_mark(self, rel: str, line: int) -> tuple[str, str | None]:
        if not self.known:
            return UNKNOWN, None
        e = self.files.get(rel)
        if e is None:
            return UNKNOWN, rel
        ch = self.changes()
        if rel.endswith(DTS_SUFFIXES):
            touched, broad = self.dts_touched()
            if broad:
                return STALE, broad[0]
            old, _ = self._dts_pair(rel) if rel in ch else (None, None)
            if old is None and rel not in ch:
                old = parse_dts(self._texts(rel)[1] or "")
            key = old.at_line.get(line) if old else None
            if key is None:
                return (STALE, rel) if rel in ch else (FRESH, None)
            if key in touched:
                return STALE, touched[key]
            return FRESH, None
        if "conf" in e["roles"] or rel.endswith(".conf"):
            old, new = self._texts(rel)
            src = old if old is not None else new
            sym = parse_conf(src or "")[1].get(line)
            kt = self.kconfig_touched()
            if sym is None:
                return (STALE, rel) if rel in ch else (FRESH, None)
            return (STALE, kt[sym]) if sym in kt else (FRESH, None)
        if rel not in ch:
            return FRESH, None
        c = ch[rel]
        old, new = self._texts(rel)
        if old is None or new is None or c.why != "edited, not built":
            return STALE, rel
        return (STALE, rel) if line in changed_lines(old, new) else (FRESH, None)

    def symbol_mark(self, sym: str) -> tuple[str, str | None]:
        if not self.known:
            return UNKNOWN, None
        kt = self.kconfig_touched()
        return (STALE, kt[sym]) if sym in kt else (FRESH, None)

    def dt_mark(self, labels: list[str], name: str, prop: str) -> tuple[str, str | None]:
        if not self.known:
            return UNKNOWN, None
        touched, broad = self.dts_touched()
        if broad:
            return STALE, broad[0]
        for k in [*labels, name.split("@")[0]]:
            if (k, prop) in touched:
                return STALE, touched[(k, prop)]
        return FRESH, None

    def _kinds(self, rel: str, c: Change) -> set[str | None]:
        kinds = {SCOPE_OF_ROLE.get(r) for r in c.roles}
        if rel.endswith(DTS_SUFFIXES):
            kinds.add("devicetree")
        if rel.endswith(".conf"):
            kinds.add("kconfig")
        return kinds

    def scope(self, kind: str) -> list[str]:
        return [f"{rel} ({c.why})" for rel, c in self.changes().items() if kind in self._kinds(rel, c)]

    def edited(self, kind: str) -> list[str]:
        return [rel for rel, c in self.changes().items() if kind in self._kinds(rel, c)]

    def unaffected(self, rel: str) -> list[str]:
        if not self.known:
            return []
        e = self.files.get(rel)
        if rel.endswith(DTS_SUFFIXES):
            return self.edited("devicetree")
        if (e and "conf" in e["roles"]) or rel.endswith(".conf"):
            return self.edited("kconfig")
        return [rel] if rel in self.changes() else []


_CACHE: dict[tuple[str, str, str], tuple[tuple, Freshness]] = {}


def for_atlas(atlas_dir: Path, atlas: Path | None) -> Freshness | None:
    if atlas is None:
        return None
    f = Freshness(atlas_dir, atlas)
    key = (str(Path(atlas_dir).resolve()), atlas.name, str(f.fw))
    sig = (_stat_key(atlas / UF.FW_FILE), tuple((rel, _stat_key(f.fw / rel)) for rel in sorted(f.files)),
           tuple(f.picked_by_name()))
    hit = _CACHE.get(key)
    if hit and hit[0] == sig:
        return hit[1]
    _CACHE[key] = (sig, f)
    return f


NEGATIVE = re.compile(r"(?i)(\bno node\b|\bis not a symbol\b|\bnot a symbol of this build\b|\bnot in \.config\b|\bnot found\b|"
                      r"\bno such\b|\bnot in this atlas\b|\bmatches no\b)")
WALK_START = re.compile(r"^\s*walk\b")
DT_TOOLS = ("dt_node", "pin_trace", "card", "net_trace", "parts")
KCONFIG_TOOLS = ("config",)


PREMARKED = re.compile(r"  \[(?:stale|fresh|unknown)\b[^\]]*\]$")


def unaffected_tag(files: list[str]) -> str:
    return f"fresh (unaffected by your edit to {', '.join(files)})"


def own_answer(text: str) -> str:
    lines = text.split("\n")
    end = next((i for i, ln in enumerate(lines) if WALK_START.match(ln)), len(lines))
    return "\n".join(lines[:end])


CHECKED = "; the working tree was checked against the build, file by file"


def footer(f: Freshness, cited: int, built: str | None = None) -> list[str]:
    ed = f.edits()
    if ed and built:
        return [f"freshness: changed since the pinned build ({f.atlas.name}): {'; '.join(ed)}. The {built} has them: "
                "dt_node and config answer from it; this answer's facts they feed are the pinned build's"]
    if ed:
        return [f"freshness: edited since the build, not built: {'; '.join(ed)}. The facts these feed are stale until the next "
                "EmbArch build; every other fact is unaffected"]
    if cited:
        return []
    name = f.stamp().get("id") or f.atlas.name
    return [f"freshness: fresh: no firmware input changed since the build ({name}){CHECKED}"]


def mark_lines(lines: list[str], f: Freshness | None) -> list[str]:
    if f is None or not f.known:
        return lines
    out = []
    for ln in lines:
        tags: list[str] = []
        for m in LOC.finditer(ln):
            mk, why = f.loc_mark(m.group(1), int(m.group(2)))
            ed = f.unaffected(m.group(1)) if mk == FRESH else []
            tag = unaffected_tag(ed) if ed else (None if mk == FRESH else (f"{mk} ({why})" if why else mk))
            if tag and tag not in tags:
                tags.append(tag)
        out.append(ln + "  [" + "; ".join(tags) + "]" if tags else ln)
    return out


def annotate(text: str, f: Freshness | None, tool: str, built: str | None = None) -> str:
    if f is None or not f.known:
        return text
    lines = text.split("\n")
    counts = {FRESH: 0, STALE: 0, UNKNOWN: 0}
    stale_files: list[str] = []
    spared: list[str] = []
    out = []
    for ln in lines:
        if PREMARKED.search(ln):
            out.append(ln)
            continue
        marks = []
        for m in LOC.finditer(ln):
            rel = m.group(1)
            mk, why = f.loc_mark(rel, int(m.group(2)))
            counts[mk] += 1
            if mk != FRESH:
                marks.append((mk, why))
            else:
                ed = f.unaffected(rel)
                if ed:
                    marks.append((FRESH, ed))
        sm = re.match(r"^CONFIG_(\w+)=", ln)
        if sm and tool in KCONFIG_TOOLS:
            mk, why = f.symbol_mark(sm.group(1))
            if mk == STALE and (mk, why) not in marks:
                marks.append((mk, why))
                counts[STALE] += 1
            elif mk == FRESH and not any(x[0] == STALE for x in marks) and f.edited("kconfig"):
                marks.append((FRESH, f.edited("kconfig")))
        if marks:
            seen = []
            for mk, why in marks:
                if mk == FRESH:
                    tag = unaffected_tag(why)
                    spared += [x for x in why if x not in spared]
                else:
                    tag = f"{mk} ({why})" if why else mk
                if tag not in seen:
                    seen.append(tag)
                if mk == STALE and why and why not in stale_files:
                    stale_files.append(why)
            ln = ln + "  [" + "; ".join(seen) + "]"
        out.append(ln)
    scope = {"dt_node": "devicetree", "pin_trace": "devicetree", "config": "kconfig"}.get(tool)
    tail = []
    total = sum(counts.values())
    if total:
        tail.append(f"freshness: {total} firmware facts cited: {counts[FRESH]} "
                    + (unaffected_tag(spared) if spared and counts[FRESH] else "fresh") + f", {counts[STALE]} stale"
                    + (f" ({', '.join(stale_files)}: edited, not built; the next EmbArch build refreshes them)" if stale_files else "")
                    + (f", {counts[UNKNOWN]} unknown (no build record)" if counts[UNKNOWN] else "")
                    + (CHECKED if not f.edits() and not counts[STALE] and not counts[UNKNOWN] else ""))
    if scope:
        sc = f.scope(scope)
        if sc and (not total or NEGATIVE.search(own_answer(text))):
            tail.append(f"freshness: the {scope} inputs changed since the build ({'; '.join(sc)}): "
                        "a node, property or symbol this answer does not show may exist now")
    tail += footer(f, total, built)
    body = "\n".join(out).rstrip("\n")
    return body + "\n" + "\n".join(tail) + "\n"
