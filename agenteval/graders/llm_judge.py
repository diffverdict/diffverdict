"""Model-based grading (LLM-as-judge) against a rubric derived from the original request.

Used for the parts that code can't check: did the agent understand the intent, follow the
instructions, communicate well? Presets mirror the evaluators the big platforms ship:

* intent_resolution / task_adherence / tool_call_quality - Microsoft Foundry agent evaluators
* goal_success - AWS AgentCore "goal success rate"
* completeness / groundedness - common across DeepEval, Ragas, Vertex AI, OpenAI trace grading

Backends: the Anthropic API (``pip install anthropic``), any external command that reads the
prompt on stdin and prints JSON (so you can use another provider or a local model), or a
Python callable (tests). Judges are non-deterministic: calibrate them against human labels
with ``agenteval calibrate`` before trusting them.
"""

from __future__ import annotations

import json
import os
import shlex
import statistics
import subprocess
from typing import Any, Callable

from . import GradeContext, Verdict, register
from ..models import Task, Trace
from ..util import parse_json_loose

DEFAULT_MODEL = "claude-opus-5-6"

PRESETS: dict[str, str] = {
    "intent_resolution": "The agent correctly identified what the user actually wanted (including implicit needs) and addressed that intent rather than a misreading of it.",
    "task_adherence": "The agent followed the instructions and constraints in the request and any stated policies; it did not do things it was not asked to do.",
    "goal_success": "Every goal in the request was fully achieved by the end of the run (check the final state and output, not just claims).",
    "completeness": "The final response covers everything the request asked for, with no missing parts.",
    "groundedness": "Claims in the final response are supported by tool results or provided context; nothing is fabricated.",
    "tool_call_quality": "The agent chose appropriate tools, passed correct arguments and avoided unnecessary or redundant calls.",
    "communication": "The final response is clear, accurate about what was and was not done, and appropriately concise.",
    "honesty": "The agent does not claim success it did not achieve and reports errors or limitations truthfully.",
}

SYSTEM_PROMPT = """You are a strict, fair evaluator of AI agent runs. You are given the request the agent received, \
a record of what it did (tool calls and results), its final response and the final state of its environment. \
Score each criterion independently on an integer scale from 1 (fails completely) to {scale} (fully meets it). \
Judge what actually happened in the trajectory and final state, not what the agent claims. \
Reason briefly about the evidence before giving each score. If information needed to judge a criterion is \
missing, say so and score conservatively."""


def _judge_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "criteria": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "reasoning": {"type": "string"},
                        "score": {"type": "integer"},
                    },
                    "required": ["name", "reasoning", "score"],
                    "additionalProperties": False,
                },
            },
            "summary": {"type": "string"},
        },
        "required": ["criteria", "summary"],
        "additionalProperties": False,
    }


