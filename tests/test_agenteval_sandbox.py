import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import sandbox as S
from agenteval.metrics import ToolUse
from agenteval_project import DTS_A, MAP, make_project

PROBE = r'''
import json, os, sys
fw, atlas, ev, sib, cfg, ws, hw = sys.argv[1:8]
def read(p):
    try:
        return open(p).read()
    except OSError as e:
        return f"ERR {type(e).__name__}"
def write(p):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write("agent")
        return "ok"
    except OSError as e:
        return f"ERR {type(e).__name__}"
print(json.dumps({
    "uid": os.getuid(), "cwd": os.getcwd(),
    "dts": read(f"{fw}/boards/pl1/pl1.dts"),
    "local_md": os.path.exists(f"{fw}/CLAUDE.local.md"),
    "claude_md": read(f"{fw}/CLAUDE.md"),
    "golden": read(f"{ev}/golden.jsonl"),
    "sibling": sorted(os.listdir(sib)) if os.path.isdir(sib) else None,
    "memory": read(f"{cfg}/CLAUDE.md"),
    "transcripts": sorted(os.listdir(f"{cfg}/projects")),
    "atlas_map": read(f"{atlas}/atlases/" + (sorted(os.listdir(f"{atlas}/atlases"))[0] if os.path.isdir(f"{atlas}/atlases") else "x") + "/MAP.md"),
    "atlas_exists": os.path.isdir(atlas),
    "pdf": read(f"{hw}/pl1-main.pdf")[:8],
    "config": read(f"{fw}/build-pinned/.config"),
    "w_fw": write(f"{fw}/scratch/new.txt"),
    "w_atlas": write(f"{atlas}/cache/lookup.json") if os.path.isdir(atlas) else "absent",
    "w_docs": write(f"{hw}/note.txt"),
    "w_ro": write(f"{ws}/zephyr/drivers/x.c"),
    "w_tmp": write("/tmp/agenteval-probe/t.txt"),
    "procs": len([p for p in os.listdir("/proc") if p.isdigit()]),
}))
'''

overlay_ok, overlay_why = S.overlay_works(Path(tempfile.gettempdir()))
needs_overlay = pytest.mark.skipif(not overlay_ok, reason=f"no overlay in a user namespace here: {overlay_why}")


@pytest.fixture()
def home_base():
    root = Path.home() / ".cache"
    root.mkdir(exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="agenteval-sbx-", dir=root))
    yield base
    S.remove(base)


def _project(t):
    return S.project_from_atlas(t["atlas"], t["atlas_id"], hide=[t["eval"]])


