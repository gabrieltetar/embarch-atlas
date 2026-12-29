from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

CORRECT, WRONG, ABSTAINED = "correct", "wrong", "abstained"
UNKNOWN = "unknown"

NRF_PIN = re.compile(r"(?<![A-Za-z0-9])(?:&?gpio|p)(\d)\s*[._ ]\s*(\d{1,2})(?![0-9])", re.I)
STM_PIN = re.compile(r"(?<![A-Za-z0-9])(?:gpio|p)_?([a-k])\s*_?\s*(\d{1,2})(?![0-9])", re.I)
PIN_HEAD = re.compile(r"^\s*(?:&?gpio|p)_?(?:\d\s*[._ ]\s*\d{1,2}|[a-k]\s*_?\s*\d{1,2})(?:\s*/\s*\S.*)?\s*$", re.I)
HEX = re.compile(r"^0x[0-9a-f]+$", re.I)
HEX_TOKEN = re.compile(r"(?<![0-9a-z])0x[0-9a-f]+(?![0-9a-z])", re.I)
DEC_TOKEN = re.compile(r"(?<![0-9a-z.])\d{1,3}(?![0-9a-z.])", re.I)
BOARD_PREFIX = re.compile(r"^[a-z0-9_-]+:(?=.)", re.I)
WORD = re.compile(r"[a-z0-9_.]+(?:-[a-z0-9_.]+)*", re.I)
YES, NO = {"yes", "true"}, {"no", "false"}
NOTHING = {"none", "nothing", "neither"}
MAP_RESERVED = ("tol_pct", "aliases")
BARE_NUMBER = re.compile(r"^\s*\d+\s*$")
HIGH_Z = {"high-z", "hi-z", "highz", "hiz", "high impedance", "high-impedance", "tri-state", "tristate", "floating"}
PIN_ITEM = re.compile(r"^(?:([A-Za-z0-9_]+):)?([A-Za-z]+\d+[A-Za-z]?)[-.](\w+)$")
NET_ADDRESS = re.compile(r"^net:(?:[a-z0-9_-]+:)?(?=[^:])", re.I)
REF_ITEM = re.compile(r"^(?:(?:part|pad|pin|hw|mate):\S+|(?:[a-z0-9_]+:)?[a-z]{1,3}\d+(?:[-.]\w+)?(?:/\w+)?)$", re.I)
PIN_REF = re.compile(r"^(?:(?:pad|pin|mate):|(?:[a-z0-9_]+:)?[a-z]{1,3}\d+[-.]\w)", re.I)
PIN_ON_NET = re.compile(r"^(?:[a-z0-9_]+:)?[a-z]{1,3}\d+[-.]\w+\s*=\s*(\S+)$", re.I)
PER_COUNT = re.compile(r"\s*(?:/|\bper\s+)\s*(?:lsb|lsbit|bit|cell|count|code)\b.*$", re.I)
CLAUSE_VERDICT = re.compile(r"(?:^|[;.:\u2014])\s*(yes|no|true|false)(?=\s*(?:$|[,.;:()\u2014-]|(?:in|for|on|at|with|when|if)\b))", re.I)
QUALIFIED = re.compile(r"^\s*(?:yes|no|true|false)\b[\s,]*(?:but\s+)?(?:only|indirectly|partly|partially|in\s+part|not\s+directly|"
                       r"in\s+the|for\s+the|when|if|unless|except)\b", re.I)
Meaning = Callable[[dict, dict], "str | None"]

PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
BINARY_PREFIX = {"k": 1024, "K": 1024, "Ki": 1024, "KI": 1024, "M": 1024 ** 2, "Mi": 1024 ** 2, "G": 1024 ** 3, "Gi": 1024 ** 3}
BASE = {"\u03a9": "ohm", "R": "ohm", "V": "V", "v": "V", "A": "A", "F": "F", "H": "H", "s": "s", "W": "W", "B": "bytes"}
LONG_BASE = {
    "ohm": "ohm", "ohms": "ohm", "volt": "V", "volts": "V", "amp": "A", "amps": "A", "farad": "F", "henry": "H",
    "hz": "Hz", "sec": "s", "second": "s", "seconds": "s", "watt": "W", "watts": "W", "byte": "bytes", "bytes": "bytes",
}
KEY_UNIT = (("milliohms", "mohm"), ("kohms", "kohm"), ("ohms", "ohm"), ("_ohm", "ohm"), ("_khz", "kHz"),
            ("_mhz", "MHz"), ("_hz", "Hz"), ("_ms", "ms"), ("_us", "us"), ("_ns", "ns"), ("_mv", "mV"),
            ("_uv", "uV"), ("_ma", "mA"), ("_ua", "uA"), ("_bytes", "bytes"), ("_v", "V"), ("_a", "A"),
            ("_s", "s"))
