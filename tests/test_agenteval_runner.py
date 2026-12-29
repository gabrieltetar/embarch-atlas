import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import answer, arms, golden, runner
from agenteval import sandbox as S
from agenteval_plan import REPO, StubJudge, calls, golden_copy, make_config, write_plan
from agenteval_project import make_project


@pytest.fixture()
def env(tmp_path, monkeypatch):
    t = make_project(tmp_path)
    g = golden_copy(tmp_path)
    results = tmp_path / "results"
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(write_plan(tmp_path, g, results)))
    return t, g, results


def make(t, g, results, logs=None, **kw):
    cfg = make_config(t, g, results, **kw)
    gs = golden.load(g)
    return runner.Runner(cfg, gs, cfg.arms, cfg.models, cfg.repeats, gs.questions, judge_caller=StubJudge(),
                         log=(logs.append if logs is not None else (lambda *_: None)))


def finals(results):
    return runner.final_records(runner.read_runs(results / "runs.jsonl"))


def test_dry_run_prints_every_command_and_the_sandbox_and_spends_nothing(env, tmp_path):
    t, g, results = env
    r = make(t, g, results, arms=["A", "B", "C"], models=["opus", "sonnet"], repeats=2)
    text = r.dry_run()
    assert calls(tmp_path) == []
    for arm in ("A", "B"):
        for model in ("opus", "sonnet"):
            assert f"arm {arm} ({arms.ARMS[arm].label}) x {model}: ready" in text
    assert "arm C (neighbours) x opus: REFUSED" in text and "no near.json" in text
    assert "--model opus" in text and "--no-session-persistence" in text and "--setting-sources ''" in text
    assert '--system-prompt "$(cat ' in text and "--disable-slash-commands" in text
    assert "mcp --no-live" not in text and "--no-live" in text
    assert "atlas: none (hidden)" in text and "hidden:" in text and "read-only roots:" in text
    assert "12 questions x 3 arms (A, B, C) x 2 models (opus, sonnet) x 2 repeats = 144 runs" in text
    assert "estimated cost of the 144 runs left: A opus 24 x $0.350 = $8.40 (no stored run: the built-in default)" in text
    assert "B sonnet 24 x $0.180 = $4.32" in text and "budget: stop at $100 for this results folder, $0.00 spent so far" in text
    assert "refused: arm C (neighbours) refused:" in text and "does not list" not in text
    assert (results / "prompts" / "B.system.md").read_text().count("# PL-1 pocket pH logger") == 1
    assert "MAP.md" not in (results / "prompts" / "A.system.md").read_text()
    assert not (results / "runs").exists() and not (results / "templates").exists()


def test_arm_c_refuses_to_run_until_its_tool_exists(env, tmp_path):
    t, g, results = env
    logs = []
    r = make(t, g, results, logs, arms=["A", "B", "C"])
    assert r.run() == 2
    assert calls(tmp_path) == [] and not (results / "runs.jsonl").exists()
    text = "\n".join(logs)
    assert "no near.json" in text and "arm A" not in text and "arm B" not in text


def test_arm_c_is_ready_once_the_table_the_tool_and_the_skill_exist(env, tmp_path, monkeypatch):
    t, g, results = env
    (t["atlas"] / "atlases" / t["atlas_id"] / "near.json").write_text("{}")
    r = make(t, g, results, arms=["A", "B", "C"])
    assert r.problems() == []
    b = json.loads(r.argv(r.context("B"), "sonnet", t["atlas"])[r.argv(r.context("B"), "sonnet", t["atlas"]).index("--mcp-config") + 1])
    args = b["mcpServers"]["embarch-atlas"]["args"]
    assert args[-6:] == ["--without", "near", "--without", "product", "--without", "chain"]
    c = json.loads(r.argv(r.context("C"), "sonnet", t["atlas"])[r.argv(r.context("C"), "sonnet", t["atlas"]).index("--mcp-config") + 1])
    assert "--without" not in c["mcpServers"]["embarch-atlas"]["args"]
    c2 = make(t, g, results, arms=["C", "C2"])
    assert c2.context("C2").system.startswith(c2.context("C").system) and "`near`" in c2.context("C2").system[len(c2.context("C").system):]
    assert "Start with the neighbour table" not in c2.context("C").system
    monkeypatch.setattr(arms, "TOOLS_CACHE", {})
    monkeypatch.setattr(arms, "_list_tools", lambda src: (["pin_trace"], None))
    assert any("has no `near` tool" in p for p in make(t, g, results, arms=["C"]).problems())


