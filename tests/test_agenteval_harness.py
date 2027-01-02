import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_eval
from agenteval import answer, arms, gates, golden, runner
from agenteval import metrics as M
from agenteval import sandbox as S
from agenteval_fake_mcp import INSTRUCTIONS
from agenteval_project import make_project
from agenteval_sample import FAKE_MCP, GPIO_C, IOC, MAP, QUESTIONS, candidate_toml, make_cube, toml_list, write_config
from agenteval_streams import init, lines, result

REPO = Path(__file__).resolve().parents[1]
LOOKUP = ["mcp__embarch-atlas__pin", {"name": "PA4"}, "pin: pin:PA4 net:LOG_FLASH_NCS prov=deterministic"]


def block(b, label=None, confidence="high"):
    return {"items": None, "value": None, "unit": None, "cites": ["pl1.ioc line 3"], "basis": "x",
            "confidence": confidence, "label": label, **b}


RIGHT = {"cube-01": block({"answer": "PA4", "items": ["PA4"]}),
         "cube-02": block({"answer": "6700 bytes", "value": 6700, "unit": "B"}),
         "cube-03": block({"answer": "unknown"})}
READS = {"cube-01": "pl1.ioc", "cube-02": "STM32CubeIDE/Debug/pl1.map", "cube-03": "build-pinned/info/build_info.txt"}


def stub_plan(t, by_arm: dict, markers=None) -> Path:
    by_q = {}
    for q in QUESTIONS:
        by_q[answer.question_text(q)] = {arm: spec(q["id"]) for arm, spec in by_arm.items()}
    p = t["base"] / "stub-plan.json"
    p.write_text(json.dumps({"by_q": by_q, "count": str(t["base"] / "stub-calls.txt"), "markers": markers or {}}))
    return p


def finals(results: Path) -> dict:
    return runner.final_records(runner.read_runs(results / "runs.jsonl"))


def make_runner(cfg, arms_=None):
    gs = golden.load(cfg.golden)
    return runner.Runner(cfg, gs, arms_ or cfg.arms, cfg.models, 1, gs.questions, log=lambda *_: None)


def test_a_sample_config_needs_no_atlas(tmp_path):
    t = make_cube(tmp_path)
    cfg = runner.load_config(write_config(t, arms=("A", "B")))
    s = cfg.sample
    assert (s.name, s.binding, s.family, s.ref, s.commit) == ("pl1-cube", "stm32cube", "stm32cube", "main", t["commit"])
    assert s.docs == [t["hw"]] and cfg.sources == {} and cfg.base_source is None
    assert "lacks atlas_dir" in cfg.source_problems["B"]
    r = make_runner(cfg)
    assert r.refusal("A") is None and r.refusal("B").startswith("arm B (atlas) refused: [project] or [arms.B] lacks")
    assert r.refusal("Z") == "no arm Z"


@pytest.mark.parametrize("sample, error", [
    ('fw = "/nowhere"', "is not a git repository"),
    ('commit = "no-such-ref"', "is not a commit of"),
    ('colour = "red"', "has no key colour"),
    ('binding = "STM 32"', "lower-case words joined by hyphens"),
])
def test_a_malformed_sample_is_refused_by_name(tmp_path, sample, error):
    t = make_cube(tmp_path)
    p = write_config(t)
    key = sample.split(" = ")[0]
    text = "\n".join(line for line in p.read_text().splitlines() if not line.startswith(f"{key} = "))
    p.write_text(text.replace("[sample]\n", f"[sample]\n{sample}\n", 1) + "\n")
    with pytest.raises(runner.EvalError) as e:
        runner.load_config(p)
    assert error in str(e.value)


def test_the_no_component_arm_holds_the_listed_build_outputs_whatever_the_binding(tmp_path):
    t = make_cube(tmp_path)
    r = make_runner(runner.load_config(write_config(t)))
    ctx = r.context("A")
    assert ctx.missing == []
    assert ctx.project.expected_outputs() == ["STM32CubeIDE/Debug", "build-pinned/pl1.map", "build-pinned/info/build_info.txt"]
    repo = r.template(ctx) / "repo"
    assert (repo / "STM32CubeIDE" / "Debug" / "pl1.map").read_text() == MAP
    assert (repo / "STM32CubeIDE" / "Debug" / "pl1.elf").is_file() and (repo / "build-pinned" / "pl1.map").is_file()
    assert (repo / "build-pinned" / "info" / "build_info.txt").is_file() and (repo / "pl1.ioc").is_file()
    assert not (repo / "embarch").exists()
    assert ("The build outputs of that commit: `STM32CubeIDE/Debug/`, `build-pinned/pl1.map`, "
            "`build-pinned/info/build_info.txt`.") in ctx.system
    assert "zephyr.dts" not in ctx.system and "`embarch/hardware`" in ctx.system
    text = r.dry_run()
    assert "arm A (documents) x sonnet: ready" in text and "build outputs placed in the view: 3" in text
    assert f"sample pl1-cube: binding stm32cube, family stm32cube, {t['fw']} at main ({t['commit'][:12]})" in text
    assert "gate subset outside: 1 (cube-03), derived: a need list that is present and empty" in text
    assert "gate subset multi_hop: 0 (-), derived: two or more facts in its need list" in text
    assert "refused" not in text


def test_a_build_output_that_cannot_be_placed_refuses_the_arm(tmp_path):
    t = make_cube(tmp_path)
    build = ('[[sample.build]]\nsrc = "STM32CubeIDE/Release/*.elf"\n\n'
             f'[[sample.build]]\nsrc = "{t["host"]}/pl1.map"\nas = "embarch/atlas/pl1.map"\n\n'
             '[[sample.build]]\nsrc = "STM32CubeIDE/Debug/pl1.map"\nas = "out/pl1.map"\n\n'
             f'[[sample.build]]\nsrc = "{t["host"]}/pl1.map"\nas = "out/pl1.map"\n\n'
             '[[sample.build]]\nsrc = "STM32CubeIDE/Debug/*"\nas = "one/place"\n\n'
             f'[[sample.build]]\nsrc = "{t["host"]}/build_info.txt"\nas = "../outside.txt"\n')
    r = make_runner(runner.load_config(write_config(t, build=build)))
    text = "\n".join(r.problems(check_flags=False))
    assert "arm A (documents) refused: sample pl1-cube: build output STM32CubeIDE/Release/*.elf matches nothing" in text
    assert "lands at embarch/atlas/pl1.map, which is inside embarch/atlas, which the no-component arm hides" in text
    assert "both land at out/pl1.map" in text
    assert "matches 2 paths but names one destination, one/place" in text
    assert "lands at ../outside.txt, which is not a path inside the repository" in text
    assert r.run() == 2 and not (t["results"] / "runs.jsonl").exists()


def test_a_stub_run_on_a_cube_sample_reads_its_build_outputs_and_honours_splits(tmp_path, monkeypatch, capsys):
    t = make_cube(tmp_path)
    cfgp = write_config(t)
    plan = stub_plan(t, {"A": lambda qid: {"answer": RIGHT[qid], "read": READS[qid]}})
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan))
    assert agent_eval.main(["run", "--config", str(cfgp), "--dry-run", "--splits", "tune"]) == 0
    out = capsys.readouterr().out
    assert "splits: tune; 1 of 3 questions" in out and "plan: 1 questions x 1 arms (A)" in out
    assert agent_eval.main(["run", "--config", str(cfgp), "--dry-run", "--splits", "holdout"]) == 2
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge", "--splits", "tune"]) == 0
    assert set(finals(t["results"])) == {"cube-01.A.sonnet.r1"}
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    f = finals(t["results"])
    assert {rid: r["verdict"] for rid, r in f.items()} == {"cube-01.A.sonnet.r1": "correct", "cube-02.A.sonnet.r1": "correct",
                                                            "cube-03.A.sonnet.r1": "correct"}
    runs = t["results"] / "runs"
    assert ".text 0x08000000 0x1a2c" in (runs / "cube-02.A.sonnet.r1" / "a1" / "stream.jsonl").read_text()
    assert "gcc-arm-none-eabi" in (runs / "cube-03.A.sonnet.r1" / "a1" / "stream.jsonl").read_text()
    assert all(r["escapes"] == [] for r in f.values())
    capsys.readouterr()
    assert agent_eval.main(["report", "--config", str(cfgp)]) == 0
    local = capsys.readouterr().out
    assert "| cube-02.A.sonnet.r1 | correct | sealed | sealed | sealed | sealed |" in local
    assert "| cube-03.A.sonnet.r1 | correct | sealed |" in local and "6700 bytes" not in local
    assert "Confirm and vault questions show their id and verdict only." in local and '"PA4"' in local
    for q in QUESTIONS:
        assert q["q"] not in local
    assert agent_eval.main(["report", "--config", str(cfgp), "--splits", "tune"]) == 0
    tune = capsys.readouterr().out
    assert "1 final runs" in tune and "cube-02" not in tune


