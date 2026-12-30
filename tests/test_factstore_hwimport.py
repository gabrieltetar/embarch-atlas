from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture
import factstore_translation as tl
from embarch_atlas.factstore import hwimport, padlook, readers
from embarch_atlas.factstore import store as st
from embarch_atlas.factstore.ledger import Ledger, file_hash

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas" / "factstore"
CHIP = "chip:stm32l432"


def validator(name: str) -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(json.loads((SCHEMAS / f"{name}.schema.json").read_text()))


@pytest.fixture()
def made(tmp_path):
    t = tl.make(tmp_path)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    return t, store, json.loads((tmp_path / "store" / readers.IMPORT).read_text())


def fact(store: st.Store, address: str) -> dict:
    found = store.get(address)
    assert found is not None, address
    return found


def unhomed(imported: dict, field: str) -> list[dict]:
    return [r for r in imported["unhomed"] if r["field"] == field]


def test_a_hardware_only_store_meets_the_contract_and_its_schemas(made):
    t, store, _ = made
    assert st.check(store) == []
    errors = [e.message for f in store.facts for e in validator("fact").iter_errors(f)]
    errors += [e.message for s in store.sources.values() for e in validator("source").iter_errors(s)]
    errors += [e.message for e in validator("store").iter_errors(store.manifest)]
    errors += [e.message for e in validator("cost").iter_errors(store.cost)]
    assert errors == []
    image = store.image("img:probe")
    assert image["built"] is False and image["unbuilt"] == "hardware planes only" and image["part"] == "part:top:U1"
    assert {r["name"]: (r.get("imported") or {}).get("from") for r in store.manifest["readers"]} == {
        "board": str(t["atlas"]), "silicon": str(t["atlas"]), "knowledge": str(t["atlas"]), "product": str(t["atlas"]), "rules": None}
    assert {k: v["how"] for k, v in store.cost["build"].items()} == {
        "board": "imported", "silicon": "imported", "knowledge": "imported", "product": "imported", "rules": "measured", "globs": "measured"}


def test_every_imported_fact_carries_its_document_its_translation_file_and_the_import_mark(made):
    _, store, _ = made
    imported = [f for f in store.facts if f.get("imported")]
    # the engineer's own statements cite the file they are in; a circuit claim rests on the facts it is read from
    assert {f["a"] for f in store.facts if not f.get("imported")} == {"note:top:feed.VCC.Base", "rel:top:drives.U2.1"}
    for f in imported:
        kinds = {store.sources[s]["kind"] for s in f["deps"]}
        assert {"translation"} <= kinds and f["imported"]["src"] in f["deps"]
        assert kinds & {"document", "translation"} == kinds
    netlist = store.sources["src:tr:atlas:boards/Top/netlist.json"]
    assert netlist["version"] == tl.sha((Path(netlist["root"] and made[0]["atlas"]) / netlist["path"]).read_bytes())
    assert netlist["of"] == ["src:doc:top.schematic"]
    top = store.sources["src:doc:top.schematic"]
    assert top["path"] == "embarch/hardware/Kelp Top Rev2.pdf" and top["version"] == tl.sha(b"top schematic")
    assert store.sources["src:tr:atlas:boards/Base/netlist.json"]["label"] == "embarch-atlas 0.1.0, schematic run from a branch"


def test_provenance_is_the_translations_and_an_unverified_record_is_proposed(made):
    _, store, _ = made
    assert fact(store, "limit:qx7781:qx7781.abs.VDD")["prov"] == "llm-verified"
    assert fact(store, "limit:qx7781:qx7781.ec.DRIFT")["prov"] == "proposed"
    assert fact(store, "says:qx7781:qx7781.fig.f1")["prov"] == "proposed"
    assert fact(store, "pad:top:U1:5")["prov"] == "proposed"
    assert fact(store, "pad:top:U1:1")["prov"] == "deterministic"
    mate = fact(store, "mate:top:J1:2")
    assert mate["prov"] == "engineer-declared" and mate["basis"]["on"] == "2031-05-06"


def test_the_chip_is_the_one_the_config_names_and_a_part_keeps_the_mpn_its_translation_holds(made):
    _, store, _ = made
    chip = fact(store, CHIP)
    assert chip["v"] == {"part": tl.MCU, "family": "STM32L432", "core": "CM4"}
    part = fact(store, "part:top:U1")
    assert part["v"]["mpn"] == tl.MCU_MPN and part["v"]["chip"] == CHIP
    assert fact(store, "pad:top:U1:2")["v"]["chip_pin"] == "pin:stm32l432:PB3"
    assert fact(store, "pin:stm32l432:PB3")["cites"] == [{"page": 2, "src": "src:doc:top.schematic"}]
    assert fact(store, "part:top:U2")["v"]["type"] == "type:qx7781"
    assert fact(store, "type:qx7781")["v"] == {"name": "QX7781", "mpn": ["QX7781", tl.SENSOR_MPN]}


def test_values_become_quantities_only_where_the_class_and_the_text_say_so():
    q = st.quantity
    assert hwimport.component_value("R1", "4K7") == q("4.7 kOhm")
    assert hwimport.component_value("R9", "100kR") == q("100 kOhm")
    assert hwimport.component_value("R9", "0mR") == q("0 Ohm")
    assert hwimport.component_value("R9", "10kΩ") == q("10 kOhm")
    assert hwimport.component_value("C1", "4.7µF") == q("4.7 uF")
    assert hwimport.component_value("L2", "10uH") == q("10 uH")
    assert hwimport.component_value("F1", "750mR") is None
    assert hwimport.component_value("L3", "43mR") is None
    assert hwimport.component_value("Y1", "KX-7 32.768KHz") is None
    assert hwimport.quantity_of(-0.3, "V") == q("-0.3 V")
    assert hwimport.quantity_of(12.5, "µA") == q("12.5 uA")
    assert hwimport.quantity_of(8, "ppm/°C") == q("8 ppm/degC")
    assert hwimport.quantity_of(40, "°C/W") is None


def test_a_field_the_contract_has_no_home_for_is_listed_not_dropped(made):
    _, store, imported = made
    assert fact(store, "limit:qx7781:qx7781.abs.VDD")["v"] == {"of": "type:qx7781", "param": "Supply voltage", "min": st.quantity("-0.3 V"),
                                                              "max": st.quantity("4.2 V")}
    assert unhomed(imported, "limit.sym")[0]["count"] == 3
    assert unhomed(imported, "typ (no quantity in the contract's units)")[0]["example"] == "40 °C/W"
    assert unhomed(imported, "check (no kind of the contract holds it)")[0]["count"] == 1
    assert unhomed(imported, "bus (no kind of the contract holds it)")[0]["count"] == 1
    assert unhomed(imported, "figure (no text: the figure was not read)")[0]["count"] == 1
    assert unhomed(imported, "footprint")[0]["where"] == "boards/*/bom.json"
    assert unhomed(imported, "power_feeds (a net the import does not hold, or no source)") == []
    assert unhomed(imported, "components.*.pins.*.crosscheck=disagree")[0]["example"] == "U2-3"


def test_a_twin_record_keeps_the_stronger_provenance_and_lists_the_other(made):
    _, store, imported = made
    treg = fact(store, "treg:qx7781:qx7781.reg.CTRL")
    assert treg["prov"] == "deterministic" and treg["v"]["address"] == "0x10" and treg["v"]["reset"] == "0x1"
    assert treg["v"]["fields"] == {"MODE": {"lsb": 0, "width": 3, "access": "rw", "reset": "0b001", "text": "operating mode",
                                            "values": {"off": 0, "single": 1, "continuous": 2}}}
    twins = [r for r in imported["unhomed"] if "twin" in r["field"]]
    assert {(r["where"], r["count"]) for r in twins} == {("docs/*/records/register.jsonl", 1), ("docs/*/records/field.jsonl", 1)}


def test_svd_registers_take_their_offset_from_the_peripheral_base(made):
    _, store, _ = made
    assert fact(store, "reg:stm32l432:TIM2:PSC")["v"] == {"periph": "periph:stm32l432:TIM2", "name": "PSC", "offset": "0x28",
                                                          "reset": "0x0", "width": 32}
    assert fact(store, "field:stm32l432:RCC:APB1ENR1:TIM2EN")["v"]["values"] == {"B_0x0": 0, "B_0x1": 1}
    assert fact(store, "field:stm32l432:TIM2:PSC:PSC")["v"]["width"] == 16
    assert fact(store, "irq:stm32l432:TIM2")["v"]["number"] == 28
    assert fact(store, "trait:stm32l432:rm0394.rule.tim.psc")["v"]["chip"] == CHIP


