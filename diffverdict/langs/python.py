"""Python rules, by pillar. See `langs/__init__.py` for how a pack works.

What a Python reviewer raises that the interpreter accepts without a word: work that asyncio drops, defaults
evaluated once, requests that wait forever, checks that never run, migrations that cannot be undone.

Python has no braces, so everything here works on logical lines: a statement with its brackets joined, its
indentation, and the block below it. That is enough to know which function a line runs in, and it survives a
hunk that starts or ends in the middle of a file, which `ast` does not.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from .. import context as ctx
from ..models import Severity
from . import CodeLine, FileView, Hit, LangRule

PY = frozenset({"python"})


# ---------------------------------------------------------------------------------------------
# Statements and blocks
@dataclass(eq=False)
class Stmt:
    lines: list[CodeLine]
    indent: int
    code: str = ""                       # joined, string contents blanked
    full: str = ""                       # joined, strings kept; same offsets as `code`
    starts: list[int] = field(default_factory=list)     # offset of each line in `code`
    whole: bool = True                   # brackets and quotes closed inside the hunk
    parent: Stmt | None = None
    body: list[Stmt] = field(default_factory=list)      # direct children

    @property
    def new(self) -> bool:
        return any(_new(l) for l in self.lines)

    def line_at(self, pos: int) -> CodeLine:
        return self.lines[max(i for i, s in enumerate(self.starts) if s <= pos)]

    def walk(self, into_defs: bool = True) -> Iterator[Stmt]:
        """Everything below this statement, in order."""
        todo = self.body[::-1]
        while todo:
            s = todo.pop()
            yield s
            if into_defs or not DEF.match(s.code):
                todo += s.body[::-1]

    def up(self) -> Iterator[Stmt]:
        s = self.parent
        while s:
            yield s
            s = s.parent

    @property
    def function(self) -> Stmt | None:
        return next((s for s in self.up() if DEF.match(s.code)), None)


DEF = re.compile(r"(async\s+)?def\s+(\w+)\s*(?:\[[^\]]*\])?\(")
CLASS = re.compile(r"class\s+(\w+)")
_RESTART = re.compile(r"\s*(?:(?:async\s+)?def\s+\w+\s*\(|class\s+\w+\s*[(:]|import\s+\w|from\s+[\w.]+\s+import\b)")


def _new(l: CodeLine) -> bool:
    return l.kind == "+" and not l.moved


def _blank(text: str, quote: str) -> tuple[str, str, int]:
    """(text with string contents blanked, the quote still open at the end, bracket depth change)."""
    if not quote and '"' not in text and "'" not in text and "#" not in text:
        return text, "", sum(text.count(c) for c in "([{") - sum(text.count(c) for c in ")]}")
    out, i, depth = [], 0, 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                out.append("  "[:len(text) - i])
                i += 2
            elif text.startswith(quote, i):
                out.append(quote)
                i += len(quote)
                quote = ""
            else:
                out.append(" ")
                i += 1
            continue
        if c in "\"'":
            quote = c * 3 if text.startswith(c * 3, i) else c
            out.append(quote)
            i += len(quote)
            continue
        if c == "#":                     # a comment `code_only` left in, taking it for text in a string
            out.append(" " * (len(text) - i))
            break
        depth += (c in "([{") - (c in ")]}")
        out.append(c)
        i += 1
    if len(quote) == 1 and not text.endswith("\\"):      # a one-line string ends with its line
        quote = ""
    return "".join(out), quote, depth


def _read(h: list[CodeLine]) -> list[Stmt]:
    out: list[Stmt] = []
    cur: Stmt | None = None
    quote, depth = "", 0
    for l in h:
        if cur and not quote and depth > 0 and _RESTART.match(l.text):
            cur.whole, cur, depth = False, None, 0          # the closing bracket was lost: start again
        if cur is None:
            if not l.text.strip():
                continue
            t = l.text.expandtabs(8)
            cur, depth = Stmt([], len(t) - len(t.lstrip())), 0
            out.append(cur)
        text = l.text if quote or cur.lines else l.text.lstrip()
        code, quote, change = _blank(text, quote)
        depth = max(0, depth + change)
        cur.starts.append(len(cur.code))
        cur.lines.append(l)
        cur.code += code + " "
        cur.full += text + " "
        if not quote and depth == 0 and not code.rstrip().endswith("\\"):
            cur = None
    if cur:
        cur.whole = False
    stack: list[Stmt] = []
    for s in out:
        s.code = s.code[:-1]
        while stack and stack[-1].indent >= s.indent:
            stack.pop()
        if stack:
            s.parent = stack[-1]
            s.parent.body.append(s)
        stack.append(s)
    return out


def statements(view: FileView) -> list[list[Stmt]]:
    """The statements of each hunk as the file reads after the change."""
    cached = view.__dict__.get("_py_statements")
    if cached is None:
        cached = view.__dict__["_py_statements"] = [_read(h) for h in view.new_hunks]
    return cached


def _all(view: FileView) -> Iterator[Stmt]:
    for h in statements(view):
        yield from h


def _close(code: str, start: int) -> int:
    """Offset of the bracket that closes the one at `start`, or -1."""
    depth = 0
    for i in range(start, len(code)):
        depth += (code[i] in "([{") - (code[i] in ")]}")
        if depth == 0:
            return i
    return -1


def _split(code: str, start: int, end: int) -> list[tuple[int, int]]:
    """Offsets of the comma-separated parts between two brackets."""
    out, depth, at = [], 0, start
    for i in range(start, end):
        c = code[i]
        depth += (c in "([{") - (c in ")]}")
        if c == "," and depth == 0:
            out.append((at, i))
            at = i + 1
    if code[at:end].strip():
        out.append((at, end))
    return out


@dataclass
class Param:
    name: str                            # with its stars
    default: str
    pos: int


def params(s: Stmt) -> list[Param] | None:
    """The parameters of a `def`, or None when the hunk cuts the signature off."""
    m = DEF.match(s.code)
    end = _close(s.code, m.end() - 1) if m else -1
    if not m or end < 0:
        return None
    out = []
    for a, b in _split(s.code, m.end(), end):
        p = re.match(r"\s*(\*{0,2}\w*)\s*", s.code[a:b])
        rest = s.code[a + p.end():b]
        depth = 0
        eq = -1
        for i, c in enumerate(rest):
            depth += (c in "([{") - (c in ")]}")
            if c == "=" and depth == 0:
                eq = i
                break
        out.append(Param(p.group(1), rest[eq + 1:].strip() if eq >= 0 else "", a + p.start(1)))
    return out


# ---------------------------------------------------------------------------------------------
# Quality: values shared by accident
MUTABLE = re.compile(r"(?:\[.*\]|\{.*\}|(?:list|dict|set|defaultdict|OrderedDict|deque|Counter)\([^()]*\))$")
_MUTATORS = r"(?:append|extend|insert|add|update|setdefault|pop|popitem|remove|discard|clear|sort|reverse|appendleft)"


def shared_default(view: FileView) -> Iterator[Hit]:
    """Python evaluates a default once. That matters when the function changes the object or lets it out (one that is
    only read is harmless), and when the default is the current time or a fresh id."""
    for s in _all(view):
        if DEF.match(s.code):
            for p in params(s) or []:
                l = s.line_at(p.pos)
                if not _new(l) or "noqa" in l.raw:
                    continue
                now = NOW.match(p.default)
                if now:
                    yield Hit(l, EVALUATED_ONCE.format(now.group(0), "call"))
                elif MUTABLE.match(p.default):
                    yield from _let_out(s, p, l)
        elif s.parent and CLASS.match(s.parent.code) and s.new and not ctx.is_migration(view.file.path):
            m = FIELD_DEFAULT.search(s.code) or CLASS_VALUE.match(s.code)
            if m and _new(s.line_at(m.start(1))):
                yield Hit(s.line_at(m.start(1)), EVALUATED_ONCE.format(m.group(1), "object"))


def _let_out(s: Stmt, p: Param, l: CodeLine) -> Iterator[Hit]:
    """The first line of the function that changes, stores or returns the parameter's mutable default. A name like
    `_cache` is the known trick for a cache, and says so."""
    if re.match(r"_|.*(?:cache|memo)", p.name):
        return
    n = re.escape(p.name)
    changes = re.compile(rf"(?<![\w.]){n}(?:\.{_MUTATORS}\(|\[[^=]*\]\s*[-+*/|&]?=(?!=)|\s*(?:\+|\|)=)|"
                         rf"\bdel\s+{n}\[")
    keeps = re.compile(rf"self\.\w+(?:\s*:[^=]+)?\s*=\s*{n}\s*$|return\s+{n}\s*$")
    for x in s.walk():
        if re.match(rf"{n}\s*(?::[^=]+)?=[^=]", x.code):     # rebound to a copy first
            return
        changed = changes.search(x.code)
        if changed or keeps.match(x.code):
            how = "changes" if changed else "keeps or returns"
            yield Hit(l, f"The default of `{p.name}` is created once and shared by every call, and line "
                         f"{x.lines[0].number} {how} it.", None if changed else Severity.LOW)
            return


_NOW = (r"(?:(?:datetime\.)?datetime\.(?:now|utcnow|today)|(?:datetime\.)?date\.today|timezone\.now|time\.time|"
        r"(?:uuid\.)?uuid[14])\([^()]*(?:\([^()]*\))?[^()]*\)")
NOW = re.compile(_NOW)
FIELD_DEFAULT = re.compile(r"\b(?:\w*Field|field|Column|mapped_column)\(.*?\bdefault\s*=\s*(" + _NOW + ")")
CLASS_VALUE = re.compile(r"\w+\s*:[^=]+=\s*(" + _NOW + r")\s*$")
EVALUATED_ONCE = "`{}` runs once, when the module is loaded: every {} gets the same value."


def changed_while_iterating(view: FileView) -> Iterator[Hit]:
    """Removing only: a list that grows while it is walked is a common way to write a work queue."""
    for loop in _all(view):
        m = re.match(r"for\s+.+?\s+in\s+([\w.]+?)(\.(?:items|keys|values)\(\))?\s*:", loop.code)
        if not m or m.group(1) == "self":
            continue
        n = re.escape(m.group(1))
        rx = re.compile(rf"(?<![\w.]){n}\.(?:remove|pop|popitem|discard|clear)\(|\bdel\s+{n}\[[^\[\]]*\]\s*$")
        for s in loop.walk(into_defs=False):
            c = rx.search(s.code)
            if c and _new(s.line_at(c.start())) and not _leaves(s, loop):
                yield Hit(s.line_at(c.start()), f"Removes from `{m.group(1)}` while the loop on line "
                          f"{loop.lines[0].number} walks it: a list skips the next element, a dict or set raises "
                          "RuntimeError.")


def _leaves(s: Stmt, loop: Stmt) -> bool:
    """Whether the loop ends right after `s`: at `s` itself, or further down its block or an enclosing one."""
    while s is not loop:
        if re.match(r"(?:break|return|raise)\b", s.code):
            return True
        block = s.parent.body
        if any(re.match(r"(?:break|return|raise)\b", x.code) for x in block[block.index(s):]):
            return True
        s = s.parent
    return False


# ---------------------------------------------------------------------------------------------
# Quality: asyncio
TASK = re.compile(r"(?:(?:asyncio|(?:\w+\.)*_?loop|(?:asyncio\.)?get_(?:running|event)_loop\(\))\.)?"
                  r"(?:create_task|ensure_future)\(")


def task_dropped(view: FileView) -> Iterator[Hit]:
    imported = any(re.search(r"\bfrom\s+asyncio\s+import\b", l.text) for h in view.new_hunks for l in h)
    for s in _all(view):
        m = TASK.match(s.code)
        if m and not imported and re.match(r"create_task|ensure_future", s.code):
            continue                        # a to-do app has a `create_task` of its own
        if m and s.whole and _new(s.lines[0]) and _close(s.code, m.end() - 1) == len(s.code.rstrip()) - 1:
            yield Hit(s.lines[0])


def not_awaited(view: FileView) -> Iterator[Hit]:
    """Only calls to an `async def` that the diff shows: a name alone does not say what is a coroutine."""
    where: dict[tuple[str, str], set[bool]] = {}        # (class, name) -> is it a plain coroutine function?
    for h in statements(view):
        for above, s in zip([None, *h], h):
            m = DEF.match(s.code)
            owner = CLASS.match(s.parent.code) if m and s.parent else None
            if m and (s.indent == 0 or owner):
                # a decorator may turn it into something that runs by itself; a `yield` makes it a generator
                wrapped = above and re.match(r"@(?!(?:static|class)method\b)", above.code)
                plain = m.group(1) and not wrapped and not any("yield" in x.code for x in s.walk(into_defs=False))
                where.setdefault((owner.group(1) if owner else "", m.group(2)), set()).add(bool(plain))
    for s in _all(view):
        m = re.match(r"(self\.)?(\w+)\(", s.code)
        if not m or not s.whole or not _new(s.lines[0]) or not s.function or \
                "unused-coroutine" in s.lines[0].raw or _close(s.code, m.end() - 1) != len(s.code.rstrip()) - 1:
            continue
        cls = next((c.group(1) for u in s.up() if (c := CLASS.match(u.code))), None)
        key = (cls, m.group(2)) if m.group(1) else ("", m.group(2))
        if key[0] is not None and where.get(key) == {True}:
            yield Hit(s.lines[0], f"`{m.group(2)}` is `async`: without `await` this line creates a coroutine and never "
                                  "runs it.")


_VERB = r"\.(?:get|post|put|patch|delete|head|request)\("
HTTP = re.compile(r"\brequests" + _VERB)
BLOCKS = re.compile(r"\btime\.sleep\(|\b(?:requests|httpx)" + _VERB + r"|\burllib\.request\.urlopen\(|"
                    r"\bsubprocess\.(?:run|call|check_call|check_output)\(")
ELSEWHERE = re.compile(r"\blambda\b|to_thread|run_in_executor|run_sync|sync_to_async|run_in_threadpool|partial\(")


# `requests` is also a good name for a dict of requests: bound, a parameter, or a `get` with a default
OWN_REQUESTS = re.compile(r"(?<![\w.])requests\s*(?::[^=]+)?=[^=]|[(,]\s*requests\s*[,:)]|\bfor\b[^:]*\brequests\s+in\b|"
                          r"\brequests\.get\([^(){}]*,\s*(?:\{|\[|None\b)")
IMPORTS_REQUESTS = re.compile(r"(?:import|from)\s[^#]*\brequests\b")


def _is_library(view: FileView, call: str) -> bool:
    if not call.startswith("requests"):
        return True
    cached = view.__dict__.get("_py_requests")
    if cached is None:
        code = [s.code for s in _all(view)]
        cached = view.__dict__["_py_requests"] = not any(OWN_REQUESTS.search(c) for c in code) and \
            (view.file.status != "added" or any(IMPORTS_REQUESTS.match(c) for c in code))
    return cached


def blocks_event_loop(view: FileView) -> Iterator[Hit]:
    for s in _all(view):
        m = BLOCKS.search(s.code) if s.new else None
        if not m or not _new(s.line_at(m.start())) or ELSEWHERE.search(s.code[:m.start()]) or \
                not _is_library(view, m.group(0)):
            continue
        f = s.function
        if f and DEF.match(f.code).group(1):
            yield Hit(s.line_at(m.start()), f"`{m.group(0)}...)` blocks the event loop: every other task in this process "
                                            "stops until it returns.")


# ---------------------------------------------------------------------------------------------
# Quality: failures
def no_timeout(view: FileView) -> Iterator[Hit]:
    if ctx.is_example(view.file.path) or ctx.is_docs(view.file.path) or not _is_library(view, "requests"):
        return
    for s in _all(view):
        for m in HTTP.finditer(s.code) if s.new else ():
            end = _close(s.code, m.end() - 1)
            f = s.function
            if end < 0 or not _new(s.line_at(m.start())) or re.search(r"\btimeout\b|\*\*", s.code[m.end():end]) or \
                    (f and DEF.match(f.code).group(1)):         # in async code blocking is the bigger problem
                continue
            yield Hit(s.line_at(m.start()))


MESSAGE = re.compile(r"(?:raise\s+[\w.]+\(|print\(|[\w.]*\blog(?:ger|ging)?\.\w+\()")
LITERAL = re.compile(r"(?<!\w)(\w{0,2})(\"\"\"|'''|\"|')( *)\2")
PLACEHOLDER = re.compile(r"(?<![{/$])\{(\w+)(?:\.\w+|\[\w+\])*(?:![rsa])?(?::[^{}]*)?\}(?!\})")


def missing_f(view: FileView) -> Iterator[Hit]:
    """`raise ValueError("unknown {name}")`: braces in a plain string next to a variable of that name. Only where the
    text goes straight to a person, and not when something else may fill it in (`format`, a dict or argument with that
    name) or when the text is about placeholders."""
    names: dict[int, set[str]] = {}
    for s in _all(view):
        f = s.function if s.new and MESSAGE.match(s.code) else None
        if not f or re.search(r"\.format\w*\(|%|\.replace\(", s.code):
            continue
        for q in LITERAL.finditer(s.code):
            text = s.full[q.start(3):q.end(3)]
            if set(q.group(1).lower()) & {"f", "b", "t"} or "{" not in text or \
                    re.search(r"placeholder|template|formatted as", text) or not _new(s.line_at(q.start())):
                continue
            known = names[id(f)] if id(f) in names else names.setdefault(id(f), _names(f))
            v = next((v for v in PLACEHOLDER.finditer(text) if v.group(1) in known and
                      not re.search(rf"\b{v.group(1)}\s*=[^=]|[\"']{v.group(1)}[\"']", s.full)), None)
            if v:
                yield Hit(s.line_at(q.start()), f"The string has no `f` prefix: the message shows `{v.group(0)}`, not its "
                                                "value.")
                break


BINDS = re.compile(r"((?:\w+\s*,\s*)*\w+)\s*(?::[^=]+)?=[^=]|(?:async\s+)?for\s+(.+?)\s+in\b|"
                   r"(?:with|except)\b.*\bas\s+(\w+)\s*:$")


def _names(f: Stmt) -> set[str]:
    """The parameters of `f` and the names it binds."""
    out = {p.name.lstrip("*") for p in params(f) or []}
    for x in f.walk():
        bound = BINDS.match(x.code)
        if bound:
            out |= set(re.findall(r"\w+", next(g for g in bound.groups() if g)))
    return out


OPENS = re.compile(r"(?<![\w.])open\(|\.write_text\(")


def non_ascii_without_encoding(view: FileView) -> Iterator[Hit]:
    """`ensure_ascii=False` writes real characters, so the file's encoding matters."""
    for s in _all(view):
        if not s.new or not re.search(r"\b(?:ensure_ascii\s*=\s*False|allow_unicode\s*=\s*True)\b", s.code):
            continue
        for x in [s, *s.up()]:                      # the statement, then the `with open(...)` around it
            o = OPENS.search(x.code)
            if o or DEF.match(x.code):
                break
        end = _close(x.code, o.end() - 1) if o else -1
        if end < 0 or "encoding" in x.code[o.end():end] or not _new(x.line_at(o.start())):
            continue
        if "write_text" in o.group(0) or re.search(r",\s*(?:mode\s*=\s*)?[\"'][wax]\+?t?[\"']", x.full[o.end():end]):
            yield Hit(x.line_at(o.start()))


