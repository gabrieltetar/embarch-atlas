"""The rules that need a term of the firmware only a clock tree, an oscillator or a header states: what a bus runs at, which oscillator
runs, how the chip is supplied, which input nobody drives, and the names a header gives pins.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Iterator, Mapping, NamedTuple

from . import store as st
from .circuit import View, fitted, ohms, plain
from .evaluation import absent_side, evaluation, not_run, side

I2C_EDGES = Decimal("1.5")      # a rate from the timing registers leaves out the line's own rise and fall: up to a third of a period, and modes lie further apart
FEED_MAX = Decimal(10000)       # the largest resistor in series with a crystal's drive; one across the crystal is a megaohm
SAME_RATE = Decimal("0.02")
RATE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(K|M)HZ", re.I)
PASSIVE = ("F", "Ohm")
WIRE = re.compile(r"^0(?:[.,]0)?\s*(?:R|Ω|OHM)(?![0-9A-Z])", re.I)        # a resistor whose text has a size in it: `0R_0603`

# The pads of an oscillator, input first, as the pads or the pins of the chip are named
OSCILLATOR_PADS = {"HSE": (re.compile(r"(?<![A-Z0-9])OSC_?IN\b"), re.compile(r"(?<![A-Z0-9])OSC_?OUT\b")),
                   "LSE": (re.compile(r"(?<![A-Z0-9])OSC32_?IN\b"), re.compile(r"(?<![A-Z0-9])OSC32_?OUT\b")),
                   "HFXO": (re.compile(r"(?<![A-Z0-9])XC1\b"), re.compile(r"(?<![A-Z0-9])XC2\b")),
                   "LFXO": (re.compile(r"(?<![A-Z0-9])XL1\b"), re.compile(r"(?<![A-Z0-9])XL2\b"))}
LOW_SPEED_RC = {"LSI": "LSE", "LFRC": "LFXO", "LFSYNT": "LFXO"}     # what runs a clock a crystal of the same speed could run
COIL_PAD = re.compile(r"^(DCC|V?LXSMPS|SMPSLX|VLX)$")

MUST_DRIVE = re.compile(r"(?:\b(?:do not|don't|must not|must never|never|cannot|can not|may not|should not)\b[^.;]*\b(?:float(?:ing)?|left open|leave open|unconnected|undriven)\b"
                        r"|\bno(?:t to be| )?(?:left )?float(?:ing)?\b"
                        r"|\b(?:must|shall|should|has to|needs to) be (?:\w+ )?(?:tied|connected|driven|pulled|held|terminated)\b"
                        r"|\b(?:tie|connect|pull|ground)\b[^.;]*\b(?:if|when) (?:it is )?(?:unused|not used|not in use)\b)", re.I)
MAY_FLOAT = re.compile(r"\b(?:may|can|or) (?:be )?(?:left )?(?:float|open|unconnected)|\bfloat when|internal(?:ly)?[^.;]*\bpull|\bpull[^.;]*\binternal", re.I)
OTHER_CASE = re.compile(r"\b(?:if|when|for|in|during)\b(?! (?:it is )?(?:unused|not used|not in use))", re.I)

PIN_DEFINE = re.compile(r"^(\w+?)(?:_GPIO)?_PIN$", re.I)
PIN_NAMED = re.compile(r"^\(?(?:LL_)?GPIO_PIN_(\d{1,2})\)?$")


def slack(speed: Mapping[str, Any] | None) -> Any:
    """How far over a limit a rate may read and still be under it: only an I2C rate worked out from registers reads high."""
    v = speed["v"] if speed else {}
    return I2C_EDGES if "I2C" in str(v.get("subject") or "") and v.get("how") in ("init-code", "emulated-init") else 1


# ---------------------------------------------------------------- names

class Label(NamedTuple):
    fact: dict                  # the constant that names the pin
    also: list[dict]
    pin: str
    label: str


def header_labels(c: View, image: Mapping[str, Any], uses: Mapping[tuple[str, str], dict]) -> list[Label]:
    """The names constants give pins the firmware sets up: a constant that holds one port and pin, or a `<NAME>_PORT` and `<NAME>_PIN`
    pair. A name of two pins says nothing, nor does a pin number that may as well be a mask."""
    chip = str(image.get("chip") or "")
    ports = {int(f["v"]["base"], 16): m[1] for f in c.store.select(kind="periph", held=True)
             if f["v"].get("chip") == chip and f["v"].get("base") and (m := re.fullmatch(r"GPIO([A-Z])", f["v"]["name"]))}
    consts = {f["v"]["name"]: f for f in c.store.select(kind="const", image=image["id"], held=True)}
    found: dict[str, list[Label]] = {}
    for name, f in consts.items():
        refs = [r for r in f["v"].get("refs") or [] if r.startswith("pin:")]
        m, value = PIN_DEFINE.match(name), f["v"].get("value")
        if len(refs) == 1 and len(f["v"]["refs"]) == 1:
            found.setdefault(plain(name), []).append(Label(f, [], refs[0], name))
        elif m and type(value) is int and not refs:
            port = next((consts[p] for p in (f"{m[1]}{g}_{w}" for g in ("", "_GPIO") for w in ("PORT", "Port", "port")) if p in consts), None)
            said = PIN_NAMED.match(str(f["v"].get("expr") or ""))
            bit = int(said[1]) if said else value.bit_length() - 1 if value > 15 and value & (value - 1) == 0 else None
            at = ports.get(port["v"].get("value")) if port and type(port["v"].get("value")) is int else None
            if at and bit is not None and bit < 16:
                stem = f"pin:{chip.partition(':')[2]}:P{at}{bit}"
                pin = next((p for p in c.pads_for if p == stem or p.startswith(stem + "-")), stem)
                found.setdefault(plain(m[1]), []).append(Label(f, [port], pin, m[1]))
    said = {plain(u["v"].get("label")) for u in uses.values() if u["v"].get("label") and u["status"] == "held" and u.get("prov") != "proposed"}
    return [rows[0] for name, rows in sorted(found.items()) if name not in said and len({r.pin for r in rows}) == 1
            and (use := uses.get((rows[0].pin, "function"))) is not None and use["status"] == "held"]


# ---------------------------------------------------------------- oscillators

def resistance(part: Mapping[str, Any]) -> Decimal | None:
    r = ohms(part)
    return Decimal(0) if r is None and not part["v"].get("value") and WIRE.match(str(part["v"].get("text") or "")) else r


def unit_of(part: Mapping[str, Any]) -> str | None:
    q = part["v"].get("value")
    return q["u"] if st.is_quantity(q) else "Ohm" if resistance(part) is not None else None


def feeds(c: View, net: str) -> tuple[list[str], list[dict]]:
    """A net and what fitted series resistors and mated contacts join it to, with the parts crossed. A crystal is not crossed."""
    nets, through = [net], []
    for n in nets:
        for pad in c.pads_on.get(n, []) if not c.is_rail(n) else []:
            part, pads = c.facts.get(pad["v"]["part"]), c.pads_of.get(pad["v"]["part"], [])
            r = resistance(part) if fitted(part) and len(pads) == 2 else None
            steps = [(part, p) for p in pads if p["a"] != pad["a"]] if r is not None and r <= FEED_MAX else []
            for by, far in steps + [(mate, c.facts.get(to)) for mate, to in c.contacts.get(pad["a"], [])]:
                to = far["v"].get("net") if far else None
                if to and to not in nets and not c.is_rail(to):
                    nets.append(to)
                    through.append(by)
    return nets, through


class Crystal(NamedTuple):
    pads: list[dict]            # the chip's own, input and output
    part: dict | None           # the one crystal across them, fitted or not
    others: list[dict]          # what else is there and is no passive
    searched: list[str] | None
    read: list[dict]


def crystal(c: View, chip_part: str, name: str) -> Crystal | None:
    """What the board puts on an oscillator's two pads, or None where no pad of the chip is named after them."""
    ends = []
    for pattern in OSCILLATOR_PADS.get(name, ()):
        ends.append([p for p in c.pads_of.get(chip_part, []) if pattern.search(str(p["v"].get("name") or "").upper())
                     or pattern.search(str(p["v"].get("chip_pin") or "").rpartition(":")[2].upper())])
    if len(ends) != 2 or any(len(e) != 1 or not e[0]["v"].get("net") for e in ends):
        return None
    pads = [e[0] for e in ends]
    (into, a), (out, b) = (feeds(c, p["v"]["net"]) for p in pads)
    on = lambda nets: {p["v"]["part"] for n in nets for p in c.pads_on.get(n, [])} - {chip_part}
    active = [x for x in sorted(on(into) | on(out)) if x in c.facts and len(c.pads_of.get(x, [])) > 1 and unit_of(c.facts[x]) not in PASSIVE]
    across = [c.facts[x] for x in active if x in on(into) and x in on(out)]
    across.sort(key=lambda p: not fitted(p))
    if len(across) > 1 and fitted(across[1]):
        across = []                 # two parts across the pads: which is the crystal is not told
    others = [c.facts[x] for x in active if fitted(c.facts[x]) and (not across or x != across[0]["a"])]
    return Crystal(pads, across[0] if across else None, others, c.board_search([p["v"]["net"] for p in pads]),
                   [*pads, *a, *b, *(across[:1])])


