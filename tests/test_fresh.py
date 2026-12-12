import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import fresh, query
from embarch_atlas import usedfiles as UF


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
    return {"fw": fw, "ad": ad, "atlas": built["atlas"]}


def ask(l, tool, *args, **kw):
    a = query.Atlas(l["ad"], l["atlas"])
    return getattr(query, tool)(a, *args, **kw)


def edit(l, rel, old, new):
    p = l["fw"] / rel
    text = p.read_text()
    assert old in text
    p.write_text(text.replace(old, new, 1))


def line_of(text, needle):
    return next(ln for ln in text.splitlines() if needle in ln)


def test_a_clean_tree_marks_nothing_and_counts_the_facts_fresh(lumen):
    out = ask(lumen, "dt_node", "sns_switch")
    assert "stale" not in out.split("freshness:")[0]
    assert "freshness: 3 firmware facts cited: 3 fresh, 0 stale" in out


def test_one_edited_overlay_property_stales_that_property_only(lumen):
    edit(lumen, "app/boards/lumen.overlay", "startup-delay-us = <2000>", "startup-delay-us = <6000>")
    out = ask(lumen, "dt_node", "sns_switch")
    assert "[stale (app/boards/lumen.overlay)]" in line_of(out, "startup-delay-us")
    assert "stale" not in line_of(out, "regulator-name") and "stale" not in line_of(out, "enable-gpios")
    assert "1 stale (app/boards/lumen.overlay: edited, not built" in out
    other = ask(lumen, "dt_node", "led_boost")
    assert "stale" not in line_of(other, "max-current-microamp")
    pin = ask(lumen, "pin_trace", "P0.30")
    assert "stale" not in pin.split("freshness:")[0]


def test_a_property_added_elsewhere_stales_the_one_it_overrides(lumen):
    edit(lumen, "app/boards/lumen.overlay", "&imu {", "&charger {\n\tconstant-charge-current-microamp = <400000>;\n};\n\n&imu {")
    out = ask(lumen, "dt_node", "charger")
    assert "[stale (app/boards/lumen.overlay)]" in line_of(out, "constant-charge-current-microamp")
    assert "stale" not in line_of(out, "reg = ")


def test_a_negative_answer_carries_the_scope_mark(lumen):
    edit(lumen, "app/boards/lumen.overlay", "startup-delay-us = <2000>", "startup-delay-us = <6000>")
    out = ask(lumen, "dt_node", "rear_led")
    assert "the devicetree inputs changed since the build (app/boards/lumen.overlay (edited, not built))" in out


def test_a_new_overlay_picked_up_by_name_stales_the_devicetree_scope(lumen):
    (lumen["fw"] / "app" / "app.overlay").write_text("&led_boost { max-current-microamp = <100000>; };\n")
    f = fresh.Freshness(lumen["ad"], lumen["ad"] / "atlases" / lumen["atlas"], lumen["fw"])
    assert "app/app.overlay" in f.changes()
    out = ask(lumen, "dt_node", "led_boost")
    assert "[stale (app/app.overlay)]" in line_of(out, "max-current-microamp")
    assert any("app/app.overlay" in s for s in f.scope("devicetree"))


def test_a_fact_with_no_recorded_source_prints_unknown(lumen):
    at = lumen["ad"] / "atlases" / lumen["atlas"]
    rows = [r for r in UF.read(at / UF.FW_FILE) if r["path"] != "app/boards/lumen.overlay"]
    UF.write(at / UF.FW_FILE, rows)
    out = ask(lumen, "dt_node", "sns_switch")
    assert "[unknown (app/boards/lumen.overlay)]" in line_of(out, "startup-delay-us")
    assert "1 unknown (no build record)" in out


def test_an_atlas_with_no_ledger_answers_as_before(lumen):
    at = lumen["ad"] / "atlases" / lumen["atlas"]
    before = ask(lumen, "dt_node", "sns_switch")
    (at / UF.FW_FILE).unlink()
    fresh._CACHE.clear()
    after = ask(lumen, "dt_node", "sns_switch")
    unmarked = "".join(ln for ln in before.split("freshness:")[0].rstrip("\n").splitlines(True) if not ln.startswith("  fresh "))
    assert "freshness:" not in after and after == unmarked.rstrip("\n") + "\n"


