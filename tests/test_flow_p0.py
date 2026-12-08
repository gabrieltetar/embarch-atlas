from __future__ import annotations

import copy
import json

import pytest

from embarch_atlas import flow

import pl1_image

LOGGING = "code:zephyr:subsys/logging"
TIMER = "code:zephyr:drivers/timer/cortex_m_systick"


@pytest.fixture(scope="module")
def fl() -> dict:
    return pl1_image.flow_of_fixture()


@pytest.fixture(scope="module")
def fw() -> flow.Fw:
    from embarch_atlas import graph
    roots = graph.Roots(pl1_image.FW, {"build": {"fw": pl1_image.ROOTS["fw"], "zephyr_base": pl1_image.ROOTS["zephyr"]}})
    return flow.Fw(flow.Dumps.from_dir(pl1_image.DUMPS), roots, {})


def infra(module: str | None, fn: str | None) -> bool:
    return bool(flow.INFRA_MODULE.match(module or "") or flow.INFRA_FN.match(fn or ""))


def test_infrastructure_calls_are_never_steps_touches_or_sinks(fl):
    assert fl["stats"]["infra_calls"] >= 1
    for a in fl["activities"]:
        for s in a["steps"]:
            assert not infra(s.get("module"), s.get("fn") if s["via"] == "call" else None), (a["id"], s)
        assert not any(infra(m, None) for m in a["modules"]), a["id"]
    charger = next(a for a in fl["activities"] if a["id"] == "act:shell-charger")
    assert "shell_print_value" not in charger["sentence"] and not charger["calls_out"]


def test_every_firmware_function_logs_and_every_firmware_thread_reads_the_clock(fl, fw):
    own = [f for f, r in fw.funcs.items() if (r["module"] or "").startswith("code:fw:")]
    assert len(own) >= 30
    for f in own:
        assert any((fw.fname(c) or "").startswith("z_log_msg_simple_create") for c in fw.calls.get(f, [])), fw.fname(f)
    threads = {t["entry"][1] for t in fl["threads"] if str((t["entry"] or [None])[0]).startswith("code:fw:")}
    assert threads and threads <= {c["fn"] for c in fl["clocks"] if c["clock"] == "system-timer"}


def test_no_step_touch_or_link_names_logging_or_the_clock(fl):
    from embarch_atlas import features
    assert fl["reach"][LOGGING]["class"] == "product" and fl["reach"][TIMER]["class"] == "product"
    assert fl["stats"]["infra_calls"] >= 30
    infra_feats = {"feat:debug", "feat:mcu-core"}
    for a in fl["activities"]:
        named = {s.get("module") for s in a["steps"]} | set(a["modules"]) | set(a["sinks"])
        assert not named & {LOGGING, TIMER}, a["id"]
        assert not set(a["touches"]) & infra_feats, a["id"]
    for f in fl["flows"]:
        assert not {f["from"][0], f["to"][0]} & {LOGGING, TIMER}, f
    chains = {"grp:main:u8": [{"from": "dt:ph_afe", "to": "code:fw:drivers/adc_afe", "kind": "driver", "prov": "deterministic",
                               "basis": "test"}]}
    flow.extend_chains(chains, fl)
    ends = {x for links in chains.values() for l in links for x in (l["from"], l["to"])}
    assert len(chains["grp:main:u8"]) > 1 and not ends & {LOGGING, TIMER}
    assert not features.chain_targets(chains["grp:main:u8"]) & {LOGGING, TIMER}


def test_a_state_that_only_logs_starts_nothing_and_sdk_machines_raise_nothing(fl, fw):
    sync_entry = next(f for f, r in fw.funcs.items() if r["name"] == "sync_entry")
    assert any(fw.fname(c) == "z_log_msg_simple_create_0" for c in fw.calls[sync_entry])
    assert "st:pl1_sm:SYNC" in {f["key"] for f in fl["findings"] if f["class"] == "state-starts-nothing"}
    sdk = copy.deepcopy(fl)
    for m in sdk["machines"]:
        m["module"] = "code:zephyr:subsys/usb"
    assert not [f for f in flow.findings(sdk) if f["class"] == "state-starts-nothing"]
    for m in fl["machines"]:
        assert m["note"] == (None if m["transitions"] else "transitions not read")


