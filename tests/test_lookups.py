from __future__ import annotations

import json
import os
from pathlib import Path

from embarch_atlas import mapgen, mapq, nearq, organize, query

import pl1_fw
import pl1_variants
from test_confirmation import run
from test_hearth import hearth

GOLDEN = Path(__file__).parent / "golden" / "organizer"


def body(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.startswith("src:")).strip() + "\n"


def golden(name: str, text: str) -> None:
    path = GOLDEN / f"{name}.txt"
    if os.environ.get("EMBARCH_WRITE_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert text == path.read_text(), name


def lookups(tmp: Path):
    from test_supply import hold_u5
    ad, atlas = pl1_fw.make(tmp)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad)
    hold_u5(ad)
    g = pl1_fw.build(ad, atlas)
    return ad, atlas, g, query.Atlas(ad, atlas.name)


def test_near_rows_match_their_golden_files_and_stay_short(tmp_path):
    _ad, atlas, _g, a = lookups(tmp_path)
    u5 = body(query.near(a, "U5"))
    golden("near-u5", u5)
    assert nearq.tokens(u5) < 160
    golden("near-product", body(query.near(a, "product")))
    golden("near-origin", body(query.near(a, "origin")))
    golden("near-matrix", body(query.near(a, matrix=True)))
    assert u5.startswith("grp:main:u5") and " up      feat:ph-measurement" in u5


def test_a_path_prints_every_hop_with_its_mark_and_a_far_target_has_no_path(tmp_path):
    _ad, _atlas, _g, a = lookups(tmp_path)
    near_path = body(query.near(a, "hw:main:R4", to="feat:ph-measurement"))
    assert "─up→ grp:main:gain-filter Gain and anti-alias filter ?" in near_path and "─up→ feat:ph-measurement pH measurement ?" in near_path
    up = body(query.near(a, "hw:main:R17", to="req:PL-003"))
    assert up.startswith("hw:main:R17") and "─above→ pin:PA1" in up
    far = body(query.near(a, "hw:main:R17", to="grp:main:swd"))
    assert far.startswith("no path from hw:main:R17 to grp:main:swd")


def test_product_and_chain_lookups_tell_the_story(tmp_path):
    _ad, _atlas, _g, a = lookups(tmp_path)
    prod = query.product(a)
    assert "purpose: Logs the pH" in prod and "(proposed, llm-unverified · pl1-prd@1.2 p2)" in prod
    assert "probe voltage ▸ buffer ▸ gain and filter ▸ convert ▸ store ▸ send ▸ phone app" in prod
    ch = query.chain(a, "ph")
    assert "pivot periph:ADC1, made at store" in ch and "← net: PH_BUF" in ch


def test_the_why_ladder_climbs_through_enables_tier_and_product(tmp_path):
    _ad, _atlas, g, _a = lookups(tmp_path)
    rungs = {r["rung"]: r for r in g["why"]["grp:main:u5"]}
    assert rungs["enables"]["text"].startswith("enables pH measurement") and rungs["enables"]["prov"] == "llm-unverified"
    assert rungs["tier"]["text"].startswith("core") and rungs["product"]["text"].startswith("Logs the pH")
    r17 = [r["rung"] for r in g["why"]["hw:main:R17"]]
    assert r17.index("tier") > r17.index("feature") and "product" in r17


def test_map_md_gives_the_purpose_and_a_tagged_matrix_that_fits_twelve_features(tmp_path, capsys):
    ad, atlas, _g, _a = lookups(tmp_path)
    for k in range(5):
        assert run(ad, "declare-feature", f"extra-{k}", "--new", "--name", f"Extra feature {k}") == 0
    lines = mapq.map_table(ad, atlas)
    text = "\n".join(lines)
    assert text.startswith("## What this product is for") and "pH reading (primary, proposed)" in text
    rows = [l for l in lines if l.startswith("| ") and not l.startswith("| feature") and not l.startswith("|---")]
    assert len(rows) == 12 and "| BLE link (proposed) | transport (proposed) |" in text
    assert "`grp:" not in text and mapgen.est_tokens(text) < 900
    capsys.readouterr()


def test_the_organizer_checks_list_what_the_atlas_cannot_close(tmp_path, capsys):
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_variants.with_docs(ad)
    pl1_variants.with_story(ad, lambda s: s["purpose"].update({"text": "Logs pH with R99 and hands it on.", "prov": "engineer-confirmed",
                                                                 "status": "confirmed", "confirmed": "2026-12-06"}))
    assert run(ad, "declare-feature", "ph-measurement", "--link", "requirements=req:PL-009") == 0
    fdoc = (ad / "features.json").read_text().replace('"req:PL-009"', '"req:PL-099"')
    (ad / "features.json").write_text(fdoc)
    path = ad / "boards" / "main" / "groups.json"
    doc = json.loads(path.read_text())
    probe = next(g for g in doc["groups"] if any(a.startswith("J") for a in g.get("anchors") or []) and g["id"] != "grp:main:battery")
    probe["ports"] = list(probe.get("ports") or []) + [{"net": "VBAT", "dir": "power", "prov": "engineer-declared"}]
    probe.setdefault("fields", {})["ports"] = "engineer-declared"
    path.write_text(json.dumps(doc))
    pl1_fw.build(ad, atlas, "B")
    classes = {c["class"] for c in organize.read(atlas)["checks"]}
    assert {"chain-broken-hop", "doc-part-not-on-board", "supply-no-source", "periph-no-feature", "purpose-names-missing-part",
            "group-no-driver", "requirement-link-missing"} <= classes
    capsys.readouterr()


def test_map_link_checks_every_kind_of_address(tmp_path):
    _ad, atlas, _g, a = lookups(tmp_path)
    out = query.map_link(a, ["periph:NOPE9", "ext:nothing", "trail:none", "periph:RADIO"])
    assert "focus=periph:RADIO" in out and "periph:NOPE9" in out.split("left out:")[1]
