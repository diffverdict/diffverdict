"""Breaking changes to a public API: names other people's code or data still uses.

A diff can't show who calls a function from outside the repository. It does show the declarations before and
after, so the rules here compare those two sets over the whole PR. A declaration that only moved, a renamed
parameter, a new optional parameter or a kept overload changes nothing for a caller and stays quiet.
"""
from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from .. import context as ctx
from ..models import FileChange, PullRequest, Severity
from . import CodeLine, FileView, Hit, LangRule

JS = frozenset({"javascript", "typescript"})
API_LANGS = JS | {"go", "csharp", "java"}

# the author already says that it breaks: the reviewer knows
DECLARED = re.compile(r"(?m)^\s*\w+(\([^)]*\))?!:|(?i:\bbreaking[ -]change|^\W*breaking\b)|\bBREAKING\b")
DENIES = re.compile(r"(?i)\b(no|not|non|without|isn't|avoid\w*)\b[^.\n]{0,20}\bbreaking")
# not meant for others, by path or by annotation
PRIVATE_PATH = re.compile(r"(?i)(^|/)(internal|internals|cmd|private|impl|mocks?|vendor|third_party|examples?|samples?|"
                          r"demos?|benchmarks?|testdata|testutils?|tools|scripts|hack|migrations)(/|$)")
GENERATED = re.compile(r"(^|/)(zz_generated[^/]*|mock_[^/]*|[^/]*_mock)\.go$")
UNSTABLE = re.compile(r"@(Internal|InternalApi|Beta|Experimental|VisibleForTesting|RestrictTo|InterfaceStability\.\w+)\b|"
                      r"\[(EditorBrowsable|Experimental)\b|(?i:@internal|@alpha|@beta|@experimental)\b")
DEPRECATED = re.compile(r"@Deprecated\b|\[Obsolete\b|(?i:@deprecated\b)|\bDeprecated:")


@dataclass(frozen=True)
class Decl:
    scope: str                          # Go: directory and receiver; otherwise the type or the entry file
    name: str
    kind: str                           # func | type | alias | value | star | from | cut
    params: tuple[str, ...] = ()        # types, one per parameter
    required: int = 0                   # how many a caller must pass
    result: str = ""
    public: bool = False                # evidence that others use it, beyond being visible
    documented: bool = True             # C# and Java: has a doc comment
    deprecated: bool = False
    path: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return self.scope, self.name

    @property
    def label(self) -> str:
        owner = self.scope.rpartition(":")[2]
        if self.kind == "star":
            return f"everything from {self.name}"
        return f"{owner}.{self.name}" if owner and owner[:1].isupper() else self.name


def declared(pr: PullRequest) -> bool:
    text = f"{pr.title}\n{pr.description}"
    return bool(DECLARED.search(DENIES.sub("", text))) or any("breaking" in x.lower() for x in pr.labels)


# -- reading declarations ----------------------------------------------------------------------------------
TYPE_HEAD = re.compile(r"^type\s|^(?:const|var)\s*\(|\b(?:class|interface|record|struct|enum)\s+\w+(?=[\s:<{(]|$)")


# `func New(` with one parameter per line: the hunk may start inside the list
OPEN_LIST = re.compile(r"^(?:func|export)\s.*\($")


def _sides(view: FileView) -> Iterator[tuple[list[CodeLine], list[CodeLine]]]:
    """Each hunk before and after the change. Git repeats the enclosing declaration behind the second `@@`; it
    goes in front of both sides, so a field knows its struct even when that line is outside the hunk."""
    for n, h in enumerate(view.hunks):
        raw = view.file.hunks[n] if n < len(view.file.hunks) else ""
        m = re.match(r"@@[^@]*@@ ?(.*)", raw)
        # only a type: git cuts the line at 80 characters, so a signature there can't be trusted
        title = m.group(1) if m else ""
        first = next((l.text for l in h if l.text[:1].strip()), "")
        keep = TYPE_HEAD.search(title) or (OPEN_LIST.match(title) and first.startswith(")"))
        head = [CodeLine(" ", 0, title, title)] if keep else []
        # preprocessor lines (`#if`) split C# signatures
        body = [l for l in h if not (view.lang == "csharp" and l.text.lstrip().startswith("#"))]
        yield head + [l for l in body if l.kind != "+"], head + [l for l in body if l.kind != "-"]


def _call_text(lines: list[CodeLine], i: int, col: int) -> tuple[str, str] | None:
    """The text between the parenthesis at `col` and its partner, and what follows up to `{`, `;` or `=>`.
    None when the hunk ends before the declaration does."""
    text = "\n".join(l.text for l in lines[i:i + 40])
    depth, end = 0, -1
    for n in range(col, len(text)):
        c = text[n]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if not depth:
                end = n
                break
    if end < 0:
        return None
    tail = text[end + 1:end + 400]
    return text[col + 1:end], tail


def _split(text: str) -> list[str]:
    """Split on commas outside brackets."""
    out, depth, cur = [], 0, ""
    for n, c in enumerate(text):
        if c in "([{<":
            depth += 1
        elif c in ")]}" or (c == ">" and text[n - 1:n] not in ("=", "-")):
            depth -= 1
        if c == "," and depth <= 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
    return [" ".join(p.split()) for p in [*out, cur] if p.strip()]


