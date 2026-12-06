from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .common import read_json

SCHEMA = 1
FILE = "story.json"
DESIGNATOR_SLUG = re.compile(r"^[a-z]{1,3}\d+[a-z]?(-\d+)?$")
STAGE_KINDS = ("feat", "grp", "periph", "dt", "ext")
TIERS = ("dormant", "service", "core", "transport", "interface", "auxiliary", "power", "platform")
TIER_ORDER = {t: k + 1 for k, t in enumerate(TIERS)}


def path(ad: Path) -> Path:
    return Path(ad) / FILE


def stage_problem(at: str) -> str | None:
    kind, _, key = at.partition(":")
    if kind == "code":
        return f"{at} is a module path: a stage is a feature, a named-slug group, a peripheral, a devicetree label or an external"
    if kind not in STAGE_KINDS:
        return f"{at} is not a stage address ({', '.join(k + ':' for k in STAGE_KINDS)})"
    if kind == "grp" and DESIGNATOR_SLUG.match(key.rsplit(":", 1)[-1]):
        return f"{at} is a group named after a designator: rename it to a named slug before a chain names it, or name its feature"
    return None


def doc_key(ad: Path, doc: str) -> str | None:
    ad = Path(ad)
    if doc.startswith("sch:"):
        nl = ad / "boards" / doc[4:] / "netlist.json"
        try:
            sha = (read_json(nl).get("source") or {}).get("sha256")
        except (OSError, ValueError):
            return None
        return sha[:12] if sha else None
    meta = ad / "docs" / doc / "doc.json"
    if not meta.is_file():
        return None
    try:
        sha = read_json(meta).get("sha256")
    except (OSError, ValueError):
        sha = None
    return sha[:12] if sha else hashlib.sha256(meta.read_bytes()).hexdigest()[:12]
