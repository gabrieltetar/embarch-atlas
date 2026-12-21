from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable

from . import byhand
from .answer import LABELS

LABEL_WORD = {lab: re.compile(rf"(?<![\w-]){re.escape(lab)}(?![\w-])") for lab in LABELS}
RATE_LIMIT_STATUS = 429
CAPPED = "capped"
CAPS = ("timeout", "budget", "turns")
FAMILIES = ("opus", "sonnet", "haiku", "fable")
MODEL_TOKEN_FIELDS = {"input": "inputTokens", "output": "outputTokens", "cache_write": "cacheCreationInputTokens",
                      "cache_read": "cacheReadInputTokens"}


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict
    result: str = ""
    is_error: bool = False


@dataclass
class Stream:
    init: dict | None = None
    tool_uses: list[ToolUse] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    result: dict | None = None
    models: list[str] = field(default_factory=list)
    rate_limits: list[dict] = field(default_factory=list)
    bad_lines: int = 0

    def final_text(self) -> str:
        if self.result and isinstance(self.result.get("result"), str):
            return self.result["result"]
        return self.texts[-1] if self.texts else ""

    def calls(self) -> list[tuple[str, dict]]:
        return [(t.name, t.input) for t in self.tool_uses]


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for x in content or []:
        if isinstance(x, dict) and isinstance(x.get("text"), str):
            out.append(x["text"])
    return "\n".join(out)


def parse(lines: Iterable[str]) -> Stream:
    s = Stream()
    by_id: dict[str, ToolUse] = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            s.bad_lines += 1
            continue
        if not isinstance(ev, dict):
            s.bad_lines += 1
            continue
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            s.init = ev
        elif t == "result":
            s.result = ev
        elif t == "rate_limit_event":
            s.rate_limits.append(ev.get("rate_limit_info") or {})
        elif t in ("assistant", "user"):
            msg = ev.get("message") or {}
            if t == "assistant" and msg.get("model"):
                s.models.append(msg["model"])
            for b in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    tu = ToolUse(str(b.get("id", "")), str(b.get("name", "")), b.get("input") or {})
                    s.tool_uses.append(tu)
                    by_id[tu.id] = tu
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in by_id:
                    tu = by_id[b["tool_use_id"]]
                    tu.result = _result_text(b.get("content"))
                    tu.is_error = bool(b.get("is_error"))
                elif b.get("type") == "text" and t == "assistant":
                    s.texts.append(str(b.get("text", "")))
    return s


def labels_seen(s: Stream, server: str = byhand.ATLAS_SERVER) -> set[str]:
    out = set()
    for tu in s.tool_uses:
        if byhand.is_lookup(tu.name, tu.input, server):
            out |= {lab for lab, rx in LABEL_WORD.items() if rx.search(tu.result)}
    return out


def quota(s: Stream) -> tuple[float | None, bool]:
    used, rejected = None, False
    for info in s.rate_limits:
        windows = info.get("unifiedWindows") if isinstance(info.get("unifiedWindows"), dict) else {}
        values = [w.get("utilization") for w in windows.values() if isinstance(w, dict)]
        if isinstance(info.get("utilization"), (int, float)):
            values.append(info["utilization"])
        values = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if values:
            used = max(values + ([used] if used is not None else []))
        if info.get("status") == "rejected":
            rejected = True
    return used, rejected


def main_model(s: Stream) -> str | None:
    usage = (s.result or {}).get("modelUsage") or {}
    if usage:
        return max(usage, key=lambda m: (float((usage[m] or {}).get("costUSD") or 0), m))
    if s.models:
        return Counter(s.models).most_common(1)[0][0]
    return (s.init or {}).get("model")


def rate_limited(s: Stream) -> bool:
    r = s.result or {}
    if r.get("api_error_status") == RATE_LIMIT_STATUS:
        return True
    _, rejected = quota(s)
    return rejected


def metrics(s: Stream, server: str = byhand.ATLAS_SERVER) -> dict:
    r = s.result or {}
    usage = r.get("usage") or {}
    t = byhand.tally(s.calls(), server)
    used, rejected = quota(s)
    model_usage = r.get("modelUsage") or {}
    return {
        "tool_calls": dict(Counter(tu.name for tu in s.tool_uses)),
        "tool_errors": sum(1 for tu in s.tool_uses if tu.is_error),
        "lookups": sum(t["lookups"].values()),
        "lookups_by_tool": dict(t["lookups"]),
        "by_hand": sum(t["by_hand"].values()),
        "by_hand_kinds": dict(t["by_hand"]),
        "tokens": {
            "input": int(usage.get("input_tokens") or 0),
            "output": int(usage.get("output_tokens") or 0),
            "cache_write": int(usage.get("cache_creation_input_tokens") or 0),
            "cache_read": int(usage.get("cache_read_input_tokens") or 0),
        },
        "cost_usd": float(r["total_cost_usd"]) if isinstance(r.get("total_cost_usd"), (int, float)) else None,
        "cost_by_model": {m: float((u or {}).get("costUSD") or 0) for m, u in model_usage.items()},
        "tokens_by_model": {m: {k: int((u or {}).get(src) or 0) for k, src in MODEL_TOKEN_FIELDS.items()}
                            for m, u in model_usage.items()},
        "model": main_model(s),
        "models": sorted(set(s.models) | set(model_usage)),
        "cli_version": (s.init or {}).get("claude_code_version"),
        "init_tools": list((s.init or {}).get("tools") or []),
        "mcp_status": {m.get("name"): m.get("status") for m in (s.init or {}).get("mcp_servers") or [] if isinstance(m, dict)},
        "duration_ms": r.get("duration_ms"),
        "duration_api_ms": r.get("duration_api_ms"),
        "turns": r.get("num_turns"),
        "subtype": r.get("subtype"),
        "is_error": bool(r.get("is_error")),
        "terminal_reason": r.get("terminal_reason"),
        "api_error_status": r.get("api_error_status"),
        "denials": len(r.get("permission_denials") or []),
        "labels_seen": sorted(labels_seen(s, server)),
        "quota_used": used,
        "quota_rejected": rejected,
        "bad_lines": s.bad_lines,
    }


def family_of(model: str) -> str:
    return next((f for f in FAMILIES if f in str(model).lower()), str(model))


def served_as_asked(served: str | None, asked: str) -> bool:
    return bool(served) and str(served).startswith(asked)


def capped(r: dict) -> bool:
    return r.get("status") == CAPPED or (r.get("status") == "invalid" and r.get("cause") in CAPS)
