"""What a stored run's stream says of its answer: the computed label, the one the engineer would see, and the bytes each lookup gave
back. The label the agent wrote is never read here."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from . import byhand
from . import metrics as met
from .sandbox import DEFAULT_ATLAS_REL

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from embarch_atlas import label as lb  # noqa: E402

NO_CALL, NO_STREAM = "no atlas call in the turn", "the run's stream is gone"
NO_ROW = ("the answer cites nothing", "no reply is on record for this session")
FRESH_UNKNOWN = "freshness not known"


def attempt_dir(results: Path, rec: dict) -> Path:
    return Path(results) / "runs" / rec["run_id"] / f"a{rec.get('attempt') or 1}"


def atlas_of(run_dir: Path, atlas_rel: str = DEFAULT_ATLAS_REL) -> Path:
    """The atlas folder as the run left it, where its server wrote what each reply printed."""
    copied = run_dir / "copy" / "repo" / atlas_rel
    return copied if copied.is_dir() else run_dir / "upper" / "atlas"


def computed(lines: list[str], message: str, atlas_dir: Path, server: str = byhand.ATLAS_SERVER, question: str | None = None) -> dict:
    if server != byhand.ATLAS_SERVER:
        lines = [x.replace(f'"mcp__{server}__', f'"{lb.PREFIX}') for x in lines]
    got = lb.transcript(lines, atlas_dir, message or None, question)
    if got is None:
        return {"label": None, "why": NO_CALL}
    backed = any(c not in got.unprinted for c in lb.cites(message)) and not any(n in NO_ROW for n in got.notes)
    return {"label": got.label, "why": why(got), "backed": backed, "stale": list(got.stale), "unprinted": list(got.unprinted),
            "freshness": backed and not any(n.startswith(FRESH_UNKNOWN) for n in got.notes)}


def why(got: lb.Label) -> str:
    said = [n for n in got.notes if not n.startswith(FRESH_UNKNOWN)]
    if got.unprinted:
        said.append(f"{len(got.unprinted)} cited, not printed by the atlas in the run")
    return "; ".join(said) or f"every cite was printed, and the weakest cited row is {got.label}"


def lookup_bytes(s: met.Stream, server: str = byhand.ATLAS_SERVER) -> dict[str, int]:
    out: Counter = Counter()
    for tu in s.tool_uses:
        if byhand.is_lookup(tu.name, tu.input, server):
            out[byhand.lookup_name(tu.name, tu.input, server)] += len(tu.result.encode())
    return dict(out)


def of_run(results: Path, rec: dict, server: str = byhand.ATLAS_SERVER, atlas_rel: str = DEFAULT_ATLAS_REL) -> dict:
    """`label` and `lookup_bytes` of one stored attempt, read again from its stream; as stored when the stream is gone."""
    run_dir = attempt_dir(results, rec)
    try:
        lines = (run_dir / "stream.jsonl").read_text(errors="replace").splitlines()
    except OSError:
        return {"label": rec.get("label") or {"label": None, "why": NO_STREAM, "lost": True},
                "lookup_bytes": (rec.get("metrics") or {}).get("lookup_bytes")}
    s = met.parse(lines)
    asked = run_dir / "question.txt"        # `claude -p` leaves the prompt out of its stream; a session's transcript holds it
    question = asked.read_text(errors="replace") if asked.is_file() else None
    return {"label": computed(lines, s.final_text(), atlas_of(run_dir, atlas_rel), server, question), "lookup_bytes": lookup_bytes(s, server)}
