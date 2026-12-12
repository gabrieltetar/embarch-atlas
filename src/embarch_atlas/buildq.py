"""`config` and `dt_node`: the build's Kconfig symbols and devicetree nodes, with why.

Both answer from the atlas's pinned build by default (`kconfig.json`, `dt.json`), or from a build
dir the caller names (`build=`), read and never written. A named build's extraction runs on the
first query and is cached under `cache/`, keyed by the content it came from, and only while the
workspace's Zephyr is the one the build used (`kconfig.workspace_mismatch`); otherwise `config`
falls back to the value and the fragment assignments, and `dt_node` says why it cannot answer.
The `src:` line names the build: the atlas, or the dir with the app and Zephyr versions it
recorded and the fw repo's HEAD and dirty state now.

`config` answers several names or `*` patterns at once, one line per symbol, and both lookups
compare two builds (`vs=`): only what differs, with where each side's value was set. The `src:`
line then names both builds.
"""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from . import kconfig as KC
from .common import no_board_answer, no_build, read_json, write_json

MAX_LIST = 60


# ---------------------------------------------------------------- where the answer comes from

def _git(path: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def _modules(zdir: Path) -> list[tuple[str, str]]:
    """(path, name) per Zephyr module, from zephyr_modules.txt ("name":"path":...)."""
    out = []
    p = zdir / "zephyr_modules.txt"
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = re.findall(r'"([^"]*)"', line)
            if len(parts) >= 2:
                out.append((parts[1], Path(parts[1]).name))     # tagged by dir name, as dt.rel_bases does
    return out


class Source:
    """One build: its .config, fragments and path bases, and kconfig/dt loaded on first use
    (`load_kconfig`, `load_dt` set them, or the matching `*_why` when they cannot)."""

    def __init__(self, label: str, dotconfig: Path, frags: list[str], bases: list[tuple[str, str]]):
        self.label, self.dotconfig, self.frags, self.bases = label, dotconfig, frags, bases
        self.kconfig: dict | None = None
        self.kconfig_why: str | None = None
        self.dt: dict | None = None
        self.dt_why: str | None = None
        self.load_kconfig = lambda: None
        self.load_dt = lambda: None
        self.elf: Path | None = None
        self.tools: dict[str, str] = {}
        self.cache: Path | None = None
        self.bdir: Path | None = None          # the image dir holding compile_commands.json's .ninja_deps
        self.cc: Path | None = None            # compile_commands.json
        self.built: float | None = None        # when it was built (epoch s), for "changed since the build"
        self.zephyr: str | None = None         # the Zephyr version it was built from
        self.reader = None

    def rel(self, path: str) -> str:
        return KC._rel(path, "/", self.bases)


def pinned(a, layer: bool = True) -> Source:
    from .dt import rel_bases
    if not a.atlas:
        raise LookupError("no atlas: run /atlas-build, or pass `build` to name a build dir")
    stamp = read_json(a.atlas / "atlas.json")
    if no_build(stamp):
        raise LookupError(no_board_answer("(pass `build` to name a build dir to read instead)"))
    bd = a.atlas / "build"
    src = Source(f"atlas {a.atlas.name}", bd / ".config", KC.fragment_files(bd), rel_bases(stamp, a.dir))
    kj, dj = a.atlas / "kconfig.json", a.atlas / "dt.json"

    def load_kconfig():
        if kj.is_file():
            src.kconfig = read_json(kj)
        else:
            why = (stamp.get("build") or {}).get("kconfig")
            what = (f"its build did not write one ({why})" if isinstance(why, str) and why.startswith("not extracted")
                    else "it was built before kconfig.json existed")
            src.kconfig_why = (f"{a.atlas.name} has no kconfig.json: {what}. Recover without a rebuild: "
                               f"`embarch-atlas kconfig-extract {a.atlas.name}` (needs the build dir and the "
                               "workspace's Zephyr unchanged since the build; it says if not, and then only "
                               "`build <target> --force` does it). Value and fragment assignments only")

    def load_dt():
        if dj.is_file():
            src.dt = read_json(dj)
        else:
            src.dt_why = f"{a.atlas.name} has no dt.json"
    src.load_kconfig, src.load_dt = load_kconfig, load_dt
    src.elf, src.tools, src.cache = bd / "zephyr.elf", (stamp.get("build") or {}).get("tools") or {}, a.dir / "cache"
    from .platformfiles import resolver_for
    src.reader = resolver_for(a.dir, a.atlas, stamp)
    _pinned_sources(src, a, stamp)
    from . import load as LD
    found = LD.answering_layer(a.dir, a.atlas) if layer else None
    if found is not None:
        _use_layer(src, a, found)
    return src


def _use_layer(src: Source, a, layer: Path) -> None:
    from . import codeload
    from . import load as LD
    from .stale import head
    src.label = LD.layer_label(a.atlas, layer)
    src.layer = layer
    cc = codeload.layer_cc(layer)
    if cc is not None:
        src.cc, src.bdir = cc, cc.parent
    stamp = _json_or_none(a.atlas / "atlas.json") or {}
    src.pinned = {"name": a.atlas.name, "dt": a.atlas / "dt.json", "kconfig": a.atlas / "kconfig.json",
                  "uncommitted": not stamp.get("dirty") and bool(stamp.get("commit")) and stamp.get("commit") == head(a.dir)}
    if (layer / "build" / ".config").is_file():
        src.dotconfig = layer / "build" / ".config"
    src.frags = []
    kj, dj = layer / "kconfig.json", layer / "dt.json"
    load_kconfig, load_dt = src.load_kconfig, src.load_dt

    def layer_kconfig():
        if kj.is_file():
            src.kconfig = read_json(kj)
        else:
            load_kconfig()

    def layer_dt():
        if dj.is_file():
            src.dt = read_json(dj)
        else:
            load_dt()
    src.load_kconfig, src.load_dt = layer_kconfig, layer_dt


def _pinned_data(src: Source, kind: str) -> dict:
    ref = getattr(src, "pinned", None)
    if not ref:
        return {}
    if kind not in ref:
        return {}
    key = f"_{kind}_data"
    if key not in ref:
        ref[key] = _json_or_none(ref[kind]) or {}
    return ref[key]


def _pinned_tail(src: Source, was: str) -> str:
    ref = src.pinned
    return (f"  [edited: {was} in the pinned build {ref['name']}"
            + ("; this edit is not committed" if ref.get("uncommitted") else "") + "]")


def _pinned_prop_change(src: Source, path: str, prop: str, val: Any) -> str:
    dt = _pinned_data(src, "dt")
    if not dt:
        return ""
    node = (dt.get("nodes") or {}).get(path)
    if node is None:
        return _pinned_tail(src, "no such node")
    old = (node.get("props") or {}).get(prop)
    if old is None:
        return _pinned_tail(src, "not set")
    return "" if _val(old) == val else _pinned_tail(src, _fmt(_val(old), prop))


def _pinned_symbol_change(src: Source, name: str, value: Any) -> str:
    kc = _pinned_data(src, "kconfig")
    if not kc:
        return ""
    e = (kc.get("symbols") or {}).get(name)
    old = (e or {}).get("v")
    if e is None or old is None or str(old) == str(value):
        return ""
    return _pinned_tail(src, f"CONFIG_{name}={old}")


def _pinned_sources(src: Source, a, stamp: dict) -> None:
    """compile_commands.json, the build dir's .ninja_deps when it is still there, the build time and the
    Zephyr version, for `code` and `states` on the pinned build."""
    from .codeq import built_at
    src.cc = a.atlas / "build" / "compile_commands.json"
    d = (stamp.get("build") or {}).get("dir")
    if d:
        try:
            src.bdir = KC.image_dir(a.dir / d, ".config", stamp.get("app"))
        except (OSError, FileNotFoundError):
            src.bdir = None
    src.built = built_at(stamp.get("created"), None)
    kj = _json_or_none(a.atlas / "kconfig.json")
    zw = next((w for w in stamp.get("west") or [] if isinstance(w, dict) and w.get("name") == "zephyr"), {})
    src.zephyr = (kj or {}).get("zephyr") or zw.get("revision") or None


def _json_or_none(p: Path) -> Any:
    try:
        return read_json(p)
    except (OSError, ValueError):
        return None


def _key(*parts: bytes) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p)
        h.update(b"\0")
    return h.hexdigest()[:16]


