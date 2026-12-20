"""Convert transcripts from common agent formats into agenteval traces.

Supported inputs (plain JSON, no SDKs needed):
  anthropic - a Messages API conversation: [{"role", "content": [text|tool_use|tool_result blocks]}]
  openai    - a Chat Completions conversation with "tool_calls" and role "tool" messages
"""

from __future__ import annotations

import json
from typing import Any


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def from_anthropic_messages(messages: list[dict], task_id: str, **extra: Any) -> dict:
    steps: list[dict] = []
    pending: dict[str, dict] = {}
    final_output = ""
    for msg in messages:
        content = msg.get("content")
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
        for b in blocks:
            bt = b.get("type")
            if bt == "tool_use":
                step = {"type": "tool_call", "tool": b.get("name"), "args": b.get("input") or {}, "id": b.get("id")}
                pending[b.get("id")] = step
                steps.append(step)
            elif bt == "tool_result":
                step = pending.get(b.get("tool_use_id"))
                if step is not None:
                    result = _text(b.get("content")) if isinstance(b.get("content"), list) else b.get("content")
                    if b.get("is_error"):
                        step["error"] = str(result)
                    else:
                        step["result"] = result
            elif bt == "text" and b.get("text"):
                steps.append({"type": "message", "role": msg.get("role"), "content": b["text"]})
                if msg.get("role") == "assistant":
                    final_output = b["text"]
    return {"task_id": task_id, "final_output": final_output, "steps": steps, **extra}


def from_openai_messages(messages: list[dict], task_id: str, **extra: Any) -> dict:
    steps: list[dict] = []
    pending: dict[str, dict] = {}
    final_output = ""
    for msg in messages:
        role = msg.get("role")
        if role == "assistant":
            text = _text(msg.get("content"))
            if text:
                steps.append({"type": "message", "role": "assistant", "content": text})
                final_output = text
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {"_raw": fn.get("arguments")}
                step = {"type": "tool_call", "tool": fn.get("name"), "args": args, "id": tc.get("id")}
                pending[tc.get("id")] = step
                steps.append(step)
        elif role == "tool":
            step = pending.get(msg.get("tool_call_id"))
            if step is not None:
                step["result"] = msg.get("content")
        elif role in ("user", "system"):
            steps.append({"type": "message", "role": role, "content": _text(msg.get("content"))})
    return {"task_id": task_id, "final_output": final_output, "steps": steps, **extra}


CONVERTERS = {"anthropic": from_anthropic_messages, "openai": from_openai_messages}
