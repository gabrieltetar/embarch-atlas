from __future__ import annotations

import copy
import shutil
from pathlib import Path
from types import SimpleNamespace

from embarch_atlas import features, organize, questions
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_image
from test_confirmation import run
from test_questions import org
from test_story import answer_file, atlas_with_docs

GPIO = "code:zephyr:drivers/gpio/gpio_pl"
LOG = "code:zephyr:subsys/logging"
APP_A, APP_B = "code:fw:apps/x/src/sample.c", "code:fw:apps/x/src/store.c"
THREE = ["code:fw:drivers/adc_afe", "code:fw:drivers/isense", "code:fw:lib/ph_cal"]


def act(aid: str, module: str, reach: str = "product", steps: list | None = None) -> dict:
    return {"id": aid, "module": module, "reach": reach, "steps": steps or [], "feature": None}


def facts(fl: dict, calls: set | None = None) -> SimpleNamespace:
    fdoc = {"features": [{"id": "feat:a", "modules": [{"id": APP_A}, {"id": GPIO}]},
                         {"id": "feat:b", "modules": [{"id": APP_B}, {"id": GPIO}]},
                         {"id": "feat:mcu", "modules": [{"id": "code:fw:apps/x/src/main.c"}]}]}
    mods = {"feat:a": {APP_A, GPIO, LOG}, "feat:b": {APP_B, GPIO, LOG}}
    return SimpleNamespace(stage_groups=lambda at: [], port_nets=lambda gids: {}, pin_links=lambda gids: [], nets={},
                           stage_modules=lambda at: set(mods.get(at, set())), calls=calls or set(), top={}, fdoc=fdoc,
                           mcu="main:U1", groups={"grp:main:mcu": ("main", {"members": [{"ref": "U1"}], "home": {"feature": "feat:mcu"}})},
                           flow=fl)


def hop(F) -> dict | None:
    return organize.hop(F, "feat:a", "feat:b", "feat:a", "feat:b", set())


def test_a_hop_through_a_shared_gpio_driver_or_through_logging_stays_null():
    calls = {(APP_A, GPIO), (APP_B, GPIO), (APP_A, LOG), (APP_B, LOG), (GPIO, LOG), ("code:fw:apps/x/src/main.c", APP_A),
             ("code:fw:apps/x/src/main.c", APP_B)}
    fl = {"activities": [act("act:a", APP_A, steps=[{"via": "api", "module": GPIO}]), act("act:b", APP_B, steps=[{"via": "api", "module": GPIO}])],
          "calls": [{"from": [APP_A, "sample"], "api": "api:gpio_driver_api", "slot": "port_get_raw", "scope": "exact",
                     "targets": [{"dt": "dt:gpioa", "to": [GPIO, "gpio_pl_port_get_raw"]}]},
                    {"from": [GPIO, "gpio_pl_isr"], "api": "api:x_api", "slot": "x", "scope": "exact",
                     "targets": [{"dt": "dt:x", "to": [APP_B, "on_edge"]}]}],
          "reach": {APP_A: {"class": "product"}, APP_B: {"class": "product"}, GPIO: {"class": "product"}}}
    assert hop(facts(fl, calls)) is None
    log_msg = copy.deepcopy(fl)
    log_msg["activities"] = [act("act:log", LOG, steps=[{"via": "msg", "object": "obj:msgq:log_q", "op": "write"}]),
                             act("act:b", APP_B, steps=[{"via": "msg", "object": "obj:msgq:log_q", "op": "read"}])]
    assert hop(facts(log_msg, calls)) is None