def named(a, build: str) -> Source:
    fw = a.dir.resolve().parents[1]
    p = Path(build)
    p = p if p.is_absolute() else (fw / p)
    stamp_f = a.atlas / "atlas.json" if getattr(a, "atlas", None) else None
    app = read_json(stamp_f).get("app") if stamp_f and stamp_f.is_file() else None   # the app the atlas was built for, as `atlas build` picks by
    zdir = KC.zephyr_dir(p, app)
    env, python, _, _ = KC.ninja_menuconfig(zdir)
    zb = env.get("ZEPHYR_BASE", "")
    app_dir = env.get("APPLICATION_SOURCE_DIR") or str(fw)
    top = _git(Path(app_dir), "rev-parse", "--show-toplevel") or str(fw)
    bases = [*([(top, "fw")] if top != zb else []), *[(m, n) for m, n in _modules(zdir) if m != top],
             (zb, "zephyr"), (str(zdir), "build")]      # an app inside the Zephyr tree (a sample) is zephyr's
    head = _git(Path(top), "rev-parse", "--short=12", "HEAD")
    dirty = " dirty" if _git(Path(top), "status", "--porcelain", "--untracked-files=no") else ""
    label = (f"build {p} (app {KC.version_h(zdir, 'APP_BUILD_VERSION') or '?'}, zephyr "
             f"{KC.version_h(zdir, 'BUILD_VERSION') or '?'}; fw now {head or '?'}{dirty})")
    frags = KC.fragment_files(zdir)
    src = Source(label, zdir / "zephyr" / ".config", frags, bases)
    cache = a.dir / "cache"

    def load_kconfig():
        blobs = [src.dotconfig.read_bytes(), (KC.version_h(zdir, "BUILD_VERSION") or "").encode()]
        blobs += [Path(f).read_bytes() for f in frags if Path(f).is_file()]
        kc = cache / "kconfig" / f"{_key(*blobs)}.json"
        if kc.is_file():
            src.kconfig = read_json(kc)
            return
        why = KC.workspace_mismatch(zdir)
        if why:
            src.kconfig_why = f"{why}. Value and fragment assignments only; rebuild to get the rest"
            return
        src.kconfig = KC.extract(zdir, bases)
        write_json(kc, src.kconfig)

    def load_dt():
        edt = zdir / "zephyr" / "edt.pickle"
        if not edt.is_file():
            src.dt_why = f"no {edt}"
            return
        dc = cache / "dt" / f"{_key(edt.read_bytes())}.json"
        if dc.is_file():
            src.dt = read_json(dc)
            return
        why = KC.workspace_mismatch(zdir)
        if why:
            src.dt_why = f"{why}; the edt.pickle needs that Zephyr's python-devicetree. Rebuild, then ask again"
            return
        src.dt = _dt_of_build(zdir, Path(zb), bases, python)
        write_json(dc, src.dt)
    src.load_kconfig, src.load_dt = load_kconfig, load_dt
    from .footprint import build_tools
    src.elf, src.tools, src.cache = zdir / "zephyr" / "zephyr.elf", build_tools(zdir / "CMakeCache.txt"), cache
    from .codeq import built_at
    src.cc, src.bdir, src.zephyr = zdir / "compile_commands.json", zdir, KC.version_h(zdir, "BUILD_VERSION")
    src.built = built_at(None, src.elf)
    return src