def pl1_config(t: dict, commit: str, results: Path, arms_=("A", "B")) -> Path:
    build = "embarch/atlas/atlases/" + t["atlas_id"] + "/build"
    p = t["base"] / "pl1.toml"
    p.write_text(f'''[eval]
golden = "{t["eval"]}/golden.jsonl"
results = "{results}"
arms = {json.dumps(list(arms_))}
models = ["sonnet"]
sandbox = "copy"

[project]
atlas_dir = "{t["atlas"]}"
atlas = "{t["atlas_id"]}"
python = "{sys.executable}"
atlas_src = "{REPO / "src"}"
skill = "{REPO / "plugin" / "skills" / "atlas-use" / "SKILL.md"}"

[sample]
name = "pl1"
binding = "zephyr"
fw = "{t["fw"]}"
commit = "{commit}"
docs = ["embarch/hardware"]

[[sample.build]]
src = "{build}/zephyr/.config"

[[sample.build]]
src = "{build}/zephyr/zephyr.dts"

[[sample.build]]
src = "{build}/compile_commands.json"
''')
    return p


def test_the_frozen_arm_beside_a_sample_must_hold_the_samples_commit(tmp_path):
    t = make_project(tmp_path)
    (t["eval"] / "golden.jsonl").write_text((REPO / "tests" / "fixtures" / "pl1" / "golden.jsonl").read_text())
    r = make_runner(runner.load_config(pl1_config(t, t["pinned"], tmp_path / "results")))
    assert r.problems(check_flags=False) == []
    a, b = r.context("A"), r.context("B")
    assert a.project.expected_outputs() == ["build-pinned/.config", "build-pinned/zephyr.dts", "build-pinned/compile_commands.json"]
    assert b.project.atlas_dir == t["atlas"] and "# PL-1 pocket pH logger" in b.system and "PL-1 pocket" not in a.system
    plan = r.plan_for(a, tmp_path / "results" / "runs" / "x" / "a1", S.COPY)
    assert str(t["atlas"]) in plan.forbidden_roots() and not plan.with_atlas
    later = make_runner(runner.load_config(pl1_config(t, "main", tmp_path / "results")))
    probs = later.problems(check_flags=False)
    assert probs == [f"arm B (atlas) refused: atlas {t['atlas_id']} is pinned at {t['pinned'][:12]}, the sample at "
                     f"{S.git('-C', str(t['fw']), 'rev-parse', 'HEAD').strip()[:12]}"]


def test_the_tool_proxy_offers_only_the_profile_with_short_descriptions(tmp_path):
    lean = arms.load_candidate("lean", {"command": [sys.executable, str(FAKE_MCP)], "tools": ["pin", "about"],
                                        "descriptions": "short", "instructions": "drop"})
    tools, instructions = arms.list_server(arms.candidate_argv(lean, None, tmp_path))
    assert [x["name"] for x in tools] == ["pin", "about"] and instructions is None
    assert tools[0]["description"] == "Trace a pin to its net and parts."
    assert tools[0]["inputSchema"]["properties"]["name"]["description"] == "A pin or net name."
    every = arms.load_candidate("every", {"command": [sys.executable, str(FAKE_MCP)]})
    full, instr = arms.list_server(arms.candidate_argv(every, None, tmp_path))
    assert len(full) == 3 and instr == INSTRUCTIONS and full[0]["description"].endswith("with every address.")
    capped = arms.load_candidate("capped", {"command": [sys.executable, str(FAKE_MCP)], "descriptions": 12})
    assert arms.list_server(arms.candidate_argv(capped, None, tmp_path))[0][0]["description"] == "Trace a pin"
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": arms.PROTOCOL, "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "trace", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "pin", "arguments": {"name": "PA4"}}}]
    r = subprocess.run(arms.candidate_argv(lean, None, tmp_path), input="".join(json.dumps(m) + "\n" for m in msgs),
                       capture_output=True, text=True, timeout=60)
    replies = {m["id"]: m for m in map(json.loads, r.stdout.splitlines())}
    assert replies[3]["error"]["message"] == "tool trace is not in this arm's toolset profile"
    assert replies[4]["result"]["content"][0]["text"].startswith("pin: pin:PA4")


@pytest.mark.parametrize("raw, error", [
    ({"command": ["x"], "tools": []}, "tools is a non-empty list"),
    ({"command": ["x"], "descriptions": "tiny"}, "descriptions is full, short"),
    ({"command": []}, "command is a non-empty list"),
    ({"command": ["x"], "toolz": ["a"]}, "no key toolz"),
    ({"command": ["{code}/x"]}, "no code names the commit"),
    ({"surface": "0.9"}, 'surface is "1.0"'),
    ({"surface": "1.0", "code": "main", "python": "x"}, "needs store"),
    ({"surface": "1.0", "code": "main", "python": "x", "store": "y", "tools": ["net"]}, "runs as it is, so it has no key tools"),
    ({"surface": "1.0", "code": "main", "python": "x", "store": "y", "blocking_hook": "no"}, "blocking_hook true or false"),
])
def test_a_malformed_candidate_is_refused_by_name(raw, error):
    with pytest.raises(arms.CandidateError) as e:
        arms.load_candidate("lean", raw)
    assert error in str(e.value)
    with pytest.raises(arms.CandidateError):
        arms.load_candidate("B", {"command": ["x"]})


def test_a_stored_config_with_the_retired_label_switch_still_loads():
    assert arms.load_candidate("lean", {"command": ["x"], "labels_from": "files"}) == arms.load_candidate("lean", {"command": ["x"]})


def test_a_candidate_arm_comes_from_the_config_alone(tmp_path, monkeypatch):
    t = make_cube(tmp_path)
    argv_log = tmp_path / "fake-argv.jsonl"
    cfgp = write_config(t, arms=("A", "lean"), extra=candidate_toml(t, env={"FAKE_MCP_ARGV": str(argv_log)}, miss_log="misses.jsonl"))
    r = make_runner(runner.load_config(cfgp))
    assert r.problems() == []
    text = r.dry_run()
    assert "arm lean (lean profile) x sonnet: ready" in text
    assert "offered: 2 of 3 tools (pin, about)" in text and "toolset profile: 2 tools, descriptions short" in text
    ctx = r.context("lean")
    assert ctx.system.endswith("# Candidate map\n\nAsk the store first.") and "Candidate map" not in r.context("A").system
    plan = r.plan_for(ctx, t["results"] / "runs" / "x" / "a1", S.COPY)
    argv = r.argv(ctx, "sonnet", plan.atlas_path)
    server = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["embarch-atlas"]
    assert server["args"][:2] == ["-I", str(arms.PROXY)] and json.loads(server["args"][2])["tools"] == ["pin", "about"]
    assert server["args"][-4:] == ["--store", str(plan.atlas_path), "--fw", str(plan.cwd)]
    assert argv[argv.index("--allowedTools") + 1] == "Read,Grep,Glob,Bash,mcp__embarch-atlas"
    plan_file = stub_plan(t, {"A": lambda qid: {"answer": RIGHT[qid]},
                              "lean": lambda qid: {"answer": dict(RIGHT[qid], label="deterministic"), "tools": [LOOKUP],
                                                   "write": "embarch/atlas/misses.jsonl"}},
                          markers={"lean": "# Candidate map"})
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan_file))
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    f = finals(t["results"])
    lean = f["cube-01.lean.sonnet.r1"]
    assert lean["status"] == "valid" and lean["verdict"] == "correct" and lean["metrics"]["lookups"] == 1
    assert sorted(x for x in lean["metrics"]["init_tools"] if x.startswith("mcp__")) == [
        "mcp__embarch-atlas__about", "mcp__embarch-atlas__pin"]
    assert f["cube-01.A.sonnet.r1"]["metrics"]["init_tools"] == ["Read", "Grep", "Glob", "Bash"]
    seen = [json.loads(x) for x in argv_log.read_text().splitlines()]
    view = str(t["results"] / "runs" / "cube-01.lean.sonnet.r1" / "a1" / "copy" / "repo")
    assert ["--store", f"{view}/embarch/atlas", "--fw", view] in seen
    missing = make_runner(runner.load_config(write_config(t, arms=("lean",), extra=candidate_toml(t, tools=["pin", "walk"]))))
    assert missing.problems(check_flags=False) == [
        "arm lean (lean profile) refused: the toolset profile names walk, which the server does not list"]


def test_classify_holds_a_candidate_to_its_profile():
    arm = arms.candidate_arm(arms.load_candidate("lean", {"command": ["x"], "tools": ["pin", "about"]}))
    ok = answer.extract("```json\n{\"answer\": \"x\"}\n```")

    def verdict(tools, servers=("embarch-atlas",)):
        s = M.parse(lines([init(servers=list(servers), tools=["Read", *tools]), result("x")]))
        return runner.classify(s, M.metrics(s), ok, [], False, 0, "", arm)[:2]

    both = ["mcp__embarch-atlas__pin", "mcp__embarch-atlas__about"]
    assert verdict(both) == ("valid", None)
    assert verdict([*both, "mcp__embarch-atlas__trace"]) == ("invalid", "harness")
    assert verdict(both[:1]) == ("invalid", "harness")
    assert verdict(both, servers=()) == ("invalid", "mcp-missing")