GO_FUNC = re.compile(r"^func\s+(?:\(\s*(?:\w+\s+)?\*?(\w+)(?:\[[^\]]*\])?\s*\)\s*)?([A-Z]\w*)\s*(?:\[[^\]]*\]\s*)?(\()")
GO_NAMED = re.compile(r"^(\w+)\s+(?!\))(.+)$")
GO_TYPE_WORD = {"chan", "func", "struct", "interface", "map"}
GO_TYPE = re.compile(r"^type\s+([A-Z]\w*)\b")
GO_VALUE = re.compile(r"^(?:const|var)\s+([A-Z]\w*)\b")
GO_BLOCK = re.compile(r"^(?:type\s+([A-Z]\w*)(?:\[[^\]]*\])?\s+(?:struct|interface)\s*\{\s*$|(?:const|var|type)\s*\(\s*$)")
GO_METHOD = re.compile(r"^\t([A-Z]\w*)(\()")
GO_PROGRAM = re.compile(r"^(main|app|server|routes|handlers?|config)\.go$")
GO_ENTRY = re.compile(r"^\t([A-Z]\w*(?:\s*,\s*[A-Z]\w*)*)(?=\s|$)")


def _go_func_type(t: str) -> str:
    """`func(id int) error` without the parameter names."""
    if t.startswith("func("):
        got = _call_text([CodeLine(" ", 0, t, t)], 0, 4)
        if got:
            return f"func({','.join(_go_types(got[0]))}){got[1]}"
    return t


def _numbered(types: Iterable[str], generics: str) -> tuple[str, ...]:
    """Type parameters by position, so `Map[T, U]` and `Map[In, Out]` are the same."""
    out = list(types)
    for n, p in enumerate(re.findall(r"(?:^|,)\s*(\w+)", generics)):
        out = [re.sub(rf"\b{p}\b", f"${n}", t) for t in out]
    return tuple(out)


def _go_types(text: str) -> tuple[str, ...]:
    parts = _split(text)
    named = any((m := GO_NAMED.match(p)) and m.group(1) not in GO_TYPE_WORD for p in parts)
    types: list[str] = []
    pending = 0
    for p in parts:
        m = GO_NAMED.match(p) if named else None
        if named and not m:             # `a, b string`: the type comes later
            pending += 1
            continue
        t = _go_func_type(re.sub(r"\binterface\s*\{\s*\}", "any", m.group(2) if m else p)).replace(" ", "")
        types += [t] * (pending + 1)
        pending = 0
    return tuple(types)


def _go_decl(scope: str, name: str, got: tuple[str, str], generics: str, public: bool, old: bool, path: str) -> Decl:
    # gofmt puts a space before the body, and none in `interface{}`
    result = re.split(r"\s+\{|\s*\n", got[1])[0].strip()
    result = result[1:-1] if result.startswith("(") else result
    params = _numbered(_go_types(got[0]), generics)
    return Decl(scope, name, "func", params, len(params) - bool(params and params[-1].startswith("...")),
                ",".join(_numbered(_go_types(result), generics)), public, True, old, path)


def _go(f: FileChange, lines: list[CodeLine]) -> Iterator[Decl]:
    folder = os.path.dirname(f.path)
    # `pkg/` proves nothing: programs keep their own packages there too
    public = folder.rpartition("/")[2] == "sdk" or (folder == "" and not GO_PROGRAM.match(f.path))
    block = ""                          # `const (`, or the struct whose fields these are
    for i, l in enumerate(lines):
        above = _comment_above(lines, i)
        old = bool(DEPRECATED.search(above))
        if m := GO_BLOCK.match(l.text):
            block = m.group(1) or "("
        elif l.text[:1] in (")", "}"):
            block = ""
        if block not in ("", "(") and (m := GO_METHOD.match(l.text)):
            if got := _call_text(lines, i, m.start(2)):
                yield _go_decl(f"{folder}:{block}", m.group(1), got, "", public, old, f.path)
        elif block and (m := GO_ENTRY.match(l.text)):
            type_ = "" if block == "(" else re.sub(r"`.*|\s", "", l.text[m.end():].replace("interface{}", "any"))
            for name in re.split(r"\s*,\s*", m.group(1)):
                yield Decl(f"{folder}:{'' if block == '(' else block}", name, "value", result=type_, public=public,
                           deprecated=old, path=f.path)
        elif m := GO_FUNC.match(l.text):
            recv = m.group(1) or ""
            if recv[:1].islower():
                continue
            got = _call_text(lines, i, m.start(3))
            if not got:
                yield Decl(f"{folder}:{recv}", m.group(2), "cut", path=f.path)
                continue
            generics = ",".join(re.findall(r"\[([^\]]*)\]", l.text[:m.start(3)]))
            yield _go_decl(f"{folder}:{recv}", m.group(2), got, generics, public, old, f.path)
        elif m := GO_TYPE.match(l.text) or GO_VALUE.match(l.text):
            kind = "alias" if re.match(r"type\s+\w+\s*=", l.text) else "type" if l.text.startswith("type") else "value"
            yield Decl(f"{folder}:", m.group(1), kind,
                       public=public, deprecated=old, path=f.path)