def _dt_of_build(zdir: Path, zb: Path, bases: list[tuple[str, str]], python: str) -> dict:
    """dt.json's node, use and driver keys for a build dir (no SVD, no MMIO scan)."""
    from . import dt as D
    raw = D.raw_from_pickle(zdir / "zephyr" / "edt.pickle", zb, bases, python)
    rel = D.Rel(bases)
    labels = {l for n in raw["nodes"].values() for l in n["labels"]}
    cc = read_json(zdir / "compile_commands.json") if (zdir / "compile_commands.json").is_file() else []
    tus = sorted({e["file"] for e in cc if e.get("file", "").endswith(".c")})
    srcs = D.scan_sources(tus, labels)
    elf = zdir / "zephyr" / "zephyr.elf"
    inst = D.Elf(elf).device_ordinals() if elf.is_file() else set()
    return {**raw, "drivers": {k: [rel(f) for f in v] for k, v in srcs["drivers"].items()},
            "drivers_not_built": {}, "consumers": {k: [rel(f) for f in v] for k, v in srcs["consumers"].items()},
            "armed": srcs["armed"], "instantiated_ordinals": sorted(inst)}


def source(a, build: str | None) -> Source:
    return named(a, build) if build else pinned(a)


def versus(a, vs: str) -> Source:
    """The build a `vs=` names: "pinned" is the atlas's, anything else a build dir."""
    return pinned(a, layer=False) if vs == "pinned" else named(a, vs)


