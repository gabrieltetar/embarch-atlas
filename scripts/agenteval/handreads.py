from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

HWTOK = re.compile(r"""(?ix)\b(gpio\w*|pinctrl\w*|psel\w*|i2c\d*\w*|spim?\d+|uart\w*|twim?\d*|saadc|adc\d*|gpiote\w*|pwm\d*|
                    timer\d+|devicetree|dt_\w+|datasheet|schematic|netlist|jedec|reg\s*=\s*<|\w+-gpios|\w+-supply)\b""")
PINRE = re.compile(r"\bP[0-9][._]\d\d\b|\bP[A-K]\d{1,2}\b|&i2c\d+|i2c@\w+|\b[A-Z]{1,3}\d{1,3}-\d+\b")
HWDOC = re.compile(r"embarch/hardware/|\.pdf\b|pdftotext|pdftoppm|pdfinfo|mutool", re.I)
DT = re.compile(r"\.dts\b|\.dtsi\b|\.overlay\b|dts/bindings|pinctrl|zephyr\.dts|devicetree_generated")
DRV = re.compile(r"(^|[\s/\"'])drivers/|include/drivers|/hal/|nrfx|/mdk/")
ATLASF = re.compile(r"embarch/atlas")
BUILD = re.compile(r"twister-out|/build[-\w]*/|build-pinned|\.embarch-build|zephyr/\.config|zephyr\.dts")
NOTPROD = re.compile(r"(^|[\s/\"])tests/|native_sim|/samples/")
WRITEONLY = re.compile(r"^\s*(cat\s*>|printf\b.*>|mkdir|which|echo\b[^|]*>)")
HANDPROG = re.compile(r"(?:^|[\s|;&(`])(grep|rg|find|cat|sed|head|tail|awk|less|pdftotext|pdftoppm|pdfinfo|strings)\b")
NONREAD_FIRST = re.compile(r"^\s*(?:(?:cd|export|[A-Z_]+=)\S*[^;&]*(?:&&|;)\s*)*(west|twister|gh\s+(pr|issue|api)|"
                           r"git\s+(commit|push|rebase|checkout|switch|worktree|stash|fetch|pull|add|reset|cherry-pick|merge|tag|"
                           r"branch|status|range-diff)|ssh|cmake|ninja|pip|sleep|until)")
GITREAD = re.compile(r"git\s+(-C\s+\S+\s+)?(show|diff|log\s+.*-p|grep)\b")
HW_KINDS = {"hwdoc", "dt", "drv", "pattern"}
DENIED_MARK = "embarch-atlas: denied once"


def denied(tu) -> bool:
    return bool(getattr(tu, "is_error", False)) and DENIED_MARK in (getattr(tu, "result", "") or "")


def words_of(atlas_dir: Path | None) -> re.Pattern | None:
    if atlas_dir is None:
        return None
    names: set[str] = set()
    for nl in sorted(Path(atlas_dir).glob("boards/*/netlist.json")):
        try:
            d = json.loads(nl.read_text())
        except (OSError, ValueError):
            continue
        names |= {n for n in (d.get("nets") or {}) if "/" not in n and len(n) >= 3}
        names |= {c["mpn"] for c in (d.get("components") or {}).values() if c.get("mpn") and len(c["mpn"]) >= 4}
    if not names:
        return None
    return re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?![A-Za-z0-9_])")


def classify(name: str, inp: dict, words: re.Pattern | None = None) -> tuple[str, set[str]]:
    if name.startswith("mcp__"):
        return "atlas", set()
    tg: set[str] = set()
    if name == "Bash":
        c = str(inp.get("command") or "")
        if re.search(r"(^|[\s;&|(])embarch-atlas\s", c) or ATLASF.search(c):
            return "atlas", set()
        isgit = bool(GITREAD.search(c))
        if (NONREAD_FIRST.search(c) and not isgit) or WRITEONLY.search(c):
            return "other", set()
        if not (HANDPROG.search(c) or isgit or re.search(r"python3?\b.*(netlist|\.pdf|\.dts)", c)):
            return "other", set()
        text = c
        pattern_text = re.sub(r"\S*/\S*", "", c)
    elif name in ("Read", "Grep", "Glob"):
        text = json.dumps(inp)
        if ATLASF.search(text):
            return "atlas", set()
        isgit = False
        pattern_text = "" if name == "Read" else f"{inp.get('pattern') or ''} {inp.get('glob') or ''}"
    else:
        return "other", set()
    if HWDOC.search(text):
        tg.add("hwdoc")
    if DT.search(text):
        tg.add("dt")
    if DRV.search(text):
        tg.add("drv")
    if pattern_text and (HWTOK.search(pattern_text) or PINRE.search(pattern_text) or (words and words.search(pattern_text))):
        tg.add("pattern")
    if BUILD.search(text) and tg:
        tg.add("build")
    if NOTPROD.search(text) and "hwdoc" not in tg:
        tg = {"testcode"}
    if isgit:
        tg.add("git")
    return ("hand_hw" if tg & HW_KINDS else "hand_other"), tg


def count(tool_uses, words: re.Pattern | None = None) -> dict:
    kinds: Counter = Counter()
    targets: Counter = Counter()
    for tu in tool_uses:
        k, tg = classify(tu.name, tu.input if isinstance(tu.input, dict) else {}, words)
        if k.startswith("hand") and denied(tu):
            kinds["denied"] += 1
            continue
        kinds[k] += 1
        if k == "hand_hw":
            targets.update(tg)
    return {"hand_hw": kinds["hand_hw"], "hand_other": kinds["hand_other"], "atlas": kinds["atlas"], "denied": kinds["denied"],
            "targets": dict(targets)}


def of_run(results: Path, rec: dict, words: re.Pattern | None = None) -> dict | None:
    from . import metrics as met
    p = Path(results) / "runs" / rec["run_id"] / f"a{rec.get('attempt', 1)}" / "stream.jsonl"
    if not p.is_file():
        return None
    s = met.parse(p.read_text(errors="replace").splitlines())
    return count(s.tool_uses, words)
