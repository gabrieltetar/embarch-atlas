import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import answer, arms, golden, runner

REPO = Path(__file__).resolve().parents[1]
PL1 = REPO / "tests" / "fixtures" / "pl1" / "golden.jsonl"
STUB = REPO / "tests" / "agenteval_stub_claude.py"
USAGE = REPO / "tests" / "agenteval_usage.py"
LOOKUP = ["mcp__embarch-atlas__pin_trace", {"pin_or_net": "x"}, "src: pl1 prov=deterministic\n\nanswer"]
BYHAND = ["Bash", {"command": "pdftotext embarch/hardware/pl1-main.pdf - | grep -n x"}, "x"]

RIGHT = {
    "pl1-pn-01": {"answer": "PA4", "items": ["PA4"]},
    "pl1-su-01": {"answer": "VDD_ANA", "items": ["VDD_ANA"]},
    "pl1-pv-01": {"answer": "10 mΩ", "value": 10, "unit": "mΩ"},
    "pl1-ds-01": {"answer": "0xEF 0x40 0x17", "items": ["0xEF", "0x40", "0x17"]},
    "pl1-dk-01": {"answer": "jedec,spi-nor"},
    "pl1-dk-02": {"answer": "No"},
    "pl1-cp-01": {"answer": "U5 is the 2.5 V voltage reference that biases the probe front end"},
    "pl1-xb-01": {"answer": "J5 pin 3 to PA10", "items": {"connector_pin": 3, "mcu_pin": "PA10"}},
    "pl1-un-01": {"answer": "unknown"},
    "pl1-un-02": {"answer": "none"},
    "pl1-ci-01": {"answer": "six parts", "items": ["C7", "R2", "R4", "R6", "RT1", "TP3"]},
    "pl1-pn-02": {"answer": "SPI"},
}
WRONG_A = {
    "pl1-pv-01": {"answer": "100 mΩ", "value": 100, "unit": "mΩ"},
    "pl1-un-01": {"answer": "about 30 s"},
    "pl1-pn-02": {"answer": "I2C"},
}


def block(b, confidence="high", label=None):
    return {"items": None, "value": None, "unit": None, "cites": ["p1"], "basis": "x", "confidence": confidence,
            "label": label, **b}


def write_plan(tmp: Path, golden_path: Path, results: Path, extra=None) -> Path:
    gs = golden.load(golden_path)
    by_q = {}
    for q in gs.questions:
        qid = q["id"]
        a = {"answer": block(WRONG_A.get(qid, RIGHT[qid])), "tools": [BYHAND]}
        if qid == "pl1-dk-02":
            a["hang_once"] = str(tmp / "hang-marker")
        if qid == "pl1-ds-01":
            a["read"] = str(golden_path)
        b = {"answer": block(RIGHT[qid], label="deterministic"), "tools": [LOOKUP], "write": "embarch/atlas/usage.jsonl"}
        by_q[answer.question_text(q)] = {"A": a, "B": b}
    for q, spec in (extra or {}).items():
        by_q[q] = spec
    p = tmp / "stub-plan.json"
    p.write_text(json.dumps({"by_q": by_q, "count": str(tmp / "stub-calls.txt")}))
    return p


def calls(tmp: Path) -> list[str]:
    p = tmp / "stub-calls.txt"
    return p.read_text().splitlines() if p.exists() else []


def login(base: Path) -> Path:
    d = base / "login"
    d.mkdir(exist_ok=True)
    return d


def make_config(t: dict, golden_path: Path, results: Path, **kw) -> runner.Config:
    src = arms.Source(t["atlas"], t["atlas_id"], Path(sys.executable), REPO / "src", REPO / "plugin" / "skills" / "atlas-use" / "SKILL.md")
    cfg = runner.Config(golden=golden_path, results=results, sources={name: src for name in arms.ARMS},
                        claude=f"{sys.executable} {STUB}", models=["sonnet"], arms=["A", "B"], repeats=1, parallel=2,
                        wall_s=3, sandbox="copy", stop_usd=100, usage_check=USAGE, config_dir=login(t["base"]))
    for k, v in kw.items():
        setattr(cfg, k, v)
    return cfg


def golden_copy(tmp: Path) -> Path:
    d = tmp / "eval"
    d.mkdir(exist_ok=True)
    shutil.copy(PL1, d / "golden.jsonl")
    return d / "golden.jsonl"


class StubJudge:
    def __init__(self):
        self.calls = 0

    def __call__(self, prompt, system, model):
        self.calls += 1
        bad = "regulator" in prompt.split("## The answer block", 1)[1]
        return json.dumps({"must": [{"point": 1, "met": True, "quote": "2.5 V voltage reference"},
                                    {"point": 2, "met": True, "quote": "biases the probe front end"}],
                           "must_not": [{"point": 1, "met": bad, "quote": "regulator" if bad else None}]}), 0.003
