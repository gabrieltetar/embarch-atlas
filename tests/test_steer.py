"""The hook on an invented project: each row of the spec's list, each exemption, the order of events, and what it may cost."""
import ast
import builtins
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import factstore_fixture as fx
import steer_fixture as sf
from embarch_atlas import steer
from embarch_atlas.serve import server
from serve_calls import git

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def first(tmp_path_factory):
    return sf.make(tmp_path_factory.mktemp("site"))


@pytest.fixture()
def site(first, monkeypatch):
    """The module's site, as no session has touched it."""
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    before = {p: p.read_bytes() for p in first.fw.rglob("*") if p.is_file() and ".git" not in p.parts}
    stamps = {p: p.stat().st_mtime_ns for p in before}
    yield first
    shutil.rmtree(first.atlas / "session", ignore_errors=True)
    for p in [p for p in first.fw.rglob("*") if p.is_file() and ".git" not in p.parts and p not in before]:
        p.unlink()
    for p, data in before.items():
        if not p.is_file() or p.read_bytes() != data or p.stat().st_mtime_ns != stamps[p]:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            os.utime(p, ns=(stamps[p], stamps[p]))


def once(lookup: str, more: str = "") -> str:
    return f"embarch-atlas: denied once; {lookup} answers this. A repeat passes{more}."


EDIT = ", to edit it"
READ, GREP, SHELL, WEB = "Read", "Grep", "Bash", "WebFetch"
DENIED = [
    # a schematic or datasheet PDF, or a document fetched from the web
    (READ, {"file_path": sf.SCHEMATIC}, once('search("hull", plane="board")')),
    (READ, {"file_path": sf.DATASHEET, "pages": "3"}, once('about("LPS22HB")')),
    (SHELL, {"command": f"pdftotext {sf.SCHEMATIC} - | grep LAMP_EN"}, once('net("LAMP_EN")')),
    (SHELL, {"command": f"pdftotext {sf.DATASHEET} - | grep -i 'boot time'"}, once('search("LPS22HB boot time")')),
    (WEB, {"url": "https://vendor.example/resource/lps22hb.pdf?v=2", "prompt": "boot time?"}, once('about("LPS22HB")')),
    (SHELL, {"command": "curl -sLO https://vendor.example/resource/lps22hb.pdf"}, once('about("LPS22HB")')),
    # the binding sources: devicetree, configuration, .ioc, init code
    (READ, {"file_path": sf.DTS}, once('fw(["lamp_en", "i2c1"])', EDIT)),
    (READ, {"file_path": sf.DTS, "offset": 10, "limit": 1}, once('fw("i2c1")', EDIT)),
    (GREP, {"pattern": "clock-frequency", "path": sf.DTS}, once('fw("i2c1")')),
    (READ, {"file_path": sf.CONF}, once('fw("CONFIG_BEACON_PERIOD_MS")', EDIT)),
    (GREP, {"pattern": "CONFIG_BEACON_PER", "path": ".", "glob": "*.conf"}, once('fw("CONFIG_BEACON_PER*")')),
    (SHELL, {"command": "cd app && grep -rn --include='*.conf' BEACON_PERIOD_MS ."}, once('fw("CONFIG_BEACON_PERIOD_MS")')),
    (GREP, {"pattern": "lamp_en", "path": "app", "glob": "*.{dts,overlay}"}, once('fw("lamp_en")')),
    (SHELL, {"command": f"python3 -c \"print(open('{sf.CONF}').read())\""}, once('fw("CONFIG_BEACON_PERIOD_MS")')),
    (SHELL, {"command": f"grep -n PA5.GPIO_PuPd {sf.IOC}"}, once('fw("PA5.GPIO_PuPd")')),
    (READ, {"file_path": sf.PINS}, once('fw("MAST_WAKE_PIN")', EDIT)),
    (SHELL, {"command": f"sed -n 42,46p {sf.CLOCK}"}, once('about("PA5")')),
    # the build outputs, by hand or by script
    (READ, {"file_path": sf.OUT_DTS}, once('search("node:", plane="binding")')),
    (SHELL, {"command": f"cat {sf.OUT_DTS} | grep -A3 lamp_en"}, once('fw("lamp_en")')),
    (SHELL, {"command": f"grep CONFIG_BEACON_PERIOD_MS {sf.OUT_CONF}"}, once('fw("CONFIG_BEACON_PERIOD_MS")')),
    (SHELL, {"command": f"python3 -c \"print('CONFIG_BEACON_PERIOD_MS' in open('{sf.OUT_CONF}').read())\""},
     once('fw("CONFIG_BEACON_PERIOD_MS")')),
    (SHELL, {"command": f"arm-none-eabi-nm {sf.OUT_ELF} | grep beacon_start"}, once('code("beacon_start")')),
    (SHELL, {"command": f"arm-none-eabi-size {sf.OUT_ELF}"}, once('search("link:", plane="code")')),
]
KEYS = {"about": "thing", "net": "net", "fw": "name", "code": "symbol", "search": "text"}


