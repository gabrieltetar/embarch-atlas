"""What the agent pays for on every turn, in bytes: the six definitions, the server instructions and the map. It only goes down."""
from __future__ import annotations

import json

import pytest

import factstore_fixture as fx
from embarch_atlas.serve import maps, tools

# Each size the surface has had, oldest first. A change that makes it smaller adds a number; no number is ever raised or removed.
SIZES = {
    "definitions": [7409, 4208, 2319, 2318],  # eleven lookups listed, then six, then without what a reply says itself
    "instructions": [617, 495, 470, 463],
    "map": [1362, 652],                # the small map of the synthetic store, then without the address forms
}


def measured() -> dict[str, int]:
    loaded = {fx.STORE_NAME: fx.judged(*fx.parts())}
    return {"definitions": len(json.dumps(tools.DEFINITIONS, ensure_ascii=False).encode()), "instructions": len(tools.INSTRUCTIONS.encode()),
            "map": len(maps.render(loaded, "small").encode())}


@pytest.mark.parametrize("what", SIZES)
def test_the_always_loaded_surface_only_shrinks(what):
    assert SIZES[what] == sorted(set(SIZES[what]), reverse=True)
    assert measured()[what] == SIZES[what][-1], "larger: take it out again; smaller: add the new size to SIZES"
