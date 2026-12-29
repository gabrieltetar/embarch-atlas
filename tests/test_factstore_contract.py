from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path

import jsonschema
import pytest

import factstore_fixture as fx
from embarch_atlas.factstore import store as st

REPO = Path(__file__).resolve().parents[1]
SCHEMAS = REPO / "schemas" / "factstore"
STORE = fx.STORES / fx.STORE_NAME
REFRESHED = fx.REFRESHED / fx.STORE_NAME
INPUTS = fx.INPUTS
G0 = fx.G0
LAMP_PROP = f"prop:app:{fx.LAMP_NODE}#gpios"
I2C_PROP = f"prop:app:{fx.I2C_NODE}#clock-frequency"


def validator(name: str) -> jsonschema.Draft202012Validator:
    schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def schema_errors(name: str, doc) -> list[str]:
    return [f"{list(e.absolute_path)}: {e.message[:160]}" for e in validator(name).iter_errors(doc)]


@pytest.fixture(scope="module")
def store() -> st.Store:
    return st.Store.load(STORE)


@pytest.fixture(scope="module")
def refreshed() -> st.Store:
    return st.Store.load(REFRESHED)


def parts(store: st.Store) -> tuple[dict, list[dict], list[dict], list[dict]]:
    return (copy.deepcopy(store.manifest), copy.deepcopy(list(store.sources.values())), copy.deepcopy(store.facts),
            copy.deepcopy(store.findings))


def mutated(store: st.Store, change) -> list[str]:
    m, s, f, d = parts(store)
    by = {x["a"]: x for x in f}
    change(m, {x["id"]: x for x in s}, by, f, d)
    return st.check(st.Store(m, s, f, d))


def test_the_contract_data_is_well_formed():
    c = st.contract()
    assert re.fullmatch(r"\d+\.\d+\.\d+", c["version"])
    assert set(c["sides"]) == set(c["planes"]) and set(c["rank"]) == set(c["provenance"])
    assert [Path(n).stem for n in c["fact_files"]] == c["planes"]
    for name, kind in c["kinds"].items():
        assert kind["plane"] in c["planes"], name
        assert kind["address"].startswith(f"{name}:") and st.address_form(name), name
        assert set(kind["required"]) <= set(kind["fields"]), name
        for spec in kind["fields"].values():
            assert st.FIELD_TYPE.match(spec), (name, spec)
    assert set(c["how"]) == set(c["bindings"]) | {"any", "inferred_only", "unused_at_step3"}
    assert set(c["identity"]) == set(c["bindings"]) | {"common"}
    for frame in c["frame"].values():
        assert frame["required"] and not set(frame["required"]) & set(frame["optional"])
        assert set(frame.get("values", {})) <= set(frame["required"]) | set(frame["optional"])


def test_every_file_of_the_fixture_validates_against_its_schema():
    for root in (STORE, REFRESHED):
        assert schema_errors("store", json.loads((root / "store.json").read_text())) == []
        assert schema_errors("cost", json.loads((root / "cost.json").read_text())) == []
        assert schema_errors("build", json.loads((root / "build.json").read_text())) == []
        for name in st.contract()["fact_files"]:
            for row in st.read_jsonl(root / name):
                assert schema_errors("fact", row) == [], row["a"]
        for row in st.read_jsonl(root / "sources.jsonl"):
            assert schema_errors("source", row) == [], row["id"]
        for row in st.read_jsonl(root / "findings.jsonl"):
            assert schema_errors("finding", row) == [], row["key"]
    for name in ("need-probes", "case-probes"):
        for row in st.read_jsonl(INPUTS / f"{name}.jsonl"):
            assert schema_errors("probe", row) == [], row["id"]
    for row in st.read_jsonl(INPUTS / "edits.jsonl"):
        assert schema_errors("edit", row) == []
        assert schema_errors("versions", {k: row[k] for k in ("versions", "new", "unseen")}) == []
    for row in st.read_jsonl(INPUTS / "routing.jsonl"):
        assert schema_errors("routing", row) == [], row["item"]


def test_the_fixture_meets_the_contract(store, refreshed):
    assert st.check(store) == []
    assert st.check(refreshed) == []


