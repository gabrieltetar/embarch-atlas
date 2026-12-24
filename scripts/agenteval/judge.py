from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .answer import PROMPTS, fenced_blocks
from .grade import ABSTAINED, CORRECT, WRONG, is_unknown

JUDGE_VERSION = 1
SECOND_LOOK_EVERY = 10
JUDGE_BUDGET_USD = 0.25
JUDGE_TIMEOUT_S = 180

Caller = Callable[[str, str, str], tuple[str, float | None]]


@dataclass
class Judgement:
    verdict: str
    must: list[bool]
    must_not: list[bool]
    quotes_ok: list[bool] = field(default_factory=list)
    model: str = ""
    cost_usd: float | None = None
    cached: bool = False
    error: str | None = None
    reading: str = ""

    def points(self) -> list[bool]:
        return self.must + self.must_not

    def to_json(self) -> dict:
        return {"verdict": self.verdict, "must": self.must, "must_not": self.must_not, "quotes_ok": self.quotes_ok,
                "model": self.model, "cost_usd": self.cost_usd, "cached": self.cached, "error": self.error,
                **({"reading": self.reading} if self.reading else {})}


def final_paragraph(text: str) -> str:
    blocks = list(re.finditer(r"```", text or ""))
    head = text[:blocks[-2].start()] if len(blocks) >= 2 else (text or "")
    paras = [p.strip() for p in re.split(r"\n\s*\n", head) if p.strip()]
    return paras[-1] if paras else ""


def judge_input(question: dict, block: dict, final_text: str) -> str:
    e = question["expect"]
    must = "\n".join(f"{i}. {p}" for i, p in enumerate(e["must"], 1))
    must_not = "\n".join(f"{i}. {p}" for i, p in enumerate(e.get("must_not", []), 1)) or "(none)"
    return (f"## Question\n\n{question['q']}\n\n## Ground truth\n\n{question['truth']}\n\n"
            f"## Rubric: must\n\n{must}\n\n## Rubric: must not\n\n{must_not}\n\n"
            f"## The answer block\n\n{json.dumps(block, ensure_ascii=False)}\n\n"
            f"## The answer's final paragraph\n\n{final_paragraph(final_text) or '(none)'}\n")


def cache_key(prompt: str, model: str) -> str:
    system = (PROMPTS / "judge.md").read_text()
    return hashlib.sha256(json.dumps([JUDGE_VERSION, model, system, prompt]).encode()).hexdigest()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def parse_reply(text: str, n_must: int, n_must_not: int, judged_text: str) -> tuple[list[bool], list[bool], list[bool]]:
    body = text.strip()
    blocks = fenced_blocks(body)
    if blocks:
        body = blocks[-1][1]
    start = body.find("{")
    data = json.JSONDecoder().raw_decode(body[start:])[0] if start >= 0 else {}
    hay = _norm(judged_text)

    def points(key: str, n: int, strict: bool) -> tuple[list[bool], list[bool]]:
        met, ok = [False] * n, [True] * n
        for item in data.get(key) or []:
            if not isinstance(item, dict):
                continue
            i = item.get("point")
            if not isinstance(i, int) or not 1 <= i <= n:
                continue
            m = item.get("met") is True
            q = item.get("quote")
            quoted = isinstance(q, str) and q.strip() and _norm(q) in hay
            ok[i - 1] = bool(quoted) or not m
            met[i - 1] = m and (bool(quoted) or not strict)
        return met, ok

    must, ok_a = points("must", n_must, True)
    must_not, ok_b = points("must_not", n_must_not, False)
    if "must" not in data:
        raise ValueError("the judge's reply has no must list")
    return must, must_not, ok_a + ok_b


def verdict_of(block: dict, must: list[bool], must_not: list[bool]) -> str:
    if is_unknown(block):
        return ABSTAINED
    return CORRECT if all(must) and not any(must_not) else WRONG


def claude_caller(claude: str = "claude", env: dict | None = None, models: dict[str, str] | None = None) -> Caller:
    def call(prompt: str, system: str, model: str) -> tuple[str, float | None]:
        argv = [*shlex.split(claude), "-p", "--model", (models or {}).get(model, model), "--output-format", "json", "--tools", "", "--strict-mcp-config",
                "--mcp-config", '{"mcpServers":{}}', "--setting-sources", "", "--system-prompt", system,
                "--no-session-persistence", "--max-budget-usd", str(JUDGE_BUDGET_USD)]
        r = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=JUDGE_TIMEOUT_S, env=env)
        out = json.loads(r.stdout)
        if out.get("is_error"):
            raise RuntimeError(f"judge call failed: {out.get('subtype')}")
        return str(out.get("result") or ""), out.get("total_cost_usd")
    return call