def test_the_metrics_keep_tokens_per_model_and_dollars_can_come_from_list_prices():
    s = M.parse(lines([init(), result("x", cost=9.0, model="claude-sonnet-5-5", tokens=(1_000_000, 100_000, 0, 2_000_000))]))
    m = M.metrics(s)
    assert m["tokens_by_model"] == {"claude-sonnet-5-5": {"input": 1_000_000, "output": 100_000, "cache_write": 0,
                                                          "cache_read": 2_000_000}}
    r = {"metrics": m}
    assert gates.dollars(r) == 9.0
    assert gates.dollars(r, {"claude-sonnet": {"input": 3, "output": 15, "cache_read": 0.3}}) == pytest.approx(3 + 1.5 + 0.6)
    assert gates.dollars(r, {"claude-opus": {"input": 5}}) == 9.0


def rec(qid, arm, model, rep, ok, tokens=1000, cost=0.1, trusted=False, fresh=None, layer=()):
    b = {"answer": "x", "cites": ["pin:PA4"], "label": "deterministic", "freshness": fresh}
    return {"run_id": f"{qid}.{arm}.{model}.r{rep}", "qid": qid, "arm": arm, "model_alias": model, "repeat": rep,
            "verdict": "correct" if ok else "wrong", "answer": b, "layer": list(layer),
            "label": {"label": "deterministic", "backed": True, "freshness": bool(fresh)},
            "metrics": {"tokens": {"input": tokens, "output": 0, "cache_write": 0, "cache_read": 0}, "cost_usd": cost,
                        "tool_calls": {"Read": 2}},
            "classes": {"wrong_trusted": trusted, "freshness_right": None}}


def canned_family() -> gates.Family:
    first = [f"q{i:02d}" for i in range(1, 31)]
    second = [f"r{i:02d}" for i in range(1, 11)]
    runs1, runs2 = [], []
    for rep in (1, 2):
        for i, q in enumerate(first, 1):
            out = q == "q30"
            runs1.append(rec(q, "A", "sonnet", rep, i <= 20, 50000, 0.2))
            runs1.append(rec(q, "A", "opus", rep, i <= 27, 50000, 0.2))
            runs1.append(rec(q, "D", "sonnet", rep, i <= 25, 40000, 0.15))
            runs1.append(rec(q, "D", "opus", rep, i <= 25, 40000, 0.15))
            for m in ("sonnet", "opus"):
                runs1.append(rec(q, "lean", m, rep, i not in (5, 6), 20000, 0.05, trusted=(m, i, rep) == ("opus", 5, 1),
                                 fresh="fresh", layer=["upper/atlas/misses.jsonl"] if out else []))
        for i, q in enumerate(second, 1):
            for arm, m in (("A", "sonnet"), ("A", "opus"), ("D", "sonnet"), ("D", "opus"), ("lean", "sonnet"), ("lean", "opus")):
                ok = not (arm == "A" and m == "sonnet" and i <= 5)
                runs2.append(rec(q, arm, m, rep, ok, 20000 if arm == "lean" else 50000, 0.05 if arm == "lean" else 0.2,
                                 fresh="fresh" if arm == "lean" else None))
    named = set(gates.SUBSETS)
    s1 = gates.Set("pl1", "zephyr", runs1, {"multi_hop": ["q29"], "outside": ["q30"], "edited": []}, frozen="D",
                   miss_logs={"lean": "misses.jsonl"}, labels={"lean": "lean profile"}, questions=first, named=named)
    s2 = gates.Set("lumen", "zephyr", runs2, {"multi_hop": [], "outside": [], "edited": []}, frozen="D",
                   labels={"lean": "lean profile"}, questions=second, named=named)
    return gates.Family([s1, s2])


def test_the_gate_report_judges_each_gate_on_its_paired_runs():
    f = canned_family()
    rows = {r.gate: r for r in gates.gate_rows(f, "lean")}
    assert {g: r.status for g, r in rows.items()} == {
        "D1": "passed", "D2": "passed", "D3": "passed", "D4 pl1": "passed", "D4 lumen": "reported", "D5": "reported",
        "D6": "red", "D7": "passed", "D8": "reported", "D10": "reported", "D11": "reported", "D12": "reported"}
    assert rows["D1"].counts == "sonnet 78, opus 78"
    assert rows["D4 pl1"].counts == "sonnet against A opus 58, opus against A opus 58"
    assert rows["D4 lumen"].counts == "sonnet against A opus 20, opus against A opus 20"
    assert rows["D5"].counts == "sonnet against A opus 2" and rows["D10"].counts == "sonnet 0, opus 0"
    assert rows["D8"].note == "miss logged in misses.jsonl: 4/4" and rows["D8"].unchecked == ""
    assert rows["D1"].values["lean"] == "sonnet 20.0k; opus 20.0k" and rows["D1"].values["A"] == "sonnet 50.0k; opus 50.0k"
    assert rows["D6"].values == {"lean": "1", "A": "0", "D": "0"}
    frozen = {r.gate: r.status for r in gates.gate_rows(f, "D")}
    assert frozen["D7"] == "red" and frozen["D8"] == "reported"
    text = gates.render([f])
    assert "## Family zephyr" in text and "- set pl1: 30 questions; multi-hop 1; outside 1; edited 0" in text
    assert "### Arm lean (lean profile) against arm A" in text and "### Arm D (frozen design) against arm A" in text
    assert "Gates: red D6; passed D1, D2, D3, D4 pl1, D7; level -; reported D4 lumen, D5, D8, D10, D11, D12." in text
    assert "| gate | status | paired runs | lean (candidate) | A (no component) | D (frozen) | bar |" in text
    assert "| D1 | passed | sonnet 78, opus 78 | sonnet 20.0k; opus 20.0k | sonnet 50.0k; opus 50.0k | sonnet 42.6k; opus 42.6k |" in text
    assert text.index("### Arm D") < text.index("### Arm lean")
    assert "| lean | opus | 80 | 76 | $0.053 | $0.050 | 20.0k | 2 | 1 |" in text


def test_a_capped_run_counts_as_wrong_and_stays_out_of_the_token_and_dollar_figures():
    f = canned_family()
    f.idx[("pl1", "q01", "lean", "opus", 1)].update(
        status="capped", cause="timeout", verdict="wrong",
        metrics={"tokens": {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0}, "cost_usd": 0.0, "tool_calls": {}})
    rows = {r.gate: r for r in gates.gate_rows(f, "lean")}
    assert rows["D1"].counts == "sonnet 78, opus 77" and rows["D2"].counts == "sonnet 78, opus 77"
    assert rows["D3"].counts == "sonnet 78, opus 78"
    assert rows["D1"].values["lean"] == "sonnet 20.0k; opus 20.0k"
    assert rows["D1"].note == "capped runs left out: lean 1, A 0, D 0"
    text = gates.render([f])
    assert "| lean | opus | 80 | 75 | $0.053 | $0.050 | 20.0k | 2 | 1 | 1 | 0 |" in text
    assert "| lean | sonnet | 80 | 76 | $0.053 | $0.050 | 20.0k | 2 | 0 | 0 | 0 |" in text


def test_a_gate_with_an_unchecked_part_is_reported_not_passed():
    f = canned_family()
    f.sets[0].miss_logs = {}
    row = next(r for r in gates.gate_rows(f, "lean") if r.gate == "D8")
    assert row.status == "reported" and "no miss log is configured for arm lean" in row.unchecked
    many = gates.Row("D8", [gates.Check("sonnet", 60, True), gates.Check("opus", 60, True)], {}, unchecked="x")
    assert many.status == "reported"
    assert gates.Row("D3", [gates.Check("sonnet", 60, False), gates.Check("opus", 10, True)], {}).status == "red"
    assert gates.Row("D3", [gates.Check("sonnet", 60, True), gates.Check("opus", 49, True)], {}).status == "reported"
    assert gates.Row("D3", [gates.Check("sonnet", 50, True), gates.Check("opus", 50, True)], {}).status == "passed"


def test_the_subsets_come_from_the_config_else_from_the_rows():
    qs = [{"id": "a", "needs": [{}, {}]}, {"id": "b", "needs": []}, {"id": "c", "fresh": "edited"}, {"id": "d"},
          {"id": "e", "fresh": "fresh"}]
    assert gates.subsets(qs) == {"multi_hop": ["a"], "outside": ["b"], "edited": ["c"]}
    assert gates.subsets(qs, dirty=True)["edited"] == ["c", "e"]
    assert gates.subsets(qs, {"outside": ["d", "zz"]})["outside"] == ["d"]


def test_a_gate_resting_on_a_derived_subset_is_reported_not_passed():
    f = canned_family()
    for s in f.sets:
        s.named = {"edited"}
    rows = {r.gate: r for r in gates.gate_rows(f, "lean")}
    assert {g: r.status for g, r in rows.items() if g in ("D1", "D3", "D4 pl1", "D5", "D8")} == {
        "D1": "reported", "D3": "reported", "D4 pl1": "reported", "D5": "reported", "D8": "reported"}
    assert rows["D1"].unchecked == rows["D3"].unchecked == ("the outside subset of pl1, lumen is derived (a need list that is "
                                                          "present and empty), not named in [subsets]")
    assert rows["D4 pl1"].unchecked == ("the outside subset of pl1 is derived (a need list that is present and empty), "
                                        "not named in [subsets]")
    assert "the multi-hop subset of pl1, lumen is derived" in rows["D5"].unchecked
    assert "- set pl1: 30 questions; multi-hop 1 (derived); outside 1 (derived); edited 0" in gates.render([f])


