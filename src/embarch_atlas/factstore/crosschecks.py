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
from . import chipchecks, firmwarechecks, ordercheck, straps
from .circuit import View, as_int, fitted, ohms, plain, tokens, view
from .evaluation import absent_side, evaluation, named, not_run, side

RULES: list[Callable] = []

CLOCK_LIMIT = re.compile(r"(scl|sck|sclk|spc|serial.clock).*(freq|rate|speed)|(freq|rate|speed).*(scl|sck|sclk|serial.clock)|^f_?\(?(scl|sck|sclk)\)?$", re.I)
OTHER_BUS = {"SPI": re.compile(r"scl(?!k)|i2c", re.I), "I2C": re.compile(r"sclk|sck|spc|spi", re.I)}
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


def devices(c: View, image: Mapping[str, Any]) -> Iterator[tuple[dict, dict, dict]]:
    """Each device of an image with the part it represents, and the fact that says so."""
    for rep in c.store.select(kind="rep", image=image["id"], held=True):
        dev, part = c.store.get(rep["v"]["dev"], c.config), c.facts.get(rep["v"].get("part") or "")
        if held(dev) and part is not None:
            yield dev, part, rep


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
        header = firmwarechecks.header_labels(c, image, uses)
        named_by = {(r.pin, plain(r.label)) for r in header}
        for use in pins(uses, "function"):
            v, pads = use["v"], c.chip_pads(use["v"]["subject"], image["part"])
            if (v["subject"], plain(v.get("label"))) in named_by:
                continue
            named = v.get("label") and not UNUSED.match(plain(v["label"]))
            if v["value"] == "gpio" and (named or v["subject"] in given) and pads:
                raised = all(p["v"].get("no_connect") is True for p in pads)
                yield evaluation(name, "pin", [use["a"]], [side(use, v.get("label") or v["value"]),
                                 side(pads[0], "no connect" if raised else pads[0]["v"].get("net"))], raised, image["id"], [use, *pads])
        for row in header:
            pads = c.chip_pads(row.pin, image["part"])
            if pads and not UNUSED.match(plain(row.label)):
                raised = all(p["v"].get("no_connect") is True for p in pads)
                yield evaluation(name, "pin", [row.fact["a"]], [side(row.fact, row.label), side(pads[0], "no connect" if raised else pads[0]["v"].get("net"))],
                                 raised, image["id"], [row.fact, *row.also, *pads])


@rule("signal-vs-pad", "schematic-firmware", "a pin given an I2C or SPI signal, on a net with a named pad of that bus")
def signal_vs_pad(name: str, c: View) -> Iterator[dict]:
    """The bus signal a pin carries against the pad it lands on. A part counts only when its own pad for the signal is somewhere else,
    and a data pad named from the part's own view (`SDI`) only when the firmware makes that part a target of the bus."""
    for image, uses in images(c):
        targets = {part["a"]: (dev, rep) for dev, part, rep in devices(c, image)}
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
                    target = targets.get(part, ())
                    records = [r for p in [*pads, *own] if (r := c.record(p))]
                    yield evaluation(name, "signal", [use["a"], part], [side(use, use["v"]["value"]), side(pads[0], pads[0]["v"].get("name"))], not right,
                                     image["id"], [use, at[0], c.facts[part], *target, *pads, *own, *reach.through, *records])


