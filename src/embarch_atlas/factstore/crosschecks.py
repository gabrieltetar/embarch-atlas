"""The rules that compare what one plane states with what another does, in one hardware configuration.

A rule raises on two stated facts that cannot both hold, or on one and an absence with its search. What it cannot tell it does not say:
a pin that reaches its part through something the atlas cannot cross is not a mismatch. Each names its pair and what it needs; one that
finds nothing to judge is listed as not run. Every candidate is evaluated, a passing one too: that is what lets a finding read `fixed`.
"""
from __future__ import annotations

import functools
import re
from typing import Any, Callable, Iterable, Iterator, Mapping, NamedTuple

from . import store as st
from .circuit import View, as_int, fitted, ohms, plain, tokens, view
from .evaluation import absent_side, evaluation, named, not_run, side

RULES: list[Callable] = []

CLOCK_LIMIT = re.compile(r"(scl|sck|sclk|spc|serial.clock).*(freq|rate|speed)|(freq|rate|speed).*(scl|sck|sclk|serial.clock)|^f_?\(?(scl|sck|sclk)\)?$", re.I)
SUPPLY_LIMIT = re.compile(r"(supply|operating|input).voltage|voltage.supply|^V_?(DD|CC|IN|S)\w*$", re.I)
NOT_SUPPLY = re.compile(r"level|high|low|logic|offset|common|hold|thresh|dropout|ripple|output|refer|differ|digital input|pin", re.I)
OPERATING = re.compile(r"operating.*temperature|temperature.*operating|^T_?A(MB)?$", re.I)
NOT_AMBIENT = re.compile(r"junction|storage|charg|case|solder|lead", re.I)
TEMPERATURES = re.compile(r"\boperat\w*\b[^.;]*?(-?\d+(?:\.\d+)?)\s*(?:°\s*C|degC)?\s*(?:to|\.\.|–|and)\s*\+?(-?\d+(?:\.\d+)?)\s*(?:°\s*C|degC)", re.I)
OTHER_TEMPERATURE = re.compile(r"storage|charg|measur|sens|accura|compensat|calibrat|display|transport", re.I)
UNUSED = re.compile(r"^(NC|DNC|NOTCONNECTED|UNUSED|SPARE|RESERVED)\d*")
UNCONFIGURED = re.compile(r"SW(DIO|CLK|O)|JT(CK|MS|DI|DO)|OSC|XTAL|LSE|HSE|^X(IN|OUT|I|O|L\d*|C\d*)$|N?RE?SE?T|BOOT|^RF|^ANT|^T(CK|MS|DI|DO)$")
SUPPLY_PIN = re.compile(r"^(V(DD|SS|CC|BAT|CAP|REF|FB|LX)|A?D?GND|EP$)")
PULLED_INSIDE = re.compile(r"pull[- ]?up", re.I)

BUS = {"SCL": {"SCL"}, "SDA": {"SDA"}, "SCK": {"SCK", "SCLK", "CLK", "SPC"}, "MOSI": {"MOSI", "SDI", "DI", "DIN", "SI"},
       "MISO": {"MISO", "SDO", "DO", "DOUT", "SO"}}
FAMILY = {"SCL": ("SCL", "SDA"), "SDA": ("SCL", "SDA"), **dict.fromkeys(("SCK", "MOSI", "MISO"), ("SCK", "MOSI", "MISO"))}
SELECT = re.compile(r"^(N?CS|CSN|CSB|N?SS)$")
ROLES = ((re.compile(r"reset|rst"), re.compile(r"^N?(X?RST|RESET)(N|B)?$")),
         (re.compile(r"int|irq|alert|drdy"), re.compile(r"^N?(INT|IRQ|ALERT|DRDY)[A-Z0-9]*$")),
         (re.compile(r"enable|^en$"), re.compile(r"^(EN|ENABLE)$")))
LOW, HIGH = {"low", "0", "gnd", "vss", "ground", "l"}, {"high", "1", "vdd", "vcc", "vio", "vddio", "h"}
STRAPPED = re.compile(r"^0x[0-9a-f]{2}$", re.I)
REGISTER = re.compile(r"_?(REG|ADDR|ADDRESS|REGISTER)$|^(REG|ADDR)_?")


def rule(name: str, pair: str, needs: str) -> Callable:
    """Make a generator of evaluations and not-run rows a rule of the engine."""
    def wrap(fn: Callable[[str, View], Iterator[dict]]) -> Callable:
        @named(name, pair, needs)
        @functools.wraps(fn)
        def run(store: st.Store, config: str) -> tuple[list[dict], list[dict]]:
            rows = list(fn(name, view(store, config)))
            return [r for r in rows if "raised" in r], [r for r in rows if "raised" not in r]
        RULES.append(run)
        return run
    return wrap


