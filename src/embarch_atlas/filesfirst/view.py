from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Iterable, Mapping

from ..factstore import store as st

HARDWARE_PLANES = ("silicon", "board", "knowledge", "product")
STATEMENTS = ("assign", "regop", "call", "guard", "remark")
SPLIT = re.compile(r"[:#>]")


def segments(address: str) -> list[str]:
    return SPLIT.split(address.partition(":")[2])


def parts(address: str) -> list[str]:
    return address.split(":")


def is_address(value: Any) -> bool:
    return isinstance(value, str) and ":" in value and value.partition(":")[0] in st.contract()["kinds"]


def label_of(store: st.Store) -> str:
    state = store.manifest.get("state") or {}
    return str(state.get("label") or state.get("id") or "unlabelled")


class View:
    def __init__(self, stores: Iterable[st.Store]):
        self.stores = list(stores)
        if not self.stores:
            raise ValueError("a view needs at least one store")
        self.primary = self.stores[0]
        self.label = label_of(self.primary)
        self.state_id = str((self.primary.manifest.get("state") or {}).get("id") or "")
        images: dict[str, dict] = {}
        for s in self.stores:
            for i in s.manifest.get("images") or []:
                images.setdefault(i["id"], i)
        self.images = [images[k] for k in sorted(images)]
        hardware = self.primary.manifest.get("hardware") or []
        built = [i for i in self.images if (i.get("pairing") or {}).get("default")]
        self.config = built[0]["pairing"]["default"] if built else (hardware[0]["id"] if hardware else None)
        self.configs = [c["id"] for c in hardware]
        self.sources: dict[str, dict] = {}
        for s in self.stores:
            for sid, row in s.sources.items():
                self.sources.setdefault(sid, row)
        seen: set[str] = set()
        self.facts: list[dict] = []
        for s in self.stores:
            for f in s.facts:
                if f.get("plane") in HARDWARE_PLANES and s is not self.primary:
                    continue
                if not s.visible(f, None, self.config):
                    continue
                key = st.fact_key(f)
                if key not in seen:
                    seen.add(key)
                    self.facts.append(f)
        self.facts.sort(key=st.fact_key)
        found: dict[str, dict] = {}
        for s in self.stores:
            for f in s.findings:
                if self.config is None or f.get("config") in (None, self.config):
                    found.setdefault(f["key"], f)
        self.findings = [found[k] for k in sorted(found)]
        cover: dict[tuple, dict] = {}
        for s in self.stores:
            for row in s.manifest.get("coverage") or []:
                cover.setdefault((row["kind"], row["of"]), row)
        self.coverage = [cover[k] for k in sorted(cover)]
        self._index()

    def _index(self) -> None:
        self.by_address: dict[str, dict] = {}
        self.by_kind: dict[str, list[dict]] = defaultdict(list)
        self.pads_of_part: dict[str, list[dict]] = defaultdict(list)
        self.pads_on_net: dict[str, list[dict]] = defaultdict(list)
        self.pads_at_pin: dict[str, list[dict]] = defaultdict(list)
        self.mates_of_pad: dict[str, list[dict]] = defaultdict(list)
        self.uses_of: dict[str, list[dict]] = defaultdict(list)
        self.props_of: dict[str, list[dict]] = defaultdict(list)
        self.children_of: dict[str, list[dict]] = defaultdict(list)
        self.devs_on_bus: dict[str, list[dict]] = defaultdict(list)
        self.regs_of: dict[str, list[dict]] = defaultdict(list)
        self.fields_of: dict[str, list[dict]] = defaultdict(list)
        self.gates_of: dict[str, list[dict]] = defaultdict(list)
        self.irqs_of: dict[str, list[dict]] = defaultdict(list)
        self.pinfn_of_pin: dict[str, list[dict]] = defaultdict(list)
        self.pinfn_of_periph: dict[str, list[dict]] = defaultdict(list)
        self.code_in: dict[str, list[dict]] = defaultdict(list)
        self.regops_on: dict[str, list[dict]] = defaultdict(list)
        self.parts_of_type: dict[str, list[dict]] = defaultdict(list)
        self.notes_about: dict[str, list[dict]] = defaultdict(list)
        self.symb_named: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.refs_to: dict[str, list[dict]] = defaultdict(list)
        self.tpin_at: dict[tuple[str, str], dict] = {}
        self.node_at: dict[str, list[dict]] = defaultdict(list)
        for f in self.facts:
            a, k, v = f["a"], f["kind"], f.get("v") or {}
            self.by_address.setdefault(a, f)
            self.by_kind[k].append(f)
            if k == "pad":
                self.pads_of_part[str(v.get("part"))].append(f)
                if v.get("net"):
                    self.pads_on_net[v["net"]].append(f)
                if v.get("chip_pin"):
                    self.pads_at_pin[v["chip_pin"]].append(f)
            elif k == "mate":
                self.mates_of_pad[str(v.get("pad"))].append(f)
                self.mates_of_pad[str(v.get("to"))].append(f)
            elif k == "use" and v.get("subject"):
                self.uses_of[v["subject"]].append(f)
            elif k == "prop":
                self.props_of[str(v.get("node"))].append(f)
                for r in v.get("refs") or []:
                    self.refs_to[r].append(f)
            elif k == "node":
                if v.get("parent"):
                    self.children_of[v["parent"]].append(f)
                unit = str(v.get("path") or "").rpartition("@")[2]
                if "@" in str(v.get("path") or "") and re.fullmatch(r"[0-9a-fA-F]+", unit):
                    self.node_at[unit.lower().lstrip("0") or "0"].append(f)
            elif k == "tpin":
                for n in v.get("numbers") or []:
                    self.tpin_at.setdefault((str(v.get("of")), str(n)), f)
            elif k == "dev" and v.get("bus"):
                self.devs_on_bus[v["bus"]].append(f)
            elif k == "reg":
                self.regs_of[str(v.get("periph"))].append(f)
            elif k == "field":
                self.fields_of[str(v.get("reg"))].append(f)
            elif k == "gate":
                self.gates_of[str(v.get("periph"))].append(f)
            elif k == "irq":
                for p in v.get("periphs") or []:
                    self.irqs_of[p].append(f)
            elif k == "pinfn":
                self.pinfn_of_pin[str(v.get("pin"))].append(f)
                if v.get("periph"):
                    self.pinfn_of_periph[v["periph"]].append(f)
            elif k in STATEMENTS:
                owner = v.get("caller") if k == "call" else v.get("in")
                if owner:
                    self.code_in[owner].append(f)
                if k == "regop":
                    for key in ("periph", "reg", "field"):
                        if v.get(key):
                            self.regops_on[v[key]].append(f)
            elif k == "part" and v.get("type"):
                self.parts_of_type[v["type"]].append(f)
            elif k == "note":
                for x in v.get("about") or []:
                    self.notes_about[x].append(f)
            elif k == "symb":
                self.symb_named[(parts(a)[1], str(v.get("name")))].append(f)
        for rows in self.code_in.values():
            rows.sort(key=lambda f: (f["v"].get("seq") if isinstance(f["v"].get("seq"), int) else 1 << 30, f["a"]))

    def nodes_at(self, base: Any) -> list[dict]:
        text = str(base or "").lower()
        if not text.startswith("0x"):
            return []
        return self.node_at.get(text[2:].lstrip("0") or "0", [])

    def get(self, address: str) -> dict | None:
        return self.by_address.get(address)

    def kind(self, kind: str) -> list[dict]:
        return self.by_kind.get(kind, [])

    def image_name(self, image_id: str | None) -> str | None:
        return image_id.partition(":")[2] if image_id else None

    def source(self, sid: str) -> Mapping[str, Any]:
        return self.sources.get(sid) or {}
