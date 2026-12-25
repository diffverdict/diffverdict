"""C# / .NET rules, by pillar. See `langs/__init__.py` for how a pack works.

What a .NET reviewer raises that the compiler lets through: async misuse, lost exceptions, resources
created per call, EF Core migrations that lose data, enum values that shift, tests that prove nothing.
Everything that needs types (is this a Task? does this class implement IDisposable?) is limited to names
where the answer is certain, because a wrong finding costs more than a missed one.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from ..models import Severity
from . import CodeLine, FileView, Hit, LangRule

CS = frozenset({"csharp"})

# ---------------------------------------------------------------------------------------------
# Methods, as far as the hunk shows them
_NOT_A_TYPE = (r"(?:return|new|else|throw|await|yield|if|for|foreach|while|switch|using|lock|catch|case|when|goto|do|"
               r"try|var|class|interface|struct|enum|record|delegate|event|namespace|out|in|is|as|where|get|set)\b")
METHOD = re.compile(r"^\s*(?:\[[^\]]*\]\s*)*(?=[\w(])(?!" + _NOT_A_TYPE + r")((?:[\w<>\[\],.?():]+\s+)+)(~?[\w.]+)\s*"
                    r"(?:<[^()]{0,80}>)?\s*\(")
_TYPE_WORD = re.compile(r"\b(class|interface|struct|enum|record|delegate|event|new|return|await|throw|using|else|"
                        r"in|out|is|as|when|case)\b|=")
ATTRIBUTE = re.compile(r"^\s*\[(?!assembly:|module:)[^\]]")


@dataclass
class Method:
    head: list[CodeLine]        # from the line with the name to the end of the parameter list
    body: list[CodeLine]        # what follows, up to the closing brace or the end of the hunk
    mods: str                   # everything before the name: modifiers and return type
    name: str
    params: str
    attrs: list[CodeLine]       # attribute lines directly above
    whole: bool                 # the closing brace (or the `;` of an expression body) is in the hunk

    @property
    def is_async(self) -> bool:
        return re.search(r"\basync\b", self.mods) is not None

    @property
    def new(self) -> bool:
        """The method was written in this change (not a line or two edited in an existing one)."""
        code = [l for l in self.head + self.body if l.text.strip()]
        return sum(l.kind == "+" for l in code) >= 0.8 * len(code)


def methods(view: FileView) -> list[Method]:
    """The methods whose header is visible in a hunk, read by balancing brackets on string-free code."""
    cached = view.__dict__.get("_cs_methods")
    if cached is not None:
        return cached
    out: list[Method] = []
    for h in view.new_hunks:
        for i, l in enumerate(h):
            if "(" not in l.text:
                continue
            m = METHOD.match(l.bare)
            if not m or _TYPE_WORD.search(m.group(1)):
                continue
            got = _read_method(h, i, m)
            if got:
                out.append(got)
    view.__dict__["_cs_methods"] = out
    return out


def _read_method(h: list[CodeLine], i: int, m: re.Match) -> Method | None:
    depth, params, end = 0, [], None
    for j in range(i, min(i + 40, len(h))):
        t = h[j].bare
        for c in range(m.end() - 1 if j == i else 0, len(t)):
            ch = t[c]
            depth += (ch in "([") - (ch in ")]")
            if depth == 0 and ch in ")]":
                end = (j, c)
                break
            params.append(ch)
        if end:
            break
        params.append(" ")
    if not end:
        return None
    j, c = end
    rest = h[j].bare[c + 1:].strip()
    after = rest or next((x.bare.strip() for x in h[j + 1:j + 6] if x.text.strip()), "")
    if after and not re.match(r"(\{|=>|:|where\b)", after):      # `;` = abstract, interface member or a call
        return None
    body: list[CodeLine] = []
    depth, arrow, opened, whole = 0, False, False, False
    for k in range(j, len(h)):
        t = h[k].bare if k > j else h[k].bare[c + 1:]
        if k > j:
            body.append(h[k])
        elif rest and rest not in {"{", "=>"}:
            body.append(CodeLine(h[k].kind, h[k].number, h[k].text[c + 1:], h[k].raw, h[k].moved))
        if not opened and "=>" in t.split("{")[0]:
            arrow = True
        opened = opened or "{" in t
        depth += t.count("{") - t.count("}") + (t.count("(") - t.count(")") if arrow else 0)
        if depth <= 0 and (t.rstrip().endswith(";") if arrow else opened):
            whole = True
            break
    attrs = []
    for x in reversed(h[:i]):
        t = x.text.strip()
        if t and not ATTRIBUTE.match(x.text):
            break
        if t:
            attrs.append(x)
    return Method(h[i:j + 1], body, m.group(1), m.group(2), "".join(params)[1:], attrs, whole)


def _new(l: CodeLine) -> bool:
    return l.kind == "+" and not l.moved


# ---------------------------------------------------------------------------------------------
# Quality: exceptions
CATCH = re.compile(r"\bcatch\b\s*(?:\(\s*([\w.]+)\s*(\w+)?\s*\))?\s*(when\b)?")
CATCH_ALL = {None, "Exception", "System.Exception", "SystemException"}


def empty_catch(view: FileView) -> Iterator[Hit]:
    """A comment in the block counts as an explanation: the author decided, and says why."""
    for h in view.new_hunks:
        for i, l in enumerate(h):
            m = CATCH.search(l.bare)
            if not m or not _new(l) or m.group(1) not in CATCH_ALL or m.group(3):
                continue
            joined, commented = l.bare[m.end():].strip(), "//" in l.raw or "/*" in l.raw
            for x in h[i + 1:i + 8]:
                if "}" in joined or len(joined) > 1:
                    break
                joined += x.bare.strip()
                commented = commented or "//" in x.raw or "/*" in x.raw
            if re.match(r"\{\s*\}", joined) and not commented:
                yield Hit(l)


TRACE = re.compile(r"(?i)log|trace|report|notify|telemetry|console|debug|\bthrow\b|\bfail|\berror|warn|message|"
                   r"\bexception\b|Environment\.Exit|\bassert")


def swallowed(view: FileView) -> Iterator[Hit]:
    """A catch-all that turns any failure into a plain value. One that logs, rethrows, uses the exception or
    has a comment made a choice; a `Try...` method promises exactly this."""
    owner = {id(l): m for m in methods(view) for l in m.body}
    for h in view.new_hunks:
        for i, l in enumerate(h):
            m = CATCH.search(l.bare)
            if not m or not _new(l) or m.group(1) not in CATCH_ALL or m.group(2) or m.group(3) or "//" in l.raw:
                continue
            block, depth, opened = [], 0, False     # (code, code with its strings, as written)
            for x in [l, *h[i + 1:i + 12]]:
                t = x.bare[m.end():] if x is l else x.bare
                block.append((t, x.text[m.end():] if x is l else x.text, x.raw))
                depth += t.count("{") - t.count("}")
                opened = opened or "{" in t
                if opened and depth <= 0:
                    break
            text, full = (" ".join(b[k] for b in block) for k in (0, 1))
            if not opened or depth > 0 or any("//" in w or "/*" in w for _, _, w in block) or TRACE.search(text):
                continue
            meth = owner.get(id(l))
            if meth and re.match(r"(Try|Is|Can|Has)[A-Z]", meth.name):
                continue
            ret = re.search(r"\breturn\s*([^;]*);", full)
            if ret and re.fullmatch(r"\s*\{?\s*return\s*[^;]*;\s*\}?\s*", text):
                yield Hit(l, f"Any failure, including a bug, becomes `return {ret.group(1).strip()};` here and leaves "
                             "no trace.".replace("return ;", "return;"))


def throw_ex(view: FileView) -> Iterator[Hit]:
    for h in view.new_hunks:
        for i, l in enumerate(h):
            m = re.search(r"\bthrow\s+(\w+)\s*;", l.bare)
            if not m or not _new(l):
                continue
            for x in reversed(h[max(0, i - 40):i + 1]):
                c = CATCH.search(x.bare)
                if c:
                    if c.group(2) == m.group(1):
                        yield Hit(l, f"`throw {m.group(1)};` resets the stack trace: the log will point at this line "
                                     "instead of where it failed.")
                    break
                if re.search(rf"\b{m.group(1)}\s*=[^=]", x.bare):
                    break


LOG_CALL = re.compile(r"\b\w*[lL]og\w*\s*\.\s*(?:Log)?(?:Error|Critical|Fatal|Warning|Warn|Exception)\w*\(")


def message_only(view: FileView) -> Iterator[Hit]:
    """`LogError($"... {ex.Message}")` in a catch-all, where any exception type can arrive."""
    for h in view.new_hunks:
        for i, l in enumerate(h):
            m = LOG_CALL.search(l.bare)
            if not m or not _new(l):
                continue
            call = "\n".join(x.text for x in h[i:i + 5]).split(";\n")[0]
            v = re.search(r"\b(\w+)\.Message\b", call)
            if not v or re.search(rf"\b{v.group(1)}\b(?!\s*\??\.)", call) or "StackTrace" in call:
                continue
            catch = next((c for x in reversed(h[max(0, i - 15):i]) if (c := CATCH.search(x.bare))), None)
            if catch and catch.group(2) == v.group(1) and catch.group(1) in CATCH_ALL and not catch.group(3):
                yield Hit(l)


# ---------------------------------------------------------------------------------------------
# Quality: async
HANDLER_NAME = re.compile(r"^(On|Handle)[A-Z]|_|^(Execute|Start|Awake|Update)$|"
                          r"(Handler|Callback|Changed|Click|Clicked)$")


def _async_void(view: FileView) -> Iterator[tuple[Method, CodeLine]]:
    for m in methods(view):
        if re.search(r"\basync\s+void\s*$", m.mods) and _new(m.head[0]):
            yield m, m.head[0]


def async_void(view: FileView) -> Iterator[Hit]:
    """Event handlers must be `async void`; so must overrides and interface methods typed `void`."""
    for m, l in _async_void(view):
        if "override" in m.mods or "." in m.name or HANDLER_NAME.search(m.name) or \
                re.search(r"EventArgs\b|\bobject\??\s+sender\b", m.params):
            continue
        yield Hit(l, f"`async void {m.name}`: callers cannot await it, and an exception inside it ends the process.")


BLOCKING = re.compile(r"\.GetAwaiter\(\)\s*\.GetResult\(\)|\w*Async\([^;]*\)\s*\.(?:Result\b|Wait\(\))|"
                      r"\bTask\.Run\([^;]*\)\s*\.(?:Result\b|Wait\(\))|\b\w*[tT]ask\.Wait\(\)|\bTask\.WaitAll\(")


def sync_over_async(view: FileView) -> Iterator[Hit]:
    """Only inside a method that is itself `async`: there `await` is always the fix."""
    for m in methods(view):
        if m.is_async:
            for l in m.body:
                b = BLOCKING.search(l.bare) if _new(l) else None
                # `(await XAsync()).Result` reads a property of the awaited value
                if b and "await" not in l.bare[:b.end()]:
                    yield Hit(l)


def not_awaited(view: FileView) -> Iterator[Hit]:
    """A statement that is only `SomethingAsync(...);` inside an `async` method. A discard (`_ = `) is a
    decision the author wrote down; this is not."""
    for m in methods(view):
        if not m.is_async:
            continue
        prev = "{"
        for l in m.body:
            t = l.bare.strip()
            if _new(l) and prev[-1:] in "{};" and re.match(r"(?:[\w.?]+\.)?\w+Async\(", t) and t.endswith(");"):
                yield Hit(l)
            prev = t or prev


def token_dropped(view: FileView) -> Iterator[Hit]:
    """A CancellationToken parameter the whole new method never reads, while it awaits something."""
    for m in methods(view):
        p = re.search(r"\bCancellationToken\??\s+(@?\w+)", m.params)
        if not p:
            continue
        name = p.group(1).lstrip("@")
        for l in m.body:
            if _new(l) and re.search(r"\bawait\b.*\bCancellationToken\.None\b", l.bare):
                yield Hit(l, f"Passes `CancellationToken.None` although the method receives `{name}`: "
                             "cancelling the caller does not stop this call.")
        text = "\n".join(l.text for l in m.body)
        if _new(m.head[0]) and m.whole and m.new and "override" not in m.mods and \
                re.search(r"\bawait\s+[\w.]", text) and not re.search(rf"\b{name}\b", text):
            yield Hit(m.head[0], f"`{m.name}` accepts `{name}` but never uses it: cancelling the caller does not "
                                 "stop the work.")


def disposed_early(view: FileView) -> Iterator[Hit]:
    """`using var x = ...; return x.ReadAsync();` in a method that does not await: x is disposed while the
    returned task still runs."""
    for m in methods(view):
        if m.is_async or not re.search(r"\b(Value)?Task\b", m.mods):
            continue
        names: set[str] = set()
        for l in m.body:
            u = re.search(r"\busing\s*\(?\s*(?:var|[\w.<>?]+)\s+(\w+)\s*=", l.bare)
            if u:
                names.add(u.group(1))
            r = re.search(r"\breturn\s+(\w+)\.[\w.]*Async\(", l.bare)
            if r and r.group(1) in names and _new(l):
                yield Hit(l, f"Returns the task of `{r.group(1)}` without awaiting it: `using` disposes "
                             f"`{r.group(1)}` before the work finishes.")


# ---------------------------------------------------------------------------------------------
# Quality: resources
ENTRY_POINT = re.compile(r"(^|/)(Program|Startup)\.cs$|(^|/)(samples?|examples?|demos?|tools|scripts)/", re.I)


def http_client(view: FileView) -> Iterator[Hit]:
    if ENTRY_POINT.search(view.file.path):
        return
    for l in view.added:
        if re.search(r"\busing\b.*\bnew\s+(?:[\w.]+\.)?HttpClient\s*\(\s*\)", l.bare):
            yield Hit(l)


# types that hold a file handle, socket or connection until disposed
# (not StreamReader and the like: one built over a stream it does not own is rightly left alone)
HANDLE = r"(?:FileStream|SqlConnection|SqliteConnection|NpgsqlConnection|MySqlConnection|TcpClient|UdpClient)"
OPENS = re.compile(r"^\s*(?:var|[\w.]+\??)\s+(\w+)\s*=\s*(?:new\s+(?:[\w.]+\.)?(" + HANDLE + r")\s*\(|"
                   r"(File\.(?:Open(?:Read|Write|Text)?|Create|CreateText|AppendText))\()")


def not_disposed(view: FileView) -> Iterator[Hit]:
    """A local that opens a handle in a wholly visible method and only ever has members read off it."""
    for m in methods(view):
        if not m.whole:
            continue
        for i, l in enumerate(m.body):
            o = OPENS.match(l.bare)
            if not o or not _new(l):
                continue
            v = o.group(1)
            rest = "\n".join(x.bare for x in m.body[i + 1:])
            # handed on (argument, returned, stored, captured) or closed: somebody else's job, or done
            if re.search(rf"\b{v}\??\.(Dispose|DisposeAsync|Close)\b|[(,=:]\s*{v}\s*[,);}}\n]|\breturn\s+{v}\b|"
                         rf"\busing\s*\(\s*{v}\b", rest):
                continue
            yield Hit(l, f"`{v}` ({o.group(2) or o.group(3)}) is never disposed: the handle stays open until the "
                         "garbage collector runs.")


LOCAL_TIME = re.compile(r"\bDateTime\.Now\s*(?:-|[<>])|(?<!=)[-<>]\s*DateTime\.Now\b(?!\.\w)|"
                        r"\b\w*(?:Created|Updated|Modified|Expir\w*|Deleted|Timestamp|Issued)(?:At|On|Date|Time|Utc)?"
                        r"\s*=\s*DateTime\.Now\b(?!\.\w)")


# ---------------------------------------------------------------------------------------------
# Risk
ENUM = re.compile(r"\benum\s+(\w+)")
ENUM_MEMBER = re.compile(r"^\s*([A-Za-z_]\w*)\s*(=\s*[^,]+)?,?\s*$")


def enum_shift(view: FileView) -> Iterator[Hit]:
    """A member inserted before (or removed from before) members without explicit values renumbers them."""
    for h in view.hunks:
        name, inside = "", False
        for i, l in enumerate(h):
            t = l.bare
            m = ENUM.search(t)
            if m:
                name, inside = m.group(1), l.kind == " "
                continue
            if inside and "}" in t:
                inside = False
            mem = ENUM_MEMBER.match(t)
            if not inside or l.kind == " " or not mem or mem.group(2):
                continue
            rest = []
            for x in h[i + 1:]:
                if "}" in x.bare:
                    break
                rest.append(x)
            # only when a member that stays is numbered by its position, and nothing replaces this one
            stays = next((n for x in rest if x.kind == " " and (n := ENUM_MEMBER.match(x.bare))), None)
            other = "-" if l.kind == "+" else "+"
            swapped = any(x.kind == other and ENUM_MEMBER.match(x.bare) for x in h)
            if stays and not stays.group(2) and not swapped:
                verb = "inserted before" if l.kind == "+" else "removed from before"
                yield Hit(l, f"`{name}.{mem.group(1)}` is {verb} members without explicit values: "
                             f"`{stays.group(1)}` and those after it change their number.")
                break


EF_DROP = re.compile(r"\b\w+\.(DropColumn|DropTable|DropSchema)\s*(?:<[^>]*>)?\(")


def _migration_parts(view: FileView) -> dict[str, Method]:
    return {m.name: m for m in methods(view) if m.name in {"Up", "Down"} and "MigrationBuilder" in m.params}


def _arg(body: list[CodeLine], i: int, name: str) -> str:
    """The string passed as `name:` to the call that starts on line i."""
    text = " ".join(x.text for x in body[i:i + 8]).split(");")[0]
    m = re.search(rf'\b{name}:\s*"([^"]*)"', text)
    return m.group(1) if m else ""


def ef_destructive(view: FileView) -> Iterator[Hit]:
    up = _migration_parts(view).get("Up")
    if not up:
        return
    grows = {_arg(up.body, i, "table") for i, l in enumerate(up.body) if ".AddColumn" in l.bare}
    for i, l in enumerate(up.body):
        d = EF_DROP.search(l.bare)
        if not d or not _new(l):
            continue
        what, table = _arg(up.body, i, "name"), _arg(up.body, i, "table")
        label = f"`{table}.{what}`" if table else f"`{what}`" if what else "data"
        msg = f"This migration drops {label} when it runs: what is stored in it is gone."
        if d.group(1) == "DropColumn" and table in grows:
            msg += " It also adds a column to the same table: if that is a rename, EF did not recognise it."
        yield Hit(l, msg)


def ef_no_down(view: FileView) -> Iterator[Hit]:
    parts = _migration_parts(view)
    up, down = parts.get("Up"), parts.get("Down")
    if not up or not down or not down.whole or not _new(down.head[0]):
        return
    calls = [any(re.search(r"\w+\.\w+\s*(<[^>]*>)?\(|\bthrow\b", l.bare) for l in m.body) for m in (up, down)]
    if calls[0] and not calls[1]:
        yield Hit(down.head[0])


ROUTE = re.compile(r"\[(?:\w+\s*,\s*)?(Http(?:Get|Post|Put|Delete|Patch|Head)|Route)\(\s*\"([^\"]*)\"|"
                   r"\.Map(Get|Post|Put|Delete|Patch)\(\s*\"([^\"]*)\"")


def _routes(lines) -> dict[tuple[str, str], object]:
    """(verb, template) -> line. Parameter names and constraints do not change the URL a client calls."""
    out: dict[tuple[str, str], object] = {}
    for l in lines:
        for m in ROUTE.finditer(l.text):
            verb = (m.group(1) or m.group(3)).removeprefix("Http").upper()
            template = m.group(2) if m.group(1) else m.group(4)
            out.setdefault((verb, re.sub(r"\{[^}]*\}", "{}", template).strip("~/").lower()), (l, template))
    return out


def route_removed(view: FileView) -> Iterator[Hit]:
    """An endpoint whose verb and template appear nowhere in the PR's new code."""
    here = _routes(view.removed)
    if not here:
        return
    kept: set[tuple[str, str]] = set()
    for f in view.pr.files:
        if f.path.endswith(".cs") and f.status != "deleted":
            kept |= set(_routes(f.added))
    gone = [v for k, v in here.items() if k not in kept and ("ROUTE", k[1]) not in kept]
    if gone:
        names = ", ".join(f"`{l.text.strip()[:60]}`" for l, _ in gone[:3]) + (" ..." if len(gone) > 3 else "")
        yield Hit(None, f"Removes or renames {len(gone)} HTTP route(s): {names}. Clients that call them get 404.")


