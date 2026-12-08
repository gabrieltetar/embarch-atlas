from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import pl1_image

REPO = Path(__file__).resolve().parents[1]
APP = "code:fw:apps/pl1/src/"


@pytest.fixture(scope="module")
def flow() -> dict:
    return pl1_image.flow_of_fixture()


def by_id(items: list[dict]) -> dict:
    return {x["id"]: x for x in items}


def test_flow_matches_the_golden_file_and_the_schema(flow):
    jsonschema.Draft202012Validator(json.loads((REPO / "schemas" / "flow.schema.json").read_text())).validate(flow)
    assert flow == json.loads((pl1_image.FW / "flow.json").read_text())


def test_nine_threads_with_priority_and_stack(flow):
    t = by_id(flow["threads"])
    assert set(t) == {"thr:main", "thr:ph_sample", "thr:power_mon", "thr:sysworkq", "thr:rx", "thr:shell", "thr:idle",
                      "thr:drift_check", "thr:soak"}
    assert all(x["stack_bytes"] for x in t.values())
    assert (t["thr:ph_sample"]["prio"], t["thr:ph_sample"]["stack_bytes"], t["thr:ph_sample"]["static"]) == (5, 1024, True)
    assert t["thr:ph_sample"]["entry"] == [APP + "ph_logger.c", "ph_sample_thread"]
    assert (t["thr:power_mon"]["prio"], t["thr:main"]["prio"], t["thr:sysworkq"]["prio"]) == (7, 0, -1)
    assert "CONFIG_MAIN_THREAD_PRIORITY" in t["thr:main"]["prio_basis"]
    assert t["thr:rx"]["created_in"] == ["code:zephyr:subsys/bluetooth", "bt_enable"] and t["thr:rx"]["prio"] is None
    assert [x["id"] for x in flow["threads"]][:4] == ["thr:sysworkq", "thr:main", "thr:ph_sample", "thr:power_mon"]


def test_the_state_machine_behind_a_wrapper_macro(flow):
    assert sorted(by_id(flow["machines"])) == ["sm:conn", "sm:pl1_sm"]
    m = by_id(flow["machines"])["sm:pl1_sm"]
    assert m["modules"] == [APP + "pl1_sm.c"]
    assert [s["name"] for s in m["states"]] == ["BOOT", "IDLE", "LOGGING", "LOW_BATT", "SYNC"]
    st = by_id(m["states"])
    assert st["st:pl1_sm:LOGGING"]["exit"] == [APP + "pl1_sm.c", "logging_exit"]
    assert {(t["from"], t["to"]) for t in m["transitions"]} >= {("st:pl1_sm:BOOT", "st:pl1_sm:IDLE"),
                                                                ("st:pl1_sm:LOGGING", "st:pl1_sm:SYNC")}


def test_entry_points_by_kind(flow):
    e = flow["entries"]
    inits = [(x["fn"], x["detail"]["order"]) for x in e if x["kind"] == "init" and x["detail"]["level"] == "APPLICATION"]
    assert inits == [("logstore_init", 1), ("ble_svc_init", 2), ("ph_logger_init", 3)]
    gatt = [x for x in e if x["kind"] == "callback" and x["detail"].get("gatt") and (x["module"] or "").startswith("code:fw:")]
    assert [(x["fn"], x["detail"]["op"]) for x in gatt] == [("log_fetch", "read")]
    assert {(x["kind"], x["fn"]) for x in e} >= {("work", "advertise_handler"), ("work", "logstore_flush"),
                                                 ("timer", "idle_timeout"), ("isr", "adc_stm32_isr"),
                                                 ("shell", "cmd_charger_status"), ("callback", "pl1_sm_batt_listener")}
    assert by_id(flow["ifc"])["ifc:gatt:pl1_log_svc"]["handlers"][-1] == [APP + "ble_svc.c", "log_fetch"]


def calls_of(flow, fn):
    return [c for c in flow["calls"] if c["from"][1] == fn]


