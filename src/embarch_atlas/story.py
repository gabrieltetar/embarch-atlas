from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .common import read_json

SCHEMA = 1
FILE = "story.json"
DESIGNATOR_SLUG = re.compile(r"^[a-z]{1,3}\d+[a-z]?(-\d+)?$")
STAGE_KINDS = ("feat", "grp", "periph", "dt", "ext", "portal")
TIERS = ("dormant", "service", "core", "transport", "interface", "auxiliary", "power", "platform")
TIER_ORDER = {t: k + 1 for k, t in enumerate(TIERS)}
MEDIA = ("optical", "pneumatic", "thermal", "mechanical", "electrical-contact")


def path(ad: Path) -> Path:
    return Path(ad) / FILE


def stage_problem(at: str) -> str | None:
    kind, _, key = at.partition(":")
    if kind == "code":
        return f"{at} is a module path: a stage is a feature, a named-slug group, a peripheral, a devicetree label, an external or a portal"
    if kind not in STAGE_KINDS:
        return f"{at} is not a stage address ({', '.join(k + ':' for k in STAGE_KINDS)})"
    if kind == "grp" and DESIGNATOR_SLUG.match(key.rsplit(":", 1)[-1]):
        return f"{at} is a group named after a designator: rename it to a named slug before a chain names it, or name its feature"
    return None


def doc_key(ad: Path, doc: str) -> str | None:
    ad = Path(ad)
    if doc.startswith("sch:"):
        nl = ad / "boards" / doc[4:] / "netlist.json"
        try:
            sha = (read_json(nl).get("source") or {}).get("sha256")
        except (OSError, ValueError):
            return None
        return sha[:12] if sha else None
    meta = ad / "docs" / doc / "doc.json"
    if not meta.is_file():
        return None
    try:
        sha = read_json(meta).get("sha256")
    except (OSError, ValueError):
        sha = None
    return sha[:12] if sha else hashlib.sha256(meta.read_bytes()).hexdigest()[:12]


VOCAB_TIERS = [
    {"id": "dormant", "name": "Dormant", "test": "The product does not use it (an engineer's answer only)", "row": "south", "slot": 4},
    {"id": "service", "name": "Service", "test": "Its only counterpart is the maker: bench, factory, update", "row": "south", "slot": 3},
    {"id": "core", "name": "Core", "test": "A stage of a primary chain at or before made_at", "row": "axis", "slot": 0},
    {"id": "transport", "name": "Transport", "test": "It only moves data between the product and another machine", "row": "axis", "slot": 2},
    {"id": "interface", "name": "Interface", "test": "A person operates or senses it", "row": "north", "slot": 1},
    {"id": "auxiliary", "name": "Auxiliary", "test": "It measures or acts on an outside quantity the purpose does not name", "row": "north", "slot": 2},
    {"id": "power", "name": "Power", "test": "Energy for the product's own electronics passes through it", "row": "south", "slot": 2},
    {"id": "platform", "name": "Platform", "test": "None of the above", "row": "south", "slot": 1},
]
for _k, _t in enumerate(VOCAB_TIERS):
    _t.update({"order": _k + 1, "zone": "west-core" if _t["id"] == "core" else _t["id"], "emph": 2 if _t["id"] == "core" else 0})
PANEL_ORDER = ("core", "transport", "interface", "auxiliary", "power", "platform", "service", "dormant")

CLAIM_KINDS = ("purpose", "inputs", "outputs", "chains", "tiers")
DRAFT = ("deterministic", "llm-unverified")
ENGINEER = ("engineer-confirmed", "engineer-declared")


def empty(product: str) -> dict:
    return {"schema": SCHEMA, "product": product, "purpose": None, "inputs": [], "outputs": [], "chains": [], "tiers": {},
            "answers": {}, "history": [], "source": {"docs": {}, "features": [], "groups": []}}


def load(ad: Path) -> dict | None:
    from .common import read_owned_json
    p = path(ad)
    if not p.is_file():
        return None
    doc = read_owned_json(p)
    for k, v in empty(doc.get("product") or "product").items():
        doc.setdefault(k, v)
    return doc


def save(ad: Path, doc: dict) -> Path:
    from .common import write_json
    doc["source"] = source_of(doc)
    write_json(path(ad), doc)
    return path(ad)


def source_of(doc: dict) -> dict:
    docs: dict[str, str | None] = {}
    claims = [doc.get("purpose")] + list(doc.get("inputs") or []) + list(doc.get("outputs") or []) + list(doc.get("chains") or []) \
        + list((doc.get("tiers") or {}).values())
    for c in claims:
        for cite in (c or {}).get("cites") or []:
            docs.setdefault(cite["doc"], cite.get("key"))
    stages = [s["at"] for c in doc.get("chains") or [] for s in c["stages"]]
    return {"docs": dict(sorted(docs.items())),
            "features": sorted({a for a in stages if a.startswith("feat:")} | set(doc.get("tiers") or {})),
            "groups": sorted({a for a in stages if a.startswith("grp:")})}


