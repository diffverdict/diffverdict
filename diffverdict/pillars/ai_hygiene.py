"""AI-hygiene pillar: signals typical of unreviewed, AI-generated ("vibe-coded") changes.

None of these mean "AI wrote it" on their own; they flag code that was likely pasted without the
author reading it: chat transcripts in source, stubs presented as finished work, placeholder
config, narrating comments and imports nobody uses.
"""
from __future__ import annotations

import re

from .. import context as ctx
from .. import langs, notebook
from ..models import PillarResult, PullRequest, Severity
from .base import Pillar
from .security import _in_plain_string

# v7.8.1: a product noun after "an AI" (an AI chatbot, an AI request) means the text is about a product
CHAT_LEAK = re.compile(r"(?i)(as\s+an\s+ai\b(?!\s+(?:chatbot|assistant|agent|bot|crawler|tool|product|feature|request|provider)s?\b|\s+(?:endpoint|system|workload|backend|gateway|service|app|application)s?\b(?![^.!?]*\bI\b))|as\s+a\s+language\s+model|here('s| is) the (updated|corrected|full|complete|"
                       r"revised) (code|version|implementation)|i hope this helps|certainly!|let me know if you"
                       r"|feel free to (adjust|modify)|^\s*```)")
# people write these too, to whoever maintains the code after them: ask, don't block
PEOPLE_SAY = re.compile(r"(?i)^(?:feel\s+free\s+to|let\s+me\s+know\s+if\s+you)")
# v7.10: "must implement #scope" and "Implement this method to ..." speak to whoever writes the subclass
STUB = re.compile(r"(?i)raise\s+NotImplementedError(?!\s*[(,]\s*[frbu]?['\"][^'\"]*(?:must|should|need|subclass|overrid|abstract|does\s?n.t\s+support|not\s+supported))|throw\s+new\s+Error\(\s*['\"]not implemented|"
                  r"\b(your|insert|add)\s+(code|logic|implementation)\s+here\b|\bimplement (?:this|me)\b(?:[.!:]*['\"`]\s*\)|[ \t.!:]*$|[ \t.!:]*(?:\*/|-->)|\s*(?:later|here)\b|!)|"
                  r"^\s*pass\s*#\s*(todo|implement)|lorem ipsum|"
                  r"\b(dummy|fake|mock)\s+(implementation|data|response)\b")
# "placeholder" on its own is mostly an input's hint text or a template slot: on 10,377 public PRs it made 1,099 of
# the 1,128 stub findings. It counts in a comment that calls the code itself one.
STUB_NOTE = re.compile(r"(?i)(?://|#|/\*|^\s*\*|<!--|--)\s*(?:"
                       r"placeholder\s*(?:[.:!]*\s*(?:\*/|-->)?\s*$|(?:implementation|logic|code|function|method|values?|data|"
                       r"response|result|entry\s+point|until|for\s+now|for\s+(?:the\s+)?(?:actual|real|future)|-\s|—)\b)|"
                       r"(?:this\s+is|just|only|currently|for\s+now|temporary|simple|using|return(?:s|ing)?)\s+"
                       r"(?:\w+\s+){0,2}placeholder\b|"
                       r".*\bplaceholder\s+(?:implementation|logic|until|for\s+now|for\b.*\bimplementation)\b)|"
                       r"\breturn\s+['\"]placeholder['\"]")
PLACEHOLDER_CFG = re.compile(r"(?i)(your[-_]?(api[-_]?)?(key|token|secret|password)[-_]?here|(?-i:YOUR_[A-Z_]*KEY)|['\"]your[-_](?:api[-_])?(?:key|token|secret|password)['\"]|"
                             r"<your[-_ ]\w+>|(?<![A-Za-z])change[-_]?me(?![A-Za-z])|replace[-_ ]me|xxx+[-_]?key)")