def test_a_second_read_gives_the_same_bytes(tmp_path):
    fx.write_all(tmp_path)
    for path in sorted(p for p in fx.ROOT.rglob("*") if p.is_file()):
        assert (tmp_path / path.relative_to(fx.ROOT)).read_bytes() == path.read_bytes(), path.name
    again = fx.build(tmp_path / "again")
    assert again.manifest["content"] == st.Store.load(STORE).manifest["content"]


def test_the_fixture_shows_every_kind_plane_provenance_status_and_binding(store):
    c = st.contract()
    assert {f["kind"] for f in store.facts} == set(c["kinds"])
    assert {f["plane"] for f in store.select(held=True)} == set(c["planes"])
    assert {f["prov"] for f in store.select(held=True)} == set(c["provenance"])
    assert {f["status"] for f in store.facts} == set(c["statuses"])
    assert {i["binding"] for i in store.manifest["images"] if i["built"]} == set(c["bindings"])
    assert {s["kind"] for s in store.sources.values()} == set(c["source_kinds"])


def test_a_firmware_state_hashes_its_roots_and_its_image_configurations(store, refreshed):
    state, images = store.manifest["state"], [i["ic"] for i in store.manifest["images"]]
    assert state["id"] == st.state_id(state["roots"], images)
    assert refreshed.manifest["state"]["id"] != state["id"]
    after = refreshed.manifest["state"]["roots"]
    assert [r["commit"] for r in after] == [r["commit"] for r in state["roots"]]
    assert [d["path"] for d in after[0]["dirty"]] == ["app/boards/brinewatch_hull.dts"]
    assert st.state_id(after, images[:-1]) != refreshed.manifest["state"]["id"]
    assert st.state_id(list(reversed(after)), list(reversed(images))) == refreshed.manifest["state"]["id"]


def test_an_image_is_paired_with_hardware_configurations_and_document_versions(store):
    for image in store.manifest["images"]:
        pairing = image["pairing"]
        assert pairing["default"] in pairing["configs"] and pairing["prov"] == "engineer-declared" and "today's documents" in pairing["basis"]["text"]
        assert all(store.sources[d]["kind"] == "document" and store.sources[d]["version"] for d in pairing["documents"])
        assert image["ic"] == st.image_config_id(image["identity"])
    assert store.config(fx.LAMPFIX)["base"] == fx.BASE and store.config(fx.LAMPFIX)["key"] != store.config(fx.BASE)["key"]
    assert store.default_config("img:app") == fx.BASE and store.default_config() == fx.BASE


def test_the_store_version_names_the_contract_and_the_readers(store):
    assert store.manifest["version"] == st.store_version(store.manifest["readers"])
    assert store.manifest["version"].startswith(f"fm-{st.VERSION}-")
    bumped = [dict(r, version="0.2.0") if r["name"] == "binding.zephyr" else r for r in store.manifest["readers"]]
    assert st.store_version(bumped) != store.manifest["version"]


def test_a_board_fact_can_differ_between_hardware_configurations(store):
    assert store.get("pad:hull:U1:56", fx.BASE)["v"]["net"] == "net:hull:LAMP_EN"
    assert store.get("pad:hull:U1:56", fx.LAMPFIX)["v"]["net"] == "net:hull:SENSE_INT"
    assert store.get("pad:hull:U1:56", fx.LAMPFIX)["premises"] == ["rw:hull:lamp-swap"]
    assert len(store.by_address["pad:hull:U1:61"]) == 1


def test_every_held_fact_is_cited_or_derived_and_knows_its_sources_versions(store):
    for f in store.select(held=True):
        sources = store.fact_sources(f)
        assert sources, f["a"]
        assert all(st.HEX.match(store.sources[s]["version"]) for s in sources)
    derived = store.get("use:app:periph:TIM3#frequency")
    assert derived["cites"] == [] and len(derived["premises"]) == 3
    assert "src:fw:app/src/beacon.c" in store.fact_sources(derived)


