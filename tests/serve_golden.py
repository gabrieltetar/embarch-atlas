"""The calls the golden comparison of the six lookups renders, on four synthetic stores."""
from __future__ import annotations

from pathlib import Path

import factstore_fixture as fx
import serve_calls as sc
from test_serve_crossing import NETS, PAIRS, pair, shifter
from test_serve_no_connect import facts as tide_facts

G0 = fx.G0
MORE: list[tuple[str, dict]] = [
    ("about", {"thing": "lamp_en", "image": "img:app"}),
    ("about", {"thing": "/leds/lamp_en"}),
    ("about", {"thing": "RCC.APBENR1"}),
    ("about", {"thing": "LPS22HB"}),
    ("about", {"thing": "lps22hb WHO_AM_I"}),
    ("about", {"thing": f"periph:{G0}:I2C1", "image": "img:app"}),
    ("about", {"thing": "grp:hull:lamp-drive"}),
    ("about", {"thing": "3V3", "via": "power"}),
    ("net", {"net": "3V3"}),
    ("net", {"net": "NO_SUCH_NET"}),
    ("fw", {"name": "TIM3", "image": "img:app"}),
    ("fw", {"name": "NO_SUCH_SYMBOL"}),
    ("code", {"symbol": "app/src/beacon.c"}),
    ("search", {"text": "LPS22HB SCL"}),
    ("search", {"text": "exti"}),
]
CROSS = [("net", {"net": "REED_LV"}), ("net", {"net": "RUNG_OE"}), ("about", {"thing": "U7"}), ("net", {"net": "*_LV"}),
         ("search", {"text": "REED_LV"})]
TIDE = [("net", {"net": "TIDE_A"}), ("net", {"net": "U6-3"}), ("net", {"net": "U6-4"}), ("about", {"thing": "U6"}), ("about", {"thing": "TIDE_C"})]


def stores() -> list[tuple[str, list[dict], list[tuple[str, dict]]]]:
    return [("brinewatch", [], sc.CALLS + MORE),
            ("kiln", sc.kiln_facts(), sc.KILN_CALLS),
            ("shifter", shifter([pair("A1", "B1", when="OE = high"), PAIRS[1]], nets=NETS), CROSS),
            ("tide", tide_facts(), TIDE)]


def render(folder: Path, facts: list[dict], calls: list[tuple[str, dict]]) -> list[dict]:
    s = sc.t6(*sc.make(folder, facts))
    return [{"tool": n, "args": a, "reply": sc.RECORD.sub("pr-0", s.call(n, a)[0])} for n, a in calls]
