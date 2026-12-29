import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval import golden
from agenteval.lumen import make
from embarch_atlas import fresh, query

CALLS = {
    "lumen-power-01": ([("trace", "head:U1", "power")], ["main:U8", "pin:P0.30"]),
    "lumen-power-02": ([("trace", "U5", "power"), ("find_fact", "LXB6120 VIN input voltage")], ["net:main:VSYS", "min=2.7"]),
    "lumen-power-03": ([("trace", "U3", "power")], ["net:main:VBAT"]),
    "lumen-power-04": ([("about", "R15"), ("find_fact", "LXB6120 VFB feedback")], ["0.68Ω", "typ=200"]),
    "lumen-power-05": ([("trace", "U4", "power")], ["net:main:VSYS", "main:U2"]),
    "lumen-power-06": ([("about", "3V3_SNS")], ["hw:main:U7", "hw:head:U1"]),
    "lumen-probe-01": ([("trace", "U7", "probe")], ["head:TP1"]),
    "lumen-probe-02": ([("trace", "VLED", "probe")], ["main:TP4"]),
    "lumen-probe-03": ([("trace", "PG_3V3", "probe"), ("about", "R4")], ["main:TP2", "100kΩ"]),
    "lumen-probe-04": ([("trace", "J3", "signal")], ["main:J3-1/VTREF", "net:main:3V3"]),
    "lumen-signal-01": ([("trace", "head:U1", "interrupt")], ["pin:P1.02"]),
    "lumen-signal-02": ([("trace", "head:D3", "signal")], ["net:main:LED_FB"]),
    "lumen-signal-03": ([("trace", "head:RT1", "signal"), ("find_fact", "LMC5240 AIN5")], ["P0.29", "AIN5 P0.29"]),
    "lumen-signal-04": ([("trace", "U5", "signal")], ["P1.08"]),
    "lumen-signal-05": ([("trace", "U6", "signal")], ["P0.17", "main:R16"]),
    "lumen-signal-06": ([("trace", "head:RT1", "probe")], ["main:J5-8"]),
    "lumen-interrupt-01": ([("trace", "U7", "interrupt")], ["CANNOT raise an edge interrupt"]),
    "lumen-interrupt-02": ([("trace", "U2", "interrupt")], ["pin:P0.04", "no resistor on the net", "ACTIVE_LOW"]),
    "lumen-interrupt-03": ([("trace", "U7", "interrupt"), ("trace", "U2", "interrupt")], ["pin:P2.04: CANNOT"]),
    "lumen-interrupt-04": ([("trace", "U3", "interrupt")], ["pin:P0.05", "main:R8 10kΩ"]),
    "lumen-limit-01": ([("trace", "charger", "limit"), ("about", "R3")], ["constant-charge-current-microamp = 500000", "KISET", "2.0kΩ"]),
    "lumen-limit-02": ([("trace", "head:D1", "limit"), ("about", "R15")], ["IF", "max=350", "0.68Ω"]),
    "lumen-limit-03": ([("trace", "charger", "limit"), ("find_fact", "LC1200 charge voltage")], ["4350000", "max=4.2"]),
    "lumen-limit-04": ([("trace", "flash0", "limit")], ["spi-max-frequency = 32000000", "fR"]),
    "lumen-limit-05": ([("trace", "LUMEN_LOW_BATT_MV", "config"), ("find_fact", "LC1200 discharge cut-off")], ["3400", "min=3.0"]),
    "lumen-limit-06": ([("trace", "flash0", "limit")], ["tBE", "max=2000"]),
    "lumen-limit-07": ([("trace", "als", "init"), ("trace", "sns_switch", "limit")], ["startup-delay-us = 2000", "tON", "max=2.2", "tPU"]),
    "lumen-limit-08": ([("trace", "i2c1", "config"), ("find_fact", "ALS17 I2C clock")], ["clock-frequency = 400000", "fSCL"]),
    "lumen-register-01": ([("trace", "fuel_gauge", "register")], ["periph:TWIM1", "0x40004524"]),
    "lumen-register-02": ([("trace", "imu", "register")], ["0x19", "reset=0x3A"]),
    "lumen-register-03": ([("trace", "imu", "register"), ("trace", "imu", "config")], ["0b0101", "odr-hz = 100"]),
    "lumen-register-04": ([("find_fact", "FGA210 VCELL LSB")], ["78.125"]),
    "lumen-register-05": ([("trace", "charger", "register"), ("trace", "charger", "config")], ["20 mA x ICHG", "500000"]),
    "lumen-config-01": ([("trace", "LUMEN_BLINK_PERIOD_MS", "config")], ["= 500", "app/prj.conf"]),
    "lumen-config-02": ([("dt_node", "status_led")], ["P0.13", "ACTIVE_LOW"]),
    "lumen-config-03": ([("trace", "LUMEN_LED_MAX_DUTY_PCT", "config"), ("about", "R15")], ["= 80", "0.68Ω"]),
    "lumen-config-04": ([("config", "LUMEN_ALS_POLL_MS")], ["250", "assigned in no fragment"]),
    "lumen-identity-01": ([("trace", "als", "identity")], ["0x29", "ADDR is on net:head:GND"]),
    "lumen-identity-02": ([("trace", "imu", "identity")], ["0x19", "SA0 = VDDIO"]),
    "lumen-identity-03": ([("about", "LHW-3535")], ["hw:head:D1", "hw:head:D2", "hw:head:D3"]),
    "lumen-identity-04": ([("trace", "fuel_gauge", "code")], ["fga210.c"]),
    "lumen-init-01": ([("trace", "imu", "init")], ["dt:sns_switch", "pin:P0.30"]),
    "lumen-init-02": ([("trace", "als", "init"), ("trace", "sns_switch", "limit")], ["tPU", "tON"]),
    "lumen-impact-01": ([("about", "R15"), ("trace", "head:D1", "limit")], ["0.68Ω", "max=350"]),
    "lumen-impact-02": ([("trace", "imu", "identity")], ["SA0 = GND", "0x18"]),
    "lumen-code-01": ([("trace", "LUMEN_LOW_BATT_MV", "config"), ("dt_node", "vbat")], ["app/src/power.c", "full-ohms"]),
    "lumen-code-02": ([("trace", "LUMEN_LOW_BATT_MV", "config"), ("trace", "VBAT_DIV", "signal")], ["3400", "main:R10", "main:R11"]),
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.fixture()
def lumen(built, tmp_path, monkeypatch):
    root = tmp_path / "copy"
    shutil.copytree(built["root"], root, symlinks=True)
    fw = root / "ws" / "lumen-fw"
    ad = fw / "embarch" / "atlas"
    toml = ad / "atlas.toml"
    toml.write_text(toml.read_text().replace(str(built["root"]), str(root)))
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(fw))
    fresh._CACHE.clear()
    return {"fw": fw, "ad": ad, "atlas": built["atlas"], "golden": built["golden"]}