def test_chip_use_is_read_inferred_a_gap_an_absence_or_not_applicable_on_every_binding(store):
    lines = store.select(kind="use")
    by_image = {i["id"]: [f for f in lines if f["scope"]["image"] == i["id"]] for i in store.manifest["images"]}
    assert by_image["img:demo"] == []
    assert {f["v"]["how"] for f in by_image["img:app"]} == {"devicetree-property", "build-output", "init-code"}
    assert {f["v"]["how"] for f in by_image["img:probe"]} == {"ioc", "init-code"}
    assert {f["v"]["how"] for f in by_image["img:radio"]} == {"macro", "init-code"}
    loader = {f["a"].split(":", 2)[2]: f for f in by_image["img:loader"]}
    assert loader["pin:PA5#function"]["prov"] == "engineer-confirmed" and loader["pin:PA5#function"]["v"]["basis"] == "inferred"
    assert loader["pin:PB8#function"]["prov"] == "proposed" and loader["pin:PB8#function"]["premises"] == ["idiom:loader:PIN_ALT"]
    assert loader["pin:PA5#drive"]["v"]["how"] == "emulated-init"
    assert loader["pin:PA5#pull"]["status"] == "gap" and loader["pin:PA5#pull"]["gap"]["searched"]
    assert loader["pin:PB3#function"]["status"] == "absent" and loader["pin:PB3#function"]["absent"]["searched"]
    assert store.get("use:radio:periph:UARTE0#clock")["status"] == "na"
    for f in lines:
        if f["status"] == "held" and f["v"]["basis"] == "read":
            assert st.rank(f["prov"]) >= st.rank("deterministic"), f["a"]


def test_an_edit_stales_the_facts_it_touches_and_names_the_file(store):
    edit = fx.EDIT
    marks = st.marks(store, edit["versions"])
    for address in (LAMP_PROP, "use:app:pin:PB3#function", "use:app:pin:PB3#active-level", "use:app:pin:PB3#direction"):
        assert marks[address + "|*"] == {"mark": "stale", "files": edit["paths"]}, address
    for address in (I2C_PROP, "use:app:periph:I2C1#speed", "sym:app:CONFIG_BEACON_PERIOD_MS", "part:hull:R7", "use:radio:pin:P0.14#function"):
        assert marks[address + "|*"]["mark"] == "fresh", address
    assert marks["use:app:clock:SYSCLK#frequency|*"]["mark"] == "stale"
    assert marks["use:app:periph:TIM3#frequency|*"] == {"mark": "stale", "files": edit["paths"]}
    assert all(m["mark"] == "fresh" for k, m in marks.items() if k.split(":")[0] in ("pad", "part", "limit", "req", "pin"))
    assert all(m["mark"] == "fresh" for m in st.marks(store, {}).values())


def test_a_slice_with_no_new_version_goes_stale_with_its_file(store):
    marks = st.marks(store, {fx.DTS: fx.version("another edit")})
    assert marks[I2C_PROP + "|*"]["mark"] == "stale"
    assert marks[LAMP_PROP + "|*"]["mark"] == "stale"


def test_a_source_nobody_could_read_gives_unknown(store):
    marks = st.marks(store, {}, unseen=["src:fw:app/prj.conf"])
    assert marks["sym:app:CONFIG_BEACON_PERIOD_MS|*"] == {"mark": "unknown", "files": ["app/prj.conf"]}
    assert marks[LAMP_PROP + "|*"]["mark"] == "fresh"


def test_the_refreshed_store_holds_the_edit_and_leaves_the_hardware_side_untouched(store, refreshed):
    assert refreshed.get(LAMP_PROP)["v"]["refs"] == [f"pin:{G0}:PB4"]
    assert refreshed.get("use:app:pin:PB3#function")["status"] == "absent" and refreshed.get("use:app:pin:PB4#function")["v"]["label"] == "lamp_en"
    same = {n for n, h in store.manifest["files"].items() if refreshed.manifest["files"][n] == h}
    assert same == {"facts/silicon.jsonl", "facts/board.jsonl", "facts/code.jsonl", "facts/product.jsonl", "facts/knowledge.jsonl"}
    assert refreshed.sources[fx.DTS]["version"] == fx.EDIT["versions"][fx.DTS]
    assert refreshed.sources["src:out:app:zephyr/.config"]["version"] == store.sources["src:out:app:zephyr/.config"]["version"]
    assert refreshed.sources["src:out:app:zephyr/zephyr.elf"]["version"] != store.sources["src:out:app:zephyr/zephyr.elf"]["version"]


