from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from embarch_atlas import graphpatch

PL1 = Path(__file__).resolve().parent / "fixtures" / "pl1"
BOARD = "main"
ATLAS = "pl1@0123456789ab"
PRIMARY = "main@A+chg-100ma+led-dim"
NO_CHG = "main@A+led-dim"
TEMP_PIN_B = "6"


def load(*parts: str):
    return json.loads((PL1.joinpath(*parts)).read_text())


def key_of(expr: str) -> str:
    return hashlib.sha256(expr.encode()).hexdigest()


def rev_b_netlist() -> dict:
    nl = copy.deepcopy(load("boards", BOARD, "netlist.json"))
    c = nl["components"]
    c["R8"].update({"mpn": "RC0402-10k", "value": "10k"})
    del c["U1"]["pins"]["11"]
    c["U1"]["pins"][TEMP_PIN_B] = {"name": "PC13", "net": "PH_TEMP_ADC"}
    c["TP11"] = {"mpn": "TP-1MM", "value": None, "dni": False, "pages": [3], "parts": ["TP11"], "sheets": ["Power"],
                 "pins": {"1": {"name": None, "net": "CHG_PROG"}}}
    nets = nl["nets"]
    nets["PH_TEMP_ADC"]["pins"] = sorted([p for p in nets["PH_TEMP_ADC"]["pins"] if p != "U1-11"] + [f"U1-{TEMP_PIN_B}"])
    nets["CHG_PROG"]["pins"] = sorted(nets["CHG_PROG"]["pins"] + ["TP11-1"])
    return nl


def rev_b_bom() -> list[dict]:
    bom = copy.deepcopy(load("boards", BOARD, "bom.json"))
    for row in bom:
        if row["ref"] == "R8":
            row.update({"mpn": "RC0402-10k", "value": "10k", "comment": "10k"})
    bom.append({"ref": "TP11", "mpn": "TP-1MM", "value": None, "dni": False, "description": "TEST POINT 1MM", "tolerance": None,
                "voltage": None, "power": None, "datasheet_link": None, "comment": "TP-1MM", "manufacturer": None, "footprint": None,
                "in_bom": True, "pins": 1})
    return bom


def revs() -> dict:
    return {"schema": 1, "board": BOARD, "revs": [
        {"rev": "A", "source": {"file": "main.pdf", "sha256": "a" * 64}, "after": None, "title_block_rev": "A",
         "declared": {"prov": "engineer-declared", "basis": "the title block"}},
        {"rev": "B", "source": {"file": "main-b.pdf", "sha256": "b" * 64}, "after": "A", "title_block_rev": "B",
         "declared": {"prov": "engineer-declared", "basis": "the title block"}}]}


def reworks() -> dict:
    fp = {"parts": {"R8": {"mpn": "RC0402-2k", "value": "2k", "dni": False, "pins": "41ab" * 4}}, "nets": {}}
    return {"schema": 1, "board": BOARD, "reworks": [
        {"id": "rw:main:chg-100ma", "kind": "rework", "name": "Charge current down to 100 mA", "base": "A", "order": "2026-10-02",
         "status": "confirmed", "prov": "engineer-confirmed",
         "origin": {"by": "llm", "drafted": "2026-10-01", "confirmed": "2026-10-02"},
         "cites": [{"doc": "issue:EE-12", "key": "9f1c"}], "issues": ["issue:EE-12"],
         "ops": [{"op": "value", "ref": "R8", "value": "10k", "mpn": "RC0402-10k", "expect": {"value": "2k", "mpn": "RC0402-2k"}}],
         "claims": [], "requires": [], "excludes": [], "supersedes": [], "fp": fp,
         "revisions": {"A": {"state": "applies"},
                       "B": {"state": "absorbed", "prov": "deterministic", "evidence": [{"op": 0, "holds": "R8 is 10k in rev B"}]}}},
        {"id": "rw:main:temp-adc", "kind": "rework", "name": "Probe temperature onto an ADC pin", "base": "A", "order": "2026-10-09",
         "status": "proposed", "prov": "llm-unverified", "cites": [{"doc": "issue:EE-14", "key": "07be"}], "issues": ["issue:EE-14"],
         "ops": [{"op": "cut", "net": "PH_TEMP_ADC", "isolate": ["U1-11"], "expect": {"net": "PH_TEMP_ADC", "pins": ["U1-11"]}},
                 {"op": "wire", "join": [f"U1-{TEMP_PIN_B}", "PH_TEMP_ADC"], "expect": {f"U1-{TEMP_PIN_B}": None}}],
         "claims": [], "requires": [], "excludes": [], "supersedes": []},
        {"id": "rw:main:led-dim", "kind": "rework", "name": "Status LED dimmer", "base": "A", "order": "2026-10-12",
         "status": "confirmed", "prov": "engineer-confirmed", "origin": {"by": "engineer", "drafted": "2026-10-12", "confirmed": "2026-10-12"},
         "ops": [{"op": "value", "ref": "R25", "value": "4.7k", "mpn": "RC0402-4k7", "expect": {"value": "1k", "mpn": "RC0402-1k"}},
                 {"op": "note", "text": "a drop of black paint over the LED's top face"}],
         "claims": ["led-current-over-rating||hw:main:D2"], "requires": [], "excludes": [], "supersedes": [],
         "fp": {"parts": {"R25": {"mpn": "RC0402-1k", "value": "1k", "dni": False, "pins": "77cd" * 4}}, "nets": {}},
         "revisions": {"A": {"state": "applies"}, "B": {"state": "still-needed", "prov": "deterministic", "evidence": []}}}]}


