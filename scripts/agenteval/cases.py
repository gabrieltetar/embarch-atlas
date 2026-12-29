from __future__ import annotations

import hashlib
import json
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import answer as ans
from . import golden as golden_mod
from .judge import Caller, _norm
from .metrics import PAIRED_MIN, PASSED, RED, REPORTED, capped, family_of

SIDES = ("design", "schematic", "firmware")
KINDS = ("history", "document")
REQUIRED = ("id", "sample", "split", "kind", "pair", "state", "build", "area", "finding", "rubric", "scored")
OPTIONAL = ("why", "tags")
KNOWLEDGE = "knowledge"
PINNED = "pinned"
JOINER = "and"
CASE_ID = re.compile(r"^(?P<sample>.+)-C\d+$")
RAISED, MISSED, UNJUDGED, INVALID = "correct", "wrong", "unjudged", "invalid"
GRADED = (RAISED, MISSED)
JUDGE_VERSION = 1
REQUEST = "Review this area of the board and its firmware for disagreements between its sources:\n\n{area}\n"
FINDING_FIELDS = ("what", "sources", "confidence")
SOURCE_FIELDS = ("source", "cite", "says")
NO_FROZEN = "no frozen design at this state"
SECOND_LOOK = "second look"
POOLED = "cross-side, pooled"


class TaskError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass
class TaskSet:
    path: Path
    sha256: str
    tasks: list[dict]
    warnings: list[str] = field(default_factory=list)

    def by_id(self) -> dict[str, dict]:
        return {t["id"]: t for t in self.tasks}

    def in_splits(self, splits: list[str] | None) -> list[dict]:
        try:
            return golden_mod.select(self.tasks, splits)
        except golden_mod.GoldenError as e:
            raise TaskError(e.problems) from None


def sides(pair: str) -> list[str] | None:
    words = [w for w in str(pair).split("-") if w != JOINER]
    if len(words) < 2 or any(w not in SIDES for w in words):
        return None
    return words


def cross_side(pair: str) -> bool:
    return len(set(sides(pair) or [])) >= 2


def _text(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def row_problems(row: dict) -> list[str]:
    out = [f"lacks {k}" for k in REQUIRED if k not in row]
    rid = row.get("id")
    m = CASE_ID.match(str(rid)) if _text(rid) else None
    if "id" in row and not m:
        out.append(f"id {rid!r} is not <sample>-C<number>")
    if "sample" in row and not _text(row["sample"]):
        out.append("sample is not a name")
    elif m and m.group("sample") != row.get("sample"):
        out.append(f"id {rid} does not start with its sample {row.get('sample')!r}")
    if "split" in row and row["split"] not in golden_mod.SPLITS:
        out.append(f"split {row['split']!r} is not one of {', '.join(golden_mod.SPLITS)}")
    if "kind" in row and row["kind"] not in KINDS:
        out.append(f"kind {row['kind']!r} is not one of {', '.join(KINDS)}")
    if "pair" in row and sides(row["pair"]) is None:
        out.append(f"pair {row['pair']!r} is not two or more of {', '.join(SIDES)} joined by - (or -and-)")
    if "state" in row and not (_text(row["state"]) and not re.search(r"\s", row["state"])):
        out.append("state is not a commit")
    for k in ("area", "finding"):
        if k in row and not _text(row[k]):
            out.append(f"{k} is not a sentence")
    if "rubric" in row:
        r = row["rubric"]
        if not isinstance(r, dict) or set(r) != {"must", "must_not"}:
            out.append("rubric is not {must, must_not}")
        else:
            if not (isinstance(r["must"], list) and r["must"] and all(_text(x) for x in r["must"])):
                out.append("rubric must is not a non-empty list of points")
            if not (isinstance(r["must_not"], list) and all(_text(x) for x in r["must_not"])):
                out.append("rubric must_not is not a list of points")
    if "scored" in row:
        if not isinstance(row["scored"], bool):
            out.append("scored is not true or false")
        elif not row["scored"] and not _text(row.get("why")):
            out.append("scored is false with no why")
    if "build" in row:
        b = row["build"]
        if b is not None and not _text(b):
            out.append("build is not a folder or null")
        if b is None and row.get("scored") is True:
            out.append("build is null on a scored case")
    if "tags" in row and not (isinstance(row["tags"], list) and all(_text(x) for x in row["tags"])):
        out.append("tags is not a list of words")
    if _text(row.get("area")) and _text(row.get("finding")) and _norm(row["finding"]) in _norm(row["area"]):
        out.append("area holds the finding")
    return out


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path: Path) -> TaskSet:
    path = Path(path)
    problems: list[str] = []
    warnings: list[str] = []
    tasks: list[dict] = []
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
        problems += [f"line {n} ({rid}): {p}" for p in row_problems(row)]
        extra = sorted(set(row) - set(REQUIRED) - set(OPTIONAL))
        if extra:
            warnings.append(f"line {n} ({rid}): keys the runner does not read: {', '.join(extra)}")
        if rid in seen:
            problems.append(f"line {n} ({rid}): id already used on line {seen[rid]}")
        seen.setdefault(rid, n)
        tasks.append(row)
    if not tasks and not problems:
        problems.append("no cases")
    if problems:
        raise TaskError(problems)
    return TaskSet(path, sha256(path), tasks, warnings)