def _comment_above(lines: list[CodeLine], i: int) -> str:
    """The comment, annotations and attributes directly above line `i`."""
    out = []
    for l in reversed(lines[max(0, i - 40):i]):
        s = l.raw.strip()
        if not s.startswith(("//", "/*", "*", "@", "[", "#")) and not s.endswith("*/"):
            break
        out.append(s)
    return "\n".join(reversed(out))


# -- C# and Java -------------------------------------------------------------------------------------------
_MOD = (r"(?:static|final|abstract|virtual|override|sealed|async|new|partial|unsafe|extern|readonly|synchronized|"
        r"default|native|strictfp|required)\s+")
MEMBER = re.compile(rf"^\s*(?:@\w+(?:\([^)]*\))?\s+|\[[^\]]*\]\s*)*public\s+((?:{_MOD})*)(?:<[^()=]*?>\s+)?"
                    r"([\w.]+(?:<[^()=]*>)?(?:\[\])*\??)\s+(\w+)\s*(?:<[^()]*?>\s*)?(\()")
# a C# property, or a constant in either language
PROPERTY = re.compile(rf"^\s*public\s+(?:(?:const\s+)|{_MOD})*[\w.]+(?:<[^()=]*>)?(?:\[\])*\??\s+(\w+)\s*(?:\{{|=>|=(?!=)|$)")
OWNER = re.compile(rf"^\s*(?:@\w+\s+|\[[^\]]*\]\s*)*((?:(?:public|protected|private|internal|file)\s+|{_MOD})*)"
                   r"(class|interface|enum|record(?:\s+(?:struct|class))?|struct)\s+(\w+)")
IMPLICIT = re.compile(r"^\s*(?!return\b|new\b|throw\b|else\b|public\b|private\b|static\b|default\b)()(?:<[^()=]*?>\s+)?"
                      r"([\w.]+(?:<[^()=]*>)?(?:\[\])*\??)\s+(\w+)\s*(?:<[^()]*?>\s*)?(\()")
APP_BEAN = re.compile(r"@(Service|Component|Repository|Controller|RestController|Configuration|Mapper)\b")
APP_TYPE = re.compile(r"(Service|ServiceImpl|Repository|Repo|Mapper|Controller|Handler|Program|Startup|Application|Resource|Endpoint|Job|Config|Configuration|"
                      r"Module|ViewModel|Page|Activity|Fragment)$")


def _param_types(text: str) -> tuple[tuple[str, ...], int]:
    types, required = [], 0
    for p in _split(text):
        p = re.sub(r"@\w+(\([^)]*\))?\s*|^\[[^\]]*\]\s*", "", p)
        p, _, default = p.partition("=")
        p = re.sub(r"\b(final|this|in|scoped)\s+", "", p).strip()
        spread = p.startswith("params ") or "..." in p
        t = re.sub(r"\s*\w+$", "", p.removeprefix("params ")).replace(" ", "")
        types.append(re.sub(r"\b(?:\w+\.)+(?=[A-Z])", "", t).replace("?", ""))
        required += not default.strip() and not spread
    return tuple(types), required


def _typed(f: FileChange, lines: list[CodeLine]) -> Iterator[Decl]:
    """Documented public methods and types. In an application nearly everything is `public`; a doc comment is the
    sign that somebody else is expected to read it."""
    owner, open_, implicit = os.path.splitext(os.path.basename(f.path))[0].split(".")[0], True, False
    for i, l in enumerate(lines):
        above = _comment_above(lines, i)
        documented = "///" in above or "*/" in above
        old, unstable = bool(DEPRECATED.search(above)), bool(UNSTABLE.search(above))
        if m := OWNER.match(l.text):
            owner = m.group(3)
            open_ = "public" in m.group(1) and not unstable and not APP_BEAN.search(above)
            implicit = m.group(2) == "interface"            # its members are public without saying so
            if open_ and not APP_TYPE.search(owner):
                yield Decl("", owner, "type", public="@since" in above, documented=documented, deprecated=old,
                           path=f.path)
            continue
        if (m := PROPERTY.match(l.text)) and open_ and documented and not unstable and not APP_TYPE.search(owner):
            yield Decl(owner, m.group(1), "value", public="@since" in above, deprecated=old, path=f.path)
            continue
        m = MEMBER.match(l.text) or (IMPLICIT.match(l.text) if implicit and documented else None)
        if not m or not open_ or unstable or "override" in m.group(1) or "@Override" in above or \
                APP_TYPE.search(owner) or m.group(2) in ("class", "return", "new", "record", "interface", "delegate"):
            continue
        got = _call_text(lines, i, m.start(4))
        if not got:
            yield Decl(owner, m.group(3), "cut", path=f.path)
            continue
        types, required = _param_types(got[0])
        result = re.sub(r"\b(?:\w+\.)+(?=[A-Z])", "", m.group(2)).replace("?", "")
        generics = ",".join(re.findall(r"<([A-Z]\w*(?:\s*,\s*[A-Z]\w*)*)[^<>]*>\s*(?=\(|[\w.<>\[\]]+\s+\w+\s*\()",
                                       l.text[:m.start(4) + 1]))
        *types, result = _numbered([*types, result], generics)
        yield Decl(owner, m.group(3), "func", tuple(types), required, result,
                   "@since" in above, documented, old, f.path)


