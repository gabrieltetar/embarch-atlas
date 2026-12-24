from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Iterable, Mapping

from ..factstore import store as st
from .view import View, is_address, segments

SEP = " | "
CITES_SHOWN = 2
SEARCHED_SHOWN = 3
PREFIXES = ((Decimal("1e9"), "G"), (Decimal("1e6"), "M"), (Decimal("1e3"), "k"), (Decimal("1"), ""), (Decimal("1e-3"), "m"),
            (Decimal("1e-6"), "u"), (Decimal("1e-9"), "n"), (Decimal("1e-12"), "p"))
SCALED_UNITS = ("V", "A", "Ohm", "Hz", "s", "F", "H", "W", "Ah", "Wh")
NAME_KEYS = ("name", "ref", "number", "path")
PARENT_KEYS = ("chip", "periph", "reg", "part", "node", "of", "in", "caller", "pin")
NO_PROV = "-"


def quantity_text(q: Mapping[str, str]) -> str:
    n, u = Decimal(q["n"]), q["u"]
    if u == "1":
        return st.decimal_text(n)
    if u not in SCALED_UNITS or n == 0:
        return f"{st.decimal_text(n)} {u}"
    for scale, prefix in PREFIXES:
        if abs(n) >= scale:
            return f"{st.decimal_text(n / scale)} {prefix}{u}"
    return f"{st.decimal_text(n / PREFIXES[-1][0])} {PREFIXES[-1][1]}{u}"


def scalar_text(x: Any) -> str:
    if st.is_quantity(x):
        return quantity_text(x)
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, str):
        return " ".join(x.split())
    if isinstance(x, list):
        return "[" + ", ".join(scalar_text(i) for i in x) + "]"
    if isinstance(x, dict):
        return "{" + ", ".join(f"{k}: {scalar_text(v)}" for k, v in sorted(x.items())) + "}"
    if x is None:
        return "null"
    return json.dumps(x, ensure_ascii=False)


def redundant(address: str, key: str, value: Any) -> bool:
    segs = segments(address)
    if key in NAME_KEYS and isinstance(value, str) and (st.esc(value) in segs or value in segs):
        return True
    if key in PARENT_KEYS and is_address(value):
        mine = segments(value)
        return segs[:len(mine)] == mine
    return False


def value_text(fact: Mapping[str, Any]) -> str:
    v = fact.get("v") or {}
    a = str(fact.get("a"))
    shown = [(k, x) for k, x in sorted(v.items()) if x not in (None, [], {}) and not redundant(a, k, x)]
    if fact.get("kind") == "use":
        shown = sorted(((k, x) for k, x in shown if k not in ("aspect", "setting", "subject")), key=lambda kx: (kx[0] != "value", kx[0]))
    return "; ".join(f"{k}={scalar_text(x)}" for k, x in shown)


def source_text(view: View, sid: str) -> str:
    row = view.source(sid)
    if not row:
        return sid
    path = str(row.get("path") or sid)
    root = row.get("root")
    if row.get("kind") == "document":
        return path.rsplit("/", 1)[-1]
    if row.get("kind") == "file" and root and root != "fw":
        return f"{root}:{path}"
    return path


def cite_text(view: View, cite: Mapping[str, Any]) -> str:
    out = source_text(view, str(cite.get("src")))
    if cite.get("line") is not None:
        out += f":{cite['line']}"
    if cite.get("page") is not None:
        out += f" p{cite['page']}"
    if cite.get("label"):
        out += f" ({cite['label']})"
    if cite.get("key") is not None and str(cite["key"]) not in out:
        out += f" [{cite['key']}]"
    return out


def cites_text(view: View, fact: Mapping[str, Any]) -> str:
    cites = list(fact.get("cites") or [])
    shown = [cite_text(view, c) for c in cites[:CITES_SHOWN]]
    if len(cites) > CITES_SHOWN:
        shown.append(f"+{len(cites) - CITES_SHOWN}")
    return ", ".join(shown)


def listed(view: View, sources: list[str]) -> str:
    shown = [source_text(view, s) for s in sources[:SEARCHED_SHOWN]]
    return ", ".join(shown) + (f" +{len(sources) - SEARCHED_SHOWN}" if len(sources) > SEARCHED_SHOWN else "")


def status_text(view: View, fact: Mapping[str, Any]) -> str:
    status = fact.get("status")
    body = fact.get(status) or {}
    what = value_text(fact)
    if status == "gap":
        searched = listed(view, body.get("searched") or [])
        text = f"gap: {body.get('reason')}" + (f"; searched {searched}" if searched else "")
    elif status == "absent":
        searched = listed(view, body.get("searched") or [])
        text = f"absent: searched in full {searched}, none"
    elif status == "na":
        text = f"not applicable: {body.get('reason')}"
    else:
        text = str(status)
    return text + (f" ({what})" if what else "")


def set_by(view: View, fact: Mapping[str, Any]) -> str:
    deps = [d for d in fact.get("deps") or [] if view.source(d).get("kind") in ("slice", "file", "declaration")]
    return ", ".join(source_text(view, d) for d in deps[:CITES_SHOWN]) + (f" +{len(deps) - CITES_SHOWN}" if len(deps) > CITES_SHOWN else "")


def fact_line(view: View, fact: Mapping[str, Any], mark: Mapping[str, Any] | None = None) -> str:
    held = fact.get("status") == "held"
    value = value_text(fact) if held else status_text(view, fact)
    if fact.get("kind") == "use" and held:
        how = set_by(view, fact)
        value += (f"; set by {how}" if how else "")
    row = [str(fact["a"]), value, cites_text(view, fact), str(fact.get("prov") or NO_PROV)]
    if mark and mark.get("mark") == "stale":
        row.append("stale(" + ", ".join(mark.get("files") or []) + ")")
    elif mark and mark.get("mark") == "unknown":
        row.append("freshness unknown")
    return SEP.join(row)


def weakest(facts: Iterable[Mapping[str, Any]]) -> str:
    return st.weakest(str(f["prov"]) for f in facts if f.get("prov")) or NO_PROV
