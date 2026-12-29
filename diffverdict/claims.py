"""Does the diff hold what the title and description say? Only statements that a file list can settle.

A wrong claim misleads the reviewer more than a missing description. Every form here is narrow on purpose: a sentence
that is negated, conditional, about the future or about another change is skipped, and so are quotes, code, unticked
boxes and HTML comments, which is where pull request templates keep their text (decision 0022).
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator

from . import context as ctx
from . import deps
from .models import FileChange, PullRequest

NOT_TEXT = re.compile(r"<!--.*?(?:-->|\Z)|```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|<details>.*?(?:</details>|\Z)|"
                      r"<blockquote>.*?(?:</blockquote>|\Z)",
                      re.S | re.I)
SKIPPED_LINE = re.compile(r"^\s*(?:>|\||[-*+]\s*\[\s*\]|#{1,6}\s)")
SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n\s*\n|\n(?=\s*(?:[-*+•]|\d+[.)])\s)")
LEAD = re.compile(r"^\s*(?:[-*+•]|\d+[.)])?\s*(?:\[[xX]\]\s*)?")
# the sentence speaks of something that isn't in this change, or of the opposite
UNSURE = re.compile(r"(?i)\b(?:not|never|\w+n['’]t|cannot|without|will|would|should|could|may|might|if|unless|"
                    r"once|until|later|"
                    r"todo|tbd|follow(?:s|ed|ing)?[- ]?up|next|plan(?:s|ned|ning)?|separate(?:ly)?|another|"
                    r"other pr|previous(?:ly)?|"
                    r"earlier|upstream|already|please|want|need(?:s|ed)?|happy to|let me know|except|apart from|"
                    r"besides|aside|instead|"
                    r"remove[sd]?|(?:other|plugin|separate|\w+) repo(?:sitory)?|revert(?:s|ed)?|n/a|none|"
                    r"optional|depends on|was|were|had|in #\d+)\b|\?\s*$|#\d+\s+(?:adds?|added)")
_START = (r"(?i)^(?:(?:this|the)\s+(?:pr|pull request|change|commit|patch|branch)\s+|(?:it|i|we|also|and|then|"
          r"finally|i've|we've|have)[,:]?\s+){0,3}")
# the noun ends its phrase: "tests for the client", not "a test button" or "a changelog parser"
_END = (r"(?=\s*(?:$|[.,;:!()\u2013\u2014]|-\s|(?:for|to|that|which|with|and|in|on|of|at|around|under|where|when|so|as|"
        r"corresponding|cover(?:s|ing)?|prov(?:es|ing)|verif(?:y|ies|ying)|check(?:s|ing)?|using|exercis(?:es|ing)|"
        r"assert(?:s|ing)?)\b)|\s+\w*Test\w*)")
ADDS_TESTS = re.compile(_START + r"(?:also\s+)?(?:add(?:s|ed)?|includes?|introduces?|wr[io]te[sn]?|creates?d?)\s+"
                        r"(?:(?:a|an|the|new|some|more|two|three|\d+|focused|comprehensive|unit|regression|"
                        r"integration|e2e|"
                        r"end-to-end|functional|automated|corresponding|matching|additional|extra|basic|missing|"
                        r"and|/|,)\s+){0,5}"
                        r"(?:unit[- ]?|regression[- ]?|integration[- ]?)?(?:test cases?|tests?)" + _END)
# "Adds a retry and updates the changelog" makes two statements
AND = re.compile(r"(?i),?\s+and\s+(?=(?:also\s+)?(?:adds?|added|updates?|updated|includes?|wr[io]te[sn]?|introduces?)\b)|"
                 r",\s+(?=(?:adds?|added|updates?|updated|includes?)\b)")
# the statement has to be about this change: at the start of a sentence, not "docs-only PRs get a label"
DOCS_ONLY = re.compile(r"(?i)^(?:(?:this\s+(?:pr|pull request|change|commit|patch)?\s*(?:is|=)?|it is|it's|"
                       r"purely|just|a|text only[,;]?)\s+){0,4}(?:"
                       r"(?:docs?|documentation|readme|comments?)[- ]only(?:\s+(?:pr|pull request|change|"
                       r"changes|update|updates|fix|improvements?|patch))?"
                       r"(?=\s*(?:$|[.,;:!(\u2013\u2014]|to\b|for\b|in\b))|"
                       r"only\s+(?:touches|changes|updates|affects|modifies)\s+(?:the\s+)?(?:docs|documentation|"
                       r"readme|markdown|comments)\b|"
                       r"no\s+(?:source\s+)?code\s+(?:changes?|changed|was changed)\s*(?:$|[.,;!]))")
CHANGELOG = re.compile(_START + r"(?:also\s+)?(?:(?:update[sd]?|add(?:s|ed)?)\s+(?:(?:an?\s+)?(?:entry|entries|line|note)?\s*"
                       r"(?:to|in)\s+)?(?:the\s+|a\s+|an\s+)?(?:changelog(?:\.md)?|release notes|changeset)(?:\s+(?:entry|entries|"
                       r"note|line))?)" + _END)
CHANGELOG_FILE = re.compile(r"(?i)change[-_]?(?:log|s|set)|(^|/)(?:news|history|releases?|unreleased)\b|"
                            r"release[-_]?notes|newsfragments?|whats-?new|(^|/)\.changes?/")
TEST_PATH = re.compile(r"(?i)(?:^|[/_.-])(?:tests?|specs?|e2e|cypress|playwright|bench(?:marks?)?|fixtures?|"
                       r"examples?|__snapshots__)(?:[/_.-]|$)|"
                       r"(?<=[a-z])(?:Tests?|Specs?)\.")
TEST_WORD = re.compile(r"(?i)(?:\b|_)tests?(?:\b|_)|\bassert|\bTest[A-Z]|\bspec\b")
# places that hold code but not the product: a docs site, tests, examples, a version number
NOT_PRODUCT = re.compile(r"(?i)(?:^|/)(?:docs?|documentation|website|site|examples?|\.github|\.vitepress|"
                         r"fixtures?)/|(?:^|/)(?:_?version|__version__|__init__)\.\w+$")
CODE_LINE = re.compile(r"\w\(.*\)|[^=<>!]=[^=]|[;{}]\s*$|^\s*(?:import|return|from\s+\S+\s+import)\b")
RUST_TEST = re.compile(r"^\s*#\[(?:\w+::)*test\b")
NUMBERED = re.compile(r"\d[^/]*$")          # a migration of the project, not a framework's own Migrator class

MIGRATION_WORDS = re.compile(r"(?i)migrat|schema|\btables?\b|\bcolumns?\b|database|\bdb\b|\bsql|"
                             r"\bindex(?:es)?\b|postgres|mysql|prisma|constraint")
LINT_KEYS = {"ignore", "select", "exclude", "include", "extend-select"}      # lists of a linter in pyproject.toml
DEPENDENCY_WORDS = re.compile(r"(?i)\b(?:dep(?:s|endenc(?:y|ies))|packages?|librar(?:y|ies)|bump|upgrade|"
                              r"lockfile|install|modules?|crates?|gems?)\b|"
                              r"package\.json|requirements|pyproject|go\.mod|cargo")
CI_WORDS = re.compile(r"(?i)\bci\b|\bcd\b|ci/cd|workflow|github actions?|\bactions?\b|pipeline|\bbuilds?\b|"
                      r"releas|\.ya?ml|runner|\bjobs?\b|publish|deploy|lint|\bcheck")
CI_FILE = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$|^\.gitlab-ci\.ya?ml$|^\.circleci/config\.ya?ml$|"
                     r"^azure-pipelines\.ya?ml$|"
                     r"^bitbucket-pipelines\.yml$|(^|/)Jenkinsfile$")


def sentences(text: str) -> Iterator[str]:
    """The statements of a title or description, without quotes, code, tables, headings and unticked boxes."""
    text = NOT_TEXT.sub("\n\n", text.replace("\r\n", "\n"))
    text = "\n".join("" if SKIPPED_LINE.match(line) else line for line in text.split("\n"))
    for part in SENTENCE.split(text):
        part = re.sub(r"\s+", " ", re.sub(r"[*_`]", "", LEAD.sub("", part))).strip()
        if part:
            yield part


def _code_lines(f: FileChange) -> int:
    """Changed lines that can only be code. A docstring whose quotes are outside the hunk looks like code to the
    masking, so a line has to have the punctuation of code as well."""
    if not ctx.is_code(f.path) or ctx.is_generated(f.path):
        return 0
    if any(RUST_TEST.search(l.text) for l in f.added):       # tests inside the source file
        return 0
    old, new = (Counter(line.strip() for line in ctx.changed_code(f, side)) for side in "-+")
    changed = (old - new) + (new - old)            # a new comment at the end of a line leaves its code as it was
    return sum(n for line, n in changed.items() if CODE_LINE.search(line))


def contradicted(pr: PullRequest) -> Iterator[tuple[str, str, str]]:
    """(rule, sentence, what the diff shows) for each claim that the diff contradicts."""
    # split after the doubt is checked: "If CI agrees, this adds tests and updates the changelog" claims nothing
    said = [part for s in [pr.title.strip(), *sentences(pr.description)] if s and not UNSURE.search(s) for part in AND.split(s)]
    ignored = pr.extras.get("ignored_paths") or []              # left out by the configuration, but in the change
    # a test file that only lost lines is no added test; one without readable lines (binary, a snapshot) may be
    grew = [f.path for f in pr.files if f.status == "added" or f.is_binary or any(l.text.strip() for l in f.added)]
    tested = any(ctx.is_test(p) or TEST_PATH.search(p) for p in [*ignored, *grew]) or \
        any((ctx.is_code(f.path) or CI_FILE.search(f.path)) and any(TEST_WORD.search(l.text) for l in f.added) for f in pr.files)
    if not tested and (hit := next((s for s in said if ADDS_TESTS.search(s)), None)):
        yield "DOC-CLAIM-TESTS", hit, "no test was added"
    logged = any(CHANGELOG_FILE.search(p) for p in [*ignored, *(f.path for f in pr.files)])
    if not logged and (hit := next((s for s in said if CHANGELOG.search(s)), None)):
        yield "DOC-CLAIM-CHANGELOG", hit, "no changelog was touched"
    whole = [s for s in [pr.title.strip(), *sentences(pr.description)] if s]
    if hit := next((s for s in whole if DOCS_ONLY.search(s)), None):
        code = [f.path for f in pr.files
                if not ctx.is_test(f.path) and not NOT_PRODUCT.search(f.path) and _code_lines(f)]
        if code:
            yield "DOC-CLAIM-DOCS-ONLY", hit, f"it changes code in {code[0]}" + (
                f" and {len(code) - 1} more" if len(code) > 1 else "")


def unmentioned(pr: PullRequest) -> Iterator[tuple[str, str]]:
    """(what, file) for parts with consequences of their own that the text never names."""
    if not pr.description.strip():                          # DOC-NO-DESC says it all
        return
    text = f"{pr.title}\n{pr.description}"
    code = any(ctx.is_code(f.path) and not ctx.is_ci(f.path) for f in pr.files)
    migration = next((f.path for f in pr.files
                      if ctx.changes_schema(f) and NUMBERED.search(f.path) and not ctx.is_test(f.path)), None)
    if migration and not MIGRATION_WORDS.search(text):
        yield "a database migration", migration
    if code and (f := next((f for f in pr.files if CI_FILE.search(f.path)), None)) and not CI_WORDS.search(text):
        yield "a CI change", f.path
    if code and not DEPENDENCY_WORDS.search(text):
        for f in pr.files:
            if f.status in ("added", "deleted") or ctx.is_lockfile(f.path) or \
                    ctx.is_test(f.path) or ctx.is_example(f.path):
                continue
            known = deps._previous([f])[f.path] | LINT_KEYS
            new = [d.name for d in deps.parse(f)
                   if d.direct and d.name and deps._norm(d.ecosystem, d.name) not in known]
            if new := [n for n in new if n.lower().split("/")[-1] not in text.lower()]:
                yield f"a new dependency ({', '.join(new[:3])}{', ...' if len(new) > 3 else ''})", f.path
                break