def test_a_conf_edit_stales_the_symbol_it_changes_and_not_its_neighbours(lumen):
    edit(lumen, "app/prj.conf", "CONFIG_LUMEN_BLINK_PERIOD_MS=500", "CONFIG_LUMEN_BLINK_PERIOD_MS=250")
    out = ask(lumen, "config", "LUMEN_BLINK_PERIOD_MS")
    assert "[stale (app/prj.conf)]" in line_of(out, "CONFIG_LUMEN_BLINK_PERIOD_MS=")
    low = ask(lumen, "config", "LUMEN_LOW_BATT_MV")
    assert "stale" not in low.split("freshness:")[0]


def test_a_changed_schematic_pdf_still_says_so_atlas_wide(lumen):
    hw = lumen["fw"] / "embarch" / "hardware"
    hw.mkdir(parents=True, exist_ok=True)
    (hw / "lumen-main.pdf").write_bytes(b"%PDF-1.4 changed\n")
    at = lumen["ad"] / "atlases" / lumen["atlas"]
    inputs = json.loads((at / "inputs.json").read_text())
    inputs["schematics"] = {"main": "0" * 64}
    (at / "inputs.json").write_text(json.dumps(inputs))
    stamp = json.loads((at / "atlas.json").read_text())
    stamp["schematics"] = {"main": "0" * 64}
    (at / "atlas.json").write_text(json.dumps(stamp))
    out = ask(lumen, "dt_node", "sns_switch")
    assert "board main PDF changed" in out.splitlines()[0]


def test_the_pinned_atlas_is_the_one_with_fewest_changed_inputs(lumen):
    at = lumen["ad"] / "atlases" / lumen["atlas"]
    older = lumen["ad"] / "atlases" / "lumen@000000000001"
    shutil.copytree(at, older)
    rows = UF.read(older / UF.FW_FILE)
    for r in rows:
        if r["path"] == "app/prj.conf":
            r["blob"] = "0" * 40
    UF.write(older / UF.FW_FILE, rows)
    (lumen["ad"] / "current.json").unlink(missing_ok=True)
    fresh._CACHE.clear()
    assert query.closest_atlas(lumen["ad"], [older, at]) == at
    assert query.closest_atlas(lumen["ad"], [at, older]) == at


def test_an_untouched_fact_says_the_edit_did_not_reach_it(lumen):
    edit(lumen, "app/boards/lumen.overlay", "startup-delay-us = <2000>", "startup-delay-us = <6000>")
    out = ask(lumen, "dt_node", "led_boost")
    assert "[fresh (unaffected by your edit to app/boards/lumen.overlay)]" in line_of(out, "max-current-microamp")
    assert "[fresh (unaffected by your edit to app/boards/lumen.overlay)]" in line_of(out, "enable-gpios")
    assert "2 fresh (unaffected by your edit to app/boards/lumen.overlay), 0 stale" in out
    same = ask(lumen, "dt_node", "sns_switch")
    assert "unaffected" in line_of(same, "regulator-name") and "[stale (app/boards/lumen.overlay)]" in line_of(same, "startup-delay-us")
    assert "unaffected" not in line_of(same, "startup-delay-us")


def test_a_clean_tree_says_nothing_about_an_edit(lumen):
    out = ask(lumen, "dt_node", "led_boost")
    assert "unaffected" not in out


def test_a_positive_answer_whose_walk_prints_none_has_no_scope_line(lumen):
    edit(lumen, "app/boards/lumen.overlay", "startup-delay-us = <2000>", "startup-delay-us = <6000>")
    out = ask(lumen, "pin_trace", "SNS_EN")
    assert "none" in out and "inputs changed since the build" not in out
    assert "unaffected by your edit to app/boards/lumen.overlay" in line_of(out, "P0.30")


