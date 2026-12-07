from __future__ import annotations

import shutil

import jsonschema

from embarch_atlas import join
from embarch_atlas.common import read_json, write_json
from test_configs import REPO
from test_configviol import PAD_KEY, pad
from test_eerules import NL, edit, project

QUIET = dict(log=lambda *a: None)


def test_a_second_atlas_lists_what_moved_since_its_base(tmp_path):
    ad, first = project(tmp_path)
    join.run(ad, first, **QUIET)
    second = first.parent / "pl1@b1b2c3d4e5f6"
    shutil.copytree(first, second)
    stamp = read_json(second / "atlas.json")
    write_json(second / "atlas.json", {**stamp, "id": second.name, "created": "2026-12-06T12:00:00Z", "commit": "b1b2c3d4e5f6" + "0" * 28})
    edit(ad, NL, pad)
    join.run(ad, second, base=first.name, **QUIET)
    ch = read_json(second / "changes.json")
    assert not list(jsonschema.Draft202012Validator(read_json(REPO / "schemas" / "changes.schema.json")).iter_errors(ch))
    moved = {m["key"]: m for m in ch["violations"]}
    assert (moved[PAD_KEY]["was"], moved[PAD_KEY]["now"], moved[PAD_KEY]["severity_now"]) == (None, "open", "info")
    v = read_json(second / "violations.json")
    row = next(x for x in v["violations"] if x["key"] == PAD_KEY)
    assert row["new"] is True and v["counts"]["new"] >= 1 and v["base"]["atlas"] == first.name
    assert all(not x["new"] for x in v["violations"] if x["key"] != PAD_KEY and x["key"] in
               {y["key"] for y in read_json(first / "violations.json")["violations"]})