def images(c: View) -> Iterator[tuple[dict, dict[tuple[str, str], dict]]]:
    for image in c.store.manifest["images"]:
        if image.get("built") and image.get("part") and c.config in image["pairing"]["configs"]:
            yield image, c.shared.uses.get(image["id"], {})


def held(f: Mapping[str, Any] | None) -> bool:
    return f is not None and f["status"] == "held"


def said(f: Mapping[str, Any] | None) -> Any:
    return f["v"].get("value") if held(f) else None


def pins(uses: Mapping[tuple[str, str], dict], setting: str) -> list[dict]:
    return [f for (_, s), f in uses.items() if s == setting and held(f) and f["v"]["aspect"] == "pin"]


def devices(c: View, image: Mapping[str, Any]) -> Iterator[tuple[dict, dict]]:
    """Each device of an image with the part it represents."""
    for dev in c.store.select(kind="dev", image=image["id"], held=True):
        part = c.facts.get(dev["v"].get("represents") or "")
        if part is not None:
            yield dev, part


def left_out(c: View, part: Mapping[str, Any]) -> bool:
    """A part this configuration does not fit and the one it is made from does: the variant's design, no mismatch."""
    base = c.store.config(c.config).get("base")
    return bool(base) and not fitted(part) and fitted(c.store.get(part["a"], base))


def role_of(signal: Any) -> str | None:
    word = plain(re.split(r"[_.\s]+", str(signal or ""))[-1])
    return word if word in BUS else None


class Range(NamedTuple):
    """The records of a quantity's bounds, their lowest minimum and their highest maximum, and the value held against them."""
    rows: list[dict]
    low: Any
    high: Any
    q: Any

    @property
    def over(self) -> bool:
        return self.high is not None and st.amount(self.q) > st.amount(self.high)

    @property
    def broken(self) -> bool:
        return self.over or (self.low is not None and st.amount(self.q) < st.amount(self.low))

    @property
    def row(self) -> dict:
        """The record of the bound the value meets first, for the cite."""
        key, bound = ("max", self.high) if self.low is None or self.over else ("min", self.low)
        return next(f for f in self.rows if f["v"].get(key) == bound)

    @property
    def stated(self) -> dict:
        return bounds(self.low, self.high)


def bounds(low: Any, high: Any) -> dict:
    return {k: q for k, q in (("min", low), ("max", high)) if q is not None}


def ranged(limits: Iterable[Mapping[str, Any]], unit: str, asked: Iterable[Any], top_only: bool = False) -> Range | None:
    """The widest range some records give, against the first asked value outside it: which mode or supply a record is for is not told
    apart, so a value counts as outside only when it is outside all of them. Where the trusted records allow it the proposed ones are
    not read. A minimum at or below 0 V is an absolute rating and bounds no operation."""
    has = lambda f, k: st.is_quantity(f["v"].get(k)) and f["v"][k]["u"] == unit
    every = [f for f in limits if has(f, "min") or has(f, "max")]
    asked, found = [q for q in asked if st.is_quantity(q) and q["u"] == unit], None
    for rows in ([f for f in every if f["prov"] != "proposed"], every):
        lows = [f["v"]["min"] for f in rows if not top_only and has(f, "min") and (unit == "degC" or st.amount(f["v"]["min"]) > 0)]
        low = min(lows, key=st.amount, default=None)
        high = max((f["v"]["max"] for f in rows if has(f, "max")), key=st.amount, default=None)
        if asked and (low, high) != (None, None):
            tried = [Range(rows, low, high, q) for q in asked]
            found = next((r for r in tried if r.broken), tried[0])
            if not found.broken:
                return found
    return found


# ---------------------------------------------------------------- schematic, firmware

@rule("pin-not-connected", "schematic-firmware", "a pin the firmware names or gives a device, on a pad the sheet draws")
def pin_not_connected(name: str, c: View) -> Iterator[dict]:
    for image, uses in images(c):
        given = {p for d in c.store.select(kind="dev", image=image["id"], held=True)
                 for p in [d["v"].get("select"), *(d["v"].get("interrupts") or [])] if p}
        for use in pins(uses, "function"):
            v, pads = use["v"], c.chip_pads(use["v"]["subject"], image["part"])
            named = v.get("label") and not UNUSED.match(plain(v["label"]))
            if v["value"] == "gpio" and (named or v["subject"] in given) and pads:
                raised = all(p["v"].get("no_connect") is True for p in pads)
                yield evaluation(name, "pin", [use["a"]], [side(use, v.get("label") or v["value"]),
                                 side(pads[0], "no connect" if raised else pads[0]["v"].get("net"))], raised, image["id"], [use, *pads])


