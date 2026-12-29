import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_eval
from agenteval import caserunner as C
from agenteval import cases as cs
from agenteval import judge as J
from agenteval import runner as rn
from agenteval import sandbox as S
from agenteval_cases import OTHER, RAISE, cases_config, judge_reply, make_cases, task
from agenteval_project import git

REPO = Path(__file__).resolve().parents[1]


def cli(*argv) -> int:
    return agent_eval.main(["cases", *map(str, argv)])


def case_runner(cfgp: Path, caller=None, splits=None, tasks=None) -> C.CaseRunner:
    cfg = rn.load_config(cfgp)
    cc = C.load_cases(cfgp, cfg, tasks=tasks)
    return C.CaseRunner(cfg, cc, cs.load(cc.tasks), cfg.arms, cfg.models, 1, judge_caller=caller, judging=caller is not None,
                        log=lambda *_: None, splits=splits or cc.splits)


def stub(t: dict, monkeypatch, findings=(OTHER, RAISE), rows=None) -> None:
    by_q = {cs.request_text(r): {"*": {"answer": {"findings": list(findings), "basis": "read the dts"},
                                       "read": "build-pinned/compile_commands.json"}} for r in rows or t["rows"]}
    plan = t["base"] / "stub-plan.json"
    plan.write_text(json.dumps({"by_q": by_q, "count": str(t["base"] / "stub-calls.txt"), "markers": {}}))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(plan))


def fake_judge(prompt: str, system: str, model: str):
    assert system == cs.judge_system()
    if "on gpioa 6 in the devicetree" in prompt and "cs = <&gpioa 6 0>" in prompt:
        return judge_reply(2, ["cs = <&gpioa 6 0>", "LOG_FLASH_NCS on PA4"]), 0.01
    return judge_reply(None), 0.01


