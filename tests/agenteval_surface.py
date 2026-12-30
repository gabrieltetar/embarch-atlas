"""An invented atlas repository: a 1.0 surface of six lookups, its store reader and the plugin's hooks, small enough to break one part."""
import json
from pathlib import Path

from agenteval_project import git
from agenteval_sample import toml_value

STATE = "fs-0123456789ab"
HOOKS = {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "embarch-atlas hand-read-hook"}]}],
                   "Stop": [{"hooks": [{"type": "command", "command": "embarch-atlas label-hook"}]}]}}
STORE = '''import json
from pathlib import Path
MANIFEST = "store.json"
class Store:
    def __init__(self, d):
        self.d, self.m = d, json.loads((d / MANIFEST).read_text())
    load = classmethod(lambda cls, d: cls(d))
    def select(self, kind=None):
        return [{"a": "pin:PA4"}] if kind == "pin" else []
def check(s):
    return s.m.get("errors", [])
'''
SERVE = '''import json, sys
from pathlib import Path
SIX = LOOKUPS
stores = Path(sys.argv[sys.argv.index("--stores") + 1])
def answer(name, args):
    if BROKEN:
        return {"content": [{"type": "text", "text": "no store answers"}], "isError": True}
    rid = "pr-0123456789ab"
    row = {"a": "pin:PA4", "how": "row", "prov": "deterministic", "mark": "fresh", "files": [], "cites": []}
    d = stores.parent / "session" / "printed"
    d.mkdir(parents=True, exist_ok=True)
    state = json.loads(next(stores.glob("*/store.json")).read_text())["state"]["id"]
    (d / (rid + ".json")).write_text(json.dumps({"id": rid, "tool": name, "state": state, "printed": [row]}))
    return {"content": [{"type": "text", "text": "pin:PA4 | net:LOG_FLASH_NCS | - | deterministic | fresh\\nrecord " + rid}]}
for line in sys.stdin:
    m = json.loads(line)
    if m.get("id") is None:
        continue
    r = {"initialize": lambda: {"protocolVersion": "1", "capabilities": {}, "serverInfo": {"name": "x", "version": "0"}},
         "tools/list": lambda: {"tools": [{"name": n, "inputSchema": {"type": "object", "required": ["thing"]}} for n in SIX]},
         "tools/call": lambda: answer(m["params"]["name"], m["params"]["arguments"])}[m["method"]]()
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''
CLI = '''import json, sys
from pathlib import Path
if "boundary" in sys.argv and MAKES:
    for p in (Path(sys.argv[2]) / "states").glob("*/store.json"):
        (p.parent / "boundary.json").write_text(json.dumps({"signature": [1], "refused": REFUSED}) + "\\n")
'''
STEER = '''BOUNDARY = "boundary.json"
def pick(stores, repo):
    return next(((p.parent, True) for p in stores.glob("*/store.json")), None)
def signature(store):
    return [1]
'''
SIX = ("about", "net", "fw", "code", "search", "findings")


def make_repo(base: Path, lookups=SIX, broken: bool = False, hooks: dict = HOOKS, makes: bool = True,
              refused: str | None = None) -> Path:
    repo = base / "atlas-repo"
    files = {"src/embarch_atlas/__init__.py": "", "src/embarch_atlas/factstore/__init__.py": "",
             "src/embarch_atlas/factstore/store.py": STORE, "src/embarch_atlas/serve/__init__.py": "",
             "src/embarch_atlas/serve/__main__.py": SERVE.replace("LOOKUPS", repr(lookups)).replace("BROKEN", repr(broken)),
             "src/embarch_atlas/steer.py": STEER,
             "src/embarch_atlas/cli.py": CLI.replace("MAKES", repr(makes)).replace("REFUSED", repr(refused)),
             "plugin/hooks/hooks.json": json.dumps(hooks)}
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    if not (repo / ".git").exists():
        git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "surface", "--allow-empty")
    return repo


def make_atlas(t: dict, commit: str | None = None, errors=(), dirty: bool = False) -> Path:
    atlas = t["base"] / "surface-atlas"
    d = atlas / "states" / STATE
    d.mkdir(parents=True, exist_ok=True)
    (atlas / "atlas.toml").write_text("[project]\n")
    (d / "store.json").write_text(json.dumps({"state": {"id": STATE, "roots": [{"role": "firmware", "commit": commit or t["commit"], "dirty": dirty}]},
                                              "errors": list(errors)}))
    return atlas


def surface_toml(t: dict, atlas: Path, python: str, name: str = "one", **kw) -> str:
    keys = {"surface": "1.0", "code": "HEAD", "python": python, "store": atlas, "prompt": [t["prompt"]], **kw}
    return f"[candidates.{name}]\n" + "".join(f"{k} = {toml_value(v)}\n" for k, v in keys.items())
