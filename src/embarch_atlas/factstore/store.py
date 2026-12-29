from __future__ import annotations

import fnmatch
import functools
import hashlib
import json
import re
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple

DATA = Path(__file__).resolve().parent / "data" / "contract.toml"
MANIFEST = "store.json"
SOURCES = "sources.jsonl"
FINDINGS = "findings.jsonl"
COST = "cost.json"
BUILD = "build.json"
IMPORT = "import.json"
REFUSED = "refused.jsonl"
HEX = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
QUANTITY = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*([pnuµμmkMG]?)(Ohm|Hz|degC|bit|Ah|Wh|A/V|cycles?|ppm/degC|%/degC|ppm|[VAsFHWB%]?)\s*$")
PREFIX = {"": 0, "p": -12, "n": -9, "u": -6, "µ": -6, "μ": -6, "m": -3, "k": 3, "M": 6, "G": 9}
RATIO = {"%": (-2, "1"), "ppm": (-6, "1"), "": (0, "1"), "%/degC": (-2, "1/degC"), "ppm/degC": (-6, "1/degC")}
NUMBER_TEXT = re.compile(r"^[-+]?(0[xX][0-9a-fA-F]+|\d+)$")
HEX_TEXT = re.compile(r"^0x[0-9a-f]+$")
FIELD_TYPE = re.compile(r"^(?:(s|i|b|q|x)|a:([a-z|]+)|p:([a-z-]+)(?::([a-z|]+))?)(\[\])?(\?)?$")
UNRESERVED = re.compile(r"[A-Za-z0-9_.+/$,@-]")
ESCAPED = re.compile(r"%([0-9A-F]{2})")
ORDINAL = re.compile(r"![0-9]+$")
COVER_OF = re.compile(r"^(img:[a-z0-9_-]+|board:[a-z0-9_]+|chip:\S+|\*)$")
BASIS = ("read", "inferred")
INFERRED_PROV = ("proposed", "engineer-confirmed", "engineer-declared")
FINDING_STATES = ("raised", "fixed", "not-run")
MALFORMED = (KeyError, IndexError, TypeError, AttributeError, ValueError, StopIteration)
UTF8 = "utf-8"
EMPTY = "%00"
FACT_KEYS = ("a", "kind", "plane", "status", "prov", "scope", "cites", "deps", "premises", "gap", "absent", "na", "imported", "basis")


@functools.lru_cache(maxsize=1)
def contract() -> dict[str, Any]:
    with open(DATA, "rb") as f:
        return tomllib.load(f)


VERSION = contract()["version"]


class FieldType(NamedTuple):
    base: str                   # s, i, b, q, x, or a for an address
    kinds: tuple[str, ...]      # the kinds an address may be of
    predicate: str | None       # the relation the field states
    narrowed: bool              # the field takes less than its predicate's range
    is_list: bool
    nullable: bool


@functools.lru_cache(maxsize=None)
def field_type(spec: str) -> FieldType:
    base, kinds, predicate, only, is_list, nullable = FIELD_TYPE.match(spec).groups()
    named = kinds or only
    allowed = named.split("|") if named else contract()["predicates"].get(predicate, {}).get("range", []) if predicate else []
    return FieldType(base or "a", tuple(allowed), predicate, bool(only), bool(is_list), bool(nullable))


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(text: str | bytes) -> str:
    return hashlib.sha256(text.encode(UTF8) if isinstance(text, str) else text).hexdigest()


@functools.lru_cache(maxsize=1)
def contract_digest() -> str:
    return digest(DATA.read_bytes() + b"".join((Path(__file__).parent / name).read_bytes() for name in ("store.py", "vocab.py")))


def esc(name: str) -> str:
    if not name:
        return EMPTY
    return "".join(c if UNRESERVED.fullmatch(c) else "".join(f"%{b:02X}" for b in c.encode(UTF8)) for c in name)


def unesc(text: str) -> str:
    if text == EMPTY:
        return ""
    out, i = bytearray(), 0
    while i < len(text):
        m = ESCAPED.match(text, i)
        if m:
            out.append(int(m.group(1), 16))
            i = m.end()
        else:
            out += text[i].encode(UTF8)
            i += 1
    return out.decode(UTF8)


def text_hash(text: str) -> str:
    return digest(" ".join(text.split()))[:8]


@functools.lru_cache(maxsize=None)
def address_form(kind: str) -> re.Pattern:
    tokens = contract()["address"]
    name = tokens["name"]
    form = contract()["kinds"][kind]["address"].replace("{s}", tokens["symbol"])
    form = form.replace("{n}", name).replace("{i}", tokens["image"]).replace("{b}", tokens["board"])
    return re.compile(f"^{form}$")


