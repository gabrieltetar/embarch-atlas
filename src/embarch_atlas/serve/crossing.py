"""A signal crosses a part of several channels only where a `tpass` fact of its type pairs two of its pads."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from . import render
from .pins import held, name_of, norm, numbers_of, one_package, record_of, records, renumbered, type_claim
from .view import Index, unesc

TWO_PINS = 2
NET_PADS = 32
SUPPLY_ROLES = ("rail", "supply", "power", "ground")
UNRECORDED_SHOWN = 3
ENDPOINT = re.compile(r"(J|P|CN|CON|X|TP)\d", re.I)      # connectors and test points: no signal goes through one
STOPS_SHOWN = 6
WHEN_CHARS = 60
CHANNEL = re.compile(r"(\D*)(\d+)(\D*)")       # a pin's name with one number in it: A3, 2Y, VCC4


@dataclass
class End:
    token: str
    pad: dict | None = None
    near: list[str] = field(default_factory=list)       # the pads the pin could be, resolved or not
    why: str = ""
    used: list[dict] = field(default_factory=list)      # the pin records the match rests on


@dataclass
class Crossing:
    part: dict
    rec: dict
    near: dict
    far: dict
    used: list[dict]
    when: str = ""      # the conditions the records put on this path, which do not change where it goes

    @property
    def key(self) -> tuple:
        return (self.part["a"], *sorted((self.near["a"], self.far["a"])))

    def facts(self) -> list[dict]:
        return [self.part, self.rec, self.near, self.far, *self.used]

    def addresses(self) -> list[str]:
        return [self.near["v"]["net"], self.near["a"], self.part["a"], self.far["a"], self.far["v"]["net"], self.rec["a"]]

    def data(self, cites: Callable[[dict], list[dict]]) -> dict:
        return {"part": self.part["a"], "near": end_of(self.near), "far": end_of(self.far), "when": self.when or None, "record": self.rec["a"],
                "cites": cites(self.rec), "prov": render.weakest(self.facts())}


@dataclass
class Stop:
    part: dict
    pad: dict
    why: str
    rec: dict | None = None
    gap: bool = False       # the store holds a pair here and the walk could not follow it
    side: list[str] = field(default_factory=list)       # the net it stopped on and what lies on it (`side_of`), where no record pairs the pad
    twin: dict | None = None        # the pad whose name has the same channel number, where no record pairs the pad (`twin_of`)

    def data(self, cites: Callable[[dict], list[dict]]) -> dict:
        end = end_of(self.pad)
        twin = {"twin": {k: v for k, v in end_of(self.twin).items() if k != "net"}} if self.twin else {}
        return {"part": self.part["a"], "pad": end["pad"], "number": end["number"], "name": end["name"], "why": self.why, **twin,
                "record": self.rec["a"] if self.rec else None, "cites": cites(self.rec) if self.rec else [],
                "prov": render.prov(self.rec) if self.rec else None}

    def text(self) -> str:
        return stop_text(self.data(lambda _: []))


def end_of(pad: Mapping[str, Any]) -> dict:
    return {"pad": pad["a"], "number": pad["v"].get("number"), "name": pad["v"]["name"] if name_of(pad) else None, "net": pad["v"].get("net")}


def named(pad: Mapping[str, Any]) -> str:
    return bracketed(pad["v"]["name"] if name_of(pad) else None)


def bracketed(name: str | None) -> str:
    return f" ({name})" if name else ""


def stop_text(s: Mapping[str, Any]) -> str:
    return f"{s['part']} pad {s['number']}{bracketed(s['name'])}: {s['why']}"


def cross_line(c: Mapping[str, Any]) -> str:
    near, far = c["near"], c["far"]
    return (f"cross signal: {near['net']} at {near['pad']}{bracketed(near['name'])} -> through {c['part']} -> {far['pad']}{bracketed(far['name'])} at "
            f"{far['net']}, two nets{', when ' + c['when'] if c['when'] else ''} | {c['record']} | {render.cited(c)} | {c['prov']}")


def stop_line(s: Mapping[str, Any]) -> str:
    return f"stop signal: {stop_text(s)} | {s['record']} | {render.cited(s)} | {s['prov']}"


def resolve_end(token: str, pads: list[dict], tpins: list[dict]) -> End:
    end, t = End(token), norm(token)
    by_name = [x for x in tpins if norm(x["v"].get("name")) == t]
    by_number = [x for x in tpins if t in numbers_of(x)]
    names = {norm(x["v"].get("name")) for x in by_number}
    pin_rows = by_name or by_number
    number_token = not by_name and (bool(by_number) or not any(norm(name_of(p)) == t for p in pads) and any(norm(p["v"].get("number")) == t for p in pads))
    numbers = set().union(*(numbers_of(x) for x in pin_rows)) or ({t} if number_token else set())
    name = t if not number_token else (next(iter(names)) if len(names) == 1 else "")
    if name in numbers:
        name = ""
    end.near = [p["a"] for p in pads if norm(p["v"].get("number")) in numbers | {t} or name_of(p) and norm(name_of(p)) in (name, t)]
    named_so = by_name or any(norm(name_of(p)) == t for p in pads)
    if named_so and (names - {t} or any(norm(p["v"].get("number")) == t and norm(name_of(p)) not in ("", t) for p in pads)):
        end.why = f"pin {token} is ambiguous: it is one pin's name and another pin's number"
        return end
    if number_token and len({norm(x['v'].get('name')) for x in by_number}) > 1:
        end.why = f"pin {token} has more than one name in the datasheet's pin records, one a package"
        return end
    rows = {norm(x["v"].get("name")) for x in pin_rows}
    unnamed = [p for p in pads if not name_of(p) and norm(p["v"].get("number")) in numbers]
    blind = unnamed and (renumbered(pads, tpins) or not one_package(pads, tpins))      # matched by number alone, by numbers that may be another's
    if rows:
        hits = [p for p in pads if (r := record_of(p, pads, tpins)) and norm(r["v"].get("name")) in rows]
    else:
        hits = [p for p in pads if name and norm(name_of(p)) == name] or ([] if blind else unnamed)
    end.near += [p["a"] for p in hits if p["a"] not in end.near]
    if len(hits) > 1:
        end.why = f"pin {token} is ambiguous: pads " + ", ".join(str(p["v"].get("number")) for p in hits) + " all match it"
    elif not hits and blind:
        other = renumbered(pads, tpins)
        end.why = f"pin {token} is matched by number alone, and " + (
            f"pad {other['v'].get('number')} is named {other['v'].get('name')}, not as the datasheet numbers it: another package" if other else
            "the datasheet's pin records number more than one package")
    elif not hits:
        end.why = missed(f"{token} ({by_number[0]['v'].get('name')})" if number_token and name else token, name, numbers, pads)
    else:
        end.pad = hits[0]
        if number_token or hits[0] in unnamed or sum(norm(name_of(p)) == name for p in pads) > 1:
            end.used = pin_rows
    return end


def missed(token: str, name: str, numbers: set[str], pads: list[dict]) -> str:
    same_name = [p for p in pads if name and norm(name_of(p)) == name]
    if same_name:
        return (f"pin {token} is number {', '.join(sorted(numbers))} in the datasheet and pad {same_name[0]['v'].get('number')} on the board: "
                "another package")
    same_number = [p for p in pads if norm(p["v"].get("number")) in numbers]
    if same_number and name:
        return (f"pin {token} is pad {same_number[0]['v'].get('number')} by its number in the datasheet, and the board names that pad "
                f"{same_number[0]['v'].get('name')}: another package")
    if same_number:
        return (f"pin {token} is a number alone in the record and no pin record names it, so pad {same_number[0]['v'].get('number')} "
                f"({same_number[0]['v'].get('name')}) cannot be checked against it")
    return f"no pad of the part is pin {token}"


def not_followed(ix: Index, net: str) -> str | None:
    v = (ix.state.get(net) or {}).get("v") or {}
    if v.get("role") in SUPPLY_ROLES or v.get("voltage"):
        return f"{net} is a supply net"
    pads = len({p["a"] for p in ix.referrers(net, "net", "pad")})
    return f"{net} has {pads} pads, over the {NET_PADS} a crossing follows" if pads > NET_PADS else None


def side_of(ix: Index, net: str, part: str) -> list[str]:
    """What an answer may name for this side of the part: the net, the nets one series part away, and the pads on them."""
    nets, on = [net], lambda n: held(ix.referrers(n, "net", "pad"))
    for p in on(net):
        pads = held(ix.referrers(p["v"]["part"], "part", "pad")) if p["v"].get("part") != part else []
        far = {x["v"].get("net") for x in pads} - {None, *nets} if len(pads) == TWO_PINS else set()
        nets += sorted(n for n in far if not not_followed(ix, n))
    return [*nets, *sorted({p["a"] for n in nets for p in on(n)})]


def twin_of(pad: dict, pads: list[dict]) -> dict | None:
    """The pad on the other side of a channel by the pins' names alone, where they leave one reading: the part's numbered names are two
    series over the same numbers, as A1..A8 and B1..B8. A quad gate's 1A, 1B, 1Y are three and say nothing."""
    series: dict[tuple[str, str], dict[int, list[dict]]] = {}
    for p in pads:
        if m := CHANNEL.fullmatch(norm(name_of(p))):
            series.setdefault((m[1], m[3]), {}).setdefault(int(m[2]), []).append(p)
    if len(series) != 2:
        return None
    one, other = series.values()
    if len(one) < 2 or one.keys() != other.keys() or any(len(x) > 1 for x in (*one.values(), *other.values())):
        return None
    return next((b[n][0] for a, b in ((one, other), (other, one)) for n, x in a.items() if x[0]["a"] == pad["a"]), None)