def rate_of(part: Mapping[str, Any]) -> Decimal | None:
    """The frequency a crystal's own value or part number states."""
    q = part["v"].get("value")
    if st.is_quantity(q) and q["u"] == "Hz":
        return st.amount(q)
    found = {Decimal(n) * (1000 if u.upper() == "K" else 1000000) for t in ("text", "mpn") for n, u in RATE.findall(str(part["v"].get(t) or ""))}
    return found.pop() if len(found) == 1 else None


def clock_vs_crystal(name: str, c: View, images: Any) -> Iterator[dict]:
    """An oscillator the firmware starts against what is drawn on its pads, and a slow clock run from an RC with its crystal fitted."""
    held = lambda f: f is not None and f["status"] == "held"
    for image, uses in images(c):
        for (subject, setting), use in sorted(uses.items()):
            v = use["v"]
            if v["aspect"] == "clock" and setting == "mode" and held(use):
                source, rate = uses.get((subject, "source")), uses.get((subject, "frequency"))
                osc = str(source["v"].get("value") if held(source) else subject).rpartition(":")[2]
                yield from started(name, c, image, use, osc, [source] if held(source) else [], rate if held(rate) and osc in ("HSE", "LSE") else None)
            elif held(use) and (v["aspect"] == "clock" and setting == "source" or subject.endswith(":RTC") and setting == "clock"):
                rc = str(v.get("value")).rpartition(":")[2]
                found = crystal(c, image["part"], LOW_SPEED_RC[rc]) if rc in LOW_SPEED_RC else None
                if found:
                    there = found.part is not None and fitted(found.part)
                    shown = side(found.part, "fitted") if there else side(found.pads[0], "no crystal")
                    yield evaluation(name, "source", [use["a"]], [side(use, v["value"]), shown], there, image["id"], [use, *found.read])