def test_a_mirrored_connector_mates_pin_n_with_its_mirror(made):
    _, store, _ = made
    assert [fact(store, f"mate:top:J1:{n}")["v"]["to"] for n in (1, 2, 3, 4)] == [f"pad:base:J2:{n}" for n in (4, 3, 2, 1)]


def test_a_part_with_no_value_takes_its_bom_comment_as_its_text(made):
    _, store, imported = made
    crystal = fact(store, "part:top:Y2")
    assert crystal["v"]["text"] == "32.768kHz" and "src:tr:atlas:boards/Top/bom.json" in crystal["deps"]
    assert fact(store, "part:top:C1")["v"]["text"] == "100nF"
    assert unhomed(imported, "comment (the netlist's value is the part's text)")[0]["example"] == "100n X7R"


def test_a_missing_pad_name_is_taken_from_pin_names_as_proposed(made):
    _, store, imported = made
    pad = fact(store, "pad:top:U1:4")
    assert pad["v"]["name"] == "VSS" and pad["prov"] == "proposed" and "src:tr:atlas:boards/Top/pin_names.json" in pad["deps"]


def test_the_product_plane_and_the_coverage_rows(made):
    _, store, _ = made
    assert fact(store, "req:prd.sample-rate")["v"]["text"] == "The probe samples once a minute"
    rows = {(r["kind"], r["of"]) for r in store.manifest["coverage"]}
    assert {("part", "board:top"), ("pad", "board:base"), ("reg", CHIP), ("periph", CHIP)} <= rows


def test_documents_shared_with_another_translation_resolve_to_this_projects_copy(tmp_path):
    t = tl.make(tmp_path, shared=True)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    rm = store.sources["src:doc:rm0394@1"]
    assert rm["path"] == "embarch/hardware/datasheets/rm0394.pdf" and rm["root"] == "fw"
    trait = fact(store, "trait:stm32l432:rm0394.rule.tim.psc")
    assert trait["imported"]["src"] == "src:tr:atlas-other:docs/rm0394@1/records/rule.jsonl"
    silicon = next(r for r in store.manifest["readers"] if r["name"] == "silicon")
    assert silicon["imported"]["from"] == f"{t['atlas']} + {tmp_path / 'other-atlas'}"
    checked = json.loads((tmp_path / "store" / readers.IMPORT).read_text())["documents"]
    assert all(d["same"] for d in checked) and {d["source"] for d in checked} >= {"src:doc:rm0394@1"}


def test_a_changed_translation_file_stales_only_what_came_from_it(made, tmp_path):
    t, store, _ = made
    path = t["atlas"] / "docs" / "qx7781@B" / "records" / "limit.jsonl"
    path.write_text(path.read_text().replace("4.2", "4.3"))
    seen = readers.versions(store, t["roots"])
    assert seen["unseen"] == []
    marks = st.marks(store, seen["versions"])
    stale = {k for k, m in marks.items() if m["mark"] == "stale"}
    assert stale == {f"limit:qx7781:{x}|*" for x in ("qx7781.abs.VDD", "qx7781.ec.IDD", "qx7781.ec.THETA", "qx7781.ec.DRIFT")}
    assert marks["limit:qx7781:qx7781.abs.VDD|*"]["files"] == ["docs/qx7781@B/records/limit.jsonl"]
    rebuilt = readers.update(store, t["roots"], tmp_path / "updated")
    assert fact(rebuilt, "limit:qx7781:qx7781.abs.VDD")["v"]["max"] == st.quantity("4.3 V") and st.check(rebuilt) == []


def test_an_unchanged_source_tree_updates_to_the_same_bytes_and_a_second_read_matches(made, tmp_path):
    t, store, _ = made
    same = readers.update(store, t["roots"], tmp_path / "same")
    again = readers.build(t["roots"], t["request"], tmp_path / "again")
    assert same.manifest["content"] == store.manifest["content"] == again.manifest["content"]
    for name in st.contract()["fact_files"] + st.contract()["content_files"]:
        assert (tmp_path / "again" / name).read_bytes() == (tmp_path / "store" / name).read_bytes()


def test_the_contract_refuses_an_import_mark_without_its_translation(made):
    _, store, _ = made
    facts = copy.deepcopy(store.facts)
    victim = next(f for f in facts if f["a"] == "part:top:R1")
    victim["deps"] = [d for d in victim["deps"] if not d.startswith("src:tr:")]
    sources = copy.deepcopy(list(store.sources.values()))
    next(s for s in sources if s["id"] == "src:tr:atlas:boards/Top/bom.json")["of"] = []
    errors = st.check(st.Store(store.manifest, sources, facts, store.findings))
    assert "part:top:R1|*: an imported fact depends on the translation it came from" in errors
    assert "src:tr:atlas:boards/Top/bom.json: a translation names the documents it was made from" in errors


def test_every_binding_module_exposes_the_reader_interface():
    for binding, name in readers.BINDINGS.items():
        mod = readers.module(binding)
        assert all(hasattr(mod, k) for k in readers.MODULE_API) and mod.NAME == binding
        assert set(mod.PLANES) == {"binding", "code"}
    with pytest.raises(ValueError):
        readers.module("arduino")