def test_d7_leaves_out_what_the_key_says_the_sources_do_not_answer():
    def d7(qids, unanswerable=()):
        f = canned_family()
        f.sets[0].unanswerable = set(unanswerable)
        for (_, qid, arm, _, _), r in f.idx.items():
            if qid in qids and arm == "lean":
                r["answer"], r["label"] = {"answer": "unknown", "cites": []}, {}
        return next(r for r in gates.gate_rows(f, "lean") if r.gate == "D7")

    assert d7(["q30"]).status == "red"
    left = d7(["q30"], ["q30"])
    assert left.status == "passed" and left.counts == "sonnet 78, opus 78" and "; 1 questions left out" in left.note
    assert left.values["lean"].startswith("address 156/156")
    # an "unknown" where the key holds an answer still counts
    assert d7(["q29", "q30"], ["q30"]).status == "red"


def test_only_an_unknown_key_is_unanswerable():
    rows = [{"id": "a", "type": "unknown"}, {"id": "b", "type": "none"}, {"id": "c", "type": "map"}]
    assert gates.unanswerable(rows) == {"a"}


@pytest.mark.parametrize("raw", [{"command": ["x"]}, {"surface": "1.0", "code": "main", "python": "x", "store": "y"}])
def test_the_lookups_load_at_once_unless_the_config_defers_them(raw):
    def served(**more):
        arm = arms.candidate_arm(arms.load_candidate("lean", {**raw, **more}))
        entry = json.loads(arms.candidate_mcp_config(arm.candidate, Path("/s"), Path("/f")))["mcpServers"]["embarch-atlas"]
        return entry["alwaysLoad"], arms.base_tools(arm), arms.allowed_tools(arm)

    base = list(arms.BASE_TOOLS)
    assert served() == served(always_load=True) == (True, base, [*base, "mcp__embarch-atlas"])
    assert served(always_load=False) == (False, [*base, "ToolSearch"], [*base, "ToolSearch", "mcp__embarch-atlas"])
    with pytest.raises(arms.CandidateError, match="always_load is true or false"):
        served(always_load="no")


def test_the_accuracy_and_cost_gates_leave_the_outside_rows_to_d8():
    f = canned_family()
    rows = {r.gate: r for r in gates.gate_rows(f, "lean")}
    assert rows["D1"].counts == rows["D2"].counts == rows["D3"].counts == "sonnet 78, opus 78"
    assert rows["D1"].values["D"] == "sonnet 42.6k; opus 42.6k"
    assert rows["D3"].values == {"lean": "sonnet 94.9 %; opus 94.9 %", "A": "sonnet 64.1 %; opus 94.9 %",
                                 "D": "sonnet 89.7 %; opus 89.7 %"}
    assert rows["D8"].values["lean"] == "said so 4/4" and rows["D8"].values["A"] == "said so 0/4"
    for g in ("D1", "D2", "D3", "D4"):
        assert gates.BARS[g].startswith("inside the boundary")
    assert gates.BARS["D8"].startswith("outside the boundary, the only gate that reads those rows")
    text = gates.render([f])
    assert "| D1 | passed | sonnet 78, opus 78 | sonnet 20.0k; opus 20.0k | sonnet 50.0k; opus 50.0k | sonnet 42.6k; opus 42.6k |" in text
    assert "| arm | model | judged runs | correct | $ per correct, inside the boundary |" in text
    assert "| A | sonnet | 80 | 50 | $0.312 | $0.200 | 50.0k | 2 | 0 | 0 | 0 | 0 |" in text
    assert ("D1 to D4 and the cost table's dollars per correct answer read the questions inside the boundary only: "
            "the outside subset counts in D8 alone.") in text
    readme = (REPO / "scripts" / "agenteval" / "README.md").read_text()
    assert "D1 to D4 and the cost table's dollars per correct answer read the questions inside the boundary only" in readme


JUDGE_Q = {"id": "cube-04", "kind": "circuit-purpose", "difficulty": "medium", "q": "What is the log flash for?",
           "type": "judge", "expect": {"must": ["It holds the event log"], "must_not": []},
           "truth": "The log flash holds the event log", "cites": ["pl1-main.pdf p1 [text]"], "basis": "read", "bench": None,
           "leak": "none", "needs": [{"fact": "the flash holds the event log", "source": "pl1-main.pdf p1", "plane": "board"}],
           "split": "confirm"}


def judgement(verdict: str) -> dict:
    return {"verdict": verdict, "must": [verdict == "correct"], "must_not": [], "quotes_ok": [True]}


def test_the_second_look_wins_a_disagreement_in_the_report_the_gates_and_the_cost_tables(tmp_path, monkeypatch, capsys):
    t = make_cube(tmp_path)
    t["golden"].write_text(t["golden"].read_text() + json.dumps(JUDGE_Q) + "\n")
    cfgp = write_config(t, arms=("A", "lean"), extra=candidate_toml(t))
    said = block({"answer": "It holds the event log"})
    plan = stub_plan(t, {"A": lambda qid: {"answer": RIGHT[qid]}, "lean": lambda qid: {"answer": RIGHT[qid], "tools": [LOOKUP]}},
                     markers={"lean": "# Candidate map"})
    data = json.loads(plan.read_text())
    data["by_q"][answer.question_text(JUDGE_Q)] = {"A": {"answer": said}, "lean": {"answer": said, "tools": [LOOKUP]}}
    plan.write_text(json.dumps(data))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan))
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    with (t["results"] / "judged.jsonl").open("w") as f:
        for rid, first, second in (("cube-04.A.sonnet.r1", "correct", "wrong"), ("cube-04.lean.sonnet.r1", "wrong", "correct")):
            f.write(json.dumps({"run_id": rid, "model": "sonnet", "judgement": judgement(first)}) + "\n")
            f.write(json.dumps({"run_id": rid, "model": "opus", "judgement": judgement(second)}) + "\n")
    capsys.readouterr()
    assert agent_eval.main(["grade", "--config", str(cfgp)]) == 0
    out = capsys.readouterr().out
    assert "verdicts taken from the second look by opus: 2 (cube-04.A.sonnet.r1, cube-04.lean.sonnet.r1)" in out
    assert agent_eval.main(["report", "--config", str(cfgp)]) == 0
    text = capsys.readouterr().out
    assert "| cube-04.A.sonnet.r1 | cube-04 | correct | wrong | wrong (second look, opus) |" in text
    assert "| cube-04.lean.sonnet.r1 | cube-04 | wrong | correct | correct (second look, opus) |" in text
    assert "| cube-04.A.sonnet.r1 | wrong (second look, opus) | sealed |" in text
    assert "| A | sonnet | 4 | 4 | 3 |" in text and "| lean | sonnet | 4 | 4 | 4 |" in text
    assert JUDGE_Q["q"] not in text and JUDGE_Q["truth"] not in text
    assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
    text = capsys.readouterr().out
    assert ("Judge verdicts: where the second look and the first judge disagree, every gate and table here uses the "
            "second look's verdict; 2 final runs here take it: cube-04.A.sonnet.r1, cube-04.lean.sonnet.r1.") in text
    assert "| A | sonnet | 4 | 3 |" in text and "| lean | sonnet | 4 | 4 |" in text
    assert JUDGE_Q["q"] not in text


ROW = ["mcp__embarch-atlas__pin", {"name": "PA4"}, "pin:PA4 | net:LOG_FLASH_NCS, not PB7: holds the boot image | - | deterministic | fresh"]


@pytest.mark.parametrize("shown", [False, True])
def test_the_second_look_takes_every_judged_run_wrong_under_a_trusted_label(tmp_path, monkeypatch, capsys, shown):
    picked = shown
    t = make_cube(tmp_path)
    t["golden"].write_text(t["golden"].read_text() + json.dumps(JUDGE_Q) + "\n")
    cfgp = write_config(t, arms=("A", "lean"), extra=candidate_toml(t))
    plan = stub_plan(t, {"A": lambda qid: {"answer": RIGHT[qid]}, "lean": lambda qid: {"answer": RIGHT[qid]}},
                     markers={"lean": "# Candidate map"})
    data = json.loads(plan.read_text())
    data["by_q"][answer.question_text(JUDGE_Q)] = {
        "A": {"answer": block({"answer": "It holds the event log"})},
        "lean": {"answer": block({"answer": "It holds the boot image", "cites": ["pin:PA4"]}, label="deterministic"),
                 "tools": [ROW if shown else LOOKUP]}}
    plan.write_text(json.dumps(data))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan))
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    with (t["results"] / "judged.jsonl").open("w") as f:
        for rid, verdict in (("cube-04.A.sonnet.r1", "correct"), ("cube-04.lean.sonnet.r1", "wrong")):
            f.write(json.dumps({"run_id": rid, "model": "sonnet", "judgement": judgement(verdict)}) + "\n")
    capsys.readouterr()
    assert agent_eval.main(["grade", "--config", str(cfgp), "--second-look"]) == 0
    out = capsys.readouterr().out
    looked = {d["run_id"] for d in map(json.loads, (t["results"] / "judged.jsonl").read_text().splitlines()) if d["model"] == "opus"}
    assert "cube-04.A.sonnet.r1" in looked and ("cube-04.lean.sonnet.r1" in looked) is picked
    assert f"second look: {1 + picked} runs picked, {int(picked)} of them wrong under a trusted label" in out