def test_what_only_a_bounded_call_reaches_is_possible_and_a_row_never_outranks_its_driver(fl):
    assert fl["reach"]["code:zephyr:drivers/flash/flash_stm32"]["class"] == "possible"
    assert fl["reach"]["code:zephyr:drivers/flash/spi_nor"]["class"] == "possible"
    for a in fl["activities"]:
        r = fl["reach"].get(a["module"]) or {}
        if r.get("layer") == "drv":
            assert flow.DISPLAY_RANK[a["reach"]] >= flow.DISPLAY_RANK[r["class"]], a["id"]
    assert flow.weakest_reach("product", "bench-only", None) == "bench-only"
    assert flow.weakest_reach("product", "start-not-traced") == "start-not-traced"


def test_threads_take_the_class_of_what_creates_them(fl):
    thr = {t["id"]: t for t in fl["threads"]}
    acts = {a["thread"]: a for a in fl["activities"] if a["kind"] == "thread"}
    assert thr["thr:main"]["static"] is False and fl["reach"]["code:fw:apps/pl1/src/main.c"]["class"] == "product"
    for tid, a in acts.items():
        if thr[tid]["static"] and not a["gated"]:
            assert a["reach"] == "product", tid


def test_references_name_real_functions_and_rates_are_periods_on_the_activitys_own_device(fl):
    for f in fl["flows"]:
        assert f["to"] and f["to"][1], f
    for a in fl["activities"]:
        if a["rate"]:
            word = a["rate"]["prop"] or a["rate"]["on"]
            assert flow.PERIOD_WORD.search(word) and not flow.NOT_PERIOD.search(word), a["id"]
    assert next(a for a in fl["activities"] if a["id"] == "act:ph-sample")["rate"]["prop"] == "sample-period-ms"


def test_every_activity_has_a_short_name_and_every_feature_a_cover(fl):
    for a in fl["activities"]:
        assert a["name"] and len(a["name"]) <= flow.SHORT_NAME_MAX, a["id"]
    assert {a["name"] for a in fl["activities"] if a["kind"] == "state"} >= {"state SYNC", "state LOGGING"}
    assert fl["cover"]["feat:log-storage"]["bounded"] == 1
    assert all(set(c) == {"entries", "unresolved_indirect", "bounded"} for c in fl["cover"].values())


def test_a_thread_a_shell_command_creates_is_bench_only(fl):
    thr = {t["id"]: t for t in fl["threads"]}
    assert thr["thr:soak"]["static"] is False and thr["thr:soak"]["created_in"] == ["code:fw:apps/pl1/src/factory.c", "cmd_factory_soak"]
    soak = next(a for a in fl["activities"] if a["id"] == "act:soak")
    assert soak["reach"] == "bench-only" and soak["gated"] is None and soak["thread"] == "thr:soak"


def test_a_thread_waiting_on_what_only_a_shell_command_gives_is_bench_only(fl):
    thr = {t["id"]: t for t in fl["threads"]}
    assert thr["thr:drift_check"]["static"] is True
    drift = next(a for a in fl["activities"] if a["id"] == "act:drift-check")
    assert drift["gated"] == "bench-only" and drift["reach"] == "bench-only"
    assert drift["waits_on"] == [{"object": "obj:sem:drift_go", "writers": ["bench-only"]}]
    assert fl["reach"]["code:fw:drivers/adc_afe"]["class"] == "product"


def test_a_driver_that_pushes_events_from_its_own_interrupt_is_self_driven_on_both_devices(fl):
    button = "code:fw:drivers/button"
    assert fl["reach"][button]["class"] == "self-driven"
    assert [d["dt"] for d in fl["devices"] if d["driver"] == button] == ["dt:btn_log", "dt:btn_pair"]
    isr = next(a for a in fl["activities"] if a["module"] == button)
    assert isr["reach"] == "self-driven" and isr["trigger"] == "interrupts 4, 5" and len(isr["entries"]) == 2
    assert [s["fn"] for s in isr["steps"]] == ["button_isr", "input_report"]
    inits = [e for e in fl["entries"] if e["kind"] == "init" and e["module"] == button]
    assert sorted(e["detail"]["device"] for e in inits) == ["dt:btn_log", "dt:btn_pair"] and len({e["id"] for e in inits}) == 2
    assert not [f for f in fl["findings"] if f["key"] == button]