def keyed(ad: Path, cites) -> list[dict]:
    out = []
    for c in cites or []:
        if isinstance(c, str):
            doc, _, page = c.rpartition(":")
            c = {"doc": doc, "p": int(page)} if doc and page.isdigit() else {"doc": c, "p": None}
        if isinstance(c, dict) and c.get("doc"):
            p = c.get("p")
            out.append({"t": "doc", "doc": str(c["doc"]), "p": p if isinstance(p, int) and p > 0 else None,
                        "key": doc_key(ad, str(c["doc"]))})
    return out


def core_features(doc: dict, homes: dict[str, str | None] | None = None) -> set[str]:
    homes = homes or {}
    out = {f for f, t in (doc.get("tiers") or {}).items() if t.get("tier") == "core"}
    for c in doc.get("chains") or []:
        if c.get("primacy") != "primary" or not c.get("made_at"):
            continue
        labels = [s["label"] for s in c["stages"]]
        if c["made_at"] not in labels:
            continue
        for s in c["stages"][:labels.index(c["made_at"]) + 1]:
            f = s["at"] if s["at"].startswith("feat:") else homes.get(s["at"])
            if f:
                out.add(f)
    return out


def tier_problem(fid: str, t: dict, hints: list[dict], drafted: bool) -> str | None:
    if t.get("tier") not in TIERS:
        return f"{fid}: tier {t.get('tier')!r} is not one of the eight"
    if drafted and t["tier"] == "dormant":
        return f"{fid}: dormant comes from an engineer's answer, never from a draft"
    order = TIER_ORDER[t["tier"]]
    rejected = {r.get("tier") for r in t.get("rejects") or [] if r.get("cite")}
    for h in hints:
        if TIER_ORDER[h["tier"]] < order and h["tier"] not in rejected:
            return f"{fid}: drafted {t['tier']} (test {order}), but the rule hint says {h['tier']} (test {TIER_ORDER[h['tier']]}: {h['rule']}); a later tier needs a rejects cite for that hint"
    return None


