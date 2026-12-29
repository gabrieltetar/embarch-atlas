"""The invented projects of the three bindings that are not Zephyr, as a repository with a target in atlas.toml and a command that builds it."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

import factstore_cmsis_fixture as cmsis
import stm32cube_fixture as cube
import test_factstore_reader_nrf5 as nrf5
import zephyr_states as z

OUTSIDE = "stm32cube, HAL outside"     # the firmware folder is the repository; else the whole tree is, HAL and all
BUILDER = """import sys
from pathlib import Path
sys.path[:0] = {path}
import other_states
other_states.outputs({binding!r}, Path({root!r}), Path.cwd())
"""


def outputs(binding: str, root: Path, fw: Path) -> Path:
    """What a build of the tree `fw` leaves, in the folder that binding builds into."""
    if binding == "nrf5":
        nrf5.build_outputs(fw, root / "toolchain" / "bin")
        return fw / "kelp" / "_out"
    if binding == "cmsis":
        return cmsis.write_build(fw / "Debug", fw, f"C:\\Work\\{fw.name}")
    app = fw if binding == OUTSIDE else fw / "Projects" / "lampkit"
    hal = (root / "tree" if binding == OUTSIDE else fw) / "Drivers" / "KX_HAL"
    cube.build({"fw": app, "hal": hal}, root / "copy")
    return app / "IDE" / "Debug"


def bench(p: dict, **record) -> Path:
    folder = outputs(p["binding"], p["root"], p["fw"])
    said = {"success": True, "memory": [], "finished_at": int(time.time()), "target": p["target"], **record}
    (folder / "embarch-build.json").write_text(json.dumps(said))
    return folder


def make(root: Path, binding: str) -> dict:
    """`edited` is a file the image is compiled from; `row` what atlas.toml says of the target."""
    row = {"binding": binding.partition(",")[0]}
    if binding == "nrf5":
        t = nrf5.project(root)
        shutil.rmtree(t["image"] / "_out")
        row.update(outputs="kelp/_out", dir="kelp", make={"GNU_INSTALL_ROOT": f"{t['bin']}/"}, toolchain=str(t["bin"]))
        fw, atlas, target, edited = t["fw"], t["atlas"], "probe", "kelp/main.c"
    elif binding == "cmsis":
        t = cmsis.make(root)
        row.update(outputs="Debug", configuration="Debug")
        fw, atlas, target, edited = t["fw"], t["atlas"], "probe", next(iter(cmsis.SOURCES))
    else:
        t = cube.tree(root)
        fw, at = (t["fw"], "") if binding == OUTSIDE else (t["top"], "Projects/lampkit/")
        target, edited = "lampkit", at + "Src/main.c"
        made = cube.atlas(root, t)
        shutil.move(made["hw"] / "embarch", fw / "embarch")
        atlas = fw / "embarch" / "atlas"
        toml = atlas / "atlas.toml"
        toml.write_text(toml.read_text().replace(str(made["hw"]), str(fw)) + '\n[[targets]]\nname = "lampkit"\nschematic_boards = ["Main"]\n')
        row.update(outputs=at + "IDE/Debug", configuration="Debug", ioc=at + "lampkit.ioc",
                   platform={"name": "KX HAL", "version": "1.0", **({"path": str(t["hal"])} if binding == OUTSIDE else {})})
    builder = root / "builder.py"
    builder.write_text(BUILDER.format(path=[str(Path(__file__).parent), *sys.path], binding=binding, root=str(root)))
    if not (fw / ".git").exists():
        z.git(fw, "init", "-q")
    (fw / ".gitignore").write_text(f"/{row['outputs']}/\n")
    (fw / ".git" / "info" / "exclude").write_text("embarch/\n")
    head = z.commit(fw, "firmware")
    old = time.time() - 100
    for path in root.rglob("*"):
        if ".git" not in path.parts and path.is_file() and not path.is_symlink():
            os.utime(path, (old, old))
    p = {"root": root, "binding": binding, "fw": fw, "atlas": atlas, "target": target, "edited": edited, "row": row, "head": head,
         "toml": (atlas / "atlas.toml").read_text(), "command": [sys.executable, str(builder)]}
    declare(p, row)
    return p


def declare(p: dict, row: dict) -> None:
    def value(v) -> str:
        return "{" + ", ".join(f"{k} = {value(x)}" for k, x in v.items()) + "}" if isinstance(v, dict) else json.dumps(v)
    (p["atlas"] / "atlas.toml").write_text(p["toml"] + "".join(f"{k} = {value(v)}\n" for k, v in row.items()))
