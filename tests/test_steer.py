import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import arms, handreads
from agenteval.lumen import make
from agenteval.metrics import ToolUse
from embarch_atlas import steer


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.fixture()
def lumen(built, tmp_path):
    root = tmp_path / "copy"
    shutil.copytree(built["root"], root, symlinks=True)
    fw = root / "ws" / "lumen-fw"
    ad = fw / "embarch" / "atlas"
    at = ad / "atlases" / built["atlas"]
    pinned = fw / "build-pinned"
    pinned.mkdir()
    for f in (at / "build").iterdir():
        shutil.copy2(f, pinned / f.name)
    steer.write_boundary(ad, at, fw)
    return {"fw": fw, "ad": ad, "at": at}


def call(l, tool, inp, session="s1"):
    raw = json.dumps({"session_id": session, "cwd": str(l["fw"]), "tool_name": tool, "tool_input": inp})
    out = steer.run_hook(l["ad"], raw)
    return json.loads(out)["hookSpecificOutput"] if out else None


def test_the_boundary_names_sources_documents_and_the_pinned_outputs(lumen):
    b = json.loads((lumen["at"] / steer.BOUNDARY).read_text())
    assert b["files"]["app/boards/lumen.overlay"] == "devicetree" and b["files"]["app/prj.conf"] == "kconfig"
    assert b["files"]["app/src/power.c"] == "code"
    assert "lsw801-datasheet.pdf" in {Path(d).name for d in b["documents"]}
    assert sorted(b["internal_blobs"].values()) == [".config", "compile_commands.json", "zephyr.dts"]


def test_a_copy_of_the_pinned_build_is_denied_once_with_the_lookups_to_make(lumen):
    inp = {"pattern": "startup-delay", "path": "build-pinned/zephyr.dts"}
    d = call(lumen, "Grep", inp)
    assert d["permissionDecision"] == "deny" and d["permissionDecisionReason"].startswith(steer.DENIED)
    assert "`dt_node <node>`" in d["permissionDecisionReason"] and "`config <SYMBOL>`" in d["permissionDecisionReason"]
    assert call(lumen, "Grep", inp) is None
    assert call(lumen, "Bash", {"command": "grep -n delay build-pinned/zephyr.dts"})["permissionDecision"] == "deny"
    assert call(lumen, "Grep", {"pattern": "x", "path": "build-pinned"})["permissionDecision"] == "deny"


def test_the_pinned_copy_stays_redirected_after_a_lookup(lumen):
    call(lumen, "mcp__embarch-atlas__dt_node", {"node": "sns_switch"})
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "build-pinned/.config")}) is not None


def test_a_source_read_before_any_lookup_is_habit_and_after_one_is_verification(lumen):
    d = call(lumen, "Bash", {"command": "cat app/boards/lumen.overlay"})
    assert d and "devicetree source inside the hardware atlas's boundary" in d["permissionDecisionReason"]
    call(lumen, "mcp__embarch-atlas__dt_node", {"node": "sns_switch"})
    assert call(lumen, "Bash", {"command": "sed -n 20,40p app/boards/lumen.overlay"}) is None
    rows = [json.loads(x) for x in (lumen["ad"] / "usage.jsonl").read_text().splitlines() if '"hook"' in x]
    assert [r["label"] for r in rows if r["label"] != "lookup"][-2:] == ["habit", "verification"]


def test_a_file_the_session_edited_is_never_denied(lumen):
    call(lumen, "Edit", {"file_path": str(lumen["fw"] / "app/prj.conf"), "old_string": "a", "new_string": "b"})
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")}) is None
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")}, session="other") is not None


def test_code_documents_and_repo_wide_searches(lumen):
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/src/power.c")}) is None
    assert call(lumen, "Grep", {"pattern": "LOW_BATT", "path": str(lumen["fw"])}) is None
    assert call(lumen, "Bash", {"command": "git status --short"}) is None
    pdf = lumen["fw"] / "embarch" / "hardware" / "lumen-main.pdf"
    d = call(lumen, "Bash", {"command": f"pdftotext {pdf} -"})
    assert d and "`part_card <part>`" in d["permissionDecisionReason"]


def test_a_loaded_bench_build_folder_is_internal(lumen, tmp_path):
    bench = lumen["fw"] / "build"
    (bench / "zephyr").mkdir(parents=True)
    (bench / "zephyr" / "zephyr.dts").write_text("/ { };\n")
    layer = lumen["ad"] / "worktrees" / "w" / "builds" / "ic-1"
    layer.mkdir(parents=True)
    (layer / "atlas.json").write_text(json.dumps({"build_dir": str(bench)}))
    d = call(lumen, "Read", {"file_path": str(bench / "zephyr" / "zephyr.dts")})
    assert d and "the atlas's own build output" in d["permissionDecisionReason"]


def test_an_atlas_with_no_boundary_file_lets_everything_through(lumen):
    (lumen["at"] / steer.BOUNDARY).unlink()
    assert call(lumen, "Grep", {"pattern": "x", "path": "build-pinned/zephyr.dts"}) is None


