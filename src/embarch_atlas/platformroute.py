from __future__ import annotations

import json
from pathlib import Path

ROUTE_FILE = Path(__file__).resolve().parent / "data" / "platform_route.json"
ROUTES = ("west-z", "thin", "cmake")
GATE = "python3 tools/platform_gate.py --workspace <west topdir> --board native_sim"


class RouteMissing(RuntimeError):
    pass


def recorded(path: Path | None = None) -> dict:
    path = path or ROUTE_FILE
    if not path.is_file():
        raise RouteMissing(f"no recorded build route ({path} is missing): the store cannot build until the owner's "
                           f"session runs the gate once on a real Zephyr: {GATE}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise RouteMissing(f"{path} is not JSON: {e}") from e
    route = doc.get("route")
    passed = [r["route"] for r in doc.get("routes") or [] if r.get("passed")]
    if route not in ROUTES or route not in passed:
        tried = "; ".join(f"{r.get('route')}: {r.get('why') or 'passed'}" for r in doc.get("routes") or []) or "none"
        raise RouteMissing(f"the gate recorded no passing route in {path} (tried {tried}): the store cannot build")
    return next(r for r in doc["routes"] if r["route"] == route)
