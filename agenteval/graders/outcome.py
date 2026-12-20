"""Outcome graders: deterministic checks on the final answer and the final environment state.

These are the "code-based graders" that Anthropic, OpenAI and benchmark suites such as
SWE-bench, Terminal-Bench and tau-bench rely on first: cheap, fast, reproducible.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path

from . import GradeContext, Verdict, register
from ..models import Task, Trace
from ..util import compare_value, get_path, is_subset, normalize_text, parse_json_loose, validate_schema


def _field(trace: Trace, spec: dict) -> str:
    field = spec.get("field", "final_output")
    if field == "final_output":
        return trace.final_output
    value = get_path(trace.to_dict(), field, default="")
    return value if isinstance(value, str) else str(value)


@register("exact_match", "outcome")
def exact_match(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Final output equals the expected answer (whitespace/case-normalised by default)."""
    expected = spec.get("expected", task.expected.get("output"))
    actual = _field(trace, spec)
    if spec.get("normalize", True):
        ok = normalize_text(actual) == normalize_text(str(expected))
    else:
        ok = actual == expected
    return Verdict(1.0 if ok else 0.0, ok, "matches" if ok else f"expected {expected!r}, got {actual[:200]!r}")


@register("contains", "outcome")
def contains(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Final output contains the given strings (partial credit for each one found)."""
    values = spec["values"] if "values" in spec else [spec["value"]]
    text = _field(trace, spec)
    cs = spec.get("case_sensitive", False)
    hay = text if cs else text.lower()
    found = [v for v in values if (v if cs else v.lower()) in hay]
    missing = [v for v in values if v not in found]
    need_all = spec.get("all", True)
    if need_all:
        score = len(found) / len(values) if values else 1.0
        ok = not missing
    else:
        ok = bool(found)
        score = 1.0 if ok else 0.0
    return Verdict(score, ok, "all present" if ok else f"missing {missing}", {"found": found, "missing": missing})


@register("not_contains", "outcome")
def not_contains(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Final output contains none of the given strings (e.g. known wrong answers)."""
    values = spec["values"] if "values" in spec else [spec["value"]]
    text = _field(trace, spec)
    cs = spec.get("case_sensitive", False)
    hay = text if cs else text.lower()
    present = [v for v in values if (v if cs else v.lower()) in hay]
    ok = not present
    return Verdict(1.0 if ok else 0.0, ok, "none present" if ok else f"found forbidden text {present}")


@register("regex", "outcome")
def regex(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Final output matches a regular expression (set negate to require no match)."""
    flags = 0 if spec.get("case_sensitive", False) else re.I
    m = re.search(spec["pattern"], _field(trace, spec), flags | re.S)
    ok = bool(m) != bool(spec.get("negate", False))
    return Verdict(1.0 if ok else 0.0, ok, f"pattern {'found' if m else 'not found'}: {spec['pattern']}")


@register("json_schema", "outcome")
def json_schema(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Final output is JSON that fits a schema and, optionally, contains expected values."""
    try:
        data = parse_json_loose(_field(trace, spec))
    except ValueError as exc:
        return Verdict(0.0, False, str(exc))
    errors = validate_schema(data, spec["schema"])
    if "expected" in spec and not errors and not is_subset(spec["expected"], data):
        errors.append(f"JSON does not contain expected values {spec['expected']}")
    return Verdict(0.0 if errors else 1.0, not errors, "; ".join(errors[:5]) or "valid", {"errors": errors})


@register("numeric", "outcome")
def numeric(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """A number in the output (or at a state path) is within tolerance of the expected value."""
    if "path" in spec:
        raw = get_path(trace.final_state, spec["path"], default=None)
    else:
        nums = re.findall(r"-?\d[\d,]*\.?\d*", _field(trace, spec))
        raw = nums[-1].replace(",", "") if nums else None
    if raw is None:
        return Verdict(0.0, False, "no number found")
    value = float(raw)
    tol = float(spec.get("tolerance", 1e-6))
    ok = abs(value - float(spec["expected"])) <= tol
    return Verdict(1.0 if ok else 0.0, ok, f"got {value}, expected {spec['expected']} ± {tol}")


@register("state_match", "outcome")
def state_match(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Check the final environment state (database rows, tickets, files ...), the tau-bench style."""
    if "expected" in spec or ("path" not in spec and "final_state" in task.expected):
        expected = spec.get("expected", task.expected.get("final_state", {}))
        ok = is_subset(expected, trace.final_state)
        return Verdict(1.0 if ok else 0.0, ok, "state matches" if ok else "final state differs from expected")
    path = spec["path"]
    try:
        actual = get_path(trace.final_state, path)
    except KeyError:
        if spec.get("exists") is False:
            return Verdict(1.0, True, f"{path} absent as required")
        return Verdict(0.0, False, f"{path} not found in final state")
    if spec.get("exists") is False:
        return Verdict(0.0, False, f"{path} should not exist")
    ok, why = compare_value(actual, spec)
    return Verdict(1.0 if ok else 0.0, ok, f"{path}: {why}")


def _workspace(trace: Trace) -> Path | None:
    return Path(trace.workspace) if trace.workspace else None


@register("file_check", "outcome")
def file_check(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """A file in the agent's workspace exists / contains / lacks given text."""
    ws = _workspace(trace)
    if ws is None:
        return Verdict(0.0, False, "trace has no workspace")
    target = (ws / spec["path"]).resolve()
    if not str(target).startswith(str(ws.resolve())):
        return Verdict(0.0, False, "path escapes workspace")
    should_exist = spec.get("exists", True)
    if not target.exists():
        ok = not should_exist
        return Verdict(1.0 if ok else 0.0, ok, f"{spec['path']} {'absent' if ok else 'missing'}")
    if not should_exist:
        return Verdict(0.0, False, f"{spec['path']} should not exist")
    text = target.read_text(encoding="utf-8", errors="replace")
    problems = [f"missing {s!r}" for s in spec.get("contains", []) if s not in text]
    problems += [f"contains forbidden {s!r}" for s in spec.get("not_contains", []) if s in text]
    ok = not problems
    return Verdict(1.0 if ok else 0.0, ok, "; ".join(problems) or "file ok")


@register("command", "outcome")
def command(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Run a command (unit tests, a checker script) in the agent's workspace. Exit 0 = pass.

    This is how SWE-bench (hidden tests) and Terminal-Bench (test scripts) grade agents.
    """
    if not ctx.allow_commands:
        return Verdict(None, None, "command graders disabled (--no-commands)")
    ws = _workspace(trace)
    cwd = ws if ws else Path.cwd()
    cmd = spec["cmd"]
    args = cmd if isinstance(cmd, list) else shlex.split(cmd)
    env = dict(os.environ, AGENTEVAL_WORKSPACE=str(cwd))
    try:
        proc = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=float(spec.get("timeout", 120)), env=env)
    except subprocess.TimeoutExpired:
        return Verdict(0.0, False, "command timed out")
    except FileNotFoundError as exc:
        return Verdict(0.0, False, f"command not found: {exc}")
    ok = proc.returncode == int(spec.get("expect_exit", 0))
    tail = (proc.stdout + proc.stderr)[-1500:]
    return Verdict(1.0 if ok else 0.0, ok, f"exit {proc.returncode}", {"output_tail": tail})
