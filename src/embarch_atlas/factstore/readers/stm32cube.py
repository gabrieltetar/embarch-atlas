from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

NAME = "stm32cube"
VERSION = "0.0.0"
PLANES = ("binding", "code")


def read(ctx: Any, image: Mapping[str, Any]) -> dict:
    raise NotImplementedError(f"the {NAME} reader is not written yet: it returns the image's identity, outputs and built flag")


def source_version(source: Mapping[str, Any], roots: Mapping[str, Path]) -> str | None:
    return None
