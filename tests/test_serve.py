from __future__ import annotations

import io
import json
import re
import subprocess
from pathlib import Path

import pytest

import factstore_fixture as fx
from states_fixture import rehash
from embarch_atlas.factstore.ledger import file_hash
from embarch_atlas.serve import frozen, hook, maps, server, tools
from embarch_atlas.serve import stores as stores_mod

FILES = {
    "app/src/beacon.c": "void beacon_start(void) {}\n",
    "app/boards/brinewatch_hull.dts": "/ { leds { lamp_en { gpios = <&gpiob 3 0>; }; }; };\n",
    "app/prj.conf": "CONFIG_BEACON=y\n",
    "app/src/sense.c": "int sense;\n",
}
SHORT = re.compile(r"(?<=[.!?])\s+|\n\s*\n")
OTHER_COMMIT = "0ddba11c0de5"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def make(tmp_path: Path, at_head: bool = True) -> tuple[Path, Path, str]:
    repo = tmp_path / "fw"
    for rel, text in FILES.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git(repo, "add", *FILES)
    git(repo, "commit", "-qm", "fixture")
    head = git(repo, "rev-parse", "HEAD")
    m, s, facts = fx.parts(label=head[:12] if at_head else OTHER_COMMIT)
    for src in s:
        if src["kind"] == "file" and src.get("root") == "fw" and src["path"] in FILES:
            src["version"] = file_hash(repo / src["path"])
    stores = tmp_path / "stores"
    fx.written(stores / fx.STORE_NAME, m, rehash(s), facts)
    return repo, stores, head


def srv(repo: Path, stores: Path, **kw) -> server.Server:
    return server.Server(stores, repo, **kw)


def rows_of(text: str) -> list[str]:
    return [line for line in text.splitlines() if " | " in line and not line.startswith("-- ")]


def test_store_at_head_is_picked_and_the_footer_names_it(tmp_path):
    repo, stores, head = make(tmp_path)
    text, err = srv(repo, stores).call("about", {"thing": "R7"})
    assert not err
    assert text.splitlines()[0].startswith("part:hull:R7 | R7 330R 1%")
    assert f"state {head[:7]}, clean" in text
    assert "config hwc:hull-a" in text
    assert "end: answered" in text


def test_no_store_at_head_serves_hardware_and_logs_firmware_misses(tmp_path):
    repo, stores, _ = make(tmp_path, at_head=False)
    s = srv(repo, stores)
    hw, _ = s.call("part", {"refs": ["R7"]})
    assert "part:hull:R7" in hw and "no store at this commit; hardware from " + OTHER_COMMIT in hw
    fwt, _ = s.call("fw", {"name": "BEACON_PERIOD_MS"})
    assert "end: not covered: no store at" in fwt and OTHER_COMMIT in fwt
    log = [json.loads(x) for x in (stores / "misses.jsonl").read_text().splitlines()]
    assert log[-1]["tool"] == "fw" and log[-1]["matched"] is False


def test_part_joins_pads_nets_and_datasheet_pin_functions(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores).call("part", {"refs": "U4", "board": "hull"})
    lines = rows_of(text)
    assert lines[0].startswith("part:hull:U4")
    assert any(x.startswith("type:lps22hb") for x in lines)
    assert any(x.startswith("pad:hull:U4:7 | pad 7 (INT_DRDY) net=net:hull:SENSE_INT") for x in lines)


def test_a_part_missing_from_a_complete_board_is_absent_not_a_miss(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores).call("part", {"refs": ["R99"], "board": "hull"})
    assert "absent: part R99 searched in full for board:hull, none" in text
    assert "not covered" not in text


def test_ranges_expand(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores).call("part", {"refs": "R6-R7", "board": "hull"})
    assert "part:hull:R7" in text and "absent: part R6 searched in full" in text


def test_pin_walks_pad_net_parts_and_chip_use(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores, rows=40).call("about", {"thing": "PB3", "image": "img:app"})
    walk = next(x for x in text.splitlines() if x.startswith("walk signal:"))
    assert "pad:hull:U1:55" in walk and "net:hull:SENSE_INT" in walk
    assert "use:app:pin:PB3#function" in text


def test_net_crosses_the_board_to_board_connector(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores, rows=40).call("net", {"net": "MAST_WAKE", "board": "hull"})
    assert "mate:hull:J3:4" in text and "net:mast:MAST_WAKE" in text and "pin:nrf52832:P0.14" in text


def test_net_pattern_lists_matching_nets(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores).call("net", {"net": "*_EN"})
    assert rows_of(text)[0].startswith("net:hull:LAMP_EN") and "pads:" in rows_of(text)[0]