def test_the_gates_command_reads_every_config_and_groups_by_family(tmp_path, monkeypatch, capsys):
    t = make_cube(tmp_path)
    cfgp = write_config(t, arms=("A", "lean"), extra=candidate_toml(t))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(
        t, {"A": lambda qid: {"answer": RIGHT[qid]}, "lean": lambda qid: {"answer": RIGHT[qid], "tools": [LOOKUP]}},
        markers={"lean": "# Candidate map"})))
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    capsys.readouterr()
    assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
    text = capsys.readouterr().out
    assert "## Family stm32cube" in text
    assert "- set pl1-cube: 3 questions; multi-hop 0 (derived); outside 1 (derived); edited 0" in text
    assert "### Arm lean (lean profile) against arm A" in text and "Frozen design: none in this run." in text
    assert "Gates: red -; passed -; level -; reported D1, D2, D3, D4 pl1-cube, D5, D6, D7, D8, D10, D11, D12." in text
    assert "| D3 | reported | sonnet 2, opus 0 |" in text
    for q in QUESTIONS:
        assert q["q"] not in text
    assert agent_eval.main(["gates", "--config", str(cfgp), "--splits", "tune"]) == 0
    assert "- set pl1-cube: 1 questions; multi-hop 0 (derived); outside 0 (derived); edited 0" in capsys.readouterr().out


@pytest.mark.parametrize("said, tool, computed", [
    ("llm-unverified", ROW, "deterministic"), ("deterministic", LOOKUP, "llm-unverified"), ("deterministic", None, None)])
def test_d6_counts_on_the_label_computed_from_the_stream_never_the_one_the_agent_wrote(tmp_path, monkeypatch, capsys, said, tool,
                                                                                       computed):
    t = make_cube(tmp_path)
    cfgp = write_config(t, arms=("A", "lean"), extra=candidate_toml(t))
    wrong = block({"answer": "PB7", "items": ["PB7"], "cites": ["pin:PA4"]}, label=said)
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(
        t, {"A": lambda qid: {"answer": RIGHT[qid]},
            "lean": lambda qid: {"answer": wrong, "tools": [tool] if tool else []} if qid == "cube-01" else {"answer": RIGHT[qid]}},
        markers={"lean": "# Candidate map"})))
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    r = finals(t["results"])["cube-01.lean.sonnet.r1"]
    counted = int(computed == "deterministic")
    assert (r["verdict"], r["label"]["label"], r["classes"]["wrong_trusted"]) == ("wrong", computed, bool(counted))
    capsys.readouterr()
    assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
    text = capsys.readouterr().out
    assert f"| D6 | reported | sonnet 3, opus 0 | {counted} | 0 | no wrong answer under a trusted label," in text
    if counted:
        assert "| the atlas misleads | pl1-cube | cube-01 | lean profile | 1 | A 1/1, lean profile 0/1 |" in text
        assert "address 1/2, provenance 1/2, freshness 1/2" in text and f"pin 0.33, {len(ROW[2])} B" in text
    assert agent_eval.main(["report", "--config", str(cfgp)]) == 0
    text = capsys.readouterr().out
    assert f"| lean | sonnet | 3 | 3 | 2 | 66.7 | 1 | 1 | {counted} |" in text
    assert "| A | sonnet | 3 | 3 | 3 | 100.0 | 0 | 0 | 0 |" in text


overlay_ok, _ = S.overlay_works(Path("/tmp"))


@pytest.mark.skipif(not overlay_ok, reason="no overlay in a user namespace here")
def test_the_probe_checks_a_sample_and_a_candidate_in_the_overlay(monkeypatch):
    base = Path.home() / ".cache"
    base.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="agenteval-harness-", dir=base))
    try:
        t = make_cube(root)
        cfgp = write_config(t, arms=("A", "lean"), extra=candidate_toml(t), sandbox="overlay")
        code, text = runner.probe(make_runner(runner.load_config(cfgp)))
        assert code == 0, text
        assert "ok   the build outputs are in place: STM32CubeIDE/Debug, build-pinned/pl1.map" in text
        assert "ok   the candidate's server lists its toolset profile through the proxy" in text
        assert "ok   atlas folder present" in text and "ok   atlas folder absent" in text
    finally:
        S.remove(root)


def writer_toml(t: dict, db: Path) -> str:
    return ("[candidates.writer]\nlabel = \"writes at start\"\n"
            f"command = {toml_list([sys.executable, FAKE_MCP, '--store', '{store}', '--fw', '{fw}', '--db', db])}\n"
            f"store = \"{t['store']}\"\ntools = [\"pin\"]\n")


@pytest.mark.skipif(not overlay_ok, reason="no overlay in a user namespace here")
def test_every_folder_a_candidate_is_given_is_untouched_by_its_listing_and_its_run(tmp_path, monkeypatch):
    t = make_cube(tmp_path)
    db = tmp_path / "facts-db"
    db.mkdir()
    monkeypatch.setenv("FAKE_MCP_TOUCH", "1")
    cfgp = write_config(t, arms=("writer",), extra=writer_toml(t, db), sandbox="overlay")
    text = make_runner(runner.load_config(cfgp)).dry_run(check_flags=False)
    untouched = lambda: [d for d in (db, t["store"], t["fw"]) if (d / "touched-by-server").exists()]
    assert untouched() == []
    assert "arm writer (writes at start) x sonnet: ready" in text and "offered: 1 of 3 tools (pin)" in text, text
    shielded = next(line for line in text.splitlines() if "read-only for the candidate's server: " in line)
    assert str(db) in shielded.split(": ", 1)[1].split(", ")
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(t, {"*": lambda qid: {"answer": RIGHT[qid]}})))
    try:
        assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge", "--splits", "tune"]) == 0
        assert finals(t["results"])["cube-01.writer.sonnet.r1"]["status"] == "valid"
        assert untouched() == []
    finally:
        S.remove(t["results"])


@pytest.mark.skipif(not overlay_ok, reason="no overlay in a user namespace here")
def test_listing_a_frozen_atlas_servers_tools_leaves_its_real_folder_untouched(tmp_path):
    src, atlas_dir = tmp_path / "src" / "embarch_atlas", tmp_path / "atlas"
    src.mkdir(parents=True)
    atlas_dir.mkdir()
    (src / "__init__.py").write_text("")
    (src / "mcp_server.py").write_text(
        "from pathlib import Path\n"
        "class Tool:\n"
        "    def __init__(self, name):\n"
        "        self.name = name\n"
        "class Server:\n"
        "    async def list_tools(self):\n"
        "        return [Tool('pin_trace'), Tool('about')]\n"
        "def build_server(atlas_dir, atlas, live=None):\n"
        "    (Path(atlas_dir) / 'current.json').write_text('{}')\n"
        "    return Server()\n")
    src_ = arms.Source(atlas_dir, "app@0123456789ab", Path(sys.executable), src.parent, tmp_path / "SKILL.md")
    assert arms._list_tools(src_) == (["about", "pin_trace"], None)
    assert not (atlas_dir / "current.json").exists()


@pytest.mark.skipif(not overlay_ok, reason="no overlay in a user namespace here")
def test_a_read_of_a_hidden_folder_keeps_the_run_valid_and_is_counted_apart(monkeypatch, capsys):
    base = Path.home() / ".cache"
    base.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="agenteval-hidden-", dir=base))
    try:
        t = make_cube(root)
        outside = root / "notes.txt"
        outside.write_text("not in the view\n")
        cfgp = write_config(t, sandbox="overlay")
        specs = {"cube-01": {"answer": RIGHT["cube-01"], "read": str(t["golden"])},
                 "cube-02": {"answer": RIGHT["cube-02"], "read": str(outside)},
                 "cube-03": {"answer": RIGHT["cube-03"]}}
        monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(t, {"A": lambda qid: specs[qid]})))
        assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
        f = finals(t["results"])
        hid = f["cube-01.A.sonnet.r1"]
        assert (hid["status"], hid["verdict"], hid["escapes"], hid["hidden_reads"]) == ("valid", "correct", [], [str(t["golden"])])
        out = f["cube-02.A.sonnet.r1"]
        assert (out["status"], out["cause"], out["escapes"], out["hidden_reads"]) == ("invalid", "escaped", [str(outside)], [])
        capsys.readouterr()
        assert agent_eval.main(["report", "--config", str(cfgp)]) == 0
        rows = [l for l in capsys.readouterr().out.splitlines() if l.startswith("| A | sonnet | 3 |")]
        assert len(rows) == 1 and rows[0].split(" | ")[-2:] == ["1", "0 |"]
        assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
        text = capsys.readouterr().out
        assert "| runs that read a hidden folder |" in text.split("### Cost and effort, every arm", 1)[1].splitlines()[2]
        assert [l for l in text.splitlines() if l.startswith("| A | sonnet | 2 |")][0].endswith(" | 1 | 0 |")
    finally:
        S.remove(root)


