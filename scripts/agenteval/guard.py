"""What a paid run may spend: a stop in dollars that holds across restarts, a stop on the login's weekly usage, and the estimate a dry
run prints from what stored runs really cost."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Callable, Iterable

from .judge import JUDGE_BUDGET_USD
from .metrics import family_of

SPEND = "spend.jsonl"
USAGE_EVERY_S = 240
USAGE_TIMEOUT_S = 90
WEEK = "seven_day"


class Stopped(RuntimeError):
    pass


def _rows(path: Path) -> list[dict]:
    out = []
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _usd(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def recorded(results: Path) -> float:
    """What a results folder from before the spend ledger says it cost."""
    runs = _rows(Path(results) / "runs.jsonl")
    judged = [r.get("judge") or {} for r in runs] + [r.get("judgement") or {} for r in _rows(Path(results) / "judged.jsonl")]
    return sum(_usd((r.get("metrics") or {}).get("cost_usd")) for r in runs) + sum(_usd(j.get("cost_usd")) for j in judged if not j.get("cached"))


def spent(results: Path) -> float:
    """A call that was started and never finished counts at its cap: nothing says what it cost."""
    rows = _rows(Path(results) / SPEND)
    if not rows:
        return recorded(results)
    calls: dict[str, float] = {}
    for r in rows:
        calls[str(r.get("id"))] = _usd(r["usd"] if "usd" in r else r.get("cap"))
    return sum(calls.values())


class Guard:
    """Asked before every paid call. `open` reserves the call's own cap, so calls in flight cannot pass the stop together."""

    def __init__(self, cfg, log: Callable[[str], None] = lambda m: None):
        self.cfg, self.log = cfg, log
        self.path = Path(cfg.results) / SPEND
        self.start_lock, self.write_lock = threading.Lock(), threading.Lock()
        self.calls: dict[str, float] | None = None
        self.checked: float | None = None
        self.stopped: str | None = None

    def problems(self) -> list[str]:
        c, out = self.cfg, []
        if c.stop_usd is None:
            out.append("no stop_usd in [eval]: a paid run needs a budget stop in dollars")
        if c.usage_check is None:
            out.append("no usage_check in [eval]: a paid run needs the script that reads the login's weekly usage")
        elif not c.usage_check.is_file():
            out.append(f"usage_check: no script at {c.usage_check}")
        if c.config_dir is None:
            out.append("no config_dir in [eval]: name the login whose weekly usage is read")
        return out

    def _stop(self, why: str) -> Stopped:
        self.stopped = self.stopped or why
        return Stopped(why)

    def _write(self, row: dict) -> None:
        with self.path.open("a") as f:
            f.write(json.dumps(row) + "\n")

    def _load(self) -> dict[str, float]:
        if self.calls is None:
            total = spent(self.path.parent)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if not self.path.exists():
                self._write({"id": "stored", "usd": round(total, 6)})
            self.calls = {"before": total}
        return self.calls

    def week(self) -> float:
        from .runner import agent_env
        argv = [sys.executable, str(self.cfg.usage_check), "--check", "--login", str(self.cfg.config_dir)]
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=USAGE_TIMEOUT_S, env=agent_env(self.cfg))
            used = json.loads(r.stdout)["rate_limits"][WEEK]["used_percentage"] if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            used = None
        if isinstance(used, bool) or not isinstance(used, (int, float)):
            raise self._stop("the login's weekly usage could not be read")
        return used / 100

    def check_week(self) -> None:
        now = time.monotonic()
        if self.checked is not None and now - self.checked < USAGE_EVERY_S:
            return
        used = self.week()
        self.checked = now
        self.log(f"weekly usage {used:.0%} (stop at {self.cfg.week_stop:.0%})")
        if used >= self.cfg.week_stop:
            raise self._stop(f"weekly usage {used:.0%}, the stop is {self.cfg.week_stop:.0%}")

    def open(self, what: str, cap: float) -> str:
        with self.start_lock:
            if self.stopped:
                raise Stopped(self.stopped)
            problems = self.problems()
            if problems:
                raise self._stop("; ".join(problems))
            self.check_week()
            with self.write_lock:
                total = sum(self._load().values())
                if total + cap > self.cfg.stop_usd + 1e-9:
                    raise self._stop(f"budget: ${total:.2f} spent or reserved, and a call that may cost ${cap:g} would pass the "
                                     f"stop at ${self.cfg.stop_usd:g}")
                token = uuid.uuid4().hex
                self._write({"id": token, "what": what, "cap": cap})
                self.calls[token] = cap
                return token

    def close(self, token: str, usd: float | None) -> None:
        """`usd` None: the call did not say what it cost, so its cap stays counted."""
        if usd is None:
            return
        with self.write_lock:
            self._write({"id": token, "usd": usd})
            self.calls[token] = usd

    def judged(self, caller):
        """A judge caller that asks first."""
        def call(prompt: str, system: str, model: str):
            token = self.open(f"judge {model}", JUDGE_BUDGET_USD)
            reply, cost = caller(prompt, system, model)
            self.close(token, cost)
            return reply, cost
        return call