def test_rows_are_capped_and_paged_by_offset(tmp_path):
    repo, stores, _ = make(tmp_path)
    s = srv(repo, stores, rows=2)
    first, _ = s.call("part", {"refs": ["U4"], "board": "hull"})
    assert len(rows_of(first)) == 2
    m = re.search(r"more: (\d+) rows, call again with offset=2", first)
    assert m
    second, _ = s.call("part", {"refs": ["U4"], "board": "hull", "offset": 2})
    assert rows_of(second)[0] not in rows_of(first)


def test_freshness_marks_an_edited_file_stale(tmp_path):
    repo, stores, _ = make(tmp_path)
    s = srv(repo, stores)
    before, _ = s.call("code", {"symbol": "beacon_start", "image": "img:app"})
    assert " | fresh" in before
    (repo / "app/src/beacon.c").write_text("void beacon_start(void) { for (;;); }\n")
    after, _ = s.call("code", {"symbol": "beacon_start", "image": "img:app"})
    assert "stale(app/src/beacon.c)" in after
    assert "1 changed: app/src/beacon.c" in after
    assert "stale: app/src/beacon.c" in after.splitlines()[-1]


def test_unreachable_roots_are_named_not_marked(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores).call("about", {"thing": "R7"})
    assert "unchecked: " in text.splitlines()[-1]


def test_the_verdict_footer_names_the_label(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores, footer="verdict").call("about", {"thing": "R7"})
    assert "label this answer deterministic; beyond these rows: llm-unverified" in text.splitlines()[-1]


def test_several_images_print_the_image_on_each_row(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores, rows=40).call("pin", {"pin": "PB3"})
    imgs = {line.rsplit(" | ", 1)[1] for line in rows_of(text) if line.startswith("use:")}
    assert len(imgs) > 1 and all(i.startswith("img:") for i in imgs)


def test_gap_and_absent_facts_are_stated(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores, rows=60).call("pin", {"pin": "PA5", "image": "img:loader"})
    assert re.search(r"\| (gap|absent): ", text)


def test_findings_print_both_sides(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores, rows=40).call("findings", {})
    assert " vs " in text and "| raised |" in text


def test_query_is_read_only_and_the_index_sits_beside_the_store(tmp_path):
    repo, stores, _ = make(tmp_path)
    s = srv(repo, stores)
    text, _ = s.call("query", {"sql": "select count(*) from facts where kind = 'part'"})
    assert rows_of(text) == [] and "count(*)" in text
    assert any((stores / ".index").glob("*.sqlite"))
    assert not list((stores / fx.STORE_NAME).glob("*.sqlite"))
    refused, _ = s.call("query", {"sql": "delete from facts"})
    assert "only one read-only statement" in refused


def test_search_and_doc(tmp_path):
    repo, stores, _ = make(tmp_path)
    s = srv(repo, stores, rows=40)
    text, _ = s.call("search", {"text": "lamp", "plane": "board"})
    assert "net:hull:LAMP_EN" in text
    d, _ = s.call("doc", {"part": "LPS22HB", "query": "SCL"})
    assert rows_of(d)[0].startswith("limit:") or rows_of(d)[0].startswith("timing:")
    t, _ = s.call("search", {"text": "LPS22HB SCL"})
    assert rows_of(t)[0] == rows_of(d)[0]


def test_unknown_names_end_not_covered_with_a_next_call(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores).call("about", {"thing": "QQ_NO_SUCH"})
    assert "end: not covered: no fact is named 'QQ_NO_SUCH'" in text and 'next: search("QQ_NO_SUCH")' in text


def test_lookup_definitions_have_one_sentence_short_forms():
    assert len(tools.DEFINITIONS) == 11
    for d in tools.DEFINITIONS:
        short = SHORT.split(d["description"].strip(), 1)[0]
        assert short.endswith(".") and len(short) < len(d["description"]) or short == d["description"]
        for p in d["inputSchema"]["properties"].values():
            assert SHORT.split(p["description"].strip(), 1)[0] == p["description"]


def test_the_frozen_surface_lists_the_floor_definitions_verbatim(tmp_path):
    repo, stores, _ = make(tmp_path)
    s = srv(repo, stores, surface=frozen.SURFACE)
    listed = server.handle(s, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    data = json.loads(frozen.DATA.read_text())["tools"]
    assert listed == data and len(listed) == 49
    assert set(frozen.ALIASES) | set(frozen.INSTEAD) == {t["name"] for t in data}
    assert len(frozen.ALIASES) == 23
    reply = server.handle(s, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                              "params": {"name": "parts", "arguments": {"board": "hull", "refs": ["R7"]}}})["result"]
    assert reply["structuredContent"]["result"].startswith("part:hull:R7")
    text, _ = s.call("doc_toc", {"doc": "x"})
    assert "end: not covered: not served here, use find_fact" in text
    assert all(v in data_names(data) for v in frozen.INSTEAD.values())


def data_names(data: list[dict]) -> set[str]:
    return {t["name"] for t in data} - set(frozen.INSTEAD)


