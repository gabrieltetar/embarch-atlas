from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

from ..factstore import store as st
from . import lookups, render, walks
from .answer import Answer, Group
from .view import Index, tail

MAX_BLOCKS = 6
NAMED_PER_VALUE = 4
DIMENSION_PER_VALUE = 2
BOARD_PER_VALUE = 2
NEIGHBOURS_PER_PIN = 4
UNPAIRED_SHOWN = 10
BUSY_NET_PADS = 12
MATE_HOPS = 2
SOURCE_PREFIX = "src:fw:"
HANDLE = "h"
REGISTER_FW_SHOWN = 12
NODES_SHOWN = 4
WORDS_SUBJECTS = 3
NODE_DEPTH = 2
NAMED_SCORE = 1.0
UNITLESS_FACTOR = 2
FAR = 99.0
SETTING_BONUS = 0.5
SINGLE_WORD_COVERAGE = 0.6
SETTING_WORDS = {"lsb", "step", "range", "resolution"}
CONDITION_WEIGHT = 0.5
LONG_WORD = 7
NAME_MIN = 5
PERIPH_TYPE_MIN = 3
DIMENSIONLESS = "1"
RAIL_ROLES = ("rail", "ground", "power")
SAME_PIN, SAME_REGISTER, SAME_NAME, SAME_DIMENSION = range(4)
TIERS = {SAME_PIN: "same pin", SAME_REGISTER: "same register", SAME_NAME: "same named quantity", SAME_DIMENSION: "same dimension"}
PIN_SETTINGS = ("function", "signal", "direction", "drive", "pull", "active-level", "initial-level", "interrupt-edge", "speed")
STRUCTURAL_PROPS = {"compatible", "status", "#address-cells", "#size-cells", "#io-channel-cells", "#gpio-cells", "#pwm-cells",
                    "pinctrl-names", "label", "phandle", "interrupt-parent", "ranges", "clock-names", "reg-names", "interrupt-names",
                    "wakeup-source"}
REVIEW_DOC_KINDS = ("limit", "timing", "treg", "strap", "quirk", "formula", "says", "note", "trait", "std", "req")
DOC_ORDER = {k: i for i, k in enumerate(("limit", "timing", "treg", "strap", "req", "std", "formula", "quirk", "note", "says", "trait",
                                         "field", "reg", "part"))}
NAME_KINDS = ("sym", "const", "assign")
VALUE_KINDS = ("sym", "const", "prop", "use", "assign")
FW_ORDER = {k: i for i, k in enumerate(("prop", "sym", "use", "dev", "const", "assign", "regop"))}
REG_HALF = re.compile(r"(lsb|msb)$")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z][a-z])|(?<=[a-z])(?=[A-Z])")
SPLIT = re.compile(r"[^A-Za-z0-9]+")
ALNUM = re.compile(r"[^a-z0-9]")
REF_TEXT = re.compile(r"\b([A-Z]{1,3}[0-9]{1,4})\b")
UNIT_ADDRESS = re.compile(r"@([0-9a-fA-F]+)$")
UNIT_WORDS = {"microvolt", "millivolt", "volt", "microamp", "milliamp", "amp", "ampere", "ohm", "milliohm", "kohm", "mohm", "hz", "khz",
              "mhz", "ms", "us", "ns", "sec", "second", "msec", "usec", "mv", "uv", "ma", "ua", "mw", "uw", "mah", "mwh", "percent", "pct",
              "degc", "celsiu", "microsecond", "millisecond", "nanosecond", "microfarad", "nanofarad", "picofarad", "uf", "nf", "pf"}
STOP_WORDS = {"the", "and", "for", "with", "from", "when", "into", "per", "config", "reg", "of", "to", "in", "on", "at", "is", "be", "or",
              "an", "by", "table", "see", "note", "value", "values", "num", "def", "cfg"}
GENERIC = {"max", "min", "typ", "maximum", "minimum", "typical", "setting", "range", "level", "default", "rate", "limit", "mode"}
MEDIUM = {"voltage", "current", "time", "frequency", "input", "output", "threshold", "period", "delay", "clock", "power", "temperature",
          "resistance", "resistor", "capacitance", "enable", "low", "high", "pin", "supply", "signal", "register"}
SYNONYMS = {"freq": "frequency", "temp": "temperature", "volt": "voltage", "curr": "current", "cap": "capacitance", "thresh": "threshold",
            "thr": "threshold", "chg": "charge", "acq": "acquisition", "clk": "clock", "div": "divider",
            "presc": "prescaler", "sample": "sampling", "addr": "address", "baud": "baudrate", "res": "resistor", "ilim": "limit",
            "vol": "voltage", "en": "enable", "dly": "delay", "tmo": "timeout", "speed": "frequency"}
UNIT_DIMS = {"microvolt": "V", "millivolt": "V", "volt": "V", "mv": "V", "uv": "V", "microamp": "A", "milliamp": "A", "ma": "A",
             "ua": "A", "ohm": "Ohm", "milliohm": "Ohm", "kohm": "Ohm", "mohm": "Ohm", "hz": "Hz", "khz": "Hz", "mhz": "Hz", "ms": "s",
             "us": "s", "ns": "s", "sec": "s", "seconds": "s", "msec": "s", "usec": "s", "celsius": "degC", "degc": "degC", "mw": "W",
             "uw": "W", "mah": "Ah", "uf": "F", "nf": "F", "pf": "F", "voltage": "V", "current": "A", "temperature": "degC",
             "frequency": "Hz", "resistance": "Ohm", "capacitance": "F", "timeout": "s", "delay": "s", "period": "s"}
DIMENSION_WORDS = ("voltage", "current", "temperature", "frequency", "resistance", "capacitance", "timeout", "delay", "period")
HEADER = ("review sheet for {area}: {blocks}. A pair is comparable (same pin, register, named quantity or dimension), "
          "never a finding: judge each; its label is its weakest side.")


def words(text: Any) -> list[str]:
    out = []
    for w in SPLIT.split(CAMEL.sub(" ", str(text or ""))):
        w = w.lower()
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        w = SYNONYMS.get(w, w)
        if len(w) >= 2 and w not in UNIT_WORDS and w not in STOP_WORDS and not w.isdigit():
            out.append(w)
    return out


