"""JavaScript and TypeScript (Node, React, Vue scripts) rules, by pillar. See `langs/__init__.py` for how a
pack works.

Most JavaScript defects span lines (an effect with no cleanup, a catch that drops the error), so these rules
read each hunk as one text with strings, templates, regexes and comments blanked, and match brackets in it.
A construct that is cut off by the edge of the hunk is never reported: what looks missing may be just outside
the diff. Every rule was read against the replayed public pull requests; what did not hold up there (loose
equality, floating promises, index keys on static lists, `as unknown as`) was left out.
"""
from __future__ import annotations

import os
import re
from bisect import bisect_right
from collections.abc import Iterator

from .. import context as ctx
from ..models import FileChange, Severity
from . import CodeLine, FileView, Hit, LangRule

L, M, H = Severity.LOW, Severity.MEDIUM, Severity.HIGH
JS = frozenset({"javascript", "typescript", "vue"})
MINIFIED_LINE = 1500        # a longer line is a bundle or embedded data, not something a person reviews

_TOKEN = re.compile(r"""//[^\n]*|/\*|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`|"""
                    r"""(?<![\w)\]"'<])/(?![*/\s>])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*""")
_NOT_NL = re.compile(r"[^\n]")
_OPEN, _CLOSE = "([{", {")": "(", "]": "[", "}": "{"}
_CONTROL = re.compile(r"\b(if|for|while|switch|catch|with|await)\s*$")


def _flat(code: str) -> str:
    """`code` without what is inside brackets."""
    out, depth = [], 0
    for ch in code:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif not depth:
            out.append(ch)
    return "".join(out)


def _template_end(s: str, i: int) -> int:
    """Index after the backtick that closes the template starting at `i`, or -1. `${}` may nest templates."""
    open_braces = [0]            # per template we are in: 0 in its text, else the depth inside `${}`
    i += 1
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 1
        elif c == "`":
            if open_braces[-1]:
                open_braces.append(0)
            else:
                open_braces.pop()
                if not open_braces:
                    return i + 1
        elif not open_braces[-1]:
            if s.startswith("${", i):
                open_braces[-1] = 1
                i += 1
        elif c in "{}":
            open_braces[-1] += 1 if c == "{" else -1
        i += 1
    return -1


def mask(s: str) -> str:
    """Same length and line breaks, with comments, strings, templates and regexes blanked (quotes kept)."""
    out, pos = [], 0
    # a hunk can start in the middle of a block comment
    first_close = s.find("*/")
    if first_close >= 0 and "/*" not in s[:first_close]:
        pos = first_close + 2
        out.append(_NOT_NL.sub(" ", s[:pos]))
    while m := _TOKEN.search(s, pos):
        a, b, t = m.start(), m.end(), m.group(0)
        out.append(s[pos:a])
        if t == "`":
            b = _template_end(s, a)
            if b < 0:                                 # unclosed: cut by the hunk, blank only this line
                b = s.find("\n", a)
                b = len(s) if b < 0 else b
        elif t == "/*":
            b = s.find("*/", b)
            b = len(s) if b < 0 else b + 2
        elif t.startswith("//"):
            out.append(" " * (b - a))
            pos = b
            continue
        body = s[a:b]
        if t == "/*":
            out.append(_NOT_NL.sub(" ", body))
        elif len(body) < 2:
            out.append(body)
        else:
            out.append(body[0] + _NOT_NL.sub(" ", body[1:-1]) + body[-1])
        pos = b
    out.append(s[pos:])
    return "".join(out)


class Chunk:
    """One hunk as the file reads after the change: `code` is masked, `raw` is as written."""

    def __init__(self, lines: list[CodeLine]):
        self.lines = lines
        self.raw = "\n".join(l.raw for l in lines)
        self.code = mask(self.raw)
        self.starts, n = [], 0
        for l in lines:
            self.starts.append(n)
            n += len(l.raw) + 1
        self.pairs: dict[int, int] = {}
        stack: list[int] = []
        for m in re.finditer(r"[(){}\[\]]", self.code):
            c, i = m.group(0), m.start()
            if c in _OPEN:
                stack.append(i)
            elif stack and self.code[stack[-1]] == _CLOSE[c]:
                self.pairs[stack.pop()] = i
            elif len(stack) > 1 and self.code[stack[-2]] == _CLOSE[c]:   # one stray opener (JSX text, a cut)
                stack.pop()
                self.pairs[stack.pop()] = i

    def line(self, off: int) -> CodeLine:
        return self.lines[bisect_right(self.starts, off) - 1]

    def is_new(self, off: int) -> bool:
        l = self.line(off)
        return l.kind == "+" and not l.moved

    def find(self, rx: re.Pattern) -> Iterator[re.Match]:
        """Matches that start on a new line of the PR."""
        for m in rx.finditer(self.code):
            if self.is_new(m.start()):
                yield m

    def body(self, open_at: int) -> str | None:
        """The text between the bracket at `open_at` and its partner; None when the hunk cuts it."""
        end = self.pairs.get(open_at)
        return None if end is None else self.code[open_at + 1:end]

    def around(self, off: int) -> list[int]:
        """Openers of the brackets that enclose `off`, innermost first (closed ones only)."""
        return sorted((a for a, b in self.pairs.items() if a < off < b), reverse=True)

    def scope(self, off: int) -> int | None:
        """Where the function around `off` starts (its `{`, or the end of `=>` for an expression body)."""
        inner = off
        for o in self.around(off):
            arrow = None
            head = self.code[o + 1:inner]
            for m in re.finditer(r"=>", head):
                if not any(o < a < o + 1 + m.start() < b for a, b in self.pairs.items() if b < inner and a > o) \
                        and not re.search(r"[;,]", _flat(head[m.end():])):
                    arrow = o + 1 + m.end()
            if arrow is not None:
                return arrow
            if self.is_function(o):
                return o + 1
            inner = o
        return None

    def is_function(self, brace: int) -> bool:
        """Does this `{` open a function body (arrow, function, method), not a block or an object?"""
        if self.code[brace] != "{":
            return False
        before = self.code[max(0, brace - 300):brace].rstrip()
        if before.endswith("=>"):
            return True
        m = re.search(r"\)\s*(:\s*[\w<>\[\]|&., ]+)?$", before)
        if not m:
            return False
        close = brace - (len(self.code[max(0, brace - 300):brace]) - len(before)) - len(before) + m.start()
        opener = next((a for a, b in self.pairs.items() if b == close), None)
        return opener is not None and not _CONTROL.search(self.code[max(0, opener - 12):opener])