def test_a_msg_hop_between_two_product_activities_closes_and_a_bench_end_does_not():
    fl = {"activities": [act("act:a", APP_A, steps=[{"via": "msg", "object": "obj:msgq:readings", "op": "write"}]),
                         act("act:b", APP_B, steps=[{"via": "msg", "object": "obj:msgq:readings", "op": "read"}])],
          "calls": [], "reach": {}}
    h = hop(facts(fl))
    assert h["kind"] == "msg" and h["via"] == ["act:a", "act:b"] and "readings" in h["basis"]
    bench = copy.deepcopy(fl)
    bench["activities"][1]["reach"] = "bench-only"
    assert hop(facts(bench)) is None
    possible = copy.deepcopy(fl)
    possible["activities"][0]["reach"] = "possible"
    assert hop(facts(possible)) is None


def test_an_exact_api_call_closes_and_a_bounded_one_never_does():
    call = {"from": [APP_A, "sample"], "api": "api:store_api", "slot": "put", "scope": "exact",
            "targets": [{"dt": "dt:store", "to": [APP_B, "store_put"]}]}
    fl = {"activities": [], "calls": [call], "reach": {APP_A: {"class": "product"}, APP_B: {"class": "product"}}}
    assert hop(facts(fl))["kind"] == "api"
    bounded = copy.deepcopy(fl)
    bounded["calls"][0]["scope"] = "class"
    assert hop(facts(bounded)) is None
    bench = copy.deepcopy(fl)
    bench["reach"][APP_B] = {"class": "bench-only"}
    assert hop(facts(bench)) is None


def with_flow(tmp: Path, edit=None) -> tuple[Path, Path]:
    ad, atlas = atlas_with_docs(tmp)
    assert run(ad, "story", "ingest", str(answer_file(tmp))) == 0
    fdoc = features.load(ad)
    for m in THREE:
        features.link(features.find(fdoc, "feat:ph-measurement"), "modules", m, basis="the probe's drivers")
    features.save(ad, fdoc)
    fl = read_json(pl1_image.FW / "flow.json")
    if edit:
        edit(fl)
    write_json(atlas / "flow.json", fl)
    pl1_fw.build(ad, atlas)
    return ad, atlas


def three_bench_drivers(fl: dict) -> None:
    fl["findings"] = [f for f in fl["findings"] if f["class"] != "driver-bench-only"]
    for m in THREE:
        fl["findings"].append({"class": "driver-bench-only", "key": m, "gap": "G13", "summary": f"{m} is reached from shell commands only",
                               "evidence": ["reached by ent:shell:cmd_ph"]})


def test_three_bench_only_drivers_of_one_core_feature_raise_one_question(tmp_path, capsys):
    ad, atlas = with_flow(tmp_path, three_bench_drivers)
    doc = org(atlas)
    g13 = [q for q in doc["questions"] if q["gap"] == "G13"]
    assert len(g13) == 1
    q = g13[0]
    assert q["about"] == ["feat:ph-measurement"] + sorted(THREE) and q["ask"].startswith("3 drivers of pH measurement are reached")
    assert "never a claim about run time" in q["fact"]
    assert [o["text"] for o in q["options"]][0] == "The product code is not written yet" and q["options"][0]["recommended"]
    marks = {m["key"]: m for m in doc["fw_marks"]}
    assert all(marks[m]["mark"] == "warn" and marks[m]["question"] == q["id"] for m in THREE)
    capsys.readouterr()


