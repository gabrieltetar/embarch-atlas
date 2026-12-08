from __future__ import annotations

from embarch_atlas import bump, flight, query

import pl1_flight_repo as fr

TAG = ", not in the built commit, "


def ready(tmp_path):
    ad, atlas, _g, shas = fr.flight_atlas(tmp_path)
    flight.refresh(ad, atlas)
    return query.Atlas(ad, atlas.name), shas


def body(text: str) -> str:
    return text.split("\n\n", 1)[1]


def test_flight_lists_every_ref_in_under_400_tokens_and_every_line_carries_the_tag(tmp_path):
    a, _shas = ready(tmp_path)
    out = query.flight(a)
    assert out.startswith("src: pl1@a1b2c3d4e5f6 flight.json")
    b = body(out)
    assert len(b) / query.CHARS_PER_TOKEN < 400
    lines = b.splitlines()
    assert any(l.strip().startswith("feature/log-sync ") and "would close store ⌿ send (link)" in l for l in lines)
    assert all(TAG in l for l in lines if l.startswith("  feature/"))
    assert any("landed, not built: origin/main has 3 commits" in l and "embarch-atlas update" in l for l in lines)
    assert any(l.startswith("skipped (1): backup/log-sync-pre-rebase") for l in lines)
    assert any(l.startswith("dormant (1): feature/usb-msc") for l in lines)
    assert any(l.startswith("landed by content (1): fix/adc-settle") for l in lines)


def test_flight_of_one_ref_says_what_it_adds_by_feature_with_gates_links_and_closes(tmp_path):
    a, _shas = ready(tmp_path)
    b = body(query.flight(a, "feature/log-sync"))
    assert "feat:log-storage:" in b and "gated by APP_LOG_SYNC (off by default)" in b
    assert "code:fw:apps/pl1/src/log_sync.c → code:fw:lib/logstore (include, apps/pl1/src/log_sync.c:2)" in b
    assert "closes store ⌿ send (chain:ph stage 5, link): log_sync.c includes logstore.h and ble_svc.h" in b
    assert all(TAG in l for l in b.splitlines() if l.startswith("  + ") or l.startswith("closes"))
    assert "skipped, name matches backup/*" in body(query.flight(a, "backup/log-sync-pre-rebase"))


def test_near_gains_a_flight_move_and_reads_an_in_flight_only_address(tmp_path):
    a, _shas = ready(tmp_path)
    row = body(query.near(a, "feat:log-storage"))
    line = next(l for l in row.splitlines() if l.startswith(" flight "))
    assert "code:fw:apps/pl1/src/log_sync.c" in line and "⇡" in line and "not in the built commit" in line
    assert row.splitlines()[-1].startswith(" read ")
    full = body(query.near(a, "feat:log-storage", "flight"))
    assert "log_sync (feature/log-sync)" in full
    ghost = body(query.near(a, "code:fw:apps/pl1/src/log_sync.c"))
    assert "in flight only" in ghost and "feat:log-storage" in ghost
    listed = body(query.near(a, in_flight=True))
    assert "code:fw:apps/pl1/src/log_sync.c" in listed and listed.splitlines()[0].startswith("core")
    path = body(query.near(a, "feat:log-storage", to="feat:ble-link"))
    assert path.startswith("feat:log-storage") and "⌿ break: no link the atlas reads closes the hop from feat:log-storage to feat:ble-link" in path
    assert "a path exists in flight through `feature/log-sync` (link)" in path


def test_chain_product_why_and_map_link_overlay_the_ledger(tmp_path):
    a, _shas = ready(tmp_path)
    ch = body(query.chain(a))
    send = next(l for l in ch.splitlines() if l.startswith(" 5. send"))
    assert "⇢ no hop in this build; in flight on feature/log-sync (link)" in send and TAG in send
    pr = body(query.product(a))
    assert "store ⇢ send" in pr and "In flight: 3 branches; feature/log-sync would close store ⌿ send" in pr
    why = body(query.why(a, "code:fw:apps/pl1/src/ble_svc.c"))
    assert "in-flight: changed on feature/log-sync (path), not in this build" in why
    link = body(query.map_link(a, ["code:fw:apps/pl1/src/log_sync.c"]))
    assert "focus=code:fw:apps/pl1/src/log_sync.c" in link and "&flight=feature-log-sync" in link


def test_a_reader_rebuilds_a_stale_ledger_before_printing_and_says_so(tmp_path):
    a, shas = ready(tmp_path)
    fr.Repo(tmp_path / "fw").ref("feature/late", shas["feature/temp-comp-v2"])
    out = body(query.flight(a))
    assert out.splitlines()[0].startswith("refs moved since") and "rebuilt" in out.splitlines()[0]


def test_the_commit_hooks_run_the_flight_reader_too(tmp_path):
    text = bump._block("post-commit", tmp_path, ["demo"], 7, "python3")
    assert "flight --quiet" in text and "hook run --debounce 7 demo" in text
