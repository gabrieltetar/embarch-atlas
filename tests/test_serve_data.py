"""`serve --data`: the sample replies the Atlas tab is built on."""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

HERE = Path(__file__).resolve().parent
VALID = jsonschema.Draft202012Validator(json.loads((HERE.parent / "schemas" / "factstore" / "reply.schema.json").read_text()))


@pytest.mark.parametrize("x", json.loads((HERE / "fixtures" / "serve" / "reply-samples.json").read_text()), ids=lambda x: x["name"])
def test_a_sample_fits_the_schema(x):
    VALID.validate(x["data"])
