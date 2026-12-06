from __future__ import annotations

RANK = {"llm-unverified": 0, "deterministic": 1, "engineer-confirmed": 2, "engineer-declared": 3}
DRAFT = ("deterministic", "llm-unverified")


def weakest(*provs: str | None) -> str | None:
    have = [p for p in provs if p]
    return min(have, key=lambda p: RANK.get(p, 0)) if have else None


def drafted(p: str | None) -> bool:
    return p in DRAFT
