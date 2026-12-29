from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from . import answer as answer_mod
from . import golden as golden_mod
from . import grade as grade_mod

ADDRESS = re.compile(r"\b(hw|net|pin|dt|fact|reg|cfg|code|grp|feat|sw|pad|claim|file|type):[\w@.:#/+-]+")
KINDS = ("hw", "net", "pin", "dt", "pad", "reg", "type", "periph", "cfg", "fact", "code", "grp", "feat", "sw", "claim")
PREFIXED = re.compile(r"\b(" + "|".join(KINDS) + r"):([\w@.:#/+-]*[\w#+-])")
BARE_PART = re.compile(r"(?<![\w:/.-])([a-z][a-z0-9_]*):([A-Z]{1,4}\d+[A-Z]?)(?:-(\w+))?(?![\w:])")
BARE_PIN = re.compile(r"(?<![\w.])P(\d)[._](\d{2})(?![\w.])")
WALK_LINE = re.compile(r"^\s*walk\b")
WALK_LOOKUPS = ("about", "trace")
ATLAS_TOOL = "mcp__embarch-atlas__"


def address_keys(text: str) -> set[str]:
    out: set[str] = set()
    for kind, rest in PREFIXED.findall(text):
        rest = rest.lower()
        if kind == "hw":
            out.add("part:" + rest)
        elif kind == "pad":
            out |= {"pad:" + rest, "part:" + rest.rsplit("-", 1)[0]}
        else:
            out.add(f"{kind}:{rest}")
    for board, ref, pad in BARE_PART.findall(text):
        if board in KINDS:
            continue
        out.add(f"part:{board}:{ref}".lower())
        if pad:
            out.add(f"pad:{board}:{ref}-{pad}".lower())
    out |= {f"pin:p{port}.{n}" for port, n in BARE_PIN.findall(text)}
    return out


def _lookup_text(result: str) -> str:
    if result.startswith("{"):
        try:
            return str(json.loads(result).get("result", result))
        except (ValueError, AttributeError):
            return result
    return result


def walk_keys(tool_uses) -> set[str]:
    out: set[str] = set()
    for tu in tool_uses:
        if not tu.name.startswith(ATLAS_TOOL):
            continue
        text = _lookup_text(tu.result or "")
        if tu.name[len(ATLAS_TOOL):] in WALK_LOOKUPS:
            out |= address_keys(text)
            continue
        lines = text.splitlines()
        start = next((i for i, ln in enumerate(lines) if WALK_LINE.match(ln)), None)
        if start is not None:
            out |= address_keys("\n".join(lines[start:]))
    return out


def cites_walk(block: dict | None, tool_uses) -> bool:
    cites = " ".join(str(c) for c in ((block or {}).get("cites") or []))
    return bool(address_keys(cites) & walk_keys(tool_uses))


def walk_cited(results: Path, r: dict) -> bool | None:
    from . import metrics as met
    p = Path(results) / "runs" / r["run_id"] / f"a{r.get('attempt', 1)}" / "stream.jsonl"
    if not p.is_file():
        return None
    s = met.parse(p.read_text(errors="replace").splitlines())
    return cites_walk(r.get("answer"), s.tool_uses)


def finals(results: Path, qids: set[str], records: list[dict] | None = None) -> list[dict]:
    if records is None:
        records = [json.loads(line) for line in (Path(results) / "runs.jsonl").read_text().splitlines() if line.strip()]
    out = {}
    for r in records:
        if r.get("final") and r["qid"] in qids:
            out[r["run_id"]] = r
    return list(out.values())


def absent_escape(r: dict) -> bool:
    import os
    return r.get("cause") == "escaped" and bool(r.get("escapes")) and not any(os.path.lexists(p) for p in r["escapes"])