# -- JavaScript and TypeScript -----------------------------------------------------------------------------
ENTRY = re.compile(r"^((packages|libs|modules)/(@[\w.-]+/)?[\w.-]+/)?((src|lib)/)?(index|main|public[-_]api)(\.d)?\.[cm]?[jt]sx?$")
JS_DECL = re.compile(r"^\s*export\s+(?:declare\s+)?(default\s+)?(?:abstract\s+)?(?:async\s+)?"
                     r"(function\*?|class|const|let|var|enum|interface|type|namespace)\s+([\w$]+)")
JS_CJS = re.compile(r"^\s*(?:module\.)?exports\.([\w$]+)\s*=")
JS_LIST = re.compile(r"\bexport\s+(?:type\s+)?\{([^}]*)\}|\bmodule\.exports\s*=\s*\{([^{}]*)\}")
JS_FROM = re.compile(r"""\bexport\s+(?:type\s+)?(\*|\{[^}]*\})\s*(?:as\s+\w+\s+)?from\s*["']([^"']+)["']""")
JS_NAME_LINE = re.compile(r"^\s+(?:type\s+)?(?:[\w$]+\s+as\s+)?([\w$]+),?\s*$")
JS_DESTRUCTURED = re.compile(r"\bexport\s+const\s*\{([^{}]*)\}\s*=")
JS_ARROW = re.compile(r"=\s*(?:async\s*)?(?:<[^()]*>)?\(")


def _js_params(text: str) -> tuple[tuple[str, ...], int]:
    types, required = [], 0
    for p in _split(text):
        if re.match(r"this\s*:", p):    # TypeScript's receiver, not an argument
            continue
        optional = bool(re.match(r"^[\w$]+\?\s*:?", p)) or p.startswith("...") or \
            bool(re.search(r"(?<![=!<>])=(?![=>])", p))
        types.append("...") if p.startswith("...") else types.append("")
        required += not optional
    return tuple(types), required


def _js(f: FileChange, lines: list[CodeLine]) -> Iterator[Decl]:
    if not ENTRY.match(f.path):
        return
    scope = re.sub(r"((src|lib)/)?[^/]+$", "", f.path)
    text = "\n".join(l.text for l in lines)
    # a long `export {` list whose first line is above the hunk
    end = next((n for n, l in enumerate(lines) if not JS_NAME_LINE.match(l.text)), len(lines))
    if end and (end == len(lines) or re.match(r"\}\s*(from\b|;|$)", lines[end].text)):
        for l in lines[:end]:
            yield Decl(scope, JS_NAME_LINE.match(l.text).group(1), "value", public=True, path=f.path)
    for m in JS_FROM.finditer(text):
        yield Decl(scope, m.group(2), "star" if m.group(1) == "*" else "from", public=True, path=f.path)
    for m in JS_DESTRUCTURED.finditer(text):
        for part in _split(m.group(1)):
            yield Decl(scope, re.split(r"\s*[:=]\s*", part)[-1], "value", public=True, path=f.path)
    for m in JS_LIST.finditer(text):
        for part in _split(m.group(1) if m.group(1) is not None else m.group(2)):
            if m.group(1) is None:
                name = re.split(r"[:(\s]", part)[0]
            else:
                name = re.split(r"\s+as\s+", part.removeprefix("type "))[-1].strip()
            if re.fullmatch(r"[\w$]+", name) and name not in ("app", "server", "startServer", "start"):
                yield Decl(scope, name, "value", public=True, path=f.path)
    for i, l in enumerate(lines):
        above = _comment_above(lines, i)
        if UNSTABLE.search(above):
            continue
        old = bool(DEPRECATED.search(above))
        if m := JS_DECL.match(l.text):
            name = "default" if m.group(1) else m.group(3)
            at = l.text.find("(", m.end()) if m.group(2).startswith("function") else -1
            if at < 0 and (a := JS_ARROW.search(l.text, m.end())):
                at = a.end() - 1
            got = _call_text(lines, i, at) if at >= 0 else None
            if got:
                types, required = _js_params(got[0])
                back = re.match(r"\s*:\s*([^={\n]+)", got[1])
                result = "async" if re.search(r"\basync\b", l.text) or (back and "Promise<" in back.group(1)) else \
                    "sync" if back else ""
                yield Decl(scope, name, "func", types, required, result, True, True, old, f.path)
            else:
                yield Decl(scope, name, "value", public=True, deprecated=old, path=f.path)
        elif m := JS_CJS.match(l.text):
            yield Decl(scope, m.group(1), "value", public=True, deprecated=old, path=f.path)


READERS: dict[str, Callable[[FileChange, list[CodeLine]], Iterator[Decl]]] = {
    "go": _go, "java": _typed, "csharp": _typed, "javascript": _js, "typescript": _js}


