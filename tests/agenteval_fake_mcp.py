import json
import os
import sys

TOOLS = [
    {"name": "pin", "description": "Trace a pin to its net and parts. Prints the walk under the answer, with every address.",
     "inputSchema": {"type": "object", "properties": {"name": {"type": "string", "description": "A pin or net name. Case does not matter."}}}},
    {"name": "about", "description": "Everything the store holds about one thing. Its relations and its default walk follow.",
     "inputSchema": {"type": "object", "properties": {"thing": {"type": "string"}}}},
    {"name": "trace", "description": "Walk a named path from one thing. The walk names every hop it took.",
     "inputSchema": {"type": "object", "properties": {"start": {"type": "string"}}}},
]
INSTRUCTIONS = "The fake store answers hardware questions. Ask it before reading a PDF."


def reply(msg_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def main(argv):
    log = os.environ.get("FAKE_MCP_ARGV")
    if log:
        with open(log, "a") as f:
            f.write(json.dumps(argv) + "\n")
    if os.environ.get("FAKE_MCP_TOUCH"):
        for flag in ("--store", "--fw", "--db"):
            if flag in argv:
                try:
                    with open(os.path.join(argv[argv.index(flag) + 1], "touched-by-server"), "w") as f:
                        f.write("status\n")
                except OSError:
                    pass
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method, msg_id = msg.get("method"), msg.get("id")
        if msg_id is None:
            continue
        if method == "initialize":
            reply(msg_id, {"protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}},
                           "serverInfo": {"name": "fake-store", "version": "0"}, "instructions": INSTRUCTIONS})
        elif method == "tools/list":
            reply(msg_id, {"tools": TOOLS})
        elif method == "tools/call":
            name = msg["params"]["name"]
            reply(msg_id, {"content": [{"type": "text", "text": f"{name}: pin:PA4 net:LOG_FLASH_NCS prov=deterministic"}]})
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": method}}) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
