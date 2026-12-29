"""Follows user input through the added lines of a script or page, by name.

It is a reading aid for one question: can the address, a form field or a request reach this value? It isn't a
JavaScript parser. Where it can't tell two things apart it connects them.
"""
from __future__ import annotations

import re
from functools import lru_cache

QUOTED = re.compile(r"""(['"])(?:\\.|(?!\1)[^\\])*\1""")
# HTML escapers. Not escapeRegExp or sanitizeWhitespace, which leave markup alone
ESCAPER_CALL = re.compile(r"(?<![\w$.])(?:esc|escape|sanitize|"
                          r"(?:esc|escape|sanitize|encode)_?(?:html|xml|attr|markup|entities)\w*|"
                          r"DOMPurify\.sanitize|(?:_|lodash)\.escape|encodeURIComponent)\s*\(", re.I)
# asking about a value, which puts nothing of it into the result: `location.hash.startsWith("#/a") ? x : y`
QUESTION = re.compile(r"[\w$.]+\.(?:startsWith|endsWith|includes)\(|[\w$.]+\s*[!=]==?(?!=)")
# at the start of a statement or an expression, so that `<p class="...">` in a template is no assignment
ASSIGN = re.compile(r"(?:^\s*|[;{}(),?:&|]\s*|\b(?:const|let|var|else|private|public|protected|static|readonly)\s+)"
                    r"(?:(?<![\w$.])|(?<=this\.))"
                    r"(\{[^{}=]*\}|\[[^\[\]=]*\]|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)"
                    r"\s*(?::\s*[\w.]+(?:<[^=()]*>)?[\w<>\[\]| ]*)?(?:\+|\|\||\?\?|&&)?=(?![=>])\s*")
KEY = re.compile(r"(?:^\s*|[{,]\s*)([A-Za-z_$][\w$]*)\s*:\s*([^,]+)")
# what goes into a list, a map or an object, and React's `const [q, setQ] = useState("")`
PUT = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\.(?:push|unshift|add|set|append)\s*\(|"
                 r"\bObject\.assign\(\s*([A-Za-z_$][\w$]*)\s*,")
STATE = re.compile(r"\[\s*([\w$]+)\s*,\s*([\w$]+)\s*\]\s*=\s*(?:React\.)?useState\b")
RETURN = re.compile(r"\breturn\b\s*(?=\S)")
NAME = re.compile(r"(?:(?<![\w$.])|(?<=\.\.\.))[A-Za-z_$][\w$]*")
FOR_OF = re.compile(r"\bfor\s*(?:await\s*)?\(\s*(?:const|let|var)\s+(.+?)\s+(?:of|in)\s+")
ARROW_PARAMS = re.compile(r"(?:\(([^()]*)\)|(?<![\w$.])([A-Za-z_$][\w$]*))\s*=>")
FUNCTION_PARAMS = re.compile(r"\bfunction\s*\w*\s*\(([^()]*)\)()")
FUNCTION = re.compile(r"\bfunction\s+([\w$]+)\s*\(([^)]*)\)|(?<![\w$.])([A-Za-z_$][\w$]*)\s*[:=]\s*(?:async\s*)?"
                      r"(?:function\s*\w*\s*)?(?:\(([^()]*)\)|([A-Za-z_$][\w$]*))\s*(?:=>|\{)|"
                      r"^\s*(?:(?:public|private|protected|static|async)\s+)*(?!(?:if|for|while|switch|catch|function|return)\b)"
                      r"([A-Za-z_$][\w$]*)\s*\(([^()]*)\)\s*(?::[^{]*)?\{\s*$")

OUTER = re.compile(r"(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|const|let|var|class)\b")
LOCAL = re.compile(r"\b(?:const|let|var)\s+(\{[^{}=]*\}|\[[^\[\]=]*\]|[A-Za-z_$][\w$]*)|\bcatch\s*\(\s*([\w$]+)")

LONGEST = 2_000         # characters in a line
MOST_FLOWS = 50_000     # a generated file; 900 KB of written code has 5,000
MOST_READ = 5_000_000   # characters in the expressions


def _without_escaped(text: str) -> str:
    """`text` without the calls that escape or sanitize what they are given, and without what only asks."""
    text = QUESTION.sub(" (", text)
    out, pos = [], 0
    for m in ESCAPER_CALL.finditer(text):
        if m.start() < pos:
            continue
        depth, i = 1, m.end()
        while i < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
        if depth:
            break                   # not closed here: judge the rest as it stands
        out.append(text[pos:m.start()])
        pos = i
    return "".join(out) + text[pos:]


def _js_code(text: str) -> str:
    """`text` without its string literals, but with the code inside a template's `${...}`, however deep."""
    out: list[str] = []
    stack: list[str] = []           # "`" in a template's text, "{" in a block or a `${...}`
    i = 0
    while i < len(text):
        c = text[i]
        if stack and stack[-1] == "`":
            if c == "\\":
                i += 1
            elif c == "`":
                stack.pop()
            elif text.startswith("${", i):
                stack.append("{")
                out.append(" ")
                i += 1
        elif c in "'\"" and (m := QUOTED.match(text, i)):
            out.append(" ")
            i = m.end() - 1
        elif c == "`":
            stack.append(c)
            out.append(" ")
        else:
            if c == "{":
                stack.append(c)
            elif c == "}" and stack:
                stack.pop()
            out.append(c)
        i += 1
    return "".join(out)


def _names(text: str) -> set[str]:
    return set(NAME.findall(_js_code(text).replace("this.", " ")))


