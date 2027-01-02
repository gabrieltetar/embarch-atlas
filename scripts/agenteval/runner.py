from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import answer as ans
from . import arms as arms_mod
from . import gates as gates_mod
from . import golden as golden_mod
from . import grade as grade_mod
from . import guard as guard_mod
from . import judge as judge_mod
from . import metrics as met
from . import runlabel
from . import sample as smp
from . import sandbox as sbx

COST_PER_RUN = {"opus": 0.35, "sonnet": 0.18}
COST_PER_RUN_DEFAULT = 0.35
JUDGE_PER_CALL = 0.01
SECONDS_PER_RUN = 110
AGENT_FAILURES = ("timeout", "budget", "turns", "no-answer")
VALID, INVALID, RATE_LIMITED, CAPPED = "valid", "invalid", "rate-limited", met.CAPPED
UNJUDGED = "unjudged"
KILL_GRACE_S = 5
PRELOAD_S = 120
IN_VIEW_S = arms_mod.LIST_TIMEOUT_S + 60
STORE_FILE = "store.json"
FLAG = re.compile(r"(?<![\w-])(--?[A-Za-z][\w-]*)")
STRIP_ENV = re.compile(r"^(CLAUDECODE|CLAUDE_CODE_.*|CLAUDE_AGENT_.*|MCP_.*|ATLAS_.*)$")
SUBTYPE_CAUSE = {"error_max_budget_usd": "budget", "error_max_turns": "turns",
                 "error_max_structured_output_retries": "no-answer"}
SOURCE_KEYS = ("atlas_dir", "atlas", "python", "atlas_src", "skill")
SUBSET_KEYS = ("multi_hop", "outside", "edited")
EVERY_ARM_EXTRA = ("freshness.md",)
HARNESS = Path(__file__).resolve().parents[1]
CODE_REPO = HARNESS.parent
CODE_DIR = Path.home() / ".cache" / "embarch-agenteval" / "code"
STATE_KEYS = (("harness_commit", "the harness commit"), ("cli_version", "the CLI version"))
CHANGES_FILE = "harness-changes.toml"
DELETED = "deleted"


class EvalError(RuntimeError):
    pass


@dataclass
class Config:
    golden: Path
    results: Path
    sources: dict[str, arms_mod.Source]
    claude: str = "claude"
    config_dir: Path | None = None
    models: list[str] = field(default_factory=lambda: ["opus", "sonnet"])
    model_ids: dict[str, str] = field(default_factory=dict)
    arms: list[str] = field(default_factory=lambda: ["A", "B", "C"])
    repeats: int = 2
    parallel: int = 3
    wall_s: float = 600
    budget_usd: float = 2.0
    quota_stop: float = 0.80
    stop_usd: float | None = None
    week_stop: float = 0.85
    usage_check: Path | None = None
    cost_from: list[Path] = field(default_factory=list)
    seed: int = 20261205
    answer_mode: str = "fence"
    judge_model: str = "sonnet"
    second_model: str = "opus"
    sandbox: str = sbx.OVERLAY
    hide: list[Path] = field(default_factory=list)
    ro: list[Path] = field(default_factory=list)
    prompt_extra: list[str] = field(default_factory=list)
    dirty: Path | None = None
    bench: Path | None = None
    sample: smp.Sample | None = None
    candidates: dict[str, arms_mod.Candidate] = field(default_factory=dict)
    splits: list[str] = field(default_factory=list)
    baseline: str = "A"
    frozen: str | None = None
    subsets: dict[str, list[str]] = field(default_factory=dict)
    miss_logs: dict[str, str] = field(default_factory=dict)
    prices: dict[str, dict[str, float]] = field(default_factory=dict)
    source_problems: dict[str, str] = field(default_factory=dict)
    base_source: arms_mod.Source | None = None
    pins: dict[str, grade_mod.PinNets] = field(default_factory=dict)

    def pins_for(self, arm: str | None) -> grade_mod.PinNets | None:
        src = self.sources.get(arm) or self.base_source if arm is not None else None
        if src is None:
            return None
        if arm not in self.pins:
            self.pins[arm] = grade_mod.PinNets(src.atlas_dir)
        return self.pins[arm]

    @property
    def runs_path(self) -> Path:
        return self.results / "runs.jsonl"

    def model_id(self, alias: str) -> str:
        return self.model_ids.get(alias, alias)

    def unmapped_models(self, models: list[str]) -> list[str]:
        if not self.model_ids:
            return []
        return [m for m in dict.fromkeys([*models, self.judge_model, self.second_model]) if m not in self.model_ids]

    def of_run(self, rec: dict, results: Path | None = None) -> dict:
        """What the run's stream says: the computed label and the bytes of each lookup."""
        c = self.candidates.get(rec.get("arm"))
        return runlabel.of_run(results or self.results, rec, c.server if c else arms_mod.SERVER,
                               self.sample.atlas_rel if self.sample else sbx.DEFAULT_ATLAS_REL)

    def meaning(self) -> grade_mod.Meaning:
        """The judge's stored readings of hedged answers; it calls no model."""
        return judge_mod.meaning_grader(self.judge_model, None, self.results / "judge-cache")

    def frozen_arm(self, arms: list[str] | None = None) -> str | None:
        names = arms if arms is not None else self.arms
        if self.frozen:
            return self.frozen if self.frozen in names else None
        return next((a for a in ("D", "B") if a in names), None)


def _path(v) -> Path | None:
    return Path(os.path.expanduser(str(v))) if v not in (None, "") else None


def _source(merged: dict) -> arms_mod.Source:
    return arms_mod.Source(_path(merged["atlas_dir"]), str(merged["atlas"]), _path(merged["python"]),
                           _path(merged["atlas_src"]), _path(merged["skill"]))


def load_config(path: Path) -> Config:
    raw = tomllib.loads(Path(path).read_text())
    ev, pj = raw.get("eval", {}), raw.get("project", {})
    base = {k: pj.get(k) for k in SOURCE_KEYS}
    sources, source_problems, miss_logs = {}, {}, {}
    for name in arms_mod.ARMS:
        over = raw.get("arms", {}).get(name) or {}
        merged = {**base, **{k: v for k, v in over.items() if k in SOURCE_KEYS and v not in (None, "")}}
        if over.get("miss_log") or pj.get("miss_log"):
            miss_logs[name] = str(over.get("miss_log") or pj.get("miss_log"))
        missing = [k for k, v in merged.items() if not v]
        if missing:
            source_problems[name] = f"[project] or [arms.{name}] lacks {', '.join(missing)}"
            continue
        sources[name] = _source(merged)
    cfg = Config(golden=_path(ev["golden"]), results=_path(ev["results"]), sources=sources)
    cfg.source_problems, cfg.miss_logs = source_problems, miss_logs
    if all(base.values()):
        cfg.base_source = _source(base)
    try:
        cfg.sample = smp.load(raw["sample"]) if "sample" in raw else None
        for name, c in (raw.get("candidates") or {}).items():
            cfg.candidates[name] = arms_mod.load_candidate(name, c)
            if cfg.candidates[name].miss_log:
                cfg.miss_logs[name] = cfg.candidates[name].miss_log
    except (smp.SampleError, arms_mod.CandidateError) as e:
        raise EvalError(str(e)) from None
    cfg.splits = [str(x) for x in ev.get("splits", [])]
    bad = golden_mod.check_splits(cfg.splits)
    if bad:
        raise EvalError(f"splits: no split {', '.join(bad)}")
    cfg.baseline = str(ev.get("baseline") or "A")
    cfg.frozen = str(ev["frozen"]) if ev.get("frozen") else None
    subsets = raw.get("subsets") or {}
    unknown = sorted(set(subsets) - set(SUBSET_KEYS))
    if unknown:
        raise EvalError(f"[subsets] has no {', '.join(unknown)}; it names {', '.join(SUBSET_KEYS)}")
    cfg.subsets = {k: [str(x) for x in v] for k, v in subsets.items()}
    cfg.prices = {str(k): {kk: float(vv) for kk, vv in v.items()} for k, v in (raw.get("prices") or {}).items()}
    for key in ("claude", "answer_mode", "judge_model", "second_model", "sandbox"):
        if key in ev:
            setattr(cfg, key, str(ev[key]))
    for key in ("repeats", "parallel", "seed"):
        if key in ev:
            setattr(cfg, key, int(ev[key]))
    for key in ("wall_s", "budget_usd", "quota_stop", "stop_usd", "week_stop"):
        if key in ev:
            setattr(cfg, key, float(ev[key]))
    for key in ("models", "arms"):
        if key in ev:
            setattr(cfg, key, [str(x) for x in ev[key]])
    ids = raw.get("models") or {}
    if not isinstance(ids, dict) or not all(isinstance(v, str) and v for v in ids.values()):
        raise EvalError("[models] maps each model alias to its full model id, a string")
    cfg.model_ids = {str(k): str(v) for k, v in ids.items()}
    cfg.config_dir = _path(ev.get("config_dir"))
    cfg.usage_check = _path(ev.get("usage_check"))
    cfg.cost_from = [_path(x) for x in ev.get("cost_from", [])]
    cfg.hide = [_path(h) for h in pj.get("hide", [])]
    cfg.ro = [_path(h) for h in pj.get("ro", [])]
    cfg.prompt_extra = [str(x) for x in ev.get("prompt_extra", [])]
    for extra in cfg.prompt_extra:
        if not (ans.PROMPTS / extra).is_file():
            raise EvalError(f"prompt_extra: no prompts/{extra}")
    cfg.dirty = _path(pj.get("dirty"))
    if cfg.sample and cfg.sample.hide:
        cfg.hide += cfg.sample.hide
    if cfg.dirty is not None and not cfg.dirty.is_dir():
        raise EvalError(f"dirty: {cfg.dirty} is not a folder")
    cfg.bench = _path(pj.get("bench"))
    if cfg.bench is not None and not (cfg.bench / sbx.BENCH_RECORD).is_file():
        raise EvalError(f"bench: {cfg.bench} holds no {sbx.BENCH_RECORD}, so it is not a bench build folder")
    if cfg.answer_mode not in ("fence", "schema"):
        raise EvalError("answer_mode is fence or schema")
    if cfg.sandbox not in (sbx.OVERLAY, sbx.COPY):
        raise EvalError("sandbox is overlay or copy")
    return cfg


