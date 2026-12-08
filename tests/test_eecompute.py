from __future__ import annotations

import json
from pathlib import Path

from embarch_atlas.common import read_json, write_json

from test_eerules import NL, edit, found, move, part, project

BATCH_B = ("regulator-setpoint-vs-claim", "battery-chain", "event-output-unrouted", "board-file-cites-stale", "stale-driver-in-repo",
           "requirement-limit-vs-part-range", "requirement-action-no-part", "part-without-part-number", "supply-rail-vs-part-range",
           "driver-variant-vs-fitted-part", "event-pin-cannot-interrupt")


def doc(ad: Path, doc_id: str, part_no: str | None, kind: str = "datasheet", **records: list[dict]) -> None:
    d = ad / "docs" / doc_id
    write_json(d / "doc.json", {"doc_id": doc_id, "kind": kind, "part": part_no, "file": f"{doc_id}.pdf", "path": f"../src/{doc_id}.pdf",
                                "sha256": "4" * 64, "pages": 9})
    (d / "records").mkdir(parents=True, exist_ok=True)
    stem = doc_id.split("@")[0]
    for k, rows in records.items():
        (d / "records" / f"{k}.jsonl").write_text("".join(
            json.dumps({"kind": k, "doc": doc_id, "p": 2, "prov": "llm-verified", "q": r.get("q", "x"), **r, "id": f"{stem}.{k}.{r['id']}"}) + "\n"
            for r in rows))