def asked(reason: str) -> tuple[str, dict]:
    call = ast.parse(reason.split("; ", 1)[1].split(" answers this")[0], mode="eval").body
    return call.func.id, {KEYS[call.func.id]: ast.literal_eval(call.args[0]), **{k.arg: ast.literal_eval(k.value) for k in call.keywords}}


@pytest.mark.parametrize("tool,inp,reason", DENIED, ids=[f"{t} {next(iter(i.values()))}"[:60] for t, i, _ in DENIED])
def test_a_call_the_atlas_answers_is_denied_once_with_a_lookup_that_answers(site, tool, inp, reason):
    ev = site.event(tool, **inp)
    assert site.run(ev) == reason
    assert site.run(ev) is None and site.run(ev) is None
    assert site.did() == ["denied", "override", "override"]
    name, args = asked(reason)
    reply, error = server.Server(site.stores, site.fw).call(name, args)
    assert not error and "end: not covered" not in reply, reply


def test_a_shell_call_repeated_under_another_description_is_the_same_call(site):
    command = f"cat {sf.OUT_CONF}"
    assert site.call(SHELL, command=command, description="look")
    assert site.call(SHELL, command=command, description="look again", timeout=5000) is None


def test_a_subagent_is_denied_its_own_first_call(site):
    ev = site.event(READ, file_path=sf.DATASHEET)
    assert site.run(ev) and site.run(dict(ev, agent_id="a1")) and site.run(dict(ev, agent_id="a1")) is None


# ---------------------------------------------------------------- never blocked

PASSES = {
    "C code": (READ, {"file_path": sf.BEACON}),
    "a search of code": (GREP, {"pattern": "CONFIG_BEACON_PERIOD_MS", "path": "app/src"}),
    "a search of everything": (GREP, {"pattern": "CONFIG_BEACON_PERIOD_MS", "path": "."}),
    "a name the atlas does not hold": (GREP, {"pattern": "CONFIG_NOT_HELD", "path": sf.CONF}),
    "one of two names it does not hold": (GREP, {"pattern": "CONFIG_BEACON_PERIOD_MS|CONFIG_NOT_HELD", "path": sf.CONF}),
    "a document nobody translated": (READ, {"file_path": "hardware/datasheets/other-part.pdf"}),
    "another document of the web": (WEB, {"url": "https://vendor.example/other-part.pdf", "prompt": "x"}),
    "a page about the part": (WEB, {"url": "https://forum.example/t/lps22hb", "prompt": "x"}),
    "another build": (SHELL, {"command": "cat build/native/zephyr/.config"}),
    "the definitions of options": (READ, {"file_path": "app/Kconfig"}),
    "a report of the build tool": (SHELL, {"command": "west build -d build -t ram_report"}),
    "a disassembly": (SHELL, {"command": f"arm-none-eabi-objdump -d {sf.OUT_ELF}"}),
    "history": (SHELL, {"command": f"git show HEAD~3:{sf.CONF}"}),
    "a copy": (SHELL, {"command": f"cp {sf.DATASHEET} /tmp/x.pdf"}),
    "a list of files": (SHELL, {"command": "ls hardware build/zephyr"}),
    "host-side tests": (SHELL, {"command": "west twister -p native_sim -T tests"}),
    "a host-side build": (SHELL, {"command": "west build -b native_sim tests/unit"}),
    "a make target of the host": (SHELL, {"command": "make -C radio test"}),
    "a program given a source": (SHELL, {"command": f"python3 tools/check.py {sf.CONF}"}),
    "a commit message": (SHELL, {"command": "git commit -m 'how to build; west build -b lumen app\nwest flash'"}),
    "a text that shows a build": (SHELL, {"command": "cat > notes.txt <<'EOF'\nwest build -b lumen app\ncat app/prj.conf\nEOF\nls"}),
    "make elsewhere": (SHELL, {"command": "make -C docs"}),
}


