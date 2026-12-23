from __future__ import annotations

import functools
import hashlib
import json
import re
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping

DATA = Path(__file__).resolve().parent / "data" / "contract.toml"
MANIFEST = "store.json"
SOURCES = "sources.jsonl"
FINDINGS = "findings.jsonl"
COST = "cost.json"
HEX = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
QUANTITY = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s*([pnuµmkMG]?)(Ohm|Hz|degC|bit|Ah|Wh|ppm|[VAsFHWB%]?)\s*$")
PREFIX = {"": 0, "p": -12, "n": -9, "u": -6, "µ": -6, "m": -3, "k": 3, "M": 6, "G": 9}
RATIO = {"%": -2, "ppm": -6, "": 0}
FIELD_TYPE = re.compile(r"^(s|i|b|q|x|a)(?::([a-z|]+))?(\[\])?(\?)?$")
BASIS = ("read", "inferred")
INFERRED_PROV = ("proposed", "engineer-confirmed", "engineer-declared")
FINDING_STATES = ("raised", "fixed", "not-run")


@functools.lru_cache(maxsize=1)
def contract() -> dict[str, Any]:
    with open(DATA, "rb") as f:
        return tomllib.load(f)


VERSION = contract()["version"]


def canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(text: str | bytes) -> str:
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


