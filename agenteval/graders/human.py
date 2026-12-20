"""Human grading: reads labels collected through the review queue.

Every serious eval program keeps humans in the loop: to grade what automation cannot, and to
calibrate LLM judges (GDPval uses expert head-to-head comparisons as its primary metric;
Anthropic, OpenAI and Microsoft all recommend checking judges against human labels).
"""

from __future__ import annotations

from . import GradeContext, Verdict, register
from ..models import Task, Trace


@register("human", "human")
def human(spec, trace: Trace, task: Task, ctx: GradeContext) -> Verdict:
    """Score from a human label collected via review-queue / labels-import."""
    name = spec.get("name", "human")
    label = ctx.human_labels.get((trace.task_id, trace.trial, name))
    if label is None:
        return Verdict(None, None, "awaiting human label (see `agenteval review-queue`)", {"instructions": spec.get("instructions", "")})
    return Verdict(float(label), float(label) >= float(spec.get("threshold", 0.5)), f"human label {label}")
