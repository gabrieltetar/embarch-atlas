"""The label's two hooks: after an atlas call, add its printed record to the session's ledger; at the end of the turn, show the
label. One verb, `embarch-atlas label-hook`, told apart by the event's `hook_event_name`. Package P6.

It runs after every atlas call and every turn of every project, so it loads the contract only when there is a label to compute,
and it never fails: an error costs the label its trust, not the engineer his turn."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterator, Mapping

from . import label as lb
from . import support

SESSION = re.compile(r"^[A-Za-z0-9_-]+$")


def _ledger(atlas_dir: Path, event: Mapping[str, Any]) -> Path | None:
    session = str(event.get("session_id") or "")
    return Path(atlas_dir) / "session" / "ledger" / f"{session}.jsonl" if SESSION.match(session) else None


def _add(path: Path, row: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    with open(path, "ab", buffering=0) as f:        # one write a line: calls that end together never mix their lines
        f.write(text.encode("utf-8"))


def _rows(path: Path) -> Iterator[dict | None]:
    """A file's rows, None for a damaged one."""
    if not path.is_file():
        return
    for raw in path.read_bytes().split(b"\n"):
        if raw.strip():
            try:
                row = json.loads(raw)
            except ValueError:
                row = None
            yield row if isinstance(row, dict) else None


def after_call(atlas_dir: Path, event: Mapping[str, Any]) -> None:
    """PostToolUse: find the record's id in the reply's footer and add the record to the ledger of the event's session. The call goes in
    `<session>.turns` beside it, with the id of a record that could not be read: the ledger's rows name no turn."""
    ledger = _ledger(atlas_dir, event)
    if ledger is None:
        return
    reply = lb.text_of(event.get("tool_response"))
    rid = lb.record_id(reply)
    record = lb.read_record(atlas_dir, rid) if rid else None
    agent = event.get("agent_id")
    _add(ledger.with_suffix(".turns"), {"call": event.get("prompt_id"), "agent": agent, **({"lost": rid} if rid and not record else {})})
    if record:
        _add(ledger, {"session": event["session_id"], "agent": agent, "record": support.kept(record, reply)})


def _called(turns: list[dict | None], event: Mapping[str, Any]) -> bool:
    """Whether the turn that ends rests on an atlas call: one of its own, or one of a subagent that has reported since the last turn
    ended. A background subagent's calls carry the prompt that started it, and its report comes in a later turn."""
    prompt, running = event.get("prompt_id"), _running(event)
    waiting: set[str] = set()
    for row in turns:
        if row is None:
            return True             # a damaged line may have been this turn's call
        if "stop" in row:
            if row.get("called") and row["stop"] == prompt:
                return True         # another hook made the agent go on: the same turn ends again
            waiting &= set(row.get("running") or [])
        elif row.get("agent"):
            waiting.add(row["agent"])
        elif row.get("call") == prompt:
            return True
    return bool(waiting - running)


def _running(event: Mapping[str, Any]) -> set[str]:
    return {str(t.get("id")) for t in event.get("background_tasks") or [] if isinstance(t, Mapping)}


def _turn(event: Mapping[str, Any]) -> lb.Turn | None:
    try:
        with open(event["transcript_path"], encoding="utf-8", errors="replace") as f:
            return lb.read_turn(f)
    except (OSError, KeyError, TypeError):
        return None


def _called_by_transcript(event: Mapping[str, Any]) -> bool:
    turn = _turn(event)
    return turn is not None and turn.called


def end_of_turn(atlas_dir: Path, event: Mapping[str, Any]) -> dict | None:
    """Stop: the hook's reply with the label line, or None when the turn made no atlas call."""
    ledger = _ledger(atlas_dir, event)
    if ledger is None:
        return None
    log = ledger.with_suffix(".turns")
    try:
        turns = list(_rows(log))
        if turns:
            called = _called(turns, event)
            _add(log, {"stop": event.get("prompt_id"), "running": sorted(_running(event)), "called": called})
        else:                       # no call was logged: true, unless the log cannot be kept
            called = not _writable(log) and _called_by_transcript(event)
    except OSError:
        turns, called = [], _called_by_transcript(event)
    if not called:
        return None
    try:
        records = [row and row.get("record") for row in _rows(ledger)] + [None for t in turns if t is None or t.get("lost")]
        turn = _turn(event)
        result = lb.label(str(event.get("last_assistant_message") or ""), records, turn.prompt if turn else None)
    except Exception as e:
        result = lb.Label(lb.UNVERIFIED, (), (), (f"the label could not be computed ({type(e).__name__})",))
    return {"systemMessage": lb.line(result)}


def _writable(path: Path) -> bool:
    there = next(p for p in path.parents if p.exists())
    return os.access(there, os.W_OK | os.X_OK)


def find_atlas(event: Mapping[str, Any]) -> Path | None:
    """The project's atlas folder: from where the session started, as its server found it, else from where the agent now is."""
    for start in (os.environ.get("CLAUDE_PROJECT_DIR"), event.get("cwd")):
        if not start:
            continue
        here = Path(start)
        for d in (here, *here.parents):
            if (d / "embarch" / "atlas" / "atlas.toml").is_file():
                return d / "embarch" / "atlas"
            if (d / ".git").is_file():          # a linked worktree: the atlas may be in the main clone only
                from . import common
                found = common.main_clone_atlas(d)
                if found and (found / "atlas.toml").is_file():
                    return found
    return None


def main(argv: list[str] | None = None) -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        given = argv[1] if argv and len(argv) > 1 and argv[0] == "--atlas-dir" else None
        atlas_dir = Path(given) if given else find_atlas(event)
        if atlas_dir is None:
            return 0
        if event.get("hook_event_name") == "PostToolUse":
            after_call(atlas_dir, event)
        elif event.get("hook_event_name") == "Stop":
            reply = end_of_turn(atlas_dir, event)
            if reply:
                print(json.dumps(reply, ensure_ascii=False))
    except Exception as e:                      # exit 0: Claude Code shows any other code to the engineer
        print(f"embarch-atlas label-hook: {type(e).__name__}: {e}", file=sys.stderr)
    return 0
