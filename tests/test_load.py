import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agenteval.lumen import make
from embarch_atlas import fresh, load, query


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
    load._NOTED.clear()
    return {"fw": fw, "ad": ad, "at": ad / "atlases" / built["atlas"]}


def bench_build(fw: Path, name: str = "build-lumen", define: str = "500", sysbuild: bool = True,
                finished: float | None = None, record: bool = True) -> Path:
    bdir = fw / name
    z = bdir / "app" if sysbuild else bdir
    (z / "zephyr").mkdir(parents=True, exist_ok=True)
    (z / "zephyr" / "zephyr.dts").write_text(f"/ {{ blink = <{define}>; }};\n")
    (z / "zephyr" / ".config").write_text(f"CONFIG_LUMEN_BLINK_PERIOD_MS={define}\n")
    (z / "zephyr" / "zephyr.dts.d").write_text(f"zephyr.dts: {fw}/boards/lumen/lumen.dts {fw}/app/boards/lumen.overlay\n")
    (z / "compile_commands.json").write_text(json.dumps([{"directory": str(z), "file": str(fw / "app/src/main.c")}]))
    (z / "build_info.yml").write_text(
        "cmake:\n  application:\n    source-dir: '" + str(fw / "app") + "'\n  board:\n    name: lumen\n    qualifiers: lmc5240\n"
        "    revision: A\n  devicetree:\n    files:\n      - '" + str(fw / "boards/lumen/lumen.dts") + "'\n    user-files:\n"
        "      - '" + str(fw / "app/boards/lumen.overlay") + "'\n  kconfig:\n    files:\n      - '" + str(fw / "boards/lumen/lumen_defconfig")
        + "'\n      - '" + str(fw / "app/prj.conf") + "'\n"
        f"west:\n  command: 'west build --sysbuild -b lumen@A/lmc5240 app -- -DLUMEN_RAMP={define}'\n")
    if sysbuild:
        (bdir / "domains.yaml").write_text("default: app\n")
    if record:
        (bdir / "embarch-build.json").write_text(json.dumps({"success": True, "memory": [],
                                                             "finished_at": int(finished or time.time() + 5)}))
    return bdir


class Extract:
    def __init__(self, at: Path, delay: int = 6000, fail: bool = False):
        self.calls, self.at, self.delay, self.fail = 0, at, delay, fail

    def __call__(self, ad, bdir):
        self.calls += 1
        if self.fail:
            raise RuntimeError("the workspace's Zephyr is not the build's")
        dt = json.loads((self.at / "dt.json").read_text())
        node = next(n for n in dt["nodes"].values() if "sns_switch" in n["labels"])
        node["props"]["startup-delay-us"]["val"] = self.delay
        return dt, json.loads((self.at / "kconfig.json").read_text()), []


def test_loading_twice_does_one_load_and_records_each_stage(lumen):
    b = bench_build(lumen["fw"])
    ex = Extract(lumen["at"])
    r1 = load.load(lumen["ad"], b, lumen["fw"], lumen["at"], extract=ex)
    r2 = load.load(lumen["ad"], b, lumen["fw"], lumen["at"], extract=ex)
    assert r1["state"] == "loaded" and r2["state"] == "loaded already" and ex.calls == 1
    loaded = json.loads((Path(r1["dir"]) / "loaded.json").read_text())
    assert set(loaded["stages"]) == {"devicetree and configuration", "ledger"}
    assert (Path(r1["dir"]) / "used-fw.jsonl.gz").is_file() and (Path(r1["dir"]) / "build" / ".config").is_file()


def test_two_variants_that_differ_by_one_define_are_two_image_configurations(lumen):
    a = bench_build(lumen["fw"], "build-a", define="500")
    b = bench_build(lumen["fw"], "build-b", define="900")
    ia = load.identity(a, lumen["fw"])
    ib = load.identity(b, lumen["fw"])
    assert ia["defines"]["LUMEN_RAMP"] == "500" and ia["sysbuild"] and ia["image"] == "app" and ia["revision"] == "A"
    assert load.ic_key(ia) != load.ic_key(ib)
    assert ia["fragments"] == ["boards/lumen/lumen_defconfig", "app/prj.conf"]


def test_a_failing_load_is_not_retried_until_its_fingerprint_changes(lumen):
    b = bench_build(lumen["fw"])
    bad = Extract(lumen["at"], fail=True)
    assert load.load(lumen["ad"], b, lumen["fw"], lumen["at"], extract=bad)["state"] == "failed"
    assert load.load(lumen["ad"], b, lumen["fw"], lumen["at"], extract=bad)["state"] == "failed before"
    assert bad.calls == 1
    (b / "app" / "zephyr" / ".config").write_text("CONFIG_LUMEN_BLINK_PERIOD_MS=501\n")
    good = Extract(lumen["at"])
    assert load.load(lumen["ad"], b, lumen["fw"], lumen["at"], extract=good)["state"] == "loaded"