@rule("device-pin-vs-net", "schematic-firmware", "a device that represents a part, with a pin of its own or a bus")
def device_pin_vs_net(name: str, c: View) -> Iterator[dict]:
    """The chip pin a device is given against the one its part's pad reaches. Raised only when the pad does reach another chip pin."""
    for image, uses in images(c):
        for dev, part, rep in devices(c, image):
            for fact, pin, is_role, subject in given_pins(c, dev, uses) if fitted(part) else ():
                at = c.chip_net(pin, image["part"])
                if at is None:
                    continue
                reach = c.trace(at[1])
                mine = [p for p in reach.pads if p["v"]["part"] == part["a"]]
                pads = [p for p in c.pads_of.get(part["a"], []) if p["v"].get("net") and any(is_role(n) for n in c.names(p))]
                far = [(p, c.trace(p["v"]["net"])) for p in pads if not c.is_rail(p["v"]["net"])]
                on = {q["v"]["chip_pin"]: (p, q, r) for p, r in far for q in r.pads if q["v"]["part"] == image["part"] and q["v"].get("chip_pin")}
                read = [fact, dev, rep, part, at[0], *reach.through]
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
    for use, role in bus_lines(v.get("bus"), uses):
        yield use, use["v"]["subject"], lambda n, r=role: n in BUS[r], [dev["a"], use["a"]]


def bus_lines(bus: str | None, uses: Mapping[tuple[str, str], dict]) -> Iterator[tuple[dict, str]]:
    """The chip-use lines that put a bus's signals on pins, each with its role on the bus."""
    name = str(bus or "").rpartition(":")[2].replace("_", " ")
    for use in pins(uses, "signal") if name else []:
        role = role_of(use["v"]["value"])
        if role and re.match(rf"{re.escape(name)}(?![0-9A-Za-z])", str(use["v"]["value"]).replace("_", " ")):
            yield use, role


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
        for dev, part, rep in devices(c, image):
            address, given = as_int(str(dev["v"].get("address") or "")), straps.address_of(c, part) if fitted(part) else None
            if address is None or given is None:
                continue
            if not given.sure:
                yield not_run(name, [dev["a"]], given.why, image["id"], "address")
                continue
            row = given.rows[0]
            pad, how = (row.pads[0], "tied " + ", ".join(straps.shown(t) for t in row.ties)) if row.pads else (part, "fixed")
            yield evaluation(name, "address", [dev["a"]], [side(dev, dev["v"]["address"]), side(pad, f"{how}: 0x{row.value:02x}", row.fact["cites"])],
                             given.is_at(address) is False, image["id"], [dev, rep, part, *given.read])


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


@rule("clock-vs-crystal", "schematic-firmware", "an oscillator the firmware starts or a slow clock it selects, and a chip pad named after an oscillator")
def clock_vs_crystal(name: str, c: View) -> Iterator[dict]:
    yield from firmwarechecks.clock_vs_crystal(name, c, images)


@rule("supply-vs-inductor", "schematic-firmware", "whether the firmware turns the chip's DC/DC converter on, and a pad for its inductor")
def supply_vs_inductor(name: str, c: View) -> Iterator[dict]:
    yield from firmwarechecks.supply_vs_inductor(name, c, images)


@rule("input-undriven", "schematic-reference", "a pad whose datasheet says its input must not float")
def input_undriven(name: str, c: View) -> Iterator[dict]:
    yield from firmwarechecks.input_undriven(name, c, images, straps.tied)


@rule("device-vs-fitted", "schematic-firmware", "a device that represents a part of the board")
def device_vs_fitted(name: str, c: View) -> Iterator[dict]:
    for image, _ in images(c):
        for dev, part, rep in devices(c, image):
            yield evaluation(name, "fitted", [dev["a"]], [side(dev, dev["v"].get("driver") or dev["a"]), side(part, "fitted" if fitted(part) else "not fitted")],
                             not fitted(part) and not left_out(c, part), image["id"], [dev, rep, part])


@rule("firmware-vs-ordered", "schematic-firmware", "a part the sheet fits and the ordered list does not, on a pin the firmware sets up")
def firmware_vs_ordered(name: str, c: View) -> Iterator[dict]:
    yield from ordercheck.firmware_vs_ordered(name, c, images, devices)


@rule("peripheral-clock-vs-limit", "firmware-reference", "a clock CubeMX gives a peripheral, and the chip's limit of that clock")
def peripheral_clock(name: str, c: View) -> Iterator[dict]:
    yield from chipchecks.peripheral_clock(name, c, images)