def test_the_frozen_aliases_reach_the_lookups(tmp_path):
    repo, stores, _ = make(tmp_path)
    s = srv(repo, stores, surface=frozen.SURFACE, rows=40)
    assert "net:hull:LAMP_EN" in s.call("net_trace", {"net_or_pin": "HULL:LAMP_EN"})[0]
    assert "net:hull:LAMP_EN" in s.call("net_find", {"pattern": "LAMP"})[0]
    assert "pin:stm32g071:PB3" in s.call("pin_trace", {"pin_or_net": "PB3"})[0]
    assert "connected: hull:J3-4 is on net:hull:MAST_WAKE" in s.call("connected", {"pin_a": "hull:J3-4", "pin_b": "hull:J3-4"})[0]


def test_stdio_protocol_round_trip(tmp_path):
    repo, stores, _ = make(tmp_path)
    s = srv(repo, stores)
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "about", "arguments": {"thing": "R7"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "nope"}]
    out = io.StringIO()
    server.serve(s, io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4]
    assert replies[0]["result"]["instructions"] == tools.INSTRUCTIONS
    assert len(tools.INSTRUCTIONS.split()) <= 90
    assert [t["name"] for t in replies[1]["result"]["tools"]] == tools.NAMES_ALL
    assert replies[2]["result"]["content"][0]["text"].startswith("part:hull:R7")
    assert replies[3]["error"]["code"] == -32601


def test_aliases_resolve_a_label_the_repository_cannot(tmp_path):
    repo, stores, head = make(tmp_path, at_head=False)
    state = stores_mod.select(stores_mod.load_all(stores), repo, {OTHER_COMMIT: head})
    assert state.matched and state.label == OTHER_COMMIT


def test_the_hook_denies_once_per_kind_then_passes(tmp_path):
    stores = tmp_path / "stores"
    stores.mkdir()
    read_pdf = {"tool_name": "Read", "tool_input": {"file_path": "/x/hardware/hull-schematic-A.pdf"}}
    first = hook.decide(read_pdf, stores)
    assert first["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "`part`, `net` or `search`" in first["hookSpecificOutput"]["permissionDecisionReason"]
    assert hook.decide(read_pdf, stores) is None
    bash = {"tool_name": "Bash", "tool_input": {"command": "grep LAMP build/zephyr/zephyr.dts"}}
    assert hook.decide(bash, stores)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert hook.decide({"tool_name": "mcp__embarch-atlas__about", "tool_input": {}}, stores) is None
    assert hook.decide({"tool_name": "Read", "tool_input": {"file_path": "/x/app/src/beacon.c"}}, stores) is None


def test_the_hook_passes_after_a_miss(tmp_path):
    stores = tmp_path / "stores"
    stores.mkdir()
    (stores / "misses.jsonl").write_text('{"end": "not covered: x"}\n')
    assert hook.decide({"tool_name": "Read", "tool_input": {"file_path": "build/zephyr/.config"}}, stores) is None


def test_maps_name_boards_chip_images_documents_and_fit_their_budget(tmp_path):
    _, stores, _ = make(tmp_path)
    loaded = stores_mod.load_all(stores)
    small = maps.render(loaded, "small")
    assert "hull (rev A)" in small and "chip:stm32g071" in small and "img:app (zephyr)" in small
    assert "schematic hull-schematic-a" in small and "lps22hb (hull:U4)" in small
    assert len(small) <= maps.BUDGET_TOKENS["small"] * maps.CHARS_PER_TOKEN
    wide = maps.render(loaded, "4k")
    assert "MCU pins and nets:" in wide and "R7 330R 1%" in wide
    assert len(wide) <= maps.BUDGET_TOKENS["4k"] * maps.CHARS_PER_TOKEN


@pytest.mark.parametrize("via", ["signal", "power", "clock", "irq", "bus"])
def test_every_walk_runs_and_prints_its_line(tmp_path, via):
    repo, stores, _ = make(tmp_path)
    start = {"signal": "LAMP_EN", "power": "U4", "clock": f"periph:{fx.G0}:I2C1", "irq": f"periph:{fx.G0}:I2C1",
             "bus": f"periph:{fx.G0}:I2C1"}[via]
    text, err = srv(repo, stores, rows=40).call("about", {"thing": start, "via": via, "image": "img:app"})
    assert not err and f"walk {via}: " in text and "end: " in text


def test_next_names_only_offered_lookups(tmp_path):
    repo, stores, _ = make(tmp_path)
    text, _ = srv(repo, stores, offered="about,search,findings").call("part", {"refs": ["R7"], "board": "hull"})
    assert 'next: about("net:hull:LAMP_EN")' in text.splitlines()[-1]
    frozen_text, _ = srv(repo, stores, surface=frozen.SURFACE).call("parts", {"refs": ["R7"], "board": "hull"})
    assert 'next: net_trace("net:hull:LAMP_EN")' in frozen_text.splitlines()[-1]
