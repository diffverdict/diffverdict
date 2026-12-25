"""Language packs: rules that only make sense for one language, grouped by language instead of by pillar.

A pack is a module with a `RULES` list. Every rule names the pillar it scores under, so `quality`, `testing`,
`risk` and `documentation` each pick up their part through `findings()`, and all the existing machinery (rule
modes, waivers, scoring decay, reporters) applies unchanged.

A rule is a regex over one added line, or a `check` function when it has to see the lines around the change.
Both read code with comments removed, and regexes read it with string contents blanked as well, so text never
matches. Lines that only moved are skipped: they were reviewed when they were written.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import cached_property

from .. import context as ctx
from ..models import FileChange, Finding, PullRequest, Severity

_STRING = re.compile(r'"(?:\\.|[^"\\])*"' r"|'(?:\\.|[^'\\])*'" r"|`(?:\\.|[^`\\])*`")


def blank_strings(text: str) -> str:
    """Quoted literals keep their quotes and length but lose their content: `f("a(b")` -> `f("   ")`."""
    return _STRING.sub(lambda m: m.group(0)[0] + " " * (len(m.group(0)) - 2) + m.group(0)[-1], text)


@dataclass(frozen=True)
class CodeLine:
    kind: str            # "+" added, "-" removed, " " unchanged context
    number: int          # new-file number for + and context, old-file number for -
    text: str            # comments removed, strings kept
    raw: str             # as written
    moved: bool = False

    @property
    def bare(self) -> str:
        """The code with string contents blanked."""
        return blank_strings(self.text)


@dataclass
class FileView:
    """One changed file as a rule sees it."""
    file: FileChange
    lang: str
    is_test: bool
    pr: PullRequest
    moved_text: set[str] = field(default_factory=set)
    config: dict = field(default_factory=dict)     # the pillar's section of diffverdict.toml

    @cached_property
    def hunks(self) -> list[list[CodeLine]]:
        """Each hunk in diff order, with its context lines. Without raw hunks (a diff built by hand),
        the added lines form one hunk."""
        if not self.file.hunks:
            code = ctx.code_only([l.text for l in self.file.added], self.lang)
            return [[self._line("+", l.number, c, l.text) for l, c in zip(self.file.added, code)]]
        return [self._hunk(h) for h in self.file.hunks]

    def _line(self, kind: str, number: int, code: str, raw: str) -> CodeLine:
        return CodeLine(kind, number, code, raw, kind == "+" and ctx.is_moved(raw, self.moved_text))

    def _hunk(self, raw: str) -> list[CodeLine]:
        lines = raw.split("\n")
        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[0])
        old, new = (int(m.group(1)), int(m.group(3))) if m else (1, 1)
        rows: list[tuple[str, int, str]] = []
        for t in lines[1:] if m else lines:
            if t.startswith("\\"):
                continue
            kind = t[0] if t[:1] in ("+", "-") else " "
            rows.append((kind, old if kind == "-" else new, t[1:]))
            old += kind != "+"
            new += kind != "-"
        rows += self._cut_off(old, new, m)
        # comments are masked per side, so a removed `/*` cannot hide the new code after it
        code: dict[int, str] = {}
        for skip in ("+", "-"):
            side = [i for i, r in enumerate(rows) if r[0] != skip]
            code.update(zip(side, ctx.code_only([rows[i][2] for i in side], self.lang)))
        return [self._line(k, n, code[i], t) for i, (k, n, t) in enumerate(rows)]

    def _cut_off(self, old: int, new: int, header: re.Match | None) -> list[tuple[str, int, str]]:
        """The changed lines past the point where the parser stops keeping raw hunk text (`MAX_HUNK`). Their
        context is gone, so an empty context line stands for each gap."""
        if not header:
            return []
        out: list[tuple[str, int, str]] = []
        for kind, lines, first, size in (("-", self.file.removed, old, header.group(2)),
                                         ("+", self.file.added, new, header.group(4))):
            start = int(header.group(1 if kind == "-" else 3))
            expected = first
            for l in lines:
                if first <= l.number < start + int(size or 1):
                    if l.number != expected:
                        out.append((" ", l.number - 1, ""))
                    out.append((kind, l.number, l.text))
                    expected = l.number + 1
        return out

    @cached_property
    def new_hunks(self) -> list[list[CodeLine]]:
        """The hunks as the file reads after the change (added and context lines)."""
        return [[l for l in h if l.kind != "-"] for h in self.hunks]

    @cached_property
    def added(self) -> list[CodeLine]:
        """New lines: added, not moved from elsewhere in the PR."""
        return [l for h in self.hunks for l in h if l.kind == "+" and not l.moved]

    @cached_property
    def removed(self) -> list[CodeLine]:
        return [l for h in self.hunks for l in h if l.kind == "-"]


@dataclass(frozen=True)
class Hit:
    line: CodeLine | None = None
    message: str = ""                      # replaces the rule's message
    severity: Severity | None = None       # replaces the rule's severity


@dataclass(frozen=True)
class LangRule:
    id: str
    pillar: str                            # quality | testing | risk | documentation | ai_hygiene
    langs: frozenset[str]
    severity: Severity
    message: str
    suggestion: str = ""
    pattern: re.Pattern | None = None                               # searched in `CodeLine.bare`
    check: Callable[[FileView], Iterator[Hit]] | None = None
    where: str = "code"                    # code: production files; tests: test files; any: both
    confidence: str = "high"
    limit: int = 10                        # findings per file: past that they say nothing new

    def hits(self, view: FileView) -> Iterator[Hit]:
        if self.check:
            yield from self.check(view)
        elif self.pattern:
            for l in view.added:
                if self.pattern.search(l.bare):
                    yield Hit(l)


def _rules() -> list[LangRule]:
    from . import api, compat, csharp, go, java, javascript, migrations, python, stubs
    return [*api.RULES, *compat.RULES, *csharp.RULES, *go.RULES, *java.RULES, *javascript.RULES,
            *migrations.RULES, *python.RULES, *stubs.RULES]


def likely_defects(found: list[Finding]) -> list[Finding]:
    """The language-pack findings that say "this is probably a bug" (medium), leaving out what only describes the
    change, such as its size, its nesting or a dropped route."""
    ids = {r.id for r in _rules() if r.pillar in ("quality", "testing") and r.confidence != "low"}
    return [f for f in found if f.rule in ids and f.severity == Severity.MEDIUM]


def findings(pillar, pr: PullRequest) -> list[Finding]:
    """The language-pack findings that belong to `pillar` (a Pillar instance)."""
    rules = [r for r in _rules() if r.pillar == pillar.name]
    out: list[Finding] = []
    moved: set[str] | None = None
    for f in pr.files:
        lang = ctx.language(f.path)
        mine = [r for r in rules if lang in r.langs]
        if not mine or f.is_binary or f.status == "deleted" or ctx.is_generated(f.path):
            continue
        if moved is None:
            moved = ctx.moved_lines(pr.files)
        view = FileView(f, lang, ctx.is_test(f.path), pr, moved, pillar.config)
        for r in mine:
            if r.where != "any" and (r.where == "tests") != view.is_test:
                continue
            for n, hit in enumerate(r.hits(view)):
                if n >= r.limit:
                    break
                out.append(pillar.finding(
                    r.id, hit.severity or r.severity, hit.message or r.message, file=f.path,
                    line=hit.line.number if hit.line else None,
                    evidence=hit.line.raw.strip()[:120] if hit.line else None,
                    suggestion=r.suggestion or None, confidence=r.confidence))
    return out