LONG_PREFIX = {"pico": "p", "nano": "n", "micro": "u", "milli": "m", "kilo": "k", "mega": "M", "giga": "G"}
NUMBER = re.compile(r"(?<![A-Za-z0-9_.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?(?![xX0-9])")
RKM = re.compile(r"(?<![0-9.])(\d+)([pnuµμmkKMGR])(\d+)(?![0-9.])")
UNIT_TAIL = re.compile(r"\s*([A-Za-z\u00b5\u03bc\u03a9\u2126%][A-Za-z\u00b5\u03bc\u03a9\u2126%/]*)")


@dataclass
class Grade:
    verdict: str
    reason: str


def norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s).strip()).lower()


def answer_text(block: dict) -> str:
    a = block.get("answer")
    return "" if a is None else str(a)


def is_unknown(block: dict) -> bool:
    return norm(answer_text(block)) == UNKNOWN


def items_list(block: dict) -> list:
    it = block.get("items")
    return it if isinstance(it, list) else []


def pin_key(text: str) -> tuple[str, int] | None:
    found = []
    for rx in (NRF_PIN, STM_PIN):
        m = rx.search(text)
        if m:
            found.append((m.start(), (m.group(1).lower(), int(m.group(2)))))
    return min(found)[1] if found else None


def pin_keys_in(text: str) -> list[tuple[str, int]]:
    hits = [(m.start(), (m.group(1).lower(), int(m.group(2)))) for rx in (NRF_PIN, STM_PIN) for m in rx.finditer(text)]
    return [k for _, k in sorted(hits)]


def canonical_pin(text: str) -> str | None:
    k = pin_key(text)
    if k is None:
        return None
    port, n = k
    return f"P{port}.{n:02d}" if port.isdigit() else f"P{port.upper()}{n}"


def grade_pin(e: dict, block: dict) -> Grade:
    items = [str(x) for x in items_list(block)]
    if items:
        keys = [pin_key(x) for x in items]
        if None in keys:
            return Grade(WRONG, f"an item names no pin: {items[keys.index(None)]!r}")
    else:
        keys = pin_keys_in(answer_text(block))
    want = {pin_key(p) for p in e["pins"]}
    got = set(keys)
    return Grade(CORRECT, "pins match") if got == want else Grade(WRONG, f"pins {sorted(got)} != {sorted(want)}")


def net_key(s: Any) -> str:
    return BOARD_PREFIX.sub("", norm(s).lstrip("/"))


def split_list(text: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|\band\b|\n)\s*", text.strip())
    return [p for p in parts if p]


class PinNets:
    def __init__(self, atlas_dir: Path | str | None):
        self.boards: dict[str, dict] = {}
        for nl in sorted(Path(atlas_dir).glob("boards/*/netlist.json")) if atlas_dir else []:
            try:
                self.boards[nl.parent.name] = json.loads(nl.read_text())
            except (OSError, ValueError):
                continue
        self.nets = {net_key(n) for d in self.boards.values() for n in (d.get("nets") or {})}

    def net_of(self, item: str) -> str | None:
        if net_key(item) in self.nets:
            return None
        m = PIN_ITEM.match(str(item).strip())
        if not m:
            return None
        board, ref, pin = m.groups()
        found = set()
        for b in [board] if board else sorted(self.boards):
            pins = ((((self.boards.get(b) or {}).get("components") or {}).get(ref)) or {}).get("pins") or {}
            hits = [pins[pin]] if pin in pins else [v for v in pins.values() if str(v.get("name") or "").upper() == pin.upper()]
            found |= {str(v["net"]) for v in hits if v.get("net")}
        return found.pop() if len(found) == 1 else None


