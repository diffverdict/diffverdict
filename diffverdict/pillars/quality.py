"""Code-quality pillar: complexity, error handling, debug leftovers, suppressions, duplication."""
from __future__ import annotations

import re
from collections import Counter

from .. import context as ctx
from ..models import FileChange, PillarResult, PullRequest, Severity
from .base import Pillar

BRANCH = re.compile(r"^\s*(if|elif|else if|for|while|case|catch|except|switch)\b|\?\s.*\s:\s|&&|\|\|")
DEBUG_STMT = {
    "python": re.compile(r"^\s*(print\(|pprint\(|breakpoint\(\)|import pdb|pdb\.set_trace)"),
    "javascript": re.compile(r"^\s*(console\.(log|debug|trace)\(|debugger;?)"),
    "typescript": re.compile(r"^\s*(console\.(log|debug|trace)\(|debugger;?)"),
    "go": re.compile(r"^\s*fmt\.Print(ln|f)?\("),
}
BROAD_EXCEPT = re.compile(r"^\s*except\s*:|^\s*except\s+(Exception|BaseException)\s*(as\s+\w+)?\s*:|"
                          r"catch\s*\(\s*\w*\s*\)\s*\{\s*\}")
SWALLOW = re.compile(r"^\s*(pass|continue)\s*$")
SUPPRESS = re.compile(r"#\s*type:\s*ignore|#\s*noqa|#\s*pylint:\s*disable|eslint-disable|@ts-ignore|"
                      r"@ts-nocheck|@SuppressWarnings|//\s*nolint")
TODO = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")
COMMENTED_CODE = re.compile(r"^\s*(#|//)\s*(def |class |return |import |if .*:|for .*:|\w+\s*=\s*\w+\(|"
                            r"\w+\(.*\);?\s*$|const |let |var |function )")
FUNC_DEF = re.compile(r"^(\s*)(async\s+def|def|function|func|public|private|protected)\s+\w+|"
                      r"^(\s*)(const|let)\s+\w+\s*=\s*(async\s*)?\(.*\)\s*=>")
TS_ANY = re.compile(r":\s*any\b|as\s+any\b")


