from __future__ import annotations

import copy
import dataclasses
import shutil
from pathlib import Path

import pytest

pytest.importorskip("unicorn")

import factstore_emulate_fixture as fx
from embarch_atlas.factstore import emulate
from embarch_atlas.factstore import readers
from embarch_atlas.factstore import store as st

ELF = fx.OUTPUTS / f"{fx.ARTIFACT}.elf"
MAIN_C = (fx.FW / "Core" / "Src" / "main.c").read_text().splitlines()
RUN_MODE = {"sleep": 2, "spin": 3, "stuck": 4, "fault": 5}


def line_of(text: str) -> int:
    return next(n for n, line in enumerate(MAIN_C, 1) if text in line)


def model() -> list[emulate.Register]:
    out = []
    for name, off, reset, stem, width in fx.GPIO_REGISTERS:
        for port, base in fx.GPIO.items():
            count = 8 if name == "AFRL" else 16
            fields = [emulate.Field(f"BS{n}", n, 1) for n in range(16)] + [emulate.Field(f"BR{n}", n + 16, 1) for n in range(16)] \
                if stem is None else [emulate.Field(f"{stem}{n}", n * width, width) for n in range(count)]
            out.append(emulate.Register(base + off, f"{port}.{name}", int(reset, 16), fields))
    for name, off, fields in fx.TIM2_REGISTERS:
        out.append(emulate.Register(0x40000000 + off, f"TIM2.{name}", 0, [emulate.Field(*f) for f in fields]))
    out.append(emulate.Register(0x40000028, "TIM2.PSC", 0, [emulate.Field("PSC", 0, 16)]))
    for name, off, reset, fields in fx.RCC_REGISTERS:
        out.append(emulate.Register(0x40021000 + off, f"RCC.{name}", int(reset, 16), [emulate.Field(*f) for f in fields]))
    out.append(emulate.Register(0x40021058, "RCC.APB1ENR1", 0x400, [emulate.Field("TIM2EN", 0, 1)]))
    return out


SPACES = [(0x40000000, 0x400), (0x40021000, 0x400), (0x48000000, 0xC00)]


def run(elf: Path = ELF, **kw) -> emulate.Run:
    return emulate.run(elf, model(), SPACES, [(0x08000000, 0x10000), (0x20000000, 0x4000)], cpu="cortex-m4", **kw)


def patched(tmp_path: Path, mode: str) -> Path:
    image = emulate.Image(ELF)
    at = image.file_offset(image.objects["wicket_run"].addr)
    data = bytearray(ELF.read_bytes())
    data[at:at + 4] = RUN_MODE[mode].to_bytes(4, "little")
    out = tmp_path / f"{mode}.elf"
    out.write_bytes(bytes(data))
    return out


def writes_to(r: emulate.Run, addr: int) -> list[emulate.Write]:
    return [w for w in r.writes if w.addr & ~3 == addr]


def test_the_line_table_names_the_source_line_of_each_function():
    image = emulate.Image(ELF)
    main = image.named("main")[0]
    path, line = image.lines.at(main.addr)
    assert path.endswith("Core/Src/main.c") and line == line_of("int main(void)") + 1


def test_a_write_through_a_pointer_is_kept_with_its_value_function_line_caller_and_order():
    r = run()
    psc, arr, ccr3 = (writes_to(r, a) for a in (0x40000028, 0x4000002C, 0x4000003C))
    assert [w.value for w in psc] == [47] and [w.value for w in arr] == [999] and [w.value for w in ccr3] == [250]
    assert psc[0].function == "timer_start" and psc[0].line == line_of("t->PSC = c->prescaler;")
    assert psc[0].caller == "main" and psc[0].caller_line == line_of("timer_start(TIM2, &cadence);")
    assert psc[0].seq < arr[0].seq < ccr3[0].seq


def test_a_polled_ready_flag_is_answered_and_kept_as_a_stub_with_its_register_and_field():
    r = run()
    stub = next(s for s in r.stubs if s.register == "RCC.CR")
    assert stub.fields == ["HSERDY"] and stub.function == "clock_init" and stub.line == line_of("while (!(RCC->CR & RCC_CR_HSERDY))")
    assert stub.answer & (1 << 17) and not stub.exhausted
    assert writes_to(r, 0x40021058), "the run went on past the poll"


def test_the_run_stops_at_the_main_loop():
    r = run()
    assert (r.stop, r.function) == (emulate.STOP_MAIN_LOOP, "main") and "kernel_start" in r.reached


def test_the_run_stops_where_a_named_scheduler_starts():
    r = run(stop_at=("kernel_start",))
    assert (r.stop, r.detail, r.function) == (emulate.STOP_SCHEDULER, "kernel_start", "kernel_start")


def test_the_run_stops_at_a_wait_for_interrupt(tmp_path):
    r = run(patched(tmp_path, "sleep"))
    assert (r.stop, r.function) == (emulate.STOP_WFI, "main")


def test_a_loop_on_memory_that_no_peripheral_ends_stops_as_waits(tmp_path):
    r = run(patched(tmp_path, "spin"))
    assert r.stop == emulate.STOP_WAITS and "reads no peripheral" in r.detail and r.function == "main"


