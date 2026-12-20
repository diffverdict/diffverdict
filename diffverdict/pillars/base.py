"""Pillar base class and the shared scoring function."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..models import Finding, PillarResult, PullRequest, Severity

DEFAULT_PENALTIES = {
    Severity.INFO: 0.0,
    Severity.LOW: 3.0,
    Severity.MEDIUM: 8.0,
    Severity.HIGH: 20.0,
    Severity.CRITICAL: 45.0,
}

# v2: repeated hits of the same rule have diminishing returns. The first hit costs the full
# penalty, each further hit half of the previous one, so 20 TODOs can't sink a pillar on their
# own while one critical still dominates.
REPEAT_DECAY = 0.5
# v6: heuristic findings cost less than confirmed ones
CONFIDENCE_WEIGHT = {"high": 1.0, "medium": 0.7, "low": 0.4}


def score_findings(findings: list[Finding], penalties: dict[Severity, float] | None = None) -> float:
    penalties = penalties or DEFAULT_PENALTIES
    by_rule: dict[tuple[str, Severity], int] = defaultdict(int)
    total = 0.0
    for f in sorted(findings, key=lambda f: -f.severity.rank):
        k = (f.rule, f.severity)
        total += penalties[f.severity] * (REPEAT_DECAY ** by_rule[k]) * CONFIDENCE_WEIGHT.get(f.confidence, 1.0)
        by_rule[k] += 1
    return max(0.0, 100.0 - total)


class Pillar:
    name: str = "pillar"
    title: str = "Pillar"
    default_weight: float = 0.1

    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config or {}

    def analyze(self, pr: PullRequest) -> PillarResult:  # pragma: no cover - interface
        raise NotImplementedError

    def finding(self, rule: str, severity: Severity, message: str, **kw: Any) -> Finding:
        return Finding(pillar=self.name, rule=rule, severity=severity, message=message, **kw)

    def result(self, findings: list[Finding], summary: str = "", **metrics: Any) -> PillarResult:
        return PillarResult(
            name=self.name,
            score=score_findings(findings),
            weight=float(self.config.get("weight", self.default_weight)),
            findings=findings,
            summary=summary,
            metrics=metrics,
        )
