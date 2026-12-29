"""What a stub does until its package is built: it says so and exits 1. Never 2, which a hook would read as a block."""
from __future__ import annotations

from typing import Callable


class NotBuilt(NotImplementedError):
    pass


def not_built(what: str, package: str) -> NotBuilt:
    return NotBuilt(f"embarch-atlas {what}: not built yet (atlas 1.0, package {package})")


def verb(what: str, package: str) -> Callable:
    def run(args) -> int:
        raise not_built(what, package)
    return run
