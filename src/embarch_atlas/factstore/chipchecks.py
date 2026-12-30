"""What the firmware sets against what the chip or the part can take, where the two are stated in different terms: a clock and a prescaler,
a sampling time and a source's resistance, a value and a register's step; and two places in one build that cannot both be right."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Iterable, Iterator, Mapping

from . import store as st
from .circuit import View, fitted, ohms, plain
from .evaluation import absent_side, evaluation, not_run, side

IOC_CLOCK = re.compile(r"^RCC\.([A-Z]+?)(\d*)Freq_Value$")
IOC_USED = re.compile(r"^([A-Z]+)(\d*)\.")
DIVIDER = re.compile(r"_(ASYNC|SYNC_PCLK)_DIV(\d+)$")
CLOCK_OF = re.compile(r"clock|^f_?", re.I)

ACQUISITION = "zephyr,acquisition-time"
LONGEST, UNIT_SHIFT, TICKS = 0x3FFF, 14, 3      # Zephyr's ADC_ACQ_TIME_MAX, and how ADC_ACQ_TIME packs a unit over a value
CHANNEL = re.compile(r"_in(?:p|n)?(\d+)_p([a-z])(\d+)$")
CYCLES = re.compile(r"(\d+(?:\.\d+)?) sampling cycles", re.I)
BITS = re.compile(r"\b(\d+) bits?\b", re.I)
SOURCE_LIMIT = re.compile(r"external input impedance|source (?:impedance|resistance)|\bR_?AIN\b", re.I)
SLOWER = 10                 # an ADC clock below the table's gives more time: a source is over only when it is by this much

STEP = re.compile(r"\b(lsb|step(?: size)?)\b", re.I)
MEASURED = re.compile(r"\badc\b|resolution|soft.start|accuracy|noise", re.I)
STEP_WORDS = {"setting", "register", "lsb", "step", "size", "limit", "set", "by", "host", "value", "threshold", "field"}
UNIT_WORDS = {"microvolt", "millivolt", "microamp", "milliamp", "uv", "mv", "ua", "ma", "us", "ms", "ns", "hz", "ohms", "milliohm", "microwatt", "milliwatt"}
SAME_WORD = {"minimum": "min", "maximum": "max", "vsys": "system", "vin": "input", "charging": "charge"}

LEVEL_SAID = re.compile(r"(?:\bto|\bat|=|:|\bà|\ba|\bis|\bdriven|\bset)\s*(0|1|low|high)\s*[.!]?\s*$", re.I)
SET_FIELD = re.compile(r":(B[SR])\d+$")
WRITES = {"nrf_gpio_pin_set": "high", "nrf_gpio_pin_clear": "low"}
WRITTEN = {"GPIO_PIN_SET": "high", "GPIO_PIN_RESET": "low"}

DEFAULT_SECTION = re.compile(r"^(\.(text|s?data|s?rodata|s?bss|comment|ARM|debug|note|eh_frame|init|fini|preinit|gnu|stab|noinit|rel|group|iplt|igot|got|stack|heap)\b|COMMON|\*)", re.I)
SUPPLY_NAME = re.compile(r"^(V(DD|CC|BAT|DDA|DDIO\d*|DDUSB|DDIO|SS|SSA|REF\+)|A?D?GND|A?VDD\w*|VCC\w*)$")


def value_of(f: Mapping[str, Any] | None) -> Any:
    return f["v"].get("value") if f is not None and f["status"] == "held" else None


# ---------------------------------------------------------------- a clock over the chip's own limit

def peripheral_clock(name: str, c: View, images: Any) -> Iterator[dict]:
    """The clock CubeMX works out for a peripheral the project sets up, through the prescaler its init code gives, against the datasheet's
    limit of that peripheral's clock. The widest limit counts: which voltage range the chip is in is not told apart."""
    for image, _ in images(c):
        syms = {f["v"]["name"]: f for f in c.store.select(kind="sym", image=image["id"], held=True)}
        used = {m[1]: f for n, f in sorted(syms.items(), reverse=True) if (m := IOC_USED.match(n))}
        for text, f in sorted(syms.items()):
            m, hz = IOC_CLOCK.match(text), f["v"].get("value")
            if not m or type(hz) is not int or m[1] not in used or m[1] == "RCC":
                continue
            limits = [x for k in ("limit", "timing") for x in c.shared.of.get((k, str(image.get("chip"))), []) if names_clock(x, m[1])
                      and st.is_quantity(x["v"].get("max")) and x["v"]["max"]["u"] == "Hz"]
            if not limits:
                continue
            code = [a for a in c.store.select(kind="assign", image=image["id"], held=True) if a["v"]["target"].endswith("Init.ClockPrescaler")
                    and m[1] in str(a["v"].get("expr")).split("_")]
            source, div = by_prescaler(syms, f, code, m[1])
            top = max(limits, key=lambda x: st.amount(x["v"]["max"]))
            if source is None or div is None:
                yield not_run(name, [f["a"]], f"how the clock of {m[1]} is divided is not held", image["id"], "clock")
                continue
            q = st.quantity(f"{Decimal(source['v']['value']) / div} Hz")
            said = f"{q['n']} Hz" + (f", {code[0]['v']['expr']}" if code else "")
            yield evaluation(name, "clock", [f["a"]], [side(source, said, code[0]["cites"] if code else ()), side(top, {"max": top["v"]["max"]})],
                             st.amount(q) > st.amount(top["v"]["max"]), image["id"], [source, *code[:1], *limits])