def shared_areas(tasks: list[dict]) -> list[list[str]]:
    by: dict[tuple, list[str]] = defaultdict(list)
    for t in tasks:
        by[(t["sample"], t["state"], _norm(t["area"]))].append(t["id"])
    return [ids for ids in by.values() if len(ids) > 1]


def counts(tasks: list[dict]) -> dict[str, Counter]:
    return {
        "sample": Counter(t["sample"] for t in tasks),
        "split": Counter(golden_mod.split_of(t) for t in tasks),
        "kind": Counter(t["kind"] for t in tasks),
        "pair": Counter(t["pair"] for t in tasks),
        "side": Counter("cross-side" if cross_side(t["pair"]) else "same-side" for t in tasks),
        "scored": Counter("scored" if t["scored"] else "not scored" for t in tasks),
        "tags": Counter(x for t in tasks for x in t.get("tags") or []),
        "build": Counter("null" if t["build"] is None else PINNED if t["build"] == PINNED else "a folder" for t in tasks),
    }


def _line(name: str, c: Counter) -> str:
    return f"{name}: " + (", ".join(f"{k} {v}" for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))) or "-")


def summary(ts: TaskSet) -> str:
    tasks = ts.tasks
    out = [f"{len(tasks)} cases, sha256 {ts.sha256}"]
    out += [_line(k, c) for k, c in counts(tasks).items()]
    states = {(t["sample"], t["state"]) for t in tasks}
    hist = {(t["sample"], t["state"]) for t in tasks if t["kind"] == "history"}
    out.append(f"states: {len(states)} ({len(hist)} holding a history case)")
    out.append("scored cases per split and pair: " + (", ".join(
        f"{s} {p} {n}" for (s, p), n in sorted(Counter((golden_mod.split_of(t), t["pair"]) for t in tasks if t["scored"]).items()))
        or "-"))
    unscored = [t["id"] for t in tasks if not t["scored"]]
    out.append("not scored: " + (", ".join(unscored) or "none"))
    shared = shared_areas(tasks)
    out.append(f"areas shared at one state: {len(shared)}" + (f" ({'; '.join(', '.join(s) for s in shared)})" if shared else ""))
    out += [f"warning: {w}" for w in ts.warnings]
    return "\n".join(out) + "\n"


def request_text(task: dict) -> str:
    return REQUEST.format(area=task["area"].strip())


def _source(s) -> dict:
    if isinstance(s, dict):
        return {k: str(s.get(k) or "") for k in SOURCE_FIELDS}
    return {"source": str(s), "cite": "", "says": ""}


def normalise_finding(raw: dict) -> dict:
    srcs = raw.get("sources")
    conf = str(raw.get("confidence") or "").strip().lower()
    return {"what": str(raw.get("what") or ""),
            "sources": [_source(s) for s in srcs] if isinstance(srcs, list) else [],
            "confidence": conf if conf in ans.CONFIDENCE else None}


