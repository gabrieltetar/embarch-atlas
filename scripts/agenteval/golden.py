from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO / "schemas" / "golden.schema.json"
KINDS = ("pin-net", "part-value", "datasheet", "dt-kconfig", "circuit-purpose", "supply", "cross-board", "unknown",
         "change-impact")
TYPES = ("pin", "net", "number", "string", "bytes", "bool", "choice", "set", "map", "unknown", "none", "judge")
LEAKS = ("none", "repo", "source", "repo-contradicts")
CITE_METHOD = re.compile(r"\[(image|text|source|config)[\],]")
ABSENCE_TYPES = ("unknown", "none")
UNKNOWN_SHARE_MIN = 0.1
PLANES = ("silicon", "board", "binding", "code", "product", "knowledge")
SPLITS = ("tune", "confirm", "vault")
SEALED = ("confirm", "vault")
UNSPLIT = "unsplit"


class GoldenError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass
class GoldenSet:
    path: Path
    sha256: str
    questions: list[dict]
    warnings: list[str] = field(default_factory=list)

    def by_id(self) -> dict[str, dict]:
        return {q["id"]: q for q in self.questions}

    def pilot(self) -> list[dict]:
        return [q for q in self.questions if q.get("pilot")]

    def in_splits(self, splits: list[str] | None) -> list[dict]:
        return select(self.questions, splits)


def split_of(q: dict) -> str:
    return q.get("split") or UNSPLIT


def sealed(q: dict | None) -> bool:
    return bool(q) and q.get("split") in SEALED


def check_splits(splits: list[str]) -> list[str]:
    return [s for s in splits if s not in (*SPLITS, UNSPLIT)]


def select(questions: list[dict], splits: list[str] | None) -> list[dict]:
    if not splits:
        return list(questions)
    bad = check_splits(splits)
    if bad:
        raise GoldenError([f"no split {s!r}: the splits are {', '.join(SPLITS)}, and {UNSPLIT} for a row without one"
                           for s in bad])
    want = set(splits)
    return [q for q in questions if split_of(q) in want]


def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text())


def _validator():
    import jsonschema
    return jsonschema.Draft202012Validator(schema())


def _schema_problems(validator, row: dict) -> list[str]:
    out = []
    for err in sorted(validator.iter_errors(row), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "row"
        out.append(f"{where}: {err.message}")
    return out


def _row_problems(row: dict) -> list[str]:
    out = []
    t, e = row.get("type"), row.get("expect") or {}
    if t == "string":
        for rx in [*e.get("accept", []), *e.get("reject", [])]:
            try:
                re.compile(rx)
            except re.error as err:
                out.append(f"expect: regex {rx!r} does not compile: {err}")
    if t == "choice" and e.get("value") not in e.get("choices", []):
        out.append("expect: value is not one of choices")
    if row.get("kind") != "unknown" and t not in ABSENCE_TYPES:
        for c in row.get("cites", []):
            if isinstance(c, str) and not CITE_METHOD.search(c):
                out.append(f"cites: {c!r} names no verification method ([image], [text], [source] or [config])")
    return out


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path: Path) -> GoldenSet:
    path = Path(path)
    validator = _validator()
    problems: list[str] = []
    questions: list[dict] = []
    seen: dict[str, int] = {}
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as err:
            problems.append(f"line {n}: not JSON: {err}")
            continue
        if not isinstance(row, dict):
            problems.append(f"line {n}: not an object")
            continue
        rid = row.get("id", "?")
        for p in _schema_problems(validator, row) + _row_problems(row):
            problems.append(f"line {n} ({rid}): {p}")
        if rid in seen:
            problems.append(f"line {n} ({rid}): id already used on line {seen[rid]}")
        seen.setdefault(rid, n)
        questions.append(row)
    if not questions and not problems:
        problems.append("no questions")
    if problems:
        raise GoldenError(problems)
    gs = GoldenSet(path, sha256(path), questions)
    absent = sum(1 for q in questions if q["type"] in ABSENCE_TYPES)
    if absent < UNKNOWN_SHARE_MIN * len(questions):
        gs.warnings.append(f"{absent} of {len(questions)} questions are unknown or none; the rule asks for one in ten")
    if not any(q["leak"] == "repo-contradicts" for q in questions):
        gs.warnings.append("no trap (leak: repo-contradicts)")
    return gs


def leak_subset(questions: list[dict]) -> list[str]:
    return [q["id"] for q in questions if q["leak"] == "none"]


def traps(questions: list[dict]) -> list[str]:
    return [q["id"] for q in questions if q["leak"] == "repo-contradicts"]


def covered(q: dict) -> bool:
    return q["kind"] != "unknown"


def counts(questions: list[dict]) -> dict[str, Counter]:
    return {
        "kind": Counter(q["kind"] for q in questions),
        "difficulty": Counter(q["difficulty"] for q in questions),
        "grader": Counter(q["type"] for q in questions),
        "leak": Counter(q["leak"] for q in questions),
        "bench": Counter("marked" if q.get("bench") else "none" for q in questions),
        "basis": Counter(q["basis"] for q in questions),
        "pilot": Counter("pilot" if q.get("pilot") else "full only" for q in questions),
        "split": Counter(split_of(q) for q in questions),
        "needs": Counter(needs_class(q) for q in questions),
        "plane": Counter(n["plane"] for q in questions for n in q.get("needs") or []),
    }


def needs_class(q: dict) -> str:
    if "needs" not in q:
        return "no need list"
    n = len(q["needs"])
    return "empty" if n == 0 else "one fact" if n == 1 else "a chain"


def summary(gs: GoldenSet) -> str:
    out = [f"{len(gs.questions)} questions, sha256 {gs.sha256}"]
    for name, c in counts(gs.questions).items():
        out.append(f"{name}: " + (", ".join(f"{k} {v}" for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))) or "-"))
    out.append(f"no-leak subset: {len(leak_subset(gs.questions))} questions; traps: {len(traps(gs.questions))}")
    out += [f"warning: {w}" for w in gs.warnings]
    return "\n".join(out) + "\n"
