import json


def init(model="claude-sonnet-5-5", tools=("Read", "Grep", "Glob", "Bash"), servers=()):
    return {"type": "system", "subtype": "init", "model": model, "tools": list(tools), "claude_code_version": "9.9.9",
            "mcp_servers": [{"name": n, "status": "connected"} for n in servers], "permissionMode": "dontAsk"}


def use(i, name, inp, model="claude-sonnet-5-5"):
    return {"type": "assistant", "message": {"model": model, "content": [
        {"type": "tool_use", "id": i, "name": name, "input": inp}]}}


def res(i, text, err=False):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": i, "content": [{"type": "text", "text": text}], "is_error": err}]}}


def say(text, model="claude-sonnet-5-5"):
    return {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": text}]}}


def rate(five=0.12, week=0.30, status="allowed"):
    return {"type": "rate_limit_event", "rate_limit_info": {"status": status, "unifiedWindows": {
        "five_hour": {"utilization": five, "resetsAt": 1}, "seven_day": {"utilization": week, "resetsAt": 2}}}}


def answer_text(block, prose="Working."):
    return f"{prose}\n\n```json\n{json.dumps(block)}\n```\n"


def result(text, cost=0.21, model="claude-sonnet-5-5", turns=4, subtype="success", is_error=False,
           tokens=(1200, 800, 30000, 150000), duration_ms=42000, api_error_status=None, structured=None):
    i, o, cw, cr = tokens
    ev = {"type": "result", "subtype": subtype, "is_error": is_error, "result": text, "num_turns": turns,
          "duration_ms": duration_ms, "duration_api_ms": duration_ms - 2000, "total_cost_usd": cost,
          "usage": {"input_tokens": i, "output_tokens": o, "cache_creation_input_tokens": cw,
                    "cache_read_input_tokens": cr},
          "modelUsage": {model: {"inputTokens": i, "outputTokens": o, "cacheReadInputTokens": cr,
                                 "cacheCreationInputTokens": cw, "costUSD": cost}},
          "permission_denials": [], "terminal_reason": "completed", "api_error_status": api_error_status}
    if structured is not None:
        ev["structured_output"] = structured
    return ev


def lines(events):
    return [json.dumps(e) for e in events]
