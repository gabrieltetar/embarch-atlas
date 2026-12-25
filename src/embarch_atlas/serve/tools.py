from __future__ import annotations

from typing import Any

OFFSET = {"type": "integer", "description": "Rows to skip, from the last answer's `more:` line.", "default": 0}
IMAGE = {"type": "string", "description": "One image's id (img:<name>) where the state holds several; left out, every image."}
BOARD = {"type": "string", "description": "One board's id; left out, every board."}
NAMES = {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}

INSTRUCTIONS = (
    "This server holds this firmware project's fact store: schematic parts, pads and nets, the MCU's pins and registers, "
    "document facts, and what the built image's devicetree, configuration and code set. Each row is "
    "address | value | cite | prov | fresh: cite the address; the weakest prov is the answer's label and fresh its freshness. "
    "An answer resting on more than these rows is llm-unverified. `end: answered` means the rows answer the call, "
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
    {"name": "part",
     "description": "Schematic parts by reference: value, part number, fitted or not, and each pad with its net. `refs` takes a list or a "
                    "range; the part's datasheet type and its pin functions are joined when the documents hold them.",
     "inputSchema": schema({"refs": {**NAMES, "description": "References such as R14, a list, or a range such as R10-R14."},
                            "board": BOARD, "offset": OFFSET}, ["refs"])},
    {"name": "net",
     "description": "A net, a pattern of net names, or a part pin (`U7-3`): every pad on it, across board-to-board connectors, to the MCU "
                    "pin and what the image makes of that pin.",
     "inputSchema": schema({"net": {"type": "string", "description": "A net name, a glob such as *_EN, or a part pin such as U7-3."},
                            "board": BOARD, "image": IMAGE, "offset": OFFSET}, ["net"])},
    {"name": "pin",
     "description": "An MCU pin or the signal on it: its pad and net, the far-end parts, its chip-use lines (function, direction, pull, "
                    "level) and the property, macro or call that set each.",
     "inputSchema": schema({"pin": {"type": "string", "description": "A pin name such as PA0, or a signal such as I2C1_SCL."},
                            "image": IMAGE, "offset": OFFSET}, ["pin"])},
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
    {"name": "register",
     "description": "A register of the MCU (`RCC.APBENR1`) or of a part (`<type> <register>`): address, reset value, fields with their "
                    "enumerated values, and the image's writes to it.",
     "inputSchema": schema({"name": {"type": "string", "description": "PERIPH.REG, PERIPH.REG.FIELD, a peripheral, or a part type and register."},
                            "image": IMAGE, "offset": OFFSET}, ["name"])},
    {"name": "doc",
     "description": "What a document says about a part type or the product: limits, timings, pin functions, straps, quirks, standard and "
                    "product requirements, ranked against `query`, each with its page. `kind` narrows.",
     "inputSchema": schema({"part": {"type": "string", "description": "A part number, a reference, a chip, a standard, or product."},
                            "query": {"type": "string", "description": "Words to rank by, or p<N> for one page."},
                            "kind": {"type": "string", "enum": ["limit", "timing", "tpin", "strap", "quirk", "treg", "formula", "says",
                                                                "trait", "std", "req", "note"],
                                     "description": "One kind of fact."},
                            "offset": OFFSET}, ["part"])},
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
    {"name": "query",
     "description": "Read-only SQL over `facts(a, kind, plane, status, prov, v, cites, image)`, `findings` and `edges(src, predicate, dst)`. "
                    "For a join or a count no lookup gives.",
     "inputSchema": schema({"sql": {"type": "string", "description": "One SELECT; v and cites are JSON text."},
                            "offset": OFFSET}, ["sql"])},
]

NAMES_ALL = [d["name"] for d in DEFINITIONS]

SWITCHES = ("claim", "ambig", "absent", "byhand", "stamp", "codelast")
HOLDS = INSTRUCTIONS.split(" Each row is ")[0]
ENDS = ("`end: answered` means the rows answer the call, `in part` names the hop that failed, `not covered` means the store does not "
        "hold it.")
ROW_LABEL = ("Each row is address | value | cite | prov | fresh: cite the address; the weakest prov is the answer's label and fresh its "
             "freshness. An answer resting on more than these rows is llm-unverified.")
CLAIM_LABEL = ("Each row is address | value | cite | prov | fresh: cite the address; fresh is its freshness. The footer counts the "
               "printed rows' prov (`rows:`) and gives the weakest prov of a walk the server ran (`walk:`). An answer takes a trusted "
               "label, the weakest prov of what it cites, only when every claim in it is a printed row or a printed walk; a join "
               "across calls, a value read from a file and what a part type is known to do are llm-unverified, and so is an answer "
               "that rests on one.")
BY_HAND = "A fact read with Bash, Grep or Read is llm-unverified unless a row states it; cite the row."
STAMP_LABEL = ("Each row is address | value | cite | prov | fresh: cite the address; fresh is its freshness. When the answer is "
               "written, call `label` with every address it cites: the answer's label is that lookup's reply.")
LABEL = {"name": "label",
         "description": "The answer's label, from the addresses it cites. Give every address the answer cites, once it is written. When "
                        "each is an address a reply printed in this session, as a row or as a hop of a walk line, the reply is the "
                        "weakest stored label among them (a row's is its prov; an address printed only as a hop takes the weakest "
                        "prov of its walk's rows); "
                        "otherwise it is llm-unverified and names each cite no reply printed.",
         "inputSchema": schema({"cites": {"type": "array", "items": {"type": "string"},
                                          "description": "Every address the answer cites, as printed (kind:id)."}}, ["cites"])}
CODE_ROWS = (" A write row is `#<order> <register> <op> <value>` with the register and field it writes (op: set, clear, modify, "
             "write or toggle), or `#<order> <target> = <value>` for an assignment; when a later write to the same register field or "
             "struct member falls past the page, it is printed after the first. A guard row is `#<order> if (<condition>) <then> <value>`: what "
             "runs when the condition holds, a return with its value or a call.")
BOARD_OF_NAME = {"type": "string", "description": "One board's id, for a name that more than one board holds."}


def label_sentence(switches: frozenset) -> str:
    if "stamp" in switches:
        return STAMP_LABEL
    return CLAIM_LABEL if "claim" in switches else ROW_LABEL


def instructions(switches: frozenset = frozenset()) -> str:
    if not {"claim", "byhand", "stamp"} & set(switches):
        return INSTRUCTIONS
    parts = [HOLDS, label_sentence(switches)]
    if "byhand" in switches:
        parts.append(BY_HAND)
    return " ".join(parts + [ENDS])


def definitions(switches: frozenset = frozenset()) -> list[dict]:
    if not {"ambig", "stamp", "codelast"} & set(switches):
        return DEFINITIONS
    out = []
    for d in DEFINITIONS:
        if d["name"] == "code" and "codelast" in switches:
            d = {**d, "description": d["description"] + CODE_ROWS}
        if d["name"] == "about" and "ambig" in switches:
            props = dict(d["inputSchema"]["properties"])
            props = {**{k: v for k, v in props.items() if k not in ("image", "offset")}, "board": BOARD_OF_NAME,
                     **{k: props[k] for k in ("image", "offset")}}
            d = {**d, "inputSchema": {**d["inputSchema"], "properties": props}}
        out.append(d)
    return out + ([LABEL] if "stamp" in switches else [])
