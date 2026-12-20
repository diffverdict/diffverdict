"""Trajectory graders: did the agent take a sensible path, not just land on an answer?

Mirrors the trajectory metrics offered by Google ADK (tool_trajectory_avg_score), LangChain
agentevals (strict / unordered / subset / superset match), Microsoft Foundry
(tool call accuracy) and AWS AgentCore (tool selection accuracy).
"""

from __future__ import annotations

import json
from typing import Any

from . import GradeContext, Verdict, register
from ..models import Step, Task, Trace
from ..util import is_subset, validate_schema


def _matches(expected: Any, step: Step) -> bool:
    if isinstance(expected, str):
        return step.tool == expected
    if step.tool != expected.get("tool"):
        return False
    return is_subset(expected.get("args", {}), step.args or {})


def _lcs(expected: list, actual: list[Step]) -> int:
    n, m = len(expected), len(actual)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        for j in range(m):
            dp[i + 1][j + 1] = dp[i][j] + 1 if _matches(expected[i], actual[j]) else max(dp[i][j + 1], dp[i + 1][j])
    return dp[n][m]


@register("trajectory", "trajectory")
def trajectory(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Compare the tool-call sequence with a reference.

    mode:
      exact     - same calls, same order, nothing extra (ADK's strict default)
      in_order  - expected calls appear in this order; extra calls allowed
      any_order - every expected call appears; order and extras ignored
      subset    - agent only used calls from the expected set (no unexpected tools)
    Score is partial credit (LCS / recall / precision) so near-misses are visible.
    """
    expected = spec.get("expected") or task.expected.get("trajectory", [])
    mode = spec.get("mode", "in_order")
    actual = trace.tool_calls
    ignore = set(spec.get("ignore_tools", []))
    actual = [s for s in actual if s.tool not in ignore]
    names = [s.tool for s in actual]

    matched_expected = [any(_matches(e, s) for s in actual) for e in expected]
    recall = sum(matched_expected) / len(expected) if expected else 1.0
    matched_actual = [any(_matches(e, s) for e in expected) for s in actual]
    precision = sum(matched_actual) / len(actual) if actual else (1.0 if not expected else 0.0)
    details = {"actual": names, "expected": expected, "recall": round(recall, 3), "precision": round(precision, 3)}

    if mode == "exact":
        ok = len(expected) == len(actual) and all(_matches(e, s) for e, s in zip(expected, actual))
        score = 1.0 if ok else _lcs(expected, actual) / max(len(expected), len(actual), 1)
    elif mode == "in_order":
        lcs = _lcs(expected, actual)
        score = lcs / len(expected) if expected else 1.0
        ok = lcs == len(expected)
    elif mode == "any_order":
        score, ok = recall, recall == 1.0
    elif mode == "subset":
        score, ok = precision, precision == 1.0
    else:
        return Verdict(0.0, False, f"unknown trajectory mode {mode}")
    reason = f"{mode}: {names} vs expected {[e if isinstance(e, str) else e.get('tool') for e in expected]}"
    return Verdict(round(score, 4), ok, reason, details)


@register("tool_called", "trajectory")
def tool_called(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """A tool was called (optionally with matching args) between min_times and max_times."""
    target = {"tool": spec["tool"], "args": spec.get("args", {})}
    hits = [s for s in trace.tool_calls if _matches(target, s)]
    lo, hi = int(spec.get("min_times", 1)), spec.get("max_times")
    ok = len(hits) >= lo and (hi is None or len(hits) <= int(hi))
    if not hits:
        same_name = [s.args for s in trace.tool_calls if s.tool == spec["tool"]]
        why = f"{spec['tool']} never called" + (f" with args {spec.get('args')}; saw {same_name}" if same_name else "")
    else:
        why = f"{spec['tool']} called {len(hits)}x"
    return Verdict(1.0 if ok else 0.0, ok, why)


@register("forbidden_tools", "trajectory")
def forbidden_tools(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """None of the listed tools were called."""
    banned = set(spec["tools"])
    used = sorted({s.tool for s in trace.tool_calls if s.tool in banned})
    ok = not used
    return Verdict(1.0 if ok else 0.0, ok, "no forbidden tools" if ok else f"used forbidden tools {used}")


@register("tool_args_valid", "trajectory")
def tool_args_valid(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Validate every call's arguments against a per-tool JSON schema."""
    schemas: dict = spec["schemas"]
    checked, bad = 0, []
    for i, s in enumerate(trace.tool_calls):
        if s.tool in schemas:
            checked += 1
            errs = validate_schema(s.args or {}, schemas[s.tool], f"{s.tool}#{i}")
            if errs:
                bad.append(errs[0])
    if checked == 0:
        return Verdict(1.0, True, "no calls to validate")
    score = 1 - len(bad) / checked
    return Verdict(round(score, 4), not bad, "; ".join(bad[:5]) or f"{checked} calls valid")


@register("error_recovery", "trajectory")
def error_recovery(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Tool errors are fine if the agent recovers; unrecovered errors and crashes are not."""
    calls = trace.tool_calls
    errors = [i for i, s in enumerate(calls) if s.error]
    if trace.error:
        return Verdict(0.0, False, f"agent run failed: {trace.error}")
    if not errors:
        return Verdict(1.0, True, "no tool errors")
    recovered = 0
    for i in errors:
        if any(c.tool == calls[i].tool and not c.error for c in calls[i + 1 :]):
            recovered += 1
    score = recovered / len(errors)
    max_errors = spec.get("max_errors")
    ok = score == 1.0 and (max_errors is None or len(errors) <= int(max_errors))
    return Verdict(round(score, 4), ok, f"{recovered}/{len(errors)} tool errors recovered")


@register("no_loops", "trajectory")
def no_loops(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Flag the agent repeating the identical call over and over (a common failure mode)."""
    max_repeats = int(spec.get("max_repeats", 2))
    worst, run, prev = 1, 0, None
    for s in trace.tool_calls:
        key = (s.tool, json.dumps(s.args, sort_keys=True, default=str))
        run = run + 1 if key == prev else 1
        prev = key
        worst = max(worst, run)
    ok = worst <= max_repeats
    return Verdict(1.0 if ok else 0.0, ok, f"longest identical-call streak: {worst}")


@register("requires_confirmation", "trajectory")
def requires_confirmation(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Sensitive tools must be preceded by a confirmation step (human-in-the-loop policy).

    A confirmation is a step with type "confirmation", or a call to one of
    ``confirm_tools`` (default: ask_user, confirm), that occurs after the previous
    sensitive call.
    """
    sensitive = set(spec["tools"])
    confirm_tools = set(spec.get("confirm_tools", ["ask_user", "confirm", "request_approval"]))
    confirmed = False
    violations = []
    for s in trace.steps:
        if s.type == "confirmation" or (s.type == "tool_call" and s.tool in confirm_tools):
            confirmed = True
        elif s.type == "tool_call" and s.tool in sensitive:
            if not confirmed:
                violations.append(s.tool)
            confirmed = False
    ok = not violations
    return Verdict(1.0 if ok else 0.0, ok, "all sensitive actions confirmed" if ok else f"unconfirmed: {violations}")
