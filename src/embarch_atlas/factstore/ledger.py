from __future__ import annotations

import hashlib
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from . import store as st
from . import vocab


def file_hash(path: Path) -> str | None:
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def code_hash(*paths: Path) -> str:
    return st.digest(b"".join(Path(p).read_bytes() for p in paths))


class Ledger:
    def __init__(self, by: str = "embarch_atlas.factstore.readers", phase: str = "build"):
        self.phase = phase
        self.sources: dict[str, dict] = {}
        self.facts: dict[str, dict] = {}
        self.coverage: dict[tuple[str, str], dict] = {}
        self.readers: dict[str, dict] = {}
        self.cost: dict[str, Any] = {"by": by, "build": {}, phase: {}}
        self.outputs: dict[str, dict] = {}
        self.unhomed: dict[tuple[str, str, str], dict] = {}
        self.hashes: list[dict] = []
        self.records: dict[tuple[str, str], int] = {}
        self.refused: list[dict] = []
        self.withheld: list[dict] = []
        self.account: list[dict] = []           # what the hardware import held where, or left and why

    def source(self, row: Mapping[str, Any]) -> str:
        row = {k: v for k, v in row.items() if v is not None}
        held = self.sources.get(row["id"])
        if held is not None and held != row:
            raise ValueError(f"source {row['id']} is registered twice with different rows")
        self.sources[row["id"]] = row
        return row["id"]

    def set_source(self, sid: str, role: str, members: Iterable[str], roots: Iterable[str], path: str | None = None) -> str:
        row = {"id": sid, "kind": "set", "role": role, "path": path or sid.split(":", 2)[2], "members": sorted(set(members)),
               "roots": sorted(set(roots))}
        row["version"] = st.set_version(self.sources, row)
        return self.source(row)

    def output(self, sid: str, role: str, path: str, made_from: str, raw: str, folder: str, made_by: str = "build") -> str:
        row = {"id": sid, "kind": "output", "role": role, "path": path, "from": made_from, "made_by": made_by,
               "version": st.output_version(role, path, self.sources[made_from]["version"])}
        self.outputs[sid] = {"raw": raw, "folder": folder}
        return self.source(row)

    def fact(self, address: str, v: Mapping[str, Any], cites: Iterable[Mapping[str, Any]] = (), prov: str = "deterministic",
             image: str | None = None, configs: Iterable[str] | None = None, deps: Iterable[str] | None = None,
             premises: Iterable[str] | None = None, imported: Mapping[str, str] | None = None, basis: Mapping[str, Any] | None = None,
             merge: bool = False) -> dict:
        kind = st.kind_of(address)
        spec = st.contract()["kinds"][kind]
        stated, refused = vocab.admit(address, v, "binding" if spec["plane"] == "code" else spec["plane"])
        self.refused += refused
        v = dict(v) if stated is None else stated
        row: dict[str, Any] = {"a": address, "kind": kind, "plane": spec["plane"],
                               "v": {k: x for k, x in v.items() if x is not None or k in spec["required"]},
                               "scope": {"image": image, "configs": sorted(configs) if configs else None}, "status": "held",
                               "prov": prov, "cites": [dict(c) for c in cites]}
        if deps:
            row["deps"] = sorted(set(deps))
        if premises:
            row["premises"] = sorted(set(premises))
        if imported:
            row["imported"] = dict(imported)
        if basis:
            row["basis"] = dict(basis)
        if stated is None:
            return row      # refused whole: the reader goes on, and a fact that points here fails the check
        key = st.fact_key(row)
        held = self.facts.get(key)
        if held is not None:
            if not merge or held["v"] != row["v"]:
                raise ValueError(f"fact {key} is written twice")
            held["cites"] += [c for c in row["cites"] if c not in held["cites"]]
            held["deps"] = sorted(set(held.get("deps") or []) | set(row.get("deps") or []))
            held["prov"] = st.weakest([held["prov"], row["prov"]])
            return held
        self.facts[key] = row
        return row

    def gap(self, address: str, v: Mapping[str, Any], reason: str, searched: Iterable[str] = (), image: str | None = None) -> dict:
        kind = st.kind_of(address)
        row = {"a": address, "kind": kind, "plane": st.contract()["kinds"][kind]["plane"], "v": dict(v),
               "scope": {"image": image, "configs": None}, "status": "gap", "gap": {"reason": reason, "searched": sorted(set(searched))}}
        self.facts[st.fact_key(row)] = row
        return row

    def absent(self, address: str, v: Mapping[str, Any], searched: Iterable[str], prov: str = "deterministic",
               image: str | None = None) -> dict:
        kind = st.kind_of(address)
        row = {"a": address, "kind": kind, "plane": st.contract()["kinds"][kind]["plane"], "v": dict(v),
               "scope": {"image": image, "configs": None}, "status": "absent", "prov": prov, "absent": {"searched": sorted(set(searched))}}
        self.facts[st.fact_key(row)] = row
        return row

    def na(self, address: str, v: Mapping[str, Any], reason: str, premises: Iterable[str], image: str | None = None,
           deps: Iterable[str] | None = None) -> dict:
        kind = st.kind_of(address)
        row: dict[str, Any] = {"a": address, "kind": kind, "plane": st.contract()["kinds"][kind]["plane"], "v": dict(v),
                               "scope": {"image": image, "configs": None}, "status": "na", "na": {"reason": reason},
                               "premises": sorted(set(premises))}
        if deps:
            row["deps"] = sorted(set(deps))
        self.facts[st.fact_key(row)] = row
        return row

    def get(self, address: str) -> dict | None:
        return self.facts.get(address + "|*")

    def unused(self, address: str) -> str:
        """The address, its name numbered when another fact has it: a section named as a memory region is."""
        n, free = 1, address
        while self.get(free):
            n += 1
            free = address + st.esc(f" ({n})")
        return free

    def read(self, kind: str, of: str, records: int = 1) -> None:
        """Count records of a kind a source held, before any of them is dropped: `of` is an image, a board, a chip or a source."""
        self.records[(kind, of)] = self.records.get((kind, of), 0) + records

    def cover(self, kind: str, of: str, sources: Iterable[str], records: int, left: Mapping[str, int] | None = None) -> None:
        """Every record of a kind is in the store: an absence may be concluded. `records` is how many the sources held.

        `left` says what is not in the store, a count for each reason: with any, the coverage is withheld and `import.json` says why."""
        self.read(kind, of, records)
        reasons = [{"kind": kind, "of": of, "reason": why, "records": n} for why, n in sorted((left or {}).items()) if n]
        if reasons:
            self.withheld += reasons
            return
        row = self.coverage.setdefault((kind, of), {"kind": kind, "of": of, "sources": []})
        row["sources"] = sorted(set(row["sources"]) | set(sources))

    def reader(self, name: str, version: str, code: str, planes: Iterable[str], imported: Mapping[str, str] | None = None) -> None:
        row = {"name": name, "version": version, "code": code, "planes": sorted(set(planes))}
        if imported:
            row["imported"] = dict(imported)
        self.readers[name] = row

    def charge(self, name: str, how: str, phase: str | None = None, **numbers: Any) -> None:
        self.cost.setdefault(phase or self.phase, {})[name] = {"how": how, **numbers}

    @contextmanager
    def timed(self, name: str, phase: str | None = None, image: str | None = None) -> Iterator[None]:
        start = time.monotonic()
        yield
        seconds = round(time.monotonic() - start, 3)
        if image is None:
            self.charge(name, "measured", phase, seconds=seconds, tokens=0, llm_calls=0)
            return
        row = self.cost.setdefault(phase or self.phase, {}).setdefault(name, {"how": "measured", "tokens": 0, "llm_calls": 0})
        images = row.setdefault("images", {})
        images[image] = {"seconds": seconds, "tokens": 0, "llm_calls": 0}
        row["seconds"] = round(sum(x["seconds"] for x in images.values()), 3)

    def unhome(self, reader: str, where: str, field: str, example: Any = None) -> None:
        row = self.unhomed.setdefault((reader, where, field), {"reader": reader, "where": where, "field": field, "count": 0})
        row["count"] += 1
        if example is not None and "example" not in row:
            row["example"] = str(example)[:160]

    def unhomed_rows(self) -> list[dict]:
        return [self.unhomed[k] for k in sorted(self.unhomed)]

    def fact_rows(self) -> list[dict]:
        return list(self.facts.values())

    def coverage_rows(self) -> list[dict]:
        return [self.coverage[k] for k in sorted(self.coverage)]

    def read_rows(self) -> list[dict]:
        return [{"kind": kind, "of": of, "records": n} for (kind, of), n in sorted(self.records.items())]

    def refused_rows(self) -> list[dict]:
        return sorted(self.refused, key=st.canon)

    def reader_rows(self) -> list[dict]:
        return [self.readers[k] for k in sorted(self.readers)]

    def build_record(self) -> dict:
        return {"outputs": {k: self.outputs[k] for k in sorted(self.outputs)}}