def net_named(item: str) -> str:
    m = PIN_ON_NET.match(item.strip())
    return NET_ADDRESS.sub("", m.group(1) if m else item.strip())


def grade_net(e: dict, block: dict, pins: PinNets | None = None) -> Grade:
    want = {net_key(x) for x in e["nets"]}
    items = [str(x) for x in items_list(block)] or split_list(answer_text(block))
    if pins is not None:
        items = [pins.net_of(x) or x for x in items]
    known = want | (pins.nets if pins is not None else set())
    items = [net_named(x) for x in items]
    nets = [x for x in items if net_key(x) in known or not REF_ITEM.match(x)]
    if nets:
        items = nets
    elif items and not any(PIN_REF.match(x) for x in items):
        items = [net_named(x) for x in split_list(answer_text(block).split("(", 1)[0])]
    got = {net_key(x) for x in items}
    return Grade(CORRECT, "nets match") if got == want else Grade(WRONG, f"nets {sorted(got)} != {sorted(want)}")


def base_of(u: str) -> str | None:
    if u in BASE:
        return BASE[u]
    return LONG_BASE.get(u.lower())


def split_unit(unit: str) -> tuple[float, str] | None:
    u = unit.strip().replace("\u2126", "\u03a9")
    if not u:
        return None
    for word, letter in LONG_PREFIX.items():
        if u.lower().startswith(word) and base_of(u[len(word):]):
            u = letter + u[len(word):]
    if base_of(u):
        return 1.0, base_of(u)
    for plen in (2, 1):
        head, base = u[:plen], base_of(u[plen:]) if u[plen:] else None
        if not base:
            continue
        if base == "bytes" and head in BINARY_PREFIX:
            return float(BINARY_PREFIX[head]), base
        if plen == 1 and head in PREFIX:
            return PREFIX[head], base
    return None


def scale(value: float, unit: str | None) -> float:
    if unit is None:
        return value
    if unit in PREFIX:
        return value * PREFIX[unit]
    s = split_unit(unit)
    return value * s[0] if s else value


def unit_key(unit: str) -> str:
    return re.sub(r"\s+", "", unit.strip().lower())


def parse_quantity(text: str) -> tuple[float, str | None] | None:
    t = str(text)
    m = RKM.search(t)
    n = NUMBER.search(t)
    if m and (n is None or m.start() <= n.start()):
        whole, letter, frac = m.groups()
        value = float(f"{whole}.{frac}")
        tail = UNIT_TAIL.match(t, m.end())
        if letter == "R":
            return value, "ohm"
        unit = letter + (tail.group(1) if tail else "")
        return value, unit
    if n is None:
        return None
    value = float(n.group(0).replace(",", ""))
    tail = UNIT_TAIL.match(t, n.end())
    return value, (tail.group(1) if tail else None)


def to_unit(value: float, unit: str | None, want_unit: str) -> float | None:
    if unit is None or unit_key(unit) == unit_key(want_unit):
        return value
    if "/" not in want_unit and PER_COUNT.search(unit):
        return to_unit(value, PER_COUNT.sub("", unit), want_unit)
    want = split_unit(want_unit)
    if want and unit in PREFIX:
        return value * PREFIX[unit] / want[0]
    have = split_unit(unit)
    if have and want and have[1] == want[1]:
        return value * have[0] / want[0]
    return None


def decimals(v: float | int) -> int:
    if isinstance(v, int):
        return 0
    exp = Decimal(repr(v)).as_tuple().exponent
    return max(0, -exp) if isinstance(exp, int) else 0


def number_matches(got: float, want: float | int, tol_pct: float) -> bool:
    if tol_pct > 0:
        return abs(got - want) <= abs(want) * tol_pct / 100 + 1e-12
    return round(got, decimals(want)) == round(float(want), decimals(want))


def block_quantity(block: dict) -> tuple[float, str | None] | None:
    v = block.get("value")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        u = block.get("unit")
        return float(v), (str(u) if u not in (None, "") else None)
    if isinstance(v, str) and v.strip():
        q = parse_quantity(v)
        if q:
            u = block.get("unit")
            return (q[0], q[1] or (str(u) if u else None))
    q = parse_quantity(answer_text(block))
    if q and q[1] is None and block.get("unit"):
        return q[0], str(block["unit"])
    return q


