"""`diffverdict: ignore RULE -- reason` in a comment: accept one finding, on one line, with the reason beside it.

The comment is written by the author of the change under review, so it is only an instruction to the person's own
local review. CI, the hosted platform, the MCP server and every hook judge the change without it, unless the
base branch's configuration opts in (docs/decisions/0016-inline-ignores.md). Secrets, risk findings and anything
that would fail the change can't be ignored this way anywhere.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import context as ctx
from . import rulebook
from .langs import CodeLine, FileView
from .models import FileChange, Finding, PullRequest, Severity

MARK = "diffverdict:"
DIRECTIVE = re.compile(r"(?:#|//|/\*|<!--|--|\(\*|\{-|%|;|\*)\s*diffverdict:\s*ignore\b([^\n]*)$")
CLOSERS = re.compile(r"\s*(\*/|-->|\*\)|-\})")
RULE_ID = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Za-z0-9_.]+)+")
NEVER = ("SEC-SECRET-", "SEC-CRYPTO-HARDCODED-KEY", "SEC-ENV-FILE", "RISK-", "QUAL-IGNORE-")
OPTIONAL = ("LLM-", "AGENT-EVAL-", rulebook.EXTERNAL)      # absent when their source didn't run: not "unused"


@dataclass
class Ignore:
    file: str
    line: int                   # of the comment
    target: int                 # the line it speaks for
    rules: tuple[str, ...]
    reason: str
    new: bool                   # written in this change
    problem: str = ""
    used: bool = False


def _parse(f: FileChange, l: CodeLine, target: int, text: str) -> Ignore:
    ids, _, reason = CLOSERS.split(text, maxsplit=1)[0].partition("--")
    rules = tuple(x for x in re.split(r"[,\s]+", ids.strip(" :")) if x)
    ig = Ignore(f.path, l.number, target, rules, reason.strip(), l.kind == "+")
    if not rules:
        ig.problem = "it names no rule"
    elif not ig.reason:
        ig.problem = "it gives no reason (write `-- reason` after the rule)"
    for r in rules:
        if ig.problem:
            break
        if not RULE_ID.fullmatch(r) or not rulebook.is_known(r):
            near = rulebook.closest(r)
            ig.problem = f"{r!r} is not a rule" + (f" (did you mean {near}?)" if near else "")
        elif r.startswith(NEVER):
            ig.problem = f"{r} can't be ignored inline"
    return ig


def collect(files: list[FileChange]) -> list[Ignore]:
    """The ignore comments on the new side of the diff, context lines included."""
    out: list[Ignore] = []
    pr = PullRequest(files=files)
    for f in files:
        if f.is_binary or f.status == "deleted" or ctx.is_docs(f.path) and not ctx.is_code(f.path) or not any(MARK in h for h in f.hunks or
                                                           ["\n".join(l.text for l in f.added)]):
            continue
        lang = ctx.language(f.path)
        for hunk in FileView(f, lang, ctx.is_test(f.path), pr).new_hunks:
            found = [(i, m) for i, l in enumerate(hunk) if MARK in l.raw and (m := DIRECTIVE.search(l.raw))
                     and not (ctx.is_code(f.path) and MARK in l.text)]       # inside a string, not a comment
            rows = {i for i, _ in found}
            for i, m in found:
                l = hunk[i]
                target = l.number
                closed = CLOSERS.search(m.group(1))
                code_after = closed is not None and m.group(1)[closed.end():].strip()
                if not l.raw[:m.start()].strip() and not code_after:    # a comment on its own line speaks for the next
                    after = next((k for k in range(i + 1, len(hunk)) if k not in rows
                                  or hunk[k].raw[:DIRECTIVE.search(hunk[k].raw).start()].strip()), None)
                    target = hunk[after].number if after is not None else 0
                out.append(_parse(f, l, target, m.group(1)))
    return out


class Ignores:
    """Applies the comments pillar by pillar and keeps the account the report must show."""

    def __init__(self, files: list[FileChange], fail_on: Severity):
        self.items = collect(files)
        self.fail_on = fail_on
        self.ignored: list[dict[str, Any]] = []

    def apply(self, findings: list[Finding]) -> list[Finding]:
        return [f for f in findings if not self._covers(f)] if self.items else findings

    def _covers(self, f: Finding) -> bool:
        fails = f.blocking or f.severity.rank >= self.fail_on.rank
        if not fails and any(not i.problem and i.file == f.file and i.line == f.line != i.target and f.rule in i.rules
                             for i in self.items):
            return True             # the comment itself: naming QUAL-TODO in one reads as a TODO
        ig = next((i for i in self.items if not i.problem and f.line and i.target == f.line and i.file == f.file
                   and f.rule in i.rules), None)
        if not ig:
            return False
        ig.used = True
        if fails:
            ig.problem = f"{f.rule} would fail the change here, and that can't be ignored inline"
            return False
        self.ignored.append({"rule": f.rule, "file": f.file, "line": f.line, "severity": f.severity.value,
                             "reason": ig.reason[:200]})
        return True

    def notices(self) -> list[Finding]:
        """Advisory findings for comments that do nothing; they never change the score or the decision."""
        out = []
        for i in self.items:
            if i.problem:
                rule, msg = "QUAL-IGNORE-INVALID", f"This ignore comment has no effect: {i.problem}."
            elif i.new and not i.used and not all(r.startswith(OPTIONAL) for r in i.rules):
                rule = "QUAL-IGNORE-UNUSED"
                msg = f"This ignore comment matches nothing: {', '.join(i.rules)} reports nothing on line {i.target}."
            else:
                continue
            out.append(Finding("quality", rule, Severity.LOW, msg, file=i.file, line=i.line, mode="advisory"))
        return out
