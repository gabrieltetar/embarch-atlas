"""A small invented bench for the rules: one chip, a sensor on its bus, whatever a test adds, in a base configuration and its derived ones.

`Bench()` is a clean design no rule raises on; a test breaks one thing. Names are invented.
"""
from __future__ import annotations

from embarch_atlas.factstore import rules
from embarch_atlas.factstore import store as st

Q = st.quantity
BASE, OTHER = "hwc:kit", "hwc:kit-b"
CHIP, SENSOR = "mk77", "type:qz310"
SHEET, SOURCE, SHEET_OF_SENSOR, PRD = "src:doc:kit-sheet", "src:fw:board.dts", "src:doc:qz310-datasheet", "src:doc:kit-prd"
CITES = {"silicon": SHEET_OF_SENSOR, "board": SHEET, "binding": SOURCE, "code": SOURCE, "knowledge": SHEET_OF_SENSOR, "product": PRD}


class Bench:
    def __init__(self):
        self.rows: dict[tuple[str, str | None], dict] = {}
        self.coverage = [{"kind": "pad", "of": "board:kit", "sources": [SHEET]}, {"kind": "part", "of": "board:kit", "sources": [SHEET]}]
        self.derived = False
        self.fact("type:mk77", name="MK77", mpn=["MK77"])
        self.fact("type:qz310", name="QZ310", mpn=["QZ310TR"])
        self.part("U1", {"1": ("PA0", "SCL"), "2": ("PA1", "SDA"), "3": ("PA2", "RDY"), "4": ("PA3", "LED_EN"), "5": ("PA4", None), "6": ("VDD", "3V3"),
                         "7": ("GND", "GND")}, chip=f"chip:{CHIP}", type="type:mk77")
        self.part("U2", {"1": ("SCL", "SCL"), "2": ("SDA", "SDA"), "3": ("INT", "RDY"), "4": ("VDD", "3V3"), "5": ("GND", "GND"), "6": ("ADDR", "GND")}, type=SENSOR)
        self.part("R1", {"1": (None, "SCL"), "2": (None, "3V3")}, value=Q("4.7 kOhm"))
        self.part("R2", {"1": (None, "SDA"), "2": (None, "3V3")}, value=Q("4.7 kOhm"))
        for pin, signal in (("PA0", "I2C1_SCL"), ("PA1", "I2C1_SDA")):
            self.use(pin, function="alternate", signal=signal, pull="none")
        self.use("PA2", function="gpio", direction="in", pull="none", label="rdy")
        self.fact("use:app:periph:I2C1#speed", aspect="periph", subject=f"periph:{CHIP}:I2C1", setting="speed", quantity=Q("400 kHz"), basis="read", how="devicetree")
        self.fact("node:app:/i2c/qz310@48", path="/i2c/qz310@48", status="okay")
        self.fact("dev:app:/i2c/qz310@48", name="qz310@48", bus=f"periph:{CHIP}:I2C1", address="0x48", interrupts=[self.pin("PA2")])
        self.fact("rep:app:/i2c/qz310@48", dev="dev:app:/i2c/qz310@48", part="part:kit:U2")
        for name, number in (("SCL", "1"), ("SDA", "2"), ("INT", "3"), ("VDD", "4"), ("ADDR", "6")):
            self.fact(f"tpin:qz310:{name.lower()}", of=SENSOR, name=name, numbers=[number], function="pin " + name, **({"active": "low"} if name == "INT" else {}))
        self.fact("limit:qz310:scl", of=SENSOR, param="SCL clock frequency", max=Q("400 kHz"))
        self.fact("limit:qz310:vdd", of=SENSOR, param="Supply voltage", min=Q("1.7 V"), max=Q("3.6 V"))
        self.fact("limit:qz310:ta", of=SENSOR, param="Operating temperature", min=Q("-40 degC"), max=Q("85 degC"))
        self.fact("strap:qz310:low", of=SENSOR, pin="ADDR", condition="low", selects={"value": "0x48"})
        self.fact("strap:qz310:high", of=SENSOR, pin="ADDR", condition="high", selects={"value": "0x49"})
        self.fact("rel:kit:u2-supply", subject="net:kit:3V3", predicate="powers", object="pad:kit:U2:4")

    @staticmethod
    def pin(name: str) -> str:
        return f"pin:{CHIP}:{name}"

    def fact(self, address: str, config: str | None = None, /, prov: str = "llm-verified", is_: str = "held", **v) -> dict:
        kind = st.kind_of(address)
        plane = st.contract()["kinds"][kind]["plane"]
        image = "img:app" if plane in ("binding", "code") else None
        row = {"a": address, "kind": kind, "plane": plane, "v": v, "status": is_, "scope": {"image": image, "configs": [config] if config else None}}
        if is_ == "held":
            row.update(prov=prov, cites=[{"src": CITES[plane], "line": 10 + len(self.rows)}])
        elif is_ == "absent":
            row.update(prov=prov, absent={"searched": [SOURCE]})
        else:
            row.update(gap={"reason": "the file is missing", "searched": [SOURCE]})
        self.rows[(address, config)] = row
        return row

    def part(self, ref: str, pads: dict, on: str = "kit", **v) -> None:
        """`pads`: number -> (name, net). A pad of the chip named after a port is its chip pin."""
        self.fact(f"part:{on}:{ref}", ref=ref, **{"fitted": True, **v})
        for number, (name, net) in pads.items():
            chip = {"chip_pin": self.pin(name)} if "chip" in v and name and name[0] == "P" else {}
            self.fact(f"pad:{on}:{ref}:{number}", part=f"part:{on}:{ref}", number=number, net=net and f"net:{on}:{net}", **({"name": name} if name else {}), **chip)
            if net and (f"net:{on}:{net}", None) not in self.rows:
                self.fact(f"net:{on}:{net}", name=net, named=True)

    def use(self, pin: str, is_: str = "held", label: str | None = None, **settings) -> None:
        for setting, value in settings.items():
            self.fact(f"use:app:pin:{pin}#{setting}", is_=is_, aspect="pin", subject=self.pin(pin), setting=setting, basis="read", how="devicetree",
                      **({"value": value} if is_ == "held" else {}), **({"label": label} if label else {}))

    def edit(self, address: str, /, **v) -> None:
        self.rows[(address, None)]["v"].update(v)

    def drop(self, *addresses: str) -> None:
        for a in addresses:
            del self.rows[(a, None)]

    def derive(self, address: str, /, rework: bool = True, **v) -> None:
        """The same address with other values in the derived configuration: a confirmed rework of the base, or a variant's own drawing."""
        self.derived = True
        old = self.rows[(address, None)]
        old["scope"]["configs"] = [BASE]
        row = self.fact(address, OTHER, **{**old["v"], **v})
        if rework:
            row["premises"] = ["rw:kit:swap"]
            self.fact("rw:kit:swap", OTHER, prov="engineer-declared", board="kit", text="swapped on the bench", confirmed=True)

    def store(self) -> st.Store:
        hardware = [{"id": BASE, "boards": [{"board": "kit", "revision": "1"}]}]
        if self.derived:
            hardware.append({"id": OTHER, "base": BASE, "boards": [{"board": "kit", "revision": "1"}]})
        manifest = {"images": [{"id": "img:app", "chip": f"chip:{CHIP}", "part": "part:kit:U1", "role": "application", "built": True,
                                "pairing": {"configs": [h["id"] for h in hardware], "default": BASE}}], "hardware": hardware, "coverage": self.coverage}
        sources = [{"id": s, "kind": "file" if s == SOURCE else "document", "path": s.split(":", 2)[2], "version": st.digest(s)} for s in sorted(set(CITES.values()))]
        return st.Store(manifest, sources, list(self.rows.values()))

    def run(self) -> list[dict]:
        return rules.run(self.store())

    def of(self, rule: str, config: str = BASE) -> list[tuple]:
        """(state, subject) of each row of a rule in a configuration."""
        return [(f["state"], *f["subject"]) for f in self.run() if f["config"] == config and f["rule"].partition(":")[0] == rule]

    def raised(self, config: str = BASE) -> list[str]:
        return [f["rule"] for f in self.run() if f["config"] == config and f["state"] == "raised"]
