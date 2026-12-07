"""From a ref's diff to atlas entities, without a build (DESIGN.md "Work in flight"): rung `path` (the file exists on the
ref, mapped to a module by the code plane's own `module_of`) and rung `text` (a closed list of tokens read on the lines
the ref adds: devicetree labels and status, Kconfig symbols, CMake gates, kernel definition macros, includes, calls and
devicetree references). Everything is read from git objects; nothing is checked out. It reads text: a line under an
`#if` that is off still counts, a macro the list does not hold is missed, a call through a pointer is invisible."""
from __future__ import annotations

import posixpath
import re
from pathlib import Path

from . import flightrefs
from .flightrefs import git
from .graph import module_of

NOTE = ("read from text, not from a build, unless evidence is built: a line under an #if that is off still counts, a "
        "macro outside the list is missed, a call through a function pointer is invisible")
SOURCE = re.compile(r"\.(c|cc|cpp|h|hpp)$")
DT_FILE = re.compile(r"\.(dts|dtsi|overlay)$")
CONF_FILE = re.compile(r"(^|/)([\w.-]*\.conf|[\w.-]*_defconfig)$")
KCONFIG_FILE = re.compile(r"(^|/)Kconfig[\w.-]*$")
CMAKE_FILE = re.compile(r"(^|/)CMakeLists\.txt$|\.cmake$")
DOC_FILE = re.compile(r"\.(md|rst|txt|adoc|pdf|png|svg|jpg)$|(^|/)(docs?|doc)/", re.I)
BUILD_DIRS = (".github/", ".gitlab/", "ci/", ".ci/")
HOST_DIRS = ("tools/", "scripts/", "host/", "desktop/")
ENTRY = [
    (re.compile(r"\bK_THREAD_DEFINE\s*\(\s*(\w+)"), "thread"),
    (re.compile(r"\bSYS_INIT\s*\(\s*(\w+)"), "init"),
    (re.compile(r"\bSYS_INIT_NAMED\s*\(\s*(\w+)"), "init"),
    (re.compile(r"\bDEVICE_DT_INST_DEFINE\s*\(\s*(\w+)"), "device"),
    (re.compile(r"\bDEVICE_DT_DEFINE\s*\(\s*([^,]+?)\s*,"), "device"),
    (re.compile(r"\bBT_GATT_SERVICE_DEFINE\s*\(\s*(\w+)"), "callback"),
    (re.compile(r"\bSHELL_CMD_REGISTER\s*\(\s*(\w+)"), "shell"),
    (re.compile(r"\bSHELL_STATIC_SUBCMD_SET_CREATE\s*\(\s*(\w+)"), "shell"),
    (re.compile(r"\bK_WORK_DEFINE\s*\(\s*(\w+)"), "work"),
    (re.compile(r"\bK_WORK_DELAYABLE_DEFINE\s*\(\s*(\w+)"), "work"),
    (re.compile(r"\bK_TIMER_DEFINE\s*\(\s*(\w+)"), "timer"),
    (re.compile(r"\bZBUS_LISTENER_DEFINE\s*\(\s*(\w+)"), "callback"),
    (re.compile(r"\bZBUS_SUBSCRIBER_DEFINE\s*\(\s*(\w+)"), "callback"),
    (re.compile(r"\bSMF_CREATE_STATE\s*\(\s*(\w+)"), "state"),
]
INCLUDE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]')
DT_REF = re.compile(r"\bDT_(?:NODELABEL|ALIAS)\s*\(\s*(\w+)\s*\)")
DT_ALIAS = re.compile(r"\bDT_ALIAS\s*\(\s*(\w+)\s*\)")
CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "defined", "K_SECONDS", "K_MSEC", "K_FOREVER"}
CONF_SET = re.compile(r"^\s*CONFIG_([A-Z0-9_]+)\s*=\s*(\S+)")
KCONFIG_SYM = re.compile(r"^\s*(?:menu)?config\s+([A-Z0-9_]+)\s*$")
KCONFIG_DEFAULT = re.compile(r"^\s*default\s+(\S+)")
KCONFIG_DEPENDS = re.compile(r"^\s*depends\s+on\s+(.+?)\s*$")
CMAKE_IFDEF = re.compile(r"\b(target_sources_ifdef|zephyr_library_sources_ifdef|zephyr_sources_ifdef|"
                         r"add_subdirectory_ifdef)\s*\(\s*CONFIG_([A-Z0-9_]+)\s+([^)]*)\)", re.S)