def batch(ad: Path, atlas: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for v in found(ad, atlas, None) + [v for v in read_json(atlas / "violations.json")["violations"] if v["rule"] in BATCH_B]:
        if v["rule"] in BATCH_B:
            out.setdefault(v["rule"], []).append(v)
    return out


def test_stock_pl1_raises_nothing_above_the_tables(tmp_path):
    ad, atlas = project(tmp_path)
    rows = batch(ad, atlas)
    assert [v for vs in rows.values() for v in vs if v.get("variant") != "table"] == []


def boost(nl: dict, top: str = "150k", bot: str = "27k", inj: str | None = "4.7k") -> None:
    part(nl, "U30", "BST0-6", None, {"1": ("VIN", "VBAT"), "2": ("GND", "GND"), "3": ("FB", "BST_FB"), "4": ("SW", "BST_SW"),
                                      "5": ("EN", "BIAS_EN"), "6": ("VOUT", "BIAS_RAIL")})
    part(nl, "R60", "RC0402-x", top, {"1": (None, "BIAS_RAIL"), "2": (None, "BST_FB")})
    part(nl, "R61", "RC0402-x", bot, {"1": (None, "BST_FB"), "2": (None, "GND")})
    part(nl, "U31", "ELEC0-5", None, {"1": ("VDD", "BIAS_RAIL"), "2": ("GND", "GND"), "3": ("OUT", "ELEC_OUT")})
    if inj:
        part(nl, "R62", "RC0402-x", inj, {"1": (None, "BIAS_CTL"), "2": (None, "BST_FB")})
        part(nl, "R63", "RC0402-x", "1k", {"1": (None, "BIAS_CTL"), "2": (None, "PH_TEMP_ADC")})


def boost_docs(ad: Path) -> None:
    doc(ad, "bst0@a", "BST0-6", limit=[{"id": "VREF", "group": "ec", "sym": "VREF", "param": "Feedback voltage", "unit": "V",
                                        "min": 0.78, "typ": 0.8, "max": 0.82, "cond": "PWM mode"},
                                       {"id": "VOUT", "group": "recommended", "sym": "VOUT", "unit": "V", "min": 4.5, "max": 28}],
        pin=[{"id": "FB", "pin": "3", "name": "FB", "dir": "in"}, {"id": "VOUT", "pin": "6", "name": "VOUT", "dir": "power", "flow": "source"},
             {"id": "VIN", "pin": "1", "name": "VIN", "dir": "power", "type": "supply", "flow": "sink"}])
    doc(ad, "elec0@a", "ELEC0-5", limit=[{"id": "abs.VDD", "group": "abs", "sym": "VDD", "unit": "V", "max": 12},
                                         {"id": "rec.VDD", "group": "recommended", "sym": "VDD", "unit": "V", "min": 2.0, "max": 5.0}],
        pin=[{"id": "VDD", "pin": "1", "name": "VDD", "dir": "power", "type": "supply", "flow": "sink"}])


def test_a_regulator_set_above_its_consumers_recommended_maximum_and_its_table(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: boost(nl, inj=None))
    boost_docs(ad)
    rows = batch(ad, atlas)["regulator-setpoint-vs-claim"]
    by = {v["variant"]: v for v in rows}
    assert by["table"]["severity"] == "info" and by["table"]["values"]["table"]["released"][1] == round(0.8 * (1 + 150 / 27), 3)
    assert by["rec"]["severity"] == "warning" and "ELEC0" not in by["rec"]["summary"] and "U31" in by["rec"]["summary"]
    assert "abs" not in by


def test_a_regulator_whose_divider_is_halved_clears_and_a_comment_becomes_a_claim(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: boost(nl, top="100k", bot="27k", inj=None))
    boost_docs(ad)
    stamp = read_json(atlas / "atlas.json")
    stamp["build"]["from_worktree"] = {"dts_inputs_in_worktree": ["boards/pl1/pl1.dts"]}
    write_json(atlas / "atlas.json", stamp)
    dts = ad.parents[1] / "boards" / "pl1" / "pl1.dts"
    dts.parent.mkdir(parents=True, exist_ok=True)
    dts.write_text("/ {\n};\n/* R60 and R61 set the bias rail to about 6 V */\n&adc { status = \"okay\"; };\n")
    by = {v["variant"]: v for v in batch(ad, atlas)["regulator-setpoint-vs-claim"]}
    assert "rec" not in by and by["claim"]["severity"] == "warning" and by["claim"]["values"]["claim_v"] == 6.0


def test_an_injection_branch_low_asks_above_the_regulators_maximum(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: boost(nl, top="470k", bot="10k", inj="4.7k"))
    boost_docs(ad)
    by = {v["variant"]: v for v in batch(ad, atlas)["regulator-setpoint-vs-claim"]}
    assert set(by["table"]["values"]["table"]) >= {"released", "control low"}
    assert by["over-max"]["values"]["max_v"] == 28


def cell_and_protector(ad: Path, nl: dict) -> None:
    part(nl, "U40", "PROT0-10", None, {"1": ("VDD", "CELL_P"), "2": ("VSS", "CELL_N"), "3": ("CS", "GND"), "4": ("DSG", "PROT_DSG")})
    part(nl, "R70", "RC0402-30m", "30m", {"1": (None, "GND"), "2": (None, "CELL_N")})


def battery_docs(ad: Path) -> None:
    doc(ad, "cell0@a", None, limit=[
        {"id": "cap", "group": "ec", "sym": "Typical Capacity", "unit": "mAh", "typ": 200},
        {"id": "Max_Charge_Voltage", "group": "recommended", "sym": "Max Charge Voltage", "unit": "V", "max": 4.2},
        {"id": "Cut-off_Voltage", "group": "recommended", "sym": "Cut-off Voltage", "unit": "V", "min": 2.75},
        {"id": "Max_Charge_Current", "group": "recommended", "sym": "Max Charge Current", "unit": "mA", "max": 200},
        {"id": "Max_Discharge_Current", "group": "recommended", "sym": "Max Discharge Current", "unit": "mA", "max": 600}])
    doc(ad, "prot0@a", "PROT0", limit=[
        {"id": f"variant.{s}.PROT0-10", "group": "other", "sym": s, "cond": "PROT0-10", "unit": u, "nom": v}
        for s, u, v in (("OVP", "V", 4.425), ("UVP", "V", 2.5), ("OCC", "mV", -15), ("OCD", "mV", 15))],
        pin=[{"id": n, "pin": p, "name": n, "dir": "power" if n in ("VDD", "VSS") else "in", **({"type": "supply"} if n == "VDD" else {})}
             for p, n in (("1", "VDD"), ("2", "VSS"), ("3", "CS"), ("4", "DSG"))])


def test_the_battery_chain_against_its_cell(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: cell_and_protector(ad, nl))
    battery_docs(ad)
    dt = read_json(atlas / "dt.json")
    dt["nodes"]["/charger"]["props"] = {"battery-discharge-current-limit-milliamp": {"val": 1000, "loc": "fw:boards/pl1/pl1.dts:9"}}
    write_json(atlas / "dt.json", dt)
    rows = {v["variant"]: v for v in batch(ad, atlas)["battery-chain"]}
    assert set(rows) == {"ovp", "uvp", "charge-trip", "charger-battery-discharge-current-limit-milliamp"}
    assert rows["charge-trip"]["values"]["value"] == 500.0 and rows["charge-trip"]["subject"] == ["hw:main:R70", "hw:main:U40"]
    assert {v["severity"] for v in rows.values()} == {"warning"}


def test_an_event_output_on_a_one_pin_net_is_info(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: part(nl, "U41", "ACC0-12", None, {"1": ("VDD", "VDD_3V3"), "2": ("GND", "GND"), "3": ("INT1", "ACC_INT1"),
                                                                "4": ("INT2", "EXP_GPIO")}))
    rows = batch(ad, atlas)["event-output-unrouted"]
    assert [(v["subject"], v["severity"]) for v in rows] == [(["pad:main:U41-3"], "info")]


def test_a_board_file_citing_a_schematic_the_atlas_no_longer_reads(tmp_path):
    ad, atlas = project(tmp_path)
    (ad / "atlas.toml").write_text('[[boards]]\nlabel = "main"\npdf = "pl1-main-b.pdf"\n')
    write_json(ad / "inventory" / "manifest.json", {"documents": [{"file": "pl1-main-a.pdf", "kind": "schematic"},
                                                                  {"file": "pl1-main-b.pdf", "kind": "schematic"}]})
    stamp = read_json(atlas / "atlas.json")
    stamp["build"]["from_worktree"] = {"dts_inputs_in_worktree": ["boards/pl1/pl1.dts"]}
    write_json(atlas / "atlas.json", stamp)
    dts = ad.parents[1] / "boards" / "pl1" / "pl1.dts"
    dts.parent.mkdir(parents=True, exist_ok=True)
    dts.write_text("/*\n * PL-1 main board (pl1-main-a.pdf)\n */\n/ {\n};\n")
    rows = batch(ad, atlas)["board-file-cites-stale"]
    assert [(v["subject"], v["severity"]) for v in rows] == [(["src:fw:boards/pl1/pl1.dts"], "warning")]
    dts.write_text("/*\n * PL-1 main board (pl1-main-b.pdf)\n */\n/ {\n};\n")
    assert "board-file-cites-stale" not in batch(ad, atlas)


def test_a_repo_driver_for_a_part_no_board_fits(tmp_path):
    ad, atlas = project(tmp_path)
    dt = read_json(atlas / "dt.json")
    dt["drivers_not_built"] = {"acme_gg100": ["fw:drivers/fuel_gauge/gg100/gg100.c"]}
    dt["drivers"]["acme_gg200"] = ["fw:drivers/fuel_gauge/gg200/gg200.c"]
    write_json(atlas / "dt.json", dt)
    rows = batch(ad, atlas)["stale-driver-in-repo"]
    assert [v["subject"] for v in rows] == [["code:fw:drivers/fuel_gauge/gg100"]] and "acme_gg200" in rows[0]["summary"]


def requirement(ad: Path, rid: str, text: str, note: str | None = None, modality: str | None = None) -> dict:
    return {"id": rid, "rid": rid, "text": text, "q": text, **({"note": note} if note else {}), **({"modality": modality} if modality else {})}


def link(ad: Path, fid: str, rids: list[str]) -> None:
    fp = ad / "features.json"
    f = read_json(fp)
    feat = next(x for x in f["features"] if x["id"] == fid)
    feat["requirements"] = feat.get("requirements", []) + [{"id": f"req:{r}", "prov": "engineer-declared", "basis": "test"} for r in rids]
    write_json(fp, f)


def test_a_required_limit_above_the_sensing_parts_range(tmp_path):
    ad, atlas = project(tmp_path)
    groups = read_json(ad / "boards" / "main" / "groups.json")
    g = next(x for x in groups["groups"] if (x.get("home") or {}).get("feature"))
    fid, ref = g["home"]["feature"], g["members"][0]["ref"]
    mpn = read_json(ad / "boards" / "main" / "netlist.json")["components"][ref]["mpn"]
    doc(ad, "sns0@a", mpn, limit=[{"id": f"P_range.{mpn}", "group": "recommended", "param": "pressure range, gage", "unit": "mmHg",
                                   "min": 0, "max": 300, "cond": mpn}])
    doc(ad, "prd0@a", None, kind="prd", requirement=[requirement(ad, "prd.1.limit", "Cuff pressure limit 10 psi.")])
    link(ad, fid, ["prd.1.limit"])
    rows = batch(ad, atlas)["requirement-limit-vs-part-range"]
    assert [(v["subject"], v["severity"]) for v in rows] == [(["hw:main:" + ref, "req:prd.1.limit"], "warning")]
    assert rows[0]["values"]["asked_mmhg"] == 517.1


def test_a_shall_action_with_no_part_to_perform_it_and_one_with_a_valve(tmp_path):
    ad, atlas = project(tmp_path)
    groups = read_json(ad / "boards" / "main" / "groups.json")
    g = next(x for x in groups["groups"] if (x.get("home") or {}).get("feature"))
    fid = g["home"]["feature"]
    doc(ad, "prd0@a", None, kind="prd", requirement=[requirement(ad, "prd.2.vent", "The device shall vent the cuff on overpressure.",
                                                                 modality="shall")])
    link(ad, fid, ["prd.2.vent"])
    rows = batch(ad, atlas)["requirement-action-no-part"]
    assert [v["subject"] for v in rows] == [["req:prd.2.vent"]] and fid in rows[0]["marks"]


def test_a_fitted_part_with_no_part_number_and_no_value(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: part(nl, "J9", None, None, {"1": (None, "EXP_GPIO")}))
    rows = batch(ad, atlas)["part-without-part-number"]
    assert [(v["subject"], v["severity"]) for v in rows] == [(["hw:main:J9"], "info")]
    edit(ad, NL, lambda nl: nl["components"]["J9"].update({"dni": True}))
    assert "part-without-part-number" not in batch(ad, atlas)


def test_an_event_signal_on_a_nordic_port_with_no_gpiote_link(tmp_path):
    from test_noise_families import project as nordic_project, mcu_with
    from test_join import _comp, _use
    from test_join_nordic import GPIO0, GPIO1

    def dt_edit(dt, port_pin="P1.08"):
        dt["nodes"][GPIO0]["refs"] = [{"node": "/soc/gpiote@0", "prop": "gpiote-instance"}]
        dt["nodes"][GPIO1]["refs"] = []
        dt["nodes"]["/soc/i2c@0/acc@19"] = {"labels": ["acc"], "compats": ["acme,acc0"], "okay": True, "ordinal": 70, "regs": [[0x19, None]],
                                           "parent": "/soc", "props": {}}
        dt["uses"].append(_use(port_pin, "/soc/i2c@0/acc@19", "gpio", "irq-gpios", ["acc"], "acme,acc0", flags="ACTIVE_LOW", index=0,
                               loc="fw:board.dts:30"))
    comps = {"U1": mcu_with({8: ("P1.08", "ACC_INT"), 9: ("P0.08", "ACC_INT0")}),
             "U7": _comp("ACC0-12", pins={1: ("INT1", "ACC_INT"), 2: ("INT2", "ACC_INT0"), 3: ("VDD", "3V3"), 4: ("GND", "GND")})}
    _ad, atlas = nordic_project(tmp_path / "a", comps, dt_edit)
    rows = [v for v in read_json(atlas / "violations.json")["violations"] if v["rule"] == "event-pin-cannot-interrupt"]
    assert [(v["subject"], v["severity"]) for v in rows] == [(["pin:P1.08"], "warning")]
    _ad, atlas = nordic_project(tmp_path / "b", comps, lambda dt: dt_edit(dt, "P0.08"))
    rows = [v for v in read_json(atlas / "violations.json")["violations"] if v["rule"] == "event-pin-cannot-interrupt"]
    assert [v["subject"] for v in rows] == [["pin:P1.08"]] and rows[0]["severity"] == "warning"


def test_a_bus_device_whose_compatible_names_another_variant_of_the_fitted_part(tmp_path):
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: part(nl, "P5", "PRS0300YG001", None, {"1": ("SDA", "EXP_I2C_SDA"), "2": ("SCL", "EXP_I2C_SCL"),
                                                                   "3": ("VDD", "VDD_3V3"), "4": ("GND", "GND")}))

    def node(compat):
        dt = read_json(atlas / "dt.json")
        dt["nodes"]["/soc/i2c@40005400/ps@28"] = {"labels": ["pressure"], "compats": [compat], "okay": True, "ordinal": 90,
                                                 "regs": [[0x28, None]], "parent": "/soc/i2c@40005400", "on_bus": ["i2c"], "props": {}}
        write_json(atlas / "dt.json", dt)
    node("acme,prs0025pa")
    rows = batch(ad, atlas)["driver-variant-vs-fitted-part"]
    assert [(v["subject"], v["severity"]) for v in rows] == [(["dt:pressure", "hw:main:P5"], "warning")]
    node("acme,prs0300yg")
    assert "driver-variant-vs-fitted-part" not in batch(ad, atlas)


