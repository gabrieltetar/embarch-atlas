from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import random
import shlex
import sys
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import cases as cs
from . import golden as golden_mod
from . import judge as judge_mod
from . import metrics as met
from . import runner as rn
from . import sample as smp
from . import sandbox as sbx

CASE_COST_PER_RUN = {"opus": 0.70, "sonnet": 0.35}
CASE_COST_DEFAULT = 0.70
CASE_JUDGE_PER_CALL = 0.03
CASE_SECONDS_PER_RUN = 300
KEYS = {"tasks", "splits", "results", "base", "build_as", "wall_s", "budget_usd", "hide", "repo", "workspace"}
REPO_KEYS = {"path", "build"}
WORKSPACE_KEYS = {"root", "ro"}
SCAN_LIMIT_BYTES = 64 * 1024 * 1024


class CasesError(ValueError):
    pass


@dataclass
class Repo:
    path: Path
    build: str | None = None


@dataclass
class Workspace:
    root: Path
    ro: list[Path]


@dataclass
class CasesConfig:
    tasks: Path
    results: Path
    splits: list[str] = field(default_factory=list)
    base: Path | None = None
    build_as: str | None = None
    wall_s: float | None = None
    budget_usd: float | None = None
    hide: list[Path] = field(default_factory=list)
    repos: list[Repo] = field(default_factory=list)
    workspaces: list[Workspace] = field(default_factory=list)


def _path(v) -> Path | None:
    return Path(os.path.expanduser(str(v))) if v not in (None, "") else None


def _rel(v: str, root: Path) -> Path:
    p = Path(os.path.expanduser(v))
    return p if p.is_absolute() else root / p


def load_cases(path: Path, cfg: rn.Config, tasks: Path | None = None, base: Path | None = None,
               table: Path | None = None) -> CasesConfig:
    raw = tomllib.loads(Path(table or path).read_text()).get("cases") or {}
    if not isinstance(raw, dict):
        raise CasesError("[cases] is a table")
    unknown = sorted(set(raw) - KEYS)
    if unknown:
        raise CasesError(f"[cases] has no key {', '.join(unknown)}")
    t = _path(tasks) or _path(raw.get("tasks"))
    if t is None:
        raise CasesError("[cases] names no tasks file; give it one, or pass --tasks")
    splits = [str(x) for x in raw.get("splits", [])]
    bad = golden_mod.check_splits(splits)
    if bad:
        raise CasesError(f"[cases] splits: no split {', '.join(bad)}")
    repos = []
    for i, r in enumerate(raw.get("repo", [])):
        if not isinstance(r, dict) or not isinstance(r.get("path"), str) or not os.path.isabs(os.path.expanduser(r["path"])):
            raise CasesError(f"[[cases.repo]] entry {i + 1} has no absolute path")
        extra = sorted(set(r) - REPO_KEYS)
        if extra:
            raise CasesError(f"[[cases.repo]] entry {i + 1} has no key {', '.join(extra)}")
        build = r.get("build")
        if build is not None and (not isinstance(build, str) or not build or os.path.isabs(build) or ".." in Path(build).parts):
            raise CasesError(f"[[cases.repo]] entry {i + 1}: build is a folder inside the clone")
        repos.append(Repo(_path(r["path"]), build))
    spaces = []
    for i, w in enumerate(raw.get("workspace", [])):
        if not isinstance(w, dict) or not isinstance(w.get("root"), str) or not os.path.isabs(os.path.expanduser(w["root"])):
            raise CasesError(f"[[cases.workspace]] entry {i + 1} has no absolute root")
        extra = sorted(set(w) - WORKSPACE_KEYS)
        if extra:
            raise CasesError(f"[[cases.workspace]] entry {i + 1} has no key {', '.join(extra)}")
        ro = w.get("ro")
        if not (isinstance(ro, list) and ro and all(isinstance(x, str) and x for x in ro)):
            raise CasesError(f"[[cases.workspace]] entry {i + 1}: ro is a non-empty list of folders")
        root = _path(w["root"])
        spaces.append(Workspace(root, [_rel(x, root) for x in ro]))
    hide = raw.get("hide", [])
    if not (isinstance(hide, list) and all(isinstance(x, str) and x for x in hide)):
        raise CasesError("[cases] hide is a list of paths")
    if any(not os.path.isabs(os.path.expanduser(x)) for x in hide) and cfg.sample is None:
        raise CasesError("[cases] hide names a relative path, and there is no [sample] repository to read it from")
    build_as = raw.get("build_as")
    if build_as is not None:
        why = smp._dest_problem(str(build_as), cfg.sample.atlas_rel if cfg.sample else smp.DEFAULT_ATLAS_REL)
        if why:
            raise CasesError(f"[cases] build_as {build_as} {why}")
    return CasesConfig(tasks=t, results=_path(raw.get("results")) or cfg.results / "cases", splits=splits,
                       base=_path(base) or _path(raw.get("base")), build_as=str(build_as) if build_as else None,
                       wall_s=float(raw["wall_s"]) if "wall_s" in raw else None,
                       budget_usd=float(raw["budget_usd"]) if "budget_usd" in raw else None,
                       hide=[_rel(x, cfg.sample.fw if cfg.sample else Path("/")) for x in hide],
                       repos=repos, workspaces=spaces)