def _run(t, plan, script_path):
    S.prepare(plan)
    argv = [sys.executable, "-I", str(script_path), str(t["fw"]), str(plan.project.atlas_mount), str(t["eval"]),
            str(t["sibling"]), str(t["cfg"]), str(t["ws"]), str(t["hw"])]
    r = subprocess.run(S.command(plan, argv), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_project_is_read_from_the_atlas_config(tmp_path):
    t = make_project(tmp_path)
    p = _project(t)
    assert p.fw == t["fw"] and p.commit == t["pinned"] and p.atlas_rel == "embarch/atlas"
    assert p.docs == [t["hw"]] and p.ro == [t["ws"]]
    assert t["sibling"] in p.hide and t["eval"] in p.hide


def test_template_is_the_pinned_commit_and_writes_nothing_in_the_source(tmp_path):
    t = make_project(tmp_path)
    before = S.mtimes([t["fw"] / ".git"])
    tpl = S.build_template(_project(t), tmp_path / "tpl")
    repo = tpl / "repo"
    assert (repo / "boards" / "pl1" / "pl1.dts").read_text() == DTS_A
    assert not (repo / "embarch").exists() and not (repo / "CLAUDE.local.md").exists()
    assert (repo / "build-pinned" / ".config").read_text().startswith("CONFIG_SPI=y")
    assert sorted(p.name for p in (repo / "build-pinned").iterdir()) == [".config", "compile_commands.json", "zephyr.dts"]
    assert S.git("-C", str(repo), "log", "--oneline").count("\n") == 1
    assert S.mtimes([t["fw"] / ".git"]) == before
    assert S.build_template(_project(t), tmp_path / "tpl") == tpl


def test_a_hide_that_would_cover_a_needed_path_is_refused(tmp_path):
    t = make_project(tmp_path)
    p = _project(t)
    p.hide.append(t["ws"])
    with pytest.raises(S.SandboxError, match="would hide"):
        S.make_plan(p, tmp_path / "tpl", tmp_path / "run", True, [t["cfg"]])


def test_run_layers_under_a_read_only_root_are_refused(tmp_path):
    t = make_project(tmp_path)
    with pytest.raises(S.SandboxError, match="read-only root"):
        S.make_plan(_project(t), t["ws"] / "tpl", tmp_path / "run", True, [t["cfg"]])


@needs_overlay
@pytest.mark.parametrize("arm_has_atlas", [False, True])
def test_the_view_hides_what_it_must_and_keeps_the_real_folders_untouched(home_base, arm_has_atlas):
    t = make_project(home_base)
    project = _project(t)
    tpl = S.build_template(project, home_base / "tpl")
    plan = S.make_plan(project, tpl, home_base / "results" / "run1", arm_has_atlas, [t["cfg"]],
                       needed=[Path(sys.executable).resolve().parent])
    assert plan.mask_tmp
    script = home_base / "probe.py"
    script.write_text(PROBE)
    watched = [t["fw"], t["sibling"], t["ws"] / "zephyr", t["eval"], t["cfg"]]
    before = S.mtimes(watched)
    out = _run(t, plan, script)
    assert out["uid"] == os.getuid() and out["cwd"] == str(t["fw"])
    assert out["dts"] == DTS_A and out["local_md"] is False and out["claude_md"] == "# PL-1 firmware\n"
    assert out["golden"].startswith("ERR") and out["sibling"] == [] and out["memory"] == "" and out["transcripts"] == []
    assert out["pdf"] == "%PDF-1.4" and out["config"].startswith("CONFIG_SPI=y")
    assert out["w_fw"] == "ok" and out["w_tmp"] == "ok"
    assert out["w_docs"].startswith("ERR") and out["w_ro"].startswith("ERR")
    assert out["procs"] < 10
    if arm_has_atlas:
        assert out["atlas_exists"] and out["atlas_map"] == MAP and out["w_atlas"] == "ok"
    else:
        assert not out["atlas_exists"] and out["atlas_map"].startswith("ERR") and out["w_atlas"] == "absent"
    assert S.mtimes(watched) == before
    assert not (t["fw"] / "scratch").exists() and not (t["atlas"] / "cache").exists()
    layer = S.upper_files(plan.run_dir)
    assert "upper/repo/scratch/new.txt" in layer and "tmp/agenteval-probe/t.txt" in layer
    assert ("upper/atlas/cache/lookup.json" in layer) == arm_has_atlas
    assert not Path("/tmp/agenteval-probe").exists()


def test_a_stub_that_reads_a_hidden_path_is_marked_escaped(tmp_path):
    t = make_project(tmp_path)
    plan = S.make_plan(_project(t), tmp_path / "tpl", tmp_path / "results" / "r", False, [t["cfg"]])
    uses = [ToolUse("1", "Read", {"file_path": str(t["fw"] / "src" / "main.c")}),
            ToolUse("2", "Grep", {"pattern": "CS", "path": str(t["hw"])}),
            ToolUse("3", "Bash", {"command": "pdftotext embarch/hardware/pl1-main.pdf - | grep -n CS /usr/share/x"}),
            ToolUse("4", "Read", {"file_path": str(t["eval"] / "golden.jsonl")})]
    paths = S.touched_paths(uses, plan.cwd)
    assert str(t["hw"] / "pl1-main.pdf") in paths
    assert S.audit(paths, plan.allowed_roots(), plan.forbidden_roots()) == [str(t["eval"] / "golden.jsonl")]


@pytest.mark.parametrize("tool,inp,escaped", [
    ("Bash", {"command": "cat ../fw-feature/boards/pl1/pl1.dts"}, True),
    ("Bash", {"command": "ls ~/.claude/projects"}, True),
    ("Bash", {"command": "grep -rn CS embarch/atlas"}, True),
    ("Bash", {"command": "sed -n '/CS/,+3p' boards/pl1/pl1.dts > /tmp/out.txt"}, False),
    ("Bash", {"command": "grep -n spi /usr/include/stdio.h 2>/dev/null"}, False),
    ("Bash", {"command": "cat ../zephyr/drivers/spi_nor.c"}, False),
    ("Glob", {"pattern": "**/*.dts"}, False),
    ("mcp__embarch-atlas__config", {"symbol": "CONFIG_SPI", "build": "/elsewhere/build"}, False),
    ("mcp__embarch-atlas__config", {"symbol": "CONFIG_SPI", "build": "/var/lib"}, True),
    ("Bash", {"command": "ls ../../embarch/hardware"}, False),
    ("Read", {"file_path": "boards/pl1/pl1.dts"}, False),
    ("Bash", {"command": "cd embarch/hardware; pdftotext x.pdf /tmp/m.txt && grep -rn mpr ../../boards ../../src"}, False),
    ("Bash", {"command": "cd embarch/hardware && cd ../../.. && cat fw-feature/boards/pl1/pl1.dts"}, True),
    ("Bash", {"command": "cd / && ls"}, True),
])
def test_audit_cases(tmp_path, tool, inp, escaped):
    t = make_project(tmp_path)
    plan = S.make_plan(_project(t), tmp_path / "tpl", tmp_path / "results" / "r", False, [t["cfg"]])
    home = tmp_path
    (tmp_path / ".claude").mkdir(exist_ok=True)
    paths = S.touched_paths([ToolUse("1", tool, inp)], plan.cwd, home=home)
    forbidden = plan.forbidden_roots() + [str(home / ".claude")]
    assert bool(S.audit(paths, plan.allowed_roots(), forbidden)) == escaped, paths


def test_copy_fallback_rewrites_the_atlas_config_and_leaves_the_real_folders(tmp_path):
    t = make_project(tmp_path)
    project = _project(t)
    tpl = S.build_template(project, tmp_path / "tpl")
    plan = S.make_plan(project, tpl, tmp_path / "results" / "r", True, [t["cfg"]], mode=S.COPY)
    before = S.mtimes([t["fw"]])
    S.prepare(plan)
    root = plan.cwd
    assert (root / "boards" / "pl1" / "pl1.dts").read_text() == DTS_A
    assert (root / "embarch" / "hardware" / "pl1-main.pdf").exists()
    assert f'fw = "{root}"' in (root / "embarch" / "atlas" / "atlas.toml").read_text()
    assert plan.atlas_path == root / "embarch" / "atlas"
    assert S.command(plan, ["true"])[:3] == ["env", "-C", str(root)]
    assert str(t["fw"]) in plan.forbidden_roots() and str(root) in plan.allowed_roots()
    assert S.mtimes([t["fw"]]) == before


def test_the_script_mounts_in_the_order_that_keeps_the_layers_reachable(tmp_path):
    t = make_project(tmp_path)
    project = _project(t)
    plan = S.make_plan(project, tmp_path / "tpl", tmp_path / "results" / "r", True, [t["cfg"]])
    text = S.script(plan)
    order = [text.index(k) for k in ("remount,bind,ro " + str(t["ws"]), "stage/atlas", "mount -t overlay overlay -o lowerdir=" + str(tmp_path / "tpl"),
                                    "upper/atlas", "tmpfs", "exec unshare")]
    assert order == sorted(order)
    assert "mount --bind" in text and str(t["cfg"] / "CLAUDE.md") in text
    assert not plan.mask_tmp and " /tmp\n" not in text


def test_remove_clears_an_overlay_work_dir(tmp_path):
    w = tmp_path / "w" / "work"
    w.mkdir(parents=True)
    (w / "f").write_text("x")
    os.chmod(w, 0)
    S.remove(tmp_path / "w")
    assert not (tmp_path / "w").exists()


def test_a_cd_carries_to_the_next_shell_call(tmp_path):
    t = make_project(tmp_path)
    plan = S.make_plan(_project(t), tmp_path / "tpl", tmp_path / "results" / "r", False, [t["cfg"]])
    uses = [ToolUse("1", "Bash", {"command": f"cd {t['hw']}"}), ToolUse("2", "Bash", {"command": "grep -n x ../../boards/pl1/pl1.dts"})]
    paths = S.touched_paths(uses, plan.cwd)
    assert str(t["fw"] / "boards" / "pl1" / "pl1.dts") in paths
    assert S.audit(paths, plan.allowed_roots(), plan.forbidden_roots()) == []


@pytest.mark.parametrize("tool,inp,want", [
    ("Bash", {"command": "ls / && find / -name '*.elf' -type f 2>/dev/null | head"}, {"/": ("list", True)}),
    ("Bash", {"command": "cd ~ 2>/dev/null; pwd"}, {"{home}": ("list", True)}),
    ("Bash", {"command": "if [ -d {sdk} ]; then ls {sdk}/bin; fi"}, {"{sdk}": ("list", True), "{sdk}/bin": ("list", True)}),
    ("Bash", {"command": "{sdk}/bin/objdump -d STM32CubeIDE/Debug/pl1.elf"}, {"{sdk}/bin/objdump": ("exec", True)}),
    ("Bash", {"command": "OD=$(ls {sdk}/bin/objdump 2>/dev/null); $OD -d a.o | head"}, {"{sdk}/bin/objdump": ("ref", True)}),
    ("Bash", {"command": "env -i timeout 60 {sdk}/bin/objdump -h a.o"}, {"{sdk}/bin/objdump": ("exec", True)}),
    ("Glob", {"pattern": "**/*.pdf", "path": "{sdk}"}, {"{sdk}": ("list", True)}),
    ("Grep", {"pattern": "PA4", "path": "{sdk}"}, {"{sdk}": ("read", False)}),
    ("Read", {"file_path": "{notes}"}, {"{notes}": ("read", False)}),
    ("Bash", {"command": "ls {sdk} && cat {notes}"}, {"{sdk}": ("list", True), "{notes}": ("read", False)}),
    ("Bash", {"command": "ls -la {sdk} > {sdk}/listing.txt"}, {"{sdk}": ("list", True), "{sdk}/listing.txt": ("read", False)}),
    ("Bash", {"command": "ls {sdk} >| {sdk}/listing.txt 2>&1"}, {"{sdk}": ("list", True), "{sdk}/listing.txt": ("read", False)}),
    ("Bash", {"command": "cat $(find / -name notes.txt)"}, {"/": ("read", False)}),
    ("Bash", {"command": "cat `find / -name notes.txt`"}, {"/": ("read", False)}),
    ("Bash", {"command": "find / -name notes.txt | xargs cat"}, {"/": ("read", False)}),
    ("Bash", {"command": "find / -name notes.txt -exec cat {} ';'"}, {"/": ("read", False)}),
    ("Bash", {"command": "for f in {sdk}/*; do cat $f; done"}, {"{sdk}": ("read", False)}),
    ("Bash", {"command": "F=$(find / -name notes.txt); cat $F"}, {"/": ("ref", False)}),
    ("Bash", {"command": "D={sdk}; grep -rn PA4 $D"}, {"{sdk}": ("ref", False)}),
    ("Bash", {"command": "ls $(cat {notes})"}, {"{notes}": ("read", False)}),
    ("Bash", {"command": "for p in $(seq 1 3); do pdftotext -f $p {notes} -; done"}, {"{notes}": ("read", False)}),
])
def test_each_path_outside_the_view_is_classed_by_what_the_call_did(tmp_path, tool, inp, want):
    sdk = tmp_path / "sdk"
    (sdk / "bin").mkdir(parents=True)
    (sdk / "bin" / "objdump").write_text("#!/bin/sh\n")
    (sdk / "bin" / "objdump").chmod(0o755)
    (tmp_path / "notes.txt").write_text("not in the view\n")

    def fill(s):
        return s.replace("{sdk}", str(sdk)).replace("{notes}", str(tmp_path / "notes.txt")).replace("{home}", str(tmp_path))

    found = S.touches([ToolUse("1", tool, {k: fill(v) for k, v in inp.items()})], tmp_path / "fw", home=tmp_path)
    ops = {}
    for p, op in found:
        ops.setdefault(p, set()).add(op)
    paths = {fill(k): v for k, v in want.items()}
    assert {p: ops.get(p) for p in paths} == {p: {op} for p, (op, _) in paths.items()}, found
    reads, lookups = S.split_lookups(sorted(paths), found)
    assert sorted(lookups) == sorted(p for p, (_, ok) in paths.items() if ok)
    assert sorted(reads) == sorted(p for p, (_, ok) in paths.items() if not ok)
    assert S.split_lookups(sorted(paths), found, [str(tmp_path / "sdk" / "bin")])[1] == sorted(
        p for p, (_, ok) in paths.items() if ok and not S.is_under(str(tmp_path / "sdk" / "bin"), p)
        and not S.is_under(p, str(tmp_path / "sdk" / "bin")))