def names_clock(f: Mapping[str, Any], periph: str) -> bool:
    words = {plain(w) for w in re.split(r"[\s_()]+", str(f["v"]["param"]))}
    return bool(CLOCK_OF.search(f["v"]["param"])) and bool(words & {periph, "F" + periph})


def by_prescaler(syms: Mapping[str, dict], f: dict, code: list[dict], periph: str) -> tuple[dict | None, int | None]:
    """The clock a peripheral starts from and what divides it. One with no prescaler of its own in the init code takes the clock as it is."""
    said = {str(a["v"]["expr"]) for a in code} or {str(x["v"]["value"]) for n, x in syms.items() if re.match(rf"{periph}\d*\.ClockPrescaler$", n)}
    if not said:
        return f, 1
    found = {(m[1], int(m[2])) for x in said if (m := DIVIDER.search(x))}
    if len(said) != 1 or len(found) != 1:
        return None, None
    (kind, div), = found
    source = f if kind == "ASYNC" else syms.get("RCC.APBFreq_Value")
    return (source, div) if source and type(source["v"].get("value")) is int else (None, None)


# ---------------------------------------------------------------- a sampling time and its source

def sampling_vs_source(name: str, c: View, images: Any) -> Iterator[dict]:
    """An ADC channel's sampling time against the resistance the board feeds it from, by the datasheet's table of the two. A capacitor on the
    net holds the voltage while the ADC samples, and an amplifier or another chip drives it: neither is judged."""
    for image, _ in images(c):
        table = [f for f in c.shared.of.get(("limit", str(image.get("chip"))), []) if SOURCE_LIMIT.search(f["v"]["param"])
                 and CYCLES.search(str(f["v"].get("conditions"))) and st.is_quantity(f["v"].get("max")) and f["v"]["max"]["u"] == "Ohm"]
        for time in c.store.select(kind="prop", image=image["id"], held=True) if table else ():
            v = time["v"]
            if v["name"] != ACQUISITION or type(v.get("value")) is not int:
                continue
            props = {p["v"]["name"]: p for p in c.shared.props.get(v["node"], [])}
            channel, bits = value_of(props.get("reg")), value_of(props.get("zephyr,resolution"))
            wired, pin = channel_pin(c, image, v["node"], channel)
            at = c.chip_net(pin, image["part"]) if pin else None
            rows = [f for f in table if bits is None or (m := BITS.search(f["v"]["conditions"])) and int(m[1]) == bits]
            row = at_time(rows, v["value"], c.shared.props.get(v["node"].rpartition("/")[0], []))
            source = resistance_at(c, at[1], image["part"]) if at and row else None
            if source is None:
                continue
            total, parts = source
            most = st.amount(row["v"]["max"])
            cycles = CYCLES.search(row["v"]["conditions"])[1]
            sides = [side(time, f"{cycles} cycles, a source of up to {row['v']['max']['n']} Ohm", row["cites"]), side(parts[0], f"{total} Ohm source")]
            read = [time, wired, *at[:1], row, *parts]
            if most < total <= most * SLOWER:
                yield {**not_run(name, [time["a"]], "the table is for the fastest ADC clock and the one here is not held; if it holds, the two disagree",
                                 image["id"], "acquisition"), "sides": sides}
            else:
                yield evaluation(name, "acquisition", [time["a"]], sides, total > most, image["id"], read)