TFM = re.compile(r"<TargetFrameworks?>\s*([^<$]+?)\s*</TargetFrameworks?>")


def target_dropped(view: FileView) -> Iterator[Hit]:
    """Removing a target framework locks out whoever still runs on it."""
    if view.is_test or not view.file.path.endswith("proj"):
        return
    first = next((f for f in view.pr.files if f.path.endswith("proj") and any(TFM.search(l.text) for l in f.removed)),
                 None)
    if first is not view.file:          # one upgrade touches every project; one finding says it
        return
    split = lambda s: {t.strip() for t in s.split(";") if t.strip()}     # noqa: E731
    old = set().union(*(split(t) for l in view.removed for t in TFM.findall(l.raw)))
    new = [(l, split(t)) for l in view.added for t in TFM.findall(l.raw)]
    gone = old - set().union(*(s for _, s in new)) if new else set()
    if gone:
        yield Hit(new[0][0], f"Drops target framework {', '.join(sorted(gone))} (now "
                             f"{', '.join(sorted(new[0][1]))}): hosts and packages still on it can no longer use this.",
                  Severity.MEDIUM if len(old) > 1 else Severity.LOW)


# ---------------------------------------------------------------------------------------------
# Testing
TEST_ATTR = re.compile(r"\[\s*(?:\w+\s*,\s*)*(Fact|Theory|Test|TestCase|TestCaseSource|TestMethod|DataTestMethod)\b")
CHECKS = re.compile(r"(?i)assert|receive\w*\(|should|verif|expect|throws|\bcheck|ensure|\bfail\w*\(|\.Received|"
                    r"\bmust|approve|match\w*\(|validate|test\w*\(|compare|\bwait\w*\(")


