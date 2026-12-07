from __future__ import annotations

import copy

import pytest

from embarch_atlas import flow

import pl1_image


@pytest.fixture(scope="module")
def fl() -> dict:
    return pl1_image.flow_of_fixture()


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


def test_a_state_that_only_logs_starts_nothing_and_sdk_machines_raise_nothing(fl):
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
        if thr[tid]["static"]:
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