def variants() -> dict:
    return {"schema": 1, "default": "var:standard", "variants": [
        {"id": "var:standard", "name": "Standard", "status": "confirmed", "prov": "engineer-declared", "source": "declared",
         "boards": {BOARD: {"ops": [{"op": "note", "text": "every part as drawn"}]}}},
        {"id": "var:lite", "name": "Lite, no log flash", "status": "confirmed", "prov": "engineer-declared", "source": "bom",
         "boards": {BOARD: {"ops": [{"op": "dnp", "ref": r, "expect": {"dni": False}} for r in ("U6", "C34", "R26", "R27", "R28")]}}}]}


def configs() -> dict:
    return {"schema": 1, "configs": [
        {"id": "cfg:a-lab", "name": "Rev A as shipped to the lab", "expr": PRIMARY, "prov": "engineer-declared", "basis": "said in session"},
        {"id": "cfg:b", "name": "Rev B", "expr": "main@B", "prov": "engineer-declared", "basis": None}]}


def units() -> dict:
    return {"schema": 1, "units": [
        {"id": "unit:bench-1", "name": "Bench unit 1", "config": "main@A+chg-100ma", "hardware_id": "BENCH-0001", "prov": "engineer-declared",
         "history": [{"date": "2026-10-01", "config": "main@A", "basis": None},
                     {"date": "2026-10-03", "config": "main@A+chg-100ma", "basis": "reworked at the bench"}]}]}


def hw_issues() -> dict:
    return {"schema": 1, "issues": [
        {"id": "issue:EE-12", "title": "Charge current exceeds the cell's limit", "board": BOARD,
         "source": {"file": "issues/EE-12.md", "key": "9f1c"}, "found_on": "A", "kind": "electrical",
         "subject": ["hw:main:R8", "hw:main:U2"], "violations": [CHARGE_KEY], "reworks": ["rw:main:chg-100ma"], "fixed_in": ["rev:main:B"],
         "prov": "engineer-confirmed", "status": "confirmed", "basis": "the issue export"},
        {"id": "issue:EE-14", "title": "Probe temperature on a pin with no ADC channel", "board": BOARD,
         "source": {"file": "issues/EE-14.md", "key": "07be"}, "found_on": "A", "kind": "electrical",
         "subject": ["pin:PA2"], "violations": [], "reworks": ["rw:main:temp-adc"], "fixed_in": ["rev:main:B"],
         "prov": "llm-unverified", "status": "proposed", "basis": None},
        {"id": "issue:EE-15", "title": "Battery terminal marking on the silkscreen", "board": BOARD,
         "source": {"file": "issues/EE-15.md", "key": "31aa"}, "found_on": "A", "kind": "silkscreen", "subject": [], "violations": [],
         "reworks": [], "fixed_in": [], "prov": "engineer-declared", "status": "confirmed", "basis": None}]}


