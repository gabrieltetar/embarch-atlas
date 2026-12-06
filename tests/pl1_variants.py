from __future__ import annotations

import copy
import shutil
from pathlib import Path

from embarch_atlas.common import read_json, write_json

from test_floorplan import BOARD, PL1


def with_docs(ad: Path) -> None:
    shutil.copytree(PL1 / "docs", ad / "docs", dirs_exist_ok=True)


def with_story(ad: Path, edit=None) -> dict:
    story = read_json(PL1 / "story.json")
    if edit:
        edit(story)
    write_json(ad / "story.json", story)
    return story


def no_groups(ad: Path) -> None:
    (ad / "boards" / BOARD / "groups.json").unlink()


def no_features(ad: Path) -> None:
    (ad / "features.json").unlink()


def mcu_in_core(ad: Path) -> None:
    path = ad / "boards" / BOARD / "groups.json"
    doc = read_json(path)
    g = next(x for x in doc["groups"] if x["id"] == "grp:main:mcu-core")
    g["home"] = {"feature": "feat:ph-measurement", "prov": "engineer-declared", "basis": "variant: the MCU's own circuits in the core"}
    write_json(path, doc)


def second_mcu(ad: Path, ref: str = "U20") -> None:
    path = ad / "boards" / BOARD / "netlist.json"
    nl = read_json(path)
    c = copy.deepcopy(nl["components"]["U1"])
    c["parts"] = [ref]
    for num, pin in c["pins"].items():
        pin["net"] = f"{ref}_P{num}" if pin.get("net") not in ("GND",) else pin["net"]
    nl["components"][ref] = c
    write_json(path, nl)


def untiered(story: dict, keep: tuple[str, ...] = ()) -> None:
    story["tiers"] = {k: v for k, v in story["tiers"].items() if k in keep}
