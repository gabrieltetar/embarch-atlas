from __future__ import annotations

import json
from typing import Any, Mapping

from ..factstore import store as st

VALUE_CHARS = 260
NOTE_CHARS = 1200              # of a note as printed: its last figure is as good as its first
WHY_CHARS = 600         # a finding's reason: what to look up and the values to hold it against stand at its end
SHORT_CHARS = 120
CITES_SHOWN = 2
CITE_PREFERENCE = {"doc": 0, "fw": 1, "out": 2, "decl": 3, "tr": 4, "slice": 5}
SLICE_RANK = 5
DROP_KEYS = {"chip", "of", "in", "caller", "periph_of"}


def qty(q: Any) -> str:
    if isinstance(q, Mapping) and "n" in q and "u" in q:
        return f"{q['n']} {q['u']}" if q["u"] != "1" else str(q["n"])
    return short(q)


def short(x: Any, limit: int = SHORT_CHARS) -> str:
    if isinstance(x, Mapping) and set(x) == {"n", "u"}:
        return qty(x)
    if isinstance(x, str):
        s = " ".join(x.split())
    elif isinstance(x, bool):
        s = "true" if x else "false"
    elif isinstance(x, (int, float)):
        s = str(x)
    elif x is None:
        s = "null"
    else:
        s = json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    return s if len(s) <= limit else s[:limit - 3] + "..."


def kv(v: Mapping[str, Any], keys: list[str] | None = None, drop: set[str] = DROP_KEYS) -> str:
    keys = keys or [k for k in v if k not in drop]
    return " ".join(f"{k}={short(v[k])}" for k in keys if k in v and v[k] not in (None, [], {}, ""))


SHEET_NOTE = ":sheet.p"         # a note as printed on a sheet, not one a reader summed up


def value(f: Mapping[str, Any]) -> str:
    v = f.get("v") or {}
    k = f["kind"]
    if f.get("status") in ("gap", "absent", "na"):
        detail = f.get(f["status"]) or {}
        head = kv(v, [x for x in ("setting", "subject", "param", "name") if x in v])
        reason = detail.get("reason") or ("searched " + ", ".join(src_short(s) for s in detail.get("searched") or []))
        out = f"{f['status']}: {head} {reason}".strip()
    elif k == "part":
        bits = [str(v.get("ref", ""))]
        if v.get("text"):
            bits.append(str(v["text"]))
        elif v.get("value"):
            bits.append(qty(v["value"]))
        if v.get("mpn"):
            bits.append(f"mpn={v['mpn']}")
        if v.get("fitted") is not None:
            bits.append("fitted" if v["fitted"] else "not fitted")
        if v.get("type"):
            bits.append(f"type={v['type']}")
        out = " ".join(bits)
    elif k == "pad":
        out = f"pad {v.get('number')}" + (f" ({v['name']})" if v.get("name") else "") + f" net={v.get('net') or 'none'}"
        if v.get("chip_pin"):
            out += f" pin={v['chip_pin']}"
        if v.get("no_connect") is True:
            out += " no-connect marked on the sheet"
    elif k == "net":
        out = str(v.get("name")) + ("" if v.get("named", True) else " (unnamed)") + (f" role={v['role']}" if v.get("role") else "") + \
            (f" voltage={qty(v['voltage'])}" if v.get("voltage") else "")
    elif k == "use":
        out = f"{v.get('setting')}={short(v.get('value')) if 'value' in v else '?'}"
        if v.get("quantity"):
            out += f" ({qty(v['quantity'])})"
        out += f" [{v.get('basis')}, {v.get('how')}]"
        if v.get("label"):
            out += f" label={v['label']}"
    elif k == "prop":
        out = f"{short(v.get('name'))} = {short(v.get('value'))}" + (f" ({qty(v['quantity'])})" if v.get("quantity") else "")
        if v.get("refs"):
            out += " refs=" + ",".join(v["refs"])
    elif k == "sym":
        out = f"{v.get('name')}={short(v.get('value'))}" + (f" ({qty(v['quantity'])})" if v.get("quantity") else "") + f" origin={v.get('origin')}"
    elif k in ("limit", "timing"):
        lim = " ".join(f"{x}={qty(v[x])}" for x in ("min", "typ", "max") if v.get(x))
        out = f"{v.get('param')}: {lim}" + (f" when {short(v['conditions'], 100)}" if v.get("conditions") else "")
    elif k == "tpin":
        out = f"{v.get('name')} pins {','.join(v.get('numbers') or [])} {short(v.get('function'), 140)}" + \
            (f" dir={v['direction']}" if v.get("direction") else "")
    elif k == "tpass":
        out = f"pin {v.get('from')} through to pin {v.get('to')}" + (f" when {short(v['when'])}" if v.get("when") else "")
    elif k in ("assign", "regop", "call", "guard"):
        seq = f"#{v['seq']} " if v.get("seq") is not None else ""
        if k == "assign":
            out = f"{seq}{v.get('target')} = {short(v.get('value'))}"
        elif k == "regop":
            out = f"{seq}{v.get('on')} {v.get('op')} {short(v.get('value')) if 'value' in v else ''}".strip() + \
                (f" reg={v['reg']}" if v.get("reg") else "") + (f" field={v['field']}" if v.get("field") else "")
        elif k == "call":
            out = f"{seq}{v.get('callee')}({', '.join(short(a, 60) for a in v.get('args') or [])})"
        else:
            out = f"{seq}if ({short(v.get('cond'))}) {v.get('then')} {short(v.get('value')) if 'value' in v else ''}".strip()
    elif k == "treg":
        fields = v.get("fields") or {}
        out = f"{v.get('name')} @{v.get('address')}" + (f" reset={v['reset']}" if v.get("reset") else "") + \
            (" fields=" + ",".join(f"{n}[{d.get('lsb')}+{d.get('width')}]" for n, d in list(fields.items())[:12]) if fields else "")
    elif k == "field":
        out = f"{v.get('name')} lsb={v.get('lsb')} width={v.get('width')}" + (f" values={short(v.get('values'))}" if v.get("values") else "")
    elif k == "bridge":
        out = f"{v.get('cmp')}: {short(v.get('why') or '', 200)}"
    elif k == "finding":
        return " ".join(f"{x}={short(v[x], WHY_CHARS if x == 'why' else SHORT_CHARS)}" for x in v if x not in DROP_KEYS and v[x] not in (None, [], {}, ""))
    elif k == "note" and SHEET_NOTE in f["a"]:
        out = v["text"]
    else:
        out = kv(v)
    out, most = " ".join(out.split()), NOTE_CHARS if k == "note" and SHEET_NOTE in f["a"] else VALUE_CHARS
    return out if len(out) <= most else out[:most - 3] + "..."


