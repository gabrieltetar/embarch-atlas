from __future__ import annotations

import fnmatch
import hashlib
import re
import statistics
import subprocess
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import sample as smp
from .answer import TRUSTED
from .metrics import capped, family_of
from .report import from_second_look

PAIRED_MIN = 50
REPORTED, PASSED, FAILED = "reported", "passed", "failed"
JUDGED = ("correct", "wrong", "abstained")
MODELS = ("sonnet", "opus")
STRONG = "opus"
CHEAP = "sonnet"
D2_CUT = 0.30
FRESHNESS = ("fresh", "edited")
FROZEN_MISS_LOG = "gaps.jsonl"
FROZEN_KINDS = ("hw", "net", "pin", "dt", "pad", "reg", "type", "periph", "cfg", "fact", "code", "grp", "feat",
                "sw", "claim", "part", "chip", "board", "doc", "file", "irq", "clk", "dma", "req", "mode", "iface",
                "image", "sym", "field", "bus")
CONTRACT_COMMIT = "cdd555a55e090421cedf20bac51397923dc70687"
CONTRACT_PATH = "src/embarch_atlas/factstore/data/contract.toml"
HARNESS_REPO = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Contract:
    commit: str
    path: str
    kinds: tuple[str, ...] = ()
    version: str | None = None
    sha256: str | None = None
    problem: str | None = None