def started(name: str, c: View, image: Mapping[str, Any], use: dict, osc: str, also: list[dict], rate: dict | None) -> Iterator[dict]:
    if osc not in OSCILLATOR_PADS:
        return
    found, bypass = crystal(c, image["part"], osc), use["v"]["value"] == "bypass"
    if found is None:
        yield not_run(name, [use["a"]], f"no two pads of {image['part']} are named as those of {osc}", image["id"], "mode")
        return
    read, there = [use, *also, *found.read], found.part is not None and fitted(found.part)
    if there and not (bypass and found.others):
        yield evaluation(name, "mode", [use["a"]], [side(use, use["v"]["value"]), side(found.part, "a crystal")], bypass, image["id"], read)
        drawn = rate_of(found.part)
        if rate and drawn and not bypass:
            q = rate["v"]["quantity"]
            yield evaluation(name, "frequency", [rate["a"]], [side(rate, q), side(found.part, st.quantity(f"{drawn} Hz"))],
                             abs(st.amount(q) - drawn) > drawn * SAME_RATE, image["id"], [rate, *read])
    elif found.others:
        if bypass and not there:
            yield evaluation(name, "mode", [use["a"]], [side(use, "bypass"), side(found.others[0], "drives it")], False, image["id"], [*read, *found.others])
        else:
            yield not_run(name, [use["a"]], f"{found.others[0]['a']} is on the pads of {osc}: whether it is a crystal is not told", image["id"], "mode")
    elif found.part is not None:
        yield evaluation(name, "mode", [use["a"]], [side(use, use["v"]["value"]), side(found.part, "not fitted")], True, image["id"], read)
    elif found.searched is None:
        yield not_run(name, [use["a"]], "nothing says every pad of the board was read", image["id"], "mode")
    else:
        lack = {"searched": found.searched, "of": "board:" + found.pads[0]["v"]["net"].split(":")[1]}
        yield evaluation(name, "mode", [use["a"]], [side(use, use["v"]["value"]), absent_side("part", lack)], True, image["id"], read)


# ---------------------------------------------------------------- supply

