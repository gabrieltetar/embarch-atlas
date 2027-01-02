from __future__ import annotations

import io
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import sandbox as sbx
from . import toolproxy

BASE_TOOLS = ("Read", "Grep", "Glob", "Bash")
TOOL_SEARCH = "ToolSearch"
SERVER = "embarch-atlas"
ORGANIZER_TOOLS = ("near", "product", "chain")
RULE_CONFIG_TOOLS = ("violations", "rule", "hardware", "connected")
LIST_TOOLS = ("import asyncio, sys\nfrom pathlib import Path\nfrom embarch_atlas.mcp_server import build_server\n"
              "s = build_server(Path(sys.argv[1]), sys.argv[2] or None, live=False)\n"
              "print('\\n'.join(sorted(t.name for t in asyncio.run(s.list_tools()))))\n")


@dataclass(frozen=True)
class Arm:
    name: str
    label: str
    atlas: bool
    requires_tools: tuple[str, ...] = ()
    requires_files: tuple[str, ...] = ()
    without: tuple[str, ...] = ()
    prompt_extra: tuple[str, ...] = ()
    preload: bool = False
    hook: bool = False
    server: str = "embarch-atlas"
    candidate: "Candidate | None" = None

    @property
    def mounts(self) -> bool:
        return self.atlas if self.candidate is None else self.candidate.store is not None

    @property
    def has_server(self) -> bool:
        return self.atlas or self.candidate is not None


ARMS = {
    "A": Arm("A", "documents", False),
    "B": Arm("B", "atlas", True, without=ORGANIZER_TOOLS),
    "C": Arm("C", "neighbours", True, requires_tools=ORGANIZER_TOOLS, requires_files=("near.json",)),
    "C2": Arm("C2", "neighbours, named in the prompt", True, requires_tools=ORGANIZER_TOOLS,
               requires_files=("near.json",), prompt_extra=("neighbours.md",)),
    "C3": Arm("C3", "neighbours and the rule and configuration lookups, named in the prompt", True,
               requires_tools=ORGANIZER_TOOLS + RULE_CONFIG_TOOLS, requires_files=("near.json", "violations.json"),
               prompt_extra=("neighbours.md", "rules-configs.md")),
}
ARMS["D"] = Arm("D", "graph: walks inside the lookups, about and trace", True, requires_tools=("about", "trace"), preload=True,
                 hook=True)
TOOLS_CACHE: dict[tuple, tuple[list[str], str | None]] = {}


@dataclass
class Source:
    atlas_dir: Path
    atlas: str
    python: Path
    atlas_src: Path
    skill: Path


HOOK_MATCHER = "Read|Grep|Glob|Bash|mcp__embarch-atlas__.*"


def hook_settings(arm: Arm, src: Source | None, atlas_path: Path, atlas_rel: str = "embarch/atlas") -> str | None:
    if arm.candidate is not None:
        c = arm.candidate
        return candidate_hook(c, atlas_path if c.store else None, view_root(atlas_path, atlas_rel))
    if not (arm.hook and arm.atlas):
        return None
    cmd = (f"env PYTHONPATH={src.atlas_src} {src.python} -m embarch_atlas.steer --atlas-dir {atlas_path}")
    return json.dumps({"hooks": {"PreToolUse": [{"matcher": HOOK_MATCHER, "hooks": [{"type": "command", "command": cmd}]}]}})


def server_tools(src: Source) -> tuple[list[str], str | None]:
    key = (str(src.python), str(src.atlas_src), str(src.atlas_dir), src.atlas)
    if key not in TOOLS_CACHE:
        TOOLS_CACHE[key] = _list_tools(src)
    return TOOLS_CACHE[key]


def _list_tools(src: Source) -> tuple[list[str], str | None]:
    env = {**os.environ, "PYTHONPATH": str(src.atlas_src)}
    scratch = Path(tempfile.mkdtemp(prefix="agenteval-list-"))
    try:
        argv = sbx.shielded_command([str(src.python), "-c", LIST_TOOLS, str(src.atlas_dir), src.atlas], [src.atlas_dir], scratch)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, env=env)
    except (OSError, subprocess.SubprocessError, sbx.SandboxError) as e:
        return [], str(e)
    finally:
        sbx.remove(scratch)
    if r.returncode:
        return [], (r.stderr.strip().splitlines() or ["the server did not start"])[-1][:200]
    return r.stdout.split(), None


