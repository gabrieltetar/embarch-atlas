"""The six lookups as the agent sees them. Every byte here is paid on every turn: `tests/test_serve_budget.py` holds the size. What a reply
says itself is not said here: its `more:` line names `offset`, its `images:` line names `image`."""
from __future__ import annotations

from typing import Any

TEXT = {"type": "string"}
OFFSET = {"type": "integer"}
NAMES = {"anyOf": [TEXT, {"type": "array", "items": TEXT}]}

INSTRUCTIONS = (
    "Ask here before you grep or read, firmware source included: schematic, chip, documents, and what each image configures. "
    "A row is address | value | cite | prov | fresh: cite the address of each row that states your answer, also one read by hand; "
    "prov is how it is known. `in part` names the hop that failed, `not covered`: the store does not hold it. "
    "What one board does or measures, no document's limit or typical value answers: say unknown unless measured, "
    "then the limit."
)


def schema(props: dict[str, Any], *required: str) -> dict:
    return {"type": "object", "properties": {**props, "image": TEXT, "offset": OFFSET}, "required": list(required)}


DEFINITIONS: list[dict] = [
    {"name": "about",
     "description": "Anything by name or address: a part (U7), net, MCU pin, devicetree node, config or C symbol, register, part number. Its facts, "
                    "relations and default walk; `via` picks another walk. `image` limits any lookup to one image.",
     "inputSchema": schema({"thing": TEXT, "via": {"type": "string", "enum": ["signal", "power", "clock", "irq", "bus"]}}, "thing")},
    {"name": "net",
     "description": "A net, a glob (*_EN) or a part pin (U7-3): every pad on it, across board connectors, to the MCU pin and the image's use of it.",
     "inputSchema": schema({"net": TEXT, "board": TEXT}, "net")},
    {"name": "fw",
     "description": "What the image configures: a devicetree node, label or compatible, a config symbol, or a peripheral's clock, interrupt and pins.",
     "inputSchema": schema({"name": NAMES}, "name")},
    {"name": "code",
     "description": "A function, variable, constant or source path as compiled: a constant's value; a function's register writes, calls, "
                    "assignments and guarded returns in order.",
     "inputSchema": schema({"symbol": TEXT}, "symbol")},
    {"name": "search",
     "description": "Words or a regex over every fact, datasheet limits included: one line a hit. For when no name is known.",
     "inputSchema": schema({"text": TEXT, "plane": {"type": "string", "enum": ["silicon", "board", "binding", "code", "product", "knowledge"]}},
                           "text")},
    {"name": "findings",
     "description": "Where design, schematic and firmware disagree: each finding with its two cited sides. `scope` is a part, net, node or rule.",
     "inputSchema": schema({"scope": TEXT})},
]