# -- comparing ---------------------------------------------------------------------------------------------
def _still_fits(old: Decl, new: Decl, lang: str) -> bool:
    """Whether code written for `old` still compiles and means the same with `new`."""
    if old.kind != "func" or new.kind != "func":
        # the name is still there; only a Go field's type can be compared
        return not (lang == "go" and old.kind == new.kind == "value" and old.result and new.result != old.result
                    and new.result)
    if lang == "go" and len(new.params) == len(old.params) and \
            "$" in "".join(new.params) and "$" not in "".join(old.params):
        return True                     # became generic: callers infer the types
    if new.required > len(old.params) or (new.required > old.required and lang not in JS):
        return False
    if lang in JS:                      # types are not compared: widening one is common and harmless
        rest = "..." in new.params
        if old.result == "sync" and new.result == "async":
            return False
        return new.required <= old.required and (rest or len(new.params) >= len(old.params))
    plain = lambda ts: tuple(t.replace("...", "[]") for t in ts)      # noqa: E731
    if plain(new.params)[:len(old.params)] != plain(old.params) and not (
            len(new.params) == len(old.params) and new.params[:-1] == old.params[:-1] and
            new.params[-1].replace("...", "") == old.params[-1]):       # `string` became `string...`
        return False
    return new.result == old.result or (lang != "go" and old.result == "void")


def _same_language(view: FileView) -> list[FileView]:
    langs = JS if view.lang in JS else {view.lang}
    return [FileView(f, ctx.language(f.path), False, view.pr, view.moved_text) for f in view.pr.files
            if ctx.language(f.path) in langs and not f.is_binary and not ctx.is_generated(f.path)
            and not ctx.is_test(f.path) and not GENERATED.search(f.path)
            and not PRIVATE_PATH.search(os.path.dirname(f.path))]


def _reports_here(view: FileView) -> bool:
    """One finding per PR and language, on the first file that still exists."""
    langs = JS if view.lang in JS else {view.lang}
    first = next((f for f in view.pr.files if ctx.language(f.path) in langs and f.status != "deleted"
                  and not f.is_binary and not ctx.is_generated(f.path) and not ctx.is_test(f.path)), None)
    return first is view.file


def broken(view: FileView) -> list[tuple[Decl, str]]:
    """(declaration, what happened) for every public name that callers can't use as before."""
    read = READERS[view.lang]
    old: list[Decl] = []
    new: list[Decl] = []
    for v in _same_language(view):
        if v.lang == "go" and any(re.match(r"package\s+main\b", l.text) for h in v.hunks for l in h):
            continue
        for before, after in _sides(v):
            old += read(v.file, before)
            new += read(v.file, after)
    by_key: dict[tuple[str, str], list[Decl]] = {}
    for d in new:
        by_key.setdefault(d.key, []).append(d)
    names = {d.name for d in new} if view.lang in ("java", "csharp") else set()
    # `export *` brings in names the diff doesn't list, an alias keeps the members, a new base class may have them
    stars = {d.scope for d in new if d.kind == "star"} - {d.scope for d in old if d.kind == "star"}
    aliased = {d.scope + d.name for d in new if d.kind == "alias"}
    inherits = _new_bases(view) if view.lang in ("java", "csharp") else set()
    out: list[tuple[Decl, str]] = []
    seen = set()
    for d in old:
        now = by_key.get(d.key, [])
        if d.kind in ("cut", "from") or d in seen or d.scope in stars or d.scope in aliased or d.scope in inherits or \
                any(n.kind == "cut" or _still_fits(d, n, view.lang) for n in now):
            continue
        seen.add(d)
        if now:
            out.append((d, "changed"))
        elif d.name not in names:       # moved to another class: the import changes, the diff can't tell more
            out.append((d, "removed"))
    # the members of a removed type go without saying
    types = {d.scope + d.name for d, _ in out if d.kind == "type"} | {d.name for d, _ in out if d.kind == "type"}
    return [(d, how) for d, how in out if d.kind == "type" or d.scope not in types]


BASE = re.compile(r"\b(?:class|record)\s+(\w+)[^{]*?(?:\bextends\s+\w+|:\s*[A-Z]\w*)")


def _new_bases(view: FileView) -> set[str]:
    out: set[str] = set()
    for v in _same_language(view):
        before = {m.group(0) for l in v.removed if (m := BASE.search(l.text))}
        out |= {m.group(1) for h in v.hunks for l in h if l.kind == "+" and (m := BASE.search(l.text))
                and m.group(0) not in before and v.file.status != "added"}
    return out


def api_break(view: FileView) -> Iterator[Hit]:
    if not _reports_here(view):
        return
    found = broken(view)
    if view.lang in ("java", "csharp"):
        found = [(d, how) for d, how in found if d.documented]
    if not found:
        return
    listed = view.config.get("public_api") or []
    shipped = any(os.path.basename(f.path).startswith("PublicAPI.") for f in view.pr.files)      # Roslyn's API lists

    def others_use(d: Decl) -> bool:
        return d.public or shipped or any(fnmatch.fnmatch(d.path, p) for p in listed)

    found.sort(key=lambda x: (not others_use(x[0]), x[0].deprecated))
    gone = [d for d, how in found if how == "removed"]
    changed = [d for d, how in found if how == "changed"]
    parts = [f"{verb} {_names(ds)}" for verb, ds in (("removes", gone), ("changes the signature of", changed)) if ds]
    said = declared(view.pr)
    strong = any(others_use(d) and not d.deprecated for d, _ in found)
    it = "it" if len(found) == 1 else "them"
    yield Hit(None, f"This {' and '.join(parts)} ({found[0][0].path}). " + (
                  f"Code outside this repository that uses {it} stops working after the update." if strong else
                  f"If another repository uses {it}, it stops working after the update."),
              Severity.INFO if said else Severity.HIGH if strong else Severity.MEDIUM)


