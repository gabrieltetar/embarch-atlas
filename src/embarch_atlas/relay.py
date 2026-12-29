"""What an engineer says and what a session proposes: drafts, answers, corrections. An agent relays, it never decides. Package P8."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .unbuilt import not_built, verb

PACKAGE = "P8"


def draft(atlas_dir: Path, row: Mapping[str, Any]) -> str:
    """Add a session's claim or bridge to the worklist and return its id; one with no cite or outside the vocabulary is refused."""
    raise not_built("relay.draft", PACKAGE)


def open_drafts(atlas_dir: Path) -> list[dict]:
    """The drafts no answer has settled."""
    raise not_built("relay.open_drafts", PACKAGE)


def answer(atlas_dir: Path, row: Mapping[str, Any]) -> str:
    """Store an engineer's answer and return its id, with a correction for each claim it changes; one with no basis is refused."""
    raise not_built("relay.answer", PACKAGE)


def correction_rates(atlas_dir: Path) -> dict[str, tuple[int, int]]:
    """For each predicate, how many of its claims were corrected and how many the current store states."""
    raise not_built("relay.correction_rates", PACKAGE)


def register(sub, groups) -> None:
    p = sub.add_parser("relay", help="an engineer's answers and a session's drafts: draft, answer, open, rates (not built yet)")
    p.add_argument("action", choices=("draft", "answer", "open", "rates"))
    p.set_defaults(func=verb("relay", PACKAGE))
