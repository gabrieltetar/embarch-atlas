"""Sample replies of `serve --data` on the made-up stores, for whoever draws them: `fixtures/serve/reply-samples.json`.
Run as a script, this writes them again."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import factstore_fixture as fx
import serve_calls as sc
import serve_golden as sg
from embarch_atlas.factstore import formats, waivers
from embarch_atlas.factstore import store as st

SAMPLES = Path(__file__).resolve().parent / "fixtures" / "serve" / "reply-samples.json"
WORK = "/work/brinewatch"        # the samples' folder, in place of the one they are made in
G0 = fx.G0
HULL = [("overview", "about", {"thing": ""}), ("part", "about", {"thing": "U4"}), ("part-with-relations", "about", {"thing": "R7"}),
        ("net", "net", {"net": "LAMP_EN"}), ("net-page-2", "net", {"net": "LAMP_EN", "offset": 12}), ("net-across-boards", "net", {"net": "MAST_WAKE", "board": "hull"}),
        ("pin", "about", {"thing": "PB3", "image": "img:app"}), ("power-in-part", "about", {"thing": "U4", "via": "power"}),
        ("bus", "about", {"thing": f"periph:{G0}:I2C1", "via": "bus", "image": "img:app"}), ("clock", "about", {"thing": f"periph:{G0}:TIM3", "via": "clock"}),
        ("interrupt", "about", {"thing": f"irq:{G0}:TIM3", "via": "irq"}), ("node", "fw", {"name": "/leds/lamp_en"}),
        ("config-symbol", "fw", {"name": "BEACON_PERIOD_MS"}), ("function", "code", {"symbol": "beacon_start", "image": "img:app"}),
        ("absent-with-its-search", "code", {"symbol": "k_msleep"}), ("search", "search", {"text": "lamp"}), ("search-a-datasheet", "search", {"text": "LPS22HB SCL"}),
        ("product", "search", {"text": "feat:", "plane": "product"}), ("findings", "findings", {}), ("findings-of-a-part", "findings", {"scope": "R7"}),
        ("not-covered", "about", {"thing": "QQ_NO_SUCH"})]
WAIVED = [("finding-waived", "findings", {"scope": "bom-vs-schematic:value"})]
LAPSED = [("finding-lapsed", *WAIVED[0][1:])]
EDITED = [("stale-after-an-edit", "code", {"symbol": "beacon_start", "image": "img:app"})]
MOVED = [("hardware-only-at-another-commit", "net", {"net": "LAMP_EN"}), ("firmware-not-covered", "fw", {"name": "BEACON_PERIOD_MS"})]
NO_STORE = [("no-store", "about", {"thing": "R7"})]
CROSSED = [("crosses-a-part", "net", {"net": "REED_LV"}), ("stops-at-a-part", "net", {"net": "RUNG_OE"})]


def samples(folder: Path) -> list[dict]:
    repo, stores = sc.make(folder / "hull", documents=True)
    out: list[dict] = []

    def ask(calls: list[tuple], repo: Path = repo, stores: Path = stores) -> None:
        s = sc.t6(repo, stores, data=True)
        for name, tool, args in calls:
            text, reply, refused = s.ask(tool, args)
            assert not refused, text
            out.append(json.loads(json.dumps({"name": name, "tool": tool, "args": args, "text": text, "data": reply}).replace(str(folder), WORK)))

    ask(HULL)
    held = next(iter(sc.t6(repo, stores).stores().values()))
    waivers.waive(stores.parent, held, {"finding": f"bom-vs-schematic:value|{fx.BASE}|part:hull:R7", "by": "Ada", "on": "2031-05-06",
                                        "text": "the sheet is right, order 330"})
    ask(WAIVED)
    path = formats.path(stores.parent, "waivers")
    path.write_text(path.read_text().replace(st.digest(st.canon(held.get("bom:hull:R7")["v"])), "0" * 64))
    ask(LAPSED)
    path.unlink()
    (repo / "app/src/beacon.c").write_text("void beacon_start(void) { for (;;); }\n")
    ask(EDITED)
    sc.git(repo, "commit", "-qam", "another state")
    ask(MOVED)
    (folder / "none").mkdir()
    ask(NO_STORE, stores=folder / "none")
    crossed = next(facts for name, facts, _ in sg.stores() if name == "shifter")
    ask(CROSSED, *sc.make(folder / "shifter", crossed, documents=True))
    return out


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=sys.argv[1] if len(sys.argv) > 1 else None) as tmp:
        SAMPLES.write_text("[" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in samples(Path(tmp))) + "]\n")