def test_firmware_questions_rank_after_g5_hold_three_a_round_and_never_ask_outside_core_and_transport(tmp_path, capsys):
    def many(fl: dict) -> None:
        three_bench_drivers(fl)
        fl["findings"].append({"class": "driver-unreached", "key": "code:fw:lib/logstore", "gap": "G16", "summary": "x", "evidence": []})
        fl["findings"].append({"class": "driver-unreached", "key": "code:zephyr:subsys/bluetooth", "gap": "G16", "summary": "x",
                               "evidence": []})
        fl["findings"].append({"class": "driver-bench-only", "key": "code:fw:drivers/charger", "gap": "G13", "summary": "x",
                               "evidence": []})
    ad, atlas = with_flow(tmp_path, many)
    doc = org(atlas)
    fw = [q for q in doc["questions"] if q["gap"] in ("G13", "G14", "G15", "G16")]
    order = [q["gap"] for q in doc["questions"]]
    g5 = [k for k, g in enumerate(order) if g == "G5"]
    first_fw = min(k for k, g in enumerate(order) if g in ("G13", "G14", "G15", "G16"))
    assert not g5 or max(g5) < first_fw
    assert sum(1 for q in fw if q["in_round"]) <= questions.FW_CAP
    assert not any("feat:charging" in q["about"] for q in fw)
    unreached = [q for q in fw if q["gap"] == "G16"]
    assert unreached and not any("remove" in o["text"].lower() for q in unreached for o in q["options"])
    assert sum(1 for q in doc["questions"] if q["in_round"]) <= organize.ROUND_CAP
    capsys.readouterr()


def test_answering_not_written_yet_greys_the_mark_and_a_rebuild_leaves_the_product_files_alone(tmp_path, capsys):
    ad, atlas = with_flow(tmp_path, three_bench_drivers)
    qid = next(q["id"] for q in org(atlas)["questions"] if q["gap"] == "G13")
    assert run(ad, "story", "answer", f"{qid}=1", "--date", "2026-12-07") == 0, capsys.readouterr().out
    before = pl1_fw.root_bytes(ad)
    flow_before = (atlas / "flow.json").read_bytes()
    pl1_fw.build(ad, atlas)
    assert pl1_fw.root_bytes(ad) == before
    assert (atlas / "flow.json").read_bytes() == flow_before
    doc = org(atlas)
    marks = {m["key"]: m["mark"] for m in doc["fw_marks"]}
    assert {marks[m] for m in THREE} == {"planned"}
    q = next(q for q in doc["questions"] if q["id"] == qid)
    assert q["state"] == "answered" and not q["in_round"]
    assert sum(1 for f in read_json(atlas / "flow.json")["findings"] if f["class"] == "driver-bench-only") == 3
    capsys.readouterr()


def test_an_sdk_state_machine_never_raises_a_question_and_its_own_origin_machine_does(tmp_path, capsys):
    def sdk(fl: dict) -> None:
        fl["machines"].append({"id": "sm:pe", "name": "pe", "module": "code:zephyr:subsys/usb", "modules": ["code:zephyr:subsys/usb"],
                               "transitions": [], "held_by": [], "note": None,
                               "states": [{"id": "st:pe:SUSPEND", "name": "SUSPEND", "entry": None, "run": None, "exit": None, "extra": {},
                                           "symbol": "pe_suspend", "at": None, "starts": [], "reaches_out": False}]})
        fl["findings"].append({"class": "state-starts-nothing", "key": "st:pe:SUSPEND", "gap": "G14", "summary": "x", "evidence": []})
    ad, atlas = with_flow(tmp_path, sdk)
    doc = org(atlas)
    g14 = [q for q in doc["questions"] if q["gap"] == "G14"]
    assert [q["about"] for q in g14] == [["sm:pl1_sm", "st:pl1_sm:SYNC"]]
    assert "SUSPEND" not in g14[0]["ask"]
    capsys.readouterr()


def test_the_fixture_flow_asks_about_its_stub_handler_on_the_transport_feature(tmp_path, capsys):
    ad, atlas = with_flow(tmp_path)
    doc = org(atlas)
    g15 = [q for q in doc["questions"] if q["gap"] == "G15"]
    assert [q["about"] for q in g15] == [["feat:ble-link", "act:log-fetch"]]
    assert not [q for q in doc["questions"] if q["gap"] == "G16" and "code:fw:drivers/led_status" in q["about"]]
    marks = {m["key"]: m for m in doc["fw_marks"]}
    assert marks["code:fw:drivers/led_status"]["mark"] == "warn" and marks["code:fw:drivers/led_status"]["question"] is None
    capsys.readouterr()