def extract(text: str) -> ans.Extracted:
    blocks = [(lang, body) for lang, body in ans.fenced_blocks(text) if lang in ("", "json")]
    if not blocks:
        return ans.Extracted(None, ans.NO_ANSWER, "no fenced JSON block")
    try:
        raw = json.loads(blocks[-1][1])
    except ValueError as e:
        return ans.Extracted(None, ans.NO_ANSWER, f"the last block is not JSON: {e.msg}")
    if not isinstance(raw, dict) or not isinstance(raw.get("findings"), list):
        return ans.Extracted(None, ans.NO_ANSWER, "the last block has no findings list")
    found = [normalise_finding(f) for f in raw["findings"] if isinstance(f, dict)]
    return ans.Extracted({"findings": found, "basis": str(raw.get("basis") or "")}, None,
                         f"{len(found)} finding(s) in block {len(blocks)} of {len(blocks)}")


def findings_of(block: dict | None) -> list[dict]:
    return list((block or {}).get("findings") or [])


@dataclass
class CaseJudgement:
    verdict: str
    match: int | None
    must: list[bool]
    must_not: list[bool]
    listed: int
    quotes_ok: list[bool] = field(default_factory=list)
    model: str = ""
    cost_usd: float | None = None
    cached: bool = False
    error: str | None = None

    @property
    def others(self) -> int:
        return self.listed - (1 if self.verdict == RAISED else 0)

    def to_json(self) -> dict:
        return {"verdict": self.verdict, "match": self.match, "must": self.must, "must_not": self.must_not,
                "listed": self.listed, "others": self.others, "quotes_ok": self.quotes_ok, "model": self.model,
                "cost_usd": self.cost_usd, "cached": self.cached, "error": self.error}


def listed_text(found: list[dict]) -> str:
    return "\n".join(f"{i}. {json.dumps(f, ensure_ascii=False)}" for i, f in enumerate(found, 1)) or "(none)"


def judge_input(task: dict, block: dict) -> str:
    r = task["rubric"]
    must = "\n".join(f"{i}. {p}" for i, p in enumerate(r["must"], 1))
    must_not = "\n".join(f"{i}. {p}" for i, p in enumerate(r["must_not"], 1)) or "(none)"
    return (f"## The area under review\n\n{task['area']}\n\n## The known disagreement\n\n{task['finding']}\n\n"
            f"## Rubric: must\n\n{must}\n\n## Rubric: must not\n\n{must_not}\n\n"
            f"## The listed disagreements\n\n{listed_text(findings_of(block))}\n")


def judge_system() -> str:
    return (ans.PROMPTS / "case-judge.md").read_text()


def cache_key(prompt: str, model: str) -> str:
    return hashlib.sha256(json.dumps(["case", JUDGE_VERSION, model, judge_system(), prompt]).encode()).hexdigest()


def parse_reply(text: str, n_must: int, n_must_not: int, found: list[dict]) -> tuple[int | None, list[bool], list[bool], list[bool]]:
    body = text.strip()
    blocks = ans.fenced_blocks(body)
    if blocks:
        body = blocks[-1][1]
    start = body.find("{")
    data = json.JSONDecoder().raw_decode(body[start:])[0] if start >= 0 else {}
    if not isinstance(data, dict) or "must" not in data or "match" not in data:
        raise ValueError("the judge's reply has no match and must list")
    match = data.get("match")
    if not (isinstance(match, int) and not isinstance(match, bool) and 1 <= match <= len(found)):
        match = None
    hay = _norm(json.dumps(found[match - 1], ensure_ascii=False)) if match else ""

    def points(key: str, n: int, strict: bool) -> tuple[list[bool], list[bool]]:
        met, ok = [False] * n, [True] * n
        for item in data.get(key) or []:
            if not isinstance(item, dict):
                continue
            i = item.get("point")
            if not isinstance(i, int) or not 1 <= i <= n:
                continue
            m = item.get("met") is True and match is not None
            q = item.get("quote")
            quoted = isinstance(q, str) and bool(q.strip()) and _norm(q) in hay
            ok[i - 1] = quoted or not m
            met[i - 1] = m and (quoted or not strict)
        return met, ok

    must, ok_a = points("must", n_must, True)
    must_not, ok_b = points("must_not", n_must_not, False)
    return match, must, must_not, ok_a + ok_b


def verdict_of(match: int | None, must: list[bool], must_not: list[bool]) -> str:
    return RAISED if match is not None and all(must) and not any(must_not) else MISSED