def regrade(r: dict, q: dict, pins: grade_mod.PinNets | None = None, meaning: grade_mod.Meaning | None = None) -> str:
    if (r["status"] != "valid" and not absent_escape(r)) or r.get("answer") is None:
        return r.get("verdict") or "invalid"
    if q["type"] == "judge":
        return r.get("verdict") or "unjudged"
    return grade_mod.grade(q, r["answer"], pins, meaning).verdict


def graded_by_meaning(r: dict, q: dict) -> bool:
    block = r.get("answer") or {}
    return (q["type"] == "bool" and (r["status"] == "valid" or absent_escape(r)) and not isinstance(block.get("value"), bool)
            and grade_mod.hedged(grade_mod.answer_text(block)))


def walk_tools(r: dict) -> Counter:
    return Counter({k: v for k, v in (r["metrics"].get("lookups_by_tool") or {}).items()})


def table(runs: list[dict], qby: dict[str, dict], hand_hw: dict[str, int] | None = None) -> list[str]:
    cells: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in runs:
        cells[(r["arm"], r["model_alias"])].append(r)
    head = ("| arm | model | runs | correct | E1 % | wrong | wrong, trusted label | trusted label beside unchecked text | "
            "abstained | invalid | "
            "atlas lookups/run | by-hand reads/run | correct with a lookup | cites an address | freshness stated | "
            "freshness right | hand hw reads/run | $ |")
    lines = [head, "|" + "|".join("---" for _ in range(head.count("|") - 1)) + "|"]
    for (arm, model) in sorted(cells):
        rs = cells[(arm, model)]
        v = Counter(regrade(r, qby[r["qid"]]) for r in rs)
        n = len(rs)
        c, w, a = v.get("correct", 0), v.get("wrong", 0), v.get("abstained", 0)
        e1 = 100 * c / (c + w + a) if (c + w + a) else 0
        trusted = sum(1 for r in rs if (r.get("classes") or {}).get("wrong_trusted") and regrade(r, qby[r["qid"]]) == "wrong")
        unchecked = sum(1 for r in rs if answer_mod.trusted_unchecked(r.get("answer"), r.get("final_text")))
        look = sum(r["metrics"].get("lookups") or 0 for r in rs) / max(n, 1)
        hand = sum(r["metrics"].get("by_hand") or 0 for r in rs) / max(n, 1)
        correct = [r for r in rs if regrade(r, qby[r["qid"]]) == "correct"]
        with_lookup = sum(1 for r in correct if (r["metrics"].get("lookups") or 0) > 0)
        cites_addr = sum(1 for r in rs if any(ADDRESS.search(str(c)) for c in ((r.get("answer") or {}).get("cites") or [])))
        stated = sum(1 for r in rs if ((r.get("answer") or {}).get("freshness") in ("fresh", "edited")))
        fq = [r for r in rs if qby[r["qid"]].get("fresh")]
        fright = sum(1 for r in fq if (r.get("answer") or {}).get("freshness") == qby[r["qid"]]["fresh"])
        cost = sum(r["metrics"].get("cost_usd") or 0 for r in rs)
        hh = [hand_hw[r["run_id"]] for r in rs if hand_hw and r["run_id"] in hand_hw]
        hand_txt = f"{sum(hh) / len(hh):.1f}" if hh else "-"
        lines.append(f"| {arm} | {model} | {n} | {c} | {e1:.1f} | {w} | {trusted} | {unchecked} | {a} | {v.get('invalid', 0)} | "
                     f"{look:.1f} | {hand:.1f} | {with_lookup}/{len(correct)} | {cites_addr}/{n} | {stated}/{n} | "
                     f"{(str(fright) + '/' + str(len(fq))) if fq else '-'} | {hand_txt} | {cost:.2f} |")
    return lines


def tools_table(runs: list[dict]) -> list[str]:
    by: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for r in runs:
        by[(r["arm"], r["model_alias"])].update(walk_tools(r))
    lines = ["| arm | model | atlas lookups by tool (calls) |", "|---|---|---|"]
    for k in sorted(by):
        lines.append(f"| {k[0]} | {k[1]} | " + ", ".join(f"{t} {c}" for t, c in by[k].most_common()) + " |")
    return lines


