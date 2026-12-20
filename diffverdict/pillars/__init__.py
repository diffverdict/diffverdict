"""Review pillars. Each pillar scores the PR 0-100 on one dimension."""
from .agent_eval import AgentEvalPillar
from .ai_hygiene import AIHygienePillar
from .base import Pillar
from .documentation import DocumentationPillar
from .llm_review import LLMReviewPillar
from .quality import QualityPillar
from .risk import RiskPillar
from .security import SecurityPillar
from .testing import TestingPillar

ALL_PILLARS: list[type[Pillar]] = [
    SecurityPillar, RiskPillar, QualityPillar, TestingPillar, DocumentationPillar, AIHygienePillar,
    AgentEvalPillar,
    LLMReviewPillar,   # last: it sees the other pillars' findings
]

__all__ = ["ALL_PILLARS", "Pillar"]