def decimal_text(d: Decimal) -> str:
    if d == 0:
        return "0"
    text = format(d.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def quantity(text: str) -> dict[str, str]:
    m = QUANTITY.match(text)
    if not m:
        raise ValueError(f"{text!r} is not a quantity: a number, a decimal SI prefix and one of {', '.join(contract()['units'])}")
    number, prefix, unit = m.groups()
    if unit in RATIO:
        if prefix:
            raise ValueError(f"{text!r} has a prefix and no unit")
        return {"n": decimal_text(Decimal(number).scaleb(RATIO[unit][0])), "u": RATIO[unit][1]}
    return {"n": decimal_text(Decimal(number).scaleb(PREFIX[prefix])), "u": "cycle" if unit == "cycles" else unit}


def is_quantity(x: Any) -> bool:
    if not (isinstance(x, dict) and set(x) == {"n", "u"} and isinstance(x["n"], str) and x["u"] in contract()["units"]):
        return False
    try:
        return decimal_text(Decimal(x["n"])) == x["n"]
    except InvalidOperation:
        return False


def amount(q: Mapping[str, str]) -> Decimal:
    return Decimal(q["n"])


def rank(prov: str) -> int:
    return contract()["rank"][prov]


def weakest(provs: Iterable[str]) -> str | None:
    order = contract()["provenance"]
    seen = sorted(set(provs), key=lambda p: (rank(p), order.index(p)))
    return seen[0] if seen else None


def image_config_id(identity: Mapping[str, Any]) -> str:
    return "ic-" + digest(canon(identity))[:12]


def root_body(root: Mapping[str, Any]) -> dict:
    listed = lambda rows: sorted(({"path": d["path"], "version": d["version"]} for d in rows or []), key=lambda d: d["path"])
    return {"name": root["name"], "role": root["role"], "commit": root.get("commit"), "tree": root.get("tree"),
            "dirty": listed(root.get("dirty")), "untracked": listed(root.get("untracked"))}


def state_id(roots: Iterable[Mapping[str, Any]], image_configs: Iterable[str]) -> str:
    body = {"roots": sorted((root_body(r) for r in roots), key=lambda r: r["name"]), "images": sorted(image_configs)}
    return "fs-" + digest(canon(body))[:12]


def hardware_key(boards: Iterable[Mapping[str, Any]], variant: str) -> str:
    body = {"boards": sorted(({"board": b["board"], "revision": b["revision"], "reworks": sorted(b.get("reworks") or [])}
                              for b in boards), key=lambda b: b["board"]), "variant": variant}
    return digest(canon(body))[:12]


def store_version(readers: Iterable[Mapping[str, Any]]) -> str:
    body = {"contract": contract_digest(),
            "readers": sorted(({"name": r["name"], "version": r["version"], "code": r.get("code")} for r in readers),
                              key=lambda r: r["name"])}
    return f"fm-{VERSION}-{digest(canon(body))[:8]}"


def output_version(role: str, path: str, made_from: str) -> str:
    return digest(canon(["output", role, path, made_from]))


def fact_key(fact: Mapping[str, Any]) -> str:
    configs = (fact.get("scope") or {}).get("configs")
    return str(fact.get("a")) + "|" + (",".join(sorted(configs)) if configs else "*")


def finding_key(rule: str, config: str, subject: Iterable[str]) -> str:
    return f"{rule}|{config}|{','.join(sorted(set(subject)))}"


def kind_of(address: str) -> str:
    return address.partition(":")[0]


def lines(rows: Iterable[Mapping[str, Any]]) -> str:
    return "".join(canon(r) + "\n" for r in rows)


def read_text(path: Path) -> str:
    return path.read_bytes().decode(UTF8)


def write_text(path: Path, text: str) -> None:
    path.write_bytes(text.encode(UTF8))


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in read_text(path).splitlines() if line.strip()]


def read_json(path: Path) -> dict:
    return json.loads(read_text(path)) if path.is_file() else {}


class Store:
    def __init__(self, manifest: dict, sources: list[dict], facts: list[dict], findings: list[dict] | None = None,
                 cost: dict | None = None, root: Path | None = None, build: dict | None = None):
        self.manifest = manifest
        self.sources = {s["id"]: s for s in sources}
        self.facts = sorted(facts, key=fact_key)
        self.findings = sorted(findings or [], key=lambda f: f["key"])
        self.cost = cost or {}
        self.build = build or {}
        self.root = root
        self.by_address: dict[str, list[dict]] = {}
        self.by_kind: dict[str, list[dict]] = {}
        for f in self.facts:
            self.by_address.setdefault(f.get("a"), []).append(f)
            self.by_kind.setdefault(f.get("kind"), []).append(f)

    @classmethod
    def load(cls, root: Path | str) -> "Store":
        root = Path(root)
        manifest = json.loads(read_text(root / MANIFEST))
        facts = [f for name in contract()["fact_files"] for f in read_jsonl(root / name)]
        return cls(manifest, read_jsonl(root / SOURCES), facts, read_jsonl(root / FINDINGS), read_json(root / COST), root,
                   read_json(root / BUILD))

    def image(self, image_id: str | None) -> dict | None:
        return next((i for i in self.manifest.get("images") or [] if i.get("id") == image_id), None)

    def config(self, config_id: str) -> dict | None:
        return next((c for c in self.manifest.get("hardware") or [] if c.get("id") == config_id), None)

    def default_config(self, image_id: str | None = None) -> str:
        images = sorted(self.manifest["images"], key=lambda i: i["id"])
        chosen = self.image(image_id) or images[0]
        return chosen["pairing"]["default"]

    def covered(self, kind: str, of: str | None) -> dict | None:
        return next((c for c in self.manifest.get("coverage") or [] if c["kind"] == kind and of is not None and c["of"] in (of, "*")),
                    None)

    def visible(self, fact: Mapping[str, Any], image: str | None = None, config: str | None = None) -> bool:
        scope = fact.get("scope") or {}
        if image is not None and scope.get("image") not in (None, image):
            return False
        return config is None or not scope.get("configs") or config in scope["configs"]

    def select(self, kind: str | None = None, plane: str | None = None, image: str | None = None, config: str | None = None,
               held: bool = False) -> list[dict]:
        pool = self.facts if kind is None else self.by_kind.get(kind, [])
        return [f for f in pool
                if (plane is None or f["plane"] == plane) and self.visible(f, image, config) and (not held or f["status"] == "held")]

    def get(self, address: str, config: str | None = None) -> dict | None:
        return next((f for f in self.by_address.get(address, []) if self.visible(f, None, config)), None)

    def source_closure(self, source_id: str, seen: frozenset[str] = frozenset()) -> list[str]:
        s = self.sources.get(source_id)
        if s is None or source_id in seen:
            return []
        seen = seen | {source_id}
        if s["kind"] == "set":
            return [source_id] + [x for m in s.get("members") or [] for x in self.source_closure(m, seen)]
        if s["kind"] == "output":
            return [source_id] + self.source_closure(s["from"], seen)
        return [source_id]

    def fact_direct(self, fact: Mapping[str, Any]) -> list[str]:
        direct = list(fact.get("deps") or []) or [c["src"] for c in fact.get("cites") or []]
        return direct + list((fact.get("gap") or {}).get("searched") or []) + list((fact.get("absent") or {}).get("searched") or [])

    def fact_sources(self, fact: Mapping[str, Any], seen: frozenset[str] = frozenset()) -> list[str]:
        out = self.fact_direct(fact)
        key = fact_key(fact)
        if key not in seen:
            for address in fact.get("premises") or []:
                for premise in self.by_address.get(address, []):
                    out += self.fact_sources(premise, seen | {key})
        return sorted({x for s in out for x in self.source_closure(s)})

    def premise_closure(self, fact: Mapping[str, Any], config: str | None = None, seen: frozenset[str] = frozenset()) -> list[dict]:
        out = []
        for address in fact.get("premises") or []:
            for premise in self.by_address.get(address, []):
                if self.visible(premise, None, config) and fact_key(premise) not in seen:
                    seen = seen | {fact_key(premise)}
                    out.append(premise)
                    out += self.premise_closure(premise, config, seen)
        return out


def manifest_body(manifest: Mapping[str, Any]) -> dict:
    return {k: v for k, v in manifest.items() if k not in ("files", "content")}


