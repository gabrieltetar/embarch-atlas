"""Work in flight as text, for the `flight` lookup and the lines `near`, `chain`, `product`, `why`, `map_link` and
MAP.md gain from `flight.json`. An in-flight fact is never cited as what the firmware has: every line printed from the
file ends with the tag naming the ref, its tip and the evidence word, so an LLM agent that copies the line copies the
caveat."""
from __future__ import annotations

from pathlib import Path

CAP = 4
SIGN = {"added": "+", "defined": "+", "set": "=", "changed": "~", "enabled": "+", "disabled": "-"}


def tag(row: dict, evidence: str | None = None) -> str:
    where = "the trunk, not built" if row.get("state") == "landed-unbuilt" else "not in the built commit"
    return f"[on {row['ref']} at {row['tip']}, {where}, {evidence or row['evidence']}]"


def rows_by(doc: dict) -> dict[str, dict]:
    out = {}
    for r in doc.get("refs") or []:
        out[r["ref"]] = r
        out[r["id"]] = r
        for a in r.get("aliases") or []:
            out.setdefault(a, r)
    return out


def find_ref(doc: dict, name: str) -> dict | None:
    by = rows_by(doc)
    if name in by:
        return by[name]
    hits = [r for r in doc.get("refs") or [] if r["ref"].endswith("/" + name) or r["id"] == f"flight:{name}"]
    return hits[0] if len(hits) == 1 else None


def strongest(doc: dict, chain: str, stage: int) -> tuple[dict, dict] | None:
    best = None
    for r in doc.get("refs") or []:
        for c in r.get("closes") or []:
            if c["chain"] == chain and c["stage"] == stage and c["evidence"] in ("link", "built"):
                if best is None or (c["evidence"] == "built" and best[1]["evidence"] != "built"):
                    best = (r, c)
    return best


def _gate(e: dict) -> str:
    g = e.get("gate")
    if not g:
        return ""
    sym = g["symbol"].split(":", 1)[1]
    return f", gated by {sym}" + (" (off by default)" if g["off_by_default"] else "")


def _closes_text(r: dict) -> str:
    strong = [c for c in r.get("closes") or [] if c["evidence"] in ("link", "built")]
    if strong:
        return "; would close " + ", ".join(f"{c['label']} ({c['evidence']})" for c in strong)
    weak = [c for c in r.get("closes") or [] if c["evidence"] == "both-sides"]
    return ("; touches both sides of " + ", ".join(c["label"] for c in weak)) if weak else ""


def summary(doc: dict, said: str | None = None, answers: dict | None = None) -> list[str]:
    L = []
    if said:
        L.append(said)
    t = doc.get("trunk")
    where = "on the trunk" if doc["commit_on_trunk"] else f"off the trunk, on {doc.get('commit_ref') or 'a branch'}"
    L.append(f"atlas commit {doc['commit']} ({where}); refs read {doc['read']}; {doc['counts']['refs']} refs, none fetched")
    flying = [r for r in doc["refs"] if r["state"] == "in-flight"]
    for r in doc["refs"]:
        if r["state"] == "landed-unbuilt":
            L.append(f"landed, not built: {r['ref']} has {r['ahead']} commits this atlas lacks"
                     + (f" (also {', '.join(r['aliases'][:3])})" if r["aliases"] else "") + _closes_text(r)
                     + f"; run `embarch-atlas update` {tag(r)}")
    L.append(f"in flight: {len(flying) + doc.get('more', 0)} ref(s)" + (f", {doc['more']} not mapped ({', '.join(doc['more_refs'][:4])})" if doc.get("more") else ""))
    for r in flying:
        mods = [e for e in r["entities"] if e["kind"] == "module" and e["class"] == "product"]
        new = sum(1 for e in mods if e["change"] == "added")
        off = sum(1 for e in mods if (e.get("gate") or {}).get("off_by_default"))
        what = f"{new} new module(s), {len(mods) - new} changed" + (f", {off} off by default" if off else "")
        below = next((x["ref"] for x in doc["refs"] if x["id"] == r.get("stack_on")), None)
        stack = f", stacked on {below}" if below else ""
        L.append(f"  {r['ref']}  +{r['ahead']}/-{r['behind']}  last {r['last_commit']}{stack}: {what}{_closes_text(r)} {tag(r)}")
    if doc.get("landed_unbuilt"):
        L.append(f"on the trunk already ({len(doc['landed_unbuilt'])}): " + ", ".join(x["ref"] for x in doc["landed_unbuilt"][:6])
                 + (" …" if len(doc["landed_unbuilt"]) > 6 else ""))
    for k, word in (("landed", "landed by content"), ("dormant", "dormant"), ("skipped", "skipped")):
        if doc.get(k):
            L.append(f"{word} ({len(doc[k])}): " + ", ".join(f"{x['ref']} ({x['reason']})" if k == "skipped" else x["ref"]
                                                            for x in doc[k][:5]) + (" …" if len(doc[k]) > 5 else ""))
    for key, a in (doc.get("answers") or {}).items():
        state = {"present": "the branch is still in flight", "landed": "landed; update the atlas",
                 "gone": "the branch that answered this no longer exists"}[a["state"]]
        L.append(f"answer {a['question']}: in flight on {a['ref']}: {state}")
    L.append("text = read from the branch's changed lines, never from a build; `flight <ref>` for one ref")
    return L