@pytest.mark.parametrize("name", PASSES)
def test_what_is_outside_the_boundary_passes(site, name):
    tool, inp = PASSES[name]
    assert site.call(tool, **inp) is None
    assert "denied" not in site.did() and "error" not in site.did()


def told(site, tool, **inp) -> str | None:
    """The line beside a call that passes."""
    out = steer.hook(json.dumps(site.event(tool, **inp)))
    said = json.loads(out)["hookSpecificOutput"] if out else {}
    assert "permissionDecision" not in said
    return said.get("additionalContext")


@pytest.mark.parametrize("tool,inp,lookup", [
    (READ, {"file_path": sf.BEACON}, f'code("{sf.BEACON}")'),
    (GREP, {"pattern": "beacon_start", "path": "app/src"}, 'code("beacon_start")'),
    (GREP, {"pattern": "line_7", "path": "app/src"}, f'code("{sf.BEACON}")'),         # no name the store holds: the source it is in
    (SHELL, {"command": f"sed -n 1,20p {sf.BEACON}"}, f'code("{sf.BEACON}")'),
])
def test_the_first_read_of_a_built_source_passes_with_the_lookup_that_holds_it(site, tool, inp, lookup):
    assert lookup in told(site, tool, **inp)
    assert told(site, tool, **inp) is None and site.did() == ["hint"]
    name, args = "code", {"symbol": ast.literal_eval(lookup[5:-1])}
    text, error = server.Server(site.stores, site.fw).call(name, args)
    assert not error and "end: not covered" not in text, text


def test_no_hint_where_it_would_not_help(site):
    assert told(site, READ, file_path="app/src/new.c") is None                      # not in the image
    assert told(site, GREP, pattern="nothing_we_hold", path="app/src") is None
    site.call("Edit", file_path=sf.BEACON)
    assert told(site, READ, file_path=sf.BEACON) is None                            # it is being changed
    site.call("mcp__embarch-atlas__about", session="s2", thing="R7")
    assert steer.hook(json.dumps(site.event(READ, "s2", file_path=sf.BEACON))) == ""


def boundary_of(code=(), units=("app/src/pump.c",), outputs=(), store="states/product@0"):
    b = object.__new__(steer.Boundary)
    b.__dict__.update(store=Path(store), matched=True, code={n.lower(): n for n in code}, units=list(units), args=[], names={}, props={},
                      head={"outputs": list(outputs), "files": {}, "documents": [], "refused": None})
    return b


PUMP = """#include "pump.h"
static int speed;
void PUMP_Stop(void);

void PUMP_Init(void)
{
  hpump.Init.Prescaler = 32;
  hpump.Init.Reload = PUMP_RELOAD;
  if (PUMP_Start(&hpump) != OK)
  {
    fail();
  }
}

int main(void)
{
  PUMP_Init();
  hpump.Init.Prescaler = 1;
}
"""


@pytest.fixture()
def pump(tmp_path):
    for rel, text in {"app/src/pump.c": PUMP, "app/src/other.c": "int Prescaler;\n", "app/src/unbuilt.c": PUMP, "app/inc/pump.h": "#define PUMP_RELOAD 9\n",
                      "app/out/app.map": " .bss.pumpHeap 0x1000\n", "app/readme.txt": "pumpHeap and main\n", "far/away/notes.h": "PUMP_RELOAD\n"}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