def judge_case(task: dict, block: dict, model: str, caller: Caller, cache_dir: Path) -> CaseJudgement:
    r = task["rubric"]
    n_must, n_not = len(r["must"]), len(r["must_not"])
    found = findings_of(block)
    if not found:
        return CaseJudgement(MISSED, None, [False] * n_must, [False] * n_not, 0, model=model)
    prompt = judge_input(task, block)
    path = Path(cache_dir) / f"{cache_key(prompt, model)}.json"
    if path.exists():
        d = json.loads(path.read_text())
        return CaseJudgement(d["verdict"], d["match"], d["must"], d["must_not"], d["listed"], d.get("quotes_ok", []), model,
                             d.get("cost_usd"), True)
    try:
        reply, cost = caller(prompt, judge_system(), model)
        match, must, must_not, ok = parse_reply(reply, n_must, n_not, found)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as err:
        return CaseJudgement(INVALID, None, [False] * n_must, [False] * n_not, len(found), model=model, error=str(err)[:200])
    j = CaseJudgement(verdict_of(match, must, must_not), match, must, must_not, len(found), ok, model, cost)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(j.to_json()))
    return j


def load_judged(path: Path) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = defaultdict(dict)
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            out[d["run_id"]][d["model"]] = d["judgement"]
    return out


def first_reading(rec: dict, judged: dict[str, dict[str, dict]], first: str) -> dict | None:
    for j in (rec.get("judge"), judged.get(rec["run_id"], {}).get(first)):
        if j and j.get("verdict") in GRADED:
            return j
    return None


def disagree(a: dict, b: dict) -> bool:
    return (a["verdict"] != b["verdict"] or a.get("match") != b.get("match")
            or a.get("must", []) + a.get("must_not", []) != b.get("must", []) + b.get("must_not", []))


def reading(rec: dict, judged: dict[str, dict[str, dict]], first: str, second: str) -> tuple[str, str | None, dict | None]:
    if rec.get("status") != "valid":
        return rec.get("verdict") or INVALID, None, None
    j1 = first_reading(rec, judged, first)
    if j1 is None:
        return UNJUDGED, None, None
    j2 = judged.get(rec["run_id"], {}).get(second)
    if j2 and j2.get("verdict") in GRADED and disagree(j1, j2):
        return j2["verdict"], f"{SECOND_LOOK}, {second}", j2
    return j1["verdict"], f"judge, {first}", j1


def disagreements(records: dict[str, dict], judged: dict[str, dict[str, dict]], first: str, second: str) -> list[str]:
    out = []
    for rid, rec in records.items():
        j1, j2 = first_reading(rec, judged, first), judged.get(rid, {}).get(second)
        if j1 and j2 and j2.get("verdict") in GRADED and disagree(j1, j2):
            out.append(rid)
    return sorted(out)


def resolve(records: dict[str, dict], tasks: dict[str, dict], judged: dict[str, dict[str, dict]], first: str,
            second: str) -> list[dict]:
    out = []
    for rid in sorted(records):
        r = dict(records[rid])
        t = tasks.get(r.get("case"))
        if t is None:
            continue
        verdict, source, j = reading(r, judged, first, second)
        r["verdict"], r["verdict_from"] = verdict, source
        if j is not None:
            r["first_judge"] = first_reading(r, judged, first)
            r["judge"] = j
        r["others"] = j.get("others") if j else None
        r["pair"], r["kind"], r["split"], r["sample"] = t["pair"], t["kind"], golden_mod.split_of(t), t["sample"]
        r["tags"] = list(t.get("tags") or [])
        out.append(r)
    return out


def _tokens(r: dict) -> int:
    t = (r.get("metrics") or {}).get("tokens") or {}
    return sum(int(t.get(k) or 0) for k in ("input", "output", "cache_write", "cache_read"))


def _cost(r: dict) -> float:
    return float((r.get("metrics") or {}).get("cost_usd") or 0)


def _median(xs: list[float]) -> float | None:
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f} %" if b else "-"


def _money(x: float | None) -> str:
    return "-" if x is None else f"${x:.3f}"


