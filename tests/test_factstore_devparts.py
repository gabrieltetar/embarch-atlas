"""Which part a device is, on an invented bench: identical parts told apart by address, by bus, by a name, or not at all."""
from __future__ import annotations

import pytest

from bench import SENSOR, Bench, Q
from embarch_atlas.factstore import devparts
from embarch_atlas.factstore.ledger import Ledger

BUS = "/soc/i2c@40"


class Boards(Bench):
    """The bench with a second bus on PB0 and PB1, and no device until a test adds one."""
    def __init__(self):
        super().__init__()
        self.drop("dev:app:/i2c/qz310@48", "rep:app:/i2c/qz310@48", "node:app:/i2c/qz310@48")
        self.fact(f"node:app:{BUS}", path=BUS, compatible=["acme,mk-i2c"], status="okay")
        self.part("U1", {"8": ("PB0", "SCL2"), "9": ("PB1", "SDA2")}, chip="chip:mk77", type="type:mk77")
        for pin, signal in (("PB0", "I2C2_SCL"), ("PB1", "I2C2_SDA")):
            self.use(pin, function="alternate", signal=signal)

    def sensor(self, ref: str, addr: str | None = "GND", scl: str = "SCL", sda: str = "SDA", on: str = "kit", **v) -> None:
        self.part(ref, {"1": ("SCL", scl), "2": ("SDA", sda), "4": ("VDD", "3V3"), "5": ("GND", "GND"), "6": ("ADDR", addr)}, on=on, **{"type": SENSOR, **v})

    def device(self, address: str = "0x48", bus: str | None = "I2C1", compatible: str = "acme,qz310", name: str | None = None, labels=()) -> str:
        tail = f"{BUS}/{name or 'qz310'}@{address[2:]}" + ("" if bus == "I2C1" else "/2")
        path = tail
        self.fact(f"node:app:{path}", path=path, compatible=[compatible], status="okay", labels=list(labels))
        self.fact(f"dev:app:{path}", name=path.rpartition("/")[2], driver=compatible, address=address, **({"bus": f"periph:mk77:{bus}"} if bus else {}))
        return f"rep:app:{path}"

    def reps(self) -> dict[str, dict]:
        store, L = self.store(), Ledger()
        devparts.write(L, store, store.manifest["images"][0])
        return {f["a"]: f for f in L.facts.values()}

    def rep(self, address: str) -> dict:
        return self.reps()[address]

    def part_of(self, address: str) -> str | None:
        return self.rep(address)["v"].get("part")


@pytest.fixture
def b() -> Boards:
    return Boards()


def test_identical_parts_told_apart_by_address(b):
    b.sensor("U3", "3V3")
    low, high = b.device("0x48"), b.device("0x49")
    reps = b.reps()
    assert (reps[low]["v"]["part"], reps[high]["v"]["part"]) == ("part:kit:U2", "part:kit:U3")
    fact = reps[high]
    assert fact["prov"] == "llm-verified" and {"strap:qz310:high", "pad:kit:U3:6", "net:kit:3V3", "use:app:pin:PA0#signal"} <= set(fact["premises"])
    assert {c["src"] for c in fact["cites"]} == {"src:fw:board.dts", "src:doc:kit-sheet", "src:doc:qz310-datasheet"}


def test_identical_parts_told_apart_by_bus(b):
    b.sensor("U3", scl="SCL2", sda="SDA2")
    b.drop("strap:qz310:low", "strap:qz310:high")
    first, second = b.device("0x48"), b.device("0x48", bus="I2C2")
    assert (b.part_of(first), b.part_of(second)) == ("part:kit:U2", "part:kit:U3")


def test_identical_parts_nothing_tells_apart_are_a_gap_that_names_them(b):
    b.sensor("U3")
    fact = b.rep(b.device("0x48"))
    assert fact["status"] == "gap" and "part" not in fact["v"]
    assert all(x in fact["gap"]["reason"] for x in ("2 parts of acme,qz310 left", "part:kit:U2", "part:kit:U3", "would be settled by"))


def test_a_proposed_strap_makes_the_answer_proposed(b):
    b.sensor("U3", "3V3")
    b.rows[("strap:qz310:low", None)]["prov"] = "proposed"
    assert b.rep(b.device("0x48"))["prov"] == "proposed"