def channel_pin(c: View, image: Mapping[str, Any], node: str, channel: Any) -> tuple[dict | None, str | None]:
    """The chip pin of an ADC channel, by the pin group its controller takes: `adc1_in0_pa0`."""
    held = next((p for p in c.shared.props.get(node.rpartition("/")[0], []) if p["v"]["name"] == "pinctrl-0"), None)
    for ref in (held["v"].get("refs") or []) if held else []:
        if (m := CHANNEL.search(ref)) and int(m[1]) == channel:
            stem = f"pin:{str(image.get('chip')).partition(':')[2]}:P{m[2].upper()}{m[3]}"
            return held, next((p for p in c.pads_for if p == stem or p.startswith(stem + "-")), None)
    return held, None


def at_time(rows: list[dict], value: int, controller: Iterable[Mapping[str, Any]]) -> dict | None:
    """The table's row for a devicetree sampling time: the shortest for the default, the longest for the maximum, else by its place in the
    controller's own list of times."""
    rows = sorted(rows, key=lambda f: Decimal(CYCLES.search(f["v"]["conditions"])[1]))
    if not rows or value in (0, LONGEST):
        return (rows[0] if value == 0 else rows[-1]) if rows else None
    times = next((p["v"]["value"] for p in controller if p["v"]["name"] == "sampling-times"), None)
    ticks = value & LONGEST if value >> UNIT_SHIFT == TICKS else None
    return rows[times.index(ticks)] if isinstance(times, list) and len(times) == len(rows) and ticks in times else None


def resistance_at(c: View, net: str, chip_part: str) -> tuple[Decimal, list[dict]] | None:
    """What the fitted resistors from a net to rails are in parallel, where nothing else but test points is on the net."""
    parts, total = [], Decimal(0)
    for pad in c.pads_on.get(net, []):
        part, pads = c.facts.get(pad["v"]["part"]), c.pads_of.get(pad["v"]["part"], [])
        if not fitted(part) or part["a"] == chip_part or len(pads) == 1:
            continue
        r = ohms(part)
        far = next((p for p in pads if p["a"] != pad["a"]), None)
        if not r or len(pads) != 2 or not c.is_rail(far["v"].get("net")):
            return None
        parts.append(part)
        total += 1 / r
    return ((1 / total).quantize(Decimal(1)), parts) if parts else None


# ---------------------------------------------------------------- a value and its register's step

def words(text: str) -> set[str]:
    return {SAME_WORD.get(w, w) for w in re.split(r"[^a-z0-9]+", text.lower()) if w}


def value_vs_step(name: str, c: View, images: Any, devices: Any) -> Iterator[dict]:
    """A devicetree value a register cannot hold: no whole number of the steps the datasheet gives for that setting, counted from zero or
    from the setting's lowest value. The setting is the one whose every word the property's name has."""
    for image, _ in images(c):
        for dev, part, rep in devices(c, image):
            steps = [(f, words(f["v"]["param"].partition("(")[0]) - STEP_WORDS) for f in c.documents("limit", part)
                     if STEP.search(f["v"]["param"]) and not MEASURED.search(f["v"]["param"]) and st.is_quantity(f["v"].get("typ"))]
            for prop in c.shared.props.get("node:" + dev["a"].partition(":")[2], []) if steps else ():
                q, mine = prop["v"].get("quantity"), words(prop["v"]["name"]) - UNIT_WORDS
                fits = [(f, w) for f, w in steps if st.is_quantity(q) and st.amount(q) > 0 and f["v"]["typ"]["u"] == q["u"] and len(w) > 1 and w <= mine]
                best = max((len(w) for _, w in fits), default=0)
                rows = [f for f, w in fits if len(w) == best]
                if not rows or len({frozenset(w) for f, w in fits if len(w) == best}) > 1:
                    continue
                stems = {f["a"].rpartition(".")[0] for f in rows}
                floors = [f["v"]["min"] for f in c.documents("limit", part) if f["a"].rpartition(".")[0] in stems and st.is_quantity(f["v"].get("min"))
                          and f["v"]["min"]["u"] == q["u"]]
                held = any((st.amount(q) - low) % st.amount(f["v"]["typ"]) == 0 for f in rows for low in [Decimal(0), *map(st.amount, floors)])
                yield evaluation(name, "step", [prop["a"]], [side(prop, q), side(rows[0], {"step": rows[0]["v"]["typ"]})], not held, image["id"],
                                 [prop, dev, rep, part, *rows])


# ---------------------------------------------------------------- two places of one build