NARRATING = re.compile(r"(?i)^\s*(#|//)\s*(this (function|method|line|code)|we (now|then)|now we|"
                       r"(increment|decrement|initiali[sz]e|loop (through|over)|iterate (through|over)|"
                       r"return (the|a)|define (a|the)|create (a|the)|call (the|a)|import (the|necessary)|"
                       r"set (the|a)|check if|get (the|a))\b)")
# v7.6: where a markdown fence is legitimate text. A replay of the top-200 repositories failed six merged PRs for
# a bare ``` line, at least five of them in test scripts that build markdown. In languages with multi-line strings
# the fence may be content; in JavaScript, TypeScript and Go it can't be (it would end the string).
FENCE = re.compile(r"^\s*```")
NO_FENCE_IN_STRINGS = {"javascript", "typescript", "go"}
TRIPLE_QUOTE_LANGS = {"python", "java", "kotlin", "scala", "swift", "csharp", "dart", "groovy", "julia", "elixir"}
BLOCK_COMMENT_LANGS = {"javascript", "typescript", "go", "java", "kotlin", "scala", "swift", "csharp", "dart",
                       "groovy", "rust", "c", "cpp", "php", "objc"}
TRIPLE_QUOTE = re.compile(r"\"{3}|'{3}")
# an opener that can't be a closer seen from outside the hunk: `x = """`, `f("""`, or text right after the quotes
CLEAR_OPENER = re.compile(r"""[=(,:\[{+]\s*[rbfuRBFU$]{0,2}$""")
# `<<` is also append and shift (`items << item`, `1 << BITS`), so each language gets its own heredoc syntax
HEREDOC = {
    "shell": re.compile(r"""(?<!<)<<(?!<)-?\s*\\?(["']?)([A-Za-z_]\w*)\1"""),
    "ruby": re.compile(r"""(?:^|[\s=(,])<<[~-]?(["'`]?)([A-Z_][A-Z0-9_]*)\1"""),
    "perl": re.compile(r"""(?:^|[\s=(,])<<~?(["']?)([A-Z_][A-Z0-9_]*)\1"""),
    "php": re.compile(r"""<<<\s*(["']?)([A-Za-z_]\w*)\1"""),
}
# v7.6: a comment that stands in for code the assistant left out. Leading dots are the assistants' own marker
# ("// ... existing code ...", "// ... keep existing code (auth) ..."). Without them the whole comment has to say
# that some code stays as it is ("# existing validation remains the same"), which people write too.
_UNCHANGED = (r"(?:(?:(?:is|are|remains?|stays?|kept|keep)\s+)?(?:exactly\s+)?(?:the same|unchanged|as[ -]is|as before|"
              r"same as (?:before|above))(?:\s+as (?:before|above))?|(?:goes )?here|remains?|no changes|"
              r"(?:is |are )?(?:omitted|elided)(?: for (?:brevity|clarity))?)")
_NOUN = (r"(?:code|implementation|component|function|logic|methods?|class|file|imports?|handlers?|validations?|"
         r"checks?|fields|props|properties|routes|endpoints?|helpers|cases|tests|config(?:uration)?)")
# up to four words without a verb: "existing state and effects", not "existing rows are deleted first"
_WORDS = r"(?:(?!(?:is|are|was|were|will|must|should|have|has|had|can|may|to|from|that|which|if|when)\b)[\w/-]+\s*){1,4}?"
ELIDED_DOTS = re.compile(
    rf"(?i)^(?:\.{{3}}|…)\s*[(\[]?\s*(?:(?:keep|the|your|all)\s+){{0,3}}"
    rf"(?:(?:existing|remaining|other|previous|original)\s+{_WORDS}(?:{_UNCHANGED})?"
    rf"|rest\s+(?:of\s+(?:the\s+|your\s+|this\s+)?{_WORDS})?(?:{_UNCHANGED})?|unchanged|same as before|no changes)"
    r"\s*[)\]]?\s*(?:\([^)]*\))?\s*(?:\.{3}|…)?\s*(?:\([^)]*\))?\.?$")