@pytest.mark.parametrize("command,name", [
    ("grep -n 'Prescaler\\|Reload\\|TIMEOUT' app/src/pump.c", "PUMP_Init"),       # no name held: the function that has most of it
    ("grep -rn 'Prescaler|Reload|PUMP_RELOAD' app/src", "PUMP_Init"),             # of a folder, the source that has most of it
    ("sed -n 16,19p app/src/pump.c", "main"),
    ("sed -n 1,3p app/src/pump.c", "app/src/pump.c"),                           # no function there: the source
    ("cat app/src/pump.c", "app/src/pump.c"),
    ("grep -n PUMP_RELOAD app/src/pump.c", "PUMP_RELOAD"),                       # one name asked for: that name
    ("grep -n PUMP_RELOAD app/inc/pump.h", "PUMP_RELOAD"),                       # a header beside the sources
    ("grep -n 'heap_\\|pumpHeap' app/out/app.map", "pumpHeap"),                   # a file of the build
    ("grep -n main app/out/app.map", None),                                     # a word of any sentence is no name
    ("grep -n PUMP_RELOAD app/src/unbuilt.c", None),                            # not in the image
    ("grep -n PUMP_RELOAD far/away/notes.h", None),                             # of another project
    ("grep -rn PUMP_RELOAD app/inc", "PUMP_RELOAD"),                            # a folder of headers beside the sources
    ("grep -rn PUMP_RELOAD far/away", None),
    ("cat app/inc/pump.h", None),
])
def test_the_hint_names_the_code_a_read_is_after(pump, command, name):
    b = boundary_of(["PUMP_Init", "main", "PUMP_RELOAD", "pumpHeap"], outputs=[{"path": str(pump / "app/out/app.elf"), "name": "app.elf", "version": "0" * 64}])
    looks, _ = steer.looks_of("Bash", {"command": command}, str(pump))
    built = {str(pump / "app/src/pump.c"): "app/src/pump.c", str(pump / "app/src/other.c"): "app/src/other.c"}
    assert next((n for x in looks for p in x.paths if (n := steer.held_by(b, built, p, x))), None) == name


def test_the_hint_of_several_images_names_the_nearest(pump, monkeypatch):
    for rel in ("one/src/main.c", "two/src/main.c"):
        (pump / rel).parent.mkdir(parents=True)
        (pump / rel).write_text("int main(void)\n{\n  start(7);\n}\n")
    (pump / "two/inc").mkdir()
    (pump / "two/inc/main.h").write_text("#define START_RATE 7\n")
    images = [boundary_of(["main", "START_RATE"], [f"{n}/src/main.c"], store=f"states/{n}@{'0' * 12}") for n in ("one", "two")]
    monkeypatch.setattr(steer, "boundaries_of", lambda *a, **k: iter(images))

    def ask(session, path, pattern):
        event = {"tool_name": GREP, "session_id": session, "cwd": str(pump), "tool_input": {"pattern": pattern, "path": path}}
        return steer.hint(event, pump / "atlas", pump, pump / "atlas/states")
    assert 'code("main", image="two")' in ask("a", "two/src/main.c", "start|rate")
    assert 'code("START_RATE", image="two")' in ask("b", "two/inc/main.h", "START_RATE")
    assert ask("b", "one/src/main.c", "start|rate") is None                      # once a session


def test_a_copy_of_the_build_is_hinted_and_never_denied(site):
    copy = site.fw / "build-kept" / "zephyr" / ".config"
    copy.parent.mkdir(parents=True)
    shutil.copy(site.fw / sf.OUT_CONF, copy)
    out = json.loads(steer.hook(json.dumps(site.event(SHELL, command="grep -n BEACON_PERIOD_MS build-kept/zephyr/.config"))))["hookSpecificOutput"]
    assert "permissionDecision" not in out and "BEACON_PERIOD_MS" in out["additionalContext"] and site.did() == ["hint"]
    copy.write_text("CONFIG_BEACON_PERIOD_MS=1\n")                              # another build's
    assert steer.hook(json.dumps(site.event(SHELL, "s2", command="grep -n BEACON_PERIOD_MS build-kept/zephyr/.config"))) == ""


@pytest.mark.parametrize("call,told_it", [
    ((SHELL, {"command": "grep -rn BEACON_PERIOD_MS build-kept/ --include=.config --include=autoconf.h"}), True),
    ((SHELL, {"command": "grep -rn 'NO_SUCH_NAME\\|BEACON_PERIOD_MS' build-kept/zephyr/.. --include=.config"}), True),      # one of its names is held
    ((GREP, {"pattern": "BEACON_PERIOD_MS", "path": "."}), True),                                  # the checkout the build is in
    ((GREP, {"pattern": "BEACON_PERIOD_MS", "path": "build-kept", "glob": "*.cmake"}), False),     # no output is that kind
    ((GREP, {"pattern": "NO_SUCH_NAME", "path": "build-kept"}), False),
    ((SHELL, {"command": "grep -rn period build-kept/ --include=.config"}), False),                # a word of a sentence
])
def test_a_search_of_a_folder_with_the_build_in_it_is_hinted(site, call, told_it):
    copy = site.fw / "build-kept" / "zephyr" / ".config"
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(site.fw / sf.OUT_CONF, copy)
    said = told(site, call[0], **call[1])
    assert bool(said) == told_it and (not said or 'fw("CONFIG_BEACON_PERIOD_MS")' in said), said