def test_only_the_new_atlas_arm_runs_the_hook(tmp_path):
    src = arms.Source(tmp_path, "a@1", Path("/usr/bin/python3"), tmp_path / "src", tmp_path / "s.md")
    s = json.loads(arms.hook_settings(arms.ARMS["D"], src, tmp_path / "atlas"))
    hook = s["hooks"]["PreToolUse"][0]
    assert hook["matcher"] == arms.HOOK_MATCHER and "-m embarch_atlas.steer --atlas-dir" in hook["hooks"][0]["command"]
    assert arms.hook_settings(arms.ARMS["B"], src, tmp_path / "atlas") is None


def test_a_denied_read_is_counted_apart_from_the_reads_that_ran():
    ran = ToolUse("1", "Grep", {"pattern": "startup-delay", "path": "build-pinned/zephyr.dts"}, "34: x", False)
    stopped = ToolUse("2", "Grep", {"pattern": "startup-delay", "path": "build-pinned/zephyr.dts"},
                      f"{steer.DENIED}: build-pinned/zephyr.dts is the atlas's own build output", True)
    c = handreads.count([ran, stopped])
    assert c["hand_hw"] == 1 and c["denied"] == 1 and handreads.DENIED_MARK == steer.DENIED


def reason(d) -> str:
    assert d and d["permissionDecision"] == "deny"
    return d["permissionDecisionReason"]


def test_the_boundary_holds_the_nodes_symbols_sources_and_document_parts(lumen):
    b = json.loads((lumen["at"] / steer.BOUNDARY).read_text())
    imu = next(n for n in b["nodes"] if "imu" in n["labels"])
    assert imu["path"].endswith("/imu@19") and "lumen,imx330" in imu["compats"] and "odr-hz" in imu["props"]
    assert "LUMEN_BLINK_PERIOD_MS" in b["symbols"]
    assert any(s == "dt:sns_switch#startup-delay-us" for _, s in b["sources"]["app/boards/lumen.overlay"])
    assert b["doc_parts"]["lsw801-datasheet.pdf"] == "LSW801"


def test_the_redirect_names_the_node_a_search_was_after(lumen):
    r = reason(call(lumen, "Grep", {"pattern": "i2c@|&i2c1|imu|fga210", "path": "build-pinned/zephyr.dts", "-i": True}))
    imu = next(n["path"] for n in json.loads((lumen["at"] / steer.BOUNDARY).read_text())["nodes"] if "imu" in n["labels"])
    assert f"`dt_node {imu}` (imu, lumen,imx330)" in r and "fuel_gauge, lumen,fga210" in r
    r = reason(call(lumen, "Bash", {"command": "grep -n startup-delay build-pinned/zephyr.dts"}))
    assert "(sns_switch, regulator-fixed), property `startup-delay-us`" in r