def test_twenty_lookups_at_once_start_one_load(lumen):
    bench_build(lumen["fw"])
    spawned = []
    lock = threading.Lock()

    def spawn(ad, d, fw):
        with lock:
            spawned.append(d)
    ts = [threading.Thread(target=load.pull, args=(lumen["ad"], lumen["at"], lumen["fw"], spawn)) for _ in range(20)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(spawned) == 1


def test_a_folder_whose_marker_is_older_than_its_devicetree_is_refused(lumen):
    b = bench_build(lumen["fw"], finished=time.time() - 3600)
    with pytest.raises(load.Refused, match="newer than the build's finish marker"):
        load.load(lumen["ad"], b, lumen["fw"], lumen["at"], extract=Extract(lumen["at"]))


def test_hand_builds_and_scratch_clones_are_refused_and_noted_once(lumen):
    hand = bench_build(lumen["fw"], "build-hand", record=False)
    with pytest.raises(load.Refused, match="not built by the EmbArch build tool"):
        load.load(lumen["ad"], hand, lumen["fw"], lumen["at"], extract=Extract(lumen["at"]))
    first = load.pull(lumen["ad"], lumen["at"], lumen["fw"], lambda *a: None)
    again = load.pull(lumen["ad"], lumen["at"], lumen["fw"], lambda *a: None)
    assert any("build-hand was not built by the EmbArch build tool" in n for n in first) and not any("build-hand" in n for n in again)
    scratch = bench_build(lumen["fw"] / ".embarch-build-each" / "x", "build-debug")
    with pytest.raises(load.Refused, match="scratch clone"):
        load.load(lumen["ad"], scratch, lumen["fw"], lumen["at"], extract=Extract(lumen["at"]))


def test_another_variant_never_answers_under_the_products_label(lumen):
    a = bench_build(lumen["fw"], "build-a", define="500")
    b = bench_build(lumen["fw"], "build-b", define="900")
    stamp = json.loads((lumen["at"] / "atlas.json").read_text())
    stamp["build"]["identity"] = load.identity(a, lumen["fw"])
    (lumen["at"] / "atlas.json").write_text(json.dumps(stamp))
    rb = load.load(lumen["ad"], b, lumen["fw"], lumen["at"], extract=Extract(lumen["at"], delay=7000))
    assert rb["product"] is False and load.product_layer(lumen["ad"], lumen["at"], lumen["fw"]) is None
    assert "6000" not in query.dt_node(query.Atlas(lumen["ad"], lumen["at"].name), "sns_switch")
    ra = load.load(lumen["ad"], a, lumen["fw"], lumen["at"], extract=Extract(lumen["at"], delay=6000))
    assert ra["product"] is True and load.product_layer(lumen["ad"], lumen["at"], lumen["fw"]) == Path(ra["dir"])


def test_the_product_build_answers_the_lookups_once_loaded(lumen):
    ov = lumen["fw"] / "app" / "boards" / "lumen.overlay"
    ov.write_text(ov.read_text().replace("startup-delay-us = <2000>", "startup-delay-us = <6000>"))
    before = query.dt_node(query.Atlas(lumen["ad"], lumen["at"].name), "sns_switch")
    assert "[stale (app/boards/lumen.overlay)]" in before
    a = bench_build(lumen["fw"], "build-a")
    stamp = json.loads((lumen["at"] / "atlas.json").read_text())
    stamp["build"]["identity"] = load.identity(a, lumen["fw"])
    (lumen["at"] / "atlas.json").write_text(json.dumps(stamp))
    load.load(lumen["ad"], a, lumen["fw"], lumen["at"], extract=Extract(lumen["at"], delay=6000))
    fresh._CACHE.clear()
    after = query.dt_node(query.Atlas(lumen["ad"], lumen["at"].name), "sns_switch")
    assert "startup-delay-us = 6000" in after and "bench build" in after.splitlines()[0]
    assert "stale (app/boards/lumen.overlay)" not in after


def test_the_cli_refuses_a_hand_build_with_the_reason(lumen, capsys):
    from embarch_atlas import cli
    hand = bench_build(lumen["fw"], "build-hand", record=False)
    rc = cli.main(["--atlas-dir", str(lumen["ad"]), "load", "--build-dir", str(hand)])
    assert rc == 2 and "bench builds only" in capsys.readouterr().out
