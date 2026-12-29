"""What the store tests share: a fixture's sources hashed again after a file version changed, so that its store passes the check."""
from __future__ import annotations

from embarch_atlas.factstore import store as st


def rehash(sources: list[dict]) -> list[dict]:
    by_id = {s["id"]: s for s in sources}

    def nested(s: dict) -> int:
        return 1 + max((nested(by_id[m]) for m in s.get("members") or []), default=0)
    for s in sorted((s for s in sources if s["kind"] == "set"), key=nested):
        s["version"] = st.set_version(by_id, s)
    for s in sources:
        if s["kind"] == "output":
            s["version"] = st.output_version(s["role"], s["path"], by_id[s["from"]]["version"])
    return sources