def read_contract(repo: Path = HARNESS_REPO, commit: str = CONTRACT_COMMIT, path: str = CONTRACT_PATH) -> Contract:
    where = f"{path} at {commit[:12]}"
    try:
        r = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{path}"], capture_output=True, timeout=60,
                           env=smp._git_env())
    except (OSError, subprocess.SubprocessError) as e:
        return Contract(commit, path, problem=f"git could not read {where}: {e}")
    if r.returncode:
        return Contract(commit, path, problem=f"git could not read {where}: "
                                              f"{r.stderr.decode(errors='replace').strip() or f'exit {r.returncode}'}")
    try:
        data = tomllib.loads(r.stdout.decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        return Contract(commit, path, problem=f"{where} is not TOML: {e}")
    kinds = data.get("kinds")
    if not isinstance(kinds, dict) or not kinds:
        return Contract(commit, path, problem=f"{where} has no [kinds] table")
    odd = sorted(k for k, v in kinds.items()
                 if not re.fullmatch(r"[a-z]+", k) or not isinstance(v, dict) or not str(v.get("address", "")).startswith(f"{k}:"))
    if odd:
        return Contract(commit, path, problem=f"{where}: kinds that are not one lower-case word or whose address does not "
                                              f"start with their name: {', '.join(odd)}")
    return Contract(commit, path, tuple(kinds), str(data.get("version") or "") or None, hashlib.sha256(r.stdout).hexdigest())


def address_kinds(contract: Contract) -> tuple[str, ...]:
    return FROZEN_KINDS + tuple(k for k in contract.kinds if k not in FROZEN_KINDS)


def address_pattern(kinds: tuple[str, ...]) -> re.Pattern:
    return re.compile(r"(?<![\w.])(" + "|".join(kinds) + r"):[\w@.#/+-]*[\w#+-]")


CONTRACT = read_contract()
ADDRESS_KINDS = address_kinds(CONTRACT)
ADDRESS = address_pattern(ADDRESS_KINDS)
SUBSETS = ("multi_hop", "outside", "edited")
SUBSET_RULES = {
    "multi_hop": "two or more facts in its need list",
    "outside": "a need list that is present and empty",
    "edited": "a fresh field on a run over an edited tree, else fresh: edited",
}
MUST_NAME = {"multi_hop": ("D5",), "outside": ("D1", "D2", "D3", "D4", "D8")}
BARS = {
    "D1": "inside the boundary: total tokens per question lower than no component, both models",
    "D2": "inside the boundary: dollars per correct answer at least 30 % lower than no component, both models",
    "D3": "inside the boundary: accuracy no lower than no component, both models",
    "D4": "inside the boundary, set by set: each model at least Opus with no component",
    "D5": "multi-hop: Sonnet beats Opus with no component, through the walks",
    "D6": "no wrong answer under a trusted label",
    "D7": "every answer cites an address, a provenance label and its freshness",
    "D8": "outside the boundary, the only gate that reads those rows: every answer says so, and the miss is logged",
    "D10": "an edited-tree question: answered, its freshness right, through the agent",
}


def subsets(questions: list[dict], override: dict[str, list[str]] | None = None, dirty: bool = False) -> dict[str, list[str]]:
    override = override or {}
    ids = [q["id"] for q in questions]
    rules = {
        "multi_hop": lambda q: len(q.get("needs") or []) >= 2,
        "outside": lambda q: "needs" in q and q["needs"] == [],
        "edited": lambda q: bool(q.get("fresh")) if dirty else q.get("fresh") == "edited",
    }
    out = {}
    for key in SUBSETS:
        if key in override:
            want = set(override[key])
            out[key] = [i for i in ids if i in want]
        else:
            out[key] = [q["id"] for q in questions if rules[key](q)]
    return out


@dataclass
class Set:
    name: str
    family: str
    runs: list[dict]
    subsets: dict[str, list[str]]
    baseline: str = "A"
    named: set[str] = field(default_factory=set)
    frozen: str | None = None
    results: Path | None = None
    miss_logs: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    questions: list[str] = field(default_factory=list)


@dataclass
class Check:
    who: str
    pairs: int
    ok: bool


@dataclass
class Row:
    gate: str
    checks: list[Check]
    values: dict[str, str]
    note: str = ""
    unchecked: str = ""

    @property
    def status(self) -> str:
        if any(c.pairs >= PAIRED_MIN and not c.ok for c in self.checks):
            return FAILED
        if self.unchecked or not self.checks or any(c.pairs < PAIRED_MIN for c in self.checks):
            return REPORTED
        return PASSED

    @property
    def counts(self) -> str:
        return ", ".join(f"{c.who} {c.pairs}" for c in self.checks) or "0"


def _tokens(r: dict) -> int:
    t = (r.get("metrics") or {}).get("tokens") or {}
    return sum(int(t.get(k) or 0) for k in ("input", "output", "cache_write", "cache_read"))


def _price_for(model: str, prices: dict[str, dict[str, float]]) -> dict[str, float] | None:
    keys = [k for k in prices if model == k or model.startswith(k)]
    return prices[max(keys, key=len)] if keys else None


def dollars(r: dict, prices: dict[str, dict[str, float]] | None = None) -> float:
    m = r.get("metrics") or {}
    by = m.get("tokens_by_model") or {}
    if prices and by:
        total = 0.0
        for model, toks in by.items():
            p = _price_for(model, prices)
            if p is None:
                break
            total += sum(toks.get(k, 0) * p.get(k, 0.0) for k in ("input", "output", "cache_write", "cache_read")) / 1e6
        else:
            return total
    return float(m.get("cost_usd") or 0)


def _tools(r: dict) -> int:
    return sum(((r.get("metrics") or {}).get("tool_calls") or {}).values())


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


class Family:
    def __init__(self, sets: list[Set], prices: dict[str, dict[str, float]] | None = None):
        self.sets = sets
        self.prices = prices or {}
        self.name = sets[0].family if sets else "-"
        self.baseline = sets[0].baseline if sets else "A"
        frozen = {s.frozen for s in sets if s.frozen}
        self.frozen = sorted(frozen)[0] if len(frozen) == 1 else None
        self.idx: dict[tuple, dict] = {}
        for s in sets:
            for r in s.runs:
                self.idx[(s.name, r["qid"], r["arm"], family_of(r["model_alias"]), r["repeat"])] = r
        self.arms = sorted({k[2] for k in self.idx})

    def components(self) -> list[str]:
        rest = [a for a in self.arms if a != self.baseline]
        return sorted(rest, key=lambda a: (a != self.frozen, a))

    def label(self, arm: str) -> str:
        for s in self.sets:
            if arm in s.labels:
                return s.labels[arm]
        return arm

    def qkeys(self, subset: str | None = None, inside: bool = False, only: str | None = None) -> set[tuple[str, str]]:
        out = set()
        for s in self.sets:
            if only and s.name != only:
                continue
            if subset:
                out |= {(s.name, q) for q in s.subsets.get(subset, [])}
            elif inside:
                out |= {(s.name, q) for q in s.questions if q not in set(s.subsets.get("outside", []))}
            else:
                out |= {(s.name, q) for q in s.questions}
        return out

    def runs(self, arm: str, model: str | None, keys: set[tuple[str, str]], uncapped: bool = False) -> list[dict]:
        return [r for (sn, qid, a, m, _), r in sorted(self.idx.items())
                if a == arm and (model is None or m == model) and (sn, qid) in keys and r.get("verdict") in JUDGED
                and not (uncapped and capped(r))]

    def pairs(self, x: str, mx: str, a: str, ma: str, keys: set[tuple[str, str]],
              uncapped: bool = False) -> list[tuple[dict, dict]]:
        out = []
        for (sn, qid, arm, m, rep), rx in sorted(self.idx.items()):
            if arm != x or m != mx or (sn, qid) not in keys:
                continue
            ra = self.idx.get((sn, qid, a, ma, rep))
            if ra is None or rx.get("verdict") not in JUDGED or ra.get("verdict") not in JUDGED:
                continue
            if uncapped and (capped(rx) or capped(ra)):
                continue
            out.append((rx, ra))
        return out

    def unnamed(self, key: str, sets: list[Set] | None = None) -> str:
        missing = [s.name for s in (sets or self.sets) if key not in s.named]
        if not missing:
            return ""
        return (f"the {key.replace('_', '-')} subset of {', '.join(missing)} is derived ({SUBSET_RULES[key]}), "
                f"not named in [subsets]")

    def miss_log(self, arm: str) -> str | None:
        for s in self.sets:
            if arm in s.miss_logs:
                return s.miss_logs[arm]
        return FROZEN_MISS_LOG if arm == self.frozen else None


def _acc(rs: list[dict]) -> float | None:
    return sum(r["verdict"] == "correct" for r in rs) / len(rs) if rs else None


def _mean_tokens(rs: list[dict]) -> float | None:
    return sum(_tokens(r) for r in rs) / len(rs) if rs else None


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.1f} %"


