"""Java and Kotlin rules, by pillar. See `langs/__init__.py` for how a pack works.

What a JVM reviewer raises that javac and kotlinc let through: lost interrupts and causes, handles that stay
open, Spring annotations that do nothing where they are written, tests that cannot fail, applied migrations that
are edited. A rule covers Kotlin only where the same mistake can be written there. Everything that needs types is
limited to names where the answer is certain, because a wrong finding costs more than a missed one.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from .. import context as ctx
from ..models import Severity
from . import CodeLine, FileView, Hit, LangRule

JAVA = frozenset({"java"})
KOTLIN = frozenset({"kotlin"})
JVM = JAVA | KOTLIN


def _new(l: CodeLine) -> bool:
    return l.kind == "+" and not l.moved


def hunks(view: FileView) -> list[list[CodeLine]]:
    """The new hunks with the inside of text blocks (\"\"\"...\"\"\") blanked: SQL, JSON and sample code are data."""
    cached = view.__dict__.get("_jvm_hunks")
    if cached is None:
        cached = []
        for h in view.new_hunks:
            out, inside = [], False
            for l in h:
                parts = l.text.split('"""')
                if len(parts) > 1 or inside:
                    keep = [p if (k % 2 == 1) == inside else "" for k, p in enumerate(parts)]
                    inside ^= len(parts) % 2 == 0
                    l = replace(l, text='""'.join(keep))
                out.append(l)
            cached.append(out)
        view.__dict__["_jvm_hunks"] = cached
    return cached


def new_lines(view: FileView) -> Iterator[CodeLine]:
    for h in hunks(view):
        yield from (l for l in h if _new(l))


# ---------------------------------------------------------------------------------------------
# Blocks and methods, as far as the hunk shows them
@dataclass
class Block:
    lines: list[CodeLine]       # what is between the braces; the first and last line are cut at them
    whole: bool                 # the closing brace is in the hunk
    end: int                    # index of the line with the closing brace

    @property
    def text(self) -> str:
        return "\n".join(l.bare for l in self.lines)

    @property
    def commented(self) -> bool:
        return any("//" in l.raw or "/*" in l.raw or l.raw.lstrip().startswith("*") for l in self.lines)


def _block(h: list[CodeLine], i: int, col: int, reach: int = 3) -> Block | None:
    """The braces that open at or after column `col` of line `i`, before any `;` and within `reach` lines."""
    depth, out = 0, []
    for j in range(i, len(h)):
        t, start = h[j].bare, col if j == i else 0
        first = start
        for c in range(start, len(t)):
            if t[c] == "{":
                depth += 1
                if depth == 1:
                    first = c + 1
            elif t[c] == "}":
                depth -= 1
                if depth == 0:
                    out.append(replace(h[j], text=h[j].text[first:c]))
                    return Block(out, True, j)
                if depth < 0:
                    return None
            elif t[c] == ";" and depth == 0:
                return None
        if depth:
            out.append(replace(h[j], text=h[j].text[first:]))
        elif j - i >= reach:
            return None
    return Block(out, False, len(h)) if depth else None


@dataclass
class Method:
    head: list[CodeLine]        # from the line with the name to the end of the parameter list
    block: Block
    mods: str                   # modifiers and return type (Java), modifiers (Kotlin)
    name: str
    params: str
    notes: str                  # the annotations, on the lines above and on the same line

    @property
    def new(self) -> bool:
        """The method was written in this change (not a line or two edited in an existing one)."""
        code = [l for l in self.head + self.block.lines if l.text.strip()]
        return _new(self.head[0]) and sum(l.kind == "+" for l in code) >= 0.8 * len(code)


_NOTE = r"(?:@(?!interface\b)[\w.:]+(?:\([^()]*\))?\s+)*"
JAVA_METHOD = re.compile(r"^\s*(" + _NOTE + r")((?:[\w<>\[\],.?&]+\s+){1,12})(\w+)\s*\(")
NOT_A_METHOD = re.compile(r"\b(class|interface|enum|record|new|return|throw|else|assert|case|yield|instanceof|package|"
                          r"import)\b")
KOTLIN_FUN = re.compile(r"^\s*(" + _NOTE + r")((?:\w+\s+){0,8})fun\s+(?:<[^()]{0,120}?>\s*)?(?:[\w<>?,. *]{1,120}\.)?"
                        r"(\w+|`[^`]*`)\s*\(")
CONTROL = {"if", "for", "while", "switch", "catch", "synchronized", "try", "when", "super", "this"}


def _signature(h: list[CodeLine], i: int, lang: str) -> tuple[re.Match, str, int, int] | None:
    """(header match, parameter text, line and column where the parameter list ends) of the method on line i."""
    t = h[i].bare
    if "(" not in t:
        return None
    m = (KOTLIN_FUN if lang == "kotlin" else JAVA_METHOD).match(t)
    if not m or lang == "java" and (NOT_A_METHOD.search(m.group(2)) or m.group(3) in CONTROL):
        return None
    depth, params = 0, []
    for j in range(i, min(i + 40, len(h))):
        t = h[j].bare
        for c in range(m.end() - 1 if j == i else 0, len(t)):
            depth += (t[c] in "([") - (t[c] in ")]")
            if depth == 0:
                return m, "".join(params)[1:], j, c + 1
            params.append(t[c])
        params.append(" ")
    return None


def _notes_above(h: list[CodeLine], i: int) -> str:
    """The annotations directly above line i, including ones that spread over several lines."""
    out: list[str] = []
    depth = 0
    for l in reversed(h[max(0, i - 15):i]):
        t = l.bare.strip()
        if not t and l.raw.strip():
            continue                                    # a comment between the annotations
        depth += t.count(")") - t.count("(")
        if depth < 0 or not t or not depth and (not t.startswith("@") or t.endswith(("{", "}", ";"))):
            break
        out.append(t)
    return "\n".join(reversed(out))


def methods(view: FileView) -> list[Method]:
    cached = view.__dict__.get("_jvm_methods")
    if cached is not None:
        return cached
    out: list[Method] = []
    for h in hunks(view):
        for i in range(len(h)):
            got = _signature(h, i, view.lang)
            if not got:
                continue
            m, params, j, c = got
            rest = h[j].bare[c:]
            # an expression body has braces only when it is a call with a block: `= runTest {`
            if view.lang == "kotlin" and "{" not in rest and not rest.rstrip().endswith("=") and "=" in rest:
                continue
            block = _block(h, j, c, reach=1 if view.lang == "kotlin" else 4)
            if block:
                name = m.group(3) if m.group(3)[0] != "`" else h[i].raw[m.start(3) + 1:m.end(3) - 1]
                out.append(Method(h[i:j + 1], block, m.group(2), name, params, _notes_above(h, i) + "\n" + m.group(1)))
    view.__dict__["_jvm_methods"] = out
    return out


# ---------------------------------------------------------------------------------------------
# Quality: exceptions
CATCH_JAVA = re.compile(r"\bcatch\s*\(\s*(?:final\s+)?(\w[\w.]*(?:\s*\|\s*[\w.]+)*)\s+(\w+)\s*\)")
CATCH_KOTLIN = re.compile(r"\bcatch\s*\(\s*(?:@\w+\s*(?:\([^()]*\)\s*)?)?(\w+)\s*:\s*([\w.]+)\s*\)")
BROAD = {"Exception", "Throwable", "RuntimeException", "Error"}


@dataclass
class Catch:
    line: CodeLine
    types: set[str]
    var: str
    block: Block
    tried: str                  # the code between `try` and this clause, when it is visible

    @property
    def passes_on(self) -> bool:
        """The block uses the exception itself, not only its message."""
        text = "\n".join(l.text for l in self.block.lines)
        message = r"\s*\??\.\s*(getMessage\(\)|getLocalizedMessage\(\)|message\b|toString\(\))"
        return re.search(rf"\b{self.var}\b(?!{message})", text) is not None


def catches(view: FileView) -> Iterator[Catch]:
    """New catch clauses whose block is wholly visible."""
    kt = view.lang == "kotlin"
    for h in hunks(view):
        for i, l in enumerate(h):
            m = (CATCH_KOTLIN if kt else CATCH_JAVA).search(l.bare) if _new(l) else None
            block = _block(h, i, m.end()) if m else None
            if m and block and block.whole:
                types, var = (m.group(2), m.group(1)) if kt else m.groups()
                yield Catch(l, {t.strip().rpartition(".")[2] for t in types.split("|")}, var, block, _tried(h, i))


def _tried(h: list[CodeLine], i: int) -> str:
    for k in range(i, max(-1, i - 60), -1):
        t = re.search(r"\btry\b", h[k].bare)
        body = _block(h, k, t.end()) if t else None
        if body and body.end in (i, i - 1):
            return body.text
    return ""


CLEANUP = re.compile(r"\s*\w[\w.()?!]*\.\s*(close|cancel|disconnect|shutdown\w*|delete\w*|release)\(\s*\)\s*;?\s*")
QUIET_NAME = re.compile(r"(?i)^(_|ig|ignore\w*|unused|expected|swallow\w*|\w*ignored)$")


def empty_catch(view: FileView) -> Iterator[Hit]:
    """A comment in the block, or a variable called `ignored`, says that somebody decided. A failed `close()` has
    nothing left to save."""
    for c in catches(view):
        if c.types & BROAD and not c.block.text.strip() and not c.block.commented and "//" not in c.line.raw and \
                not QUIET_NAME.match(c.var) and not CLEANUP.fullmatch(c.tried):
            yield Hit(c.line)


LOG = r"(?:\w*[lL]og\w*|LOG\w*|Timber|System\.(?:out|err))"
LOG_STATEMENT = re.compile(LOG + r"(?:\(\))?\s*\.\s*\w+\s*\(|\w+\.printStackTrace\(|print(?:ln)?\(|log\w*\(")


def _only_logs(block: Block) -> bool:
    """Nothing in the block but log calls."""
    joined, depth, out = "", 0, []
    for ch in block.text:
        depth += (ch in "({[") - (ch in ")}]")
        if depth == 0 and (ch == ";" or ch == "\n" and joined.rstrip().endswith(")")):
            out.append(joined.strip())
            joined = ""
        else:
            joined += ch
    out.append(joined.strip())
    return all(LOG_STATEMENT.match(s) for s in out if s)


def interrupt_lost(view: FileView) -> Iterator[Hit]:
    for c in catches(view):
        if "InterruptedException" in c.types and not c.block.commented and "//" not in c.line.raw and \
                "interrupt" not in c.block.text.replace("InterruptedException", "") and _only_logs(c.block):
            yield Hit(c.line)


LOSES = BROAD | {"IOException", "UncheckedIOException", "SQLException", "ExecutionException", "GeneralSecurityException",
                 "InvocationTargetException", "ReflectiveOperationException"}
# these carry a message for whoever sent the input; the cause would only repeat it
FOR_THE_CALLER = re.compile(r"(?i)BadRequest|NotFound|Rest|WebApplication|ErrorResponse|ResponseStatus|Usage|Assertion|"
                            r"Valid|Violation|IllegalArgument|Requeue|^ParseException")


def lost_cause(view: FileView) -> Iterator[Hit]:
    """`throw new X("...")` in a catch of a type that can mean many things, with the caught one left out."""
    for c in catches(view):
        if not c.types & LOSES or c.block.commented or QUIET_NAME.match(c.var):
            continue
        if c.passes_on:
            continue
        for l in c.block.lines:
            m = re.search(r"\bthrow\s+(?:new\s+)?([A-Z][\w.]*)\s*\(", l.bare)
            if m and _new(l) and not FOR_THE_CALLER.search(m.group(1)):
                yield Hit(l, f"`{c.var}` is not passed to `{m.group(1)}`: the log will not show what really failed or "
                             "where.")
                break


def _args(h: list[CodeLine], i: int, col: int) -> list[str] | None:
    """The top-level arguments of the call whose `(` ends at column `col` of line i, strings kept."""
    depth, args, cur = 1, [], ""
    for j in range(i, min(i + 12, len(h))):
        bare, text = h[j].bare, h[j].text
        for c in range(col if j == i else 0, len(bare)):
            ch = bare[c]
            depth += (ch in "([{") - (ch in ")]}")
            if depth == 0:
                return [a.strip() for a in [*args, cur] if a.strip()]
            if ch == "," and depth == 1:
                args.append(cur)
                cur = ""
            else:
                cur += text[c]
        cur += " "
    return None


LOGGER = re.compile(r"\b(?:log|logger|LOG|LOGGER|_log|_logger)\s*\.\s*(trace|debug|info|warn|error)\s*\(")
LITERAL = re.compile(r'^"(?:\\.|[^"\\])*"(?:\s*\+\s*"(?:\\.|[^"\\])*")*$')


def log_arguments(view: FileView) -> Iterator[Hit]:
    """Too many arguments are left alone: the last one is usually the exception."""
    for h in hunks(view):
        for i, l in enumerate(h):
            m = LOGGER.search(l.bare) if _new(l) else None
            args = _args(h, i, m.end()) if m else None
            # a lambda, an array or a spread stands for any number of values
            if not args or not LITERAL.match(args[0]) or any("->" in a or a.startswith(("new Object[", "*", "{"))
                                                             for a in args[1:]):
                continue
            holes, given = len(re.findall(r"(?<!\\)\{\}", args[0])), len(args) - 1
            if holes > given and not (given == 1 and re.search(r"(?i)arg|param|array|values", args[1])):
                yield Hit(l, f"The message has {holes} `{{}}` but gets {given} argument{'s' * (given != 1)}: the log "
                             "shows a literal `{}`, or the values in the wrong places.")


def message_only(view: FileView) -> Iterator[Hit]:
    """`log.error("... " + e.getMessage())` in a catch-all, where any exception type can arrive."""
    for c in catches(view):
        if not c.types & BROAD:
            continue
        text = "\n".join(l.text for l in c.block.lines)
        if c.passes_on or "throw" in text:
            continue
        for l in c.block.lines:
            if _new(l) and re.search(r"\b\w*(?:log|logger|LOG|LOGGER|Log)\s*\.\s*(?:error|severe|e)\s*\(",
                                     l.bare) and re.search(rf"\b{c.var}\s*\??\.", text):
                yield Hit(l)
                break


def print_stack_trace(view: FileView) -> Iterator[Hit]:
    """A program that reports to its own console (`System.err`, an exit code) prints on purpose."""
    for h in hunks(view):
        for i, l in enumerate(h):
            m = re.search(r"\b(\w+)\.printStackTrace\(\s*\)", l.bare) if _new(l) else None
            if m and not re.search(r"System\.(err|exit)|exitCode|exitProcess", "\n".join(
                    x.bare for x in h[max(0, i - 2):i + 3])):
                yield Hit(l, f"`{m.group(1)}.printStackTrace()` writes to stderr past the logger: no level, no "
                             "context, and log search or alerts may never see it.")


def stack_trace_lost(view: FileView) -> Iterator[Hit]:
    yield from message_only(view)
    yield from print_stack_trace(view)


# ---------------------------------------------------------------------------------------------
# Quality: equality
def equals_without_hash(view: FileView) -> Iterator[Hit]:
    """Only in a new file, where the whole class is visible. A parent class may have the `hashCode` that fits."""
    if view.file.status != "added":
        return
    text = "\n".join(l.text for h in hunks(view) for l in h)
    if "hashCode" in text or "@EqualsAndHashCode" in text:
        return
    if re.search(r"\bextends\b|\brecord\s+\w+\s*[(<]|\bdata class\b|\binterface\s+\w", text) or \
            view.lang == "kotlin" and re.search(r"\bclass\b[^{=]*\)\s*:|\bclass\s+\w+\s*:", text):
        return
    for l in new_lines(view):
        if re.search(r"\bboolean\s+equals\s*\(\s*(?:final\s+)?(?:@\w+\s+)?Object\s+\w+|"
                     r"\boverride\s+(?:operator\s+)?fun\s+equals\s*\(", l.bare):
            yield Hit(l)
            return


# ---------------------------------------------------------------------------------------------
# Quality: Spring proxies
PROXIED = re.compile(r"@(Transactional|Async|Cacheable|CacheEvict|CachePut|Retryable)\b")


def proxy_bypassed(view: FileView) -> Iterator[Hit]:
    """Spring applies these annotations in a proxy around the bean. A private method, and a call from inside the
    same object, never pass through it."""
    text = "\n".join(l.text for h in hunks(view) for l in h)
    # Micronaut and Quarkus weave the same annotations into the class itself
    if re.search(r"(?i)aspectj|io\.micronaut|io\.quarkus|jakarta\.ejb|javax\.ejb", text):
        return
    found = methods(view)
    marked = {}
    for m in found:
        p = PROXIED.search(m.notes)
        if not p:
            continue
        if re.search(r"\bprivate\b", m.mods):
            at = m.head[0].number
            if _new(m.head[0]) or any(PROXIED.search(l.bare) and 0 < at - l.number <= 4 for l in new_lines(view)):
                yield Hit(m.head[0], f"`@{p.group(1)}` on the private method `{m.name}` has no effect: Spring applies it "
                                     "in a proxy that private calls never pass through.")
        else:
            marked[m.name] = p.group(1)
    # calls: only in a new file with one class, where it is certain which object the method belongs to
    classes = re.findall(r"^\s*(?:[\w@]+\s+){0,8}(?:class|object)\s+\w", text, re.M)
    if view.file.status != "added" or "org.springframework" not in text or len(classes) != 1:
        return
    whole_class = PROXIED.search("\n".join(_notes_above(h, i) for h in hunks(view) for i, l in enumerate(h)
                                           if re.search(r"\bclass\s+\w", l.bare)))
    for name, note in marked.items():
        if sum(m.name == name for m in found) > 1 or note == "Transactional" and whole_class:
            continue
        for m in found:
            if m.name == name or note == "Transactional" and "@Transactional" in m.notes:
                continue
            for l in m.block.lines:
                if _new(l) and re.search(rf"(?<![\w.])(?:this\.)?{name}\s*\(", l.bare):
                    yield Hit(l, f"`{name}` is called on the same object, so its `@{note}` does nothing here: the call "
                                 "does not pass through the Spring proxy.")
                    break


# ---------------------------------------------------------------------------------------------
# Testing
TEST_NOTE = re.compile(r"@(?:Test|ParameterizedTest|RepeatedTest|Theory)\b")


def _tests(view: FileView) -> Iterator[Method]:
    for m in methods(view):
        if TEST_NOTE.search(m.notes):
            yield m


SELF_COMPARE = re.compile(r"\bassert(?:Equals|ArrayEquals|IterableEquals)\(\s*(\w+(?:\(\))?(?:\.\w+(?:\(\))?)+)\s*,\s*\1"
                          r"\s*[,)]|\bassertThat\(\s*(\w+(?:\(\))?(?:\.\w+(?:\(\))?)+)\s*\)\s*\.\s*isEqualTo\(\s*\2\s*\)")


def self_compare(view: FileView) -> Iterator[Hit]:
    """`assertEquals(a, a)` tests an `equals` method and `assertSame(x.get(), x.get())` a cached value. The same
    getter on both sides of an equality is a slip."""
    for m in _tests(view):
        if re.search(r"(?i)equal|same|reflex|hash|identity|compar|singleton|cache|stable|idempot", m.name):
            continue
        for l in m.block.lines:
            c = SELF_COMPARE.search(l.bare) if _new(l) else None
            if c and "getInstance" not in c.group(0):
                yield Hit(l, f"Compares `{c.group(1) or c.group(2)}` with itself: this assertion cannot fail.")


def failure_caught(view: FileView) -> Iterator[Hit]:
    """`fail()` and assertions throw AssertionError. A catch of Throwable or Error around them that does not look
    at what it caught turns the failure into a pass."""
    for h in hunks(view):
        for i, l in enumerate(h):
            t = re.search(r"\btry\b", l.bare)
            body = _block(h, i, t.end()) if t else None
            if not body or not body.whole:
                continue
            rx = CATCH_KOTLIN if view.lang == "kotlin" else CATCH_JAVA
            at = next((k for k in range(body.end, min(body.end + 2, len(h))) if rx.search(h[k].bare)), None)
            if at is None:
                continue
            m = rx.search(h[at].bare)
            kind = m.group(2 if view.lang == "kotlin" else 1)
            types = {x.strip().rpartition(".")[2] for x in kind.split("|")}
            handler = _block(h, at, m.end())
            if types & {"Throwable", "Error", "AssertionError"} and handler and handler.whole and \
                    any(_new(x) for x in [h[at], *body.lines]) and \
                    re.search(r"(?<![\w.])(?:Assert(?:ions)?\.)?(?:fail|assert[A-Z]\w*)\s*\(", body.text) and \
                    not re.search(r"\b(return|break)\b", body.text) and _only_logs(handler):      # a retry loop
                yield Hit(h[at], f"This catch also swallows the failed assertion (an AssertionError is a `{kind}`), so "
                                 "the test always passes.")


VALUE = r"(?:\"[^\"]*\"|-?\d[\w.]*|true|false|null)"
SWAPPED = re.compile(r"(?<![\w.])(?:Assert(?:ions)?\.)?assertEquals\(\s*(?!" + VALUE + r"\s*,)((?:[a-z]\w*)(?:\.\w+|\(\))*)"
                     r"\s*,\s*" + VALUE + r"\s*\)")


def swapped(view: FileView) -> Iterator[Hit]:
    """TestNG has (actual, expected), so a file that may use it is left alone. One per file says it."""
    text = "\n".join(l.text for h in view.new_hunks for l in h)
    if "testng" in text or view.lang == "java" and not re.search(r"import .*\b(junit|kotlin\.test)\b", text):
        return
    for l in new_lines(view):
        m = SWAPPED.search(l.bare)
        if m and not re.match(r"(?i)expect", m.group(1)):
            yield Hit(l)


def dangling(view: FileView) -> Iterator[Hit]:
    """`assertThat(x);` returns an object that nobody asks anything."""
    for h in hunks(view):
        for i, l in enumerate(h):
            m = re.match(r"\s*(?:Assertions\.|Truth\.)?assertThat\s*\(", l.bare) if _new(l) else None
            if not m or not l.bare.rstrip().endswith(");"):
                continue
            t, depth = l.bare.rstrip(), 1
            for c in range(m.end(), len(t)):
                depth += (t[c] in "([{") - (t[c] in ")]}")
                if depth == 0:
                    break
            args = _args(h, i, m.end())
            if depth == 0 and c == len(t) - 2 and args and len(args) == 1:
                yield Hit(l, "`assertThat(...)` alone checks nothing: the assertion is missing after it.")


def cannot_fail(view: FileView) -> Iterator[Hit]:
    yield from self_compare(view)
    yield from failure_caught(view)
    yield from dangling(view)


# ---------------------------------------------------------------------------------------------
# Risk
FLYWAY = re.compile(r"(^|/)V\d[\d._]*__[^/]+\.sql$")


def _edits_migration(f) -> bool:
    if f.status == "renamed" and f.old_path and FLYWAY.search(f.old_path):
        # moving the folder is fine; another version, name or content is not
        return f.old_path.rpartition("/")[2] != f.path.rpartition("/")[2] or bool(f.added or f.removed)
    return f.status == "modified" and FLYWAY.search(f.path) is not None and bool(f.added or f.removed)


def migration_edited(view: FileView) -> Iterator[Hit]:
    """Flyway runs a versioned migration once and stores its checksum, comments included. One finding per PR: the
    same change is often made in a folder per database."""
    edited = [f for f in view.pr.files if _edits_migration(f) and not ctx.is_test(f.path)]
    if not edited or edited[0] is not view.file:
        return
    f = view.file
    name = (f.old_path if f.status == "renamed" and f.old_path else f.path).rpartition("/")[2]
    more = f" (and {len(edited) - 1} more)" if len(edited) > 1 else ""
    yield Hit(None, f"The existing migration `{name}`{more} is {'renamed' if f.status == 'renamed' else 'edited'}: a "
                    "database that has already run it does not get the change, and Flyway refuses to start because the "
                    "stored checksum or version no longer matches.")


MAPPING = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\s*\(((?:[^()\"]|\"[^\"]*\")*)\)?")
NOT_A_PATH = re.compile(r"\b(?:produces|consumes|params|headers|name|version)\s*=\s*(?:\{[^}]*\}|\[[^\]]*\]|\"[^\"]*\"|[\w.]+)")


def _routes(lines) -> dict[tuple[str, str], tuple[object, str]]:
    """(verb, path) -> line. Names and patterns of path variables do not change the URL a client calls."""
    out: dict[tuple[str, str], tuple[object, str]] = {}
    for l in lines:
        for m in MAPPING.finditer(l.text):
            verb = re.search(r"RequestMethod\.(\w+)", m.group(2)) if m.group(1) == "Request" else None
            verb = verb.group(1) if verb else "" if m.group(1) == "Request" else m.group(1).upper()
            for path in re.findall(r'"([^"]*)"', NOT_A_PATH.sub("", m.group(2))):
                key = re.sub(r"\{[^}]*\}", "{}", path).strip("/")
                if key:
                    out.setdefault((verb, key), (l, path))
    return out


def route_removed(view: FileView) -> Iterator[Hit]:
    """An endpoint whose path appears nowhere in the PR's new code."""
    here = _routes(view.removed)
    # in a Feign or HTTP-interface client the same annotations describe calls, not endpoints
    if not here or any(re.search(r"@FeignClient|HttpExchange", l.raw) for h in view.hunks for l in h) or \
            re.search(r"(Client|Api|Feign)\.(java|kt)$", view.file.path):
        return
    kept: set[tuple[str, str]] = set()
    for f in view.pr.files:
        if f.path.endswith((".java", ".kt")) and f.status != "deleted":
            new = _routes(f.added)
            # `@GetMapping("/users/{id}")` may now be a class-level "/users" and a "/{id}" on the method
            kept |= set(new) | {(verb, f"{prefix}/{path}") for v, prefix in new if not v for verb, path in new}
    gone = [v for k, v in here.items() if k not in kept and ("", k[1]) not in kept]
    if gone:
        names = ", ".join(f"`{l.text.strip()[:60]}`" for l, _ in gone[:3]) + (" ..." if len(gone) > 3 else "")
        yield Hit(None, f"Removes or renames {len(gone)} HTTP route(s): {names}. Clients that call them get 404.")


# ---------------------------------------------------------------------------------------------
# Documentation
def stale_param_doc(view: FileView) -> Iterator[Hit]:
    """`@param x` for a parameter the method below does not have."""
    for h in hunks(view):
        i = 0
        while i < len(h):
            if not h[i].raw.lstrip().startswith("/**"):
                i += 1
                continue
            end = next((k for k in range(i, len(h)) if "*/" in h[k].raw), None)
            if end is None:
                break
            doc, i = h[i:end + 1], end + 1
            if next((l.raw.lstrip() for l in h[end + 1:] if l.raw.strip()), "").startswith("/**"):
                continue                                # two comments in a row: this one has lost its method
            at, depth = end + 1, 0
            while at < len(h):                          # over the annotations
                t = h[at].bare.strip()
                if not (depth or not t and h[at].raw.strip() or
                        t.startswith("@") and not _signature(h, at, view.lang)):
                    break
                depth += t.count("(") - t.count(")")
                at += 1
            got = _signature(h, at, view.lang) if at < len(h) else None
            if not got:
                continue
            m, params, j, _ = got
            if not any(l.kind == "+" for l in [*doc, *h[at:j + 1]]):
                continue
            known = params + " " + (h[at].bare if view.lang == "kotlin" else "")
            for l in doc:
                p = re.match(r"\s*(?:/\*)?\*+\s*@param\s+\[?(\w+)", l.raw)
                if p and not re.search(rf"\b{p.group(1)}\b", known):
                    yield Hit(l if l.kind == "+" else h[at], f"The comment documents a parameter `{p.group(1)}` that "
                                                             f"`{m.group(3)}` does not have.")
                    break


# ---------------------------------------------------------------------------------------------
RULES: list[LangRule] = [
    LangRule("QUAL-JAVA-EMPTY-CATCH", "quality", JVM, Severity.MEDIUM,
             "Empty catch-all: every failure here disappears without a trace, including bugs.",
             "Catch the exception you expect, log the rest, or write down why ignoring it is safe.",
             check=empty_catch, limit=5),
    LangRule("QUAL-JAVA-INTERRUPT", "quality", JVM, Severity.MEDIUM,
             "The interrupt is swallowed: catching InterruptedException clears the flag, so the thread carries on "
             "and a shutdown or cancel request is lost.",
             "Call `Thread.currentThread().interrupt()` and stop, or let the exception through.",
             check=interrupt_lost, limit=5),
    LangRule("QUAL-JAVA-LOST-CAUSE", "quality", JVM, Severity.LOW, "The original exception is dropped.",
             "Pass the caught exception as the cause: `throw new XException(\"...\", e);`.", check=lost_cause, limit=3),
    LangRule("QUAL-JAVA-LOG-EXCEPTION", "quality", JVM, Severity.LOW,
             "Logs only the exception's message: the type, stack trace and causes are lost, and the message is often "
             "null.",
             "Pass the exception itself as the last argument: `log.error(\"...\", e);`.",
             check=stack_trace_lost, limit=3),
    LangRule("QUAL-JAVA-LOG-ARGS", "quality", JVM, Severity.LOW, "Log message with fewer arguments than `{}`.",
             "Pass one argument per `{}`; an exception goes last, without a `{}` of its own.",
             check=log_arguments, where="any"),
    LangRule("QUAL-JAVA-EQUALS-HASHCODE", "quality", JVM, Severity.MEDIUM,
             "`equals` without `hashCode`: equal objects get different hashes, so HashMap and HashSet do not find "
             "them.",
             "Override `hashCode` over the same fields, or use a record or data class.", check=equals_without_hash),
    LangRule("QUAL-JAVA-SPRING-PROXY", "quality", JVM, Severity.MEDIUM, "Spring annotation without effect.",
             "Move the method to another bean and call it there, or annotate the public method that callers use.",
             check=proxy_bypassed, limit=5),
    LangRule("TEST-JAVA-CANNOT-FAIL", "testing", JVM, Severity.MEDIUM, "This check cannot fail.",
             "Compare the result with an independent expected value, and use `assertThrows` for expected failures.",
             check=cannot_fail, where="tests"),
    LangRule("TEST-JAVA-SWAPPED", "testing", JVM, Severity.LOW,
             "`assertEquals` takes the expected value first: when this fails, the message says the opposite of what "
             "happened.",
             "Swap the arguments: `assertEquals(expected, actual)`.", check=swapped, where="tests", limit=1),
    LangRule("RISK-JAVA-MIGRATION-EDITED", "risk", frozenset({"sql"}), Severity.HIGH, "Applied migration edited.",
             "Put the change in a new migration with the next version. Edit in place only if no shared database has "
             "run this one.", check=migration_edited),
    LangRule("RISK-JAVA-ROUTE-REMOVED", "risk", JVM, Severity.MEDIUM, "HTTP route removed.",
             "Keep the old route for one release (a mapping takes several paths), or say in the PR that its clients "
             "have moved.", check=route_removed),
    LangRule("DOC-JAVA-PARAM-MISMATCH", "documentation", JVM, Severity.LOW, "Doc comment and signature disagree.",
             "Update the `@param` tags to match the parameters.", check=stale_param_doc, where="any", limit=5),
]
