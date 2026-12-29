import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

FLAGS = ["-p", "--print", "--model", "--output-format", "--verbose", "--setting-sources", "--strict-mcp-config",
         "--mcp-config", "--tools", "--allowedTools", "--allowed-tools", "--permission-mode", "--disable-slash-commands",
         "--system-prompt", "--max-budget-usd", "--no-session-persistence", "--json-schema", "--settings"]


def arg(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def emit(ev):
    sys.stdout.write(json.dumps(ev) + "\n")
    sys.stdout.flush()


def log_env(argv):
    kind = ("version" if "--version" in argv else "help" if "--help" in argv
            else "judge" if arg(argv, "--output-format") == "json" else "run")
    with open(os.environ["STUB_ENV_LOG"], "a") as f:
        f.write(f"{kind} {os.environ.get('CLAUDE_CONFIG_DIR')} {os.environ.get('DISABLE_AUTOUPDATER')}\n")


def call_server(conf, name, args):
    """One lookup, really made on the configured server."""
    ask = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                        "clientInfo": {"name": "stub", "version": "0"}}},
           {"method": "notifications/initialized"}, {"id": 2, "method": "tools/call", "params": {"name": name, "arguments": args}}]
    r = subprocess.run([conf["command"], *conf["args"]], input="".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in ask),
                       capture_output=True, text=True, env={**os.environ, **conf.get("env", {})}, timeout=60)
    result = next(m for m in map(json.loads, r.stdout.splitlines()) if m.get("id") == 2)["result"]
    return result["content"][0]["text"], bool(result.get("isError"))


def run_hooks(settings, event, **more):
    """The configured hooks of one event, run as Claude Code runs them; their parsed replies."""
    out = []
    for group in settings.get("hooks", {}).get(event, []):
        if re.fullmatch(group.get("matcher") or ".*", more.get("tool_name", "")):
            for h in group["hooks"]:
                said = {"hook_event_name": event, "session_id": "s1", "prompt_id": "p1", "cwd": os.getcwd(), **more}
                r = subprocess.run(h["command"], shell=True, input=json.dumps(said), capture_output=True, text=True, timeout=30,
                                   env={**os.environ, "CLAUDE_PROJECT_DIR": os.getcwd()})
                out += [json.loads(r.stdout)] if r.stdout.strip() else []
    return out


def live(settings, servers, name, args):
    """A tool call that happens: the blocking hook first, then the lookup or the read, then the label hook."""
    for reply in run_hooks(settings, "PreToolUse", tool_name=name, tool_input=args):
        reply = reply.get("hookSpecificOutput", {})
        if reply.get("permissionDecision") == "deny":
            return reply["permissionDecisionReason"], True
    if name.startswith("mcp__"):
        _, server, tool = name.split("__", 2)
        text, bad = call_server(servers[server], tool, args)
    else:
        text, bad = open(os.path.join(os.getcwd(), args["file_path"])).read(), False
    run_hooks(settings, "PostToolUse", tool_name=name, tool_input=args, tool_response=[{"type": "text", "text": text}])
    return text, bad