# ---- the estimate

def averages(records: Iterable[dict]) -> dict[tuple[str | None, str], tuple[float, int]]:
    """Dollars a run, every attempt of it counted, by arm and model family, and by model family alone (arm None), with how many runs."""
    runs: dict[tuple, float] = defaultdict(float)
    for r in records:
        cost = (r.get("metrics") or {}).get("cost_usd")
        if isinstance(cost, (int, float)) and r.get("status") != "rate-limited":
            runs[(r.get("arm"), family_of(r["model_alias"]), r["run_id"], r.get("_from"))] += cost
    by: dict[tuple, list[float]] = defaultdict(list)
    for (arm, fam, *_), usd in runs.items():
        by[(arm, fam)].append(usd)
        by[(None, fam)].append(usd)
    return {k: (sum(v) / len(v), len(v)) for k, v in by.items()}


def stored(results: Path, extra: Iterable[Path] = ()) -> list[dict]:
    return [dict(r, _from=str(d)) for d in dict.fromkeys([Path(results), *map(Path, extra)]) for r in _rows(d / "runs.jsonl")
            if r.get("run_id") and r.get("model_alias")]


def estimate(items: list[tuple], records: list[dict], defaults: dict[str, float], default: float) -> tuple[list[str], float]:
    """One text an arm and model of `items` (question, arm, model, repeat), and the dollars in all."""
    mean = averages(records)
    n: dict[tuple[str, str], int] = defaultdict(int)
    for _, arm, model, _ in items:
        n[(arm, model)] += 1
    out, total = [], 0.0
    for (arm, model), count in sorted(n.items()):
        fam = family_of(model)
        if (arm, fam) in mean:
            each, how = mean[(arm, fam)][0], f"mean of {mean[(arm, fam)][1]} stored runs"
        elif (None, fam) in mean:
            each, how = mean[(None, fam)][0], f"no stored run of this arm: mean of {mean[(None, fam)][1]} of the other arms"
        else:
            each, how = defaults.get(fam, default), "no stored run: the built-in default"
        total += count * each
        out.append(f"{arm} {model} {count} x ${each:.3f} = ${count * each:.2f} ({how})")
    return out, total


def judge_line(cfg, left: int, again: int, each: float) -> str:
    return (f"judge calls left: {left} for --judge, about ${left * each:.2f}; {again} for --second-look on what is judged so far, about "
            f"${again * each:.2f}; {budget_line(cfg)}")


def budget_line(cfg) -> str:
    stop = "no stop_usd" if cfg.stop_usd is None else f"stop at ${cfg.stop_usd:g} for this results folder"
    return (f"budget: {stop}, ${spent(cfg.results):.2f} spent so far; weekly usage read at the start and at most every "
            f"{USAGE_EVERY_S // 60} minutes, stop at {cfg.week_stop:.0%}")
