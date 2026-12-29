"""`serve --data`: the reply as an object, the text printed from it, and an edge for every step a walk prints."""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture as fx
import serve_calls as sc
import serve_golden as sg
import serve_samples as ss
from embarch_atlas.factstore import vocab
from embarch_atlas.serve import answer, lookups, server, tools, walks
from test_serve_golden import AFTER
from test_serve_walks import CLAIMS, supply

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "factstore" / "reply.schema.json").read_text())
VALID = jsonschema.Draft202012Validator(SCHEMA)
STORES = sg.stores()
NAMES = [name for name, _, _ in STORES]


def asked(s: server.Server, tool: str, args: dict) -> dict:
    return server.handle(s, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})["result"]


def sample_rows() -> list[dict]:
    return json.loads(ss.SAMPLES.read_text())


@pytest.mark.parametrize("x", sample_rows(), ids=lambda x: x["name"])
def test_a_sample_fits_the_schema_and_its_text_is_printed_from_it(x):
    VALID.validate(x["data"])
    assert answer.text(x["data"], "no record") == x["text"]


def test_the_samples_are_what_the_server_sends(tmp_path):
    assert ss.samples(tmp_path) == sample_rows()


@pytest.mark.parametrize("name, facts, calls", STORES, ids=NAMES)
def test_the_text_printed_from_the_object_is_the_agents_reply(tmp_path, name, facts, calls):
    where = sc.make(tmp_path, facts)
    agent, tab = sc.t6(*where), sc.t6(*where, data=True)
    for (tool, args), golden in zip(calls, AFTER[name], strict=True):
        plain, both = asked(agent, tool, args), asked(tab, tool, args)
        assert set(plain) == {"content", "isError"} and sc.RECORD.sub("pr-0", plain["content"][0]["text"]) == golden["reply"]
        if plain["isError"]:
            assert both == plain
            continue
        reply = json.loads(json.dumps(both["structuredContent"]))
        VALID.validate(reply)
        assert answer.text(reply, "pr-0") == golden["reply"]
        assert both["content"][0]["text"] == answer.text(reply, "no record")


def test_the_tab_and_the_agent_are_given_the_same_tools(tmp_path):
    where = sc.make(tmp_path)
    lists = [server.handle(sc.t6(*where, data=x), {"id": 1, "method": "tools/list"}) for x in (False, True)]
    assert lists[0] == lists[1] and lists[0]["result"]["tools"] == tools.DEFINITIONS


def test_a_reply_as_data_leaves_no_record_and_its_miss_is_the_tabs(tmp_path):
    repo, stores = sc.make(tmp_path)
    for tool, args in sc.CALLS:
        out = asked(sc.t6(repo, stores, data=True), tool, args)
        assert out["isError"] or out["content"][0]["text"].endswith(" | no record")
    assert not (stores.parent / "session").exists() and not (stores / server.MISS_LOG).exists()
    assert "QQ_NO_SUCH" in (stores / f"tab-{server.MISS_LOG}").read_text()
    asked(sc.t6(repo, stores), "about", {"thing": "QQ_NO_SUCH"})
    assert "QQ_NO_SUCH" in (stores / server.MISS_LOG).read_text() and (stores.parent / "session").is_dir()


def reached(w: dict, start: set[str]) -> set[str]:
    out, grown = set(start), True
    while grown:
        more = {x for a, _, b in w["edges"] if a in out or b in out for x in (a, b)} - out
        out, grown = out | more, bool(more)
    return out


@pytest.mark.parametrize("name, facts", [*[(n, f) for n, f, _ in STORES], ("supply", supply(CLAIMS))], ids=[*NAMES, "supply"])
def test_every_step_and_hop_a_walk_prints_has_an_edge_and_every_edge_is_a_claim(tmp_path, name, facts):
    ix = sc.t6(*sc.make(tmp_path, facts)).view()[1]
    claims = {(c.subject, c.predicate, c.object) for f in ix.state.facts for c in vocab.claims(f)}
    seen = set()
    for f in ix.state.facts:
        for more in ({}, *({"via": v} for v in walks.WALK_NAMES), {"image": "img:app"}, {"via": "signal", "image": "img:app"}):
            for w in ({**x.data(), "edges": x.drawn()} for x in lookups.about(ix, f["a"], **more).walks):
                where = (f["a"], more, w)
                seen.add(w["name"])
                assert {vocab.inverses().get(x, x) for x in w["steps"]} <= {e[1] for e in w["edges"]}, where
                assert all(tuple(e) in claims or e[1] in (walks.RESTS_ON, walks.NAMES) or e[1] == "mates" and tuple(e[::-1]) in claims for e in w["edges"]), where
                assert set(w["path"]) <= reached(w, {f["a"], *w["path"][:1]}), where
    assert seen >= {"signal", "power", "clock", "irq", "bus", "applies", "relations"}


def test_a_crowded_net_sends_the_edges_of_what_it_prints_only(tmp_path):
    crowd = [f for n in range(200) for f in (
        fx.fact(f"part:hull:TP{n}", {"ref": f"TP{n}", "fitted": True}, [fx.page("hull-schematic-a", 5)]),
        fx.fact(f"pad:hull:TP{n}:1", {"part": f"part:hull:TP{n}", "number": "1", "name": None, "net": "net:hull:N$4"}, [fx.page("hull-schematic-a", 5)]))]
    [w] = sc.t6(*sc.make(tmp_path, crowd), data=True).ask("net", {"net": "N$4"})[1]["walks"]
    assert w["past"] > 180 and len(w["edges"]) < 40
