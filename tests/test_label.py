from __future__ import annotations

import json

import pytest

from embarch_atlas import label as lb
from embarch_atlas.factstore import formats
from embarch_atlas.factstore import store as st

GAUGE = {"src": "src:doc:kelp-gauge", "path": "docs/kelp-gauge.pdf", "page": 7}
PAD, NET, PART = "pad:hull:U1:2", "net:hull:LAMP_EN", "part:hull:U1"


def entry(a, prov="deterministic", how="row", mark="fresh", files=(), cites=(GAUGE,)):
    return {"a": a, "how": how, "prov": prov, "mark": mark, "files": list(files), "cites": list(cites)}


def record(*printed, n=1):
    row = {"id": f"pr-{n:012x}", "at": "2031-05-06T07:08:09Z", "tool": "net", "state": "fs-0123456789ab", "image": None, "config": None,
           "printed": list(printed)}
    assert formats.errors("printed", row) == []
    return row


def of(message, *records):
    return lb.label(lb.cites(message), records)


# ---- what a message cites

@pytest.mark.parametrize("message, cites", [
    ("U1 pin 2 is on LAMP_EN (`pad:hull:U1:2`, net:hull:LAMP_EN).", [PAD, NET]),
    ("**net:hull:USB_D-**, net:hull:VDD+; reg:g0:RCC:CR.", ["net:hull:USB_D-", "net:hull:VDD+", "reg:g0:RCC:CR"]),
    ("pad:hull:U1:2,pad:hull:U1:3 and use:app:pin:g0:PB3#pull", [PAD, "pad:hull:U1:3", "use:app:pin:g0:PB3#pull"]),
    ("pad:hull:U1:2->pad:hull:U1:3", [PAD, "pad:hull:U1:3"]),
    ("See https://example.invalid/part:x and main.c:42, 3.3V at 10:30", []),
    ("kelp-gauge p7", ["kelp-gauge p7"]),
    ("max 3.6 V (kelp-gauge, page 7)", ["kelp-gauge p7"]),
    ("as `docs/kelp-gauge.pdf` p. 7 says", ["docs/kelp-gauge.pdf p7"]),
    ("the Kelp Gauge datasheet rev B, section 4.2, p. 7", ["Kelp Gauge datasheet rev B p7"]),
    ("page 7 of the kelp-gauge datasheet gives 3.6 V", ["kelp-gauge datasheet p7"]),
    ("kelp-gauge pp. 3-4, p9 and mast-notes pages 1, 2 and 5",
     ["kelp-gauge p3", "kelp-gauge p4", "kelp-gauge p9", "mast-notes p1", "mast-notes p2", "mast-notes p5"]),
    ('{"cites": ["kelp-gauge p7", "RM0394@3 p12"]}', ["kelp-gauge p7", "RM0394@3 p12"]),
    ("| kelp-gauge | p7 |", ["kelp-gauge p7"]),
    ("It is 3.6 V (p. 7).", ["p7"]),
    ("The kelp-gauge is fine. See p. 7.", ["p7"]),
    ("connector P3, port p0.13, 3p3, foo/p3.c", []),
    ("", []),
])
def test_the_addresses_and_pages_of_a_message(message, cites):
    assert lb.cites(message) == cites


def test_every_cite_reads_back_as_itself():
    for c in ("kelp-gauge p7", "Kelp Gauge datasheet rev B p7", "docs/kelp-gauge.pdf p7", PAD, "p7"):
        assert lb.cites(c) == [c]


# ---- the rule

def test_every_cite_printed_gives_the_weakest_cited_row_and_not_the_weakest_printed():
    r = record(entry(PAD), entry(NET, "llm-verified"), entry(PART, "proposed"))
    assert of(f"{PAD} on {NET}", r) == lb.Label("llm-verified", (), ())
    assert of(PAD, r).label == "deterministic"


def test_one_cite_not_printed_is_unverified_and_named():
    got = of(f"{PAD} and net:hull:OTHER", record(entry(PAD)))
    assert (got.label, got.unprinted) == (lb.UNVERIFIED, ("net:hull:OTHER",))
    assert "net:hull:OTHER" in lb.line(got) and PAD not in lb.line(got)