def ref_answer(doc: dict, r: dict) -> list[str]:
    L = [f"{r['ref']} ({r['id']}) {r['state']}: tip {r['tip']}, base {r['base']}, +{r['ahead']}/-{r['behind']}, "
         f"last {r['last_commit']} \"{r.get('subject', '')}\"" + (f", stacked on {r['stack_on']}" if r.get("stack_on") else "")
         + (", rebased (was " + r["was_tip"] + ")" if r.get("rebased") and r.get("was_tip") else "")
         + (", upstream gone" if r.get("upstream_gone") else "")]
    L.append("files: " + ", ".join(f"{k} {v}" for k, v in sorted(r["counts"].items())) + "; only product files are drawn")
    by_f: dict[str, list[dict]] = {}
    for e in r["entities"]:
        by_f.setdefault(e["feature"] or "no feature", []).append(e)
    for f in sorted(by_f, key=lambda x: (x == "no feature", x)):
        L.append(f"{f}:")
        for e in by_f[f][:12]:
            extra = f" ({e['act_kind']})" if e.get("act_kind") else ""
            L.append(f"  {SIGN.get(e['change'], '~')} {e['kind']} {e['name']}{extra} {e['id']} {e['change']}{_gate(e)} {tag(r, e['evidence'])}")
        if len(by_f[f]) > 12:
            L.append(f"  … {len(by_f[f]) - 12} more")
    if r["links"]:
        L.append("links read (text):")
        for l in r["links"][:8]:
            L.append(f"  {l['from']} → {l['to']} ({l['kind']}, {l['file']}:{l['line']}) {tag(r, 'text')}")
        if len(r["links"]) > 8:
            L.append(f"  … {len(r['links']) - 8} more")
    for c in r.get("closes") or []:
        L.append(f"closes {c['label']} ({c['chain']} stage {c['stage']}, {c['evidence']}): {c['basis']} {tag(r, 'text' if c['evidence'] != 'built' else 'built')}")
    if r.get("errors"):
        L.append("errors: " + "; ".join(r["errors"]))
    return L


def near_items(doc: dict | None, address: str) -> list[list]:
    if not doc:
        return []
    return list(((doc.get("near") or {}).get(address) or {}).get("flight") or [])


def near_line(doc: dict | None, address: str) -> str | None:
    items = near_items(doc, address)
    if not items:
        return None
    shown = " · ".join(f"{p[0]} {p[1]} {p[2]}".rstrip() for p in items[:CAP])
    more = f" · +{len(items) - CAP}" if len(items) > CAP else ""
    return f" {'flight':<7} {shown}{more}   [in flight, not in the built commit]"


