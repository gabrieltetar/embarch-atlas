"""What an engineer settled, read back into the next store: a fact or a claim he confirmed has his name, day and words, and a claim he
refused is no longer proposed.

A confirmed fact keeps the value he was shown: `relay answer` stores it, and a later value is not his. Of the firmware, only an inferred
value can be confirmed, by itself or with the idiom it follows from.

A claim a field states goes into that field. One no field states, and a member of a list, is a `rel` fact of its own: a list has one
strength for all in it. What a device represents is for devparts, and a bridge waits for the whole store. What the firmware does is
measured in its build, never declared by a draft.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, NamedTuple

from . import formats, vocab
from . import store as st

if TYPE_CHECKING:
    from .hwimport import Importer
    from .ledger import Ledger

CODE = Path(__file__).resolve()
SAID = "engineer-confirmed"
REPRESENTS = "represents"


class Settled(NamedTuple):
    draft: dict
    confirmed: bool
    basis: dict
    cites: list[dict]

    @property
    def deps(self) -> list[str]:
        return sorted({self.basis["src"], *(c["src"] for c in self.cites)})


def field_of(claim: Mapping[str, str]) -> str | None:
    """The field of the subject that states a claim, where it holds one value."""
    fields = st.contract()["kinds"][st.kind_of(claim["subject"])]["fields"]
    return next((n for n, text in fields.items() if (t := st.field_type(text)).predicate == claim["predicate"] and not t.is_list), None)


def refusal(imp: "Importer", said: Settled, base: Mapping[str, dict], config: str) -> str | None:
    """Why a settled claim is not one of the board as drawn and its documents."""
    claim = said.draft["claim"]
    if said.draft.get("config") not in (None, config):
        return "of a configuration that is not the board as drawn"
    if vocab.predicates()[claim["predicate"]]["writer"] == ["binding"]:
        return "the firmware's build states it"
    if any(a not in base and imp.L.get(a) is None for a in (claim["subject"], claim["object"])):
        return "names a fact the import does not hold"
    return None


def fill(imp: "Importer", said: Settled, base: Mapping[str, dict]) -> None:
    """A confirmed claim a field states, before anything is worked out from it. The fact is the engineer's only where nothing else in it
    is a model's reading: a pad whose name is proposed stays proposed, whatever net he gave it."""
    claim = said.draft["claim"]
    fact = base.get(claim["subject"]) or imp.L.get(claim["subject"])
    rest = fact["prov"]
    if claim["predicate"] == "on-net":
        rest = imp.name_prov.get(fact["a"], rest)
    elif claim["predicate"] == "is-a" and fact["v"].get("type_by") == "prefix":      # proposed for that link alone
        rest = "deterministic"
    fact["v"][field_of(claim)] = claim["object"]
    sign(fact, said, st.rank(rest) >= st.rank("deterministic"))


def of_firmware(address: str) -> bool:
    return (st.contract()["kinds"].get(st.kind_of(address)) or {}).get("plane") in ("binding", "code")


def unconfirmable(fact: Mapping[str, Any] | None) -> str | None:
    """Why no engineer can confirm a fact as it stands."""
    if fact is None or fact["status"] != "held":
        return "confirms a fact the import does not hold"
    if not of_firmware(fact["a"]) or fact["kind"] == "idiom":
        return None
    if fact["kind"] == "rep":
        return "which part a device is takes a draft of `represents`"
    if fact["kind"] != "use" or fact["v"].get("basis") != "inferred":
        return "the firmware's build states it"
    if fact["v"].get("how") == "idiom":
        return f"it follows from {next((a for a in fact.get('premises') or [] if a.startswith('idiom:')), 'an idiom')}: confirm that"
    return None


def confirm(fact: dict | None, said: Settled) -> str | None:
    """Sign a fact an engineer confirmed, or say why not. A declarations file written by hand may leave out the value it speaks of."""
    why = unconfirmable(fact)
    if why:
        return why
    shown = said.draft.get("values")
    if shown is None and of_firmware(fact["a"]):
        return "names no value: `relay answer` keeps the one the engineer was shown"
    if shown is not None and st.canon(shown.get(fact["a"])) != st.canon(fact["v"]):
        return "what it confirmed has changed since"
    sign(fact, said)
    return None