def _names(ds: Iterable[Decl]) -> str:
    labels = list(dict.fromkeys(f"`{d.label}`" for d in ds))
    return ", ".join(labels[:3]) + (f" and {len(labels) - 3} more" if len(labels) > 3 else "")


# -- names on the wire -------------------------------------------------------------------------------------
# types whose fields are sent to somebody: a rename there compiles and still breaks every client
WIRE_TYPE = re.compile(r"(Response|Resp|Reply|D[Tt][Oo]|Event|Message|Payload|Request|Req|Webhook|Notification)$")
INBOUND = re.compile(r"(Request|Req|Command|Input)$")
TAG_NAME = re.compile(r"""(?:@JsonProperty|@SerializedName|@JsonAlias|\[(?:property:\s*)?JsonPropertyName|\[JsonProperty)"""
                      r"""\s*\(([^)]*)\)""")
GO_TAG = re.compile(r"""^\t+([A-Z]\w*)\s+[^`]*`[^`]*\bjson:"([^",]+)""")
JAVA_FIELD = re.compile(r"^\s*(?:private|protected|public)\s+(?:final\s+)?[\w.]+(?:<[^()=]*>)?(?:\[\])*\s+(\w+)\s*(?:=[^=].*)?;")
CS_PROP = re.compile(r"^\s*(?:\[[^\]]*\]\s*)*public\s+(?:required\s+|virtual\s+)*[\w.]+(?:<[^()=]*>)?(?:\[\])*\??\s+(\w+)\s*(?:\{\s*get\b|=>)")
RECORD = re.compile(r"\brecord\s+(?:struct\s+|class\s+)?(\w+)\s*(?:<[^()]*>\s*)?(\()")
IN_PROCESS = re.compile(r":\s*[^{]*\b(INotification|IRequest|IDomainEvent|ICommand|IQuery)\b")       # MediatR and similar
IGNORED = re.compile(r"@JsonIgnore\b|\[JsonIgnore\]|\btransient\b|\bstatic\b")
MUST = re.compile(r"@(NotNull|NotBlank|NotEmpty)\b|\[(?:property:\s*)?Required\b|\brequired\s+\w")
JS_SEND = re.compile(r"\b(?:res|reply|response|ctx|c)(?:\.status\((?!\s*[45]\d\d)[^)]*\))?\.(?:json|send)\(\s*(\{)|"
                     r"\b(?:Next)?Response\.json\(\s*(\{)|\bctx\.body\s*=\s*(\{)")


@dataclass(frozen=True)
class WireField:
    type: str
    wire: str                           # the name in the JSON
    label: str
    must: bool = False


def _camel(name: str, lang: str) -> str:
    """ASP.NET Core writes `Total` as `total`."""
    return name[:1].lower() + name[1:] if lang == "csharp" else name


def _wire(view: FileView, lines: list[CodeLine]) -> Iterator[WireField]:
    lang, owner = view.lang, ""
    if lang in JS:
        text = "\n".join(l.text for l in lines)
        for m in JS_SEND.finditer(text):
            got = _call_text([CodeLine(" ", 0, text[m.end() - 1:], "")], 0, 0)
            for part in _split(got[0]) if got else []:
                if k := re.match(r"""^(?:([\w$]+)|["']([\w$-]+)["'])\s*(?::|$)""", part):
                    name = k.group(1) or k.group(2)
                    yield WireField("the response", name, name)
        return
    for i, l in enumerate(lines):
        if lang == "go":
            if m := re.match(r"^type\s+(\w+)", l.text):
                owner = m.group(1)
            if (m := GO_TAG.match(l.text)) and m.group(2) != "-":
                yield WireField(owner, m.group(2), m.group(2), 'validate:"required' in l.text)
            continue
        above = _comment_above(lines, i) + "\n" + l.text
        if IN_PROCESS.search(l.text) and (OWNER.match(l.text) or RECORD.search(l.text)):
            owner = ""
            continue
        if m := RECORD.search(l.text):
            owner = m.group(1)
            got = _call_text(lines, i, m.start(2))
            for part in _split(got[0]) if got and WIRE_TYPE.search(owner) else []:
                tags = re.findall(r'"([^"]+)"', " ".join(t.group(1) for t in TAG_NAME.finditer(part)))
                name = re.sub(r"\s*=.*", "", part).split()[-1]
                for w in tags or [_camel(name, lang)]:
                    yield WireField(owner, w, w, bool(MUST.search(part)))
            continue
        if m := OWNER.match(l.text):
            owner = m.group(3)
            continue
        m = (JAVA_FIELD if lang == "java" else CS_PROP).match(l.text)
        if m and not IGNORED.search(above) and not NOT_DATA.search(l.text):
            tags = re.findall(r'"([^"]+)"', " ".join(t.group(1) for t in TAG_NAME.finditer(_raw_above(lines, i) + l.raw)))
            if tags or (WIRE_PLAIN.search(owner) and WIRE_PATH.search(os.path.dirname(view.file.path))):
                for w in tags or [_camel(m.group(1), lang)]:
                    yield WireField(owner, w, w, bool(MUST.search(above)))