def flight_row(doc: dict, address: str) -> list[str] | None:
    r = (doc.get("near") or {}).get(address)
    if not r or "label" not in r:
        return None
    L = [f"{address}  {r['label']}   [{r['kind']} · in flight only" + (f" · {r['feature']}" if r.get("feature") else "") + "]"]
    if r.get("up"):
        L.append(f" {'up':<7} " + " · ".join(f"{p[0]} {p[1]}" for p in r["up"]))
    L.append(near_line(doc, address) or "")
    L.append(" read    flight " + (r["flight"][0][1] if r["flight"] else ""))
    return [x for x in L if x]


def in_flight(doc: dict, rows: dict) -> list[str]:
    from .story import PANEL_ORDER
    seen, hits = set(), []
    for r in doc.get("refs") or []:
        for e in r["entities"]:
            if e["class"] != "product" or e["id"] in seen:
                continue
            seen.add(e["id"])
            tier = (rows.get(e["feature"] or "") or {}).get("at", {}).get("tier") if e["feature"] else None
            hits.append((tier, e, r))
    hits.sort(key=lambda t: (PANEL_ORDER.index(t[0]) if t[0] in PANEL_ORDER else 99, t[1]["id"]))
    return [f"{t or 'no tier'}  {SIGN.get(e['change'], '~')} {e['id']}  {e['name']} {tag(r, e['evidence'])}" for t, e, r in hits] \
        or ["nothing in flight"]


def product_line(doc: dict | None) -> str | None:
    if not doc:
        return None
    flying = [r for r in doc["refs"] if r["state"] == "in-flight"]
    n = len(flying) + doc.get("more", 0)
    closes = []
    for r in doc["refs"]:
        for c in r.get("closes") or []:
            if c["evidence"] in ("link", "built") and (c["label"], c["chain"]) not in {(x[1], x[2]) for x in closes}:
                closes.append((r["ref"], c["label"], c["chain"]))
    trunk = next((r for r in doc["refs"] if r["state"] == "landed-unbuilt"), None)
    parts = [f"In flight: {n} branch{'es' if n != 1 else ''}"]
    if closes:
        parts.append("; ".join(f"{ref} would close {label}" for ref, label, _c in closes[:3]))
    if trunk:
        parts.append(f"{trunk['ref']} +{trunk['ahead']} landed, not built")
    return "; ".join(parts) + " (read from local refs, not built)"


def chain_mark(doc: dict | None, chain: str, stage: int) -> tuple[str, str] | None:
    if not doc:
        return None
    hit = strongest(doc, chain, stage)
    if not hit:
        return None
    r, c = hit
    answered = any(a["ref"] == r["ref"] and a["state"] == "present" for a in (doc.get("answers") or {}).values())
    return " ⇢ ", f"in flight on {r['ref']} ({c['evidence']}{', answered' if answered else ''}): {c['basis']} {tag(r, 'text' if c['evidence'] != 'built' else 'built')}"


def why_rung(doc: dict | None, address: str) -> str | None:
    if not doc:
        return None
    out = []
    for r in doc.get("refs") or []:
        for e in r["entities"]:
            if e["id"] == address or (e["feature"] == address and e["class"] == "product"):
                out.append((r, e))
    if not out:
        return None
    r, e = out[0]
    more = f"; {len(out) - 1} more in flight" if len(out) > 1 else ""
    what = "changed" if e["id"] == address else f"{e['name']} {e['change']}"
    return f"  in-flight: {what} on {r['ref']} ({e['evidence']}), not in this build{more} {tag(r, e['evidence'])}"


def is_flight_address(doc: dict | None, address: str) -> str | None:
    if not doc:
        return None
    for r in doc.get("refs") or []:
        if r["id"] == address:
            return r["id"]
        if any(e["id"] == address for e in r["entities"]):
            return r["id"]
    return None


def map_md_line(atlas: Path | None) -> str | None:
    from . import flight
    return product_line(flight.load(atlas))
