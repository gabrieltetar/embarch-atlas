from __future__ import annotations

import json
import shutil
from pathlib import Path

from embarch_atlas import join, roles

PL1 = Path(__file__).resolve().parent / "fixtures" / "pl1"
BOARD = "main"
MCU_REF = "main:U1"


def copy_pl1(tmp: Path, with_files: bool = False) -> Path:
    ad = tmp / "atlas"
    (ad / "boards" / BOARD).mkdir(parents=True)
    for name in ("netlist.json", "bom.json", "geometry.json"):
        shutil.copy(PL1 / "boards" / BOARD / name, ad / "boards" / BOARD / name)
    if with_files:
        shutil.copy(PL1 / "boards" / BOARD / "groups.json", ad / "boards" / BOARD / "groups.json")
        shutil.copy(PL1 / "features.json", ad / "features.json")
    return ad


def pl1_join(ad: Path) -> join.Join:
    nl = json.loads((ad / "boards" / BOARD / "netlist.json").read_text())
    return join.Join(ad, ad, {BOARD: join.Board(BOARD, nl)}, {"uses": [], "nodes": {}}, {}, join.Docs(ad / "no-docs"),
                     [], {}, [], None, MCU_REF)


def pl1_view(ad: Path) -> roles.BoardView:
    return roles.load_view(ad, pl1_join(ad), BOARD)


def fixture_json(*parts: str):
    return json.loads(PL1.joinpath(*parts).read_text())
