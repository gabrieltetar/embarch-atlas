"""project: `init` writes atlas.toml once; `status` finds current and stale atlases."""
from __future__ import annotations

import os
import re
import subprocess
import tomllib
from pathlib import Path

import pymupdf
import pytest

from embarch_atlas import cli, common, project

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def make_fw(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / ".west").mkdir(parents=True)
    fw = ws / "fw"
    (fw / "apps" / "demo").mkdir(parents=True)
    (fw / "apps" / "demo" / "prj.conf").write_text("CONFIG_GPIO=y\n")
    (fw / "boards" / "acme" / "demo_board").mkdir(parents=True)
    (fw / "boards" / "acme" / "demo_board" / "board.yml").write_text("board:\n  name: demo_board\n")
    hw = fw / "embarch" / "hardware"
    hw.mkdir(parents=True)
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Sheet 1 of 1")
    doc.set_metadata({"creator": "Altium Designer"})
    doc.save(hw / "main-board.pdf")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "A datasheet")
    doc.set_metadata({"creator": "Word"})
    doc.save(hw / "part.pdf")
    git(fw, "init", "-q")
    git(fw, "add", ".")
    git(fw, "commit", "-q", "-m", "one")
    return fw


def test_load_config_missing(tmp_path):
    with pytest.raises(FileNotFoundError, match="init"):
        project.load_config(tmp_path)


def test_find_west_topdir(tmp_path):
    (tmp_path / "a" / ".west").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    assert project.find_west_topdir(tmp_path / "a" / "b" / "c") == (tmp_path / "a").resolve()
    assert project.find_west_topdir(tmp_path / "a" / "b" / "c" / ".." / "..") == (tmp_path / "a").resolve()


def test_init_writes_once(tmp_path, capsys):
    fw = make_fw(tmp_path)
    assert cli.main(["init", str(fw)]) == 0
    path = fw / "embarch" / "atlas" / "atlas.toml"
    text = path.read_text()
    cfg = tomllib.loads(text)
    assert cfg["project"]["fw"] == str(fw.resolve())
    assert cfg["project"]["west_topdir"] == str((tmp_path / "ws").resolve())
    assert cfg["project"]["sources"] == "embarch/hardware"
    assert "boards" not in cfg and "targets" not in cfg  # left as commented examples
    assert "# [[boards]]" in text and "# [[targets]]" in text
    assert "Schematic PDFs found in sources: main-board.pdf" in text  # only the EDA-made PDF
    assert "apps/demo" in text and "demo_board" in text
    assert project.load_config(path.parent) == cfg
    path.write_text(text + "\n# engineer edit\n")
    assert cli.main(["init", str(fw)]) == 0
    assert path.read_text().endswith("# engineer edit\n")  # never overwritten
    assert "left untouched" in capsys.readouterr().out


def test_init_without_west(tmp_path):
    fw = tmp_path / "lonely"
    fw.mkdir()
    path, written = project.init(fw)
    assert written
    cfg = project.load_config(path.parent)
    assert "west_topdir" not in cfg["project"]
    assert "does not exist yet" in path.read_text()


def stamp(adir: Path, name: str, **kw) -> None:
    common.write_json(adir / "atlases" / name / "atlas.json", {"board": "demo_board", "dirty": False, **kw})


def test_status_current_and_stale(tmp_path, capsys):
    fw = make_fw(tmp_path)
    project.init(fw)
    adir = fw / "embarch" / "atlas"
    cfg_text = (adir / "atlas.toml").read_text() + '\n[[boards]]\nlabel = "M"\npdf = "main-board.pdf"\n'
    (adir / "atlas.toml").write_text(cfg_text)
    head = git(fw, "rev-parse", "HEAD")
    man = adir / "inventory" / "manifest.json"
    common.write_json(man, {"documents": []})
    msha = common.sources_fingerprint(man)
    pdf_sha = common.sha256_file(fw / "embarch" / "hardware" / "main-board.pdf")
    stamp(adir, f"core@{head[:12]}", commit=head, sources=msha, schematics={"M": pdf_sha})
    stamp(adir, "core@000000000000", commit="0" * 40, sources=msha, schematics={"M": pdf_sha})
    st = project.status(adir)
    rows = {r["atlas"]: r for r in st["atlases"]}
    assert rows[f"core@{head[:12]}"]["matches_head"] and rows[f"core@{head[:12]}"]["stale"] == []
    assert rows["core@000000000000"]["stale"] == ["commit differs from HEAD"]
    cur = common.read_json(adir / "current.json")
    assert cur == {"commit": head, "matches": [{"atlas": f"core@{head[:12]}", "board": "demo_board", "stale": []}]}
    # a changed manifest and a changed board PDF make the HEAD atlas stale too
    common.write_json(man, {"documents": [{"file": "x"}]})
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Sheet 1 of 1, rev B")
    doc.save(fw / "embarch" / "hardware" / "main-board.pdf")
    st = project.status(adir)
    rows = {r["atlas"]: r for r in st["atlases"]}
    assert rows[f"core@{head[:12]}"]["stale"] == ["inventory/manifest.json changed", "board M PDF changed"]
    assert cli.main(["--atlas-dir", str(adir), "status"]) == 0
    out = capsys.readouterr().out
    assert "current" in out and "stale: commit differs from HEAD" in out and "working tree dirty" in out