def default_build_as(s: smp.Sample) -> str:
    for b in s.build:
        if b.dest and Path(smp._path(b.src, s.fw)).is_dir():
            return os.path.normpath(b.dest)
    return smp.BUILD_PINNED


def related(a: Path, b: Path) -> bool:
    return sbx.is_under(a, b) or sbx.is_under(b, a)


def names_path(folder: Path, root: Path) -> bool:
    lit = os.path.normpath(str(root)).encode()
    for f in sbx.real_files(folder):
        try:
            if f.stat().st_size > SCAN_LIMIT_BYTES:
                continue
            data = f.read_bytes()
        except OSError:
            continue
        if b"\0" in data:
            continue
        at = data.find(lit)
        while at >= 0:
            end = at + len(lit)
            if end == len(data) or not (chr(data[end]).isalnum() or chr(data[end]) in "_.-"):
                return True
            at = data.find(lit, end)
    return False


@dataclass
class View:
    state: str
    commit: str | None
    source: Path | None
    build: Path | None
    ro: list[Path]
    workspace: Path | None = None
    cases: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    runner: "StateRunner | None" = None

    @property
    def key(self) -> str:
        tail = "" if self.build is None else "-" + hashlib.sha256(str(self.build).encode()).hexdigest()[:8]
        return (self.commit or self.state)[:12] + tail

    @property
    def placed(self) -> str:
        return "the sample's pinned build" if self.build is None else str(self.build)


class StateRunner(rn.Runner):
    SYSTEM_TEMPLATE = "case-system.md"
    EXTRAS = ()

    def __init__(self, owner: "CaseRunner", cfg: rn.Config, view: View, arms: list[str]):
        super().__init__(cfg, None, arms, owner.models, owner.repeats, [], log=owner.log)
        self.owner, self.view = owner, view
        self._state = owner.state()

    def mode(self) -> str:
        return self.owner.mode()

    def hidden(self) -> list[Path]:
        return list(dict.fromkeys(super().hidden()))

    def project_for(self, arm, src):
        project, line, missing = super().project_for(arm, src)
        project.source = self.view.source
        if self.view.build is not None:
            project.aliases = self.owner.aliases()
        return project, line, missing


