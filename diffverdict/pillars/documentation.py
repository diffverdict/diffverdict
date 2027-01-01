"""Documentation & intent pillar: can a reviewer (or future maintainer) understand the change?"""
from __future__ import annotations

import re

from .. import claims, langs
from .. import context as ctx
from ..langs.javascript import undocumented_exports
from ..models import PillarResult, PullRequest, Severity
from .base import Pillar

GENERIC_TITLES = {"fix", "fixes", "update", "updates", "changes", "wip", "misc", "stuff", "test",
                  "tmp", "minor", "cleanup", "refactor", "patch", "edit"}
WHY = re.compile(r"(?i)\b(because|so that|in order to|fix(es|ed)?\s*#?\d+|closes?\s*#?\d+|resolves?\s*#?\d+|"
                 r"motivation|why|problem|context|root cause|[A-Z]{2,}-\d+)\b")
# v7.6: "draft" is also an ordinary word ("fade the draft", "draft v7.1.0 notes"): four merged PRs in the top-200
# replay were failed for it. It marks work in progress as a prefix (after any ticket tag or `feat:`), in brackets,
# in capitals at the start, or after a final dash.
WIP_TITLE = re.compile(
    # v7.10: as a prefix, in brackets, in capitals or at the end. "close abandoned wip prs" and a workflow that handles the
    # "do not merge" label are about such pull requests
    r"(?i:^\W*(?:\[[^\]]*\]\s*|[A-Z][A-Z0-9]+-\d+:?\s+|\w+(?:\([^)]*\))?!?:\s*)*(?:wip|do not merge|dnm)\b"
    r"(?!\s+(?:prs?|pull\s+requests?|labels?|limits?)\b))"
    r"|(?i:[\[(]\s*(?:wip|do not merge|dnm)\b)|\b(?:WIP|DNM|DO NOT MERGE)\b"
    r"|(?i:(?<=[\s:,;\u2013\u2014-])(?:wip|do not merge|dnm)(?:\s+(?:it|this|yet))?[\s.!]*$)"
    r"|^\W*(?:\[[^\]]*\]\s*|[A-Z][A-Z0-9]+-\d+:?\s+)*(?i:(?:\w+(?:\([^)]*\))?!?:\s*)?draft\s*"
    r"(?:[:|\])]|[-\u2013\u2014]\s|$|(?:pr|pull request)\b))"
    r"|^\W*DRAFT\b|(?i:\[\s*draft\b|\(\s*draft\s*[),/;])|(?i:\s[-\u2013\u2014]\s*draft\s*(?:$|,))")
CLAIMS = {"DOC-CLAIM-TESTS": "that tests were added", "DOC-CLAIM-CHANGELOG": "that the changelog was updated",
          "DOC-CLAIM-DOCS-ONLY": "that only documentation or comments change"}
PY_PUBLIC_DEF = re.compile(r"^(\s*)(async\s+)?def\s+([a-zA-Z]\w*)\s*\(|^(\s*)class\s+([A-Z]\w*)")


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
        elif WIP_TITLE.search(title):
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
            # v7.6: info, not low. It fired on 47% of recent PRs and was not linked to reviewers asking for docs or
            # to later trouble (benchmark/REPORT.md, "Do the small pillars carry signal?")
            F.append(self.finding("DOC-NO-WHY", Severity.INFO,
                                  "Description doesn't explain *why* (no motivation or linked issue)."))

        for rule, sentence, shown in claims.contradicted(pr):       # v7.8, decision 0022
            F.append(self.finding(rule, Severity.LOW, f"The text says {CLAIMS[rule]}, but {shown}.", evidence=sentence[:200]))
        for what, path in claims.unmentioned(pr):
            F.append(self.finding("DOC-UNMENTIONED", Severity.INFO, f"The description doesn't mention {what}.", file=path))

        undocumented = []       # (file, line)
        for f in pr.files:
            if ctx.is_test(f.path) or ctx.is_generated(f.path):
                continue
            lang = ctx.language(f.path)
            if lang in {"javascript", "typescript"}:
                # v7.6: only where the file documents its other exports. Asked of every export, this was the
                # most common finding on JS/TS pull requests (3,226 on the replay), mostly React components.
                undocumented += [(f.path, l) for l in undocumented_exports(f, lang)]
                continue
            lines = f.added
            for i, l in enumerate(lines):
                m = PY_PUBLIC_DEF.match(l.text) if lang == "python" else None
                if not m:
                    continue
                # the signature may span lines: find the line that closes it with ':'
                end = next((k for k in range(i, min(i + 8, len(lines)))
                            if lines[k].text.split("#")[0].rstrip().endswith(":")), i)
                nxt = next((x.text.strip() for x in lines[end + 1:end + 3] if x.text.strip()), "")
                if not nxt.startswith(('"""', "'''", 'r"""')):
                    undocumented.append((f.path, l))
        for path, l in undocumented:
            F.append(self.finding("DOC-MISSING-DOCSTRING", Severity.LOW,
                                  "Public function/class added without a docstring.", file=path, line=l.number))

        F.extend(langs.findings(self, pr))
        summary = "Well described." if not F else f"{len(F)} documentation finding(s)."
        return self.result(F, summary, undocumented_public_symbols=len(undocumented),
                           description_chars=len(desc))