def test_api_calls_are_closed_with_their_basis(flow):
    (c,) = calls_of(flow, "ph_sample_thread")
    assert (c["api"], c["slot"], c["scope"]) == ("api:adc_afe_driver_api", "read", "exact")
    assert c["targets"] == [{"dt": "dt:ph_afe", "to": ["code:fw:drivers/adc_afe", "adc_afe_read_raw"]}]
    assert "the only device with adc_afe_driver_api" in c["basis"]
    (c,) = calls_of(flow, "power_mon_thread")
    assert c["scope"] == "exact" and "device address of isense" in c["basis"] and "its name" in c["basis"]
    (c,) = calls_of(flow, "adc_afe_read_raw")
    assert c["targets"][0]["dt"] == "dt:adc1" and "ROM config" in c["basis"]
    (c,) = calls_of(flow, "cmd_charger_status")
    assert c["scope"] == "exact" and 'named "charger"' in c["basis"]
    (c,) = calls_of(flow, "logstore_flush")
    assert c["scope"] == "class" and sorted(t["dt"] for t in c["targets"]) == ["dt:flash_ctrl", "dt:logflash"]


def test_queue_and_bus_flows(flow):
    o = by_id(flow["objects"])
    assert o["obj:msgq:ph_readings"]["writers"] == [[APP + "ph_logger.c", "ph_sample_thread"]]
    assert o["obj:msgq:ph_readings"]["readers"] == [["code:fw:lib/logstore", "logstore_flush"]]
    assert o["obj:chan:batt_chan"]["readers"] == [[APP + "pl1_sm.c", "pl1_sm_batt_listener"]]
    msg = {(f["object"], f["from"][1], f["to"][1]) for f in flow["flows"] if f["kind"] == "msg"}
    assert ("obj:msgq:ph_readings", "ph_sample_thread", "logstore_flush") in msg
    assert ("obj:chan:batt_chan", "power_mon_thread", "pl1_sm_batt_listener") in msg


def test_reach_classes(flow):
    r = flow["reach"]
    assert r["code:fw:drivers/isense"]["class"] == "product"
    assert r["code:fw:drivers/charger"]["class"] == "bench-only"
    assert r["code:fw:drivers/led_status"]["class"] == "unreached"
    assert "ent:thread:ph_logger.ph_sample_thread" in r["code:fw:drivers/adc_afe"]["by"]
    assert r["code:fw:lib/logstore"]["class"] == "product"


def test_periods_states_and_activities(flow):
    a = by_id(flow["activities"])
    assert a["act:ph-sample"]["rate"]["value"] == 10000 and a["act:ph-sample"]["rate"]["on"] == "dt:ph_afe"
    assert a["act:power-mon"]["rate"] == {"value": 1000, "unit": "ms", "on": "cfg:POWER_MGR_PERIOD_MS", "prop": None,
                                          "loc": "fw:apps/pl1/Kconfig:3"}
    assert "st:pl1_sm:LOGGING" in a["act:ph-sample"]["states"]
    st = by_id(by_id(flow["machines"])["sm:pl1_sm"]["states"])
    assert st["st:pl1_sm:LOGGING"]["starts"][0]["rule"] == "reach"
    assert st["st:pl1_sm:SYNC"]["starts"] == [] and not st["st:pl1_sm:SYNC"]["reaches_out"]
    assert a["act:pl1-sm-batt-listener"]["thread"] == "thr:power_mon"
    assert a["act:logstore-flush"]["thread"] == "thr:sysworkq"
    assert a["act:ph-sample"]["sentence"].startswith("thread ph_sample (prio 5): ph_sample_thread ▸ ph_cal.ph_cal_apply ▸ "
                                                     "api adc_afe.read on ph_afe ▸ api adc.read on adc1 ▸ put ph_alarms")
    assert a["act:shell-charger"]["reach"] == "bench-only"
    assert a["act:pl1-sm-boot"]["feature"] is None and a["act:ph-sample"]["feature"] == "feat:ph-measurement"