def test_a_poll_that_no_tried_value_ends_stops_as_waits_and_names_its_register(tmp_path):
    r = run(patched(tmp_path, "stuck"))
    assert r.stop == emulate.STOP_WAITS and "TIM2.CNT" in r.detail
    assert any(s.register == "TIM2.CNT" and s.exhausted for s in r.stubs)


def test_a_jump_to_nowhere_stops_as_a_fault(tmp_path):
    r = run(patched(tmp_path, "fault"))
    assert r.stop == emulate.STOP_FAULT


def test_the_instruction_budget_stops_the_run():
    r = run(budget=40)
    assert r.stop == emulate.STOP_BUDGET and r.instructions == 40


def test_the_run_log_holds_every_write_with_its_register_name():
    r = run()
    log = emulate.log(r, {x.addr: x.name for x in model()})
    assert len(log["writes"]) == len(r.writes) and log["stop"] == emulate.STOP_MAIN_LOOP
    assert {"register": "TIM2.PSC", "value": "0x2f"}.items() <= next(w for w in log["writes"] if w["register"] == "TIM2.PSC").items()


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("wicket")
    t = fx.make(root)
    a = readers.build(t["roots"], t["request"], root / "store-a")
    request_b = dict(t["request"], images=[dict(t["request"]["images"][0], outputs=str(t["build_b"]))])
    b = readers.build(t["roots"], request_b, root / "store-b")
    plain = fx.make(root / "plain", emulate=False)
    static = readers.build(plain["roots"], plain["request"], root / "store-plain")
    return {"a": a, "b": b, "static": static}


def use(store: st.Store, address: str) -> dict:
    return store.by_address[address][0]


def test_emulated_values_fill_the_gaps_the_static_reading_left(made):
    a, static = made["a"], made["static"]
    for address, value in (("use:wicket:pin:PA0#function", "gpio"), ("use:wicket:pin:PA0#direction", "in"),
                           ("use:wicket:pin:PB3#signal", "AF7"), ("use:wicket:pin:PC14#drive", "push-pull"),
                           ("use:wicket:irq:TIM2#enabled", True), ("use:wicket:irq:TIM2#priority", 3)):
        before = static.by_address.get(address, [{"status": None}])[0]
        assert before["status"] in ("gap", None), address
        line = use(a, address)
        assert (line["status"], line["v"]["value"], line["v"]["how"]) == ("held", value, "emulated-init"), address
        assert {"src": "src:out:emulator-log", "key": line["cites"][0]["key"]} in line["cites"]


def test_the_timer_join_reaches_prescaler_period_and_pulse(made):
    a = made["a"]
    assert use(a, "use:wicket:periph:TIM2#prescaler")["v"]["value"] == 47
    assert use(a, "use:wicket:periph:TIM2#period")["v"]["value"] == 999
    pulse = use(a, "use:wicket:periph:TIM2#parameter.CCR3")
    assert pulse["v"]["value"] == 250 and {"src": "src:file:fw:Core/Src/main.c", "line": line_of("t->CCR3 = c->pulse;")} in pulse["cites"]
    assert {"src": "src:file:fw:Core/Src/main.c", "line": line_of("timer_start(TIM2, &cadence);")} in pulse["cites"]


def test_an_inferred_line_the_run_agrees_with_carries_the_emulated_register(made):
    a, static = made["a"], made["static"]
    before, after = use(static, "use:wicket:pin:PC14#function"), use(a, "use:wicket:pin:PC14#function")
    assert before["v"]["how"] == after["v"]["how"] == "init-code" and before["v"]["value"] == after["v"]["value"] == "gpio"
    assert "use:wicket:periph:GPIOC#parameter.MODER" in after["premises"] and "stated" not in after["v"]
    assert any(c["src"] == "src:out:emulator-log" for c in after["cites"])


def test_a_disagreement_keeps_the_static_value_and_states_the_emulated_one(made):
    a = made["a"]
    line = use(a, "use:wicket:pin:PC14#pull")
    assert (line["v"]["value"], line["v"]["how"]) == ("up", "init-code")
    assert line["v"]["stated"] == [{"by": "use:wicket:periph:GPIOC#parameter.PUPDR", "value": "down"}]
    found = [f for f in a.findings if f["rule"] == "use-vs-stated"]
    assert [f["subject"] for f in found] == [["use:wicket:periph:GPIOC#parameter.PUPDR", "use:wicket:pin:PC14#pull"]]
    assert found[0]["state"] == "not-run"


def test_an_emulated_line_is_inferred_and_proposed_and_the_store_checks_clean(made):
    a = made["a"]
    lines = [f for f in a.select(kind="use") if f["v"].get("how") == "emulated-init"]
    assert lines and all(f["v"]["basis"] == "inferred" and f["prov"] == "proposed" for f in lines)
    assert st.check(a) == []