# ---------------------------------------------------------------- config

def _sym_name(q: str) -> str:
    q = q.strip()
    return q[7:] if q.upper().startswith("CONFIG_") else q


def _is_glob(q: str) -> bool:
    return any(c in q for c in "*?[")


def names_of(query: str | list[str] | None) -> list[str]:
    """The names a `config` query asks for: a list as given, or a string split on commas and blanks."""
    items = query if isinstance(query, (list, tuple)) else [query or ""]
    return [n for s in items for n in re.split(r"[,\s]+", s or "") if n]


def config_answer(src: Source, query: str | list[str]) -> str:
    """One name: the full answer. Several names or a `*` pattern: one line per symbol."""
    names = names_of(query)
    if len(names) == 1 and not _is_glob(names[0]):
        return _config_one(src, names[0])
    return config_list_answer(src, names)


class _Syms:
    """One build's symbols for the one-line and `vs` answers: the `.config` values, kconfig.json's
    symbols when it loaded, and the fragment assignments, read once."""

    def __init__(self, src: Source):
        src.load_kconfig()
        self.src = src
        # an atlas whose build artifacts were pruned keeps kconfig.json, which then answers alone
        self.values = KC.read_dotconfig(src.dotconfig) if Path(src.dotconfig).is_file() else {}
        self.syms = (src.kconfig or {}).get("symbols") or {}
        self._asg: dict | None = None
        self._lower: dict[str, str] | None = None

    def names(self) -> set[str]:
        return set(self.syms) | set(self.values)

    def resolve(self, q: str) -> str | None:
        """A symbol name of this build for `q`, matched exactly, else ignoring case."""
        known = self.names() | (set() if self.syms else set(self.assignments()))
        if q in known:
            return q
        if self._lower is None:
            self._lower = {n.lower(): n for n in known}
        return self._lower.get(q.lower())

    def assignments(self) -> dict:
        if self._asg is None:
            self._asg = KC.assignments(self.src.frags)
        return self._asg

    def matches(self, pat: str) -> tuple[list[str], int]:
        """Names in .config matching a `*` pattern, and how many more are defined but not in .config."""
        pat = pat.upper()
        hits = sorted(n for n in self.values if fnmatch.fnmatchcase(n, pat))
        return hits, sum(1 for n in self.syms if n not in self.values and fnmatch.fnmatchcase(n, pat))

    def side(self, name: str) -> tuple[str | None, str] | None:
        """(value, where it came from) for one symbol, or None when it is not one of this build. The
        value is None when the symbol is not in .config. Where it came from is the fragment line that
        set it, else what selected it or the default that applies, then an unmet `depends on`; without
        kconfig.json, `[not given: ...]` names what this line could not say."""
        e = self.syms.get(name)
        have = bool(self.syms)
        asg = (e or {}).get("asg")
        if asg is None:
            asg = [[self.src.rel(f), ln, v] for f, ln, v in self.assignments().get(name, [])]
        if e is None and name not in self.values and (have or not asg):
            return None
        if name in self.values:
            value = (e or {}).get("v", self.values[name])
        else:
            value = (e or {}).get("v") or None      # an int or string whose dependencies are off has no value
        missing = []
        if asg:
            f, ln, v = asg[-1]
            why = f"{f}:{ln}" + ("" if v == (value or "n") else f" asked {v}, not applied")
        elif e:
            why = _not_by_fragment(e, value)
        else:
            why = "no fragment"
            if not have:
                missing.append("select/default")
        if e and e.get("dep") and e.get("dv") == "n":
            why += f"; depends on {e['dep']} NOT met"
        elif not have and value in (None, "", "n"):
            missing.append("depends on")
        if not have and value is None:
            missing.insert(0, "whether it is a symbol here")
        return value, why + (f" [not given: {', '.join(missing)}]" if missing else "")


