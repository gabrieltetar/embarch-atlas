from __future__ import annotations

import collections
from types import SimpleNamespace

from embarch_atlas import flow, regaccess

DISASM = """
08000100 <power_setup>:
 8000100:\tldr\tr3, [pc, #8]\t; (800010c <power_setup+0xc>)
 8000102:\tmovs\tr2, #1
 8000104:\tstr.w\tr2, [r3, #1536]
 8000108:\tbx\tlr
 800010a:\tnop
 800010c:\t.word\t0x40120000

08000110 <radio_route>:
 8000110:\tldr\tr3, [pc, #16]\t; (8000124 <radio_route+0x14>)
 8000112:\tsub.w\tr1, r3, #262144
 8000116:\tmovs\tr2, #1
 8000118:\tstr\tr2, [r1, #388]
 800011a:\tstr\tr2, [r3, #1284]
 800011c:\tbl\t8000100 <power_setup>
 8000120:\tstr\tr2, [r3, #4]
 8000122:\tbx\tlr
 8000124:\t.word\t0x40083000

08000128 <timer_poke>:
 8000128:\tmovw\tr0, #8192
 800012c:\tmovt\tr0, #16384
 8000130:\tldr\tr1, [r0, #16]!
 8000132:\tstr\tr1, [r0, #4]
 8000134:\tbx\tlr
"""

BLOCKS = [
    {"name": "OSC", "base": 0x40120000, "size": 0x1000, "regs": [0x700, 0x704]},
    {"name": "REG", "base": 0x40120000, "size": 0x1000, "regs": [0x500, 0x600, 0x604]},
    {"name": "LINK_A", "base": 0x40043000, "size": 0x1000, "regs": [0x184]},
    {"name": "LINK_B", "base": 0x40083000, "size": 0x1000, "regs": [0x4, 0x504]},
    {"name": "TIM", "base": 0x40002000, "size": 0x400, "regs": [0x10, 0x14]},
]


def test_a_shared_base_charges_the_block_whose_register_map_has_the_offset():
    got = regaccess.charge(DISASM, BLOCKS)
    assert got["power_setup"] == {"REG": [0x40120600]}
    assert regaccess.blocks_at(0x40120800, BLOCKS) == ["OSC", "REG"]


def test_a_base_plus_or_minus_an_offset_lands_in_the_neighbour_block():
    got = regaccess.charge(DISASM, BLOCKS)
    assert got["radio_route"] == {"LINK_A": [0x40043184], "LINK_B": [0x40083504]}
    assert got["timer_poke"] == {"TIM": [0x40002010, 0x40002014]}


def test_the_flow_file_moves_a_shared_base_access_to_its_block_and_adds_computed_ones():
    funcs = {"power_setup": 0x8000100, "radio_route": 0x8000110, "timer_poke": 0x8000128}
    fw = SimpleNamespace(by_name={k: [v] for k, v in funcs.items()}, refs_data={}, data_by_name={},
                         fmod=lambda f: "code:fw:drivers/power" if f == funcs["power_setup"] else None,
                         module_of_data=lambda a: None)
    dt = {"mmio": {"OSC": {"code": ["power_setup"], "data": []}, "LINK_B": {"code": ["radio_route"], "data": []}}, "blocks": BLOCKS}
    walks = {"ent:init:boot": {funcs["power_setup"]: "init"}}
    entries = [{"id": "ent:init:boot", "module": "code:fw:apps/main.c", "kind": "init"}]
    by = {r["periph"]: r for r in flow._peripherals(fw, dt, entries, walks, [], DISASM)}
    assert by["OSC"]["fns"] == 0 and by["REG"]["fns"] == 1 and by["REG"]["computed"] == 1
    assert by["REG"]["modules"] == ["code:fw:drivers/power"]
    assert by["REG"]["entries"] == [{"module": "code:fw:apps/main.c", "kind": "init", "class": "init", "n": 1, "activities": []}]
    assert by["LINK_A"]["computed"] == 1 and by["LINK_A"]["with"] == ["LINK_B"] and by["LINK_B"]["with"] == ["LINK_A"]
    assert collections.Counter(r["periph"] for r in by.values())["TIM"] == 1


def test_a_function_that_touches_many_blocks_ties_none_of_them_together():
    many = "\n08000200 <soc_init>:\n 8000200:\tldr\tr3, [pc, #12]\t; (8000210 <soc_init+0x10>)\n" + "".join(
        f" 80002{k:02x}:\tstr\tr2, [r3, #{k * 4096}]\n" for k in range(2, 8)) + " 8000210:\t.word\t0x40010000\n"
    blocks = [{"name": f"B{k}", "base": 0x40010000 + k * 0x1000, "size": 0x1000, "regs": [0]} for k in range(2, 8)]
    fw = SimpleNamespace(by_name={"soc_init": [0x8000200]}, refs_data={}, data_by_name={}, fmod=lambda f: None, module_of_data=lambda a: None)
    rows = flow._peripherals(fw, {"mmio": {}, "blocks": blocks}, [], {}, [], many)
    assert len(rows) == 6 and all(r["fns"] == 1 and r["with"] == [] for r in rows)


def test_the_cpu_own_blocks_tie_no_peripheral_to_another():
    text = ("\n08000300 <adc_irq_on>:\n 8000300:\tldr\tr3, [pc, #8]\t; (800030c <adc_irq_on+0xc>)\n"
            " 8000302:\tldr\tr1, [pc, #12]\t; (8000310 <adc_irq_on+0x10>)\n 8000304:\tstr\tr2, [r3, #0]\n"
            " 8000306:\tstr\tr2, [r1, #0]\n 800030c:\t.word\t0x40020000\n 8000310:\t.word\t0xe000e100\n")
    blocks = [{"name": "ADC", "base": 0x40020000, "size": 0x1000, "regs": [0]}, {"name": "NVIC", "base": 0xE000E100, "size": 0x400, "regs": []}]
    fw = SimpleNamespace(by_name={"adc_irq_on": [0x8000300]}, refs_data={}, data_by_name={}, fmod=lambda f: None, module_of_data=lambda a: None)
    by = {r["periph"]: r for r in flow._peripherals(fw, {"mmio": {}, "blocks": blocks}, [], {}, [], text)}
    assert by["ADC"]["fns"] == 1 and by["NVIC"]["fns"] == 1 and by["ADC"]["with"] == []


def test_the_flow_file_lists_each_clock_read_a_module_makes():
    names = {1: "sampler_thread", 2: "z_impl_k_uptime_ticks", 3: "k_sleep", 4: "isr_stamp", 5: "z_nrf_grtc_timer_read"}
    fw = SimpleNamespace(calls={1: [2, 3], 4: [5], 2: [5]}, fname=names.get,
                         fmod={1: "code:fw:drivers/sampler", 4: "code:fw:drivers/probe", 2: None}.get,
                         where=lambda f: {"root": "fw", "path": "drivers/x.c", "line": 10})
    calls = [{"api": "api:counter_driver_api", "slot": "get_value", "from": ["code:fw:apps/main.c", "stamp"],
              "targets": [{"dt": "dt:rtc0", "to": None}], "scope": "exact"}]
    got = [(r["module"], r["fn"], r["reads"], r["clock"]) for r in flow._clocks(fw, calls)]
    assert got == [("code:fw:apps/main.c", "stamp", "counter_driver_api.get_value", "counter:dt:rtc0"),
                   ("code:fw:drivers/probe", "isr_stamp", "z_nrf_grtc_timer_read", "grtc"),
                   ("code:fw:drivers/sampler", "sampler_thread", "z_impl_k_uptime_ticks", "system-timer")]
