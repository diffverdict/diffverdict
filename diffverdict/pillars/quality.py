"""Code-quality pillar: complexity, error handling, debug leftovers, suppressions, duplication."""
from __future__ import annotations

import re
from collections import Counter

from .. import context as ctx
from .. import langs
from ..notebook import is_notebook
from ..models import FileChange, PillarResult, PullRequest, Severity
from .base import Pillar

BRANCH = re.compile(r"^\s*(if|elif|else if|for|while|case|catch|except|switch)\b|\?\s.*\s:\s|&&|\|\|")
DEBUG_STMT = {
    "python": re.compile(r"^\s*(print\(|pprint\(|breakpoint\(\)|import pdb|pdb\.set_trace)"),
    "javascript": re.compile(r"^\s*(console\.(log|debug|trace)\(|debugger;?)"),
    "typescript": re.compile(r"^\s*(console\.(log|debug|trace)\(|debugger;?)"),
    "go": re.compile(r"^\s*fmt\.Print(ln|f)?\("),
}
BROAD_EXCEPT = re.compile(r"^\s*except\s*:|^\s*except\s+(Exception|BaseException)\s*(as\s+\w+)?\s*:|"
                          r"catch\s*\(\s*\w*\s*\)\s*\{\s*\}")
SWALLOW = re.compile(r"^\s*(pass|continue)\s*$")
SUPPRESS = re.compile(r"#\s*type:\s*ignore|#\s*noqa|#\s*pylint:\s*disable|eslint-disable|@ts-ignore|"
                      r"@ts-nocheck|@SuppressWarnings|//\s*nolint")
TODO = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")
# v7.10: a sentence often wraps so that a comment line starts with "return", "class", "for" or "let". The word alone made
# most of these findings prose, so what follows it has to have the shape of code as well
_CALL = r"[\w.$]+\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)"
COMMENTED_CODE = re.compile(
    r"^\s*(#|//)\s*(?:def\s+\w+\s*[(:]|class\s+\w+\s*(?:[({:<]|(?:extends|implements)\b)|function\s*\w*\s*\(|"
    r"import\s+(?:[\w*{][\w.*{}, ]{0,200}?\sfrom\s+)?['\"][^'\"]+['\"];?\s*$|import\s+(?:static\s+)?[\w.]+\.[\w.*]+;?\s*$|"
    r"import\s+\w+(?:\s+as\s+\w+)?;?\s*$|(?:if|for|while)\s*\(.*\)\s*(?:\{.*|.*;)?\s*$|(?:if|while)\s[^.]*[=<>(\[][^.]*:\s*$|"
    r"for\s+\w+(?:\s*,\s*\w+)*\s+in\s+.*:\s*$|(?:if|for)\s.*\{\s*$|\w+\s*:?=\s*\w+\(|" + _CALL + r";?\s*$|"
    r"return\s+(?:[^ ].*;|None|True|False|nil|null|true|false|" + _CALL + r")\s*$|return;\s*$|"
    r"(?:const|let|var)\s+(?:mut\s+)?[\w${\[][^=.]{0,60}=[^=])")
# C# statements end in `;` or open a block, which prose does not: `// var x = Load();`, `// if (x) {`
CS_COMMENTED = re.compile(r"^\s*//\s*(?:(?:public|private|protected|internal|await|var|throw|using|if|foreach|return|"
                          r"else)\b.*[;{]\s*$|[\w.]+\s*=\s*[^=].*;\s*$|[\w.]+\(.*\);\s*$)")
# a suppression that says why (`// EF generates this SQL`, `Justification = "..."`) is a decision, not a leftover
CS_SUPPRESS = re.compile(r"^\s*#pragma\s+warning\s+disable\b(?!.*//\s*\S+\s+\S+\s+\S)|^\s*#nullable\s+disable\b|"
                         r"\[(?:assembly:\s*|module:\s*)?(?:[\w.]+\.)?SuppressMessage\((?!.*\bJustification\s*=)")