@dataclass
class CaseSet:
    name: str
    family: str
    runs: list[dict]
    tasks: list[dict]
    baseline: str = "A"
    frozen: str | None = None
    labels: dict[str, str] = field(default_factory=dict)
    absent: list[tuple[str, str]] = field(default_factory=list)
    second: list[str] = field(default_factory=list)
    tasks_path: Path | None = None
    tasks_sha256: str = ""
    splits: list[str] = field(default_factory=list)


@dataclass
class Comparison:
    arm: str
    against: str
    pair: str
    model: str
    paired: int
    cases: int
    raised: int
    raised_against: int

    @property
    def counted(self) -> bool:
        return self.paired >= PAIRED_MIN

    @property
    def beats(self) -> bool:
        return self.raised > self.raised_against

    def result(self, gated: bool) -> str:
        if not self.paired:
            return "reported, no paired run"
        if not gated:
            return "reported, " + ("beats" if self.beats else "does not beat")
        if not self.counted:
            return f"reported (under {PAIRED_MIN} paired runs)"
        return "beats" if self.beats else "does not beat"


def graded(runs: list[dict]) -> list[dict]:
    return [r for r in runs if r.get("verdict") in GRADED]


def compare(runs: list[dict], arm: str, against: str, pairs: set[str], model: str, label: str) -> Comparison:
    def keyed(a: str) -> dict[tuple, dict]:
        return {(r["case"], r["repeat"]): r for r in graded(runs)
                if r["arm"] == a and r["pair"] in pairs and family_of(r["model_alias"]) == model}
    x, y = keyed(arm), keyed(against)
    both = sorted(set(x) & set(y))
    return Comparison(arm, against, label, model, len(both), len({k[0] for k in both}),
                      sum(1 for k in both if x[k]["verdict"] == RAISED), sum(1 for k in both if y[k]["verdict"] == RAISED))


def tagged(t: dict, tag: str | None) -> bool:
    return tag is not None and tag in (t.get("tags") or [])


class Family:
    def __init__(self, sets: list[CaseSet], drop: str | None = None):
        self.sets = sets
        self.drop = drop
        self.name = sets[0].family
        self.runs = [r for s in sets for r in s.runs if not tagged(r, drop)]
        self.tasks = [t for s in sets for t in s.tasks if not tagged(t, drop)]
        self.baseline = sets[0].baseline
        self.frozen = next((s.frozen for s in sets if s.frozen), None)
        self.labels = {k: v for s in sets for k, v in s.labels.items()}
        self.arms = sorted({r["arm"] for r in self.runs}, key=lambda a: (a != self.baseline, a != self.frozen, a))
        self.models = sorted({family_of(r["model_alias"]) for r in self.runs}, key=lambda m: (m != "sonnet", m))

    def scored(self) -> list[dict]:
        return [t for t in self.tasks if t["scored"]]

    def pairs(self) -> list[tuple[str, int]]:
        c = Counter(t["pair"] for t in self.scored())
        return sorted(c.items(), key=lambda kv: (not cross_side(kv[0]), -kv[1], kv[0]))

    def cross_pairs(self) -> list[str]:
        return [p for p, _ in self.pairs() if cross_side(p)]

    def cross_cases(self) -> int:
        return sum(n for p, n in self.pairs() if cross_side(p))

    def against(self, arm: str) -> list[str]:
        out = [self.baseline]
        if self.frozen and arm != self.frozen and self.frozen in self.arms:
            out.append(self.frozen)
        return out

    def comparisons(self, arm: str) -> list[Comparison]:
        pooled = set(self.cross_pairs())
        return [compare(self.runs, arm, a, pooled, m, POOLED) for a in self.against(arm) for m in self.models]

    def per_pair(self, arm: str) -> list[Comparison]:
        return [compare(self.runs, arm, a, {p}, m, p) for p in self.cross_pairs() for a in self.against(arm) for m in self.models]

    def gap(self, arm: str) -> str:
        """The part of the bar these runs cannot check, if any."""
        if not self.cross_pairs():
            return "no cross-side scored case"
        if arm != self.frozen and (self.frozen is None or self.frozen not in self.arms):
            return "no frozen design in this run, so the bar's second baseline cannot be checked"
        return ""

    def status(self, arm: str) -> tuple[str, str]:
        if not self.cross_pairs():
            return REPORTED, self.gap(arm)
        cs = self.comparisons(arm)
        lost = [c for c in cs if c.counted and not c.beats]
        if lost:
            return RED, "; ".join(f"{c.model}: {c.raised} against {c.against}'s {c.raised_against} on {c.paired} paired runs" for c in lost)
        thin = [c for c in cs if not c.counted]
        if self.gap(arm):
            return REPORTED, self.gap(arm)
        if thin:
            return REPORTED, "; ".join(f"{c.model} against {c.against}: {c.paired} paired runs" for c in thin)
        return PASSED, "beats " + " and ".join(self.against(arm)) + " on the cross-side cases pooled, each model"