CHARGE_KEY = "battery-chain|charge-current|hw:main:R8,hw:main:U2"
ADC_KEY = "device-signal-mismatch||pin:PA2"
SINGLE_KEY = "net-single-member||net:main:EXP_GPIO"
BENCH_KEY = "driver-bench-only||code:fw:drivers/charger"


def waivers() -> dict:
    return {"schema": 1, "waivers": [
        {"id": "wv:net-single-member:main-exp-gpio", "rule": "net-single-member", "entity": "net:main:EXP_GPIO", "key": SINGLE_KEY,
         "reason": "expansion GPIO, the second pin is on the plug-in board", "by": "engineer", "date": "2026-12-06",
         "basis": "said in session, 2026-12-06", "prov": "engineer-declared", "when": None, "target": None, "until": None,
         "severity": "info", "build_kind": "bring-up", "fingerprint": "9c1e" * 4,
         "covered": {"net": "EXP_GPIO", "pins": ["U1-30"]}}]}


def violation(n: int, rule: str, cls: str, sev: str, state: str, key: str, subject: list[str], summary: str, **kw) -> dict:
    v = {"id": f"V{n}", "rule": rule, "cls": cls, "variant": key.split("|")[1] or None, "severity": sev, "state": state, "key": key,
         "subject": subject, "entity": subject[0], "marks": list(subject), "reads": [f"{s}.value" if s.startswith("hw:") else s for s in subject],
         "reads_declared": False, "values": {}, "planes": ["hardware", "hardware"], "summary": summary,
         "evidence": [{"src": "schematic", "says": summary, "cite": {"t": "pdf", "doc": "main", "p": 3}}],
         "settle": "the cell's datasheet against the charger's set point", "settle_cmd": None,
         "waive_cmd": f"embarch-atlas waive {rule} {subject[0]} --reason \"<why>\" --basis \"<who, where>\"",
         "waiver": None, "fixed_by": [], "fixed_kind": None, "would_fix_by": [], "fix": [], "introduced_by": [], "not_evaluated": None,
         "exception": None, "built_for": None, "in_configs": [], "issue": None, "new": False, "tier": "core", "feature": None, "question": None,
         "focus": f"#atlas?focus={subject[0]}"}
    v.update(kw)
    return v


def violations(primary: bool = True) -> dict:
    fixed = dict(fixed_by=["rw:main:chg-100ma"], fixed_kind="hardware-fault", issue="issue:EE-12") if primary else \
        dict(fix=["rw:main:chg-100ma"], issue="issue:EE-12")
    rows = [
        violation(1, "battery-chain", "supply", "error", "fixed" if primary else "open", CHARGE_KEY, ["hw:main:R8", "hw:main:U2"],
                  "the charger's set point (R8 2 kΩ: 500 mA) is above the cell's maximum charge current (200 mA)",
                  values={"set_ma": 500, "cell_max_ma": 200}, **fixed),
        violation(2, "device-signal-mismatch", "dt-vs-hardware", "error", "open", ADC_KEY, ["pin:PA2"],
                  "the devicetree reads the probe temperature on a pin with no ADC channel", would_fix_by=[], issue="issue:EE-14"),
        violation(3, "net-single-member", "electrical", "info", "waived", SINGLE_KEY, ["net:main:EXP_GPIO"], "a named net with one pin",
                  waiver={"id": "wv:net-single-member:main-exp-gpio", "reason": "expansion GPIO, the second pin is on the plug-in board",
                          "date": "2026-12-06", "by": "engineer", "lapsed": None, "changed": []}),
        violation(4, "driver-bench-only", "firmware-coverage", "warning", "excepted", BENCH_KEY, ["code:fw:drivers/charger"],
                  "only shell commands reach the charger driver", planes=["firmware", "firmware"],
                  exception={"kind": "bench-only", "says": "bench-only by declaration (the engineer, 2026-12-01)",
                             "covered": {"reach:code:fw:drivers/charger": ["shell:charger"]}, "changed": []}),
    ]
    by_state = {s: sum(1 for v in rows if v["state"] == s) for s in ("waived", "lapsed", "fixed", "excepted", "not-evaluated")}
    live = [v for v in rows if v["state"] in ("open", "lapsed", "not-evaluated", "would-fix", "exception-lapsed")]
    expr = PRIMARY if primary else NO_CHG
    return {"schema": 1, "atlas": ATLAS,
            "config": {"id": "cfg:a-lab" if primary else expr, "expr": expr, "name": "Rev A as shipped to the lab" if primary else None,
                       "key": key_of(expr), "primary": primary, "preview": False},
            "base": {"atlas": ATLAS, "config": "main@A"}, "build_kind": "bring-up",
            "judged_against": {"expr": PRIMARY, "newer": "main@B", "built_for": None if primary else PRIMARY},
            "rules_version": "5d0c2a91b7e4",
            "counts": {"error": sum(v["severity"] == "error" for v in live), "warning": sum(v["severity"] == "warning" for v in live),
                       "info": sum(v["severity"] == "info" for v in live), "waived": by_state["waived"], "waived_error": 0,
                       "lapsed": by_state["lapsed"], "fixed": by_state["fixed"], "excepted": by_state["excepted"],
                       "not_evaluated": by_state["not-evaluated"], "hidden": 0, "new": 0, "cleared": 0},
            "rules": [{"id": r, "cls": c, "severity": s, "default": s, "configured": None, "ran": 1, "passed": 0,
                       "open": sum(1 for v in live if v["rule"] == r), "hidden": 0, "collapsed": False, "measured": "unmeasured"}
                      for r, c, s in sorted({(v["rule"], v["cls"], v["severity"]) for v in rows})],
            "not_run": [{"rule": "rc-time-vs-requirement", "why": "no logic-input threshold records for U7"}],
            "evaluated": {"battery-chain": [CHARGE_KEY]},
            "skipped": [],
            "violations": rows}