def test_an_atlas_joined_again_after_a_document_change_is_fresh(tmp_path):
    fw = make_fw(tmp_path)
    project.init(fw)
    adir = fw / "embarch" / "atlas"
    (adir / "atlas.toml").write_text((adir / "atlas.toml").read_text()
                                     + '\n[[boards]]\nlabel = "M"\npdf = "main-board.pdf"\n')
    head = git(fw, "rev-parse", "HEAD")
    man = adir / "inventory" / "manifest.json"
    common.write_json(man, {"documents": [{"file": "part.pdf", "sha256": "11"}]})
    old = common.sources_fingerprint(man)
    pdf_sha = common.sha256_file(fw / "embarch" / "hardware" / "main-board.pdf")
    name = f"core@{head[:12]}"
    stamp(adir, name, commit=head, sources=old, schematics={"M": "0" * 64})
    common.write_json(man, {"documents": [{"file": "part.pdf", "sha256": "22"}]})
    rows = {r["atlas"]: r for r in project.status(adir)["atlases"]}
    assert rows[name]["stale"] == ["inventory/manifest.json changed", "board M PDF changed"]
    # join recorded what it read (inputs.json): the build's stamp is never edited, the atlas is fresh
    common.write_json(adir / "atlases" / name / "inputs.json",
                      {"sources": common.sources_fingerprint(man), "schematics": {"M": pdf_sha}})
    rows = {r["atlas"]: r for r in project.status(adir)["atlases"]}
    assert rows[name]["stale"] == []
    assert common.read_json(adir / "atlases" / name / "atlas.json")["sources"] == old


def test_status_empty(tmp_path, capsys):
    fw = make_fw(tmp_path)
    project.init(fw)
    adir = fw / "embarch" / "atlas"
    assert cli.main(["--atlas-dir", str(adir), "status"]) == 0
    assert "no atlases yet" in capsys.readouterr().out
    assert common.read_json(adir / "current.json")["matches"] == []


def test_wire_session_map_is_idempotent_and_git_excluded(tmp_path):
    import subprocess
    from embarch_atlas import project
    fw = tmp_path / "fw"
    fw.mkdir()
    subprocess.run(["git", "init", "-q", str(fw)], check=True)
    first = project.wire_session_map(fw)
    assert len(first) == 2
    text = (fw / "CLAUDE.local.md").read_text()
    assert project.IMPORT_LINE in text
    assert "CLAUDE.local.md" in (fw / ".git" / "info" / "exclude").read_text()
    assert project.wire_session_map(fw) == []
    out = subprocess.run(["git", "-C", str(fw), "status", "--porcelain"], capture_output=True, text=True).stdout
    assert out == ""