def src_short(sid: str) -> str:
    parts = sid.split(":", 2)
    if len(parts) < 3:
        return sid
    kind, rest = parts[1], parts[2]
    if kind in ("out", "slice", "set", "decl"):
        return rest.split(":", 1)[1] if ":" in rest else rest
    if kind == "tr":
        return rest.split(":", 1)[1] if ":" in rest else rest
    return rest


def cite_text(c: Mapping[str, Any]) -> str:
    s = src_short(str(c.get("src", "")))
    if c.get("page") is not None:
        return f"{s} p{c['page']}" + (f" {c['label']}" if c.get("label") else "")
    if c.get("line") is not None:
        return f"{s}:{c['line']}" + (f"-{c['end']}" if c.get("end") else "")
    if c.get("key") is not None:
        return f"{s} {short(c['key'], 60)}"
    return s


def cite_rank(c: Mapping[str, Any]) -> int:
    parts = str(c.get("src", "")).split(":")
    return CITE_PREFERENCE.get(parts[1] if len(parts) > 1 else "", 6)


def cites_shown(f: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The cites a row prints: the best few, a build slice only when there is nothing better."""
    rows = sorted(f.get("cites") or [], key=cite_rank)
    return ([c for c in rows if cite_rank(c) < SLICE_RANK] or rows)[:CITES_SHOWN]


def searched(f: Mapping[str, Any]) -> list[str]:
    """What was searched for a fact that has no cite."""
    detail = f.get(f.get("status")) if f.get("status") in ("gap", "absent") and not f.get("cites") else None
    return [src_short(s) for s in (detail or {}).get("searched") or []]


def cited(d: Mapping[str, Any]) -> str:
    """The cites of a reply's row, crossing or stop, as its line prints them."""
    if d.get("searched"):
        return "searched " + ", ".join(d["searched"][:CITES_SHOWN])
    return "; ".join(c["text"] for c in d["cites"]) or "-"


def prov(f: Mapping[str, Any]) -> str:
    return str(f.get("prov") or f.get("status") or "-")


def image_of(f: Mapping[str, Any]) -> str | None:
    return (f.get("scope") or {}).get("image")


def rank(label: str) -> int:
    return st.contract()["rank"].get(label, -1)


def weakest(facts) -> str | None:
    provs = [f.get("prov") for f in facts if f.get("prov")]
    return st.weakest(provs) if provs else None


def weakest_of(labels) -> str | None:
    known = [x for x in labels if x]
    return st.weakest(known) if known else None
