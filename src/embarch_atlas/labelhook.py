"""The label's two hooks: after an atlas call, add its printed record to the session's ledger; at the end of the turn, show the
label. One verb, `embarch-atlas label-hook`, told apart by the event's `hook_event_name`. Package P6."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Mapping

from .unbuilt import not_built

PACKAGE = "P6"


def after_call(atlas_dir: Path, event: Mapping[str, Any]) -> None:
    """PostToolUse: find the record's id in the reply's footer and add the record to the ledger of the event's session."""
    raise not_built("label-hook after a call", PACKAGE)


def end_of_turn(atlas_dir: Path, event: Mapping[str, Any]) -> dict | None:
    """Stop: the hook's reply with the label line, or None when the turn made no atlas call."""
    raise not_built("label-hook at the end of a turn", PACKAGE)


def main(argv: list[str] | None = None) -> int:
    event = json.loads(sys.stdin.read() or "{}")
    raise not_built(f"label-hook ({event.get('hook_event_name') or 'no event'})", PACKAGE)