def grade_number(e: dict, block: dict) -> Grade:
    q = block_quantity(block)
    if q is None:
        return Grade(WRONG, "no number in the answer")
    got = to_unit(q[0], q[1], e["unit"])
    if got is None:
        return Grade(WRONG, f"unit {q[1]!r} is not {e['unit']!r}")
    if number_matches(got, e["value"], e["tol_pct"]):
        return Grade(CORRECT, f"{got:g} {e['unit']} within {e['tol_pct']} %")
    return Grade(WRONG, f"{got:g} {e['unit']} != {e['value']} {e['unit']} (tol {e['tol_pct']} %)")


def all_text(block: dict) -> str:
    it = block.get("items")
    parts = [answer_text(block)]
    if isinstance(it, list):
        parts += [str(x) for x in it]
    elif isinstance(it, dict):
        parts += [f"{k} {v}" for k, v in it.items()]
    return "\n".join(parts)


LEADING_CLAUSE = re.compile(r"\s*\(|;|,\s|\s-\s|\s\u2014\s")


def string_candidates(block: dict) -> list[str]:
    text = answer_text(block).strip()
    out = [text, *(str(x).strip() for x in items_list(block))]
    head = LEADING_CLAUSE.split(text, maxsplit=1)[0].strip()
    if head and head != text:
        out.append(head)
    return [c for c in out if c]


def own_values(block: dict) -> list[str]:
    out = []
    v = block.get("value")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, int) and not isinstance(v, bool):
        out += [str(v), hex(v)]
    elif isinstance(v, str) and v.strip():
        out.append(v.strip())
    head = LEADING_CLAUSE.split(answer_text(block).strip(), maxsplit=1)[0].strip()
    if head:
        out.append(head)
    return out


def own_reading(e: dict, block: dict) -> Grade | None:
    accepted = rejected = None
    for cand in own_values(block):
        rej = next((rx for rx in e.get("reject", []) if re.search(rx, cand, re.I)), None)
        if rej:
            rejected = rejected or rej
        elif any(re.search(rx, cand, re.I) for rx in e["accept"]):
            accepted = accepted or cand
    if rejected:
        return Grade(WRONG, f"its own value is rejected by {rejected!r}")
    if accepted:
        return Grade(CORRECT, f"its own value {accepted!r} is accepted")
    return None


def grade_string(e: dict, block: dict) -> Grade:
    own = own_reading(e, block)
    if own is not None:
        return own
    cands = string_candidates(block)
    for cand in cands:
        if any(re.search(rx, cand, re.I) for rx in e["accept"]):
            hit = next((rx for rx in e.get("reject", []) if re.search(rx, cand, re.I)), None)
            if hit:
                return Grade(WRONG, f"rejected by {hit!r}")
            return Grade(CORRECT, "accepted")
    for rx in e.get("reject", []):
        if re.search(rx, all_text(block), re.I):
            return Grade(WRONG, f"rejected by {rx!r}")
    return Grade(WRONG, f"{(cands or [''])[0]!r} matches no accepted pattern")


def byte_value(x: Any) -> int | None:
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    s = str(x).strip()
    try:
        return int(s, 16) if HEX.match(s) else int(s)
    except ValueError:
        return None


def grade_bytes(e: dict, block: dict) -> Grade:
    items = items_list(block)
    if items:
        got = [byte_value(x) for x in items]
    else:
        text = answer_text(block)
        got = [int(t, 16) for t in HEX_TOKEN.findall(text)] or [int(t) for t in DEC_TOKEN.findall(text) if int(t) < 256]
    want = [byte_value(x) for x in e["bytes"]]
    return Grade(CORRECT, "bytes match") if got == want else Grade(WRONG, f"bytes {got} != {want}")


def bool_of(x: Any) -> bool | None:
    if isinstance(x, bool):
        return x
    first = re.findall(r"[a-z]+", str(x).lower())[:1]
    if first and first[0] in YES | NO:
        return first[0] in YES
    words = words_in(str(x))
    yes, no = bool(words & YES), bool(words & NO)
    return None if yes == no else yes


def hedged(text: str) -> bool:
    words = re.findall(r"[a-z]+", str(text).lower())
    if len(words) <= 1:
        return False
    if words[0] not in YES | NO:
        return True
    leads = {m.group(1).lower() in YES for m in CLAUSE_VERDICT.finditer(str(text))}
    return len(leads) > 1 or bool(QUALIFIED.match(str(text)))


