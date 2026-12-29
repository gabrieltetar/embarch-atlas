from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Mapping, TextIO

from . import answer as ans
from . import cache as cache_mod
from . import crossing, frozen, index, lookups, tools
from . import stores as stores_mod
from .fresh import Freshness
from .view import Index

SERVER_NAME = "embarch-atlas"
SERVER_VERSION = "0.1.0-proto"
PROTOCOL = "2025-06-18"
DEFAULT_ROWS = 12
FOOTERS = ("full", "verdict")
MISS_LOG = "misses.jsonl"
CHANGED_SHOWN = 3
SWITCH_ENV = {"claim": "ATLAS_CLAIM", "ambig": "ATLAS_AMBIG", "absent": "ATLAS_ABSENT", "byhand": "ATLAS_BYHAND", "stamp": "ATLAS_STAMP",
              "codelast": "ATLAS_CODE_LAST"}
SWITCH_ON = ("1", "on", "yes", "true")


class Server:
    def __init__(self, stores_dir: Path, repo: Path, roots: Mapping[str, str] | None = None, aliases: Mapping[str, str] | None = None,
                 build: Path | None = None, miss_log: str | None = MISS_LOG, index_dir: Path | None = None, rows: int = DEFAULT_ROWS,
                 footer: str = "full", surface: str = "lookups", offered: str | None = None, switches: frozenset = frozenset(),
                 held: Path | None = None):
        self.stores_dir = Path(stores_dir)
        self.repo = Path(repo)
        self.aliases = dict(aliases or {})
        self.rows = max(1, int(rows))
        self.footer = footer if footer in FOOTERS else "full"
        self.surface = surface
        self.offered = [x.strip() for x in (offered or "").split(",") if x.strip()] or None
        self.switches = frozenset(x for x in switches if x in tools.SWITCHES)
        self.miss_path = (self.stores_dir / miss_log) if miss_log else None
        self.held = Path(held) if held else None
        self.fresh = Freshness(self.repo, roots, build, self.held)
        self.sql = index.Sql(self.stores_dir, index_dir)
        self.lock = threading.RLock()
        self._stores: dict | None = None
        self._views: dict[str, tuple[stores_mod.State, Index]] = {}
        self._head: tuple[str | None, str] | None = None
        self.printed: dict[str, ans.Printed] = {}

    def stores(self) -> dict:
        if self._stores is None:
            self._stores = stores_mod.load_all(self.stores_dir)
        return self._stores

    def view(self) -> tuple[stores_mod.State | None, Index | None]:
        head = stores_mod.head_of(self.repo)
        if self._head is not None and self._head[0] == head and self._head[1] in self._views:
            return self._views[self._head[1]]
        found = self.held_view() if self.held is not None and self._stores is None else None
        if found is not None:
            state, ix = found
            self._views.setdefault(state.content(), found)
        else:
            state = stores_mod.select(self.stores(), self.repo, self.aliases)
            if state is None:
                return None, None
        key = state.content()
        if key not in self._views:
            self._views[key] = (state, Index(state))
        self._head = (head, key)
        return self._views[key]

    def held_view(self) -> tuple[stores_mod.State, Index] | None:
        manifests = stores_mod.load_manifests(self.stores_dir)
        p = stores_mod.pick(manifests, self.repo, self.aliases)
        if p is None:
            return None
        known = self._views.get(stores_mod.content_key([manifests[n] for n in p.names], p.matched))
        return known if known is not None else cache_mod.load_view(self.held, p, manifests)

    def warm(self) -> None:
        with self.lock:
            try:
                state, _ = self.view()
                if state is not None and state.primary is not None:
                    self.fresh.refresh()
                    for s in state.stores:
                        self.fresh.checker(s)
            except Exception:
                pass

    def definitions(self) -> list[dict]:
        return frozen.definitions() if self.surface == frozen.SURFACE else tools.definitions(self.switches)

    def instructions(self) -> str:
        return tools.instructions(self.switches)

    def state_text(self, state: stores_mod.State) -> str:
        head = (state.head or "no HEAD")[:7]
        if not state.matched:
            return f"{head}: no store at this commit; hardware from {state.label}"
        changed = stores_mod.tracked_changes(self.repo)
        if not changed:
            return f"{head}, clean"
        return f"{head}, {len(changed)} changed: " + ", ".join(changed[:CHANGED_SHOWN])

    def run(self, lookup: str, args: Mapping[str, Any], ix: Index) -> ans.Answer:
        board = args.get("board") if lookup == "about" else None
        if lookup == "query":
            return index.query(ix, self.sql, args.get("sql", ""))
        fn = lookups.LOOKUPS[lookup]
        accepted = set(inspect.signature(fn).parameters) - {"ix"}
        args = {k: v for k, v in args.items() if k in accepted}
        if lookup == "about" and "ambig" in self.switches:
            asked, args["thing"] = lookups.ambiguous(ix, args.get("thing", ""), board, args.get("image"))
            if asked is not None:
                return asked
        a = fn(ix, **args)
        return lookups.mark_absent(ix, a) if "absent" in self.switches else a

    def call(self, name: str, args: Mapping[str, Any]) -> tuple[str, bool]:
        args = dict(args or {})
        with self.lock:
            offered = [d["name"] for d in self.definitions()]
            if name not in offered:
                return f"unknown tool {name!r}", True
            if name == ans.LABEL_TOOL and "stamp" in self.switches:
                return ans.label_reply(self.printed, args.get("cites")), False
            state, ix = self.view()
            if state is None or ix is None:
                a = ans.Answer(name, args).miss(f"no fact store under {self.stores_dir}")
                ans.log_miss(self.miss_path, a, {})
                return f"end: {a.end} (logged)", False
            self.fresh.refresh()
            lookup, mapped, instead = name, args, None
            if self.surface == frozen.SURFACE:
                lookup, mapped, instead = frozen.translate(name, args)
            offset = args.get("offset", 0)
            if instead is not None:
                a = ans.Answer(name, args).miss(f"not served here, use {instead}")
            else:
                try:
                    a = self.run(str(lookup), mapped, ix)
                except Exception as e:
                    a = ans.Answer(name, args).miss(f"the lookup failed: {type(e).__name__}: {e}")
                if name == "connected":
                    a.rows.insert(0, connected_row(ix, args, a))
            a.tool, a.args = name, args
            primary = state.primary
            ctx = ans.Context(self.rows, self.footer, lambda f: self.fresh.mark(state.store_of(f), f), state.config(), state.image_ids(),
                              self.state_text(state), self.fresh.checker(primary).unchecked if primary is not None and a.rows else [],
                              self.offered or offered, frozen.RENAME if self.surface == frozen.SURFACE else {}, self.switches)
            text = ans.format(a, ctx, offset)
            if "stamp" in self.switches:
                ans.record(self.printed, ans.printed(a, ctx, offset, ix.state.get))
            ans.log_miss(self.miss_path, a, {"head": state.head, "matched": state.matched, "label": state.label})
            return text, False


