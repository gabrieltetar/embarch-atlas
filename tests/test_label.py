from __future__ import annotations

import json

import pytest

from embarch_atlas import label as lb
from embarch_atlas.factstore import formats
from embarch_atlas.factstore import store as st

GAUGE = {"src": "src:doc:kelp-gauge", "path": "docs/kelp-gauge.pdf", "page": 7}
PAD, NET, PART = "pad:hull:U1:2", "net:hull:LAMP_EN", "part:hull:U1"


def entry(a, prov="deterministic", how="row", mark="fresh", files=(), cites=(GAUGE,), says=""):
    """`says` is the value of the row, which the label hook reads off the reply."""
    return {"a": a, "how": how, "prov": prov, "mark": mark, "files": list(files), "cites": list(cites), "says": says}


def record(*printed, n=1):
    row = {"id": f"pr-{n:012x}", "at": "2031-05-06T07:08:09Z", "tool": "net", "state": "fs-0123456789ab", "image": None, "config": None,
           "printed": list(printed)}
    assert formats.errors("printed", row) == []
    return row


def of(message, *records):
    return lb.label(message, records)


def cited(cite, *records):
    """The label of an answer that only cites: whether the cite is one of the printed rows."""
    return lb.label(json.dumps({"cites": [cite]}), records)


# ---- what a message cites