def test_quantities_are_canonical_decimals_in_base_units():
    assert st.quantity("6150 mV") == {"n": "6.15", "u": "V"}
    assert st.quantity("49.9 kOhm") == {"n": "49900", "u": "Ohm"}
    assert st.quantity("2.2 ms") == {"n": "0.0022", "u": "s"}
    assert st.quantity("0.05 %") == {"n": "0.0005", "u": "1"}
    assert st.quantity("8 ppm") == {"n": "0.000008", "u": "1"}
    assert st.quantity("-40 degC") == {"n": "-40", "u": "degC"}
    assert st.quantity("3900 mAh") == {"n": "3.9", "u": "Ah"}
    assert st.quantity("0 V") == {"n": "0", "u": "V"}
    assert st.is_quantity({"n": "0.5", "u": "Hz"}) and not st.is_quantity({"n": "0.50", "u": "Hz"})
    assert not st.is_quantity({"n": "5e-1", "u": "Hz"}) and not st.is_quantity({"n": "1", "u": "furlong"})
    with pytest.raises(ValueError):
        st.quantity("about 3 V")


def set_field(address: str, path: str, value):
    def change(m, s, by, f, d):
        cur = by[address]
        keys = path.split(".")
        for k in keys[:-1]:
            cur = cur[k]
        if value is KeyError:
            del cur[keys[-1]]
        else:
            cur[keys[-1]] = value
    return change


def drop(address: str):
    def change(m, s, by, f, d):
        f[:] = [x for x in f if x["a"] != address]
    return change


def manifest_field(change_manifest):
    def change(m, s, by, f, d):
        change_manifest(m)
    return change


def source_field(sid: str, name: str, value):
    def change(m, s, by, f, d):
        s[sid][name] = value
    return change


def finding_field(state: str, name: str, value):
    def change(m, s, by, f, d):
        next(x for x in d if x["state"] == state)[name] = value
    return change


def add(row: dict):
    def change(m, s, by, f, d):
        f.append(row)
    return change


