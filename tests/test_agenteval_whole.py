"""One question put to the whole 1.0 arm: this tree's server, plugin hooks and a store of an invented firmware, with a fake model."""
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_eval
import zephyr_states as z
from agenteval import answer, arms, handreads, metrics, runner
from agenteval_sample import QUESTIONS, STUB, USAGE, login
from embarch_atlas import states
from embarch_atlas.factstore import store as st

REPO = Path(__file__).resolve().parents[1]
CONF = f"{z.zf.APP}/prj.conf"
FW = "mcp__embarch-atlas__fw"


@pytest.fixture
def kelp(tmp_path, monkeypatch):
    """This tree as it stands, not its last commit, is the code the arm runs."""
    code = tmp_path / "code"
    for d in ("src", "plugin", "schemas"):
        shutil.copytree(REPO / d, code / d)
    monkeypatch.setattr(arms, "checkout", lambda ref, code_dir, repo: (code, "c" * 40))
    (tmp_path / "w").mkdir()
    p = z.make(tmp_path / "w")
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(p["fw"]))
    p["store"] = states.load(p["atlas"], z.bench(p), p["fw"])
    monkeypatch.delenv("EMBARCH_ATLAS_FW")
    return {**p, "base": tmp_path}


def config(p, blocking=True):
    base = p["base"]
    (base / "ev").mkdir(exist_ok=True)
    (base / "ev" / "golden.jsonl").write_text(json.dumps(dict(QUESTIONS[0], split="tune")) + "\n")
    (base / "map.md").write_text("# Candidate map\n")
    c = base / "eval.toml"
    c.write_text(f'''[eval]
golden = "{base}/ev/golden.jsonl"
results = "{base}/results"
claude = "{sys.executable} {STUB}"
arms = ["one"]
models = ["sonnet"]
repeats = 1
parallel = 1
sandbox = "copy"
stop_usd = 5
usage_check = "{USAGE}"
config_dir = "{login(base)}"
[sample]
name = "kelp"
binding = "zephyr"
fw = "{p["fw"]}"
commit = "{p["head"]}"
docs = []
[candidates.one]
surface = "1.0"
code = "this tree"
python = "{sys.executable}"
store = "{p["atlas"]}"
prompt = ["{base}/map.md"]
blocking_hook = {str(blocking).lower()}
''')
    return c


def run(p, monkeypatch, cite, blocking=True):
    said = {"items": ["PA4"], "answer": "PA4", "cites": [cite], "confidence": "high", "label": None}
    spec = {"answer": said, "live": [["Read", {"file_path": CONF}], [FW, {"name": "CONFIG_KELP_SAMPLE_MS"}], ["Read", {"file_path": CONF}]]}
    (p["base"] / "plan.json").write_text(json.dumps({"by_q": {answer.question_text(QUESTIONS[0]): {"one": spec}},
                                                     "count": str(p["base"] / "calls.txt"), "markers": {"one": "# Candidate map"}}))
    monkeypatch.setenv("AGENTEVAL_STUB_PLAN", str(p["base"] / "plan.json"))
    assert agent_eval.main(["run", "--config", str(config(p, blocking)), "--no-judge"]) == 0
    rec = runner.final_records(runner.read_runs(p["base"] / "results" / "runs.jsonl"))["cube-01.one.sonnet.r1"]
    lines = (p["base"] / "results" / "runs" / rec["run_id"] / "a1" / "stream.jsonl").read_text().splitlines()
    shown = next(e["message"] for e in map(json.loads, lines) if e.get("subtype") == "stub_hook")
    return rec, metrics.parse(lines).tool_uses, shown


def test_the_hook_denies_a_hand_read_once_the_lookup_answers_and_both_labels_agree(kelp, monkeypatch):
    before = {f: f.stat().st_mtime_ns for f in kelp["atlas"].rglob("*")}
    fact = next(f["a"] for f in st.Store.load(kelp["store"]).select()
                if "CONFIG_KELP_SAMPLE_MS" in f["a"])
    rec, uses, shown = run(kelp, monkeypatch, fact)
    assert rec["status"] == "valid" and rec["preload"]["exit"] == 0
    assert [handreads.DENIED_MARK in u.result for u in uses] == [True, False, False] and "KELP" in uses[2].result
    assert rec["metrics"]["lookups"] == 1
    assert rec["label"]["label"] == "llm-unverified"            # it answers with a pin and cites a symbol
    assert shown.startswith("atlas label: llm-unverified (the rows it cites: deterministic); not in the cited rows: PA4")
    assert {f: f.stat().st_mtime_ns for f in kelp["atlas"].rglob("*")} == before


def test_a_build_output_whose_paths_the_template_rewrote_is_still_the_builds(kelp, monkeypatch):
    """The hook knows a copy by its hash, and the template writes other paths into it."""
    monkeypatch.setattr(runner.Runner, "rewritten", lambda self, ctx: [["a" * 64, "b" * 64], [was, "c" * 64]])
    held = st.Store.load(kelp["store"])
    was = next(held.build["outputs"][s["id"]]["raw"] for s in held.sources.values() if s["role"] == "resolved-config")
    rec, _, _ = run(kelp, monkeypatch, "cfg:CONFIG_NOT_PRINTED")
    assert rec["status"] == "valid" and rec["preload"]["exit"] == 0
    file = next((kelp["base"] / "results" / "runs").rglob("boundary.json"))
    with open(file) as f:
        outputs = {o["kind"]: o["version"] for o in json.loads(f.readline())["outputs"]}
        assert json.loads(f.readline())["args"]                 # the rest of the boundary is kept
    assert outputs["config"] == "c" * 64 and "b" * 64 not in outputs.values()


def test_without_the_blocking_hook_the_read_passes_and_an_unprinted_cite_is_unverified(kelp, monkeypatch):
    rec, uses, shown = run(kelp, monkeypatch, "cfg:CONFIG_NOT_PRINTED", blocking=False)
    assert not any(handreads.DENIED_MARK in u.result for u in uses) and rec["preload"] is None
    assert rec["label"]["label"] == "llm-unverified" and shown.startswith("atlas label: llm-unverified")
