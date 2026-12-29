"""Firmware states: one checked store per state, made from a finished build or from a commit someone asks about. Package P4."""
from __future__ import annotations

from pathlib import Path

from .factstore.store import Store
from .unbuilt import not_built, verb

PACKAGE = "P4"


class RefusedStore(ValueError):
    """A store its check refuses: it is never served, and its errors say why."""


def folder(atlas_dir: Path, state: str) -> Path:
    """Where the store of a firmware state lies."""
    raise not_built("states.folder", PACKAGE)


def load(atlas_dir: Path, build_dir: Path) -> Path:
    """Make the store of a finished build and return its folder; the same build gives the same bytes."""
    raise not_built("states.load", PACKAGE)


def build(atlas_dir: Path, commit: str) -> Path:
    """Build one commit in a tree of its own, then load it; never a dirty tree."""
    raise not_built("states.build", PACKAGE)


def pick(atlas_dir: Path, repo: Path) -> Path | None:
    """The store that answers for the repository as it is now, or None."""
    raise not_built("states.pick", PACKAGE)


def checked(store: Path) -> Store:
    """The store, if its check passes; raises RefusedStore otherwise."""
    raise not_built("states.checked", PACKAGE)


def evict(atlas_dir: Path, keep: int) -> list[Path]:
    """Remove the oldest stores beyond `keep` and return them; the one in use stays."""
    raise not_built("states.evict", PACKAGE)


def register(sub, groups) -> None:
    p = sub.add_parser("states", help="the firmware states the atlas holds a store of: list, pick, check, evict (not built yet)")
    p.add_argument("action", nargs="?", choices=("list", "pick", "check", "evict"), default="list")
    p.set_defaults(func=verb("states", PACKAGE))