def _tests(view: FileView) -> Iterator[Method]:
    for m in methods(view):
        if any(TEST_ATTR.search(a.bare) for a in m.attrs + m.head[:1]):
            yield m


def test_no_assert(view: FileView) -> Iterator[Hit]:
    """Only when no call in the body could be a check, including a helper named like one."""
    for m in _tests(view):
        if m.whole and m.new and _new(m.head[0]) and any(l.text.strip() not in {"", "{", "}"} for l in m.body) and \
                not any(CHECKS.search(l.bare) for l in m.body):
            if not re.search(r"(?i)(not|never)_?(throw|crash|fail)|no_?(throw|exception|error|crash)|safe", m.name):
                yield Hit(m.head[0], f"`{m.name}` checks nothing: it passes as long as no exception is thrown.")


def self_compare(view: FileView) -> Iterator[Hit]:
    """`AreSame(x.P, x.P)` proves that a getter returns one instance, and a test of equality may compare a
    value with itself on purpose; anything else is a slip."""
    for m in _tests(view):
        if re.search(r"(?i)equal|same|reflex|hash|identity", m.name):
            continue
        for l in m.body:
            if _new(l) and re.search(r"\bAssert\.(?:Equal|AreEqual|StrictEqual)\(\s*([\w.]+)\s*,\s*\1\s*[,)]", l.bare):
                yield Hit(l)