@pytest.mark.parametrize("cite", ["kelp-gauge p7", "KELP_GAUGE.pdf, p. 7", "Kelp Gauge p7", "kelp-gauge rev B page 7", "docs/kelp-gauge.pdf p.7",
                                  "/home/x/docs/kelp-gauge.pdf p7", "src:doc:kelp-gauge p7", "kelp-gauge datasheet (p7)", "page 7 of kelp-gauge",
                                  "kelp-gauge.pdf#page=7", f"{PAD} (p. 7)"])
def test_another_spelling_of_the_same_page_is_the_same_cite(cite):
    assert of(cite, record(entry(PAD))).label == "deterministic", lb.cites(cite)


@pytest.mark.parametrize("cite", ["kelp-gauge p8", "mast-gauge p7", "mast-kelp-gauge p7", "mast kelp gauge p7", "kelp p7", "kelp-gauge-2 p7",
                                  "p7", "kelp-gauge says so, but the note (p. 7) does not", "other/kelp-gauge.pdf p7", "kelp-gauge pp. 7-8"])
def test_another_page_or_document_is_not_the_same_cite(cite):
    got = of(cite, record(entry(PAD)))
    assert got.label == lb.UNVERIFIED and got.unprinted


def test_a_revision_mark_may_be_left_out_but_two_that_differ_are_two_documents():
    printed = record(entry(PAD, cites=[{"src": "src:doc:hull-schematic-a", "page": 6}]),
                     entry(NET, "proposed", cites=[{"src": "src:doc:hull-schematic-b", "page": 6}]))
    assert of("hull-schematic-a p6", printed).label == "deterministic"
    assert of("Hull Schematic A p6", printed).label == "deterministic"
    assert of("hull-schematic p6", printed).label == "proposed"         # it may be either: the weakest
    assert of("hull-schematic-c p6", printed).label == lb.UNVERIFIED
    assert of("RM0394 p2", record(entry(PAD, cites=[{"src": "src:doc:rm0394@3", "page": 2}]))).label == "deterministic"


def test_a_page_behind_several_rows_takes_the_weakest():
    assert of("kelp-gauge p7", record(entry(PAD)), record(entry(NET, "proposed"), n=2)).label == "proposed"
    assert of(PAD, record(entry(PAD)), record(entry(NET, "proposed"), n=2)).label == "deterministic"


def test_a_hop_counts_only_where_no_row_states_the_address():
    hop = record(entry(PAD, "proposed", how="hop", cites=()))
    assert of(PAD, hop).label == "proposed"
    assert of(PAD, hop, record(entry(PAD), n=2)).label == "deterministic"


def test_no_cite_no_record_or_a_lost_one_is_unverified_with_its_reason():
    r = record(entry(PAD))
    assert of("It is on LAMP_EN.", r) == lb.Label(lb.UNVERIFIED, (), (), ("the answer cites no address or document page",))
    assert of(PAD).label == lb.UNVERIFIED and "no reply is on record" in lb.line(of(PAD))
    for bad in (None, {}, {"printed": "x"}, {"printed": [{"how": "row"}]}, {"printed": [3]}):
        got = of(PAD, r, bad)           # the lost one may hold a weaker row behind the same page
        assert got.label == lb.UNVERIFIED and "missing or damaged" in lb.line(got)


def test_a_row_without_a_provenance_or_with_an_unknown_one_is_unverified():
    assert of(PAD, record(entry(PAD, None))).label == lb.UNVERIFIED
    assert of(PAD, {"printed": [{**entry(PAD), "prov": "certain"}]}).label == lb.UNVERIFIED


def test_stale_files_are_those_of_the_cited_rows_as_last_printed():
    old = record(entry(PAD, mark="stale", files=["app/a.dts"]), entry(NET, mark="stale", files=["app/b.c"]))
    got = of(PAD, old)
    assert got.stale == ("app/a.dts",) and lb.line(got) == "atlas label: deterministic; stale: app/a.dts"
    assert of(PAD, old, record(entry(PAD), n=2)).stale == ()           # built and asked again
    assert "freshness not known for 1" in lb.line(of(PAD, record(entry(PAD, mark="unknown"))))