# ---------------------------------------------------------------------------------------------
# Testing
RAISES = re.compile(r"with\s+(?:pytest\.raises|raises|self\.assertRaises(?:Regex)?)\((.*)\)(?:\s+as\s+\w+)?\s*:$")
# `assert result.value` after `result = f()` may itself be what raises; a comparison or an assert method is a check
CHECKS = re.compile(r"assert\b.*(?:[=!]=|[<>]|\bin\b|\bis\b)|[\w.]+\.assert\w*\(")


def assert_after_raise(view: FileView) -> Iterator[Hit]:
    """The last statements of a `raises` block are checks: the call above them has already left the block."""
    for s in _all(view):
        m = RAISES.match(s.code)
        if not m or "AssertionError" in m.group(1):
            continue
        n = len(s.body)
        while n and CHECKS.match(s.body[n - 1].code):
            n -= 1
        tail = s.body[max(n, 1):]
        if tail and _new(tail[0].lines[0]):
            yield Hit(tail[0].lines[0])


# ---------------------------------------------------------------------------------------------
# Risk
DJANGO_MIGRATION = re.compile(r"(^|/)migrations/\d{4}_\w+\.py$")


def no_reverse(view: FileView) -> Iterator[Hit]:
    if not DJANGO_MIGRATION.search(view.file.path):
        return
    for s in _all(view):
        for m in re.finditer(r"\bRunPython\(", s.code):
            end = _close(s.code, m.end() - 1)
            if end < 0 or not _new(s.line_at(m.start())):
                continue
            args = [s.code[a:b].strip() for a, b in _split(s.code, m.end(), end)]
            args = [a for a in args if not re.match(r"(?:atomic|hints|elidable)\s*=", a)]
            if len(args) == 1 and not args[0].startswith("*") and "noop" not in args[0]:
                yield Hit(s.line_at(m.start()))