def supply_vs_inductor(name: str, c: View, images: Any) -> Iterator[dict]:
    """The chip's own DC/DC converter against the inductor it needs: on without one that leads back to the chip, or one fitted and never on."""
    chips: dict[str, list[dict]] = {}
    for image, uses in images(c):
        chips.setdefault(image["part"], []).extend(u for (s, setting), u in uses.items() if setting == "mode" and s.rpartition(":")[2] in ("POWER", "PWR"))
    for part, modes in chips.items():
        yield from grounded_coil(name, c, part, modes)
    for image, uses in images(c):
        pads = [p for p in c.pads_of.get(image["part"], []) if any(COIL_PAD.match(n) for n in c.names(p)) and p["v"].get("net")]
        for (subject, setting), use in sorted(uses.items()):
            if setting != "mode" or subject.rpartition(":")[2] not in ("POWER", "PWR") or not pads:
                continue
            on = [c.facts[p["v"]["part"]] for p in c.pads_on.get(pads[0]["v"]["net"], []) if p["v"]["part"] != image["part"] and p["v"]["part"] in c.facts]
            coils = sorted((x for x in on if unit_of(x) == "H" and len(c.pads_of[x["a"]]) == 2), key=lambda x: not fitted(x))
            coil = coils[0] if coils else None
            strange = [x for x in on if x not in coils and fitted(x) and len(c.pads_of[x["a"]]) > 1 and unit_of(x) not in PASSIVE]
            mode, there = use["v"].get("value") if use["status"] == "held" else None, coil is not None and fitted(coil)
            if use["status"] not in ("held", "absent") or use["status"] == "held" and mode not in ("dc-dc", "ldo"):
                yield not_run(name, [use["a"]], f"how the firmware supplies {image['part']} is not held", image["id"], "mode")
                continue
            if strange and not there:
                yield not_run(name, [use["a"]], f"whether {strange[0]['a']} is the inductor is not told", image["id"], "mode")
                continue
            mine = side(use, mode) if mode else absent_side("use", {"fact": use, "searched": use["absent"]["searched"], "of": image["id"]})
            ends, crossed = coil_ends(c, image["part"], pads[0]) if there else (set(), [])
            read = [use, *pads[:1], *(coils[:1]), *crossed]
            if there and len(ends) != 1:
                yield not_run(name, [use["a"]], f"where the inductor {coil['a']} returns to is not followed", image["id"], "mode")
            elif mode != "dc-dc" or there:
                shown = side(coil, "an inductor to " + "".join(ends)) if there else side(pads[0], "no inductor")
                yield evaluation(name, "mode", [use["a"]], [mine, shown], (ends == {"the chip"}) != (mode == "dc-dc"), image["id"], read)
            elif coil:
                yield evaluation(name, "mode", [use["a"]], [mine, side(coil, "not fitted")], True, image["id"], read)
            elif (searched := c.board_search([pads[0]["v"]["net"]])) is not None:
                lack = {"searched": searched, "of": "board:" + pads[0]["v"]["net"].split(":")[1]}
                yield evaluation(name, "mode", [use["a"]], [mine, absent_side("part", lack)], True, image["id"], read)
            else:
                yield not_run(name, [use["a"]], "nothing says every pad of the board was read", image["id"], "mode")


def grounded_coil(name: str, c: View, chip_part: str, modes: list[dict]) -> Iterator[dict]:
    """The converter's inductor drawn to ground: a fault of the board whatever the firmware does, since the converter can then never be used."""
    pad = next((p for p in c.pads_of.get(chip_part, []) if any(COIL_PAD.match(n) for n in c.names(p)) and p["v"].get("net")), None)
    if pad is None:
        return
    ends, crossed = coil_ends(c, chip_part, pad)
    coil = next((f for f in crossed if f["kind"] == "part" and unit_of(f) == "H"), None)
    if coil and ends == {"ground"}:
        last = [f for f in crossed if f["kind"] == "part"][-1]
        on = [u for u in modes if u["status"] == "held" and u["v"].get("value") == "dc-dc"]
        off = [u for u in modes if u["status"] == "absent" or u["status"] == "held" and u["v"].get("value") == "ldo"]
        e = evaluation(name, "wiring", [pad["a"]], [side(pad, "the converter's output, whose inductor returns to the chip"),
                                                    side(last, "ends the inductor's path on ground")], True, None, [pad, *crossed])
        said = "the firmware turns the converter on" if on else "the inductor is fitted, and the firmware never turns the converter on" \
            if modes and len(off) == len(modes) else None
        yield {**e, "reason": said} if said else e


def coil_ends(c: View, chip_part: str, pad: Mapping[str, Any]) -> tuple[set[str], list[dict]]:
    """Where the inductors from the converter's pad lead: back to a pad of the chip, as they must, or to ground, which makes no converter."""
    nets, ends, read = [pad["v"]["net"]], set(), []
    for net in nets:
        for p in c.pads_on.get(net, []):
            part, pads = c.facts.get(p["v"]["part"]), c.pads_of.get(p["v"]["part"], [])
            if p["v"]["part"] == chip_part and net != nets[0]:
                ends.add("the chip")
            if not fitted(part) or len(pads) != 2 or not (unit_of(part) == "H" or resistance(part) == 0):
                continue
            to = next(q for q in pads if q["a"] != p["a"])["v"].get("net")
            read += [part, p]
            if c.is_ground(to):
                ends.add("ground")
            elif to and to not in nets:
                nets.append(to)
    return ends, read


