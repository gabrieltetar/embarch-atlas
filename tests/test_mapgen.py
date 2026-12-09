"""mapgen: MAP.md is small, byte-stable, cites its sources; current.json and the root MAP follow HEAD."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_join import git, make_project, run_join  # noqa: E402

from embarch_atlas import mapgen  # noqa: E402
from embarch_atlas.common import read_json, write_json  # noqa: E402


def test_map_contents_and_budget(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    text = (atlas / "MAP.md").read_text()
    aid = atlas.name
    assert text.startswith(f"# {aid}: hardware atlas for target `demo`")
    assert "Protocol: MAP -> CARD -> section -> page" in text
    assert f"atlases/{aid}/pins.md" in text and f"atlases/{aid}/checks.md" in text
    assert "| SNS701QR | M:U3, S:U1 | `sns701@a` | (no card yet) |" in text
    assert "M:J1 <-> S:J1: mirror" in text
    assert "In use (instantiated or touched by code): GPIOA, I2C1, SYSCFG" in text
    assert "DT okay, no driver in this build: ADC" in text
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:", text)       # no timestamps in the body
    assert mapgen.est_tokens(text) <= mapgen.BUDGET


def test_map_is_byte_stable(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    one = (atlas / "MAP.md").read_bytes()
    # a new stamp time must not change the MAP
    st = read_json(atlas / "atlas.json")
    st["created"] = "2030-01-01T00:00:00Z"
    write_json(atlas / "atlas.json", st)
    run_join(ad, atlas)
    assert (atlas / "MAP.md").read_bytes() == one


def test_card_path_when_present(tmp_path):
    ad, atlas = make_project(tmp_path)
    (ad / "docs" / "sns701@a" / "card.md").write_text("# card\n")
    run_join(ad, atlas)
    assert "`sns701@a` | docs/sns701@a/card.md |" in (atlas / "MAP.md").read_text()


def test_the_last_rung_of_the_budget_compacts_the_tables(tmp_path, monkeypatch):
    ad, atlas = make_project(tmp_path)
    (ad / "docs" / "sns701@a" / "card.md").write_text("# card\n")
    run_join(ad, atlas)
    full = (atlas / "MAP.md").read_text()
    assert mapgen.SHRINK[-1] == (0, True) and not any(c for _, c in mapgen.SHRINK[:-1])
    monkeypatch.setattr(mapgen, "BUDGET", mapgen.est_tokens(full) - 1)
    monkeypatch.setattr(mapgen, "SHRINK", mapgen.SHRINK[-1:])
    run_join(ad, atlas)
    text = (atlas / "MAP.md").read_text()
    assert mapgen.est_tokens(text) < mapgen.est_tokens(full)
    assert "`sns701@a` | card |" in text and "A card marked `card` is `docs/<doc>/card.md`." in text


def test_current_follows_head(tmp_path):
    ad, atlas = make_project(tmp_path)
    from embarch_atlas import project
    (ad / "MAP.md").write_text(project.NO_ATLAS_MAP)                # what `init` leaves before the first join
    run_join(ad, atlas)
    assert project.NO_ATLAS_HEAD not in (ad / "MAP.md").read_text()  # the first join replaced it
    cur = read_json(ad / "current.json")
    assert any(m["atlas"] == atlas.name for m in cur["matches"])
    assert (ad / "MAP.md").read_bytes() == (atlas / "MAP.md").read_bytes()
    # HEAD moves on: the atlas is no longer current, and the root MAP is left for status to mark stale
    fw = Path(read_json(atlas / "atlas.json")["build"]["fw"])
    (fw / "x.txt").write_text("x")
    git(fw, "add", "x.txt")
    git(fw, "commit", "-q", "-m", "next")
    assert mapgen.update_current(ad, atlas, read_json(atlas / "atlas.json")) is False


def test_compress_runs():
    assert mapgen._compress(["GPIOA", "GPIOB", "GPIOC", "I2C1", "I2C2", "RCC"]) == "GPIOA-C, I2C1, I2C2, RCC"
    assert mapgen._compress(["GPIOA", "GPIOC"]) == "GPIOA, GPIOC"


def test_map_lists_declared_power_feeds(tmp_path):
    ad, atlas = make_project(tmp_path)
    sj = ad / "boards" / "system.json"
    write_json(sj, {"interfaces": [], "power_feeds": [
        {"net": "S:3V3", "from": "M", "via": ["M:J1-8", "S:J1-1"], "only": True, "prov": "engineer-declared"}]})
    run_join(ad, atlas)
    assert "- S:3V3: fed only from M via M:J1-8 / S:J1-1 (engineer-declared)" in (atlas / "MAP.md").read_text()


def test_map_lists_documents_tied_to_no_board_part(tmp_path):
    ad, atlas = make_project(tmp_path)
    write_json(ad / "docs" / "demo-spec@r2" / "doc.json", {"doc_id": "demo-spec@r2", "kind": "standard", "pages": 40,
                                                          "title": "Demo Bus Specification", "part": "demo-spec"})
    (ad / "docs" / "demo-spec@r2" / "card.md").write_text("# card\n")
    write_json(ad / "docs" / "demo-prd@1" / "doc.json", {"doc_id": "demo-prd@1", "kind": "prd", "pages": 9})
    run_join(ad, atlas)
    text = (atlas / "MAP.md").read_text()
    other = text.split("## Other documents", 1)[1].split("\n## ", 1)[0]
    assert "| `demo-spec@r2` | standard | Demo Bus Specification | docs/demo-spec@r2/card.md |" in other
    assert "| `demo-prd@1` | prd | - | (no card yet) |" in other
    assert "sns701@a" not in other                         # a part's document stays in the parts table


def test_map_links_each_boards_issues_file(tmp_path):
    ad, atlas = make_project(tmp_path)
    run_join(ad, atlas)
    text = (atlas / "MAP.md").read_text()
    assert "issues: `boards/M/issues.md`" in text and "issues: `boards/S/issues.md`" in text


def test_the_compact_rung_keeps_a_large_rule_check_and_a_long_configuration_under_the_cap(tmp_path, monkeypatch):
    import pl1_fw
    import pl1_hardware
    from embarch_atlas import join, violation
    ad, atlas = pl1_fw.make(tmp_path)
    pl1_fw.build(ad, atlas)
    extra = [f"rw:main:bench-fix-{k:02d}-with-a-long-descriptive-name" for k in range(40)]
    (ad / "atlas.toml").write_text('[[targets]]\nname = "pl1"\nhardware = "cfg:a-lab"\n')
    pl1_hardware.install(ad)
    rw = read_json(ad / "boards" / pl1_hardware.BOARD / "reworks.json")
    rw["reworks"] += [{"id": r, "kind": "rework", "name": f"Bench fix {k}", "base": "A", "order": f"2026-11-{k % 28 + 1:02d}",
                       "status": "proposed", "prov": "llm-unverified", "ops": [{"op": "note", "text": "a bench note"}],
                       "claims": [], "requires": [], "excludes": [], "supersedes": []} for k, r in enumerate(extra)]
    write_json(ad / "boards" / pl1_hardware.BOARD / "reworks.json", rw)
    cfg = read_json(ad / "boards" / "configs.json")
    cfg["configs"][0]["expr"] = pl1_hardware.PRIMARY + "".join("+" + r.split(":")[2] for r in extra)
    write_json(ad / "boards" / "configs.json", cfg)
    big = pl1_hardware.violations()
    long = "hw:main:" + "X" * 120
    big["violations"] += [pl1_hardware.violation(5 + k, f"rule-number-{k % 30:02d}-with-a-long-name", "electrical",
                                                 "error" if k % 3 else "warning", "open", f"k{k}||", [f"{long}{k}"],
                                                 "a long summary " * 12, feature=f"feat:feature-{k % 9}-with-a-long-name")
                          for k in range(600)]
    big = violation.recount({**big, "rules": []})
    real = mapgen.render

    def compact(ad_, atlas_, J, stamp, pins, report, max_parts=None, compact=False):
        with monkeypatch.context() as m:
            m.setattr(violation, "load", lambda _a: big)
            return real(ad_, atlas_, J, stamp, pins, report, max_parts=0, compact=True)
    monkeypatch.setattr(mapgen, "render", compact)
    join.run(ad, atlas, log=lambda *a: None)
    text = (atlas / "MAP.md").read_text()
    rc = text.split("## Rule check", 1)[1].split("\n## ", 1)[0].strip().splitlines()
    hwc = text.split("## Hardware configuration", 1)[1].split("\n## ", 1)[0].strip().splitlines()
    assert mapgen.est_tokens(text) <= mapgen.BUDGET
    assert len(rc) == 2 and rc[-1].startswith("Full list: `embarch-atlas drc`") and "Top rules: rule-number-" in rc[0]
    assert len(hwc) == 1 and "+ 42 reworks" in hwc[0] and "preview: 40 proposed" in hwc[0] and "bench-fix" not in hwc[0]
    assert long not in text and "feature-0-with-a-long-name" not in text
    assert mapgen.est_tokens("\n".join(rc + hwc)) < 200


def test_a_firmware_too_large_for_every_rung_still_renders_by_leaving_out_whole_sections(tmp_path, monkeypatch):
    import pl1_fw
    import pl1_hardware
    import pl1_image
    from embarch_atlas import features, flow, join, violation
    ad, atlas = pl1_fw.make(tmp_path)
    fl = read_json(pl1_image.FW / "flow.json")
    one = fl["activities"][0]
    fl["activities"] += [{**one, "id": f"act:invented-{k:03d}", "feature": f"feat:invented-feature-{k % 60:02d}"} for k in range(240)]
    write_json(atlas / "flow.json", fl)
    pl1_fw.build(ad, atlas)
    from test_platformview import PLATFORM_MIXED
    from embarch_atlas import platformview
    st = read_json(atlas / "atlas.json")
    st["platform"] = PLATFORM_MIXED
    write_json(atlas / "atlas.json", st)
    (ad / "atlas.toml").write_text('[[targets]]\nname = "pl1"\nhardware = "cfg:a-lab"\n')
    pl1_hardware.install(ad)
    rw = read_json(ad / "boards" / pl1_hardware.BOARD / "reworks.json")
    extra = [f"rw:main:bench-fix-{k:02d}" for k in range(40)]
    rw["reworks"] += [{"id": r, "kind": "rework", "name": f"Bench fix {k}", "base": "A", "order": "2026-11-01", "status": "proposed",
                       "prov": "llm-unverified", "ops": [{"op": "note", "text": "a bench note"}], "claims": [], "requires": [],
                       "excludes": [], "supersedes": []} for k, r in enumerate(extra)]
    write_json(ad / "boards" / pl1_hardware.BOARD / "reworks.json", rw)
    cfg = read_json(ad / "boards" / "configs.json")
    cfg["configs"][0]["expr"] = pl1_hardware.PRIMARY + "".join("+" + r.split(":")[2] for r in extra)
    write_json(ad / "boards" / "configs.json", cfg)
    for k in range(150):
        d = ad / "docs" / f"standard-number-{k:03d}-of-an-invented-bus@r{k % 7}"
        d.mkdir(parents=True)
        write_json(d / "doc.json", {"doc_id": d.name, "kind": "standard", "title": f"Invented bus standard part {k}, electrical and timing"})
    fdoc = features.load(ad)
    base = features.find(fdoc, "feat:debug")
    for k in range(60):
        fdoc["features"].append({**base, "id": f"feat:invented-feature-{k:02d}", "name": f"Invented feature number {k} with a long name",
                                 "purpose": "an invented purpose sentence long enough to fill a table cell " * 2, "aliases": []})
    features.save(ad, fdoc)
    big = pl1_hardware.violations()
    big["violations"] += [pl1_hardware.violation(5 + k, f"rule-{k % 30:02d}", "electrical", "error", "open", f"k{k}||",
                                                 [f"hw:main:R{k}"], "a summary") for k in range(600)]
    big = violation.recount({**big, "rules": []})
    real, compact = mapgen.render, []

    def with_ledger(*a, **kw):
        with monkeypatch.context() as m:
            m.setattr(violation, "load", lambda _a: big)
            m.setattr(flow, "read", lambda _a: fl)
            out = real(*a, **kw)
        if kw.get("compact"):
            compact.append(out)
        return out
    monkeypatch.setattr(mapgen, "render", with_ledger)
    join.run(ad, atlas, log=lambda *a: None)
    text = (atlas / "MAP.md").read_text()
    full = compact[-1]
    assert mapgen.est_tokens(full) > mapgen.BUDGET
    assert mapgen.est_tokens(text) <= mapgen.BUDGET
    line = next(x for x in text.splitlines() if x.startswith("Left out for size: "))
    assert "Other documents — `docs/<doc>/doc.json`" in line and "## Other documents" not in text
    for title, cmd in mapgen.LEAVE_OUT:
        assert (f"{title} — {cmd}" in line) == (f"\n## {title}" not in text and title in full), title
    assert text.startswith("# ") and "## Files" in text and "## MCU" in text
    assert "(`feat:invented-feature-07`)" in full and "## Hardware configuration" in full and "## What the firmware does" in full
    kept = [t for t, _s in mapgen.sections(text)[1]]
    assert kept[:2] == ["Files", "MCU"]
    assert text.splitlines()[2:4] == platformview.map_lines(st)