def readiness(arm: Arm, src: Source | None, fw: Path | None = None) -> list[str]:
    if arm.candidate is not None:
        return candidate_readiness(arm.candidate, fw or Path("."))
    missing = []
    if arm.atlas:
        if not (src.atlas_dir / "atlases" / src.atlas / "MAP.md").is_file():
            missing.append(f"no MAP.md in atlas {src.atlas}")
        if not src.skill.is_file():
            missing.append(f"no skill text at {src.skill}")
    for f in arm.requires_files:
        if not (src.atlas_dir / "atlases" / src.atlas / f).is_file():
            missing.append(f"atlas {src.atlas} has no {f} (rebuild it with the organizer's join)")
    if arm.hook and arm.atlas and not (src.atlas_dir / "atlases" / src.atlas / "boundary.json").is_file():
        missing.append(f"atlas {src.atlas} has no boundary.json for the hand-read hook (run `embarch-atlas boundary`)")
    if arm.atlas:
        tools, err = server_tools(src)
        if err:
            missing.append(f"the atlas MCP server could not list its tools: {err}")
        for t in arm.requires_tools:
            if t not in tools and not err:
                missing.append(f"the atlas MCP server from {src.atlas_src} has no `{t}` tool")
    return missing


def left_out(arm: Arm, src: Source) -> list[str]:
    tools, _ = server_tools(src) if arm.without else ([], None)
    return [t for t in arm.without if t in tools]


def expected_tools(arm: Arm) -> tuple[list[str], list[str]]:
    present = [f"mcp__{arm.server}__{t}" for t in arm.requires_tools]
    absent = [f"mcp__{arm.server}__{t}" for t in arm.without]
    return present, absent


def mcp_config(arm: Arm, src: Source | None, atlas_path: Path, atlas_rel: str = "embarch/atlas") -> str:
    if arm.candidate is not None:
        c = arm.candidate
        return candidate_mcp_config(c, atlas_path if c.store else None, view_root(atlas_path, atlas_rel))
    if not arm.atlas:
        return json.dumps({"mcpServers": {}})
    server = {"type": "stdio", "command": str(src.python),
              "args": ["-m", "embarch_atlas.cli", "--atlas-dir", str(atlas_path), "mcp", "--no-live", "--atlas", src.atlas,
                       *[x for t in left_out(arm, src) for x in ("--without", t)]],
              "env": {"PYTHONPATH": str(src.atlas_src)}, "alwaysLoad": True}
    return json.dumps({"mcpServers": {SERVER: server}})


def base_tools(arm: Arm) -> list[str]:
    """The built-in tools. The CLI defers a server's tools only in a session that has ToolSearch; without it they load whatever the entry says."""
    deferred = arm.candidate is not None and not arm.candidate.always_load
    return [*BASE_TOOLS, *([TOOL_SEARCH] if deferred else [])]


def allowed_tools(arm: Arm) -> list[str]:
    return [*base_tools(arm), *([f"mcp__{arm.server}"] if arm.has_server else [])]


CANDIDATE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
CANDIDATE_KEYS = {"label", "command", "env", "store", "tools", "descriptions", "instructions", "prompt", "hook",
                  "preload", "server", "python", "miss_log", "code", "always_load"}
RETIRED_KEYS = {"labels_from"}      # stored configs hold it; D6 reads the computed label whatever it says
SURFACE = "1.0"
SURFACE_KEYS = {"surface", "label", "code", "python", "store", "args", "prompt", "blocking_hook", "always_load"}
SIX = ("about", "net", "fw", "code", "search", "findings")
STATES = "states"
PROXY = Path(toolproxy.__file__).resolve()
PLACEHOLDERS = ("{store}", "{fw}", "{code}")
LIST_TIMEOUT_S = 60
PROTOCOL = "2025-06-18"


class CandidateError(ValueError):
    pass