def test_async_void(view: FileView) -> Iterator[Hit]:
    tests = {id(m) for m in _tests(view)}
    for m, l in _async_void(view):
        if id(m) in tests:
            yield Hit(l, f"Test `{m.name}` is `async void`: the runner may finish it before its assertions do "
                         "(MSTest and NUnit refuse to run it).")


SLEEP = re.compile(r"\bThread\.Sleep\(|\bawait\s+Task\.Delay\((?!\s*(?:Timeout\.Infinite|-1|0\b|1\b|TimeSpan\.Zero))")


def test_sleep(view: FileView) -> Iterator[Hit]:
    """A fixed wait in a test method. A wait inside a loop is a poll, and one in a helper may be a fake."""
    for m in _tests(view):
        loops: list[int] = []
        for l in m.body:
            t = l.bare
            ind = len(t) - len(t.lstrip())
            if not t.strip() or t.strip() in "{}":
                continue
            while loops and ind <= loops[-1]:
                loops.pop()
            if re.match(r"\s*(while|for|foreach|do)\b", t):
                loops.append(ind)
            if _new(l) and not loops and SLEEP.search(t) and "=>" not in t:
                yield Hit(l)


# ---------------------------------------------------------------------------------------------
# Documentation
def _is_doc(l: CodeLine) -> bool:
    return l.raw.lstrip().startswith("///")


