from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shlex
import signal
import subprocess
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import answer as ans
from . import arms as arms_mod
from . import golden as golden_mod
from . import grade as grade_mod
from . import judge as judge_mod
from . import metrics as met
from . import sandbox as sbx

COST_PER_RUN = {"opus": 0.35, "sonnet": 0.18}
COST_PER_RUN_DEFAULT = 0.35
JUDGE_PER_CALL = 0.01
SECONDS_PER_RUN = 110
AGENT_FAILURES = ("timeout", "budget", "turns", "no-answer")
VALID, INVALID, RATE_LIMITED = "valid", "invalid", "rate-limited"
UNJUDGED = "unjudged"
KILL_GRACE_S = 5
PRELOAD_S = 120
FLAG = re.compile(r"(?<![\w-])(--?[A-Za-z][\w-]*)")
STRIP_ENV = re.compile(r"^(CLAUDECODE|CLAUDE_CODE_.*|CLAUDE_AGENT_.*|MCP_.*)$")
SUBTYPE_CAUSE = {"error_max_budget_usd": "budget", "error_max_turns": "turns",
                 "error_max_structured_output_retries": "no-answer"}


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
    arms: list[str] = field(default_factory=lambda: ["A", "B", "C"])
    repeats: int = 2
    parallel: int = 3
    wall_s: float = 600
    budget_usd: float = 2.0
    quota_stop: float = 0.80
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

    @property
    def runs_path(self) -> Path:
        return self.results / "runs.jsonl"


def _path(v) -> Path | None:
    return Path(os.path.expanduser(str(v))) if v not in (None, "") else None


def load_config(path: Path) -> Config:
    raw = tomllib.loads(Path(path).read_text())
    ev, pj = raw.get("eval", {}), raw.get("project", {})
    base = {k: pj.get(k) for k in ("atlas_dir", "atlas", "python", "atlas_src", "skill")}
    sources = {}
    for name in arms_mod.ARMS:
        merged = {**base, **{k: v for k, v in (raw.get("arms", {}).get(name) or {}).items() if v not in (None, "")}}
        missing = [k for k, v in merged.items() if not v]
        if missing:
            raise EvalError(f"arm {name}: [project] or [arms.{name}] lacks {', '.join(missing)}")
        sources[name] = arms_mod.Source(_path(merged["atlas_dir"]), str(merged["atlas"]), _path(merged["python"]),
                                        _path(merged["atlas_src"]), _path(merged["skill"]))
    cfg = Config(golden=_path(ev["golden"]), results=_path(ev["results"]), sources=sources)
    for key in ("claude", "answer_mode", "judge_model", "second_model", "sandbox"):
        if key in ev:
            setattr(cfg, key, str(ev[key]))
    for key in ("repeats", "parallel", "seed"):
        if key in ev:
            setattr(cfg, key, int(ev[key]))
    for key in ("wall_s", "budget_usd", "quota_stop"):
        if key in ev:
            setattr(cfg, key, float(ev[key]))
    for key in ("models", "arms"):
        if key in ev:
            setattr(cfg, key, [str(x) for x in ev[key]])
    cfg.config_dir = _path(ev.get("config_dir"))
    cfg.hide = [_path(h) for h in pj.get("hide", [])]
    cfg.ro = [_path(h) for h in pj.get("ro", [])]
    cfg.prompt_extra = [str(x) for x in ev.get("prompt_extra", [])]
    for extra in cfg.prompt_extra:
        if not (ans.PROMPTS / extra).is_file():
            raise EvalError(f"prompt_extra: no prompts/{extra}")
    cfg.dirty = _path(pj.get("dirty"))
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


def help_flags(claude: list[str]) -> set[str]:
    r = subprocess.run([*claude, "--help"], capture_output=True, text=True, timeout=60)
    return set(FLAG.findall(r.stdout + r.stderr))


def missing_flags(argv: list[str], flags: set[str], skip: int = 1) -> list[str]:
    used = [a for a in argv[skip:] if FLAG.fullmatch(a)]
    return sorted({a for a in used if a not in flags})


def agent_env(cfg: Config) -> dict:
    env = {k: v for k, v in os.environ.items() if not STRIP_ENV.match(k)}
    if cfg.config_dir:
        env["CLAUDE_CONFIG_DIR"] = str(cfg.config_dir)
    return env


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
    source: arms_mod.Source
    project: sbx.Project
    system: str
    missing: list[str]
    dirty: Path | None = None
    bench: Path | None = None

    @property
    def template_key(self) -> str:
        return (self.project.commit[:12] + (f"-dirty-{sbx.dirty_key(self.dirty)[:8]}" if self.dirty else "")
                + (f"-bench-{sbx.dirty_key(self.bench)[:8]}" if self.bench else ""))


