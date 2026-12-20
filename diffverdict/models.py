"""Core data structures shared by the parser, pillars, engine and reporters."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return ["info", "low", "medium", "high", "critical"].index(self.value)


class Decision(str, Enum):
    PASS = "pass"
    REVIEW = "review"   # mergeable only after a human signs off
    FAIL = "fail"


@dataclass
class Line:
    number: int          # line number in the new file (added/context) or old file (removed)
    text: str


@dataclass
class FileChange:
    path: str
    old_path: str | None = None
    status: str = "modified"          # added | deleted | modified | renamed
    added: list[Line] = field(default_factory=list)
    removed: list[Line] = field(default_factory=list)
    is_binary: bool = False
    hunks: list[str] = field(default_factory=list)   # raw hunk text with context (for the LLM reviewer)

    @property
    def additions(self) -> int:
        return len(self.added)

    @property
    def deletions(self) -> int:
        return len(self.removed)

    @property
    def churn(self) -> int:
        return self.additions + self.deletions


@dataclass
class PullRequest:
    files: list[FileChange]
    title: str = ""
    description: str = ""
    author: str = ""
    labels: list[str] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)   # e.g. agent-eval results

    @property
    def additions(self) -> int:
        return sum(f.additions for f in self.files)

    @property
    def deletions(self) -> int:
        return sum(f.deletions for f in self.files)


@dataclass
class Finding:
    pillar: str
    rule: str
    severity: Severity
    message: str
    file: str | None = None
    line: int | None = None
    blocking: bool = False
    evidence: str | None = None
    suggestion: str | None = None
    # v6: how sure the rule is. high = exact format / taint-confirmed, medium = pattern only,
    # low = heuristic. A low-confidence critical/blocking finding asks for a human instead of failing.
    confidence: str = "high"
    # v7.4: "enforce" counts toward the score and gates; "advisory" (rules.X = "comment") is shown to the
    # author but never changes the verdict
    mode: str = "enforce"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass
class PillarResult:
    name: str
    score: float
    weight: float
    findings: list[Finding] = field(default_factory=list)
    summary: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "score": round(self.score, 1),
            "weight": self.weight,
            "summary": self.summary,
            "metrics": self.metrics,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass
class ReviewReport:
    decision: Decision
    score: float
    threshold_pass: float
    threshold_review: float
    risk_level: str
    pillars: list[PillarResult]
    blockers: list[Finding]
    stats: dict[str, Any]
    reasons: list[str]
    engine_version: str

    @property
    def findings(self) -> list[Finding]:
        return [f for p in self.pillars for f in p.findings]

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine_version": self.engine_version,
            "decision": self.decision.value,
            "score": round(self.score, 1),
            "thresholds": {"pass": self.threshold_pass, "review": self.threshold_review},
            "risk_level": self.risk_level,
            "reasons": self.reasons,
            "blockers": [b.to_dict() for b in self.blockers],
            "stats": self.stats,
            "pillars": [p.to_dict() for p in self.pillars],
        }


def report_from_dict(d: dict[str, Any]) -> ReviewReport:
    """Rebuild a ReviewReport from its to_dict() form (e.g. a hosted API response), so every reporter
    (text, markdown, SARIF, ...) works on remote results the same way as on local ones."""
    def finding(x: dict[str, Any]) -> Finding:
        known = {k: x[k] for k in Finding.__dataclass_fields__ if k in x}
        known["severity"] = Severity(x.get("severity", "info"))
        return Finding(**known)

    pillars = [PillarResult(name=p["name"], score=float(p.get("score", 0)), weight=float(p.get("weight", 0)),
                            findings=[finding(f) for f in p.get("findings", [])], summary=p.get("summary", ""),
                            metrics=p.get("metrics", {})) for p in d.get("pillars", [])]
    th = d.get("thresholds", {})
    return ReviewReport(decision=Decision(d["decision"]), score=float(d.get("score", 0)),
                        threshold_pass=float(th.get("pass", 75)), threshold_review=float(th.get("review", 55)),
                        risk_level=d.get("risk_level", "low"), pillars=pillars,
                        blockers=[finding(b) for b in d.get("blockers", [])], stats=d.get("stats", {}),
                        reasons=list(d.get("reasons", [])), engine_version=d.get("engine_version", ""))