def test_wire_mcp_merges_and_excludes(tmp_path):
    import json
    import subprocess
    from embarch_atlas import project
    fw = tmp_path / "fw"
    fw.mkdir()
    subprocess.run(["git", "init", "-q", str(fw)], check=True)
    (fw / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    changed = project.wire_mcp(fw)
    data = json.loads((fw / ".mcp.json").read_text())
    assert set(data["mcpServers"]) == {"other", "embarch-atlas"}
    assert data["mcpServers"]["embarch-atlas"]["alwaysLoad"] is True
    assert any(".git/info/exclude" in c for c in changed)
    assert project.wire_mcp(fw) == []
    assert subprocess.run(["git", "-C", str(fw), "status", "--porcelain"], capture_output=True, text=True).stdout == ""


def test_sources_fingerprint_ignores_manifest_format(tmp_path):
    import json
    from embarch_atlas.common import sources_fingerprint
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    docs = [{"file": "x.pdf", "sha256": "11"}, {"file": "y.pdf", "sha256": "22"}]
    a.write_text(json.dumps({"documents": docs}))
    b.write_text(json.dumps({"documents": [dict(d, new_field=1) for d in reversed(docs)], "tool": "v2"}))
    assert sources_fingerprint(a) == sources_fingerprint(b)
    b.write_text(json.dumps({"documents": [{"file": "x.pdf", "sha256": "33"}, docs[1]]}))
    assert sources_fingerprint(a) != sources_fingerprint(b)


def test_status_marks_the_session_map_stale_and_clears_it(tmp_path):
    fw = make_fw(tmp_path)
    project.init(fw)
    adir = fw / "embarch" / "atlas"
    head = git(fw, "rev-parse", "HEAD")
    man = adir / "inventory" / "manifest.json"
    common.write_json(man, {"documents": []})
    msha = common.sources_fingerprint(man)
    stamp(adir, "core@000000000000", commit="0" * 40, sources=msha, schematics={})
    body = "# core@000000000000: hardware atlas for target `core`\n\nbody\n"
    (adir / "MAP.md").write_text(body)
    project.status(adir)
    text = (adir / "MAP.md").read_text()
    first = text.splitlines()[0]
    assert first.startswith("> **Stale:** commit differs from HEAD") and head[:12] in first and "/atlas-update" in first
    assert text.endswith(body)                                      # only the first line is added
    project.status(adir)
    assert (adir / "MAP.md").read_text() == text                    # idempotent
    # the session MAP now describes a fresh atlas: the line goes
    stamp(adir, f"core@{head[:12]}", commit=head, sources=msha, schematics={})
    fresh = f"# core@{head[:12]}: hardware atlas for target `core`\n\nbody\n"
    (adir / "MAP.md").write_text(project.STALE_MARK + " old\n" + fresh)
    project.status(adir)
    assert (adir / "MAP.md").read_text() == fresh


def test_init_writes_a_placeholder_map_that_join_replaces_and_status_leaves_alone(tmp_path):
    fw = make_fw(tmp_path)
    assert cli.main(["init", str(fw)]) == 0
    adir = fw / "embarch" / "atlas"
    mp = adir / "MAP.md"
    text = mp.read_text()
    assert text.startswith(project.NO_ATLAS_HEAD)
    assert "/atlas-translate-docs" in text and "/atlas-build" in text
    assert not project.MAP_HEAD.match(text.splitlines()[0])         # never read as an atlas's map
    assert project.IMPORT_LINE in (fw / "CLAUDE.local.md").read_text().split()
    head = git(fw, "rev-parse", "HEAD")
    project.status(adir)                                            # no atlas yet: nothing to mark stale
    assert mp.read_text() == text
    stamp(adir, "core@000000000000", commit="0" * 40, schematics={})
    project.status(adir)
    assert mp.read_text() == text                                   # a stale atlas does not touch the placeholder
    assert cli.main(["init", str(fw)]) == 0
    assert mp.read_text() == text                                   # a second init keeps it
    real = f"# core@{head[:12]}: hardware atlas for target `core`\n\nbody\n"
    mp.write_text(real)
    assert cli.main(["init", str(fw)]) == 0
    assert mp.read_text() == real                                   # and never overwrites a real map


def test_a_1_0_session_loads_the_store_map_in_the_place_of_the_0x_one(tmp_path):
    fw = make_fw(tmp_path)
    adir = fw / "embarch" / "atlas"
    adir.mkdir(parents=True)
    (adir / "MAP.md").write_text("# 0.x\n")
    (fw / "CLAUDE.local.md").write_text(f"mine\n{project.OLD_IMPORT}\nmore\n")
    assert cli.main(["init", str(fw)]) == 0
    assert (fw / "CLAUDE.local.md").read_text() == f"mine\n{project.IMPORT_LINE}\nmore\n"
    assert (adir / "MAP.md").read_text() == "# 0.x\n"
    text = (adir / project.STORE_MAP).read_text()
    assert text.startswith(project.NO_ATLAS_HEAD) and "`/atlas-build`" in text
    assert project.IMPORT_LINE == f"@{(adir / project.STORE_MAP).relative_to(fw).as_posix()}"
    (adir / project.STORE_MAP).write_text("# real\n")
    assert cli.main(["init", str(fw)]) == 0
    assert (adir / project.STORE_MAP).read_text() == "# real\n" and project.wire_session_map(fw) == []


def test_fw_follows_the_linked_worktree_the_process_runs_in(tmp_path, monkeypatch):
    fw = make_fw(tmp_path)
    project.init(fw)
    adir = fw / "embarch" / "atlas"
    main_head = git(fw, "rev-parse", "HEAD")
    wt = tmp_path / "ws" / "fw-EMB-19"          # not named like the repo, as Start work names it
    git(fw, "worktree", "add", "-q", "-b", "feature", str(wt))
    (wt / "new.txt").write_text("x\n")
    git(wt, "add", "new.txt")
    git(wt, "commit", "-q", "-m", "feature")
    wt_head = git(wt, "rev-parse", "HEAD")
    other = tmp_path / "other"
    other.mkdir()
    cfg = project.load_config(adir)
    monkeypatch.delenv(project.FW_ENV, raising=False)
    # from the linked worktree (its top or a subdirectory): that worktree
    monkeypatch.chdir(wt / "apps")
    assert project.fw_dir(adir, cfg).resolve() == wt.resolve()
    st = project.status(adir)
    assert st["head"] == wt_head and st["fw_is_worktree"] and Path(st["fw"]).resolve() == wt.resolve()
    # from the main clone, and from somewhere unrelated: as today
    for cwd in (fw / "apps", other):
        monkeypatch.chdir(cwd)
        assert project.fw_dir(adir, cfg) == Path(cfg["project"]["fw"])
        st = project.status(adir)
        assert st["head"] == main_head and not st["fw_is_worktree"]
    # a worktree of some other repo is not ours
    elsewhere = tmp_path / "elsewhere"
    subprocess.run(["git", "init", "-q", str(elsewhere)], check=True)
    git(elsewhere, "commit", "-q", "--allow-empty", "-m", "i")
    monkeypatch.chdir(elsewhere)
    assert project.fw_dir(adir, cfg) == Path(cfg["project"]["fw"])
    # the environment override wins over the working directory
    monkeypatch.chdir(wt)
    monkeypatch.setenv(project.FW_ENV, str(fw))
    assert project.fw_dir(adir, cfg) == fw


def test_status_command_names_the_worktree(tmp_path, monkeypatch, capsys):
    fw = make_fw(tmp_path)
    project.init(fw)
    adir = fw / "embarch" / "atlas"
    wt = tmp_path / "ws" / "fw-wt"
    git(fw, "worktree", "add", "-q", "-b", "b", str(wt))
    monkeypatch.delenv(project.FW_ENV, raising=False)
    monkeypatch.chdir(wt)
    assert cli.main(["--atlas-dir", str(adir), "status"]) == 0
    assert "(worktree; atlas.toml names" in capsys.readouterr().out
    monkeypatch.chdir(fw)
    assert cli.main(["--atlas-dir", str(adir), "status"]) == 0
    assert "worktree;" not in capsys.readouterr().out


def test_atlas_dir_in_a_worktree_falls_back_to_the_main_clones(tmp_path):
    fw = make_fw(tmp_path)
    project.init(fw)
    adir = fw / "embarch" / "atlas"
    adir.mkdir(parents=True, exist_ok=True)
    (adir / "MAP.md").write_text("# map\n")
    wt = tmp_path / "ws" / "fw-wt"
    git(fw, "worktree", "add", "-q", "-b", "feature", str(wt))
    assert not (wt / "embarch" / "atlas").exists()          # git-excluded: the worktree does not carry it
    assert common.atlas_dir(start=wt) == adir.resolve()
    sub = wt / "apps" / "demo"
    assert common.atlas_dir(start=sub) == adir.resolve()
    assert common.atlas_dir(start=fw) == adir.resolve()      # the main clone itself is unchanged
    explicit = tmp_path / "elsewhere"
    assert common.atlas_dir(str(explicit), start=wt) == explicit.resolve()   # --atlas-dir still wins


def test_atlas_dir_keeps_its_own_folder_and_a_missing_main_atlas(tmp_path):
    fw = make_fw(tmp_path)
    wt = tmp_path / "ws" / "fw-wt"
    git(fw, "worktree", "add", "-q", "-b", "feature", str(wt))
    assert common.atlas_dir(start=wt) == wt.resolve() / "embarch" / "atlas"   # main has none either
    (fw / "embarch" / "atlas").mkdir()
    (wt / "embarch" / "atlas").mkdir()
    assert common.atlas_dir(start=wt) == wt.resolve() / "embarch" / "atlas"   # a worktree's own atlas wins