def ingest(ad: Path, doc: dict, answer: dict, hints: dict[str, list[dict]], known: set[str], homes: dict[str, str | None],
           date: str) -> dict[str, list[str]]:
    rep: dict[str, list[str]] = {"applied": [], "kept": [], "refused": [], "gaps": [], "warnings": []}
    if not isinstance(answer, dict):
        rep["refused"].append("the answer is a JSON object with purpose, inputs, outputs, chains and tiers; nothing was read")
        return rep
    draft = {"prov": "llm-unverified", "status": "proposed", "origin": "llm-unverified", "drafted": date, "confirmed": None}

    def held(claim) -> bool:
        return bool(claim) and claim.get("prov") in ENGINEER

    p = answer.get("purpose")
    if isinstance(p, dict) and p.get("text"):
        cites = keyed(ad, p.get("cites"))
        if held(doc.get("purpose")):
            rep["kept"].append("purpose: confirmed by the engineer, left as it is")
        elif not cites:
            rep["refused"].append("purpose: no cite")
            rep["gaps"].append("G1")
        else:
            doc["purpose"] = {"text": str(p["text"]), **draft, "cites": cites}
            rep["applied"].append("purpose")
    for key in ("inputs", "outputs"):
        for e in answer.get(key) or []:
            if not isinstance(e, dict) or not str(e.get("id") or "").startswith("ext:"):
                rep["refused"].append(f"{key}: an entry needs an ext: id")
                continue
            cites = keyed(ad, e.get("cites"))
            have = next((x for x in doc[key] if x["id"] == e["id"]), None)
            if have and held(have):
                rep["kept"].append(f"{e['id']}: confirmed by the engineer")
                continue
            if not cites:
                rep["refused"].append(f"{e['id']}: no cite")
                rep["gaps"].append("G8" if key == "outputs" else "G1")
                continue
            item = {"id": e["id"], "what": str(e.get("what") or e["id"][4:]), "to": e.get("to"), "prov": "llm-unverified", "cites": cites}
            doc[key] = [x for x in doc[key] if x["id"] != e["id"]] + [item]
            rep["applied"].append(e["id"])
    externals = {x["id"] for x in doc["inputs"] + doc["outputs"]}
    for c in answer.get("chains") or []:
        cid = str((c or {}).get("id") or "")
        if not cid.startswith("chain:"):
            rep["refused"].append(f"{cid or '?'}: a chain needs a chain: id")
            continue
        have = next((x for x in doc["chains"] if x["id"] == cid), None)
        if held(have):
            rep["kept"].append(f"{cid}: confirmed by the engineer")
            continue
        cites = keyed(ad, c.get("cites"))
        stages = [s for s in c.get("stages") or [] if isinstance(s, dict) and s.get("at") and s.get("label")]
        bad = [stage_problem(s["at"]) for s in stages]
        hard = [b for b, s in zip(bad, stages) if b and not s["at"].startswith("grp:")]
        unknown = [s["at"] for s in stages if s["at"] not in known and s["at"] not in externals]
        if not cites:
            rep["refused"].append(f"{cid}: no cite")
            rep["gaps"].append("G5")
            continue
        if len(stages) < 2 or hard:
            rep["refused"].append(f"{cid}: " + ("; ".join(hard) if hard else "a chain has two stages at least"))
            continue
        if unknown:
            rep["refused"].append(f"{cid}: stages this atlas does not hold: {', '.join(unknown[:4])}")
            continue
        rep["warnings"] += [b for b in bad if b]
        held_media = {s["at"]: s["medium"] for s in (have or {}).get("stages") or [] if (s.get("medium") or {}).get("prov") in ENGINEER}
        labels = [s["label"] for s in stages]
        made_at = c.get("made_at") if c.get("made_at") in labels else None
        if c.get("made_at") and not made_at:
            rep["warnings"].append(f"{cid}: made_at {c.get('made_at')!r} is not a stage label; left empty (gap G10)")
        pivot = c.get("pivot") if c.get("pivot") in [s["at"] for s in stages] else None
        kept = {k: v for k, v in ((have or {}).get("held") or {}).items()
                if v.get("value") in ([s["at"] for s in stages] if k == "pivot" else labels)}
        pivot = kept["pivot"]["value"] if "pivot" in kept else pivot
        made_at = kept["made_at"]["value"] if "made_at" in kept else made_at
        doc["chains"] = [x for x in doc["chains"] if x["id"] != cid] + [{
            "id": cid, "name": str(c.get("name") or cid[6:]), "kind": c.get("kind") if c.get("kind") in ("signal", "power", "control") else "signal",
            "primacy": "primary" if c.get("primacy", "primary") == "primary" else "support", **draft, "cites": cites,
            "stages": [_stage(s, held_media) for s in stages], "pivot": pivot, "made_at": made_at,
            "loop": bool(c.get("loop")), **({"held": kept} if kept else {})}]
        rep["applied"].append(cid)
    for fid, t in (answer.get("tiers") or {}).items():
        if not isinstance(t, dict):
            continue
        if not str(fid).startswith("feat:") or fid not in known:
            rep["refused"].append(f"{fid}: a tier belongs to a top-level feature this atlas holds")
            continue
        if held(doc["tiers"].get(fid)):
            rep["kept"].append(f"{fid}: tier confirmed by the engineer")
            continue
        cites = keyed(ad, t.get("cites"))
        if not cites:
            rep["refused"].append(f"{fid}: tier with no cite")
            rep["gaps"].append("G2")
            continue
        problem = tier_problem(fid, t, hints.get(fid, []), True)
        if problem:
            rep["refused"].append(problem)
            continue
        doc["tiers"][fid] = {"tier": t["tier"], "decided_by": TIER_ORDER[t["tier"]],
                             "also": [a for a in t.get("also") or [] if a in TIERS and a != t["tier"]],
                             "rejects": [{"tier": r["tier"], "cite": keyed(ad, [r["cite"]])[0]} for r in t.get("rejects") or []
                                         if isinstance(r, dict) and r.get("tier") in TIERS and r.get("cite")],
                             **draft, "cites": cites, "basis": t.get("basis")}
        rep["applied"].append(fid)
    if any(c.get("primacy") == "primary" for c in doc["chains"]) and not core_features(doc, homes):
        rep["refused"].append("the story has a primary chain and no core feature: name made_at, or a core tier with a cite")
    return rep


def _stage(s: dict, held: dict[str, dict]) -> dict:
    out = {"at": s["at"], "label": str(s["label"])}
    m = s.get("medium")
    kind = m.get("kind") if isinstance(m, dict) else m
    if s["at"] in held:
        out["medium"] = held[s["at"]]
    elif kind in MEDIA:
        out["medium"] = {"kind": kind, "prov": "llm-unverified", "basis": (m.get("basis") if isinstance(m, dict) else None)}
    return out


def sinks(doc: dict | None) -> dict[str, dict]:
    return {e["id"]: e for e in (doc or {}).get("outputs") or [] if e.get("role") == "sink"}


def sources(doc: dict | None) -> dict[str, dict]:
    return {e["id"]: e for e in (doc or {}).get("inputs") or [] if e.get("role") == "source"}


