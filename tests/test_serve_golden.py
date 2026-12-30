"""The six lookups' replies against what the `byhand` surface printed before 1.0: each line that differs has a reason here."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import serve_golden as sg

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "serve"
BEFORE, AFTER = (json.loads((FIXTURES / f"six-{x}.json").read_text()) for x in ("before", "after"))
# A line only the old reply has, or only the new one, and why. The footers are compared cell by cell.
GONE = {
    r"walk \w+: ": "the same walk, printed again with its steps",
    r"pad:hull:U4:6 \| .* \[CS#: chip select, tie high for I2C\]": "the text was another pin's: the pad is RES, and only the number agreed",
    r"pad:hull:U4:7 \| .* \[INT_DRDY: interrupt or data ready\]": "the pin's record has its own row, with its page and provenance",
    r"dev:app:\S+ \| .* represents=part:": "the part a device is has a fact of its own",
    r"end: in part: power walk: no part on these nets has its pin functions": "the power walk rests on claims, and says which is missing",
}
NEW = {
    r"rep:app:\S+ \| dev=": "the part a device is has a fact of its own, with its evidence and its provenance",
    r"walk \w+: .+ \| by [a-z, -]+": "every walk names its steps",
    r"walk relations: ": "about prints a thing's relations; the other lookups do when their first fact starts no walk",
    r"pad:hull:U4:[67] \| [^\[]*$": "the pad says what the schematic says, and no more",
    r"tpin:lps22hb:INT_DRDY \| ": "the pin's record has its own row, with its page and provenance",
    r"dev:app:\S+ \| (?!.* represents=)": "the part a device is has a fact of its own",
    r"end: in part: power walk: no claim says ": "the power walk rests on claims, and says which is missing",
    r"not in the atlas, read by hand: ": "a chip says that its datasheet or its sheet's notes are not held",
    r"images: img:[^;]+; name one with image=$": "a page that stops short names the images it is about",
}
ALIKE = "what several images or several settings have alike is one row, which says so"
GONE |= {r"also: ": "the line says which board it answers for", r"use:\w+:\S+ \| ": ALIKE, r"more: \d+ rows, call again with offset=12$": ALIKE}
NEW |= {r"more: \d+ rows, call again with offset=12$": ALIKE, r"also: ": "it is on every page, and says which board it answers for", r"regop:loader:": "it fits on the page now", r"use:\w+:\S+ \| .* \[(also|same in) [^\]]+\] \| ": ALIKE}
RESHAPED = "findings"         # its lines were text; each is a row now, with an id, both cites, a provenance and a freshness
REFUSED = {("about", "board")}        # an argument the lookup does not take: the old reply left it out and answered for every board
FOOT_GONE = {r"unchecked: ": "every root by name, on every reply", r"next: about\(\"reg:": "the next call repeated this one", r"next: about\(\"lps22hb\"\)": "the next call repeated this one",
             r"next: findings\(\"node:app:/leds/lamp_en\"\)": "a node on a pin now starts the signal walk"}
FOOT_NEW = {r"unchecked: \d+ roots, here [a-z ]+(, [a-z ]+)?$": "how many, and the two the answer rests on most",
            r"pr-0$": "the id of the printed record", r"next: findings\(\"reg:": "in place of a call that repeated this one",
            r"next: search\(\"lps22hb <words>\"\)": "in place of a call that repeated this one",
            r"next: about\(\"node:app:/leds/lamp_en\", via=\"signal\"\)": "a node on a pin now starts the signal walk"}
PAIRS = [pytest.param(b, a, id=f"{name}-{n}-{b['tool']}") for name in BEFORE for n, (b, a) in enumerate(zip(BEFORE[name], AFTER[name], strict=True))]


@pytest.mark.parametrize("name, facts, calls", sg.stores(), ids=lambda x: x if isinstance(x, str) else "")
def test_the_replies_are_the_stored_ones(tmp_path, name, facts, calls):
    assert sg.render(tmp_path, facts, calls) == AFTER[name]


def unexplained(before: list[str], after: list[str], gone: dict, new: dict) -> list[str]:
    return [x for x in before if x not in after and not any(re.match(r, x) for r in gone)] + \
        [x for x in after if x not in before and not any(re.match(r, x) for r in new)]


@pytest.mark.parametrize("before, after", PAIRS)
def test_each_difference_from_the_settled_replies_has_a_reason(before, after):
    assert (before["tool"], before["args"]) == (after["tool"], after["args"])
    if before["tool"] == RESHAPED:
        old, now = before["reply"], after["reply"]
        ruled = {x.split(" | ")[0] for x in old.splitlines() if "| raised |" in x or "| fixed |" in x}
        assert ruled and all(f"={x} " in now for x in ruled)
        return
    if any((before["tool"], k) in REFUSED for k in before["args"]):
        assert after["reply"] == "unknown argument board: about takes thing, via, image, offset"
        return
    if "offset" in before["args"] and not rows(after["reply"]):
        return          # the first page holds every row now
    *old, foot = before["reply"].splitlines()
    *now, new_foot = after["reply"].splitlines()
    assert unexplained(old, now, GONE, NEW) == []
    assert unexplained(foot[3:].split(" | "), new_foot[3:].split(" | "), FOOT_GONE, FOOT_NEW) == []


def rows(reply: str) -> list[str]:
    """The fact rows, each once and without the pin text a pad's row carried: before, a register write was listed under its register and
    again under its field."""
    return list(dict.fromkeys(re.sub(r" \[(CS#|INT_DRDY): .*?\]| represents=\S+", "", x) for x in reply.splitlines() if re.match(r"[a-z]+:\S+ \| ", x)))


def unfolded(before: str, after: str) -> tuple[list[str], list[str]]:
    """The rows of both replies without those one row now stands for. A page that got room shows the next rows too, and is cut to the old one's."""
    stands = {x.split("#")[0]: x.split(" | ")[0] for x in rows(after) if re.search(r" \[also [^\]]+\] \| ", x)}
    old, now = ([x for x in rows(r) if not (" | absent: " in x and x.split("#")[0] in stands)] for r in (before, after))
    now = [x for x in now if x in old or not x.startswith(("tpin:", "rep:"))]
    return old, now[:len(old)] if stands and "\nmore: " in before else now


@pytest.mark.parametrize("before, after", PAIRS)
def test_no_row_moved_or_changed(before, after):
    if before["tool"] != RESHAPED and not any((before["tool"], k) in REFUSED for k in before["args"]) and "offset" not in before["args"]:
        old, now = unfolded(before["reply"], after["reply"])
        assert old == now