def paired(runs: list[dict], qby: dict[str, dict], a: tuple[str, str], b: tuple[str, str]) -> list[str]:
    key = lambda r: (r["qid"], r["repeat"])
    left = {key(r): regrade(r, qby[r["qid"]]) == "correct" for r in runs if (r["arm"], r["model_alias"]) == a}
    right = {key(r): regrade(r, qby[r["qid"]]) == "correct" for r in runs if (r["arm"], r["model_alias"]) == b}
    common = sorted(set(left) & set(right))
    wins = sum(1 for k in common if left[k] and not right[k])
    losses = sum(1 for k in common if right[k] and not left[k])
    return [f"Paired {a[0]}/{a[1]} against {b[0]}/{b[1]} over {len(common)} (question, repeat) pairs: "
            f"{sum(left[k] for k in common)} against {sum(right[k] for k in common)} correct; "
            f"{wins} only the first right, {losses} only the second right."]


def by_walk(runs: list[dict], qby: dict[str, dict]) -> list[str]:
    cells: dict[tuple[str, str, str], list[bool]] = defaultdict(list)
    for r in runs:
        walk = r["qid"].split("-")[1]
        cells[(walk, r["arm"], r["model_alias"])].append(regrade(r, qby[r["qid"]]) == "correct")
    cols = sorted({(a, m) for _, a, m in cells})
    lines = ["| walk | " + " | ".join(f"{a}/{m}" for a, m in cols) + " |", "|---|" + "---|" * len(cols)]
    for walk in sorted({w for w, _, _ in cells}):
        row = []
        for a, m in cols:
            xs = cells.get((walk, a, m), [])
            row.append(f"{sum(xs)}/{len(xs)}" if xs else "-")
        lines.append(f"| {walk} | " + " | ".join(row) + " |")
    return lines


def hand_reads(results: Path, runs: list[dict], atlas_dir: Path | None) -> dict[str, int]:
    from . import handreads
    words = handreads.words_of(atlas_dir)
    out = {}
    for r in runs:
        c = handreads.of_run(results, r, words)
        if c is not None:
            out[r["run_id"]] = c["hand_hw"]
    return out


def with_label(results: Path, r: dict, q: dict) -> dict:
    from . import runlabel
    label = runlabel.of_run(results, r)["label"]
    return dict(r, label=label, classes=answer_mod.classes(q, regrade(r, q), r.get("answer"), label["label"], r.get("final_text")))


def report(sets: list[tuple[Path, Path]], title: str, atlas_dir: Path | None = None) -> str:
    out = [f"# {title}", ""]
    for results, golden in sets:
        gs = golden_mod.load(golden)
        qby = {q["id"]: q for q in gs.questions}
        runs = [with_label(results, r, qby[r["qid"]]) for r in finals(results, set(qby))]
        out += [f"## {Path(golden).name}: {len(qby)} questions, sha256 {gs.sha256[:12]}", ""]
        out += table(runs, qby, hand_reads(results, runs, atlas_dir)) + [""] + tools_table(runs) + [""] + by_walk(runs, qby) + [""]
        arms = sorted({(r["arm"], r["model_alias"]) for r in runs})
        for a in arms:
            if a[1] == "sonnet" and a[0] != "A" and ("A", "opus") in arms:
                out += paired(runs, qby, a, ("A", "opus")) + [""]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="the multi-hop and dirty-tree suites' table: accuracy, lookups, citations, freshness")
    p.add_argument("--set", nargs=2, action="append", metavar=("RESULTS", "GOLDEN"), required=True)
    p.add_argument("--title", default="Multi-hop suite")
    p.add_argument("--atlas-dir", help="the atlas whose net names and part numbers count as hardware words in a search pattern")
    a = p.parse_args(argv)
    sys.stdout.write(report([(Path(r), Path(g)) for r, g in a.set], a.title, Path(a.atlas_dir) if a.atlas_dir else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