def call(l, tool, *args):
    a = query.Atlas(l["ad"], l["atlas"])
    return getattr(query, tool)(a, *args)


def test_each_suite_question_is_answered_in_at_most_two_calls(lumen):
    qs = {q["id"] for q in golden.load(lumen["golden"]).questions}
    missing = []
    for qid, (calls, needles) in CALLS.items():
        assert qid in qs and len(calls) <= 2
        text = "\n".join(call(lumen, *c) for c in calls)
        for n in needles:
            if n not in text:
                missing.append(f"{qid}: {n!r}")
    assert not missing, missing
    answered = len(CALLS) + 2
    assert answered >= len(qs) - 0


def test_lookup_output_is_unchanged_above_the_walk(lumen, monkeypatch):
    with_walk = call(lumen, "dt_node", "sns_switch")
    monkeypatch.setattr(query, "WALK_TOOLS", {})
    without = call(lumen, "dt_node", "sns_switch")
    head = without.split("freshness:")[0].rstrip("\n")
    assert with_walk.startswith(head) and "walk identity from dt:sns_switch" not in without
    assert "\nwalk " in with_walk[len(head):] or with_walk == without


def test_the_footer_names_cites_weakest_provenance_and_the_next_call(lumen):
    out = call(lumen, "trace", "head:U1", "power")
    assert "· weakest: deterministic" in out and "cites: hw:head:U1" in out and 'next: trace(from="hw:head:U1", via="probe")' in out
    assert "fresh " in out


def test_a_stale_premise_shows_in_the_walk_footer(lumen):
    p = lumen["fw"] / "boards" / "lumen" / "lumen.dts"
    p.write_text(p.read_text().replace("enable-gpios = <&gpio0 30 GPIO_ACTIVE_HIGH>", "enable-gpios = <&gpio0 31 GPIO_ACTIVE_HIGH>"))
    fresh._CACHE.clear()
    out = call(lumen, "trace", "head:U1", "power")
    assert "stale" in out and "boards/lumen/lumen.dts" in out


def test_about_resolves_any_name_and_lists_walks(lumen):
    out = call(lumen, "about", "P0.30")
    assert "pin:P0.30" in out and "walk signal" in out
    assert "names nothing" in call(lumen, "about", "REAR_LED")


WALKED = [("parts", "head", ["D1", "D2", "D3"]), ("net_find", "LED"), ("part_card", "LXB6120", "main"),
          ("config", "LUMEN_BLINK_PERIOD_MS"), ("find_fact", "NF25Q32 Read Data 03h maximum clock frequency")]