REFUSED = [
    ("an uncited fact", set_field("part:hull:R7", "cites", []), "no cite and no premise"),
    ("a cite to nothing", set_field("part:hull:R7", "cites", [{"src": "src:doc:missing", "page": 1}]), "not a source of the store"),
    ("a cite with no place", set_field("part:hull:R7", "cites", [{"src": "src:doc:hull-schematic-a"}]), "no line, page or key"),
    ("a kind outside the contract", set_field("part:hull:R7", "kind", "widget"), "not in the contract"),
    ("a field outside the contract", set_field("part:hull:R7", "v.colour", "red"), "field colour is not in the contract"),
    ("a missing required field", set_field("bom:hull:R7", "v.fitted", KeyError), "field fitted is required"),
    ("a value that is not a quantity", set_field("part:hull:R7", "v.value", "330R"), "not a canonical quantity"),
    ("an address of the wrong kind", set_field("pad:hull:R7:1", "v.net", "part:hull:D2"), "not an address of net"),
    ("an address the store does not hold", set_field("pad:hull:R7:1", "v.net", "net:hull:NOWHERE"), "which the store does not hold"),
    ("a wrong plane", set_field("part:hull:R7", "plane", "silicon"), "is not the kind's"),
    ("a binding fact with no image", set_field("sym:app:CONFIG_BEACON_PERIOD_MS", "scope.image", None), "names no image"),
    ("a binding fact under another image", set_field("sym:app:CONFIG_BEACON_PERIOD_MS", "scope.image", "img:radio"), "does not carry its image"),
    ("a board fact in an unknown configuration", set_field("part:hull:R7", "scope.configs", ["hwc:nowhere"]), "is not in the store"),
    ("a knowledge fact scoped by configuration", set_field("type:lps22hb", "scope.configs", [fx.BASE]), "not scoped by hardware configuration"),
    ("engineer provenance with no basis", set_field("rw:hull:lamp-swap", "basis", None), "carries no basis"),
    ("a provenance outside the contract", set_field("part:hull:R7", "prov", "measured"), "is not in the contract"),
    ("a gap with no reason", set_field("use:loader:pin:PA5#pull", "gap", {}), "gives no reason"),
    ("a derived fact above its premise", set_field(f"dev:app:{fx.BARO_NODE}", "premises", ["grp:hull:lamp-drive"]), "above its weakest premise"),
    ("a read line below deterministic", set_field("use:app:pin:PB8#pull", "prov", "proposed"), "below deterministic"),
    ("an inferred line called deterministic", set_field("use:app:pin:PB3#drive", "prov", "deterministic"), "proposed until an engineer confirms"),
    ("a source the binding does not have", set_field("use:radio:pin:P0.14#pull", "v.how", "devicetree-property"), "not a source of the nrf5 binding"),
    ("a setting outside the frame", set_field("use:app:pin:PB8#pull", "v.setting", "colour"), "not in the pin frame"),
    ("a frame slot left unsaid", drop("use:loader:pin:PA5#pull"), "the frame's pull is neither a line, a gap, an absence nor not applicable"),
    ("a held line with no value", set_field("use:app:pin:PB8#pull", "v.value", KeyError), "has no value"),
    ("a firmware fact for an image nobody built",
     manifest_field(lambda m: m["images"][3].update(built=False, unbuilt="it does not link")), "saw no build of"),
    ("two facts in one configuration", add({**fx.fact("part:hull:R7", {"ref": "R7"}, [fx.page("hull-schematic-a", 3)]), "scope": {"image": None, "configs": [fx.BASE]}}),
     "overlap in hardware configuration"),
    ("a state id that hashes nothing", manifest_field(lambda m: m["state"].update(id="fs-000000000000")), "does not hash its roots"),
    ("a store version from other readers", manifest_field(lambda m: m["readers"][0].update(version="9.9.9")), "does not match the contract and reader versions"),
    ("another contract", manifest_field(lambda m: m.update(contract="1.0.0")), "not this contract's major version"),
    ("a pairing with no basis", manifest_field(lambda m: m["images"][0]["pairing"].update(basis=None)), "no provenance or no basis"),
    ("a default outside the pairing", manifest_field(lambda m: m["images"][0]["pairing"].update(default="hwc:other")), "default configuration is not one"),
    ("a version that is no hash", source_field("src:fw:app/prj.conf", "version", "v2"), "not a SHA-1 or SHA-256"),
    ("an output with no inputs", source_field("src:out:app:zephyr/.config", "from", "src:fw:app/prj.conf"), "names the set of inputs"),
    ("a set whose version ignores a member", source_field("src:fw:app/prj.conf", "version", fx.version("moved")), "does not hash its members"),
    ("a role outside the contract", source_field("src:fw:app/prj.conf", "role", "poem"), "is not a file role"),
    ("a finding raised from a proposed fact", finding_field("raised", "prov", "proposed"), "raised from a proposed fact"),
    ("a finding whose key moved", finding_field("raised", "subject", ["part:hull:D2"]), "the key is not rule|configuration|sorted subject"),
    ("a rule not run with no reason", finding_field("not-run", "reason", ""), "not run, with no reason"),
]


@pytest.mark.parametrize("name, change, message", REFUSED, ids=[r[0] for r in REFUSED])
def test_check_refuses(store, name, change, message):
    errors = mutated(store, change)
    assert any(message in e for e in errors), errors[:5]


def test_check_reads_the_files_themselves(tmp_path, store):
    shutil.copytree(STORE, tmp_path / "s")
    board = tmp_path / "s" / "facts" / "board.jsonl"
    rows = board.read_text().splitlines()
    board.write_text("\n".join(reversed(rows)) + "\n")
    errors = st.check(st.Store.load(tmp_path / "s"))
    assert "the manifest's file hashes do not match the files" in errors
    assert "facts/board.jsonl: facts are not sorted by key" in errors
    board.write_text("\n".join(json.dumps(json.loads(r)) for r in rows) + "\n")
    assert "facts/board.jsonl: not in canonical JSON, one record a line" in st.check(st.Store.load(tmp_path / "s"))


def test_cost_and_the_build_record_are_outside_the_content_hash(tmp_path, store):
    shutil.copytree(STORE, tmp_path / "s")
    (tmp_path / "s" / "cost.json").write_text(json.dumps({"by": "another harness", "build": {"rules": {"how": "measured", "seconds": 99.0}}}))
    (tmp_path / "s" / "build.json").write_text(json.dumps({"outputs": {}}))
    again = st.Store.load(tmp_path / "s")
    assert st.check(again) == [] and again.manifest["content"] == store.manifest["content"]