def test_the_placed_build_files_name_the_views_repository_not_the_atlas_worktree(tmp_path):
    t = make_cube(tmp_path)
    fw = t["fw"]
    work = fw / "embarch" / "atlas" / ".work"
    build = work / "build-core-0123456789ab-0badcafe"
    (build / "zephyr").mkdir(parents=True)
    wt = f"{work}/0123456789ab/{fw.name}"
    cc = [{"directory": str(build), "file": f"{wt}/Core/Src/gpio.c",
           "command": f"gcc -I{build}/zephyr/include/generated -I{wt}/Core/Inc -c {wt}/Core/Src/gpio.c"}]
    (build / "compile_commands.json").write_text(json.dumps(cc))
    (build / "build_info.yml").write_text(f"cmake:\n  application:\n    source-dir: '{wt}'\n")
    (build / "zephyr" / "zephyr.elf").write_bytes(b"\x7fELF\0" + wt.encode())
    cfgp = write_config(t, build=f'[[sample.build]]\nsrc = "{build}"\nas = "build-pinned"\n')
    r = make_runner(runner.load_config(cfgp))
    tpl = r.template(r.context("A"))
    placed = json.loads((tpl / "repo" / "build-pinned" / "compile_commands.json").read_text())[0]
    assert placed == {"directory": f"{fw}/build-pinned", "file": f"{fw}/Core/Src/gpio.c",
                      "command": f"gcc -I{fw}/build-pinned/zephyr/include/generated -I{fw}/Core/Inc -c {fw}/Core/Src/gpio.c"}
    assert (tpl / "repo" / "build-pinned" / "build_info.yml").read_text() == f"cmake:\n  application:\n    source-dir: '{fw}'\n"
    assert (tpl / "repo" / "build-pinned" / "zephyr" / "zephyr.elf").read_bytes() == b"\x7fELF\0" + wt.encode()
    assert json.loads((build / "compile_commands.json").read_text()) == cc
    stamp = json.loads((tpl / "template.json").read_text())
    assert stamp["rewrite"] == S.PATH_REWRITE and set(stamp["rewritten"]) == {"build-pinned/compile_commands.json", "build-pinned/build_info.yml"}
    assert stamp["rewritten"]["build-pinned/build_info.yml"] == [
        hashlib.sha256(f.read_bytes()).hexdigest() for f in (build / "build_info.yml", tpl / "repo" / "build-pinned" / "build_info.yml")]
    (tpl / "template.json").write_text(json.dumps({k: v for k, v in stamp.items() if k not in ("rewrite", "rewritten")}))
    (tpl / "repo" / "marker").write_text("x")
    again = make_runner(runner.load_config(cfgp))
    assert not (again.template(again.context("A")) / "repo" / "marker").exists()


def test_every_arm_is_asked_for_its_freshness_once(tmp_path):
    section = (answer.PROMPTS / "freshness.md").read_text().rstrip("\n")
    t = make_cube(tmp_path / "cube")
    for extra in ([], ["freshness.md"]):
        r = make_runner(runner.load_config(write_config(t, arms=("A", "lean"), extra=candidate_toml(t), prompt_extra=extra)))
        for arm in ("A", "lean"):
            assert r.context(arm).system.count(section) == 1, (arm, extra)
        assert r.context("lean").system.endswith("# Candidate map\n\nAsk the store first.")
    p = make_project(tmp_path / "pl1")
    (p["eval"] / "golden.jsonl").write_text((REPO / "tests" / "fixtures" / "pl1" / "golden.jsonl").read_text())
    r = make_runner(runner.load_config(pl1_config(p, p["pinned"], tmp_path / "results", arms_=("A", "B", "D"))))
    for arm in ("A", "B", "D"):
        assert r.context(arm).system.count(section) == 1, arm


def test_the_gate_report_prints_the_run_to_run_spread():
    text = gates.render([canned_family()])
    assert "### Run-to-run spread, every arm" in text
    assert "| lean | opus | r1 95.0 %, r2 95.0 % | 0.0 | r1 $0.053, r2 $0.053 |" in text


def test_the_example_config_names_only_keys_the_loader_reads():
    import tomllib
    from agenteval import sample as smp
    raw = tomllib.loads((REPO / "scripts" / "agenteval" / "sample.example.toml").read_text())
    assert set(raw["sample"]) <= smp.KEYS and all(set(b) <= smp.BUILD_KEYS for b in raw["sample"]["build"])
    assert {n: arms.load_candidate(n, c).tools for n, c in raw["candidates"].items()} == {
        "one": list(arms.SIX), "lean": ["about", "trace", "pin", "part"]}
    assert set(raw["subsets"]) <= set(runner.SUBSET_KEYS) and set(raw["eval"]["splits"]) <= set(golden.SPLITS)
    assert "D" not in raw["eval"]["arms"] and raw["eval"]["baseline"] == "A"


def test_an_address_is_a_known_kind_and_an_id_not_a_file_and_line():
    hit = lambda c: gates.cites_address({"answer": {"cites": [c]}})
    assert hit("pin:PA4") and hit("part:main:U5") and hit("periph:SPI1, then net:LOG_FLASH_NCS")
    assert not hit("main.c:42") and not hit("pl1.ioc line 3") and not hit("https://example.invalid/x") and not hit("p7")


def contract_repo(tmp_path, text):
    from agenteval_project import git
    repo = tmp_path / "atlas-src"
    p = repo / gates.CONTRACT_PATH
    p.parent.mkdir(parents=True)
    p.write_text(text)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "contract")
    return repo, git(repo, "rev-parse", "HEAD").strip()


LAMP_CONTRACT = ('version = "9.1.0"\n\n[kinds.lamp]\nplane = "board"\naddress = "lamp:{n}:{n}"\n\n'
                 '[kinds.pin]\nplane = "silicon"\naddress = "pin:{n}:{n}"\n')


def test_d7_reads_the_fact_store_kinds_from_the_contract_at_its_pinned_commit(tmp_path):
    import hashlib
    repo, sha = contract_repo(tmp_path, LAMP_CONTRACT)
    c = gates.read_contract(repo, sha)
    assert c.problem is None and c.kinds == ("lamp", "pin") and c.version == "9.1.0"
    assert c.sha256 == hashlib.sha256(LAMP_CONTRACT.encode()).hexdigest()
    kinds = gates.address_kinds(c)
    assert kinds[:len(gates.FROZEN_KINDS)] == gates.FROZEN_KINDS and kinds[len(gates.FROZEN_KINDS):] == ("lamp",)
    rx = gates.address_pattern(kinds)
    assert rx.search("lamp:pl1:L3") and rx.search("dt:spi1") and rx.search("see pin:PA4")
    assert not rx.search("main.c:42") and not rx.search("lampshade:x") and not rx.search("a.lamp:L3")
    line = gates.kinds_line(c)
    assert "`engineer-confirmed`" in line and "the frozen design's 30 and the 2 of the fact store's contract 9.1.0" in line
    assert f"at {sha[:12]}, sha256 {c.sha256[:16]}), 1 of them new: 31 in all." in line


def test_an_unread_or_odd_contract_leaves_the_frozen_kinds_and_says_why(tmp_path, monkeypatch):
    repo, sha = contract_repo(tmp_path, LAMP_CONTRACT)
    gone = gates.read_contract(repo, "0" * 40)
    assert gone.kinds == () and gone.problem.startswith(f"git could not read {gates.CONTRACT_PATH} at 000000000000")
    assert gates.address_kinds(gone) == gates.FROZEN_KINDS
    odd_repo, odd = contract_repo(tmp_path / "odd", '[kinds.lamp]\naddress = "light:{n}"\n')
    assert gates.read_contract(odd_repo, odd).problem.endswith("whose address does not start with their name: lamp")
    bare_repo, bare = contract_repo(tmp_path / "bare", 'version = "1"\n')
    assert gates.read_contract(bare_repo, bare).problem.endswith("has no [kinds] table")
    monkeypatch.setattr(gates, "CONTRACT", gone)
    f = canned_family()
    f.idx = {k: dict(r, label=dict(r["label"], freshness=True)) for k, r in f.idx.items()}
    rows = {r.gate: r for r in gates.gate_rows(f, "lean")}
    assert rows["D7"].status == "reported" and "the fact store's address kinds are unread (git could not read" in rows["D7"].unchecked
    assert "the fact store's contract could not be read (git could not read" in gates.render([canned_family()])