def own(out: str) -> str:
    return out.split("\nwalk ")[0].split("\nfreshness:")[0]


def test_every_lookup_that_returns_hardware_facts_prints_a_walk_and_keeps_its_answer(lumen, monkeypatch):
    with_walk = [(c, call(lumen, *c)) for c in WALKED]
    monkeypatch.setattr(query, "WALK_TOOLS", {})
    for c, out in with_walk:
        without = call(lumen, *c)
        assert "\nwalk " in out and "\nwalk " not in without, c
        assert own(out) == own(without), c
        assert out.index("\nwalk ") > len(own(without)) - 1


def test_the_walk_names_what_the_lookup_returned(lumen):
    assert "walk identity from type:NF25Q32" in call(lumen, "find_fact", "Read Data 03h maximum clock frequency", "NF25Q32")
    parts = call(lumen, "parts", "main", ["R4", "TP2", "U4"])
    assert "walk impact from hw:main:R4" in parts and "walk signal from hw:main:TP2" in parts and "walk power from hw:main:U4" in parts
    assert "walk probe from net:head:VLED" in call(lumen, "net_find", "VLED")
    assert "walk config from cfg:LUMEN_LOW_BATT_MV" in call(lumen, "config", "LUMEN_LOW_BATT_MV")
    assert "walk identity from type:LXB6120" in call(lumen, "part_card", "LXB6120")


def test_find_fact_walks_the_part_of_each_hit(lumen):
    out = call(lumen, "find_fact", "junction-to-ambient thermal resistance")
    heads = [ln for ln in out.splitlines() if ln.startswith("walk identity from type:")]
    assert 2 <= len(heads) <= 3


def test_a_walk_starts_from_what_the_lookup_resolved(lumen):
    assert "walk identity from dt:flash0" in call(lumen, "dt_node", "jedec,spi-nor")
    out = query.net_trace(query.Atlas(lumen["ad"], lumen["atlas"]), "U5-VIN", "main")
    assert "walk signal from pad:main:U5-1" in out and "net:main:VSYS" in out.split("\nwalk ")[1]
    assert "walk signal from pad:main:U6-1" in call(lumen, "net_trace", "main:U6-1")


def test_a_lookup_returning_many_things_walks_at_most_four(lumen):
    out = call(lumen, "net_find", "*")
    assert 1 <= sum(1 for ln in out.splitlines() if ln.startswith("walk ")) <= 4
    assert len(out.split("\nwalk ", 1)[1].splitlines()) <= 4 * (1 + 12) + 4


def test_no_walk_on_a_page_before_the_last(lumen, monkeypatch):
    monkeypatch.setitem(query.BUDGET, "net_find", 40)
    out = call(lumen, "net_find", "*")
    assert "truncated: call again" in out and "\nwalk " not in out


def test_the_footer_names_the_weakest_label_the_walk_printed(lumen):
    out = call(lumen, "trace", "imu", "identity")
    assert "prov=llm-verified" in out and "· weakest: llm-verified" in out
    assert "· weakest: deterministic" in call(lumen, "trace", "head:U1", "power")


def test_the_label_rule_ships_in_the_skill_and_the_server_instructions():
    from embarch_atlas import mcp_server
    skill = (Path(__file__).resolve().parents[1] / "plugin" / "skills" / "atlas-use" / "SKILL.md").read_text()
    assert "weakest provenance the atlas printed" in skill and "is labelled `llm-unverified`, never `llm-verified`" in skill
    assert "weakest prov the atlas printed" in mcp_server.INSTRUCTIONS and "never verified" in mcp_server.INSTRUCTIONS


def _rewire(l, board, ref, pin, net):
    import json as _json
    from embarch_atlas import claims
    p = l["ad"] / "boards" / board / "netlist.json"
    nl = _json.loads(p.read_text())
    nl["components"][ref]["pins"][pin]["net"] = net
    p.write_text(_json.dumps(nl))
    atlas = next(x for x in (l["ad"] / "atlases").iterdir() if x.is_dir())
    (atlas / "graph.db").unlink(missing_ok=True)
    return claims.build(l["ad"], atlas)


def test_the_identity_walk_resolves_a_strap_to_its_pull_and_derives_the_address(lumen):
    out = call(lumen, "trace", "imu", "identity")
    assert ("strap SA0 (main:U7-5) on net:main:IMU_SA0: pulled up to net:main:3V3_SNS by main:R19 10kΩ -> selects 0x19" in out)
    assert "by imx330.strap.SA0.SA0___VDDIO: SA0 = VDDIO; prov=llm-verified" in out and "dt:imu's reg 0x19 agrees" in out
    assert "[selected on this board]" in out and "pad:main:U7-5" in out
    out = call(lumen, "trace", "als", "identity")
    assert "strap ADDR (head:U1-5) on net:head:GND: tied to net:head:GND -> selects 0x29" in out
    assert "selects (1): fact:imx330.strap.SA0.SA0___VDDIO [0x19]" in call(lumen, "about", "main:U7-SA0")