COMMENT_LINE = re.compile(r"^\s*(#|//|\*|--)")
FUNC_DEF = re.compile(r"^(\s*)(async\s+def|def|function|func|public|private|protected)\s+\w+|"
                      r"^(\s*)(const|let)\s+\w+\s*=\s*(async\s*)?\(.*\)\s*=>")
# An access modifier starts a function only when a parameter list comes before any `=`, `{` or `;`
MODIFIED_FUNC = re.compile(r"^\s*(public|private|protected)\b(?![^=({;]*\b(class|interface|struct|enum|record|"
                           r"object|trait|namespace|delegate|event)\b)[^=({;]*\(")
# Function headers FUNC_DEF does not know. Missing them made the function *above* look as long as both
# together, and hid the long one: Go receivers, `export function`, C# and Java methods without `public`.
_TYPED = (r"^\s*(?=[\w(])(?!(?:return|new|else|throw|await|yield|if|for|foreach|while|switch|using|lock|catch|case|"
          r"when|goto|do|try|var|assert|package|import)\b)(?![^(]*\b(?:class|interface|struct|enum|record|delegate|event)\b)"
          r"(?:[\w<>\[\],.?*&:~]+\s+)+[\w.:~*&]+(?:<[^()]{0,80}>)?\s*\([^;=]*(?:=[^;=>]*)*$")
_JS_FUNC = (r"^\s*export\s+(?:default\s+)?(?:async\s+)?function\b|^\s*async\s+function\b|"
            r"^\s*export\s+const\s+\w+\s*=\s*(?:async\s*)?\([^)]*\)[^=]*=>\s*\{\s*$|"
            r"^\s*(?:(?:static|async|get|set|override|readonly)\s+|\*\s*)*"
            r"(?!(?:if|for|while|switch|catch|with|function|return)\b)[#\w$]+\s*\([^()]*\)\s*(?::\s*[^{=]+)?\{\s*$")
_C_FUNC = _TYPED + r"|^[\w:<>]+::~?\w+\([^;]*$"          # a constructor outside its class has no type: `Parser::Parser(int x)`
_MODS = r"^\s*(?:@\w+\s+)*(?:(?:public|private|protected|internal|open|override|final|static|class|abstract|inline|" \
        r"suspend|operator|implicit|mutating|local|fileprivate|package)(?:\[\w+\])?\s+)*"