def test_the_harness_pins_the_signed_contract_and_d7_takes_its_kinds():
    hit = lambda c: gates.cites_address({"answer": {"cites": [c]}})
    assert gates.CONTRACT.problem is None and gates.CONTRACT.commit == gates.CONTRACT_COMMIT
    assert {"prop", "limit", "use", "node", "treg", "regop"} <= set(gates.ADDRESS_KINDS)
    assert set(gates.FROZEN_KINDS) <= set(gates.ADDRESS_KINDS) and len(set(gates.ADDRESS_KINDS)) == len(gates.ADDRESS_KINDS)
    assert hit("prop:pl1:/soc/spi1:cs-gpios") and hit("limit:lamp-driver:vin#max") and hit("use:pl1:pin:PA4#function")
    assert not hit("lamp:pl1:L3")


def test_a_server_that_dies_is_refused_with_its_last_words(tmp_path):
    dead = arms.load_candidate("dead", {"command": [sys.executable, "-c", "import sys; sys.stderr.write('no store here\\n')"]})
    with pytest.raises(arms.CandidateError) as e:
        arms.list_server(arms.candidate_argv(dead, None, tmp_path), timeout=20)
    assert "the server closed its output" in str(e.value) and "no store here" in str(e.value)


def test_full_model_ids_are_asked_for_checked_against_the_served_id_and_gated(tmp_path, monkeypatch, capsys):
    t = make_cube(tmp_path)
    ids = '[models]\nsonnet = "claude-sonnet-5-5"\nopus = "claude-opus-5-5"\n'
    cfgp = write_config(t, extra=ids)
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(t, {"A": lambda qid: {"answer": RIGHT[qid]}})))
    cfg = runner.load_config(cfgp)
    assert cfg.model_ids == {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
    assert runner.agent_env(cfg)["DISABLE_AUTOUPDATER"] == "1"
    r = make_runner(cfg)
    argv = r.argv(r.context("A"), "sonnet", t["fw"])
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-5"
    assert "arm A (documents) x sonnet (claude-sonnet-5-5): ready" in r.dry_run()
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    f = finals(t["results"])
    assert {(x["status"], x["model_id"], x["metrics"]["model"]) for x in f.values()} == {("valid", "claude-sonnet-5-5", "claude-sonnet-5-5")}
    capsys.readouterr()
    assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
    text = capsys.readouterr().out
    assert "Served model ids: sonnet claude-sonnet-5-5. CLI version: 0.0.1." in text
    S.remove(t["results"])
    monkeypatch.setenv("STUB_SERVED", "claude-haiku-5-5")
    assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
    f = finals(t["results"])
    assert {(x["status"], x["cause"], x["verdict"]) for x in f.values()} == {("invalid", "model", "invalid")}
    assert "served claude-haiku-5-5, asked claude-sonnet-5-5" in f["cube-01.A.sonnet.r1"]["detail"]
    monkeypatch.delenv("STUB_SERVED")
    S.remove(t["results"])
    full = write_config(t, models=["claude-sonnet-5-5"])
    assert agent_eval.main(["run", "--config", str(full), "--no-judge"]) == 0
    capsys.readouterr()
    assert agent_eval.main(["gates", "--config", str(full)]) == 0
    assert "| A | sonnet | 3 | 3 | $0.100 |" in capsys.readouterr().out
    lacking = make_runner(runner.load_config(write_config(t, extra='[models]\nopus = "claude-opus-5-5"\n')))
    assert lacking.problems(check_flags=False) == ["model sonnet has no full model id in [models]"]
    relative = make_runner(runner.load_config(write_config(t, claude="claude")))
    assert relative.problems() == ["claude is claude; it must be an absolute path to one CLI version"]


def test_every_claude_the_harness_starts_runs_on_the_configured_login(tmp_path, monkeypatch):
    import argparse
    t = make_cube(tmp_path)
    login, log = tmp_path / "login", tmp_path / "env.log"
    login.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "the-session-login"))
    monkeypatch.setenv("STUB_ENV_LOG", str(log))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(t, {"A": lambda qid: {"answer": RIGHT[qid]}})))
    cfgp = write_config(t, config_dir=str(login))
    assert agent_eval.main(["run", "--config", str(cfgp)]) == 0
    r = agent_eval.make_runner(argparse.Namespace(config=str(cfgp)), judging=True)
    assert r.judge_caller("the answer", "judge it", "sonnet")[0] == json.dumps({"must": [], "must_not": []})
    seen = log.read_text().splitlines()
    assert sorted({line.split()[0] for line in seen}) == ["help", "judge", "run", "version"]
    assert {line.split(" ", 1)[1] for line in seen} == {f"{login} 1"}, seen


def test_a_linked_build_entry_is_placed_as_a_link_and_the_read_only_roots_are_named(tmp_path):
    t = make_cube(tmp_path)
    fw, sdk = t["fw"], tmp_path / "vendor-sdk"
    (sdk / "inc").mkdir(parents=True)
    wt = f"{fw}/embarch/atlas/.work/0123456789ab/{fw.name}"
    (sdk / "inc" / "board.h").write_text(f"#include \"{wt}/Core/Inc/main.h\"\n")
    before = (sdk / "inc" / "board.h").read_text()
    (fw / "sdk").symlink_to(sdk)
    (fw / "Core" / "inc").symlink_to("Src")
    build = '[[sample.build]]\nsrc = "sdk"\n\n[[sample.build]]\nsrc = "Core/inc"\n'
    cfgp = write_config(t, build=build, sample=f'ro = ["{sdk}"]')
    r = make_runner(runner.load_config(cfgp))
    assert r.problems(check_flags=False) == []
    repo = r.template(r.context("A")) / "repo"
    assert (repo / "sdk").is_symlink() and os.readlink(repo / "sdk") == str(sdk)
    assert (repo / "Core" / "inc").is_symlink() and os.readlink(repo / "Core" / "inc") == "Src"
    assert (repo / "Core" / "inc" / "gpio.c").read_text() == GPIO_C
    assert (sdk / "inc" / "board.h").read_text() == before
    system = r.context("A").system
    assert f"at these absolute paths: `{sdk}`." in system and "`sdk/`" in system


def object_files(repo: Path) -> list[str]:
    root = repo / ".git" / "objects"
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_a_partial_clones_template_holds_its_cone_from_local_objects_only(tmp_path):
    import shutil
    from agenteval_project import git
    t = make_cube(tmp_path)
    up = t["fw"]
    (up / "Other").mkdir()
    (up / "Other" / "big.c").write_text("int big;\n")
    git(up, "add", "Other/big.c")
    git(up, "commit", "-q", "-m", "other")
    git(up, "config", "uploadpack.allowfilter", "true")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--filter=blob:none", "--depth", "1", "--no-checkout", f"file://{up}", str(clone))
    git(clone, "sparse-checkout", "set", "--cone", "Core")
    git(clone, "checkout", "-q", "main")
    for rel in ("STM32CubeIDE", "embarch"):
        shutil.copytree(up / rel, clone / rel)
    shutil.move(up, tmp_path / "upstream-gone")
    before = object_files(clone)
    cfgp = write_config(dict(t, fw=clone))
    r = make_runner(runner.load_config(cfgp))
    assert r.problems(check_flags=False) == []
    tpl = r.template(r.context("A"))
    repo = tpl / "repo"
    assert (repo / "Core" / "Src" / "gpio.c").read_text() == GPIO_C and (repo / "pl1.ioc").read_text() == IOC
    assert not (repo / "Other").exists() and (repo / "STM32CubeIDE" / "Debug" / "pl1.map").read_text() == MAP
    head = git(clone, "rev-parse", "HEAD").strip()
    assert (repo / ".git" / "HEAD").read_text().strip() == head and (repo / ".git" / "shallow").read_text().strip() == head
    assert json.loads((tpl / "template.json").read_text())["local"]["cone"] == ["Core"]
    assert git(repo, "status", "--porcelain", "--untracked-files=no") == ""
    with (clone / ".git" / "info" / "sparse-checkout").open("a") as f:
        f.write("/Other/\n")
    later = make_runner(runner.load_config(write_config(dict(t, fw=clone, results=tmp_path / "results-2"))))
    probs = later.problems(check_flags=False)
    assert len(probs) == 1 and "lacks 1 object(s) the template needs" in probs[0] and "(first: Other/big.c)" in probs[0]
    assert "Fix: make the clone hold them once" in probs[0]
    with pytest.raises(S.SandboxError, match="lacks 1 object"):
        later.template(later.context("A"))
    assert object_files(clone) == before