def goes_one_way(mine: End, other: End, pairs: list[list[End]]) -> bool:
    """Whether a condition on this pair says only if the signal passes, not where: over all the part's records each end has one partner."""
    def one_partner(end: End) -> bool:
        return len({b.pad["a"] if b.pad else norm(b.token) for x in pairs for a, b in (x, x[::-1])
                    if end.pad["a"] in ([a.pad["a"]] if a.pad else a.near)}) == 1
    return mine.pad is not None and other.pad is not None and one_partner(mine) and one_partner(other)


def joined(found: list[Crossing]) -> Crossing:
    """The records of one pair of pads as one crossing: every condition is shown and its record counts in the label."""
    first, *rest = sorted(found, key=lambda c: not c.when)
    first.used = first.used + [f for c in rest if c.when for f in (c.rec, *c.used)]
    first.when = "; ".join(dict.fromkeys(c.when for c in (first, *rest) if c.when))
    return first


def at(ix: Index, pad: dict, mated: bool) -> tuple[list[Crossing], list[Stop]]:
    part = ix.state.get(str(pad["v"].get("part")))
    if part is None or part["a"] in ix.mcu_parts() or part["v"].get("chip"):
        return [], []
    pads = held(ix.referrers(part["a"], "part", "pad"))
    if len(pads) <= TWO_PINS:
        return [], []
    claim, ty = type_claim(ix, part["a"]) or (None, None)
    recs = records(ix, ty, "tpass") if ty else []
    tpins = records(ix, ty) if recs else []
    joined_by = [claim] if claim is not None and claim["a"] != part["a"] else []
    near_why = not_followed(ix, pad["v"]["net"])
    pairs: dict[str, list[Crossing]] = {}
    stops: list[Stop] = []
    recs.sort(key=lambda r: (-render.rank(render.prov(r)), r["a"]))
    resolved = [[resolve_end(str(rec["v"].get(k)), pads, tpins) for k in ("from", "to")] for rec in recs]
    for rec, ends in zip(recs, resolved):
        for mine, other in (ends, ends[::-1]):
            if pad["a"] not in mine.near or mine.pad is not None and mine.pad["a"] != pad["a"]:
                continue
            why = None
            if near_why:
                why = f"{near_why}, not crossed from"
            elif mine.pad is None or other.pad is None:
                why = f"the pair with pin {other.token} is not followed: {mine.why or other.why}"
            elif rec["v"].get("when") and not goes_one_way(mine, other, resolved):
                why = f"which pin it pairs with depends on a condition: pin {other.token} when {render.short(rec['v']['when'])}"
            elif part["v"].get("fitted") is not True:
                why = "the part is not fitted" if part["v"].get("fitted") is False else "the store does not say the part is fitted"
            if why:
                stops.append(Stop(part, pad, why, rec, gap=not near_why and part["v"].get("fitted") is not False))
            elif other.pad["a"] != pad["a"]:
                pairs.setdefault(other.pad["a"], []).append(Crossing(part, rec, pad, other.pad, joined_by + mine.used + other.used,
                                                                       render.short(rec["v"].get("when") or "", WHEN_CHARS)))
    out = []
    for far, found in pairs.items():
        c = joined(found)
        net = c.far["v"].get("net")
        if not net:
            marked = ", marked no-connect on the sheet" if c.far["v"].get("no_connect") is True else ""
            stops.append(Stop(part, pad, f"the pair's other side, {far}{named(c.far)}, is on no net{marked}", c.rec))
        elif not_followed(ix, net):
            stops.append(Stop(part, pad, f"the pair leads to {far}{named(c.far)}: {not_followed(ix, net)}, not followed", c.rec))
        elif net != pad["v"]["net"]:
            out.append(c)
    if not (pairs or stops or mated or near_why or ENDPOINT.match(str(part["v"].get("ref")))):
        net = pad["v"]["net"]
        stops.append(Stop(part, pad, "no pairing record", twin=twin_of(pad, pads), side=[] if not_followed(ix, net) else side_of(ix, net, part["a"])))
    return out, stops