MORE_FUNCS = {
    "go": re.compile(r"^func\s*\([^)]*\)\s*\w+"),
    "rust": re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:const|async|unsafe|extern(?:\s+\"\w+\")?)\s+)*fn\s+\w+"),
    "kotlin": re.compile(_MODS + r"fun\b"), "scala": re.compile(_MODS + r"def\s"),
    "swift": re.compile(_MODS + r"(?:func\s|init\??\()"), "php": re.compile(_MODS + r"function\s+&?\w"),
    "lua": re.compile(_MODS + r"function\s"),
    # v7.10: these had no function at all for the length and complexity checks (decision 0035)
    "c": re.compile(_C_FUNC), "cpp": re.compile(_C_FUNC), "d": re.compile(_TYPED), "groovy": re.compile(_TYPED),
    "objc": re.compile(r"^[-+]\s*\(|" + _C_FUNC),
    # not `build`, nor Phoenix's `render`: a page is long because it is a page
    "dart": re.compile(r"^\s*(?!(?:const|final|new|return|else|throw|await|yield|if|for|while|switch|case|var|assert|late|in)\b)"
                       r"(?:[\w<>?,.\[\]]+\s+)+(?!build\b|get\b)\w+(?:<[^()]*>)?\([^;]*(?:\{|\(|,)\s*$"),
    "zig": re.compile(r"^\s*(?:(?:pub|export|inline|noinline|extern(?:\s+\"\w+\")?)\s+)*fn\s+\w"),
    "odin": re.compile(r"^\w+\s*::\s*(?:#\w+\s+)*proc\b"), "gleam": re.compile(r"^\s*(?:pub\s+)?fn\s+\w"),
    "nim": re.compile(r"^\s*(?:proc|func|method|iterator|template|macro)\s+\S"),
    "elixir": re.compile(r"^\s*def(?:p|macrop?)?\s+(?!render\b)\w"), "erlang": re.compile(r"^[a-z]\w*\(.*(?:->|,|\()\s*$"),
    "shell": re.compile(r"^\s*(?:function\s+)?[\w:.-]+\s*\(\)\s*[{(]?\s*$|^\s*function\s+[\w:.-]+\s*\{?\s*$"),
    "powershell": re.compile(r"(?i)^\s*(?:function|filter)\s+[\w:-]+"), "perl": re.compile(r"^\s*sub\s+\w"),
    "r": re.compile(r"^\s*[\w.]+\s*(?:<-|=)\s*function\s*\("), "clojure": re.compile(r"^\(def(?:n-?|macro|method)\s"),
    "fortran": re.compile(r"(?i)^\s*(?!end\b)(?:[\w()=*]+\s+)*(?:subroutine|function)\s+\w+\s*(?:\(|$)"),
    "pascal": re.compile(r"(?i)^\s*(?:class\s+)?(?:procedure|function|constructor|destructor)\s+[\w.]+"),
    "elisp": re.compile(r"^\((?:cl-)?def(?:un|macro|subst|method|generic)\s"), "racket": re.compile(r"^\s*\(define\s+\("),
    "vim": re.compile(r"^\s*(?:export\s+)?(?:def|fu(?:n(?:ction)?)?)!?\s+[\w:#.<>]+\("), "tcl": re.compile(r"^\s*proc\s"),
    "cython": re.compile(r"^\s*(?:cp?def|def)\s.*\("),
    "csharp": re.compile(_TYPED), "java": re.compile(_TYPED),
    "glsl": re.compile(_C_FUNC), "hlsl": re.compile(_C_FUNC), "qml": re.compile(r"^\s*function\s+\w+\s*\("),
    "matlab": re.compile(r"^\s*function\s"), "awk": re.compile(r"^\s*func(?:tion)?\s+\w"),
    "verilog": re.compile(r"^\s*(?:virtual\s+|static\s+|protected\s+|local\s+)*(?:task|function)\b"),
    "vbscript": re.compile(r"(?i)^\s*(?:(?:public|private)\s+)?(?:sub|function)\s+\w"),
    "javascript": re.compile(_JS_FUNC), "typescript": re.compile(_JS_FUNC),
    "vue": re.compile(_JS_FUNC), "svelte": re.compile(_JS_FUNC), "astro": re.compile(_JS_FUNC),
}
TS_ANY = re.compile(r":\s*any\b|as\s+any\b")
# what a script or a command prints is its output. A debugger statement is a leftover there too
PRINTS = re.compile(r"(^|/)(scripts?|bin|cmd|cli|hack|tools?|ci|\.github|benchmarks?|benches|examples?)/|(^|/)[\w-]*cli\.\w+$")
STOPS = re.compile(r"^\s*(breakpoint\(|import pdb|pdb\.|debugger\b)")


# Blocks that make code harder to follow (the set SonarSource's S134 counts, in every language's spelling).
# Classes, functions, namespaces and object or markup literals indent code without making it harder to
# follow: counting indentation instead reported 2,209 TypeScript and 747 C# files on the public replay.
CONTROL_BLOCK = re.compile(r"^[}\s]*(?:else\s*(?:if|unless)|if|elif|elsif|elseif|else|for|foreach|while|until|"
                           r"unless|loop|repeat|do|switch|match|when|select(?=\s*\{)|try|catch|except|rescue|begin|"
                           # `case x in` / `case x` open a block; `case 1:` is a branch of one already counted
                           r"case\b(?!.*(?::|=>|->)\s*\{?\s*$))\b(?!\s*[:=.,)])", re.I)
_LABEL = re.compile(r"^\s*(#\s*(if|ifdef|ifndef|else|elif|endif|region|endregion|pragma|define|nullable)\b|\w+:$)")


def _indent(text: str) -> int:
    t = text.expandtabs(4)
    return len(t) - len(t.lstrip())