class CaseRunner(rn.Runner):
    def __init__(self, cfg: rn.Config, cc: CasesConfig, ts: cs.TaskSet, arms: list[str], models: list[str], repeats: int,
                 judge_caller: judge_mod.Caller | None = None, judging: bool = True, log=lambda m: print(m, flush=True),
                 splits: list[str] | None = None, cases: list[str] | None = None):
        if cfg.sample is None:
            raise rn.EvalError("the cases mode needs a [sample]: a case's state is a commit of its repository")
        extra = [cfg.results, cc.tasks.parent, cfg.golden.parent]
        ccfg = dataclasses.replace(cfg, results=cc.results, answer_mode="fence", wall_s=cc.wall_s or cfg.wall_s,
                                   budget_usd=cc.budget_usd or cfg.budget_usd,
                                   hide=list(dict.fromkeys([*cfg.hide, *extra, *cc.hide])))
        super().__init__(ccfg, None, arms, models, repeats, [], log=log, splits=splits)
        self.eval_cfg, self.cc, self.ts = cfg, cc, ts
        self.case_judge, self.judging_cases = judge_caller, judging
        chosen = ts.in_splits(self.splits)
        if cases:
            want = set(cases)
            chosen = [t for t in chosen if t["id"] in want]
        self.selected = chosen
        self.scored = [t for t in chosen if t["scored"]]
        self.tby = {t["id"]: t for t in chosen}
        self.views: dict[tuple, View] = {}
        self.view_of: dict[str, View] = {}
        self._built = False
        self._atlas_commits: dict[str, str | None] = {}

    def build_as(self) -> str:
        return self.cc.build_as or default_build_as(self.cfg.sample)

    def aliases(self) -> list[tuple[Path, str]]:
        out = []
        for r in self.cc.repos:
            out.append((r.path, ""))
            if r.build:
                out.append((r.path / r.build, self.build_as()))
        return out

    def pinned_sources(self) -> list[Path]:
        outputs, _ = self.cfg.sample.outputs()
        return [Path(src) for src, _ in outputs]

    def resolve_state(self, state: str) -> tuple[str | None, Path | None, str | None]:
        s = self.cfg.sample
        for clone in [None, *[r.path for r in self.cc.repos]]:
            try:
                return smp.resolve_commit(clone or s.fw, state), clone, None
            except (smp.SampleError, OSError):
                continue
        where = ", ".join(str(p) for p in [s.fw, *[r.path for r in self.cc.repos]])
        return None, None, f"state {state} is not a commit of {where}"

    def resolve_build(self, task: dict, commit: str | None) -> tuple[Path | None, str | None]:
        b = task["build"]
        if b == cs.PINNED:
            if commit != self.cfg.sample.commit:
                return None, f"build {b}: state {task['state']} is not the sample's commit {self.cfg.sample.commit[:12]}"
            return None, None
        p = Path(os.path.expanduser(b))
        if not p.is_absolute():
            if self.cc.base is None:
                return None, f"build {b} is relative and [cases] names no base (or pass --base)"
            p = self.cc.base / p
        if any(related(p, src) for src in self.pinned_sources()):
            if commit != self.cfg.sample.commit:
                return None, f"build {b} is the sample's pinned build, but state {task['state']} is not the sample's commit"
            return None, None
        if not p.is_dir():
            return None, f"build {p} is not a folder"
        return p, None

    def workspace_for(self, build: Path) -> tuple[Workspace | None, str | None]:
        named = [w for w in self.cc.workspaces if names_path(build, w.root)]
        if len(named) > 1:
            return None, f"build {build} names more than one workspace: {', '.join(str(w.root) for w in named)}"
        return (named[0] if named else None), None

    def build_views(self) -> None:
        if self._built:
            return
        s = self.cfg.sample
        for t in self.scored:
            commit, source, why = self.resolve_state(t["state"])
            build, why_b = self.resolve_build(t, commit)
            key = (commit or t["state"], str(build) if build else None, why_b)
            v = self.views.get(key)
            if v is None:
                ro, root = list(s.ro), None
                problems = [p for p in (why, why_b) if p]
                if build is not None and not problems:
                    w, why_w = self.workspace_for(build)
                    if why_w:
                        problems.append(why_w)
                    elif w is not None:
                        ro, root = list(w.ro), w.root
                v = View(t["state"], commit, source, build, ro, root, problems=problems)
                self.views[key] = v
            v.cases.append(t["id"])
            self.view_of[t["id"]] = v
        for v in self.views.values():
            if not v.problems:
                v.runner = StateRunner(self, self.state_config(v), v, [a for a in self.arm_names if self.atlas_at(v, a)])
        self._built = True

    def state_config(self, v: View) -> rn.Config:
        s = self.cfg.sample
        build = s.build if v.build is None else [smp.Output(str(v.build), self.build_as())]
        sample = dataclasses.replace(s, ref=v.state, commit=v.commit, build=build, ro=list(v.ro))
        hide = sbx.carve(self.cfg.hide, [*v.ro, *self.cfg.ro])
        return dataclasses.replace(self.cfg, sample=sample, hide=hide)

    def atlas_commit(self, name: str) -> str | None:
        if name not in self._atlas_commits:
            src = self.cfg.sources.get(name)
            try:
                self._atlas_commits[name] = json.loads((src.atlas_dir / "atlases" / src.atlas / "atlas.json").read_text())["commit"]
            except (AttributeError, OSError, KeyError, ValueError):
                self._atlas_commits[name] = None
        return self._atlas_commits[name]

    def atlas_at(self, v: View, name: str) -> bool:
        arm = self.arm(name)
        if arm is None or not arm.atlas or name not in self.cfg.sources:
            return True
        have = self.atlas_commit(name)
        return have is None or have == v.commit

    def view_arms(self, v: View) -> list[str]:
        return [a for a in self.arm_names if self.atlas_at(v, a)]

    def absent(self) -> list[tuple[str, str]]:
        self.build_views()
        return [(t["id"], a) for t in self.scored for a in self.arm_names if not self.atlas_at(self.view_of[t["id"]], a)]

    def items(self) -> list[tuple]:
        self.build_views()
        out = [(t["id"], a, m, r) for t in self.scored for a in self.view_arms(self.view_of[t["id"]])
               for m in self.models for r in range(1, self.repeats + 1)]
        random.Random(self.cfg.seed).shuffle(out)
        return out

    def prompts(self) -> dict[str, str]:
        return {t["id"]: rn.prompt_sha(cs.request_text(t)) for t in self.selected}

    def live_records(self) -> list[dict]:
        return rn.current(rn.read_runs(self.cfg.runs_path), self.prompts())

    def ready_views(self) -> list[View]:
        self.build_views()
        return [v for v in self.views.values() if v.runner is not None]

    def problems(self, check_flags: bool = True) -> list[str]:
        self.build_views()
        out = []
        for v in self.views.values():
            out += [f"cases {', '.join(v.cases)}: {p}" for p in v.problems]
        for v in self.ready_views():
            for name in v.runner.arm_names:
                why = v.runner.refusal(name)
                if why:
                    out.append(f"at {v.key}: {why}")
                    continue
                ctx = v.runner.context(name)
                out += [f"at {v.key}: arm {name} ({ctx.arm.label}) refused: {m}" for m in ctx.missing]
                try:
                    v.runner.plan_for(ctx, self.cfg.results / "runs" / "RUN_ID" / "a1", self.mode())
                except sbx.SandboxError as e:
                    out.append(f"at {v.key}: arm {name} ({ctx.arm.label}) refused: {e}")
        out += [f"model {m} has no full model id in [models]" for m in self.cfg.unmapped_models(self.models)]
        claude = shlex.split(self.cfg.claude)[0]
        if check_flags and not os.path.isabs(claude):
            out.append(f"claude is {claude}; it must be an absolute path to one CLI version")
        if not self.scored:
            out.append("no scored case in the chosen splits")
        if check_flags and not out:
            v = self.ready_views()[0]
            ctx = v.runner.context(v.runner.arm_names[0])
            flags = rn.help_flags(shlex.split(self.cfg.claude), rn.agent_env(self.cfg))
            miss = rn.missing_flags(v.runner.argv(ctx, self.models[0], ctx.project.atlas_mount), flags,
                                    skip=len(shlex.split(self.cfg.claude)))
            out += [f"`claude --help` does not list {f}" for f in miss]
            if self.state()["cli_version"] is None:
                out.append("`claude --version` printed no version")
        if not out:
            out += self.resume_problems()
        return out

    def resume_problems(self) -> list[str]:
        stored = self.live_records()
        if not stored:
            return []
        out = []
        for key, label in rn.STATE_KEYS:
            have = {r.get(key) for r in stored}
            if key == "harness_commit":
                have = self.accept_changes(have)
            if have != {self.state()[key]}:
                why = "; ".join(f"{h}: {w}" for h, w in self.change_problems.items() if h in have)
                out.append(f"resume refused: {label} is {self.state()[key] or 'unknown'}, the stored runs have {rn._have(have)}"
                           + (f" ({rn.CHANGES_FILE} does not cover them: {why})" if why else ""))
        for v in self.ready_views():
            for name in v.runner.arm_names:
                rs = [r for r in stored if r.get("arm") == name and r.get("case") in v.cases]
                if not rs:
                    continue
                ctx = v.runner.context(name)
                want = rn.system_sha(ctx.system)
                have = {r.get("system_sha256") for r in rs}
                if have != {want}:
                    out.append(f"resume refused: arm {name}'s system prompt at {v.key} has sha256 {want}, the stored runs have "
                               f"{rn._have(have)}")
                have = {r.get("atlas_src_commit") for r in rs}
                if have != {ctx.atlas_src_commit}:
                    out.append(f"resume refused: arm {name}'s atlas source is at {ctx.atlas_src_commit or 'none'}, "
                               f"the stored runs have {rn._have(have)}")
        return out

    def estimate(self) -> dict:
        items = self.items()
        n = Counter(m for _, _, m, _ in items)
        dollars = {m: n[m] * CASE_COST_PER_RUN.get(met.family_of(m), CASE_COST_DEFAULT) for m in self.models}
        judge = len(items) * CASE_JUDGE_PER_CALL * (1 + 1 / judge_mod.SECOND_LOOK_EVERY)
        total = sum(dollars.values()) + judge
        return {"runs": len(items), "by_model": {m: n[m] for m in self.models}, "dollars": dollars, "judge": judge,
                "total": total, "low": total / 2, "high": total * 2, "ceiling": len(items) * 2 * self.cfg.budget_usd + judge,
                "hours": len(items) * CASE_SECONDS_PER_RUN / max(1, self.cfg.parallel) / 3600,
                "by_arm": dict(Counter(a for _, a, _, _ in items))}

    def write_prompts(self) -> dict[tuple, Path]:
        d = self.cfg.results / "prompts"
        d.mkdir(parents=True, exist_ok=True)
        out = {}
        for v in self.ready_views():
            for name in v.runner.arm_names:
                if v.runner.refusal(name):
                    continue
                ctx = v.runner.context(name)
                p = d / f"{name}.{v.key}.system.md"
                p.write_text(ctx.system)
                out[(v.key, name)] = p
        return out

    def dry_run(self, check_flags: bool = True) -> str:
        mode = self.mode()
        probs = self.problems(check_flags)
        paths = self.write_prompts()
        s = self.cfg.sample
        lines = [f"cases: {self.ts.path} sha256 {self.ts.sha256}",
                 "splits: " + (", ".join(self.splits) if self.splits else "all rows")
                 + f"; {len(self.selected)} of {len(self.ts.tasks)} cases chosen, {len(self.scored)} scored"]
        for t in self.selected:
            if not t["scored"]:
                lines.append(f"  not scored: {t['id']} ({t.get('why') or ''})")
        shown = False
        for v in sorted(self.views.values(), key=lambda v: (v.build is not None, v.key)):
            kinds = Counter(self.tby[c]["kind"] for c in v.cases)
            lines.append(f"view {v.key}: state {v.state}" + (f" ({v.commit})" if v.commit else "") + f", {len(v.cases)} case(s) "
                         f"({', '.join(f'{k} {n}' for k, n in sorted(kinds.items()))}): {', '.join(v.cases)}")
            lines += [f"  REFUSED: {p}" for p in v.problems]
            if v.runner is None:
                continue
            lines.append(f"  repository {s.fw} at {v.commit[:12]}, from " + (str(v.source) if v.source else "the sample's clone"))
            lines.append(f"  build: {v.placed}" + ("" if v.build is None else f" at {self.build_as()}"))
            lines.append("  read-only roots: " + (", ".join(map(str, v.ro)) or "none")
                         + (f" (workspace {v.workspace})" if v.workspace else " (the sample's)"))
            for name in self.arm_names:
                if name not in v.runner.arm_names:
                    lines.append(f"  arm {name}: {cs.NO_FROZEN}")
                    continue
                why = v.runner.refusal(name)
                if why:
                    lines.append(f"  arm {name}: REFUSED, {why}")
                    continue
                ctx = v.runner.context(name)
                head = f"  arm {name} ({ctx.arm.label}): " + ("REFUSED, " + "; ".join(ctx.missing) if ctx.missing else "ready")
                lines.append(head + f"; system prompt {paths[(v.key, name)]} ({len(ctx.system.encode())} bytes, "
                             f"sha256 {rn.system_sha(ctx.system)[:16]})")
                plan = v.runner.plan_for(ctx, self.cfg.results / "runs" / "RUN_ID" / "a1", mode)
                if not shown:
                    for model in self.models:
                        lines.append(f"    {model}, inside the sandbox, in {plan.cwd}:")
                        lines.append("      " + rn.shell_line(v.runner.argv(ctx, model, plan.atlas_path), ctx.system,
                                                              paths[(v.key, name)]) + " < request.txt > stream.jsonl")
                    lines += ["    sandbox: " + x for x in rn.describe_plan(plan)]
                    if ctx.arm.candidate is not None:
                        lines += ["    " + x for x in rn.describe_candidate(ctx.arm.candidate, v.runner.candidate_surface(ctx)[0])]
                    shown = True
                else:
                    lines.append(f"    sandbox: {len(plan.hide_dirs)} hidden folders, {len(plan.hide_files)} hidden files; "
                                 f"build outputs placed: {', '.join(ctx.project.expected_outputs()) or 'none'}")
        e = self.estimate()
        st = self.state()
        lines += ["", f"sample {s.name}: binding {s.binding}, family {s.family}, {s.fw}; pinned at {s.commit[:12]}",
                  f"harness {st['harness_commit'] or 'unknown'}; claude {self.cfg.claude}, version {st['cli_version'] or 'unknown'}"]
        for v in self.ready_views()[:1]:
            for name in v.runner.arm_names:
                ctx = v.runner.context(name)
                if ctx.source is not None:
                    lines.append(f"arm {name} atlas source {ctx.source.atlas_src} at {ctx.atlas_src_commit or 'unknown'}")
        absent = self.absent()
        if absent:
            for a in sorted({a for _, a in absent}):
                ids = [c for c, x in absent if x == a]
                lines.append(f"arm {a}: {cs.NO_FROZEN} for {len(ids)} of {len(self.scored)} scored cases")
        lines.append(f"plan: {len(self.scored)} scored cases; cases per arm: {', '.join(f'{a} {n // max(1, len(self.models) * self.repeats)}' for a, n in sorted(e['by_arm'].items()))}; "
                     f"x {len(self.models)} models ({', '.join(self.models)}) x {self.repeats} repeats = {e['runs']} runs, "
                     f"{self.cfg.parallel} in parallel, {self.cfg.wall_s:g} s and ${self.cfg.budget_usd:g} cap per run")
        cost = ", ".join(f"{m} {e['by_model'][m]} x ${CASE_COST_PER_RUN.get(met.family_of(m), CASE_COST_DEFAULT):.2f} = "
                         f"${e['dollars'][m]:.0f}" for m in self.models)
        lines.append(f"estimated cost: {cost}, judge about ${e['judge']:.2f}; total about ${e['total']:.0f} "
                     f"(range ${e['low']:.0f} to ${e['high']:.0f}; ceiling ${e['ceiling']:.0f}, every run and its retry at the cap); "
                     f"about {e['hours']:.1f} h of wall time")
        live = self.live_records()
        done = rn.final_records(live)
        items = self.items()
        lines.append(f"already finished: {sum(1 for i in items if rn.run_id(*i) in done)}; "
                     f"to run: {sum(1 for i in items if rn.run_id(*i) not in done)}")
        for h, ch in sorted(self.accepted.items()):
            lines.append(f"harness: the stored runs at {h[:12]} are resumed by this harness under {rn.CHANGES_FILE}: {ch.get('why', '')}")
        lines.append(f"quota stop at {self.cfg.quota_stop:.0%} used, or the first rate limit")
        if probs:
            lines.append("")
            lines += [f"refused: {p}" for p in probs]
        return "\n".join(lines) + "\n"

    def one(self, item: tuple, attempt: int) -> dict:
        cid, arm, model, rep = item
        t, v = self.tby[cid], self.view_of[cid]
        sr = v.runner
        ctx = sr.context(arm)
        rid = rn.run_id(*item)
        run_dir = self.cfg.results / "runs" / rid / f"a{attempt}"
        if run_dir.exists():
            sbx.remove(run_dir)
        run_dir.mkdir(parents=True)
        mode = self.mode()
        sr.template(ctx)
        plan = sr.plan_for(ctx, run_dir, mode)
        sbx.prepare(plan)
        argv = sr.argv(ctx, model, plan.atlas_path)
        preload = sr.preload(ctx, plan, run_dir)
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        text = cs.request_text(t)
        rc, timed_out, wall = sr.launch(argv, plan, text, run_dir)
        stream = met.parse((run_dir / "stream.jsonl").read_text(errors="replace").splitlines())
        m = met.metrics(stream, ctx.arm.server)
        extracted = cs.extract(stream.final_text())
        escapes, hidden, lookups = sbx.sort_touches(sbx.touches(stream.tool_uses, plan.cwd), plan)
        stderr = (run_dir / "stderr.txt").read_text(errors="replace")[-2000:]
        status, cause, detail = rn.classify(stream, m, extracted, escapes, timed_out, rc, stderr, ctx.arm,
                                            self.cfg.model_ids.get(model))
        rec = {"run_id": rid, "case": cid, "qid": cid, "sample": t["sample"], "arm": arm, "model_alias": model,
               "model_id": self.cfg.model_id(model), "repeat": rep, "attempt": attempt, "prompt_sha256": rn.prompt_sha(text),
               "started": started, "wall_s": round(wall, 1), "exit": rc, "status": status, "cause": cause, "detail": detail,
               "tasks_sha256": self.ts.sha256, "state": t["state"], "commit": v.commit, "build": v.placed, "pair": t["pair"],
               "kind": t["kind"], "split": golden_mod.split_of(t), "system_sha256": rn.system_sha(ctx.system),
               "harness_commit": self.state()["harness_commit"], "cli_version": self.state()["cli_version"],
               "atlas_src_commit": ctx.atlas_src_commit, "sandbox": plan.mode, "answer": extracted.block,
               "final_text": stream.final_text(), "metrics": m, "escapes": escapes, "hidden_reads": hidden, "lookups": lookups,
               "escape_rule": sbx.ESCAPE_RULE, "layer": sbx.upper_files(run_dir), "preload": preload}
        if status == rn.VALID:
            if self.judging_cases and self.case_judge is not None:
                j = cs.judge_case(t, extracted.block, self.cfg.judge_model, self.case_judge, self.cfg.results / "judge-cache")
                verdict = j.verdict if j.verdict in cs.GRADED else rn.UNJUDGED
                rec.update(final=True, verdict=verdict, reason=f"judge {j.model}" + (f": {j.error}" if j.error else ""),
                           judge=j.to_json())
            else:
                rec.update(final=True, verdict=rn.UNJUDGED, reason="judge not run", judge=None)
        else:
            rec.update(rn.failure_fields(status, cause, detail, attempt))
        return rec

    def run(self) -> int:
        probs = self.problems()
        if probs:
            for p in probs:
                self.log(f"refused: {p}")
            return 2
        records = self.live_records()
        done = rn.final_records(records)
        todo = [i for i in self.items() if rn.run_id(*i) not in done]
        self.log(f"{len(done)} finished, {len(todo)} to run, {self.cfg.parallel} in parallel")
        if todo:
            self.mode()
            for v in self.ready_views():
                for name in v.runner.arm_names:
                    v.runner.template(v.runner.context(name))
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.parallel)) as pool:
            list(pool.map(lambda it: self.work(it, records), todo))
        return 3 if self.stop.is_set() else 0