@rule("signal-vs-pad", "schematic-firmware", "a pin given an I2C or SPI signal, on a net with a named pad of that bus")
def signal_vs_pad(name: str, c: View) -> Iterator[dict]:
    """The bus signal a pin carries against the pad it lands on. A part counts only when its own pad for the signal is somewhere else,
    and a data pad named from the part's own view (`SDI`) only when the firmware makes that part a target of the bus."""
    for image, uses in images(c):
        targets = {part["a"]: dev for dev, part in devices(c, image)}
        for use in pins(uses, "signal"):
            role, at = role_of(use["v"].get("value")), c.chip_net(use["v"]["subject"], image["part"])
            if role is None or at is None:
                continue
            reach = c.reach(at[1])
            by_part: dict[str, list[dict]] = {}
            for pad in reach.pads:
                if pad["v"]["part"] != image["part"]:
                    by_part.setdefault(pad["v"]["part"], []).append(pad)
            for part, on in sorted(by_part.items()):
                means = lambda r: BUS[r] if part in targets or r not in ("MOSI", "MISO") else {r}
                other = set().union(*(means(r) for r in FAMILY[role] if r != role)) - means(role)
                pads = [p for p in on if c.names(p) & (means(role) | other)]
                right = any(c.names(p) & means(role) for p in pads)
                own = [p for p in c.pads_of[part] if c.names(p) & means(role)]
                if pads and own:
                    target = [targets[part]] if part in targets else []
                    records = [r for p in [*pads, *own] if (r := c.record(p))]
                    yield evaluation(name, "signal", [use["a"], part], [side(use, use["v"]["value"]), side(pads[0], pads[0]["v"].get("name"))], not right,
                                     image["id"], [use, at[0], c.facts[part], *target, *pads, *own, *reach.through, *records])


@rule("device-pin-vs-net", "schematic-firmware", "a device that represents a part, with a pin of its own or a bus")
def device_pin_vs_net(name: str, c: View) -> Iterator[dict]:
    """The chip pin a device is given against the one its part's pad reaches. Raised only when the pad does reach another chip pin."""
    for image, uses in images(c):
        for dev, part in devices(c, image):
            for fact, pin, is_role, subject in given_pins(c, dev, uses) if fitted(part) else ():
                at = c.chip_net(pin, image["part"])
                if at is None:
                    continue
                reach = c.reach(at[1])
                mine = [p for p in reach.pads if p["v"]["part"] == part["a"]]
                pads = [p for p in c.pads_of.get(part["a"], []) if p["v"].get("net") and any(is_role(n) for n in c.names(p))]
                far = [(p, c.reach(p["v"]["net"])) for p in pads if not c.is_rail(p["v"]["net"])]
                on = {q["v"]["chip_pin"]: (p, q, r) for p, r in far for q in r.pads if q["v"]["part"] == image["part"] and q["v"].get("chip_pin")}
                read = [fact, dev, part, at[0], *reach.through]
                if mine:
                    yield evaluation(name, "pin", subject, [side(fact, pin), side(mine[0], [pin])], False, image["id"], [*read, *mine])
                elif on:
                    crossed = [x for p, q, r in on.values() for x in (p, q, *r.through)] + [r for p, _, _ in on.values() if (r := c.record(p))]
                    yield evaluation(name, "pin", subject, [side(fact, pin), side(on[min(on)][0], sorted(on))], True, image["id"], [*read, *crossed])
                elif pads:
                    yield not_run(name, subject, f"{pin} and {pads[0]['a']} meet no chip pin the atlas can follow", image["id"], "pin")