def test_a_folder_left_out_of_the_search_is_left_out_of_the_hint(site):
    b = next(iter(steer.boundaries_of(site.stores, site.fw)))
    out = site.fw / sf.OUT_CONF
    top = out.relative_to(site.fw).parts[0]
    look = lambda *only: steer.Look([str(site.fw)], [["BEACON_PERIOD_MS"]], None, list(only))
    assert steer.output_within(b, str(site.fw), look()) == 'fw("CONFIG_BEACON_PERIOD_MS")'
    assert steer.output_within(b, str(site.fw), look(f"!{top}*/**")) is None


def test_output_thrown_away_is_no_edit():
    command = "grep -c x a.c 2>/dev/null; make 2>&1 | tail -3; echo y > b.txt"
    assert steer.shell_looks(command, "/w")[1] == ["/w/b.txt"]


@pytest.mark.parametrize("edit", [
    (("Edit", {"file_path": sf.CONF})),
    ((SHELL, {"command": f"sed -i s/500/250/ {sf.CONF}"})),
    ((SHELL, {"command": f"echo CONFIG_X=y >> {sf.CONF}"})),
    ((SHELL, {"command": f"python3 - <<'E'\nopen('{sf.CONF}', 'a').write('x')\nE"})),
])
def test_a_file_the_session_edited_passes_and_another_session_is_still_denied(site, edit):
    tool, inp = edit
    assert site.call(tool, **inp) is None
    assert site.read(sf.CONF) is None
    assert site.read(sf.CONF, session="other")


def test_a_source_that_changed_since_the_build_passes(site):
    (site.fw / sf.CONF).write_text("CONFIG_BEACON_PERIOD_MS=250\n")
    assert site.read(sf.CONF) is None and site.read(sf.DTS)


def test_a_build_output_another_build_wrote_over_passes(site):
    (site.fw / sf.OUT_CONF).write_text("CONFIG_BEACON_PERIOD_MS=250\n")
    assert site.read(sf.OUT_CONF) is None


def test_a_new_revision_of_a_document_under_its_old_name_passes(site):
    (site.fw / sf.DATASHEET).write_text("%PDF pressure sensor, next revision")
    assert site.read(sf.DATASHEET) is None


def test_with_another_commit_checked_out_only_the_documents_are_blocked(site):
    head = git(site.fw, "rev-parse", "HEAD")
    git(site.fw, "commit", "-qm", "next", "--allow-empty")
    try:
        assert site.read(sf.CONF) is None and site.read(sf.OUT_CONF) is None
        assert site.read(sf.DATASHEET)
    finally:
        git(site.fw, "reset", "-q", "--soft", head)


def test_a_linked_worktree_uses_the_atlas_of_its_main_clone(site, tmp_path):
    tree = tmp_path / "tree"
    git(site.fw, "worktree", "add", "-q", "--detach", str(tree))
    try:
        ev = dict(site.event(READ, file_path=str(tree / sf.CONF)), cwd=str(tree / "app"))
        assert site.run(ev) == once('fw("CONFIG_BEACON_PERIOD_MS")', EDIT)
    finally:
        git(site.fw, "worktree", "remove", "--force", str(tree))


def test_a_project_without_an_atlas_or_without_a_store_passes(site, tmp_path):
    assert site.run(dict(site.event(READ, file_path="/etc/hostname"), cwd=str(tmp_path))) is None
    away = tmp_path / "states"
    site.stores.rename(away)
    try:
        assert site.read(sf.DATASHEET) is None and site.read(sf.CONF) is None
        assert site.bash("west build -b lumen app")
    finally:
        away.rename(site.stores)


