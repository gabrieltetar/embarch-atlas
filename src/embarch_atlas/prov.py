from __future__ import annotations

RANK = {"llm-unverified": 0, "deterministic": 1, "engineer-confirmed": 2, "engineer-declared": 3}
DRAFT = ("deterministic", "llm-unverified")


def weakest(*provs: str | None) -> str | None:
    have = [p for p in provs if p]
    return min(have, key=lambda p: RANK.get(p, 0)) if have else None


def drafted(p: str | None) -> bool:
    return p in DRAFT


LABEL_RANK = {"proposed": 0, "llm-unverified": 0, "llm-verified": 1, "deterministic": 2, "deterministic+crosschecked": 2,
              "measured": 2, "engineer-confirmed": 3, "engineer-declared": 3}


def weakest_label(*provs: str | None) -> str | None:
    have = [p for p in provs if p]
    return min(have, key=lambda p: LABEL_RANK.get(p, 0)) if have else None