def probe(cr: CaseRunner, case: str | None = None) -> tuple[int, str]:
    cr.build_views()
    if case is not None and case not in cr.view_of:
        return 2, f"no scored case {case} in the chosen splits\n"
    cid = case or (cr.scored[0]["id"] if cr.scored else None)
    if cid is None:
        return 2, "no scored case in the chosen splits\n"
    v = cr.view_of[cid]
    head = [f"case {cid}: view {v.key}, state {v.state}, build {v.placed}" + (f" at {cr.build_as()}" if v.build else "")]
    if v.runner is None:
        return 1, "\n".join(head + [f"REFUSED: {p}" for p in v.problems]) + "\n"
    head += [f"arm {a}: {cs.NO_FROZEN}" for a in cr.arm_names if a not in v.runner.arm_names]
    code, text = rn.probe(v.runner)
    return code, "\n".join(head) + "\n" + text


def append_judged(path: Path, rid: str, model: str, j: cs.CaseJudgement) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps({"run_id": rid, "model": model, "judgement": j.to_json()}) + "\n")


def grade(cr: CaseRunner, judge: bool, second_look: bool) -> str:
    cfg = cr.cfg
    finals = rn.final_records(cr.live_records())
    finals = {rid: r for rid, r in finals.items() if r.get("case") in cr.tby}
    path = cfg.results / "judged.jsonl"
    cache = cfg.results / "judge-cache"
    judged = cs.load_judged(path)
    valid = [r for r in finals.values() if r.get("status") == rn.VALID]
    todo = [r for r in valid if cs.first_reading(r, judged, cfg.judge_model) is None]
    made = looked = 0
    if judge:
        for r in todo:
            j = cs.judge_case(cr.tby[r["case"]], r.get("answer"), cfg.judge_model, cr.case_judge, cache)
            append_judged(path, r["run_id"], cfg.judge_model, j)
            made += 1
        judged = cs.load_judged(path)
    if second_look:
        rows = [{"run_id": r["run_id"], "qid": r["case"], "arm": r["arm"], "model_alias": r["model_alias"],
                 "judge": cs.first_reading(r, judged, cfg.judge_model)} for r in valid]
        rows = [x for x in rows if x["judge"]]
        for rid in judge_mod.second_look_ids(rows):
            if cfg.second_model not in judged.get(rid, {}):
                r = finals[rid]
                j = cs.judge_case(cr.tby[r["case"]], r.get("answer"), cfg.second_model, cr.case_judge, cache)
                append_judged(path, rid, cfg.second_model, j)
                looked += 1
        judged = cs.load_judged(path)
    left = sum(1 for r in valid if cs.first_reading(r, judged, cfg.judge_model) is None)
    dis = cs.disagreements(finals, judged, cfg.judge_model, cfg.second_model)
    return (f"{len(finals)} final runs, {len(valid)} valid; {made} judged now by {cfg.judge_model}, {looked} second looks by "
            f"{cfg.second_model}; {left} valid runs still unjudged\n"
            f"second-look disagreements (the second look's reading is the verdict): {', '.join(dis) or 'none'}\n")