def test_a_part_behind_a_level_shifter_needs_its_pairing_records(b):
    b.sensor("U3", scl="SCL_LV", sda="SDA_LV")
    b.fact("type:sh4", name="SH4")
    b.part("U7", {"1": ("A1", "SCL2"), "2": ("A2", "SDA2"), "3": ("B1", "SCL_LV"), "4": ("B2", "SDA_LV"), "5": ("OE", "3V3")}, type="type:sh4")
    b.drop("strap:qz310:low", "strap:qz310:high")
    rep = b.device("0x48", bus="I2C2")
    assert "a passthrough record of the part between them" in b.rep(rep)["gap"]["reason"]
    for n in "12":
        b.fact(f"tpass:sh4:{n}", of="type:sh4", **{"from": f"A{n}", "to": f"B{n}"}, when="OE = H")
    fact = b.rep(rep)
    assert fact["v"]["part"] == "part:kit:U3" and {"part:kit:U7", "tpass:sh4:1", "pad:kit:U7:3"} <= set(fact["premises"])
    b.fact("tpass:sh4:3", of="type:sh4", **{"from": "A1", "to": "B2"}, when="OE = L")
    b.fact("tpass:sh4:4", of="type:sh4", **{"from": "A2", "to": "B1"}, when="OE = L")
    assert b.rep(rep)["status"] == "gap"        # a switch: which pin pairs with which depends on a level


def test_a_part_on_another_board_is_reached_through_the_mated_contacts(b):
    b.sensor("U3", scl="SCL_IN", sda="SDA_IN", on="far")
    b.part("J1", {"1": (None, "SCL2"), "2": (None, "SDA2")})
    b.part("J2", {"1": (None, "SCL_IN"), "2": (None, "SDA_IN")}, on="far")
    for n in "12":
        b.fact(f"mate:kit:J1:{n}", pad=f"pad:kit:J1:{n}", to=f"pad:far:J2:{n}")
    fact = b.rep(b.device("0x48", bus="I2C2"))
    assert fact["v"]["part"] == "part:far:U3" and "mate:kit:J1:1" in fact["premises"]


def test_an_open_strap_selects_only_what_a_record_gives_it(b):
    b.sensor("U3", None)
    b.sensor("U4", None)
    rep = b.device("0x4a")
    gap = b.rep(rep)["gap"]["reason"]
    assert "part:kit:U3 (pad:kit:U3:6 is open and no strap record says what that selects)" in gap and "U2" not in gap
    b.drop("part:kit:U4", *(f"pad:kit:U4:{n}" for n in "12456"))
    b.fact("strap:qz310:open", of=SENSOR, pin="ADDR", condition="left open", selects={"value": "0x4a"})
    fact = b.rep(rep)
    assert fact["v"]["part"] == "part:kit:U3" and "strap:qz310:open" in fact["premises"]


def test_a_node_with_no_part_on_the_board(b):
    b.fact(f"node:app:/leds", path="/leds", compatible=["gpio-leds"], status="okay")
    b.fact(f"dev:app:/leds", name="leds", driver="gpio-leds")
    b.fact(f"dev:app:/soc/timer@50", name="timer@50", driver="acme,mk77-timer")
    rep = b.device("0x19", compatible="acme,vb900", name="vb900")
    reps = b.reps()
    assert set(reps) == {rep} and reps[rep]["gap"]["reason"].startswith("no part of the boards has the number its driver names (acme,vb900)")


def test_every_part_at_another_address_is_a_gap_and_two_devices_never_share_a_part(b):
    b.sensor("U3", "3V3")
    assert "another bus or at another address" in b.rep(b.device("0x4b"))["gap"]["reason"]
    b.drop("part:kit:U3", *(f"pad:kit:U3:{n}" for n in "12456"))
    one, two = b.device("0x48"), b.device("0x4b")
    reps = b.reps()
    assert reps[one]["v"]["part"] == "part:kit:U2" and reps[two]["status"] == "gap"


def test_the_only_part_of_a_type_is_the_device_even_at_another_address_so_that_the_rule_can_say_so(b):
    rep = b.device("0x49")
    b.rows.update({(a, None): f for a, f in b.reps().items()})
    assert b.rows[(rep, None)]["v"]["part"] == "part:kit:U2" and b.raised() == ["address-vs-strap"]