def decimal_text(d: Decimal) -> str:
    if d == 0:
        return "0"
    text = format(d.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def quantity(text: str) -> dict[str, str]:
    m = QUANTITY.match(text)
    if not m:
        raise ValueError(f"{text!r} is not a quantity: a number, an SI prefix and one of {', '.join(contract()['units'])}")
    number, prefix, unit = m.groups()
    if unit in RATIO:
        if prefix:
            raise ValueError(f"{text!r} has a prefix and no unit")
        return {"n": decimal_text(Decimal(number).scaleb(RATIO[unit])), "u": "1"}
    return {"n": decimal_text(Decimal(number).scaleb(PREFIX[prefix])), "u": unit}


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


def state_id(commit: str, dirty: Iterable[Mapping[str, str]], image_configs: Iterable[str]) -> str:
    body = {"commit": commit, "dirty": sorted(({"path": d["path"], "version": d["version"]} for d in dirty), key=lambda d: d["path"]),
            "images": sorted(image_configs)}
    return "fs-" + digest(canon(body))[:12]


def hardware_key(boards: Iterable[Mapping[str, Any]], variant: str) -> str:
    body = {"boards": sorted(({"board": b["board"], "revision": b["revision"], "reworks": sorted(b.get("reworks") or [])}
                              for b in boards), key=lambda b: b["board"]), "variant": variant}
    return digest(canon(body))[:12]


def store_version(readers: Iterable[Mapping[str, str]]) -> str:
    body = sorted(({"name": r["name"], "version": r["version"]} for r in readers), key=lambda r: r["name"])
    return f"fm-{VERSION}-{digest(canon(body))[:8]}"


def fact_key(fact: Mapping[str, Any]) -> str:
    configs = (fact.get("scope") or {}).get("configs")
    return fact["a"] + "|" + (",".join(sorted(configs)) if configs else "*")


def finding_key(rule: str, config: str, subject: Iterable[str]) -> str:
    return f"{rule}|{config}|{','.join(sorted(set(subject)))}"


def kind_of(address: str) -> str:
    return address.partition(":")[0]


def lines(rows: Iterable[Mapping[str, Any]]) -> str:
    return "".join(canon(r) + "\n" for r in rows)


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


class Store:
    def __init__(self, manifest: dict, sources: list[dict], facts: list[dict], findings: list[dict] | None = None,
                 cost: dict | None = None, root: Path | None = None):
        self.manifest = manifest
        self.sources = {s["id"]: s for s in sources}
        self.facts = sorted(facts, key=fact_key)
        self.findings = sorted(findings or [], key=lambda f: f["key"])
        self.cost = cost or {}
        self.root = root
        self.by_address: dict[str, list[dict]] = {}
        for f in self.facts:
            self.by_address.setdefault(f["a"], []).append(f)

    @classmethod
    def load(cls, root: Path | str) -> "Store":
        root = Path(root)
        manifest = json.loads((root / MANIFEST).read_text())
        facts = [f for name in contract()["fact_files"] for f in read_jsonl(root / name)]
        cost = json.loads((root / COST).read_text()) if (root / COST).is_file() else {}
        return cls(manifest, read_jsonl(root / SOURCES), facts, read_jsonl(root / FINDINGS), cost, root)

    def image(self, image_id: str) -> dict | None:
        return next((i for i in self.manifest["images"] if i["id"] == image_id), None)

    def config(self, config_id: str) -> dict | None:
        return next((c for c in self.manifest["hardware"] if c["id"] == config_id), None)

    def visible(self, fact: Mapping[str, Any], image: str | None = None, config: str | None = None) -> bool:
        scope = fact.get("scope") or {}
        if image is not None and scope.get("image") not in (None, image):
            return False
        return config is None or not scope.get("configs") or config in scope["configs"]

    def select(self, kind: str | None = None, plane: str | None = None, image: str | None = None, config: str | None = None,
               held: bool = False) -> list[dict]:
        return [f for f in self.facts
                if (kind is None or f["kind"] == kind) and (plane is None or f["plane"] == plane)
                and self.visible(f, image, config) and (not held or f["status"] == "held")]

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

    def fact_sources(self, fact: Mapping[str, Any], seen: frozenset[str] = frozenset()) -> list[str]:
        out = list(fact.get("deps") or []) or [c["src"] for c in fact.get("cites") or []]
        key = fact_key(fact)
        if key not in seen:
            for address in fact.get("premises") or []:
                for premise in self.by_address.get(address, []):
                    out += self.fact_sources(premise, seen | {key})
        return sorted({x for s in out for x in self.source_closure(s)})



def content_of(files: Mapping[str, str]) -> str:
    return digest(canon(dict(files)))


def write(root: Path | str, manifest: Mapping[str, Any], sources: Iterable[Mapping[str, Any]], facts: Iterable[Mapping[str, Any]],
          findings: Iterable[Mapping[str, Any]] = (), cost: Mapping[str, Any] | None = None) -> dict:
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
    out["content"] = content_of(files)
    (root / "facts").mkdir(parents=True, exist_ok=True)
    for name, body in bodies.items():
        (root / name).write_text(body)
    (root / MANIFEST).write_text(json.dumps(out, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
    if cost is not None:
        (root / COST).write_text(json.dumps(cost, sort_keys=True, indent=1) + "\n")
    return out


def _type_errors(name: str, spec: str, value: Any, store: Store) -> list[str]:
    m = FIELD_TYPE.match(spec)
    base, kinds, is_list, nullable = m.groups()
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
            if not isinstance(v, str) or (kinds and kind_of(v) not in kinds.split("|")):
                out.append(f"{name} {v!r} is not an address of {kinds or 'any kind'}")
            elif v not in store.by_address:
                out.append(f"{name} names {v}, which the store does not hold")
    return out


def _fact_errors(fact: Mapping[str, Any], store: Store) -> list[str]:
    c = contract()
    kind = c["kinds"].get(fact.get("kind"))
    if kind is None:
        return [f"kind {fact.get('kind')!r} is not in the contract"]
    out = []
    if fact.get("plane") != kind["plane"]:
        out.append(f"plane {fact.get('plane')!r} is not the kind's ({kind['plane']})")
    if not re.match(kind["address"], fact["a"]):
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
    if status == "held":
        if fact.get("prov") not in c["provenance"]:
            out.append(f"provenance {fact.get('prov')!r} is not in the contract")
        elif fact["prov"].startswith("engineer-") and not fact.get("basis"):
            out.append("engineer provenance carries no basis")
        if not fact.get("cites") and not fact.get("premises"):
            out.append("a held fact has no cite and no premise")
    elif status == "gap":
        if not (fact.get("gap") or {}).get("reason"):
            out.append("a gap gives no reason")
        if "prov" in fact:
            out.append("a gap carries a provenance")
    else:
        out.append(f"status {status!r} is neither held nor gap")
    for cite in fact.get("cites") or []:
        if cite.get("src") not in store.sources:
            out.append(f"cite names {cite.get('src')}, which is not a source of the store")
        if not any(k in cite for k in ("line", "page", "key")):
            out.append("a cite gives no line, page or key")
    out += [f"dependency {d} is not a source of the store" for d in fact.get("deps") or [] if d not in store.sources]
    premises = [p for a in fact.get("premises") or [] for p in store.by_address.get(a, [])]
    out += [f"premise {a} is not in the store" for a in fact.get("premises") or [] if a not in store.by_address]
    low = weakest(p["prov"] for p in premises if p.get("prov"))
    if status == "held" and low and fact.get("prov") in c["provenance"] and rank(fact["prov"]) > rank(low):
        out.append(f"provenance {fact['prov']} is above its weakest premise ({low})")
    if fact.get("kind") == "use":
        out += _use_errors(fact, store)
    if fact.get("kind") == "bridge" and status == "held":
        if v.get("pair") not in c["pairs"]:
            out.append(f"pair {v.get('pair')!r} is not in the contract")
        if v.get("cmp") not in c["comparators"]:
            out.append(f"comparator {v.get('cmp')!r} is not in the contract")
    return out


def _use_errors(fact: Mapping[str, Any], store: Store) -> list[str]:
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
    if fact["a"].split(":", 2)[2] != f"{v['aspect']}.{str(v.get('subject')).partition('.')[2]}#{setting}":
        out.append("the address is not <aspect>.<subject>#<setting>")
    if v.get("basis") not in BASIS:
        out.append(f"basis {v.get('basis')!r} is neither read nor inferred")
    if v.get("how") not in c["how"].get(image.get("binding"), []) + c["how"]["any"]:
        out.append(f"how {v.get('how')!r} is not a source of the {image.get('binding')} binding")
    if fact.get("status") == "held":
        prov = fact.get("prov")
        if "value" not in v and "quantity" not in v:
            out.append("a held chip-use line has no value")
        if v.get("basis") == "read" and prov in c["provenance"] and rank(prov) < rank("deterministic"):
            out.append("a read chip-use line is below deterministic")
        if v.get("basis") == "inferred" and prov not in INFERRED_PROV:
            out.append("an inferred chip-use line is proposed until an engineer confirms it")
    if image.get("built") is False and fact.get("status") == "held":
        out.append("chip use is held for an image the atlas saw no build of")
    return out


def _frame_errors(store: Store) -> list[str]:
    frames = contract()["frame"]
    seen: dict[tuple[str, str, str], set[str]] = {}
    for f in store.select(kind="use"):
        v = f.get("v") or {}
        seen.setdefault((f["scope"]["image"], str(v.get("aspect")), str(v.get("subject"))), set()).add(str(v.get("setting")))
    out = []
    for (image, aspect, subject), settings in sorted(seen.items()):
        for need in frames.get(aspect, {}).get("required", []):
            if need not in settings:
                out.append(f"{image} {aspect} {subject}: the frame's {need} is neither a line nor a gap")
    return out


def _manifest_errors(store: Store) -> list[str]:
    c = contract()
    m = store.manifest
    out = []
    if str(m.get("contract", "")).split(".")[0] != VERSION.split(".")[0]:
        out.append(f"contract {m.get('contract')} is not this contract's major version ({VERSION})")
    if m.get("version") != store_version(m.get("readers") or []):
        out.append("the store version does not match the contract and reader versions")
    state = m.get("state") or {}
    images = m.get("images") or []
    if state.get("id") != state_id(state.get("commit", ""), state.get("dirty") or [], [i["ic"] for i in images]):
        out.append("the firmware state id does not hash its commit, dirty part and image configurations")
    config_ids = {h["id"] for h in m.get("hardware") or []}
    for h in m.get("hardware") or []:
        if h.get("key") != hardware_key(h["boards"], h["variant"]):
            out.append(f"{h['id']}: the key does not hash its boards, reworks and variant")
        if h.get("base") and h["base"] not in config_ids:
            out.append(f"{h['id']}: base {h['base']} is not in the store")
    if sum(1 for h in m.get("hardware") or [] if h.get("primary")) != 1:
        out.append("exactly one hardware configuration is the primary")
    for i in images:
        if i.get("ic") != image_config_id(i["identity"]):
            out.append(f"{i['id']}: the image configuration id does not hash its identity")
        if i.get("binding") not in c["bindings"]:
            out.append(f"{i['id']}: binding {i.get('binding')!r} is not in the contract")
        if store.get(i.get("chip", "")) is None:
            out.append(f"{i['id']}: chip {i.get('chip')} is not a silicon fact")
        pairing = i.get("pairing") or {}
        out += [f"{i['id']}: paired configuration {x} is not in the store" for x in pairing.get("configs") or [] if x not in config_ids]
        if pairing.get("default") not in (pairing.get("configs") or []):
            out.append(f"{i['id']}: the default configuration is not one it is paired with")
        if pairing.get("prov") not in c["provenance"] or not pairing.get("basis"):
            out.append(f"{i['id']}: the pairing has no provenance or no basis")
        out += [f"{i['id']}: output {x} is not a source" for x in i.get("outputs") or [] if x not in store.sources]
        out += [f"{i['id']}: document {x} is not a source" for x in pairing.get("documents") or [] if x not in store.sources]
        if i.get("built") and not i.get("outputs"):
            out.append(f"{i['id']}: built, with no build output")
    return out


def _source_errors(store: Store) -> list[str]:
    c = contract()
    out = []
    for s in store.sources.values():
        roles = c["source_kinds"].get(s.get("kind"))
        if roles is None:
            out.append(f"{s['id']}: kind {s.get('kind')!r} is not in the contract")
        elif s.get("role") not in roles:
            out.append(f"{s['id']}: role {s.get('role')!r} is not a {s['kind']} role")
        if not HEX.match(str(s.get("version", ""))):
            out.append(f"{s['id']}: the version is not a SHA-1 or SHA-256 in hex")
        if s.get("kind") == "set":
            out += [f"{s['id']}: member {x} is not a source" for x in s.get("members") or [] if x not in store.sources]
            if s.get("version") != set_version(store, s):
                out.append(f"{s['id']}: the version does not hash its members")
        if s.get("kind") == "output" and (store.sources.get(s.get("from")) or {}).get("kind") != "set":
            out.append(f"{s['id']}: an output names the set of inputs it was built from")
        if s.get("slice_of") and s["slice_of"] not in store.sources:
            out.append(f"{s['id']}: slice of {s['slice_of']}, which is not a source")
    return out


def set_version(store_or_sources: Any, s: Mapping[str, Any]) -> str:
    sources = store_or_sources.sources if isinstance(store_or_sources, Store) else store_or_sources
    return digest(canon(sorted([m, sources[m]["version"]] for m in s.get("members") or [] if m in sources)))


def _finding_errors(store: Store) -> list[str]:
    c = contract()
    out = []
    for f in store.findings:
        if f.get("state") not in FINDING_STATES:
            out.append(f"{f.get('key')}: state {f.get('state')!r} is not in the contract")
        if f.get("pair") not in c["pairs"]:
            out.append(f"{f.get('key')}: pair {f.get('pair')!r} is not in the contract")
        if f.get("key") != finding_key(f.get("rule", ""), f.get("config", ""), f.get("subject") or []):
            out.append(f"{f.get('key')}: the key is not rule|configuration|sorted subject")
        if f.get("config") != "*" and store.config(f.get("config", "")) is None:
            out.append(f"{f.get('key')}: configuration {f.get('config')} is not in the store")
        facts = [s.get("fact") for s in f.get("sides") or []] + list(f.get("premises") or [])
        out += [f"{f.get('key')}: {a} is not in the store" for a in facts if a not in store.by_address]
        if f.get("state") == "raised":
            if len(f.get("sides") or []) != 2:
                out.append(f"{f.get('key')}: a raised finding has two sides")
            if f.get("prov") == "proposed":
                out.append(f"{f.get('key')}: raised from a proposed fact")
        if f.get("state") == "not-run" and not f.get("reason"):
            out.append(f"{f.get('key')}: not run, with no reason")
    return out


def check(store: Store) -> list[str]:
    out = _manifest_errors(store) + _source_errors(store)
    keys: dict[str, int] = {}
    for f in store.facts:
        keys[fact_key(f)] = keys.get(fact_key(f), 0) + 1
        out += [f"{fact_key(f)}: {e}" for e in _fact_errors(f, store)]
    out += [f"{k}: {n} facts share the key" for k, n in sorted(keys.items()) if n > 1]
    for address, facts in sorted(store.by_address.items()):
        scopes = [set((f.get("scope") or {}).get("configs") or ["*"]) for f in facts]
        if len(facts) > 1 and (any("*" in s for s in scopes) or sum(len(s) for s in scopes) != len(set().union(*scopes))):
            out.append(f"{address}: its facts overlap in hardware configuration")
    out += _frame_errors(store) + _finding_errors(store)
    built = {i["id"] for i in store.manifest.get("images") or [] if i.get("built")}
    for f in store.select(plane="binding", held=True) + store.select(plane="code", held=True):
        if f["scope"].get("image") not in built:
            out.append(f"{fact_key(f)}: a firmware fact is held for an image the atlas saw no build of")
    if store.root is not None:
        files = {}
        for name in contract()["fact_files"] + contract()["content_files"]:
            p = store.root / name
            files[name] = digest(p.read_bytes()) if p.is_file() else None
            if p.is_file() and p.read_text() != lines(read_jsonl(p)):
                out.append(f"{name}: not in canonical JSON, one record a line")
        if files != store.manifest.get("files"):
            out.append("the manifest's file hashes do not match the files")
        if store.manifest.get("content") != content_of(store.manifest.get("files") or {}):
            out.append("the content hash does not hash the file hashes")
        for name in contract()["fact_files"]:
            rows = read_jsonl(store.root / name)
            if [fact_key(r) for r in rows] != sorted(fact_key(r) for r in rows):
                out.append(f"{name}: facts are not sorted by key")
    return out


def marks(store: Store, changed: Mapping[str, str | None], unseen: Iterable[str] = ()) -> dict[str, dict]:
    unseen = set(unseen)
    moved = {i for i, v in changed.items() if i in store.sources and store.sources[i]["version"] != v}
    for s in store.sources.values():
        if s.get("slice_of") in moved and s["id"] not in changed:
            moved.add(s["id"])
    out = {}
    for f in store.facts:
        sources = store.fact_sources(f)
        stale = sorted({store.sources[s].get("path") or s for s in sources if s in moved and store.sources[s]["kind"] != "set"}
                       | {store.sources[s].get("path") or s for s in sources if s in moved and store.sources[s]["kind"] == "set"
                          and not any(m in moved for m in store.sources[s].get("members") or [])})
        if stale:
            out[fact_key(f)] = {"mark": "stale", "files": stale}
        elif any(s in unseen for s in sources) or (f["status"] == "held" and not sources):
            out[fact_key(f)] = {"mark": "unknown", "files": sorted(store.sources[s].get("path") or s for s in sources if s in unseen)}
        else:
            out[fact_key(f)] = {"mark": "fresh", "files": []}
    return out


def finding_marks(store: Store, changed: Mapping[str, str | None], unseen: Iterable[str] = ()) -> dict[str, dict]:
    facts = marks(store, changed, unseen)
    out = {}
    for f in store.findings:
        addresses = [s["fact"] for s in f.get("sides") or []] + list(f.get("premises") or []) + \
            [a for a in f["subject"] if a in store.by_address]
        rows = [facts[fact_key(x)] for a in sorted(set(addresses)) for x in store.by_address.get(a, [])
                if store.visible(x, None, f["config"])]
        files = sorted({p for r in rows if r["mark"] == "stale" for p in r["files"]})
        if files:
            out[f["key"]] = {"mark": "stale", "files": files}
        elif any(r["mark"] == "unknown" for r in rows):
            out[f["key"]] = {"mark": "unknown", "files": sorted({p for r in rows for p in r["files"]})}
        else:
            out[f["key"]] = {"mark": "fresh", "files": []}
    return out
