"""Efficiency graders: cost, latency, tokens and step budgets."""

from __future__ import annotations

from . import GradeContext, Verdict, register
from ..models import Task, Trace

_LIMITS = {
    "max_steps": lambda t: len(t.steps),
    "max_tool_calls": lambda t: len(t.tool_calls),
    "max_tokens": lambda t: (t.usage.get("input_tokens", 0) or 0) + (t.usage.get("output_tokens", 0) or 0)
    if "total_tokens" not in t.usage
    else t.usage["total_tokens"],
    "max_cost_usd": lambda t: t.usage.get("cost_usd"),
    "max_latency_s": lambda t: t.usage.get("latency_s"),
}


@register("budget", "efficiency")
def budget(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Pass if every set limit holds. Partial score decays with how far a limit is exceeded."""
    parts, over, details = [], [], {}
    for key, getter in _LIMITS.items():
        if key not in spec:
            continue
        limit = float(spec[key])
        value = getter(trace)
        if value is None:
            details[key] = "not reported"
            continue
        value = float(value)
        details[key] = {"value": value, "limit": limit}
        if value <= limit:
            parts.append(1.0)
        else:
            over.append(f"{key[4:]} {value:g} > {limit:g}")
            parts.append(max(0.0, 1 - (value - limit) / limit) if limit > 0 else 0.0)
    if not parts:
        return Verdict(None, None, "no usage data to check", details)
    score = sum(parts) / len(parts)
    return Verdict(round(score, 4), not over, "within budget" if not over else "; ".join(over), details)