def case_set(cr: CaseRunner) -> cs.CaseSet:
    cfg = cr.cfg
    finals = {rid: r for rid, r in rn.final_records(cr.live_records()).items() if r.get("case") in cr.tby}
    judged = cs.load_judged(cfg.results / "judged.jsonl")
    runs = cs.resolve(finals, cr.tby, judged, cfg.judge_model, cfg.second_model)
    present = sorted({r["arm"] for r in runs} | set(cr.arm_names))
    s = cfg.sample
    return cs.CaseSet(name=s.name, family=s.family, runs=runs, tasks=cr.selected, baseline=cfg.baseline,
                      frozen=cfg.frozen_arm(present), labels={n: c.label for n, c in cfg.candidates.items()},
                      absent=cr.absent(), second=cs.disagreements(finals, judged, cfg.judge_model, cfg.second_model),
                      tasks_path=cr.ts.path, tasks_sha256=cr.ts.sha256, splits=cr.splits)


def report_head(sets: list[cs.CaseSet]) -> list[str]:
    runs = [r for s in sets for r in s.runs]
    served = sorted({(r.get("metrics") or {}).get("model") for r in runs if (r.get("metrics") or {}).get("model")})
    harness = sorted({str(r.get("harness_commit")) for r in runs})
    cli = sorted({str(r.get("cli_version")) for r in runs})
    out = [f"Served models: {', '.join(served) or '-'}" + (" (more than one per family: check)" if
                                                           len({met.family_of(m) for m in served}) < len(served) else ""),
           f"Harness: {', '.join(harness) or '-'}; CLI: {', '.join(cli) or '-'}"
           + (" (more than one: check)" if len(harness) > 1 or len(cli) > 1 else ""), ""]
    return out


