"""AI-hygiene pillar: signals typical of unreviewed, AI-generated ("vibe-coded") changes.

None of these mean "AI wrote it" on their own; they flag code that was likely pasted without the
author reading it: chat transcripts in source, stubs presented as finished work, placeholder
config, narrating comments and imports nobody uses.
"""
from __future__ import annotations

import re

from .. import context as ctx
from ..models import PillarResult, PullRequest, Severity
from .base import Pillar

CHAT_LEAK = re.compile(r"(?i)(as an ai\b|as a language model|here('s| is) the (updated|corrected|full|complete|"
                       r"revised) (code|version|implementation)|i hope this helps|certainly!|let me know if you"
                       r"|feel free to (adjust|modify)|^\s*```)")
STUB = re.compile(r"(?i)raise\s+NotImplementedError|throw\s+new\s+Error\(\s*['\"]not implemented|"
                  r"\b(your|insert|add)\s+(code|logic|implementation)\s+here\b|\bimplement (this|me)\b|"
                  r"^\s*pass\s*#\s*(todo|implement)|\bplaceholder\b|lorem ipsum|"
                  r"\b(dummy|fake|mock)\s+(implementation|data|response)\b")
PLACEHOLDER_CFG = re.compile(r"(?i)(your[-_]?(api[-_]?)?(key|token|secret|password)[-_]?here|YOUR_[A-Z_]*KEY|"
                             r"<your[-_ ]\w+>|changeme|replace[-_ ]me|xxx+[-_]?key)")
NARRATING = re.compile(r"(?i)^\s*(#|//)\s*(this (function|method|line|code)|we (now|then)|now we|"
                       r"(increment|decrement|initiali[sz]e|loop (through|over)|iterate (through|over)|"
                       r"return (the|a)|define (a|the)|create (a|the)|call (the|a)|import (the|necessary)|"
                       r"set (the|a)|check if|get (the|a))\b)")
PY_IMPORT = re.compile(r"^\s*(?:from\s+[\w.]+\s+)?import\s+(.+)$")


class AIHygienePillar(Pillar):
    name = "ai_hygiene"
    title = "AI Hygiene"
    default_weight = 0.10

    def analyze(self, pr: PullRequest) -> PillarResult:
        F = []
        comment_lines = code_lines = 0
        narrating = 0
        moved = ctx.moved_lines(pr.files)
        for f in pr.files:
            if not (ctx.is_code(f.path) or f.path.endswith((".yml", ".yaml", ".json", ".toml", ".env"))):
                continue
            is_test = ctx.is_test(f.path)
            for l in f.added:
                t = l.text
                if ctx.is_moved(t, moved):
                    continue
                leak = CHAT_LEAK.search(t)
                # v7.5: a markdown fence inside a YAML/JSON value (cloudposse's README.yaml, issue templates) is
                # documentation, not a pasted chat; in code files it still is
                if leak and leak.group(0).strip() == "```" and not ctx.is_code(f.path):
                    leak = None
                if leak:
                    F.append(self.finding("AI-CHAT-LEAK", Severity.HIGH,
                                          "Chat-assistant text pasted into source.", file=f.path,
                                          line=l.number, evidence=t.strip()[:120], blocking=True,
                                          suggestion="Remove the transcript and re-review the surrounding code."))
                if not is_test and STUB.search(t):
                    F.append(self.finding("AI-STUB", Severity.MEDIUM, "Stub / placeholder implementation.",
                                          file=f.path, line=l.number, evidence=t.strip()[:120],
                                          suggestion="Finish the implementation or hide it behind a flag."))
                if not is_test and PLACEHOLDER_CFG.search(t):
                    F.append(self.finding("AI-PLACEHOLDER-CONFIG", Severity.MEDIUM,
                                          "Placeholder credential/config value.", file=f.path,
                                          line=l.number, evidence=t.strip()[:120]))
                s = t.strip()
                if not s:
                    continue
                if s.startswith(("#", "//", "/*", "*")):
                    comment_lines += 1
                    if NARRATING.search(t):
                        narrating += 1
                else:
                    code_lines += 1
            if ctx.language(f.path) == "python" and f.status == "added":
                F.extend(self._unused_imports(f))

        if narrating >= 3:
            F.append(self.finding("AI-NARRATING-COMMENTS", Severity.LOW,
                                  f"{narrating} comments narrate what the code does rather than why."))
        ratio = comment_lines / code_lines if code_lines else 0
        if code_lines >= 20 and ratio > 0.6:
            F.append(self.finding("AI-OVER-COMMENTED", Severity.LOW,
                                  f"Comment density {ratio:.0%} of code lines; typical of generated code."))

        summary = "No AI-hygiene concerns." if not F else f"{len(F)} AI-hygiene signal(s)."
        return self.result(F, summary, comment_ratio=round(ratio, 2), narrating_comments=narrating)

    def _unused_imports(self, f):
        names: dict[str, int] = {}
        body = []
        for l in f.added:
            m = PY_IMPORT.match(l.text)
            if m and not l.text.startswith((" ", "\t")):
                for part in m.group(1).split(","):
                    part = part.strip().strip("()")
                    if not part or part == "*":
                        continue
                    alias = part.split(" as ")[-1].strip().split(".")[0]
                    names[alias] = l.number
            else:
                body.append(l.text)
        text = "\n".join(body)
        out = []
        for name, line in names.items():
            if not re.search(rf"\b{re.escape(name)}\b", text):
                out.append(self.finding("AI-UNUSED-IMPORT", Severity.LOW, f"Unused import `{name}`.",
                                        file=f.path, line=line))
        return out