def live_model(view: FileView) -> Iterator[Hit]:
    if not DJANGO_MIGRATION.search(view.file.path):
        return
    code = "\n".join(s.code for s in _all(view))
    for s in _all(view):
        m = re.match(r"from\s+[\w.]*\bmodels(?:\.\w+)*\s+import\s+(.+)", s.code)
        if not m or not _new(s.lines[0]) or "django.db" in s.code:
            continue
        for n in re.findall(r"\w+", m.group(1)):
            if re.search(rf"\b{n}\.(?:_default_manager|objects|all_objects)\b", code) and \
                    not re.search(rf"\b{n}\s*=[^=].*get_model", code):
                yield Hit(s.lines[0], f"The migration uses today's `{n}` class: once the model changes, this migration "
                                      "can fail on every new database.")
                break


# ---------------------------------------------------------------------------------------------
# Documentation
def docstring_drift(view: FileView) -> Iterator[Hit]:
    """`Args:` or `:param x:` naming a parameter the function does not have."""
    for h, stmts in zip(view.new_hunks, statements(view)):
        at = {id(l): i for i, l in enumerate(h)}
        for s in stmts:
            ps = params(s) if DEF.match(s.code) else None
            if not ps or not s.whole or any(p.name.startswith("**") for p in ps):
                continue
            names = {p.name.lstrip("*") for p in ps}
            for l, words in _documented(h, at[id(s.lines[-1])] + 1):
                changed = next((x for x in [l, *s.lines] if _new(x)), None)
                if changed and not names & set(words):
                    yield Hit(changed, f"The docstring describes `{words[-1]}`, but `{DEF.match(s.code).group(2)}` has no "
                                       "such parameter.")