@dataclass
class Candidate:
    name: str
    label: str
    command: list[str]
    env: dict[str, str] = field(default_factory=dict)
    store: Path | None = None
    tools: list[str] | None = None
    descriptions: str | int = toolproxy.FULL
    instructions: str = toolproxy.KEEP
    prompt: list[Path] = field(default_factory=list)
    hook: str | None = None
    preload: list[str] | None = None
    server: str = SERVER
    python: Path = Path(sys.executable)
    miss_log: str | None = None
    code: str | None = None             # a git ref of this repository; `{code}` is its checkout
    commit: str | None = None           # what `code` was when its checkout was made
    surface: bool = False               # the 1.0 surface, as it is
    blocking_hook: bool = True
    hooks: dict | None = None           # the plugin's hooks, from the checkout
    always_load: bool = True            # false: the session finds the lookups through ToolSearch

    @property
    def profile(self) -> dict:
        return {"tools": self.tools, "descriptions": self.descriptions, "instructions": self.instructions}


def _expand(v: str) -> str:
    return os.path.expanduser(v)


def load_candidate(name: str, raw: dict) -> Candidate:
    if name in ARMS or not CANDIDATE_NAME.match(name):
        raise CandidateError(f"candidate {name!r}: a name of letters, digits, - and _, and not a built-in arm")
    if "surface" in raw:
        return load_surface(name, raw)
    extra = sorted(set(raw) - CANDIDATE_KEYS - RETIRED_KEYS)
    if extra:
        raise CandidateError(f"candidate {name}: no key {', '.join(extra)}")
    cmd = raw.get("command")
    if not (isinstance(cmd, list) and cmd and all(isinstance(x, str) and x for x in cmd)):
        raise CandidateError(f"candidate {name}: command is a non-empty list of strings")
    tools = raw.get("tools")
    if tools is not None and not (isinstance(tools, list) and tools and all(isinstance(t, str) and t for t in tools)):
        raise CandidateError(f"candidate {name}: tools is a non-empty list of tool names, or left out for every tool")
    desc = raw.get("descriptions", toolproxy.FULL)
    if not (desc in (toolproxy.FULL, toolproxy.SHORT) or (isinstance(desc, int) and not isinstance(desc, bool) and desc > 0)):
        raise CandidateError(f"candidate {name}: descriptions is full, short or a positive number of characters")
    instr = raw.get("instructions", toolproxy.KEEP)
    if instr not in (toolproxy.KEEP, toolproxy.DROP):
        raise CandidateError(f"candidate {name}: instructions is keep or drop")
    env = raw.get("env", {})
    if not (isinstance(env, dict) and all(isinstance(v, str) for v in env.values())):
        raise CandidateError(f"candidate {name}: env is a table of strings")
    preload = raw.get("preload")
    if preload is not None and not (isinstance(preload, list) and preload and all(isinstance(x, str) for x in preload)):
        raise CandidateError(f"candidate {name}: preload is a non-empty list of strings")
    server = str(raw.get("server") or SERVER)
    if not CANDIDATE_NAME.match(server):
        raise CandidateError(f"candidate {name}: server is a name of letters, digits, - and _")
    code = raw.get("code")
    if code is not None and not (isinstance(code, str) and code):
        raise CandidateError(f"candidate {name}: code is a git ref of the atlas repository")
    named = [*cmd, *env.values(), *(preload or []), str(raw.get("hook") or "")]
    if code is None and any("{code}" in x for x in named):
        raise CandidateError(f"candidate {name}: {{code}} is used, and no code names the commit it is the checkout of")
    return Candidate(
        name=name, label=str(raw.get("label") or f"candidate {name}"), command=[_expand(x) for x in cmd],
        env={k: _expand(v) for k, v in env.items()}, store=Path(_expand(raw["store"])) if raw.get("store") else None,
        tools=list(tools) if tools is not None else None, descriptions=desc, instructions=instr,
        prompt=[Path(_expand(p)) for p in raw.get("prompt", [])], hook=raw.get("hook"),
        preload=[_expand(x) for x in preload] if preload else None, server=server,
        python=Path(_expand(raw["python"])) if raw.get("python") else Path(sys.executable),
        miss_log=raw.get("miss_log"), code=code,
        always_load=load_flag(name, raw))


def load_flag(name: str, raw: dict) -> bool:
    v = raw.get("always_load", True)
    if not isinstance(v, bool):
        raise CandidateError(f"candidate {name}: always_load is true or false")
    return v