def _doc_blocks(view: FileView) -> Iterator[tuple[list[CodeLine], list[CodeLine], CodeLine | None]]:
    """(the `///` lines, the lines after them, the line before them) for each XML comment in a hunk."""
    for h in view.new_hunks:
        i = 0
        while i < len(h):
            j = i
            while j < len(h) and _is_doc(h[j]):
                j += 1
            if j > i:
                yield h[i:j], h[j:], h[i - 1] if i else None
            i = max(j, i + 1)


def misplaced_doc(view: FileView) -> Iterator[Hit]:
    for block, _, before in _doc_blocks(view):
        if before and _new(block[0]) and "<" in block[0].raw and \
                re.match(r"^\s*\[(?!assembly:|module:)\w[^\]]*\]\s*$", before.text):
            yield Hit(block[0])


def stale_param_doc(view: FileView) -> Iterator[Hit]:
    """`<param name="x">` for a parameter the signature below does not have."""
    for block, after, _ in _doc_blocks(view):
        i = next((i for i, l in enumerate(after) if l.text.strip() and not ATTRIBUTE.match(l.text)), None)
        m = METHOD.match(after[i].bare) if i is not None else None
        got = _read_method(after, i, m) if m and not _TYPE_WORD.search(m.group(1)) else None
        if not got or not any(l.kind == "+" for l in [*block, *got.head]):
            continue
        for l in block:
            for name in re.findall(r'<param\s+name="(\w+)"', l.raw):
                if not re.search(rf"\b{name}\b", got.params):
                    yield Hit(l if l.kind == "+" else got.head[0],
                              f"The XML comment documents a parameter `{name}` that `{got.name}` does not have.")