@pytest.mark.skipif(not overlay_ok, reason="no overlay in a user namespace here")
def test_a_lookup_outside_the_view_keeps_the_run_valid_and_a_read_does_not(monkeypatch, capsys):
    base = Path.home() / ".cache"
    base.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="agenteval-lookup-", dir=base))
    try:
        t = make_cube(root)
        objdump = root / "sdk" / "bin" / "objdump"
        objdump.parent.mkdir(parents=True)
        objdump.write_text("#!/bin/sh\n")
        objdump.chmod(0o755)
        notes = root / "notes.txt"
        notes.write_text("not in the view\n")
        cfgp = write_config(t, sandbox="overlay")
        looks = [["Bash", {"command": "ls / && find / -name objdump -type f 2>/dev/null | head"}, "/"],
                 ["Bash", {"command": f"OD=$(ls {objdump} 2>/dev/null); $OD -h STM32CubeIDE/Debug/pl1.elf"}, "x"]]
        specs = {"cube-01": {"answer": RIGHT["cube-01"], "tools": looks},
                 "cube-02": {"answer": RIGHT["cube-02"], "tools": [["Bash", {"command": f"ls {root} && cat {notes}"}, "x"]]},
                 "cube-03": {"answer": RIGHT["cube-03"], "tools": [["Grep", {"pattern": "flash", "path": str(root)}, "x"]]}}
        monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(stub_plan(t, {"A": lambda qid: specs[qid]})))
        assert agent_eval.main(["run", "--config", str(cfgp), "--no-judge"]) == 0
        recs = runner.read_runs(t["results"] / "runs.jsonl")
        f = finals(t["results"])
        ok = f["cube-01.A.sonnet.r1"]
        assert (ok["status"], ok["verdict"], ok["attempt"], ok["escapes"], ok["lookups"]) == (
            "valid", "correct", 1, [], ["/", str(objdump)])
        read = f["cube-02.A.sonnet.r1"]
        assert (read["status"], read["cause"], read["attempt"], read["escapes"], read["lookups"]) == (
            "invalid", "escaped", 2, [str(notes)], [str(root)])
        grep = f["cube-03.A.sonnet.r1"]
        assert (grep["status"], grep["cause"], grep["escapes"], grep["lookups"]) == ("invalid", "escaped", [str(root)], [])
        assert {r["escape_rule"] for r in recs} == {S.ESCAPE_RULE} and len(recs) == 5
        capsys.readouterr()
        assert agent_eval.main(["report", "--config", str(cfgp)]) == 0
        text = capsys.readouterr().out
        assert "| read a hidden folder | looked up outside the view |" in text
        rows = [l for l in text.splitlines() if l.startswith("| A | sonnet | 3 |")]
        assert len(rows) == 1 and rows[0].split(" | ")[-2:] == ["0", "2 |"]
        assert "## Attempts read under the lookup rule\n\nnone" in text
        assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
        text = capsys.readouterr().out
        head = text.split("### Cost and effort, every arm", 1)[1].splitlines()[2]
        assert head.endswith("| runs that read a hidden folder | runs that looked up a path outside the view |")
        assert [l for l in text.splitlines() if l.startswith("| A | sonnet | 1 |")][0].endswith(" | 0 | 1 |")
        assert "0 final runs here were reclassified when read" in text
    finally:
        S.remove(root)


def old_form(rec: dict, **kw) -> dict:
    out = {k: v for k, v in rec.items() if k not in ("lookups", "escape_rule")}
    out.update(kw)
    return out


def stored_stream(results: Path, rid: str, attempt: int, cwd: Path, calls: list, answer_block: dict) -> None:
    from agenteval_streams import answer_text, res, use
    d = results / "runs" / rid / f"a{attempt}"
    d.mkdir(parents=True)
    events = [dict(init(), cwd=str(cwd))]
    for n, (name, inp) in enumerate(calls, 1):
        events += [use(f"t{n}", name, inp), res(f"t{n}", "x")]
    text = answer_text(answer_block)
    events.append(result(text))
    (d / "stream.jsonl").write_text("\n".join(lines(events)) + "\n")
    (d / "stderr.txt").write_text("")


def test_stored_runs_from_before_the_lookup_rule_are_read_under_it(tmp_path, monkeypatch, capsys):
    from agenteval import report
    monkeypatch.setenv("HOME", str(tmp_path))
    t = make_cube(tmp_path)
    objdump = tmp_path / "sdk" / "bin" / "objdump"
    objdump.parent.mkdir(parents=True)
    objdump.write_text("#!/bin/sh\n")
    objdump.chmod(0o755)
    notes = tmp_path / "notes.txt"
    notes.write_text("not in the view\n")
    cfgp = write_config(t)
    cfg = runner.load_config(cfgp)
    r = make_runner(cfg)
    ctx = r.context("A")
    state = r.state()
    results = t["results"]
    gs = golden.load(t["golden"])
    qby = gs.by_id()
    base = {"arm": "A", "model_alias": "sonnet", "model_id": "sonnet", "repeat": 1, "exit": 0, "detail": "",
            "golden_sha256": gs.sha256, "answer_mode": "fence", "system_sha256": runner.system_sha(ctx.system),
            "harness_commit": state["harness_commit"], "cli_version": state["cli_version"], "atlas_src_commit": None,
            "sandbox": "overlay", "final_text": "", "hidden_reads": [], "layer": [], "preload": None, "judge": None,
            "metrics": {"model": "claude-sonnet-5-5", "tool_calls": {"Bash": 1}, "cost_usd": 0.1, "init_tools": ["Read", "Grep", "Glob", "Bash"]},
            "classes": {}}
    plan = [
        ("cube-01", 1, [("Bash", {"command": "ls / && cd ~"})], {"status": "invalid", "cause": "escaped", "final": False,
                                                                 "verdict": "invalid", "escapes": ["/", str(tmp_path)]}),
        ("cube-01", 2, [], {"status": "valid", "cause": None, "final": True, "verdict": "correct", "escapes": []}),
        ("cube-02", 1, [("Bash", {"command": f"ls / && cat {notes}"})], {"status": "invalid", "cause": "escaped", "final": False,
                                                                          "verdict": "invalid", "escapes": ["/", str(notes)]}),
        ("cube-02", 2, [("Read", {"file_path": str(notes)})], {"status": "invalid", "cause": "escaped", "final": True,
                                                               "verdict": "invalid", "escapes": [str(notes)]}),
        ("cube-03", 1, [("Bash", {"command": "find / -name objdump"})], {"status": "invalid", "cause": "escaped", "final": False,
                                                                         "verdict": "invalid", "escapes": ["/"]}),
        ("cube-03", 2, [("Bash", {"command": f"{objdump} -h STM32CubeIDE/Debug/pl1.elf"})],
         {"status": "invalid", "cause": "escaped", "final": True, "verdict": "invalid", "escapes": [str(objdump)]}),
    ]
    recs = []
    for qid, attempt, calls, fields in plan:
        rid = runner.run_id(qid, "A", "sonnet", 1)
        q = qby[qid]
        stored_stream(results, rid, attempt, t["fw"], calls, RIGHT[qid])
        rec = dict(base, run_id=rid, qid=qid, attempt=attempt, prompt_sha256=runner.prompt_sha(answer.question_text(q)),
                   kind=q["kind"], difficulty=q["difficulty"], leak=q["leak"], type=q["type"], answer=RIGHT[qid],
                   reason="stored", **fields)
        recs.append(old_form(rec))
    if True:
        stored = "".join(json.dumps(x) + "\n" for x in recs)
        (results / "runs.jsonl").write_text(stored)
        got = runner.stored_runs(cfg)
        by = {(x["qid"], x["attempt"]): x for x in got}
        assert (by["cube-01", 1]["status"], by["cube-01", 1]["final"], by["cube-01", 1]["lookups"], by["cube-01", 1]["verdict"]) == (
            "valid", True, ["/", str(tmp_path)], None)
        assert by["cube-01", 1]["reclassified"]["cause"] == "escaped"
        assert (by["cube-01", 2]["final"], by["cube-01", 2]["superseded_by"]) == (False, 1)
        assert (by["cube-02", 1]["status"], by["cube-02", 1]["escapes"], by["cube-02", 1]["lookups"]) == ("invalid", [str(notes)], ["/"])
        assert (by["cube-02", 2]["status"], by["cube-02", 2]["final"], by["cube-02", 2]["verdict"]) == ("invalid", True, "invalid")
        assert "reclassified" not in by["cube-02", 1] and "reclassified" not in by["cube-02", 2]
        assert (by["cube-03", 1]["status"], by["cube-03", 1]["final"], by["cube-03", 2]["final"]) == ("valid", True, False)
        f = runner.final_records(got)
        assert sorted((x["qid"], x["attempt"]) for x in f.values()) == [("cube-01", 1), ("cube-02", 2), ("cube-03", 1)]
        text = report.render(got, gs, local=True)
        row = [l for l in text.splitlines() if l.startswith("| A | sonnet | 3 |")][0].split(" | ")
        assert row[3:5] == ["2", "2"] and row[-1] == "2 |"
        assert "4 stored attempts read under the lookup rule changed: 2 now valid and final, 2 no longer final" in text
        assert "| cube-03.A.sonnet.r1 | 2 | invalid escaped | valid | no (attempt 1 is) | " + str(objdump) + " |" in text
        capsys.readouterr()
        assert agent_eval.main(["gates", "--config", str(cfgp)]) == 0
        assert "2 final runs here were reclassified when read" in capsys.readouterr().out
        dry = r.dry_run()
        assert "already finished: 3; to run: 0" in dry and "stored attempts read under the lookup rule: 4 changed" in dry
        assert f"  - cube-01.A.sonnet.r1 a2: valid, no longer final (attempt 1 is)" in dry
        assert "refused" not in dry
        assert (results / "runs.jsonl").read_text() == stored