def confirm_image(L: "Ledger", image: Mapping[str, Any], rows: Iterable[Settled]) -> None:
    """The values of one image an engineer confirmed, once its reader has inferred them and before anything rests on them."""
    for said in rows:
        for a in [a for a in formats.listed(said.draft["fact"]) if of_firmware(a) and a.split(":")[1] == image["name"]]:
            why = confirm(L.get(a), said)
            if why:
                L.unhome("declarations", L.sources[said.basis["src"]]["path"], f"declaration ({why})", said.draft["id"])
            elif st.kind_of(a) == "idiom":
                for f in [f for f in L.facts.values() if f["kind"] == "use" and f["status"] == "held" and f["v"].get("how") == "idiom"
                          and a in (f.get("premises") or [])]:
                    sign(f, said)


def link(imp: "Importer", said: Settled, base: Mapping[str, dict]) -> None:
    """A confirmed claim that is a fact of its own: the one that proposed it, or a new one."""
    claim = said.draft["claim"]
    own = next((f for f, _, _ in stating(imp, claim, base) if f["kind"] == vocab.REL), None)
    if own:
        sign(own, said)
        return
    board = next((b for a in (claim["subject"], claim["object"]) if (b := a.split(":")[1]) in imp.board_labels), "product")
    imp.L.fact(f"rel:{board}:{st.esc(said.draft['id'])}", dict(claim), said.cites, SAID, deps=said.deps, basis=said.basis)


def refuse(imp: "Importer", said: Settled, base: Mapping[str, dict]) -> None:
    """Take a refused claim out of the facts that propose it, and with it what was worked out from them. A stronger fact stands."""
    claim = said.draft["claim"]
    for f, name, value in stating(imp, claim, base):
        if f["prov"] != "proposed":
            continue
        kept = [x for x in value if x != claim["object"]] if isinstance(value, list) else None
        if name and (kept is not None or name not in st.contract()["kinds"][f["kind"]]["required"]):
            f["v"][name] = kept
            f["v"] = {k: x for k, x in f["v"].items() if x is not None}
            gone = set()
        else:
            gone = {f["a"]}
        rests = {f["a"]}
        while more := {x["a"] for x in imp.L.facts.values() if x.get("prov") == "proposed" and rests & set(x.get("premises") or [])} - rests:
            rests, gone = rests | more, gone | more
        imp.L.facts = {k: x for k, x in imp.L.facts.items() if x["a"] not in gone}


def stating(imp: "Importer", claim: Mapping[str, str], base: Mapping[str, dict]) -> list[tuple[dict, str, Any]]:
    """The facts of the board as drawn and of its documents that state a claim, with the field and its value."""
    pool = {id(f): f for f in (*base.values(), *(f for f in imp.L.facts.values() if not f["scope"]["configs"]))}
    return [(f, name, value) for f in pool.values() if f["status"] == "held" for predicate, name, value in relations_of(f, claim["subject"])
            if predicate == claim["predicate"] and claim["object"] in (value if isinstance(value, list) else [value])]


def relations_of(fact: Mapping[str, Any], subject: str) -> list[tuple[str, str, Any]]:
    """(predicate, field, value) of each claim a fact states of a subject."""
    v = fact["v"]
    if fact["kind"] == vocab.REL:
        return [(v["predicate"], "", v["object"])] if v["subject"] == subject else []
    of = v.get(st.contract()["kinds"][fact["kind"]].get("subject")) or fact["a"]
    return [(r.spec.predicate, r.field, r.value) for r in vocab.relations(fact["kind"], v)] if of == subject else []


def sign(fact: dict, said: Settled, raised: bool = True) -> None:
    if raised:
        fact.update(prov=SAID, basis=said.basis)
    fact["cites"] = fact["cites"] + [c for c in said.cites if c not in fact["cites"]]
    if fact.get("deps"):        # a fact with none depends on what it cites
        fact["deps"] = sorted({*fact["deps"], *said.deps})