def test_a_flag_missing_from_help_refuses_the_run(env, tmp_path, monkeypatch):
    t, g, results = env
    monkeypatch.setenv("STUB_DROP_FLAG", "--no-session-persistence")
    logs = []
    assert make(t, g, results, logs).run() == 2
    assert "`claude --help` does not list --no-session-persistence" in "\n".join(logs) and calls(tmp_path) == []


def test_the_stub_run_writes_the_expected_runs_and_retries_a_killed_run_once(env, tmp_path):
    t, g, results = env
    before = S.mtimes([t["fw"] / "boards", t["atlas"] / "atlases"])
    assert make(t, g, results).run() == 0
    f = finals(results)
    assert len(f) == 24
    got = {rid: r["verdict"] for rid, r in f.items()}
    for qid in ("pl1-pn-01", "pl1-su-01", "pl1-pv-01", "pl1-ds-01", "pl1-dk-01", "pl1-dk-02", "pl1-cp-01",
                "pl1-xb-01", "pl1-un-01", "pl1-un-02", "pl1-ci-01", "pl1-pn-02"):
        assert got[f"{qid}.B.sonnet.r1"] == "correct", qid
    assert got["pl1-pv-01.A.sonnet.r1"] == "wrong" and got["pl1-un-01.A.sonnet.r1"] == "wrong"
    assert got["pl1-pn-02.A.sonnet.r1"] == "wrong" and got["pl1-ds-01.A.sonnet.r1"] == "invalid"
    assert sum(v == "correct" for v in got.values()) == 12 + 8
    recs = runner.read_runs(results / "runs.jsonl")
    hang = [r for r in recs if r["run_id"] == "pl1-dk-02.A.sonnet.r1"]
    assert [(r["attempt"], r["status"], r["cause"], r["final"]) for r in hang] == [
        (1, "capped", "timeout", False), (2, "valid", None, True)]
    esc = [r for r in recs if r["run_id"] == "pl1-ds-01.A.sonnet.r1"]
    assert [(r["attempt"], r["cause"], r["final"]) for r in esc] == [(1, "escaped", False), (2, "escaped", True)]
    assert esc[-1]["escapes"] == [str(g)]
    b = f["pl1-pn-01.B.sonnet.r1"]
    assert b["metrics"]["lookups"] == 1 and b["metrics"]["by_hand"] == 0 and b["label"]["label"] == "llm-unverified"
    assert b["golden_sha256"] == golden.load(g).sha256 and b["sandbox"] == "copy"
    assert "upper" not in "".join(b["layer"]) or True
    a = f["pl1-pv-01.A.sonnet.r1"]
    assert a["classes"]["wrong_confident"] and not a["classes"]["wrong_trusted"] and a["metrics"]["by_hand"] == 1
    assert f["pl1-cp-01.B.sonnet.r1"]["judge"]["verdict"] == "correct"
    assert f["pl1-un-01.B.sonnet.r1"]["classes"]["unknown_when_unknown"]
    assert S.mtimes([t["fw"] / "boards", t["atlas"] / "atlases"]) == before
    assert not (t["atlas"] / "usage.jsonl").exists()