def _raw_above(lines: list[CodeLine], i: int) -> str:
    return "\n".join(s for s in _comment_above(lines, i).split("\n") if s.startswith(("@", "["))) + "\n"


TYPE_NAME = re.compile(r"\b(?:type|class|record|struct|interface)\s+(?!struct\b|class\b)(\w+)")
# without a JSON annotation, a Java field or C# property counts only where API types live
WIRE_PATH = re.compile(r"(?i)(^|/)\w*(api|dtos?|models?|web|rest|controllers?|contracts?|events?|messages?|messaging|"
                       r"payloads?|schemas?|responses?|requests?)\w*(/|$)")
WIRE_PLAIN = re.compile(r"(Response|Resp|Reply|D[Tt][Oo]|Payload|Request|Req|Webhook)$")
NOT_DATA = re.compile(r"\b\w*(Client|Service|Logger|Builder|Context|Executor|Factory|Mapper|Handler)\b[^;=]*\s\w+\s*[;={]")


def _spread_or_moved(view: FileView) -> bool:
    """`res.json({ ...base })` or `res.json(serialize(user))`: the fields may all still be there."""
    count = [0, 0]
    for sides in _sides(view):
        for n, side in enumerate(sides):
            text = "\n".join(l.text for l in side)
            for m in JS_SEND.finditer(text):
                count[n] += 1
                got = _call_text([CodeLine(" ", 0, text[m.end() - 1:], "")], 0, 0)
                if n and got and "..." in got[0]:
                    return True
    return count[1] < count[0]


def wire_break(view: FileView) -> Iterator[Hit]:
    """A JSON field that clients read or send under a name this file no longer uses."""
    old: list[WireField] = []
    new: list[WireField] = []
    for before, after in _sides(view):
        old += _wire(view, before)
        new += _wire(view, after)
    if PRIVATE_PATH.search(os.path.dirname(view.file.path)) or not old:
        return
    said = declared(view.pr)
    still = {x.wire for x in new}
    gone = list(dict.fromkeys(x for x in old if x.wire not in still))
    if view.lang in JS and _spread_or_moved(view):
        return
    # a type that is gone as a whole was moved or retired; that is not a renamed field
    heads = [{m.group(1) for side in sides for l in side if (m := TYPE_NAME.search(l.text))} for sides in zip(*_sides(view))]
    retired = heads[0] - heads[1]
    gone = [x for x in gone if x.type not in retired]
    fresh = {x.type for x in new if x.wire not in {y.wire for y in old}}
    # an old client's extra field is ignored; a renamed one arrives empty
    gone = [x for x in gone if not INBOUND.search(x.type) or x.type in fresh]
    if gone:
        yield Hit(None, f"The JSON of {gone[0].type or 'this type'} no longer has {_quoted(gone)}. Clients that still "
                        "use the old name get nothing.",
                  Severity.INFO if said else Severity.HIGH if _seen_by_clients(view, gone[0].type, fresh)
                  else Severity.MEDIUM)
        return
    known = {x.type for x in old}
    had_to = {(x.type, x.wire) for x in old if x.must}
    must = [x for x in new if x.must and INBOUND.search(x.type) and x.type in known and (x.type, x.wire) not in had_to]
    if must:
        yield Hit(None, f"{must[0].type} now requires {_quoted(must)}: requests from clients that don't send that yet "
                        "are rejected.", Severity.INFO if said else Severity.HIGH)


# pages and apps, and the API routes of a Next.js app, which serve its own pages first
FRONTEND = re.compile(r"\.(tsx|jsx|vue|svelte|dart|swift)$|(^|/)(app|pages)/api/")


def _seen_by_clients(view: FileView, type_: str, fresh: set[str]) -> bool:
    if FRONTEND.search(view.file.path) or any(FRONTEND.search(f.path) and not ctx.is_test(f.path) and f.added
                                              for f in view.pr.files):
        return False                    # the page that reads it ships in the same change
    if re.search(r"(?i)(^|/)\w*clients?(/|$)", os.path.dirname(view.file.path)):      # what this program sends to others
        return False
    if view.lang in JS:
        return True
    if view.lang == "go" and type_[:1].islower():       # often what this program reads from somebody else
        return False
    return bool(WIRE_TYPE.search(type_)) or (type_ in fresh and bool(WIRE_PATH.search(os.path.dirname(view.file.path))))


def _quoted(xs: list[WireField]) -> str:
    labels = list(dict.fromkeys(f"`{x.label}`" for x in xs))
    return ", ".join(labels[:3]) + (f" and {len(labels) - 3} more" if len(labels) > 3 else "")