def _deepest_new_block(view: langs.FileView, limit: int) -> tuple[langs.CodeLine, int] | None:
    """The new control-flow block nested deepest, if that makes `limit` or more blocks inside each other.

    Reads each hunk with its context lines. Depth comes from comparing indentation with the enclosing
    openers, never from dividing by an assumed unit, so 2 spaces, 4 spaces and tabs read the same."""
    worst = None
    for h in view.new_hunks:
        stack: list[int] = []
        for l in h:
            t = l.text.strip()
            if not t or t[0] in "{(" and len(t) <= 2 or _LABEL.match(l.text):
                continue
            i = _indent(l.text)
            while stack and stack[-1] >= i:
                stack.pop()
            if CONTROL_BLOCK.match(l.text):
                stack.append(i)
                new = l.kind == "+" and not l.moved and not t.endswith((";", " continue", " break", " return"))
                if new and len(stack) >= max(limit, worst[1] + 1 if worst else 0):     # one-line guards are the cure
                    worst = (l, len(stack))
    return worst


def is_function(text: str, lang: str) -> bool:
    """Does this line start a function? A property, field or class with an access modifier does not."""
    m = FUNC_DEF.search(text)
    if m and lang == "elixir":
        m = None
    if m and (m.group(2) not in {"public", "private", "protected"} or MODIFIED_FUNC.search(text)):
        return True
    return lang in MORE_FUNCS and MORE_FUNCS[lang].search(text) is not None


def _catches(text: str, lang: str) -> bool:
    """v7.10: the handler is code, not a comment about one, text in a string or Ruby's `except: nil`."""
    code = langs.blank_strings(ctx.code_only([text], lang)[0])
    m = BROAD_EXCEPT.search(code)
    return m is not None and (lang in ("python", "gdscript") or "except" not in m.group(0))


# EF Core writes migrations named <timestamp>_Name.cs: their length and repetition are not the author's
EF_MIGRATION = re.compile(r"(^|/)\d{14}_[^/]+\.cs$")


HEAD_GOES_ON = re.compile(r"=>|->|:|where\b|throws\b|=|requires\b|noexcept\b|const\s*(?:\{|$)")


def _printed_by_main(view: langs.FileView) -> set[int]:
    """Lines that print from `main()` or under `if __name__ == "__main__":`. That is a command's output, not a
    debug statement somebody forgot. Known only where the diff shows the header."""
    out: set[int] = set()
    for hunk in view.new_hunks:
        inside: int | None = None           # the indentation of the header we are below
        for l in hunk:
            if not l.raw.strip():
                continue
            indent = len(l.raw) - len(l.raw.lstrip())
            if re.match(r"\s*(async\s+)?def\s+main\s*\(|if\s+__name__\s*==", l.raw):
                inside = indent
            elif inside is not None and re.match(r"\s*(async\s+)?def\s|class\s", l.raw):
                inside = None
            elif inside is not None and indent <= inside and not re.match(r"\s*[)\]}]", l.raw):
                inside = None
            elif inside is not None and re.match(r"\s*print\(", l.raw):
                out.add(l.number)
    return out


def _until_dedent(body: list[langs.CodeLine]) -> list[langs.CodeLine]:
    """Cut a function at the first line back at its own indentation (braces and signature closers aside)."""
    base = _indent(body[0].text)
    opened, head = False, langs.blank_strings(body[0].text)
    for j, l in enumerate(body[1:], 1):
        t = l.text.strip()
        if not t or _LABEL.match(l.text):
            continue
        if _indent(l.text) > base:
            opened = True
        elif t[0] in "})]" and not t.rstrip().endswith(("{", ":", "=>")) and opened and "(" not in t[1:]:
            return body[:j + 1]
        elif t[0] not in "{})]" and (opened or not HEAD_GOES_ON.match(t) and head.count("(") <= head.count(")")):
            return body[:j]         # `opened` is still False after a one-line function: `def twice = 2 * x`
    return body