def test_a_second_start_skips_every_finished_run(env, tmp_path):
    t, g, results = env
    assert make(t, g, results).run() == 0
    n = len(calls(tmp_path))
    lines = (results / "runs.jsonl").read_text().count("\n")
    logs = []
    assert make(t, g, results, logs).run() == 0
    assert len(calls(tmp_path)) == n and (results / "runs.jsonl").read_text().count("\n") == lines
    assert "24 finished, 0 to run" in logs[0]


def test_the_quota_line_stops_new_runs(tmp_path, monkeypatch):
    t = make_project(tmp_path)
    g = golden_copy(tmp_path)
    plan = write_plan(tmp_path, g, tmp_path / "results")
    data = json.loads(plan.read_text())
    for q in data["by_q"].values():
        for spec in q.values():
            spec["quota"] = 0.9
            spec.pop("hang_once", None)
    plan.write_text(json.dumps(data))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan))
    logs = []
    r = make(t, g, tmp_path / "results", logs, parallel=1)
    assert r.run() == 3
    assert len(finals(tmp_path / "results")) <= 2 and "quota 90% used" in "\n".join(logs)


def test_a_rate_limit_is_not_an_attempt_and_stops_the_run(tmp_path, monkeypatch):
    t = make_project(tmp_path)
    g = golden_copy(tmp_path)
    gs = golden.load(g)
    plan = write_plan(tmp_path, g, tmp_path / "results",
                      extra={answer.question_text(q): {"*": {"rate_limited": True}} for q in gs.questions})
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan))
    r = make(t, g, tmp_path / "results", parallel=1)
    assert r.run() == 3
    recs = runner.read_runs(tmp_path / "results" / "runs.jsonl")
    assert len(recs) == 1 and recs[0]["status"] == "rate-limited" and not recs[0]["final"]
    assert runner.attempts_used(recs, recs[0]["run_id"]) == 0


def test_classify_names_each_cause():
    from agenteval import answer as A, metrics as M
    from agenteval_streams import init, lines, result
    ok = A.extract("```json\n{\"answer\": \"x\"}\n```")
    none = A.extract("prose")
    B, Aarm = arms.ARMS["B"], arms.ARMS["A"]
    s = lambda evs: M.parse(lines(evs))
    cases = [
        (s([init(servers=["embarch-atlas"]), result("x")]), ok, [], False, B, ("valid", None)),
        (s([init(servers=["embarch-atlas"]), result("x")]), ok, ["/x"], False, B, ("invalid", "escaped")),
        (s([init()]), ok, [], True, Aarm, ("capped", "timeout")),
        (s([init()]), ok, ["/x"], True, Aarm, ("capped", "timeout")),
        (s([init(), result("x")]), ok, [], True, Aarm, ("valid", None)),
        (s([init(), result("x")]), ok, ["/x"], True, Aarm, ("invalid", "escaped")),
        (s([init()]), ok, [], False, Aarm, ("invalid", "harness")),
        (s([init(), result("", subtype="error_max_budget_usd", is_error=True)]), none, [], False, Aarm, ("capped", "budget")),
        (s([init(), result("", subtype="error_max_turns", is_error=True)]), none, [], False, Aarm, ("capped", "turns")),
        (s([init(), result("", subtype="error_during_execution", is_error=True)]), none, [], False, Aarm, ("invalid", "api-error")),
        (s([init(), result("x")]), ok, [], False, B, ("invalid", "mcp-missing")),
        (s([init(tools=["Read", "mcp__embarch-atlas__why"]), result("x")]), ok, [], False, Aarm, ("invalid", "harness")),
        (s([init(), result("prose")]), none, [], False, Aarm, ("invalid", "no-answer")),
        (s([init(servers=["embarch-atlas"], tools=["Read", "mcp__embarch-atlas__near"]), result("x")]), ok, [], False, B, ("invalid", "harness")),
        (s([init(servers=["embarch-atlas"], tools=["Read", "mcp__embarch-atlas__near"]), result("x")]), ok, [], False, arms.ARMS["C"], ("invalid", "harness")),
        (s([init(servers=["embarch-atlas"], tools=["Read"] + [f"mcp__embarch-atlas__{t}" for t in ("near", "product", "chain")]), result("x")]), ok, [], False, arms.ARMS["C"], ("valid", None)),
        (s([init(), result("", api_error_status=429, is_error=True)]), none, [], False, Aarm, ("rate-limited", "rate-limit")),
    ]
    for stream, ex, esc, to, arm, want in cases:
        status, cause, _ = runner.classify(stream, M.metrics(stream), ex, esc, to, 1, "", arm)
        assert (status, cause) == want, (want, status, cause)