def connected_row(ix: Index, args: Mapping[str, Any], a: ans.Answer) -> str:
    b = str(args.get("pin_b") or "")
    pads = [f for f in lookups.resolve(ix, frozen.board_of(b, None)[1] if ":" in b else b) if f["kind"] == "pad"]
    nets = {r["a"] for r in a.rows if isinstance(r, Mapping) and r["kind"] == "net"}
    hit = [p for p in pads if (p.get("v") or {}).get("net") in nets]
    if not pads:
        return f"connected: {b} is not a pad the store holds"
    if not hit:
        return f"connected: {b} is on none of these nets"
    near = {n for w in a.ran for n in w.nets if n not in w.far}
    direct = next((p for p in hit if p["v"]["net"] in near or not a.ran), None)
    if direct is not None:
        return f"connected: {b} is on {direct['v']['net']}"
    net = hit[0]["v"]["net"]
    through = next((w.far[net] for w in a.ran if net in w.far), None)
    return f"connected: {b} is on {net}" + (f", another net, reached through {through.part['a']}{crossing.said(through.when)}" if through else "")


def handle(server: Server, msg: Mapping[str, Any]) -> dict | None:
    if "id" not in msg:
        return None
    mid, method = msg["id"], msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        threading.Thread(target=server.warm, daemon=True).start()
        result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}, "instructions": server.instructions()}
    elif method == "tools/list":
        result = {"tools": server.definitions()}
    elif method == "tools/call":
        text, error = server.call(str(params.get("name")), params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": text}], "isError": error}
        if server.surface == frozen.SURFACE and not error:
            result["structuredContent"] = {"result": text}
    elif method == "ping":
        result = {}
    elif method == "resources/list":
        result = {"resources": []}
    elif method == "prompts/list":
        result = {"prompts": []}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method {method} is not served"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(server: Server, inp: TextIO = sys.stdin, out: TextIO = sys.stdout) -> int:
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}) + "\n")
            out.flush()
            continue
        reply = handle(server, msg) if isinstance(msg, dict) else None
        if reply is not None:
            out.write(json.dumps(reply, ensure_ascii=False) + "\n")
            out.flush()
    return 0


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--stores", required=True, type=Path, help="a folder of fact stores, or one store")
    p.add_argument("--repo", required=True, type=Path, help="the firmware repository whose HEAD picks the store")
    p.add_argument("--root", action="append", default=[], help="name=path, a source root the freshness check reads")
    p.add_argument("--alias", action="append", default=[], help="label=commit, for a store label the repository cannot resolve")
    p.add_argument("--build", type=Path, help="the build folder of a Zephyr image, when it is not found under the repository")
    p.add_argument("--miss-log", default=os.environ.get("ATLAS_MISS_LOG", MISS_LOG), help="file under --stores that misses append to")
    p.add_argument("--index-dir", type=Path, help="folder for the SQLite index (default <stores>/.index)")


def from_args(a: argparse.Namespace) -> Server:
    return Server(a.stores, a.repo, stores_mod.parse_pairs(a.root), stores_mod.parse_pairs(a.alias), a.build, a.miss_log, a.index_dir,
                  int(os.environ.get("ATLAS_ROWS", DEFAULT_ROWS)), os.environ.get("ATLAS_FOOTER", "full"),
                  os.environ.get("ATLAS_SURFACE", "lookups"), os.environ.get("ATLAS_OFFERED"), switches_from(os.environ),
                  os.environ.get(cache_mod.ENV) or None)


def switches_from(env: Mapping[str, str]) -> frozenset:
    return frozenset(name for name in tools.SWITCHES if env.get(SWITCH_ENV[name], "").strip().lower() in SWITCH_ON)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="embarch-atlas serve")
    add_arguments(p)
    return serve(from_args(p.parse_args(argv)))