CMAKE_PLAIN = re.compile(r"\b(target_sources|zephyr_library_sources|zephyr_sources|add_subdirectory)\s*\(([^)]*)\)", re.S)


class Ctx:
    def __init__(self, fw: Path, commit: str, graph: dict, features: dict | None, stamp: dict, kconfig: dict | None,
                 flow: dict | None, dt: dict | None):
        self.fw, self.commit = fw, commit
        self.graph = graph or {}
        self.modules = {n["id"]: n for n in self.graph.get("nodes") or [] if str(n.get("id", "")).startswith("code:")}
        self.feature_mods: list[tuple[str, str]] = []
        self.feature_dt: dict[str, str] = {}
        for f in (features or {}).get("features") or []:
            top = f["id"]
            for m in f.get("modules") or []:
                self.feature_mods.append((m["id"], top))
            for d in f.get("dt") or []:
                self.feature_dt.setdefault(d["id"], top)
        self.parent = {f["id"]: f.get("parent") for f in (features or {}).get("features") or []}
        self.app = (stamp.get("app") or "").strip("/")
        wt = ((stamp.get("build") or {}).get("from_worktree") or {})
        self.dts_inputs = [p.strip("/") for p in wt.get("dts_inputs_in_worktree") or []]
        self.symbols = (kconfig or {}).get("symbols") or {}
        self.fragments = [f.split(":", 1)[1] if f.startswith("fw:") else f for f in (kconfig or {}).get("fragments") or []
                          if not f.startswith("zephyr:")]
        self.functions: dict[str, set[str]] = {}
        for c in (flow or {}).get("calls") or []:
            self._fn(c.get("from"))
            for t in c.get("targets") or []:
                self._fn(t.get("to"))
        for e in (flow or {}).get("entries") or []:
            if e.get("module") and e.get("fn"):
                self.functions.setdefault(e["fn"], set()).add(e["module"])
        for m in self.modules.values():
            for fn in m.get("functions") or []:
                name = fn if isinstance(fn, str) else (fn or {}).get("name")
                if name:
                    self.functions.setdefault(name, set()).add(m["id"])
        self.aliases = {a: p for a, p in ((dt or {}).get("aliases") or {}).items()}
        self.labels = {}
        for path, n in ((dt or {}).get("nodes") or {}).items():
            for lab in n.get("labels") or []:
                self.labels[lab] = path
        self.roots = self._product_roots()
        self._trees: dict[str, list[str]] = {}
        self._blobs: dict[tuple[str, str], str | None] = {}

    def _fn(self, pair) -> None:
        if isinstance(pair, list) and len(pair) == 2 and pair[0] and pair[1]:
            self.functions.setdefault(pair[1], set()).add(pair[0])

    def _product_roots(self) -> set[str]:
        out = set()
        for mid, n in self.modules.items():
            if mid.startswith("code:fw:"):
                out.add(mid[len("code:fw:"):].split("/", 1)[0])
        if self.app:
            out.add(self.app.split("/", 1)[0])
        for p in self.dts_inputs:
            out.add(p.split("/", 1)[0])
        out |= {"apps", "app", "src", "lib", "drivers", "boards", "include", "subsys", "modules", "dts"}
        return out

    def tree(self, tip: str) -> list[str]:
        if tip not in self._trees:
            self._trees[tip] = [p for p in git(self.fw, "ls-tree", "-r", "--name-only", "-z", tip).split("\0") if p]
        return self._trees[tip]

    def blob(self, tip: str, path: str) -> str | None:
        k = (tip, path)
        if k not in self._blobs:
            try:
                self._blobs[k] = git(self.fw, "show", f"{tip}:{path}")
            except flightrefs.GitError:
                self._blobs[k] = None
        return self._blobs[k]

    def feature_of_module(self, mid: str) -> str | None:
        node = self.modules.get(mid)
        if node:
            for f in node.get("features") or []:
                fid = f["id"] if isinstance(f, dict) else f
                return self.top(fid)
        path = mid.split(":", 2)[2] if mid.count(":") >= 2 else mid
        best = None
        for fm, fid in self.feature_mods:
            if not fm.startswith("code:fw:"):
                continue
            fp = fm[len("code:fw:"):].rstrip("/")
            if path == fp or path.startswith(fp + "/"):
                if best is None or len(fp) > len(best[0]):
                    best = (fp, fid)
        return self.top(best[1]) if best else None

    def top(self, fid: str | None) -> str | None:
        seen = 0
        while fid and self.parent.get(fid) and seen < 4:
            fid, seen = self.parent[fid], seen + 1
        return fid