def test_the_redirect_names_the_symbol_and_the_lines_a_read_covered(lumen):
    assert "`config CONFIG_LUMEN_BLINK_PERIOD_MS`" in reason(call(lumen, "Grep", {"pattern": "BLINK", "path": "build-pinned/.config"}))
    line = next(i for i, ln in enumerate((lumen["fw"] / "app/boards/lumen.overlay").read_text().splitlines(), 1)
                if "startup-delay-us" in ln)
    r = reason(call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/boards/lumen.overlay"), "offset": line, "limit": 1}))
    assert "property `startup-delay-us`" in r and "sns_switch" in r


def test_a_redirect_that_resolves_nothing_says_so_and_lists_the_lookups(lumen):
    r = reason(call(lumen, "Grep", {"pattern": "\\bno_such_thing\\b", "path": "build-pinned/zephyr.dts"}))
    assert "No node, property or symbol of this atlas matches 'no_such_thing'" in r and "`dt_node <node>`" in r
    r = reason(call(lumen, "Read", {"file_path": str(lumen["fw"] / "build-pinned/zephyr.dts")}))
    assert "names no node, property or symbol" in r and "`about <name>`" in r


def test_a_document_read_is_redirected_to_its_part(lumen):
    pdf = lumen["fw"] / "embarch" / "hardware" / "lsw801-datasheet.pdf"
    if not pdf.exists():
        pdf.write_bytes(b"%PDF-1.4\n")
    r = reason(call(lumen, "Bash", {"command": f"pdftotext {pdf} - | grep -i tON"}))
    assert "`part_card LSW801`" in r and "`find_fact tON` with part=LSW801" in r


def test_a_range_applied_to_piped_output_is_not_read_as_lines_of_the_file(lumen):
    r = reason(call(lumen, "Bash", {"command": "grep -n -i -B3 -A8 \"imu\\|fga\" build-pinned/zephyr.dts | head -60"}))
    assert r.index("(imu, lumen,imx330)") < r.index("(fuel_gauge, lumen,fga210)") and "gpio-keys" not in r
    assert steer.bash_terms("sed -n 5,9p build-pinned/zephyr.dts")[1] == (5, 9)
    assert steer.bash_terms("cat x.dts | sed -n 5,9p")[1] is None
    assert steer.bash_terms("head -n 20 build-pinned/.config")[1] == (1, 20)


def labels(l) -> list[str]:
    return [r["label"] for r in map(json.loads, (l["ad"] / "usage.jsonl").read_text().splitlines())
            if r.get("tool") == "hook" and r["label"] != "lookup"]


def test_the_six_rows_each_produce_their_label(lumen):
    from embarch_atlas import gaps
    stray = lumen["fw"] / "notes" / "vendor-appnote.pdf"
    stray.parent.mkdir()
    stray.write_bytes(b"%PDF-1.4\n")
    assert call(lumen, "Read", {"file_path": str(stray)}) is None
    assert gaps.read(lumen["ad"])[-1]["type"] == "missing-source"
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/src/power.c")}) is None
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")}) is not None
    call(lumen, "mcp__embarch-atlas__dt_node", {"node": "sns_switch"})
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/boards/lumen.overlay")}) is None
    call(lumen, "mcp__embarch-atlas__config", {"symbol": "CONFIG_NOPE"})
    gaps.log(lumen["ad"], "config", "CONFIG_NOPE", "name-not-resolved", "not a symbol of this build")
    assert call(lumen, "Bash", {"command": "grep -n NOPE app/prj.conf"}) is None
    overlay = lumen["fw"] / "app/boards/lumen.overlay"
    overlay.write_text(overlay.read_text() + "\n/* x */\n")
    assert call(lumen, "Read", {"file_path": str(overlay)}, session="s2") is None
    assert labels(lumen) == ["outside", "straddle", "habit", "verification", "fallback", "fresh"]


def test_an_edit_the_loaded_bench_build_holds_is_not_a_fresh_read(lumen):
    from embarch_atlas import usedfiles as UF
    overlay = lumen["fw"] / "app/boards/lumen.overlay"
    overlay.write_text(overlay.read_text() + "\n/* x */\n")
    layer = lumen["ad"] / "worktrees" / "w" / "builds" / "ic-1"
    layer.mkdir(parents=True)
    UF.write(layer / UF.FW_FILE, [{"image": "app", "project": "fw", "path": "app/boards/lumen.overlay", "role": "dts",
                                   "blob": steer.file_blob(str(overlay)), "after_build": False}])
    assert call(lumen, "Read", {"file_path": str(overlay)}) is not None
    assert labels(lumen) == ["habit"]


def test_a_file_the_session_wrote_through_the_shell_is_never_denied(lumen):
    call(lumen, "Bash", {"command": "sed -i 's/=y/=n/' app/prj.conf && echo '&x {};' >> app/boards/lumen.overlay"})
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")}) is None
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/boards/lumen.overlay")}) is None
    assert labels(lumen)[-2:] == ["edited", "edited"]


def test_log_only_mode_denies_nothing_and_logs_what_it_would_have_denied(lumen, monkeypatch):
    monkeypatch.setenv(steer.MODE_ENV, "log-only")
    assert call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")}) is None
    row = json.loads((lumen["ad"] / "usage.jsonl").read_text().splitlines()[-1])
    assert row["label"] == "habit" and row["would_deny"] and not row["denied"] and row["mode"] == "log-only"
    monkeypatch.delenv(steer.MODE_ENV)
    (lumen["ad"] / "atlas.toml").write_text((lumen["ad"] / "atlas.toml").read_text() + '\n[hook]\nmode = "log-only"\n')
    assert steer.mode(lumen["ad"]) == "log-only"


def test_the_installed_hook_finds_the_atlas_from_the_call_and_fails_open(lumen, tmp_path):
    raw = json.dumps({"session_id": "s9", "cwd": str(lumen["fw"]), "tool_name": "Read",
                      "tool_input": {"file_path": str(lumen["fw"] / "app/prj.conf")}})
    assert json.loads(steer.hook(None, raw))["hookSpecificOutput"]["permissionDecision"] == "deny"
    outside = json.dumps({"cwd": str(tmp_path), "tool_name": "Read", "tool_input": {"file_path": "/etc/hostname"}})
    assert steer.hook(None, outside) == ""
    assert steer.hook(None, "not json") == ""


def test_the_bypass_split_reads_the_labelled_log(lumen):
    call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")})
    call(lumen, "mcp__embarch-atlas__config", {"symbol": "CONFIG_X"})
    call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/boards/lumen.overlay")})
    call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")}, session="s2")
    call(lumen, "Read", {"file_path": str(lumen["fw"] / "app/prj.conf")}, session="s2")
    sp = steer.split(steer.read_usage(lumen["ad"]))
    assert sp["by_label"] == {"habit": 2, "habit, repeated": 1, "lookup": 1, "verification": 1}
    assert sp["denied"] == 2 and sp["redirected"] == 1 and sp["habit_bypass"] == 1 and sp["inside"] == 2
    assert sp["sessions"] == 2