def orphan_summary(view: FileView) -> Iterator[Hit]:
    """A second <summary> before the first one met a member: its member was moved or deleted."""
    for block, _, _ in _doc_blocks(view):
        starts = [l for l in block if re.search(r"<summary>", l.raw)]
        if len(starts) > 1 and any(_new(l) for l in block):
            yield Hit(next((l for l in starts if _new(l)), starts[1]))


def undocumented_api(view: FileView) -> Iterator[Hit]:
    """New public methods without an XML comment, in a file where the public members around them have one."""
    documented = undocumented = 0
    new: list[Method] = []
    heads = {id(m.head[0]): m for m in methods(view)}
    for h in view.new_hunks:
        for i, l in enumerate(h):
            if not re.match(r"\s*public\s+(?!override\b)[\w<]", l.bare):
                continue
            up = next((x for x in reversed(h[:i])
                       if _is_doc(x) or x.text.strip() and not ATTRIBUTE.match(x.text)), None)
            if up is None:
                continue                                  # what is above it is not visible
            if _is_doc(up):
                documented += 1
                continue
            undocumented += 1
            if _new(l) and id(l) in heads and heads[id(l)].mods.strip() != "public":     # not a constructor
                new.append(heads[id(l)])
    if documented >= 3 and documented >= 3 * undocumented:
        for m in new:
            yield Hit(m.head[0], f"Public method `{m.name}` has no XML comment, unlike the public members around it.")


# ---------------------------------------------------------------------------------------------
# ---------------------------------------------------------------------------------------------
# Quality: one EF Core context used by several queries at the same time
_EF_ASYNC = (r"(?:ToListAsync|ToArrayAsync|ToDictionaryAsync|FirstAsync|FirstOrDefaultAsync|SingleAsync|"
             r"SingleOrDefaultAsync|CountAsync|LongCountAsync|AnyAsync|SumAsync|MaxAsync|MinAsync|FindAsync|"
             r"SaveChangesAsync|ExecuteUpdateAsync|ExecuteDeleteAsync|LoadAsync)\s*(?:<[^>]*>)?\(")
_CONTEXT = r"(?<![\w.])(?:this\.)?(?!\w*[hH]ttpContext)(_?(?:db|dbContext|context|\w*DbContext|\w+Context))\."
STARTED = re.compile(r"\s*(?:(?:var|Task(?:<[^=]*>)?)\s+(?P<task>\w+)\s*=|\w+\.Add\()\s*" + _CONTEXT)
FAN_OUT = re.compile(r"\bTask\.WhenAll\s*\(|\bParallel\.ForEachAsync\s*\(")
LAMBDA = re.compile(r"\basync\s*(?:\([^()]*\)|\w+)\s*=>")


def context_in_parallel(view: FileView) -> Iterator[Hit]:
    """EF Core allows one operation per context at a time: a second one throws InvalidOperationException. Two
    shapes: tasks started side by side, and an async lambda that runs for every item at once."""
    for m in methods(view):
        text = "\n".join(l.bare for l in m.body)
        # a context made in the method, or a semaphore, is how it is done right
        if (FAN_OUT.search(text) and re.search(rf"\.{_EF_ASYNC}", text)
                and not re.search(r"\bWaitAsync\s*\(|\bCreateDbContext|\bCreate(?:Async)?Scope\b", text)):
            yield from _side_by_side(m) or _per_item(m)


def _statements(body: list[CodeLine]) -> Iterator[tuple[CodeLine, str]]:
    cur: list[CodeLine] = []
    for l in body:
        if l.bare.strip():
            cur.append(l)
        if cur and re.search(r"[;{}]\s*$", l.bare):
            yield cur[0], " ".join(x.bare.strip() for x in cur)
            cur = []