class QualityPillar(Pillar):
    name = "quality"
    title = "Code Quality"
    default_weight = 0.15

    def analyze(self, pr: PullRequest) -> PillarResult:
        c = self.config
        F = []
        max_line = c.get("max_line_length", 120)
        max_func = c.get("max_function_lines", 60)
        max_nest = c.get("max_nesting", 4)
        added_code_lines = 0
        moved = ctx.moved_lines(pr.files)

        for f in pr.files:
            lang = ctx.language(f.path)
            if not ctx.is_code(f.path) or f.is_binary:
                continue
            added_code_lines += f.additions
            long_lines = 0
            dbg_rx = DEBUG_STMT.get(lang)
            prev = ""
            for ln in f.added:
                t = ln.text
                if ctx.is_moved(t, moved):       # v6: moved code was reviewed when it was written
                    prev = t
                    continue
                if len(t) > max_line:
                    long_lines += 1
                if dbg_rx and dbg_rx.search(t) and not ctx.is_test(f.path):
                    F.append(self.finding("QUAL-DEBUG", Severity.LOW, "Debug statement left in code.",
                                          file=f.path, line=ln.number, evidence=t.strip()[:120],
                                          suggestion="Use the project logger or remove it."))
                if BROAD_EXCEPT.search(t):
                    F.append(self.finding("QUAL-BROAD-EXCEPT", Severity.MEDIUM,
                                          "Overly broad exception handler.", file=f.path, line=ln.number,
                                          evidence=t.strip()[:120],
                                          suggestion="Catch the specific exceptions you can handle."))
                if SWALLOW.search(t) and BROAD_EXCEPT.search(prev):
                    # v2: HIGH, a silent `except: pass` turns failures into silent data loss
                    F.append(self.finding("QUAL-SWALLOW", Severity.HIGH, "Exception silently swallowed.",
                                          file=f.path, line=ln.number,
                                          suggestion="Log or re-raise; silent failures are hard to debug."))
                if SUPPRESS.search(t):
                    F.append(self.finding("QUAL-SUPPRESS", Severity.LOW, "Linter/type-checker suppression added.",
                                          file=f.path, line=ln.number, evidence=t.strip()[:120]))
                if TODO.search(t):
                    F.append(self.finding("QUAL-TODO", Severity.LOW, "TODO/FIXME added.", file=f.path,
                                          line=ln.number, evidence=t.strip()[:120]))
                if COMMENTED_CODE.search(t):
                    F.append(self.finding("QUAL-COMMENTED-CODE", Severity.LOW, "Commented-out code.",
                                          file=f.path, line=ln.number, evidence=t.strip()[:120]))
                if lang == "typescript" and TS_ANY.search(t):
                    F.append(self.finding("QUAL-TS-ANY", Severity.LOW, "`any` type weakens type safety.",
                                          file=f.path, line=ln.number))
                prev = t
            if long_lines > 3:
                F.append(self.finding("QUAL-LONG-LINES", Severity.LOW,
                                      f"{long_lines} lines exceed {max_line} chars.", file=f.path))
            F.extend(self._structure(f, max_func, max_nest))

        F.extend(self._duplication(pr))
        summary = "Clean." if not F else f"{len(F)} quality finding(s) over {added_code_lines} added code lines."
        return self.result(F, summary, added_code_lines=added_code_lines)

    # -- structural metrics on contiguous added blocks ----------------------------------------
    def _structure(self, f: FileChange, max_func: int, max_nest: int):
        out = []
        lines = f.added
        # nesting: indentation depth relative to the shallowest added line
        indents = [len(l.text) - len(l.text.lstrip()) for l in lines if l.text.strip()]
        if indents:
            base = min(indents)
            unit = 4 if ctx.language(f.path) == "python" else 2
            deepest = max((i - base) // unit for i in indents)
            if deepest > max_nest + 1:
                out.append(self.finding("QUAL-NESTING", Severity.MEDIUM,
                                        f"Deeply nested code (≈{deepest} levels).", file=f.path,
                                        suggestion="Extract functions / use guard clauses."))
        # function length + branch count for functions fully inside the added lines
        starts = [i for i, l in enumerate(lines) if FUNC_DEF.search(l.text)]
        for k, s in enumerate(starts):
            end = starts[k + 1] if k + 1 < len(starts) else len(lines)
            body = lines[s:end]
            # stop at a gap in line numbers (function not contiguous in the diff)
            for j in range(1, len(body)):
                if body[j].number != body[j - 1].number + 1:
                    body = body[:j]
                    break
            n = sum(1 for l in body if l.text.strip())
            branches = sum(1 for l in body if BRANCH.search(l.text))
            name = body[0].text.strip()[:60]
            if n > max_func:
                out.append(self.finding("QUAL-LONG-FUNC", Severity.MEDIUM,
                                        f"Long function ({n} lines): `{name}`", file=f.path, line=body[0].number,
                                        suggestion="Split into smaller units with one responsibility."))
            if branches > 12:
                out.append(self.finding("QUAL-COMPLEXITY", Severity.MEDIUM,
                                        f"High cyclomatic complexity (~{branches + 1}): `{name}`",
                                        file=f.path, line=body[0].number))
        return out

    def _duplication(self, pr: PullRequest):
        counts: Counter[str] = Counter()
        for f in pr.files:
            if not ctx.is_code(f.path):
                continue
            for l in f.added:
                t = l.text.strip()
                if len(t) >= 30 and not t.startswith(("#", "//", "import ", "from ", "*")):
                    counts[t] += 1
        dups = [t for t, n in counts.items() if n >= 3]
        if len(dups) >= 3:
            return [self.finding("QUAL-DUPLICATION", Severity.MEDIUM,
                                 f"{len(dups)} non-trivial lines repeated 3+ times (copy-paste).",
                                 evidence=dups[0][:120], suggestion="Extract the shared logic.")]
        return []