def system_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Runner:
    def __init__(self, cfg: Config, gs: golden_mod.GoldenSet, arms: list[str], models: list[str], repeats: int,
                 questions: list[dict], judge_caller: judge_mod.Caller | None = None, judging: bool = True,
                 log=lambda m: print(m, flush=True)):
        self.cfg, self.gs, self.arm_names, self.models, self.repeats = cfg, gs, arms, models, repeats
        self.questions = questions
        self.qby = {q["id"]: q for q in questions}
        self.judge_caller = judge_caller
        self.judging = judging
        self.meaning = (judge_mod.meaning_grader(cfg.judge_model, judge_caller, cfg.results / "judge-cache")
                        if judging and judge_caller is not None else None)
        self.pins: dict[str, grade_mod.PinNets] = {}
        self.log = log
        self.lock = threading.Lock()
        self.setup_lock = threading.Lock()
        self.stop = threading.Event()
        self.stop_reason: str | None = None
        self.contexts: dict[str, ArmContext] = {}
        self.templates: dict[str, Path] = {}
        self.overlay_ok: bool | None = None

    def context(self, name: str) -> ArmContext:
        if name in self.contexts:
            return self.contexts[name]
        arm, src = arms_mod.ARMS[name], self.cfg.sources[name]
        project = sbx.project_from_atlas(src.atlas_dir, src.atlas, hide=self.hidden(), ro=self.cfg.ro)
        docs_rel = ", ".join(os.path.relpath(d, project.fw) for d in project.docs) or "the repository"
        missing = arms_mod.readiness(arm, src)
        has_atlas = arm.atlas and (src.atlas_dir / "atlases" / src.atlas / "MAP.md").is_file() and src.skill.is_file()
        atlas = atlas_prompt_parts(src, project.atlas_rel) if has_atlas else None
        system = ans.system_prompt(docs_rel, atlas).rstrip("\n")
        for extra in (*arm.prompt_extra, *self.cfg.prompt_extra):
            system += "\n\n" + (ans.PROMPTS / extra).read_text().rstrip("\n")
        ctx = ArmContext(arm, src, project, system, missing, self.cfg.dirty, self.cfg.bench)
        self.contexts[name] = ctx
        return ctx

    def hidden(self) -> list[Path]:
        return [*self.cfg.hide, self.cfg.results, self.cfg.golden.parent]

    def needed(self, ctx: ArmContext) -> list[Path]:
        claude = Path(shlex.split(self.cfg.claude)[0])
        resolved = Path(os.path.realpath(claude)) if claude.is_absolute() else None
        out = [ctx.source.python.parent, ctx.source.atlas_src]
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
        a = [*shlex.split(self.cfg.claude), "-p", "--model", model, "--output-format", "stream-json", "--verbose",
             "--setting-sources", "", "--strict-mcp-config",
             "--mcp-config", arms_mod.mcp_config(ctx.arm, ctx.source, atlas_path),
             "--tools", ",".join(arms_mod.BASE_TOOLS), "--allowedTools", ",".join(arms_mod.allowed_tools(ctx.arm)),
             "--permission-mode", "dontAsk", "--disable-slash-commands",
             "--system-prompt", ctx.system, "--max-budget-usd", f"{self.cfg.budget_usd:g}", "--no-session-persistence"]
        if self.cfg.answer_mode == "schema":
            a += ["--json-schema", json.dumps(ans.answer_schema())]
        hook = arms_mod.hook_settings(ctx.arm, ctx.source, atlas_path)
        if hook:
            a += ["--settings", hook]
        return a

    def plan_for(self, ctx: ArmContext, run_dir: Path, mode: str) -> sbx.Plan:
        tpl = self.cfg.results / "templates" / ctx.template_key
        return sbx.make_plan(ctx.project, tpl, run_dir, ctx.arm.atlas, config_dirs(self.cfg), self.needed(ctx), mode)

    def problems(self, check_flags: bool = True) -> list[str]:
        out = []
        for name in self.arm_names:
            if name not in arms_mod.ARMS:
                out.append(f"no arm {name}")
                continue
            ctx = self.context(name)
            out += [f"arm {name} ({ctx.arm.label}) refused: {m}" for m in ctx.missing]
        if check_flags and not out:
            flags = help_flags(shlex.split(self.cfg.claude))
            ctx = self.context(self.arm_names[0])
            miss = missing_flags(self.argv(ctx, self.models[0], ctx.project.atlas_mount), flags,
                                 skip=len(shlex.split(self.cfg.claude)))
            out += [f"`claude --help` does not list {f}" for f in miss]
        return out

    def items(self) -> list[tuple]:
        return plan_items(self.questions, self.arm_names, self.models, self.repeats, self.cfg.seed)

    def estimate(self) -> dict:
        n = {m: len(self.questions) * len(self.arm_names) * self.repeats for m in self.models}
        dollars = {m: n[m] * COST_PER_RUN.get(m, COST_PER_RUN_DEFAULT) for m in self.models}
        judged = sum(1 for q in self.questions if q["type"] == "judge") * len(self.arm_names) * self.repeats * len(self.models)
        judge = judged * JUDGE_PER_CALL * (1 + 1 / judge_mod.SECOND_LOOK_EVERY)
        runs = sum(n.values())
        return {"runs": runs, "by_model": n, "dollars": dollars, "judge": judge, "total": sum(dollars.values()) + judge,
                "low": (sum(dollars.values()) + judge) / 2, "high": (sum(dollars.values()) + judge) * 2,
                "hours": runs * SECONDS_PER_RUN / max(1, self.cfg.parallel) / 3600}

    def write_prompts(self) -> dict[str, Path]:
        d = self.cfg.results / "prompts"
        d.mkdir(parents=True, exist_ok=True)
        out = {}
        for name in self.arm_names:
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
            ctx = self.context(name)
            plan = self.plan_for(ctx, self.cfg.results / "runs" / "RUN_ID" / "a1", mode)
            for model in self.models:
                head = f"arm {name} ({ctx.arm.label}) x {model}"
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
            lines.append(f"  system prompt: {paths[name]} ({len(ctx.system.encode())} bytes, sha256 {system_sha(ctx.system)[:16]})")
        e = self.estimate()
        lines.append("")
        lines.append(f"golden set {self.gs.path} sha256 {self.gs.sha256}")
        lines.append(f"plan: {len(self.questions)} questions x {len(self.arm_names)} arms ({', '.join(self.arm_names)}) x "
                     f"{len(self.models)} models ({', '.join(self.models)}) x {self.repeats} repeats = {e['runs']} runs, "
                     f"{self.cfg.parallel} in parallel, {self.cfg.wall_s:g} s and ${self.cfg.budget_usd:g} cap per run")
        cost = ", ".join(f"{m} {e['by_model'][m]} x ${COST_PER_RUN.get(m, COST_PER_RUN_DEFAULT):.2f} = ${e['dollars'][m]:.0f}" for m in self.models)
        lines.append(f"estimated cost: {cost}, judge about ${e['judge']:.2f}; total about ${e['total']:.0f} "
                     f"(range ${e['low']:.0f} to ${e['high']:.0f}); about {e['hours']:.1f} h of wall time")
        done = final_records(self.live_records())
        todo = [i for i in self.items() if run_id(*i) not in done]
        lines.append(f"already finished: {len(self.items()) - len(todo)}; to run: {len(todo)}")
        lines.append(f"quota stop at {self.cfg.quota_stop:.0%} used, or the first rate limit")
        if probs:
            lines.append("")
            lines += [f"refused: {p}" for p in probs]
        return "\n".join(lines) + "\n"

    def prompts(self) -> dict[str, str]:
        return {q["id"]: prompt_sha(ans.question_text(q)) for q in self.questions}

    def live_records(self) -> list[dict]:
        prompts = self.prompts()
        out = []
        for r in read_runs(self.cfg.runs_path):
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
        if arm is None or arm not in self.cfg.sources:
            return None
        if arm not in self.pins:
            self.pins[arm] = grade_mod.PinNets(self.cfg.sources[arm].atlas_dir)
        return self.pins[arm]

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

    def one(self, item: tuple, attempt: int) -> dict:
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
        m = met.metrics(stream)
        extracted = ans.extract(stream.final_text(), (stream.result or {}).get("structured_output"))
        paths = sbx.touched_paths(stream.tool_uses, plan.cwd)
        escapes = sbx.audit(paths, plan.allowed_roots(), plan.forbidden_roots())
        stderr = (run_dir / "stderr.txt").read_text(errors="replace")[-2000:]
        status, cause, detail = classify(stream, m, extracted, escapes, timed_out, rc, stderr, ctx.arm)
        rec = {"run_id": rid, "qid": qid, "arm": arm, "model_alias": model, "repeat": rep, "attempt": attempt,
               "prompt_sha256": prompt_sha(ans.question_text(q)),
               "started": started, "wall_s": round(wall, 1), "exit": rc, "status": status, "cause": cause,
               "detail": detail, "golden_sha256": self.gs.sha256, "answer_mode": self.cfg.answer_mode,
               "system_sha256": system_sha(ctx.system), "sandbox": plan.mode, "kind": q["kind"],
               "difficulty": q["difficulty"], "leak": q["leak"], "type": q["type"], "answer": extracted.block,
               "final_text": stream.final_text(), "metrics": m, "escapes": escapes, "layer": sbx.upper_files(run_dir),
               "preload": preload}
        if status == VALID:
            verdict, reason, j = self.grade(q, extracted.block, stream.final_text(), arm)
            rec.update(final=True, verdict=verdict, reason=reason, judge=j)
        elif status == RATE_LIMITED:
            rec.update(final=False, verdict=None, reason=detail, judge=None)
        elif attempt >= 2:
            rec.update(final=True, verdict=grade_mod.WRONG if cause in AGENT_FAILURES else ans.INVALID,
                       reason=f"second failure: {cause}", judge=None)
        else:
            rec.update(final=False, verdict=ans.INVALID, reason=f"first failure: {cause}", judge=None)
        labels = set(m["labels_seen"])
        rec["classes"] = ans.classes(q, rec["verdict"] or ans.INVALID, extracted.block, labels, stream.final_text())
        return rec

    def preload(self, ctx: ArmContext, plan: sbx.Plan, run_dir: Path) -> dict | None:
        if not (ctx.arm.preload and ctx.bench and ctx.arm.atlas):
            return None
        argv = [str(ctx.source.python), "-m", "embarch_atlas.cli", "--atlas-dir", str(plan.atlas_path), "load",
                "--build-dir", str(plan.cwd / sbx.BENCH_AS)]
        env = {**agent_env(self.cfg), "PYTHONPATH": str(ctx.source.atlas_src)}
        try:
            r = subprocess.run(sbx.command(plan, argv), capture_output=True, text=True, timeout=PRELOAD_S, env=env,
                               cwd=str(plan.cwd) if plan.mode == sbx.COPY else None)
        except subprocess.TimeoutExpired:
            return {"exit": None, "state": "timeout"}
        (run_dir / "preload.txt").write_text(r.stdout + r.stderr)
        try:
            state = json.loads(r.stdout).get("state")
        except ValueError:
            state = (r.stdout.strip().splitlines() or r.stderr.strip().splitlines() or ["?"])[-1][:200]
        return {"exit": r.returncode, "state": state}

    def note_quota(self, rec: dict) -> None:
        used = rec["metrics"].get("quota_used")
        if rec["status"] == RATE_LIMITED:
            self.halt("rate limit")
        elif used is not None and used >= self.cfg.quota_stop:
            self.halt(f"quota {used:.0%} used")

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
            rec = self.one(item, attempt)
            self.write(rec)
            self.log(f"{rid} a{attempt}: {rec['status']}" + (f" ({rec['cause']})" if rec["cause"] else "")
                     + (f" -> {rec['verdict']}" if rec.get("final") else ""))
            self.note_quota(rec)
            if rec.get("final") or rec["status"] == RATE_LIMITED:
                return
            attempt += 1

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
            self.mode()
            for name in self.arm_names:
                self.template(self.context(name))
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.parallel)) as pool:
            list(pool.map(lambda it: self.work(it, records), todo))
        return 3 if self.stop.is_set() else 0