# ---------------------------------------------------------------- inputs

def must_drive(record: Mapping[str, Any]) -> bool:
    """Whether the datasheet's words on an input ask for a level whatever mode the part is in."""
    text = str(record["v"].get("function") or "")
    if record["v"].get("direction") != "in" or MAY_FLOAT.search(text):
        return False
    return any(MUST_DRIVE.search(s) and not OTHER_CASE.search(s) for s in re.split(r"[.;]\s+|;", text))


def input_undriven(name: str, c: View, images: Any, tied: Any) -> Iterator[dict]:
    """An input its datasheet asks a level for, on a pad the board ties to nothing and no pin the firmware sets up reaches."""
    every = list(images(c))
    chips = {i["part"] for i, _ in every}
    for part in sorted((f for f in c.facts.values() if f["kind"] == "part" and fitted(f) and f["a"] not in chips), key=lambda f: f["a"]):
        for pad in c.pads_of.get(part["a"], []) if c.documents("tpin", part) else []:
            record = c.record(pad)
            if record is None or not must_drive(record):
                continue
            tie, net = tied(c, pad), pad["v"].get("net")
            read, subject, asks = [pad, part, record, *tie.read], [pad["a"]], side(record, record["v"]["function"])
            if tie.level in ("low", "high"):
                yield evaluation(name, "drive", subject, [side(pad, f"tied {tie.level}"), asks], False, None, read)
                continue
            reach = c.trace(net) if net else None
            pulled = next(((r, far) for n in (reach.nets if reach else ()) for r, far in c.pulls(n) if fitted(r) and c.is_rail(far["v"].get("net"))), None)
            if pulled:
                yield evaluation(name, "drive", subject, [side(pulled[0], f"pulls it to {pulled[1]['v']['net']}"), asks], False, None, [*read, *pulled])
                continue
            ours = [p for p in reach.pads if p["v"]["part"] in chips and p["v"].get("chip_pin")] if reach else []
            rest = [p for p in reach.pads if p["v"]["part"] not in chips | {part["a"]} and len(c.pads_of[p["v"]["part"]]) > 2] if reach else []
            if ours:
                found = []
                for image, uses in every:
                    lines = [(uses.get((p["v"]["chip_pin"], "function")), p) for p in ours if p["v"]["part"] == image["part"]]
                    if not lines or rest or image["role"] != "application":
                        continue
                    found += firmware_drives(name, c, image, uses, lines, asks, read, subject)
                driven = [r for r in found if r.get("raised") is False]         # one application that drives it is enough
                yield from driven[:1] or found
            elif not rest and tie.level == "open":
                searched = c.board_search([net or pad["a"]])
                if searched is None:
                    yield not_run(name, subject, "nothing says every pad of the board was read", None, "drive")
                else:
                    yield evaluation(name, "drive", subject, [side(pad, "open"), asks], True, None, read)


def firmware_drives(name: str, c: View, image: Mapping[str, Any], uses: Mapping[tuple[str, str], dict], lines: list, asks: dict,
                    read: list[dict], subject: list[str]) -> Iterator[dict]:
    """One pin that drives or pulls is enough; an absence counts only when every pin's search was complete."""
    at = lambda p, s: f if (f := uses.get((p["v"]["chip_pin"], s))) is not None and f["status"] == "held" else None
    for use, p in lines:
        pull, way = at(p, "pull"), at(p, "direction")
        by = next((f for f, ok in ((way, way and way["v"].get("value") in ("out", "bidirectional")), (pull, pull and pull["v"].get("value") in ("up", "down")),
                                   (use, use and use["status"] == "held" and use["v"].get("value") == "alternate")) if ok), None)
        if by:
            yield evaluation(name, "drive", subject, [side(by, by["v"]["value"]), asks], False, image["id"], [*read, by, p])
            return
    if all(u is not None and u["status"] == "absent" for u, _ in lines):
        use, p = lines[0]
        lack = {"fact": use, "searched": use["absent"]["searched"], "of": image["id"]}
        yield evaluation(name, "drive", subject, [absent_side("use", lack), asks], True, image["id"], [*read, *(x for line in lines for x in line)])
    else:
        yield not_run(name, subject, f"whether the firmware drives {lines[0][1]['v']['chip_pin']} is not held", image["id"], "drive")