def given_pins(c: View, dev: Mapping[str, Any], uses: Mapping[tuple[str, str], dict]) -> Iterator[tuple[dict, str, Callable[[str], bool], list[str]]]:
    """(the fact that gives a device a chip pin, the pin, whether a pad name is that role's, the finding's subject)"""
    v = dev["v"]
    if v.get("select"):
        yield dev, v["select"], lambda n: bool(SELECT.match(n)), [dev["a"]]
    for prop in c.shared.props.get("node:" + dev["a"].partition(":")[2], []):
        stem = str(prop["v"]["name"]).removesuffix("-gpios")
        roles = [pad for text, pad in ROLES if text.search(stem)] if stem != prop["v"]["name"] else []
        refs = prop["v"].get("refs") or []
        if len(roles) == 1 and len(refs) == 1:
            yield prop, refs[0], lambda n, r=roles[0]: bool(r.match(n)), [prop["a"]]
    bus = str(v.get("bus") or "").rpartition(":")[2]
    for use in pins(uses, "signal") if bus else []:
        role = role_of(use["v"]["value"])
        if role and re.match(rf"{re.escape(bus)}(?![0-9A-Za-z])", str(use["v"]["value"]).replace("_", " ")):
            yield use, use["v"]["subject"], lambda n, r=role: n in BUS[r], [dev["a"], use["a"]]


@rule("pull-vs-pull", "schematic-firmware", "a pin with a pull in the firmware and a resistor to a rail on its net")
def pull_vs_pull(name: str, c: View) -> Iterator[dict]:
    for image, uses in images(c):
        for use in pins(uses, "pull"):
            pin, mine, at = use["v"]["subject"], use["v"]["value"], c.chip_net(use["v"]["subject"], image["part"])
            if mine not in ("up", "down") or at is None or said(uses.get((pin, "function"))) == "analog":
                continue
            on = [(part, far, "down" if c.is_ground(far["v"].get("net")) else "up") for part, far in c.pulls(at[1]) if c.is_rail(far["v"].get("net"))]
            if not on:
                continue
            ways = {way for part, _, way in on if fitted(part)}
            part, far, way = next((x for x in on if fitted(x[0]) and x[2] != mine), on[0])
            yield evaluation(name, "pull", [use["a"]], [side(use, mine), side(part, {"pull": way, "to": far["v"]["net"], "ohms": str(ohms(part))})],
                             bool(ways) and mine not in ways, image["id"],
                             [use, at[0], *(x for p, f, _ in on for x in (p, f, *c.supply_facts(f["v"]["net"])))])


@rule("bus-no-pull", "schematic-firmware", "an I2C pin with its pull held, on a net with the pad of a part")
def bus_no_pull(name: str, c: View) -> Iterator[dict]:
    """An I2C line nothing pulls up: the pin's own pull is off, and every pad of the net is one that is known not to."""
    for image, uses in images(c):
        for use in pins(uses, "signal"):
            role, pin = role_of(use["v"].get("value")), use["v"]["subject"]
            at = c.chip_net(pin, image["part"])
            if role not in ("SCL", "SDA") or at is None:
                continue
            reach, pull = c.reach(at[1]), uses.get((pin, "pull"))
            far = [p for p in reach.pads if p["v"]["part"] != image["part"] and len(c.pads_of[p["v"]["part"]]) > 2]
            ends = [p for p in far if c.names(p) & BUS[role]]
            if not ends:
                continue
            resistors = [(p, f) for n in reach.nets for p, f in c.pulls(n) if not c.is_ground(f["v"].get("net"))]
            read = [use, at[0], *ends, *reach.through, *([pull] if held(pull) else []), *(x for pair in resistors for x in pair)]
            mine = side(pull, said(pull)) if held(pull) else side(use, "no pull")
            by = next((p for p, _ in resistors if fitted(p)), None)
            if said(pull) == "up" or by:
                yield evaluation(name, "pull", [use["a"]], [mine, side(by or ends[0], "pulled up")], False, image["id"], read)
                continue
            strangers = [p for p in far if p not in ends] + [p for p in ends if (r := c.record(p)) and PULLED_INSIDE.search(r["v"].get("function") or "")]
            searched = c.board_search(reach.nets)
            why = (f"whether the pull of {pin} is on is not held" if not held(pull) and (pull is None or pull["status"] != "absent")
                   else f"{strangers[0]['v']['part']} may pull the line" if strangers
                   else "nothing says every pad of the board was read" if searched is None else None)
            if why:
                yield not_run(name, [use["a"]], why, image["id"], "pull")
            else:
                found = {"searched": searched, "of": "board:" + at[1].split(":")[1]}
                yield evaluation(name, "pull", [use["a"]], [mine, absent_side("part", found)], True, image["id"], read)


