from __future__ import annotations

import json
from pathlib import Path

from embarch_atlas.common import read_json, write_json

CARDS = Path(__file__).resolve().parent / "fixtures" / "pl1" / "cards"
ADDRESSES = {"tp1": "hw:main:TP1", "ph-buf": "net:main:PH_BUF", "probe-buffer": "grp:main:probe-buffer",
             "ph-measurement": "feat:ph-measurement", "m1": "prob:M1"}
PROBLEM = {"id": "M1", "sev": "mis", "cls": "pin-net", "title": "U3 pin 4 is tied to its output, the datasheet's buffer wiring",
           "marks": ["hw:main:U3", "net:main:PH_BUF"], "planes": ["sch", "datasheet"]}
NETS_MD = "# main nets\n\n| net | pins |\n|---|---|\n| PH_BUF | TP1-1, U3-1, U3-4, U8-3 |\n| GND | TP7-1 |\n"


def card_atlas(tmp: Path):
    from test_hearth import hearth
    ad, atlas, _g = hearth(tmp)
    g = read_json(atlas / "graph.json")
    g["problems"] = list(g.get("problems") or []) + [PROBLEM]
    write_json(atlas / "graph.json", g)
    (ad / "boards" / "main" / "nets.md").write_text(NETS_MD)
    return ad, atlas


def golden(name: str) -> dict:
    return json.loads((CARDS / f"{name}.json").read_text())