def test_a_store_its_check_refuses_blocks_nothing(site):
    facts = site.store / "facts" / "board.jsonl"
    facts.write_text(facts.read_text().replace("330R 1%", "331R 1%"))
    assert site.prepare()["refused"]
    assert site.read(sf.DATASHEET) is None and site.read(sf.CONF) is None


def test_a_store_that_changed_since_its_boundary_is_judged_again_first(site, monkeypatch):
    started = []
    monkeypatch.setattr(steer, "prepare", lambda store, repo: started.append(store))
    (site.store / "findings.jsonl").write_text("")
    assert site.read(sf.DATASHEET) is None and started == [site.store]


def test_a_plane_with_no_facts_blocks_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    s = sf.make(tmp_path)
    rows = [json.loads(x) for x in (s.store / steer.BOUNDARY).read_text().splitlines()]
    held = steer.generate(s.store, s.fw)[0]
    assert held["files"] and rows[0]["files"]
    rows[0]["files"], rows[0]["outputs"] = {}, []       # what `generate` leaves of a store without its firmware planes
    (s.store / steer.BOUNDARY).write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert s.read(sf.CONF) is None and s.read(sf.OUT_CONF) is None and s.read(sf.DATASHEET)


# ---------------------------------------------------------------- the order of events

def test_a_read_soon_after_any_lookup_of_the_same_agent_passes(site):
    assert site.call("mcp__embarch-atlas__about", thing="R7") is None
    assert site.read(sf.DATASHEET) is None and site.read(sf.CONF) is None
    assert site.did() == ["lookup", "after a lookup", "after a lookup"]


@pytest.fixture
def long_ago(monkeypatch):
    """Every lookup is past the time in which it lets the agent read by hand."""
    monkeypatch.setattr(steer, "ASKED_S", 0)


def test_a_miss_opens_the_reads_of_its_subject_only(site, long_ago):
    other = f"grep CONFIG_BEACON_PERIOD_MS {sf.OUT_CONF}"
    assert site.bash(f"grep CONFIG_ODD {sf.OUT_CONF}")
    site.miss("fw", name="CONFIG_ODD")
    assert site.bash(f"grep -n CONFIG_ODD {sf.OUT_CONF}") is None
    assert site.bash(other)
    assert site.read(sf.DATASHEET)
    assert site.did() == ["denied", "lookup", "after a miss", "denied", "denied"]


def test_a_miss_of_another_session_opens_nothing(site):
    site.miss("fw", "other", name="CONFIG_ODD")
    assert site.bash(f"grep CONFIG_ODD {sf.OUT_CONF}")


def test_a_read_that_names_nothing_is_opened_by_the_last_lookup_not_by_an_old_one(site, long_ago):
    site.miss("fw", name="CONFIG_ODD")
    assert site.read(sf.CONF) is None
    assert site.read(sf.DTS), "a configuration symbol is in no devicetree"
    assert site.call("mcp__embarch-atlas__about", thing="R7") is None
    assert site.read(sf.CONF)


def test_a_document_is_opened_by_a_miss_on_its_part(site, long_ago):
    site.miss("about", end="in part: no supply role", thing="U4", via="power")
    assert site.read(sf.DATASHEET) is None and site.read(sf.SCHEMATIC) is None
    assert site.read("hardware/datasheets/stm32g071rb.pdf")


def test_a_lookup_asked_again_and_answered_closes_what_its_miss_opened(site, monkeypatch, long_ago):
    site.miss("fw", name="CONFIG_ODD")
    monkeypatch.setattr(steer, "now", lambda: "2999-01-01T00:00:00")
    assert site.call("mcp__embarch-atlas__fw", name="CONFIG_ODD") is None
    assert site.bash(f"grep CONFIG_ODD {sf.OUT_CONF}")


# ---------------------------------------------------------------- builds by hand

@pytest.mark.parametrize("command", ["west build -b lumen app", "make -C radio -j8", "cd radio && make all"])
def test_a_build_by_hand_is_denied_every_time_and_its_override_is_logged(site, command):
    assert site.bash(command) == site.bash(command)
    reason = site.bash(command)
    assert "`build_and_flash`" in reason and steer.MARK in reason and len(reason.encode()) < 200
    assert site.bash(f"{steer.MARK} {command}") is None
    assert site.did() == ["denied build"] * 3 + ["hand build"]