def load_surface(name: str, raw: dict) -> Candidate:
    """The 1.0 surface: its server, lookups, miss log and hooks come from the code at one commit, so the table has no switch for them."""
    if str(raw["surface"]) != SURFACE:
        raise CandidateError(f"candidate {name}: surface is \"{SURFACE}\"")
    extra = sorted(set(raw) - SURFACE_KEYS)
    if extra:
        raise CandidateError(f"candidate {name}: the {SURFACE} surface runs as it is, so it has no key {', '.join(extra)}")
    missing = [k for k in ("code", "python", "store") if not raw.get(k)]
    if missing:
        raise CandidateError(f"candidate {name}: the {SURFACE} surface needs {', '.join(missing)}")
    args, blocking = raw.get("args", []), raw.get("blocking_hook", True)
    if not (isinstance(args, list) and all(isinstance(x, str) for x in args)) or not isinstance(blocking, bool):
        raise CandidateError(f"candidate {name}: args is a list of strings, blocking_hook true or false")
    python = _expand(raw["python"])
    return Candidate(
        name=name, label=str(raw.get("label") or f"the {SURFACE} surface"), env={"PYTHONPATH": "{code}/src"},
        command=[python, "-m", "embarch_atlas.serve", "--stores", f"{{store}}/{STATES}", "--repo", "{fw}", *map(_expand, args)],
        preload=[python, "-m", "embarch_atlas.cli", "--atlas-dir", "{store}", "boundary", "--repo", "{fw}"] if blocking else None,
        store=Path(_expand(raw["store"])), tools=list(SIX), prompt=[Path(_expand(p)) for p in raw.get("prompt", [])],
        python=Path(python), miss_log=f"{STATES}/misses.jsonl", code=str(raw["code"]), surface=True, blocking_hook=blocking,
        always_load=load_flag(name, raw))


# ---- the code a candidate runs: one commit of the atlas repository, from a checkout of its own

def _git(repo: Path, *args: str) -> bytes:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=120, env=sbx.git_env())
    if r.returncode:
        raise CandidateError(r.stderr.decode(errors="replace").strip()[:200] or f"git {args[0]} failed")
    return r.stdout


def checkout(ref: str, code_dir: Path, repo: Path) -> tuple[Path, str]:
    """The files of a commit, unpacked once under `code_dir`: no branch moves under a run, and no worktree is made or touched."""
    commit = _git(repo, "rev-parse", "--verify", "-q", "--end-of-options", f"{ref}^{{commit}}").decode().strip()
    dest = Path(code_dir) / commit
    if not dest.is_dir():
        Path(code_dir).mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=f".{commit[:12]}-", dir=code_dir))
        with tarfile.open(fileobj=io.BytesIO(_git(repo, "archive", "--format=tar", commit))) as tar:
            tar.extractall(tmp, filter="data")
        try:
            tmp.rename(dest)
        except OSError:                 # another runner made it meanwhile
            sbx.remove(tmp)
    return dest, commit


def with_code(c: Candidate, code_dir: Path, repo: Path) -> Candidate:
    """The candidate with `{code}` filled in, and for the 1.0 surface the plugin's hooks of that commit."""
    if c.code is None:
        return c
    try:
        root, commit = checkout(c.code, code_dir, repo)
    except (CandidateError, OSError, tarfile.TarError, subprocess.SubprocessError) as e:
        raise CandidateError(f"no checkout of {c.code}: {e}") from None
    put = lambda x: x.replace("{code}", str(root))
    c = replace(c, commit=commit, command=[put(x) for x in c.command], env={k: put(v) for k, v in c.env.items()},
                hook=put(c.hook) if c.hook else None, preload=[put(x) for x in c.preload] if c.preload else None,
                prompt=[Path(put(str(p))) for p in c.prompt])
    return replace(c, hooks=plugin_hooks(root, c.python, c.blocking_hook)) if c.surface else c