def rules_catalogue() -> dict:
    return {"schema": 1, "version": "5d0c2a91b7e4", "rules": [
        {"id": "battery-chain", "cls": "supply", "title": "the protector, the charger and the firmware stay inside the cell's limits",
         "planes": ["hardware", "hardware"], "needs": ["netlist", "bom", "records", "dt"], "severity": "warning",
         "variants": {"charge-current": {"title": "the charger's set point is at or under the cell's maximum charge current", "severity": "error"}},
         "subject": ["hw"], "hw": True, "settle": "the cell's datasheet against the charger's set point", "exceptions": [], "fallback": False,
         "gap": None, "module": "eerules", "since": "0.1", "state": "built", "waivable": True, "measured": "unmeasured", "from": "B E8"}],
        "not_checkable": [{"what": "silkscreen and pin-1 marks", "why": "the atlas reads no PCB layout"}],
        "doc_checks": [{"letter": "A", "title": "the record's quote is on its page"}]}


def hardware_section(current: str) -> dict:
    return {"current": {"id": "cfg:a-lab" if current == PRIMARY else current, "expr": current, "name": None, "key": key_of(current),
                        "primary": current == PRIMARY, "preview": False, "built_for": None if current == PRIMARY else PRIMARY},
            "boards": [{"label": BOARD, "revs": ["A", "B"]}],
            "reworks": [{"id": r["id"], "name": r["name"], "status": r["status"], "on": r["id"].split(":")[2] in current.split("+"),
                         "state": "applies", "ops": [{"text": json.dumps(o, sort_keys=True)} for o in r["ops"]],
                         "touched": [f"hw:main:{o['ref']}" for o in r["ops"] if o.get("ref")],
                         "fixes": [CHARGE_KEY] if r["id"] == "rw:main:chg-100ma" else [], "introduces": [],
                         "confirm_cmd": None if r["status"] == "confirmed" else f"embarch-atlas declare-rework {r['id']} --confirm --basis \"<who, where>\""}
                        for r in reworks()["reworks"]],
            "variants": [{"id": v["id"], "name": v["name"]} for v in variants()["variants"]],
            "configs": [{"id": c["id"], "expr": c["expr"], "name": c["name"], "key12": key_of(c["expr"])[:12],
                         "file": f"config/{key_of(c['expr'])[:12]}/overlay.json", "build_cmd": None} for c in configs()["configs"]],
            "units": [{"id": u["id"], "config": u["config"]} for u in units()["units"]],
            "issues": [{"id": "issue:EE-12", "state": "reworked"}, {"id": "issue:EE-14", "state": "open"},
                       {"id": "issue:EE-15", "state": "not-electrical"}],
            "matrix": {"reworks_by_rev": {r["id"]: {k: v["state"] for k, v in (r.get("revisions") or {}).items()} for r in reworks()["reworks"]}}}