def weight(w: str) -> float:
    if w in GENERIC:
        return 0.25
    if w in MEDIUM or len(w) == 2:
        return 0.5
    return 1.5 if len(w) >= LONG_WORD else 1.0


def overlap(a: Iterable[str], b: Iterable[str]) -> float:
    return sum(weight(w) for w in set(a) & set(b))


def alnum(text: Any) -> str:
    return ALNUM.sub("", str(text or "").lower())


def name_tokens(text: Any) -> list[str]:
    return [t for t in SPLIT.split(str(text or "").lower()) if t]


def names_match(token: str, names: Iterable[str]) -> bool:
    for n in names:
        if token == n or (len(token) >= NAME_MIN and n.startswith(token)) or (len(n) >= NAME_MIN and token.startswith(n)):
            return True
    return False


def quantities(f: Mapping[str, Any]) -> list[dict]:
    v = f.get("v") or {}
    out = [v[k] for k in ("quantity", "value", "min", "typ", "max", "voltage", "frequency") if st.is_quantity(v.get(k))]
    out += [q for q in v.get("quantities") or [] if st.is_quantity(q)]
    for d in (v.get("fields") or {}).values() if isinstance(v.get("fields"), Mapping) else []:
        if isinstance(d, Mapping) and st.is_quantity(d.get("step")):
            out.append(d["step"])
    return out


def units(f: Mapping[str, Any]) -> set[str]:
    out = {q["u"] for q in quantities(f)}
    v = f.get("v") or {}
    if f["kind"] == "formula":
        result = v.get("result") or {}
        out |= {str(result.get("unit"))} if isinstance(result, Mapping) and result.get("unit") else set()
        out |= {str(u) for u in (v.get("vars") or {}).values() if isinstance(u, str)}
    return out - {DIMENSIONLESS}


def magnitude(f: Mapping[str, Any], unit: str) -> float | None:
    for q in quantities(f):
        if q["u"] == unit:
            try:
                x = abs(Decimal(q["n"]))
            except InvalidOperation:
                continue
            return math.log10(float(x)) if x > 0 else None
    return None


def name_of(f: Mapping[str, Any]) -> str:
    v = f.get("v") or {}
    return str(v.get("name") or v.get("target") or v.get("setting") or v.get("on") or "")


def implied_units(f: Mapping[str, Any]) -> set[str]:
    found = units(f)
    if found or f["kind"] not in VALUE_KINDS:
        return found
    raw = [SYNONYMS.get(w, w) for w in SPLIT.split(CAMEL.sub(" ", name_of(f)).lower()) if w]
    out = {UNIT_DIMS[w] for w in raw if w in UNIT_DIMS} or {UNIT_DIMS[w] for w in raw if w in DIMENSION_WORDS}
    if any(w.startswith("hour") for w in raw):
        out = {{"A": "Ah", "W": "Wh"}.get(u, u) for u in out}
    return out


def fw_words(f: Mapping[str, Any]) -> list[str]:
    v = f.get("v") or {}
    k = f["kind"]
    if k == "prop":
        return words(v.get("name"))
    if k == "use":
        return words(str(v.get("setting", "")).replace("parameter.", "")) + words(tail(str(v.get("subject") or "")).split(":")[-1])
    if k == "assign":
        return words(v.get("target"))
    if k == "regop":
        return words(v.get("on")) + words(v.get("expr"))
    if k == "dev":
        return ["address"] if v.get("address") else []
    return words(v.get("name"))