def _documented(h: list[CodeLine], i: int) -> list[tuple[CodeLine, list[str]]]:
    """The entries of the docstring that starts at line `i`. An entry has several words when it names a type too
    (`:param str name:`, and some write it the other way round)."""
    while i < len(h) and not h[i].raw.strip():
        i += 1
    m = re.match(r"\s*[rRuU]?(\"\"\"|''')", h[i].raw) if i < len(h) else None
    if not m or m.group(1) in h[i].raw[m.end():]:
        return []
    out: list[tuple[CodeLine, list[str]]] = []
    section = entry = None
    for l in h[i + 1:]:
        t = l.raw
        ind = len(t) - len(t.lstrip())
        if p := re.match(r"\s*:param\s+([^:]*[A-Za-z_]\w*)\s*:", t[:200]):
            out.append((l, re.findall(r"\w+", p.group(1))))
        elif re.match(r"\s*(?:Args|Arguments|Parameters|Params)\s*:\s*$", t):
            section, entry = ind, None
        elif section is not None and t.strip():
            if ind <= section:
                section = None
            else:
                entry = ind if entry is None else entry
                p = re.match(r"\s*\*{0,2}([a-z_]\w*)\s*(?:\([^)]*\))?\s*:(?:\s|$)", t)
                if p and ind == entry:
                    out.append((l, [p.group(1)]))
        if m.group(1) in t:
            return out
    return []                       # the docstring goes on past the hunk