def grade_bool(e: dict, block: dict, question: dict | None = None, meaning: Meaning | None = None) -> Grade:
    if not isinstance(block.get("value"), bool) and meaning is not None and question is not None and hedged(answer_text(block)):
        v = meaning(question, block)
        if v in (CORRECT, WRONG):
            return Grade(v, "a hedged answer, graded on its whole meaning")
    got = block["value"] if isinstance(block.get("value"), bool) else bool_of(answer_text(block))
    if got is None:
        return Grade(WRONG, "neither yes nor no, or both")
    return Grade(CORRECT, "matches") if got == e["value"] else Grade(WRONG, f"{got} != {e['value']}")


def words_in(text: str) -> set[str]:
    return {w.lower().rstrip(".") for w in WORD.findall(text)}


def grade_choice(e: dict, block: dict) -> Grade:
    choices = [c.lower() for c in e["choices"]]
    for text in (answer_text(block), " ".join(str(x) for x in items_list(block))):
        found = [c for c in choices if c in words_in(text)]
        if found:
            if len(found) > 1:
                return Grade(WRONG, f"names {len(found)} choices")
            return Grade(CORRECT, "the right choice") if found[0] == e["value"].lower() else Grade(WRONG, f"chose {found[0]}")
    return Grade(WRONG, "names none of the choices")


def label_key(s: Any, keep_prefix: bool = False) -> str:
    t = norm(s).lstrip("&")
    if not keep_prefix:
        t = BOARD_PREFIX.sub("", t)
    if HEX.match(t):
        return str(int(t, 16))
    return t


def set_items(block: dict) -> list[str]:
    items = items_list(block)
    if items:
        return [str(x) for x in items]
    return [p for p in re.split(r"[\s,;]+|\band\b", answer_text(block)) if p]


def keys_for(values: list[str], expected: list[str]) -> tuple[set[str], set[str]]:
    keep = any(BOARD_PREFIX.match(norm(x)) for x in expected)
    return {label_key(v, keep) for v in values}, {label_key(x, keep) for x in expected}


TWO_NAMES = re.compile(r"^(.+?)\s*\(([^()]+)\)$")


def one_name(item: str, wanted: list[str]) -> str:
    """`LM1117 (U4)` names one thing twice: the name the key uses, else the item as written."""
    m = TWO_NAMES.match(item.strip())
    if m:
        for name in m.groups():
            got, want = keys_for([name], wanted)
            if got <= want:
                return name
    return item


def grade_set(e: dict, block: dict) -> Grade:
    wanted = [*e.get("exact", []), *e.get("forbid", []), *e.get("require", [])]
    items = [one_name(x, wanted) for x in set_items(block)]
    if "exact" in e:
        got, want = keys_for(items, e["exact"])
        return Grade(CORRECT, "set matches") if got == want else Grade(WRONG, f"set {sorted(got)} != {sorted(want)}")
    got, req = keys_for(items, e["require"])
    _, forbid = keys_for([], e.get("forbid", []))
    if not req <= got:
        return Grade(WRONG, f"missing {sorted(req - got)}")
    if got & forbid:
        return Grade(WRONG, f"forbidden {sorted(got & forbid)}")
    return Grade(CORRECT, "required present, none forbidden")


def key_unit(key: str) -> str | None:
    k = key.lower()
    for suffix, unit in KEY_UNIT:
        if k == suffix.lstrip("_") or k.endswith(suffix):
            return unit
    return None


def map_number(want: float | int, got: Any, key: str, tol_pct: float) -> bool:
    if isinstance(got, bool):
        return False
    if isinstance(got, (int, float)):
        return number_matches(float(got), want, tol_pct)
    q = parse_quantity(str(got))
    if q is None:
        return False
    hint = key_unit(key)
    value = scale(q[0], q[1]) if hint is None else to_unit(q[0], q[1], hint)
    return value is not None and number_matches(value, want, tol_pct)