def graph_v4(current: str = PRIMARY) -> dict:
    g = load("graph.v4.json")
    v = violations(primary=current == PRIMARY)
    g["schema"] = 4
    g["build_kind"] = "bring-up"
    rows = v["violations"]
    live = [r for r in rows if r["state"] in ("open", "lapsed", "not-evaluated", "would-fix", "exception-lapsed")]
    g["violations"] = {
        "counts": v["counts"], "config": v["config"], "judged_against": v["judged_against"],
        "groups": [{"severity": s, "rule": r, "cls": next(x["cls"] for x in live if x["rule"] == r),
                    "n": sum(1 for x in live if (x["severity"], x["rule"]) == (s, r)), "collapsed": False, "measured": "unmeasured",
                    "rows": [x["id"] for x in live if (x["severity"], x["rule"]) == (s, r)]}
                   for s, r in sorted({(x["severity"], x["rule"]) for x in live}, key=lambda t: (["error", "warning", "info"].index(t[0]), t[1]))],
        "folds": {"fixed": [x["id"] for x in rows if x["state"] == "fixed"], "waived": [x["id"] for x in rows if x["state"] == "waived"],
                  "excepted": [x["id"] for x in rows if x["state"] == "excepted"], "not_evaluated": [], "built_for": []},
        "rows": rows}
    g["rules"] = [{"id": r["id"], "cls": r["cls"], "title": r["title"], "severity": r["severity"], "measured": r["measured"], "state": r["state"]}
                  for r in rules_catalogue()["rules"]]
    g["hardware"] = hardware_section(current)
    for fp in g["map"]["footprints"]:
        if fp["id"] == "grp:main:charger":
            fp["viol"] = {"error": 0, "warning": 0, "info": 0, "fixed": 1, "waived": 0} if current == PRIMARY else \
                {"error": 1, "warning": 0, "info": 0, "fixed": 0, "waived": 0}
    return g


def index() -> dict:
    rows = [(PRIMARY, "cfg:a-lab", "primary", "main@A"), (NO_CHG, NO_CHG, "switch", "main@A"), ("main@A", "main@A", "base", None),
            ("main@B", "cfg:b", "named", None)]
    return {"schema": 1, "atlas": ATLAS, "primary": "cfg:a-lab",
            "configs": [{"id": i, "expr": e, "name": None, "key": key_of(e), "dir": f"config/{key_of(e)[:12]}", "base": b, "why": w}
                        for e, i, w, b in rows],
            "skipped": []}


def overlay(current: str = NO_CHG) -> dict:
    p = graphpatch.diff(graph_v4(PRIMARY), graph_v4(current))
    return {"schema": 1, "atlas": ATLAS,
            "config": {"id": current, "expr": current, "name": None, "key": key_of(current), "primary": False, "preview": False},
            "vs": PRIMARY, **p}


def dotted_netlist() -> dict:
    nl = copy.deepcopy(load("boards", BOARD, "netlist.json"))
    for p in nl["components"]["U1"]["pins"].values():
        n = p.get("name") or ""
        if len(n) >= 3 and n[0] == "P" and n[1] in "ABC" and n[2:].isdigit():
            p["name"] = f"P{'ABC'.index(n[1])}.{int(n[2:]):02d}"
    return nl


def install(ad: Path, revision_b: bool = False) -> None:
    from embarch_atlas import boardfiles
    from embarch_atlas.common import write_json
    from embarch_atlas import overlay
    from embarch_atlas.common import read_json
    doc = reworks()
    nl = read_json(ad / "boards" / BOARD / "netlist.json")
    for r in doc["reworks"]:
        if r["status"] == "confirmed":
            r["fp"] = overlay.fingerprint(nl, r["ops"])
    write_json(ad / "boards" / BOARD / "reworks.json", doc)
    write_json(ad / "boards" / "variants.json", variants())
    write_json(ad / "boards" / "configs.json", configs())
    write_json(ad / "boards" / "units.json", units())
    if revision_b:
        d = boardfiles.add_revision(ad, BOARD, "B", {"file": "main-b.pdf", "sha256": "b" * 64}, title_block_rev="B")
        write_json(d / "netlist.json", rev_b_netlist())
        write_json(d / "bom.json", rev_b_bom())
