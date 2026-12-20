"""Core data structures: tasks, traces and grading results."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Task:
    """One thing the agent was asked to do, plus how to judge it."""

    id: str
    request: str
    graders: list[dict[str, Any]]
    category: str = "general"
    description: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    expected: dict[str, Any] = field(default_factory=dict)
    pass_threshold: float = 0.8
    workspace_template: str | None = None  # dir copied into a fresh workspace per trial
    timeout_s: float = 300.0
    tags: list[str] = field(default_factory=list)
    source_path: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any], source_path: str | None = None) -> "Task":
        missing = [k for k in ("id", "request", "graders") if k not in data]
        if missing:
            raise ValueError(f"task {source_path or data.get('id', '?')} is missing {missing}")
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"task {data['id']}: unknown fields {sorted(unknown)}")
        task = cls(**data)
        task.source_path = source_path
        if task.workspace_template and source_path:
            tpl = Path(task.workspace_template)
            if not tpl.is_absolute():
                task.workspace_template = str((Path(source_path).parent / tpl).resolve())
        return task

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("source_path", None)
        return d


@dataclass
class Step:
    """One step of an agent trajectory."""

    type: str  # "tool_call" | "message" | "confirmation" | anything custom
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    error: str | None = None
    role: str | None = None
    content: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Step":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        base = {k: v for k, v in data.items() if k in known}
        extra = {k: v for k, v in data.items() if k not in known}
        step = cls(**base)
        step.meta.update(extra)
        if step.args is None:
            step.args = {}
        return step


@dataclass
class Trace:
    """What the agent actually did for one trial of one task."""

    task_id: str
    trial: int = 0
    agent: str = "unknown"
    final_output: str = ""
    steps: list[Step] = field(default_factory=list)
    final_state: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    workspace: str | None = None
    error: str | None = None  # harness-level failure (crash, timeout)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def tool_calls(self) -> list[Step]:
        return [s for s in self.steps if s.type == "tool_call"]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Trace":
        data = dict(data)
        steps = [Step.from_dict(s) for s in data.pop("steps", []) or []]
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        meta = data.pop("meta", {}) or {}
        meta.update({k: v for k, v in data.items() if k not in known})
        base = {k: v for k, v in data.items() if k in known}
        if "task_id" not in base:
            raise ValueError("trace is missing task_id")
        base["final_output"] = "" if base.get("final_output") is None else str(base["final_output"])
        return cls(steps=steps, meta=meta, **base)

    @classmethod
    def load(cls, path: str | Path) -> "Trace":
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GradeResult:
    """Outcome of one grader on one trace. score is in [0, 1]; None means skipped."""

    grader: str
    type: str
    score: float | None
    passed: bool | None
    reason: str = ""
    weight: float = 1.0
    required: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def skipped(self) -> bool:
        return self.score is None


@dataclass
class TrialResult:
    task_id: str
    trial: int
    category: str
    score: float
    passed: bool
    grades: list[GradeResult]
    usage: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    trace_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TrialResult":
        data = dict(data)
        data["grades"] = [GradeResult(**g) for g in data.get("grades", [])]
        return cls(**data)
