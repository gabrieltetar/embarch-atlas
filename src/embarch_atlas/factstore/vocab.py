"""The vocabulary: which claims there are, as `[predicates]` of the contract states them, and the refusal of any other."""
from __future__ import annotations

from typing import Any, Iterator, Mapping, NamedTuple

from . import store as st

REL = "rel"
ANY = "*"
ASPECT_KIND = {"clock": "clk"}      # a chip-use aspect whose name is not its subject's kind


class Claim(NamedTuple):
    subject: str
    predicate: str
    object: str


class Relation(NamedTuple):
    field: str
    spec: st.FieldType
    value: Any


def predicates() -> dict[str, dict]:
    return st.contract()["predicates"]


def inverses() -> dict[str, str]:
    return {p["inverse"]: name for name, p in predicates().items()}


def relations(kind: str, v: Mapping[str, Any]) -> Iterator[Relation]:
    """The fields of a fact that state a claim, a chip-use line's value among them where its setting takes an address."""
    for name, text in st.contract()["kinds"][kind]["fields"].items():
        spec = st.field_type(text)
        if spec.predicate and v.get(name) is not None:
            yield Relation(name, spec, v[name])
    if kind == "use":
        text = (st.contract()["frame"].get(v.get("aspect")) or {}).get("values", {}).get(v.get("setting"))
        spec = st.field_type(text) if isinstance(text, str) else None
        if spec and spec.predicate and v.get("value") is not None:
            yield Relation("value", spec, v["value"])


def claims(fact: Mapping[str, Any]) -> list[Claim]:
    """Every (subject, predicate, object) a fact states. The object is the address as written: it may be one the store lacks."""
    kind, v = fact["kind"], fact.get("v") or {}
    if kind not in st.contract()["kinds"]:
        return []
    if kind == REL:
        return [Claim(v["subject"], v["predicate"], v["object"])]
    of = st.contract()["kinds"][kind].get("subject")
    out = []
    for r in relations(kind, v):
        subject = v.get(of) if of and of != r.field else fact["a"]
        out += [Claim(subject, r.spec.predicate, x) for x in (r.value if r.spec.is_list else [r.value])]
    return out


def claim_errors(subject: Any, predicate: Any, obj: Any) -> list[str]:
    p = predicates().get(predicate)
    if p is None:
        return [f"{predicate!r} is not a predicate of the contract"]
    out = []
    for role, address, kinds in (("subject", subject, p["domain"]), ("object", obj, p["range"])):
        if not in_kinds(address, kinds):
            out.append(f"{role} {address!r} is outside the {'domain' if role == 'subject' else 'range'} of {predicate} ({', '.join(kinds)})")
    return out


def in_kinds(address: Any, kinds: list[str]) -> bool:
    if not isinstance(address, str) or st.kind_of(address) not in st.contract()["kinds"]:
        return False
    return ANY in kinds or st.kind_of(address) in kinds


def field_names() -> set[str]:
    """What a correction may name: a predicate, or `<kind>.<field>` for a value that is no relation."""
    return set(predicates()) | {f"{k}.{name}" for k, kind in st.contract()["kinds"].items() for name, text in kind["fields"].items()
                                if not st.field_type(text).predicate}


def refused_row(writer: str, subject: str, predicate: str, obj: Any, reasons: list[str]) -> dict:
    return {"writer": writer, "claim": {"subject": subject, "predicate": predicate, "object": str(obj)}, "reasons": reasons}