def write_tasks(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_a_task_file_is_refused_row_by_row_and_counted(tmp_path, capsys):
    t = make_cases(tmp_path)
    assert cli("tasks", t["tasks"]) == 0
    out = capsys.readouterr().out
    assert "4 cases, sha256 " + cs.sha256(t["tasks"]) in out
    for line in ("side: cross-side 4", "scored: scored 3, not scored 1", "not scored: pl1-C03", "tags: knowledge 1",
                 "build: pinned 2, a folder 1, null 1", "kind: document 2, history 2", "split: tune 3, confirm 1"):
        assert line in out, line
    assert cs.cross_side("design-schematic-and-firmware") and not cs.cross_side("schematic-schematic")
    good = t["rows"][0]
    bad = [dict(good, id="pl1-C10", pair="design-bench"),
           dict(good, id="pl1-C11", scored=False),
           dict(good, id="pl1-C12", rubric={"must": [], "must_not": []}),
           dict(good, id="pl1-C13", sample="pl2"),
           dict(good, id="pl1-C14", area="Look at this: " + good["finding"]),
           dict(good, id="pl1-C15", build=None),
           dict(good, id="pl1-C16", tags="knowledge"),
           dict(good, id="pl1-C10")]
    assert cli("tasks", write_tasks(tmp_path / "bad.jsonl", bad)) == 1
    err = capsys.readouterr().err
    for line in ("line 1 (pl1-C10): pair 'design-bench' is not two or more of design, schematic, firmware",
                 "line 2 (pl1-C11): scored is false with no why", "line 3 (pl1-C12): rubric must is not a non-empty list",
                 "line 4 (pl1-C13): id pl1-C13 does not start with its sample 'pl2'", "line 5 (pl1-C14): area holds the finding",
                 "line 6 (pl1-C15): build is null on a scored case", "line 7 (pl1-C16): tags is not a list of words",
                 "line 8 (pl1-C10): id already used on line 1", "8 problem(s); the file is refused"):
        assert line in err, line


def test_each_case_is_viewed_at_its_state_with_its_own_build_workspace_and_hides(tmp_path):
    t = make_cases(tmp_path)
    fw, old, clone, state = t["fw"], t["old"], t["clone"], t["state"]
    cr = case_runner(cases_config(t))
    assert cr.problems(check_flags=False) == []
    v1, v2 = cr.view_of["pl1-C01"], cr.view_of["pl1-C02"]
    assert (v1.commit, v1.source, v1.build, v1.ro, v1.workspace) == (state, clone, t["build"], [old / "zephyr", old / "modules"], old)
    assert (v2.commit, v2.source, v2.build, v2.ro) == (t["pinned"], None, None, [t["ws"] / "zephyr"])
    assert v1.runner.arm_names == ["A"] and v2.runner.arm_names == ["A", "B"]
    assert cr.absent() == [("pl1-C01", "B")] and len(cr.items()) == 3 and "pl1-C03" not in cr.view_of
    ctx = v1.runner.context("A")
    plan = v1.runner.plan_for(ctx, tmp_path / "x" / "a1", S.COPY)
    assert {old / ".build-each", old / ".west", t["pass"], t["results"], t["tasks"].parent} <= set(plan.hide_dirs)
    assert t["side"] not in plan.hide_dirs and old / "zephyr" not in plan.hide_dirs and t["notes"] in plan.hide_files
    assert f"`{old / 'zephyr'}`, `{old / 'modules'}`" in ctx.system and "A disagreement is two sources" in ctx.system
    assert "freshness" not in ctx.system and "# The hardware atlas" in v2.runner.context("B").system
    tpl = v1.runner.template(ctx) / "repo"
    assert git(tpl, "rev-parse", "HEAD").strip() == state and "gpioa 6" in (tpl / "boards" / "pl1" / "pl1.dts").read_text()
    placed = json.loads((tpl / "build-pinned" / "compile_commands.json").read_text())[0]
    assert placed == {"directory": f"{fw}/build-pinned", "file": f"{fw}/src/main.c",
                      "command": f"gcc -I{fw}/build-pinned/zephyr/include/generated -I{old}/zephyr/include -c {fw}/src/main.c"}
    assert f"source-dir: '{fw}'" in (tpl / "build-pinned" / "build_info.yml").read_text()
    tpl2 = v2.runner.template(v2.runner.context("A")) / "repo"
    assert git(tpl2, "rev-parse", "HEAD").strip() == t["pinned"] and (tpl2 / "build-pinned" / "zephyr" / ".config").is_file()


def test_the_dry_run_names_each_view_refuses_a_state_it_cannot_place_and_prints_no_sealed_text(tmp_path, capsys):
    t = make_cases(tmp_path)
    cfgp = cases_config(t)
    assert cli("run", "--config", cfgp, "--dry-run", "--splits", "tune,confirm") == 0
    out = capsys.readouterr().out
    assert "arm B: no frozen design at this state" in out and "not scored: pl1-C03 (the state did not build)" in out
    assert "plan: 3 scored cases; cases per arm: A 3, B 2;" in out and f"build: {t['build']} at build-pinned" in out
    assert f"from {t['clone']}" in out and "4 of 4 cases chosen, 3 scored" in out
    assert "the sealed area text" not in out and "the sealed finding text" not in out
    rows = [dict(t["rows"][0], state="deadbee"), dict(t["rows"][1], state=t["state"][:7]),
            dict(t["rows"][3], split="tune", build="case-builds/pl1/x")]
    other = write_tasks(tmp_path / "other.jsonl", rows)
    assert cli("run", "--config", cfgp, "--dry-run", "--tasks", other) == 0
    out = capsys.readouterr().out
    assert f"refused: cases pl1-C01: state deadbee is not a commit of {t['fw']}, {t['clone']}" in out
    assert f"refused: cases pl1-C02: build pinned: state {t['state'][:7]} is not the sample's commit" in out
    assert "refused: cases pl1-C04: build case-builds/pl1/x is relative and [cases] names no base" in out
    assert cli("run", "--config", cfgp, "--dry-run", "--tasks", other, "--base", t["pass"]) == 0
    assert f"refused: cases pl1-C04: build {t['pass']}/case-builds/pl1/x is not a folder" in capsys.readouterr().out


def test_a_review_is_run_at_its_state_judged_on_one_listed_disagreement_and_resumed(tmp_path, monkeypatch):
    t = make_cases(tmp_path)
    stub(t, monkeypatch)
    cfgp = cases_config(t)
    cr = case_runner(cfgp, caller=fake_judge)
    assert cr.run() == 0
    f = rn.final_records(rn.read_runs(cr.cfg.runs_path))
    assert set(f) == {"pl1-C01.A.sonnet.r1", "pl1-C02.A.sonnet.r1", "pl1-C02.B.sonnet.r1"}
    r = f["pl1-C01.A.sonnet.r1"]
    assert (r["status"], r["verdict"], r["judge"]["match"], r["judge"]["others"]) == ("valid", "correct", 2, 1)
    assert (r["state"], r["commit"], r["build"], r["pair"], r["split"]) == (t["state"][:7], t["state"], str(t["build"]),
                                                                          "schematic-firmware", "tune")
    assert r["escapes"] == [] and r["answer"]["findings"][1]["what"] == RAISE["what"]
    stream = (cr.cfg.results / "runs" / "pl1-C01.A.sonnet.r1" / "a1" / "stream.jsonl").read_text()
    assert f"{t['fw']}/build-pinned" in stream and str(t["clone"]) not in stream
    assert "Review this area of the board" in (cr.cfg.results / "runs" / "pl1-C01.A.sonnet.r1" / "a1" / "question.txt").read_text()
    calls = (t["base"] / "stub-calls.txt").read_text().splitlines()
    assert len(calls) == 3
    again = case_runner(cfgp, caller=fake_judge)
    assert again.run() == 0 and len((t["base"] / "stub-calls.txt").read_text().splitlines()) == 3
    rows = [dict(t["rows"][0], area="the log flash"), *t["rows"][1:]]
    wide = case_runner(cfgp, caller=fake_judge, tasks=write_tasks(tmp_path / "wide.jsonl", rows))
    assert any("would hide" in p for p in wide.problems(check_flags=False)) and wide.run() == 2
    stub(t, monkeypatch, rows=rows)
    moved = case_runner(cfgp, caller=fake_judge, tasks=write_tasks(t["tasks"].parent / "moved.jsonl", rows))
    assert moved.run() == 0 and len((t["base"] / "stub-calls.txt").read_text().splitlines()) == 4


def test_the_case_judge_reads_the_rubric_on_one_listed_disagreement(tmp_path):
    t = make_cases(tmp_path)
    row = t["rows"][0]
    block = {"findings": [OTHER, RAISE]}
    seen = []

    def replying(text):
        def call(prompt, system, model):
            seen.append(prompt)
            return text, 0.02
        return call

    j = cs.judge_case(row, block, "sonnet", replying(judge_reply(2, ["cs = <&gpioa 6 0>", "LOG_FLASH_NCS on PA4"])), tmp_path / "c")
    assert (j.verdict, j.match, j.must, j.others, j.cost_usd) == (cs.RAISED, 2, [True, True], 1, 0.02)
    assert "1. " + json.dumps(OTHER) in seen[0] and row["finding"] in seen[0] and row["area"] in seen[0]
    again = cs.judge_case(row, block, "sonnet", replying("not called"), tmp_path / "c")
    assert again.cached and again.verdict == cs.RAISED and len(seen) == 1
    spread = cs.judge_case(row, block, "opus", replying(judge_reply(2, ["cs = <&gpioa 6 0>", "return 0"])), tmp_path / "c")
    assert (spread.verdict, spread.must, spread.quotes_ok[:2]) == (cs.MISSED, [True, False], [True, False])
    assert cs.judge_case(row, block, "m3", replying(judge_reply(None, ["cs = <&gpioa 6 0>"])), tmp_path / "c").verdict == cs.MISSED
    wrong_way = judge_reply(2, ["cs = <&gpioa 6 0>", "LOG_FLASH_NCS on PA4"], must_not=["LOG_FLASH_NCS on PA4"])
    assert cs.judge_case(row, block, "m4", replying(wrong_way), tmp_path / "c").verdict == cs.MISSED
    assert cs.judge_case(row, block, "m5", replying('{"must": []}'), tmp_path / "c").verdict == cs.INVALID

    def never(*_):
        raise AssertionError("an empty list needs no judge")
    empty = cs.judge_case(row, {"findings": []}, "sonnet", never, tmp_path / "c")
    assert (empty.verdict, empty.listed, empty.others) == (cs.MISSED, 0, 0)
    assert cs.extract("```json\n{\"answer\": \"x\"}\n```").cause == "no-answer"
    assert cs.extract("```json\n{\"findings\": []}\n```").block == {"findings": [], "basis": ""}


def rec(case, arm, model, rep, verdict, pair="design-firmware", tags=(), split="confirm", cost=0.1):
    return {"run_id": f"{case}.{arm}.{model}.r{rep}", "case": case, "arm": arm, "model_alias": model, "repeat": rep,
            "status": "valid", "verdict": verdict, "pair": pair, "tags": list(tags), "split": split, "sample": "pl1",
            "others": 1, "metrics": {"cost_usd": cost, "tokens": {"input": 1000}, "tool_calls": {"Read": 3}}}


def family_set(raised: dict[str, int], n=12, tagged=3, frozen="D", arms=("A", "D", "lean")) -> cs.CaseSet:
    tasks = [task(f"pl1-C{i:02d}", "confirm", "document", "design-firmware", "abc1234", "pinned", "the sealed area text",
                  "the sealed finding text", tags=["knowledge"] if i < tagged else [])
             for i in range(n)]
    tasks += [task(f"pl1-C{i:02d}", "tune", "document", "schematic-schematic", "abc1234", "pinned", f"area {i}", f"finding {i}")
              for i in range(n, n + 3)]
    runs = []
    for arm in arms:
        for model in ("sonnet", "opus"):
            for rep in (1, 2):
                for i, tk in enumerate(tasks):
                    hit = i < raised[arm]
                    runs.append(rec(tk["id"], arm, model, rep, cs.RAISED if hit else cs.MISSED, pair=tk["pair"],
                                    tags=tk.get("tags") or [], split=tk["split"]))
    return cs.CaseSet("pl1", "zephyr", runs, tasks, frozen=frozen, labels={"lean": "lean profile"})


def test_the_d11_report_compares_per_cross_side_pair_with_and_without_knowledge_cases(monkeypatch):
    monkeypatch.setattr(cs, "PAIRED_MIN", 20)
    good = cs.render([family_set({"A": 4, "D": 6, "lean": 8})])
    assert "- **D11, lean (lean profile), every scored case**: passed: beats A and D on the cross-side cases pooled, each model" in good
    assert "- **D11, D, every scored case**: passed: beats A on the cross-side cases pooled, each model" in good
    assert "| design-firmware | 12 | lean | sonnet | 16 | 24 | 66.7 % | 9 | 10 | 18 | 55.6 % | 0 | 0 | 1.0 |" in good
    assert "| lean | D | cross-side, pooled | opus | 24 | 12 | 16 | 12 | beats |" in good
    assert "| lean | D | design-firmware | opus | 24 | 12 | 16 | 12 | reported, beats |" in good
    assert ("**D11, lean (lean profile), without the knowledge-tagged cases**: reported: sonnet against A: 18 paired runs; "
            "opus against A: 18 paired runs; sonnet against D: 18 paired runs; opus against D: 18 paired runs") in good
    assert "schematic-schematic | 3 |" in good and "| lean | A | schematic-schematic" not in good
    assert "the sealed area text" not in good and "- area: area 12" in good and "- finding: finding 12" in good
    assert "area 12" not in cs.render([family_set({"A": 4, "D": 6, "lean": 8})], local=False)
    lost = cs.render([family_set({"A": 4, "D": 8, "lean": 8})])
    assert ("- **D11, lean (lean profile), every scored case**: red: sonnet: 16 against D's 16 on 24 paired runs; "
            "opus: 16 against D's 16 on 24 paired runs") in lost
    alone = cs.render([family_set({"A": 4, "lean": 8}, frozen=None, arms=("A", "lean"))])
    assert "every scored case**: reported: no frozen design in this run" in alone
    full = cs.render([family_set({"A": 4, "D": 6, "lean": 8}, tagged=0)])
    assert "lean (lean profile), without the knowledge-tagged cases**: passed" in full


FROZEN_AT = frozenset({0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11})


def pooled_set(raised: dict[str, set[int]], frozen_at=FROZEN_AT) -> cs.CaseSet:
    pairs = ["design-firmware"] * 6 + ["schematic-firmware"] * 6 + ["design-schematic"] * 2 + ["firmware-firmware"] * 3
    tasks = [task(f"pl1-C{i:02d}", "confirm", "document" if i in frozen_at else "history", p, "abc1234", "pinned",
                  f"sealed area {i}", f"sealed finding {i}", tags=["knowledge"] if i == 0 else [])
             for i, p in enumerate(pairs)]
    runs = [rec(tk["id"], arm, model, rep, cs.RAISED if i in raised[arm] else cs.MISSED, pair=tk["pair"],
                tags=tk.get("tags") or [])
            for arm in ("A", "D", "lean") for model in ("sonnet", "opus") for rep in (1, 2)
            for i, tk in enumerate(tasks) if arm != "D" or i in frozen_at]
    return cs.CaseSet("pl1", "zephyr", runs, tasks, frozen="D", labels={"lean": "lean profile"})


def test_d11_reads_reported_under_fifty_paired_runs_and_red_from_fifty():
    said = lambda n: cs.Family([family_set(n)]).status("lean")
    assert cs.PAIRED_MIN == 50 and said({"A": 4, "D": 6, "lean": 8})[0] == "reported"
    f = cs.Family([family_set({"A": 4, "D": 6, "lean": 5})])
    f.runs = [dict(r, repeat=r["repeat"] + 2 * k) for k in range(3) for r in f.runs]
    assert {c.paired for c in f.comparisons("lean")} == {72} and f.status("lean")[0] == "red"


def test_d11_pools_a_familys_cross_side_cases_and_compares_the_frozen_design_where_it_ran(monkeypatch):
    monkeypatch.setattr(cs, "PAIRED_MIN", 20)
    raised = {"A": {0, 1, 2, 14, 15, 16}, "D": {0, 1, 2, 3, 6, 14, 15, 16}, "lean": set(range(10))}
    good = cs.render([pooled_set(raised)])
    assert "- **D11, lean (lean profile), every scored case**: passed: beats A and D on the cross-side cases pooled, each model" in good
    assert "- **D11, D, every scored case**: passed: beats A on the cross-side cases pooled, each model" in good
    assert "- **D11, lean (lean profile), without the knowledge-tagged cases**: passed" in good
    assert "| lean | A | cross-side, pooled | sonnet | 28 | 14 | 20 | 6 | beats |" in good
    assert "| lean | D | cross-side, pooled | opus | 22 | 11 | 18 | 10 | beats |" in good
    assert "| D | A | cross-side, pooled | sonnet | 22 | 11 | 10 | 6 | beats |" in good
    assert "| lean | D | design-firmware | sonnet | 10 | 5 | 10 | 8 | reported, beats |" in good
    assert "| lean | D | design-schematic | sonnet | 0 | 0 | 0 | 0 | reported, no paired run |" in good
    assert "| lean | A | design-schematic | opus | 4 | 2 | 0 | 0 | reported, does not beat |" in good
    assert "firmware-firmware | sonnet" not in good.split("### The bar")[1]
    assert "| cross-side, pooled | 14 | A | sonnet | 6 | 28 | 21.4 % | 13 | 4 | 26 | 15.4 % | 0 | 0 | 1.0 |" in good
    assert "| cross-side, pooled | 14 | D | opus | 10 | 22 | 45.5 % | 13 | 8 | 20 | 40.0 % | 0 | 0 | 1.0 |" in good
    assert "| cross-side, pooled | 14 | lean | sonnet | 20 | 28 | 71.4 % | 13 | 18 | 26 | 69.2 % | 0 | 0 | 1.0 |" in good
    assert "| lean | D | cross-side, pooled | sonnet | 20 | 10 | 16 | 8 | beats |" in good.split("### The bar, cross-side cases pooled: without the knowledge")[1]
    thin = cs.render([pooled_set(raised, frozen_at=frozenset({0, 1, 2, 3, 6, 7, 8, 9, 10}))])
    assert ("- **D11, lean (lean profile), every scored case**: reported: sonnet against D: 18 paired runs; opus against D: "
            "18 paired runs") in thin
    assert "| lean | D | cross-side, pooled | sonnet | 18 | 9 | 16 | 10 | reported (under 20 paired runs) |" in thin
    lost = cs.render([pooled_set(dict(raised, lean={0, 1, 2, 3, 12, 13}))])
    assert ("- **D11, lean (lean profile), every scored case**: red: sonnet: 8 against D's 10 on 22 paired runs; "
            "opus: 8 against D's 10 on 22 paired runs") in lost
    assert "sealed area" not in good and "sealed finding" not in good


def test_the_second_looks_reading_is_the_verdict(tmp_path):
    t = make_cases(tmp_path)
    tasks = {r["id"]: r for r in t["rows"]}
    first = {"verdict": cs.MISSED, "match": None, "must": [False, False], "must_not": [False], "others": 2}
    second = {"verdict": cs.RAISED, "match": 2, "must": [True, True], "must_not": [False], "others": 1}
    runs = {"pl1-C01.A.sonnet.r1": {"run_id": "pl1-C01.A.sonnet.r1", "case": "pl1-C01", "status": "valid", "verdict": cs.MISSED,
                                    "judge": first},
            "pl1-C02.A.sonnet.r1": {"run_id": "pl1-C02.A.sonnet.r1", "case": "pl1-C02", "status": "valid", "verdict": cs.MISSED,
                                    "judge": first},
            "pl1-C02.A.opus.r1": {"run_id": "pl1-C02.A.opus.r1", "case": "pl1-C02", "status": "capped", "verdict": cs.MISSED,
                                  "judge": None}}
    judged = {"pl1-C01.A.sonnet.r1": {"opus": second}, "pl1-C02.A.sonnet.r1": {"opus": dict(first)}}
    out = {r["run_id"]: r for r in cs.resolve(runs, tasks, judged, "sonnet", "opus")}
    assert (out["pl1-C01.A.sonnet.r1"]["verdict"], out["pl1-C01.A.sonnet.r1"]["verdict_from"], out["pl1-C01.A.sonnet.r1"]["others"]) == (
        cs.RAISED, "second look, opus", 1)
    assert out["pl1-C01.A.sonnet.r1"]["first_judge"] == first
    assert (out["pl1-C02.A.sonnet.r1"]["verdict"], out["pl1-C02.A.sonnet.r1"]["verdict_from"]) == (cs.MISSED, "judge, sonnet")
    assert out["pl1-C02.A.opus.r1"]["verdict"] == cs.MISSED and out["pl1-C02.A.opus.r1"]["verdict_from"] is None
    assert out["pl1-C02.A.sonnet.r1"]["tags"] == ["knowledge"]
    assert cs.disagreements(runs, judged, "sonnet", "opus") == ["pl1-C01.A.sonnet.r1"]


def test_grade_and_report_read_the_stored_reviews(tmp_path, monkeypatch, capsys):
    t = make_cases(tmp_path)
    stub(t, monkeypatch)
    cfgp = cases_config(t)
    assert cli("run", "--config", cfgp, "--no-judge") == 0
    f = rn.final_records(rn.read_runs(t["results"] / "cases" / "runs.jsonl"))
    assert {r["verdict"] for r in f.values()} == {"unjudged"}
    monkeypatch.setattr(J, "claude_caller", lambda *a, **k: fake_judge)
    capsys.readouterr()
    assert cli("grade", "--config", cfgp, "--judge", "--second-look") == 0
    out = capsys.readouterr().out
    assert "3 final runs, 3 valid; 3 judged now by sonnet" in out and "0 valid runs still unjudged" in out
    assert cli("report", "--config", cfgp) == 0
    rep = capsys.readouterr().out
    assert "## zephyr (pl1)" in rep and "| schematic-firmware | 1 | A | sonnet | 1 | 1 | 100.0 % |" in rep
    assert "- arm B: 1 cases (pl1-C01)" in rep and "- pl1-C02 (tune, document, design-schematic-and-firmware, knowledge" in rep
    assert "  - area: the log flash and its SPI bus" in rep
    assert cli("report", "--config", cfgp, "--public") == 0
    assert "the log flash and its SPI bus" not in capsys.readouterr().out


def test_carving_a_hidden_folder_keeps_the_roots_inside_it_and_hides_the_rest(tmp_path):
    for d in ("ws/zephyr/x", "ws/modules", "ws/.west", "ws/clone", "other"):
        (tmp_path / "side" / d).mkdir(parents=True)
    (tmp_path / "side" / "notes.md").write_text("x")
    side = tmp_path / "side"
    got = S.carve([side, tmp_path / "elsewhere"], [side / "ws" / "zephyr", side / "ws" / "modules"])
    assert got == [side / "notes.md", side / "other", side / "ws" / ".west", side / "ws" / "clone", tmp_path / "elsewhere"]
    assert S.carve([side / "ws" / "zephyr"], [side / "ws" / "zephyr"]) == []


def test_a_case_view_is_probed_at_its_state_in_the_overlay(monkeypatch):
    base = Path.home() / ".cache"
    base.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="agenteval-cases-", dir=base))
    try:
        t = make_cases(root)
        code, text = C.probe(case_runner(cases_config(t, sandbox="overlay")), "pl1-C01")
        assert code == 0, text
        assert f"case pl1-C01: view {t['state'][:12]}-" in text and "arm B: no frozen design at this state" in text
        for line in ("ok   HEAD is the pinned commit", "ok   the build outputs are in place: build-pinned",
                     f"ok   the read-only roots are visible: {t['old'] / 'zephyr'}, {t['old'] / 'modules'}",
                     "ok   every hidden folder is empty or absent", "ok   every hidden file is empty or absent"):
            assert line in text, line
        assert C.probe(case_runner(cases_config(t, sandbox="overlay")), "pl1-C09")[0] == 2
    finally:
        S.remove(root)


def test_the_example_config_names_only_cases_keys_the_loader_reads():
    import tomllib
    raw = tomllib.loads((REPO / "scripts" / "agenteval" / "sample.example.toml").read_text())["cases"]
    assert set(raw) <= C.KEYS and all(set(r) <= C.REPO_KEYS for r in raw["repo"])
    assert all(set(w) <= C.WORKSPACE_KEYS for w in raw["workspace"]) and set(raw["splits"]) <= {"tune", "confirm", "vault"}