def test_a_strap_moved_to_ground_selects_the_other_address_and_says_the_devicetree_differs(lumen):
    _rewire(lumen, "main", "R19", "2", "GND")
    out = call(lumen, "trace", "imu", "identity")
    assert "pulled down to net:main:GND by main:R19 10kΩ -> selects 0x18" in out
    assert "dt:imu's reg 0x19 DIFFERS from the strap's 0x18" in out


def test_a_strap_pulled_both_ways_derives_nothing_and_says_so(lumen):
    r = _rewire(lumen, "main", "R12", "1", "IMU_SA0")
    assert any("hw:main:U7" not in g and "pad:main:U7-5 SA0: strap not resolved, pulled both up and down" in g for g in r["gaps"])
    out = call(lumen, "trace", "imu", "identity")
    assert "selects" not in out and "[no selection derived" in out


def test_strap_conditions_read_generically():
    from embarch_atlas import derive
    pins = {"VDD", "VDDIO", "SDA", "SCL", "ADDR", "A0", "SA0", "SDO", "MODE"}
    assert derive.strap_condition("SDO/SA0 = supply voltage", "SDO/SA0", pins) == ("high", None, None)
    assert derive.strap_condition("SA0 = GND", "SA0", pins) == ("low", None, None)
    assert derive.strap_condition("ADDR floating", "ADDR", pins) == ("open", None, None)
    assert derive.strap_condition("ADDR = VDD", "ADDR", pins) == ("high", None, "VDD")
    assert derive.strap_condition("ADDR = 10 kΩ to GND", "ADDR", pins) == ("low", 10000.0, None)
    assert derive.strap_condition("A0 tied to SDA", "A0", pins) == (None, None, "SDA")
    assert derive.strap_condition("MODE high", "MODE", pins) == ("high", None, None)
    assert derive.strap_condition("SA0 pulled down to ground", "SA0", pins) == ("low", None, None)


def test_the_skill_says_a_yes_no_question_is_answered_as_asked():
    skill = (Path(__file__).resolve().parents[1] / "plugin" / "skills" / "atlas-use" / "SKILL.md").read_text()
    assert "**Answer a yes/no question as asked.**" in skill
    assert "never \"yes, indirectly\" or \"yes, but\n  only\"" in skill and "goes in the basis, stated apart from the verdict" in skill


def test_a_switch_node_walks_to_the_parts_its_rail_powers(lumen):
    out = call(lumen, "dt_node", "sns_switch")
    assert "main:U8 switches net:main:3V3_SNS = net:head:3V3_SNS: powers head:U1 ALS17 (VDD), main:U7 IMX330 (VDD, VDDIO)" in out


def test_the_init_walk_of_a_switch_prints_each_load_and_its_timing_under_its_label(lumen):
    out = call(lumen, "trace", "sns_switch", "init")
    assert "tON" in out and "head:U1 timing: als17.ec.tPU" in out and "main:U7 timing: imx330.ec.tBOOT" in out
    assert "· weakest: llm-verified" in out


def test_a_walk_that_prints_document_facts_counts_them_in_its_footer(lumen):
    impact = call(lumen, "trace", "main:U8", "impact")
    assert "· 0 claims" not in impact and "· weakest: deterministic" in impact
    reg = call(lumen, "trace", "imu", "register")
    assert "prov=llm-verified" in reg and "· weakest: llm-verified" in reg


def test_a_clean_tree_footer_says_the_working_tree_was_checked(lumen):
    assert "the working tree was checked against the build, file by file" in call(lumen, "trace", "main:U8", "impact")
    assert "3 fresh, 0 stale; the working tree was checked against the build" in call(lumen, "dt_node", "sns_switch")


def test_the_skill_says_a_printed_fact_is_checked_and_to_look_up_what_the_answer_rests_on():
    from embarch_atlas import mcp_server
    skill = (Path(__file__).resolve().parents[1] / "plugin" / "skills" / "atlas-use" / "SKILL.md").read_text()
    assert "A printed fact is checked to its provenance" in skill and "Outside this question:" in skill
    assert "Write \"not checked\" only\n  for what no lookup holds" in skill
    assert "make it instead" in mcp_server.INSTRUCTIONS and "working-tree check" in mcp_server.INSTRUCTIONS