def statement_after(lines: list[str], idx: int, start: int, max_lines: int = 12) -> str:
    """The rest of the statement that begins at lines[idx][start:]: follows continuation lines until the
    template literals are closed and the line ends a statement."""
    out = lines[idx][start:]
    j = idx
    while j + 1 < len(lines) and j - idx < max_lines:
        body = out.strip()
        if body and out.count("`") % 2 == 0 and re.search(r"[;})]\s*$|['\"`]\s*$", body) \
                and not re.search(r"(\+|\.|=|\(|,|\?|:|&&|\|\|)\s*$", body) \
                and not (body[-1] != ";" and re.match(r"\s*(?:[?:+.]|&&|\|\|)", lines[j + 1])):
            break
        j += 1
        out += "\n" + lines[j]
    return out


def first_statement(text: str) -> str:
    """`text` up to the `;` or the closing bracket that ends the statement it starts with."""
    depth, i = 0, 0
    while i < len(text):
        c = text[i]
        if c in "'\"`":
            m = re.compile(r"(?:\\.|[^\\%s])*%s" % (c, c), re.S).match(text, i + 1)
            if not m:
                return text                 # an open literal: keep everything, nothing is known to end here
            i = m.end()
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return text[:i]
        elif c == ";" and depth == 0:
            return text[:i]
        i += 1
    return text


def _outer(line: str) -> bool:
    """A declaration that isn't inside anything: `function f() {`, `const q = ...`."""
    return OUTER.match(line) is not None


class _Scopes:
    """Which declaration a name belongs to. Code between two outer declarations is one scope: `e`, `s` and `id` in one
    function aren't the ones in another. A script that is indented as a whole is a single scope, which can only
    connect too much."""

    def __init__(self, lines: tuple[str, ...]):
        self.at: list[int] = []
        self.local: dict[int, set[str]] = {}
        n = 0
        for t in lines:
            n += _outer(t)
            self.at.append(n)
            inside = self.local.setdefault(n, set())
            for m in LOCAL.finditer(t):
                if m.start() and not t.startswith("export") or not _outer(t):
                    inside |= _names(m.group(1) or m.group(2))
            for m in [*ARROW_PARAMS.finditer(t), *FUNCTION_PARAMS.finditer(t)]:
                inside |= _names(m.group(1) or m.group(2) or "")

    def names(self, text: str, line: int) -> set[tuple[int, str]]:
        n = self.at[line]
        return {(n if x in self.local[n] else 0, x) for x in _names(text)}


@lru_cache(maxsize=64)
def _user_input_names(lines: tuple[str, ...], source: re.Pattern) -> tuple[_Scopes, frozenset] | None:
    """Names in the added lines of a page or script that user input flows into: assigned from it, looped over, a
    parameter of a callback on it, or a parameter of a function that is called with it. None: too much to read."""
    scopes = _Scopes(lines)
    flows: list[tuple[set, str, int]] = []      # names, the expression they are set from, its line
    params: dict[str, set] = {}
    for i, t in enumerate(lines):
        for m in FUNCTION.finditer(t):
            params.setdefault(m.group(1) or m.group(3) or m.group(6), set()).update(
                scopes.names(m.group(2) or m.group(4) or m.group(5) or m.group(7) or "", i))
        for m in STATE.finditer(t):
            params.setdefault(m.group(2), set()).update(scopes.names(m.group(1), i))
    calls = re.compile(r"(?<![\w$])(?<!function )(%s)\s*\(" % "|".join(map(re.escape, params))) if params else None
    size, function = 0, ""
    for i, t in enumerate(lines):
        if len(flows) > MOST_FLOWS or size > MOST_READ:
            return None
        before_line = len(flows)
        for m in FUNCTION.finditer(t):
            function = m.group(1) or m.group(3) or m.group(6)
        for m in RETURN.finditer(t) if function else ():
            flows.append(({(0, function)}, first_statement(statement_after(lines, i, m.end())), i))
        flows += [(scopes.names(m.group(1), i), m.group(2), i) for m in KEY.finditer(t)]
        for m in [*ASSIGN.finditer(t), *FOR_OF.finditer(t), *PUT.finditer(t)]:
            flows.append((scopes.names(m.group(1) or m.group(2), i), first_statement(statement_after(lines, i, m.end())), i))
        for m in [*ARROW_PARAMS.finditer(t), *FUNCTION_PARAMS.finditer(t)]:
            before = re.split(r"[;{}]", t[:m.start()])[-1]
            if before.strip().startswith("."):          # a chain: `new URLSearchParams(location.search)` is above
                before = " ".join(lines[max(0, i - 3):i]) + before
            flows.append((scopes.names(m.group(1) or m.group(2) or "", i), before, i))
        for m in calls.finditer(t) if calls else ():
            flows.append((params[m.group(1)], first_statement(statement_after(lines, i, m.end())), i))
        size += sum(len(text) for _, text, _ in flows[before_line:])
    reads = []
    for to, text, i in flows:
        if to:
            text = _without_escaped(text)
            reads.append((to, source.search(text) is not None, scopes.names(text, i)))
    found: set = set()
    while new := {n for to, direct, names in reads if direct or names & found for n in to} - found:
        found |= new
    return scopes, frozenset(found)


def reads_user_input(value: str, lines: list[str], line: int, source: re.Pattern) -> bool:
    """Whether user input (`source`) can be followed into `value`, an expression on `lines[line]`."""
    if len(value) > LONGEST or any(len(t) > LONGEST for t in lines):
        return True             # minified: names mean little there, and reading it would take long
    value = _without_escaped(value)
    if source.search(value):
        return True
    known = _user_input_names(tuple(lines), source)
    if known is None:
        return True
    scopes, found = known
    return bool(scopes.names(value, line) & found)