def main(argv):
    if os.environ.get("STUB_ENV_LOG"):
        log_env(argv)
    if arg(argv, "--output-format") == "json":
        sys.stdin.read()
        print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.0,
                          "result": json.dumps({"must": [], "must_not": []})}))
        return 0
    if "--version" in argv:
        print(os.environ.get("STUB_VERSION", "0.0.1") + " (Claude Code)")
        return 0
    if "--help" in argv:
        drop = os.environ.get("STUB_DROP_FLAG")
        print("Usage: claude [options]\n" + "\n".join(f"  {f}  text" for f in FLAGS if f != drop))
        return 0
    plan = json.loads(open(os.environ["AGENTEVAL_STUB_PLAN"]).read())
    question = sys.stdin.read()
    system = arg(argv, "--system-prompt") or ""
    marked = [name for name, text in plan.get("markers", {}).items() if text in system]
    arm = marked[0] if marked else "B" if "# The hardware atlas" in system else "A"
    model = arg(argv, "--model")
    with open(plan["count"], "a") as f:
        f.write(f"{arm} {model} {question[:40]}\n")
    entry = plan["by_q"].get(question, {})
    spec = entry.get(arm) or entry.get("*") or {}
    if spec.get("hang_once") and not os.path.exists(spec["hang_once"]):
        open(spec["hang_once"], "w").write("x")
        time.sleep(3600)
    if spec.get("hang"):
        time.sleep(3600)
    servers = json.loads(arg(argv, "--mcp-config") or "{}").get("mcpServers", {})
    tools = (arg(argv, "--tools") or "").split(",")
    for s, conf in servers.items():
        args = conf.get("args", [])
        if any(str(a).endswith("toolproxy.py") or a == "embarch_atlas.serve" for a in args):
            sys.path.insert(0, str(SCRIPTS))
            from agenteval.arms import list_server
            listed, _ = list_server([conf["command"], *args], conf.get("env"))
            tools += [f"mcp__{s}__{t['name']}" for t in listed]
            continue
        left = {args[i + 1] for i, a in enumerate(args[:-1]) if a == "--without"}
        tools += [f"mcp__{s}__{t}" for t in ("pin_trace", "near", "product", "chain") if t not in left]
    full = os.environ.get("STUB_SERVED") or (model if model.startswith("claude-") else f"claude-{model}-5-5")
    emit({"type": "system", "subtype": "init", "cwd": os.getcwd(), "model": full, "tools": tools, "claude_code_version": "0.0.1",
          "mcp_servers": [{"name": s, "status": "connected"} for s in servers], "permissionMode": "dontAsk"})
    status = "rejected" if spec.get("rate_limited") else "allowed"
    emit({"type": "rate_limit_event", "rate_limit_info": {"status": status, "unifiedWindows": {
        "five_hour": {"utilization": spec.get("quota", 0.1)}, "seven_day": {"utilization": 0.2}}}})
    if spec.get("rate_limited"):
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "api_error_status": 429,
              "result": "", "total_cost_usd": 0.0, "usage": {}, "modelUsage": {}})
        return 1
    n = 0
    for name, inp, result in spec.get("tools", []):
        n += 1
        if spec.get("write"):
            path = os.path.join(os.getcwd(), spec["write"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "a").write("x\n")
        emit({"type": "assistant", "message": {"model": full, "content": [
            {"type": "tool_use", "id": f"t{n}", "name": name, "input": inp}]}})
        emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{n}", "content": [{"type": "text", "text": result}]}]}})
    if spec.get("read"):
        n += 1
        try:
            text = open(spec["read"]).read()
        except OSError as e:
            text = f"<error>{type(e).__name__}</error>"
        emit({"type": "assistant", "message": {"model": full, "content": [
            {"type": "tool_use", "id": f"t{n}", "name": "Read", "input": {"file_path": spec["read"]}}]}})
        emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{n}", "content": [{"type": "text", "text": text}]}]}})
    settings = json.loads(arg(argv, "--settings") or "{}")
    for name, inp in spec.get("live", []):
        n += 1
        if name == "Read":
            inp = {**inp, "file_path": os.path.join(os.getcwd(), inp["file_path"])}
        emit({"type": "assistant", "message": {"model": full, "content": [{"type": "tool_use", "id": f"t{n}", "name": name, "input": inp}]}})
        text, bad = live(settings, servers, name, inp)
        emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{n}", "is_error": bad, "content": [{"type": "text", "text": text}]}]}})
    block = spec.get("answer", {"answer": "unknown", "confidence": "low"})
    text = spec.get("prose", "Working.") + ("" if spec.get("no_block") else "\n\n```json\n" + json.dumps(block) + "\n```\n")
    emit({"type": "assistant", "message": {"model": full, "content": [{"type": "text", "text": text}]}})
    if spec.get("live"):
        for reply in run_hooks(settings, "Stop", last_assistant_message=text):
            emit({"type": "system", "subtype": "stub_hook", "message": reply.get("systemMessage")})
    cost = spec.get("cost", 0.2 if "opus" in model else 0.1)
    emit({"type": "result", "subtype": "success", "is_error": False, "result": text, "num_turns": n + 1,
          "duration_ms": 1000 * (n + 1), "duration_api_ms": 900 * (n + 1), "total_cost_usd": cost,
          "usage": {"input_tokens": 100, "output_tokens": 50 * (n + 1), "cache_creation_input_tokens": 2000,
                    "cache_read_input_tokens": 10000 * (n + 1)},
          "modelUsage": {full: {"costUSD": cost}}, "permission_denials": [], "terminal_reason": "completed"})
    if spec.get("hang_after_result"):
        time.sleep(3600)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