def doc_words(f: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    v = f.get("v") or {}
    k = f["kind"]
    if k in ("limit", "timing"):
        return words(v.get("param")), words(v.get("conditions"))
    if k == "treg":
        fields = v.get("fields") if isinstance(v.get("fields"), Mapping) else {}
        return words(v.get("name")) + [w for n in fields for w in words(n)], []
    if k == "tpin":
        return words(v.get("name")), words(v.get("function"))
    if k == "strap":
        return words(v.get("pin")) + words(v.get("condition")) + words(render.short(v.get("selects"), 200)), []
    if k == "formula":
        return words(v.get("expr")) + words(render.short(v.get("result"))), words(" ".join(v.get("vars") or {}))
    if k in ("field", "reg"):
        return words(v.get("name")), words(render.short(v.get("values"), 200))
    if k in ("req", "std"):
        return words(v.get("param")), words(v.get("text"))
    return [], words(v.get("text"))


@dataclass
class Subject:
    key: str
    title: str
    parts: list[dict] = field(default_factory=list)
    target: str | None = None
    nodes: list[dict] = field(default_factory=list)
    periphs: list[dict] = field(default_factory=list)
    names: set[str] = field(default_factory=set)
    pads: list[dict] | None = None
    pins: list[str] = field(default_factory=list)
    values: list[dict] = field(default_factory=list)


@dataclass
class Cache:
    fw_names: list[tuple[dict, list[str], list[str]]]
    doc_words: dict[int, tuple[list[str], list[str], set[str]]]


def cache_of(ix: Index) -> Cache:
    c = getattr(ix, "review_cache", None)
    if c is None:
        rows = []
        for k in NAME_KINDS:
            for f in ix.by_kind(k):
                v = f.get("v") or {}
                toks = name_tokens(v.get("name") or v.get("target"))
                paths = [t for c2 in f.get("cites") or [] if str(c2.get("src", "")).startswith(SOURCE_PREFIX)
                         for t in name_tokens(str(c2.get("src", "")).split(":", 2)[-1])] if k == "const" else []
                rows.append((f, toks, paths))
        c = Cache(rows, {})
        ix.review_cache = c
    return c


def doc_terms(ix: Index, f: Mapping[str, Any]) -> tuple[list[str], list[str], set[str]]:
    c = cache_of(ix)
    got = c.doc_words.get(id(f))
    if got is None:
        main, extra = doc_words(f)
        got = (main, [w for w in extra if w not in set(main)], units(f))
        c.doc_words[id(f)] = got
    return got


def type_names(ix: Index, target: str | None) -> set[str]:
    f = ix.state.get(target) if target else None
    if f is None or f["kind"] != "type":
        return set()
    v = f.get("v") or {}
    out = {alnum(v.get("name"))} | {alnum(tail(f["a"]))}
    for m in v.get("mpn") or []:
        out |= {t for t in name_tokens(m) if len(t) >= NAME_MIN and any(ch.isdigit() for ch in t)}
    return {n for n in out if len(n) >= 3}


def periph_names(p: Mapping[str, Any]) -> set[str]:
    v = p.get("v") or {}
    return {x.lower() for x in (v.get("name"), v.get("type")) if x}


def periph_hit(token: str, p: Mapping[str, Any]) -> bool:
    for n in periph_names(p):
        if token == n or (len(n) >= PERIPH_TYPE_MIN and token.startswith(n) and token[len(n):].isdigit()):
            return True
    return False


def unit_address(path: str) -> int | None:
    m = UNIT_ADDRESS.search(str(path or "").split("/")[-1])
    return int(m.group(1), 16) if m else None


def base_of(p: Mapping[str, Any]) -> int | None:
    b = str((p.get("v") or {}).get("base") or "")
    try:
        return int(b, 16) if b else None
    except ValueError:
        return None


def is_mcu(ix: Index, part: Mapping[str, Any]) -> bool:
    return part["a"] in ix.mcu_parts() or bool((part.get("v") or {}).get("chip"))


def scalar(f: Mapping[str, Any]) -> bool:
    v = f.get("v") or {}
    return f["kind"] in ("prop", "dev") and (isinstance(v.get("value"), (int, float)) and not isinstance(v.get("value"), bool) or bool(v.get("address")))


def visible(f: Mapping[str, Any] | None, image: str | None) -> bool:
    return f is not None and walks.visible(f, image)


class Resolver:
    def __init__(self, ix: Index, image: str | None):
        self.ix = ix
        self.image = image

    def type_of_node(self, node: Mapping[str, Any]) -> str | None:
        v = node.get("v") or {}
        cands = [c.split(",")[-1] for c in v.get("compatible") or []] + [str(v.get("path", "")).rsplit("/", 1)[-1].split("@")[0]]
        for c in cands:
            t = self.ix.type_of(c) if len(c) >= 4 else None
            if t and names_match(alnum(c), type_names(self.ix, t)):
                return t
        return None

    def periph_of_node(self, node: Mapping[str, Any]) -> dict | None:
        at = unit_address((node.get("v") or {}).get("path", ""))
        if at is None:
            return None
        return next((p for p in self.ix.by_kind("periph") if base_of(p) == at), None)

    def nodes_for_parts(self, parts: list[dict], target: str | None) -> list[dict]:
        found: dict[str, dict] = {}
        pa = {p["a"] for p in parts}
        for d in self.ix.by_kind("dev"):
            if (d.get("v") or {}).get("represents") in pa and visible(d, self.image):
                for n in d.get("premises") or []:
                    g = self.ix.state.get(n)
                    if g is not None and g["kind"] == "node":
                        found[n] = g
        if target and target.startswith("type:"):
            for n in self.ix.by_kind("node"):
                if visible(n, self.image) and self.type_of_node(n) == target:
                    found[n["a"]] = n
        return sorted(found.values(), key=lambda f: f["a"])

    def part_subject(self, parts: list[dict], key: str | None = None, pads: list[dict] | None = None) -> Subject:
        first = parts[0]
        v = first.get("v") or {}
        target = v.get("type") or v.get("chip")
        refs = ", ".join(sorted({str((p.get("v") or {}).get("ref")) for p in parts}))
        label = tail(target) if target else (v.get("mpn") or v.get("text") or "no datasheet type")
        s = Subject(key or first["a"], f"{refs} ({label})", parts=list(parts), target=target, pads=pads)
        s.names = type_names(self.ix, target) | self.feature_names(parts)
        s.nodes = self.nodes_for_parts(parts, target)
        return s

    def feature_names(self, parts: list[dict]) -> set[str]:
        pa = {p["a"] for p in parts}
        groups = {g["a"] for g in self.ix.by_kind("grp") if pa & set((g.get("v") or {}).get("members") or [])}
        out = set()
        for f in self.ix.by_kind("feat"):
            if groups & set((f.get("v") or {}).get("groups") or []):
                out |= {w for w in name_tokens((f.get("v") or {}).get("name")) if len(w) >= NAME_MIN}
        return out

    def value_subject(self, f: Mapping[str, Any]) -> Subject:
        return Subject(f["a"], f"{render.value(f)[:80]} (a firmware value, against the product's requirements and standards)", values=[dict(f)])

    def type_subject(self, t: Mapping[str, Any]) -> Subject:
        parts = sorted(self.ix.referrers(t["a"], "type", "part"), key=lambda f: walks.natural(f["a"]))
        if parts:
            return self.part_subject(parts, key=t["a"])
        s = Subject(t["a"], f"{tail(t['a'])} (no part on the board has this type)", target=t["a"])
        s.names = type_names(self.ix, t["a"])
        s.nodes = self.nodes_for_parts([], t["a"])
        return s

    def periph_subject(self, p: Mapping[str, Any], nodes: list[dict] | None = None) -> Subject:
        v = p.get("v") or {}
        s = Subject(p["a"], f"{v.get('name')} ({v.get('chip')})", target=v.get("chip"), periphs=[dict(p)])
        s.names = periph_names(p)
        at = base_of(p)
        found = {n["a"]: n for n in nodes or []}
        if at is not None:
            for n in self.ix.by_kind("node"):
                if unit_address((n.get("v") or {}).get("path", "")) == at and visible(n, self.image):
                    found[n["a"]] = n
        s.nodes = sorted(found.values(), key=lambda f: f["a"])
        signal = re.compile(r"^" + re.escape(str(v.get("name") or "").upper()) + r"[0-9]*_")
        for u in self.ix.by_kind("use"):
            uv = u.get("v") or {}
            if uv.get("setting") == "signal" and signal.match(str(uv.get("value", "")).upper()) and visible(u, self.image):
                if uv.get("subject") not in s.pins:
                    s.pins.append(str(uv.get("subject")))
        return s

    def periph_subjects(self, p: Mapping[str, Any], nodes: list[dict] | None = None) -> list[Subject]:
        out = [self.periph_subject(p, nodes)]
        for d in self.ix.referrers(p["a"], "bus", "dev"):
            if visible(d, self.image):
                out += [s for s in self.subjects_of(d) if s.key not in {o.key for o in out}]
        return out

    def node_subject(self, node: Mapping[str, Any], bus: bool = True) -> list[Subject]:
        reps = [self.ix.state.get(str((d.get("v") or {}).get("represents"))) for d in self.ix.referrers(node["a"], "premises", "dev")]
        reps = [p for p in reps if p is not None]
        if reps:
            s = self.part_subject(reps)
            if node["a"] not in {n["a"] for n in s.nodes}:
                s.nodes.insert(0, dict(node))
            return [s]
        t = self.type_of_node(node)
        if t and self.ix.state.get(t):
            s = self.type_subject(self.ix.state.get(t))
            if node["a"] not in {n["a"] for n in s.nodes}:
                s.nodes.insert(0, dict(node))
            return [s]
        p = self.periph_of_node(node)
        if p is not None:
            return self.periph_subjects(p, [dict(node)]) if bus else [self.periph_subject(p, [dict(node)])]
        path = str((node.get("v") or {}).get("path"))
        if bus:
            owners = []
            for p in self.ix.referrers(node["a"], None, "prop"):
                owner = self.ix.state.get(str((p.get("v") or {}).get("node") or ""))
                if owner is not None and owner["a"] != node["a"] and visible(owner, self.image):
                    for s in self.node_subject(owner, bus=False):
                        if s.key not in {o.key for o in owners} and (s.parts or s.target):
                            owners.append(s)
            if owners:
                return owners
        parent = (node.get("v") or {}).get("parent")
        if parent and self.ix.state.get(parent):
            up = self.node_subject(self.ix.state.get(parent), bus=False)
            if up and up[0].periphs:
                up[0].nodes.append(dict(node))
                return up
        return [Subject(node["a"], f"{path} (no part or peripheral)", nodes=[dict(node)])]

    def net_subjects(self, net: Mapping[str, Any]) -> list[Subject]:
        pads = walks.pads_on_net(self.ix, net["a"])
        by_part: dict[str, list[dict]] = {}
        for p in pads:
            by_part.setdefault(str((p.get("v") or {}).get("part")), []).append(p)
        typed, plain, pins = [], [], []
        for pa, ps in sorted(by_part.items(), key=lambda kv: walks.natural(kv[0])):
            part = self.ix.state.get(pa)
            if part is None:
                continue
            if is_mcu(self.ix, part):
                pins += [cp for cp in (walks.chip_pin_of(self.ix, q) for q in ps) if cp]
            elif (part.get("v") or {}).get("type"):
                typed.append(self.part_subject([part], pads=ps))
            else:
                plain.append(part)
        head = Subject(net["a"], f"{(net.get('v') or {}).get('name')} (net)", parts=plain, pads=pads, pins=pins)
        return [head] + typed

    def subjects_of(self, f: Mapping[str, Any]) -> list[Subject]:
        ix, k, v = self.ix, f["kind"], f.get("v") or {}
        if k == "part":
            return [] if is_mcu(ix, f) else [self.part_subject([dict(f)])]
        if k == "bom":
            part = ix.state.get(f"part:{f['a'].split(':', 1)[1]}")
            return self.subjects_of(part) if part else [Subject(f["a"], f"{v.get('ref')} (bill of materials only)", parts=[dict(f)])]
        if k == "type":
            return [self.type_subject(f)]
        if k == "node":
            return self.node_subject(f)
        if k in ("prop", "dev"):
            node = ix.state.get(str(v.get("node"))) if k == "prop" else next(
                (ix.state.get(n) for n in f.get("premises") or [] if st.kind_of(n) == "node" and ix.state.get(n)), None)
            return self.node_subject(node) if node else []
        if k == "net":
            return self.net_subjects(f)
        if k == "pad":
            part = ix.state.get(str(v.get("part")))
            if part is not None and not is_mcu(ix, part):
                return [self.part_subject([part])]
            net = ix.state.get(str(v.get("net")))
            return self.net_subjects(net) if net else []
        if k == "pin":
            out = []
            for p in walks.pads_of_pin(ix, f["a"]):
                net = ix.state.get(str((p.get("v") or {}).get("net")))
                if net:
                    out += self.net_subjects(net)
            return out or [Subject(f["a"], f"{v.get('name')} (no pad on the schematic)", pins=[f["a"]])]
        if k == "use":
            subj = ix.state.get(str(v.get("subject")))
            return self.subjects_of(subj) if subj and subj["kind"] in ("pin", "periph") else []
        if k == "periph":
            return self.periph_subjects(f)
        if k in ("reg", "field", "gate", "irq"):
            p = ix.state.get(str(v.get("periph") or (v.get("periphs") or [None])[0] or ""))
            if p is None and k == "field":
                reg = ix.state.get(str(v.get("reg")))
                p = ix.state.get(str((reg or {}).get("v", {}).get("periph")))
            return [self.periph_subject(p)] if p else []
        if k in ("limit", "timing", "treg", "tpin", "strap", "quirk", "formula"):
            t = ix.state.get(str(v.get("of")))
            return [self.type_subject(t)] if t is not None and t["kind"] == "type" else []
        if k in NAME_KINDS:
            toks = name_tokens(v.get("name") or v.get("target"))
            for t in ix.by_kind("type"):
                if any(names_match(tok, type_names(ix, t["a"])) for tok in toks):
                    return [self.type_subject(t)]
            for tok in toks:
                p = self.periph_named(tok)
                if p is not None:
                    return [self.periph_subject(p)]
            return []
        if k in ("req", "says", "note", "quirk", "remark") and not v.get("about") and not v.get("of"):
            return self.named_in_text(f)
        if k in ("req", "says", "note"):
            out = []
            for x in v.get("about") or []:
                g = ix.state.get(x)
                if g is not None and g["kind"] == "grp":
                    for m in (g.get("v") or {}).get("members") or []:
                        if ix.state.get(m):
                            out += self.subjects_of(ix.state.get(m))
                elif g is not None and g["kind"] in ("part", "type", "node", "net"):
                    out += self.subjects_of(g)
            return out
        if k == "grp":
            out = []
            for m in v.get("members") or []:
                if ix.state.get(m):
                    out += self.subjects_of(ix.state.get(m))
            return out
        return []

    def periph_named(self, text: str) -> dict | None:
        t = alnum(text)
        hits = [p for p in self.ix.by_kind("periph") if periph_hit(t, p)]
        exact = [p for p in hits if alnum((p.get("v") or {}).get("name")) == t]
        return (exact or hits or [None])[0]

    def named_in_text(self, f: Mapping[str, Any]) -> list[Subject]:
        ix = self.ix
        toks = [t for t in name_tokens((f.get("v") or {}).get("text")) if len(t) >= NAME_MIN]
        out = [self.type_subject(t) for t in ix.by_kind("type") if any(names_match(tok, type_names(ix, t["a"])) for tok in toks)]
        if not out and f["kind"] == "note":
            board = f["a"].split(":")[1]
            for ref in REF_TEXT.findall(str((f.get("v") or {}).get("text") or "")):
                part = ix.state.get(f"part:{board}:{ref}")
                if part is not None and not is_mcu(ix, part):
                    out.append(self.part_subject([part]))
        return out[:WORDS_SUBJECTS]

    def resolve(self, text: str) -> tuple[list[Subject], str | None]:
        ix = self.ix
        if text not in ix.state.by_address and not ix.named(text):
            p = self.periph_named(text)
            if p is not None:
                return self.periph_subjects(p)[:MAX_BLOCKS], None
        exact = text in ix.state.by_address or bool(ix.named(text)) or ix.type_of(text) is not None
        cands = lookups.resolve(ix, text, self.image)
        if exact and ix.type_of(text) and not ix.named(text):
            cands = [ix.state.get(ix.type_of(text))] + cands
        out, mcu = self.collect(cands, exact)
        if not out and not exact:
            hits = lookups.search(ix, text, None, self.image).rows
            cands = [h for h in hits if isinstance(h, Mapping)]
            out = self.tally(cands)
        if not out:
            value = next((f for f in cands if f is not None and f["kind"] in VALUE_KINDS and quantities(f)), None)
            if value is not None:
                out.append(self.value_subject(value))
        note = f"{mcu} is the MCU: review one of its peripherals, a pin or a net" if mcu and not out else None
        return out[:MAX_BLOCKS], note

    def tally(self, hits: list[dict]) -> list[Subject]:
        count: dict[str, int] = {}
        first: dict[str, Subject] = {}
        for f in hits:
            for s in self.subjects_of(f):
                count[s.key] = count.get(s.key, 0) + 1
                first.setdefault(s.key, s)
        ranked = sorted(count, key=lambda k: (-count[k], list(first).index(k)))
        out: list[Subject] = []
        held: set[str] = set()
        for k in ranked:
            parts = {p["a"] for p in first[k].parts}
            if parts and parts <= held:
                continue
            held |= parts
            out.append(first[k])
            if len(out) >= WORDS_SUBJECTS:
                break
        return out

    def collect(self, cands: list, exact: bool) -> tuple[list[Subject], str | None]:
        ix = self.ix
        out: list[Subject] = []
        seen: set[str] = set()
        used = 0
        mcu = None
        for f in cands:
            if f is None:
                continue
            got = self.subjects_of(f)
            if not got and f["kind"] == "part" and is_mcu(ix, f):
                mcu = f["a"]
            fresh = 0
            for s in got:
                if s.key not in seen:
                    seen.add(s.key)
                    out.append(s)
                    fresh += 1
            if not fresh:
                continue
            used += 1
            if exact or used >= WORDS_SUBJECTS or len(out) >= MAX_BLOCKS:
                break
        return out, mcu


class Sheet:
    def __init__(self, ix: Index, image: str | None):
        self.ix = ix
        self.image = image
        self.n = 0
        self.nets: dict[str, list[str]] = {}

    def number(self) -> int:
        self.n += 1
        return self.n

    def group(self, tier: str, what: str, cells: list[tuple]) -> Group:
        facts = [c[1] for c in cells if isinstance(c[1], Mapping)]
        weakest = render.weakest(facts) or "-"
        return Group(f"pair {self.number()}, {tier}{': ' + what if what else ''} (weakest {weakest})", cells)

    def expand_nodes(self, s: Subject) -> tuple[list[dict], list[dict]]:
        ix = self.ix
        found = {n["a"]: n for n in s.nodes}
        frontier = list(found)
        for _ in range(NODE_DEPTH):
            nxt = []
            for n in ix.by_kind("node"):
                if (n.get("v") or {}).get("parent") in frontier and n["a"] not in found and visible(n, self.image):
                    found[n["a"]] = n
                    nxt.append(n["a"])
            frontier = nxt
        if not s.periphs:
            for a in list(found):
                for p in ix.referrers(a, "node", "prop"):
                    for r in (p.get("v") or {}).get("refs") or []:
                        g = ix.state.get(r)
                        if g is not None and g["kind"] == "node" and not str((g.get("v") or {}).get("path", "")).startswith("/soc") \
                                and r not in found and visible(g, self.image):
                            found[r] = g
        buses = []
        for n in s.nodes:
            parent = ix.state.get(str((n.get("v") or {}).get("parent") or ""))
            if parent is not None and parent["a"] not in found and str((parent.get("v") or {}).get("path", "")).startswith("/soc"):
                buses.append(parent)
        return sorted(found.values(), key=lambda f: f["a"]), buses

    def firmware(self, s: Subject) -> tuple[list[dict], dict[str, list[dict]]]:
        ix = self.ix
        if s.values:
            return list(s.values), {}
        out: dict[str, dict] = {}
        pin_props: dict[str, list[dict]] = {}
        nodes, buses = self.expand_nodes(s)
        for n in nodes:
            for p in sorted(ix.referrers(n["a"], "node", "prop"), key=lambda f: f["a"]):
                v = p.get("v") or {}
                if not visible(p, self.image) or v.get("name") in STRUCTURAL_PROPS:
                    continue
                refs = v.get("refs") or []
                for r in refs:
                    if st.kind_of(r) == "pin":
                        pin_props.setdefault(r, []).append(p)
                if refs and not quantities(p):
                    continue
                out[p["a"]] = p
            for d in ix.referrers(n["a"], "premises", "dev"):
                if visible(d, self.image) and (d.get("v") or {}).get("address"):
                    out[d["a"]] = d
        for b in buses:
            for p in ix.referrers(b["a"], "node", "prop"):
                if quantities(p) and visible(p, self.image):
                    out[p["a"]] = p
        periphs = list(s.periphs)
        for n in nodes:
            for d in ix.referrers(n["a"], "premises", "dev"):
                bus = ix.state.get(str((d.get("v") or {}).get("bus") or ""))
                if bus is not None and bus["a"] not in {p["a"] for p in periphs}:
                    periphs.append(bus)
        own = {p["a"] for p in s.periphs}
        for p in periphs:
            for u in walks.uses_of(ix, p["a"], self.image):
                if p["a"] in own or quantities(u):
                    out[u["a"]] = u
            if p["a"] in own:
                for op in ix.referrers(p["a"], "periph", "regop"):
                    if visible(op, self.image):
                        out[op["a"]] = op
        if s.names:
            for f, toks, paths in cache_of(ix).fw_names:
                if not visible(f, self.image):
                    continue
                if s.periphs:
                    hit = any(periph_hit(t, p) or (t.startswith(HANDLE) and periph_hit(t[len(HANDLE):], p)) for t in toks for p in s.periphs)
                else:
                    hit = any(names_match(t, s.names) for t in toks + paths)
                if hit:
                    out[f["a"]] = f
        rows = sorted(out.values(), key=lambda f: (FW_ORDER.get(f["kind"], 9), f["a"]))
        return rows, pin_props

    def documents(self, s: Subject) -> list[dict]:
        ix = self.ix
        if s.values and not s.target:
            return [f for f in ix.by_kind("req") + ix.by_kind("std") if quantities(f)]
        if not s.target:
            return []
        return [f for f in lookups.doc_facts(ix, s.target) if f["kind"] in REVIEW_DOC_KINDS]

    def requirements(self, s: Subject) -> list[dict]:
        ix = self.ix
        if s.values:
            return []
        about = {p["a"] for p in s.parts} | {n["a"] for n in s.nodes} | ({s.target} if s.target else set())
        for g in ix.by_kind("grp"):
            if about & set((g.get("v") or {}).get("members") or []):
                about.add(g["a"])
        out = []
        for r in ix.by_kind("req"):
            v = r.get("v") or {}
            if about & set(v.get("about") or []):
                out.append(r)
            elif s.names and not s.periphs and any(names_match(t, s.names) for t in name_tokens(v.get("text")) if len(t) >= NAME_MIN):
                out.append(r)
        return out

    def tpins_by_name(self, s: Subject) -> list[dict]:
        if not s.target or not s.target.startswith("type:"):
            return []
        return self.ix.referrers(s.target, "of", "tpin")

    def usable(self, net_address: str | None) -> bool:
        net = self.ix.state.get(str(net_address or ""))
        if net is None or (net.get("v") or {}).get("role") in RAIL_ROLES:
            return False
        return len(walks.pads_on_net(self.ix, net["a"])) <= BUSY_NET_PADS

    def across(self, net_address: str) -> list[str]:
        if net_address in self.nets:
            return self.nets[net_address]
        out, frontier = [net_address], [net_address]
        for _ in range(MATE_HOPS):
            nxt = []
            for n in frontier:
                for p in walks.pads_on_net(self.ix, n):
                    for other in walks.mated(self.ix, p["a"]):
                        op = self.ix.state.get(other)
                        on = ((op or {}).get("v") or {}).get("net")
                        if on and on not in out:
                            out.append(on)
                            nxt.append(on)
            frontier = nxt
        self.nets[net_address] = out
        return out

    def neighbours(self, pad: Mapping[str, Any], skip: set[str]) -> list[tuple[dict, str]]:
        ix = self.ix
        net = str((pad.get("v") or {}).get("net") or "")
        if not self.usable(net):
            return []
        out = []
        for n in self.across(net):
            if not self.usable(n):
                continue
            for q in walks.pads_on_net(ix, n):
                part = ix.state.get(str((q.get("v") or {}).get("part")))
                if part is None or part["a"] in skip or is_mcu(ix, part) or not quantities(part):
                    continue
                if part["a"] not in {p["a"] for p, _ in out}:
                    out.append((part, n))
        return out

    def pin_groups(self, s: Subject, pin_props: dict[str, list[dict]]) -> list[Group]:
        ix = self.ix
        skip = {p["a"] for p in s.parts}
        own_pads = list(s.pads) if s.pads is not None else [q for p in s.parts for q in walks.pads_of_part(ix, p["a"])]
        links: dict[str, dict[str, list]] = {}

        def slot(pin: str) -> dict[str, list]:
            return links.setdefault(pin, {"own": [], "props": [], "mcu": []})

        for pad in own_pads:
            net = str((pad.get("v") or {}).get("net") or "")
            if not self.usable(net):
                continue
            for n in self.across(net):
                if not self.usable(n):
                    continue
                for q in walks.pads_on_net(ix, n):
                    cp = walks.chip_pin_of(ix, q)
                    if cp:
                        sl = slot(cp)
                        if pad not in sl["own"] and str((pad.get("v") or {}).get("part")) in skip:
                            sl["own"].append(pad)
                        if q not in sl["mcu"]:
                            sl["mcu"].append(q)
        for pin in s.pins:
            slot(pin)
        for pin, props in pin_props.items():
            slot(pin)["props"] += [p for p in props if p not in links[pin]["props"]]
        by_name = self.tpins_by_name(s)
        out = []
        for pin in sorted(links, key=walks.natural):
            sl = links[pin]
            if not sl["mcu"]:
                sl["mcu"] = walks.pads_of_pin(ix, pin)
            cells: list[tuple] = []
            uses = [u for u in walks.uses_of(ix, pin, self.image) if (u.get("v") or {}).get("setting") in PIN_SETTINGS]
            cells += [("firmware", p) for p in sl["props"]] + [("firmware", u) for u in uses]
            if not uses and ix.state.matched:
                cells.append(("firmware", f"no chip-use line of {pin} in {self.image or 'any image'}"))
            cells += [("board", q) for q in sl["mcu"]] + [("board", q) for q in sl["own"] if q not in sl["mcu"]]
            nets = sorted({str((q.get("v") or {}).get("net")) for q in sl["mcu"]} - {"None"})
            if s.parts and not sl["own"] and sl["props"]:
                refs = ", ".join(str((p.get("v") or {}).get("ref")) for p in s.parts)
                cells.append(("board", f"no pad of {refs} is on " + (", ".join(nets) or "a net at this pin") + " or a net mated to it"))
            if s.periphs:
                seen = set()
                for q in sl["mcu"]:
                    for part, _ in self.neighbours(q, skip)[:NEIGHBOURS_PER_PIN]:
                        if part["a"] not in seen:
                            seen.add(part["a"])
                            cells.append(("board", part))
            docs = []
            for q in sl["own"]:
                tp = walks.tpin_for(ix, q)
                if tp is not None and tp not in docs:
                    docs.append(tp)
            if not docs:
                for p in sl["props"]:
                    pn = alnum((p.get("v") or {}).get("name"))
                    for tp in by_name:
                        tn = alnum((tp.get("v") or {}).get("name"))
                        if len(tn) >= 3 and tn in pn and tp not in docs:
                            docs.append(tp)
            cells += [("document", d) for d in docs]
            what = tail(pin).split(":")[-1] + (" on " + ", ".join(tail(n).split(":", 1)[-1] for n in nets) if nets else "")
            out.append(self.group(TIERS[SAME_PIN], what, cells))
        return out

    def registers(self, f: Mapping[str, Any], docs: list[dict]) -> list[dict]:
        fv = f.get("v") or {}
        if f["kind"] == "regop":
            got = [self.ix.state.get(str(fv.get(k) or "")) for k in ("field", "reg")]
            return [g for g in got if g is not None][:1]
        name = alnum(fv.get("name") or fv.get("target") or fv.get("on"))
        out = []
        for d in docs:
            if d["kind"] != "treg":
                continue
            dv = d.get("v") or {}
            rn = alnum(dv.get("name"))
            fields = dv.get("fields") if isinstance(dv.get("fields"), Mapping) else {}
            if any(len(c) >= NAME_MIN and c in name for c in {rn, REG_HALF.sub("", rn)}) or \
                    any(len(alnum(n)) > LONG_WORD and alnum(n) in name for n in fields):
                out.append(d)
        return out

    def prepare(self, docs: list[dict]) -> tuple[list[dict], dict[str, set[int]], dict[str, set[int]]]:
        by_word: dict[str, set[int]] = {}
        by_unit: dict[str, set[int]] = {}
        for i, d in enumerate(docs):
            if d["kind"] == "treg":
                continue
            main, extra, du = doc_terms(self.ix, d)
            for w in set(main) | set(extra):
                by_word.setdefault(w, set()).add(i)
            for u in du:
                by_unit.setdefault(u, set()).add(i)
        return docs, by_word, by_unit

    def pairs_for(self, s: Subject, f: Mapping[str, Any], prepared: tuple, drop: set[str]) -> list[tuple[tuple, dict, str]]:
        docs, by_word, by_unit = prepared
        fw = [w for w in fw_words(f) if w not in drop]
        fws = set(fw)
        fu = implied_units(f)
        chip = bool(s.periphs)
        found = []
        near_ids = set().union(*(by_word.get(w, set()) for w in fws), *(by_unit.get(u, set()) for u in fu))
        for i in sorted(near_ids):
            d = docs[i]
            main, extra, du = doc_terms(self.ix, d)
            score = overlap(fws, main) + CONDITION_WEIGHT * overlap(fws, extra)
            basis = main or extra
            total = sum(weight(w) for w in set(basis))
            coverage = overlap(fws, basis) / total if total else 0.0
            shared = fu & du
            needed = NAMED_SCORE * (UNITLESS_FACTOR if fu and not du else 1)
            distinct = len(fws & (set(main) | set(extra)))
            named = distinct >= 2 or coverage >= SINGLE_WORD_COVERAGE or f["kind"] == "dev"
            if score >= needed and named and (shared or not fu or not du):
                tier = SAME_NAME
            elif shared and (not chip or self.mentions(d, s)):
                tier = SAME_DIMENSION
            else:
                continue
            near = FAR
            if shared:
                unit = sorted(shared)[0]
                x, y = magnitude(f, unit), magnitude(d, unit)
                near = abs(x - y) if x is not None and y is not None else FAR
            bonus = SETTING_BONUS if tier == SAME_NAME and SETTING_WORDS & set(main) else 0.0
            found.append(((tier, 0 if shared else 1, -(coverage + bonus), -score, near, DOC_ORDER.get(d["kind"], 99), d["a"]), d, TIERS[tier]))
        found.sort(key=lambda t: t[0])
        named = [x for x in found if x[0][0] == SAME_NAME][:NAMED_PER_VALUE]
        return named if named else [x for x in found if x[0][0] == SAME_DIMENSION][:DIMENSION_PER_VALUE]

    def mentions(self, d: Mapping[str, Any], s: Subject) -> bool:
        main, extra, _ = doc_terms(self.ix, d)
        return bool(s.names & (set(main) | set(extra)))

    def board_pairs(self, s: Subject, f: Mapping[str, Any], drop: set[str]) -> list[tuple[tuple, dict, str]]:
        fu = units(f)
        if not fu or not s.parts:
            return []
        fw = [w for w in fw_words(f) if w not in drop]
        skip = {p["a"] for p in s.parts}
        found, seen = [], set()
        pads = list(s.pads) if s.pads is not None else [q for p in s.parts for q in walks.pads_of_part(self.ix, p["a"])]
        for pad in pads:
            tp = walks.tpin_for(self.ix, pad)
            terms = words(tail(str((pad.get("v") or {}).get("net") or "")).split(":")[-1])
            if tp is not None:
                terms += words((tp.get("v") or {}).get("name")) + words((tp.get("v") or {}).get("function"))
            for part, _ in self.neighbours(pad, skip):
                shared = fu & units(part)
                if not shared or part["a"] in seen:
                    continue
                seen.add(part["a"])
                score = overlap(fw, terms)
                tier = SAME_NAME if score >= NAMED_SCORE else SAME_DIMENSION
                unit = sorted(shared)[0]
                x, y = magnitude(f, unit), magnitude(part, unit)
                near = abs(x - y) if x is not None and y is not None else FAR
                found.append(((tier, 0, 0.0, -score, near, 0, part["a"]), part, TIERS[tier] + ", a board value"))
        found.sort(key=lambda t: t[0])
        return found[:BOARD_PER_VALUE]

    def findings(self, s: Subject, fw: list[dict]) -> tuple[list[str], list[dict]]:
        ix = self.ix
        targets = {p["a"] for p in s.parts} | {n["a"] for n in s.nodes} | {p["a"] for p in s.periphs} | set(s.pins)
        targets |= {f["a"] for f in fw} | ({s.target} if s.target else set())
        prefixes = tuple(t + c for t in targets for c in (":", "#", "/"))
        hits, general = [], []
        config = ix.state.config()
        for g in ix.state.findings:
            if self.image not in (None, g.get("image")) and g.get("image") is not None:
                continue
            if g.get("config") not in (None, config):
                continue
            addrs = list(g.get("subject") or []) + [x.get("fact") for x in g.get("sides") or [] if x.get("fact")] + list(g.get("premises") or [])
            if not g.get("subject") and not g.get("sides") and g.get("state") == "not-run":
                general.append(g)
            elif any(x in targets or str(x).startswith(prefixes) for x in addrs):
                hits.append(g)
        order = {"raised": 0, "fixed": 1, "not-run": 2}
        hits.sort(key=lambda g: (order.get(g.get("state"), 3), str(g.get("rule")), g["key"]))
        return ["finding: " + lookups.finding_row(ix, g) for g in hits], general

    def register_group(self, docs: list[dict], fw: list[dict]) -> Group:
        cells: list[tuple] = [("firmware", f) for f in fw[:REGISTER_FW_SHOWN]]
        if len(fw) > REGISTER_FW_SHOWN:
            cells.append(("firmware", f"and {len(fw) - REGISTER_FW_SHOWN} more: " + ", ".join(f["a"] for f in fw[REGISTER_FW_SHOWN:])))
        cells += [("document", d) for d in docs]
        names = ", ".join(str((d.get("v") or {}).get("name") or tail(d["a"])) for d in docs)
        return self.group(TIERS[SAME_REGISTER], names, cells)

    def block(self, s: Subject) -> tuple[list, int, list[dict], list[str]]:
        ix = self.ix
        rows: list = []
        problems = []
        fw, pin_props = self.firmware(s) if ix.state.matched else ([], {})
        docs = self.documents(s)
        reqs = self.requirements(s)
        nodes = ", ".join(n["a"] for n in s.nodes[:NODES_SHOWN]) + (f" and {len(s.nodes) - NODES_SHOWN} more" if len(s.nodes) > NODES_SHOWN else "")
        rows.append(f"block {s.key}: {s.title}" + (f"; documents of {s.target}" if s.target else "; no document type") +
                    (f"; nodes {nodes}" if nodes else ""))
        for p in s.parts:
            rows.append(p)
            bom = ix.state.get(f"bom:{p['a'].split(':', 1)[1]}") if p["kind"] == "part" else None
            if bom is not None:
                rows.append(bom)
        groups = self.pin_groups(s, pin_props) if not s.values else []
        rows += groups
        drop = set(s.names) | {w for n in s.names for w in words(n)}
        prepared = self.prepare(docs + [r for r in reqs if quantities(r)])
        by_register: dict[tuple, tuple[list[dict], list[dict]]] = {}
        ranked, unpaired = [], []
        for f in fw:
            regs = self.registers(f, docs)
            if regs:
                key = tuple(sorted(d["a"] for d in regs))
                by_register.setdefault(key, (regs, []))[1].append(f)
                if not quantities(f):
                    continue
            got = self.pairs_for(s, f, prepared, drop) + self.board_pairs(s, f, drop)
            if not got:
                if (quantities(f) or scalar(f)) and not regs:
                    unpaired.append(f)
                continue
            got.sort(key=lambda g: g[0])
            ranked.append(((got[0][0][0], got[0][0][1], FW_ORDER.get(f["kind"], 9), got[0][0][3], f["a"]), f, got))
        for key in sorted(by_register, key=lambda k: (not any(quantities(f) for f in by_register[k][1]), -len(by_register[k][1]), k)):
            regs, members = by_register[key]
            rows.append(self.register_group(regs, members))
        ranked.sort(key=lambda t: t[0])
        for _, f, got in ranked:
            cells: list[tuple] = [("firmware", f)] + [("board" if d["kind"] == "part" else "document", d, label) for _, d, label in got]
            rows.append(self.group(got[0][2], "", cells))
        npairs = len(groups) + len(by_register) + len(ranked)
        paired = {d["a"] for _, _, got in ranked for _, d, _ in got}
        rows += [r for r in reqs if r["a"] not in paired]
        if unpaired:
            shown = ", ".join(f"{f['a']} ({render.value(f)[:60]})" for f in unpaired[:UNPAIRED_SHOWN])
            more = f" and {len(unpaired) - UNPAIRED_SHOWN} more" if len(unpaired) > UNPAIRED_SHOWN else ""
            where = f"in the documents of {s.target}" if s.target else "held"
            rows.append(f"no comparable fact {where} for: {shown}{more}")
        found, general = self.findings(s, fw)
        rows += found
        if not s.target and not s.values:
            problems.append(f"{s.key} has no datasheet type, so its document column is empty")
        if ix.state.matched and not fw and not groups:
            problems.append(f"the image sets nothing that reaches {s.key}")
        return rows, npairs, general, problems


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def review(ix: Index, area: str = "", image: str | None = None) -> Answer:
    a = Answer("review", {"area": area}, image=image)
    text = str(area or "").strip()
    if not text:
        return a.miss("no area was given")
    subjects, note = Resolver(ix, image).resolve(text)
    if not subjects:
        a.miss(note or f"no part, node, net, pin, peripheral, part type or firmware value is named {text!r}")
        a.next = f'search("{text}")'
        return a
    sheet = Sheet(ix, image)
    blocks = []
    general: dict[str, dict] = {}
    problems: list[str] = []
    total = 0
    for s in subjects:
        rows, n, gen, probs = sheet.block(s)
        blocks.append(rows)
        total += n
        problems += probs
        for g in gen:
            general.setdefault(g["key"], g)
    what = ", ".join(s.key for s in subjects)
    a.rows.append(HEADER.format(area=text, blocks=f"{plural(len(subjects), 'block')} ({what}), {plural(total, 'pair')}"))
    for rows in blocks:
        a.rows += rows
    for g in general.values():
        a.rows.append(f"rule not run here: {g.get('rule')}: {g.get('reason')}")
    if not ix.state.matched:
        a.part(f"no store at {str(ix.state.head or 'HEAD')[:12]}, so the firmware column is empty; stores are held at "
               + ", ".join(ix.state.held_labels))
    elif total == 0:
        a.part("; ".join(problems) or "no comparable pair in this area")
    a.next = f'findings("{subjects[0].key}")'
    return a