def _list(v: str | None) -> list[str] | None:
    return v.split(",") if v else None


def make(a, judging: bool = True) -> CaseRunner:
    cfg = rn.load_config(Path(a.config))
    if getattr(a, "parallel", None):
        cfg.parallel = a.parallel
    cc = load_cases(Path(a.config), cfg, tasks=getattr(a, "tasks", None), base=getattr(a, "base", None),
                    table=getattr(a, "cases_config", None))
    ts = cs.load(cc.tasks)
    caller = judge_mod.claude_caller(cfg.claude, rn.agent_env(cfg), cfg.model_ids) if judging else None
    return CaseRunner(cfg, cc, ts, _list(getattr(a, "arms", None)) or cfg.arms, _list(getattr(a, "models", None)) or cfg.models,
                      getattr(a, "repeats", None) or cfg.repeats, judge_caller=caller, judging=judging,
                      splits=_list(getattr(a, "splits", None)) or cc.splits, cases=_list(getattr(a, "cases", None)))


REFUSALS = (rn.EvalError, CasesError, cs.TaskError, golden_mod.GoldenError, smp.SampleError, KeyError)


def cmd_tasks(a) -> int:
    bad = 0
    for f in a.file:
        try:
            ts = cs.load(Path(f))
        except cs.TaskError as e:
            for p in e.problems:
                print(f"{f}: {p}", file=sys.stderr)
            print(f"{f}: {len(e.problems)} problem(s); the file is refused", file=sys.stderr)
            bad += 1
            continue
        print(f"# {f}")
        print(cs.summary(ts), end="")
    return 1 if bad else 0


