"""What the ordered board lacks and the rest of the design counts on: the list a board is bought from against the wiring and the firmware.

`ordered.py` says a part is drawn and the order leaves it out. That alone reads as a variant's choice; what makes it a fault is who relied
on the part: firmware that drives it, or an input it alone held at a level.
"""
from __future__ import annotations

from typing import Any, Iterator, Mapping

from . import ordered
from . import store as st
from .circuit import View, fitted
from .evaluation import evaluation, side

ACTIVE = 3                  # pads a part has at least that is more than a passive or a test point
CONTROL = ("initial-level", "direction", "function")        # what the firmware makes of a pin, the most telling first


def left_off(c: View) -> dict[str, tuple[dict, dict]]:
    """Each part the sheet fits and the list the board is ordered from marks as not fitted, with that line. A part a rework took off, or
    whose fitting an engineer declared, is no fault of the order."""
    out = {}
    for f in c.store.select(kind="bom", config=c.config, held=True):
        if f["a"].endswith(ordered.ORDERED) and not fitted(f):
            part = c.facts.get("part:" + ordered.tail(f["a"]).removesuffix(ordered.ORDERED))
            if fitted(part) and "fitted" not in (part["v"].get("replaced") or {}):
                out[part["a"]] = (part, f)
    return out


def is_capacitor(part: Mapping[str, Any]) -> bool:
    value = part["v"].get("value")
    return st.is_quantity(value) and value["u"] == "F"


def set_up(uses: Mapping[tuple[str, str], dict], pin: str) -> dict | None:
    """The most telling line of a pin the firmware makes something of. One left with neither an input nor an output is parked, not used."""
    held = [u for s in CONTROL if (u := uses.get((pin, s))) and u["status"] == "held"]
    return held[0] if held and not any(u["v"]["setting"] == "direction" and u["v"].get("value") == "none" for u in held) else None


def firmware_vs_ordered(name: str, c: View, images: Any, devices: Any) -> Iterator[dict]:
    """A part the order leaves out, on a pin the firmware sets up for nothing else, or that a device of the firmware represents. A pin that
    also reaches a part the order fits, as a bus does, has a use of its own."""
    off = {a: x for a, x in left_off(c).items() if len(c.pads_of.get(a, [])) >= ACTIVE}
    for image, uses in images(c) if off else ():
        named = {part["a"]: (dev, rep) for dev, part, rep in devices(c, image)}
        for address, (part, line) in sorted(off.items()):
            if address in named:
                dev, rep = named[address]
                yield evaluation(name, "fitted", [address], [side(dev, dev["v"].get("driver") or dev["a"]), side(line, "not fitted")], True, image["id"],
                                 [dev, rep, part, line])
                continue
            for pad in c.pads_of[address]:
                net = pad["v"].get("net")
                reach = c.reach(net) if net and not c.is_rail(net) else None
                pins = [p for p in reach.pads if p["v"]["part"] == image["part"] and p["v"].get("chip_pin")] if reach else []
                others = {p["v"]["part"] for p in reach.pads if len(c.pads_of[p["v"]["part"]]) >= ACTIVE} - {address, image["part"], *off} if reach else set()
                use, at = next(((u, p) for p in pins for u in [set_up(uses, p["v"]["chip_pin"])] if u), (None, None))
                if use and not others:
                    says = f"{at['v']['chip_pin'].rpartition(':')[2]} ({c.net(net)['v']['name']}) {use['v']['setting']} {use['v'].get('value')}"
                    yield {**evaluation(name, "fitted", [address], [side(use, says), side(line, "not fitted")], True, image["id"],
                                        [use, at, pad, part, line, *reach.through]),
                           "reason": f"the firmware sets up a pin for {ordered.tail(ordered.tail(address))} alone, and the board is ordered without it"}
                    break


def ordered_leaves_open(name: str, c: View) -> Iterator[dict]:
    """A pad whose only tie to a rail is a part the order leaves out: drawn at a level, built floating. The pad of the MCU is left to the
    firmware, and an output or a pad the sheet marks unconnected needs no tie."""
    off = left_off(c)
    for address, (part, line) in sorted(off.items()):
        pads = c.pads_of.get(address, [])
        for near, far in ((pads[0], pads[1]), (pads[1], pads[0])) if len(pads) == 2 and not is_capacitor(part) else ():
            net = near["v"].get("net")
            if not net or c.is_rail(net) or not c.is_rail(far["v"].get("net")):
                continue
            there = {p["a"]: p for p in c.pads_on.get(net, []) if p["v"]["part"] not in off and len(c.pads_of[p["v"]["part"]]) > 1
                     and fitted(c.facts.get(p["v"]["part"])) and not is_capacitor(c.facts[p["v"]["part"]])}
            pad = next(iter(there.values())) if len(there) == 1 else None
            record = c.record(pad) if pad else None
            if pad is None or c.contacts.get(pad["a"]) or len(c.pads_of[pad["v"]["part"]]) <= ACTIVE or pad["v"].get("chip_pin") \
                    or record and record["v"].get("direction") == "out":
                continue
            level = "low" if c.is_ground(far["v"]["net"]) else "high"
            ref, what = ordered.tail(ordered.tail(address)), pad["v"].get("name") or pad["v"]["number"]
            yield {**evaluation(name, "tie", [pad["a"]], [side(pad, f"tied {level} by {ref} alone"), side(line, "not fitted")], True, None,
                                [pad, near, far, part, line, *([record] if record else []), *c.supply_facts(far["v"]["net"])]),
                   "reason": f"as ordered {what} is left open: read in its datasheet what the pin selects and whether it may float"}
