"""The rule registry: every check the atlas runs, and the ones proposed, as one table.

A detector may only emit a rule id this table holds (`require`). `version()` hashes the table, so a changed rule
changes the cache key of every configuration it judged.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys

CLASSES = ("electrical", "supply", "datasheet", "dt-vs-hardware", "firmware-coverage", "firmware-vs-hardware",
           "documentation", "map", "platform")
REACH = ("product", "bench-only", "init-only", "possible", "self-driven", "start-not-traced", "unreached")
MIGRATE = {"check": "warning", "error": "error", "warning": "warning", "info": "info", "pass": "passed", "mis": "warning",
           "warn": "warning", "unv": "warning"}
LEVELS = ("info", "warning", "error")
UNWAIVABLE = ("second-look", "doc-check-failing", "periph-change-decided", "platform-mixed")
HW_NEEDS = ("netlist", "bom")


class UnregisteredRule(ValueError):
    pass


def _row(rid, cls, title, needs, severity, subject, module, *, state="built", designed=None, src=None, settle=None,
         exceptions=(), reach=None, variants=None, fallback=False, aliases=(), measured=None) -> dict:
    return {"id": rid, "cls": cls, "title": title, "needs": list(needs), "severity": severity, "designed": designed or severity,
            "subject": list(subject), "hw": any(n in HW_NEEDS for n in needs), "module": module, "settle": settle,
            "state": state, "waivable": rid not in UNWAIVABLE, "measured": measured or ("unmeasured" if state == "built" else None),
            "from": src, "exceptions": list(exceptions), "reach_classes": reach, "variants": variants, "fallback": fallback,
            "aliases": list(aliases)}


def _reach(**on) -> dict:
    out = {c: "none" for c in REACH}
    out.update({k.replace("_", "-"): v for k, v in on.items()})
    return out


B, P = "built", "proposed"
NET, BOM, REC, DT, KC, ELF, FLOW, CHAIN, FEAT, STORY, REQ, ISS = (
    "netlist", "bom", "records", "dt", "kconfig", "elf", "flow", "chain", "features", "story", "requirements", "issues")
MIS, MAP, FLW, ORG, CC, LIM, FWC, MV, GR = ("mismatch", "mapcheck", "flow", "questions", "codecheck", "limits", "fwcheck",
                                            "measuredview", "graph")
EE = "eerules"
BLD, PLAT = "build", "platform"

BUILT = [
    _row("cross-board-net-name", "electrical", "a net keeps its name across a board connector", (NET,), "warning", ("net",), MIS, designed="warning"),
    _row("pull-to-other-rail", "electrical", "an MCU pin's pull goes to the MCU's own I/O rail", (NET, BOM), "warning", ("pin",), MIS, designed="error"),
    _row("far-end-level-above-tolerance", "electrical", "the far end drives no higher than the pin tolerates", (NET, REC), "warning", ("pin",), MIS, designed="error"),
    _row("symbol-vs-datasheet", "electrical", "the MCU symbol's pin names match the datasheet pinout", (NET, REC), "warning", ("hw",), MIS, designed="error"),
    _row("pin-package-ambiguous", "electrical", "a part's package is known, so its pin numbers resolve", (NET, BOM, REC), "warning", ("hw",), MIS, designed="info"),
    _row("pad-without-name", "electrical", "every pad of a part has a name", (NET,), "warning", ("hw",), MIS, designed="info"),
    _row("dni-on-path", "electrical", "no not-fitted part opens an MCU path", (NET, BOM), "info", ("pin",), MIS),
    _row("polarity-resolved", "electrical", "an active-low GPIO's LED returns to a rail", (NET, DT), "passed", ("pin",), MIS),
    _row("supply-no-source", "supply", "a part is proven to drive every supply", (NET, CHAIN), "info", ("net",), ORG, designed="warning"),
    _row("dt-limit-over-abs-max", "datasheet", "a devicetree value is within the part's absolute maximum", (DT, REC), "warning", ("dt",), LIM, designed="error"),
    _row("dt-limit-outside-recommended", "datasheet", "a devicetree value is within the recommended range", (DT, REC), "warning", ("dt",), LIM),
    _row("dt-limit-outside-ec", "datasheet", "a devicetree value is within the electrical characteristics", (DT, REC), "info", ("dt",), LIM),
    _row("dt-limit-declared-unknown", "datasheet", "a devicetree unit property has a datasheet limit", (DT, REC), "info", ("dt",), LIM),
    _row("dt-limit-needs-formula", "datasheet", "a devicetree value through a formula is computed", (DT, REC), "info", ("dt",), LIM),
    _row("config-vs-standard", "datasheet", "the build's devicetree and Kconfig meet a standard's requirements", (DT, KC, REC), "warning", ("dt",), FWC),
    _row("dt-value-vs-bom", "datasheet", "a devicetree resistor value matches the fitted part", (DT, BOM), "warning", ("dt", "hw"), MIS),
    _row("driver-vs-datasheet", "datasheet", "a driver claim agrees with the datasheet", (REC,), "warning", ("record",), MIS),
    _row("measured-vs-datasheet", "datasheet", "a measured value agrees with the datasheet", (REC,), "warning", ("record",), MV),
    _row("reg-field-in-other-register", "datasheet", "a driver's field mask belongs to the register it writes", (ELF, REC), "warning", ("code",), CC, designed="error"),
    _row("reg-address-vs-name", "datasheet", "a register constant's address matches its name", (ELF, REC), "warning", ("code",), CC, designed="error"),
    _row("reg-mask-vs-field", "datasheet", "a register mask matches the field's bits", (ELF, REC), "warning", ("code",), CC),
    _row("reg-reset-vs-datasheet", "datasheet", "a reset value matches the datasheet", (ELF, REC), "warning", ("code",), CC),
    _row("reg-address-unknown", "datasheet", "a register constant names a known register", (ELF, REC), "info", ("code",), CC),
    _row("reg-comment-vs-datasheet", "datasheet", "a register comment agrees with the datasheet", (ELF, REC), "info", ("code",), CC),
    _row("device-signal-mismatch", "dt-vs-hardware", "a device's signals land on the devicetree's pins", (NET, DT, REC), "warning", ("pin", "hw"), MIS, designed="error"),
    _row("i2c-address-strap", "dt-vs-hardware", "a devicetree address matches the part's strap", (NET, BOM, DT, REC), "warning", ("hw",), MIS, designed="error"),
    _row("i2c-bus-membership", "dt-vs-hardware", "the parts on a bus have devicetree nodes", (NET, DT), "warning", ("hw",), MIS),
    _row("dt-comment-vs-net", "dt-vs-hardware", "a net name written in the devicetree matches the netlist", (NET, DT), "warning", ("pin",), MIS, designed="info"),
    _row("pinctrl-func-vs-net-name", "dt-vs-hardware", "a pin's pinctrl function agrees with its net name", (NET, DT), "warning", ("pin",), MIS),
    _row("polarity-vs-net-name", "dt-vs-hardware", "a GPIO's polarity agrees with its net name", (NET, DT), "warning", ("pin",), MIS),
    _row("open-drain-no-pull", "dt-vs-hardware", "an open-drain far end has a pull", (NET, BOM, DT, REC), "warning", ("pin",), MIS),
    _row("pull-conflict", "dt-vs-hardware", "a devicetree pull and a board pull agree", (NET, BOM, DT), "warning", ("pin",), MIS, designed="error"),
    _row("dt-pin-not-connected", "dt-vs-hardware", "a devicetree pin reaches the board", (NET, DT), "warning", ("pin",), MIS),
    _row("dt-pin-unresolved", "dt-vs-hardware", "a devicetree pin resolves to a schematic pad", (NET, DT), "warning", ("pin", "dt"), MIS, designed="info"),
    _row("i2c-identity-unresolved", "dt-vs-hardware", "an I2C device's identity resolves by its strap", (NET, BOM, DT, REC), "warning", ("hw",), MIS, designed="info"),
    _row("exti-line-shared", "dt-vs-hardware", "one armed port per external interrupt line", (DT,), "warning", ("pin",), MIS, designed="info"),
    _row("pin-shared-in-dt", "dt-vs-hardware", "one devicetree owner per pin", (DT,), "warning", ("pin",), MIS, designed="info"),
    _row("connected-no-dt", "dt-vs-hardware", "a wired MCU pin has a devicetree use", (NET, DT), "info", ("pin",), MIS, designed="warning"),
    _row("dt-no-binding", "firmware-coverage", "an okay devicetree node has a binding", (DT,), "warning", ("dt",), MIS, exceptions=("intent",)),
    _row("dt-no-driver", "firmware-coverage", "an okay devicetree node has a driver in the build", (DT, ELF), "warning", ("dt", "pin"), MIS,
         exceptions=("intent", "infrastructure", "decided")),
    _row("driver-bench-only", "firmware-coverage", "a built driver is reached from a product entry", (ELF, FLOW, FEAT), "info", ("code",), FLW,
         exceptions=("elsewhere", "bench-only", "dormant", "in-flight"), reach=_reach(bench_only="warning", possible="info")),
    _row("driver-unreached", "firmware-coverage", "a built driver is reached by an entry point outside it", (ELF, FLOW), "info", ("code",), FLW,
         exceptions=("elsewhere", "dormant", "decided"), reach=_reach(unreached="warning", start_not_traced="info", possible="info")),
    _row("state-starts-nothing", "firmware-coverage", "a state reaches a module outside its machine", (ELF, FLOW), "info", ("code",), FLW),
    _row("handler-calls-nothing", "firmware-coverage", "a callback reaches another module", (ELF, FLOW), "info", ("code",), FLW),
    _row("feature-no-activity", "firmware-coverage", "a feature a chain or a requirement names has an activity", (ELF, FLOW, FEAT, STORY), "info", ("feat",), FLW,
         designed="warning", exceptions=("elsewhere", "bench-only", "dormant", "commons", "variant")),
    _row("feature-no-module", "firmware-coverage", "a feature with circuits has a module", (FEAT, ELF), "info", ("feat",), MAP, designed="warning",
         exceptions=("elsewhere", "dormant", "variant")),
    _row("unused-not-dormant", "firmware-coverage", "a feature with no code is declared dormant", (FEAT, STORY), "info", ("feat",), ORG),
    _row("dormant-in-use", "firmware-coverage", "a dormant feature's pins are not reached by this build", (FEAT, STORY, DT), "info", ("feat",), ORG, designed="warning"),
    _row("periph-no-purpose", "firmware-coverage", "an enabled MCU peripheral serves a feature", (DT, ELF, CHAIN), "warning", ("periph",), MAP,
         exceptions=("intent", "decided", "dormant", "bench-only")),
    _row("periph-no-feature", "firmware-coverage", "a peripheral code touches serves a feature", (ELF, CHAIN), "info", ("periph",), ORG),
    _row("object-no-reader", "firmware-coverage", "a kernel object has a reader", (ELF, FLOW), "info", ("code",), FLW),
    _row("object-no-writer", "firmware-coverage", "a kernel object has a writer", (ELF, FLOW), "info", ("code",), FLW),
    _row("group-no-driver", "firmware-coverage", "a group reaching MCU pins has a driver", (NET, DT, ELF), "info", ("grp",), ORG),
    _row("timebase-split", "firmware-vs-hardware", "samples that meet are stamped from one timebase", (ELF, FLOW, FEAT), "warning", ("code",), MAP),
    _row("timebase-shared", "firmware-vs-hardware", "a shared timebase is a code-level reading", (ELF, FLOW), "info", ("code",), MAP),
    _row("periph-change-decided", "firmware-vs-hardware", "a decided devicetree change is applied by this build", (DT,), "info", ("periph",), MAP),
    _row("document-reading-conflict", "documentation", "two readings of one document agree", (REC,), "warning", ("record",), MIS),
    _row("second-look", "documentation", "a fact the atlas uses passed its second look", (REC,), "warning", ("doc",), GR),
    _row("doc-part-not-on-board", "documentation", "a part a document names is on the board", (REC, NET), "info", ("req",), ORG),
    _row("purpose-names-missing-part", "documentation", "the purpose names only parts on the board", (STORY, NET), "info", ("product",), ORG),
    _row("requirement-link-missing", "documentation", "a feature's requirement link resolves", (FEAT, REQ), "info", ("feat",), ORG, designed="warning"),
    _row("requirement-no-feature", "documentation", "a firmware-relevant requirement has a feature", (REQ, FEAT), "info", ("req",), MAP),
    _row("activity-no-requirement", "documentation", "an activity traces to a requirement", (FLOW, REQ), "info", ("act",), FLW),
    _row("netlist-issue", "documentation", "the schematic ingest left no note on the netlist", (NET,), "info", ("issue-line",), EE),
    _row("placement-netlist-differ", "documentation", "the placement file and the netlist agree", (NET,), "info", ("hw",), MAP),
    _row("part-not-grouped", "map", "every part is in a circuit group", (NET,), "info", ("hw",), MAP),
    _row("group-unassigned", "map", "every circuit group has a feature", (NET, FEAT), "info", ("grp",), MAP),
    _row("feature-no-circuit", "map", "a feature with a requirement has a circuit", (FEAT, REQ), "info", ("feat",), MAP),
    _row("link-crosses-features", "map", "a signal net stays inside one feature", (NET, FEAT), "info", ("net",), MAP),
    _row("core-stage-no-circuit", "map", "a core chain stage has a circuit", (STORY, FEAT), "info", ("feat",), ORG),
    _row("chain-broken-hop", "map", "every chain hop is linked", (STORY, NET, FLOW), "info", ("feat",), ORG),
    _row("api-ambiguous", "map", "an API call names one device", (ELF, FLOW), "info", ("code",), FLW),
    _row("platform-mixed", "platform", "every project the build used is the tree the commit pins", (BLD,), "warning", ("sw",), PLAT),
    _row("platform-unverified", "platform", "the commit's platform is known and checked", (BLD,), "info", ("sw",), PLAT),
    _row("platform-floating", "platform", "the manifest pins a commit, not a branch", (BLD,), "info", ("sw",), PLAT),
    _row("platform-patch-carried", "platform", "a listed patch is not already in its base", (BLD,), "info", ("sw",), PLAT),
    _row("platform-patch-hash", "platform", "a listed patch's sha256 is the file's", (BLD,), "warning", ("sw",), PLAT),
    _row("platform-patch-fails", "platform", "every listed patch applies to its pinned revision", (BLD,), "error", ("sw",), PLAT),
    _row("dt-property-deprecated", "platform", "the board sets no property its binding marks deprecated", (DT,), "warning", ("dt",), PLAT),
    _row("dt-property-undeclared", "platform", "every property the board sets is declared by its binding", (DT,), "error", ("dt",), PLAT),
    _row("platform-toolchain", "platform", "the build used the Zephyr SDK its Zephyr names", (BLD,), "info", ("sw",), PLAT),
    _row("platform-lock-stale", "platform", "a committed platform lock agrees with the commit's manifest", (BLD,), "warning", ("sw",), PLAT),
    _row("decode-unproven", "platform", "a version-specific decoder row was proven by its probe", (ELF,), "info", ("sw",), "decode"),
    _row("platform-toolchain-missing", "platform", "the Zephyr SDK the pinned Zephyr wants is installed", (BLD,), "error", ("sw",), PLAT),
]

PROPOSED = [
    ("bom-part-mismatch", "electrical", "the BOM part number is the part printed on the schematic", (NET, BOM), "error", ("hw",), "A 5.1"),
    ("supply-pin-no-decoupling", "electrical", "a supply pin a record says to decouple has a capacitor", (NET, BOM, REC), "warning", ("pin",), "A 5.2 b"),
    ("input-undriven", "electrical", "a logic input has a driver or a pull", (NET, BOM, REC), "error", ("pin", "net"), "A 5.5, B E10"),
    ("net-not-crossing-mate", "electrical", "a named net both boards use crosses their mated connector", (NET,), "error", ("net",), "A 5.8"),
    ("outputs-tied-together", "electrical", "no two push-pull outputs share a net", (NET, REC), "error", ("net",), "A 5.9"),
    ("buffer-direction-vs-use", "electrical", "a one-way buffer passes the way the firmware uses the line", (NET, REC, DT), "error", ("hw",), "A 5.9"),
    ("event-output-unrouted", "electrical", "an interrupt or data-ready output is routed", (NET, REC), "info", ("pin",), "B E4"),
    ("part-without-part-number", "electrical", "a fitted part has a part number or a value", (NET, BOM), "info", ("hw",), "B E11"),
    ("net-single-member", "electrical", "a named net has two or more pins", (NET,), "info", ("net",), "P5"),
    ("bom-pinout-vs-symbol", "electrical", "the BOM part's pin records match the symbol's pin names", (NET, BOM, REC), "error", ("hw",), "D"),
    ("pin-load-over-drive", "electrical", "an MCU pin drives no more than its rated current", (NET, REC), "warning", ("pin",), "D"),
    ("part-tolerance-vs-budget", "electrical", "a sense resistor's tolerance is within its budget", (BOM, REC), "info", ("hw",), "D"),
    ("supply-pin-unpowered", "supply", "a supply pin's net has a source", (NET, BOM, REC), "error", ("pin",), "A 5.2 a, B E10"),
    ("power-input-through-resistor", "supply", "a power input is not fed only through a resistor", (NET, BOM, REC, CHAIN), "error", ("pin", "hw"), "A 5.3"),
    ("bus-no-onboard-source", "supply", "a power bus with a consumer has a source on the board", (NET, REC, CHAIN), "warning", ("net",), "A 5.4"),
    ("enable-path-power-domain", "supply", "a wake path does not cross a part powered by the rail it wakes", (NET, REC, CHAIN), "error", ("hw", "net"), "A 5.6"),
    ("diode-or-leakage", "supply", "OR-ing diodes do not leak into a net nothing loads", (NET, BOM, REC), "warning", ("hw",), "A 5.7"),
    ("regulator-setpoint-vs-claim", "supply", "a regulator's computed output agrees with its claims and its consumers", (NET, BOM, REC, DT), "warning", ("hw",), "B E1"),
    ("battery-chain", "supply", "the protector, the charger and the firmware stay inside the cell's limits", (NET, BOM, REC, DT), "warning", ("hw",), "B E8"),
    ("supply-rail-vs-part-range", "supply", "each supply pin's rail is inside the part's supply range", (NET, REC), "warning", ("pin",), "B E10"),
    ("regulator-no-headroom", "supply", "a linear regulator has headroom at its source's minimum", (NET, REC), "warning", ("hw",), "B E10"),
    ("protection-voltage-vs-rail", "supply", "a protection part's working voltage is at or above its net", (NET, REC), "error", ("hw",), "B E10"),
    ("regulator-cap-under-minimum", "supply", "a regulator's fitted capacitance meets the datasheet's minimum", (NET, BOM, REC), "warning", ("hw",), "B E11"),
    ("current-limit-vs-load", "supply", "a trip current set by a resistor is inside the load's range", (NET, BOM, REC), "warning", ("hw",), "B E15"),
    ("supply-bus-drivers-unguarded", "supply", "several drivers of one bus are guarded against reverse current", (NET, CHAIN), "warning", ("net",), "D"),
    ("supply-load-over-source", "supply", "the declared loads are within the source's rating", (NET, REC, CHAIN), "info", ("net",), "D"),
    ("driver-variant-vs-fitted-part", "datasheet", "the driver's constants match the fitted part's variant", (NET, DT, REC, ELF), "error", ("hw", "dt"), "B E5"),
    ("requirement-limit-vs-part-range", "datasheet", "a limit the product must detect is inside the sensing part's range", (REQ, FEAT, REC), "warning", ("req", "hw"), "B E6"),
    ("value-vs-part-table", "datasheet", "a fitted value matches the table its consumer requires", (BOM, REC), "warning", ("hw",), "D"),
    ("delay-vs-datasheet-timing", "datasheet", "a code delay meets the part's timing record", (ELF, DT, REC), "warning", ("code",), "D"),
    ("event-pin-cannot-interrupt", "dt-vs-hardware", "an event signal lands on a pin that can interrupt", (NET, DT, REC, ELF), "error", ("pin",), "B E3"),
    ("feature-no-code", "firmware-coverage", "a feature with hardware has code in this build", (NET, FEAT, ELF, FLOW), "warning", ("feat",), "RC F1, B FC1"),
    ("activity-absent", "firmware-coverage", "an activity a feature names is in this image", (FEAT, FLOW), "warning", ("feat",), "RC F3"),
    ("driver-no-hardware", "firmware-coverage", "a device in the image has a part on the board", (NET, DT, ELF), "warning", ("dt",), "RC F12"),
    ("requirement-no-activity", "firmware-coverage", "a firmware-relevant requirement has an activity in product reach", (REQ, FLOW, FEAT), "warning", ("req",), "B FC7"),
    ("feature-code-no-hardware", "firmware-coverage", "a feature with code has a circuit", (FEAT, NET, FLOW), "info", ("feat",), "RC F17"),
    ("shell-reaches-product-driver", "firmware-coverage", "no shell command drives a product driver in a release build", (FLOW,), "info", ("code",), "RC F18"),
    ("driver-self-only", "firmware-coverage", "a driver's output is consumed outside it", (ELF, FLOW), "warning", ("code",), "B FC3"),
    ("safety-function-not-in-product", "firmware-coverage", "a safety function is in product reach", (ELF, FLOW, FEAT), "warning", ("code", "feat"), "B FC8"),
    ("part-function-no-register-access", "firmware-coverage", "a wired part function has the register access it needs", (NET, REC, FLOW), "info", ("hw",), "B FC9"),
    ("decision-removes-only-path", "firmware-coverage", "a disable decision leaves a path to every wired function", (NET, DT, FLOW), "warning", ("periph",), "B FC10"),
    ("stale-driver-in-repo", "firmware-coverage", "the repository's drivers name parts on the board", (NET, ELF), "info", ("code",), "B E12"),
    ("image-over-flash", "firmware-vs-hardware", "the image fits its flash slot", (ELF, DT), "error", ("dt",), "A 5.9"),
    ("actuator-clamp-vs-range", "firmware-vs-hardware", "a firmware clamp reaches the load's operating range", (ELF, NET, REC), "warning", ("hw", "code"), "B E2"),
    ("rc-time-vs-requirement", "firmware-vs-hardware", "an RC delay clears its requirement and its firmware constant", (NET, BOM, REC, REQ), "warning", ("hw",), "B E9"),
    ("enable-order-vs-setpoint", "firmware-vs-hardware", "an enable is not asserted before its rail's control", (FLOW, NET, REC), "warning", ("hw",), "B E14"),
    ("poll-faster-than-update", "firmware-vs-hardware", "a poll is not faster than the part updates", (FLOW, REC), "info", ("hw",), "B E16"),
    ("boot-state-before-firmware", "firmware-vs-hardware", "a pin's level before firmware runs is the one it needs", (NET, BOM, REC), "info", ("pin",), "D"),
    ("clock-source-vs-fitted", "firmware-vs-hardware", "the devicetree's clock source is fitted", (DT, BOM), "warning", ("dt",), "D"),
    ("adc-reference-vs-rail", "firmware-vs-hardware", "the declared ADC reference matches its pin's rail", (DT, NET), "warning", ("dt",), "D"),
    ("doc-check-failing", "documentation", "a document the atlas uses passes its translation checks", (REC,), "warning", ("doc",), "RC"),
    ("answer-vs-netlist", "documentation", "an engineer's declared answer agrees with the netlist", (STORY, NET), "warning", ("q",), "A 5.4"),
    ("elsewhere-target-gone", "documentation", "a feature's elsewhere target still exists", (FEAT,), "info", ("feat",), "RC"),
    ("requirement-action-no-part", "documentation", "a required action has a part that performs it", (REQ, FEAT, NET), "warning", ("req",), "B E7"),
    ("schematic-note-vs-fitted", "documentation", "a value in a schematic note is the fitted value", (NET, BOM, REC), "warning", ("hw",), "B E11"),
    ("board-file-cites-stale", "documentation", "a board file cites the current documents and netlist", (DT, NET), "warning", ("dt", "hw"), "B E13"),
    ("issue-not-caught", "documentation", "every recorded electrical issue is raised by a rule", (ISS,), "info", ("issue",), "HC 5.2"),
    ("rework-does-not-resolve", "documentation", "a confirmed rework fixes its issue's violation", (ISS, NET), "warning", ("rw",), "HC 5.2"),
    ("overlay-conflict", "documentation", "no two rework operations set one field of one part", (NET,), "warning", ("rw",), "HC 2.2"),
    ("overlay-not-applied", "documentation", "every operation of a rework that is on applies to its revision", (NET,), "warning", ("rw",), "HC 3.3"),
]

NOT_CHECKABLE = [
    ("silkscreen and pin-1 marks", "the atlas reads no PCB layout"),
    ("connector pitch, footprints and mechanical fit", "the atlas reads no PCB layout or mechanical drawing"),
    ("test-point side, grid and fixture access", "the atlas reads no placement of test points"),
    ("thermal behaviour", "the atlas measures nothing unless a measured fact says so"),
    ("assembly and process (solder strength, cleaning)", "no document the atlas reads holds them"),
    ("a feature not in this build", "a rule judges the build it reads; a feature that is not built is a requirement-no-feature count"),
]

DOC_CHECK_LINE = re.compile(r"^  ([A-Z])  (\S.*)$")


def doc_checks() -> list[tuple[str, str]]:
    from embarch_atlas import check
    out = []
    for line in (check.__doc__ or "").splitlines():
        m = DOC_CHECK_LINE.match(line)
        if m and m[1] not in {x[0] for x in out}:
            out.append((m[1], " ".join(m[2].split())))
    return out

IMPLEMENTED = ("bom-part-mismatch", "supply-pin-unpowered", "supply-pin-no-decoupling", "power-input-through-resistor",
               "input-undriven", "diode-or-leakage", "net-not-crossing-mate", "regulator-setpoint-vs-claim", "battery-chain",
               "event-output-unrouted", "board-file-cites-stale", "stale-driver-in-repo", "requirement-limit-vs-part-range",
               "requirement-action-no-part", "part-without-part-number", "supply-rail-vs-part-range", "bus-no-onboard-source",
               "enable-path-power-domain", "event-pin-cannot-interrupt", "driver-variant-vs-fitted-part",
               "issue-not-caught", "feature-no-code", "rc-time-vs-requirement", "rework-does-not-resolve",
               "overlay-conflict", "overlay-not-applied", "driver-self-only",
               "requirement-no-activity", "safety-function-not-in-product", "schematic-note-vs-fitted")
GATE_MEASURED = ("diode-or-leakage", "driver-bench-only")
TABLE: dict[str, dict] = {}
ALIASES: dict[str, str] = {}


def _load() -> None:
    TABLE.clear()
    ALIASES.clear()
    for r in BUILT:
        TABLE[r["id"]] = r
    for rid, cls, title, needs, sev, subject, src in PROPOSED:
        if rid in TABLE:
            continue
        TABLE[rid] = _row(rid, cls, title, needs, sev, subject, EE, state=B if rid in IMPLEMENTED else P, src=src, measured="unmeasured")
    for r in TABLE.values():
        for a in r["aliases"]:
            ALIASES[a] = r["id"]
        if r["state"] == B and r["designed"] in LEVELS and r["severity"] in LEVELS \
                and LEVELS.index(r["designed"]) < LEVELS.index(r["severity"]):
            r["severity"] = r["designed"]
        if r["id"] in GATE_MEASURED:
            r["measured"] = "measured"


_load()


def get(rid: str) -> dict | None:
    return TABLE.get(rid) or TABLE.get(ALIASES.get(rid, ""))


def require(rid: str) -> dict:
    r = get(rid)
    if r is None:
        raise UnregisteredRule(f"rule {rid!r} is not in the registry (rules.py): register it before a detector emits it")
    return r


def built() -> list[dict]:
    return [r for r in TABLE.values() if r["state"] == B]


def proposed() -> list[dict]:
    return [r for r in TABLE.values() if r["state"] == P]


def canonical() -> list[dict]:
    return [TABLE[k] for k in sorted(TABLE)]


def version() -> str:
    blob = json.dumps(canonical(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def migrate(word: str | None) -> str:
    return MIGRATE.get(word or "info", "info")


def move(severity: str, steps: int) -> str:
    if severity not in LEVELS:
        return severity
    return LEVELS[max(0, min(len(LEVELS) - 1, LEVELS.index(severity) + steps))]


def reach_ceiling(rid: str, reach_class: str) -> str:
    r = require(rid)
    return (r.get("reach_classes") or {}).get(reach_class, "none") if r.get("reach_classes") else r["severity"]


PUBLIC = ("id", "cls", "title", "needs", "severity", "subject", "hw", "module", "state", "waivable", "measured", "exceptions",
          "fallback")


def public(r: dict) -> dict:
    out = {k: r[k] for k in PUBLIC}
    out["measured"] = r["measured"] or "unmeasured"
    out.update({"settle": r.get("settle") or settle_text(r["id"]), "gap": None, "since": "0.1", "from": r.get("from")})
    for k in ("reach_classes", "variants", "aliases"):
        if r.get(k):
            out[k] = r[k]
    return out


def settle_text(rid: str) -> str:
    from embarch_atlas import mapcheck, mismatch
    for table in (mismatch.SETTLE, mapcheck.SETTLE):
        if rid in table:
            return table[rid]
    return "the cited sources: one of them is wrong, or the design is"


def catalogue() -> dict:
    return {"schema": 1, "version": version(), "rules": [public(r) for r in canonical()],
            "not_checkable": [{"what": w, "why": y} for w, y in NOT_CHECKABLE],
            "doc_checks": [{"letter": letter, "title": t} for letter, t in doc_checks()]}


def render(cls: str | None = None) -> str:
    rows = [r for r in canonical() if cls is None or r["cls"] == cls]
    lines = [f"Rules (version {version()}): {sum(r['state'] == B for r in rows)} built, {sum(r['state'] == P for r in rows)} proposed and not run", ""]
    for c in CLASSES:
        sel = [r for r in rows if r["cls"] == c]
        if not sel:
            continue
        lines.append(f"{c} ({len(sel)})")
        for r in sel:
            tag = "" if r["state"] == B else "  [proposed]"
            lines.append(f"  {r['id']:34} {r['severity']:8} {r['title']}{tag}")
        lines.append("")
    lines.append("Not checkable from what the atlas reads")
    lines += [f"  {w}: {y}" for w, y in NOT_CHECKABLE]
    return "\n".join(lines) + "\n"


def explain(rid: str) -> str:
    r = require(rid)
    p = public(r)
    out = [f"{r['id']}  [{r['cls']}, {r['state']}, default {r['severity']}" + (f", designed {r['designed']}" if r["designed"] != r["severity"] else "") + "]",
           f"passes when: {r['title']}", f"reads: {', '.join(r['needs'])}" + ("; judged per hardware configuration" if r["hw"] else ""),
           f"settle: {p['settle']}", f"waivable: {'yes' if r['waivable'] else 'no'}; {r['measured'] or 'unmeasured'}"]
    if r["exceptions"]:
        out.append(f"exceptions: {', '.join(r['exceptions'])}")
    if r.get("reach_classes"):
        out.append("by reach class: " + ", ".join(f"{k} {v}" for k, v in r["reach_classes"].items() if v != "none"))
    if r.get("from"):
        out.append(f"from: {r['from']}")
    return "\n".join(out) + "\n"


def cmd_rules(args) -> int:
    if args.id:
        if get(args.id) is None:
            print(f"rules: no rule {args.id!r}", file=sys.stderr)
            return 2
        print(json.dumps(public(get(args.id)), indent=1) if args.json else explain(args.id), end="" if not args.json else "\n")
        return 0
    if args.json:
        cat = catalogue()
        if args.cls:
            cat["rules"] = [r for r in cat["rules"] if r["cls"] == args.cls]
        print(json.dumps(cat, indent=1, ensure_ascii=False))
        return 0
    print(render(args.cls), end="")
    return 0


def register(sub, groups) -> None:
    p = sub.add_parser("rules", help="the rule catalogue: every rule, built or proposed, and what the atlas cannot check")
    p.add_argument("id", nargs="?", help="one rule, explained")
    p.add_argument("--class", dest="cls", choices=CLASSES)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_rules)