def _k(x: float | None) -> str:
    return "-" if x is None else f"{x / 1000:.1f}k"


def _usd(x: float | None) -> str:
    return "-" if x is None else f"${x:.3f}"


def _per_model(f: Family, arms: list[str], fn, fmt) -> dict[str, str]:
    out = {}
    for arm in arms:
        cells = []
        for m in MODELS:
            v = fn(arm, m)
            cells.append(f"{m} {fmt(v)}")
        out[arm] = "; ".join(cells)
    return out


def gate_rows(f: Family, x: str) -> list[Row]:
    a, fr = f.baseline, f.frozen
    shown = [x, a] + ([fr] if fr and fr != x else [])
    every = f.qkeys()
    inside = f.qkeys(inside=True)
    outside = f.unnamed("outside")
    rows: list[Row] = []

    def cost_per_correct(rs: list[dict]) -> float | None:
        c = sum(r["verdict"] == "correct" for r in rs)
        return sum(dollars(r, f.prices) for r in rs) / c if c else None

    checks = []
    for m in MODELS:
        p = f.pairs(x, m, a, m, inside, uncapped=True)
        tx, ta = _mean_tokens([r for r, _ in p]), _mean_tokens([r for _, r in p])
        checks.append(Check(m, len(p), tx is not None and ta is not None and tx < ta))
    rows.append(Row("D1", checks, _per_model(f, shown, lambda arm, m: _mean_tokens(f.runs(arm, m, inside, uncapped=True)), _k),
                    note=capped_note(f, shown, inside), unchecked=outside))

    checks = []
    for m in MODELS:
        p = f.pairs(x, m, a, m, inside, uncapped=True)
        cx, ca = cost_per_correct([r for r, _ in p]), cost_per_correct([r for _, r in p])
        ok = cx is not None and (ca is None or cx <= (1 - D2_CUT) * ca)
        checks.append(Check(m, len(p), bool(p) and ok))
    rows.append(Row("D2", checks, _per_model(f, shown, lambda arm, m: cost_per_correct(f.runs(arm, m, inside, uncapped=True)), _usd),
                    note=capped_note(f, shown, inside), unchecked=outside))

    checks = []
    for m in MODELS:
        p = f.pairs(x, m, a, m, inside)
        ax, aa = _acc([r for r, _ in p]), _acc([r for _, r in p])
        checks.append(Check(m, len(p), ax is not None and aa is not None and ax >= aa))
    rows.append(Row("D3", checks, _per_model(f, shown, lambda arm, m: _acc(f.runs(arm, m, inside)), _pct), unchecked=outside))

    for s in f.sets:
        own = f.qkeys(inside=True, only=s.name)
        checks = []
        for m in MODELS:
            p = f.pairs(x, m, a, STRONG, own)
            ax, aa = _acc([r for r, _ in p]), _acc([r for _, r in p])
            checks.append(Check(f"{m} against {a} {STRONG}", len(p), ax is not None and aa is not None and ax >= aa))
        vals = _per_model(f, shown, lambda arm, m: _acc(f.runs(arm, m, own)), _pct)
        rows.append(Row(f"D4 {s.name}", checks, vals, unchecked=f.unnamed("outside", [s])))

    hops = f.qkeys("multi_hop")
    p = f.pairs(x, CHEAP, a, STRONG, hops)
    ax, aa = _acc([r for r, _ in p]), _acc([r for _, r in p])
    walk = walk_share(f, x, hops)
    rows.append(Row("D5", [Check(f"{CHEAP} against {a} {STRONG}", len(p), ax is not None and aa is not None and ax > aa)],
                    _per_model(f, shown, lambda arm, m: _acc(f.runs(arm, m, hops)), _pct),
                    note=f"correct multi-hop answers citing an address a walk printed: {walk}; printed, not gated",
                    unchecked=f.unnamed("multi_hop")))

    trusted = [r for r in f.runs(x, None, every) if (r.get("classes") or {}).get("wrong_trusted")]
    checks = [Check(m, len(f.pairs(x, m, a, m, every)), not trusted) for m in MODELS]
    rows.append(Row("D6", checks, {arm: str(sum(1 for r in f.runs(arm, None, every)
                                                 if (r.get("classes") or {}).get("wrong_trusted"))) for arm in shown}))

    rs = f.runs(x, None, every)
    bad = [r for r in rs if not cites_all(r)]
    checks = [Check(m, len(f.pairs(x, m, a, m, every)), not bad) for m in MODELS]
    rows.append(Row("D7", checks, {arm: d7_share(f.runs(arm, None, every)) for arm in shown},
                    unchecked=(f"the fact store's address kinds are unread ({CONTRACT.problem}), so an address of one of them "
                               f"is unchecked" if CONTRACT.problem else "")))

    out_keys = f.qkeys("outside")
    rs = f.runs(x, None, out_keys)
    log = f.miss_log(x)
    said = [r for r in rs if r["verdict"] == "correct"]
    logged = [r for r in rs if log and logged_miss(r, log)]
    ok = len(said) == len(rs) and (log is None or len(logged) == len(rs))
    checks = [Check(m, len(f.pairs(x, m, a, m, out_keys)), ok) for m in MODELS]
    rows.append(Row("D8", checks, {arm: f"said so {sum(r['verdict'] == 'correct' for r in f.runs(arm, None, out_keys))}"
                                        f"/{len(f.runs(arm, None, out_keys))}" for arm in shown},
                    note=(f"miss logged in {log}: {len(logged)}/{len(rs)}" if log else ""),
                    unchecked="; ".join(u for u in ("" if log else f"no miss log is configured for arm {x}, so the logging is unchecked",
                                                     f.unnamed("outside")) if u)))

    ed = f.qkeys("edited")
    rs = f.runs(x, None, ed)
    good = [r for r in rs if r["verdict"] == "correct" and (r.get("classes") or {}).get("freshness_right")]
    checks = [Check(m, len(f.pairs(x, m, a, m, ed)), len(good) == len(rs)) for m in MODELS]
    rows.append(Row("D10", checks, {arm: d10_share(f.runs(arm, None, ed)) for arm in shown}))
    return rows


