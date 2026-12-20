"""Documentation & intent pillar: can a reviewer (or future maintainer) understand the change?"""
from __future__ import annotations

import re

from .. import context as ctx
from ..models import PillarResult, PullRequest, Severity
from .base import Pillar

GENERIC_TITLES = {"fix", "fixes", "update", "updates", "changes", "wip", "misc", "stuff", "test",
                  "tmp", "minor", "cleanup", "refactor", "patch", "edit"}
WHY = re.compile(r"(?i)\b(because|so that|in order to|fix(es|ed)?\s*#?\d+|closes?\s*#?\d+|resolves?\s*#?\d+|"
                 r"motivation|why|problem|context|root cause|[A-Z]{2,}-\d+)\b")
PY_PUBLIC_DEF = re.compile(r"^(\s*)(async\s+)?def\s+([a-zA-Z]\w*)\s*\(|^(\s*)class\s+([A-Z]\w*)")
JS_EXPORT = re.compile(r"^\s*export\s+(default\s+)?(async\s+)?(function|class)\s+\w+")


class DocumentationPillar(Pillar):
    name = "documentation"
    title = "Documentation & Intent"
    default_weight = 0.05

    def analyze(self, pr: PullRequest) -> PillarResult:
        F = []
        title = pr.title.strip()
        words = re.sub(r"^\w+(\(.*?\))?!?:\s*", "", title).lower().split()
        if not title:
            F.append(self.finding("DOC-NO-TITLE", Severity.MEDIUM, "PR has no title."))
        elif re.search(r"(?i)\b(wip|draft|do not merge|dnm)\b", title):
            F.append(self.finding("DOC-WIP", Severity.HIGH, "Title marks the PR as work-in-progress.",
                                  blocking=True))
        elif len(words) <= 1 and (not words or words[0] in GENERIC_TITLES):
            F.append(self.finding("DOC-VAGUE-TITLE", Severity.LOW, f"Vague title: “{title}”."))

        desc = pr.description.strip()
        if not desc:
            F.append(self.finding("DOC-NO-DESC", Severity.MEDIUM, "PR has no description."))
        elif len(desc) < 50:
            F.append(self.finding("DOC-SHORT-DESC", Severity.LOW, "PR description is very short."))
        if desc and not WHY.search(desc):
            F.append(self.finding("DOC-NO-WHY", Severity.LOW,
                                  "Description doesn't explain *why* (no motivation or linked issue)."))

        undocumented = 0
        for f in pr.files:
            if ctx.is_test(f.path) or ctx.is_generated(f.path):
                continue
            lang = ctx.language(f.path)
            lines = f.added
            for i, l in enumerate(lines):
                if lang == "python":
                    m = PY_PUBLIC_DEF.match(l.text)
                    if not m:
                        continue
                    # the signature may span lines: find the line that closes it with ':'
                    end = next((k for k in range(i, min(i + 8, len(lines)))
                                if lines[k].text.split("#")[0].rstrip().endswith(":")), i)
                    nxt = next((x.text.strip() for x in lines[end + 1:end + 3] if x.text.strip()), "")
                    if not nxt.startswith(('"""', "'''", 'r"""')):
                        undocumented += 1
                elif lang in {"javascript", "typescript"} and JS_EXPORT.match(l.text):
                    prev = lines[i - 1].text.strip() if i else ""
                    if not prev.endswith("*/"):
                        undocumented += 1
        for _ in range(undocumented):
            F.append(self.finding("DOC-MISSING-DOCSTRING", Severity.LOW,
                                  "Public function/class added without a docstring."))

        summary = "Well described." if not F else f"{len(F)} documentation finding(s)."
        return self.result(F, summary, undocumented_public_symbols=undocumented,
                           description_chars=len(desc))
