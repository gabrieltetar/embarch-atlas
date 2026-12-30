"""What a reply over many images says once: a row that several images have alike, a pin's settings that are all absent, and in a search a
name that many images hold.

A row left out is told on the row that stays: in which images it is the same, or how many more hold the name. `image` asks for one image's
own rows. A state of a few images prints each one's row, so that each can be cited."""
from __future__ import annotations

import json
from typing import Any, Callable, Iterable, Mapping

from . import render
from .answer import Answer

FEW_IMAGES = 3
NAMED_IMAGES = 3        # more of them are named once, in a line under the rows
OWN_ROWS = 2            # in a search, the rows of one name that differ and are still printed
FIRST_SETTING = "function"

Mark = Callable[[Mapping[str, Any]], Mapping[str, Any]]


def image(f: Mapping[str, Any]) -> str:
    return str(render.image_of(f) or "")


def name_of(f: Mapping[str, Any]) -> tuple[str, str]:
    """A fact's address with its image taken out."""
    kind, _, rest = f["a"].partition(":")
    own, _, name = rest.partition(":")
    return (kind, name if f"img:{own}" == image(f) else rest)


def said(f: Mapping[str, Any], mark: Mapping[str, Any]) -> str:
    """What a row says, with its image's name taken out. Where an absence or a gap was searched for is the image's own, and says no more."""
    own = image(f).removeprefix("img:")
    why = (f.get(str(f.get("status"))) or {}).get("reason") if f.get("status") in ("absent", "gap", "na") else None
    text = json.dumps([f.get("v"), why], sort_keys=True, ensure_ascii=False).replace(f":{own}:", ":*:").replace(f'img:{own}"', 'img:*"')
    return json.dumps([text, f.get("status"), f.get("prov"), mark], sort_keys=True, default=str)


def foldable(a: Answer, f: Any) -> bool:
    return isinstance(f, Mapping) and bool(image(f)) and not f.get("finding") and id(f) not in a.extra


def images_text(first: str, others: list[str], held: list[str]) -> tuple[str, str | None]:
    """In which images a row is the same, and the line that names them where the row only counts them."""
    left = [i for i in held if i != first and i not in others]
    if not left:
        return f"all {len(held)} images", None
    if len(others) <= NAMED_IMAGES:
        return ", ".join(others), None
    if len(left) <= NAMED_IMAGES:
        return f"all {len(held)} images but {', '.join(left)}", None
    return f"{len(others)} more images", f"{len(others)} more images as {first}: {', '.join(others)}"


def fold(a: Answer, held: Iterable[str], mark: Mark, door: bool = False) -> Answer:
    """`held` names the images of the state. `door` is a search: its third row of one name is counted, though it says something else."""
    held = list(held)
    names: dict[tuple[str, str], dict[str, list]] = {}
    if a.image is None and len(held) > FEW_IMAGES:
        for f in a.rows:
            if foldable(a, f):
                names.setdefault(name_of(f), {}).setdefault(said(f, mark(f)), []).append(f)
    out: set[int] = set()
    notes: dict[int, list[str]] = {}
    lines: dict[str, None] = {}
    for rows in names.values():
        alike = list(rows.values())
        shown = alike[:OWN_ROWS] if door else alike
        for first, *others in shown:
            out |= {id(f) for f in others}
            if others:
                text, line = images_text(image(first), sorted({image(f) for f in others}), held)
                notes[id(first)] = [f"same in {text}"]
                if line and not door:
                    lines[line] = None
        if rest := [f for same in alike[len(shown):] for f in same]:
            out |= {id(f) for f in rest}
            notes.setdefault(id(shown[-1][0]), []).append(f"differs in {len({image(f) for f in rest})} more")
    a.rows = [f for f in a.rows if id(f) not in out]
    provs = settings(a, notes, mark)
    a.notes += lines
    for f in a.rows:
        if id(f) in notes:
            a.extra[id(f)] = ("; ".join(notes[id(f)]), render.weakest_of([f.get("prov"), *provs.get(id(f), [])]))
    return a


def settings(a: Answer, notes: dict[int, list[str]], mark: Mark) -> dict[int, list[str | None]]:
    """A pin or a peripheral whose settings are absent, or unread for one reason, takes one row. Returns the provenances that row stands for."""
    alike: dict[tuple, list] = {}
    for f in a.rows:
        if foldable(a, f) and f["kind"] == "use" and f.get("status") in ("absent", "gap"):
            v = f.get("v") or {}
            key = said({**f, "v": {k: x for k, x in v.items() if k != "setting"}}, mark(f))
            alike.setdefault((key, image(f), *notes.get(id(f), ())), []).append(f)
    out: set[int] = set()
    provs = {}
    for rows in alike.values():
        if len(rows) > 1:
            first = min(rows, key=lambda f: f["v"].get("setting") != FIRST_SETTING)
            others = [f for f in rows if f is not first]
            out |= {id(f) for f in others}
            notes.setdefault(id(first), []).insert(0, "also " + ", ".join(str(f["v"].get("setting")) for f in others))
            provs[id(first)] = [f.get("prov") for f in others]
    a.rows = [f for f in a.rows if id(f) not in out]
    return provs
