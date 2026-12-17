from __future__ import annotations

import json
import re
import subprocess
import sys
import threading

FULL, SHORT = "full", "short"
KEEP, DROP = "keep", "drop"
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n\s*\n")


def shorten(text, mode):
    if not isinstance(text, str) or mode == FULL:
        return text
    if mode == SHORT:
        return SENTENCE_END.split(text.strip(), 1)[0].strip()
    n = int(mode)
    return text if len(text) <= n else text[:n].rstrip()


def rewrite_tool(tool: dict, mode) -> dict:
    t = dict(tool)
    if "description" in t:
        t["description"] = shorten(t["description"], mode)
    schema = t.get("inputSchema")
    if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
        props = {}
        for k, v in schema["properties"].items():
            if isinstance(v, dict) and isinstance(v.get("description"), str):
                v = dict(v, description=shorten(v["description"], mode))
            props[k] = v
        t["inputSchema"] = dict(schema, properties=props)
    return t


def rewrite_tools(result: dict, profile: dict) -> dict:
    keep = profile.get("tools")
    mode = profile.get("descriptions", FULL)
    tools = [rewrite_tool(t, mode) for t in result.get("tools") or []
             if isinstance(t, dict) and (keep is None or t.get("name") in keep)]
    return dict(result, tools=tools)


def rewrite_init(result: dict, profile: dict) -> dict:
    if profile.get("instructions", KEEP) == DROP and "instructions" in result:
        return {k: v for k, v in result.items() if k != "instructions"}
    return result


def refusal(msg_id, name: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id,
            "error": {"code": -32602, "message": f"tool {name} is not in this arm's toolset profile"}}


class Relay:
    def __init__(self, profile: dict, server: subprocess.Popen, out):
        self.profile, self.server, self.out = profile, server, out
        self.pending: dict = {}
        self.lock = threading.Lock()

    def write(self, line: str) -> None:
        with self.lock:
            self.out.write(line + "\n")
            self.out.flush()

    def from_client(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            msg = None
        if isinstance(msg, dict) and "id" in msg:
            method = msg.get("method")
            if method in ("tools/list", "initialize"):
                with self.lock:
                    self.pending[json.dumps(msg["id"])] = method
            keep = self.profile.get("tools")
            if method == "tools/call" and keep is not None:
                name = str((msg.get("params") or {}).get("name"))
                if name not in keep:
                    self.write(json.dumps(refusal(msg["id"], name)))
                    return
        self.server.stdin.write(line + "\n")
        self.server.stdin.flush()

    def from_server(self, line: str) -> str:
        try:
            msg = json.loads(line)
        except ValueError:
            return line
        if not (isinstance(msg, dict) and "id" in msg and isinstance(msg.get("result"), dict)):
            return line
        with self.lock:
            method = self.pending.pop(json.dumps(msg["id"]), None)
        if method == "tools/list":
            msg["result"] = rewrite_tools(msg["result"], self.profile)
        elif method == "initialize":
            msg["result"] = rewrite_init(msg["result"], self.profile)
        else:
            return line
        return json.dumps(msg)


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        sys.stderr.write("usage: toolproxy.py PROFILE_JSON -- COMMAND [ARGS...]\n")
        return 2
    profile = json.loads(argv[0])
    server = subprocess.Popen(argv[2:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    relay = Relay(profile, server, sys.stdout)

    def feed():
        try:
            for line in sys.stdin:
                line = line.rstrip("\n")
                if line:
                    relay.from_client(line)
        except (OSError, ValueError):
            pass
        try:
            server.stdin.close()
        except OSError:
            pass

    threading.Thread(target=feed, daemon=True).start()
    try:
        for line in server.stdout:
            line = line.rstrip("\n")
            if line:
                relay.write(relay.from_server(line))
    except (OSError, ValueError):
        server.kill()
    return server.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