def content_of(files: Mapping[str, str], manifest: Mapping[str, Any]) -> str:
    return digest(canon({"files": dict(files), "manifest": digest(canon(manifest_body(manifest)))}))


def disk_files(root: Path) -> dict[str, str | None]:
    out = {}
    for name in contract()["fact_files"] + contract()["content_files"]:
        p = root / name
        out[name] = digest(p.read_bytes()) if p.is_file() else None
    return out


def write(root: Path | str, manifest: Mapping[str, Any], sources: Iterable[Mapping[str, Any]], facts: Iterable[Mapping[str, Any]],
          findings: Iterable[Mapping[str, Any]] = (), cost: Mapping[str, Any] | None = None,
          build: Mapping[str, Any] | None = None) -> dict:
    root = Path(root)
    c = contract()
    facts = sorted(facts, key=fact_key)
    bodies = {name: lines(f for f in facts if f["plane"] == Path(name).stem) for name in c["fact_files"]}
    bodies[SOURCES] = lines(sorted(sources, key=lambda s: s["id"]))
    bodies[FINDINGS] = lines(sorted(findings, key=lambda f: f["key"]))
    files = {name: digest(body) for name, body in sorted(bodies.items())}
    out = {k: v for k, v in manifest.items() if k not in ("contract", "files", "content", "version")}
    out["contract"] = VERSION
    out["version"] = store_version(out["readers"])
    out["files"] = files
    out["content"] = content_of(files, out)
    (root / "facts").mkdir(parents=True, exist_ok=True)
    for name, body in bodies.items():
        write_text(root / name, body)
    write_text(root / MANIFEST, json.dumps(out, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    if cost is not None:
        write_text(root / COST, json.dumps(cost, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    if build is not None:
        write_text(root / BUILD, json.dumps(build, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    return out


def _type_errors(name: str, spec: str, value: Any, store: Store) -> list[str]:
    base, kinds, _, _, is_list, nullable = field_type(spec)
    if value is None:
        return [] if nullable else [f"{name} is null"]
    values = value if is_list else [value]
    if is_list and not isinstance(value, list):
        return [f"{name} is not a list"]
    out = []
    for v in values:
        if base == "s" and not isinstance(v, str):
            out.append(f"{name} is not a string")
        elif base == "i" and (not isinstance(v, int) or isinstance(v, bool)):
            out.append(f"{name} is not an integer")
        elif base == "b" and not isinstance(v, bool):
            out.append(f"{name} is not a boolean")
        elif base == "q" and not is_quantity(v):
            out.append(f"{name} is not a canonical quantity")
        elif base == "a":
            if not isinstance(v, str) or ("*" not in kinds and kind_of(v) not in kinds):
                out.append(f"{name} {v!r} is not an address of {'|'.join(kinds)}")
            elif v not in store.by_address:
                out.append(f"{name} names {v}, which the store does not hold")
    return out


def _fact_errors(fact: Mapping[str, Any], store: Store, paired: set[str]) -> list[str]:
    from . import vocab
    c = contract()
    kind = c["kinds"].get(fact.get("kind"))
    if kind is None:
        return [f"kind {fact.get('kind')!r} is not in the contract"]
    out = []
    if fact.get("plane") != kind["plane"]:
        out.append(f"plane {fact.get('plane')!r} is not the kind's ({kind['plane']})")
    if not address_form(fact["kind"]).match(fact["a"]):
        out.append("address does not match its kind's form")
    status = fact.get("status")
    v = fact.get("v") or {}
    for name in v:
        if name not in kind["fields"]:
            out.append(f"field {name} is not in the contract")
    for name in kind["required"]:
        if name not in v and status == "held":
            out.append(f"field {name} is required")
    for name, value in v.items():
        if name in kind["fields"]:
            out += _type_errors(name, kind["fields"][name], value, store)
    scope = fact.get("scope") or {}
    image, configs = scope.get("image"), scope.get("configs")
    if kind["plane"] in ("binding", "code"):
        if store.image(image or "") is None:
            out.append("a binding or code fact names no image of the store")
        elif fact["a"].split(":")[1] != image.partition(":")[2]:
            out.append("the address does not carry its image")
        if configs:
            out.append("a binding or code fact is not scoped by hardware configuration")
    elif image is not None:
        out.append(f"a {kind['plane']} fact is not scoped by image")
    if configs is not None:
        if kind["plane"] != "board":
            out.append(f"a {kind['plane']} fact is not scoped by hardware configuration")
        out += [f"configuration {x} is not in the store" for x in configs if store.config(x) is None]
    premises = [p for a in fact.get("premises") or [] for p in store.by_address.get(a, [])]
    if status == "held":
        if fact.get("prov") not in c["provenance"]:
            out.append(f"provenance {fact.get('prov')!r} is not in the contract")
        elif fact["prov"].startswith("engineer-") and not fact.get("basis"):
            out.append("engineer provenance carries no basis")
        if not fact.get("cites") and not fact.get("premises"):
            out.append("a held fact has no cite and no premise")
        if any(p["status"] == "gap" for p in premises):
            out.append("a held fact rests on a gap: it is a gap")
    elif status == "gap":
        if not (fact.get("gap") or {}).get("reason"):
            out.append("a gap gives no reason")
        if "prov" in fact:
            out.append("a gap carries a provenance")
    elif status == "absent":
        searched = (fact.get("absent") or {}).get("searched") or []
        if not searched:
            out.append("an absence names no source it searched in full")
        out += [f"an absence searched {s}, which is not a source of the store" for s in searched if s not in store.sources]
        if fact.get("prov") not in c["provenance"]:
            out.append("an absence carries the provenance of its search")
    elif status == "na":
        if fact.get("kind") != "use":
            out.append("only a chip-use slot can be not applicable")
        if not (fact.get("na") or {}).get("reason"):
            out.append("a slot that is not applicable gives no reason")
        if not premises or any(p["plane"] != "silicon" or p["status"] != "held" for p in premises):
            out.append("a slot is not applicable only by a held silicon fact")
    else:
        out.append(f"status {status!r} is not one of {', '.join(c['statuses'])}")
    for cite in fact.get("cites") or []:
        source = store.sources.get(cite.get("src"))
        if source is None:
            out.append(f"cite names {cite.get('src')}, which is not a source of the store")
            continue
        if not any(k in cite for k in ("line", "page", "key")):
            out.append("a cite gives no line, page or key")
        if source["kind"] == "slice" and ("line" in cite or "key" not in cite):
            out.append("a cite on a slice names its key, never a line")
        if source["kind"] == "document" and source["id"] not in paired:
            out.append(f"cites {source['id']}, a document no image is paired with")
    out += [f"dependency {d} is not a source of the store" for d in fact.get("deps") or [] if d not in store.sources]
    if "imported" in fact:
        out += _imported_errors(fact, store)
    out += [f"premise {a} is not in the store" for a in fact.get("premises") or [] if a not in store.by_address]
    low = weakest(p["prov"] for p in premises if p.get("prov"))
    vouched = fact.get("prov") == "engineer-confirmed"      # for the value itself; its premises still say when it goes stale
    if status == "held" and low and not vouched and fact.get("prov") in c["provenance"] and rank(fact["prov"]) > rank(low):
        out.append(f"provenance {fact['prov']} is above its weakest premise ({low})")
    if fact.get("kind") == "use":
        out += _use_errors(fact, store, premises)
    if fact.get("kind") == "bridge" and status == "held":
        out += _bridge_errors(v, fact.get("prov"))
    if fact.get("kind") == "rel" and status == "held":
        out += vocab.rel_errors(v)
        if v.get("predicate") in c["links"] and fact.get("prov") in ("llm-verified", "deterministic"):
            out.append("a link of its own is weaker than its item, or an engineer confirmed it: else the item's field states it")
    if status == "held":
        out += _shape_errors(fact)
    return out


def _imported_errors(fact: Mapping[str, Any], store: Store) -> list[str]:
    mark = fact.get("imported")
    if not isinstance(mark, dict) or not mark.get("key") or (store.sources.get(mark.get("src")) or {}).get("kind") != "translation":
        return ["an imported fact names the translation source it came from and its key there"]
    if mark["src"] not in (fact.get("deps") or []):
        return ["an imported fact depends on the translation it came from"]
    return []


def _plain_errors(value: Any, name: str = "value") -> list[str]:
    if isinstance(value, list):
        return [e for x in value for e in _plain_errors(x, name)]
    if isinstance(value, str) and (NUMBER_TEXT.match(value) or value in ("y", "n")):
        return [f"{name} holds {value!r} as text: a number is an integer and y or n a boolean"]
    return []


def _phandle_errors(v: Mapping[str, Any], image: str | None) -> list[str]:
    value, refs = v.get("value"), v.get("refs")
    entries = [e for e in value if isinstance(e, list)] if isinstance(value, list) else []
    out = []
    prefix = "node:" + str(image).partition(":")[2] + ":"
    for e in entries:
        if not e or not isinstance(e[0], str) or not e[0].startswith(prefix):
            out.append("a phandle entry starts with the address of the node it points at")
        elif any(not isinstance(x, int) or isinstance(x, bool) for x in e[1:]):
            out.append("a phandle entry's cells are integers")
    if refs is None or out:
        return out
    name = str(v.get("name"))
    gpio = name == "gpios" or name.endswith("-gpios")
    if entries and len(refs) != len(entries):
        out.append("refs holds one address a phandle entry")
    for n, r in enumerate(refs):
        if kind_of(r) != ("pin" if gpio else "node"):
            out.append("refs holds the pin of a gpios entry and the target node of every other phandle")
        elif not gpio and n < len(entries) and r != entries[n][0]:
            out.append("refs and the phandle entries name different nodes")
    return out


def _named_integers(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(x, int) and not isinstance(x, bool) for k, x in value.items())


def _shape_errors(fact: Mapping[str, Any]) -> list[str]:
    c = contract()
    kind, v = fact["kind"], fact.get("v") or {}
    out = []
    if kind in c["plain_values"] and "value" in v:
        out += _plain_errors(v["value"])
        if v.get("expr") is not None and v["expr"] == v["value"]:
            out.append("expr repeats value: it is written only where value was resolved to something else")
    for name in c["hex_fields"]:
        k, _, field = name.partition(".")
        if k == kind and v.get(field) is not None and not HEX_TEXT.match(str(v[field])):
            out.append(f"{field} is written 0x and lower-case digits")
    if kind == "prop":
        out += _phandle_errors(v, (fact.get("scope") or {}).get("image"))
    if kind == "field" and v.get("values") is not None and not _named_integers(v["values"]):
        out.append("values maps each enumerated value's name to its integer")
    if kind == "treg" and v.get("fields") is not None:
        fields = v["fields"]
        if not isinstance(fields, dict) or not all(isinstance(x, dict) for x in fields.values()):
            return out + ["fields maps each field's name to its record"]
        for name, x in sorted(fields.items()):
            if set(x) - set(c["register_field_keys"]):
                out.append(f"field {name}: {sorted(set(x) - set(c['register_field_keys']))[0]} is not a key of a register field")
            if any(k in x and (not isinstance(x[k], int) or isinstance(x[k], bool)) for k in ("lsb", "width")):
                out.append(f"field {name}: lsb and width are integers")
            if "step" in x and not is_quantity(x["step"]):
                out.append(f"field {name}: step is not a canonical quantity")
            if "values" in x and not _named_integers(x["values"]):
                out.append(f"field {name}: values maps each name to its integer")
            if any(k in x and not isinstance(x[k], str) for k in ("text", "access", "reset")):
                out.append(f"field {name}: text, access and reset are strings")
    if kind == "pad" and v.get("no_connect") is False:
        out.append("no_connect is true or not written: a marker that was not read is not known to be missing")
    if kind == "guard" and v.get("then") not in c["guard_then"]:
        out.append(f"then {v.get('then')!r} is not one of {', '.join(c['guard_then'])}")
    if kind == "symb" and v.get("linked") is False and v.get("addr") is not None:
        out.append("a symbol the linker dropped has no address")
    return out


def _order_errors(store: Store) -> list[str]:
    seen: dict[tuple, str] = {}
    out = []
    for kind in contract()["ordered"]:
        for f in store.by_kind.get(kind, []):
            v = f.get("v") or {}
            if f["status"] != "held" or v.get("seq") is None:
                continue
            where = (v.get("in") or v.get("caller"), v["seq"])
            if where in seen:
                out.append(f"{fact_key(f)}: seq {v['seq']} is also {seen[where]}'s in the same function")
            seen[where] = f["a"]
    return out


def path_errors(kind: str, path: Any) -> list[str]:
    fields = contract()["kinds"][kind]["fields"]
    out = []
    for alt in str(path).split("|"):
        parts = alt.split(".")
        if parts[0] == "v" and (len(parts) < 2 or parts[1] not in fields):
            out.append(f"{alt} names no field of a {kind} fact")
        elif parts[0] != "v" and parts[0] not in FACT_KEYS:
            out.append(f"{alt} names no member of a fact")
    return out


def pattern_path_errors(p: Mapping[str, Any]) -> list[str]:
    paths = list(p.get("where") or {}) + list((p.get("bind") or {}).values()) + ([p["field"]] if p.get("field") else [])
    return [e for path in paths for e in path_errors(p["kind"], path)]


def _bridge_errors(v: Mapping[str, Any], prov: str | None = None) -> list[str]:
    from . import probe
    out = []
    if v.get("cmp") not in contract()["comparators"]:
        out.append(f"comparator {v.get('cmp')!r} is not in the contract")
    if prov == "llm-verified" and not v.get("verified_by"):
        out.append("an llm-verified bridge names its verifier")
    patterns = [v.get("a"), *(v.get("via") or []), v.get("b")]
    if not all(isinstance(p, dict) and p.get("kind") in contract()["kinds"] for p in patterns):
        return out + ["a bridge side names no kind of the contract"]
    bound: set[str] = set()
    for n, p in enumerate(patterns):
        address = p.get("a")
        if isinstance(address, str) and ORDINAL.search(address):
            out.append("a bridge side names an ordinal address, which moves when the code above it does")
        out += pattern_path_errors(p)
        literal = isinstance(address, str) and not probe.is_glob(address)
        if n and not literal and not (probe.variables_used(p) & bound):
            out.append("a bridge side is a pattern with no join to the side before it")
        if not n and not literal and len(patterns) == 2 and not probe.variables_used(patterns[1]):
            out.append("a bridge side is a pattern with no join to the other side")
        bound |= set(p.get("bind") or {})
    return out


def _slot_errors(spec: Any, v: Mapping[str, Any], store: Store) -> list[str]:
    if isinstance(spec, list):
        return [] if v.get("value") in spec else [f"value {v.get('value')!r} is not one of {', '.join(spec)}"]
    if spec == "q":
        return [] if is_quantity(v.get("quantity")) else ["the setting takes a quantity"]
    return _type_errors("value", spec, v.get("value"), store)


def _use_errors(fact: Mapping[str, Any], store: Store, premises: list[dict]) -> list[str]:
    c = contract()
    v = fact.get("v") or {}
    image = store.image((fact.get("scope") or {}).get("image") or "") or {}
    frame = c["frame"].get(v.get("aspect"))
    out = []
    if frame is None:
        return [f"aspect {v.get('aspect')!r} is not in the chip-use frame"]
    setting = str(v.get("setting"))
    if setting.partition(".")[0] not in frame["required"] + frame["optional"]:
        out.append(f"setting {setting} is not in the {v['aspect']} frame")
    if fact["a"].split(":", 2)[2] != f"{v['aspect']}:{str(v.get('subject')).split(':', 2)[-1]}#{setting}":
        out.append("the address is not <aspect>:<subject>#<setting>")
    if str(v.get("subject")).split(":")[1:2] != str(image.get("chip")).split(":")[1:2]:
        out.append("the subject is not on the image's chip")
    if v.get("basis") not in BASIS:
        out.append(f"basis {v.get('basis')!r} is neither read nor inferred")
    how = v.get("how")
    if how not in c["how"].get(image.get("binding"), []) + c["how"]["any"]:
        out.append(f"how {how!r} is not a source of the {image.get('binding')} binding")
    for row in v.get("stated") or []:
        if not isinstance(row, dict) or row.get("by") not in store.by_address or "value" not in row:
            out.append("a stated value names a fact of the store and its value")
    if fact.get("status") == "held":
        prov = fact.get("prov")
        if v.get("value") is None and v.get("quantity") is None:
            out.append("a held chip-use line has no value")
        elif setting in frame.get("values", {}):
            out += _slot_errors(frame["values"][setting], v, store)
        if v.get("basis") == "read":
            if prov in c["provenance"] and rank(prov) < rank("deterministic"):
                out.append("a read chip-use line is below deterministic")
            if how in c["how"]["inferred_only"]:
                out.append(f"a line from {how} is inferred, never read")
            cited = any((store.sources.get(x.get("src")) or {}).get("kind") == "output" for x in fact.get("cites") or [])
            derived = not fact.get("cites") and premises and all(
                p["status"] == "held" and (p["v"].get("basis") == "read" if p["kind"] == "use" else rank(p["prov"]) >= rank("deterministic"))
                for p in premises)
            if not cited and not derived:
                out.append("a read chip-use line cites a build output")
        if v.get("basis") == "inferred" and prov not in INFERRED_PROV:
            out.append("an inferred chip-use line is proposed until an engineer confirms it")
        if how == "idiom":
            idioms = [p for p in premises if p["kind"] == "idiom"]
            if len(idioms) != 1:
                out.append("a line from an idiom names that one idiom as a premise")
            elif (prov == "engineer-confirmed") != str(idioms[0].get("prov")).startswith("engineer-"):
                out.append("a line from an idiom is engineer-confirmed exactly when its idiom is")
    if image.get("built") is False and fact.get("status") == "held":
        out.append("chip use is held for an image the atlas saw no build of")
    return out


def universe(store: Store, image: Mapping[str, Any]) -> dict[str, list[str]]:
    if not image.get("built"):
        return {"pin": [], "periph": []}
    config = image["pairing"]["default"]
    pins = {p["v"]["chip_pin"] for p in store.select(kind="pad", config=config, held=True)
            if p["v"].get("part") == image.get("part") and p["v"].get("chip_pin") and p["v"].get("net")}
    periphs = {g["v"]["periph"] for g in store.select(kind="gate", held=True)
               if (store.get(g["v"]["periph"]) or {"v": {}})["v"].get("chip") == image.get("chip")}
    periphs |= {f["v"]["bus"] for f in store.select(kind="dev", image=image["id"], held=True) if f["v"].get("bus")}
    return {"pin": sorted(pins), "periph": sorted(periphs)}


def slots(store: Store, image: Mapping[str, Any]) -> dict[tuple[str, str], set[str]]:
    frames = contract()["frame"]
    seen: dict[tuple[str, str], set[str]] = {}
    for aspect, subjects in universe(store, image).items():
        for subject in subjects:
            seen[(aspect, subject)] = set()
    for f in store.select(kind="use", image=image["id"]):
        v = f.get("v") or {}
        seen.setdefault((str(v.get("aspect")), str(v.get("subject"))), set()).add(str(v.get("setting")))
    return {k: v | set(frames.get(k[0], {}).get("required", [])) for k, v in seen.items()}


def _frame_errors(store: Store) -> list[str]:
    out = []
    for image in store.manifest.get("images") or []:
        said: dict[tuple[str, str], set[str]] = {}
        for f in store.select(kind="use", image=image["id"]):
            v = f.get("v") or {}
            said.setdefault((str(v.get("aspect")), str(v.get("subject"))), set()).add(str(v.get("setting")))
        for (aspect, subject), settings in sorted(slots(store, image).items()):
            for need in sorted(settings - said.get((aspect, subject), set())):
                out.append(f"{image['id']} {aspect} {subject}: the frame's {need} is neither a line, a gap, an absence nor not applicable")
    return out


def _repeats(values: Iterable[Any], what: str) -> list[str]:
    seen, out = set(), []
    for v in values:
        if v in seen:
            out.append(f"{what} {v} is used twice")
        seen.add(v)
    return out


def _manifest_errors(store: Store) -> list[str]:
    c = contract()
    m = store.manifest
    out = []
    if str(m.get("contract", "")).split(".")[0] != VERSION.split(".")[0]:
        out.append(f"contract {m.get('contract')} is not this contract's major version ({VERSION})")
    readers = m.get("readers") or []
    if m.get("version") != store_version(readers):
        out.append("the store version does not match the contract and reader versions")
    out += _repeats((r.get("name") for r in readers), "reader")
    for r in readers:
        if not r.get("version") or not HEX.match(str(r.get("code", ""))):
            out.append(f"reader {r.get('name')}: a version and a hash of its code")
        if not set(r.get("planes") or []) <= set(c["planes"]):
            out.append(f"reader {r.get('name')}: a plane outside the contract")
        if "imported" in r and not all((r["imported"] or {}).get(k) for k in ("from", "version", "tool")):
            out.append(f"reader {r.get('name')}: an import says from where, at what version and by which tool")
    claimed = {p for r in readers for p in r.get("planes") or []}
    out += [f"plane {p} holds facts and no reader is listed for it" for p in c["planes"] if store.select(plane=p) and p not in claimed]
    if not any(r.get("name") == "rules" for r in readers):
        out.append("the rules are a listed reader")
    state = m.get("state") or {}
    roots = state.get("roots") or []
    images = m.get("images") or []
    if state.get("id") != state_id(roots, [i["ic"] for i in images]):
        out.append("the firmware state id does not hash its roots and image configurations")
    out += _repeats((r["name"] for r in roots), "root")
    for r in roots:
        if r.get("role") not in c["root_roles"]:
            out.append(f"root {r['name']}: role {r.get('role')!r} is not in the contract")
        if not r.get("commit") and not r.get("tree"):
            out.append(f"root {r['name']}: neither a commit nor a hash of its tree")
    if sum(1 for r in roots if r.get("role") == "firmware") != 1:
        out.append("exactly one root is the firmware repository")
    hardware = m.get("hardware") or []
    config_ids = {h["id"] for h in hardware}
    out += _repeats((h["id"] for h in hardware), "hardware configuration") + _repeats((h.get("key") for h in hardware), "hardware key")
    for h in hardware:
        if h.get("key") != hardware_key(h["boards"], h["variant"]):
            out.append(f"{h['id']}: the key does not hash its boards, reworks and variant")
        if h.get("base") and h["base"] not in config_ids:
            out.append(f"{h['id']}: base {h['base']} is not in the store")
    out += _repeats((i["id"] for i in images), "image")
    root_names = {r["name"] for r in roots}
    for i in images:
        identity = i.get("identity") or {}
        if i.get("ic") != image_config_id(identity):
            out.append(f"{i['id']}: the image configuration id does not hash its identity")
        if i.get("binding") not in c["bindings"]:
            out.append(f"{i['id']}: binding {i.get('binding')!r} is not in the contract")
        elif set(identity) != set(c["identity"]["common"]) | set(c["identity"][i["binding"]]):
            out.append(f"{i['id']}: the identity is not the {i['binding']} binding's keys")
        elif (identity["platform"] or {}).get("root") not in root_names:
            out.append(f"{i['id']}: the platform names no root of the state")
        recipe = identity.get("recipe") or {}
        if recipe.get("by") not in c["recipe_by"] or not isinstance(recipe.get("steps"), list):
            out.append(f"{i['id']}: the recipe says who builds and in which steps")
        if store.get(i.get("chip", "")) is None:
            out.append(f"{i['id']}: chip {i.get('chip')} is not a silicon fact")
        part = store.by_address.get(i.get("part") or "")
        if not part or any(p["v"].get("chip") != i.get("chip") for p in part):
            out.append(f"{i['id']}: part {i.get('part')} is not a board part carrying its chip")
        pairing = i.get("pairing") or {}
        out += [f"{i['id']}: paired configuration {x} is not in the store" for x in pairing.get("configs") or [] if x not in config_ids]
        if pairing.get("default") not in (pairing.get("configs") or []):
            out.append(f"{i['id']}: the default configuration is not one it is paired with")
        if pairing.get("prov") not in c["provenance"] or not pairing.get("basis"):
            out.append(f"{i['id']}: the pairing has no provenance or no basis")
        out += [f"{i['id']}: output {x} is not a source" for x in i.get("outputs") or [] if x not in store.sources]
        documents = [store.sources.get(x) for x in pairing.get("documents") or []]
        out += [f"{i['id']}: document {x} is not a document source" for x, d in zip(pairing.get("documents") or [], documents)
                if d is None or d["kind"] != "document"]
        drawn = {(d.get("board"), d.get("revision")) for d in documents if d and d.get("role") == "schematic"}
        for x in pairing.get("configs") or []:
            for b in (store.config(x) or {}).get("boards") or []:
                if (b["board"], b["revision"]) not in drawn:
                    out.append(f"{i['id']}: no paired schematic of board {b['board']} revision {b['revision']} ({x})")
        if i.get("built") and (not i.get("outputs") or not recipe.get("steps")):
            out.append(f"{i['id']}: built, with no build output or no recipe step")
        if not i.get("built") and not i.get("unbuilt"):
            out.append(f"{i['id']}: not built, with no reason")
    for row in m.get("coverage") or []:
        if row.get("kind") not in c["kinds"] or not COVER_OF.match(str(row.get("of"))) or not row.get("sources"):
            out.append(f"coverage {row.get('kind')} of {row.get('of')}: a kind, what it covers and the sources read in full")
        out += [f"coverage {row.get('kind')} of {row.get('of')}: {s} is not a source" for s in row.get("sources") or [] if s not in store.sources]
    return out


def set_version(store_or_sources: Any, s: Mapping[str, Any]) -> str:
    sources = store_or_sources.sources if isinstance(store_or_sources, Store) else store_or_sources
    return digest(canon(sorted([m, sources[m]["version"]] for m in s.get("members") or [] if m in sources)))


def _source_errors(store: Store) -> list[str]:
    c = contract()
    out = []
    roots = {r["name"] for r in (store.manifest.get("state") or {}).get("roots") or []}
    for s in store.sources.values():
        roles = c["source_kinds"].get(s.get("kind"))
        if roles is None:
            out.append(f"{s['id']}: kind {s.get('kind')!r} is not in the contract")
        elif s.get("role") not in roles:
            out.append(f"{s['id']}: role {s.get('role')!r} is not a {s['kind']} role")
        if not HEX.match(str(s.get("version", ""))):
            out.append(f"{s['id']}: the version is not a SHA-1 or SHA-256 in hex")
        kind = s.get("kind")
        if kind == "file" and s.get("root") not in roots:
            out.append(f"{s['id']}: a file names the root of the state it was read in")
        if kind == "document" and s.get("role") in c["board_documents"]["roles"] and not (s.get("board") and s.get("revision")):
            out.append(f"{s['id']}: a board document names its board and revision")
        if kind == "set":
            out += [f"{s['id']}: member {x} is not a source" for x in s.get("members") or [] if x not in store.sources]
            if s.get("version") != set_version(store, s):
                out.append(f"{s['id']}: the version does not hash its members")
        if kind == "output":
            made_from = store.sources.get(s.get("from")) or {}
            if made_from.get("kind") != "set":
                out.append(f"{s['id']}: an output names the set of inputs it was built from")
            elif s.get("version") != output_version(s["role"], s["path"], made_from["version"]):
                out.append(f"{s['id']}: an output's version hashes its role, its path and its inputs, never its bytes")
            if s.get("made_by") == "reader" and not any((store.sources.get(x) or {}).get("kind") == "tool" for x in made_from.get("members") or []):
                out.append(f"{s['id']}: an output a reader made names the tool that made it among its inputs")
        if kind == "slice" and ((store.sources.get(s.get("of")) or {}).get("kind") != "set" or not s.get("key")):
            out.append(f"{s['id']}: a slice names its key and the set of inputs it is cut from")
        if kind == "translation" and (not isinstance(s.get("of"), list) or not s["of"]
                                      or any((store.sources.get(x) or {}).get("kind") != "document" for x in s["of"])):
            out.append(f"{s['id']}: a translation names the documents it was made from")
    return out


def _finding_errors(store: Store) -> list[str]:
    from . import rules
    out = []
    for f in store.findings:
        if f.get("state") not in FINDING_STATES:
            out.append(f"{f.get('key')}: state {f.get('state')!r} is not in the contract")
        if f.get("key") != finding_key(f.get("rule", ""), f.get("config", ""), f.get("subject") or []):
            out.append(f"{f.get('key')}: the key is not rule|configuration|sorted subject")
        if store.config(f.get("config", "")) is None:
            out.append(f"{f.get('key')}: configuration {f.get('config')} is not in the store")
        facts = [s.get("fact") for s in f.get("sides") or [] if s.get("fact")] + list(f.get("premises") or [])
        out += [f"{f.get('key')}: {a} is not in the store" for a in facts if a not in store.by_address]
        if f.get("state") == "raised":
            if len(f.get("sides") or []) != 2:
                out.append(f"{f.get('key')}: a raised finding has two sides")
            if f.get("prov") == "proposed":
                out.append(f"{f.get('key')}: raised from a proposed fact")
        if f.get("state") == "not-run" and not f.get("reason"):
            out.append(f"{f.get('key')}: not run, with no reason")
    out += _repeats((f.get("key") for f in store.findings), "finding key")
    if not out and store.findings != sorted(rules.run(store), key=lambda f: f["key"]):
        out.append("the findings are not what the listed rules give from this store")
    listed = next((r for r in store.manifest.get("readers") or [] if r.get("name") == "rules"), None)
    if listed and (listed.get("version"), listed.get("code")) != (rules.reader()["version"], rules.reader()["code"]):
        out.append("the rules reader listed is not the rules that ship with this contract")
    return out


def _file_errors(store: Store) -> list[str]:
    out = []
    files = disk_files(store.root)
    for name in files:
        p = store.root / name
        if p.is_file() and read_text(p) != lines(read_jsonl(p)):
            out.append(f"{name}: not in canonical JSON, one record a line")
    if files != store.manifest.get("files"):
        out.append("the manifest's file hashes do not match the files")
    if store.manifest.get("content") != content_of(store.manifest.get("files") or {}, store.manifest):
        out.append("the content hash does not hash the manifest and the file hashes")
    for name in contract()["fact_files"]:
        rows = read_jsonl(store.root / name)
        if [fact_key(r) for r in rows] != sorted(fact_key(r) for r in rows):
            out.append(f"{name}: facts are not sorted by key")
    folders = {str(o.get("folder")) for o in (store.build.get("outputs") or {}).values() if o.get("folder")}
    hashed = [read_text(store.root / n) for n in files if (store.root / n).is_file()] + [canon(manifest_body(store.manifest))]
    out += [f"the build folder {folder} is in the hashed content" for folder in sorted(folders) if any(folder in text for text in hashed)]
    return out


def comes_from(store: Store, fact: Mapping[str, Any], of: str) -> bool:
    """Whether a fact is of what a `read` row counts: an image, a board or a chip by its address, a source by its cites."""
    if of == "*":
        return True
    if of.startswith("src:"):
        return of in store.fact_direct(fact) or any(c.get("src") == of for c in fact.get("cites") or [])
    return fact["a"].split(":")[1] == of.partition(":")[2]


def _read_errors(store: Store) -> list[str]:
    """A covered plane holds its facts: a source that held records of a kind left one, and what claims cover says how many it held."""
    out, counted = [], {}
    for row in store.manifest.get("read") or []:
        kind, of, records = row.get("kind"), str(row.get("of")), row.get("records")
        if kind not in contract()["kinds"] or not (COVER_OF.match(of) or of in store.sources) or type(records) is not int or records < 0:
            out.append(f"read {kind} of {of}: a kind, what was read and how many records it held")
            continue
        counted[(kind, of)] = records
        if records and not any(comes_from(store, f, of) for f in store.by_kind.get(kind, [])):
            out.append(f"read {kind} of {of}: the source held {records} and the store holds none")
    for row in store.manifest.get("coverage") or []:
        if (row["kind"], row["of"]) not in counted:
            out.append(f"coverage {row['kind']} of {row['of']}: nothing says how many records its sources held")
    out += _repeats((f"{r.get('kind')} of {r.get('of')}" for r in store.manifest.get("read") or []), "read")
    return out


def paired_documents(store: Store) -> set[str]:
    return {d for i in store.manifest.get("images") or [] for d in (i.get("pairing") or {}).get("documents") or []}


def fact_errors(fact: Mapping[str, Any], store: Store) -> list[str]:
    try:
        return _fact_errors(fact, store, paired_documents(store))
    except MALFORMED as e:
        return [f"the fact is malformed: {type(e).__name__}: {e}"]


def _checked(store: Store) -> list[str]:
    from . import vocab
    out = _manifest_errors(store) + _source_errors(store)
    paired = paired_documents(store)
    keys: dict[str, int] = {}
    for f in store.facts:
        keys[fact_key(f)] = keys.get(fact_key(f), 0) + 1
        out += [f"{fact_key(f)}: {e}" for e in _fact_errors(f, store, paired)]
    out += [f"{k}: {n} facts share the key" for k, n in sorted(keys.items()) if n > 1]
    for address, facts in sorted(store.by_address.items()):
        scopes = [set((f.get("scope") or {}).get("configs") or ["*"]) for f in facts]
        if len(facts) > 1 and (any("*" in s for s in scopes) or sum(len(s) for s in scopes) != len(set().union(*scopes))):
            out.append(f"{address}: its facts overlap in hardware configuration")
    out += _frame_errors(store) + _order_errors(store) + _read_errors(store) + vocab.writer_errors(store)
    built = {i["id"] for i in store.manifest.get("images") or [] if i.get("built")}
    for f in store.select(plane="binding", held=True) + store.select(plane="code", held=True):
        if f["scope"].get("image") not in built:
            out.append(f"{fact_key(f)}: a firmware fact is held for an image the atlas saw no build of")
    if not out:
        out = _finding_errors(store)
    if store.root is not None:
        out += _file_errors(store)
    return out


def check(store: Store) -> list[str]:
    try:
        return _checked(store)
    except MALFORMED as e:
        return [f"the store is malformed: {type(e).__name__}: {e}"]


def _moved(store: Store, changed: Mapping[str, str | None]) -> set[str]:
    moved = {i for i, v in changed.items() if i in store.sources and store.sources[i]["version"] != v}
    grew = True
    while grew:
        grew = False
        for s in store.sources.values():
            if s["id"] in moved:
                continue
            if s["kind"] == "set" and any(m in moved for m in s.get("members") or []):
                moved.add(s["id"])
                grew = True
            elif s["kind"] == "output" and s.get("from") in moved:
                moved.add(s["id"])
                grew = True
            elif s["kind"] == "slice" and s["id"] not in changed and s.get("of") in moved:
                moved.add(s["id"])
                grew = True
    return moved


def _widened(store: Store, new: Iterable[Mapping[str, str]]) -> set[str]:
    paths = [f"{n['root']}:{n['path']}" for n in new]
    return {s["id"] for s in store.sources.values() if s["kind"] == "set"
            and any(fnmatch.fnmatchcase(p, pattern) for p in paths for pattern in s.get("roots") or [])}


def _mark(store: Store, sources: list[str], direct: list[str], moved: set[str], widened: set[str], unseen: set[str],
          changed: Mapping[str, str | None], held: bool) -> dict:
    named = set(sources)
    for s in direct:
        row = store.sources.get(s) or {}
        if row.get("kind") == "slice" and s in moved:
            named |= set(store.source_closure(row["of"]))
    stale = sorted({store.sources[s].get("path") or s for s in named
                    if s in moved and store.sources[s]["kind"] not in ("set", "output", "slice")})
    if stale or any(s in moved for s in sources):
        return {"mark": "stale", "files": stale}
    slices = [store.sources[s] for s in sources if store.sources[s]["kind"] == "slice"]
    wide = sorted({store.sources[s]["path"] for s in sources if s in widened}
                  | {store.sources[x["of"]]["path"] for x in slices if x["of"] in widened and x["id"] not in changed})
    if wide or any(s in unseen for s in sources) or (held and not sources):
        return {"mark": "unknown", "files": sorted(set(wide) | {store.sources[s].get("path") or s for s in sources if s in unseen})}
    return {"mark": "fresh", "files": []}


def marks(store: Store, changed: Mapping[str, str | None], unseen: Iterable[str] = (),
          new: Iterable[Mapping[str, str]] = ()) -> dict[str, dict]:
    unseen = set(unseen)
    moved, widened = _moved(store, changed), _widened(store, new)
    out = {}
    for f in store.facts:
        direct = [x for a in [f, *store.premise_closure(f)] for x in store.fact_direct(a)]
        out[fact_key(f)] = _mark(store, store.fact_sources(f), direct, moved, widened, unseen, changed, f["status"] == "held")
    return out


def coverage_marks(store: Store, changed: Mapping[str, str | None], unseen: Iterable[str] = (),
                   new: Iterable[Mapping[str, str]] = ()) -> dict[str, dict]:
    moved, widened = _moved(store, changed), _widened(store, new)
    out = {}
    for row in store.manifest.get("coverage") or []:
        sources = sorted({x for s in row["sources"] for x in store.source_closure(s)})
        out[f"{row['kind']}|{row['of']}"] = _mark(store, sources, row["sources"], moved, widened, set(unseen), changed, True)
    return out


def finding_marks(store: Store, changed: Mapping[str, str | None], unseen: Iterable[str] = (),
                  new: Iterable[Mapping[str, str]] = ()) -> dict[str, dict]:
    facts = marks(store, changed, unseen, new)
    out = {}
    for f in store.findings:
        addresses = [s["fact"] for s in f.get("sides") or [] if s.get("fact")] + list(f.get("premises") or []) + \
            [a for a in f["subject"] if a in store.by_address]
        rows = [facts[fact_key(x)] for a in sorted(set(addresses)) for x in store.by_address.get(a, [])
                if store.visible(x, None, f["config"])]
        files = sorted({p for r in rows if r["mark"] == "stale" for p in r["files"]})
        if any(r["mark"] == "stale" for r in rows):
            out[f["key"]] = {"mark": "stale", "files": files}
        elif any(r["mark"] == "unknown" for r in rows):
            out[f["key"]] = {"mark": "unknown", "files": sorted({p for r in rows for p in r["files"]})}
        else:
            out[f["key"]] = {"mark": "fresh", "files": []}
    return out
