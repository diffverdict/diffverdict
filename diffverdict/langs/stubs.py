"""Unfinished code that reports success, in any language with functions.

`# TODO: send the mail` followed by `return True` is worse than a missing function: callers, tests and users are
told that it worked. AI assistants leave these behind when they cannot reach the real service. A stub that fails
(`raise NotImplementedError`) is honest and is AI-STUB's business.
"""
from __future__ import annotations

import re
from collections.abc import Iterator

from ..models import Severity
from . import CodeLine, FileView, Hit, LangRule

LANGS = frozenset({"python", "javascript", "typescript", "csharp", "java", "kotlin", "go", "php", "ruby", "swift",
                   "dart", "rust", "scala"})

COMMENT = re.compile(r"^\s*(?://|#(?!\[)|/?\*+)\s*(.*)")
# the comment says that the work is not done
UNFINISHED = re.compile(
    r"(?i)^(?:TODO|FIXME)\b.*\b(implement|add|call|send|integrate|connect|wire|persist|save|store|actual|real|replace)"
    r"|\bnot (?:yet )?implemented\b|\bin (?:a )?(?:real|production)\b.*\b(?:would|should|you|we|this|implementation|app)\b"
    r"|\b(?:for now|currently),? (?:just |we |simply |always )*(?:return|simulat|pretend|assum|mock|succeed)"
    r"|^(?:simulate|simulating|mock|fake|pretend)\b(?!.*\b(?:clock|time|user input|click|key)\b)"
    r"|\bplaceholder\b(?!.*\b(?:text|image|value|attribute|for)\b)|\bstub(?:bed)?\b.*\b(?:success|implementation|for now)")
SUCCESS = re.compile(
    r"^\s*(?:return\s+|resolve\s*\(\s*|=>\s*)(?:"
    r"(?:Promise\.resolve\s*\(\s*|Task\.FromResult\s*\(\s*|Ok\s*\(\s*|Mono\.just\s*\(\s*)*(?:true|True|TRUE)\b\s*\)*"
    r"|(?:\w[\w.]*\s*\()*\s*(?:new\s+\w*\s*)?[{\[]\s*[\"']?(?:success|ok|sent|saved|succeeded|isSuccess)[\"']?\s*(?::|=>?)\s*"
    r"(?:true|True)\b.*"
    r"|(?:\w[\w.]*\s*\()*\s*\{\s*[\"']?status[\"']?\s*:\s*[\"'](?:ok|success|sent|completed|delivered|paid)[\"'].*"
    r")\s*;?\s*$")
OPENS = re.compile(r"(?:\{|:|=>)\s*$")
HEADER = re.compile(r"\b(?:def|function|func|fun|fn|public|private|protected|internal|async|static|export|override)\b|"
                    r"=>\s*\{?\s*$|^\s*(?!(?:if|for|while|switch|catch|with|else|using|lock|synchronized)\b)(?:async\s+)?[\w$]+\s*\([^)]*\)\s*(?::\s*[\w<>\[\]| ]+)?\s*\{\s*$")
# a line that does nothing for the caller
IDLE = re.compile(r"(?i)^\s*(?:(?:console|logger|log|logging|_logger|this\.logger|self\.logger|System\.out|fmt|Log)\b[\w.]*"
                  r"\s*\(|print(?:ln|f)?\s*\(|echo\b|(?:await\s+)?(?:asyncio\.sleep|time\.sleep|Task\.Delay|Thread\.sleep|"
                  r"sleep|delay|wait)\s*\(|await new Promise\b.*setTimeout|\"\"\"|'''|[)\]}]*;?\s*$|pass\s*$|try\s*[:{]\s*$|"
                  r"_\s*=|void\s+\w+;)")
# names whose answer is a plain fact, not the result of work
QUESTION = re.compile(r"\b(?:is|has|can|should|supports|allows|needs|are|was|will)(?:[A-Z_]\w*)\s*[(=:]")


def fake_success(view: FileView) -> Iterator[Hit]:
    """A new function whose only code is a success value, under a comment that says the work is missing."""
    for h in view.new_hunks:
        for i, l in enumerate(h):
            if l.kind != "+" or l.moved or not SUCCESS.match(l.text):
                continue
            head, note = _above(h, i)
            if head and note and not QUESTION.search(head.text):
                yield Hit(l, f"Reports success, but the comment above says the work is not done: "
                             f"\"{COMMENT.match(note.raw).group(1).strip()[:70]}\".")


def _above(h: list[CodeLine], i: int) -> tuple[CodeLine | None, CodeLine | None]:
    """(function header, comment that says it is unfinished), when nothing but idle lines stands between."""
    note, brace = None, False               # brace: a `{` on its own line, with the header above it
    for x in reversed(h[max(0, i - 25):i]):
        if x.kind != "+":
            return None, None
        if not x.text.strip():
            c = COMMENT.match(x.raw)
            if c and UNFINISHED.search(c.group(1)):
                note = x
            continue
        if (brace or OPENS.search(x.bare)) and HEADER.search(x.bare):
            return x, note
        if x.bare.strip() == "{":
            brace = True
            continue
        if not IDLE.match(x.text):
            return None, None
    return None, None


RULES = [
    LangRule("AI-FAKE-SUCCESS", "ai_hygiene", LANGS, Severity.HIGH,
             "Unfinished code that reports success.",
             "Do the work, or fail loudly (raise or return an error) so that callers can't take it for done.",
             check=fake_success, limit=3),
]