class QualityPillar(Pillar):
    name = "quality"
    title = "Code Quality"
    default_weight = 0.15

    def analyze(self, pr: PullRequest) -> PillarResult:
        c = self.config
        F = []
        max_line = c.get("max_line_length", 120)
        max_func = c.get("max_function_lines", 60)
        max_nest = c.get("max_nesting", 4)
        added_code_lines = 0
        moved = ctx.moved_lines(pr.files)

        for f in pr.files:
            lang = ctx.language(f.path)
            if not ctx.is_code(f.path) or f.is_binary or ctx.is_generated(f.path):
                continue
            added_code_lines += len(ctx.read_lines(f))
            long_lines = 0
            dbg_rx = None if is_notebook(f.path) else DEBUG_STMT.get(lang)      # a notebook prints to show its results
            cli_output = _printed_by_main(langs.FileView(f, lang, False, pr)) if lang == "python" else set()
            hash_is_code = lambda t, on=not ctx.hash_comments(lang): on and t.lstrip().startswith("#")  # noqa: E731
            prev = ""
            in_dead_block, last_no = False, 0
            ef_migration = EF_MIGRATION.search(f.path) is not None
            for ln in ctx.read_lines(f):
                t = ln.text
                in_dead_block = in_dead_block and ln.number <= last_no + 2 and \
                    (not t.strip() or bool(COMMENT_LINE.match(t)))
                last_no = ln.number
                if ctx.is_moved(t, moved):       # v6: moved code was reviewed when it was written
                    prev = t
                    continue
                if len(t) > max_line:
                    long_lines += 1
                if dbg_rx and dbg_rx.search(t) and not ctx.is_test(f.path) and \
                        (STOPS.search(t) or not PRINTS.search(f.path) and not (f.added and f.added[0].number == 1
                                                                               and f.added[0].text.startswith("#!"))) and \
                        not (lang == "python" and ln.number in cli_output):
                    F.append(self.finding("QUAL-DEBUG", Severity.LOW, "Debug statement left in code.",
                                          file=f.path, line=ln.number, evidence=t.strip()[:120],
                                          suggestion="Use the project logger or remove it."))
                if BROAD_EXCEPT.search(t) and _catches(t, lang):
                    F.append(self.finding("QUAL-BROAD-EXCEPT", Severity.MEDIUM,
                                          "Overly broad exception handler.", file=f.path, line=ln.number,
                                          evidence=t.strip()[:120],
                                          suggestion="Catch the specific exceptions you can handle."))
                if SWALLOW.search(t) and BROAD_EXCEPT.search(prev):
                    # v2: HIGH, a silent `except: pass` turns failures into silent data loss
                    F.append(self.finding("QUAL-SWALLOW", Severity.MEDIUM if is_notebook(f.path) else Severity.HIGH, "Exception silently swallowed.",
                                          file=f.path, line=ln.number,
                                          suggestion="Log or re-raise; silent failures are hard to debug."))
                if SUPPRESS.search(t) or lang == "csharp" and not ef_migration and CS_SUPPRESS.search(t):
                    F.append(self.finding("QUAL-SUPPRESS", Severity.LOW, "Linter/type-checker suppression added.",
                                          file=f.path, line=ln.number, evidence=t.strip()[:120]))
                if TODO.search(t):
                    F.append(self.finding("QUAL-TODO", Severity.LOW, "TODO/FIXME added.", file=f.path,
                                          line=ln.number, evidence=t.strip()[:120]))
                if not in_dead_block and (len(t) < 400 and COMMENTED_CODE.search(t) and not hash_is_code(t) or lang == "csharp" and CS_COMMENTED.search(t)):
                    in_dead_block = True      # one finding per commented-out block, not one per line
                    F.append(self.finding("QUAL-COMMENTED-CODE", Severity.LOW, "Commented-out code.",
                                          file=f.path, line=ln.number, evidence=t.strip()[:120]))
                if lang == "typescript" and not ctx.is_test(f.path) and TS_ANY.search(
                        langs.blank_strings(ctx.code_only([t], lang)[0])):
                    F.append(self.finding("QUAL-TS-ANY", Severity.LOW, "`any` type weakens type safety.",
                                          file=f.path, line=ln.number))
                prev = t
            if long_lines > 3:
                F.append(self.finding("QUAL-LONG-LINES", Severity.LOW,
                                      f"{long_lines} lines exceed {max_line} chars.", file=f.path))
            if not ef_migration:
                view = langs.FileView(f, lang, ctx.is_test(f.path), pr, moved)
                F.extend(self._structure(view, max_func, max_nest))

        F.extend(self._duplication(pr))
        pack = langs.findings(self, pr)
        # `catch (Exception) { }` is one problem: the C# rule says more about it than the generic one
        caught = {(x.file, x.line) for x in pack if x.rule in ("QUAL-CS-EMPTY-CATCH", "QUAL-CS-SWALLOW")}
        F = [x for x in F if x.rule != "QUAL-BROAD-EXCEPT" or (x.file, x.line) not in caught] + pack
        summary = "Clean." if not F else f"{len(F)} quality finding(s) over {added_code_lines} added code lines."
        return self.result(F, summary, added_code_lines=added_code_lines)

    # -- structural metrics --------------------------------------------------------------------
    def _structure(self, view: langs.FileView, max_func: int, max_nest: int):
        out = []
        deep = _deepest_new_block(view, max_nest)
        if deep:
            line, depth = deep
            out.append(self.finding("QUAL-NESTING", Severity.MEDIUM,
                                    f"Deeply nested code ({depth} control-flow blocks inside each other).", file=view.file.path,
                                    line=line.number, evidence=line.raw.strip()[:120],
                                    suggestion="Extract functions / use guard clauses."))
        # function length + branch count for functions fully inside the added lines
        for h in view.hunks:
            run: list[langs.CodeLine] = []
            for l in [*h, None]:
                if l is not None and l.kind == "+":
                    run.append(l)
                    continue
                if l is not None and l.kind == "-":     # an edit inside the run does not interrupt it
                    continue
                out += self._functions(run, view, max_func)
                run = []
        return out

    def _functions(self, run: list[langs.CodeLine], view: langs.FileView, max_func: int):
        starts = [i for i, l in enumerate(run) if is_function(l.text, view.lang)]
        long_until = tangled_until = 0      # a function inside one already reported says nothing new
        for s in starts:
            body = _until_dedent(run[s:])
            n = sum(1 for l in body if l.raw.strip())
            branches = sum(1 for l in body if BRANCH.search(l.text))
            name = body[0].raw.strip()[:60]
            if n > max_func and s >= long_until and not view.is_test:      # v7.10: a table of cases is long, and fine
                long_until = s + len(body)
                yield self.finding("QUAL-LONG-FUNC", Severity.MEDIUM,
                                   f"Long function ({n} lines): `{name}`", file=view.file.path,
                                   line=body[0].number,
                                   suggestion="Split into smaller units with one responsibility.")
            if branches > 12 and s >= tangled_until:
                tangled_until = s + len(body)
                yield self.finding("QUAL-COMPLEXITY", Severity.MEDIUM,
                                   f"High cyclomatic complexity (~{branches + 1}): `{name}`",
                                   file=view.file.path, line=body[0].number)

    def _duplication(self, pr: PullRequest):
        counts: Counter[str] = Counter()
        for f in pr.files:
            if not ctx.is_code(f.path) or ctx.is_generated(f.path) or EF_MIGRATION.search(f.path):
                continue
            for l in f.added:
                t = l.text.strip()
                if len(t) >= 30 and not t.startswith(("#", "//", "import ", "from ", "*")):
                    counts[t] += 1
        dups = [t for t, n in counts.items() if n >= 3]
        if len(dups) >= 3:
            return [self.finding("QUAL-DUPLICATION", Severity.MEDIUM,
                                 f"{len(dups)} non-trivial lines repeated 3+ times (copy-paste).",
                                 evidence=dups[0][:120], suggestion="Extract the shared logic.")]
        return []