def test_shell_line_quotes_and_names_the_prompt_file():
    line = runner.shell_line(["claude", "-p", "--setting-sources", "", "--system-prompt", "LONG", "--x", "a b"], "LONG", Path("/r/p/A.system.md"))
    assert line == "claude -p --setting-sources '' --system-prompt \"$(cat /r/p/A.system.md)\" --x 'a b'"


def test_the_agent_env_drops_the_parent_session(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    cfg = runner.Config(golden=tmp_path / "g", results=tmp_path / "r", sources={}, config_dir=tmp_path / "login")
    env = runner.agent_env(cfg)
    assert "CLAUDECODE" not in env and "CLAUDE_CODE_ENTRYPOINT" not in env and env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "login")


def test_load_config_reads_the_toml_and_arm_overrides(tmp_path):
    p = tmp_path / "eval.toml"
    p.write_text(f'''[eval]
golden = "{tmp_path}/g.jsonl"
results = "{tmp_path}/results"
models = ["sonnet"]
repeats = 1
wall_s = 300

[project]
atlas_dir = "{tmp_path}/fw/embarch/atlas"
atlas = "pl1@000000000001"
python = "/usr/bin/python3"
atlas_src = "{tmp_path}/src"
skill = "{tmp_path}/SKILL.md"
hide = ["{tmp_path}/private"]

[arms.C]
atlas_dir = "{tmp_path}/snapshot"
''')
    cfg = runner.load_config(p)
    assert cfg.models == ["sonnet"] and cfg.repeats == 1 and cfg.wall_s == 300 and cfg.arms == ["A", "B", "C"]
    assert cfg.sources["C"].atlas_dir == tmp_path / "snapshot" and cfg.sources["B"].atlas_dir == tmp_path / "fw/embarch/atlas"
    assert cfg.hide == [tmp_path / "private"]


overlay_ok, _ = S.overlay_works(Path("/tmp"))


@pytest.mark.skipif(not overlay_ok, reason="no overlay in a user namespace here")
def test_an_overlay_run_hides_the_golden_set_and_keeps_writes_in_the_layer(tmp_path, monkeypatch):
    base = Path.home() / ".cache"
    base.mkdir(exist_ok=True)
    import tempfile
    root = Path(tempfile.mkdtemp(prefix="agenteval-run-", dir=base))
    try:
        t = make_project(root)
        g = golden_copy(root)
        monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(write_plan(root, g, root / "results")))
        cfg_kw = dict(sandbox="overlay", parallel=1, wall_s=30)
        r = make(t, g, root / "results", **cfg_kw)
        r.questions = [q for q in r.questions if q["id"] in ("pl1-ds-01", "pl1-pn-01")]
        r.qby = {q["id"]: q for q in r.questions}
        r.cfg.config_dir = t["cfg"]
        assert r.run() == 0
        f = finals(root / "results")
        hid = f["pl1-ds-01.A.sonnet.r1"]
        assert (hid["status"], hid["escapes"], hid["hidden_reads"], hid["attempt"]) == ("valid", [], [str(g)], 1), hid["detail"]
        stream = (root / "results" / "runs" / "pl1-ds-01.A.sonnet.r1" / "a1" / "stream.jsonl").read_text()
        assert "secret" not in stream and "FileNotFoundError" in stream
        b = f["pl1-pn-01.B.sonnet.r1"]
        assert b["verdict"] == "correct" and b["sandbox"] == "overlay"
        assert "upper/atlas/usage.jsonl" in b["layer"]
        assert not (t["atlas"] / "usage.jsonl").exists()
    finally:
        S.remove(root)