def chunks(view: FileView) -> list[Chunk]:
    """The file's hunks, parsed once for all rules. Bundles and minified files have none."""
    cached = vars(view).get("_js_chunks")
    if cached is None:
        minified = any(len(l.text) > MINIFIED_LINE for l in view.file.added)
        cached = [] if minified else [Chunk(h) for h in view.new_hunks if h]
        vars(view)["_js_chunks"] = cached
    return cached


def _statement(c: Chunk, off: int) -> bool:
    """Is `off` the first token of a statement, so the value of the expression is thrown away?"""
    before = c.code[:off].rstrip(" \t")
    if not before or before[-1] in ";{}":
        return True
    prev = before.rstrip()
    return before[-1] == "\n" and (not prev or prev[-1] in ";{}" or (
        (prev[-1] in ")\"'`]" or prev[-1].isalnum()) and
        not re.search(r"\b(return|await|void|yield|typeof|new|else|extends|in|of)$", prev)))


# -- quality: promises -------------------------------------------------------------------------------------
ASYNC_CB = re.compile(r"\.(forEach|filter|some|every|find|findIndex)\s*(?:<[^<>()]*>)?\(\s*async\b")
ASYNC_MAP = re.compile(r"(?m)^[ \t]*(await\s+)?[\w$.]+\.(?:map|flatMap)\(\s*async\b")
ASYNC_EXEC = re.compile(r"\bnew\s+Promise\s*(?:<[^()\n]{0,80}>)?\(\s*async\b")
EFFECT = re.compile(r"\b(useEffect|useLayoutEffect)\(\s*(async\b)?")


def async_callback(view: FileView) -> Iterator[Hit]:
    """An async function given to an API that ignores the promise it returns."""
    for c in chunks(view):
        for m in c.find(ASYNC_CB):
            if m.group(1) == "forEach":
                # high when something runs after the loop as if the work were done, not when the loop comes last
                open_at = c.code.index("(", m.start())
                body, end = c.body(open_at), c.pairs.get(open_at)
                early = body is not None and re.search(r"\bawait\b", body) and re.match(r"\s*;?\s*[\w$]", c.code[end + 1:])
                yield Hit(c.line(m.start()), "`forEach` does not wait for an async callback: the code after it runs "
                          "before the work is done, and a rejection is unhandled.", H if early else None)
            else:
                yield Hit(c.line(m.start()), f"`{m.group(1)}` gets a promise from its async callback, and a promise is "
                          "always truthy, so the check never says no.")
        for m in c.find(ASYNC_MAP):
            end = c.pairs.get(c.code.index("(", m.start()))
            first = m.end() - len(m.group(0).lstrip())
            if end is not None and _statement(c, first) and not re.match(r"\s*[.)\],]", c.code[end + 1:end + 40]):
                yield Hit(c.line(first), "`map` with an async callback returns an array of promises, and nothing waits "
                          "for them" + (" (`await` on an array waits for nothing)." if m.group(1) else "."))
        for m in c.find(ASYNC_EXEC):
            body = c.body(c.code.index("(", m.start()))
            if body is not None and not re.search(r"\btry\b", body):
                yield Hit(c.line(m.start()), "An error thrown in an async Promise executor is lost: the new promise "
                          "never settles and the caller waits forever.")
        for m in c.find(EFFECT):
            if m.group(2):
                yield Hit(c.line(m.start()), f"`{m.group(1)}` gets a promise from an async callback where React expects "
                          "a cleanup function, so the effect can never be cleaned up.")


CATCH = re.compile(r"\bcatch\s*(?:\(\s*([\w$]+)?[^(){}]*\)\s*)?\{")


THROW_NEW = re.compile(r"\bthrow\s+new\s+\w*(?:Error|Exception)\s*\(")