def _not_by_fragment(e: dict, value: str | None) -> str:
    on = value not in (None, "", "n")
    for kind, key in (("selected by", "sel"), ("implied by", "imp")):
        who = e.get(key) or []
        if who and on:
            return f"{kind} " + ", ".join(f"CONFIG_{s}" for s, _ in who[:2]) + (f" (+{len(who) - 2})" if len(who) > 2 else "")
    if e.get("choice"):
        return f"member of choice {e['choice']}"
    for v, cond in (e.get("def") or [])[:1]:
        return "default" + ("" if v == value else f" {v}") + (f" if {cond}" if cond != "y" else "")
    return "nothing sets it"


def _shown(value: str | None) -> str:
    return "not in .config" if value is None else (value if value else '""')


def _not_found(k: _Syms, q: str) -> str:
    close = difflib.get_close_matches(q.upper(), sorted(k.names()), n=3, cutoff=0.7)
    what = ("not a symbol of this build" if k.syms
            else "not in .config and assigned by no fragment [not given: whether it is a symbol here]")
    return f"CONFIG_{q}: {what}" + (f" (nearest {', '.join('CONFIG_' + c for c in close)})" if close else "")


def config_list_answer(src: Source, names: list[str]) -> str:
    """One line per symbol: value, the fragment line or the select/default that set it, an unmet
    `depends on`. Patterns expand over .config, in name order; a name may appear once."""
    k = _Syms(src)
    lines, seen, hidden = [], set(), 0
    if not k.syms:
        lines.append(f"({src.kconfig_why})")
    for q in names:
        n = _sym_name(q)
        if _is_glob(n):
            hits, more = k.matches(n)
            hidden += more
            if not hits:
                lines.append(f"no symbol in .config matches {q!r}")
        else:
            r = k.resolve(n)
            hits = [r] if r else []
            if not r:
                lines.append(_not_found(k, n))
        for h in hits:
            if h in seen:
                continue
            seen.add(h)
            s = k.side(h)
            if s is None:
                lines.append(_not_found(k, h))
                continue
            value, why = s
            lines.append(f"CONFIG_{h}" + (": not in .config" if value is None else f"={_shown(value)}") + f"  {why}")
    if hidden:
        lines.append(f"({hidden} more match a pattern but are not in .config: their dependencies are off)")
    return "\n".join(lines)


def _same(a: tuple[str | None, str] | None, b: tuple[str | None, str] | None) -> bool:
    """Whether two sides hold the same value; absent, unset and `n` all read as `n`."""
    def v(s):
        return "n" if s is None or s[0] in (None, "", "n") else s[0]
    return v(a) == v(b)


def _side_text(s: tuple[str | None, str] | None, k: _Syms) -> str:
    if s is None:
        return "absent (not a symbol of that build)" if k.syms else "absent (not in .config, no fragment)"
    return f"{_shown(s[0])} ({s[1]})"


def config_diff_answer(src: Source, other: Source, names: list[str]) -> str:
    """The symbols whose value differs between `src` and `other`, each with both values and where
    each side's value was set. No names compares every symbol either .config holds."""
    a, b = _Syms(src), _Syms(other)
    lines, universe = [], []
    whys = [(side, k.src.kconfig_why) for side, k in (("this build", a), ("vs", b)) if not k.syms]
    if len(whys) == 2 and whys[0][1] == whys[1][1]:
        whys = [("both builds", whys[0][1])]
    lines += [f"({side}: {why})" for side, why in whys]
    if not names or names == ["*"]:
        universe = sorted(set(a.values) | set(b.values))
    else:
        for q in names:
            n = _sym_name(q)
            if _is_glob(n):
                hits = sorted(set(a.matches(n)[0]) | set(b.matches(n)[0]))
                if not hits:
                    lines.append(f"no symbol in either .config matches {q!r}")
            else:
                r = a.resolve(n) or b.resolve(n)
                hits = [r] if r else []
                if not r:
                    lines.append(f"CONFIG_{n}: not a symbol of either build")
            universe += [h for h in hits if h not in universe]
    rows = []
    for n in sorted(universe):
        sa, sb = a.side(n), b.side(n)
        if not _same(sa, sb):
            rows.append(f"CONFIG_{n}: {_side_text(sa, a)} | vs {_side_text(sb, b)}")
    head = (f"{len(rows)} of {len(universe)} symbols differ (this build | vs):" if rows
            else f"no difference in the {len(universe)} symbols compared")
    return "\n".join([head, *lines, *rows])


