from __future__ import annotations

from pathlib import Path

from embarch_atlas import fwcover, violation
from embarch_atlas.common import write_json


def atlas(tmp: Path, reach: dict, feats: list[dict], tiers: dict) -> tuple[Path, Path]:
    ad = tmp / "ad"
    at = ad / "atlases" / "x@000000000000"
    write_json(at / "flow.json", {"reach": reach})
    write_json(ad / "features.json", {"schema": 1, "features": feats})
    write_json(ad / "story.json", {"tiers": {k: {"tier": v} for k, v in tiers.items()}})
    write_json(ad / "boards" / "main" / "groups.json", {"groups": [{"id": f"grp:main:{f['id'][5:]}", "home": {"feature": f["id"]},
                                                                     "members": []} for f in feats if f.get("kind") != "commons"]})
    return ad, at


def feat(fid: str, mods: list[str], parent: str | None = None, **kw) -> dict:
    return {"id": fid, "parent": parent, "kind": "product", "modules": [{"id": m, "prov": "deterministic"} for m in mods], **kw}


PH = feat("feat:ph-measurement", ["code:fw:drivers/adc_afe"])
TEMP = feat("feat:temp-comp", ["code:fw:drivers/temp"], parent="feat:ph-measurement")
BUZZ = feat("feat:buzzer", ["code:fw:drivers/buzzer"])
CLOUD = feat("feat:cloud", [], elsewhere=[{"what": "the phone application", "prov": "engineer-declared", "basis": "the owner, 2026-12-01"}])
REACH = {"code:fw:drivers/adc_afe": {"class": "bench-only"}, "code:fw:drivers/temp": {"class": "possible"},
         "code:fw:drivers/buzzer": {"class": "unreached"}}
TIERS = {"feat:ph-measurement": "core", "feat:buzzer": "dormant", "feat:cloud": "transport"}


def run(tmp: Path, kind: str = "bring-up", feats=None, reach=None) -> dict:
    ad, at = atlas(tmp, reach or REACH, feats or [PH, TEMP, BUZZ, CLOUD], TIERS)
    L = violation.Ledger({"main"})
    L.emit("driver-bench-only", ["code:fw:drivers/adc_afe"], "only shell commands reach the AFE driver", severity="info")
    fwcover.run(L, ad, at, kind)
    return {v["subject"][0]: v for v in L.rows.values()}


def test_a_core_feature_with_no_code_in_product_reach_warns_and_errors_in_production(tmp_path):
    rows = run(tmp_path / "a")
    ph = rows["feat:ph-measurement"]
    assert (ph["rule"], ph["severity"], ph["state"]) == ("feature-no-code", "warning", "open") and "bench-only" in ph["summary"]
    assert rows["code:fw:drivers/adc_afe"]["severity"] == "warning" and "core" in rows["code:fw:drivers/adc_afe"]["severity_reason"]
    assert run(tmp_path / "b", "production")["feat:ph-measurement"]["severity"] == "error"


def test_an_honest_unknown_raises_at_most_info(tmp_path):
    temp = run(tmp_path)["feat:temp-comp"]
    assert temp["severity"] == "info" and "not traced" in temp["severity_reason"]


def test_dormant_and_elsewhere_are_excepted_and_printed(tmp_path):
    rows = run(tmp_path)
    assert rows["feat:buzzer"]["state"] == "excepted" and rows["feat:buzzer"]["exception"]["kind"] == "dormant"
    assert rows["feat:cloud"]["state"] == "excepted" and rows["feat:cloud"]["exception"]["kind"] == "elsewhere"
    assert "the phone application" in rows["feat:cloud"]["exception"]["says"]


def test_a_bench_only_declaration_folds_until_what_it_covered_changes_and_never_in_production(tmp_path):
    declared = dict(PH, bench_only={"prov": "engineer-declared", "basis": "the owner, 2026-12-01",
                                    "covered": {"modules": ["code:fw:drivers/adc_afe"]}})
    rows = run(tmp_path / "a", feats=[declared])
    assert rows["feat:ph-measurement"]["state"] == "excepted" and rows["code:fw:drivers/adc_afe"]["state"] == "excepted"
    moved = dict(declared, modules=declared["modules"] + [{"id": "code:fw:drivers/adc2", "prov": "deterministic"}])
    rows = run(tmp_path / "b", feats=[moved], reach=dict(REACH, **{"code:fw:drivers/adc2": {"class": "bench-only"}}))
    assert rows["feat:ph-measurement"]["state"] == "exception-lapsed"
    assert run(tmp_path / "c", "production", feats=[declared])["feat:ph-measurement"]["state"] == "open"