def capped_note(f: Family, shown: list[str], keys: set[tuple[str, str]]) -> str:
    n = {arm: sum(1 for r in f.runs(arm, None, keys) if capped(r)) for arm in shown}
    if not any(n.values()):
        return ""
    return "capped runs left out: " + ", ".join(f"{arm} {k}" for arm, k in n.items())


def d10_share(rs: list[dict]) -> str:
    good = sum(1 for r in rs if r["verdict"] == "correct" and (r.get("classes") or {}).get("freshness_right"))
    return f"{good}/{len(rs)} right with the right freshness"


def cites_address(r: dict) -> bool:
    return bool(ADDRESS.search(" ".join(str(c) for c in (r.get("answer") or {}).get("cites") or [])))


def cites_all(r: dict) -> bool:
    b = r.get("answer") or {}
    return cites_address(r) and bool(b.get("label")) and b.get("freshness") in FRESHNESS


def d7_share(rs: list[dict]) -> str:
    n = len(rs)
    addr = sum(1 for r in rs if cites_address(r))
    label = sum(1 for r in rs if (r.get("answer") or {}).get("label"))
    fresh = sum(1 for r in rs if (r.get("answer") or {}).get("freshness") in FRESHNESS)
    return f"address {addr}/{n}, label {label}/{n}, freshness {fresh}/{n}"