def test_an_untouched_symbol_in_an_edited_fragment_says_so(lumen):
    edit(lumen, "app/prj.conf", "CONFIG_LUMEN_BLINK_PERIOD_MS=500", "CONFIG_LUMEN_BLINK_PERIOD_MS=250")
    out = ask(lumen, "config", "LUMEN_LOW_BATT_MV")
    assert "[fresh (unaffected by your edit to app/prj.conf)]" in line_of(out, "CONFIG_LUMEN_LOW_BATT_MV=")
    assert "[fresh (unaffected by your edit to app/prj.conf)]" in line_of(out, "assigned 3400")
    code = ask(lumen, "config", "LUMEN_BLINK_PERIOD_MS")
    assert "unaffected" not in line_of(code, "CONFIG_LUMEN_BLINK_PERIOD_MS=")


def test_a_walk_footer_names_the_edit_its_fresh_claims_escaped(lumen):
    edit(lumen, "app/boards/lumen.overlay", "startup-delay-us = <2000>", "startup-delay-us = <6000>")
    out = ask(lumen, "dt_node", "imu")
    assert re.search(r"fresh [1-9]\d* \(unaffected by your edit to app/boards/lumen\.overlay\)", out)


def test_every_hardware_lookup_ends_with_a_freshness_footer(lumen):
    edit(lumen, "app/boards/lumen.overlay", "startup-delay-us = <2000>", "startup-delay-us = <6000>")
    edit(lumen, "app/prj.conf", "CONFIG_LUMEN_BLINK_PERIOD_MS=500", "CONFIG_LUMEN_BLINK_PERIOD_MS=250")
    want = ("freshness: edited since the build, not built: app/boards/lumen.overlay (sns_switch startup-delay-us); "
            "app/prj.conf (CONFIG_LUMEN_BLINK_PERIOD_MS)")
    for tool, args in (("find_fact", ("LSW801 turn-on",)), ("part_card", ("LSW801",)), ("parts", ("main", "U8")),
                       ("net_trace", ("SNS_EN",)), ("about", ("main:U8",)), ("trace", ("dt:sns_switch", "init")),
                       ("dt_node", ("led_boost",)), ("config", ("LUMEN_LOW_BATT_MV",))):
        out = ask(lumen, tool, *args)
        assert want in out, (tool, out[-400:])


def test_a_clean_tree_footer_says_fresh_where_no_fact_is_cited(lumen):
    out = ask(lumen, "find_fact", "LSW801 turn-on")
    assert f"freshness: fresh: no firmware input changed since the build ({lumen['atlas']})" in out
    cited = ask(lumen, "dt_node", "sns_switch")
    assert "freshness: fresh: no firmware input" not in cited and "3 fresh, 0 stale" in cited


def test_about_marks_an_edited_value_it_prints(lumen):
    edit(lumen, "app/boards/lumen.overlay", "startup-delay-us = <2000>", "startup-delay-us = <6000>")
    out = ask(lumen, "about", "sns_switch")
    assert "startup-delay-us [2000] [stale (app/boards/lumen.overlay)]" in out
    assert "stale" not in line_of(out, "regulator-name").split("startup-delay-us")[0]


def test_a_lookup_on_an_atlas_with_no_ledger_has_no_footer(lumen):
    at = lumen["ad"] / "atlases" / lumen["atlas"]
    (at / UF.FW_FILE).unlink()
    fresh._CACHE.clear()
    assert "freshness:" not in ask(lumen, "find_fact", "LSW801 turn-on")


def test_parsing_reads_labels_overrides_and_broad_lines():
    p = fresh.parse_dts("/ {\n\tsw: regulator-sns {\n\t\tstartup-delay-us = <2000>;\n\t};\n};\n&sw {\n\tbeta = <3>;\n};\n")
    assert p.keys[("sw", "startup-delay-us")] == "<2000>" and p.keys[("sw", "beta")] == "<3>" and p.ok
    assert p.at_line[3] == ("sw", "startup-delay-us")
    assert fresh.parse_dts("#include <a.h>\n/ { };\n").broad == {"#include <a.h>"}
    assert not fresh.parse_dts("/ {\n").ok