def _config_one(src: Source, query: str) -> str:
    src.load_kconfig()
    values = KC.read_dotconfig(src.dotconfig)
    syms = (src.kconfig or {}).get("symbols") or {}
    names = set(syms) | set(values)
    q = _sym_name(query)
    name = q if q in names else next((n for n in names if n.lower() == q.lower()), None)
    if not name:
        close = difflib.get_close_matches(q.upper(), sorted(names), n=6, cutoff=0.7)
        return (f"CONFIG_{q} is not a symbol of this build"
                + (f". Nearest: {', '.join('CONFIG_' + c for c in close)}" if close else "")
                + ("" if syms else f" ({src.kconfig_why})"))
    e = syms.get(name) or {}
    value = e.get("v", values.get(name, "n"))
    head = (f"CONFIG_{name}={value}" + (f" ({e['t']})" if e.get("t") else "") + (f' "{e["p"]}"' if e.get("p") else "")
            + _pinned_symbol_change(src, name, value))
    lines = [head]
    asg = e.get("asg")
    if asg is None:
        asg = [[src.rel(f), ln, v] for f, ln, v in KC.assignments(src.frags).get(name, [])]
    if asg:
        for i, (f, ln, v) in enumerate(asg):
            last = i == len(asg) - 1
            note = (" <- not applied: the value above won" if v != value else "") if last else " (overridden below)"
            lines.append(f"assigned {v} in {f}:{ln}{note}")
    else:
        frags = ", ".join(Path(f).name for f in src.frags) or "no fragments recorded"
        lines.append(f"assigned in no fragment ({frags})")
    if not syms:
        lines.append(f"({src.kconfig_why})")
        return "\n".join(lines)
    if e.get("dep"):
        met = {"y": "met", "m": "met as m", "n": "NOT met"}[e.get("dv", "n")]
        lines.append(f"depends on {e['dep']}  [{met}]")
    if e.get("choice"):
        lines.append(f"member of choice {e['choice']}")
    for kind, key in (("selected by", "sel"), ("implied by", "imp")):
        for s, cond in e.get(key) or []:
            lines.append(f"{kind} CONFIG_{s}" + (f" if {cond}" if cond != "y" else ""))
    for i, (v, cond) in enumerate(e.get("def") or []):
        lines.append(f"default {v}" + (f" if {cond}" if cond != "y" else "") + ("  <- applies" if i == 0 else ""))
    for at in e.get("at") or []:
        lines.append(f"defined at {at}")
    if e.get("at_inactive"):
        lines.append(f"(+{e['at_inactive']} definitions under other boards or SoCs, inactive here)")
    if value == "n" and e.get("dv") == "n" and asg and asg[-1][2] != "n":
        lines.append("why n: the fragment asks for it, but its dependencies are not met")
    elif value == "n" and e.get("dv", "y") != "n" and not asg and not e.get("def") and not e.get("sel"):
        lines.append("why n: no fragment sets it, nothing selects it, and no default applies")
    return "\n".join(lines)


# ---------------------------------------------------------------- dt_node

def _find_nodes(dt: dict, q: str) -> list[str]:
    nodes = dt.get("nodes") or {}
    q = q.strip()
    if q in nodes:
        return [q]
    if q.startswith("&"):
        q = q[1:]
    by_label = [p for p, n in nodes.items() if q in (n.get("labels") or [])]
    if by_label:
        return by_label
    alias = (dt.get("aliases") or {}).get(q) or (dt.get("chosen") or {}).get(q)
    if alias:
        return [alias] if alias in nodes else []
    by_compat = [p for p, n in nodes.items() if q in (n.get("compats") or [])]
    if by_compat:
        return by_compat
    by_name = [p for p in nodes if p.rsplit("/", 1)[-1] == q or p.rsplit("/", 1)[-1].split("@")[0] == q]
    if by_name:
        return by_name
    ql = q.lower()
    return [p for p, n in nodes.items() if any(ql in c.lower() for c in n.get("compats") or [])]