@rule("sampling-vs-source", "schematic-firmware", "an ADC channel's sampling time, resistors on its pin, and the datasheet's table of the two")
def sampling_vs_source(name: str, c: View) -> Iterator[dict]:
    yield from chipchecks.sampling_vs_source(name, c, images)


@rule("value-vs-step", "firmware-reference", "a devicetree value of a device, and the step its part's datasheet gives that setting")
def value_vs_step(name: str, c: View) -> Iterator[dict]:
    yield from chipchecks.value_vs_step(name, c, images, devices)


@rule("comment-vs-level", "firmware-firmware", "a comment that names a level, on a line that writes a pin")
def comment_vs_level(name: str, c: View) -> Iterator[dict]:
    yield from chipchecks.comment_vs_level(name, c, images)


@rule("placed-and-discarded", "firmware-firmware", "an object the source gives a section of its own")
def placed_and_discarded(name: str, c: View) -> Iterator[dict]:
    yield from chipchecks.placed_and_discarded(name, c, images)


# ---------------------------------------------------------------- schematic, schematic

@rule("supply-unconnected", "schematic-schematic", "a chip's supply pin on a net with no part but test points")
def supply_unconnected(name: str, c: View) -> Iterator[dict]:
    yield from chipchecks.supply_unconnected(name, c)


@rule("ordered-leaves-open", "schematic-schematic", "a part the ordered list does not fit, that alone ties a pad to a rail")
def ordered_leaves_open(name: str, c: View) -> Iterator[dict]:
    yield from ordercheck.ordered_leaves_open(name, c)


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
    for feat, groups, parts, weak in features(c):
        gone = not any(fitted(p) or left_out(c, p) for p in [*parts, *weak])
        shown = next((p for p in parts if fitted(p)), parts[0])
        yield evaluation(name, "fitted", [feat["a"]], [side(feat, feat["v"]["name"]), side(shown, "not fitted" if gone else "fitted")], gone, None,
                         [feat, *groups, *(parts if gone else [shown])])


def features(c: View) -> Iterator[tuple[dict, list[dict], list[dict], list[dict]]]:
    """Each feature with what puts its circuits in it, their parts, and the parts a proposed link gives it: they only speak against a finding."""
    links: dict[str, list[dict]] = {}
    for f in [*c.claims.get("contains", []), *c.claims.get("implemented-by", [])]:
        links.setdefault(f["v"]["subject"], []).append(f)
    known = lambda a: held(c.store.get(a, c.config))
    for feat in c.store.select(kind="feat", held=True):
        said = links.get(feat["a"], [])
        sure = [f for f in said if f["prov"] != "proposed" and known(f["v"]["object"])]
        groups = [c.store.get(a, c.config) for a in dict.fromkeys([*(feat["v"].get("groups") or []), *(f["v"]["object"] for f in sure)]) if known(a)]
        more = [c.store.get(f["v"]["object"], c.config) for f in said if f not in sure and known(f["v"]["object"])]
        inside = [f for g in groups for f in links.get(g["a"], [])]
        firm = [f for f in inside if f["prov"] != "proposed"]
        parts = [c.facts[a] for a in [*(a for g in groups for a in g["v"]["members"]), *(f["v"]["object"] for f in firm)] if a in c.facts]
        weak = [a for g in more for a in [*g["v"]["members"], *(f["v"]["object"] for f in links.get(g["a"], []))]]
        weak += [f["v"]["object"] for f in inside if f not in firm]
        if parts:
            yield feat, [*groups, *sure, *firm], parts, [c.facts[a] for a in weak if a in c.facts]


# ---------------------------------------------------------------- design, firmware