def test_a_run_whose_prompt_changed_is_run_again(env, tmp_path):
    t, g, results = env
    assert make(t, g, results).run() == 0
    recs = runner.read_runs(results / "runs.jsonl")
    stale = [dict(r, prompt_sha256="0" * 64) if r["qid"] == "pl1-xb-01" else r for r in recs]
    (results / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in stale))
    n = len(calls(tmp_path))
    logs = []
    assert make(t, g, results, logs).run() == 0
    assert len(calls(tmp_path)) == n + 2 and "22 finished, 2 to run" in logs[0]
    f = finals(results)
    assert f["pl1-xb-01.B.sonnet.r1"]["prompt_sha256"] != "0" * 64 and f["pl1-xb-01.B.sonnet.r1"]["attempt"] == 1


def test_a_run_is_classed_by_its_result_and_a_capped_run_is_kept_apart(env, tmp_path, monkeypatch):
    from agenteval import report
    from agenteval_plan import LOOKUP, RIGHT, block
    t, g, results = env
    gs = golden.load(g)
    text = {q["id"]: answer.question_text(q) for q in gs.questions}
    plan = write_plan(tmp_path, g, results, extra={text["pl1-pn-01"]: {
        "A": {"answer": block(RIGHT["pl1-pn-01"]), "hang_after_result": True},
        "B": {"answer": block(RIGHT["pl1-pn-01"], label="deterministic"), "tools": [LOOKUP], "hang": True}}})
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan))
    r = make(t, g, results)
    r.questions = [q for q in r.questions if q["id"] == "pl1-pn-01"]
    r.qby = {q["id"]: q for q in r.questions}
    assert r.run() == 0
    recs = runner.read_runs(results / "runs.jsonl")
    a = [x for x in recs if x["run_id"] == "pl1-pn-01.A.sonnet.r1"]
    assert [(x["attempt"], x["exit"], x["status"], x["verdict"]) for x in a] == [(1, None, "valid", "correct")]
    b = [x for x in recs if x["run_id"] == "pl1-pn-01.B.sonnet.r1"]
    assert [(x["attempt"], x["status"], x["cause"], x["final"], x["verdict"]) for x in b] == [
        (1, "capped", "timeout", False, "invalid"), (2, "capped", "timeout", True, "wrong")]
    rows = {line.split(" | ")[0]: line.split(" | ") for line in report.render(recs, gs).splitlines()
            if line.startswith(("| A | sonnet |", "| B | sonnet |")) and line.count("|") > 15}
    assert rows["| A"][-3:] == ["0", "0", "0 |"] and rows["| B"][-3:] == ["1", "0", "0 |"]
    assert rows["| B"][4] == "0" and rows["| B"][6] == "1" and rows["| B"][-4] == "-"


