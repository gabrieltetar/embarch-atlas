from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import tern_fixture as T
from embarch_atlas import platformlock as PL

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "platform.schema.json").read_text())
WS = {"manifest.path": "tern-fw", "manifest.file": "west.yml"}


@pytest.fixture(scope="module")
def tern(tmp_path_factory) -> T.Tern:
    return T.make(tmp_path_factory.mktemp("tern"))


def clones(t: T.Tern) -> dict[str, Path]:
    return {"zephyr": t.zephyr, "hal_tern": t.hal, "cmsis_6": t.cmsis, "tern-proto": t.proto}


def lock(t: T.Tern, commit: str) -> dict:
    return PL.lock_at(t.fw, commit, t.top, clones(t), WS)


def project(name: str, path: str, url: str, revision: str, sha: str, resolved: str, origin: str, patches=()) -> dict:
    return {"name": name, "path": path, "url": url, "revision": revision, "sha": sha, "resolved": resolved,
            "status": "pinned", "from": origin, "groups": [], "patches": list(patches)}


def hand_written(t: T.Tern, i: int) -> dict:
    up = "https://example.invalid/zephyrproject-rtos"
    tag = T.TAGS[i]
    hal = t.hal_shas[0] if i < 2 else t.hal_shas[1]
    patches = []
    if i:
        patches = [{"index": 0, "path": "zephyr/local/adc-settle.patch",
                    "file": "zephyr/patches/zephyr/local/adc-settle.patch", "module": "zephyr",
                    "listed_sha256": T.west_sha256(T.ADC_SETTLE), "sha256": T.west_sha256(T.ADC_SETTLE),
                    "class": "local", "apply": {"command": "git apply", "options": []},
                    "merge_status": False, "upstreamable": True}]
    return {
        "version": 1,
        "basis": {"kind": "commit", "repo": "tern-fw", "commit": t.fw_commits[i], "file": "west.yml",
                  "patches_file": "zephyr/patches.yml" if i else None},
        "problems": [],
        "projects": [
            project("cmsis_6", "modules/lib/cmsis_6", f"{up}/cmsis_6", t.cmsis_sha, t.cmsis_sha, "sha", "import:zephyr"),
            project("hal_tern", "modules/hal/tern", f"{up}/hal_tern", hal, hal, "sha", "import:zephyr"),
            project("tern-proto", "tern-proto", "https://example.invalid/tern/tern-proto", t.proto_sha, t.proto_sha, "sha", "manifest"),
            project("zephyr", "zephyr", f"{up}/zephyr", tag, t.tags[tag], "tag", "manifest", patches),
        ],
    }


@pytest.mark.parametrize("i", [0, 1, 2])
def test_each_commit_locks_to_the_hand_written_lock(tern, i):
    got = lock(tern, tern.fw_commits[i])
    assert got == hand_written(tern, i)
    jsonschema.validate(got, SCHEMA)


def test_a_lock_is_the_same_bytes_on_a_second_run_and_a_second_machine(tern, tmp_path):
    other = T.make(tmp_path / "again")
    for i, c in enumerate(tern.fw_commits):
        first = PL.dumps(lock(tern, c))
        assert first == PL.dumps(lock(tern, c))
        assert other.fw_commits[i] == c
        assert first == PL.dumps(lock(other, c))
    assert PL.lock_key(lock(tern, tern.fw_commits[0])) == PL.lock_key(lock(other, other.fw_commits[0]))
    keys = {PL.lock_key(lock(tern, c)) for c in tern.fw_commits}
    assert len(keys) == 3


def test_a_patch_whose_hash_does_not_match_is_named(tern):
    got = lock(tern, tern.bad_hash)
    bad = [p for p in got["problems"] if p["kind"] == "patch-hash"]
    assert bad == [{"kind": "patch-hash", "patch": "zephyr/local/adc-settle.patch", "listed": "0" * 64,
                    "file_sha256": T.west_sha256(T.ADC_SETTLE)}]
    z = next(p for p in got["projects"] if p["name"] == "zephyr")
    assert z["patches"][0]["sha256"] != z["patches"][0]["listed_sha256"]


def test_a_manifest_outside_the_firmware_repo_has_basis_none(tern):
    got = PL.lock_at(tern.fw, tern.fw_commits[0], tern.top, clones(tern), {"manifest.path": "elsewhere"})
    assert got["basis"]["kind"] == "none" and got["projects"] == []
    assert PL.lock_key(got) is None
    jsonschema.validate(got, SCHEMA)


def test_import_filters_prefixes_and_group_filter():
    sub = ("manifest:\n  group-filter: [-optional]\n  projects:\n    - name: a\n    - name: b\n      groups: [optional]\n"
           "    - name: c\n      path: libs/c\n")
    top = ("manifest:\n  remotes:\n    - name: r\n      url-base: https://example.invalid/r\n  defaults:\n    remote: r\n"
           "  projects:\n    - name: host\n      revision: v1\n      import:\n        name-blocklist: [c]\n        path-prefix: deps\n")
    problems: list[dict] = []
    projects, gfilter, _ = PL.resolve_manifest(top, lambda project, rev, f: sub if project == "host" else None, problems)
    names = {p["name"]: p for p in projects}
    assert set(names) == {"host", "a", "b"} and problems == []
    assert names["a"]["path"] == "deps/a" and names["a"]["revision"] == PL.DEFAULT_REVISION
    assert not PL.active(names["b"]["groups"], gfilter) and PL.active(names["a"]["groups"], gfilter)
    assert names["host"]["url"] == "https://example.invalid/r/host"


def test_apply_commands_and_classes():
    assert PL.apply_spec("git apply -p2 --whitespace=fix") == {"command": "git apply", "options": ["-p2", "--whitespace=fix"]}
    assert PL.apply_spec("git am") == {"command": "git am", "options": []}
    assert PL.apply_spec("patch -p1")["unknown"] is True
    assert PL.patch_class({"path": "zephyr/upstream/x.patch"}) == "backport"
    assert PL.patch_class({"path": "zephyr/local/x.patch", "merge-status": True}) == "backport"
    assert PL.patch_class({"path": "zephyr/local/x.patch"}) == "local"
    assert PL.west_sha256(b"a\r\nb\r") == PL.west_sha256(b"a\nb\n")
