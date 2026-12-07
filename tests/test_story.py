from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema

from embarch_atlas import organize, story as storymod
from embarch_atlas.common import read_json, write_json

import pl1_fw
import pl1_variants
from test_confirmation import run
from test_contract_v3 import errors as contract_errors
from test_floorplan import PL1, schema_errors

FIXTURE = read_json(PL1 / "story.json")


def answer_file(tmp: Path, edit=None) -> Path:
    ans = copy.deepcopy(FIXTURE)
    ans["tiers"] = {k: v for k, v in ans["tiers"].items() if v["prov"] == "llm-unverified"}
    if edit:
        edit(ans)
    p = tmp / "answer.json"
    write_json(p, ans)
    return p


def atlas_with_docs(tmp: Path, state: str = "A") -> tuple[Path, Path]:
    ad, atlas = pl1_fw.make(tmp)
    pl1_variants.with_docs(ad)
    pl1_fw.build(ad, atlas, state)
    return ad, atlas


def test_a_draft_ingests_as_proposed_with_keyed_cites(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0, capsys.readouterr().out
    doc = read_json(ad / "story.json")
    assert doc["purpose"]["prov"] == "llm-unverified" and doc["purpose"]["status"] == "proposed"
    assert doc["purpose"]["cites"][0]["key"] == storymod.doc_key(ad, "pl1-prd@1.2") == "5e0c2f6a91d8"
    assert doc["tiers"]["feat:ph-measurement"]["status"] == "proposed" and doc["chains"][0]["made_at"] == "store"
    assert doc["source"]["groups"] == ["grp:main:gain-filter", "grp:main:probe-buffer"]
    assert (atlas / "organize.json").is_file()


def test_a_claim_with_no_cite_is_refused_and_listed_as_a_gap(tmp_path, capsys):
    ad, _atlas = atlas_with_docs(tmp_path)

    def strip(ans):
        ans["tiers"]["feat:charging"]["cites"] = []
    assert run(ad, "story", "ingest", str(answer_file(tmp_path, strip))) == 1
    out = capsys.readouterr().out
    assert "feat:charging: tier with no cite" in out and "G2" in out
    assert "feat:charging" not in read_json(ad / "story.json")["tiers"]


def test_a_confirmed_claim_survives_a_second_ingest(tmp_path, capsys):
    ad, _atlas = atlas_with_docs(tmp_path)
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0
    assert run(ad, "story", "confirm") == 0
    before = read_json(ad / "story.json")
    assert before["purpose"]["prov"] == "engineer-confirmed"

    def other(ans):
        ans["purpose"]["text"] = "Something else entirely."
    run(ad, "story", "ingest", str(answer_file(tmp_path, other)))
    assert read_json(ad / "story.json")["purpose"] == before["purpose"]
    capsys.readouterr()


def test_a_story_with_a_primary_chain_and_no_core_is_refused(tmp_path, capsys):
    ad, _atlas = atlas_with_docs(tmp_path)

    def no_core(ans):
        ans["chains"][0]["made_at"] = None
        ans["tiers"] = {k: v for k, v in ans["tiers"].items() if v["tier"] != "core"}
    assert run(ad, "story", "ingest", str(answer_file(tmp_path, no_core))) == 1
    assert "no core feature" in capsys.readouterr().out and not (ad / "story.json").is_file()


def cite(p: int = 1) -> list[dict]:
    return [{"doc": "prd@A", "p": p}]


INVENTED = {
    "keyboard": ({"feat:keys", "feat:radio", "feat:battery", "periph:GPIO0"},
                 [{"at": "ext:fingers", "label": "press"}, {"at": "feat:keys", "label": "scan"}, {"at": "periph:GPIO0", "label": "read"},
                  {"at": "feat:radio", "label": "send"}, {"at": "ext:host", "label": "host"}], "read"),
    "gateway": ({"feat:port-a", "feat:router", "feat:port-b", "feat:power"},
                [{"at": "ext:net-a", "label": "frames"}, {"at": "feat:port-a", "label": "receive"}, {"at": "feat:router", "label": "route"},
                 {"at": "feat:port-b", "label": "forward"}, {"at": "ext:net-b", "label": "frames out"}], "route"),
    "display": ({"feat:radio", "feat:display", "feat:power"},
                [{"at": "ext:hub", "label": "reading"}, {"at": "feat:radio", "label": "receive"}, {"at": "feat:display", "label": "show"},
                 {"at": "ext:eyes", "label": "seen"}], "show"),
}


def test_a_keyboard_a_gateway_and_a_display_each_get_a_core(tmp_path):
    for name, (known, stages, made_at) in INVENTED.items():
        doc = storymod.empty(name)
        ends = {s["at"] for s in stages if s["at"].startswith("ext:")}
        ans = {"purpose": {"text": f"the {name}", "cites": cite()},
               "inputs": [{"id": stages[0]["at"], "what": "in", "cites": cite()}],
               "outputs": [{"id": stages[-1]["at"], "what": "out", "cites": cite()}],
               "chains": [{"id": f"chain:{name}", "name": name, "kind": "signal", "primacy": "primary", "stages": stages,
                           "made_at": made_at, "cites": cite()}]}
        rep = storymod.ingest(tmp_path, doc, ans, {}, known | ends, {}, "2026-12-06")
        assert not rep["refused"], (name, rep)
        assert storymod.core_features(doc), name
    assert storymod.core_features(doc) == {"feat:radio", "feat:display"}


def test_a_tier_later_than_a_rule_hint_needs_a_rejects_cite_and_dormant_is_never_drafted(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)
    hints = organize.read(atlas)["tiers"]["feat:debug"]["hints"]
    assert hints and hints[0]["tier"] == "service"

    def platform(ans):
        ans["tiers"]["feat:debug"].update({"tier": "platform", "decided_by": 8})
    assert run(ad, "story", "ingest", str(answer_file(tmp_path, platform))) == 1
    assert "rejects cite" in capsys.readouterr().out

    def with_rejects(ans):
        ans["tiers"]["feat:debug"].update({"tier": "platform", "rejects": [{"tier": "service", "cite": {"doc": "sch:main", "p": 7}}]})
    assert run(ad, "story", "ingest", str(answer_file(tmp_path, with_rejects))) == 0
    assert read_json(ad / "story.json")["tiers"]["feat:debug"]["tier"] == "platform"

    def dormant(ans):
        ans["tiers"]["feat:charging"].update({"tier": "dormant"})
    assert run(ad, "story", "ingest", str(answer_file(tmp_path, dormant))) == 1
    assert "dormant comes from an engineer's answer" in capsys.readouterr().out


def hops(atlas: Path) -> dict[str, dict | None]:
    stages = organize.read(atlas)["chains"][0]["stages"]
    return {s["label"]: s["hop"] for s in stages}


def test_the_hops_the_atlas_holds_are_found_and_a_missing_one_is_null(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path, "B")
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0
    h = hops(atlas)
    assert h["gain and filter"] == {"kind": "net", "basis": "PH_BUF", "via": ["grp:main:probe-buffer", "grp:main:gain-filter"]}
    assert h["convert"]["kind"] == "pin" and "PA0" in h["convert"]["basis"] and "ADC1" in h["convert"]["basis"]
    assert h["buffer"]["kind"] == "physical" and "medium" not in h["buffer"] and h["store"]["kind"] == "caller"
    assert h["send"] is None and h["phone app"]["kind"] == "declared"
    pl1_fw.build(ad, atlas, "A")
    assert hops(atlas)["send"]["kind"] == "caller"
    capsys.readouterr()


def test_a_join_never_writes_the_story_and_a_changed_source_shows_as_a_view(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0
    assert run(ad, "story", "confirm") == 0
    before = (ad / "story.json").read_bytes()
    g = pl1_fw.build(ad, atlas, "B")
    g = pl1_fw.build(ad, atlas, "A")
    assert (ad / "story.json").read_bytes() == before
    assert not schema_errors(g)
    assert g["story"]["status"] == "confirmed" and g["story"]["organized"] is True
    assert next(f for f in g["features"] if f["id"] == "feat:ph-temp-comp")["tier"]["id"] == "core"
    meta = ad / "docs" / "pl1-prd@1.2" / "doc.json"
    doc = read_json(meta)
    doc["sha256"] = "0" * 64
    write_json(meta, doc)
    g = pl1_fw.build(ad, atlas, "A")
    assert g["story"]["purpose"]["status"] == "confirmed-source-changed" and g["story"]["status"] == "confirmed-source-changed"
    assert (ad / "story.json").read_bytes() == before
    capsys.readouterr()


def test_a_declaration_keeps_who_said_it_and_the_day(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)
    said = "the engineer, in the 2026-01-02 design review"
    assert run(ad, "declare-story", "--purpose", "Log the pH of a sample.", "--tier", "feat:charging=power",
               "--basis", said, "--date", "2026-01-02") == 0
    doc = read_json(ad / "story.json")
    for claim in (doc["purpose"], doc["tiers"]["feat:charging"]):
        assert claim["prov"] == "engineer-declared" and claim["basis"] == said and claim["confirmed"] == "2026-01-02"
    assert contract_errors("story", doc) == []
    before = (ad / "story.json").read_bytes()
    assert run(ad, "declare-story", "--tier", "feat:charging=service", "--date", "2 January") == 2
    assert (ad / "story.json").read_bytes() == before
    assert run(ad, "declare-story", "--tier", "feat:debug=service") == 0
    assert read_json(ad / "story.json")["tiers"]["feat:debug"]["basis"] == "declared by the engineer"
    capsys.readouterr()


def test_requirement_links_from_a_section_declared_history_are_historic(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0
    assert run(ad, "declare-story", "--history", "pl1-prd@1.2:5") == 0
    g = pl1_fw.build(ad, atlas, "A")
    links = [l for f in g["features"] for l in f["requirements"]]
    assert links and all(l.get("historic") for l in links if not l["missing"])
    capsys.readouterr()


def test_the_worklist_lists_the_tests_the_hints_and_the_answer_shape(tmp_path, capsys):
    ad, _atlas = atlas_with_docs(tmp_path)
    assert run(ad, "story", "worklist") == 0
    wl = json.loads((ad / "story-worklist.json").read_text())
    assert [t["tier"] for t in wl["tests"]] == list(storymod.TIERS)
    debug = next(f for f in wl["features"] if f["id"] == "feat:debug")
    assert debug["hints"][0]["tier"] == "service" and "periph:ADC1" in wl["stages_known"]
    assert "grp:main:u5" not in wl["stages_known"] and wl["answer"]["chains"][0]["made_at"]
    capsys.readouterr()


def test_two_inputs_in_parallel_are_two_primary_chains_that_share_their_tail(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)

    def parallel(story):
        ph = story["chains"][0]
        temp = copy.deepcopy(ph)
        temp.update({"id": "chain:temp", "name": "Temperature to the stored reading",
                     "stages": [{"at": "feat:ph-temp-comp", "label": "temperature"}] + ph["stages"][3:]})
        story["chains"].append(temp)
    pl1_variants.with_story(ad, parallel)
    g = pl1_fw.build(ad, atlas, "A")
    assert not schema_errors(g)
    org = organize.read(atlas)
    chains = {c["id"]: c for c in org["chains"]}
    assert set(chains) == {"chain:ph", "chain:temp"}
    assert [s["label"] for s in chains["chain:temp"]["stages"]][-3:] == [s["label"] for s in chains["chain:ph"]["stages"]][-3:]
    hops = {q["about"][0] + ">" + q["about"][1] for q in org["questions"] if q["gap"] == "G5"}
    assert not any("feat:ph-temp-comp>grp:main:" in h or "grp:main:gain-filter>feat:ph-temp-comp" in h for h in hops)
    assert {"feat:ph-measurement", "feat:log-storage"} <= set(org["core"])
    assert len(g["map"]["chains"]) == 2
    capsys.readouterr()


def test_an_outside_source_and_sink_make_a_fan_in_and_the_hops_from_the_source_are_physical(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)

    def fan_in(story):
        ph = story["chains"][0]
        temp = copy.deepcopy(ph)
        temp.update({"id": "chain:temp", "name": "Sample temperature to the app",
                     "stages": [ph["stages"][0], {"at": "feat:ph-temp-comp", "label": "temperature"}] + ph["stages"][3:]})
        story["chains"].append(temp)
    pl1_variants.with_story(ad, fan_in)
    said = "the engineer, 2026-01-04"
    assert run(ad, "declare-story", "--source", "ext:ph-probe=the sample at the probe tip", "--basis", said) == 0
    assert run(ad, "declare-story", "--sink", "ext:phone-app=the phone app", "--combines", "the compensated pH reading",
               "--basis", said) == 0
    assert run(ad, "declare-story", "--medium", "chain:ph=buffer:electrical-contact", "--basis", said) == 0
    assert run(ad, "declare-story", "--drop-external", "ext:phone-app") == 2
    assert run(ad, "declare-story", "--medium", "chain:ph=buffer:telepathic") == 2
    doc = read_json(ad / "story.json")
    assert contract_errors("story", doc) == []
    assert storymod.sources(doc)["ext:ph-probe"]["prov"] == "engineer-declared"
    assert storymod.sinks(doc)["ext:phone-app"]["combines"] == "the compensated pH reading"
    pl1_fw.build(ad, atlas, "A")
    org = organize.read(atlas)
    assert org["fanin"] == [{"sink": "ext:phone-app", "source": "ext:ph-probe", "chains": ["chain:ph", "chain:temp"],
                             "merge": "periph:ADC1", "combines": "the compensated pH reading"}]
    first = {c["id"]: c["stages"][1]["hop"] for c in org["chains"]}
    assert first["chain:ph"]["kind"] == "physical" and first["chain:ph"]["medium"] == "electrical-contact"
    assert first["chain:temp"]["kind"] == "physical" and first["chain:temp"]["medium"] == "thermal"
    assert not [q for q in org["questions"] if q["gap"] == "G5" and q["about"][0] == "ext:ph-probe"]
    assert not [q for q in org["questions"] if q["gap"] == "G8" and q["about"] == ["ext:phone-app"]]
    assert not [c for c in org["checks"] if c["class"] == "chain-broken-hop" and c["about"][0] == "ext:ph-probe"]
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0
    kept = next(c for c in read_json(ad / "story.json")["chains"] if c["id"] == "chain:ph")
    assert kept["stages"][1]["medium"]["prov"] == "engineer-declared"
    capsys.readouterr()


def test_a_power_chain_hops_only_along_a_supply_and_never_through_a_shared_bus_wire():
    from types import SimpleNamespace
    from embarch_atlas import organize
    groups = {"feat:ports": ["grp:m:psw"], "feat:charger": ["grp:m:sel", "grp:m:chg"], "feat:pack": ["grp:m:gauge"],
              "feat:link": ["grp:m:lsw"]}
    F = SimpleNamespace(
        stage_groups=lambda at: groups.get(at, []), top={"feat:charger": "feat:charger"},
        chain={"supplies": [
            {"net": "net:m:BUS", "source": None, "drivers": ["grp:m:psw", "grp:m:sel", "grp:m:lsw"], "one_way": ["grp:m:psw"],
             "consumers": ["grp:m:psw", "grp:m:sel", "grp:m:lsw"]},
            {"net": "net:m:CHG_IN", "source": "grp:m:sel", "consumers": ["grp:m:chg"]}]},
        port_nets=lambda gids: {"m:I2C_SDA": gids[0]} if gids else {})
    h = organize.hop(F, "feat:ports", "feat:charger", "feat:ports", "feat:charger", set(), "power")
    assert h["kind"] == "supply" and h["via"] == ["grp:m:psw", "grp:m:sel"] and "BUS" in h["basis"]
    hop_schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "organize.schema.json").read_text())
    for key in ("properties", "chains", "items", "properties", "stages", "items", "properties", "hop"):
        hop_schema = hop_schema[key]
    jsonschema.Draft202012Validator({"anyOf": hop_schema["anyOf"]} if "anyOf" in hop_schema else hop_schema).validate(h)
    assert organize.hop(F, "feat:charger", "feat:ports", "feat:charger", "feat:ports", set(), "power") is None
    assert organize.hop(F, "feat:pack", "feat:ports", "feat:pack", "feat:ports", set(), "power") is None
    assert organize.hop(F, "feat:link", "feat:charger", "feat:link", "feat:charger", set(), "power")["kind"] == "supply"


def test_power_entering_through_a_connector_is_an_electrical_contact_and_a_signal_chain_is_not_told_so():
    from types import SimpleNamespace
    from embarch_atlas import organize
    F = SimpleNamespace(stage_groups=lambda at: ["grp:m:jack"] if at == "feat:ports" else [],
                        groups={"grp:m:jack": ("m", {"anchors": ["J3"], "members": [{"ref": "J3"}]})}, roles={})
    stage = {"at": "feat:ports", "label": "sink"}
    h = organize.physical(F, "ext:wall", stage, "feat:ports", power=True)
    assert h["medium"] == "electrical-contact" and "J3" in h["basis"]
    assert "medium" not in organize.physical(F, "ext:wall", stage, "feat:ports")


def test_the_branches_of_a_fan_in_are_checked_for_one_shared_clock(tmp_path, capsys):
    from embarch_atlas import mapcheck

    ad, atlas = atlas_with_docs(tmp_path)

    def fan_in(story):
        ph = story["chains"][0]
        temp = copy.deepcopy(ph)
        temp.update({"id": "chain:temp", "stages": [ph["stages"][0], {"at": "feat:ph-temp-comp", "label": "temperature"}] + ph["stages"][3:]})
        story["chains"].append(temp)
    pl1_variants.with_story(ad, fan_in)
    assert run(ad, "declare-feature", "ph-temp-comp", "--link", "modules=code:fw:drivers/isense") == 0
    pl1_fw.build(ad, atlas, "A")

    def clocks(rows):
        write_json(atlas / "flow.json", {"clocks": [{"module": m, "fn": fn, "reads": r, "clock": c, "what": "x", "at": None}
                                                   for m, fn, r, c in rows]})
        return {f["class"]: f for f in mapcheck.run(ad, atlas)["findings"] if f["class"].startswith("timebase")}

    got = clocks([("code:fw:apps/pl1/src/ph_logger.c", "ph_read", "k_uptime_ticks", "system-timer"),
                  ("code:fw:drivers/isense", "temp_stamp", "k_uptime_get", "system-timer")])
    assert set(got) == {"timebase-shared"} and got["timebase-shared"]["severity"] == "info"
    assert "not a measured alignment" in got["timebase-shared"]["summary"]
    assert any(e.startswith("[read] chain:temp via feat:ph-temp-comp: temp_stamp") for e in got["timebase-shared"]["evidence"])
    assert "chain:ph: system-timer and chain:temp: system-timer" in got["timebase-shared"]["summary"]
    got = clocks([("code:fw:apps/pl1/src/ph_logger.c", f"ph_read_{n}", "k_uptime_ticks", "system-timer") for n in range(4)] +
                 [("code:fw:drivers/isense", "temp_stamp", "k_uptime_get", "system-timer")])
    assert [e.split(" via ")[0] for e in got["timebase-shared"]["evidence"][:2]] == ["[read] chain:ph", "[read] chain:temp"]
    got = clocks([("code:fw:apps/pl1/src/ph_logger.c", "ph_read", "k_uptime_ticks", "system-timer"),
                  ("code:fw:drivers/isense", "temp_stamp", "z_nrf_rtc_timer_read", "rtc")])
    assert set(got) == {"timebase-split"} and got["timebase-split"]["severity"] == "warning", got
    got = clocks([("code:fw:apps/pl1/src/ph_logger.c", "ph_read", "k_uptime_ticks", "system-timer")])
    assert "chain:temp: no stamp" in got["timebase-split"]["summary"]
    capsys.readouterr()


def test_a_fan_in_is_drawn_as_lanes_from_the_source_to_the_outside_sink(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)

    def fan_in(story):
        ph = story["chains"][0]
        temp = copy.deepcopy(ph)
        temp.update({"id": "chain:temp", "stages": [ph["stages"][0], {"at": "feat:ph-temp-comp", "label": "temperature"}] + ph["stages"][3:]})
        story["chains"].append(temp)
    pl1_variants.with_story(ad, fan_in)
    assert run(ad, "declare-story", "--source", "ext:ph-probe=the sample", "--sink", "ext:phone-app=the phone app",
               "--combines", "the compensated reading") == 0
    g = pl1_fw.build(ad, atlas, "A")
    assert not schema_errors(g)
    lanes = {l["chain"]: l for l in g["map"]["lanes"]}
    assert set(lanes) == {"chain:ph", "chain:temp"} and {l["lane"] for l in lanes.values()} == {0, 1}
    ph, temp = lanes["chain:ph"], lanes["chain:temp"]
    assert ph["pts"][0] == temp["pts"][0] and ph["pts"][-1] == temp["pts"][-1]
    assert ph["pts"][ph["merge"]] == temp["pts"][temp["merge"]] and ph["marks"][-1]["at"] == "ext:phone-app"
    assert 0 not in ph["breaks"] and 0 not in temp["breaks"]
    sink = next(f for f in g["map"]["footprints"] if f["id"] == "ext:phone-app")
    tops = [f for f in g["map"]["footprints"] if f["parent"] is None and f["kind"] != "outside"]
    assert sink["kind"] == "outside" and sink["x"] > max(f["x"] + f["w"] for f in tops) and sink["x"] + sink["w"] <= g["map"]["w"]
    assert sink["outside"] == {"role": "sink", "combines": "the compensated reading", "note": "computed outside the product"}
    assert g["story"]["fanin"][0]["sink"] == "ext:phone-app"
    home = g["map"]["home"]
    assert home["x"] + home["w"] >= sink["x"] + sink["w"]
    capsys.readouterr()


def test_a_broken_power_hop_names_the_unproven_rail_between_its_stages():
    from types import SimpleNamespace
    from embarch_atlas import questions
    groups = {"feat:pack": ["grp:m:chg"], "feat:lamp": ["grp:m:drv"]}
    F = SimpleNamespace(stage_groups=lambda at: groups.get(at, []),
                        chain={"supplies": [{"net": "net:m:SYS_RAIL", "source": None, "consumers": ["grp:m:chg", "grp:m:drv"]}]})
    stage = lambda at, label, hop: {"at": at, "label": label, "resolved": at, "missing": False, "hop": hop}
    org = {"chains": [{"id": "chain:light", "stages": [stage("feat:pack", "pack", None), stage("feat:lamp", "light", None)]}]}
    doc = {"chains": [{"id": "chain:light", "kind": "power"}]}
    q = questions.g5(F, doc, org)[0]
    assert q["ask"].startswith("No supply the atlas proves runs from feat:pack to feat:lamp")
    assert "SYS_RAIL joins them but has no proven source" in q["fact"]
    assert "q:supply:net:m:SYS_RAIL" in q["options"][0]["text"] and q["options"][0]["recommended"]
    doc["chains"][0]["kind"] = "signal"
    assert "no call in the call graph" in questions.g5(F, doc, org)[0]["fact"]


def test_a_declared_pivot_holds_that_field_and_leaves_the_drafted_chain_a_draft(tmp_path, capsys):
    from embarch_atlas import cli
    ad, atlas = atlas_with_docs(tmp_path)
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0, capsys.readouterr().out
    doc = storymod.load(ad)
    chain = next(c for c in doc["chains"] if c["prov"] in storymod.DRAFT and len(c["stages"]) > 2)
    at = chain["stages"][1]["at"]
    assert cli.main(["--atlas-dir", str(ad), "declare-story", "--pivot", f"{chain['id']}={at}", "--basis", "the engineer, review",
                     "--date", "2026-01-07"]) == 0
    c = next(x for x in storymod.load(ad)["chains"] if x["id"] == chain["id"])
    assert c["prov"] == chain["prov"] and c["pivot"] == at
    assert c["held"]["pivot"] == {"value": at, "prov": "engineer-declared", "basis": "the engineer, review", "confirmed": "2026-01-07"}
    assert run(ad, "story", "ingest", str(answer_file(tmp_path))) == 0
    again = next(x for x in storymod.load(ad)["chains"] if x["id"] == chain["id"])
    assert again["pivot"] == at and again["held"]["pivot"]["value"] == at and again["prov"] in storymod.DRAFT


def test_two_chains_routed_above_the_core_take_rows_of_their_own(tmp_path, capsys):
    ad, atlas = atlas_with_docs(tmp_path)

    def two(ans):
        first = ans["chains"][0]
        for c, (cid, name) in zip((first, copy.deepcopy(first)), (("chain:ph-a", "pH A"), ("chain:ph-b", "pH B"))):
            c.update(id=cid, name=name, pivot=None)
            c["stages"] = [s for s in c["stages"] if not s["at"].startswith("periph:")]
        ans["chains"] = [first, c]
    assert run(ad, "story", "ingest", str(answer_file(tmp_path, two))) == 0, capsys.readouterr().out
    g = pl1_fw.build(ad, atlas)
    above = [c for c in g["map"]["chains"] if c["route"] == "above"]
    assert len(above) == 2
    assert {ch["y"] for ch in above[0]["chips"]} != {ch["y"] for ch in above[1]["chips"]}


def test_a_pass_through_switch_carries_power_from_off_the_board_onto_a_bus_in_a_power_chain():
    from types import SimpleNamespace
    from embarch_atlas import organize
    groups = {"feat:link": ["grp:m:psw"], "feat:charger": ["grp:m:sel"]}
    F = SimpleNamespace(stage_groups=lambda at: groups.get(at, []), top={},
                        chain={"supplies": [{"net": "net:m:LINK_BUS", "source": None, "pass_through": ["grp:m:psw"], "onboard": False,
                                             "consumers": ["grp:m:psw", "grp:m:sel"]}]})
    h = organize.hop(F, "feat:link", "feat:charger", "feat:link", "feat:charger", set(), "power")
    assert h["kind"] == "supply" and h["via"] == ["grp:m:psw", "grp:m:sel"]
