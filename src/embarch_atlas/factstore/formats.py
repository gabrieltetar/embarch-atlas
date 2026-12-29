"""The files beside the stores: where each lies, what a row of it holds, and the one way to write it. `[formats]` of the contract."""
from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any, Mapping

from . import store as st
from . import vocab

SCHEMAS = Path(__file__).resolve().parents[3] / "schemas" / "factstore"
FILE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
ANSWER_NEEDS = {"part": ("part", "field", "value"), "confirm": ("fact",), "note": ("board",),
                "rework": ("board", "revision", "ops", "confirmed"), "draft": ("draft", "verdict")}
PART_FIELDS = ("mpn", "text", "value", "fitted")


class Refused(ValueError):
    """A row its format does not take."""


def path(root: Path, name: str, **keys: str) -> Path:
    """The file a format's rows are in, under the project's atlas folder. `keys` fill its name: a printed record's id, a session."""
    bad = [k for k, x in keys.items() if not FILE_KEY.match(str(x))]
    if bad:
        raise Refused(f"{name}: {bad[0]} {keys[bad[0]]!r} cannot name a file")
    return Path(root) / st.contract()["formats"][name]["file"].format(**keys)


def errors(name: str, row: Any) -> list[str]:
    """Why a row is not one of this format; an empty list when it is."""
    out = [f"{'.'.join(str(x) for x in e.absolute_path) or 'the row'}: {e.message[:200]}" for e in _validator(name).iter_errors(row)]
    return sorted(out) or EXTRA.get(name, lambda r: [])(row)


def write(root: Path, name: str, row: Mapping[str, Any], **keys: str) -> Path:
    """Check a row and store it: a whole file for a format with `one`, a line added otherwise."""
    wrong = errors(name, row)
    if wrong:
        raise Refused(f"{name}: " + "; ".join(wrong))
    out = path(root, name, **keys)
    out.parent.mkdir(parents=True, exist_ok=True)
    if st.contract()["formats"][name].get("one"):
        part = out.with_suffix(f".{os.getpid()}.part")
        st.write_text(part, st.canon(row) + "\n")
        os.replace(part, out)
    else:
        with open(out, "ab") as f:      # one write call: two sessions that add at once never mix their lines
            f.write((st.canon(row) + "\n").encode(st.UTF8))
    return out


def rows(root: Path, name: str, **keys: str) -> list[dict]:
    """Every row of a file, none when it is not there."""
    return st.read_jsonl(path(root, name, **keys))


@functools.lru_cache(maxsize=None)
def _validator(name: str) -> Any:
    import jsonschema
    from referencing import Registry, Resource
    schema = json.loads(st.read_text(SCHEMAS / f"{st.contract()['formats'][name]['schema']}.schema.json"))
    printed = json.loads(st.read_text(SCHEMAS / "printed.schema.json"))
    return jsonschema.Draft202012Validator(schema, registry=Registry().with_resource("printed.schema.json", Resource.from_contents(printed)))


def listed(ids: Any) -> list:
    """An answer names one fact or draft, or several that share its reason."""
    return ids if isinstance(ids, list) else [ids]


def draft_id(row: Mapping[str, Any]) -> str:
    """A draft's id is of what it claims, so an answer never speaks for a claim changed under it."""
    return "dr-" + st.digest(st.canon({k: row.get(k) for k in ("claim", "bridge", "config", "image", "state")}))[:12]


def answer_error(row: Mapping[str, Any]) -> str | None:
    """Why an engineer's answer cannot be used, in the words the import report prints."""
    if not all(isinstance(row.get(k), str) and row[k] for k in ("by", "on", "text")):
        return "by, on and text are non-empty strings"
    missing = [k for k in ANSWER_NEEDS[row["kind"]] if k not in row]
    if missing:
        return f"a {row['kind']} row needs {', '.join(missing)}"
    for k in [k for k in ("fact", "draft") if k in ANSWER_NEEDS[row["kind"]]]:
        if not listed(row[k]) or not all(isinstance(x, str) and x for x in listed(row[k])):
            return f"{k} is one id or a list of them"
    if not isinstance(row.get("values", {}), dict):
        return "values holds what each confirmed fact said"
    if row["kind"] == "part" and (row["field"] not in PART_FIELDS or (row["field"] == "fitted") != isinstance(row["value"], bool)
                                 or (row["field"] != "fitted" and not isinstance(row["value"], str))):
        return f"field is one of {', '.join(PART_FIELDS)}, with a boolean for fitted and a string otherwise"
    if row["kind"] == "rework" and (not isinstance(row["ops"], list) or not isinstance(row["confirmed"], bool)):
        return "ops is a list and confirmed a boolean"
    if not isinstance(row.get("cites", []), list):
        return "cites is a list"
    return None


def _draft_errors(row: Mapping[str, Any]) -> list[str]:
    c = row.get("claim")
    return vocab.claim_errors(c["subject"], c["predicate"], c["object"]) if c else []


def _answer_errors(row: Mapping[str, Any]) -> list[str]:
    wrong = answer_error(row)
    return [wrong] if wrong else []


def _correction_errors(row: Mapping[str, Any]) -> list[str]:
    return [] if row["predicate"] in vocab.field_names() else [f"{row['predicate']} is neither a predicate nor a field of the contract"]


EXTRA = {"worklist": _draft_errors, "answers": _answer_errors, "corrections": _correction_errors}