def cmd_run(a) -> int:
    try:
        cr = make(a, judging=not a.no_judge and not a.dry_run)
        if a.dry_run:
            print(cr.dry_run(), end="")
            return 0
    except REFUSALS as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    return cr.run()


def cmd_probe(a) -> int:
    try:
        cr = make(a, judging=False)
    except REFUSALS as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    code, text = probe(cr, a.case)
    print(text, end="")
    return code


def cmd_grade(a) -> int:
    try:
        cr = make(a, judging=a.judge or a.second_look)
    except REFUSALS as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    print(grade(cr, a.judge, a.second_look), end="")
    return 0


def cmd_report(a) -> int:
    tasks, tables = a.tasks or [], a.cases_config or []
    if any(x and len(x) != len(a.config) for x in (tasks, tables)):
        print("config: give one --tasks and one --cases-config per --config, in the same order, or none", file=sys.stderr)
        return 2
    sets = []
    try:
        for i, path in enumerate(a.config):
            ns = argparse.Namespace(config=path, tasks=tasks[i] if tasks else None, base=a.base, splits=a.splits,
                                    cases_config=tables[i] if tables else None)
            sets.append(case_set(make(ns, judging=False)))
    except REFUSALS as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    text = cs.render(sets, local=not a.public, head=report_head(sets))
    if a.out:
        Path(a.out).write_text(text)
    else:
        print(text, end="")
    return 0


