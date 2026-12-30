from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from embarch_atlas import cli
from embarch_atlas import labelhook as hook
from embarch_atlas.factstore import formats
from test_label import NET, PAD, call, entry, ev, record, said


@pytest.fixture
def ad(tmp_path):
    root = tmp_path / "fw" / "embarch" / "atlas"
    root.mkdir(parents=True)
    (root / "atlas.toml").write_text("")
    return root


def after(ad, rec, session="s-1", prompt="p-1", agent=None, write=True, reply=None):
    if write:
        formats.write(ad, "printed", rec, id=rec["id"])
    event = {"hook_event_name": "PostToolUse", "session_id": session, "prompt_id": prompt, "tool_name": "mcp__embarch-atlas__net",
             "tool_response": [{"type": "text", "text": reply or f"{PAD} | pr-ffffffffffff in a row\n-- weakest: - | {rec['id']}"}]}
    hook.after_call(ad, {**event, "agent_id": agent} if agent else event)


def stop(ad, message=PAD, session="s-1", prompt="p-1", running=(), **more):
    out = hook.end_of_turn(ad, {"hook_event_name": "Stop", "session_id": session, "prompt_id": prompt, "last_assistant_message": message,
                                "background_tasks": [{"id": i, "type": "subagent"} for i in running], **more})
    return out and out["systemMessage"]


def test_a_call_goes_in_the_ledger_and_the_turn_shows_its_label(ad):
    r = record(entry(PAD))
    after(ad, r)
    assert formats.rows(ad, "ledger", session="s-1") == [{"session": "s-1", "agent": None, "record": {**r, "joins": [], "whole": False}}]
    assert formats.errors("ledger", formats.rows(ad, "ledger", session="s-1")[0]) == []
    assert stop(ad) == "atlas label: deterministic"


def test_the_paths_are_the_contracts(ad):
    r = record(entry(PAD))
    after(ad, r)
    assert formats.path(ad, "ledger", session="s-1").is_file()
    assert hook.lb.read_record(ad, r["id"]) == json.loads(formats.path(ad, "printed", id=r["id"]).read_text())


def test_a_turn_without_an_atlas_call_shows_nothing(ad):
    assert stop(ad) is None and not (ad / "session").exists()
    after(ad, record(entry(PAD)))
    assert stop(ad)
    assert stop(ad, prompt="p-2") is None


def test_a_turn_that_another_hook_continues_shows_its_label_again(ad):
    after(ad, record(entry(PAD)), agent="a1")
    assert stop(ad) and stop(ad, stop_hook_active=True)


def test_two_sessions_at_once_do_not_see_each_others_replies(ad):
    after(ad, record(entry(PAD)), "s-1")
    after(ad, record(entry(NET), n=2), "s-2")
    assert stop(ad, PAD, "s-1") == "atlas label: deterministic"
    assert "llm-unverified" in stop(ad, PAD, "s-2")


def test_a_resumed_session_keeps_what_it_printed_and_a_forked_one_starts_over(ad):
    after(ad, record(entry(PAD)))
    stop(ad)
    after(ad, record(entry(NET), n=2), prompt="p-9")
    assert stop(ad, f"{PAD} {NET}", prompt="p-9") == "atlas label: deterministic"
    after(ad, record(entry(NET), n=2), session="fork")
    assert "llm-unverified" in stop(ad, f"{PAD} {NET}", session="fork")


def test_a_background_subagents_lookup_counts_in_the_turn_that_gets_its_report(ad):
    assert stop(ad, "started", running=["a1"]) is None
    after(ad, record(entry(PAD)), agent="a1")                                       # still under the prompt that started it
    assert stop(ad, "something else", prompt="p-2", running=["a1"]) is None         # it has not reported yet
    assert stop(ad, PAD, prompt="p-3") == "atlas label: deterministic"
    assert stop(ad, PAD, prompt="p-4") is None


def test_a_reply_whose_record_is_missing_or_damaged_takes_the_trust_away(ad):
    after(ad, record(entry(PAD)))
    after(ad, record(entry(NET), n=2), write=False)
    assert "1 of the session's records is missing or damaged" in stop(ad)
    (ad / "session" / "printed" / "pr-000000000003.json").write_text('{"id": ')
    after(ad, record(entry(NET), n=3), session="s-2", write=False)
    assert "llm-unverified" in stop(ad, session="s-2")


