"""An invented west workspace whose `west build` leaves the Zephyr fixture's outputs: `.each/fw` holds the firmware, `zephyr` Zephyr."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import factstore_translation as tl
import factstore_zephyr_fixture as zf

WEST = r'''#!{python}
import json, sys
from pathlib import Path
sys.path[:0] = {path}
import zephyr_states
a = sys.argv[1:]
top = Path({top!r})
if a[0] == "list":
    fmt = a[a.index("-f") + 1]
    for name, path in (("zephyr", "zephyr"), ("fw", ".each/fw")):
        print(fmt.format(name=name, path=path, revision="main", sha="0" * 40, abspath=str(top / path), cloned="cloned"))
elif a[0] == "config":
    print("zephyr")
elif a[0] == "build":
    source = Path(a[a.index("-s") + 1])
    zephyr_states.outputs(top, source.parents[1], Path(a[a.index("-d") + 1]), " ".join(["west", *a]))
else:
    sys.exit(2)
'''


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(repo: Path, text: str) -> str:
    git(repo, "add", "-A", "--", ".", ":!build")
    git(repo, "commit", "-qm", text)
    return git(repo, "rev-parse", "HEAD")


def outputs(top: Path, fw: Path, folder: Path, command: str = "") -> Path:
    """What a build of the tree as it is leaves: the sample period of prj.conf is in the resolved configuration."""
    zf.TOP = str(top)
    each = os.path.relpath(fw, top / ".each")
    sample = next(int(x.partition("=")[2]) for x in (fw / zf.APP / "prj.conf").read_text().splitlines() if "SAMPLE_MS" in x)
    zf.build(folder, each=each, sample_ms=sample)
    zf.elf(folder / "zephyr" / "zephyr.elf", rodata_text=b"CMAKE_SOURCE_DIR/src/main.c\0")       # as -fmacro-prefix-map leaves it
    (folder / "zephyr" / "edt.pickle").write_bytes(b"")
    if command:
        info = folder / "build_info.yml"
        info.write_text("".join(f"  command: '{command}'\n" if x.startswith("  command:") else x
                                for x in info.read_text().splitlines(keepends=True)))
    return folder


def bench(p: dict, name: str = "build") -> Path:
    """A finished build of the EmbArch build tool, of the working tree as it is."""
    folder = outputs(p["top"], p["fw"], p["fw"] / name, f"west build -p always -b kelpboard -d {p['fw'] / name} {p['fw'] / zf.APP}")
    (folder / "embarch-build.json").write_text(json.dumps({"success": True, "memory": [], "finished_at": int(time.time())}))
    return folder


def make(top: Path) -> dict:
    t = tl.make(top / ".each")
    fw, zephyr = t["fw"], top / "zephyr"
    zf.peripherals(t["atlas"])
    zf.sources(fw, zephyr)
    (fw / "zephyr").mkdir()
    (fw / "zephyr" / "module.yml").write_text("build:\n  settings:\n    board_root: .\n    dts_root: .\n")
    (fw / ".git" / "info" / "exclude").write_text("embarch/\n")
    head = commit(fw, "firmware")
    git(top, "init", "-q", str(zephyr))
    commit(zephyr, "platform")
    west = top / "bin" / "west"
    west.parent.mkdir()
    west.write_text(WEST.format(python=sys.executable, path=repr([str(Path(__file__).parent), *sys.path]), top=str(top)))
    west.chmod(west.stat().st_mode | stat.S_IEXEC)
    toml = t["atlas"] / "atlas.toml"
    text = toml.read_text().replace("[project]\n", f'[project]\nwest_topdir = "{top}"\nwest = "{west}"\n')
    toml.write_text(text + f'board = "kelpboard"\napp = "{zf.APP}"\n')
    old = time.time() - 100
    for tree in (fw, zephyr):           # written long before any build
        for p in tree.rglob("*"):
            if ".git" not in p.parts and p.is_file() and not p.is_symlink():
                os.utime(p, (old, old))
    return {**t, "top": top, "zephyr": zephyr, "head": head}