ELIDED_PLAIN = re.compile(
    rf"(?i)^[(\[]?(?:(?:the|your|all)\s+)?(?:rest of (?:the|your|this)|existing|remaining|other|previous|original)\s+"
    rf"(?:\w+\s+){{0,2}}?{_NOUN}\s*,?\s*{_UNCHANGED}[)\]]?\s*(?:\.{{1,3}}|…)?$")
CODE_LIKE = re.compile(r"[=(){}\[\];<>]|:\s*$|^\s*(return|end|else|import|from|break|continue)\b")
COMMENT_BODY = re.compile(r"^\s*(?:\{\s*)?(?://+|/\*+|#+|--|<!--|\*)\s*(.*?)\s*(?:\*+/\s*\}?|-->)?\s*$")
HUNK_START = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def _quoted_lines(f, lang: str) -> set[int]:
    """New-file line numbers inside a multi-line string, heredoc or block comment whose opener *and* closer are
    both in the hunk. Anything less certain is left out, so the fence is still reported."""
    out: set[int] = set()
    heredoc = HEREDOC.get(lang)
    for hunk in f.hunks:
        head, _, body = hunk.partition("\n")
        m = HUNK_START.match(head)
        if not m:
            continue
        no, closer, inside = int(m.group(1)), None, []
        for raw in body.split("\n"):
            if raw.startswith(("-", "\\")):
                continue
            t, was_open = raw[1:], closer
            if closer is None:
                # comments, and a quoted delimiter such as '"""', open nothing
                code = "" if t.lstrip().startswith(("#", "//")) else re.split(r"\s(?:#|//)", t)[0]
                code = re.sub(r"""'"{3}'|"'{3}\"""", "", code)
                if heredoc and (h := heredoc.search(code)):
                    closer = h.group(2)
                elif lang in BLOCK_COMMENT_LANGS and t.strip().endswith("*/") and "/*" not in t and not re.search(r"""['"`]""", t):
                    out.update(range(int(m.group(1)), no))      # the comment that ends here opened above the hunk
                elif lang in BLOCK_COMMENT_LANGS and code.lstrip().startswith("/*"):
                    closer = None if "*/" in code else "*/"
                elif lang in TRIPLE_QUOTE_LANGS and len(q := list(TRIPLE_QUOTE.finditer(code))) % 2:
                    q = q[-1]
                    if f.status == "added" or CLEAR_OPENER.search(code[:q.start()]) or code[q.end():].strip():
                        closer = q.group(0)
            elif heredoc and closer not in ("*/",):
                if t.strip().rstrip(";,)") == closer:
                    closer = None
            elif closer in t:
                closer = None
            if was_open:
                inside.append(no)
                if closer is None:
                    out.update(inside)
                    inside = []
            no += 1
    return out


PY_IMPORT = re.compile(r"^\s*(?:from\s+[\w.]+\s+)?import\s+(.+)$")


def _open_string(hunk, i: int) -> bool:
    """Whether line `i` may sit inside a multi-line string (a prompt or template) that starts or ends elsewhere."""
    for part in (hunk[:i], hunk[i + 1:]):
        text = "\n".join(l.raw for l in part if l.kind != "-")
        if any(text.count(q) % 2 for q in ('"""', "'''", "`")):
            return True
    return False


