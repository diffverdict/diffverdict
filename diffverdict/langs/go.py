"""Go rules, by pillar. See `langs/__init__.py` for how a pack works.

gofmt fixes the indentation of nearly all Go code, so a block can be followed by its leading tabs: a line
indented less than the block's first line has left it.
"""
from __future__ import annotations

import re
from collections.abc import Iterator

from ..models import Severity
from . import CodeLine, FileView, Hit, LangRule

GO = frozenset({"go"})

LOCK = re.compile(r"^\s*([\w.\[\]]+)\.(R?)Lock\(\)\s*;?\s*$")
FUNC = re.compile(r"^func\s+(?:\([^)]*\)\s*)?(\w+)")
FUNC_LITERAL = re.compile(r"\bfunc\s*\(.*\{\s*$")
LEAVES = re.compile(r"^\s*(return|panic\(|continue\b|goto\b|os\.Exit\(|log\.Fatal)")
# a function meant to return with the lock held says so in its name (`lockAll`, `AcquireSlot`)
HOLDS_LOCK = re.compile(r"(?:^|(?<=[a-z0-9_]))(Lock|Acquire|Begin|Enter|Freeze|Pause|Hold)(?=[A-Z_]|$)"
                        r"|^(lock|acquire|begin|enter|freeze|pause|hold)(?=[A-Z_]|$)")
MUTEX = re.compile(r"(?i)(mu|mutex|mtx|lock|lk)\d*$")
# a helper that may release it, or a return value that does (`return mu.Unlock`)
MAY_RELEASE = re.compile(r"(?i)unlock(?!ed\b)|\brelease(lock|mu|mutex|all)?\b")


def _indent(l: CodeLine) -> int:
    return len(l.raw) - len(l.raw.lstrip())


def lock_left_held(view: FileView) -> Iterator[Hit]:
    """`mu.Lock()`, then a `return` before `mu.Unlock()`: every later caller blocks forever."""
    for h, old in zip(view.new_hunks, view.hunks):
        for i, lock in enumerate(h):
            m = LOCK.match(lock.text)
            if not m:
                continue
            start = _function_start(h, i)
            named = FUNC.match(h[start].text) if start is not None else None
            if named and HOLDS_LOCK.search(named.group(1)):
                continue
            unlock = re.compile(rf"(?<![\w.]){re.escape(m.group(1))}\.{m.group(2)}Unlock\b")
            base = _indent(lock)
            end = next((n for n in range(i + 1, len(h)) if h[n].text.strip() and _indent(h[n]) < base), len(h))
            rest = h[i + 1:end]                 # the block that took the lock
            if _entered_locked(h[(start or 0):i], m.group(1), unlock):
                continue
            ret = _return_while_held(rest, base, unlock)
            if not ret:
                continue
            if not any(_indent(x) == base and unlock.search(x.text) for x in rest):
                # No unlock at the same level, so the function may not be the one that has to release: its start
                # must be visible, and no method of the owner may do it (`return up.pump()`, `defer s.done()`).
                owner = m.group(1).rpartition(".")[0]
                own = re.compile(rf"\b(return|defer|go)\b.*(?<![\w.]){re.escape(owner)}\.\w+") if owner else None
                if start is None or (own and any(own.search(x.text) for x in rest[:rest.index(ret) + 1])):
                    continue
            # `resolver.Lock()` with no unlock in sight may be a type's own one-way method
            if not MUTEX.search(m.group(1)) and not any(unlock.search(x.text) for x in rest):
                continue
            # `return ..., &c.rlock`: the caller is handed the lock to release
            handed = re.compile(rf"&{re.escape(m.group(1))}\b|\b{re.escape(m.group(1))}\.{m.group(2)}Unlock\b(?!\()")
            if any(handed.search(x.text) for x in rest[:rest.index(ret) + 1]):
                continue
            if (lock.kind == "+" or ret.kind == "+"
                    or any(x.kind == "-" and unlock.search(x.text) for x in old)):
                yield Hit(ret, f"Returns while `{m.group(1)}` is still locked (`{m.group(2)}Lock()` on line "
                               f"{lock.number}): the next caller blocks forever.")


def _function_start(h: list[CodeLine], i: int) -> int | None:
    """The line that opens the function or function literal around line `i`, when the hunk shows it."""
    ind = _indent(h[i])
    for n in range(i - 1, -1, -1):
        if h[n].text.strip() and _indent(h[n]) < ind:
            ind = _indent(h[n])
            if FUNC.match(h[n].text) or FUNC_LITERAL.search(h[n].bare):
                return n
    return None


def _entered_locked(before: list[CodeLine], mutex: str, unlock: re.Pattern) -> bool:
    """Unlock, slow work, Lock again: the caller (or a defer) owns the lock, so returning with it is right."""
    for l in before:
        if unlock.search(l.text):
            return True
        m = LOCK.match(l.text)
        if m and m.group(1) == mutex:
            break
    return any("defer" in l.text and unlock.search(l.text) for l in before)


def _return_while_held(rest: list[CodeLine], base: int, unlock: re.Pattern) -> CodeLine | None:
    released_in: int | None = None      # indentation of the branch that has unlocked
    last = ""                           # the latest statement of that branch
    literal: int | None = None          # indentation of the line that opened a function literal
    for l in rest:
        if not l.text.strip():
            continue
        ind = _indent(l)
        if ind < base:                  # left the block that took the lock
            return None
        if literal is not None:
            if MAY_RELEASE.search(l.text):
                return None             # released later or elsewhere: can't tell
            if ind <= literal:
                literal = None
            continue
        if released_in is not None and ind < released_in:
            if not LEAVES.match(last):
                return None             # unlocked, then carried on: no longer held
            released_in = None
        if unlock.search(l.text) or MAY_RELEASE.search(l.bare):
            if ind == base or "defer" in l.text or not unlock.search(l.text):
                return None
            released_in = ind
            last = l.text
        elif FUNC_LITERAL.search(l.bare):
            literal = ind
        elif released_in is None and re.match(r"\s*return\b", l.text):
            return l
        elif released_in is not None and ind == released_in:
            last = l.text
    return None


RULES = [
    LangRule("QUAL-GO-LOCK-HELD", "quality", GO, Severity.HIGH,
             "Returns while a mutex is still locked: the next caller blocks forever.",
             "Put `defer mu.Unlock()` right after `mu.Lock()`, or unlock before this return.",
             check=lock_left_held),
]