def classify(stream: met.Stream, m: dict, extracted: ans.Extracted, escapes: list[str], timed_out: bool,
             rc: int | None, stderr: str, arm: arms_mod.Arm) -> tuple[str, str | None, str]:
    if met.rate_limited(stream):
        return RATE_LIMITED, "rate-limit", "the login reported a rate limit"
    if escapes:
        return INVALID, "escaped", f"{len(escapes)} path(s) outside the view"
    if timed_out:
        return INVALID, "timeout", "wall time reached; the process tree was killed"
    if stream.result is None:
        tail = " | ".join(stderr.strip().splitlines()[-2:])[:300]
        return INVALID, "harness", f"no result event (exit {rc}): {tail}"
    sub = stream.result.get("subtype")
    if sub in SUBTYPE_CAUSE:
        return INVALID, SUBTYPE_CAUSE[sub], str(sub)
    if stream.result.get("is_error") or (sub and sub != "success"):
        return INVALID, "api-error", f"{sub} {stream.result.get('api_error_status') or ''}".strip()
    servers = m.get("mcp_status") or {}
    if arm.atlas and servers.get(arms_mod.SERVER) != "connected":
        return INVALID, "mcp-missing", f"the atlas MCP server is {servers.get(arms_mod.SERVER) or 'absent'}"
    if not arm.atlas and any(t.startswith("mcp__") for t in m.get("init_tools") or []):
        return INVALID, "harness", "arm A was offered MCP tools"
    offered = set(m.get("init_tools") or [])
    present, absent = arms_mod.expected_tools(arm)
    lacking, extra = [t for t in present if t not in offered], [t for t in absent if t in offered]
    if lacking or extra:
        return INVALID, "harness", f"arm {arm.name} was offered the wrong lookups: lacking {lacking}, extra {extra}"
    if extracted.cause:
        return INVALID, extracted.cause, extracted.detail
    return VALID, None, extracted.detail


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
       "build_pinned": listing(os.path.join(fw, "build-pinned")),
       "docs": {d: len(os.listdir(d)) if os.path.isdir(d) else 0 for d in spec["docs"]},
       "hidden_dirs": {h: listing(h) for h in spec["hide_dirs"]},
       "hidden_files": {h: size(h) for h in spec["hide_files"]},
       "write_repo": write(os.path.join(fw, ".agenteval-probe")),
       "write_atlas": write(os.path.join(spec["atlas"], ".agenteval-probe")) if os.path.isdir(spec["atlas"]) else "absent",
       "write_docs": write(os.path.join(spec["docs"][0], ".agenteval-probe")) if spec["docs"] else "none",
       "procs": len([p for p in os.listdir("/proc") if p.isdigit()])}