def test_each_not_done_class_fires_once(flow):
    got = sorted((f["class"], f["key"]) for f in flow["findings"])
    assert got == [("api-ambiguous", "logstore_flush:api:flash_driver_api.write"),
                   ("driver-bench-only", "code:fw:drivers/charger"),
                   ("driver-unreached", "code:fw:drivers/led_status"),
                   ("handler-calls-nothing", "act:log-fetch"),
                   ("object-no-reader", "obj:msgq:ph_alarms"),
                   ("state-starts-nothing", "st:pl1_sm:SYNC")]
    assert {f["gap"] for f in flow["findings"]} == {"G13", "G14", "G15", "G16", None}


def base_chain(*links):
    return [{"from": a, "to": b, "kind": k, "prov": "deterministic", "basis": "test"} for a, b, k in links]


def test_the_chain_continues_past_the_driver_to_the_activity(flow):
    from embarch_atlas import flow as F
    chains = {"grp:main:u8": base_chain(("net:main:PH_ADC", "pin:PA0", "pin"), ("pin:PA0", "dt:adc1", "dt"),
                                        ("dt:adc1", "code:zephyr:drivers/adc/adc_stm32", "driver"),
                                        ("dt:adc1", "dt:ph_afe", "ref"), ("dt:ph_afe", "code:fw:drivers/adc_afe", "driver")),
              "grp:main:log-flash": base_chain(("pin:PB0", "dt:logflash", "dt"),
                                               ("dt:logflash", "code:zephyr:drivers/flash/spi_nor", "driver")),
              "grp:main:d4": base_chain(("pin:PB5", "dt:stat_led", "dt"),
                                        ("dt:stat_led", "code:fw:drivers/led_status", "driver"))}
    F.extend_chains(chains, flow)
    u8 = {(l["from"], l["to"], l["kind"]) for l in chains["grp:main:u8"]}
    assert ("code:fw:drivers/adc_afe", APP + "ph_logger.c", "api") in u8
    assert (APP + "ph_logger.c", "act:ph-sample", "entry") in u8
    assert ("act:ph-sample", "act:logstore-flush", "msg") in u8
    assert not any(b == "act:log-fetch" for _a, b, _k in u8)
    flash = [l for l in chains["grp:main:log-flash"] if l["kind"] == "api"]
    assert flash[0]["to"] == "code:fw:lib/logstore" and "one of 2 candidate devices" in flash[0]["basis"]
    assert any(l["to"] == "act:logstore-flush" for l in chains["grp:main:log-flash"])
    assert all(l["kind"] in ("dt", "pin", "driver") for l in chains["grp:main:d4"])


def test_the_new_chain_kinds_do_not_move_homes_or_feature_links():
    from embarch_atlas import features
    links = base_chain(("dt:adc1", "code:x", "driver"), ("code:x", "code:y", "api"), ("code:y", "act:z", "entry"))
    assert features.chain_targets(links) == {"code:x"}


def test_the_not_done_classes_are_info_findings_of_the_mismatch_report(flow, tmp_path):
    from embarch_atlas import flow as F
    (tmp_path / "flow.json").write_text(json.dumps(flow))
    fdoc = json.loads((pl1_image.FW.parent / "features.json").read_text())
    rep = F.report(tmp_path, fdoc)
    classes = {f["class"] for f in rep["findings"]}
    assert {"driver-bench-only", "driver-unreached", "state-starts-nothing", "handler-calls-nothing", "api-ambiguous",
            "object-no-reader", "activity-no-requirement", "feature-no-activity"} <= classes
    assert all(f["severity"] == "info" for f in rep["findings"])
    assert {f["key"] for f in rep["findings"] if f["class"] == "feature-no-activity"} == {"feat:ph-temp-comp"}
    assert any("tier" in n["why"] for n in rep["not_run"])
    none = F.report(tmp_path / "absent", fdoc)
    assert not none["findings"] and len(none["not_run"]) == len(F.REPORT)


def test_join_without_an_elf_writes_no_flow(tmp_path):
    from embarch_atlas import flow as F
    atlas = tmp_path / "a"
    atlas.mkdir()
    (atlas / "flow.json").write_text("{}")
    said = []
    assert F.run(tmp_path, atlas, {"id": "x@1", "build": {"fw": "/nowhere"}}, {}, log=said.append) is None
    assert not (atlas / "flow.json").exists() and "not read" in said[0]