def test_the_cli_declares_bench_only_with_what_it_covers(tmp_path):
    import pl1_fw
    from embarch_atlas import cli
    from embarch_atlas.common import read_json
    ad, _at = pl1_fw.make(tmp_path)
    fid = next(f["id"] for f in read_json(ad / "features.json")["features"] if f.get("modules"))
    assert cli.main(["--atlas-dir", str(ad), "declare-feature", fid[5:], "--bench-only"]) == 2
    assert cli.main(["--atlas-dir", str(ad), "declare-feature", fid[5:], "--bench-only", "--basis", "the owner, in session"]) == 0
    f = next(x for x in read_json(ad / "features.json")["features"] if x["id"] == fid)
    assert f["bench_only"]["basis"] == "the owner, in session" and f["bench_only"]["covered"]["modules"]
    assert cli.main(["--atlas-dir", str(ad), "declare-feature", fid[5:], "--elsewhere", "the phone application", "--basis", "the owner"]) == 0
    f = next(x for x in read_json(ad / "features.json")["features"] if x["id"] == fid)
    assert f["elsewhere"][-1]["what"] == "the phone application"


def prd(ad: Path, rid: str, text: str, fw: bool = True) -> None:
    import json
    d = ad / "docs" / "pl1-prd@1.2"
    write_json(d / "doc.json", {"doc_id": "pl1-prd@1.2", "kind": "prd", "title": "PL-1 requirements"})
    (d / "records").mkdir(parents=True, exist_ok=True)
    (d / "records" / "requirement.jsonl").write_text(json.dumps({"kind": "requirement", "id": f"pl1-prd@1.2:{rid}", "rid": rid, "text": text,
                                                                "fw_relevant": fw, "p": 4, "doc": "pl1-prd@1.2"}) + "\n")


def coverage(tmp: Path, reach: dict, feats: list[dict], activities: list[dict] | None = None, kind: str = "bring-up", reqs=()) -> dict:
    ad, at = atlas(tmp, reach, feats, TIERS)
    write_json(at / "flow.json", {"reach": reach, "activities": activities or []})
    for rid, text in reqs:
        prd(ad, rid, text)
    L = violation.Ledger({"main"})
    fwcover.run(L, ad, at, kind)
    return {(v["rule"], v["subject"][0]): v for v in L.rows.values()}


def test_a_driver_that_only_runs_itself_is_info_and_an_input_driver_is_not_raised(tmp_path):
    reach = {"code:fw:drivers/temp": {"class": "self-driven", "layer": "drv", "by": ["ent:init:temp_init"]},
             "code:zephyr:drivers/input/input_gpio_keys": {"class": "self-driven", "layer": "drv", "by": ["ent:init:gpio_keys_init"]},
             "code:fw:drivers/adc_afe": {"class": "product", "layer": "drv"}}
    rows = coverage(tmp_path, reach, [PH, TEMP])
    v = rows[("driver-self-only", "code:fw:drivers/temp")]
    assert v["severity"] == "info" and "ent:init:temp_init" in v["summary"] and v["feature"] == "feat:temp-comp"
    assert ("driver-self-only", "code:zephyr:drivers/input/input_gpio_keys") not in rows


def test_a_firmware_relevant_shall_with_no_activity_in_product_reach_warns(tmp_path):
    ph = feat("feat:ph-measurement", ["code:fw:drivers/adc_afe"], requirements=[{"id": "req:PL-007"}])
    reach = {"code:fw:drivers/adc_afe": {"class": "product", "layer": "drv"}}
    req = [("PL-007", "The logger shall alarm when the pH is over its range")]
    rows = coverage(tmp_path / "a", reach, [ph], [{"id": "act:sample", "feature": "feat:ph-measurement", "reach": "bench-only"}], reqs=req)
    assert rows[("requirement-no-activity", "req:PL-007")]["severity"] == "info"
    rows = coverage(tmp_path / "b", reach, [ph], [{"id": "act:sample", "feature": "feat:ph-measurement", "reach": "product"}], reqs=req)
    assert ("requirement-no-activity", "req:PL-007") not in rows


def test_a_watchdog_reached_only_from_the_shell_warns_and_errors_in_production(tmp_path):
    reach = {"code:fw:drivers/watchdog/wdt_feed": {"class": "bench-only", "layer": "drv"},
             "code:fw:drivers/adc_afe": {"class": "product", "layer": "drv"}}
    rows = coverage(tmp_path / "a", reach, [PH])
    assert rows[("safety-function-not-in-product", "code:fw:drivers/watchdog/wdt_feed")]["severity"] == "warning"
    rows = coverage(tmp_path / "b", reach, [PH], kind="production")
    assert rows[("safety-function-not-in-product", "code:fw:drivers/watchdog/wdt_feed")]["severity"] == "error"
