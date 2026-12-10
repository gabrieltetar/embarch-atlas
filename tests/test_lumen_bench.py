import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agenteval import arms, runner
from agenteval import sandbox as SB
from agenteval.lumen import make
from embarch_atlas import fresh, load, query


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return make.build(tmp_path_factory.mktemp("lumen") / "root", pdfs=False)


@pytest.fixture()
def edited(built, tmp_path, monkeypatch):
    root = tmp_path / "copy"
    shutil.copytree(built["root"], root, symlinks=True)
    for p in (root / "ws/lumen-fw/embarch/atlas/atlas.toml", root / "bench/build/build_info.yml",
              root / "bench/build/build.ninja", root / "bench/build/compile_commands.json",
              root / "bench/build/zephyr/zephyr.dts.d", root / "bench/build/zephyr/kconfig/sources.txt"):
        p.write_text(p.read_text().replace(str(built["root"]), str(root)))
    fw = root / "ws" / "lumen-fw"
    for rel in (make.OVERLAY_FILE, make.PRJ_FILE):
        shutil.copyfile(root / "dirty" / rel, fw / rel)
    SB.place_bench(root / "bench" / "build", fw / SB.BENCH_AS)
    monkeypatch.setenv("EMBARCH_ATLAS_FW", str(fw))
    fresh._CACHE.clear()
    load._NOTED.clear()
    return {"root": root, "fw": fw, "ad": fw / "embarch" / "atlas", "atlas": built["atlas"]}


def ask(e, tool, *args):
    return getattr(query, tool)(query.Atlas(e["ad"], e["atlas"]), *args)


def test_the_bench_build_of_the_edited_tree_loads_as_the_product_with_no_extractor(edited):
    r = load.load(edited["ad"], edited["fw"] / SB.BENCH_AS, edited["fw"])
    assert r["state"] == "loaded" and r["product"] is True, r
    out = ask(edited, "dt_node", "sns_switch")
    assert out.startswith(f"src: atlas {edited['atlas']} + bench build of the working tree")
    line = next(ln for ln in out.splitlines() if "startup-delay-us" in ln)
    assert "6000" in line and f"[edited: 2000 in the pinned build {edited['atlas']}; this edit is not committed]" in line
    assert "[stale" not in out and "3 fresh, 0 stale" in out
    assert "edited" not in next(ln for ln in out.splitlines() if "regulator-name" in ln)
    cfg = ask(edited, "config", "LUMEN_BLINK_PERIOD_MS")
    assert "CONFIG_LUMEN_BLINK_PERIOD_MS=250" in cfg and "[edited: CONFIG_LUMEN_BLINK_PERIOD_MS=500 in the pinned build" in cfg
    assert "edited" not in ask(edited, "config", "LUMEN_LOW_BATT_MV")


def test_a_pinned_lookup_names_the_loaded_build_that_holds_the_edits(edited):
    load.load(edited["ad"], edited["fw"] / SB.BENCH_AS, edited["fw"])
    out = ask(edited, "find_fact", "LSW801 turn-on")
    assert "freshness: changed since the pinned build" in out and "sns_switch startup-delay-us" in out
    assert "bench build of the working tree (ic-" in out and "dt_node and config answer from it" in out


def test_without_the_load_the_edit_reads_stale(edited):
    out = ask(edited, "dt_node", "sns_switch")
    assert "[stale (app/boards/lumen.overlay)]" in next(ln for ln in out.splitlines() if "startup-delay-us" in ln)


def test_the_template_places_the_bench_build_after_every_file_it_read(tmp_path, built):
    p = SB.project_from_atlas(built["atlas_dir"], built["atlas"])
    tpl = SB.build_template(p, tmp_path / "tpl", built["dirty"], built["bench"])
    repo = tpl / "repo"
    fin = json.loads((repo / SB.BENCH_AS / SB.BENCH_RECORD).read_text())["finished_at"]
    newest = max(f.stat().st_mtime for f in repo.rglob("*") if f.is_file() and ".git" not in f.parts)
    assert fin > newest
    st = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout
    assert " M app/boards/lumen.overlay" in st and "?? build/" in st
    stamp = json.loads((tpl / "template.json").read_text())
    assert stamp["bench"] == SB.dirty_key(built["bench"])
    again = SB.build_template(p, tmp_path / "tpl", built["dirty"], None)
    assert not (again / "repo" / SB.BENCH_AS).exists()


def test_only_the_new_atlas_arm_loads_the_bench_build():
    assert arms.ARMS["D"].preload and not arms.ARMS["B"].preload and not arms.ARMS["A"].preload


def test_the_config_takes_a_bench_folder_and_refuses_one_with_no_record(tmp_path, built):
    base = (f'[eval]\ngolden = "{built["golden_dirty"]}"\nresults = "{tmp_path}/r"\n[project]\n'
            f'atlas_dir = "{built["atlas_dir"]}"\natlas = "{built["atlas"]}"\npython = "{sys.executable}"\n'
            f'atlas_src = "{tmp_path}"\nskill = "{tmp_path}/s.md"\n')
    good = tmp_path / "good.toml"
    good.write_text(base + f'bench = "{built["bench"]}"\n')
    assert runner.load_config(good).bench == built["bench"]
    bad = tmp_path / "bad.toml"
    bad.write_text(base + f'bench = "{tmp_path}"\n')
    with pytest.raises(runner.EvalError):
        runner.load_config(bad)


def test_vs_pinned_compares_the_bench_build_with_the_pinned_one(edited):
    load.load(edited["ad"], edited["fw"] / SB.BENCH_AS, edited["fw"])
    out = getattr(query, "dt_node")(query.Atlas(edited["ad"], edited["atlas"]), "sns_switch", vs="pinned")
    assert "startup-delay-us" in out and "2000" in out and "6000" in out


def test_a_walk_beside_a_bench_build_answer_marks_the_pinned_values_the_edit_staled(edited):
    load.load(edited["ad"], edited["fw"] / SB.BENCH_AS, edited["fw"])
    cfg = ask(edited, "config", "LUMEN_BLINK_PERIOD_MS")
    walk = cfg.split("\nwalk config from cfg:LUMEN_BLINK_PERIOD_MS:\n", 1)[1]
    assert "= 500 (fw:app/prj.conf:10)  [stale (app/prj.conf)]" in walk and "pinned build" in walk
    assert "CONFIG_LUMEN_BLINK_PERIOD_MS=250" in cfg.split("\nwalk ")[0]
    low = ask(edited, "config", "LUMEN_LOW_BATT_MV")
    assert "[stale" not in low