class AIHygienePillar(Pillar):
    name = "ai_hygiene"
    title = "AI Hygiene"
    default_weight = 0.10

    def analyze(self, pr: PullRequest) -> PillarResult:
        F = []
        comment_lines = code_lines = 0
        narrating = 0
        moved = ctx.moved_lines(pr.files)
        for f in pr.files:
            if not (ctx.is_code(f.path) or f.path.endswith((".yml", ".yaml", ".json", ".toml", ".env"))):
                continue
            is_test = ctx.is_test(f.path)
            lang = ctx.language(f.path)
            has_fence = any(FENCE.match(l.text) for l in f.added)
            quoted = _quoted_lines(f, lang) if has_fence else set()
            # a new file that starts or ends with a fence is a pasted answer, whatever the language
            filled = [l.number for l in f.added if l.text.strip()] if f.status == "added" else []
            ends = {filled[0], filled[-1]} if filled else set()
            for l in ctx.read_lines(f):      # not the prose and outputs of a notebook
                t = l.text
                if ctx.is_moved(t, moved):
                    continue
                leak = CHAT_LEAK.search(t)
                # v7.5: a markdown fence inside a YAML/JSON value (cloudposse's README.yaml, issue templates) is
                # documentation, not a pasted chat; in code files it still is
                fence_only = leak is not None and leak.group(0).strip() == "```"
                # v7.10: an indented fence where strings span lines is an example in a docstring that opens above the hunk
                # (Julia writes docstrings at column 0)
                in_text = lang in TRIPLE_QUOTE_LANGS | {"rust"} and l.number not in ends and \
                    (lang == "julia" or re.match(r"\s{2,}|\t", t))
                if fence_only and (not ctx.is_code(f.path) or l.number in quoted or in_text):
                    leak = None
                # v7.11: notebooks hold Markdown, and example conversations are what many of them are about
                in_notebook = notebook.is_notebook(f.path)
                if fence_only and in_notebook:
                    leak = None
                if leak and fence_only and lang not in NO_FENCE_IN_STRINGS and l.number not in ends:
                    # v7.6: it may be content of a string that opens outside the diff: ask, don't block
                    F.append(self.finding("AI-CHAT-LEAK", Severity.MEDIUM if is_test else Severity.HIGH,
                                          "Markdown code fence in a source file; possibly pasted from a chat.",
                                          file=f.path, line=l.number, evidence=t.strip()[:120],
                                          suggestion="Remove the fence if it was pasted; keep it if it is text the "
                                                     "code prints or tests."))
                elif leak and all(PEOPLE_SAY.match(x.group(0)) for x in CHAT_LEAK.finditer(t)):
                    F.append(self.finding("AI-CHAT-LEAK", Severity.MEDIUM if is_test else Severity.HIGH,
                                          "Comment that reads like a chat assistant's reply.", file=f.path,
                                          line=l.number, evidence=t.strip()[:120],
                                          suggestion="Remove it if it was pasted; keep it if a person wrote it to "
                                                     "the reader."))
                elif leak and is_test and all(_in_plain_string(t, x.start()) for x in CHAT_LEAK.finditer(t)):
                    # what a test feeds to the code under test: a prompt, a sample answer, our own rules' examples
                    F.append(self.finding("AI-CHAT-LEAK", Severity.HIGH, "Chat-assistant text in a test's string.",
                                          file=f.path, line=l.number, evidence=t.strip()[:120],
                                          suggestion="Keep it if the test needs it; remove it if it was pasted."))
                elif leak:
                    F.append(self.finding("AI-CHAT-LEAK", Severity.HIGH,
                                          "Chat-assistant text in a notebook." if in_notebook else
                                          "Chat-assistant text pasted into source.", file=f.path,
                                          line=l.number, evidence=t.strip()[:120], blocking=not in_notebook,
                                          suggestion="Remove the transcript and re-review the surrounding code."))
                if not is_test and (STUB.search(t) or STUB_NOTE.search(t)):
                    F.append(self.finding("AI-STUB", Severity.MEDIUM, "Stub / placeholder implementation.",
                                          file=f.path, line=l.number, evidence=t.strip()[:120],
                                          suggestion="Finish the implementation or hide it behind a flag."))
                if not is_test and PLACEHOLDER_CFG.search(t):
                    F.append(self.finding("AI-PLACEHOLDER-CONFIG", Severity.MEDIUM,
                                          "Placeholder credential/config value.", file=f.path,
                                          line=l.number, evidence=t.strip()[:120]))
                s = t.strip()
                if not s:
                    continue
                if s.startswith(("#", "//", "/*", "*")):
                    comment_lines += 1
                    if NARRATING.search(t):
                        narrating += 1
                else:
                    code_lines += 1
            F.extend(self._elided(f, lang, is_test, moved))
            if ctx.language(f.path) == "python" and f.status == "added":
                F.extend(self._unused_imports(f))

        if narrating >= 3:
            F.append(self.finding("AI-NARRATING-COMMENTS", Severity.LOW,
                                  f"{narrating} comments narrate what the code does rather than why."))
        ratio = comment_lines / code_lines if code_lines else 0
        if code_lines >= 20 and ratio > 0.6:
            F.append(self.finding("AI-OVER-COMMENTED", Severity.LOW,
                                  f"Comment density {ratio:.0%} of code lines; typical of generated code."))

        F.extend(langs.findings(self, pr))
        summary = "No AI-hygiene concerns." if not F else f"{len(F)} AI-hygiene signal(s)."
        return self.result(F, summary, comment_ratio=round(ratio, 2), narrating_comments=narrating)

    def _elided(self, f, lang: str, is_test: bool, moved: set[str]):
        """An assistant's shorthand saved as the real file. When code disappears at the same spot, it was
        replaced by the comment, and that blocks."""
        def norm(t: str) -> str:
            return re.sub(r"\s+", "", t)

        def elided(t: str):
            m = COMMENT_BODY.match(re.sub(r"\s+", " ", t))      # long runs of spaces made it backtrack for minutes
            return m and (ELIDED_DOTS.match(m.group(1)) or ELIDED_PLAIN.match(m.group(1)))

        out = []
        if not any(elided(l.text) for l in f.added):
            return out
        kept = {norm(l.text) for l in f.added}
        quoted = _quoted_lines(f, lang)
        for hunk in langs.FileView(f, lang, is_test, None, moved).hunks:
            for i, l in enumerate(hunk):
                m = elided(l.raw) if l.kind == "+" and not l.moved else None
                if not m or l.number in quoted or _open_string(hunk, i):
                    continue
                lost, replaced = 0, False
                for step in (-1, 1):
                    n = i + step
                    while 0 <= n < len(hunk) and (hunk[n].kind != " " or not re.search(r"\w", hunk[n].raw)):
                        x = hunk[n]
                        if x.kind == "-" and CODE_LIKE.search(x.text) and re.search(r"\w", x.text) \
                                and norm(x.raw) not in kept:
                            lost += 1
                        replaced |= x.kind == "+" and bool(re.search(r"\w", x.text))
                        n += step
                gone = lost >= 2 and not is_test
                blocking = gone and m.re is ELIDED_DOTS and not ctx.is_example(f.path)
                # "existing routes are unchanged" above their replacement is an ordinary comment
                asks = blocking or (gone and not replaced)
                if m.re is ELIDED_PLAIN and not asks:
                    continue
                out.append(self.finding(
                    "AI-ELIDED-CODE", Severity.HIGH if asks else Severity.MEDIUM,
                    f"{lost} lines of code were replaced by a comment that says they are still there." if asks
                    else "A comment stands in for code that was left out.",
                    file=f.path, line=l.number, evidence=l.raw.strip()[:120], blocking=blocking,
                    suggestion="Restore the code the comment stands for, then delete the comment." if asks else
                    "Check that no code was dropped here, then delete the comment."))
        return out

    def _unused_imports(self, f):
        if f.path.endswith("__init__.py"):          # a package's imports are its public names
            return []
        names: dict[str, int] = {}
        body = []
        for l in f.added:
            m = PY_IMPORT.match(l.text)
            if m and not l.text.startswith((" ", "\t")):
                # `from __future__` switches a feature on; `noqa` says the import is there on purpose
                if l.text.startswith("from __future__") or "noqa" in l.text:
                    continue
                for part in m.group(1).split("#")[0].split(","):
                    part = part.strip().strip("()")
                    if not part or part == "*":
                        continue
                    alias = part.split(" as ")[-1].strip().split(".")[0]
                    names[alias] = l.number
            else:
                body.append(l.text)
        text = "\n".join(body)
        out = []
        for name, line in names.items():
            if not re.search(rf"\b{re.escape(name)}\b", text):
                out.append(self.finding("AI-UNUSED-IMPORT", Severity.LOW, f"Unused import `{name}`.",
                                        file=f.path, line=line))
        return out