def test_the_emulator_log_is_a_reader_made_output_of_the_whole_input_set(made):
    a = made["a"]
    log = a.sources["src:out:emulator-log"]
    assert (log["kind"], log["role"], log["made_by"], log["from"]) == ("output", "emulator-log", "reader", "src:set:all")
    assert "src:out:emulator-log" in a.manifest["images"][0]["outputs"]
    assert "emulate" in {r["name"] for r in a.manifest["readers"]}
    assert a.cost["build"]["emulate"]["how"] == "measured"


def test_two_builds_in_two_folders_give_the_same_store(made):
    assert made["a"].manifest["content"] == made["b"].manifest["content"]


def test_with_emulation_switched_off_the_reader_writes_no_emulated_line(made):
    static = made["static"]
    assert not [f for f in static.select(kind="use") if f["v"].get("how") == "emulated-init"]
    assert "src:out:emulator-log" not in static.sources and "emulate" not in {r["name"] for r in static.manifest["readers"]}


def test_a_copy_of_the_image_runs_the_same(tmp_path):
    copy = tmp_path / "copy.elf"
    shutil.copy(ELF, copy)
    one, two = run(), run(copy)
    assert [(w.addr, w.value, w.line) for w in one.writes] == [(w.addr, w.value, w.line) for w in two.writes]


def a_run(**kw) -> emulate.Run:
    return dataclasses.replace(emulate.Run(emulate.STOP_MAIN_LOOP, "", 0, "main", None, 1, 10, 0.0, [], [], {}, {}, [], []), **kw)


def a_write(addr: int, value: int) -> emulate.Write:
    return emulate.Write(0, addr, 4, value, value, 0, "f", None, 1)


GATE, DATA, STATUS = 0x100, 0x200, 0x204
REGISTERS = {GATE: emulate.Register(GATE, "RCC.ENR", 0, []), DATA: emulate.Register(DATA, "TIM2.PSC", 0, []),
             STATUS: emulate.Register(STATUS, "TIM2.SR", 0, []), 0x104: emulate.Register(0x104, "RCC.AHB1RSTR", 0, [])}


@pytest.mark.parametrize("change, says", [
    ({"writes": [a_write(GATE, 1), a_write(DATA, 7)]}, ""),
    ({"writes": [a_write(DATA, 7)]}, "with its clock off: TIM2.PSC"),
    ({"stop": emulate.STOP_WAITS}, "stopped before the main loop"),
    ({"stubs": [emulate.Stub(STATUS, "TIM2.SR", [], 0, 1, 2, 0, "f", None, 1)]}, "guessed value: TIM2.SR"),
    ({"reads": [STATUS]}, "changes by itself: TIM2.SR"),
    ({"unmapped": [{"addr": 1}]}, "no peripheral or region"),
    ({"writes": [a_write(0x104, 1)]}, "reset peripherals")])
def test_every_step_the_emulator_does_not_model_is_named(change, says):
    why = emulate.unmodelled(a_run(**change), REGISTERS, {GATE}, {DATA: (GATE, 1)})
    assert (why == []) if not says else (len(why) == 1 and says in why[0])
    assert "not known whether" in emulate.unmodelled(a_run(writes=[a_write(DATA, 7)]), REGISTERS, set(), {DATA: None})[0]


def test_a_proposed_value_says_which_step_was_guessed_and_a_store_keeps_the_list(made):
    line = use(made["a"], "use:wicket:irq:TIM2#priority")
    assert line["basis"]["by"] == "emulate" and "guessed value: RCC." in line["basis"]["text"]


def test_a_value_is_read_only_when_every_step_was_modelled_and_the_contract_allows_it(tmp_path, monkeypatch):
    t = fx.make(tmp_path)
    allowed = copy.deepcopy(st.contract())
    allowed["how"]["inferred_only"].remove("emulated-init")
    monkeypatch.setattr(st, "contract", lambda: allowed)
    guessed = readers.build(t["roots"], t["request"], tmp_path / "guessed")
    assert use(guessed, "use:wicket:irq:TIM2#priority")["prov"] == "proposed"
    monkeypatch.setattr(emulate, "unmodelled", lambda *a: [])
    line = use(readers.build(t["roots"], t["request"], tmp_path / "modelled"), "use:wicket:irq:TIM2#priority")
    assert (line["v"]["basis"], line["prov"], "basis" in line) == ("read", "deterministic", False)


def test_without_the_emulator_the_gaps_say_it_did_not_run(tmp_path, monkeypatch):
    monkeypatch.setattr(emulate, "available", lambda: False)
    t = fx.make(tmp_path)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    reasons = [f["gap"]["reason"] for f in store.select(kind="use") if f["status"] == "gap"]
    assert any("not installed" in r for r in reasons) and "src:out:emulator-log" not in store.sources and st.check(store) == []


def test_an_image_the_emulator_cannot_load_is_read_from_its_source(tmp_path, monkeypatch):
    def broken(*a, **kw):
        raise ValueError("no such segment")
    monkeypatch.setattr(emulate, "run", broken)
    t = fx.make(tmp_path)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == [] and "the emulator failed" in (tmp_path / "store" / st.IMPORT).read_text()