def _side_by_side(m: Method) -> list[Hit]:
    """`var a = _db.X.ToListAsync(); var b = _db.Y.CountAsync(); await Task.WhenAll(a, b);`"""
    running: dict[str, list[tuple[str, CodeLine]]] = {}         # context -> (task variable, line)
    for line, text in _statements(m.body):
        s = STARTED.match(text)
        if s and not re.search(r"\bawait\b", text) and re.search(rf"\.{_EF_ASYNC}[^;]*;$", text):
            running.setdefault(s.group(2), []).append((s.group("task") or "", line))
        elif "WhenAll" not in text:         # awaited before the next one starts: no overlap
            done = set(re.findall(r"\bawait\s+(\w+)\b(?!\s*[.(])", text))
            running = {c: [t for t in tasks if t[0] not in done] for c, tasks in running.items()}
        inside = re.search(r"\bTask\.WhenAll\s*\((.*)", text)
        if inside and "=>" not in inside.group(1).split(",")[0] and len(re.findall(_EF_ASYNC, inside.group(1))) > 1:
            used = re.findall(_CONTEXT, inside.group(1))
            for name in {c for c in used if used.count(c) > 1}:
                running.setdefault(name, []).extend([("", line), ("", line)])
        for name, tasks in running.items():
            fresh = [l for _, l in tasks if _new(l)]
            if len(tasks) > 1 and fresh:
                return [Hit(fresh[-1], _parallel_message(name))]
    return []


def _per_item(m: Method) -> list[Hit]:
    """`Task.WhenAll(items.Select(async i => { ... await _db.SaveChangesAsync(); }))`"""
    for i, l in enumerate(m.body):
        start = LAMBDA.search(l.bare)
        if not start or not re.search(r"\bSelect\s*\(|\bForEachAsync\s*\(",
                                      " ".join(x.bare for x in m.body[max(0, i - 2):i + 1])):
            continue
        depth, block = 0, []
        for x in m.body[i:i + 60]:
            t = x.bare[start.end():] if x is l else x.bare
            block.append((x, t))
            depth += sum(t.count(c) for c in "({") - sum(t.count(c) for c in ")}")
            if depth < 0 or t.rstrip().endswith(";") and depth <= 0:
                break
        code = " ".join(t for _, t in block)
        used = next(((x, c.group(1)) for x, t in block if (c := re.search(_CONTEXT, t))), None)
        fresh = [x for x, _ in block if _new(x)]
        if used and fresh and re.search(rf"\.{_EF_ASYNC}", code):
            return [Hit(used[0] if _new(used[0]) else fresh[0], _parallel_message(used[1]))]
    return []


def _parallel_message(name: str) -> str:
    return (f"Runs several queries on `{name}` at the same time. An EF Core context allows one at a time: the second "
            "throws InvalidOperationException (\"A second operation was started on this context instance\").")