@rule("address-vs-strap", "schematic-firmware", "a device with a bus address, whose part's datasheet gives an address strap")
def address_vs_strap(name: str, c: View) -> Iterator[dict]:
    for image, _ in images(c):
        for dev, part in devices(c, image):
            address = as_int(str(dev["v"].get("address") or ""))
            straps = [(f, x) for f in c.documents("strap", part) for x in texts(f["v"]["selects"]) if STRAPPED.match(x)]
            if address is None or not straps or not fitted(part):
                continue
            named = {n for f, _ in straps for n in tokens(f["v"]["pin"])}
            pads = [p for p in c.pads_of.get(part["a"], []) if c.names(p) & named]
            if len({plain(f["v"]["pin"]) for f, _ in straps}) != 1 or len(pads) != 1:
                yield not_run(name, [dev["a"]], f"the address of {part['a']} is not set by one pad the sheet names", image["id"], "address")
                continue
            level, read = tied(c, pads[0])
            fits = [(f, x) for f, x in straps if level and condition(f["v"]["condition"]) == level]
            if len(fits) != 1:
                yield not_run(name, [dev["a"]], f"{pads[0]['a']} is not tied to a level the strap record names", image["id"], "address")
                continue
            strap, text = fits[0]       # a datasheet may print the address with its read/write bit
            yield evaluation(name, "address", [dev["a"]], [side(dev, dev["v"]["address"]), side(pads[0], f"tied {level}: {text}", strap["cites"])],
                             address not in (as_int(text), as_int(text) >> 1), image["id"], [dev, part, strap, *read])


def texts(x: Any) -> list[str]:
    return [v for v in (x.values() if isinstance(x, Mapping) else x if isinstance(x, list) else [x]) if isinstance(v, str)]


def condition(text: str) -> str | None:
    said = set(re.split(r"[^a-z0-9]+", text.lower()))
    found = [level for level, names in (("low", LOW), ("high", HIGH)) if said & names]
    return found[0] if len(found) == 1 else None


def tied(c: View, pad: dict) -> tuple[str | None, list[dict]]:
    """The level a pad is tied to, directly or through fitted resistors, and the facts that say so. Another pad on its net may drive it."""
    net = pad["v"].get("net")
    if c.is_rail(net):
        return "low" if c.is_ground(net) else "high", [pad, *c.supply_facts(net)]
    levels, read = set(), [pad]
    for p in c.pads_on.get(net, []) if net else []:
        part = c.facts.get(p["v"]["part"])
        if p["a"] == pad["a"] or not fitted(part):
            continue
        far = [q["v"].get("net") for q in c.pads_of[part["a"]] if q["a"] != p["a"]]
        ok = ohms(part) is not None and len(far) == 1 and c.is_rail(far[0])
        levels.add(("low" if c.is_ground(far[0]) else "high") if ok else None)
        read += [part, p, *(c.supply_facts(far[0]) if ok else [])]
    return levels.pop() if len(levels) == 1 else None, read


@rule("active-level-vs-datasheet", "schematic-firmware", "a pin with an active level, on the net of a pad whose record gives one")
def active_level(name: str, c: View) -> Iterator[dict]:
    """Through series parts only: a transistor on the way may invert, and ends the net."""
    for image, uses in images(c):
        for use in pins(uses, "active-level"):
            at = c.chip_net(use["v"]["subject"], image["part"])
            if at is None:
                continue
            reach = c.reach(at[1])
            on = [(p, r) for p in reach.pads if p["v"]["part"] != image["part"] and (r := c.record(p))
                  and str(r["v"].get("active") or "").lower() in ("low", "high")]
            levels = {str(r["v"]["active"]).lower() for _, r in on}
            if len(levels) == 1:
                (pad, record), level = on[0], levels.pop()
                yield evaluation(name, "active-level", [use["a"]], [side(use, use["v"]["value"]), side(pad, f"active {level}", record["cites"])],
                                 level != use["v"]["value"], image["id"], [use, at[0], *reach.through, *(x for y in on for x in y)])