def _selection(p: argparse.ArgumentParser, many: bool = False) -> None:
    if many:
        p.add_argument("--config", required=True, action="append", help="an eval's TOML with a [cases] table; repeat it per sample")
        p.add_argument("--tasks", action="append", help="a task file in place of [cases] tasks, one per --config, in order")
        p.add_argument("--cases-config", action="append", help="a TOML whose [cases] table is read in place of the config's, "
                                                                 "one per --config, in order")
    else:
        p.add_argument("--config", required=True, help="the eval's TOML; its [cases] table names the task file")
        p.add_argument("--tasks", help="the task file, in place of [cases] tasks")
        p.add_argument("--cases-config", help="a TOML whose [cases] table is read in place of the config's, so the eval's "
                                              "config stays as it ran")
        p.add_argument("--arms", help="comma-separated arms (default: the config's)")
        p.add_argument("--models", help="comma-separated model aliases (default: the config's)")
        p.add_argument("--cases", help="comma-separated case ids, inside the chosen splits")
    p.add_argument("--base", help="the folder a relative build path is read from, in place of [cases] base")
    p.add_argument("--splits", help="comma-separated splits: tune, confirm, vault, unsplit (default: [cases] splits, else every row)")


def add_parser(sub) -> None:
    c = sub.add_parser("cases", help="D11: area reviews at each case's firmware state, graded on whether the case's disagreement is raised")
    verbs = c.add_subparsers(dest="cases_cmd", required=True)
    t = verbs.add_parser("tasks", help="validate case task files and print their counts and sha256")
    t.add_argument("file", nargs="+")
    t.set_defaults(func=cmd_tasks)
    r = verbs.add_parser("run", help="run the cases; --dry-run prints each state's view, the plan and the cost, and spends nothing")
    _selection(r)
    r.add_argument("--repeats", type=int)
    r.add_argument("--parallel", type=int)
    r.add_argument("--no-judge", action="store_true", help="leave the runs unjudged (grade later)")
    r.add_argument("--dry-run", action="store_true")
    r.set_defaults(func=cmd_run)
    p = verbs.add_parser("probe", help="start one case's view with a probe instead of an agent: what it sees, no model call")
    _selection(p)
    p.add_argument("--case", help="the case whose view is probed (default: the first scored case)")
    p.set_defaults(func=cmd_probe)
    g = verbs.add_parser("grade", help="judge the stored reviews; --judge and --second-look call the judge (spends)")
    _selection(g)
    g.add_argument("--judge", action="store_true", help="judge every valid run not judged yet (spends)")
    g.add_argument("--second-look", action="store_true", help="judge the sample and the flips again with the second model (spends)")
    g.set_defaults(func=cmd_grade)
    rp = verbs.add_parser("report", help="the D11 report: per family and source pair, the share of cases raised per arm and model")
    _selection(rp, many=True)
    rp.add_argument("--public", action="store_true", help="numbers and case ids only, no area or finding text")
    rp.add_argument("--out")
    rp.set_defaults(func=cmd_report)
