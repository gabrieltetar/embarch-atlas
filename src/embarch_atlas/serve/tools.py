"""The six lookups as the agent sees them. Every byte here is paid on every turn: `tests/test_serve_budget.py` holds the size."""
from __future__ import annotations

from typing import Any

OFFSET = {"type": "integer", "description": "Rows to skip, from the last answer's `more:` line.", "default": 0}
IMAGE = {"type": "string", "description": "One image's id (img:<name>) where the state holds several; left out, every image."}
BOARD = {"type": "string", "description": "One board's id; left out, every board."}
NAMES = {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}

INSTRUCTIONS = (
    "This server holds this firmware project's fact store: schematic parts, pads and nets, the MCU's pins and registers, "
    "document facts, and what the built image's devicetree, configuration and code set. Each row is "
    "address | value | cite | prov | fresh: cite the address; prov is how it is known. "
    "For a fact read with Bash, Grep or Read, cite the row that states it. `end: answered` means the rows answer the call, "
    "`in part` names the hop that failed, `not covered` means the store does not hold it."
)


def schema(props: dict[str, Any], required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


DEFINITIONS: list[dict] = [
    {"name": "about",
     "description": "Anything by name: a part reference, a net, an MCU pin, a devicetree node or label, a config symbol, a C symbol, a register "
                    "or a part number, with its facts, its relations and its default walk. `via` names another walk from it: `signal`, "
                    "`power`, `clock`, `irq`, `bus`.",
     "inputSchema": schema({"thing": {"type": "string", "description": "A name or an address (kind:id)."},
                            "via": {"type": "string", "enum": ["signal", "power", "clock", "irq", "bus"],
                                    "description": "The walk to run from the thing."},
                            "image": IMAGE, "offset": OFFSET}, ["thing"])},
    {"name": "net",
     "description": "A net, a pattern of net names, or a part pin (`U7-3`): every pad on it, across board-to-board connectors, to the MCU "
                    "pin and what the image makes of that pin.",
     "inputSchema": schema({"net": {"type": "string", "description": "A net name, a glob such as *_EN, or a part pin such as U7-3."},
                            "board": BOARD, "image": IMAGE, "offset": OFFSET}, ["net"])},
    {"name": "fw",
     "description": "What the image's configuration says: a devicetree node or property, a config symbol, a device, a project's pin idiom, "
                    "or a peripheral's chip use (clock, gate, interrupt, pins). `name` takes a list.",
     "inputSchema": schema({"name": {**NAMES, "description": "A node path or label, a compatible, a config symbol, or a peripheral."},
                            "image": IMAGE, "offset": OFFSET}, ["name"])},
    {"name": "code",
     "description": "A C symbol as the build compiled it: its unit and section, a constant's value, and inside a function its register "
                    "writes, calls, assignments and guarded returns in order.",
     "inputSchema": schema({"symbol": {"type": "string", "description": "A function, variable, macro constant or source path."},
                            "image": IMAGE, "offset": OFFSET}, ["symbol"])},
    {"name": "search",
     "description": "Words or a regex over every fact's names and text, in every plane: one line a hit with its address. The door when no "
                    "name is known.",
     "inputSchema": schema({"text": {"type": "string", "description": "Words or a regex, case-insensitive."},
                            "plane": {"type": "string", "enum": ["silicon", "board", "binding", "code", "product", "knowledge"],
                                      "description": "One plane."},
                            "image": IMAGE, "offset": OFFSET}, ["text"])},
    {"name": "findings",
     "description": "The mismatch ledger for the image and configuration: raised, fixed and not-run rules, each with its two sides and their "
                    "cites. `scope` is a part, a net, a node or a rule.",
     "inputSchema": schema({"scope": {"type": "string", "description": "A part, net, node, rule or word; left out, every finding."},
                            "image": IMAGE, "offset": OFFSET}, [])},
]