@pytest.mark.parametrize("message, cites", [
    ("U1 pin 2 is on LAMP_EN (`pad:hull:U1:2`, net:hull:LAMP_EN).", [PAD, NET]),
    ("**net:hull:USB_D-**, net:hull:VDD+; reg:g0:RCC:CR.", ["net:hull:USB_D-", "net:hull:VDD+", "reg:g0:RCC:CR"]),
    ("pad:hull:U1:2,pad:hull:U1:3 and use:app:pin:g0:PB3#pull", [PAD, "pad:hull:U1:3", "use:app:pin:g0:PB3#pull"]),
    ("pad:hull:U1:2->pad:hull:U1:3", [PAD, "pad:hull:U1:3"]),
    ("See https://example.invalid/part:x and https://example.invalid/x.c:4, 3.3V at 10:30, ratio 3.3:1", []),
    ("limit:g0:doc.ec.EO.3v_25c.", ["limit:g0:doc.ec.EO.3v_25c"]),
    ("part:hull:R11..R14 and part:hull:R1/R2, pin:g0:PA0…PA3", ["part:hull:R11..R14", "part:hull:R1/R2", "pin:g0:PA0…PA3"]),
    ("x100@A p8-9,16", ["x100@A p8", "x100@A p9", "x100@A p16"]),
    ("x100@A p8, 9, and p3, 5 V", ["x100@A p8", "x100@A p9", "x100@A p3"]),
    ("set in `src/x_y.c:120` and board.dts:14-20,33 (Source:app/prj.conf:3)", ["src/x_y.c:120", "board.dts:14-20", "board.dts:33", "app/prj.conf:3"]),
    ("`lamp.c` line 12, lamp.c#L3-L5, lines 7-8 of lamp.h, Kconfig:9, a.c lines 1 and 3", ["lamp.c:12", "lamp.c:3-5", "lamp.h:7-8", "Kconfig:9", "a.c:1", "a.c:3"]),
    ("I would change main.c and app/boards/hull.dts.", []),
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
    ("fast mode p7, the datasheet p. 8", ["fast mode p7", "datasheet p8"]),
    ("The kelp-gauge is fine. See p. 7.", ["p7"]),
    ("the ledger raises it (finding:0a1b2c3d), see `finding:11223344`.", ["finding:0a1b2c3d", "finding:11223344"]),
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


def test_a_finding_is_cited_by_the_id_its_row_printed():
    r = record(entry("finding:0a1b2c3d", "llm-verified"))
    assert of("See finding:0a1b2c3d.", r).label == "llm-verified"
    assert of("Two sources disagree (finding:0a1b2c3e).", r).unprinted == ("finding:0a1b2c3e",)


def test_one_cite_not_printed_is_unverified_and_named():
    got = of(f"{PAD} and net:hull:OTHER", record(entry(PAD)))
    assert (got.label, got.unprinted) == (lb.UNVERIFIED, ("net:hull:OTHER",))
    assert "net:hull:OTHER" in lb.line(got) and PAD not in lb.line(got)


@pytest.mark.parametrize("cite", ["kelp-gauge p7", "KELP_GAUGE.pdf, p. 7", "Kelp Gauge p7", "kelp-gauge rev B page 7", "docs/kelp-gauge.pdf p.7",
                                  "/home/x/docs/kelp-gauge.pdf p7", "src:doc:kelp-gauge p7", "kelp-gauge datasheet (p7)", "page 7 of kelp-gauge",
                                  "kelp-gauge.pdf#page=7", f"{PAD} (p. 7)", "kelp p7", "the datasheet, p. 7", "p7", "fast mode p7",
                                  "PA13 additional function p7", "kelp-gauge fast mode p7"])
def test_another_spelling_of_the_same_page_is_the_same_cite(cite):
    assert cited(cite, record(entry(PAD))).label == "deterministic", lb.cites(cite)


@pytest.mark.parametrize("cite", ["kelp-gauge p8", "mast-gauge p7", "mast-kelp-gauge p7", "mast p8", "p8", "fast mode p8", "kelp-gauge-2 p7",
                                  "RM0394 p7", "schematic p7", "kelp-gauge errata p7", "mast datasheet p7", "kelp-gauge says so, but the note (p. 7) does not", "other/kelp-gauge.pdf p7", "kelp-gauge pp. 7-8"])
def test_another_page_or_document_is_not_the_same_cite(cite):
    got = cited(cite, record(entry(PAD)))
    assert got.label == lb.UNVERIFIED and got.unprinted


def test_a_revision_mark_may_be_left_out_but_two_that_differ_are_two_documents():
    printed = record(entry(PAD, cites=[{"src": "src:doc:hull-schematic-a", "page": 6}]),
                     entry(NET, "proposed", cites=[{"src": "src:doc:hull-schematic-b", "page": 6}]))
    assert cited("hull-schematic-a p6", printed).label == "deterministic"
    assert cited("Hull Schematic A p6", printed).label == "deterministic"
    assert cited("hull-schematic p6", printed).label == "proposed"         # it may be either: the weakest
    assert cited("hull-schematic-c p6", printed).label == lb.UNVERIFIED
    assert cited("RM0394 p2", record(entry(PAD, cites=[{"src": "src:doc:rm0394@3", "page": 2}]))).label == "deterministic"


def test_a_shortened_name_or_none_takes_the_weakest_document_it_fits():
    def sheet(doc, prov, page=7):
        return entry(f"part:hull:{doc}", prov, cites=[{"src": f"src:doc:{doc}", "page": page}])
    both = record(sheet("b.schematic", "llm-verified"), sheet("c.schematic", "deterministic"), sheet("x100@A", "proposed"))
    assert cited("B-side schematic p7", both).label == "llm-verified"
    assert cited("C schematic p7", both).label == "deterministic"
    assert cited("schematic p7", both).label == "llm-verified"
    assert cited("x100 datasheet p7", both).label == "proposed"
    for cite in ("p7", "fast mode p7"):             # three documents have a page 7: it names none
        assert cited(cite, both).label == lb.UNVERIFIED and cited(cite, record(sheet("x100@A", "llm-verified"))).label == "llm-verified"
    for cite in ("D schematic p7", "D-side schematic p7", "schematic p8", "x200 p7"):
        assert cited(cite, both).label == lb.UNVERIFIED, cite


def at(line, end=None, path="app/src/lamp.c"):
    return {"src": f"src:fw:{path}", "path": path, "line": line, **({"end": end} if end else {})}


def test_a_line_of_a_file_counts_as_the_row_that_cites_it():
    r = record(entry(PAD, "llm-verified", cites=[at(12)]), entry(NET, cites=[at(14, 20)]), entry(PART, "proposed", cites=[at(12, path="app/src/mast.c")]))
    for cite in ("app/src/lamp.c:12", "lamp.c:12", "./app/src/lamp.c:12", "/home/x/app/src/lamp.c:12", "lamp.c line 12"):
        assert cited(cite, r).label == "llm-verified", cite
    assert cited("lamp.c:15-18", r).label == "deterministic" and cited("lamp.c:12,14", r).label == "llm-verified"
    for cite in ("lamp.c:13", "lamp.c:12-14", "lamp.c:20-21", "other/lamp.c:12", "amp.c:12", "main.c:12", "lamp.c:12,99"):
        got = cited(f"{NET}, {cite}", r)
        assert got.label == lb.UNVERIFIED and cite.partition(":")[0] in lb.line(got), cite
    assert cited(f"{NET}; I would change main.c", r).label == "deterministic"


def test_every_member_of_a_list_or_a_range_must_have_been_printed():
    rows = [entry(f"part:hull:R{n}") for n in (1, 2, 11, 12, 13, 14)] + [entry("pin:g0:PA0"), entry("pin:g0:PA1", "llm-verified")]
    rows += [entry("use:app:pin:PB3#pull"), entry("use:app:pin:PB3#drive"), entry("node:app:/leds/lamp"), entry(PAD), entry("pad:hull:U1:3")]
    r = record(*rows, entry(NET, cites=[{"src": "src:doc:x100@A", "page": p} for p in (8, 9, 16)]))
    for cite in ("part:hull:R11..R14", "part:hull:R11-R14", "part:hull:R11…R14", "part:hull:R1/R2", "part:hull:R1,R2", "part:hull:R1/R11..R13", "node:app:/leds/lamp",
                 "use:app:pin:PB3#pull/drive", "pad:hull:U1:2/3", "x100@A p8-9,16"):
        assert cited(cite, r).label == "deterministic", (cite, cited(cite, r))
    assert cited("pin:g0:PA0/PA1", r).label == cited("pin:g0:PA0/1", r).label == "llm-verified"
    for cite, missing in (("part:hull:R11..R15", "part:hull:R15"), ("part:hull:R1/R3", "part:hull:R3"), ("pin:g0:PA0/PA1/PA2", "pin:g0:PA2"),
                          ("part:hull:R20..R22", "part:hull:R20..R22"), ("node:app:/leds/other", "node:app:/leds/other"), ("x100@A p8-9,17", "x100@A p17")):
        got = cited(cite, r)
        assert (got.label, got.unprinted) == (lb.UNVERIFIED, (missing,))


def answer(cites, text="", **more):
    return f"{text}\n```json\n" + json.dumps({"answer": "PE13", "cites": cites, **more}) + "\n```"


def test_an_answer_in_json_is_read_as_json():
    r = record(entry(PAD, says="pad 2 pin=pin:g0:PE13"), entry(NET, "llm-verified"))
    assert lb.cites(answer(["kelp-gauge p7", PAD], items=["14)", "p7"], mcu_pin="PE13", basis=f"read {NET}")) == ["kelp-gauge p7", PAD, NET]
    assert of(answer([PAD]), r).label == "deterministic" and of(answer([PAD], items=[NET]), r).label == "llm-verified"
    assert of(json.dumps({"answer": "PE13", "cites": [PAD]}), r).label == "deterministic"
    for entries in ([PAD, "read the init function"], [PAD, "main.c"], [PAD, "main.c:3"], [PAD, {"file": "main.c"}], [PAD, 3], [], None):
        got = of(answer(entries), r)
        assert got.label == lb.UNVERIFIED and (got.unprinted or got.notes), entries
    assert "read the init function" in lb.line(of(answer([PAD, "read the init function"]), r))
    assert of(answer([PAD], "I read main.c:3."), r).unprinted == ("main.c:3",)
    assert lb.cites('{"pad":"14)","mcu_pin":"PE13","at":"p7"}') == ["p7"]      # no answer, but still never across a quote


def test_an_answer_that_pairs_the_pads_of_an_uncrossed_part_itself_is_not_trusted():
    far = "pad:hull:U1:7"
    def stopped(net, *pads):
        r = record(entry(PAD), entry(NET), entry(far), entry("net:hull:LAMP_HV"), entry(PART), n=len(net))
        r["uncrossed"] = [{"part": PART, "side": [net, *pads]}]
        assert formats.errors("printed", r) == []
        return r
    both = [stopped(NET, PAD, "pad:hull:R3:1"), stopped("net:hull:LAMP_HV", far)]
    for message in (f"{NET} goes to net:hull:LAMP_HV", f"{PAD} pairs with {far}", f"{NET}, then {far}"):
        got = of(message, *both)
        assert got.label == "proposed" and got.notes == (f"the atlas holds no path through {PART}: the answer's own step",)
    for message in (NET, f"{PAD} on {NET} of {PART}"):
        assert of(message, *both).label == "deterministic"          # one side, and the part it stops at
    assert of(f"{NET} and {far}", both[0]).label == "deterministic"  # nothing says the far net ends at the part


def test_a_page_behind_several_rows_takes_the_weakest():
    assert of("kelp-gauge p7", record(entry(PAD)), record(entry(NET, "proposed"), n=2)).label == "proposed"
    assert of(PAD, record(entry(PAD)), record(entry(NET, "proposed"), n=2)).label == "deterministic"


def test_a_hop_counts_only_where_no_row_states_the_address():
    hop = record(entry(PAD, "proposed", how="hop", cites=()))
    assert of(PAD, hop).label == "proposed"
    assert of(PAD, hop, record(entry(PAD), n=2)).label == "deterministic"


def test_no_cite_no_record_or_a_lost_one_is_unverified_with_its_reason():
    r = record(entry(PAD))
    assert of("It is on LAMP_EN.", r) == lb.Label(lb.UNVERIFIED, (), (), ("the answer cites nothing",))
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
    assert got.stale == ("app/a.dts",)
    assert lb.line(got) == "atlas label: llm-unverified (the rows it cites: deterministic); stale: app/a.dts; a file changed under a cited row"
    assert of(PAD, old, record(entry(PAD), n=2)).stale == ()           # built and asked again
    assert "freshness not known for 1" in lb.line(of(PAD, record(entry(PAD, mark="unknown"))))


def test_the_line_is_one_line_however_much_is_missing():
    text = lb.line(of(" ".join(f"net:hull:N{i}" for i in range(40)), record(entry(PAD))))
    assert "\n" not in text and "and 36 more" in text and len(text) < 300


# ---- a stored transcript

ROW = f"{PAD} | pad 2 net={NET} | kelp-gauge p7; hull-schematic-a p6 | llm-verified | stale(app/a.dts)"
REPLY = f"{ROW}\nwalk signal: {PAD} > {NET}\nend: answered\n-- weakest: llm-verified | stale: app/a.dts | config - | image app"


FRESH = REPLY.replace("stale(app/a.dts)", "fresh")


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
        assert (got.label, got.stale, got.rows) == (lb.UNVERIFIED, ("app/a.dts",), "llm-verified")
    assert lb.transcript(call(FRESH) + [said(f"hull-schematic-a p6 and {NET}")]).label == "llm-verified"
    code = "guard:app:lamp_on>return | #0 if (x) return | app/src/lamp.c:31; app/src/lamp.c:33-35 | deterministic | fresh\n-- weakest: deterministic"
    assert lb.transcript(call(code) + [said("lamp.c:31 and lamp.c:34")]).label == "deterministic"
    assert lb.transcript(call(code) + [said("lamp.c:32")]).label == lb.UNVERIFIED
    assert lb.transcript(call(FRESH) + [said("nothing")], message=PAD).label == "llm-verified"


def test_only_the_last_turn_and_the_main_agents_message_count():
    prompt = ev("user", {"type": "text", "text": "and now?"})
    assert lb.transcript([said(PAD)]) is None
    assert lb.transcript(call(FRESH) + [said(PAD), prompt, said("hello")]) is None
    assert lb.transcript(call(FRESH) + [said(PAD), prompt, *call(FRESH, "t2"), said(PAD)]).label == "llm-verified"
    inner = call(FRESH, parent_tool_use_id="task") + [said("net:hull:INNER", parent_tool_use_id="task")]
    assert lb.transcript([said(PAD)] + inner).label == "llm-verified"
    note = ev("user", {"type": "text", "text": "<task-notification>done</task-notification>"})
    assert lb.transcript(inner + [said("waiting"), note, said(PAD)]).label == "llm-verified"
    done = json.dumps({"type": "result", "result": NET})
    assert lb.transcript(call(FRESH) + ["{broken", "3", said(PAD), done]).label == "llm-verified"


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