@rule("feature-no-code", "design-firmware", "a feature that meets a requirement and whose circuit reaches chip pins, and a built application")
def feature_no_code(name: str, c: View) -> Iterator[dict]:
    """A feature whose circuit reaches chip pins, all of which every application image leaves alone, by a search of each. The
    feature must meet a requirement: a power tree asks nothing of the code. A debug, a crystal, a reset or a radio pin works with no pin
    set up, so its absence says nothing."""
    built = [(i, uses) for i, uses in images(c) if i["role"] == "application"]
    chips = {i["part"] for i, _ in built}
    meets = {f["v"]["subject"]: f for f in c.claims.get("meets", []) if f["prov"] != "proposed"}
    for feat, groups, parts, weak in [x for x in features(c) if x[0]["v"].get("requirements") or x[0]["a"] in meets] if built else []:
        nets = {p["v"]["net"] for part in [*parts, *weak] if fitted(part) and part["a"] not in chips for p in c.pads_of.get(part["a"], [])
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
        read = [feat, *groups, *pads.values(), *([] if feat["v"].get("requirements") else [meets[feat["a"]]])]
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
    """By the device the firmware names, and by the board: a part whose clock pad the bus's own clock pin reaches is on the bus."""
    for image, uses in images(c):
        done = set()
        for dev, part, rep in devices(c, image):
            own = next((p for p in c.shared.props.get("node:" + dev["a"].partition(":")[2], []) if p["v"]["name"] in ("spi-max-frequency", "mipi-max-frequency")), None)
            speed = own or uses.get((dev["v"].get("bus"), "speed"))
            q = speed["v"].get("quantity") if held(speed) else None
            if q is None and own and type(own["v"].get("value")) is int:
                q = st.quantity(f"{own['v']['value']} Hz")
            if fitted(part):
                done.add(part["a"])
                yield from against(name, image, speed, q, clock_limits(c, part, str(dev["v"].get("bus"))), [dev, rep, part], True, firmwarechecks.slack(speed))
        speeds = [(subject, use) for (subject, setting), use in sorted(uses.items()) if setting == "speed" and use["v"]["aspect"] == "periph"]
        for subject, speed in speeds:
            for line, role in bus_lines(subject, uses):
                at = c.chip_net(line["v"]["subject"], image["part"]) if role in ("SCK", "SCL") else None
                reach = c.trace(at[1]) if at else None
                for pad in reach.pads if reach else ():
                    part = c.facts[pad["v"]["part"]]
                    if part["a"] in done or part["a"] == image["part"] or not c.names(pad) & BUS[role]:
                        continue
                    done.add(part["a"])
                    limits, q = clock_limits(c, part, subject), speed["v"].get("quantity") if held(speed) else None
                    if q and limits:
                        yield from against(name, image, speed, q, limits, [part, line, at[0], pad, *reach.through], True,
                                           firmwarechecks.slack(speed))
                    elif part["v"].get("type"):
                        why = f"what {subject} runs at is not held" if not q else f"no limit or timing record of {part['v']['type']} gives its clock's highest rate"
                        yield not_run(name, [speed["a"], part["a"]], why, image["id"], "frequency")
        yield from undocumented(name, c, image, [u for _, u in speeds if held(u) and u["v"].get("quantity")])


def undocumented(name: str, c: View, image: Mapping[str, Any], speeds: list[dict]) -> Iterator[dict]:
    """The parts on a serial bus of the chip that no datasheet of the atlas is of, in one row beside the rates the firmware sets: a limit
    nobody could look up is not a limit that is kept."""
    found = {}
    for pad in [p for p in c.pads_of.get(image["part"], []) if p["v"].get("net") and not c.is_rail(p["v"]["net"])] if speeds else ():
        for far in c.trace(pad["v"]["net"]).pads:
            part = c.facts[far["v"]["part"]]
            pads = c.pads_of[part["a"]]
            if part["a"] != image["part"] and not part["v"].get("type") and not part["v"].get("chip") and len(pads) > 5 and part["v"].get("mpn") \
                    and c.names(far) & (BUS["SCK"] | BUS["SCL"]) and any(c.names(p) & (BUS["MISO"] | BUS["MOSI"] | BUS["SDA"]) for p in pads):
                found[part["a"]] = part
    if found:
        by: dict[str, list[str]] = {}
        for a, p in sorted(found.items()):
            by.setdefault(p["v"]["mpn"], []).append(a.rpartition(":")[2])
        rates = ", ".join(f"{u['v']['subject'].rpartition(':')[2]} {u['v']['quantity']['n']} {u['v']['quantity']['u']}" for u in speeds)
        yield not_run(name, [*found, *(u["a"] for u in speeds)], f"no datasheet in the atlas of {'; '.join(f'{m} ({chr(44).join(r)})' for m, r in by.items())}: read there the "
                      f"highest bus clock and what it depends on. The firmware sets {rates}", image["id"], "frequency")


def clock_limits(c: View, part: Mapping[str, Any], bus: str) -> list[dict]:
    """A part of both buses has a limit for each: the other bus's says nothing here."""
    other = OTHER_BUS["SPI" if "SPI" in bus else "I2C"]
    return [f for k in ("limit", "timing") for f in c.documents(k, part) if CLOCK_LIMIT.search(f["v"]["param"]) and not other.search(f["v"]["param"])]


@rule("clock-vs-limit", "firmware-reference", "a clock's frequency, and a limit of the chip's datasheet on that clock")
def clock_vs_limit(name: str, c: View) -> Iterator[dict]:
    limits: dict[str, list[dict]] = {}
    for f in [f for k in ("limit", "timing") for f in c.store.select(kind=k, held=True) if f["v"].get("clock")]:
        limits.setdefault(f["v"]["clock"], []).append(f)
    for image, uses in images(c):
        for (subject, setting), use in uses.items():
            if setting == "frequency" and use["v"]["aspect"] == "clock" and held(use):
                yield from against(name, image, use, use["v"].get("quantity"), limits.get(subject, []), [])


def against(name: str, image: Mapping[str, Any], fact: dict | None, q: Any, limits: list[dict], also: list[dict], top_only: bool = False,
            slack: Any = 1) -> Iterator[dict]:
    if r := ranged(limits, "Hz", [q], top_only):
        raised = r.broken and not (r.over and st.amount(q) <= st.amount(r.high) * slack)
        yield evaluation(name, "frequency", [f["a"] for f in [fact, *also[:1]]], [side(fact, q), side(r.row, r.stated)], raised, image["id"],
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


def family(doc: Mapping[str, Any], part: Mapping[str, Any]) -> set[str]:
    """The names a driver may give a part whose datasheet is titled after another of its family: the head of the ordered number, up to its
    last run of digits."""
    numbers = {plain(x) for x in doc["v"].get("mpn") or []}
    own = plain(part["v"].get("mpn"))
    m = re.match(r"[A-Z]+\d{3,}", own) if any(own.startswith(x) or x.startswith(own) for x in numbers if own) else None
    return {m[0]} if m else set()


@rule("register-vs-datasheet", "firmware-reference", "a constant that names a register of a documented part")
def register_vs_datasheet(name: str, c: View) -> Iterator[dict]:
    """`<PART>_REG_<NAME>` or `<PART>_<NAME>_ADDR` against the register of exactly that name. A constant that only looks like one, such as
    an expected identity value, has no such word; an address shifted, or with a read or an increment bit, is the same address."""
    known: dict[str, tuple[dict, dict, dict[str, list[dict]]]] = {}
    for part in [f for f in c.facts.values() if f["kind"] == "part" and fitted(f) and f["v"].get("type")]:
        kind = part["v"]["type"]
        doc = c.store.get(kind, c.config)
        stem = plain(doc["v"]["name"]) if held(doc) else ""
        if len(stem) >= 4 and ("treg", kind) in c.shared.of:
            regs: dict[str, list[dict]] = {}
            for f in c.shared.of[("treg", kind)]:
                regs.setdefault(plain(f["v"]["name"]), []).append(f)
            for name_of in {stem, *family(doc, part)}:
                known.setdefault(name_of, (doc, part, regs))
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
