from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Protocol, TypedDict

from . import store as st

ENTRY_POINTS = ("build", "versions", "update")


class Versions(TypedDict):
    versions: dict[str, str | None]
    new: list[dict[str, str]]
    unseen: list[str]


class Reader(Protocol):
    name: str
    version: str

    def build(self, roots: Mapping[str, Path], request: Mapping[str, Any], out: Path) -> st.Store: ...

    def versions(self, store: st.Store, roots: Mapping[str, Path]) -> Versions: ...

    def update(self, store: st.Store, roots: Mapping[str, Path], out: Path) -> st.Store: ...


def stale_marks(store: st.Store, seen: Versions) -> dict[str, dict]:
    return st.marks(store, seen["versions"], seen.get("unseen") or (), seen.get("new") or ())