def lost_cause(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for m in CATCH.finditer(c.code):
            name, end = m.group(1), c.pairs.get(m.end() - 1)
            # raw text: the error may be used inside a template literal
            if not name or end is None or re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", c.raw[m.end():end]):
                continue
            for t in THROW_NEW.finditer(c.code, m.end(), end):
                if c.is_new(t.start()):
                    yield Hit(c.line(t.start()), f"The caught `{name}` is dropped: the new error says nothing about "
                              "what really failed, and its stack is lost.")


# -- quality: React ----------------------------------------------------------------------------------------
SETTER = re.compile(r"\bconst\s*\[\s*([\w$]+)\s*,\s*(set\w+)\s*\]\s*=\s*(?:React\.)?useState\b")
SUBSCRIBE = re.compile(r"\b(?:(\w+)(?:\.current)?\??\.)?(addEventListener|setInterval|new\s+(?:Mutation|Resize|"
                       r"Intersection)Observer|new\s+(?:WebSocket|EventSource))\b")


def _effects(c: Chunk) -> Iterator[tuple[re.Match, int, str, str | None]]:
    """(match, offset of the body, body, dependency list) of each effect written whole in this hunk."""
    for m in EFFECT.finditer(c.code):
        p = c.code.index("(", m.start())
        args = c.body(p)
        b = re.match(r"\s*(?:async\s*)?(?:\(\s*\)\s*=>|function\s*\w*\s*\(\s*\))\s*\{", args or "")
        body = c.body(p + b.end()) if b else None
        if body is not None:
            rest = args[c.pairs[p + b.end()] - p:].strip(" \t\r\n,")
            yield m, p + b.end() + 1, body, rest or None


def _setters(c: Chunk) -> set[str]:
    return {m.group(2) for m in SETTER.finditer(c.code)}


def effect_cleanup(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for _, at, body, _ in _effects(c):
            s = SUBSCRIBE.search(body)
            if not s or not c.is_new(at + s.start()):
                continue
            if re.search(r"removeEventListener|clearInterval|disconnect|\.close\(|abort|signal|\bonce\s*:\s*true|"
                         r"\breturn[ \t]*[\w(]", body):
                continue
            if s.group(1) and re.search(rf"\b(?:const|let)\s+{re.escape(s.group(1))}\s*=\s*(?:new\b|\w+\.create)", body):
                continue      # a listener on an object that lives only as long as the effect
            what = re.sub(r"\s+", " ", s.group(2))
            yield Hit(c.line(at + s.start()), f"This effect starts `{what}` and never stops it: every re-run and "
                      "unmount leaves another one running.")


def effect_no_deps(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        setters = _setters(c)
        for m, _, body, deps in _effects(c):
            if deps is not None or not c.is_new(m.start()) or re.search(r"\bif\s*\(", body):
                continue
            s = next((s for s in re.findall(r"\b(set[A-Z]\w*)\(", body) if s in setters), None)
            if s:
                yield Hit(c.line(m.start()), f"This effect has no dependency list and calls `{s}`: it runs after every "
                          "render, and its state change causes the next one.")


REQUEST_DEP = re.compile(r"(?i)(id|ids|slug|query|search|term|page|filters?|symbol|num|name|tab)$")


def effect_race(view: FileView) -> Iterator[Hit]:
    """The answer for the previous id can arrive last and overwrite the right one."""
    for c in chunks(view):
        setters = _setters(c)
        for m, at, body, deps in _effects(c):
            load = re.search(r"\bawait\s+([^;\n]+)|([\w$.]+\([^;\n]*\)|\([^;\n]*\))\s*\.then\(", body)
            if not load or not deps or not c.is_new(at + load.start()):
                continue
            if re.search(r"(?i)cancel|ignore|abort|signal|mounted|stale|active|alive|latest|\.current\b|return[ \t]*\(?\s*\(\s*\)\s*=>",
                         body):
                continue
            call = c.raw[at + load.start():at + load.end()]
            used = next((d for d in re.findall(r"[\w$.?]+", deps)
                         if REQUEST_DEP.search(d) and re.search(rf"(?<![\w$.]){re.escape(d)}(?![\w$])", call)), None)
            after = body[load.start():]
            if used and any(re.search(rf"\b{s}\b", after) for s in setters):
                yield Hit(c.line(m.start()), f"When `{used}` changes while the request is running, the older answer can "
                          "arrive last and replace the right one.")


MUTATE = r"\.(?:push|pop|shift|unshift|splice|sort|reverse|fill)\(|(?:\[[^\]\n]+\]|\.\w+)\s*(?:[-+*/]|\|\||&&|\?\?)?=(?![=>])"


def state_mutation(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for s in SETTER.finditer(c.code):
            name = re.escape(s.group(1))
            scope = next(iter(c.around(s.start())), None)
            end = c.pairs[scope] if scope is not None else len(c.code)
            for m in re.compile(rf"(?<![\w$.]){name}(?:{MUTATE})").finditer(c.code, s.end(), end):
                # a local copy or a parameter with the same name is not the state
                shadow = rf"\b(?:const|let|var)\s+(?:[{{\[][^}}\]\n]*)?{name}\b|[(,]\s*{name}\s*(?::[^(),]*)?[,)][^;\n]*=>|\b{name}\s*=>"
                if c.is_new(m.start()) and not re.search(shadow, c.code[s.end():m.start()]):
                    yield Hit(c.line(m.start()), f"`{s.group(1)}` is React state and this changes it in place: the "
                              "reference stays the same, so React may never render the change.")


def stale_state(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for s in SETTER.finditer(c.code):
            name, setter = re.escape(s.group(1)), re.escape(s.group(2))
            rx = re.compile(rf"\b{setter}\(\s*(?:[\[{{]\s*\.\.\.\s*{name}\b|{name}\s*[-+]\s*[\w.]+\s*\)|"
                            rf"{name}\.(?:concat|filter|map)\()")
            for m in c.find(rx):
                at = c.scope(m.start())
                if at is None or at < s.start():
                    continue
                if re.search(r"\b(?:setInterval|setTimeout)\(\s*(?:async\s*)?(?:\(\s*\)\s*=>|function\s*\(\s*\))\s*\{?$",
                             c.code[max(0, at - 80):at]):
                    yield Hit(c.line(m.start()), f"`{s.group(1)}` here is the value from when the timer was set, not the "
                              "current one, so updates in between are lost.", M)
                elif re.search(r"\bawait\b", c.code[at:m.start()]):
                    yield Hit(c.line(m.start()), f"`{s.group(1)}` was captured before the `await`, so a change made while "
                              "it waited is overwritten.")


HOOK = re.compile(r"(?<![\w$.])(?:React\.)?use(?:State|Effect|LayoutEffect|Memo|Callback|Ref|Reducer|Context|Id)\s*"
                  r"(?:<[^()\n]*>)?\(")
_IF_HEAD = re.compile(r"(\bif\s*\([^\n]*\)|\belse)\s*$")


def _early_return(c: Chunk, brace: int, off: int) -> bool:
    """Does the function opened at `brace` return under an `if` at its top level before `off`?"""
    for r in re.finditer(r"\breturn\b", c.code[brace + 1:off]):
        at = brace + 1 + r.start()
        inside = [o for o in c.around(at) if o > brace]
        if not inside and _IF_HEAD.search(c.code[brace + 1:at]) or \
                len(inside) == 1 and c.code[inside[0]] == "{" and _IF_HEAD.search(c.code[brace + 1:inside[0]]):
            return True
    return False


def conditional_hook(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for m in c.find(HOOK):
            for o in c.around(m.start()):
                if c.code[o] != "{":
                    continue
                if c.is_function(o):
                    if _early_return(c, o, m.start()):
                        yield Hit(c.line(m.start()), "This hook runs after an early return, so the number of hooks "
                                  "changes between renders and React throws.")
                    break
                if _IF_HEAD.search(c.code[:o][-300:]):
                    yield Hit(c.line(m.start()), "This hook is called inside a condition, so the number of hooks changes "
                              "between renders and React throws.")
                    break


MAP_JSX = re.compile(r"\.map\(\s*(?:\([^()]*\)|\w+)\s*=>\s*(?:\(\s*|\{\s*return\s*\(?\s*)?<([A-Za-z][\w.]*|(?=>))")
RANDOM_KEY = re.compile(r"\bkey=\{\s*(?:Math\.random|Date\.now|crypto\.randomUUID|uuid(?:v4)?|nanoid)\(")


def _tag(code: str, start: int) -> str | None:
    """The JSX opening tag at `start`, up to the first `>` that is not in braces or part of `=>`."""
    depth = 0
    for k in range(start, min(len(code), start + 4000)):
        ch = code[k]
        depth += (ch in "{(") - (ch in "})")
        if ch == ">" and depth == 0 and code[k - 1] != "=":
            return code[start:k]
    return None


def list_key(view: FileView) -> Iterator[Hit]:
    if view.lang == "vue":
        return
    for c in chunks(view):
        for m in c.find(MAP_JSX):
            lt = m.end() - len(m.group(1)) - 1
            tag = _tag(c.code, lt)
            if tag is not None and not re.search(r"\bkey\s*=|\{\s*\.\.\.", tag):
                what = "A fragment (`<>`) cannot take a `key`" if not m.group(1) else "This list item has no `key`"
                yield Hit(c.line(lt), f"{what}: React re-uses the wrong elements when the list changes.")
        for m in c.find(RANDOM_KEY):
            yield Hit(c.line(m.start()), "A new `key` on every render makes React throw the element away and build it "
                      "again: inputs lose focus and state is reset.")
        for s in SETTER.finditer(c.code):
            name, setter = re.escape(s.group(1)), re.escape(s.group(2))
            # an index is only wrong when items can be removed, reordered or put in front
            if not re.search(rf"\b{setter}\((?:\s*\(?\w+\)?\s*=>)?\s*(?:\w+\.(?:filter|toSorted|toSpliced)\(|"
                             rf"\[\s*\w[^\]\n]*,\s*\.\.\.)", c.code):
                continue
            for m in c.find(re.compile(rf"(?<![\w.]){name}\??\.map\(\s*\([^()]*,\s*(\w+)\s*(?::\s*number\s*)?\)\s*=>")):
                body = c.body(c.code.index("(", m.start())) or ""
                skip = m.end() - c.code.index("(", m.start()) - 1
                k = re.search(rf"\bkey=\{{\s*{m.group(1)}\s*\}}", body[skip:])
                if k and c.is_new(m.end() + k.start()):
                    yield Hit(c.line(m.end() + k.start()), f"Items can be removed from or added in front of "
                              f"`{s.group(1)}`, but the `key` is the index: state and animations then move to the "
                              "wrong item.", L)


# -- quality: data -----------------------------------------------------------------------------------------
FETCH = re.compile(r"\b(?:const|let)\s+(\w+)\s*(?::[^=\n]+)?=\s*await\s+fetch\(")


def _function_around(c: Chunk, off: int) -> int | None:
    return next((o for o in c.around(off) if c.is_function(o)), None)


def fetch_ok(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for m in c.find(FETCH):
            fn = _function_around(c, m.start())
            if fn is None:
                continue
            rest, name = c.code[m.end():c.pairs[fn]], re.escape(m.group(1))
            looked_at = rf"\b{name}\s*\??\.\s*(?:ok|status|statusText|headers)\b|[(,]\s*{name}\s*[,)]|=\s*{name}\s*[;\n]"
            if re.search(rf"\b{name}\s*\??\.\s*json\(\)", rest) and not re.search(looked_at, rest) and \
                    not re.search(r"\.\s*(?:errors?|message|success|ok|status)\b", rest):   # the body says it failed
                yield Hit(c.line(m.start()))


LOADING = re.compile(r"\b(set\w*(?:Loading|Pending|Submitting|Saving|Busy|Fetching|Deleting|Uploading|Sending)\w*)"
                     r"\(\s*true\s*\)")
# clients that return the error instead of throwing it
RETURNS_ERROR = re.compile(r"\{[^{}]*\berror\b[^{}]*\}\s*=\s*await|\bsupabase\b")


def loading_stuck(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for m in c.find(LOADING):
            fn = _function_around(c, m.start())
            if fn is None:
                continue
            rest = c.code[m.end():c.pairs[fn]]
            off = re.search(rf"\b{m.group(1)}\(\s*false\s*\)", rest)
            whole = c.code[fn:c.pairs[fn]]
            if off and re.search(r"\bawait\b", rest[:off.start()]) and \
                    not re.search(r"\b(?:try|finally|catch)\b", whole) and not RETURNS_ERROR.search(whole):
                yield Hit(c.line(m.start()), f"If the awaited call fails, `{m.group(1)}(false)` never runs and the "
                          "screen stays in its loading state.")


STORAGE = re.compile(r"\bJSON\.parse\(\s*(?:window\.)?(localStorage|sessionStorage)\.getItem\(")


def storage_parse(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for m in c.find(STORAGE):
            around = c.around(m.start())
            if around and not any(re.search(r"\btry\s*$", c.code[max(0, o - 10):o]) for o in around):
                yield Hit(c.line(m.start()), f"`JSON.parse` on `{m.group(1)}` throws when the stored text is damaged or "
                          "from an older version, and it fails again on every reload.")


LOCALHOST = re.compile(r"[`'\"]https?://(?:localhost|127\.0\.0\.1):\d+")
LOCAL_FILE = re.compile(r"(?i)config|script|example|demo|dev|mock|e2e|bench|server|proxy|(^|/)(docs?|tools)/|\.[mc]js$")


def localhost(view: FileView) -> Iterator[Hit]:
    if LOCAL_FILE.search(view.file.path):
        return
    for l in view.added:
        m = LOCALHOST.search(l.text)
        before = l.text[:m.start()] if m else ""
        if m and re.search(r"\b(?:fetch|axios(?:\.\w+)?|baseURL|\w*(?:API|URL|BASE)\w*\s*[:=])\W*$", before) and \
                not re.search(r"\|\||\?\?|\?|env|dev", before):
            yield Hit(l)


TODAY = re.compile(r"\bnew\s+Date\(\s*\)\.toISOString\(\)\s*\.(?:split\(\s*['\"].['\"]\s*\)\[0\]|"
                   r"(?:slice|substring)\(\s*0\s*,\s*10\s*\))")


def utc_today(view: FileView) -> Iterator[Hit]:
    if view.file.path.endswith((".tsx", ".jsx", ".vue")):       # on a server UTC is usually what is meant
        for c in chunks(view):
            for m in c.find(TODAY):
                yield Hit(c.line(m.start()))


# -- testing -----------------------------------------------------------------------------------------------
ONLY = re.compile(r"\b(?:describe|it|test|suite|context)(?:\.\w+)?\.only\s*(?:\.\w+)?\(|"
                  r"(?m:^)[ \t]*(?:fdescribe|fit)\(\s*['\"`]")


def only(view: FileView) -> Iterator[Hit]:
    if "fixture" not in view.file.path.lower():           # a test runner's own fixtures use it on purpose
        for c in chunks(view):
            for m in c.find(ONLY):
                yield Hit(c.line(m.end() - 1))


TEST_CALL = re.compile(r"(?m)^[ \t]*(?:it|test)(?:\.concurrent)?(\()\s*['\"`]")
EXPECT = re.compile(r"(?m)^[ \t]*(expect)\(")
CHECKS = re.compile(r"(?i)expect|assert|should|verify|check|throw|\bfail\b|\bt\.|snapshot|\bdone\b")


def _cases(c: Chunk) -> Iterator[tuple[int, int]]:
    """(offset of the `(`, offset of its `)`) of each new test case written whole in this hunk."""
    for m in c.find(TEST_CALL):
        end = c.pairs.get(m.start(1))
        if end is not None:
            yield m.start(1), end


ASYNC_QUERY = re.compile(r"(?m)^[ \t]*(?:(?:const|let)\s+(\w+)\s*=\s*(?=screen|within))?(waitFor|"
                         r"waitForElementToBeRemoved|(?:screen|within\([^()\n]*\))\.find(?:All)?By\w+)\(")


def unawaited(view: FileView) -> Iterator[Hit]:
    """The test ends before the check runs, so it passes whatever the check would say."""
    for c in chunks(view):
        for m in c.find(EXPECT):
            end = c.pairs.get(m.end() - 1)
            if end is not None and re.match(r"\s*\.\s*(?:resolves|rejects)\b", c.code[end + 1:]) and \
                    _statement(c, m.start(1)):
                yield Hit(c.line(m.start(1)), "`expect(...).resolves` / `.rejects` returns a promise and nothing waits "
                          "for it: the test passes before the check runs.")
        for m in c.find(ASYNC_QUERY):
            later = m.group(1) and re.search(rf"\bawait\s+{m.group(1)}\b|\breturn\s+{m.group(1)}\b", c.code[m.end():])
            if not later and _statement(c, m.end() - len(m.group(0).lstrip())):
                yield Hit(c.line(m.end() - 1), f"`{m.group(2)}` returns a promise and nothing waits for it, so the test "
                          "can end before the check runs.")
        for p, end in _cases(c):
            code = c.code[p + 1:end]
            then = re.search(r"(?m)^[ \t]*[\w$.]+\([^;\n]*\)\s*\.then\(", code)
            if then and re.search(r"\bexpect\(", c.body(p + then.end()) or "") and \
                    not re.search(r"\bdone\b|\bawait\b|\breturn\b|Promise|setTimeout|assertions", code):
                yield Hit(c.line(p + 1 + then.end() - 1), "The test does not wait for this promise: the `expect` in "
                          "`.then` runs after the test has already passed.")


QUERY_DEFINED = re.compile(r"\bexpect(\()\s*(?:screen|within\([^()\n]*\)|\w+)\.(queryBy\w+)\(")


def always_passes(view: FileView) -> Iterator[Hit]:
    if "fixture" in view.file.path.lower():
        return
    for c in chunks(view):
        for m in c.find(EXPECT):
            end = c.pairs.get(m.end() - 1)
            if end is not None and _statement(c, m.start(1)) and \
                    re.match(r"[ \t]*(?:;|\n\s*(?![\s.]))", c.code[end + 1:]):
                yield Hit(c.line(m.start(1)), "`expect(...)` without a matcher checks nothing.")
        for m in c.find(QUERY_DEFINED):
            end = c.pairs.get(m.start(1))
            if end and re.match(r"\s*\.\s*(?:toBeDefined\(\s*\)|not\s*\.\s*toBeUndefined\()", c.code[end + 1:]):
                yield Hit(c.line(m.start()), f"`{m.group(2)}` returns null when nothing is found, and null is defined: "
                          "this check passes for a missing element too.")
        for p, end in _cases(c):
            code = c.code[p + 1:end]
            if re.search(r"(?:=>|\))\s*\{\s*\}\s*,?\s*$", code) and not _IF_HEAD.search(
                    re.sub(r"\{\s*\w+\s*$", "", c.code[max(0, p - 200):p])):
                yield Hit(c.line(p), "This test case is empty, so it always passes.")
                continue
            k = CATCH.search(code)
            handler = c.body(p + k.end()) if k else None
            if handler and re.search(r"\b(?:expect|assert)", handler) and \
                    not CHECKS.search(code[:k.start()]) and not CHECKS.search(c.code[c.pairs[p + k.end()]:end]):
                yield Hit(c.line(p), "The only checks are in the `catch` block: when nothing throws, the test passes "
                          "without checking anything.")


def conditional_expect(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for p, end in _cases(c):
            for m in re.finditer(r"\bif\s*\(", c.code[p + 1:end]):
                at, close = p + 1 + m.start(), c.pairs.get(p + m.end())
                b = re.match(r"\s*\{", c.code[close + 1:end]) if close else None
                stop = c.pairs.get(close + b.end()) if b else None
                if stop is None or len([o for o in c.around(at) if o > p]) != 1:
                    continue                 # in a loop or callback the `if` may only pick the items to check
                if re.search(r"(?i)platform|env|browser|\bis[A-Z]", c.code[p + m.end():close]):
                    continue
                if re.search(r"\bexpect\(", c.code[close:stop]) and \
                        not CHECKS.search(c.code[p + 1:at] + c.code[stop:end]):
                    yield Hit(c.line(at))
                    break


SLEEP = re.compile(r"\bawait\s+(?:new\s+Promise\s*(?:<[^()\n]*>)?\(\s*\(?\s*(\w+)[^()\n]*\)?\s*=>\s*\{?\s*setTimeout\(\s*"
                   r"(?:\1|\(\)\s*=>\s*\1\([^()]*\))\s*,\s*([\d_]+)|"
                   r"(?:sleep|delay|\w+\.waitForTimeout)\(\s*([\d_]+)\s*\))")
# "give it time to do nothing" cannot be polled for
NOTHING = re.compile(r"\.not\b|\[\s*\]|\b0\b|null|false|undefined|Null|False|Undefined|doesNot|notEqual|notStrict|notDeep")
SETTLE = re.compile(r"(?i)//.*\b(not?|any|never|nothing|wrong|quiet)\b")


def sleep(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        cases = list(_cases(c))
        for m in c.find(SLEEP):
            case = next(((p, e) for p, e in cases if p < m.start() < e), None)
            if not case or int((m.group(2) or m.group(3)).replace("_", "") or 0) < 50 or \
                    re.search(r"\b(?:while|for|do)\b", c.code[case[0]:m.start()]) or \
                    sum(c.is_function(o) for o in c.around(m.start()) if o > case[0]) > 1:
                continue        # a polling loop, or the delay of a fake server
            before = c.raw[:m.start()].rstrip().split("\n")[-1]
            if SETTLE.search(before) or re.search(r"\bawait\s+(?:waitFor|until|waitUntil)\b", before):
                continue        # the result is there already: this waits to see that nothing follows
            check = re.search(r"\b(?:expect|assert)\b[^;]*?\)[^;\n]*", c.code[m.end():case[1]])
            if "waitForTimeout" in m.group(0) or check and not NOTHING.search(check.group(0)):
                yield Hit(c.line(m.start()))


MOCK = re.compile(r"\b(?:jest|vi)\.mock(\()\s*['\"]")


def mocks_subject(view: FileView) -> Iterator[Hit]:
    stem = re.sub(r"\.(?:test|spec)$", "", os.path.splitext(os.path.basename(view.file.path))[0])
    for c in chunks(view):
        for m in c.find(MOCK):
            path = re.match(r"['\"](\.{1,2}/[^'\"\n]+)['\"]", c.raw[m.end() - 1:])
            end = c.pairs.get(m.start(1))
            if path and end and stem != "index" and \
                    re.sub(r"\.[cm]?[jt]sx?$", "", path.group(1)).split("/")[-1] == stem and \
                    not re.search(r"importActual|requireActual|importOriginal|\bactual\b", c.code[m.end():end]):
                yield Hit(c.line(m.start()), f"The test replaces `{path.group(1)}`, the module it is named after, with a "
                          "mock: it checks the mock, not the code.")


READ_SOURCE = re.compile(r"\b(?:const|let)\s+(\w+)\s*(?::\s*string\s*)?=\s*(?:await\s+)?(?:\w+\.)*readFile(?:Sync)?(\()")
NOT_SOURCE = re.compile(r"(?i)te?mp|sandbox|\bout|dist|cwd|target|generated|build|fixture")


def source_text(view: FileView) -> Iterator[Hit]:
    """A test that searches the source file for text. One finding per file."""
    for c in chunks(view):
        for m in c.find(READ_SOURCE):
            end = c.pairs.get(m.start(2))
            args = c.raw[m.start(2):end] if end else ""
            if not re.search(r"\.(?:[cm]?[jt]sx?|vue)['\"`]", args) or NOT_SOURCE.search(args):
                continue
            name = re.escape(m.group(1))
            if re.search(rf"\bexpect\(\s*{name}\s*\)\s*\.(?:toContain|toMatch)\(|\bassert\.match\(\s*{name}\b",
                         c.code[end:]):
                yield Hit(c.line(m.start()))
                return


# -- risk --------------------------------------------------------------------------------------------------
def package_contract(view: FileView) -> Iterator[Hit]:
    """package.json fields that other packages build on."""
    if os.path.basename(view.file.path) != "package.json" or view.file.status == "added":
        return
    # a monorepo often makes the same change in every package: once is enough
    earlier = view.pr.files[:view.pr.files.index(view.file)]
    said = {l.text.strip() for f in earlier if os.path.basename(f.path) == "package.json" for l in f.removed}
    for h in view.hunks:
        text = "\n".join(l.raw for l in h)
        if re.search(r'"private"\s*:\s*true', text):
            continue
        published = re.search(r'"(?:files|publishConfig|unpkg|jsdelivr|exports|prepublishOnly|bin)"\s*:', text)
        kept = {l.raw.strip().rstrip(",") for l in h if l.kind != "-"}
        indent = min((len(m.group(1)) for l in h if (m := re.match(r'^(\s+)"[\w-]+"\s*:', l.raw))), default=2)
        key, seen = "", set()
        for l in h:
            if m := re.match(rf'^\s{{{indent}}}"([\w-]+)"\s*:', l.raw):
                key = m.group(1)
            if l.kind != "-" or key in seen or '"' not in l.raw or l.raw.strip().rstrip(",") in kept or \
                    l.raw.strip() in said:
                continue
            if key in ("exports", "bin", "engines", "peerDependencies") or \
                    published and key in ("main", "module", "types", "type"):
                seen.add(key)
                yield Hit(l, f"`{key}` in package.json changes: projects that install this package can stop resolving, "
                          "building or running it after an ordinary update.")


# -- documentation -----------------------------------------------------------------------------------------
JSDOC = re.compile(r"/\*\*(?:[^*]|\*(?!/))*\*/")
JSDOC_PARAM = re.compile(r"@param\s+(?:\{[^\n]*?\}\s+)?\[?([\w$]+)")
FUNCTION = re.compile(r"\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\*?\s*[\w$]*\s*(?:<[^()]*>)?\(|"
                      r"\s*(?:export\s+)?const\s+[\w$]+\s*=\s*(?:async\s*)?\(")


def param_drift(view: FileView) -> Iterator[Hit]:
    for c in chunks(view):
        for d in JSDOC.finditer(c.raw):
            f = FUNCTION.match(c.code, d.end()) if "@param" in d.group(0) else None
            args = c.body(f.end() - 1) if f else None
            if args is None or re.search(r"[{\[]|\.\.\.", args):       # destructured: any name is a fair label
                continue
            have = set(re.findall(r"[\w$]+", c.raw[f.end():f.end() + len(args)]))
            for m in JSDOC_PARAM.finditer(d.group(0)):
                off = d.start() + m.start(1)
                if m.group(1) not in have and (c.is_new(off) or c.is_new(f.end() - 1)):
                    yield Hit(c.line(off), f"`@param {m.group(1)}` does not match any parameter of the function below it.")


ENV = re.compile(r"\bprocess\.env\.([A-Z][A-Z0-9_]{3,})|\bimport\.meta\.env\.(VITE_\w+)")


def env_example(view: FileView) -> Iterator[Hit]:
    """A new required variable, in a PR that edits the example file but leaves the variable out."""
    examples = [f for f in view.pr.files if f.status != "deleted" and
                re.search(r"(^|/)\.?env[.\w-]*(example|sample|template|dist)$", f.path)]
    if not examples:
        return
    listed = "\n".join(h for f in examples for h in f.hunks)
    known = {n for f in view.pr.files for h in f.hunks for t in h.split("\n") if t[:1] != "+"
             for n in re.findall(r"[A-Z][A-Z0-9_]{3,}", t)} | {"NODE_ENV"}
    for l in view.added:
        for m in ENV.finditer(l.text):
            name = m.group(1) or m.group(2)
            optional = re.match(r"\s*(?:\|\||\?\?|[!=]==|\?(?!\.))", l.text[m.end():]) or \
                re.search(r"(?:\|\||\?\?|\bif\s*\(!?|Boolean\()\s*$", l.text[:m.start()])
            if not optional and name not in listed and name not in known:
                known.add(name)
                yield Hit(l, f"`{name}` is new and required, and this PR edits `{examples[0].path}` without listing it.")


EXPORTED = re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class)\s+([\w$]+)")


def undocumented_exports(f: FileChange, lang: str) -> list[CodeLine]:
    """New exported functions and classes with no JSDoc, in a file whose other exports have it.

    Used by the documentation pillar. Most JavaScript code (React components above all) documents nothing on
    purpose, so asking for it everywhere is noise; a gap in a file that does document its exports is not."""
    rows = [l for h in FileView(f, lang, False, None).new_hunks for l in [*h, None]]     # None: end of a hunk
    documented, missing = 0, []
    for i, l in enumerate(rows):
        m = EXPORTED.match(l.raw) if l else None
        if not m:
            continue
        above = i - 1
        while above >= 0 and rows[above] and rows[above].raw.strip().startswith("@"):      # decorators
            above -= 1
        prev = rows[above] if above >= 0 else None
        if prev is None:
            continue                                            # the line above is outside the diff
        if prev.raw.strip().endswith("*/"):
            documented += 1
        elif l.kind == "+":
            missing.append(l)
    return missing if documented else []


def _r(id: str, sev: Severity, check, msg: str, fix: str, **kw) -> LangRule:
    pillar = {"QUAL": "quality", "TEST": "testing", "RISK": "risk", "DOC": "documentation"}[id.split("-")[0]]
    return LangRule(id, pillar, kw.pop("langs", JS), sev, msg, fix, check=check,
                    where="tests" if pillar == "testing" else "code", **kw)


RULES: list[LangRule] = [
    _r("QUAL-JS-ASYNC-CALLBACK", M, async_callback, "Async callback given to an API that ignores its promise.",
       "Use `for (const x of xs) { await ... }` or `await Promise.all(xs.map(async ...))`. In an effect, define the "
       "async function inside and call it; in `new Promise`, drop the executor and return the async call."),
    _r("QUAL-JS-LOST-CAUSE", L, lost_cause, "The original error is dropped.",
       "Pass it on: `throw new Error(\"...\", { cause: err })`."),
    _r("QUAL-JS-EFFECT-CLEANUP", M, effect_cleanup, "Effect without cleanup.",
       "Return a cleanup function from the effect: `return () => window.removeEventListener(...)`, `clearInterval(id)`, "
       "`observer.disconnect()` or `socket.close()`."),
    _r("QUAL-JS-EFFECT-NO-DEPS", M, effect_no_deps, "Effect without a dependency list sets state.",
       "Add the dependency list (`[]` to run once), or compute the value during render."),
    _r("QUAL-JS-EFFECT-RACE", L, effect_race, "Answers can arrive out of order.",
       "Ignore outdated answers: set `let ignore = false`, check it before setting state, and "
       "`return () => { ignore = true }`; or pass an AbortSignal."),
    _r("QUAL-JS-STATE-MUTATION", M, state_mutation, "React state is changed in place.",
       "Make a copy: `setItems(prev => [...prev, item])`, `[...items].sort()`, `{ ...user, name }`."),
    _r("QUAL-JS-STALE-STATE", L, stale_state, "State is updated from an old value.",
       "Use the updater form: `setItems(prev => prev.filter(...))`, `setCount(c => c + 1)`."),
    _r("QUAL-JS-CONDITIONAL-HOOK", M, conditional_hook, "React hook called conditionally.",
       "Move the hook above the return or condition and put the condition inside it."),
    _r("QUAL-JS-LIST-KEY", M, list_key, "Wrong list key.",
       "Use an id from the data as `key`. For a fragment write `<Fragment key={...}>`."),
    _r("QUAL-JS-FETCH-OK", L, fetch_ok, "`fetch` does not throw on 404 or 500, and the response is read as if it "
       "worked: an error page or error body becomes data.",
       "Check it first: `if (!res.ok) throw new Error(`Request failed: ${res.status}`)`."),
    _r("QUAL-JS-LOADING-STUCK", L, loading_stuck, "The loading flag is not reset when the call fails.",
       "Reset the flag in `finally` and show the error in `catch`."),
    _r("QUAL-JS-STORAGE-PARSE", L, storage_parse, "Unguarded `JSON.parse` on stored data.",
       "Wrap it in try/catch and fall back to the default value."),
    _r("QUAL-JS-LOCALHOST", M, localhost, "The address of a development machine is written into the code: anywhere "
       "else this request fails.",
       "Read the base URL from configuration, for example `import.meta.env.VITE_API_URL` or `process.env.API_URL`.",
       limit=3),
    _r("QUAL-JS-UTC-TODAY", L, utc_today, "`toISOString()` gives the date in UTC: for part of the day users see "
       "yesterday's or tomorrow's date.",
       "Format the local date, for example `new Date().toLocaleDateString(\"en-CA\")` for YYYY-MM-DD."),
    _r("TEST-JS-ONLY", H, only, "`.only` is left in: the runner skips the other tests in this file, and the build "
       "stays green when they are broken.", "Remove `.only` so that every test runs."),
    _r("TEST-JS-UNAWAITED", M, unawaited, "The test does not wait for its check.",
       "Put `await` in front of it (or return the promise) and make the test function async."),
    _r("TEST-JS-ALWAYS-PASSES", M, always_passes, "This test cannot fail.",
       "Check the result: `expect(value).toBe(...)`, `await expect(run()).rejects.toThrow(...)`, or "
       "`expect(screen.getByText(...))` for an element that must be there."),
    _r("TEST-JS-CONDITIONAL-EXPECT", L, conditional_expect, "All checks sit inside an `if`: when the condition is "
       "false, the test passes without checking anything.",
       "Check the condition itself first (`expect(result.success).toBe(false)`), then check the details without `if`."),
    _r("TEST-JS-SLEEP", L, sleep, "A fixed wait makes the test slow, and flaky when the machine is slower.",
       "Wait for the result: `await waitFor(() => expect(...))`, `await expect(locator).toBeVisible()`, or use fake "
       "timers.", limit=3),
    _r("TEST-JS-MOCKS-SUBJECT", M, mocks_subject, "The test mocks the module it is supposed to test.",
       "Mock what the module depends on instead, or keep the real parts with `importActual` / `requireActual`."),
    _r("TEST-JS-SOURCE-TEXT", L, source_text, "The test searches the source file for text instead of running it: it "
       "breaks on a harmless rewrite and passes when the behaviour is wrong.",
       "Import the code, call it and check the result."),
    _r("RISK-JS-PACKAGE-CONTRACT", L, package_contract, "The package's public contract changes.",
       "If the package is published, say so in the changelog and choose the version bump for it (usually major).",
       langs=frozenset({"json"})),
    _r("DOC-JS-PARAM-DRIFT", L, param_drift, "JSDoc does not match the function.",
       "Update the `@param` lines, or move the comment to the function it describes."),
    _r("DOC-JS-ENV-EXAMPLE", L, env_example, "New environment variable is not in the example file.",
       "Add it to the example file with a short comment."),
]