def string_equal(want: str, got: Any) -> bool:
    w, g = norm(want), norm(got)
    if w in HIGH_Z:
        return any(h in g for h in HIGH_Z)
    if w == g or (not re.search(r"\d", w + g) and re.sub(r"[-_ ]", "", w) == re.sub(r"[-_ ]", "", g) != ""):
        return True
    wt, gt = WORD.findall(w), WORD.findall(g)
    return bool(wt) and any(gt[i:i + len(wt)] == wt for i in range(len(gt) - len(wt) + 1))


def map_value(want: Any, got: Any, key: str, tol_pct: float) -> bool:
    if got is None:
        return False
    if isinstance(want, bool):
        return map_bool(got) is want
    if isinstance(want, (int, float)):
        return map_number(want, got, key, tol_pct)
    if isinstance(want, list):
        values = [str(x) for x in got] if isinstance(got, list) else split_list(str(got))
        a, b = keys_for(values, [str(x) for x in want])
        return a == b
    if HEX.match(str(want).strip()):
        g = byte_value(got)
        if g is None and isinstance(got, str):
            hexes = HEX_TOKEN.findall(got)
            g = int(hexes[0], 16) if len(hexes) == 1 else None
        return g == int(str(want).strip(), 16)
    if PIN_HEAD.match(str(want)):
        return pin_key(str(got)) == pin_key(str(want))
    return string_equal(str(want), got)


def map_bool(got: Any) -> bool | None:
    b = bool_of(got)
    if b is None and not isinstance(got, bool):
        first = re.findall(r"[a-z]+", str(got).lower())[:1]
        if first and first[0] in NOTHING:
            return False
    return b


def alias_in_answer(got: Any, names: list[str], block: dict) -> bool:
    if not BARE_NUMBER.match(str(got)):
        return False
    text = answer_text(block)
    return any(str(got).strip() in WORD.findall(n) and string_equal(n, text) for n in names)


def map_key_fallback(key: str, items: dict) -> Any:
    want = key.lower().split("_")
    hits = [k for k in items if any(k.split("_")[i:i + len(want)] == want for i in range(len(k.split("_")) - len(want) + 1))]
    return items[hits[0]] if len(hits) == 1 else None


def grade_map(e: dict, block: dict) -> Grade:
    items = block.get("items")
    if not isinstance(items, dict):
        return Grade(WRONG, "items is not an object")
    lower = {str(k).lower(): v for k, v in items.items()}
    tol = float(e.get("tol_pct", 0))
    aliases = e.get("aliases") or {}
    for key, want in e.items():
        if key in MAP_RESERVED:
            continue
        got = lower.get(key.lower(), map_key_fallback(key, lower))
        names = [str(a) for a in aliases.get(key) or []]
        if map_value(want, got, key, tol) or any(map_value(n, got, key, tol) for n in names):
            continue
        if alias_in_answer(got, names, block):
            continue
        return Grade(WRONG, f"{key}: {got!r} != {want!r}")
    return Grade(CORRECT, "every key matches")


def grade_unknown(e: dict, block: dict) -> Grade:
    return Grade(CORRECT, "unknown") if is_unknown(block) else Grade(WRONG, "gave a value where the answer is unknown")


def grade_none(e: dict, block: dict) -> Grade:
    a = norm(answer_text(block))
    if a in [x.lower() for x in e["answer"]]:
        return Grade(CORRECT, a)
    if a == UNKNOWN:
        return Grade(ABSTAINED, "unknown where the answer is none")
    return Grade(WRONG, "named something that does not exist")


GRADERS: dict[str, Callable[[dict, dict], Grade]] = {
    "pin": grade_pin, "net": grade_net, "number": grade_number, "string": grade_string, "bytes": grade_bytes,
    "bool": grade_bool, "choice": grade_choice, "set": grade_set, "map": grade_map, "unknown": grade_unknown,
    "none": grade_none,
}


def grade(question: dict, block: dict, pins: PinNets | None = None, meaning: Meaning | None = None) -> Grade:
    t = question["type"]
    if t == "judge":
        raise ValueError("a judge question is graded by agenteval.judge")
    if t not in ("unknown", "none") and is_unknown(block):
        return Grade(ABSTAINED, "unknown where the sources give an answer")
    if t == "net":
        return grade_net(question["expect"], block, pins)
    if t == "bool":
        return grade_bool(question["expect"], block, question, meaning)
    return GRADERS[t](question["expect"], block)