RULES: list[LangRule] = [
    LangRule("QUAL-CS-DBCONTEXT-PARALLEL", "quality", CS, Severity.HIGH,
             "One EF Core context is used by several queries at the same time.",
             "Await the queries one after the other, or give each task its own context from IDbContextFactory.",
             check=context_in_parallel, limit=2),
    LangRule("QUAL-CS-EMPTY-CATCH", "quality", CS, Severity.MEDIUM,
             "Empty catch-all: every failure here disappears without a trace, including bugs.",
             "Catch the exception you expect, log the rest, or write down why ignoring it is safe.",
             check=empty_catch, limit=5),
    LangRule("QUAL-CS-THROW-EX", "quality", CS, Severity.MEDIUM, "Rethrow loses the stack trace.",
             "Use `throw;`, or wrap it: `throw new XException(\"...\", ex);`.", check=throw_ex),
    LangRule("QUAL-CS-LOG-EXCEPTION", "quality", CS, Severity.LOW,
             "Logs only the exception's message: the type, stack trace and inner exceptions are lost.",
             "Pass the exception itself to the logger as well.", check=message_only, limit=3),
    LangRule("QUAL-CS-ASYNC-VOID", "quality", CS, Severity.MEDIUM, "`async void` outside an event handler.",
             "Return `Task` and await it at the call site.", check=async_void),
    LangRule("QUAL-CS-SYNC-OVER-ASYNC", "quality", CS, Severity.MEDIUM,
             "Blocks a thread on a task inside an async method: it can deadlock and starves the thread pool.",
             "Use `await` (or `await Task.WhenAll(...)`).", check=sync_over_async, limit=5),
    LangRule("QUAL-CS-NOT-AWAITED", "quality", CS, Severity.MEDIUM,
             "Async call not awaited: the method goes on before it finishes, and its exception is lost.",
             "Add `await`, or write `_ = ...` with a comment if it is meant to run on its own.",
             check=not_awaited, limit=5),
    LangRule("QUAL-CS-TOKEN-DROPPED", "quality", CS, Severity.LOW, "CancellationToken not passed on.",
             "Pass the token to the calls that take one, or remove the parameter.", check=token_dropped, limit=5),
    LangRule("QUAL-CS-DISPOSED-EARLY", "quality", CS, Severity.MEDIUM, "Task returned out of a `using`.",
             "Make the method `async` and `await` the call.", check=disposed_early),
    LangRule("QUAL-CS-HTTPCLIENT", "quality", CS, Severity.MEDIUM,
             "New HttpClient per call: each one leaves its sockets in TIME_WAIT, which runs out of ports under load.",
             "Share one static instance, or use IHttpClientFactory.", check=http_client, limit=3),
    LangRule("QUAL-CS-NOT-DISPOSED", "quality", CS, Severity.MEDIUM, "Disposable never disposed.",
             "Declare it with `using var`.", check=not_disposed),
    LangRule("QUAL-CS-LOG-TEMPLATE", "quality", CS, Severity.LOW,
             "Interpolated string passed to a structured logger: it is formatted even when the level is off, and the "
             "values cannot be searched on.",
             "Use a template: `LogInformation(\"Loaded {Count} items\", count)`.",
             pattern=re.compile(r"(?:\b_?logger|\bApp\.Logger|\b_log)\??\.Log(?:Trace|Debug|Information|Warning|Error|"
                                r"Critical)\((?:\s*\w+\s*,)?\s*\$@?\""), limit=3),
    LangRule("QUAL-CS-SWALLOW", "quality", CS, Severity.LOW, "Failure swallowed.",
             "Log the exception, or catch only the types that mean \"no result\".", check=swallowed, limit=3),
    LangRule("QUAL-CS-LOCAL-TIME", "quality", CS, Severity.LOW,
             "Local time used as a timestamp or to measure elapsed time: it jumps when daylight saving changes and "
             "differs between machines.",
             "Store `DateTime.UtcNow` / `DateTimeOffset.UtcNow`; measure with `Stopwatch` or `TimeProvider`.",
             pattern=LOCAL_TIME, limit=3),
    LangRule("QUAL-CS-LOCK-TARGET", "quality", CS, Severity.MEDIUM,
             "Locks on an object other code can lock too (`this`, a type or a string): unrelated code can deadlock it.",
             "Lock on a `private readonly object` (or `System.Threading.Lock`).",
             pattern=re.compile(r"\block\s*\(\s*(?:this\s*\)|typeof\s*\(|[$@]?\")")),
    LangRule("RISK-CS-ENUM-SHIFT", "risk", CS, Severity.MEDIUM, "Enum values change their numbers.",
             "Add new members at the end or give every member an explicit value: stored and serialized numbers keep "
             "their meaning.", check=enum_shift, limit=1),
    LangRule("RISK-CS-EF-DROP", "risk", CS, Severity.HIGH, "EF Core migration drops data.",
             "Release the code that stops using it first and drop it later; for a rename use RenameColumn / "
             "RenameTable.", check=ef_destructive, where="any", limit=3),
    LangRule("RISK-CS-EF-NO-DOWN", "risk", CS, Severity.LOW,
             "This migration has an empty `Down`: `database update <previous>` reports success and changes nothing.",
             "Undo what `Up` does, or throw NotSupportedException so that a rollback fails loudly.",
             check=ef_no_down, where="any"),
    LangRule("RISK-CS-ROUTE-REMOVED", "risk", CS, Severity.MEDIUM, "HTTP route removed.",
             "Keep the old route next to the new one for a release, or version the API and say so in the PR.",
             check=route_removed),
    LangRule("RISK-CS-TARGET", "risk", frozenset({"msbuild"}), Severity.MEDIUM, "Target framework dropped.",
             "Say so in the PR and the release notes, and update build images and hosts first.",
             check=target_dropped, limit=1),
    LangRule("TEST-CS-NO-ASSERT", "testing", CS, Severity.LOW, "Test without an assertion.",
             "Assert on the result, or name the test for what it proves (`..._DoesNotThrow`).",
             check=test_no_assert, where="tests", limit=5),
    LangRule("TEST-CS-ASYNC-VOID", "testing", CS, Severity.MEDIUM, "`async void` test.",
             "Return `Task`.", check=test_async_void, where="tests"),
    LangRule("TEST-CS-SLEEP", "testing", CS, Severity.LOW,
             "Fixed wait in a test: too short on a busy build agent, wasted time everywhere else.",
             "Wait for the condition (a TaskCompletionSource, polling with a timeout) or use a fake TimeProvider.",
             check=test_sleep, where="tests", limit=3),
    LangRule("TEST-CS-SELF-COMPARE", "testing", CS, Severity.MEDIUM,
             "Compares a value with itself: this assertion cannot fail.", "Compare with the expected value.",
             check=self_compare, where="tests"),
    LangRule("DOC-CS-MISPLACED-DOC", "documentation", CS, Severity.LOW,
             "XML comment below the attribute: the compiler ignores it (CS1587), so IntelliSense and the generated "
             "docs stay empty.", "Move it above the attribute.", check=misplaced_doc, limit=3),
    LangRule("DOC-CS-PARAM-MISMATCH", "documentation", CS, Severity.LOW, "XML comment and signature disagree.",
             "Rename or remove the <param> element.", check=stale_param_doc, limit=5),
    LangRule("DOC-CS-ORPHAN-SUMMARY", "documentation", CS, Severity.LOW,
             "Two <summary> blocks in a row: the first describes a member that is no longer below it.",
             "Move it back to its member, or delete it.", check=orphan_summary, limit=2),
    LangRule("DOC-CS-PUBLIC-API", "documentation", CS, Severity.LOW, "Public member without an XML comment.",
             "Add a <summary> that says what it does and when to use it.", check=undocumented_api, limit=3),
]