if spec.get("tools"):
    env = dict(os.environ, PYTHONPATH=spec["tools"]["src"])
    r = subprocess.run([sys.executable, "-c", spec["tools"]["code"], spec["atlas"], spec["tools"]["atlas"]],
                       capture_output=True, text=True, env=env, timeout=120)
    out["mcp_tools"] = r.stdout.split() if r.returncode == 0 else ("ERR " + (r.stderr.strip().splitlines() or ["?"])[-1])[:200]
print(json.dumps(out))
'''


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
        spec = {"fw": str(plan.cwd), "atlas": str(plan.atlas_path), "docs": [str(plan.cwd / os.path.relpath(d, ctx.project.fw)) for d in ctx.project.docs],
                "hide_dirs": [str(h) for h in plan.hide_dirs], "hide_files": [str(h) for h in plan.hide_files]}
        if ctx.arm.atlas:
            spec["tools"] = {"src": str(ctx.source.atlas_src), "code": arms_mod.LIST_TOOLS, "atlas": ctx.source.atlas}
        watched = [ctx.project.fw / ".git", ctx.source.atlas_dir / "atlases" / ctx.source.atlas] + list(ctx.project.docs)
        before = sbx.mtimes(watched)
        r = subprocess.run(sbx.command(plan, [str(ctx.source.python), "-I", "-c", PROBE, json.dumps(spec)]),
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
            ("atlas " + ("present" if ctx.arm.atlas else "absent"), o["atlas"] == ctx.arm.atlas),
            ("build-pinned holds .config, zephyr.dts, compile_commands.json",
             o["build_pinned"] == [".config", "compile_commands.json", "zephyr.dts"]),
            ("documents visible", all(n > 0 for n in o["docs"].values()) and bool(o["docs"])),
            ("documents read-only", str(o["write_docs"]).startswith("ERR") or o["write_docs"] == "none"),
            ("every hidden folder is empty or absent", all(v == [] or str(v).startswith("ERR") for v in o["hidden_dirs"].values())),
            ("every hidden file is empty or absent", all(v == 0 or str(v).startswith("ERR") for v in o["hidden_files"].values())),
            ("a write in the repository lands in the run layer", o["write_repo"] == "ok" and ".agenteval-probe" in "".join(sbx.upper_files(run_dir))),
            ("the real folders keep their modification times", unchanged),
        ]
        if ctx.arm.atlas:
            tools = o.get("mcp_tools")
            checks.append(("the atlas MCP server lists its lookups and no live tool",
                           isinstance(tools, list) and "pin_trace" in tools and "reg_read" not in tools))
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