def plugin_hooks(root: Path, python: Path, blocking: bool) -> dict:
    """The plugin's hooks as an engineer's session has them, run by this commit's code. `blocking` false leaves out those that can deny a
    call, the PreToolUse ones."""
    try:
        events = json.loads((root / "plugin" / "hooks" / "hooks.json").read_text())["hooks"]
    except (OSError, ValueError, KeyError) as e:
        raise CandidateError(f"no plugin hooks at that commit ({type(e).__name__})") from None
    own = f"env PYTHONPATH={shlex.quote(str(root / 'src'))} {shlex.quote(str(python))} -m embarch_atlas.cli "

    def command(text: str) -> str:
        text = text.replace("${CLAUDE_PLUGIN_ROOT}", str(root / "plugin"))
        return own + text.partition(" ")[2] if text.split(" ")[0] == "embarch-atlas" else text
    return {event: [{**g, "hooks": [{**h, "command": command(h["command"])} for h in g["hooks"]]} for g in groups]
            for event, groups in events.items() if blocking or event != "PreToolUse"}


def hook_commands(c: Candidate) -> list[str]:
    return [h["command"] for groups in (c.hooks or {}).values() for g in groups for h in g["hooks"]]


def candidate_arm(c: Candidate) -> Arm:
    return Arm(c.name, c.label, False, requires_tools=tuple(c.tools or ()), preload=bool(c.preload), hook=bool(c.hook or c.hooks),
               server=c.server, candidate=c)


def fill(text: str, store: Path | None, fw: Path) -> str:
    return text.replace("{store}", str(store) if store else "").replace("{fw}", str(fw))


def view_root(atlas_path: Path, atlas_rel: str) -> Path:
    root = Path(atlas_path)
    for _ in Path(atlas_rel).parts:
        root = root.parent
    return root


def candidate_argv(c: Candidate, store: Path | None, fw: Path) -> list[str]:
    if c.surface:
        return [fill(x, store, fw) for x in c.command]
    return [str(c.python), "-I", str(PROXY), json.dumps(c.profile), "--", *[fill(x, store, fw) for x in c.command]]


def candidate_env(c: Candidate, store: Path | None, fw: Path) -> dict[str, str]:
    return {k: fill(v, store, fw) for k, v in c.env.items()}


def _rpc(proc, msg: dict) -> None:
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()


def _lines(proc) -> queue.Queue:
    q: queue.Queue = queue.Queue()

    def read():
        for line in proc.stdout:
            q.put(line)
        q.put(None)

    threading.Thread(target=read, daemon=True).start()
    return q


def _reply(lines: queue.Queue, want_id: int, deadline: float) -> dict:
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            break
        if line is None:
            raise CandidateError("the server closed its output")
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict) and msg.get("id") == want_id:
            if "error" in msg:
                raise CandidateError(f"the server answered an error: {msg['error']}")
            return msg.get("result") or {}
    raise CandidateError("the server did not answer in time")


def list_server(argv: list[str], env: dict[str, str] | None = None, timeout: float = LIST_TIMEOUT_S) -> tuple[list[dict], str | None]:
    return ask_server(argv, env, None, timeout)[:2]