@rule("output-vs-output", "schematic-firmware", "a pin the firmware drives, on a net with a pad of a documented part")
def output_vs_output(name: str, c: View) -> Iterator[dict]:
    """A general-purpose output on the net another part drives. A part with an enable pin may let go, and an open drain shares."""
    gated = {f["v"]["object"] for f in c.claims.get("enables", [])}
    driving: dict[str, list[dict]] = {}
    for f in c.claims.get("drives", []):
        if f["v"]["subject"] not in gated and fitted(c.facts.get(f["v"]["subject"])):
            driving.setdefault(f["v"]["object"], []).append(f)
    for image, uses in images(c):
        for use in pins(uses, "direction"):
            pin, drive = use["v"]["subject"], uses.get((use["v"]["subject"], "drive"))
            at = c.chip_net(pin, image["part"])
            if use["v"]["value"] != "out" or at is None or said(uses.get((pin, "function"))) != "gpio" or said(drive) in ("open-drain", "open-source"):
                continue
            by = next((f for f in driving.get(at[1], []) if f["v"]["subject"] != image["part"]), None)
            pads = [p for p in c.pads_on[at[1]] if p["v"]["part"] != image["part"] and c.record(p)]
            if by and not held(drive):
                yield not_run(name, [use["a"]], f"how {pin} drives is not held", image["id"], "direction")
            elif by:
                yield evaluation(name, "direction", [use["a"]], [side(use, "out"), side(by, f"{by['v']['subject']} drives {at[1]}")], True, image["id"],
                                 [use, drive, at[0], c.facts[by["v"]["subject"]], by])
            elif pads:
                yield evaluation(name, "direction", [use["a"]], [side(use, "out"), side(pads[0], "drives nothing")], False, image["id"], [use, at[0], *pads])


@rule("device-vs-fitted", "schematic-firmware", "a device that represents a part of the board")
def device_vs_fitted(name: str, c: View) -> Iterator[dict]:
    for image, _ in images(c):
        for dev, part in devices(c, image):
            yield evaluation(name, "fitted", [dev["a"]], [side(dev, dev["v"].get("driver") or dev["a"]), side(part, "fitted" if fitted(part) else "not fitted")],
                             not fitted(part) and not left_out(c, part), image["id"], [dev, part])


# ---------------------------------------------------------------- schematic, schematic

@rule("mate-vs-rail", "schematic-schematic", "a mated contact with a rail on both sides")
def mate_vs_rail(name: str, c: View) -> Iterator[dict]:
    """Ground on one side of a contact and a supply on the other, whatever the two boards call their nets."""
    for mate in [f for f in c.facts.values() if f["kind"] == "mate"]:
        a, b = c.facts.get(mate["v"]["pad"]), c.facts.get(mate["v"]["to"])
        na, nb = (x["v"].get("net") if x else None for x in (a, b))
        if c.is_rail(na) and c.is_rail(nb) and all(fitted(c.facts.get(x["v"]["part"])) for x in (a, b)):
            yield evaluation(name, "net", [mate["a"]], [side(a, na), side(b, nb)], c.is_ground(na) != c.is_ground(nb), None,
                             [mate, a, b, *c.supply_facts(na), *c.supply_facts(nb)])


# ---------------------------------------------------------------- design, schematic

@rule("requirement-vs-part", "design-schematic", "a requirement's operating temperature, and a fitted part with its own")
def requirement_vs_part(name: str, c: View) -> Iterator[dict]:
    asked = [(r, *t) for r in c.store.select(kind="req", held=True) if (t := temperatures(r))]
    kinds: dict[str, list[dict]] = {}
    for part in [f for f in c.facts.values() if f["kind"] == "part"] if asked else []:
        if fitted(part) and part["v"].get("type"):
            kinds.setdefault(part["v"]["type"], []).append(part)
    for kind, parts in sorted(kinds.items()):
        limits = [f for f in c.shared.of.get(("limit", kind), []) if OPERATING.search(f["v"]["param"].replace("-", " ")) and not NOT_AMBIENT.search(f["v"]["param"])]
        for req, lo, hi in asked if limits else []:
            if r := ranged(limits, "degC", (lo, hi)):
                yield evaluation(name, "temperature", [req["a"], kind], [side(req, bounds(lo, hi)), side(parts[0], r.stated, r.row["cites"])], r.broken, None,
                                 [req, parts[0], *r.rows])


def temperatures(req: Mapping[str, Any]) -> tuple[Any, Any] | None:
    """The lowest and the highest temperature a requirement asks the product to work at: its quantity, or a range its own words give."""
    v = req["v"]
    q, param, text = v.get("quantity"), str(v.get("param") or "").replace("-", " "), str(v.get("text") or "").replace("\u2212", "-")
    if st.is_quantity(q) and q["u"] == "degC" and OPERATING.search(param):
        return (q, None) if re.search(r"min|low", param) else (None, q) if re.search(r"max|high", param) else None
    m = TEMPERATURES.search(text) if not OTHER_TEMPERATURE.search(text) else None
    if m is None or float(m[1]) >= float(m[2]):
        return None
    return st.quantity(f"{m[1]} degC"), st.quantity(f"{m[2]} degC")