# -- routes ------------------------------------------------------------------------------------------------
ROUTES = {
    "java": re.compile(r"""@(Get|Post|Put|Delete|Patch|Request)Mapping\(\s*(?:[^)"]*?\b(?:value|path)\s*=\s*)?\{?\s*"([^"]*)()\""""),
    "js": re.compile(r"""(?<!await )\b(?:app|router|server|fastify|\w+Router)\.(get|post|put|patch|delete|all)\(\s*"""
                     r"""["'`](/[^"'`]*)["'`]\s*,(?!\s*\{)()"""),
    "go": re.compile(r"""\b(?:r|e|g|mux|app|api|group|srv|http|v\d|\w*[rR]outer|\w*[mM]ux|\w*[gG]roup)\."""
                     r"""(GET|POST|PUT|PATCH|DELETE|Get|Post|Put|Patch|Delete|HandleFunc|Handle)\(\s*"""
                     r""""((?:[A-Z]+ )?/[^"]*)"\s*,(?!\s*nil\b)()"""),
}
# the same verb registered under a constant: `app.get(PATHS.health, …)`, `@GetMapping(Paths.USERS)`
NAMED_ROUTE = re.compile(r"(?i)(?:\.|@)(get|post|put|patch|delete|all|handle|handlefunc|request)(?:Mapping)?\(\s*[A-Za-z_][\w.]*\s*[,)]")
PLACEHOLDER = re.compile(r"\{(?:[^{}]|\{[^{}]*\})*\}|:\w+")
ANY_VERB = {"ALL", "REQUEST", "HANDLE", "HANDLEFUNC"}
LITERAL = re.compile(r"""["'`]([^"'`\s]*)["'`]""")


def _last_word(path: str) -> str:
    """The last part that is not a placeholder: a router prefix can move the rest elsewhere."""
    return next((p for p in reversed(PLACEHOLDER.sub("{}", path).split("/")) if p and p != "{}"), "")


def route_removed(view: FileView) -> Iterator[Hit]:
    """An endpoint that the PR's new code no longer registers. (C# has its own rule.)"""
    langs = JS if view.lang in JS else {view.lang}
    if PRIVATE_PATH.search(os.path.dirname(view.file.path)):
        return
    rx = ROUTES["js" if view.lang in JS else view.lang]

    def routes(text: str) -> dict[tuple[str, str], str]:
        out = {}
        for m in rx.finditer(text):
            verb, _, path = m.group(2).rpartition(" ")          # Go 1.22: HandleFunc("GET /users", …)
            out[(verb or m.group(1)).upper(), PLACEHOLDER.sub("{}", path).rstrip("/")] = m.group(2)
        return out

    def text(lines: Iterable[CodeLine]) -> str:
        return "\n".join(l.text for l in lines)

    views = [view]
    if _reports_here(view):             # a deleted file has no turn of its own
        views += [FileView(f, ctx.language(f.path), False, view.pr) for f in view.pr.files if f.status == "deleted"
                  and ctx.language(f.path) in langs and not ctx.is_test(f.path)]
    here: dict[tuple[str, str], str] = {}
    for v in views:
        for before, after in _sides(v):
            now = routes(text(after))
            here |= {k: p for k, p in routes(text(before)).items() if k not in now}
    if not here:
        return
    added = "\n".join(text(v.added) for v in (FileView(f, ctx.language(f.path), False, view.pr) for f in view.pr.files
                                              if ctx.language(f.path) in langs and not ctx.is_test(f.path)))
    new = routes(added)
    verbs = {m.group(1).upper() for m in NAMED_ROUTE.finditer(added)}
    words = {_last_word(m.group(1)) for m in LITERAL.finditer(added)}
    gone = []
    for (verb, path), written in here.items():
        same = {v for v, p in new if p == path}
        if verb in verbs or verb in same or same & ANY_VERB or (verb in ANY_VERB and same):     # GET is in HANDLE
            continue
        if same or _last_word(path) not in words:       # the same path under another verb is gone too
            gone.append(written)
    if gone:
        names = ", ".join(f"`{p}`" for p in gone[:3]) + (f" and {len(gone) - 3} more" if len(gone) > 3 else "")
        yield Hit(None, f"Removes or changes {len(gone)} HTTP route(s): {names}. Clients that call them get an error.",
                  Severity.INFO if declared(view.pr) else Severity.HIGH)


RULES = [
    LangRule("RISK-API-BREAK", "risk", API_LANGS, Severity.MEDIUM, "Public API removed or changed.",
             "Keep the old name or signature as a deprecated wrapper for a release, or say in the title that the "
             "change is breaking (`feat!:`).", check=api_break, confidence="high"),
    LangRule("RISK-API-FIELD", "risk", API_LANGS, Severity.HIGH, "A JSON field that clients use is renamed or removed.",
             "Send both names for a release (or read the old one as an alias), or say in the title that the change is "
             "breaking (`feat!:`).", check=wire_break),
    LangRule("RISK-API-ROUTE", "risk", JS | {"go", "java"}, Severity.HIGH, "HTTP route removed or renamed.",
             "Keep the old route as an alias or a redirect for a release, or say in the title that the change is "
             "breaking (`feat!:`).", check=route_removed),
]