def test_a_designator_in_the_label_or_the_nodes_name_tells_two_apart(b):
    b.sensor("U3")
    assert b.part_of(b.device("0x48", labels=["rail_u3"])) == "part:kit:U3"
    assert b.part_of(b.device("0x48", name="mon-u2")) == "part:kit:U2"


def test_a_family_name_reaches_the_type_only_with_evidence(b):
    rep = b.device("0x48", compatible="acme,qz31x")
    assert b.part_of(rep) == "part:kit:U2"
    b.edit("part:kit:U2", type=None, mpn="QZ3109B")
    assert "0" not in str(b.rep(b.device("0x48", compatible="acme,qz310"))["v"].get("part"))      # QZ3109 is another part, on a bus of its own
    b.edit("pad:kit:U2:1", net="net:kit:FAR")
    b.edit("pad:kit:U2:2", net="net:kit:FAR")
    assert b.rep(rep)["status"] == "gap"


def test_a_nested_function_is_the_part_of_its_parent(b):
    b.sensor("U3", "3V3")
    rep = b.device("0x49")
    tail = rep.partition(":")[2]
    b.fact(f"node:{tail}/charger", path="x", compatible=["acme,qz310-charger"], status="okay")
    b.fact(f"dev:{tail}/charger", name="charger", driver="acme,qz310-charger")
    assert b.part_of(f"rep:{tail}/charger") == "part:kit:U3"


def test_two_address_pins_read_with_their_own_conditions(b):
    b.drop("strap:qz310:low", "strap:qz310:high")
    b.sensor("U3", "3V3")
    for ref in ("U2", "U3"):
        b.fact(f"pad:kit:{ref}:7", part=f"part:kit:{ref}", number="7", name="A1", net="net:kit:" + ("GND" if ref == "U2" else "SDA"))
    for name, a1, a0, value in (("gg", "GND", "GND", "0x40"), ("gv", "GND", "VS", "0x41"), ("dv", "SDA", "VS", "0x49")):
        b.fact(f"strap:qz310:{name}", of=SENSOR, pin="A1, ADDR", condition=f"A1 = {a1}, ADDR = {a0}", selects={"value": value})
    assert (b.part_of(b.device("0x40")), b.part_of(b.device("0x49"))) == ("part:kit:U2", "part:kit:U3")


@pytest.mark.parametrize("ohms, address", [("4.7 kOhm", "0x50"), ("10 kOhm", "0x51")])
def test_a_resistor_strap(b, ohms, address):
    b.drop("strap:qz310:low", "strap:qz310:high")
    b.sensor("U3", "SEL3")
    b.edit("pad:kit:U2:6", net=None)
    b.part("R8", {"1": (None, "SEL3"), "2": (None, "GND")}, value=Q(ohms))
    for value, text in (("0x50", "4.7 kΩ to GND"), ("0x51", "10 kΩ to GND"), ("0x52", "open")):
        b.fact(f"strap:qz310:{value}", of=SENSOR, pin="ADDR", condition=text, selects={"value": value + " (7-bit)"})
    assert (b.part_of(b.device(address)), b.part_of(b.device("0x52"))) == ("part:kit:U3", "part:kit:U2")


def test_a_select_pin_tells_two_parts_of_one_bus_apart(b):
    b.fact(f"node:app:/soc/spi@60", path="/soc/spi@60", compatible=["acme,mk-spi"], status="okay")
    b.part("U1", {"10": ("PC0", "CS_A"), "11": ("PC1", "CS_B")}, chip="chip:mk77", type="type:mk77")
    for ref, net in (("U8", "CS_A"), ("U9", "CS_B")):
        b.part(ref, {"1": ("CS#", net), "2": ("SCK", "SCK"), "3": ("VSS", "GND")}, mpn="FL25Q08SN")
    for n, pin in enumerate(("PC0", "PC1")):
        b.fact(f"node:app:/soc/spi@60/fl@{n}", path=f"/soc/spi@60/fl@{n}", compatible=["acme,fl25q08"], status="okay")
        b.fact(f"dev:app:/soc/spi@60/fl@{n}", name="fl", driver="acme,fl25q08", address=f"0x{n}", bus="periph:mk77:SPI1", select=b.pin(pin))
    assert [b.part_of(f"rep:app:/soc/spi@60/fl@{n}") for n in (0, 1)] == ["part:kit:U8", "part:kit:U9"]