@rule("feature-vs-fitted", "design-schematic", "a confirmed feature with its circuits")
def feature_vs_fitted(name: str, c: View) -> Iterator[dict]:
    """A feature none of whose circuits' parts is fitted. A variant that leaves them out is a design of its own."""
    for feat, groups, parts in features(c):
        gone = not any(fitted(p) or left_out(c, p) for p in parts)
        shown = next((p for p in parts if fitted(p)), parts[0])
        yield evaluation(name, "fitted", [feat["a"]], [side(feat, feat["v"]["name"]), side(shown, "not fitted" if gone else "fitted")], gone, None,
                         [feat, *groups, *(parts if gone else [shown])])


def features(c: View) -> Iterator[tuple[dict, list[dict], list[dict]]]:
    for feat in c.store.select(kind="feat", held=True):
        groups = [g for a in feat["v"].get("groups") or [] if held(g := c.store.get(a, c.config))]
        parts = [c.facts[a] for g in groups for a in g["v"]["members"] if a in c.facts]
        if parts:
            yield feat, groups, parts


# ---------------------------------------------------------------- design, firmware

@rule("feature-no-code", "design-firmware", "a feature that meets a requirement and whose circuit reaches chip pins, and a built application")
def feature_no_code(name: str, c: View) -> Iterator[dict]:
    """A feature whose circuit reaches chip pins, all of which every application image leaves alone, by a search of each. The
    feature must meet a requirement: a power tree asks nothing of the code. A debug, a crystal, a reset or a radio pin works with no pin
    set up, so its absence says nothing."""
    built = [(i, uses) for i, uses in images(c) if i["role"] == "application"]
    chips = {i["part"] for i, _ in built}
    for feat, groups, parts in [x for x in features(c) if x[0]["v"].get("requirements")] if built else []:
        nets = {p["v"]["net"] for part in parts if fitted(part) and part["a"] not in chips for p in c.pads_of.get(part["a"], [])
                if p["v"].get("net") and not c.is_rail(p["v"]["net"])}
        pads = {p["a"]: p for n in sorted(nets) for p in c.reach(n).pads if p["v"].get("chip_pin") and p["v"]["part"] in chips
                and not any(SUPPLY_PIN.match(n) for n in c.names(p))}
        lines = [(p["v"]["chip_pin"], uses.get((p["v"]["chip_pin"], "function"))) for i, uses in built for p in pads.values() if p["v"]["part"] == i["part"]]
        if not lines:
            continue
        image, subject, left = built[0][0]["id"] if len(built) == 1 else None, [feat["a"]], side(feat, feat["v"]["name"])
        used = next((u for _, u in lines if held(u)), None)
        alone = [p for p in pads.values() if any(UNCONFIGURED.search(n) for n in c.names(p) | {plain(c.net(p["v"]["net"])["v"]["name"])})]
        unknown = next((pin for pin, u in lines if u is None or u["status"] != "absent"), alone[0]["v"]["chip_pin"] if alone else None)
        read = [feat, *groups, *pads.values()]
        if used:
            yield evaluation(name, "code", subject, [left, side(used, used["v"]["value"])], False, image, [*read, used])
        elif unknown:
            yield not_run(name, subject, f"what the firmware makes of {unknown} is not known", image, "code")
        else:
            facts = [u for _, u in lines]
            found = {"fact": facts[0], "searched": {s for u in facts for s in u["absent"]["searched"]}, "of": image}
            yield evaluation(name, "code", subject, [left, absent_side("use", found)], True, image, [*read, *facts])


# ---------------------------------------------------------------- a side, its reference

@rule("bus-speed-vs-limit", "firmware-reference", "a bus speed, and a device on it whose part has a clock limit")
def bus_speed(name: str, c: View) -> Iterator[dict]:
    for image, uses in images(c):
        for dev, part in devices(c, image):
            own = next((p for p in c.shared.props.get("node:" + dev["a"].partition(":")[2], []) if p["v"]["name"] == "spi-max-frequency"), None)
            speed = own or uses.get((dev["v"].get("bus"), "speed"))
            q = speed["v"].get("quantity") if held(speed) else None
            if q is None and own and type(own["v"].get("value")) is int:
                q = st.quantity(f"{own['v']['value']} Hz")
            limits = [f for k in ("limit", "timing") for f in c.documents(k, part) if CLOCK_LIMIT.search(f["v"]["param"]) ]
            if fitted(part):
                yield from against(name, image, speed, q, limits, [dev, part], top_only=True)