def fanins(doc: dict | None) -> list[dict]:
    by: dict[str, list[dict]] = {}
    for c in (doc or {}).get("chains") or []:
        if c.get("primacy") == "primary" and len(c["stages"]) > 1 and c["stages"][-1]["at"].startswith("ext:"):
            by.setdefault(c["stages"][-1]["at"], []).append(c)
    out = []
    for sink, chains in sorted(by.items()):
        if len(chains) < 2:
            continue
        firsts = {c["stages"][0]["at"] for c in chains}
        inner = [[s["at"] for s in c["stages"][1:-1]] for c in chains]
        merge = next((at for at in inner[0] if all(at in x for x in inner[1:])), None)
        out.append({"sink": sink, "source": next(iter(firsts)) if len(firsts) == 1 and next(iter(firsts)).startswith("ext:") else None,
                    "chains": [c["id"] for c in chains], "merge": merge,
                    "combines": (sinks(doc).get(sink) or {}).get("combines")})
    return out


def confirm(doc: dict, date: str) -> list[str]:
    done = []

    def own(claim, name):
        if claim and claim.get("prov") in DRAFT:
            claim["prov"], claim["status"], claim["confirmed"] = "engineer-confirmed", "confirmed", date
            done.append(name)

    own(doc.get("purpose"), "purpose")
    for c in doc.get("chains") or []:
        own(c, c["id"])
    for fid, t in (doc.get("tiers") or {}).items():
        own(t, fid)
    for key in ("inputs", "outputs"):
        for e in doc.get(key) or []:
            if e["prov"] in DRAFT:
                e["prov"] = "engineer-confirmed"
                done.append(e["id"])
    return done


def has_drafts(doc: dict | None) -> bool:
    if not doc:
        return False
    claims = [doc.get("purpose")] + list(doc.get("chains") or []) + list((doc.get("tiers") or {}).values()) \
        + list(doc.get("inputs") or []) + list(doc.get("outputs") or [])
    return any(c and c.get("prov") in DRAFT for c in claims)


def declared(date: str, basis: str) -> dict:
    return {"prov": "engineer-declared", "status": "confirmed", "origin": "engineer-declared", "drafted": None,
            "confirmed": date, "basis": basis}


def claim_view(ad: Path, claim: dict | None) -> str | None:
    if not claim:
        return None
    if claim.get("prov") in ENGINEER:
        for c in claim.get("cites") or []:
            if c.get("key") and doc_key(ad, c["doc"]) not in (None, c["key"]):
                return "confirmed-source-changed"
    return claim.get("status")


def view(ad: Path, doc: dict | None, org: dict | None) -> dict | None:
    from .prov import weakest
    if not doc:
        return None
    claims = [doc.get("purpose")] + list(doc.get("chains") or []) + list((doc.get("tiers") or {}).values())
    statuses = [claim_view(ad, c) for c in claims if c]
    status = "proposed" if "proposed" in statuses else ("confirmed-source-changed" if "confirmed-source-changed" in statuses
                                                      else ("confirmed" if statuses else "none"))
    org = org or {}
    by_chain = {c["id"]: c for c in org.get("chains") or []}
    chains = []
    for c in doc.get("chains") or []:
        v = by_chain.get(c["id"]) or {}
        stages = v.get("stages") or [{"at": s["at"], "label": s["label"], "resolved": None, "missing": True, "hop": None}
                                     for s in c["stages"]]
        chains.append({"id": c["id"], "name": c["name"], "kind": c["kind"], "primacy": c["primacy"],
                       "status": claim_view(ad, c), "prov": c["prov"], "pivot": v.get("pivot", c.get("pivot")),
                       "made_at": c.get("made_at"), "loop": bool(v.get("loop", c.get("loop"))),
                       "stages": [{k: s.get(k) for k in ("at", "label", "resolved", "missing", "hop")} for s in stages]})
    purpose = doc.get("purpose")
    core = org.get("core") or sorted(core_features(doc))
    open_q = sum(1 for q in org.get("questions") or [] if q.get("state") in ("open", "reopened"))
    return {"status": status, "prov": weakest(*(c.get("prov") for c in claims if c)),
            "key": org.get("story_key"),
            "purpose": {"text": purpose["text"], "status": claim_view(ad, purpose), "prov": purpose["prov"], "cites": purpose["cites"]}
            if purpose else None,
            "inputs": list(doc.get("inputs") or []), "outputs": list(doc.get("outputs") or []), "chains": chains,
            "fanin": fanins(doc),
            "questions": {"open": open_q, "cmd": "embarch-atlas story ask" if open_q else None},
            "organized": bool(core), "reason": None if core else "no feature is core yet: name made_at on a primary chain, or tier a feature core",
            "confirm_cmd": "embarch-atlas story confirm" if has_drafts(doc) else None}