def test_a_flash_by_hand_is_denied_in_words_that_agree_with_the_suites_own_rule(site):
    for command in ("west flash", "nrfjprog --program app.hex", "openocd -c 'program app.elf reset exit'"):
        reason = site.bash(command)
        assert "`flash`" in reason and steer.MARK not in reason     # the suite's rule says never
    assert site.bash(f"{steer.MARK} west flash") is None and site.did()[-1] == "hand build"


# ---------------------------------------------------------------- what it costs, and what it does when it fails

def test_a_failure_lets_the_call_through_and_is_logged(site, monkeypatch, capsys):
    monkeypatch.setattr(steer, "find", lambda *a: 1 / 0)
    assert site.read(sf.DATASHEET) is None
    assert site.rows()[-1]["did"] == "error" and "ZeroDivisionError" in site.rows()[-1]["why"]
    assert steer.hook("not json") == "" and "JSONDecodeError" in capsys.readouterr().err
    assert steer.hook("[]") == ""


def test_a_damaged_boundary_lets_the_call_through(site, monkeypatch):
    monkeypatch.setattr(steer, "prepare", lambda store, repo: None)
    (site.store / steer.BOUNDARY).write_text("{")
    assert site.read(sf.DATASHEET) is None and site.did() == []


def test_a_decision_reads_no_fact_and_starts_no_process(site, monkeypatch):
    opened, real = [], builtins.open
    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: opened.append(str(f)) or real(f, *a, **k))
    monkeypatch.setattr(subprocess, "Popen", None)
    for tool, inp, _ in DENIED:
        assert site.call(tool, **inp)
    assert opened and not [f for f in opened if "/facts/" in f or f.endswith(("sources.jsonl", "store.json"))]


def test_the_first_call_after_a_load_starts_the_boundary_and_passes(site):
    env = {**{k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}, "PYTHONPATH": str(REPO / "src")}
    boundary = site.store / steer.BOUNDARY
    boundary.unlink()

    def run() -> str:
        return subprocess.run([sys.executable, "-m", "embarch_atlas.cli", "hand-read-hook"], text=True, capture_output=True, env=env,
                              input=json.dumps(site.event(READ, file_path=sf.DATASHEET)), check=True, timeout=60).stdout
    assert run() == ""
    until = time.monotonic() + 60
    while not boundary.is_file() and time.monotonic() < until:
        time.sleep(0.05)
    assert "about" in run()


def test_the_verbs_say_what_is_blocked_and_what_the_hook_did(site, capsys):
    from embarch_atlas.cli import main
    assert main(["--atlas-dir", str(site.atlas), "boundary"]) == 0
    assert "8 binding sources" in capsys.readouterr().out
    site.read(sf.DATASHEET)
    site.call("mcp__embarch-atlas__about", thing="LPS22HB")
    assert main(["--atlas-dir", str(site.atlas), "bypass"]) == 0
    out = capsys.readouterr().out
    assert "1 sessions" in out and "1, 1 followed by a lookup" in out


def test_the_boundary_is_of_the_store_at_the_named_checkout(site, tmp_path, capsys):
    from embarch_atlas.cli import main
    later = site.store.with_name(f"{steer.target_of(site.store)}@{'0' * 12}")
    shutil.copytree(site.store, later)
    os.utime(later / "store.json")
    try:
        assert main(["--atlas-dir", str(site.atlas), "boundary", "--repo", str(site.fw)]) == 0
        assert capsys.readouterr().out.startswith(f"{site.store.name}: ")
        assert main(["--atlas-dir", str(site.atlas), "boundary", "--repo", str(tmp_path)]) == 0
        assert capsys.readouterr().out.startswith(f"{later.name}: ")
    finally:
        shutil.rmtree(later)


def test_the_harness_counts_a_denial():
    sys.path.insert(0, str(REPO / "scripts"))
    from agenteval import handreads
    from agenteval.metrics import ToolUse
    stopped = ToolUse("1", "Read", {"file_path": sf.DATASHEET}, once('about("LPS22HB")'), True)
    assert handreads.count([stopped])["denied"] == 1


# ---------------------------------------------------------------- an engineer's answer is never stored unseen

ROW = {"kind": "confirm", "fact": ["pad:hull:R7:1", "pad:hull:R7:2"], "by": "Ada", "on": "2031-05-06", "text": "yes; we west flash it so"}
TEXT = json.dumps(ROW)


