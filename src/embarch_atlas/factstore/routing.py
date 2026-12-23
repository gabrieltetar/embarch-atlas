from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

from . import store as st


def firmware_root(store: st.Store) -> dict:
    return next(r for r in store.manifest["state"]["roots"] if r["role"] == "firmware")


def at_state(store: st.Store, state: str) -> bool:
    root = firmware_root(store)
    return bool(state) and (str(root.get("commit") or "").startswith(state) or store.manifest["state"].get("label") == state)


def mentioned(text: str, names: Mapping[str, str]) -> str | None:
    hits = sorted((n for n, needle in names.items() if needle and needle in text), key=lambda n: (-len(names[n]), n))
    return hits[0] if hits else None


def route_item(stores: Mapping[str, st.Store], item: Mapping[str, Any], kind: str, state: str) -> dict:
    row = {"item": item["id"], "kind": kind, "state": state, "store": None, "image": None}
    at = {name: s for name, s in stores.items() if at_state(s, state)}
    if not at:
        return {**row, "reason": f"no store was built at state {state}"}
    text = json.dumps(item, ensure_ascii=False)
    name = next(iter(at)) if len(at) == 1 else mentioned(text, {n: s.manifest["target"] for n, s in at.items()})
    if name is None:
        return {**row, "reason": f"{len(at)} stores at state {state} and the item names the target of none"}
    built = [i["id"] for i in at[name].manifest["images"] if i["built"]]
    return {**row, "store": name, "image": built[0] if len(built) == 1 else None}


def route(stores: Mapping[str, st.Store], questions: list[dict], tasks: list[dict], head: str) -> list[dict]:
    rows = [route_item(stores, q, "question", str(q.get("state") or head)) for q in questions]
    rows += [route_item(stores, t, "case", str(t.get("state") or head)) for t in tasks]
    return sorted(rows, key=lambda r: (r["kind"], r["item"]))


def load_stores(folder: Path) -> dict[str, st.Store]:
    return {p.parent.name: st.Store.load(p.parent) for p in sorted(folder.glob("*/" + st.MANIFEST))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m embarch_atlas.factstore.routing")
    ap.add_argument("stores", type=Path)
    ap.add_argument("--head", required=True)
    ap.add_argument("--needs", type=Path)
    ap.add_argument("--cases", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    rows = route(load_stores(a.stores), st.read_jsonl(a.needs) if a.needs else [], st.read_jsonl(a.cases) if a.cases else [], a.head)
    if a.out:
        st.write_text(a.out, st.lines(rows))
    else:
        sys.stdout.write(st.lines(rows))
    unrouted = [r for r in rows if r["store"] is None]
    sys.stderr.write(f"{len(rows) - len(unrouted)} routed, {len(unrouted)} unrouted\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