def test_a_state_table_of_the_sdk_is_read_and_never_a_finding_or_a_warning(fl):
    from embarch_atlas import codeplane
    conn = next(m for m in fl["machines"] if m["id"] == "sm:conn")
    assert conn["module"] == "code:zephyr:subsys/bluetooth" and len(conn["states"]) == 3 and conn["transitions"]
    assert not any(s["reaches_out"] for s in conn["states"])
    assert not [f for f in fl["findings"] if f["key"].startswith("st:conn:")]
    sdk = next(m for m in codeplane.machines(fl, {"code:zephyr:subsys/bluetooth": "feat:ble-link"}) if m["id"] == "sm:conn")
    assert sdk["own"] is False and sdk["feature"] == "feat:ble-link" and sdk["count"] == 3
    assert not any(s["starts_nothing"] for s in sdk["states"])


def test_steps_are_ordered_by_layer_and_an_O1_rebuild_gives_the_same_lists(fl, tmp_path):
    layer = lambda m: flow.STEP_LAYER.get((fl["reach"].get(m or "") or {}).get("layer"), len(flow.STEP_LAYER))
    for a in fl["activities"]:
        rest = [s for s in a["steps"] if s["via"] != "entry"]
        assert a["steps"][:len(a["steps"]) - len(rest)] == [s for s in a["steps"] if s["via"] == "entry"], a["id"]
        keys = [(s["via"] == "msg", 0 if s["via"] == "msg" else layer(s["module"])) for s in rest]
        assert keys == sorted(keys), a["id"]
    ph = next(a for a in fl["activities"] if a["id"] == "act:ph-sample")
    assert [s.get("module") or s["object"] for s in ph["steps"][1:]] == [
        "code:fw:lib/ph_cal", "code:fw:drivers/adc_afe", "code:zephyr:drivers/adc/adc_stm32", "obj:msgq:ph_alarms", "obj:msgq:ph_readings"]
    bin_dir = pl1_image.toolchain()
    if bin_dir is None:
        pytest.skip("no arm-zephyr-eabi toolchain on this machine")
    elf = pl1_image.build(tmp_path / "o1", bin_dir, "-O1")
    pl1_image.write_dumps(elf, bin_dir, tmp_path / "dumps")
    o1 = pl1_image.flow_of_fixture(dumps=tmp_path / "dumps")
    lists = lambda f: {a["id"]: (a["steps"], a["sinks"], a["modules"], a["more_steps"], a["reach"]) for a in f["activities"]}
    assert lists(o1) == lists(fl)
    assert o1["calls"] == fl["calls"] and o1["findings"] == fl["findings"]


def test_entry_ids_name_the_file_and_the_function_and_never_a_position(fl):
    import re
    ids = [e["id"] for e in fl["entries"]]
    assert len(set(ids)) == len(ids)
    for e in fl["entries"]:
        assert re.fullmatch(rf"ent:{e['kind']}:[a-z0-9_]+\.{re.escape(e['fn'])}(@[A-Za-z0-9_.:-]+)?", e["id"]), e["id"]
    assert "ent:thread:ph_logger.ph_sample_thread" in ids and "ent:state:pl1_sm.sync_entry" in ids
    assert {i for i in ids if "button_isr" in i} == {"ent:isr:button.button_isr@btn_log", "ent:isr:button.button_isr@btn_pair"}
    shuffled = [dict(e, id=e["id"].split("@")[0]) for e in reversed(fl["entries"])]
    flow._unique_ids(shuffled)
    assert {(e["fn"], e["kind"], json.dumps(e["detail"], sort_keys=True)): e["id"] for e in shuffled} == \
        {(e["fn"], e["kind"], json.dumps(e["detail"], sort_keys=True)): e["id"] for e in fl["entries"]}


def test_one_function_in_two_roles_of_one_state_takes_the_role_and_only_a_true_twin_a_position():
    e = lambda role, fn="both": {"id": f"ent:state:sm.{fn}", "kind": "state", "fn": fn,
                                 "detail": {"machine": "sm:sm", "state": "st:sm:ON", "role": role}}
    out = [e("entry"), e("exit"), e("run", "other"), e("entry")]
    flow._unique_ids(out)
    assert [x["id"] for x in out] == ["ent:state:sm.both@sm:ON.entry", "ent:state:sm.both@sm:ON.exit", "ent:state:sm.other",
                                      "ent:state:sm.both@sm:ON.entry~2"]