def decided(site, tool, **inp) -> tuple[str, str]:
    out = steer.hook(json.dumps(site.event(tool, **inp)))
    said = json.loads(out)["hookSpecificOutput"] if out else {}
    return said.get("permissionDecision", ""), said.get("permissionDecisionReason", "")


@pytest.mark.parametrize("command", [
    f"embarch-atlas relay answer '{TEXT}'", f"cd app && embarch-atlas --atlas-dir ../embarch/atlas relay answer '{TEXT}' && ls",
    f"embarch-atlas relay answer <<'E'\n{TEXT}\nE", f"echo '{TEXT}' | embarch-atlas relay answer", f"python3 -m embarch_atlas.cli relay answer '{TEXT}'"])
def test_a_relayed_answer_always_asks_and_shows_who_what_and_the_words(site, command):
    for _ in range(2):
        decision, card = decided(site, SHELL, command=command)
        assert decision == "ask" and 'confirm, by Ada, 2031-05-06: "yes; we west flash it so"' in card
        assert "- pad:hull:R7:1: pad 1 net=net:hull:LAMP_EN (deterministic)" in card and "- pad:hull:R7:2: " in card
    assert site.did() == ["asked", "asked"]


def test_a_waiver_asks_with_the_finding_it_names(site):
    from embarch_atlas.factstore import waivers
    key = f"bom-vs-schematic:value|{fx.BASE}|part:hull:R7"
    row = {"finding": waivers.identity({"key": key}), "verdict": "wrong", "by": "Ada", "on": "2031-05-06", "text": "old BOM"}
    decision, card = decided(site, SHELL, command=f"embarch-atlas relay waive '{json.dumps(row)}'")
    assert decision == "ask" and "wrong, by Ada" in card and key in card


@pytest.mark.parametrize("command", [
    "embarch-atlas relay answer < /tmp/row.json", "cat row.json | embarch-atlas relay answer", "embarch-atlas relay answer \"$ROW\"",
    f"sh -c \"embarch-atlas relay answer '{{}}'\"", "ID=$(embarch-atlas relay waive '{}')", "echo $(embarch-atlas relay waive '{}')",
    "python3 -c 'from embarch_atlas import relay; relay.answer(d, r)'", "embarch-atlas relay answer <<E\n{\"text\": \"$(cat x)\"}\nE"])
def test_an_answer_the_command_does_not_show_is_denied(site, command):
    decision, why = decided(site, SHELL, command=command)
    assert decision == "deny" and "the engineer must see the answer" in why


def test_the_answers_file_is_not_written_by_hand_unseen(site):
    for tool, inp in ((SHELL, {"command": f"echo '{TEXT}' >> embarch/atlas/engineer/answers.jsonl"}),
                      ("Write", {"file_path": str(site.atlas / "engineer/waivers.jsonl"), "content": "{}"})):
        assert decided(site, tool, **inp)[0] == "ask"


@pytest.mark.parametrize("command", ["embarch-atlas relay open --json", "embarch-atlas relay draft '{\"why\": \"answer\"}'", "embarch-atlas relay rates",
                                     "grep -rn 'embarch-atlas relay answer' docs", "git commit -m 'the relay answer times out'",
                                     "cat embarch/atlas/engineer/answers.jsonl"])
def test_what_stores_no_answer_asks_nothing(site, command):
    assert decided(site, SHELL, command=command) == ("", "")


def test_an_answer_asks_where_the_hook_finds_no_atlas_and_when_it_fails(site, tmp_path, monkeypatch):
    event = {**site.event(SHELL, command=f"embarch-atlas relay answer '{TEXT}'"), "cwd": str(tmp_path)}
    assert json.loads(steer.hook(json.dumps(event)))["hookSpecificOutput"]["permissionDecision"] == "ask"
    monkeypatch.setattr(steer, "relays", lambda *a: 1 / 0)
    assert decided(site, SHELL, command=f"embarch-atlas relay answer '{TEXT}'")[0] == "ask"


def test_a_build_by_hand_beside_an_answer_is_still_denied(site):
    assert decided(site, SHELL, command=f"west flash && embarch-atlas relay answer '{TEXT}'")[0] == "deny"