def test_the_line_is_one_line_however_much_is_missing():
    text = lb.line(of(" ".join(f"net:hull:N{i}" for i in range(40)), record(entry(PAD))))
    assert "\n" not in text and "and 36 more" in text and len(text) < 300


# ---- a stored transcript

ROW = f"{PAD} | pad 2 net={NET} | kelp-gauge p7; hull-schematic-a p6 | llm-verified | stale(app/a.dts)"
REPLY = f"{ROW}\nwalk signal: {PAD} > {NET}\nend: answered\n-- weakest: llm-verified | stale: app/a.dts | config - | image app"


def ev(kind, *blocks, **more):
    return json.dumps({"type": kind, "message": {"role": kind, "content": list(blocks), "id": more.pop("id", None)}, **more})


def call(reply, i="t1", **more):
    return [ev("assistant", {"type": "tool_use", "id": i, "name": "mcp__embarch-atlas__net", "input": {}}, **more),
            ev("user", {"type": "tool_result", "tool_use_id": i, "content": [{"type": "text", "text": reply}]}, **more)]


def said(text, **more):
    return ev("assistant", {"type": "text", "text": text}, **more)


def test_a_stored_run_is_labelled_from_its_records_and_from_its_text_where_there_is_none(tmp_path):
    r = record(entry(PAD, "proposed"))
    formats.write(tmp_path, "printed", r, id=r["id"])
    stamped = call(f"{REPLY} | {r['id']}")
    assert lb.transcript(stamped + [said(PAD)], tmp_path).label == "proposed"
    for got in (lb.transcript(stamped + [said(PAD)]), lb.transcript(call(REPLY) + [said(PAD)], tmp_path)):
        assert got == lb.Label("llm-verified", ("app/a.dts",), ())
    assert lb.transcript(call(REPLY) + [said(f"hull-schematic-a p6 and {NET}")]).label == "llm-verified"
    assert lb.transcript(call(REPLY) + [said("nothing")], message=PAD).label == "llm-verified"


def test_only_the_last_turn_and_the_main_agents_message_count():
    prompt = ev("user", {"type": "text", "text": "and now?"})
    assert lb.transcript([said(PAD)]) is None
    assert lb.transcript(call(REPLY) + [said(PAD), prompt, said("hello")]) is None
    assert lb.transcript(call(REPLY) + [said(PAD), prompt, *call(REPLY, "t2"), said(PAD)]).label == "llm-verified"
    inner = call(REPLY, parent_tool_use_id="task") + [said("net:hull:INNER", parent_tool_use_id="task")]
    assert lb.transcript([said(PAD)] + inner).label == "llm-verified"
    note = ev("user", {"type": "text", "text": "<task-notification>done</task-notification>"})
    assert lb.transcript(inner + [said("waiting"), note, said(PAD)]).label == "llm-verified"
    done = json.dumps({"type": "result", "result": NET})
    assert lb.transcript(call(REPLY) + ["{broken", "3", said(PAD), done]).label == "llm-verified"


def test_the_text_of_a_real_reply_reads_back_as_the_rows_it_prints(tmp_path):
    import serve_calls as sc
    repo, stores = sc.make(tmp_path)
    server = sc.t6(repo, stores)
    for name, args in sc.CALLS:
        if name not in ("about", "net", "fw", "code"):
            continue
        reply, _ = server.call(name, args)
        shown = [x for x in reply.splitlines() if " | " in x and lb._addresses().fullmatch(x.split(" | ")[0])]
        rows = [e for e in lb.record_from_text(reply)["printed"] if e["how"] == "row"]
        assert [e["a"] for e in rows] == [x.split(" | ")[0] for x in shown], reply
        for e, x in zip(rows, shown):
            assert e["prov"] is None or f" | {e['prov']} | {e['mark']}" in x
            assert e["prov"] is None or e["prov"] in st.contract()["provenance"]