def arm_name(arm: str, labels: dict[str, str]) -> str:
    return f"{arm} ({labels[arm]})" if arm in labels else arm


def cell(f: Family, arm: str, pairs: set[str], model: str) -> list[dict]:
    return [r for r in f.runs if r["arm"] == arm and r["pair"] in pairs and family_of(r["model_alias"]) == model]


def share(rs: list[dict]) -> tuple[int, int]:
    g = graded(rs)
    return sum(1 for r in g if r["verdict"] == RAISED), len(g)


def share_rows(f: Family, bare: Family) -> list[str]:
    cases_bare = dict(bare.pairs())
    rows = [(POOLED, set(f.cross_pairs()), f.cross_cases(), bare.cross_cases())]
    rows += [(pair, {pair}, n, cases_bare.get(pair, 0)) for pair, n in f.pairs()]
    out = [f"| Pair | Scored cases | Arm | Model | Raised | Graded | Share | Cases without {KNOWLEDGE} | Raised | Graded | Share "
           "| Capped | Invalid | Other findings, mean |",
           "|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for pair, pairs, n, n_bare in rows:
        for arm in f.arms:
            for m in f.models:
                rs = cell(f, arm, pairs, m)
                if not rs:
                    continue
                raised, g = share(rs)
                raised_b, g_b = share(cell(bare, arm, pairs, m))
                others = [r["others"] for r in graded(rs) if isinstance(r.get("others"), int)]
                out.append(f"| {pair} | {n} | {arm} | {m} | {raised} | {g} | {_pct(raised, g)} | {n_bare} | "
                           f"{raised_b} | {g_b} | {_pct(raised_b, g_b)} | {sum(1 for r in rs if capped(r))} | "
                           f"{sum(1 for r in rs if r.get('verdict') == INVALID)} | "
                           f"{(sum(others) / len(others)) if others else 0:.1f} |")
    return out


def bar_rows(f: Family) -> list[str]:
    out = ["| Arm | Against | Cases | Model | Paired runs | Paired cases | Raised | Raised, against | Result |",
           "|---|---|---|---|---:|---:|---:|---:|---|"]
    for arm in f.arms:
        if arm == f.baseline:
            continue
        for c, gated in [(c, True) for c in f.comparisons(arm)] + [(c, False) for c in f.per_pair(arm)]:
            out.append(f"| {arm} | {c.against} | {c.pair} | {c.model} | {c.paired} | {c.cases} | {c.raised} | "
                       f"{c.raised_against} | {c.result(gated)} |")
    return out


def cost_rows(f: Family) -> list[str]:
    out = ["| Arm | Model | Runs | Raised | $ per raised case | Median $ per case | Median total tokens | Median tool calls | Capped |",
           "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for arm in f.arms:
        for m in f.models:
            rs = [r for r in f.runs if r["arm"] == arm and family_of(r["model_alias"]) == m]
            if not rs:
                continue
            kept = [r for r in rs if not capped(r) and r.get("verdict") != INVALID]
            raised = sum(1 for r in rs if r["verdict"] == RAISED)
            spend = sum(_cost(r) for r in kept)
            tools = [sum(((r.get("metrics") or {}).get("tool_calls") or {}).values()) for r in kept]
            tok = _median([_tokens(r) for r in kept])
            out.append(f"| {arm} | {m} | {len(rs)} | {raised} | {_money(spend / raised if raised else None)} | "
                       f"{_money(_median([_cost(r) for r in kept]))} | {'-' if tok is None else f'{tok / 1000:.1f}k'} | "
                       f"{'-' if not tools else f'{_median(tools):g}'} | {sum(1 for r in rs if capped(r))} |")
    return out


def detail_rows(s: CaseSet, local: bool) -> list[str]:
    by: dict[str, list[dict]] = defaultdict(list)
    for r in s.runs:
        by[r["case"]].append(r)
    out = []
    for t in sorted(s.tasks, key=lambda t: t["id"]):
        rs = sorted(by.get(t["id"], []), key=lambda r: r["run_id"])
        verdicts = ", ".join(f"{r['arm']}.{r['model_alias']}.r{r['repeat']} "
                             f"{'raised' if r['verdict'] == RAISED else 'missed' if r['verdict'] == MISSED else r['verdict']}"
                             + (f" +{r['others']}" if isinstance(r.get("others"), int) and r["others"] else "")
                             for r in rs) or ("not scored: " + str(t.get("why") or "") if not t["scored"] else "no run")
        tags = "".join(f", {x}" for x in t.get("tags") or [])
        head = f"- {t['id']} ({golden_mod.split_of(t)}, {t['kind']}, {t['pair']}{tags}, at {t['state'][:12]}): {verdicts}"
        out.append(head)
        if local and not golden_mod.sealed(t):
            out.append(f"  - area: {t['area']}")
            out.append(f"  - finding: {t['finding']}")
    return out


def render(sets: list[CaseSet], local: bool = True, head: list[str] | None = None) -> str:
    fams: dict[str, list[CaseSet]] = defaultdict(list)
    for s in sets:
        fams[s.family].append(s)
    out = ["# D11: the mismatch catch rate", ""]
    out += head or []
    out.append(f"A case is **raised** when one listed disagreement meets every must point of its rubric and no must-not "
               f"point; where the second look and the first judge disagree, the second look's reading is the verdict. "
               f"The bar, per family and model: a component raises more cases than both baselines (no component and the "
               f"frozen design, in the same run) on the family's cross-side scored cases pooled (every pair but the "
               f"same-side ones), on the paired runs (one case, model and repeat graded in both arms), so the frozen design "
               f"is compared on the cases where it ran. A pooled comparison holding fewer than {PAIRED_MIN} paired runs is "
               f"reported, not passed or red. The rows per pair, and every same-side pair, are reported only.")
    for s in sets:
        out.append("")
        out.append(f"- {s.name}: tasks {s.tasks_path or '-'} sha256 {s.tasks_sha256[:16] or '-'}, splits "
                   f"{', '.join(s.splits) or 'all rows'}; {sum(1 for t in s.tasks if t['scored'])} scored of {len(s.tasks)}; "
                   f"{len(s.runs)} final runs" + (f"; second-look disagreements: {', '.join(s.second)}" if s.second else ""))
    for name, group in sorted(fams.items()):
        f, bare = Family(group), Family(group, drop=KNOWLEDGE)
        n_tagged = len(f.scored()) - len(bare.scored())
        out += ["", f"## {name} ({', '.join(s.name for s in group)})", "", "### Share of scored cases raised", "",
                f"{n_tagged} scored case(s) are tagged {KNOWLEDGE} (a source outside the view); every share is given with "
                f"and without them.", ""]
        out += share_rows(f, bare)
        for fam, title in ((f, "every scored case"), (bare, f"without the {KNOWLEDGE}-tagged cases")):
            out += ["", f"### The bar, cross-side cases pooled: {title}", ""]
            if any(a != fam.baseline for a in fam.arms):
                out += bar_rows(fam)
                out.append("")
                for arm in fam.arms:
                    if arm != fam.baseline:
                        st, why = fam.status(arm)
                        out.append(f"- **D11, {arm_name(arm, fam.labels)}, {title}**: {st}: {why}")
            else:
                out.append("Only the no-component arm ran: nothing to compare.")
        out += ["", "### Cost", ""]
        out += cost_rows(f)
        absent = [(c, a) for s in group for c, a in s.absent]
        if absent:
            out += ["", f"### Not run: {NO_FROZEN}", ""]
            arms = sorted({a for _, a in absent})
            for a in arms:
                ids = sorted(c for c, x in absent if x == a)
                out.append(f"- arm {a}: {len(ids)} cases ({', '.join(ids)})")
        out += ["", "### Per case", ""]
        if local:
            out.append("Confirm and vault cases show their id and verdicts only.")
        for s in group:
            out += detail_rows(s, local)
    return "\n".join(out) + "\n"