@rule("clock-vs-limit", "firmware-reference", "a clock's frequency, and a limit of the chip's datasheet on that clock")
def clock_vs_limit(name: str, c: View) -> Iterator[dict]:
    limits: dict[str, list[dict]] = {}
    for f in [f for k in ("limit", "timing") for f in c.store.select(kind=k, held=True) if f["v"].get("clock")]:
        limits.setdefault(f["v"]["clock"], []).append(f)
    for image, uses in images(c):
        for (subject, setting), use in uses.items():
            if setting == "frequency" and use["v"]["aspect"] == "clock" and held(use):
                yield from against(name, image, use, use["v"].get("quantity"), limits.get(subject, []), [])


def against(name: str, image: Mapping[str, Any], fact: dict | None, q: Any, limits: list[dict], also: list[dict], top_only: bool = False) -> Iterator[dict]:
    if r := ranged(limits, "Hz", [q], top_only):
        yield evaluation(name, "frequency", [f["a"] for f in [fact, *also[:1]]], [side(fact, q), side(r.row, r.stated)], r.broken, image["id"],
                         [fact, *also, *r.rows])


@rule("rail-vs-limit", "schematic-reference", "a supply pad on a net with a voltage, of a part with a supply range")
def rail_vs_limit(name: str, c: View) -> Iterator[dict]:
    """A rail outside every supply range the part's datasheet gives. A part with several supplies is judged by the rows that name the pad."""
    supplies: dict[str, list[tuple[dict, dict]]] = {}
    for claim in c.claims.get("powers", []):
        pad = c.facts.get(claim["v"]["object"])
        if pad is not None and pad["kind"] == "pad" and pad["v"].get("net") == claim["v"]["subject"]:
            supplies.setdefault(pad["v"]["part"], []).append((claim, pad))
    for address, found in sorted(supplies.items()):
        part = c.facts.get(address)
        if not fitted(part):
            continue
        every = [f for f in c.documents("limit", part) if SUPPLY_LIMIT.search(f["v"]["param"]) and not NOT_SUPPLY.search(f["v"]["param"])]
        several = len({min(c.names(p), default=p["a"]) for _, p in found}) > 1
        for claim, pad in found:
            q, net = c.voltage(pad["v"]["net"]), c.facts[pad["v"]["net"]]
            if r := ranged([f for f in every if not several or c.names(pad) & tokens(f["v"]["param"])], "V", [q]):
                yield evaluation(name, "voltage", [pad["a"]], [side(net, q), side(r.row, r.stated)], r.broken, None, [net, pad, part, claim, *r.rows])


@rule("register-vs-datasheet", "firmware-reference", "a constant that names a register of a documented part")
def register_vs_datasheet(name: str, c: View) -> Iterator[dict]:
    """`<PART>_REG_<NAME>` or `<PART>_<NAME>_ADDR` against the register of exactly that name. A constant that only looks like one, such as
    an expected identity value, has no such word; an address shifted, or with a read or an increment bit, is the same address."""
    known: dict[str, tuple[dict, dict, dict[str, list[dict]]]] = {}
    for part in [f for f in c.facts.values() if f["kind"] == "part" and fitted(f) and f["v"].get("type")]:
        kind = part["v"]["type"]
        doc = c.store.get(kind, c.config)
        stem = plain(doc["v"]["name"]) if held(doc) else ""
        if len(stem) >= 4 and stem not in known and ("treg", kind) in c.shared.of:
            regs: dict[str, list[dict]] = {}
            for f in c.shared.of[("treg", kind)]:
                regs.setdefault(plain(f["v"]["name"]), []).append(f)
            known[stem] = (doc, part, regs)
    if not known:
        return
    stems = re.compile("^(" + "|".join(sorted(map(re.escape, known), key=len, reverse=True)) + r")_(.+)$")
    paired = {image["id"] for image, _ in images(c)}
    for fact in [f for kind in ("const", "sym") for f in c.store.select(kind=kind, held=True)]:
        value, m = fact["v"].get("value"), stems.match(str(fact["v"]["name"]).upper())
        if m is None or type(value) is not int or fact["scope"]["image"] not in paired:
            continue
        doc, part, regs = known[m[1]]
        word = REGISTER.sub("", m[2], count=1)
        found = regs.get(plain(word), []) if word != m[2] else []
        address = as_int(str(found[0]["v"]["address"])) if len(found) == 1 else None
        if address is not None:
            yield evaluation(name, "address", [fact["a"]], [side(fact, f"0x{value:x}"), side(found[0], found[0]["v"]["address"])],
                             address not in (value, value & 0x7F, value & 0x3F, value >> 1), fact["scope"]["image"], [fact, found[0], doc, part])