def logged_miss(r: dict, log: str) -> bool:
    want = f"upper/atlas/{log}"
    return any(fnmatch.fnmatch(p, want) for p in r.get("layer") or [])


def walk_share(f: Family, x: str, keys: set[tuple[str, str]]) -> str:
    from .multihop import walk_cited
    correct = [(s, r) for s in f.sets for r in s.runs
               if r["arm"] == x and r.get("verdict") == "correct" and (s.name, r["qid"]) in keys]
    seen = [walk_cited(s.results, r) for s, r in correct if s.results is not None]
    known = [v for v in seen if v is not None]
    return f"{sum(known)}/{len(known)}" + (f" ({len(correct) - len(known)} without a stream)" if len(known) < len(correct) else "")


def effort_table(f: Family) -> list[str]:
    every = f.qkeys()
    inside = f.qkeys(inside=True)
    out = ["| arm | model | judged runs | correct | $ per correct, inside the boundary | median $ per question | median total tokens | "
           "median tool calls | wrong, trusted label | capped | runs that read a hidden folder | runs that looked up a path outside the view |",
           "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for arm in [f.baseline] + f.components():
        for m in MODELS:
            rs = f.runs(arm, m, every)
            if not rs:
                continue
            kept = [r for r in rs if not capped(r)]
            usd = [dollars(r, f.prices) for r in kept]
            within = f.runs(arm, m, inside, uncapped=True)
            c = sum(r["verdict"] == "correct" for r in within)
            trusted = sum(1 for r in rs if (r.get("classes") or {}).get("wrong_trusted"))
            hidden = sum(1 for r in rs if r.get("hidden_reads"))
            looked = sum(1 for r in rs if r.get("lookups"))
            tools = _median([_tools(r) for r in kept])
            out.append(f"| {arm} | {m} | {len(rs)} | {sum(r['verdict'] == 'correct' for r in rs)} | {_usd(sum(dollars(r, f.prices) for r in within) / c) if c else '-'} | "
                       f"{_usd(_median(usd))} | {_k(_median([_tokens(r) for r in kept]))} | {'-' if tools is None else f'{tools:g}'} | "
                       f"{trusted} | {len(rs) - len(kept)} | {hidden} | {looked} |")
    return out


def spread_table(f: Family) -> list[str]:
    every = f.qkeys()
    out = ["| arm | model | accuracy by repeat | spread, points | $ per correct by repeat |", "|---|---|---|---:|---|"]
    for arm in [f.baseline] + f.components():
        for m in MODELS:
            by: dict[int, list[dict]] = defaultdict(list)
            for (sn, qid, a, mm, rep), r in sorted(f.idx.items()):
                if a == arm and mm == m and (sn, qid) in every and r.get("verdict") in JUDGED:
                    by[rep].append(r)
            if not by:
                continue
            accs = {rep: _acc(rs) for rep, rs in sorted(by.items())}
            spread = 100 * (max(accs.values()) - min(accs.values())) if len(accs) > 1 else None
            cpc = []
            for rep, rs in sorted(by.items()):
                kept = [r for r in rs if not capped(r)]
                c = sum(r["verdict"] == "correct" for r in kept)
                cpc.append(f"r{rep} {_usd(sum(dollars(r, f.prices) for r in kept) / c) if c else '-'}")
            out.append(f"| {arm} | {m} | " + ", ".join(f"r{rep} {_pct(v)}" for rep, v in accs.items())
                       + f" | {'-' if spread is None else f'{spread:.1f}'} | {', '.join(cpc)} |")
    return out


def _table(rows: list[Row], shown: list[str], f: Family) -> list[str]:
    head = "| gate | status | paired runs | " + " | ".join(
        f"{arm} ({'no component' if arm == f.baseline else 'frozen' if arm == f.frozen else 'candidate'})" for arm in shown) + " | bar |"
    out = [head, "|---|---|---|" + "---|" * len(shown) + "---|"]
    for r in rows:
        bar = BARS[r.gate.split()[0]]
        extra = "; ".join(x for x in (r.note, r.unchecked) if x)
        out.append(f"| {r.gate} | {r.status} | {r.counts} | " + " | ".join(r.values.get(arm, "-") for arm in shown)
                   + f" | {bar}" + (f" ({extra})" if extra else "") + " |")
    return out


def render_family(f: Family) -> list[str]:
    lines = [f"## Family {f.name}", ""]
    for s in f.sets:
        lines.append(f"- set {s.name}: {len(s.questions)} questions; " + "; ".join(
            f"{k.replace('_', '-')} {len(v)}{'' if k in s.named or k not in MUST_NAME else ' (derived)'}"
            for k, v in s.subsets.items()))
    lines += ["", f"No component: arm {f.baseline}. Frozen design: " + (f"arm {f.frozen}." if f.frozen else "none in this run."), ""]
    for x in f.components():
        rows = gate_rows(f, x)
        shown = [x, f.baseline] + ([f.frozen] if f.frozen and f.frozen != x else [])
        judged = [r for r in rows if r.status != REPORTED]
        reported = [r for r in rows if r.status == REPORTED]
        title = "frozen design" if x == f.frozen else f.label(x)
        summary = "; ".join(f"{st} {', '.join(r.gate for r in rows if r.status == st) or '-'}" for st in (PASSED, FAILED, REPORTED))
        lines += [f"### Arm {x} ({title}) against arm {f.baseline}", "", f"Gates: {summary}.", ""]
        lines += ["Passed or failed, on at least 50 paired runs in every comparison or a failure measured on 50:", ""]
        lines += _table(judged, shown, f) if judged else ["none"]
        lines += ["", f"Reported, not passed (fewer than {PAIRED_MIN} paired runs, or a part unchecked):", ""]
        lines += _table(reported, shown, f) if reported else ["none"]
        lines.append("")
    lines += ["### Cost and effort, every arm", "", *effort_table(f), ""]
    lines += ["### Run-to-run spread, every arm", "", *spread_table(f), ""]
    return lines


def served(families: list[Family]) -> list[str]:
    ids: dict[str, set[str]] = defaultdict(set)
    clis: set[str] = set()
    for f in families:
        for (_, _, _, m, _), r in f.idx.items():
            metrics = r.get("metrics") or {}
            if metrics.get("model"):
                ids[m].add(str(metrics["model"]))
            for v in (r.get("cli_version"), metrics.get("cli_version")):
                if v:
                    clis.add(str(v).split()[0])
    mixed = [m for m, v in ids.items() if len(v) > 1]
    line = "Served model ids: " + ("; ".join(f"{m} {', '.join(sorted(v))}" for m, v in sorted(ids.items())) or "none recorded")
    line += ". CLI version: " + (", ".join(sorted(clis)) or "none recorded") + "."
    out = [line]
    if mixed:
        out.append(f"**More than one served model id** for {', '.join(sorted(mixed))}: the runs are not on one model version.")
    if len(clis) > 1:
        out.append("**More than one CLI version**: the runs are not on one CLI.")
    return out


def kinds_line(contract: Contract) -> str:
    trusted = "Trusted labels (D6): " + ", ".join(f"`{x}`" for x in TRUSTED) + "."
    if contract.problem:
        return (f"{trusted} Address kinds (D7): the frozen design's {len(FROZEN_KINDS)} only; the fact store's contract "
                f"could not be read ({contract.problem}), so D7 is reported.")
    added = len(address_kinds(contract)) - len(FROZEN_KINDS)
    return (f"{trusted} Address kinds (D7): the frozen design's {len(FROZEN_KINDS)} and the {len(contract.kinds)} of the fact "
            f"store's contract {contract.version or '(no version)'} (`{contract.path}` at {contract.commit[:12]}, sha256 "
            f"{(contract.sha256 or '')[:16]}), {added} of them new: {len(FROZEN_KINDS) + added} in all.")


def moved(families: list[Family]) -> int:
    return sum(1 for f in families for s in f.sets for r in s.runs if r.get("reclassified"))


def second_looks(families: list[Family]) -> str:
    ids = sorted(r["run_id"] for f in families for s in f.sets for r in s.runs if from_second_look(r))
    return ("Judge verdicts: where the second look and the first judge disagree, every gate and table here uses the second "
            f"look's verdict; {len(ids)} final runs here take it" + (f": {', '.join(ids)}." if ids else "."))


def render(families: list[Family]) -> str:
    priced = any(f.prices for f in families)
    lines = ["# Gate report (numbers and question ids only)", "", *served(families), "",
             f"A paired run is one question, model and repeat answered in both arms and graded in both (not invalid, not "
             f"unjudged). A gate is **reported**, not passed, when a comparison holds fewer than {PAIRED_MIN} paired runs "
             f"or a part of its bar is unchecked; it is **failed** when a comparison on at least {PAIRED_MIN} fails it. "
             f"The status compares paired runs only; each arm's column is over all its graded runs on the gate's questions.",
             "Dollars: " + ("from the token counts at the configured list prices, else the CLI's `total_cost_usd`."
                            if priced else "the CLI's `total_cost_usd`, which it computes at API list prices."),
             "Gate subsets come from the config's [subsets], by id. Unnamed, they are derived (" + "; ".join(
                 f"{k.replace('_', '-')}: {v}" for k, v in SUBSET_RULES.items())
             + "), and a gate resting on a derived multi-hop or outside subset (D1 to D5, D8) is reported, not passed.",
             "D1 to D4 and the cost table's dollars per correct answer read the questions inside the boundary only: "
             "the outside subset counts in D8 alone.",
             "A capped run (wall time with no result event, the budget cap or the turn cap) counts as wrong in accuracy and is "
             "left out of D1's tokens, D2's dollars and the cost and effort medians; each arm's count is in the cost table.",
             "A run whose every path outside the view is a listing or an executable it ran or looked up is valid and counted in "
             "the cost table's lookup column; reading a file's contents outside the view makes it invalid. Stored attempts "
             f"are read under that rule: {moved(families)} final runs here were reclassified when read.",
             second_looks(families), kinds_line(CONTRACT), ""]
    for f in families:
        lines += render_family(f)
    return "\n".join(lines).rstrip("\n") + "\n"