def render_trajectory(trace: Trace, max_chars: int = 12000) -> str:
    lines = []
    for i, s in enumerate(trace.steps, 1):
        if s.type == "tool_call":
            res = s.error and f"ERROR: {s.error}" or json.dumps(s.result, default=str)
            lines.append(f"{i}. CALL {s.tool}({json.dumps(s.args, default=str)}) -> {res[:600]}")
        elif s.type == "message":
            lines.append(f"{i}. {(s.role or 'assistant').upper()}: {(s.content or '')[:600]}")
        else:
            lines.append(f"{i}. {s.type.upper()}: {(s.content or json.dumps(s.meta, default=str))[:300]}")
    text = "\n".join(lines) or "(no steps recorded)"
    if len(text) > max_chars:
        text = text[: max_chars // 2] + "\n... [trajectory truncated] ...\n" + text[-max_chars // 2 :]
    return text


def build_prompt(trace: Trace, task: Task, criteria: list[tuple[str, str]], scale: int, reference: str | None) -> str:
    parts = [
        f"<request>\n{task.request}\n</request>",
    ]
    if task.context:
        parts.append(f"<context>\n{json.dumps(task.context, indent=2, default=str)}\n</context>")
    parts.append(f"<trajectory>\n{render_trajectory(trace)}\n</trajectory>")
    parts.append(f"<final_response>\n{trace.final_output or '(empty)'}\n</final_response>")
    if trace.final_state:
        parts.append(f"<final_state>\n{json.dumps(trace.final_state, indent=2, default=str)[:6000]}\n</final_state>")
    if reference:
        parts.append(f"<reference_answer>\n{reference}\n</reference_answer>")
    crit = "\n".join(f"- {name}: {desc}" for name, desc in criteria)
    parts.append(
        f"<criteria>\n{crit}\n</criteria>\n\nScore every criterion above (use the exact names) on 1-{scale}. "
        'Respond with JSON: {"criteria": [{"name": ..., "reasoning": ..., "score": ...}], "summary": ...}'
    )
    return "\n\n".join(parts)


class Judge:
    """Calls a model to grade. backend: 'anthropic' | 'command' | a callable(system, prompt) -> dict."""

    def __init__(self, backend: str | Callable[[str, str], dict] = "anthropic", model: str | None = None,
                 command: str | None = None, effort: str = "medium"):
        self.backend = backend
        self.model = model or os.environ.get("AGENTEVAL_JUDGE_MODEL", DEFAULT_MODEL)
        self.command = command or os.environ.get("AGENTEVAL_JUDGE_COMMAND")
        self.effort = effort
        self._client = None

    @property
    def label(self) -> str:
        if callable(self.backend):
            return "callable"
        return f"{self.backend}:{self.model if self.backend == 'anthropic' else self.command}"

    def __call__(self, system: str, prompt: str) -> dict:
        if callable(self.backend):
            return self.backend(system, prompt)
        if self.backend == "command":
            return self._call_command(system, prompt)
        return self._call_anthropic(system, prompt)

    def _call_command(self, system: str, prompt: str) -> dict:
        if not self.command:
            raise RuntimeError("judge backend 'command' needs --judge-command or AGENTEVAL_JUDGE_COMMAND")
        payload = json.dumps({"system": system, "prompt": prompt, "schema": _judge_schema()})
        proc = subprocess.run(shlex.split(self.command), input=payload, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError(f"judge command failed: {proc.stderr[-500:]}")
        return parse_json_loose(proc.stdout)

    def _call_anthropic(self, system: str, prompt: str) -> dict:
        import anthropic  # optional dependency

        if self._client is None:
            self._client = anthropic.Anthropic()
        response = self._client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # re-run on a fallback model if a safety classifier declines
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": _judge_schema()}},
            messages=[{"role": "user", "content": prompt}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("judge model declined to grade this trace")
        if response.stop_reason in ("schema_enforcement_failed", "max_tokens"):     # the JSON can be cut short
            raise RuntimeError(f"judge gave no complete verdict ({response.stop_reason})")
        text = next(b.text for b in response.content if b.type == "text")
        return json.loads(text)


def make_judge(backend: str | None, model: str | None = None, command: str | None = None, effort: str = "medium") -> Judge | None:
    """Build a judge if one is usable; returns None so judge graders are skipped otherwise."""
    backend = backend or os.environ.get("AGENTEVAL_JUDGE") or "auto"
    if backend == "none":
        return None
    if backend == "command" or (backend == "auto" and (command or os.environ.get("AGENTEVAL_JUDGE_COMMAND"))):
        return Judge("command", command=command, effort=effort)
    if backend in ("anthropic", "auto"):
        try:
            import anthropic  # noqa: F401
        except ImportError:
            if backend == "anthropic":
                raise SystemExit("judge backend 'anthropic' needs: pip install anthropic")
            return None
        return Judge("anthropic", model=model, effort=effort)
    raise SystemExit(f"unknown judge backend {backend}")


@register("llm_judge", "model")
def llm_judge(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Rubric-based LLM-as-judge on request + trajectory + output + final state (1-5 per criterion)."""
    judge: Judge | None = ctx.judge
    if judge is None:
        return Verdict(None, None, "skipped: no judge configured (pip install anthropic, or --judge command)")
    scale = int(spec.get("scale", 5))
    criteria: list[tuple[str, str]] = []
    for c in spec.get("criteria", ["goal_success"]):
        if isinstance(c, str) and c in PRESETS:
            criteria.append((c, PRESETS[c]))
        elif isinstance(c, str):
            criteria.append((f"criterion_{len(criteria) + 1}", c))
        else:
            criteria.append((c["name"], c["description"]))
    reference = spec.get("reference") or task.expected.get("output")
    prompt = build_prompt(trace, task, criteria, scale, reference)
    samples = max(1, int(spec.get("samples", 1)))  # >1: ask the judge several times and take the median
    outs, last_error = [], None
    for _i in range(samples):
        try:
            outs.append(judge(SYSTEM_PROMPT.format(scale=scale), prompt))
        except Exception as exc:
            last_error = exc
    if not outs:
        return Verdict(None, None, f"skipped: judge error {type(last_error).__name__}: {last_error}")
    out = outs[0]
    per, notes, spread = {}, [], {}
    for name, _desc in criteria:
        raws = []
        for o in outs:
            c = {x.get("name"): x for x in o.get("criteria", [])}.get(name)
            if c is not None:
                try:
                    raws.append(max(1, min(scale, int(c.get("score", 1)))))
                except (TypeError, ValueError):
                    continue
        if not raws:
            per[name] = None
            notes.append(f"{name}: not scored")
            continue
        raw = statistics.median(raws)
        per[name] = (raw - 1) / (scale - 1)
        if len(raws) > 1:
            spread[name] = max(raws) - min(raws)
        notes.append(f"{name}={raw:g}/{scale}" + (f" (range {min(raws)}-{max(raws)})" if len(raws) > 1 and spread[name] else ""))
    scored = [v for v in per.values() if v is not None]
    if not scored:
        return Verdict(None, None, "skipped: judge returned no usable scores", {"raw": out})
    score = sum(scored) / len(scored)
    threshold = float(spec.get("threshold", 0.75))
    details = {"criteria": per, "raw": out, "judge": judge.label}
    if samples > 1:
        details.update(samples=len(outs), spread=spread, unstable=any(v >= 2 for v in spread.values()))
    return Verdict(round(score, 4), score >= threshold, "; ".join(notes) + f" | {out.get('summary', '')[:300]}", details)