def _fmt(v: Any, prop: str) -> str:
    if prop == "reg" and isinstance(v, list) and all(isinstance(x, int) for x in v):
        return "[" + ", ".join(hex(x) for x in v) + "]"
    s = json.dumps(v, ensure_ascii=False)
    return s if len(s) <= 160 else s[:157] + "..."


def dt_answer(src: Source, query: str) -> str:
    src.load_dt()
    if not src.dt:
        return f"({src.dt_why})"
    dt = src.dt
    hits = _find_nodes(dt, query)
    nodes = dt.get("nodes") or {}
    if not hits:
        names = sorted({l for n in nodes.values() for l in n.get("labels") or []} | set(nodes))
        close = difflib.get_close_matches(query, names, n=6, cutoff=0.6)
        return f"no node, label, alias or compatible {query!r}" + (f". Nearest: {', '.join(close)}" if close else "")
    if len(hits) > 1:
        rows = [f"{p}  labels {','.join(nodes[p].get('labels') or []) or '-'}  "
                f"{'okay' if nodes[p].get('okay') else 'disabled'}" for p in hits[:MAX_LIST]]
        return f"{len(hits)} nodes match {query!r}; ask for one by path or label:\n" + "\n".join(rows)
    path = hits[0]
    n = nodes[path]
    inst = n.get("ordinal") in set(dt.get("instantiated_ordinals") or [])
    out = [path,
           f"labels {', '.join(n.get('labels') or []) or '-'} | compatible {', '.join(n.get('compats') or []) or '-'} | "
           f"{'okay' if n.get('okay') else 'disabled'} | binding {'yes' if n.get('binding') else 'none'}"
           + (f" | ordinal {n['ordinal']}, {'a device in the ELF' if inst else 'no device in the ELF'}"
              if n.get("ordinal") is not None else "")]
    parent = n.get("parent")
    if parent:
        plabels = ",".join((nodes.get(parent) or {}).get("labels") or [])
        out.append(f"parent {parent}" + (f" ({plabels})" if plabels else "")
                   + (f", on bus {','.join(n['on_bus'])}" if n.get("on_bus") else ""))
    toks = [re.sub(r"[^a-z0-9]", "_", c.lower()) for c in n.get("compats") or []]
    drv = [f for t in toks for f in (dt.get("drivers") or {}).get(t, [])]
    nb = [f for t in toks for f in (dt.get("drivers_not_built") or {}).get(t, [])]
    cons = sorted({f for l in n.get("labels") or [] for f in (dt.get("consumers") or {}).get(l, [])})
    if drv:
        out.append(f"driver {', '.join(drv)} (compiled)")
    elif nb:
        out.append(f"driver {', '.join(nb)} (in the tree, not compiled in this build)")
    elif toks:
        out.append("driver: no DT_DRV_COMPAT for it among the compiled sources")
    if cons:
        out.append(f"referenced by label in {', '.join(cons)}")
    props = n.get("props") or {}
    if props:
        out.append("properties:")
        for k in sorted(props):
            pv = props[k]
            loc = pv.get("loc") if isinstance(pv, dict) else None
            val = pv.get("val") if isinstance(pv, dict) else pv
            out.append(f"  {k} = {_fmt(val, k)}" + (f"  ({loc})" if loc else "  (binding default)") + _pinned_prop_change(src, path, k, val))
    uses = [u for u in dt.get("uses") or [] if u.get("node") == path]
    if uses:
        out.append("pins:")
        for u in uses:
            out.append(f"  {u.get('pin')} {u.get('prop')}[{u.get('index', 0)}] {u.get('flags') or u.get('func') or ''}".rstrip()
                       + (f"  ({u['loc']})" if u.get("loc") else ""))
    kids = sorted(p for p, c in nodes.items() if c.get("parent") == path)
    if kids:
        out.append(f"children ({len(kids)}): " + ", ".join(k.rsplit("/", 1)[-1] for k in kids[:MAX_LIST]))
    return "\n".join(out)


def _val(pv: Any) -> Any:
    return pv.get("val") if isinstance(pv, dict) else pv


def _prop(pv: Any, k: str) -> str:
    if pv is None:
        return "absent"
    loc = pv.get("loc") if isinstance(pv, dict) else None
    return f"{_fmt(_val(pv), k)} ({loc or 'binding default'})"


