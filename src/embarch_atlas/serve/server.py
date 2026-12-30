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
from . import byhand, data, findings, fold, lookups, printed, tools
from . import stores as stores_mod
from .fresh import BUILD_KINDS, Freshness
from .view import Index

SERVER_NAME = "embarch-atlas"
SERVER_VERSION = "1.0.0"
PROTOCOL = "2025-06-18"
DEFAULT_ROWS = 12
MISS_LOG = "misses.jsonl"
TAB = "tab-"        # before its name: the misses of `serve --data`, which no hook may take for the agent's


def root_of(source: Mapping[str, Any]) -> str:
    """A source's root as the freshness check names it."""
    return str(source.get("root") or ("build outputs" if source.get("kind") in BUILD_KINDS else source.get("kind")))


class Server:
    def __init__(self, stores_dir: Path, repo: Path, roots: Mapping[str, str] | None = None, aliases: Mapping[str, str] | None = None,
                 build: Path | None = None, miss_log: str | None = MISS_LOG, rows: int = DEFAULT_ROWS, held: Path | None = None,
                 data: bool = False):
        self.stores_dir = Path(stores_dir)
        self.repo = Path(repo)
        self.aliases = dict(aliases or {})
        self.rows = max(1, int(rows))
        self.data = data
        self.miss_path = (self.stores_dir / miss_log) if miss_log else None
        if self.miss_path and data:
            self.miss_path = self.miss_path.with_name(TAB + self.miss_path.name)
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

    def state_data(self, state: stores_mod.State, store: stores_mod.st.Store) -> dict:
        return {"id": store.manifest["state"]["id"], "commit": state.head, "label": state.label, "matched": state.matched,
                "changed": stores_mod.tracked_changes(self.repo), "not_covered": state.without}

    def run(self, name: str, args: Mapping[str, Any], ix: Index) -> ans.Answer:
        return lookups.walk_under(ix, lookups.LOOKUPS[name](ix, **{k: v for k, v in args.items() if k != "offset"}), args.get("image"))

    def call(self, name: str, args: Mapping[str, Any]) -> tuple[str, bool]:
        text, _, error = self.ask(name, args)
        return text, error

    def ask(self, name: str, args: Mapping[str, Any]) -> tuple[str, dict | None, bool]:
        """A lookup's reply as text and as the object the text is printed from, and whether the call was refused."""
        args = dict(args or {})
        if name not in lookups.LOOKUPS:
            return f"unknown tool {name!r}", None, True
        takes = next(d["inputSchema"]["properties"] for d in tools.DEFINITIONS if d["name"] == name)
        wrong = [k for k in args if k not in takes]
        if wrong:
            return f"unknown argument {', '.join(wrong)}: {name} takes {', '.join(takes)}", None, True
        with self.lock:
            state, ix = self.view()
            if state is None or ix is None:
                a = ans.Answer(name, args).miss(self.unusable())
                ans.log_miss(self.miss_path, a, {})
                reply, entries = data.reply(a, None)
                return ans.text(reply, self.record(name, None, None, None, entries)), reply, False
            self.fresh.refresh()
            given = str(args.get("image") or "").strip()
            image = state.image_named(given) if given else None
            if given and state.matched and image is None:
                return f"no image {given!r} at this state: it holds {', '.join(state.image_ids())}{ans.missing(state.without)}", None, True
            if image:
                args["image"] = image
            try:
                a = fold.fold(self.run(name, args, ix), state.image_ids(), lambda f: self.fresh.mark(state.store_of(f), f), name == "search")
            except Exception as e:
                a = ans.Answer(name, args).miss(f"the lookup failed: {type(e).__name__}: {e}")
            if name == "findings" and findings.on_a_thing(str(args.get("scope") or "").strip()):
                a.notes += byhand.unread(self.repo, (x for s in state.stores for x in s.sources.values()))
            a.tool, a.args = name, args
            images = state.image_ids()
            one = a.image or (images[0] if len(images) == 1 else None)
            store = next((s for s in state.stores if one in stores_mod.built_images(s)), state.primary)
            ctx = data.Context(self.rows, ix.state.get, lambda f: self.fresh.mark(state.store_of(f), f), state.store_of,
                               lambda s: self.fresh.checker(s).roots, lambda entries: self.unchecked(state, entries), state.configs(image), images,
                               self.state_data(state, store))
            reply, entries = data.reply(a, ctx, args.get("offset", 0))
            record = self.record(name, ctx.state["id"], one, state.config(one), entries, ans.uncrossed(a))
            ans.log_miss(self.miss_path, a, {"head": state.head, "matched": state.matched, "label": state.label})
            return ans.text(reply, record), reply, False

    def unchecked(self, state: stores_mod.State, entries: list[dict]) -> list[dict]:
        """The roots whose files could not be compared under the stores a reply printed from, and how many printed facts rest on each, most
        first."""
        facts = [f for e in entries if (f := state.get(e["a"]))]
        roots = {r for s in {id(s): s for s in map(state.store_of, facts)}.values() for r in self.fresh.checker(s).unchecked}
        under: collections.Counter[str] = collections.Counter()
        for f in facts:
            s = state.store_of(f)
            under.update({root_of(s.sources.get(x) or {}) for x in s.fact_sources(f)} & roots)
        return [{"root": r, "facts": under[r]} for r in sorted(roots, key=lambda r: (-under[r], r))]

    def record(self, tool: str, held: str | None, image: str | None, config: str | None, entries: list[dict],
               uncrossed: list[dict] | None = None) -> str:
        """Write what this reply printed into the atlas folder the stores lie in, and return the id its footer carries. No agent's answer
        rests on a reply sent as data, so it leaves none."""
        return printed.NONE if self.data else printed.write(self.stores_dir.parent, tool, held, image, config, entries, uncrossed)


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
        text, reply, error = server.ask(str(params.get("name")), params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": text}], "isError": error}
        if server.data and reply is not None:
            result["structuredContent"] = reply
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
    p.add_argument("--data", action="store_true", help="for the Atlas tab, never for an agent: each result also carries the reply as an object, "
                                                       "no record of it is written, and misses go to a log of their own")


def from_args(a: argparse.Namespace) -> Server:
    return Server(a.stores, a.repo, stores_mod.parse_pairs(a.root), stores_mod.parse_pairs(a.alias), a.build, a.miss_log,
                  held=os.environ.get(cache_mod.ENV) or cache_mod.beside(a.stores), data=a.data)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="embarch-atlas serve")
    add_arguments(p)
    return serve(from_args(p.parse_args(argv)))
