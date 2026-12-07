import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import byhand, metrics as M
from agenteval_streams import answer_text, init, lines, rate, res, result, say, use

BLOCK = {"answer": "PA4", "items": ["PA4"], "confidence": "high", "label": "deterministic", "cites": [], "basis": "x"}


def arm_b_stream():
    text = answer_text(BLOCK)
    return lines([
        init(servers=["embarch-atlas"], tools=["Read", "Grep", "Glob", "Bash", "mcp__embarch-atlas__pin_trace"]),
        rate(0.12, 0.31),
        use("1", "mcp__embarch-atlas__pin_trace", {"pin_or_net": "LOG_FLASH_NCS"}),
        res("1", "src: atlas pl1@0001 prov=deterministic\n\nPA4 -> LOG_FLASH_NCS -> U6-1"),
        use("2", "Bash", {"command": "pdftotext -f 7 -l 7 embarch/hardware/pl1-main.pdf - | grep -n CS"}),
        res("2", "12: CS"),
        use("3", "Read", {"file_path": "/fw/embarch/hardware/w25q64jv.pdf", "pages": "23"}),
        res("3", "page text"),
        use("4", "Grep", {"pattern": "CONFIG_SPI", "path": "build-pinned/.config"}),
        res("4", "CONFIG_SPI=y"),
        use("5", "Bash", {"command": "embarch-atlas q part-card W25Q64JV"}),
        res("5", "src: x prov=llm-unverified\ncard"),
        use("6", "Bash", {"command": "grep -n spi-nor build-pinned/zephyr.dts && cat boards/main/netlist.json | head"}),
        res("6", "x"),
        use("7", "Read", {"file_path": "/fw/src/main.c"}),
        res("7", "int main(void)", err=True),
        say(text),
        result(text, cost=0.17, turns=8),
    ])


def test_synthetic_stream_gives_the_expected_counts():
    s = M.parse(arm_b_stream() + ["not json", "[1]"])
    m = M.metrics(s)
    assert m["tool_calls"] == {"mcp__embarch-atlas__pin_trace": 1, "Bash": 3, "Read": 2, "Grep": 1}
    assert m["lookups"] == 2 and m["lookups_by_tool"] == {"pin_trace": 1, "q part-card": 1}
    assert m["by_hand_kinds"] == {"pdf": 2, "config": 1, "dts": 1, "netlist": 1} and m["by_hand"] == 5
    assert m["tokens"] == {"input": 1200, "output": 800, "cache_write": 30000, "cache_read": 150000}
    assert m["cost_usd"] == 0.17 and m["cost_by_model"] == {"claude-sonnet-5-5": 0.17}
    assert m["model"] == "claude-sonnet-5-5" and m["turns"] == 8 and m["duration_ms"] == 42000
    assert m["labels_seen"] == ["deterministic", "llm-unverified"]
    assert m["quota_used"] == 0.31 and not m["quota_rejected"]
    assert m["mcp_status"] == {"embarch-atlas": "connected"} and m["cli_version"] == "9.9.9"
    assert m["tool_errors"] == 1 and m["bad_lines"] == 2
    assert s.final_text().rstrip().endswith("```")


def test_pdftotext_and_a_pdf_read_both_count_as_by_hand():
    assert byhand.by_hand("Bash", {"command": "pdftotext x.pdf -"}) == ["pdf"]
    assert byhand.by_hand("Read", {"file_path": "docs/x.PDF"}) == ["pdf"]
    assert byhand.by_hand("Bash", {"command": "pdftoppm -png -f 2 -l 2 sch.pdf /tmp/p"}) == ["pdf"]


def test_what_is_not_by_hand():
    for tool, inp in [("Read", {"file_path": "src/main.c"}), ("Grep", {"pattern": "x", "path": "boards/"}),
                      ("Bash", {"command": "ls embarch/hardware"}), ("Bash", {"command": "echo .config"}),
                      ("Glob", {"pattern": "**/*.pdf"}), ("Read", {"file_path": "embarch/atlas/pins.json"})]:
        assert byhand.by_hand(tool, inp) == [], (tool, inp)


def test_lookups_by_mcp_and_by_shell():
    assert byhand.is_lookup("mcp__embarch-atlas__why", {})
    assert byhand.is_lookup("Bash", {"command": "embarch-atlas q pin-trace PA0"})
    assert byhand.is_lookup("Bash", {"command": "embarch-atlas --atlas-dir /x q config CONFIG_SPI"})
    assert byhand.is_lookup("Bash", {"command": "python -m embarch_atlas.cli q net-trace VBAT"})
    assert not byhand.is_lookup("Bash", {"command": "embarch-atlas status"})
    assert not byhand.is_lookup("mcp__other__why", {})
    assert byhand.bypass_rate(1, 3) == 0.25 and byhand.bypass_rate(0, 0) is None


def test_an_empty_stream_gives_zeros_not_errors():
    m = M.metrics(M.parse([]))
    assert m["cost_usd"] is None and m["tokens"]["input"] == 0 and m["model"] is None and m["lookups"] == 0


def test_rate_limit_is_read_from_the_stream():
    s = M.parse(lines([rate(0.95, 0.5, status="rejected"), result("", is_error=True, api_error_status=429)]))
    assert M.quota(s) == (0.95, True) and M.rate_limited(s)
    assert not M.rate_limited(M.parse(lines([rate(0.2, 0.3), result("x")])))


def test_main_model_is_the_costliest_in_model_usage():
    ev = result("x", cost=0.3, model="claude-opus-5-5")
    ev["modelUsage"]["claude-haiku-5"] = {"costUSD": 0.01}
    assert M.main_model(M.parse(lines([ev]))) == "claude-opus-5-5"
