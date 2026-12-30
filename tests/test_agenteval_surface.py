import json
import shlex
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_eval
from agenteval import answer, golden, runner
from agenteval_project import git
from agenteval_sample import FAKE_MCP, QUESTIONS, make_cube, toml_list, write_config
from agenteval_surface import HOOKS, SIX, STATE, make_atlas, make_repo, surface_toml


@pytest.fixture
def t(tmp_path, monkeypatch):
    t = make_cube(tmp_path)
    monkeypatch.setattr(runner, "CODE_REPO", make_repo(tmp_path))
    monkeypatch.setattr(runner, "CODE_DIR", tmp_path / "code")
    return t


def make(cfgp):
    cfg = runner.load_config(cfgp)
    gs = golden.load(cfg.golden)
    return runner.Runner(cfg, gs, cfg.arms, cfg.models, 1, gs.questions, log=lambda *_: None)


def config(t, atlas=None, **kw):
    return write_config(t, arms=("A", "one"), extra=surface_toml(t, atlas or make_atlas(t), sys.executable, **kw))


def test_the_surface_arm_offers_the_six_lookups_with_the_plugins_hooks_and_no_proxy(t):
    r = make(config(t))
    assert r.problems() == []
    text = r.dry_run()
    assert f"offered: 6 of 6 tools ({', '.join(SIX)})" in text and "toolproxy" not in text
    assert f"stores: 1 at {t['commit'][:12]}, each passes its check: {STATE}" in text
    ctx = r.context("one")
    argv = r.argv(ctx, "sonnet", t["fw"] / "embarch" / "atlas")
    hooks = json.loads(argv[argv.index("--settings") + 1])["hooks"]
    assert set(hooks) == {"PreToolUse", "Stop"}
    commit = git(runner.CODE_REPO, "rev-parse", "HEAD").strip()
    stop = shlex.split(hooks["Stop"][0]["hooks"][0]["command"])
    assert stop == ["env", f"PYTHONPATH={runner.CODE_DIR / commit / 'src'}", sys.executable, "-m", "embarch_atlas.cli", "label-hook"]
    assert ctx.atlas_src_commit == commit


def test_the_blocking_hook_can_be_left_out_and_the_label_hook_stays(t, monkeypatch):
    monkeypatch.setattr(runner, "CODE_REPO", make_repo(t["base"], makes=False))
    r = make(config(t, blocking_hook=False))
    assert r.problems() == [] and set(r.context("one").arm.candidate.hooks) == {"Stop"}
    assert "the blocking ones are left out (blocking_hook = false)" in r.dry_run()


def test_a_run_of_the_surface_arm_is_stored_with_its_computed_label(t, monkeypatch, capsys):
    right = {"items": ["PA4"], "answer": "PA4", "cites": ["pin:PA4"], "confidence": "high", "label": "llm-unverified"}
    row = ["mcp__embarch-atlas__about", {"thing": "PA4"}, "pin:PA4 | net:LOG_FLASH_NCS | - | deterministic | fresh"]
    plan = {"by_q": {answer.question_text(q): {"A": {"answer": right}, "one": {"answer": right, "tools": [row]}} for q in QUESTIONS},
            "count": str(t["base"] / "calls.txt"), "markers": {"one": "# Candidate map"}}
    (t["base"] / "plan.json").write_text(json.dumps(plan))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(t["base"] / "plan.json"))
    assert agent_eval.main(["run", "--config", str(config(t)), "--no-judge"]) == 0
    rec = runner.final_records(runner.read_runs(t["results"] / "runs.jsonl"))["cube-01.one.sonnet.r1"]
    assert (rec["status"], rec["verdict"], rec["label"]["label"]) == ("valid", "correct", "deterministic")
    assert rec["preload"]["exit"] == 0
    assert rec["atlas_src_commit"] == git(runner.CODE_REPO, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("atlas, repo, said", [
    ({"errors": ["a fact has no source"]}, {}, f"the check refuses the store {STATE}: 1 errors, first: a fact has no source"),
    ({"commit": "0" * 40}, {}, "no store at the sample's commit"),
    ({"dirty": True}, {}, "with edits"),
    ({}, {"broken": True}, "the server failed one lookup: no store answers"),
    ({}, {"lookups": (*SIX, "trace")}, "also lists trace: it is not the 1.0 surface"),
    ({}, {"lookups": SIX[:5]}, "names findings, which the server does not list"),
    ({}, {"hooks": {"hooks": {"PreToolUse": HOOKS["hooks"]["PreToolUse"]}}}, "the plugin at that commit has no label hook"),
    ({}, {"makes": False}, "the blocking hook would block nothing: no boundary.json beside the store"),
    ({}, {"refused": "3 errors"}, "the blocking hook would block nothing: 3 errors"),
])
def test_the_runner_refuses_before_a_run_what_would_waste_it(t, monkeypatch, atlas, repo, said):
    monkeypatch.setattr(runner, "CODE_REPO", make_repo(t["base"], **repo))
    logs = []
    r = make(config(t, make_atlas(t, **atlas)))
    r.log = logs.append
    assert r.run() == 2 and said in "\n".join(logs)
    assert not (t["results"] / "runs.jsonl").exists()


def test_an_arm_of_a_tagged_commit_runs_that_commits_code(t):
    repo = runner.CODE_REPO
    (repo / "old_server.py").write_text(FAKE_MCP.read_text() if isinstance(FAKE_MCP, Path) else Path(FAKE_MCP).read_text())
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "old")
    git(repo, "tag", "search/old")
    old = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "rm", "-q", "old_server.py")
    git(repo, "commit", "-qm", "gone")
    extra = f'[candidates.old]\ncode = "search/old"\ncommand = {toml_list([sys.executable, "{code}/old_server.py"])}\n'
    r = make(write_config(t, arms=("old",), extra=extra))
    assert r.problems() == [] and r.context("old").atlas_src_commit == old
    assert "offered: 3 of 3 tools (pin, about, trace)" in r.dry_run()
    lost = make(write_config(t, arms=("old",), extra=extra.replace("search/old", "search/none")))
    assert any("no checkout of search/none" in p for p in lost.problems())
