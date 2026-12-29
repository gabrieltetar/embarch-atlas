from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

PROMPTS = Path(__file__).resolve().parent / "prompts"
FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_-]*)[ \t]*\n(.*?)\n[ \t]*```", re.S)
FIELDS = ("answer", "items", "value", "unit", "confidence", "cites", "label", "basis")
OPTIONAL_FIELDS = ("freshness",)
FRESHNESS = ("fresh", "edited", "unknown")
CONFIDENCE = ("high", "medium", "low")
TRUSTED = ("deterministic", "llm-verified", "engineer-confirmed", "engineer-declared")
LABELS = ("deterministic", "llm-verified", "llm-unverified", "engineer-confirmed", "engineer-declared", "proposed")
ABSENCE_TYPES = ("unknown", "none")

CORRECT, WRONG, ABSTAINED, INVALID = "correct", "wrong", "abstained", "invalid"
UNCHECKED = re.compile(
    r"\bI\s+(?:did\s*n[o'\u2019]t|didn[\u2019']t|have\s+not|haven[\u2019']t|could\s*n[o'\u2019]t|couldn[\u2019']t|"
    r"was\s+not\s+able\s+to|cannot|can[\u2019']t|can\s+not)\s+"
    r"(?:yet\s+|further\s+|independently\s+|directly\s+|actually\s+|fully\s+|also\s+)?"
    r"(?:check|trace|verify|confirm|look\s+up|follow|resolve)\b"
    r"|\b(?:was|were|is|are)\s+not\s+(?:yet\s+)?(?:checked|traced|verified|looked\s+up)\b",
    re.I)
NO_ANSWER = "no-answer"


@dataclass
class Extracted:
    block: dict | None
    cause: str | None
    detail: str


def fenced_blocks(text: str) -> list[tuple[str, str]]:
    return [(m.group(1).lower(), m.group(2)) for m in FENCE.finditer(text or "")]


def normalise(raw: dict) -> dict:
    block = {k: raw.get(k) for k in FIELDS}
    conf = str(block["confidence"] or "").strip().lower()
    block["confidence"] = conf if conf in CONFIDENCE else None
    label = str(block["label"] or "").strip().lower()
    block["label"] = label if label in LABELS else None
    if "freshness" in raw:
        fresh = str(raw.get("freshness") or "").strip().lower()
        block["freshness"] = fresh if fresh in FRESHNESS else None
    if not isinstance(block["cites"], list):
        block["cites"] = [] if block["cites"] is None else [str(block["cites"])]
    return block


def extract(text: str, structured: object = None) -> Extracted:
    if isinstance(structured, dict) and "answer" in structured:
        return Extracted(normalise(structured), None, "structured output")
    blocks = [(lang, body) for lang, body in fenced_blocks(text) if lang in ("", "json")]
    if not blocks:
        return Extracted(None, NO_ANSWER, "no fenced JSON block")
    lang, body = blocks[-1]
    try:
        raw = json.loads(body)
    except ValueError as e:
        return Extracted(None, NO_ANSWER, f"the last block is not JSON: {e.msg}")
    if not isinstance(raw, dict) or not isinstance(raw.get("answer"), (str, int, float)) or isinstance(raw.get("answer"), bool):
        return Extracted(None, NO_ANSWER, "the last block has no answer field")
    return Extracted(normalise(raw), None, f"block {len(blocks)} of {len(blocks)}")


def says_unchecked(block: dict | None, text: str | None = None) -> bool:
    block = block or {}
    return bool(UNCHECKED.search(text or "") or UNCHECKED.search(str(block.get("basis") or "")))


def trusted_unchecked(block: dict | None, text: str | None = None) -> bool:
    return (block or {}).get("label") in TRUSTED and says_unchecked(block, text)


OUTSIDE_QUESTION = re.compile(r"(?i)\boutside this question\b")


def in_answer(text: str | None) -> str:
    return OUTSIDE_QUESTION.split(text or "", 1)[0]


def trusted_unchecked_in_answer(block: dict | None, text: str | None = None) -> bool:
    block = block or {}
    return block.get("label") in TRUSTED and says_unchecked({"basis": in_answer(str(block.get("basis") or ""))},
                                                            in_answer(text))


def classes(question: dict, verdict: str, block: dict | None, labels_seen: set[str] | None = None,
            text: str | None = None, own_label: bool = False) -> dict:
    block = block or {}
    wrong = verdict == WRONG
    label = block.get("label")
    trusted = label in TRUSTED and (own_label or labels_seen is None or label in labels_seen)
    return {
        "verdict": verdict,
        "wrong_confident": wrong and block.get("confidence") == "high",
        "wrong_trusted": wrong and trusted,
        "trusted_unchecked": trusted_unchecked(block, text),
        "trusted_unchecked_in_answer": trusted_unchecked_in_answer(block, text),
        "label_unseen": label is not None and labels_seen is not None and label not in labels_seen,
        "unknown_when_unknown": verdict == CORRECT and question["type"] in ABSENCE_TYPES,
        "freshness_stated": block.get("freshness") in FRESHNESS[:2],
        "freshness_right": (block.get("freshness") == question["fresh"]) if question.get("fresh") else None,
    }


GRADER_KEYS = ("tol_pct", "aliases")


def question_text(question: dict) -> str:
    text = question["q"]
    if question["type"] == "map":
        keys = [k for k in question["expect"] if k not in GRADER_KEYS]
        text += "\n\nGive `items` as an object with exactly these keys: " + ", ".join(f"`{k}`" for k in keys) + "."
    return text


ZEPHYR_BUILD_LINE = "- The build output of that commit in `build-pinned/`: `.config`, `zephyr.dts` and `compile_commands.json`."


def ro_line(roots: list) -> str:
    if not roots:
        return ""
    return ("- Source trees outside the repository that its build uses, read-only, at these absolute paths: "
            + ", ".join(f"`{r}`" for r in roots) + ".")


def system_prompt(docs_dir: str, atlas: dict | None = None, build_line: str = ZEPHYR_BUILD_LINE, ro: list | None = None,
                  template: str = "system.md") -> str:
    have = build_line + ("\n" + ro_line(ro) if ro else "")
    text = (PROMPTS / template).read_text().replace("{docs_dir}", docs_dir).replace("{build_line}", have)
    if atlas:
        extra = (PROMPTS / "atlas.md").read_text()
        for key in ("atlas_rel", "map", "skill"):
            extra = extra.replace("{" + key + "}", atlas[key].strip())
        text += extra
    return text


def answer_schema() -> dict:
    return json.loads((PROMPTS / "answer.schema.json").read_text())