def run_id(qid: str, arm: str, model: str, rep: int) -> str:
    return f"{qid}.{arm}.{model}.r{rep}"


def plan_items(questions: list[dict], arms: list[str], models: list[str], repeats: int, seed: int) -> list[tuple]:
    items = [(q["id"], a, m, r) for q in questions for a in arms for m in models for r in range(1, repeats + 1)]
    random.Random(seed).shuffle(items)
    return items


def read_runs(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def final_records(records: list[dict]) -> dict[str, dict]:
    return {r["run_id"]: r for r in records if r.get("final")}


def failure_fields(status: str, cause: str | None, detail: str, attempt: int) -> dict:
    if status == RATE_LIMITED:
        return {"final": False, "verdict": None, "reason": detail, "judge": None}
    if attempt >= 2:
        return {"final": True, "verdict": grade_mod.WRONG if cause in AGENT_FAILURES else ans.INVALID,
                "reason": f"second failure: {cause}", "judge": None}
    return {"final": False, "verdict": ans.INVALID, "reason": f"first failure: {cause}", "judge": None}


def relook(rec: dict, results: Path, arm: arms_mod.Arm | None, guarded: list[str]) -> dict | None:
    if rec.get("escape_rule") or rec.get("cause") != "escaped" or rec.get("sandbox") != sbx.OVERLAY or arm is None:
        return None
    run_dir = Path(results) / "runs" / rec["run_id"] / f"a{rec.get('attempt', 1)}"
    try:
        stream = met.parse((run_dir / "stream.jsonl").read_text(errors="replace").splitlines())
    except OSError:
        return None
    cwd = (stream.init or {}).get("cwd")
    if not cwd:
        return None
    reads, lookups = sbx.split_lookups(list(rec.get("escapes") or []), sbx.touches(stream.tool_uses, cwd), guarded)
    try:
        stderr = (run_dir / "stderr.txt").read_text(errors="replace")[-2000:]
    except OSError:
        stderr = ""
    extracted = ans.extract(stream.final_text(), (stream.result or {}).get("structured_output"))
    want = rec.get("model_id") if rec.get("model_id") not in (None, rec.get("model_alias")) else None
    status, cause, detail = classify(stream, rec.get("metrics") or {}, extracted, reads, rec.get("exit") is None, rec.get("exit"),
                                     stderr, arm, want)
    new = dict(rec, status=status, cause=cause, detail=detail, escapes=reads, lookups=lookups, escape_rule=sbx.ESCAPE_RULE)
    if (status, cause) != (rec.get("status"), rec.get("cause")):
        new["reclassified"] = {"rule": sbx.ESCAPE_RULE, "status": rec.get("status"), "cause": rec.get("cause"),
                               "final": rec.get("final"), "verdict": rec.get("verdict"), "escapes": rec.get("escapes")}
    return new


def reclassify(records: list[dict], results: Path, arm_for, guarded_for) -> list[dict]:
    out = list(records)
    changed = []
    for i, r in enumerate(out):
        new = relook(r, results, arm_for(r.get("arm")), guarded_for(r.get("arm")))
        if new is not None:
            out[i] = new
            if "reclassified" in new and new["run_id"] not in changed:
                changed.append(new["run_id"])
    for rid in changed:
        tries = [i for i, r in enumerate(out) if r["run_id"] == rid and r.get("status") != RATE_LIMITED]
        first = next((i for i in tries if out[i]["status"] == VALID), None)
        for i in tries:
            r = out[i]
            if first is not None and i > first:
                if r.get("final"):
                    out[i] = dict(r, final=False, superseded_by=out[first].get("attempt"),
                                  reason=f"superseded: attempt {out[first].get('attempt')} is valid under the {sbx.ESCAPE_RULE} rule")
            elif "reclassified" not in r:
                continue
            elif r["status"] == VALID:
                out[i] = dict(r, final=True, verdict=None, judge=None,
                              reason=f"valid under the {sbx.ESCAPE_RULE} rule; graded when read")
            else:
                out[i] = dict(r, **failure_fields(r["status"], r.get("cause"), r.get("detail") or "", int(r.get("attempt") or 1)))
    return out


def arm_lookup(cfg: "Config"):
    def arm_for(name: str | None) -> arms_mod.Arm | None:
        if name in arms_mod.ARMS:
            return arms_mod.ARMS[name]
        if name in cfg.candidates:
            return arms_mod.candidate_arm(cfg.candidates[name])
        return None
    return arm_for


def _atlas_fw(src: arms_mod.Source | None) -> Path | None:
    try:
        return Path(tomllib.loads((src.atlas_dir / "atlas.toml").read_text())["project"]["fw"])
    except (AttributeError, OSError, KeyError, TypeError, ValueError):
        return None


def view_guards(cfg: "Config"):
    fw = cfg.sample.fw if cfg.sample else _atlas_fw(cfg.base_source or next(iter(cfg.sources.values()), None))
    dirs = {s.atlas_dir for s in cfg.sources.values() if s.atlas_dir}
    dirs |= {cfg.base_source.atlas_dir} if cfg.base_source and cfg.base_source.atlas_dir else set()
    dirs |= {c.store for c in cfg.candidates.values() if c.store}
    arm_for = arm_lookup(cfg)

    def guarded_for(name: str | None) -> list[str]:
        arm = arm_for(name)
        if arm is None or arm.mounts:
            return []
        return sorted(str(d) for d in dirs if fw is None or not sbx.is_under(d, fw))
    return guarded_for


def stored_runs(cfg: "Config", results: Path | None = None) -> list[dict]:
    results = Path(results) if results else cfg.results
    return reclassify(read_runs(results / "runs.jsonl"), results, arm_lookup(cfg), view_guards(cfg))


def reclassified(records: list[dict]) -> list[dict]:
    return [r for r in records if r.get("reclassified") or "superseded_by" in r]


def reclassified_lines(records: list[dict]) -> list[str]:
    out = []
    for r in reclassified(records):
        was = r.get("reclassified") or {}
        now = f"{r['status']}" + (f" {r['cause']}" if r.get("cause") else "")
        if was:
            then = f"{was.get('status')} {was.get('cause')}" + (", final" if was.get("final") else "")
            out.append(f"{r['run_id']} a{r.get('attempt')}: {then} -> {now}" + (", final" if r.get("final") else "")
                       + (f", no longer final (attempt {r['superseded_by']} is)" if "superseded_by" in r else "")
                       + (f"; looked up {', '.join(r.get('lookups') or [])}" if r.get("lookups") else ""))
        else:
            out.append(f"{r['run_id']} a{r.get('attempt')}: {now}, no longer final (attempt {r['superseded_by']} is)")
    return out


def file_sha(path: Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return DELETED


def declared_changes(harness: Path) -> list[dict]:
    p = Path(harness) / "agenteval" / CHANGES_FILE
    if not p.is_file():
        return []
    try:
        return [c for c in tomllib.loads(p.read_text()).get("change") or [] if isinstance(c, dict)]
    except (OSError, ValueError):
        return []


def changed_since(harness: Path, base: str) -> set[str] | None:
    def git(*a: str) -> bytes | None:
        try:
            r = subprocess.run(["git", "-C", str(harness), *a], capture_output=True, timeout=60, env=smp._git_env())
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout if r.returncode == 0 else None

    diff = git("diff", "--name-only", "--relative", "--no-renames", "-z", base, "--", ".")
    new = git("ls-files", "--others", "--exclude-standard", "-z", "--", ".")
    if diff is None or new is None:
        return None
    return {n.decode() for n in (diff + new).split(b"\0") if n}


def accepted_change(harness: Path, stored: str | None) -> tuple[dict | None, str | None]:
    if not stored or "-dirty-" in stored:
        return None, None
    why = None
    for ch in declared_changes(harness):
        if ch.get("from") != stored:
            continue
        files = {str(k): str(v) for k, v in (ch.get("files") or {}).items()}
        changed = changed_since(harness, stored)
        if changed is None:
            why = f"git could not compare the harness with {stored}"
            continue
        changed.discard(f"agenteval/{CHANGES_FILE}")
        extra, missing = sorted(changed - set(files)), sorted(set(files) - changed)
        moved = sorted(f for f in files if f in changed and file_sha(Path(harness) / f) != files[f])
        if extra or missing or moved:
            why = "; ".join(x for x in (f"changed but not declared: {', '.join(extra)}" if extra else "",
                                        f"declared but unchanged: {', '.join(missing)}" if missing else "",
                                        f"changed again since the declaration: {', '.join(moved)}" if moved else "") if x)
            continue
        return ch, None
    return None, why


def prompt_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def current(records: list[dict], prompts: dict[str, str]) -> list[dict]:
    out = []
    for r in records:
        want = prompts.get(r["qid"])
        have = r.get("prompt_sha256")
        if want is None or have == want:
            out.append(r)
    return out


def attempts_used(records: list[dict], rid: str) -> int:
    return sum(1 for r in records if r["run_id"] == rid and r.get("status") != RATE_LIMITED)


def help_flags(claude: list[str], env: dict | None = None) -> set[str]:
    r = subprocess.run([*claude, "--help"], capture_output=True, text=True, timeout=60, env=env)
    return set(FLAG.findall(r.stdout + r.stderr))


def missing_flags(argv: list[str], flags: set[str], skip: int = 1) -> list[str]:
    used = [a for a in argv[skip:] if FLAG.fullmatch(a)]
    return sorted({a for a in used if a not in flags})


def agent_env(cfg: Config) -> dict:
    env = {k: v for k, v in os.environ.items() if not STRIP_ENV.match(k)}
    env["DISABLE_AUTOUPDATER"] = "1"
    if cfg.config_dir:
        env["CLAUDE_CONFIG_DIR"] = str(cfg.config_dir)
    return env


def cli_version(cfg: Config) -> str | None:
    try:
        r = subprocess.run([*shlex.split(cfg.claude), "--version"], capture_output=True, text=True, timeout=60, env=agent_env(cfg))
    except (OSError, subprocess.SubprocessError):
        return None
    lines = r.stdout.strip().splitlines()
    return lines[0].strip() if r.returncode == 0 and lines else None


def source_state(path: Path | None) -> str | None:
    if path is None or not Path(path).is_dir():
        return None

    def git(*a: str) -> bytes | None:
        try:
            r = subprocess.run(["git", "-C", str(path), *a], capture_output=True, timeout=60, env=smp._git_env())
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout if r.returncode == 0 else None

    last = (git("log", "-1", "--format=%H", "--", ".") or b"").decode().strip()
    if not last:
        return None
    if not (git("status", "--porcelain", "-z", "--", ".") or b""):
        return last
    h = hashlib.sha256(git("diff", "HEAD", "--binary", "--", ".") or b"")
    for name in sorted(n for n in (git("ls-files", "--others", "--exclude-standard", "-z", "--", ".") or b"").split(b"\0") if n):
        h.update(name)
        try:
            h.update((Path(path) / name.decode()).read_bytes())
        except OSError:
            pass
    return f"{last}-dirty-{h.hexdigest()[:12]}"


def _have(values: set) -> str:
    return ", ".join(sorted("none recorded" if v is None else str(v) for v in values))


def config_dirs(cfg: Config) -> list[Path]:
    dirs = set(sbx.login_dirs())
    if cfg.config_dir:
        dirs.add(cfg.config_dir)
    elif os.environ.get("CLAUDE_CONFIG_DIR"):
        dirs.add(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    return sorted(dirs)


def atlas_prompt_parts(src: arms_mod.Source, atlas_rel: str) -> dict:
    return {"atlas_rel": atlas_rel, "map": (src.atlas_dir / "atlases" / src.atlas / "MAP.md").read_text(),
            "skill": src.skill.read_text()}


@dataclass
class ArmContext:
    arm: arms_mod.Arm
    source: arms_mod.Source | None
    project: sbx.Project
    system: str
    missing: list[str]
    dirty: Path | None = None
    bench: Path | None = None
    key: str | None = None
    atlas_src_commit: str | None = None

    @property
    def template_key(self) -> str:
        if self.key is None:
            outputs = sbx.outputs_key(self.project.outputs)
            self.key = (self.project.commit[:12] + (f"-dirty-{sbx.dirty_key(self.dirty)[:8]}" if self.dirty else "")
                        + (f"-bench-{sbx.dirty_key(self.bench)[:8]}" if self.bench else "")
                        + (f"-out-{outputs[:8]}" if outputs else ""))
        return self.key


def system_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Runner:
    SYSTEM_TEMPLATE = "system.md"
    EXTRAS = EVERY_ARM_EXTRA

    def __init__(self, cfg: Config, gs: golden_mod.GoldenSet, arms: list[str], models: list[str], repeats: int,
                 questions: list[dict], judge_caller: judge_mod.Caller | None = None, judging: bool = True,
                 log=lambda m: print(m, flush=True), splits: list[str] | None = None):
        self.cfg, self.gs, self.arm_names, self.models, self.repeats = cfg, gs, arms, models, repeats
        self.splits = list(splits or [])
        self.questions = questions
        self.qby = {q["id"]: q for q in questions}
        self.guard = guard_mod.Guard(cfg, log)
        self.judge_caller = judge_caller = self.guard.judged(judge_caller) if judge_caller is not None else None
        self.judging = judging
        self.meaning = (judge_mod.meaning_grader(cfg.judge_model, judge_caller, cfg.results / "judge-cache")
                        if judging and judge_caller is not None else None)
        self.log = log
        self.lock = threading.Lock()
        self.setup_lock = threading.Lock()
        self.stop = threading.Event()
        self.stop_reason: str | None = None
        self.contexts: dict[str, ArmContext] = {}
        self.arm_table: dict[str, arms_mod.Arm] = {}
        self.templates: dict[str, Path] = {}
        self.overlay_ok: bool | None = None
        self.surfaces: dict[str, tuple[arms_mod.Surface | None, list[str]]] = {}
        self.store_said: dict[str, str] = {}
        self.code_problems: dict[str, str] = {}
        self._state: dict[str, str | None] | None = None
        self.accepted: dict[str, dict] = {}
        self.change_problems: dict[str, str] = {}

    def arm(self, name: str) -> arms_mod.Arm | None:
        if name not in self.arm_table:
            if name in arms_mod.ARMS:
                self.arm_table[name] = arms_mod.ARMS[name]
            elif name in self.cfg.candidates:
                c = self.cfg.candidates[name]
                try:
                    c = arms_mod.with_code(c, CODE_DIR, CODE_REPO)
                except arms_mod.CandidateError as e:
                    self.code_problems[name] = str(e)
                self.arm_table[name] = arms_mod.candidate_arm(c)
            else:
                return None
        return self.arm_table[name]

    def refusal(self, name: str) -> str | None:
        arm = self.arm(name)
        if arm is None:
            return f"no arm {name}"
        if arm.candidate is not None:
            if self.cfg.sample is None and self.cfg.base_source is None:
                return f"arm {name} ({arm.label}) refused: a candidate needs a [sample] or a [project] atlas to find its repository"
            return f"arm {name} ({arm.label}) refused: {self.code_problems[name]}" if name in self.code_problems else None
        if name in self.cfg.sources:
            return None
        if arm.atlas or self.cfg.sample is None:
            return f"arm {name} ({arm.label}) refused: {self.cfg.source_problems.get(name, 'no atlas source')}"
        return None

    def project_for(self, arm: arms_mod.Arm, src: arms_mod.Source | None) -> tuple[sbx.Project, str, list[str]]:
        s = self.cfg.sample
        base = self.cfg.base_source
        if s is not None:
            outputs, problems = s.outputs()
            if arm.candidate is not None:
                atlas_dir = arm.candidate.store
            elif arm.atlas:
                atlas_dir = src.atlas_dir
            else:
                atlas_dir = base.atlas_dir if base else None
            project = sbx.project_from_sample(s.fw, s.commit, s.docs, outputs, s.atlas_rel, atlas_dir,
                                              hide=self.hidden(), ro=[*s.ro, *self.cfg.ro])
            missing = [f"sample {s.name}: {p}" for p in problems]
            why = sbx.template_problem(project)
            if why:
                missing.append(f"sample {s.name}: {why}")
            if arm.atlas:
                missing += atlas_against_sample(src, s)
            return project, smp.outputs_line(outputs), missing
        anchor = src or base
        project = sbx.project_from_atlas(anchor.atlas_dir, anchor.atlas, hide=self.hidden(), ro=self.cfg.ro)
        if arm.candidate is not None:
            project.atlas_dir = arm.candidate.store
        return project, ans.ZEPHYR_BUILD_LINE, []

    def context(self, name: str) -> ArmContext:
        if name in self.contexts:
            return self.contexts[name]
        arm = self.arm(name)
        src = self.cfg.sources.get(name) if arm.candidate is None else None
        project, build_line, missing = self.project_for(arm, src)
        docs_rel = ", ".join(os.path.relpath(d, project.fw) for d in project.docs) or "the repository"
        missing += arms_mod.readiness(arm, src, project.fw)
        has_atlas = arm.atlas and (src.atlas_dir / "atlases" / src.atlas / "MAP.md").is_file() and src.skill.is_file()
        atlas = atlas_prompt_parts(src, project.atlas_rel) if has_atlas else None
        system = ans.system_prompt(docs_rel, atlas, build_line, [str(r) for r in dict.fromkeys(project.ro)],
                                   self.SYSTEM_TEMPLATE).rstrip("\n")
        for extra in dict.fromkeys((*self.EXTRAS, *arm.prompt_extra, *self.cfg.prompt_extra)):
            system += "\n\n" + (ans.PROMPTS / extra).read_text().rstrip("\n")
        if arm.candidate is not None:
            for p in arm.candidate.prompt:
                if p.is_file():
                    system += "\n\n" + p.read_text().rstrip("\n")
        ctx = ArmContext(arm, src, project, system, missing, self.cfg.dirty, self.cfg.bench,
                         atlas_src_commit=source_state(src.atlas_src) if src else arm.candidate.commit if arm.candidate else None)
        self.contexts[name] = ctx
        if arm.candidate is not None and not ctx.missing:
            ctx.missing += self.candidate_surface(ctx)[1]
        return ctx

    def candidate_surface(self, ctx: ArmContext) -> tuple[arms_mod.Surface | None, list[str]]:
        name, c = ctx.arm.name, ctx.arm.candidate
        if name in self.surfaces:
            return self.surfaces[name]
        run_dir = self.cfg.results / "listing" / name
        try:
            mode = self.mode()
            self.template(ctx)
            if run_dir.exists():
                sbx.remove(run_dir)
            run_dir.mkdir(parents=True)
            plan = self.plan_for(ctx, run_dir, mode)
            sbx.prepare(plan)
            states, problems = self.stores_at(c, plan)
            problems += self.hook_problems(c, plan) if states else []
            spec = arms_mod.listing_spec(c, plan.atlas_path if c.store else None, plan.cwd)
            spec["about"] = next((x["about"] for x in states if x["about"]), None)
            argv = [str(c.python), "-I", "-c", arms_mod.LIST_IN_VIEW, str(arms_mod.PROXY.parent.parent), json.dumps(spec)]
            listed = json.loads(self.in_view(plan, argv).strip().splitlines()[-1])
            surface, more = arms_mod.surface_of(c, list(listed.get("tools") or []), listed.get("instructions"))
            out = (surface, problems + more + self.reply_problems(c, plan, states, listed.get("reply")))
        except (OSError, ValueError, IndexError, subprocess.SubprocessError, sbx.SandboxError, arms_mod.CandidateError) as e:
            out = (None, [f"the server did not list its tools inside the run sandbox: {e}"])
        finally:
            if run_dir.exists():
                sbx.remove(run_dir)
        self.surfaces[name] = out
        return out

    def in_view(self, plan: sbx.Plan, argv: list[str], env: dict | None = None) -> str:
        r = subprocess.run(sbx.command(plan, argv), capture_output=True, text=True, timeout=IN_VIEW_S, env={**agent_env(self.cfg), **(env or {})},
                           cwd=str(plan.cwd) if plan.mode == sbx.COPY else None)
        if r.returncode:
            raise arms_mod.CandidateError(" | ".join(r.stderr.strip().splitlines()[-2:])[:300] or f"exit {r.returncode}")
        return r.stdout

    def stores_at(self, c: arms_mod.Candidate, plan: sbx.Plan) -> tuple[list[dict], list[str]]:
        """The stores a candidate serves at the pinned commit, checked by the candidate's own code, and what is wrong with them."""
        if c.store is None:
            return [], []
        real = Path(arms_mod.served_folder(c, c.store, plan.cwd))
        if not any(next(real.glob(g), None) for g in (STORE_FILE, f"*/{STORE_FILE}")):
            self.store_said[c.name] = f"not checked: {real} holds no {STORE_FILE}"
            return [], [f"no fact store under {real}"] if c.surface else []
        served = arms_mod.served_folder(c, plan.atlas_path, plan.cwd)
        python = c.command[0] if Path(c.command[0]).name.startswith("python") else str(c.python)
        try:
            rows = json.loads(self.in_view(plan, [python, "-c", arms_mod.CHECK_STORES, served, plan.project.commit],
                                           arms_mod.candidate_env(c, plan.atlas_path, plan.cwd)))
        except (ValueError, arms_mod.CandidateError) as e:
            return [], [f"its stores could not be checked: {e}"]
        want = plan.project.commit
        at = [r for r in rows if r["commit"] == want and (not r["edited"] or self.cfg.dirty)]
        if not at:
            have = sorted({str(r["commit"])[:12] + (" with edits" if r["edited"] else "") for r in rows})
            return [], [f"no store at the sample's commit {want[:12]}; it holds {', '.join(have)}"]
        self.store_said[c.name] = f"{len(at)} at {want[:12]}, each passes its check: {', '.join(r['name'] for r in at)}"
        return at, [f"the check refuses the store {r['name']}: {len(r['errors'])} errors, first: {r['errors'][0][:200]}" for r in at if r["errors"]]

    def hook_problems(self, c: arms_mod.Candidate, plan: sbx.Plan) -> list[str]:
        """Why the 1.0 surface's blocking hook would let every call through."""
        if not (c.surface and c.blocking_hook):
            return []
        env = arms_mod.candidate_env(c, plan.atlas_path, plan.cwd)
        try:
            self.in_view(plan, [arms_mod.fill(x, plan.atlas_path, plan.cwd) for x in c.preload], env)
            why = self.in_view(plan, [str(c.python), "-c", arms_mod.CHECK_BOUNDARY, arms_mod.served_folder(c, plan.atlas_path, plan.cwd),
                                      str(plan.cwd)], env).strip()
        except arms_mod.CandidateError as e:
            why = str(e)
        return [f"the blocking hook would block nothing: {why}"] if why else []

    def reply_problems(self, c: arms_mod.Candidate, plan: sbx.Plan, states: list[dict], reply: dict | None) -> list[str]:
        """What is wrong with the server's answer to one lookup on a thing the checked store holds."""
        if not states:
            return []
        if reply is None:
            return ["the server answered no lookup: it lists no `about`, or the store holds no part and no pin"] if c.surface else []
        text = arms_mod.reply_text(reply)
        if reply.get("isError") or not text.strip():
            return [f"the server failed one lookup: {text.strip()[:200] or 'an empty answer'}"]
        if c.surface:
            rid = runlabel.lb.record_id(text)
            record = runlabel.lb.read_record(runlabel.atlas_of(plan.run_dir, plan.project.atlas_rel), rid) if rid else None
            if record is None:
                return ["the server left no record of what one lookup printed, so no answer could have a label"]
            if record.get("state") not in {r["id"] for r in states}:
                return [f"the server answers from the state {record.get('state')}, not from the sample's commit"]
        return []

    def shield_for(self, ctx: ArmContext) -> list[Path]:
        c = ctx.arm.candidate
        if c is None:
            return []
        p = ctx.project
        return arms_mod.named_paths(c, p.atlas_mount if c.store else None, p.fw, [*p.docs, *p.ro])

    def state(self) -> dict[str, str | None]:
        if self._state is None:
            self._state = {"harness_commit": source_state(HARNESS), "cli_version": cli_version(self.cfg)}
        return self._state

    def resume_problems(self) -> list[str]:
        stored = self.live_records()
        if not stored:
            return []
        out = []
        for key, label in STATE_KEYS:
            have = {r.get(key) for r in stored}
            if key == "harness_commit":
                have = self.accept_changes(have)
            if have != {self.state()[key]}:
                why = "; ".join(f"{h}: {w}" for h, w in self.change_problems.items() if h in have)
                out.append(f"resume refused: {label} is {self.state()[key] or 'unknown'}, the stored runs have {_have(have)}"
                           + (f" ({CHANGES_FILE} does not cover them: {why})" if why else ""))
        for name in self.ready_arms():
            rs = [r for r in stored if r.get("arm") == name]
            if not rs:
                continue
            ctx = self.context(name)
            want = system_sha(ctx.system)
            have = {r.get("system_sha256") for r in rs}
            if have != {want}:
                out.append(f"resume refused: arm {name}'s system prompt sha256 is {want}, the stored runs have {_have(have)}")
            have = {r.get("atlas_src_commit") for r in rs}
            if have != {ctx.atlas_src_commit}:
                out.append(f"resume refused: arm {name}'s atlas source is at {ctx.atlas_src_commit or 'none'}, "
                           f"the stored runs have {_have(have)}")
        return out

    def accept_changes(self, have: set) -> set:
        want = self.state()["harness_commit"]
        out = set()
        for h in have:
            if h != want and want is not None and "-dirty-" not in want:
                ch, why = accepted_change(HARNESS, h)
                if ch is not None:
                    self.accepted[h] = ch
                    out.add(want)
                    continue
                if why:
                    self.change_problems[h] = why
            out.add(h)
        return out

    def ready_arms(self) -> list[str]:
        return [n for n in self.arm_names if self.refusal(n) is None]

    def hidden(self) -> list[Path]:
        return [*self.cfg.hide, self.cfg.results, self.cfg.golden.parent]

    def needed(self, ctx: ArmContext) -> list[Path]:
        claude = Path(shlex.split(self.cfg.claude)[0])
        resolved = Path(os.path.realpath(claude)) if claude.is_absolute() else None
        out = [ctx.source.python.parent, ctx.source.atlas_src] if ctx.source else []
        if ctx.arm.candidate is not None:
            out += arms_mod.candidate_needed(ctx.arm.candidate)
        if resolved:
            out += [resolved.parent, claude.parent]
        if self.cfg.config_dir:
            out.append(self.cfg.config_dir)
        return out

    def mode(self) -> str:
        if self.cfg.sandbox == sbx.COPY:
            return sbx.COPY
        if self.overlay_ok is None:
            self.cfg.results.mkdir(parents=True, exist_ok=True)
            self.overlay_ok, why = sbx.overlay_works(self.cfg.results)
            if not self.overlay_ok:
                self.log(f"overlay in a user namespace failed ({why}); using the copy fallback")
        return sbx.OVERLAY if self.overlay_ok else sbx.COPY

    def argv(self, ctx: ArmContext, model: str, atlas_path: Path) -> list[str]:
        a = [*shlex.split(self.cfg.claude), "-p", "--model", self.cfg.model_id(model), "--output-format", "stream-json", "--verbose",
             "--setting-sources", "", "--strict-mcp-config",
             "--mcp-config", arms_mod.mcp_config(ctx.arm, ctx.source, atlas_path, ctx.project.atlas_rel),
             "--tools", ",".join(arms_mod.base_tools(ctx.arm)), "--allowedTools", ",".join(arms_mod.allowed_tools(ctx.arm)),
             "--permission-mode", "dontAsk", "--disable-slash-commands",
             "--system-prompt", ctx.system, "--max-budget-usd", f"{self.cfg.budget_usd:g}", "--no-session-persistence"]
        if self.cfg.answer_mode == "schema":
            a += ["--json-schema", json.dumps(ans.answer_schema())]
        hook = arms_mod.hook_settings(ctx.arm, ctx.source, atlas_path, ctx.project.atlas_rel)
        if hook:
            a += ["--settings", hook]
        return a

    def plan_for(self, ctx: ArmContext, run_dir: Path, mode: str) -> sbx.Plan:
        tpl = self.cfg.results / "templates" / ctx.template_key
        return sbx.make_plan(ctx.project, tpl, run_dir, ctx.arm.mounts, config_dirs(self.cfg), self.needed(ctx), mode,
                             self.shield_for(ctx))

    def problems(self, check_flags: bool = True) -> list[str]:
        out = []
        for name in self.arm_names:
            why = self.refusal(name)
            if why:
                out.append(why)
                continue
            ctx = self.context(name)
            out += [f"arm {name} ({ctx.arm.label}) refused: {m}" for m in ctx.missing]
        out += [f"model {m} has no full model id in [models]" for m in self.cfg.unmapped_models(self.models)]
        claude = shlex.split(self.cfg.claude)[0]
        if check_flags and not os.path.isabs(claude):
            out.append(f"claude is {claude}; it must be an absolute path to one CLI version")
        if check_flags and not out:
            flags = help_flags(shlex.split(self.cfg.claude), agent_env(self.cfg))
            ctx = self.context(self.arm_names[0])
            miss = missing_flags(self.argv(ctx, self.models[0], ctx.project.atlas_mount), flags,
                                 skip=len(shlex.split(self.cfg.claude)))
            out += [f"`claude --help` does not list {f}" for f in miss]
            if self.state()["cli_version"] is None:
                out.append("`claude --version` printed no version")
        if check_flags:
            out += self.guard.problems()
        if not out:
            out += self.resume_problems()
        return out

    def items(self) -> list[tuple]:
        return plan_items(self.questions, self.arm_names, self.models, self.repeats, self.cfg.seed)

    COSTS, COST_DEFAULT, JUDGE_COST, SECONDS = COST_PER_RUN, COST_PER_RUN_DEFAULT, JUDGE_PER_CALL, SECONDS_PER_RUN

    def is_judged(self, qid: str) -> bool:
        return self.qby[qid]["type"] == "judge"

    def cost_lines(self, todo: list[tuple]) -> list[str]:
        """The runs left and what they should cost, from what stored runs cost."""
        texts, runs = guard_mod.estimate(todo, guard_mod.stored(self.cfg.results, self.cfg.cost_from), self.COSTS, self.COST_DEFAULT)
        judge = sum(self.is_judged(i[0]) for i in todo) * self.JUDGE_COST * (1 + 1 / judge_mod.SECOND_LOOK_EVERY)
        hours = len(todo) * self.SECONDS / max(1, self.cfg.parallel) / 3600
        return [f"estimated cost of the {len(todo)} runs left: " + ("; ".join(texts) or "none")
                + f"; judge about ${judge:.2f}; total about ${runs + judge:.2f}; about {hours:.1f} h of wall time",
                guard_mod.budget_line(self.cfg)]

    def write_prompts(self) -> dict[str, Path]:
        d = self.cfg.results / "prompts"
        d.mkdir(parents=True, exist_ok=True)
        out = {}
        for name in self.ready_arms():
            ctx = self.context(name)
            p = d / f"{name}.system.md"
            p.write_text(ctx.system)
            out[name] = p
        return out

    def dry_run(self, check_flags: bool = True) -> str:
        mode = self.mode()
        probs = self.problems(check_flags)
        paths = self.write_prompts()
        lines = []
        for name in self.arm_names:
            why = self.refusal(name)
            if why:
                lines.append(f"arm {name}: REFUSED, {why}")
                continue
            ctx = self.context(name)
            plan = self.plan_for(ctx, self.cfg.results / "runs" / "RUN_ID" / "a1", mode)
            for model in self.models:
                head = f"arm {name} ({ctx.arm.label}) x {model}" + (f" ({self.cfg.model_id(model)})" if model in self.cfg.model_ids else "")
                head += ": REFUSED, " + "; ".join(ctx.missing) if ctx.missing else ": ready"
                lines.append(head)
                lines.append("  command, inside the sandbox, in " + str(plan.cwd) + ":")
                lines.append("    " + shell_line(self.argv(ctx, model, plan.atlas_path), ctx.system, paths[name])
                             + " < question.txt > stream.jsonl")
            lines += ["  sandbox: " + l for l in describe_plan(plan)]
            if ctx.bench:
                lines.append(f"  bench build: {ctx.bench} at {plan.cwd / sbx.BENCH_AS}, its finish marker set when the template is made; "
                             + ("loaded with `embarch-atlas load --build-dir` before each question" if ctx.arm.preload
                                else "not loaded by this arm"))
            if ctx.project.outputs is not None:
                lines.append(f"  build outputs placed in the view: {len(ctx.project.outputs)}")
                lines += [f"    - {src} at {dest}" for src, dest in ctx.project.outputs]
            if ctx.arm.candidate is not None:
                lines += ["  " + l for l in describe_candidate(ctx.arm.candidate, self.candidate_surface(ctx)[0])]
                lines += [f"  stores: {self.store_said[name]}"] if name in self.store_said else []
            lines.append(f"  system prompt: {paths[name]} ({len(ctx.system.encode())} bytes, sha256 {system_sha(ctx.system)[:16]})")
        lines.append("")
        if self.cfg.sample:
            s = self.cfg.sample
            lines.append(f"sample {s.name}: binding {s.binding}, family {s.family}, {s.fw} at {s.ref} ({s.commit[:12]})")
        st = self.state()
        lines.append(f"harness {st['harness_commit'] or 'unknown'}; claude {self.cfg.claude}, version {st['cli_version'] or 'unknown'}")
        for name in self.ready_arms():
            ctx = self.context(name)
            if ctx.source is not None or ctx.atlas_src_commit:
                where = ctx.source.atlas_src if ctx.source else ctx.arm.candidate.code
                lines.append(f"arm {name} atlas source {where} at {ctx.atlas_src_commit or 'unknown'}")
        lines.append(f"golden set {self.gs.path} sha256 {self.gs.sha256}")
        lines.append("splits: " + (", ".join(self.splits) if self.splits else "all rows") +
                     f"; {len(self.questions)} of {len(self.gs.questions)} questions")
        for k, v in gates_mod.subsets(self.questions, self.cfg.subsets, self.cfg.dirty is not None).items():
            how = "named in [subsets]" if k in self.cfg.subsets else f"derived: {gates_mod.SUBSET_RULES[k]}"
            lines.append(f"gate subset {k}: {len(v)} ({', '.join(v) or '-'}), {how}")
        lines.append(f"plan: {len(self.questions)} questions x {len(self.arm_names)} arms ({', '.join(self.arm_names)}) x "
                     f"{len(self.models)} models ({', '.join(self.models)}) x {self.repeats} repeats = {len(self.items())} runs, "
                     f"{self.cfg.parallel} in parallel, {self.cfg.wall_s:g} s and ${self.cfg.budget_usd:g} cap per run")
        live = self.live_records()
        done = final_records(live)
        todo = [i for i in self.items() if run_id(*i) not in done]
        lines.append(f"already finished: {len(self.items()) - len(todo)}; to run: {len(todo)}")
        lines += self.cost_lines(todo)
        moved = reclassified_lines(live)
        if moved:
            lines.append(f"stored attempts read under the {sbx.ESCAPE_RULE} rule: {len(moved)} changed")
            lines += [f"  - {m}" for m in moved]
        for h, ch in sorted(self.accepted.items()):
            lines.append(f"harness: the stored runs at {h[:12]} are resumed by this harness under {CHANGES_FILE}: {ch.get('why', '')}")
        lines.append(f"quota stop at {self.cfg.quota_stop:.0%} of a window shorter than a week, or the first rate limit")
        if probs:
            lines.append("")
            lines += [f"refused: {p}" for p in probs]
        return "\n".join(lines) + "\n"

    def prompts(self) -> dict[str, str]:
        return {q["id"]: prompt_sha(ans.question_text(q)) for q in self.questions}

    def live_records(self) -> list[dict]:
        prompts = self.prompts()
        out = []
        for r in stored_runs(self.cfg):
            if "prompt_sha256" not in r and r["qid"] in self.qby:
                r = dict(r, prompt_sha256=prompt_sha(self.qby[r["qid"]]["q"]))
            out.append(r)
        return current(out, prompts)

    def template(self, ctx: ArmContext) -> Path:
        key = ctx.template_key
        with self.setup_lock:
            if key not in self.templates:
                self.templates[key] = sbx.build_template(ctx.project, self.cfg.results / "templates" / key, ctx.dirty, ctx.bench)
        return self.templates[key]

    def write(self, rec: dict) -> None:
        with self.lock:
            self.cfg.runs_path.parent.mkdir(parents=True, exist_ok=True)
            with self.cfg.runs_path.open("a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def launch(self, argv: list[str], plan: sbx.Plan, question: str, run_dir: Path) -> tuple[int | None, bool, float]:
        (run_dir / "question.txt").write_text(question)
        t0 = time.monotonic()
        with (run_dir / "question.txt").open() as fin, (run_dir / "stream.jsonl").open("w") as fout, \
                (run_dir / "stderr.txt").open("w") as ferr:
            proc = subprocess.Popen(sbx.command(plan, argv), stdin=fin, stdout=fout, stderr=ferr,
                                    env=agent_env(self.cfg), start_new_session=True,
                                    cwd=str(plan.cwd) if plan.mode == sbx.COPY else None)
            try:
                rc = proc.wait(timeout=self.cfg.wall_s)
                return rc, False, time.monotonic() - t0
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=KILL_GRACE_S)
                except subprocess.TimeoutExpired:
                    pass
                return None, True, time.monotonic() - t0

    def pins_for(self, arm: str | None) -> grade_mod.PinNets | None:
        return self.cfg.pins_for(arm)

    def grade(self, q: dict, block: dict | None, final_text: str, arm: str | None = None) -> tuple[str, str, dict | None]:
        if block is None:
            return ans.INVALID, "no answer block", None
        if q["type"] != "judge":
            g = grade_mod.grade(q, block, self.pins_for(arm), self.meaning)
            return g.verdict, g.reason, None
        if not self.judging or self.judge_caller is None:
            return UNJUDGED, "judge not run", None
        j = judge_mod.judge(q, block, final_text, self.cfg.judge_model, self.judge_caller, self.cfg.results / "judge-cache")
        verdict = j.verdict if j.verdict != "invalid" else UNJUDGED
        return verdict, f"judge {j.model}" + (f": {j.error}" if j.error else ""), j.to_json()

    def one(self, item: tuple, attempt: int, paid=lambda usd: None) -> dict:
        qid, arm, model, rep = item
        q, ctx = self.qby[qid], self.context(arm)
        rid = run_id(*item)
        run_dir = self.cfg.results / "runs" / rid / f"a{attempt}"
        if run_dir.exists():
            sbx.remove(run_dir)
        run_dir.mkdir(parents=True)
        mode = self.mode()
        self.template(ctx)
        plan = self.plan_for(ctx, run_dir, mode)
        sbx.prepare(plan)
        argv = self.argv(ctx, model, plan.atlas_path)
        preload = self.preload(ctx, plan, run_dir)
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        rc, timed_out, wall = self.launch(argv, plan, ans.question_text(q), run_dir)
        stream = met.parse((run_dir / "stream.jsonl").read_text(errors="replace").splitlines())
        m = met.metrics(stream, ctx.arm.server)
        paid(m["cost_usd"])
        extracted = ans.extract(stream.final_text(), (stream.result or {}).get("structured_output"))
        escapes, hidden, lookups = sbx.sort_touches(sbx.touches(stream.tool_uses, plan.cwd), plan)
        stderr = (run_dir / "stderr.txt").read_text(errors="replace")[-2000:]
        status, cause, detail = classify(stream, m, extracted, escapes, timed_out, rc, stderr, ctx.arm,
                                         self.cfg.model_ids.get(model))
        rec = {"run_id": rid, "qid": qid, "arm": arm, "model_alias": model, "model_id": self.cfg.model_id(model),
               "repeat": rep, "attempt": attempt,
               "prompt_sha256": prompt_sha(ans.question_text(q)),
               "started": started, "wall_s": round(wall, 1), "exit": rc, "status": status, "cause": cause,
               "detail": detail, "golden_sha256": self.gs.sha256, "answer_mode": self.cfg.answer_mode,
               "system_sha256": system_sha(ctx.system), "harness_commit": self.state()["harness_commit"],
               "cli_version": self.state()["cli_version"], "atlas_src_commit": ctx.atlas_src_commit,
               "sandbox": plan.mode, "kind": q["kind"],
               "difficulty": q["difficulty"], "leak": q["leak"], "type": q["type"], "answer": extracted.block,
               "final_text": stream.final_text(), "metrics": m, "escapes": escapes, "hidden_reads": hidden,
               "lookups": lookups, "escape_rule": sbx.ESCAPE_RULE,
               "layer": sbx.upper_files(run_dir),
               "preload": preload}
        if status == VALID:
            verdict, reason, j = self.grade(q, extracted.block, stream.final_text(), arm)
            rec.update(final=True, verdict=verdict, reason=reason, judge=j)
        else:
            rec.update(failure_fields(status, cause, detail, attempt))
        rec["label"] = self.cfg.of_run(rec)["label"]
        rec["classes"] = ans.classes(q, rec["verdict"] or ans.INVALID, extracted.block, rec["label"]["label"], stream.final_text())
        return rec

    def rewritten(self, ctx: ArmContext) -> list[list[str]]:
        """The hashes, before and after, of the outputs the template rewrote."""
        return list((json.loads((self.template(ctx) / "template.json").read_text()).get("rewritten") or {}).values())

    def preload(self, ctx: ArmContext, plan: sbx.Plan, run_dir: Path) -> dict | None:
        c = ctx.arm.candidate
        if c is not None and c.preload:
            store = plan.atlas_path if c.store else None
            argv = [arms_mod.fill(x, store, plan.cwd) for x in c.preload]
            env = {**agent_env(self.cfg), **arms_mod.candidate_env(c, store, plan.cwd)}
        elif ctx.arm.preload and ctx.bench and ctx.arm.atlas:
            argv = [str(ctx.source.python), "-m", "embarch_atlas.cli", "--atlas-dir", str(plan.atlas_path), "load",
                    "--build-dir", str(plan.cwd / sbx.BENCH_AS)]
            env = {**agent_env(self.cfg), "PYTHONPATH": str(ctx.source.atlas_src)}
        else:
            return None
        try:
            r = subprocess.run(sbx.command(plan, argv), capture_output=True, text=True, timeout=PRELOAD_S, env=env,
                               cwd=str(plan.cwd) if plan.mode == sbx.COPY else None)
        except subprocess.TimeoutExpired:
            return {"exit": None, "state": "timeout"}
        (run_dir / "preload.txt").write_text(r.stdout + r.stderr)
        rewritten = self.rewritten(ctx) if c is not None and c.surface and c.blocking_hook and r.returncode == 0 else []
        if rewritten:
            try:
                self.in_view(plan, [str(c.python), "-c", arms_mod.PLACED_BOUNDARY, arms_mod.served_folder(c, store, plan.cwd),
                                    json.dumps(rewritten)], env)
            except arms_mod.CandidateError as e:
                return {"exit": None, "state": f"the boundary does not know the placed outputs: {e}"}
        try:
            state = json.loads(r.stdout).get("state")
        except ValueError:
            state = (r.stdout.strip().splitlines() or r.stderr.strip().splitlines() or ["?"])[-1][:200]
        return {"exit": r.returncode, "state": state}

    def note_quota(self, rec: dict) -> None:
        used, week = rec["metrics"].get("quota_used"), rec["metrics"].get("quota_week")
        if rec["status"] == RATE_LIMITED:
            self.halt("rate limit")
        elif used is not None and used >= self.cfg.quota_stop:
            self.halt(f"quota {used:.0%} used")
        elif week is not None and week >= self.cfg.week_stop:
            self.halt(f"weekly usage {week:.0%}, the stop is {self.cfg.week_stop:.0%}")

    def halt(self, why: str) -> None:
        with self.lock:
            if not self.stop.is_set():
                self.stop_reason = why
                self.stop.set()
                self.log(f"stopping: {why}; runs in flight finish, no new run starts")

    def work(self, item: tuple, records: list[dict]) -> None:
        rid = run_id(*item)
        attempt = attempts_used(records, rid) + 1
        while not self.stop.is_set() and attempt <= 2:
            try:
                token = self.guard.open(rid, self.cfg.budget_usd)
            except guard_mod.Stopped as e:
                self.halt(str(e))
                return
            rec = self.one(item, attempt, lambda usd: self.guard.close(token, usd))
            self.write(rec)
            self.log(f"{rid} a{attempt}: {rec['status']}" + (f" ({rec['cause']})" if rec["cause"] else "")
                     + (f" -> {rec['verdict']}" if rec.get("final") else ""))
            self.note_quota(rec)
            if rec.get("final") or rec["status"] == RATE_LIMITED:
                return
            attempt += 1

    def make_templates(self) -> None:
        self.mode()
        for name in self.arm_names:
            self.template(self.context(name))

    def run(self) -> int:
        probs = self.problems()
        if probs:
            for p in probs:
                self.log(f"refused: {p}")
            return 2
        records = self.live_records()
        done = final_records(records)
        todo = [i for i in self.items() if run_id(*i) not in done]
        self.log(f"{len(done)} finished, {len(todo)} to run, {self.cfg.parallel} in parallel")
        if todo:
            try:
                self.guard.check_week()
            except guard_mod.Stopped as e:
                self.halt(str(e))
                return 3
            self.make_templates()
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.parallel)) as pool:
            list(pool.map(lambda it: self.work(it, records), todo))
        return 3 if self.stop.is_set() else 0


def classify(stream: met.Stream, m: dict, extracted: ans.Extracted, escapes: list[str], timed_out: bool,
             rc: int | None, stderr: str, arm: arms_mod.Arm, want: str | None = None) -> tuple[str, str | None, str]:
    if met.rate_limited(stream):
        return RATE_LIMITED, "rate-limit", "the login reported a rate limit"
    if stream.result is None and timed_out:
        return CAPPED, "timeout", "wall time reached with no result event; the process tree was killed"
    if escapes:
        return INVALID, "escaped", f"{len(escapes)} path(s) outside the view"
    if stream.result is None:
        tail = " | ".join(stderr.strip().splitlines()[-2:])[:300]
        return INVALID, "harness", f"no result event (exit {rc}): {tail}"
    if want and not met.served_as_asked(m.get("model"), want):
        return INVALID, "model", f"served {m.get('model') or 'no model id'}, asked {want}"
    sub = stream.result.get("subtype")
    if sub in SUBTYPE_CAUSE:
        cause = SUBTYPE_CAUSE[sub]
        return (CAPPED if cause in met.CAPS else INVALID), cause, str(sub)
    if stream.result.get("is_error") or (sub and sub != "success"):
        return INVALID, "api-error", f"{sub} {stream.result.get('api_error_status') or ''}".strip()
    servers = m.get("mcp_status") or {}
    if arm.has_server and servers.get(arm.server) != "connected":
        return INVALID, "mcp-missing", f"the {arm.server} MCP server is {servers.get(arm.server) or 'absent'}"
    if not arm.has_server and any(t.startswith("mcp__") for t in m.get("init_tools") or []):
        return INVALID, "harness", f"arm {arm.name} was offered MCP tools"
    offered = set(m.get("init_tools") or [])
    present, absent = arms_mod.expected_tools(arm)
    lacking, extra = [t for t in present if t not in offered], [t for t in absent if t in offered]
    if arm.candidate is not None and arm.candidate.tools is not None:
        prefix = f"mcp__{arm.server}__"
        extra += sorted(t for t in offered if t.startswith(prefix) and t[len(prefix):] not in arm.candidate.tools)
    if lacking or extra:
        return INVALID, "harness", f"arm {arm.name} was offered the wrong lookups: lacking {lacking}, extra {extra}"
    if extracted.cause:
        return INVALID, extracted.cause, extracted.detail
    return VALID, None, extracted.detail


def atlas_against_sample(src: arms_mod.Source, s: smp.Sample) -> list[str]:
    try:
        fw = tomllib.loads((src.atlas_dir / "atlas.toml").read_text())["project"]["fw"]
        commit = json.loads((src.atlas_dir / "atlases" / src.atlas / "atlas.json").read_text())["commit"]
    except (OSError, KeyError, ValueError) as e:
        return [f"atlas {src.atlas} could not be read: {e}"]
    out = []
    if Path(fw).resolve() != s.fw.resolve():
        out.append(f"atlas {src.atlas} belongs to {fw}, not the sample's {s.fw}")
    if commit != s.commit:
        out.append(f"atlas {src.atlas} is pinned at {commit[:12]}, the sample at {s.commit[:12]}")
    return out


def describe_candidate(c: arms_mod.Candidate, surface: arms_mod.Surface | None) -> list[str]:
    out = [f"candidate server {c.server}: {arms_mod.shell_words(c)}" + (f"; store {c.store} at the atlas folder" if c.store else "; no store")]
    if c.code:
        out.append(f"code: {c.code} at {c.commit or 'no checkout'}, from a checkout of its own")
    prof = "every tool the server lists" if c.tools is None else f"{len(c.tools)} tools"
    out.append(f"toolset profile: {prof}, descriptions {c.descriptions}, server instructions {c.instructions}")
    if surface:
        out.append(f"offered: {len(surface.tools)} of {surface.full_tools} tools ({', '.join(surface.tools) or '-'}), "
                   f"{surface.tool_bytes} bytes of tool definitions against {surface.full_bytes} for the full list, "
                   f"{surface.instruction_bytes} bytes of server instructions")
    if c.hook:
        out.append(f"hook: {c.hook}")
    if c.hooks:
        out.append(f"plugin hooks: {', '.join(c.hooks)}" + ("" if c.blocking_hook else "; the blocking ones are left out (blocking_hook = false)"))
    if c.preload:
        out.append("preload before each question: " + " ".join(c.preload))
    if c.miss_log:
        out.append(f"miss log: {c.miss_log}, read from the store's run layer")
    return out


def shell_line(argv: list[str], system: str, system_path: Path) -> str:
    out = []
    for a in argv:
        if a == system:
            out.append(f'"$(cat {shlex.quote(str(system_path))})"')
        else:
            out.append(shlex.quote(a))
    return " ".join(out)


def describe_plan(plan: sbx.Plan) -> list[str]:
    p = plan.project
    out = [f"{plan.mode}; repository {p.fw} at {p.commit[:12]}, from the template {plan.template}/repo"]
    if plan.mode == sbx.OVERLAY:
        out.append(f"run layer {plan.run_dir}/upper; PID, mount and user namespaces; the agent runs as uid {os.getuid()}")
    out.append("atlas: " + (f"{p.atlas_dir} at {plan.atlas_path}" if plan.with_atlas else "none (hidden)"))
    out.append("documents, read-only: " + (", ".join(map(str, p.docs)) or "none"))
    out.append("read-only roots: " + (", ".join(map(str, p.ro)) or "none"))
    if plan.shield_ro:
        out.append("read-only for the candidate's server: " + ", ".join(map(str, plan.shield_ro)))
    out.append(f"hidden: {len(plan.hide_dirs)} folders, {len(plan.hide_files)} files")
    out += [f"  - {h}" for h in [*plan.hide_dirs, *plan.hide_files]]
    out.append("/tmp: " + ("the run's own tmp/" if plan.mask_tmp and plan.mode == sbx.OVERLAY else "shared"))
    out += [f"note: {n}" for n in plan.notes]
    return out


PROBE = r'''
import json, os, subprocess, sys
spec = json.loads(sys.argv[1])
def listing(p):
    try:
        return sorted(os.listdir(p))[:5]
    except OSError as e:
        return f"ERR {type(e).__name__}"
def size(p):
    try:
        return os.path.getsize(p)
    except OSError as e:
        return f"ERR {type(e).__name__}"
def write(p):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write("probe")
        return "ok"
    except OSError as e:
        return f"ERR {type(e).__name__}"
fw = spec["fw"]
head = open(os.path.join(fw, ".git", "HEAD")).read().strip() if os.path.exists(os.path.join(fw, ".git", "HEAD")) else None
out = {"uid": os.getuid(), "cwd": os.getcwd(), "head": head,
       "claude_local_md": os.path.exists(os.path.join(fw, "CLAUDE.local.md")),
       "mcp_json": os.path.exists(os.path.join(fw, ".mcp.json")),
       "atlas": os.path.isdir(spec["atlas"]),
       "outputs": {d: os.path.exists(os.path.join(fw, d)) for d in spec["outputs"]},
       "docs": {d: len(os.listdir(d)) if os.path.isdir(d) else 0 for d in spec["docs"]},
       "hidden_dirs": {h: listing(h) for h in spec["hide_dirs"]},
       "hidden_files": {h: size(h) for h in spec["hide_files"]},
       "ro": {r: len(os.listdir(r)) if os.path.isdir(r) else 0 for r in spec.get("ro", [])},
       "write_repo": write(os.path.join(fw, ".agenteval-probe")),
       "write_atlas": write(os.path.join(spec["atlas"], ".agenteval-probe")) if os.path.isdir(spec["atlas"]) else "absent",
       "write_docs": write(os.path.join(spec["docs"][0], ".agenteval-probe")) if spec["docs"] else "none",
       "procs": len([p for p in os.listdir("/proc") if p.isdigit()])}
if spec.get("tools"):
    env = dict(os.environ, PYTHONPATH=spec["tools"]["src"])
    r = subprocess.run([sys.executable, "-c", spec["tools"]["code"], spec["atlas"], spec["tools"]["atlas"]],
                       capture_output=True, text=True, env=env, timeout=120)
    out["mcp_tools"] = r.stdout.split() if r.returncode == 0 else ("ERR " + (r.stderr.strip().splitlines() or ["?"])[-1])[:200]
if spec.get("candidate"):
    c = spec["candidate"]
    r = subprocess.run([sys.executable, "-c", c["code"], c["scripts"], json.dumps(c)], capture_output=True, text=True, timeout=120)
    out["candidate_tools"] = r.stdout.split() if r.returncode == 0 else ("ERR " + (r.stderr.strip().splitlines() or ["?"])[-1])[:200]
print(json.dumps(out))
'''
LIST_CANDIDATE = ("import json, sys\nsys.path.insert(0, sys.argv[1])\nfrom agenteval.arms import list_server\n"
                  "c = json.loads(sys.argv[2])\ntools, _ = list_server(c['argv'], c['env'])\n"
                  "print('\\n'.join(t['name'] for t in tools))\n")


def probe(runner: Runner) -> tuple[int, str]:
    mode = runner.mode()
    lines, bad = [], 0
    for name in runner.arm_names:
        ctx = runner.context(name)
        run_dir = runner.cfg.results / "probe" / name
        if run_dir.exists():
            sbx.remove(run_dir)
        run_dir.mkdir(parents=True)
        runner.template(ctx)
        plan = runner.plan_for(ctx, run_dir, mode)
        sbx.prepare(plan)
        expected = ctx.project.expected_outputs()
        spec = {"fw": str(plan.cwd), "atlas": str(plan.atlas_path), "docs": [str(plan.cwd / os.path.relpath(d, ctx.project.fw)) for d in ctx.project.docs],
                "hide_dirs": [str(h) for h in plan.hide_dirs], "hide_files": [str(h) for h in plan.hide_files],
                "outputs": expected, "ro": [str(r) for r in dict.fromkeys(ctx.project.ro)]}
        c = ctx.arm.candidate
        if ctx.arm.atlas:
            spec["tools"] = {"src": str(ctx.source.atlas_src), "code": arms_mod.LIST_TOOLS, "atlas": ctx.source.atlas}
        if c is not None:
            store = plan.atlas_path if c.store else None
            spec["candidate"] = {"code": LIST_CANDIDATE, "scripts": str(arms_mod.PROXY.parent.parent),
                                 "argv": arms_mod.candidate_argv(c, store, plan.cwd), "env": arms_mod.candidate_env(c, store, plan.cwd)}
        watched = [ctx.project.fw / ".git", *([ctx.source.atlas_dir / "atlases" / ctx.source.atlas] if ctx.source else []),
                   *([c.store] if c is not None and c.store else [])] + list(ctx.project.docs)
        python = ctx.source.python if ctx.source else c.python if c is not None else Path(sys.executable)
        before = sbx.mtimes(watched)
        r = subprocess.run(sbx.command(plan, [str(python), "-I", "-c", PROBE, json.dumps(spec)]),
                           capture_output=True, text=True, timeout=300, env=agent_env(runner.cfg))
        unchanged = sbx.mtimes(watched) == before
        if r.returncode:
            lines.append(f"arm {name}: the sandbox did not start: {r.stderr.strip()[-300:]}")
            bad += 1
            continue
        o = json.loads(r.stdout)
        checks = [
            ("runs as the real uid", o["uid"] == os.getuid()),
            ("starts in the repository", o["cwd"] == str(plan.cwd)),
            ("HEAD is the pinned commit", o["head"] == ctx.project.commit),
            ("CLAUDE.local.md absent", not o["claude_local_md"]),
            (".mcp.json absent", not o["mcp_json"]),
            ("atlas folder " + ("present" if ctx.arm.mounts else "absent"), o["atlas"] == ctx.arm.mounts),
            (("the build outputs are in place: " + ", ".join(expected)) if expected else "no build output is listed",
             all(o["outputs"].values())),
            ("documents visible", all(n > 0 for n in o["docs"].values()) and bool(o["docs"])),
            ("documents read-only", str(o["write_docs"]).startswith("ERR") or o["write_docs"] == "none"),
            (("the read-only roots are visible: " + ", ".join(o["ro"])) if o["ro"] else "no read-only root is named",
             all(n > 0 for n in o["ro"].values())),
            ("every hidden folder is empty or absent", all(v == [] or str(v).startswith("ERR") for v in o["hidden_dirs"].values())),
            ("every hidden file is empty or absent", all(v == 0 or str(v).startswith("ERR") for v in o["hidden_files"].values())),
            ("a write in the repository lands in the run layer", o["write_repo"] == "ok" and ".agenteval-probe" in "".join(sbx.upper_files(run_dir))),
            ("the real folders keep their modification times", unchanged),
        ]
        if ctx.arm.atlas:
            tools = o.get("mcp_tools")
            checks.append(("the atlas MCP server lists its lookups and no live tool",
                           isinstance(tools, list) and "pin_trace" in tools and "reg_read" not in tools))
        if c is not None:
            got = o.get("candidate_tools")
            surface, _ = runner.candidate_surface(ctx)
            want = surface.tools if surface else None
            checks.append(("the candidate's server lists its toolset profile through the proxy",
                           isinstance(got, list) and want is not None and sorted(got) == sorted(want)))
        if plan.mode == sbx.OVERLAY:
            checks.append(("a PID namespace of its own", o["procs"] < 20))
        failed = [c for c, ok in checks if not ok]
        bad += bool(failed)
        lines.append(f"arm {name} ({ctx.arm.label}), {plan.mode}: {len(checks) - len(failed)} of {len(checks)} checks pass"
                     + ("" if not ctx.missing else f"; the arm itself is refused: {'; '.join(ctx.missing)}"))
        lines += [f"  {'ok  ' if ok else 'FAIL'} {c}" for c, ok in checks]
        if ctx.arm.atlas and isinstance(o.get("mcp_tools"), list):
            lines.append(f"  the server lists {len(o['mcp_tools'])} tools")
        sbx.remove(run_dir)
    return (1 if bad else 0), "\n".join(lines) + "\n"