def classify(ctx: Ctx, path: str, tip: str) -> str:
    if path.startswith("tests/") or "/tests/" in path or _under_testcase(ctx, path, tip):
        return "test"
    if path.startswith(BUILD_DIRS) or path in ("west.yml", ".gitignore", ".clang-format"):
        return "build"
    if DOC_FILE.search(path) and not SOURCE.search(path):
        return "doc"
    top = path.split("/", 1)[0] if "/" in path else ""
    if path.startswith(HOST_DIRS) or (top and top not in ctx.roots):
        return "host"
    if not top and not (KCONFIG_FILE.search(path) or CMAKE_FILE.search(path) or CONF_FILE.search(path)):
        return "host"
    if CMAKE_FILE.search(path) and not path.startswith(tuple(r + "/" for r in ctx.roots)):
        return "build"
    if DT_FILE.search(path) and not _this_target_dt(ctx, path):
        return "other-target"
    return "product"


def _under_testcase(ctx: Ctx, path: str, tip: str) -> bool:
    d = posixpath.dirname(path)
    tree = set(ctx.tree(tip))
    while d:
        if f"{d}/testcase.yaml" in tree:
            return True
        d = posixpath.dirname(d)
    return False


def _this_target_dt(ctx: Ctx, path: str) -> bool:
    if not ctx.dts_inputs:
        return not ctx.app or path.startswith(ctx.app + "/")
    if path in ctx.dts_inputs:
        return True
    dirs = {posixpath.dirname(p) for p in ctx.dts_inputs}
    return posixpath.dirname(path) in dirs


def added_lines(ctx: Ctx, base: str, tip: str, paths: list[str]) -> dict[str, list[tuple[int, str]]]:
    out: dict[str, list[tuple[int, str]]] = {}
    for k in range(0, len(paths), 200):
        chunk = paths[k:k + 200]
        text = git(ctx.fw, "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", base, tip, "--", *chunk)
        cur, line = None, 0
        for raw_line in text.splitlines():
            if raw_line.startswith("+++ "):
                cur = raw_line[6:] if raw_line.startswith("+++ b/") else None
                continue
            if raw_line.startswith("@@"):
                m = re.search(r"\+(\d+)", raw_line)
                line = int(m.group(1)) if m else 0
                continue
            if cur is None:
                continue
            if raw_line.startswith("+"):
                out.setdefault(cur, []).append((line, raw_line[1:]))
                line += 1
            elif raw_line.startswith(" "):
                line += 1
    return out