def ask_server(argv: list[str], env: dict[str, str] | None = None, about: str | None = None,
               timeout: float = LIST_TIMEOUT_S) -> tuple[list[dict], str | None, dict | None]:
    """The server's tools, its instructions and, when `about` names a thing, the result of that one lookup."""
    err = tempfile.TemporaryFile(mode="w+")
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True,
                            env={**os.environ, **(env or {})})
    deadline = time.monotonic() + timeout
    lines = _lines(proc)
    try:
        _rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": PROTOCOL, "capabilities": {},
                               "clientInfo": {"name": "agenteval", "version": "1"}}})
        init = _reply(lines, 1, deadline)
        _rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = list(_reply(lines, 2, deadline).get("tools") or [])
        result = None
        lookup = next((t for t in tools if t.get("name") == ABOUT), None)
        if about is not None and lookup is not None:
            key = ((lookup.get("inputSchema") or {}).get("required") or ["thing"])[0]
            _rpc(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": ABOUT, "arguments": {key: about}}})
            result = _reply(lines, 3, deadline)
        return tools, init.get("instructions"), result
    except (CandidateError, OSError) as e:
        err.seek(0)
        tail = " | ".join(err.read().strip().splitlines()[-2:])[:300]
        raise CandidateError(f"{e}" + (f": {tail}" if tail else "")) from None
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        err.close()


@dataclass
class Surface:
    tools: list[str]
    tool_bytes: int
    instruction_bytes: int
    full_tools: int
    full_bytes: int


ABOUT = "about"
LIST_IN_VIEW = ("import json, sys\nsys.path.insert(0, sys.argv[1])\nfrom agenteval.arms import CandidateError, ask_server\n"
                "c = json.loads(sys.argv[2])\ntry:\n    tools, instructions, reply = ask_server(c['argv'], c['env'], c.get('about'))\n"
                "except (CandidateError, OSError) as e:\n    sys.stderr.write(str(e) + '\\n')\n    sys.exit(1)\n"
                "print(json.dumps({'tools': tools, 'instructions': instructions, 'reply': reply}))\n")
# Run by the candidate's own code: each store of the served folder at the sample's commit, what its check says, and one address it holds.
CHECK_STORES = r"""
import json, sys
from pathlib import Path
from embarch_atlas.factstore import store as st
root, commit, out = Path(sys.argv[1]), sys.argv[2], []
for p in sorted([*root.glob(st.MANIFEST), *root.glob("*/" + st.MANIFEST)]):
    if p.parent != root and p.parent.name.startswith("."):
        continue
    state = (json.loads(p.read_text()).get("state") or {})
    fw = next((r for r in state.get("roots") or [] if r.get("role") == "firmware"), {})
    row = {"name": p.parent.name, "id": state.get("id"), "commit": fw.get("commit"), "edited": bool(fw.get("dirty"))}
    if row["commit"] == commit:
        s = st.Store.load(p.parent)
        row.update(errors=[str(e) for e in st.check(s)], about=next((f["a"] for k in ("part", "pin") for f in s.select(kind=k)), None))
    out.append(row)
print(json.dumps(out))
"""
# Run by the candidate's own code after `boundary`: why its blocking hook would block nothing. The file beside the store is void for other
# code than the one that made it, so the one a load left does not serve a checkout: each run makes its own, in its own layer.
CHECK_BOUNDARY = r"""
import json, sys
from pathlib import Path
from embarch_atlas import steer
picked = steer.picks(Path(sys.argv[1]), Path(sys.argv[2]))
said = "" if picked else "no store"
for store, _ in picked:             # one a target: the hook judges by each, and by none it still has to make
    file = store / steer.BOUNDARY
    if not file.is_file():
        said = said or "no boundary.json beside the store"
        continue
    with open(file, encoding="utf-8") as f:
        head = json.loads(f.readline())
    said = said or head["refused"] or ("" if head["signature"] == steer.signature(store) else "boundary.json is of another store or other code")
print(said)
"""
# Run in the view after `boundary`: an output whose paths the template rewrote is still the build's, so the boundary knows it by the hash it
# has here. Without this the hook takes the copy for another build's and says nothing.
PLACED_BOUNDARY = r"""
import json, sys
from pathlib import Path
from embarch_atlas import steer
now = dict(json.loads(sys.argv[2]))
for file in Path(sys.argv[1]).glob("*/" + steer.BOUNDARY):
    first, _, rest = file.read_text(encoding="utf-8").partition("\n")
    head = json.loads(first)
    hit = [o for o in head.get("outputs") or [] if o["version"] in now]
    for o in hit:
        o["version"] = now[o["version"]]
    if hit:
        file.write_text(json.dumps(head, separators=(",", ":"), ensure_ascii=False) + "\n" + rest, encoding="utf-8")
"""
PATH_SPLIT = re.compile(r"[=" + re.escape(os.pathsep) + r"]")
WRITABLE_SYSTEM_ROOTS = ("/tmp", "/var/tmp", "/run")
READ_ONLY_SYSTEM_ROOTS = tuple(r for r in sbx.SYSTEM_ROOTS if r not in WRITABLE_SYSTEM_ROOTS)


def surface_of(c: Candidate, tools: list[dict], instructions: str | None) -> tuple[Surface, list[str]]:
    names = [t.get("name") for t in tools if isinstance(t, dict)]
    problems = [f"the toolset profile names {t}, which the server does not list" for t in c.tools or [] if t not in names]
    if c.surface and set(names) - set(SIX):
        problems.append(f"the server at {c.code} also lists {', '.join(sorted(set(names) - set(SIX)))}: it is not the {SURFACE} surface")
    kept = toolproxy.rewrite_tools({"tools": tools}, c.profile)["tools"]
    init = toolproxy.rewrite_init({"instructions": instructions} if instructions else {}, c.profile)
    surface = Surface([t["name"] for t in kept], len(json.dumps(kept).encode()),
                      len(str(init.get("instructions") or "").encode()), len(tools), len(json.dumps(tools).encode()))
    return surface, problems


def served_folder(c: Candidate, store_in_view: Path, fw_in_view: Path) -> str:
    """The folder of stores the command names, else the store itself."""
    at = c.command.index("--stores") + 1 if "--stores" in c.command else len(c.command)
    return fill(c.command[at], store_in_view, fw_in_view) if at < len(c.command) else str(store_in_view)


def reply_text(result: dict) -> str:
    return "\n".join(str(b.get("text") or "") for b in result.get("content") or [] if isinstance(b, dict))


def listing_spec(c: Candidate, store_in_view: Path | None, fw_in_view: Path) -> dict:
    return {"argv": [fill(x, store_in_view, fw_in_view) for x in c.command], "env": candidate_env(c, store_in_view, fw_in_view)}


def named_paths(c: Candidate, store_in_view: Path | None, fw_in_view: Path, skip: list[Path]) -> list[Path]:
    words = [fill(x, store_in_view, fw_in_view) for x in c.command] + [fill(v, store_in_view, fw_in_view) for v in c.env.values()]
    out = set()
    for w in words:
        for part in PATH_SPLIT.split(w):
            if not os.path.isabs(part) or not os.path.lexists(part):
                continue
            p = Path(os.path.normpath(part))
            if any(sbx.is_under(p, r) for r in [fw_in_view, *skip, *READ_ONLY_SYSTEM_ROOTS]):
                continue
            out.add(p)
    return sorted(out)


def candidate_readiness(c: Candidate, fw: Path) -> list[str]:
    missing = []
    prog = fill(c.command[0], c.store, fw)
    if os.sep in prog and not os.access(prog, os.X_OK):
        missing.append(f"the server command {prog} is not an executable")
    if not c.python.is_file():
        missing.append(f"no python at {c.python} to run the tool proxy")
    if c.store is not None and not c.store.is_dir():
        missing.append(f"the store {c.store} is not a folder")
    for p in c.prompt:
        if not p.is_file():
            missing.append(f"no prompt file {p}")
    if c.surface:
        if c.store.is_dir() and not (c.store / "atlas.toml").is_file():
            missing.append(f"the store {c.store} holds no atlas.toml, so the plugin's hooks would not find it")
        commands = hook_commands(c)
        if not any(" label-hook" in x for x in commands):
            missing.append("the plugin at that commit has no label hook")
        for prog in sorted({x.split(" ")[0] for x in commands}):
            if shutil.which(prog) is None:
                missing.append(f"a plugin hook runs {prog}, which is not on the PATH")
    return missing


def candidate_mcp_config(c: Candidate, store_in_view: Path | None, fw_in_view: Path) -> str:
    argv = candidate_argv(c, store_in_view, fw_in_view)
    server = {"type": "stdio", "command": argv[0], "args": argv[1:], "env": candidate_env(c, store_in_view, fw_in_view),
              "alwaysLoad": c.always_load}
    return json.dumps({"mcpServers": {c.server: server}})


def candidate_hook(c: Candidate, store_in_view: Path | None, fw_in_view: Path) -> str | None:
    if c.hooks:
        return json.dumps({"hooks": c.hooks})
    if not c.hook:
        return None
    matcher = f"Read|Grep|Glob|Bash|mcp__{c.server}__.*"
    return json.dumps({"hooks": {"PreToolUse": [{"matcher": matcher, "hooks": [
        {"type": "command", "command": fill(c.hook, store_in_view, fw_in_view)}]}]}})


def candidate_needed(c: Candidate) -> list[Path]:
    out = [c.python.parent, PROXY.parent]
    prog = c.command[0]
    if os.path.isabs(prog) and not any(ph in prog for ph in PLACEHOLDERS):
        out.append(Path(prog).parent)
    for v in c.env.values():
        for part in v.split(os.pathsep):
            if os.path.isabs(part) and not any(ph in part for ph in PLACEHOLDERS):
                out.append(Path(part))
    return out


def shell_words(c: Candidate) -> str:
    return " ".join(shlex.quote(x) for x in c.command)