def test_one_rule_two_findings_a_hardware_one_and_a_devicetree_one_get_their_own_fixed_kind(tmp_path):
    from embarch_atlas import violation
    ad, atlas = project(tmp_path)
    edit(ad, NL, lambda nl: boost(nl, top="100k", bot="27k", inj=None))
    boost_docs(ad)
    stamp = read_json(atlas / "atlas.json")
    stamp["build"]["from_worktree"] = {"dts_inputs_in_worktree": ["boards/pl1/pl1.dts"]}
    write_json(atlas / "atlas.json", stamp)
    dts = ad.parents[1] / "boards" / "pl1" / "pl1.dts"
    dts.parent.mkdir(parents=True, exist_ok=True)
    dts.write_text("/ {\n};\n/* R60 and R61 set the bias rail to about 6 V */\n&adc { status = \"okay\"; };\n")
    rows = {v["variant"]: v for v in found(ad, atlas, "regulator-setpoint-vs-claim")}
    assert rows["table"]["reads_declared"] and all(not r.startswith(violation.BUILD_READS) for r in rows["table"]["reads"])
    assert violation.fixed_kind_of(rows["table"]) == ("hardware-fault", "finding")
    assert any(r.startswith("fw:") for r in rows["claim"]["reads"])
    assert violation.fixed_kind_of(rows["claim"]) == ("build-dependency", "finding")
    undeclared = dict(rows["claim"], reads=[], reads_declared=False)
    assert violation.fixed_kind_of(undeclared) == ("build-dependency", "rule")
