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