def test_an_image_with_build_outputs_is_read_by_its_binding_and_its_cost_is_measured(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    request = copy.deepcopy(t["request"])
    request["images"][0].update(outputs=str(tmp_path / "build"), unbuilt=None)
    seen = {}

    def read(ctx, image):
        seen.update(image=ctx.image_id, folder=ctx.folder, chip=ctx.hardware.chip, configs=[c["id"] for c in ctx.configs])
        return {"built": False, "outputs": [], "unbuilt": "the invented reader links nothing",
                "identity": readers.identity_of(image, "cmsis") | {"project": "probe.ioc"}}

    monkeypatch.setattr(readers.module("cmsis"), "read", read)
    store = readers.build(t["roots"], request, tmp_path / "store")
    assert seen == {"image": "img:probe", "folder": tmp_path / "build", "chip": CHIP, "configs": ["hwc:probe"]}
    assert store.cost["build"]["binding.cmsis"]["how"] == "measured"
    assert any(r["name"] == "binding.cmsis" for r in store.manifest["readers"])
    assert store.image("img:probe")["identity"]["project"] == "probe.ioc" and st.check(store) == []


def test_a_firmware_root_lists_its_dirty_files_and_leaves_the_atlas_folder_out(made, tmp_path):
    t, _, _ = made
    (t["fw"] / "main.c").write_text("int main;")
    root = readers.state_root("fw", t["fw"], "firmware")
    assert root["commit"] and [u["path"] for u in root["untracked"]] == ["main.c"]
    shutil.rmtree(t["fw"] / ".git")
    tree = readers.state_root("fw", t["fw"], "firmware")
    assert tree["commit"] is None and len(tree["tree"]) == 64


def test_the_ledger_refuses_a_fact_written_twice():
    L = Ledger()
    L.source({"id": "src:doc:x", "kind": "document", "role": "datasheet", "path": "x.pdf", "version": "0" * 64})
    L.fact(CHIP, {"part": "X", "family": "X"}, [{"src": "src:doc:x", "page": 1}])
    with pytest.raises(ValueError):
        L.fact(CHIP, {"part": "Y", "family": "X"}, [{"src": "src:doc:x", "page": 1}])
    with pytest.raises(ValueError):
        L.source({"id": "src:doc:x", "kind": "document", "role": "datasheet", "path": "y.pdf", "version": "0" * 64})


def test_mcu_pads_join_a_pin_table_by_name_or_port_pin_and_the_rest_are_listed(tmp_path):
    t = tl.make(tmp_path)
    ds = t["atlas"] / "docs" / "stm32l432kb@3"
    digest = tl.document(t["hardware"], "datasheets/stm32l432kb.pdf", "mcu datasheet")
    tl.put(ds / "doc.json", {"doc_id": "stm32l432kb@3", "file": "stm32l432kb.pdf", "kind": "datasheet", "part": "STM32L432xB", "rev": "3",
                             "sha256": digest, "title": "mcu datasheet", "tool": tl.TOOL})
    tl.lines(ds / "records" / "pin.jsonl", [tl.record("stm32l432kb@3", "pin", f"stm32l432kb.pin.{n}", name=n, pin=[k], dir="io")
                                            for k, n in enumerate(["PA0", "PB3", "PC14 [PC15]"], 1)])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    assert fact(store, "pad:top:U1:2")["v"]["chip_pin"] == "pin:stm32l432:PB3"
    assert fact(store, "pad:top:U1:5")["v"]["chip_pin"] == f"pin:stm32l432:{st.esc('PC14 [PC15]')}"
    assert "chip_pin" not in fact(store, "pad:top:U1:3")["v"]
    assert fact(store, "pin:stm32l432:PB3")["cites"] == [{"page": 4, "src": "src:doc:stm32l432kb@3"}]
    listed = unhomed(json.loads((tmp_path / "store" / readers.IMPORT).read_text()),
                     "components.*.pins.*.name (no pin of that name in the chip's pin table)")
    assert listed[0]["count"] == 2 and listed[0]["example"] == "U1-3=VDD"


def test_a_translated_document_missing_from_the_inventory_is_found_in_a_subfolder_of_the_sources(tmp_path):
    t = tl.make(tmp_path)
    inventory = t["atlas"] / "inventory" / "manifest.json"
    listed = json.loads(inventory.read_text())
    tl.put(inventory, {"documents": [d for d in listed["documents"] if not d["file"].startswith("datasheets/")]})
    (t["hardware"] / "datasheets" / "vendor").mkdir()
    (t["hardware"] / "datasheets" / "rm0394.pdf").rename(t["hardware"] / "datasheets" / "vendor" / "rm0394.pdf")
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert store.sources["src:doc:qx7781@B"]["path"] == "embarch/hardware/datasheets/qx7781.pdf"
    assert store.sources["src:doc:rm0394@1"]["path"] == "embarch/hardware/datasheets/vendor/rm0394.pdf"
    seen = readers.versions(store, t["roots"])
    assert seen["unseen"] == []
    marks = st.marks(store, seen["versions"], seen["unseen"], seen["new"])
    assert marks["limit:qx7781:qx7781.abs.VDD|*"]["mark"] == "fresh"
    assert all(d["same"] for d in json.loads((tmp_path / "store" / readers.IMPORT).read_text())["documents"])


def built_image(monkeypatch, seen: dict) -> None:
    def read(ctx, image):
        seen.update(folder=ctx.folder)
        return {"built": False, "outputs": [], "unbuilt": "the invented reader links nothing",
                "identity": readers.identity_of(image, "cmsis") | {"project": "probe.ioc"}}

    monkeypatch.setattr(readers.module("cmsis"), "read", read)


def next_commit(fw: Path) -> None:
    (fw / "main.c").write_text("int main;")
    subprocess.run(["git", "-C", str(fw), "add", "main.c"], check=True)
    subprocess.run(["git", "-C", str(fw), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "next"], check=True)


def test_an_update_to_a_new_commit_carries_the_new_requests_label_outputs_and_recipe(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    seen: dict = {}
    built_image(monkeypatch, seen)
    first = copy.deepcopy(t["request"])
    first["images"][0].update(outputs=str(tmp_path / "build-head"), unbuilt=None, recipe={"by": "atlas", "steps": ["make head"]})
    store = readers.build(t["roots"], first, tmp_path / "store")
    next_commit(t["fw"])
    second = copy.deepcopy(first)
    second["label"] = "next"
    second["images"][0].update(outputs=str(tmp_path / "build-next"), recipe={"by": "atlas", "steps": ["make next"]})
    updated = readers.update(store, t["roots"], tmp_path / "updated", second)
    assert seen["folder"] == tmp_path / "build-next"
    assert updated.manifest["state"]["label"] == "next" and updated.manifest["state"]["id"] != store.manifest["state"]["id"]
    assert updated.image("img:probe")["identity"]["recipe"]["steps"] == ["make next"]
    assert json.loads((tmp_path / "updated" / readers.REQUEST).read_text())["label"] == "next"
    assert st.check(updated) == []


def test_an_update_with_an_equal_request_and_no_moved_source_copies_the_store_and_measures_the_update(made, tmp_path):
    t, store, _ = made
    same = readers.update(store, t["roots"], tmp_path / "same", copy.deepcopy(t["request"]))
    assert same.manifest["content"] == store.manifest["content"]
    assert same.cost["update"]["versions"]["how"] == "measured" and same.cost["build"] == store.cost["build"]
    relabelled = dict(copy.deepcopy(t["request"]), label="tip")
    moved = readers.update(store, t["roots"], tmp_path / "relabelled", relabelled)
    assert moved.manifest["state"]["label"] == "tip" and moved.cost["update"]["rules"]["how"] == "measured"


def test_the_update_command_takes_the_new_states_request(made, tmp_path):
    t, _, _ = made
    request = tmp_path / "next.json"
    request.write_text(json.dumps(dict(t["request"], label="next")))
    roots = [f"{k}={v}" for k, v in t["roots"].items()]
    args = ["update", "--store", str(tmp_path / "store"), "--out", str(tmp_path / "cli"), "--request", str(request)]
    assert readers.main(args + [x for r in roots for x in ("--root", r)]) == 0
    assert st.Store.load(tmp_path / "cli").manifest["state"]["label"] == "next"


def test_a_root_marked_no_git_is_hashed_as_a_tree_and_git_is_never_run_in_it(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    calls: list[list[str]] = []
    real = subprocess.run

    def run(cmd, *args, **kwargs):
        calls.append([str(x) for x in cmd])
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(readers.subprocess, "run", run)
    request = dict(copy.deepcopy(t["request"]), state={"no_git": ["fw"]})
    store = readers.build(t["roots"], request, tmp_path / "store")
    root = store.manifest["state"]["roots"][0]
    assert root["commit"] is None and root["tree"] == readers.tree_hash(t["fw"], readers.EXCLUDE)
    assert not any(c[0] == "git" for c in calls) and st.check(store) == []
    readers.update(store, t["roots"], tmp_path / "updated")
    assert not any(c[0] == "git" for c in calls)


def test_every_git_call_of_the_skeleton_refuses_every_transport(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    seen: list[dict] = []
    real = subprocess.run

    def run(cmd, *args, **kwargs):
        seen.append(dict(kwargs.get("env") or {}))
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(readers.subprocess, "run", run)
    root = readers.state_root("fw", t["fw"], "firmware")
    assert root["commit"] and len(seen) == 2 and all(e.get("GIT_ALLOW_PROTOCOL") == "none" for e in seen)


def test_a_bindings_cost_keeps_each_images_seconds_and_sums_them(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    built_image(monkeypatch, {})
    request = copy.deepcopy(t["request"])
    request["images"][0].update(outputs=str(tmp_path / "build"), unbuilt=None)
    request["images"].append(dict(copy.deepcopy(request["images"][0]), name="bootloader", role="bootloader"))
    store = readers.build(t["roots"], request, tmp_path / "store")
    row = store.cost["build"]["binding.cmsis"]
    assert set(row["images"]) == {"img:probe", "img:bootloader"} and row["how"] == "measured"
    assert row["seconds"] == round(sum(x["seconds"] for x in row["images"].values()), 3)
    validator("cost").validate(store.cost)


def image_with_sources(monkeypatch, fw: Path) -> None:
    def read(ctx, image):
        L = ctx.ledger
        files = [L.source({"id": f"src:fw:{p}", "kind": "file", "role": "tu", "path": p, "root": "fw", "version": file_hash(fw / p)})
                 for p in ("src/main.c", "src/board/pins.h")]
        inner = L.set_source("src:set:probe:sources", "sources", files, ["fw:src/*.c", "fw:src/*.h"])
        L.set_source("src:set:probe:all", "all", [inner], ["fw:src/*", "fw:probe.ld"])
        return {"built": False, "outputs": [], "unbuilt": "the invented reader links nothing",
                "identity": readers.identity_of(image, "cmsis") | {"project": "probe.ioc"}}

    monkeypatch.setattr(readers.module("cmsis"), "read", read)
    for p in ("src/main.c", "src/board/pins.h"):
        (fw / p).parent.mkdir(parents=True, exist_ok=True)
        (fw / p).write_text(f"/* {p} */")


def test_an_unedited_tree_gives_no_new_file_and_one_added_under_a_glob_gives_exactly_that_one(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    image_with_sources(monkeypatch, t["fw"])
    for p in ("src/board/unused.h", "src/notes.txt", "src/build/gen.c", "README.md", "src/.git/x.c"):
        (t["fw"] / p).parent.mkdir(parents=True, exist_ok=True)
        (t["fw"] / p).write_text(p)
    request = copy.deepcopy(t["request"])
    request["images"][0].update(outputs=str(t["fw"] / "src" / "build"), unbuilt=None)
    store = readers.build(t["roots"], request, tmp_path / "store")
    assert store.build["globs"]["fw:src/*.h"] == ["src/board/pins.h", "src/board/unused.h"]
    validator("build").validate(store.build)
    assert readers.versions(store, t["roots"])["new"] == []
    (t["fw"] / "src" / "build" / "more.c").write_text("generated")
    (t["fw"] / "src" / "board" / "added.h").write_text("added")
    seen = readers.versions(store, t["roots"])
    assert seen["new"] == [{"root": "fw", "path": "src/board/added.h"}] and readers.moved(store, seen)
    validator("versions").validate(seen)
    marks = st.marks(store, seen["versions"], seen["unseen"], seen["new"])
    assert all(m["mark"] == "fresh" for m in marks.values())
    (t["fw"] / "probe.ld").write_text("MEMORY {}")
    assert [n["path"] for n in readers.versions(store, t["roots"])["new"]] == ["probe.ld", "src/board/added.h"]


def test_a_second_build_in_another_folder_has_the_same_content_and_neither_lists_the_others_build_as_new(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    image_with_sources(monkeypatch, t["fw"])
    stores = []
    for side in ("a", "b"):
        request = copy.deepcopy(t["request"])
        request["images"][0].update(outputs=str(tmp_path / f"build-{side}"), unbuilt=None)
        (tmp_path / f"build-{side}").mkdir()
        (tmp_path / f"build-{side}" / "zephyr.c").write_text(side)
        stores.append(readers.build(t["roots"], request, tmp_path / side))
    a, b = stores
    assert a.manifest["content"] == b.manifest["content"]
    assert readers.versions(a, t["roots"])["new"] == [] and readers.versions(b, t["roots"])["new"] == []


def test_versions_hashes_a_set_whose_member_is_a_set_from_that_members_version_now(tmp_path, monkeypatch):
    t = tl.make(tmp_path)
    image_with_sources(monkeypatch, t["fw"])
    request = copy.deepcopy(t["request"])
    request["images"][0].update(outputs=str(t["fw"] / "build"), unbuilt=None)
    store = readers.build(t["roots"], request, tmp_path / "store")
    (t["fw"] / "src" / "main.c").write_text("int edited;")
    seen = readers.versions(store, t["roots"])["versions"]
    inner = {"members": ["src:fw:src/board/pins.h", "src:fw:src/main.c"]}
    now = {"src:fw:src/board/pins.h": store.sources["src:fw:src/board/pins.h"], "src:fw:src/main.c": {"version": seen["src:fw:src/main.c"]}}
    assert seen["src:set:probe:sources"] == st.set_version(now, inner)
    assert seen["src:set:probe:all"] == st.set_version({"src:set:probe:sources": {"version": seen["src:set:probe:sources"]}},
                                                       {"members": ["src:set:probe:sources"]})


def test_a_types_name_and_mpns_come_from_its_translation_and_board_parts_join_it_by_mpn_or_base_prefix(tmp_path):
    t = tl.make(tmp_path)
    netlist = t["atlas"] / "boards" / "Top" / "netlist.json"
    held = json.loads(netlist.read_text())
    held["components"]["U3"] = tl.component({"1": tl.pin("SDA", "SENSE")}, mpn="LMX2210ATR")
    held["components"]["U4"] = tl.component({"1": tl.pin("SDA", "SENSE")}, mpn="LMX2210B-TR7")
    held["components"]["U5"] = tl.component({"1": tl.pin("SDA", "SENSE")}, mpn="LMX221")
    tl.put(netlist, held)
    digest = tl.document(t["hardware"], "datasheets/LMX2210ATR.pdf", "lmx datasheet")
    ds = t["atlas"] / "docs" / "lmx2210@C"
    tl.put(ds / "doc.json", {"doc_id": "lmx2210@C", "file": "LMX2210ATR.pdf", "kind": "datasheet", "part": "X2210ATR", "rev": "C",
                             "sha256": digest, "title": "LMX2210 low-noise bridge sensor", "tool": tl.TOOL})
    (ds / "card.md").write_text("# LMX2210 card\n\naka: LMX2210, LMX2210ATR, LMX2210CTR, I2C, bridge sensor\n", encoding="utf-8")
    tl.lines(ds / "records" / "limit.jsonl", [tl.record("lmx2210@C", "limit", "lmx2210.abs.VDD", group="abs", sym="VDD",
                                                        param="Supply voltage", max=3.6, unit="V")])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    kind = fact(store, "type:lmx2210")
    assert kind["v"] == {"name": "LMX2210", "mpn": ["LMX2210", "LMX2210ATR", "LMX2210CTR"]}
    assert "src:tr:atlas:docs/lmx2210@C/card.md" in kind["deps"]
    exact, prefix, short = (fact(store, f"part:top:{r}") for r in ("U3", "U4", "U5"))
    assert (exact["v"]["type"], exact["v"]["type_by"], exact["prov"]) == ("type:lmx2210", "mpn", "deterministic")
    assert (prefix["v"]["type"], prefix["v"]["type_by"], prefix["prov"]) == ("type:lmx2210", "prefix", "proposed")
    assert "type" not in short["v"] and "type_by" not in short["v"]
    assert fact(store, "limit:lmx2210:lmx2210.abs.VDD")["v"]["of"] == exact["v"]["type"]


def clocked(t: dict, enables: bool = True) -> None:
    svd = t["atlas"] / "docs" / "stm32l432-svd"
    peripherals = json.loads((svd / "peripherals.json").read_text())
    peripherals["peripherals"]["CLOCK"] = {"base": "0x40000000", "derived_from": None, "desc": "clock", "group": "CLOCK", "irqs": [],
                                           "registers": 2, "size": "0x1000", "slice": "s/CLOCK.md"}
    peripherals["peripherals"]["TIM2"]["base"] = "0x40001000"
    tl.put(svd / "peripherals.json", peripherals)
    reg = lambda name, addr, **x: tl.record("stm32l432-svd", "register", f"stm32l432.reg.{name}", "deterministic", None, addr=addr,
                                            name=name.split(".")[1], reset="0x00000000", width=32, src="svd", note=None, q=None, **x)
    field = lambda rid, bits, desc, enum=None: tl.record("stm32l432-svd", "field", rid, "deterministic", None, reg=rid.rsplit(".", 1)[0],
                                                         name=rid.rsplit(".", 1)[1], bits=bits, enum=enum, desc=desc, src="svd", note=None, q=None)
    regs = [reg("TIM2.PSC", "0x40001028"), reg("RCC.CR", "0x40021000"), reg("CLOCK.LFCLKSRC", "0x40000518"),
            reg("CLOCK.HFCLKSTAT", "0x4000040c")]
    fields = [field("stm32l432.reg.TIM2.PSC.PSC", [15, 0], "prescaler value"),
              field("stm32l432.reg.RCC.CR.HSION", [8, 8], "HSI16 clock enable"),
              field("stm32l432.reg.RCC.CR.HSEON", [16, 16], "HSE clock enable"),
              field("stm32l432.reg.RCC.CR.PLLON", [24, 24], "PLL enable"),
              field("stm32l432.reg.RCC.CR.HSIKERON", [9, 9], "HSI16 always enable for peripheral kernels"),
              field("stm32l432.reg.CLOCK.LFCLKSRC.SRC", [1, 0], "Clock source",
                    {"0": "RC: 32.768 kHz RC oscillator (LFRC)", "1": "Xtal: 32.768 kHz crystal oscillator (LFXO)",
                     "2": "Synth: 32.768 kHz synthesized from HFCLK (LFSYNT)"}),
              field("stm32l432.reg.CLOCK.HFCLKSTAT.SRC", [0, 0], "Source of HFCLK",
                    {"0": "RC: 64 MHz internal oscillator (HFINT)", "1": "Xtal: 64 MHz crystal oscillator (HFXO)"})]
    if enables:
        regs += [reg("RCC.APB1ENR1", "0x40021058"), reg("RCC.APB1SMENR1", "0x40021078")]
        fields += [field("stm32l432.reg.RCC.APB1ENR1.TIM2EN", [0, 0], "timer 2 enable"),
                   field("stm32l432.reg.RCC.APB1ENR1.FOOEN", [3, 3], "an enable bit of nothing"),
                   field("stm32l432.reg.RCC.APB1SMENR1.TIM2SMEN", [0, 0], "timer 2 enable in sleep")]
    tl.lines(svd / "records" / "register.jsonl", regs)
    tl.lines(svd / "records" / "field.jsonl", fields)
    ds = t["atlas"] / "docs" / "stm32l432kb@3"
    digest = tl.document(t["hardware"], "datasheets/stm32l432kb.pdf", "mcu datasheet")
    tl.put(ds / "doc.json", {"doc_id": "stm32l432kb@3", "file": "stm32l432kb.pdf", "kind": "datasheet", "part": "STM32L432xB", "rev": "3",
                             "sha256": digest, "title": "mcu datasheet", "tool": tl.TOOL})
    tl.lines(ds / "records" / "pin.jsonl", [
        tl.record("stm32l432kb@3", "pin", "stm32l432kb.pin.PA0", name="PA0", pin=[1], dir="io", af={"AF1": "TIM2_CH1", "AF7": ["USART2_CTS", "USART2_NSS"]}),
        tl.record("stm32l432kb@3", "pin", "stm32l432kb.pin.PB3", name="PB3", pin=[2], dir="io", af={"AF1": "TIM2_CH2", "XX": "JTDO"})])
    tl.lines(ds / "records" / "limit.jsonl", [
        tl.record("stm32l432kb@3", "limit", "stm32l432kb.ec.fOSC_IN", "llm-unverified", group="ec", sym="fOSC_IN",
                  param="Oscillator frequency (HSE crystal)", min=4, typ=8, max=48, unit="MHz"),
        tl.record("stm32l432kb@3", "limit", "stm32l432kb.ec.fHSI16", group="ec", sym="fHSI16", param="HSI16 frequency", min=15.88, max=16.08,
                  unit="MHz"),
        tl.record("stm32l432kb@3", "limit", "stm32l432kb.ec.both", group="ec", sym="fX", param="HSE or HFXO start-up current", max=1, unit="mA")])


def test_the_svd_gives_gates_and_clock_sources_and_a_datasheet_gives_alternate_functions_and_clock_limits(tmp_path):
    t = tl.make(tmp_path)
    clocked(t)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    assert fact(store, "gate:stm32l432:TIM2")["v"] == {"periph": "periph:stm32l432:TIM2", "field": "field:stm32l432:RCC:APB1ENR1:TIM2EN"}
    assert fact(store, "gate:stm32l432:TIM2")["cites"] == [{"src": "src:doc:stm32l432-svd", "key": "RCC.APB1ENR1.TIM2EN"}]
    assert {f["a"] for f in store.select(kind="gate")} == {"gate:stm32l432:TIM2"}
    hse, hsi = fact(store, "clk:stm32l432:HSE"), fact(store, "clk:stm32l432:HSI16")
    assert hse["v"] == {"chip": CHIP, "name": "HSE", "role": "oscillator", "enable": "field:stm32l432:RCC:CR:HSEON"}
    assert hsi["v"]["enable"] == "field:stm32l432:RCC:CR:HSION" and fact(store, "clk:stm32l432:PLL")["v"]["role"] == "pll"
    assert store.get("clk:stm32l432:HSIKER") is None
    lfclk = fact(store, "clk:stm32l432:LFCLK")
    assert lfclk["v"]["sources"] == ["clk:stm32l432:LFRC", "clk:stm32l432:LFSYNT", "clk:stm32l432:LFXO"] and lfclk["v"]["role"] == "clock"
    assert fact(store, "clk:stm32l432:HFXO")["v"]["frequency"] == st.quantity("64 MHz")
    assert fact(store, "clk:stm32l432:LFSYNT")["v"]["role"] == "synthesized"
    assert fact(store, "limit:stm32l432:stm32l432kb.ec.fOSC_IN")["v"]["clock"] == "clk:stm32l432:HSE"
    assert fact(store, "limit:stm32l432:stm32l432kb.ec.fHSI16")["v"]["clock"] == "clk:stm32l432:HSI16"
    assert "clock" not in fact(store, "limit:stm32l432:stm32l432kb.ec.both")["v"]
    pa0 = [f["v"] for f in store.select(kind="pinfn") if f["v"]["pin"] == "pin:stm32l432:PA0"]
    assert sorted((v["select"], v["signal"], v.get("periph")) for v in pa0) == [(1, "TIM2_CH1", "periph:stm32l432:TIM2"), (7, "USART2_CTS", None),
                                                                                  (7, "USART2_NSS", None)]
    assert fact(store, "pinfn:stm32l432:PA0:TIM2_CH1")["prov"] == "llm-verified"
    imported = json.loads((tmp_path / "store" / readers.IMPORT).read_text())
    assert unhomed(imported, "field (an enable bit that names no peripheral of the SVD)")[0]["example"] == "stm32l432.reg.RCC.APB1ENR1.FOOEN"
    assert unhomed(imported, "af (a key that is no function number or an empty signal)")[0]["count"] == 1


def test_a_chip_with_no_enable_register_gets_no_gate_a_trait_saying_so_and_a_full_coverage_row(tmp_path):
    t = tl.make(tmp_path)
    clocked(t, enables=False)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == [] and store.select(kind="gate") == []
    trait = fact(store, "trait:stm32l432:no-peripheral-clock-gate")
    assert trait["prov"] == "deterministic" and store.covered("gate", CHIP) is not None


def svd_records(t: dict, name: str, change) -> None:
    path = t["atlas"] / "docs" / "stm32l432-svd" / "records" / f"{name}.jsonl"
    tl.lines(path, change([json.loads(x) for x in path.read_text().splitlines()]))


def covered_kinds(store: st.Store) -> set[str]:
    return {k for k in ("reg", "field", "gate") if store.covered(k, CHIP)}


@pytest.mark.parametrize("device, part", [("abc123xx", "ABC123"), ("abc123", "ABC-123"), ("xyz9", "ABC123")])
def test_svd_registers_are_read_whatever_device_name_their_ids_carry(tmp_path, device, part):
    t = tl.make(tmp_path)
    clocked(t)
    doc = t["atlas"] / "docs" / "stm32l432-svd" / "doc.json"
    tl.put(doc, {**json.loads(doc.read_text()), "part": part})
    for name in ("register", "field"):
        svd_records(t, name, lambda rows: [{**r, **{k: r[k].replace("stm32l432.", f"{device}.", 1) for k in ("id", "reg") if k in r}} for r in rows])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    assert fact(store, "reg:stm32l432:TIM2:PSC")["imported"]["key"] == f"{device}.reg.TIM2.PSC"
    assert fact(store, "gate:stm32l432:TIM2")["v"]["field"] == "field:stm32l432:RCC:APB1ENR1:TIM2EN"
    assert covered_kinds(store) == {"reg", "field"} and store.get("trait:stm32l432:no-peripheral-clock-gate") is None


@pytest.mark.parametrize("name, change, covered", [
    ("register", lambda rows: [{**r, "addr": None} for r in rows], set()),
    ("register", lambda rows: [{**r, "addr": None} if r["name"] == "CR" else r for r in rows], set()),
    ("field", lambda rows: [{**r, "bits": None} for r in rows], {"reg"}),
    ("field", lambda rows: [{**r, "bits": None} if r["name"] == "HSION" else r for r in rows], {"reg"}),
], ids=["every register", "one register", "every field", "one field"])
def test_a_dropped_svd_record_withholds_its_kinds_coverage_and_the_no_gate_conclusion(tmp_path, name, change, covered):
    t = tl.make(tmp_path)
    clocked(t, enables=False)
    svd_records(t, name, change)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    gone = [k for k in ("field", "reg") if not store.by_kind.get(k)]
    assert [e.split(": ")[0] for e in st.check(store)] == [f"read {k} of {CHIP}" for k in gone] and covered_kinds(store) == covered
    assert store.get("trait:stm32l432:no-peripheral-clock-gate") is None


def test_a_document_whose_records_of_one_kind_were_all_dropped_is_refused_and_one_of_two_is_not(tmp_path):
    t = tl.make(tmp_path)
    ends = lambda rid, **x: tl.record("qx7781@B", "passthrough", f"qx7781.path.{rid}", "deterministic", 3, **{"from_pin": "1", "to_pin": "3", **x})
    path = t["atlas"] / "docs" / "qx7781@B" / "records" / "passthrough.jsonl"
    tl.lines(path, [ends("a", from_pin=None), ends("b", to_pin=None)])
    lost = readers.build(t["roots"], t["request"], tmp_path / "lost")
    [source] = [s["id"] for s in lost.sources.values() if s["kind"] == "document" and "qx7781" in s["path"]]
    assert st.check(lost) == [f"read tpass of {source}: the source held 2 and the store holds none"]
    tl.lines(path, [ends("a", from_pin=None), ends("b")])
    assert st.check(readers.build(t["roots"], t["request"], tmp_path / "kept")) == []


def test_check_accepts_coverage_of_a_kind_the_svd_has_no_record_of(tmp_path):
    t = tl.make(tmp_path)
    for name in ("register", "field"):
        svd_records(t, name, lambda rows: [])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert covered_kinds(store) >= {"reg", "field"} and store.select(kind="reg") == []
    assert st.check(store) == []


def test_a_built_image_gets_a_gap_for_every_gated_peripheral_slot_its_reader_left_unsaid(tmp_path):
    t = tl.make(tmp_path)
    clocked(t)
    L = Ledger()
    hw = hwimport.import_hardware(L, {**t["request"]["hardware"], "fw_path": str(t["fw"])})
    configs = readers.hardware_configs(t["request"], hw)
    entry = {"id": "img:probe", "name": "probe", "built": True, "chip": hw.chip, "part": hw.part, "outputs": [], "pairing": readers.pairing(hw, configs)}
    readers.fill_slots(L, st.Store({"images": [entry], "hardware": configs}, list(L.sources.values()), L.fact_rows()), entry)
    gaps = {f["a"]: f for f in L.facts.values() if f["kind"] == "use"}
    assert {"use:probe:periph:TIM2#enabled", "use:probe:periph:TIM2#clock"} <= set(gaps)
    assert gaps["use:probe:periph:TIM2#clock"]["gap"]["reason"] == readers.UNSAID


def test_an_oscillator_whose_enable_bit_describes_itself_by_its_own_name_takes_the_svd_stem(tmp_path):
    t = tl.make(tmp_path)
    clocked(t)
    fields = t["atlas"] / "docs" / "stm32l432-svd" / "records" / "field.jsonl"
    rows = [json.loads(x) for x in fields.read_text().splitlines()]
    rows.append(dict(rows[1], id="stm32l432.reg.RCC.CR.HSI48ON", name="HSI48ON", bits=[22, 22], desc="HSI48ON"))
    tl.lines(fields, rows)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert fact(store, "clk:stm32l432:HSI48")["v"]["enable"] == "field:stm32l432:RCC:CR:HSI48ON" and store.get("clk:stm32l432:HSI48ON") is None


def test_a_reference_manual_section_file_gives_one_llm_verified_statement_a_line_not_held_as_a_record(tmp_path):
    t = tl.make(tmp_path)
    section = t["atlas"] / "docs" / "rm0394@1" / "s" / "28.1-28.3.md"
    section.parent.mkdir(parents=True)
    section.write_text("# TIM2 (rm0394@1 §28.1-§28.3)\n\naka: general-purpose timer\n\n## Counter [§28.3 p.900]\n"
                       "- The counter clock is the prescaler input divided by PSC + 1 [§28.3.1 p.900].\n"
                       "- Prescaler from 1 to 65536, changed on the fly [§28.3.1 p.901].\n"
                       "- Prescaler from 1 to 65536, changed on the fly [§28.3.1 p.901].\n"
                       "1. Write `PSC` then set `EGR.UG` to load it [§28.3.2 p.901] [§28.4 p.905].\n"
                       "- Field names are SVD names [SVD].\n", encoding="utf-8")
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    said = {f["v"]["text"]: f for f in store.select(kind="says") if f["imported"]["src"].endswith("/s/28.1-28.3.md")}
    assert sorted(said) == ["Prescaler from 1 to 65536, changed on the fly.", "Write `PSC` then set `EGR.UG` to load it."]
    one = said["Prescaler from 1 to 65536, changed on the fly."]
    assert one["prov"] == "llm-verified" and one["cites"] == [{"src": "src:doc:rm0394@1", "page": 901, "label": "§28.3.1"}]
    assert one["v"]["about"] == [CHIP] and "src:tr:atlas:docs/rm0394@1/s/28.1-28.3.md" in one["deps"]
    assert [c["page"] for c in said["Write `PSC` then set `EGR.UG` to load it."]["cites"]] == [901, 905]
    assert store.sources["src:tr:atlas:docs/rm0394@1/s/28.1-28.3.md"]["role"] == "section"


def declared(t: dict, rows: list[dict]) -> Path:
    path = t["fw"].parent / "declarations" / "kelpmeter.jsonl"
    tl.lines(path, rows)
    t["request"]["hardware"]["declarations"] = str(path)
    t["roots"]["declarations"] = path.parent
    return path


WHO = {"by": "the engineer", "on": "2031-05-07"}


def test_engineer_declarations_replace_a_parts_mpn_confirm_a_fact_and_add_a_note_and_a_rework(tmp_path):
    t = tl.make(tmp_path)
    path = declared(t, [
        {"id": "u2-mpn", "kind": "part", "part": "Top:U2", "field": "mpn", "value": "QX7781", "text": "printed under the symbol",
         "cites": [{"page": 2}, {"doc": "qx7781.pdf", "page": 1}], **WHO},
        {"id": "y1-fitted", "kind": "part", "part": "Top:Y1", "field": "fitted", "value": True, "text": "fitted on every board built", **WHO},
        {"id": "pc14", "kind": "confirm", "fact": "pad:top:U1:5", "text": "PC14 checked on the board", **WHO},
        {"id": "sense-note", "kind": "note", "board": "Top", "text": "SENSE is sampled once a minute", "about": ["part:top:U2"], **WHO},
        {"id": "swap-u2", "kind": "rework", "board": "Top", "revision": "2", "ops": [{"op": "note", "text": "U2 swapped"}], "confirmed": True,
         "text": "the swap on the bench boards", **WHO},
        {"id": "u99", "kind": "part", "part": "Top:U99", "field": "mpn", "value": "X", "text": "a part not drawn", **WHO},
        {"id": "bad", "kind": "part", "part": "Top:R1", "field": "colour", "value": "red", "text": "no such field", **WHO}])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    u2 = fact(store, "part:top:U2")
    assert (u2["v"]["mpn"], u2["v"]["replaced"], u2["prov"]) == ("QX7781", {"mpn": tl.SENSOR_MPN}, "engineer-declared")
    assert u2["v"]["type"] == "type:qx7781" and u2["v"]["type_by"] == "mpn"
    assert u2["basis"] == {"by": "the engineer", "on": "2031-05-07", "text": "printed under the symbol", "src": "src:decl:declarations:kelpmeter.jsonl"}
    assert {"src": "src:decl:declarations:kelpmeter.jsonl", "key": "u2-mpn"} in u2["cites"]
    assert {"src": "src:doc:top.schematic", "page": 2} in u2["cites"] and {"src": "src:doc:qx7781@B", "page": 1} in u2["cites"]
    assert fact(store, "part:top:Y1")["v"]["fitted"] is True and fact(store, "part:top:Y1")["v"]["replaced"] == {"fitted": False}
    pad = fact(store, "pad:top:U1:5")
    assert pad["prov"] == "engineer-confirmed" and pad["basis"]["text"] == "PC14 checked on the board"
    assert fact(store, "note:top:sense-note")["v"] == {"text": "SENSE is sampled once a minute", "about": ["part:top:U2"]}
    assert fact(store, "rw:top:swap-u2")["v"]["confirmed"] is True and fact(store, "rw:top:swap-u2")["prov"] == "engineer-declared"
    source = store.sources["src:decl:declarations:kelpmeter.jsonl"]
    assert (source["kind"], source["role"], source["root"], source["path"]) == ("declaration", "answer", "declarations", "kelpmeter.jsonl")
    imported = json.loads((tmp_path / "store" / readers.IMPORT).read_text())
    assert unhomed(imported, "declaration (names a part the import does not hold)")[0]["example"] == "u99"
    assert unhomed(imported, "declaration (field is one of mpn, text, value, fitted, with a boolean for fitted and a string otherwise)")
    seen = readers.versions(store, t["roots"])
    assert "src:decl:declarations:kelpmeter.jsonl" not in seen["unseen"]
    path.write_text(path.read_text().replace("printed under the symbol", "printed under the symbol, rechecked"))
    marks = st.marks(store, readers.versions(store, t["roots"])["versions"])
    assert marks["part:top:U2|*"]["mark"] == "stale" and marks["part:top:R1|*"]["mark"] == "fresh"


def test_translated_notes_become_note_facts_on_their_board_or_statements_when_no_board_is_named(tmp_path):
    t = tl.make(tmp_path)
    tl.lines(t["atlas"] / "boards" / "Top" / "notes.jsonl", [
        {"id": "n1", "kind": "note", "text": "Fit R1 only for the 3.3 V build", "p": 2, "prov": "llm-verified", "refs": ["R1", "R404"]}])
    tl.lines(t["atlas"] / "docs" / "qx7781@B" / "records" / "note.jsonl", [
        tl.record("qx7781@B", "note", "qx7781.note.top", board="Top", text="Keep OUT short", p=None, line=4),
        tl.record("qx7781@B", "note", "qx7781.note.loose", text="Bypass VDD close to the pin", p=5)])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    board_note = fact(store, "note:top:n1")
    assert board_note["v"] == {"text": "Fit R1 only for the 3.3 V build", "about": ["part:top:R1"]} and board_note["prov"] == "llm-verified"
    assert board_note["cites"] == [{"src": "src:doc:top.schematic", "page": 2}]
    on_top = fact(store, "note:top:qx7781.note.top")
    assert on_top["cites"] == [{"src": "src:doc:qx7781@B", "line": 4}] and on_top["v"]["about"] == ["type:qx7781"]
    assert fact(store, "says:qx7781:qx7781.note.loose")["v"]["text"] == "Bypass VDD close to the pin"


@pytest.mark.parametrize("pictures", [0, 2])
def test_the_notes_a_script_read_off_the_sheets_are_facts_and_cover_the_board_unless_a_sheet_was_not_read_whole(tmp_path, pictures):
    t = tl.make(tmp_path)
    note = {"id": "p2.0badcafe", "text": "The pump is limited to about 3.1 A", "at": [1, 2, 3, 4], "parts": ["R1", "R404"], "nets": []}
    tl.put(t["atlas"] / "boards" / "Top" / "sheet_notes.json", {"board": "Top", "pages": {"2": {"notes": [note], "pictures": 0, "text": True}, "3": {"notes": [], "pictures": pictures, "text": True}}})
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    held = fact(store, "note:top:sheet.p2.0badcafe")
    assert held["v"] == {"text": "The pump is limited to about 3.1 A", "about": ["part:top:R1"]} and held["prov"] == "deterministic"
    assert held["cites"] == [{"src": "src:doc:top.schematic", "page": 2}]
    assert bool(store.covered("note", "board:top")) == (not pictures) == ("note:top:sheet.p3.unread" not in store.by_address)


def test_notes_from_a_notes_file_a_spreadsheet_and_a_boards_own_schematic_take_their_location_and_make_no_type(tmp_path):
    t = tl.make(tmp_path)
    notes = t["atlas"] / "docs" / "kelp-notes@norev"
    digest = tl.document(t["hardware"], "KELP_NOTES.md", "# notes\n")
    tl.put(notes / "doc.json", {"doc_id": "kelp-notes@norev", "kind": "notes", "file": "KELP_NOTES.md", "sha256": digest, "tool": tl.TOOL})
    tl.lines(notes / "records" / "note.jsonl", [{"doc": "kelp-notes@norev", "id": "kelp-notes.note.one", "kind": "note", "line": [3, 5],
                                                  "q": ["a", "b", "c"], "src": "text", "text": "The probe sleeps between samples", "topic": "power"}])
    sheet = t["atlas"] / "docs" / "review@norev"
    digest = tl.document(t["hardware"], "Review.xlsx", "sheet bytes")
    tl.put(sheet / "doc.json", {"doc_id": "review@norev", "kind": "spreadsheet", "file": "Review.xlsx", "sha256": digest, "tool": tl.TOOL})
    tl.lines(sheet / "records" / "note.jsonl", [{"doc": "review@norev", "id": "review.note.row2", "kind": "note", "sheet": "Sheet1", "cells": "A2:C2",
                                                  "row": 2, "q": ["x"], "src": "text", "text": "Row 2: EN high, OUT on"}])
    top = t["atlas"] / "docs" / "kelp-top@2"
    tl.put(top / "doc.json", {"doc_id": "kelp-top@2", "kind": "schematic", "file": "Kelp Top Rev2.pdf",
                              "sha256": tl.sha((t["hardware"] / "Kelp Top Rev2.pdf").read_bytes()), "tool": tl.TOOL})
    tl.lines(top / "records" / "note.jsonl", [tl.record("kelp-top@2", "note", "kelp-top.note.fit", text="R1 fitted for 3.3 V only", p=2,
                                                        prov="llm-verified")])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    assert fact(store, "says:kelp-notes:kelp-notes.note.one")["cites"] == [{"src": "src:doc:kelp-notes@norev", "line": 3, "end": 5}]
    assert fact(store, "says:review:review.note.row2")["cites"] == [{"src": "src:doc:review@norev", "key": "Sheet1!A2:C2"}]
    drawn = fact(store, "note:top:kelp-top.note.fit")
    assert drawn["cites"] == [{"src": "src:doc:top.schematic", "page": 2}] and drawn["v"]["about"] == []
    assert not any(s.startswith("src:doc:kelp-top") for s in store.sources)
    assert {f["a"] for f in store.select(kind="type")} == {"type:qx7781"}


def test_a_pad_name_the_engineer_confirmed_in_the_pin_name_overlay_is_engineer_confirmed_with_its_note(tmp_path):
    t = tl.make(tmp_path)
    netlist = t["atlas"] / "boards" / "Top" / "netlist.json"
    held = json.loads(netlist.read_text())
    held["components"]["U1"]["pins"]["5"]["name_source"] = "overlay:engineer-confirmed"
    tl.put(netlist, held)
    tl.put(t["atlas"] / "boards" / "Top" / "pin_names.json", {"board": "Top", "pins": {"U1": {
        "5": {"name": "PC14", "prov": "engineer-confirmed", "note": "confirmed on the board by the engineer"},
        "4": {"name": "VSS", "prov": "engineer-confirmed", "note": "read off the symbol and confirmed"}}}})
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    named, filled = fact(store, "pad:top:U1:5"), fact(store, "pad:top:U1:4")
    assert named["prov"] == filled["prov"] == "engineer-confirmed"
    assert named["basis"]["text"] == "confirmed on the board by the engineer" and filled["v"]["name"] == "VSS"
    assert "src:tr:atlas:boards/Top/pin_names.json" in named["deps"]


def test_an_older_netlist_that_singles_out_no_disputed_pad_has_every_disagreeing_pad_proposed(tmp_path):
    t = tl.make(tmp_path)
    path = t["atlas"] / "boards" / "Top" / "netlist.json"
    held = json.loads(path.read_text())
    for counts in ({"nets": 1}, {"nets": 1, "geometry": {"nets_disagree": 1}}):
        held["counts"] = counts
        tl.put(path, held)
        store = readers.build(t["roots"], t["request"], tmp_path / f"store{len(counts)}")
        assert {n: fact(store, f"pad:top:U2:{n}")["prov"] for n in "123"} == {"1": "deterministic", "2": "deterministic", "3": "proposed"}
        assert [r["id"] for r in padlook.disputed_pads(t["atlas"])] == ["sch:Top@A:pad:U2-3"]


def test_a_pad_whose_net_two_sources_dispute_is_proposed_and_its_name_is_not(tmp_path):
    t = tl.make(tmp_path)
    path = t["atlas"] / "boards" / "Top" / "netlist.json"
    held = json.loads(path.read_text())
    mcu = held["components"]["U1"]["pins"]
    mcu["1"].update(crosscheck="disagree", disputed=True)
    mcu["2"]["outline_net"] = "SENSE"
    mcu["3"]["crosscheck"] = "geometry-missing"
    mcu["5"].update(name_source="overlay:engineer-confirmed", disputed=True)
    tl.put(path, held)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    assert {n: fact(store, f"pad:top:U1:{n}")["prov"] for n in "1235"} == {
        "1": "proposed", "2": "proposed", "3": "deterministic", "5": "proposed"}
    assert "basis" not in fact(store, "pad:top:U1:5")
    assert fact(store, "pad:top:U1:2")["v"]["net"] == "net:top:SWO"
    assert fact(store, "pad:top:U2:3")["prov"] == "deterministic"       # `disagree` on its sheet net, not disputed
    # what the pads' names say of the chip holds whatever net they are on
    assert fact(store, "pin:stm32l432:PA0")["prov"] == fact(store, "pin:stm32l432:PB3")["prov"] == "deterministic"
    assert fact(store, "pin:stm32l432:PC14")["prov"] == "deterministic"
    imported = json.loads((tmp_path / "store" / readers.IMPORT).read_text())
    assert unhomed(imported, "components.*.pins.*.outline_net (the drawing's net kept, as proposed)")[0]["example"] == "U1-2=SENSE"


def test_a_no_connect_marker_is_the_pads_own_field_and_is_never_false(tmp_path):
    t = tl.make(tmp_path)
    path = t["atlas"] / "boards" / "Top" / "netlist.json"
    held = json.loads(path.read_text())
    held["components"]["R1"]["pins"]["2"]["no_connect"] = True
    held["components"]["F1"]["pins"]["2"]["no_connect"] = False
    tl.put(path, held)
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    pad = fact(store, "pad:top:R1:2")
    assert pad["v"]["no_connect"] is True and pad["v"]["net"] == "net:top:NetR1_2"
    assert pad["prov"] == "deterministic" and pad["cites"] == [{"src": "src:doc:top.schematic", "page": 2}]
    assert not list(validator("fact").iter_errors(pad))
    assert [f["a"] for f in store.facts if "no_connect" in f["v"]] == ["pad:top:R1:2"]
    wrong = {**pad, "v": {**pad["v"], "no_connect": False}}
    assert any("no_connect" in e for e in st.fact_errors(wrong, store))


def test_a_passthrough_record_is_a_tpass_fact_with_the_records_provenance(tmp_path):
    t = tl.make(tmp_path)
    doc = "qx7781@B"
    tl.lines(t["atlas"] / "docs" / doc / "records" / "passthrough.jsonl", [
        tl.record(doc, "passthrough", "qx7781.passthrough.A1.B1", from_pin="A1", to_pin="B1"),
        tl.record(doc, "passthrough", "qx7781.passthrough.A2.B2", "llm-unverified", from_pin=3, to_pin=" B2 ", when="OE is high", note="from the drawing"),
        tl.record(doc, "passthrough", "qx7781.passthrough.A3.none", from_pin="A3", to_pin=" ")])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert st.check(store) == []
    plain, proposed = (fact(store, f"tpass:qx7781:qx7781.passthrough.{x}") for x in ("A1.B1", "A2.B2"))
    assert plain["v"] == {"of": "type:qx7781", "from": "A1", "to": "B1"} and plain["prov"] == "llm-verified"
    assert plain["cites"] == [{"src": "src:doc:qx7781@B", "page": 4}] and plain["plane"] == "knowledge"
    assert proposed["v"] == {"of": "type:qx7781", "from": "3", "to": "B2", "when": "OE is high"} and proposed["prov"] == "proposed"
    assert not list(validator("fact").iter_errors(plain))
    imported = json.loads((tmp_path / "store" / readers.IMPORT).read_text())
    assert unhomed(imported, "passthrough (no kind of the contract holds it)") == []
    assert unhomed(imported, "passthrough (an end that names no pin)")[0]["count"] == 1
    assert unhomed(imported, "passthrough.note")[0]["example"] == "from the drawing"


def test_the_check_names_every_kind_a_translation_held_and_the_store_lost(made):
    _, store, _ = made
    assert factstore_fixture.watched(store) >= {"part", "pad", "net", "mate", "periph", "reg", "field", "irq", "limit", "timing", "tpin", "treg",
                                                "strap", "quirk", "says", "trait", "req"}


def rebuilt(t: dict, root: Path, change) -> st.Store:
    path = t["atlas"] / "boards" / "Top" / "netlist.json"
    drawn = json.loads(path.read_text())
    change(drawn)
    tl.put(path, drawn)
    return readers.build(t["roots"], t["request"], root)


def test_an_ordered_part_is_held_against_the_sheet_by_what_its_description_states(tmp_path):
    t = tl.make(tmp_path)
    path = t["atlas"] / "boards" / "Top" / "bom.json"
    rows = json.loads(path.read_text())
    tl.put(path, [{**rows[0], "description": "CAP CER 0.22UF 16V X7R"}, rows[1]])
    store = readers.build(t["roots"], t["request"], tmp_path / "store")
    assert fact(store, "bom:top:C1")["v"] == {"ref": "C1", "value": st.quantity("0.22 uF"), "text": "CAP CER 0.22UF 16V X7R", "mpn": "CAP-0402", "fitted": True}
    raised = [f for f in store.findings if f["state"] == "raised" and f["rule"].startswith("bom")]
    assert [(f["subject"], f["field"], [s["value"] for s in f["sides"]]) for f in raised] == [
        (["part:top:C1"], "value", [st.quantity("100 nF"), st.quantity("0.22 uF")])]
    # a list drawn from the sheet names its own parts only: a part it leaves out is no finding, and one line says so; another that
    # no file the board is ordered from was supplied
    assert [(f["rule"], f["subject"]) for f in store.findings if f["rule"].startswith("bom") and f["state"] == "not-run"] == [
        ("bom-vs-schematic:ordered", ["board:top"]), ("bom-vs-schematic:present", ["board:top"])]


@pytest.mark.parametrize("ref,text,want", [
    ("C1", "CAP CER 0.1UF 16V X7R 0402", "0.1 uF"), ("C1", "CAP CER 10 uF 100NF", None), ("C1", "CAP 100N 16V", None), ("R1", "RES 10 kOhm 1% 1/16W", "10 kOhm"),
    ("R1", "RES 4.7K OHM 1%", "4.7 kOhm"), ("R1", "RES 10 MOHM 1%", None), ("L1", "IND 2.2UH 1A 80 MOHM", "2.2 uH"), ("U1", "IC 10UF", None)])
def test_a_described_value_is_the_one_quantity_of_the_parts_own_unit(ref, text, want):
    assert hwimport.described_value(ref, text) == (st.quantity(want) if want else None)


def test_a_net_gets_its_role_from_the_pin_records_and_its_voltage_from_its_printed_name(tmp_path):
    t = tl.make(tmp_path)
    pins = t["atlas"] / "docs" / "qx7781@B" / "records" / "pin.jsonl"
    rows = [json.loads(x) for x in pins.read_text().splitlines()]
    tl.lines(pins, rows + [tl.record("qx7781@B", "pin", "qx7781.pin.VDD", name="VDD", pin=2, desc="supply", type="supply", flow="sink"),
                           tl.record("qx7781@B", "pin", "qx7781.pin.GND", name="GND", pin=3, desc="ground", type="ground")])

    def named(n: dict) -> None:
        n["nets"]["VDD_3V3"] = n["nets"].pop("VCC")
        for c in n["components"].values():
            for p in c["pins"].values():
                p["net"] = "VDD_3V3" if p["net"] == "VCC" else p["net"]

    def doubled(n: dict) -> None:
        n["components"]["U3"] = tl.component({"1": tl.pin("OUT", "SENSE2"), "2": tl.pin("VDD", "VDD_3V3"), "3": tl.pin("GND", "GND")}, mpn=tl.SENSOR_MPN)
        n["nets"]["SENSE2"] = tl.net(["U3-1"])
    one = rebuilt(t, tmp_path / "one", named)
    rail = fact(one, "net:top:VDD_3V3")
    assert (rail["v"]["role"], rail["v"]["voltage"]) == ("rail", st.quantity("3.3 V"))
    assert any("qx7781" in c["src"] for c in rail["cites"]) and rail["prov"] == "llm-verified"
    # one ground pin may stand on a filtered or a switched net: it takes the pins of two parts
    assert "role" not in fact(one, "net:top:GND")["v"] and "role" not in fact(one, "net:top:SENSE")["v"]
    two = rebuilt(t, tmp_path / "two", doubled)
    assert fact(two, "net:top:GND")["v"]["role"] == "ground" and "voltage" not in fact(two, "net:top:GND")["v"]


@pytest.mark.parametrize("name,want", [("3V3_SNS", "3.3 V"), ("VDD_1V8", "1.8 V"), ("+3.3V", "3.3 V"), ("5V0", "5.0 V"), ("VCC5V", "5.0 V"),
                                       ("3V3_TO_1V8_EN", None), ("VBAT", None), ("REV3V", None)])
def test_a_rails_name_gives_a_voltage_only_when_it_prints_one(name, want):
    assert hwimport.printed_voltage(name) == (st.quantity(want) if want else None)


@pytest.mark.parametrize("text,want", [("The probe draws at most 20 µA in sleep", "20 uA"), ("The probe samples once a minute", None),
                                       ("Between 2 V and 3.6 V", None), ("Meets IEC 61000-4-2", None), ("One sample every 60 s", "60 s")])
def test_a_requirement_gives_its_quantity_only_when_its_words_hold_just_one(text, want):
    assert hwimport.stated_quantity(text) == (st.quantity(want) if want else None)


@pytest.mark.parametrize("text,want", [("Interrupt output, open drain, active low", "low"), ("Enable, active-high", "high"), ("Active low by default, polarity programmable", None),
                                       ("Active high or active low", None), ("Reset input", None), (None, None)])
def test_a_pins_description_gives_its_active_level_only_when_it_says_one(text, want):
    assert hwimport.stated_level(text) == want