def test_a_reply_without_an_id_prints_nothing_that_counts(ad):
    after(ad, record(entry(PAD)), reply=f"{PAD} | x\n-- weakest: deterministic")
    assert not formats.path(ad, "ledger", session="s-1").exists()
    assert "llm-unverified" in stop(ad) and PAD in stop(ad)


def test_a_missing_or_damaged_ledger_is_unverified(ad):
    after(ad, record(entry(PAD)))
    ledger = formats.path(ad, "ledger", session="s-1")
    whole = ledger.read_bytes()
    for damage in (whole[:50], whole + b'{"half', b"\xff\xfe\n", b"[1]\n"):
        ledger.write_bytes(damage)
        assert stop(ad).startswith("atlas label: llm-unverified; ")
    ledger.unlink()
    assert "no reply is on record" in stop(ad)
    ledger.mkdir()
    assert "llm-unverified" in stop(ad)


def test_a_folder_that_cannot_be_written_falls_back_on_the_transcript(ad, tmp_path, monkeypatch):
    monkeypatch.setattr(hook, "_writable", lambda p: False)
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(call("x\n-- y") + [said(PAD)]))
    assert "llm-unverified" in stop(ad, transcript_path=str(path))
    path.write_text("\n".join([ev("user", {"type": "text", "text": "hi"}), said(PAD)]))
    assert stop(ad, transcript_path=str(path)) is None
    assert stop(ad) is None


def run(monkeypatch, capsys, text):
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    code = cli.main(["label-hook"])
    return code, capsys.readouterr().out


def test_the_verb_never_fails_and_says_nothing_it_need_not(ad, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    (ad / "session").write_text("a file where the folder goes")
    fw = str(ad.parents[1])
    for event in ("", "not json", "[]", "{}", json.dumps({"hook_event_name": "Stop", "cwd": str(tmp_path), "session_id": "s"}),
                  json.dumps({"hook_event_name": "PostToolUse", "cwd": fw, "session_id": "s", "tool_response": {"odd": 1}}),
                  json.dumps({"hook_event_name": "Stop", "cwd": fw, "session_id": "../../x"}),
                  json.dumps({"hook_event_name": "Stop", "cwd": fw, "session_id": "s", "last_assistant_message": None})):
        assert run(monkeypatch, capsys, event) == (0, ""), event


def test_the_verb_shows_the_line_and_never_makes_the_agent_go_on(ad, monkeypatch, capsys):
    (ad.parents[1] / "app").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(ad.parents[1] / "app"))
    after(ad, record(entry(PAD)))
    event = {"hook_event_name": "Stop", "session_id": "s-1", "prompt_id": "p-1", "cwd": "/", "last_assistant_message": PAD}
    code, out = run(monkeypatch, capsys, json.dumps(event))
    assert code == 0 and json.loads(out) == {"systemMessage": "atlas label: deterministic"}


def test_a_linked_worktree_uses_the_main_clones_atlas(ad, tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    fw = ad.parents[1]
    git = ["git", "-C", str(fw), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", "--detach", str(tmp_path / "wt")], check=True)
    assert hook.find_atlas({"cwd": str(tmp_path / "wt")}) == ad
    assert hook.find_atlas({"cwd": str(tmp_path)}) is None


def test_calls_that_end_together_all_reach_the_ledger(ad):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: after(ad, record(*[entry(PAD)] * 40, n=n)), range(60)))
    assert len({r["record"]["id"] for r in formats.rows(ad, "ledger", session="s-1")}) == 60


def test_the_after_call_hook_loads_no_contract_and_no_schema(ad):
    code = ("import io, json, sys; from embarch_atlas import cli; sys.stdin = io.StringIO(json.dumps({'hook_event_name': 'PostToolUse',"
            f"'session_id': 's', 'cwd': {str(ad)!r}, 'tool_response': 'x'}})); cli.main(['label-hook']);"
            "print([m for m in ('tomllib', 'jsonschema', 'embarch_atlas.factstore.store', 'subprocess') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         env={"PYTHONPATH": str(Path(hook.__file__).parents[1])})
    assert out.stdout.strip() == "[]" and (ad / "session" / "ledger" / "s.turns").is_file()