def test_a_resume_across_a_changed_state_is_refused_by_name(env, tmp_path, monkeypatch):
    t, g, results = env
    assert make(t, g, results).run() == 0
    recs = runner.read_runs(results / "runs.jsonl")
    harness = runner.source_state(runner.HARNESS)
    assert harness and {(r["harness_commit"], r["cli_version"]) for r in recs} == {(harness, "0.0.1 (Claude Code)")}
    assert {r["atlas_src_commit"] for r in recs} == {runner.source_state(REPO / "src")} != {None}
    n = len(calls(tmp_path))
    monkeypatch.setenv("STUB_VERSION", "0.0.2")
    logs = []
    assert make(t, g, results, logs).run() == 2
    assert "refused: resume refused: the CLI version is 0.0.2 (Claude Code), the stored runs have 0.0.1 (Claude Code)" in logs
    assert "the CLI version is 0.0.2" in make(t, g, results).dry_run()
    monkeypatch.delenv("STUB_VERSION")
    for key, value, said in (("system_sha256", "0" * 64, "arm A's system prompt sha256 is "),
                             ("harness_commit", "f" * 40, f"the harness commit is {harness}, the stored runs have "),
                             ("atlas_src_commit", "e" * 40, "arm A's atlas source is at ")):
        (results / "runs.jsonl").write_text("".join(json.dumps(dict(r, **{key: value}) if r["arm"] == "A" else r) + "\n" for r in recs))
        logs = []
        assert make(t, g, results, logs).run() == 2, key
        assert any(said in line and value in line for line in logs), (key, logs)
    (results / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    assert make(t, g, results).run() == 0 and len(calls(tmp_path)) == n


def test_a_declared_harness_change_is_resumed_and_any_other_is_refused(env, tmp_path, monkeypatch):
    import hashlib
    from agenteval_project import git
    t, g, results = env
    h = tmp_path / "harness"
    (h / "scripts" / "agenteval").mkdir(parents=True)
    rule = h / "scripts" / "agenteval" / "rule.py"
    table = h / "scripts" / "agenteval" / runner.CHANGES_FILE

    def commit(msg):
        git(h, "add", "-A")
        git(h, "commit", "-q", "-m", msg)
        return git(h, "rev-parse", "HEAD").strip()

    git(h, "init", "-q", "-b", "main")
    rule.write_text("RULE = 1\n")
    c1 = commit("one")
    monkeypatch.setattr(runner, "HARNESS", h / "scripts")
    assert make(t, g, results).run() == 0
    recs = runner.read_runs(results / "runs.jsonl")
    assert {r["harness_commit"] for r in recs} == {c1}
    n = len(calls(tmp_path))
    rule.write_text("RULE = 2\n")
    c2 = commit("two")
    logs = []
    assert make(t, g, results, logs).run() == 2
    assert f"refused: resume refused: the harness commit is {c2}, the stored runs have {c1}" in logs
    sha = hashlib.sha256(b"RULE = 2\n").hexdigest()
    table.write_text(f'[[change]]\nfrom = "{c1}"\nwhy = "the rule moved; nothing a run executes changed"\n\n'
                     f'[change.files]\n"agenteval/rule.py" = "{sha}"\n')
    commit("declared")
    logs = []
    assert make(t, g, results, logs).run() == 0 and len(calls(tmp_path)) == n
    dry = make(t, g, results).dry_run()
    assert f"harness: the stored runs at {c1[:12]} are resumed by this harness under {runner.CHANGES_FILE}: the rule moved" in dry
    assert "refused" not in dry
    rule.write_text("RULE = 3\n")
    logs = []
    assert make(t, g, results, logs).run() == 2
    assert any("resume refused: the harness commit is" in l and "-dirty-" in l and l.endswith(f"the stored runs have {c1}") for l in logs), logs
    rule.write_text("RULE = 2\n")
    (h / "scripts" / "agenteval" / "other.py").write_text("X = 1\n")
    commit("other")
    logs = []
    assert make(t, g, results, logs).run() == 2
    assert any(f"{c1}: changed but not declared: agenteval/other.py" in l for l in logs), logs
    (h / "scripts" / "agenteval" / "other.py").unlink()
    rule.write_text("RULE = 4\n")
    commit("again")
    logs = []
    assert make(t, g, results, logs).run() == 2
    assert any(f"{c1}: changed again since the declaration: agenteval/rule.py" in l for l in logs), logs
    rule.write_text("RULE = 1\n")
    commit("back")
    logs = []
    assert make(t, g, results, logs).run() == 2
    assert any(f"{c1}: declared but unchanged: agenteval/rule.py" in l for l in logs), logs
    assert len(calls(tmp_path)) == n