def lines(walked: list[Mapping[str, Any]]) -> list[str]:
    """The crossings and stops of a reply's walks, each once."""
    crossed = {(c["part"], *sorted((c["near"]["pad"], c["far"]["pad"]))): c for w in walked for c in w["crossed"]}
    stops = {(s["pad"], s["why"], s["record"]): s for w in walked for s in w["stops"]}.values()
    out = [cross_line(c) for c in crossed.values()]
    recorded = [s for s in stops if s["record"]]
    out += [stop_line(s) for s in recorded[:STOPS_SHOWN]]
    if len(recorded) > STOPS_SHOWN:
        out.append(f"stop signal: {len(recorded) - STOPS_SHOWN} more pairs not followed")
    bare = list(dict.fromkeys(s["part"] for s in stops if not s["record"]))
    if bare:
        boards = {a.split(":")[1] for a in bare}
        refs = [unesc(a.split(":", 1 if len(boards) > 1 else 2)[-1]) for a in bare]
        more = f" (+{len(refs) - UNRECORDED_SHOWN})" if len(refs) > UNRECORDED_SHOWN else ""
        out.append("not crossed, no pairing record: " + ", ".join(refs[:UNRECORDED_SHOWN]) + more)
    twins = [s for s in stops if s.get("twin")]
    out += [f"by pin names alone, no record: {unesc(s['part'].split(':', 2)[-1])} pad {s['number']}{bracketed(s['name'])} is numbered as pad "
            f"{s['twin']['number']}{bracketed(s['twin']['name'])}" for s in twins[:UNRECORDED_SHOWN]]
    return out