def _pins(dt: dict, path: str) -> dict[str, str]:
    """A node's pin uses, keyed by what they say and mapped to the line that set them."""
    return {f"{u.get('pin')} {u.get('prop')}[{u.get('index', 0)}] {u.get('flags') or u.get('func') or ''}".rstrip():
            u.get("loc") or "" for u in dt.get("uses") or [] if u.get("node") == path}


def _node_diff(a: dict, b: dict, pa: dict[str, str], pb: dict[str, str]) -> list[str]:
    out = []
    pr_a, pr_b = a.get("props") or {}, b.get("props") or {}
    if bool(a.get("okay")) != bool(b.get("okay")):
        st = [("okay" if n.get("okay") else "disabled") + (f" ({p['status']['loc']})" if isinstance(p.get("status"), dict)
              and p["status"].get("loc") else "") for n, p in ((a, pr_a), (b, pr_b))]
        out.append(f"status {st[0]} | vs {st[1]}")
    for key, word in (("compats", "compatible"), ("labels", "labels")):
        if (a.get(key) or []) != (b.get(key) or []):
            out.append(f"{word} {', '.join(a.get(key) or []) or '-'} | vs {', '.join(b.get(key) or []) or '-'}")
    for k in sorted(set(pr_a) | set(pr_b)):
        va, vb = pr_a.get(k), pr_b.get(k)
        if k == "status" or (va is not None and vb is not None and _val(va) == _val(vb)):
            continue
        out.append(f"{k} = {_prop(va, k)} | vs {_prop(vb, k)}")
    for use in sorted(set(pa) ^ set(pb)):
        here = use in pa
        out.append(f"pin {use} ({(pa if here else pb)[use] or 'no line'}): " + ("only in this build" if here else "only in vs"))
    return out


def dt_diff_answer(src: Source, other: Source, query: str | None) -> str:
    """The devicetree nodes that differ between `src` and `other`: a node only one build has, then per
    node its status, compatible, labels, each property with both values and the line that set each,
    and its pins. A query (path, label, alias, chosen name or compatible) narrows to the nodes it finds
    in either build; none, or `*`, compares every node."""
    for s in (src, other):
        s.load_dt()
    missing = [f"{side}: {s.dt_why}" for side, s in (("this build", src), ("vs", other)) if not s.dt]
    if missing:
        return ("no devicetree comparison: " + "; ".join(missing)
                + ". Each side's devicetree must load (its own Zephyr in the workspace) before the two compare")
    A, B = src.dt.get("nodes") or {}, other.dt.get("nodes") or {}
    q = (query or "").strip()
    if q and q != "*":
        paths = sorted(set(_find_nodes(src.dt, q)) | set(_find_nodes(other.dt, q)))
        if not paths:
            return f"no node, label, alias or compatible {query!r} in either build"
    else:
        paths = sorted(set(A) | set(B))
    rows = []
    for p in paths:
        a, b = A.get(p), B.get(p)
        if a is None or b is None:
            n = a or b
            rows.append(f"{p}: only in {'this build' if a else 'vs'} ({'okay' if n.get('okay') else 'disabled'}, "
                        f"labels {','.join(n.get('labels') or []) or '-'})")
            continue
        d = _node_diff(a, b, _pins(src.dt, p), _pins(other.dt, p))
        if d:
            rows += [p, *[f"  {x}" for x in d]]
    n = sum(1 for r in rows if not r.startswith("  "))
    head = (f"{n} of {len(paths)} nodes differ (this build | vs):" if rows
            else f"no difference in the {len(paths)} nodes compared")
    return "\n".join([head, *rows])


# ---------------------------------------------------------------- footprint, stacks

def _image(src: Source) -> dict:
    from . import footprint as F
    if not src.elf or not src.elf.is_file():
        raise FileNotFoundError(f"no zephyr.elf in this build ({src.elf})")
    return F.image(src.elf, src.tools, src.cache, src.rel)


def footprint_answer(src: Source, by: str = "dir", vs: Source | None = None) -> str:
    from . import footprint as F
    src.load_dt()
    return F.footprint_answer(_image(src), src.dt, by, _image(vs) if vs else None, vs.label if vs else "")


def stacks_answer(src: Source) -> str:
    from . import footprint as F
    src.load_kconfig()
    return F.stacks_answer(_image(src), F.dotconfig_of(src.dotconfig), (src.kconfig or {}).get("symbols"))