# ---------------------------------------------------------------------------------------------
RULES: list[LangRule] = [
    LangRule("QUAL-PY-SHARED-DEFAULT", "quality", PY, Severity.MEDIUM, "Default evaluated once and shared.",
             "Default to None and create the value inside the function; for a class field use `default_factory=...`, or "
             "pass the function itself (`default=timezone.now`).", check=shared_default, limit=5),
    LangRule("QUAL-PY-CHANGED-IN-LOOP", "quality", PY, Severity.MEDIUM,
             "Removes from a collection while a loop walks it.",
             "Loop over a copy (`for x in list(items):`), or build a new collection with what should stay.",
             check=changed_while_iterating, limit=5),
    LangRule("QUAL-PY-TASK-DROPPED", "quality", PY, Severity.MEDIUM,
             "Nothing keeps this task: asyncio holds only a weak reference, so it can vanish before it finishes, and its "
             "exception goes unnoticed.",
             "Keep it (`tasks.add(t); t.add_done_callback(tasks.discard)`), await it, or use asyncio.TaskGroup.",
             check=task_dropped, limit=3),
    LangRule("QUAL-PY-NOT-AWAITED", "quality", PY, Severity.MEDIUM, "Coroutine never awaited.",
             "Add `await`, or start it with asyncio.create_task and keep the task.", check=not_awaited, where="any",
             limit=5),
    LangRule("QUAL-PY-BLOCKS-LOOP", "quality", PY, Severity.MEDIUM, "Blocking call in async code.",
             "Use the async version (`asyncio.sleep`, httpx.AsyncClient, asyncio.create_subprocess_exec), or move it to a "
             "thread: `await asyncio.to_thread(...)`.", check=blocks_event_loop, limit=3),
    LangRule("QUAL-PY-NO-TIMEOUT", "quality", PY, Severity.LOW,
             "`requests` waits forever by default: if the other side stops answering, so does this process.",
             "Pass a timeout, for example `timeout=(5, 30)` (connect, read).", check=no_timeout, limit=3),
    LangRule("QUAL-PY-MISSING-F", "quality", PY, Severity.MEDIUM, "String without its `f` prefix.",
             "Add the `f`, or pass the value to the logger as an argument.", check=missing_f, where="any", limit=5),
    LangRule("QUAL-PY-ENCODING", "quality", PY, Severity.LOW,
             "Writes non-ASCII text in whatever encoding the machine uses: on Windows it can fail or produce a file "
             "nobody can read as UTF-8.", "Pass `encoding=\"utf-8\"`.", check=non_ascii_without_encoding, limit=3),
    LangRule("TEST-PY-ASSERT-AFTER-RAISE", "testing", PY, Severity.MEDIUM,
             "This check is inside the `raises` block, after the call that raises: it never runs.",
             "Move it below the `with` block.", check=assert_after_raise, where="tests", limit=5),
    LangRule("RISK-PY-NO-REVERSE", "risk", PY, Severity.LOW,
             "This data migration has no reverse: `migrate <app> <previous>` stops with IrreversibleError.",
             "Pass a function that undoes it, or `migrations.RunPython.noop` when leaving the data as it is is fine.",
             check=no_reverse, where="any", limit=1),
    LangRule("RISK-PY-LIVE-MODEL", "risk", PY, Severity.MEDIUM, "Migration uses the current model class.",
             "Get the model as it was at this point: `apps.get_model(\"app\", \"Model\")`.", check=live_model, where="any",
             limit=1),
    LangRule("DOC-PY-PARAM-DRIFT", "documentation", PY, Severity.LOW, "Docstring and signature disagree.",
             "Rename or remove the entry.", check=docstring_drift, limit=5),
]
