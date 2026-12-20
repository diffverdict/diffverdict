"""Grader registry.

A grader is a function ``fn(spec, trace, task, ctx) -> Verdict``. ``spec`` is the grader's
entry from the task file. Register new graders with ``@register("my_type")``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..models import GradeResult, Task, Trace


@dataclass
class Verdict:
    score: float | None  # 0..1, None = skipped (e.g. no judge available, no human label yet)
    passed: bool | None = None
    reason: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class GradeContext:
    """Run-wide settings passed to every grader."""

    judge: Any = None  # agenteval.graders.llm_judge.Judge or None
    human_labels: dict[tuple[str, int, str], float] = field(default_factory=dict)
    allow_commands: bool = True


GraderFn = Callable[[dict[str, Any], Trace, Task, GradeContext], Verdict]
REGISTRY: dict[str, tuple[GraderFn, str]] = {}

# family is used for reporting: outcome, trajectory, efficiency, safety, model, human
def register(name: str, family: str) -> Callable[[GraderFn], GraderFn]:
    def deco(fn: GraderFn) -> GraderFn:
        REGISTRY[name] = (fn, family)
        return fn

    return deco


def grader_family(type_name: str) -> str:
    return REGISTRY.get(type_name, (None, "custom"))[1]


def run_grader(spec: dict[str, Any], trace: Trace, task: Task, ctx: GradeContext) -> GradeResult:
    gtype = spec.get("type")
    name = spec.get("name") or gtype or "unnamed"
    weight = float(spec.get("weight", 1.0))
    required = bool(spec.get("required", False))
    if gtype not in REGISTRY:
        return GradeResult(name, str(gtype), 0.0, False, f"unknown grader type '{gtype}'", weight, required)
    fn, _family = REGISTRY[gtype]
    try:
        v = fn(spec, trace, task, ctx)
    except Exception as exc:  # a broken grader should fail loudly but not kill the run
        return GradeResult(name, gtype, 0.0, False, f"grader error: {type(exc).__name__}: {exc}", weight, required)
    passed = v.passed
    if passed is None and v.score is not None:
        passed = v.score >= float(spec.get("threshold", 1.0))
    return GradeResult(name, gtype, v.score, passed, v.reason, weight, required, v.details)


# import grader modules so they register themselves
from . import outcome, trajectory, efficiency, safety, llm_judge, human  # noqa: E402,F401