def admit(address: str, v: Mapping[str, Any], writer: str) -> tuple[dict | None, list[dict]]:
    """A fact's fields without the claims outside the vocabulary, and a refused row for each. None when a field the kind requires
    goes with them: the fact cannot be stated without it."""
    kind = st.kind_of(address)
    if kind == REL:
        reasons = rel_errors(v)
        return (None, [refused_row(writer, str(v.get("subject")), str(v.get("predicate")), v.get("object"), reasons)]) if reasons else (dict(v), [])
    of = st.contract()["kinds"][kind].get("subject")
    out, refused, whole = dict(v), [], True
    for r in relations(kind, v):
        values = r.value if r.spec.is_list and isinstance(r.value, list) else [r.value]
        bad = [x for x in values if not in_kinds(x, r.spec.kinds)]
        if not bad:
            continue
        subject = str(v.get(of)) if of and of != r.field else address
        refused += [refused_row(writer, subject, r.spec.predicate, x,
                                [f"{r.field} {x!r} is not an address of {'|'.join(r.spec.kinds)}"]) for x in bad]
        if r.spec.is_list and isinstance(r.value, list):
            out[r.field] = [x for x in values if x not in bad]
        else:
            out[r.field] = None
            whole = whole and r.spec.nullable
    return (out if whole else None), refused


def rel_errors(v: Mapping[str, Any]) -> list[str]:
    out = claim_errors(v.get("subject"), v.get("predicate"), v.get("object"))
    if not out and v["predicate"] in field_domains() and v["predicate"] not in st.contract()["links"]:
        out.append(f"{v['predicate']} has a field of its own: a rel fact states only what no field does")
    return out


def field_domains() -> dict[str, set[str]]:
    """The kinds each predicate's claims start from, read off the typed fields."""
    c, out = st.contract(), {}
    for kind, row in c["kinds"].items():
        of = row.get("subject")
        for name, text in row["fields"].items():
            spec = st.field_type(text)
            if spec.predicate:
                out.setdefault(spec.predicate, set()).update(st.field_type(row["fields"][of]).kinds if of and of != name else [kind])
    for aspect, frame in c["frame"].items():
        for text in frame.get("values", {}).values():
            spec = st.field_type(text) if isinstance(text, str) else None
            if spec and spec.predicate:
                out.setdefault(spec.predicate, set()).add(ASPECT_KIND.get(aspect, aspect))
    return out


def data_errors() -> list[str]:
    """What is wrong with the predicate list itself: run by the tests, so a bad row never ships."""
    c, stated, out = st.contract(), field_domains(), []
    names = set(predicates())
    backward = [p["inverse"] for n, p in predicates().items() if p["inverse"] != n]
    out += [f"{x} names two relations" for x in sorted(set(backward) & names | {x for x in backward if backward.count(x) > 1})]
    out += [f"a field states {x}, which is not in the list" for x in sorted(set(stated) - names)]
    for name, p in predicates().items():
        out += [f"{name}: {k} is not a kind" for k in p["domain"] + p["range"] if k not in c["kinds"] and k != ANY]
        out += [f"{name}: {w} is not a writer" for w in p["writer"] if w not in c["writers"]]
        if not p["writer"]:
            out.append(f"{name}: no writer")
        if name in stated and stated[name] != set(p["domain"]):
            out.append(f"{name}: the domain is {', '.join(sorted(p['domain']))} and the fields state it from {', '.join(sorted(stated[name]))}")
    for kind, row in c["kinds"].items():
        for field, text in row["fields"].items():
            spec = st.field_type(text)
            if spec.predicate in names and spec.narrowed and not set(spec.kinds) <= set(predicates()[spec.predicate]["range"]):
                out.append(f"{kind}.{field}: {text} is wider than the range of {spec.predicate}")
    return out


def writer_errors(store: st.Store) -> list[str]:
    """A claim is stated by a reader its predicate names, and the store lists that reader."""
    planes: dict[str, set[str]] = {}
    for r in store.manifest.get("readers") or []:
        for plane in r.get("planes") or []:
            planes.setdefault(plane, set()).add(str(r["name"]).partition(".")[0])
    used = {(c.predicate, f["plane"]) for f in store.facts if f["status"] == "held" for c in claims(f)}
    return [f"{p} claims of the {plane} plane: none of its writers ({', '.join(predicates()[p]['writer'])}) is a listed reader of that plane"
            for p, plane in sorted(used) if p in predicates() and not planes.get(plane, set()) & set(predicates()[p]["writer"])]
