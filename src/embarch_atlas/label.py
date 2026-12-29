"""The label of an answer, computed from what it cites and what the atlas printed in that session. Package P6."""
from __future__ import annotations

from typing import Any, Iterable, Mapping, NamedTuple

from .unbuilt import not_built

PACKAGE = "P6"
UNVERIFIED = "llm-unverified"


class Label(NamedTuple):
    label: str                      # the weakest cited row's provenance, or llm-unverified
    stale: tuple[str, ...]          # the files that moved under a cited row
    unprinted: tuple[str, ...]      # each cite no reply printed


def cites(message: str) -> list[str]:
    """The addresses and the document pages a final message names, in order."""
    raise not_built("label.cites", PACKAGE)


def label(cited: Iterable[str], records: Iterable[Mapping[str, Any]]) -> Label:
    """The label of an answer: `records` are the `printed` records of its session's ledger."""
    raise not_built("label.label", PACKAGE)


def line(result: Label) -> str:
    """The one line the engineer sees after the answer."""
    raise not_built("label.line", PACKAGE)