def comment_vs_level(name: str, c: View, images: Any) -> Iterator[dict]:
    """A comment that ends in the level a line gives a pin, on a line that writes the other one."""
    for image, _ in images(c):
        lines: dict[tuple[str, int], list[tuple[dict, str]]] = {}
        for f in c.store.select(kind="regop", image=image["id"], held=True):
            m = SET_FIELD.search(str(f["v"].get("field") or ""))
            if m and f["v"]["on"].endswith("BSRR") and f["v"]["op"] == "write":
                written(lines, f, "high" if m[1] == "BS" else "low")
        for f in c.store.select(kind="call", image=image["id"], held=True):
            args = [str(x) for x in f["v"].get("args") or []]
            level = WRITES.get(f["v"]["callee"]) or (WRITTEN.get(args[-1]) if args and f["v"]["callee"] == "HAL_GPIO_WritePin" else None)
            if level:
                written(lines, f, level)
        for r in c.store.select(kind="remark", image=image["id"], held=True) if lines else ():
            m = LEVEL_SAID.search(r["v"]["text"])
            on = next((x for cite in r["cites"] if cite.get("line") and (x := lines.get((cite["src"], cite["line"])))), []) if m else []
            if len(on) == 1:
                (f, level), says = on[0], {"0": "low", "1": "high"}.get(m[1], m[1].lower())
                yield evaluation(name, "level", [r["a"]], [side(r, r["v"]["text"]), side(f, f"drives it {level}: {f['v'].get('expr') or f['v']['callee']}")],
                                 says != level, image["id"], [r, f])


def written(lines: dict, f: dict, level: str) -> None:
    for cite in f["cites"]:
        if cite.get("line"):
            lines.setdefault((cite["src"], cite["line"]), []).append((f, level))


def placed_and_discarded(name: str, c: View, images: Any) -> Iterator[dict]:
    """An object the source puts in a section of its own, which it does for a fixed place in memory, and the linker threw away: nothing the
    linker follows refers to it, so whatever the code does with that place, the object is not there."""
    for image, _ in images(c):
        for f in c.store.select(kind="symb", image=image["id"], held=True):
            v, section = f["v"], str(f["v"].get("section") or "")
            if v["type"] != "object" or not section or DEFAULT_SECTION.match(section) or v["name"] in section:
                continue
            gone = v.get("linked") is False
            out = c.store.get(f"link:{image['id'].partition(':')[2]}:{section}", c.config)
            other = side(out, out["v"]["state"]) if out and not gone else absent_side("link", {"searched": [x["src"] for x in f["cites"]], "of": section})
            if gone or out:
                e = evaluation(name, "linked", [f["a"]], [side(f, f"placed in {section}" + (f", {v['size']} B" if v.get("size") else "")), other], gone, image["id"], [f, *([out] if out and not gone else [])])
                yield {**e, "reason": "the linker discarded it: code that uses or protects its address works on memory that does not hold it"} if gone else e


# ---------------------------------------------------------------- a supply pin with no supply

def supply_unconnected(name: str, c: View) -> Iterator[dict]:
    """A supply or ground pad of a chip on a net, not itself a ground, where nothing but test points and unfitted parts is. One
    the sheet leaves without a net is `pin-not-connected`'s."""
    for part in sorted((f for f in c.facts.values() if f["kind"] == "part" and fitted(f) and len(c.pads_of.get(f["a"], [])) > 4), key=lambda f: f["a"]):
        for pad in c.pads_of[part["a"]]:
            own = str(pad["v"].get("name") or "").upper()
            net = pad["v"].get("net")
            if not SUPPLY_NAME.match(own) or not net or c.is_ground(net):
                continue
            reach = c.reach(net) if not c.is_rail(net) or not c.net(net)["v"].get("role") else None
            on = [p for p in (reach.pads if reach else c.pads_on.get(net, [])) if p["a"] != pad["a"]]
            others = [p for p in on if fitted(c.facts.get(p["v"]["part"])) and len(c.pads_of[p["v"]["part"]]) > 1]
            if others or c.contacts.get(pad["a"]):
                continue
            searched = c.board_search([net])
            if searched is None:
                yield not_run(name, [pad["a"]], "nothing says every pad of the board was read", None, "supply")
                continue
            record = c.record(pad)
            seen = ", ".join(sorted({p["v"]["part"].rpartition(":")[2] for p in on})) or "nothing"
            yield {**evaluation(name, "supply", [pad["a"]], [side(pad, f"supply pin {own} reaches {seen}"), absent_side("part", {"searched": searched, "of": net})],
                                True, None, [pad, part, *on, *([record] if record else [])]),
                   "reason": "no supply, capacitor or connector is on it: read whether the datasheet lets the pin float"}
