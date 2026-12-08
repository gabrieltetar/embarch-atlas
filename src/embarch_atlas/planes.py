"""The firmware planes in `graph.json` schema 4: the words the tab prints for them.

Every class, link kind and trigger the code plane draws is named here once, with its display words and its mark, and
served as `vocab.reach`, `vocab.via`, `vocab.trigger`, `vocab.break` and `vocab.hop`. The tab, `MAP.md` and the lookups
print these words and never their own: `product` reads "reached from a product entry", never "runs" or "used".
"""
from __future__ import annotations

from embarch_atlas import flow

DISCLAIMER = "What the image holds, read by rule from the ELF; never a claim about run time."

REACH_LOOK = {
    "product": ("●", "product entry", "solid", "ok"),
    "possible": ("◌", "possible", "dashed", "info"),
    "start-not-traced": ("◌", "start not traced", "dotted", "warn"),
    "bench-only": ("!", "bench only", "dashed", "warn"),
    "init-only": ("⏻", "init only", "solid", "dim"),
    "self-driven": ("↻", "self-driven", "solid", "dim"),
    "unreached": ("!", "unreached", "none", "warn"),
}

VIA = {
    "entry": ("the entry point itself", "▸", "solid"),
    "call": ("calls", "▸", "solid"),
    "api": ("through a device's API, its device named", "◇", "solid"),
    "msg": ("through a kernel object one side writes and the other reads", "✉", "solid"),
    "callback": ("registers a function the other side calls", "☎", "dashed"),
    "bounded": ("through a device's API, one of several devices", "◇?", "dashed"),
}

TRIGGER_WORDS = {
    "thread": "thread", "isr": "interrupt", "work": "work item", "timer": "timer", "callback": "callback",
    "state": "state", "shell": "bench command", "init": "init",
}

BREAK = {
    "no-peripheral": "no peripheral reaches this circuit",
    "no-node": "no devicetree node binds it",
    "no-driver": "no driver serves the node",
    "no-device": "reaches no device the image names",
    "bench-only": "reached from shell commands only",
    "unreached": "no entry point reaches it",
    "no-activity": "no activity is linked",
    "no-requirement": "no requirement is linked",
    "no-reader": "written and read by nothing",
    "no-writer": "read and written by nothing",
}

COVER = {
    "traced": ("traced", "●", "ok"),
    "linked": ("linked, not traced", "◐", "dim"),
    "no-code": ("no code", "○", "warn"),
}

HOP = {
    "closed": ("closed by a traced link", "━", "solid", "ok"),
    "break": ("the image shows a break", "⌿", "none", "warn"),
    "not-traced": ("not traced", "┄", "dotted", "dim"),
}


def vocab() -> dict:
    return {
        "reach": {k: {"name": flow.REACH_WORDS[k], "short": s, "mark": m, "line": ln, "tone": t}
                  for k, (m, s, ln, t) in REACH_LOOK.items()},
        "via": {k: {"name": n, "mark": m, "line": ln} for k, (n, m, ln) in VIA.items()},
        "trigger": {k: {"name": TRIGGER_WORDS[k], "mark": m} for k, m in flow.TRIGGER.items()},
        "break": {k: {"name": n, "mark": "⌿"} for k, n in BREAK.items()},
        "hop": {k: {"name": n, "mark": m, "line": ln, "tone": t} for k, (n, m, ln, t) in HOP.items()},
        "cover": {k: {"name": n, "mark": m, "tone": t} for k, (n, m, t) in COVER.items()},
        "disclaimer": DISCLAIMER,
    }