def judge(question: dict, block: dict, final_text: str, model: str, caller: Caller, cache_dir: Path) -> Judgement:
    e = question["expect"]
    n_must, n_must_not = len(e["must"]), len(e.get("must_not", []))
    if is_unknown(block):
        return Judgement(ABSTAINED, [False] * n_must, [False] * n_must_not, model=model)
    prompt = judge_input(question, block, final_text)
    key = cache_key(prompt, model)
    path = Path(cache_dir) / f"{key}.json"
    if path.exists():
        d = json.loads(path.read_text())
        return Judgement(d["verdict"], d["must"], d["must_not"], d.get("quotes_ok", []), model, d.get("cost_usd"), True)
    judged = f"{json.dumps(block, ensure_ascii=False)}\n{final_paragraph(final_text)}\n{final_text}"
    try:
        reply, cost = caller(prompt, (PROMPTS / "judge.md").read_text(), model)
        must, must_not, ok = parse_reply(reply, n_must, n_must_not, judged)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as err:
        return Judgement("invalid", [False] * n_must, [False] * n_must_not, model=model, error=str(err)[:200])
    j = Judgement(verdict_of(block, must, must_not), must, must_not, ok, model, cost)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(j.to_json()))
    return j


def second_look_ids(judged: list[dict]) -> list[str]:
    ordered = sorted(judged, key=lambda r: hashlib.sha256(r["run_id"].encode()).hexdigest())
    pick = {r["run_id"] for i, r in enumerate(ordered) if i % SECOND_LOOK_EVERY == 0}
    pick |= {r["run_id"] for r in judged if r.get("wrong_trusted")}
    cells: dict[tuple, list[dict]] = {}
    for r in judged:
        cells.setdefault((r["qid"], r["arm"], r["model_alias"]), []).append(r)
    for runs in cells.values():
        pts = [tuple(r["judge"]["must"] + r["judge"]["must_not"]) for r in runs if r.get("judge")]
        if len(set(pts)) > 1:
            pick |= {r["run_id"] for r in runs}
    return sorted(pick)


def disagreements(first: dict[str, Judgement], second: dict[str, Judgement]) -> list[str]:
    return sorted(rid for rid in first if rid in second and
                  (first[rid].points() != second[rid].points() or first[rid].verdict != second[rid].verdict))


MEANING_VERSION = 1
MEANING_FIELDS = ("answer", "value", "unit", "items", "basis")
GROUND_SCOPE = {"edited": "The ground truth describes the firmware working tree as it is on disk, which holds an uncommitted edit "
                          "that this answer depends on.",
                "fresh": "The ground truth describes the firmware working tree as it is on disk; for this fact it matches the "
                         "pinned build."}


def meaning_input(question: dict, block: dict) -> str:
    verdict = "yes" if question["expect"]["value"] else "no"
    scope = GROUND_SCOPE.get(question.get("fresh") or "", "")
    shown = {k: block.get(k) for k in MEANING_FIELDS if block.get(k) not in (None, "", [], {})}
    return (f"## Question\n\n{question['q']}\n\n## Ground truth\n\n{verdict}. {question['truth']}\n\n"
            + (f"{scope}\n\n" if scope else "")
            + f"## The answer\n\n{json.dumps(shown, ensure_ascii=False)}\n")


def meaning_key(prompt: str, model: str) -> str:
    system = (PROMPTS / "meaning.md").read_text()
    return hashlib.sha256(json.dumps(["meaning", MEANING_VERSION, model, system, prompt]).encode()).hexdigest()


def parse_meaning(text: str, judged_text: str) -> tuple[bool, str, bool]:
    body = text.strip()
    blocks = fenced_blocks(body)
    if blocks:
        body = blocks[-1][1]
    start = body.find("{")
    data = json.JSONDecoder().raw_decode(body[start:])[0] if start >= 0 else {}
    if not isinstance(data.get("matches"), bool):
        raise ValueError("the judge's reply has no matches flag")
    q = data.get("quote")
    quoted = isinstance(q, str) and bool(q.strip()) and _norm(q) in _norm(judged_text)
    return data["matches"], str(data.get("asserts") or ""), quoted


def meaning(question: dict, block: dict, model: str, caller: Caller | None, cache_dir: Path) -> Judgement:
    prompt = meaning_input(question, block)
    path = Path(cache_dir) / f"{meaning_key(prompt, model)}.json"
    if path.exists():
        d = json.loads(path.read_text())
        return Judgement(d["verdict"], d["must"], d["must_not"], d.get("quotes_ok", []), model, d.get("cost_usd"), True,
                         reading=d.get("reading", ""))
    if caller is None:
        return Judgement("unjudged", [], [], model=model, error="not judged yet")
    judged = json.dumps({k: block.get(k) for k in MEANING_FIELDS}, ensure_ascii=False)
    try:
        reply, cost = caller(prompt, (PROMPTS / "meaning.md").read_text(), model)
        matches, reading, quoted = parse_meaning(reply, judged)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as err:
        return Judgement("invalid", [], [], model=model, error=str(err)[:200])
    if not quoted:
        return Judgement("invalid", [matches], [], [False], model, cost, error="the quote is not in the answer", reading=reading)
    j = Judgement(CORRECT if matches else WRONG, [matches], [], [True], model, cost, reading=reading)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(j.to_json()))
    return j


def meaning_grader(model: str, caller: Caller | None, cache_dir: Path):
    def grade(question: dict, block: dict) -> str | None:
        j = meaning(question, block, model, caller, cache_dir)
        return j.verdict if j.verdict in (CORRECT, WRONG) else None
    return grade
