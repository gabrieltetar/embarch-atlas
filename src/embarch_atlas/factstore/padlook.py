"""The second look at a disputed pad: the PDF's embedded netlist and the drawing name different nets for it.

Such a pad is `proposed`. A verdict in the second look's own file, `cache/llm/sl-<key>.json`, makes it `llm-verified` when it
read the pad's net off the sheet and named the net the netlist holds. The key covers the drawing's bytes and what the netlist
says of that pad and its nets, so a change of either leaves the verdict behind.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator, Mapping

from .. import boardfiles, hw
from . import store as st

KEY = "second-look-pad/1"
READER = "second-look"
KIND = "pad"


def is_disputed(pin: Mapping[str, Any], netlist: Mapping[str, Any]) -> bool:
    """A netlist from a translator that did not yet single out the disputed pads says only `disagree`: each such pad may be one."""
    if pin.get("disputed") or pin.get("outline_net"):
        return True
    return pin.get("crosscheck") == "disagree" and not singles_out(netlist)


def singles_out(netlist: Mapping[str, Any]) -> bool:
    return "pins_disputed" in ((netlist.get("counts") or {}).get("geometry") or {})


def pad_id(label: str, rev: str, ref: str, number: str) -> str:
    return f"sch:{label}@{rev}:{KIND}:{ref}-{number}"


def pad_key(netlist: Mapping[str, Any], label: str, rev: str, ref: str, number: str) -> str:
    pin = netlist["components"][ref]["pins"][number]
    nets = {n: sorted((netlist["nets"].get(n) or {}).get("pins") or []) for n in (pin.get("net"), pin.get("outline_net")) if n}
    return st.digest(st.canon([KEY, (netlist.get("source") or {}).get("sha256"), label, rev, f"{ref}-{number}", pin.get("net"),
                               pin.get("outline_net"), nets]))


def path_of(key: str) -> str:
    return f"cache/llm/sl-{key}.json"


def verdict(atlas: Path, netlist: Mapping[str, Any], label: str, rev: str, ref: str, number: str) -> tuple[dict | None, str]:
    """(the verdict that confirms the pad's net, "") or (None, why the pad stays proposed)."""
    from .hwimport import read_json
    key = pad_key(netlist, label, rev, ref, number)
    path = Path(atlas) / path_of(key)
    if not path.is_file():
        return None, "no second look at this drawing and netlist"
    row, comp = read_json(path), netlist["components"][ref]
    if (row.get("id"), row.get("key"), row.get("kind"), row.get("reader")) != (pad_id(label, rev, ref, number), key, KIND, READER):
        return None, "the verdict is not a second look at this pad"
    if row.get("verdict") != "confirmed":
        return None, f"the second look says {row.get('verdict')}"
    if str(row.get("value") or "").strip() != comp["pins"][number].get("net"):
        return None, "the second look read another net than the netlist holds"
    pages = row["p"] if isinstance(row.get("p"), list) else [row.get("p")]
    if not pages or not all(type(p) is int and p in (comp.get("pages") or []) for p in pages):
        return None, "the verdict names no page the part is drawn on"
    return {"path": path_of(key), "pages": sorted(set(pages))}, ""


def unsettled(atlas: Path) -> Iterator[tuple[str, str, dict, str, str]]:
    """(board, revision, netlist, part, pad) of each disputed pad no verdict settles, a board's latest revision last."""
    for label in boardfiles.labels(atlas):
        for rev in boardfiles.revisions(atlas, label):
            if not boardfiles.file(atlas, label, "netlist.json", rev).is_file():
                continue
            netlist, _ = hw.base_board(atlas, label, rev)
            for ref, comp in sorted(netlist["components"].items()):
                for number, pin in sorted((comp.get("pins") or {}).items()):
                    if is_disputed(pin, netlist) and not verdict(atlas, netlist, label, rev, ref, number)[0]:
                        yield label, rev, netlist, ref, number


def disputed_pads(atlas: Path) -> list[dict]:
    """A row of the second-look queue for each disputed pad no verdict settles. `ask` never says which nets are in question."""
    out = []
    for label, rev, netlist, ref, number in unsettled(atlas):
        comp = netlist["components"][ref]
        named = f" ({comp['pins'][number]['name']})" if comp["pins"][number].get("name") else ""
        out.append({"id": pad_id(label, rev, ref, number), "doc": f"sch:{label}", "kind": KIND, "p": list(comp.get("pages") or []),
                    "pdf": (netlist.get("source") or {}).get("file"), "src": "figure",
                    "why": ["the PDF's netlist and its drawing disagree on this pad's net"],
                    "ask": f"follow the wire drawn from pin {number}{named} of {ref}: the name of the net it is on, as printed",
                    "key": pad_key(netlist, label, rev, ref, number)})
    return out
