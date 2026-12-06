import json
import os
import sys
import time

FLAGS = ["-p", "--print", "--model", "--output-format", "--verbose", "--setting-sources", "--strict-mcp-config",
         "--mcp-config", "--tools", "--allowedTools", "--allowed-tools", "--permission-mode", "--disable-slash-commands",
         "--system-prompt", "--max-budget-usd", "--no-session-persistence", "--json-schema"]


def arg(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def emit(ev):
    sys.stdout.write(json.dumps(ev) + "\n")
    sys.stdout.flush()


def main(argv):
    if "--help" in argv:
        drop = os.environ.get("STUB_DROP_FLAG")
        print("Usage: claude [options]\n" + "\n".join(f"  {f}  text" for f in FLAGS if f != drop))
        return 0
    plan = json.loads(open(os.environ["AGENTEVAL_STUB_PLAN"]).read())
    question = sys.stdin.read()
    system = arg(argv, "--system-prompt") or ""
    arm = "B" if "# The hardware atlas" in system else "A"
    model = arg(argv, "--model")
    with open(plan["count"], "a") as f:
        f.write(f"{arm} {model} {question[:40]}\n")
    entry = plan["by_q"].get(question, {})
    spec = entry.get(arm) or entry.get("*") or {}
    if spec.get("hang_once") and not os.path.exists(spec["hang_once"]):
        open(spec["hang_once"], "w").write("x")
        time.sleep(3600)
    servers = json.loads(arg(argv, "--mcp-config") or "{}").get("mcpServers", {})
    tools = (arg(argv, "--tools") or "").split(",")
    for s, conf in servers.items():
        args = conf.get("args", [])
        left = {args[i + 1] for i, a in enumerate(args[:-1]) if a == "--without"}
        tools += [f"mcp__{s}__{t}" for t in ("pin_trace", "near", "product", "chain") if t not in left]
    full = f"claude-{model}-5-5"
    emit({"type": "system", "subtype": "init", "model": full, "tools": tools, "claude_code_version": "0.0.1",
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
    block = spec.get("answer", {"answer": "unknown", "confidence": "low"})
    text = spec.get("prose", "Working.") + ("" if spec.get("no_block") else "\n\n```json\n" + json.dumps(block) + "\n```\n")
    emit({"type": "assistant", "message": {"model": full, "content": [{"type": "text", "text": text}]}})
    cost = spec.get("cost", 0.2 if model == "opus" else 0.1)
    emit({"type": "result", "subtype": "success", "is_error": False, "result": text, "num_turns": n + 1,
          "duration_ms": 1000 * (n + 1), "duration_api_ms": 900 * (n + 1), "total_cost_usd": cost,
          "usage": {"input_tokens": 100, "output_tokens": 50 * (n + 1), "cache_creation_input_tokens": 2000,
                    "cache_read_input_tokens": 10000 * (n + 1)},
          "modelUsage": {full: {"costUSD": cost}}, "permission_denials": [], "terminal_reason": "completed"})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
