"""The atlas server: six read-only lookups over one firmware state, spoken as MCP over stdio."""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Mapping, TextIO

from . import answer as ans
from . import cache as cache_mod
from . import lookups, printed, tools
from . import stores as stores_mod
from .fresh import BUILD_KINDS, Freshness
from .view import Index

SERVER_NAME = "embarch-atlas"
SERVER_VERSION = "1.0.0"
PROTOCOL = "2025-06-18"
DEFAULT_ROWS = 12
MISS_LOG = "misses.jsonl"
CHANGED_SHOWN = 3
ROOTS_SHOWN = 2
CONFIGS_SHOWN = 2


def root_of(source: Mapping[str, Any]) -> str:
    """A source's root as the freshness check names it."""
    return str(source.get("root") or ("build outputs" if source.get("kind") in BUILD_KINDS else source.get("kind")))


class Server:
    def __init__(self, stores_dir: Path, repo: Path, roots: Mapping[str, str] | None = None, aliases: Mapping[str, str] | None = None,
                 build: Path | None = None, miss_log: str | None = MISS_LOG, rows: int = DEFAULT_ROWS, held: Path | None = None):
        self.stores_dir = Path(stores_dir)
        self.repo = Path(repo)
        self.aliases = dict(aliases or {})
        self.rows = max(1, int(rows))
        self.miss_path = (self.stores_dir / miss_log) if miss_log else None
        self.held = Path(held) if held else None
        self.fresh = Freshness(self.repo, roots, build, self.held)
        self.lock = threading.RLock()
        self._stores: stores_mod.Stores | None = None
        self._views: dict[str, tuple[stores_mod.State, Index]] = {}
        self._now: tuple[str, stores_mod.State | None, Index | None] | None = None

    def stores(self) -> stores_mod.Stores:
        if self._stores is None:
            self._stores = stores_mod.load_all(self.stores_dir)
        return self._stores

    def view(self) -> tuple[stores_mod.State | None, Index | None]:
        """The state the repository is in now and its index. The pick runs again when the tree was edited or a store was loaded or removed; an
        index is built once for a store's content."""
        now = stores_mod.now(self.stores_dir, self.repo)
        if self._now is None or self._now[0] != now:
            self._now = (now, *self.picked())
        return self._now[1:]

    def picked(self) -> tuple[stores_mod.State | None, Index | None]:
        manifests = stores_mod.load_manifests(self.stores_dir)
        p = stores_mod.pick(manifests, self.repo, self.aliases)
        if p is None:
            return None, None
        key = stores_mod.content_key([manifests[n] for n in p.names], p.matched)
        found = self._views.get(key) or (cache_mod.load_view(self.held, p, manifests) if self.held is not None else None)
        if found is None:
            p = stores_mod.select(self.stores(), self.repo, self.aliases)       # it checks the store, and passes over one its check refuses
            if p is None:
                return None, None
            key = p.content()
            found = self._views.get(key) or (p, Index(p))
        state = found[0]
        state.names, state.head, state.label, state.held_labels, state.why = list(p.names), p.head, p.label, list(p.held_labels), p.why
        state.without = list(p.without)
        self._views = {**dict(list(self._views.items())[-1:]), key: found}      # the last two: a build and the edit after it take turns
        return found

    def unusable(self) -> str:
        """Why no store answers: the check's reason for the store of this state, or for the last one loaded; else why the last load failed."""
        held = stores_mod.load_manifests(self.stores_dir)
        if held:
            at = stores_mod.at_state(held, self.repo, stores_mod.commit_of(self.repo) or "", self.aliases)
            [name] = stores_mod.newest({n: held[n] for n in at} or held)
            return f"the check refuses the store {name}: {cache_mod.refusal(held[name].root, lambda: self.stores()[name])}"
        why = f"no fact store under {self.stores_dir}"
        try:
            return f"{why}: the last load failed: {json.loads(stores_mod.failure_of(self.stores_dir).read_text(encoding='utf-8'))['why']}"
        except (OSError, ValueError, KeyError, TypeError):
            return why

    def warm(self) -> None:
        with self.lock:
            try:
                state, _ = self.view()
                if state is not None and state.primary is not None:
                    self.fresh.refresh()
                    self.fresh.checker(state.primary)
            except Exception:
                pass

    def state_text(self, state: stores_mod.State) -> str:
        head = (state.head or "no HEAD")[:7]
        if not state.matched:
            return f"{head}: no store at this commit; hardware from {state.label}"
        changed = stores_mod.tracked_changes(self.repo)
        if not changed:
            return f"{head}, clean{self.missing(state)}"
        return f"{head}, {len(changed)} changed: " + ", ".join(changed[:CHANGED_SHOWN]) + self.missing(state)

    @staticmethod
    def configs_text(state: stores_mod.State, image: str | None) -> str | None:
        held = state.configs(image)
        return f"all {len(held)}" if len(held) > CONFIGS_SHOWN else ", ".join(held) or None

    def missing(self, state: stores_mod.State) -> str:
        """The targets this state does not cover: without them named, a name only they hold reads as one that does not exist."""
        return f"; not covered: {', '.join(state.without)}" if state.without else ""

    def run(self, name: str, args: Mapping[str, Any], ix: Index) -> ans.Answer:
        return lookups.walk_under(ix, lookups.LOOKUPS[name](ix, **{k: v for k, v in args.items() if k != "offset"}), args.get("image"))

    def call(self, name: str, args: Mapping[str, Any]) -> tuple[str, bool]:
        args = dict(args or {})
        if name not in lookups.LOOKUPS:
            return f"unknown tool {name!r}", True
        takes = next(d["inputSchema"]["properties"] for d in tools.DEFINITIONS if d["name"] == name)
        wrong = [k for k in args if k not in takes]
        if wrong:
            return f"unknown argument {', '.join(wrong)}: {name} takes {', '.join(takes)}", True
        with self.lock:
            state, ix = self.view()
            if state is None or ix is None:
                a = ans.Answer(name, args).miss(self.unusable())
                ans.log_miss(self.miss_path, a, {})
                return f"end: {a.end} (logged)\n-- {self.record(name, None, None, None, [])}", False
            self.fresh.refresh()
            given = str(args.get("image") or "").strip()
            image = state.image_named(given) if given else None
            if given and state.matched and image is None:
                return f"no image {given!r} at this state: it holds {', '.join(state.image_ids())}{self.missing(state)}", True
            if image:
                args["image"] = image
            try:
                a = self.run(name, args, ix)
            except Exception as e:
                a = ans.Answer(name, args).miss(f"the lookup failed: {type(e).__name__}: {e}")
            a.tool, a.args = name, args
            ctx = ans.Context(self.rows, lambda f: self.fresh.mark(state.store_of(f), f), self.configs_text(state, image), state.image_ids(), self.state_text(state))
            lines = ans.lines(a, ctx, args.get("offset", 0))
            entries = printed.entries(lines, ix.state.get, ctx.mark, state.store_of)
            image = a.image or (ctx.images[0] if len(ctx.images) == 1 else None)
            record = self.record(name, state, image, state.config(image), entries, ans.uncrossed(a))
            stale = {p for e in entries for p in e["files"]}
            text = "\n".join([*(x.text for x in lines), ans.footer(a, ctx, lines, stale, self.unchecked(state, entries), record)])
            ans.log_miss(self.miss_path, a, {"head": state.head, "matched": state.matched, "label": state.label})
            return text, False

    def unchecked(self, state: stores_mod.State, entries: list[dict]) -> str:
        """The roots whose files could not be compared, when what this reply printed rests on one: how many there are, and the two most of
        it rests on."""
        facts = [f for e in entries if (f := state.get(e["a"]))]
        roots = {r for s in {id(s): s for s in map(state.store_of, facts)}.values() for r in self.fresh.checker(s).unchecked}
        failed = sorted(r for r in roots if r.startswith("all: "))
        if failed:
            return failed[0]
        under: collections.Counter[str] = collections.Counter()
        for f in facts:
            s = state.store_of(f)
            under.update({root_of(s.sources.get(x) or {}) for x in s.fact_sources(f)} & roots)
        return f"{len(roots)} roots, here " + ", ".join(sorted(under, key=lambda r: (-under[r], r))[:ROOTS_SHOWN]) if under else ""

    def record(self, tool: str, state: stores_mod.State | None, image: str | None, config: str | None, entries: list[dict],
               uncrossed: list[dict] | None = None) -> str:
        """Write what this reply printed into the atlas folder the stores lie in, and return the id its footer carries."""
        store = next((s for s in state.stores if image in stores_mod.built_images(s)), state.primary) if state is not None else None
        held = store.manifest["state"]["id"] if store is not None else None
        return printed.write(self.stores_dir.parent, tool, held, image, config, entries, uncrossed)


def handle(server: Server, msg: Mapping[str, Any]) -> dict | None:
    if "id" not in msg:
        return None
    mid, method = msg["id"], msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        threading.Thread(target=server.warm, daemon=True).start()
        result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}, "instructions": tools.INSTRUCTIONS}
    elif method == "tools/list":
        result = {"tools": tools.DEFINITIONS}
    elif method == "tools/call":
        text, error = server.call(str(params.get("name")), params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": text}], "isError": error}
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


def from_args(a: argparse.Namespace) -> Server:
    return Server(a.stores, a.repo, stores_mod.parse_pairs(a.root), stores_mod.parse_pairs(a.alias), a.build, a.miss_log,
                  held=os.environ.get(cache_mod.ENV) or cache_mod.beside(a.stores))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="embarch-atlas serve")
    add_arguments(p)
    return serve(from_args(p.parse_args(argv)))