def kconfig_symbols(text: str | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    cur = None
    for line in (text or "").splitlines():
        m = KCONFIG_SYM.match(line)
        if m:
            cur = out.setdefault(m.group(1), {"default": None, "depends": None})
            continue
        if cur is None:
            continue
        if re.match(r"^\S", line) and not line.startswith(("\t", " ")):
            cur = None
            continue
        d = KCONFIG_DEFAULT.match(line)
        if d and cur["default"] is None:
            cur["default"] = d.group(1).strip('"')
        dep = KCONFIG_DEPENDS.match(line)
        if dep:
            cur["depends"] = dep.group(1)
    return out


def cmake_gates(text: str | None, cmake_path: str) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    if not text:
        return out
    here = posixpath.dirname(cmake_path)
    for m in CMAKE_IFDEF.finditer(text):
        for tok in m.group(3).split():
            if tok in ("PRIVATE", "PUBLIC", "INTERFACE", "app") or tok.startswith("$"):
                continue
            out[posixpath.normpath(posixpath.join(here, tok))] = m.group(2)
    for m in CMAKE_PLAIN.finditer(text):
        for tok in m.group(2).split():
            if tok in ("PRIVATE", "PUBLIC", "INTERFACE", "app") or tok.startswith("$"):
                continue
            out.setdefault(posixpath.normpath(posixpath.join(here, tok)), None)
    return out


def _strip_dt_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


NODE_OPEN = re.compile(r"(?:([A-Za-z_]\w*)\s*:\s*)?(&[A-Za-z_]\w*|/|[A-Za-z_][\w,.+-]*(?:@[\w,.]+)?)\s*\{")


def dt_nodes(text: str | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not text:
        return out
    s = _strip_dt_comments(text)
    stack: list[str | None] = []
    k = 0
    n = len(s)
    while k < n:
        m = NODE_OPEN.match(s, k)
        if m and (k == 0 or not (s[k - 1].isalnum() or s[k - 1] == "_")):
            label, name = m.group(1), m.group(2)
            key = label or (name[1:] if name.startswith("&") else None)
            if key:
                node = out.setdefault(key, {"props": {}, "defined": False})
                node["defined"] = node["defined"] or bool(label)
            stack.append(key)
            k = m.end()
            continue
        ch = s[k]
        if ch == "}":
            if stack:
                stack.pop()
            k += 1
            continue
        if ch.isalpha() or ch in "#_-":
            end = s.find(";", k)
            brace = s.find("{", k)
            if end == -1:
                break
            if brace != -1 and brace < end:
                k = brace + 1
                stack.append(None)
                continue
            stmt = s[k:end].strip()
            if stack and stack[-1]:
                prop, _, value = stmt.partition("=")
                out[stack[-1]]["props"][prop.strip()] = value.strip()
            k = end + 1
            continue
        k += 1
    return out


def _status(node: dict | None) -> str | None:
    if not node:
        return None
    v = node["props"].get("status")
    return v.strip('"') if v else None


class RefMap:
    def __init__(self, ctx: Ctx, slug: str, tip: str, base: str):
        self.ctx, self.slug, self.tip, self.base = ctx, slug, tip, base
        self.files: list[dict] = []
        self.entities: dict[str, dict] = {}
        self.links: list[dict] = []
        self.errors: list[str] = []
        self.evidence = "path"

    def entity(self, eid: str, kind: str, name: str, change: str, feature: str | None, evidence: str, basis: str,
               cls: str = "product", gate: dict | None = None, **extra) -> dict:
        e = self.entities.get(eid)
        if e is None:
            e = {"id": eid, "kind": kind, "name": name, "change": change, "class": cls, "feature": feature,
                 "evidence": evidence, "gate": gate, "basis": basis, "also_on": [], **extra}
            self.entities[eid] = e
        elif evidence == "text" and e["evidence"] == "path":
            e["evidence"] = "text"
        return e


def _module(ctx: Ctx, path: str) -> dict | None:
    m = module_of("fw", path, {})
    if not m:
        return None
    header = bool(re.search(r"\.(h|hpp)$", path))
    generic = m["id"].count("/") == 0 and m["id"].startswith("code:fw:")
    if m["id"] in ctx.modules and not (header and generic):
        return m
    if header and (generic or path.startswith("include/") or "/include/" in path):
        stem = re.sub(r"\.(h|hpp)$", "", posixpath.basename(path))
        hits = [mid for mid in ctx.modules if mid.startswith("code:fw:") and
                (mid.endswith("/" + stem) or mid.endswith("/" + stem + ".c"))]
        if len(hits) == 1:
            return {**ctx.modules[hits[0]], "id": hits[0]}
        return None
    return m


def _resolve_include(ctx: Ctx, tip: str, src: str, inc: str) -> str | None:
    tree = ctx.tree(tip)
    here = posixpath.normpath(posixpath.join(posixpath.dirname(src), inc))
    if here in set(tree):
        return here
    hits = [p for p in tree if p == inc or p.endswith("/" + inc)]
    if len(hits) == 1:
        return hits[0]
    prod = [p for p in hits if classify(ctx, p, tip) == "product"]
    return prod[0] if len(prod) == 1 else None


def map_ref(ctx: Ctx, slug: str, tip: str, base: str) -> RefMap:
    rm = RefMap(ctx, slug, tip, base)
    try:
        _map(ctx, rm)
    except flightrefs.GitError as e:
        rm.errors.append(str(e))
    return rm


def _map(ctx: Ctx, rm: RefMap) -> None:
    tip, base = rm.tip, rm.base
    changed = flightrefs.raw(ctx.fw, base, tip)
    differ = set(flightrefs.names(ctx.fw, ctx.commit, tip))
    paths = [(st, p) for st, p, _b in changed if p in differ]
    gated: dict[str, str | None] = {}
    syms_tip: dict[str, dict] = {}
    for _st, p in paths:
        if CMAKE_FILE.search(p):
            gated.update(cmake_gates(ctx.blob(tip, p), p))
        if KCONFIG_FILE.search(p):
            syms_tip.update(kconfig_symbols(ctx.blob(tip, p)))
    for cm in [p for p in ctx.tree(tip) if p.endswith("CMakeLists.txt") and ctx.app and p.startswith(ctx.app + "/")]:
        for f, s in cmake_gates(ctx.blob(tip, cm), cm).items():
            gated.setdefault(f, s)
    text_paths = []
    for st, p in paths:
        cls = classify(ctx, p, tip)
        rm.files.append({"path": p, "class": cls, "change": {"A": "added", "D": "deleted"}.get(st, "changed")})
        if cls == "product" and st != "D" and (SOURCE.search(p) or DT_FILE.search(p) or KCONFIG_FILE.search(p)
                                                or CONF_FILE.search(p) or CMAKE_FILE.search(p)):
            text_paths.append(p)
    adds = added_lines(ctx, base, tip, text_paths) if text_paths else {}
    for f in rm.files:
        p = f["path"]
        if f["class"] != "product" or not SOURCE.search(p):
            continue
        m = _module(ctx, p)
        if not m:
            continue
        built = m["id"] in ctx.modules
        gate = _gate(ctx, rm, p, gated, syms_tip) if not built else None
        rm.entity(m["id"], "module", m.get("label") or posixpath.basename(p), "changed" if built else "added",
                  ctx.feature_of_module(m["id"]), "path", f"{p} at {tip[:12]}", gate=gate)
    for p, lines in adds.items():
        if SOURCE.search(p):
            _source_text(ctx, rm, p, lines)
        elif DT_FILE.search(p):
            _dt_text(ctx, rm, p)
        elif KCONFIG_FILE.search(p):
            _kconfig_text(ctx, rm, p)
        elif CONF_FILE.search(p):
            for line, text in lines:
                c = CONF_SET.match(text)
                if c:
                    rm.entity(f"kconfig:{c.group(1)}", "kconfig", c.group(1), "set", None, "text",
                              f"{p}:{line} sets CONFIG_{c.group(1)}={c.group(2)}")
    for e in list(rm.entities.values()):
        g = e.get("gate")
        if e["kind"] == "module" and g and g["symbol"] in rm.entities and e["feature"]:
            k = rm.entities[g["symbol"]]
            k["feature"] = k["feature"] or e["feature"]
    for e in rm.entities.values():
        if e["kind"] == "activity" and e["feature"] is None and e.get("module") in rm.entities:
            e["feature"] = rm.entities[e["module"]]["feature"]
    if any(e["evidence"] == "text" for e in rm.entities.values()) or rm.links:
        rm.evidence = "text"


def _gate(ctx: Ctx, rm: RefMap, path: str, gated: dict, syms_tip: dict) -> dict | None:
    sym = gated.get(path)
    if sym is None:
        d = posixpath.dirname(path)
        while d and sym is None:
            sym = gated.get(d)
            d = posixpath.dirname(d)
    if not sym:
        return None
    default = (syms_tip.get(sym) or {}).get("default")
    built = ctx.symbols.get(sym) or {}
    if default is None and built:
        default = built.get("dv") or None
    set_in = str(built.get("v") or "") in ("y", "m")
    if not set_in:
        for frag in ctx.fragments + [p for p in ctx.tree(rm.tip) if ctx.app and p.startswith(ctx.app + "/")
                                     and CONF_FILE.search(p) and posixpath.dirname(p) == ctx.app]:
            text = ctx.blob(rm.tip, frag) or ""
            if re.search(rf"^\s*CONFIG_{sym}\s*=\s*[ym]\b", text, re.M):
                set_in = True
                break
    off = (default in (None, "", "n")) and not set_in
    return {"symbol": f"kconfig:{sym}", "default": default, "set_in_build": set_in, "off_by_default": off,
            "basis": f"built only when CONFIG_{sym} is set ({'default ' + default if default else 'no default'})"}


def _source_text(ctx: Ctx, rm: RefMap, p: str, lines: list[tuple[int, str]]) -> None:
    m = _module(ctx, p)
    mid = m["id"] if m else None
    feature = ctx.feature_of_module(mid) if mid else None
    for line, text in lines:
        for rx, kind in ENTRY:
            hit = rx.search(text)
            if hit:
                name = re.sub(r"[^A-Za-z0-9_]+", "_", hit.group(1)).strip("_") or kind
                rm.entity(f"act:flight:{rm.slug}:{name}", "activity", name, "added", feature, "text",
                          f"{p}:{line}: {text.strip()[:120]}", act_kind=kind, module=mid)
        if not mid:
            continue
        inc = INCLUDE.match(text)
        if inc:
            hdr = _resolve_include(ctx, rm.tip, p, inc.group(1))
            hm = _module(ctx, hdr) if hdr else None
            if hm and hm["id"] != mid:
                rm.links.append({"from": mid, "to": hm["id"], "kind": "include", "file": p, "line": line,
                                 "text": text.strip()[:120], "evidence": "text"})
            continue
        for d in DT_REF.finditer(text):
            lab = d.group(1)
            if DT_ALIAS.search(d.group(0)) and lab in ctx.aliases:
                path = ctx.aliases[lab]
                lab = next((k for k, v in ctx.labels.items() if v == path), lab)
            rm.links.append({"from": mid, "to": f"dt:{lab}", "kind": "dt", "file": p, "line": line,
                             "text": text.strip()[:120], "evidence": "text"})
        if text.lstrip().startswith("#"):
            continue
        for c in CALL.finditer(text):
            fn = c.group(1)
            if fn in KEYWORDS:
                continue
            owners = ctx.functions.get(fn) or set()
            if len(owners) == 1:
                to = next(iter(owners))
                if to != mid:
                    rm.links.append({"from": mid, "to": to, "kind": "call", "file": p, "line": line,
                                     "text": text.strip()[:120], "evidence": "text"})


def _dt_text(ctx: Ctx, rm: RefMap, p: str) -> None:
    now = dt_nodes(ctx.blob(rm.tip, p))
    was = dt_nodes(ctx.blob(ctx.commit, p))
    for lab, node in now.items():
        old = was.get(lab)
        feature = ctx.top(ctx.feature_dt.get(f"dt:{lab}"))
        if node["defined"] and not (old and old["defined"]) and lab not in ctx.labels:
            rm.entity(f"dt:{lab}", "dt", lab, "added", feature, "text", f"{p}: node {lab} added")
        st_now, st_was = _status(node), _status(old)
        if st_now != st_was and st_now in ("okay", "disabled"):
            rm.entity(f"dt:{lab}", "dt", lab, "enabled" if st_now == "okay" else "disabled", feature, "text",
                      f"{p}: {lab} status {st_was or 'unset'} -> {st_now}")
        elif old and node["props"] != old["props"] and f"dt:{lab}" not in rm.entities:
            moved = sorted(k for k in set(node["props"]) | set(old["props"]) if node["props"].get(k) != old["props"].get(k))
            rm.entity(f"dt:{lab}", "dt", lab, "changed", feature, "text", f"{p}: {lab} {', '.join(moved[:4])} changed")


def _kconfig_text(ctx: Ctx, rm: RefMap, p: str) -> None:
    now = kconfig_symbols(ctx.blob(rm.tip, p))
    was = kconfig_symbols(ctx.blob(ctx.commit, p))
    for sym, d in now.items():
        if sym in was or sym in ctx.symbols:
            continue
        rm.entity(f"kconfig:{sym}", "kconfig", sym, "defined", None, "text",
                  f"{p}: config {sym}, default {d['default'] or 'none'}" + (f", depends on {d['depends']}" if d["depends"] else ""))
