"""Testing pillar: are behaviour changes backed by meaningful tests?"""
from __future__ import annotations

import os
import re

from .. import context as ctx
from .. import coverage_in, langs
from ..models import PillarResult, PullRequest, Severity
from .base import Pillar

# v7: + PHPUnit `function testX(` / `@test` / `#[Test]`, RSpec `it "..." do`, XCTest `func testX(`,
# Rust `#[test]`, .NET `[Fact]` / `[Test]` / `[TestMethod]` (the git backtest found PHP and Ruby test
# deletions that were never recognised as tests, and support files that were counted as tests)
TEST_DEF = re.compile(r"^\s*(async\s+)?def\s+test_\w*|^\s*(it|test)\s*\(\s*['\"`]|^\s*func\s+Test\w+\(|"
                      r"@Test\b|^\s*(public\s+|protected\s+)?function\s+test\w*\s*\(|@test\b|#\[Test\]|"
                      r"^\s*(it|specify|scenario)\s+['\"]|^\s*func\s+test\w+\s*\(|#\[(tokio::)?test\]|"
                      # v7.6: also with arguments or a second attribute: `[Fact(Skip = "...")]`, `[Test, Category("x")]`
                      r"\[(Test|\w{0,40}(Fact|Theory|TestMethod))\b\s*[\](,]|"
                      # v7.6: `it.each(`, `test.only(`, `test.concurrent(`, `Deno.test(`, and the name on the next line
                      r"^\s*(it|test)\.(each|for|only|concurrent|failing|fails)\b|^\s*(it|test)\s*\(\s*$|^\s*Deno\.test\(|"
                      # v7.3: JUnit 5 and framework test annotations (Kafka's @ClusterTest). Without them a Scala
                      # suite rewritten in Java read as "tests deleted" (21 clean kafka commits sent to REVIEW).
                      # Not class-level or lifecycle ones: @ClusterTestDefaults, @SpringBootTest, @BeforeTest.
                      r"@(Parameterized|Repeated|Cluster)Test\b|@Test(Template|Factory)\b|@ClusterTemplate\b|"
                      # v7.8: googletest, Catch2, doctest and Boost; Rails and Pester; Kotest and ScalaTest names in
                      # quotes; Flutter; Rust attributes of other runners. Removing them used to go unnoticed
                      r"^\s*(TYPED_|TEMPLATE_|BOOST_(AUTO|FIXTURE|DATA)_)?TEST(_F|_P|_CASE|_CASE_METHOD|_METHOD|_CASE_FIXTURE)?\s*\(|"
                      r"^\s*SCENARIO\s*\(|^\s*test\s+['\"].*(\bdo|\{)\s*$|^\s*It\s+['\"]|^\s*(testWidgets|testGoldens|blocTest(<.*>)?)\s*\(|"
                      r"^\s*\"[^\"]+\"\s*(\.config\(.*\)\s*)?\{\s*$|^\s*(should|expect)\(\"[^\"]+\"\)\s*\{\s*$|"
                      r"^\s*(it|they|\".*\")\s+(should|must|can)\s+\".*\"\s+in\b|^\s*\"[^\"]+\"\s+in\s*\{|"
                      r"#\[(\w+::)*(test|rstest|test_case|wasm_bindgen_test)\b.*\]")
# v7: custom matchers count (RSpec `expect_offense(`, `expect { }.to raise_error`, PHPUnit `expectException`,
# `refute_*`); without them every new rubocop spec looked assertion-less (971 hits in the git backtest)
# v7.6: the capitalised calls of .NET, Go and C++ (`Assert.Equal`, `x.Should().Be`, `mock.Verify(`, `require.NoError`):
# 413 "no assertions" findings on the replay became 145. Only as calls, so `ShouldRejectNull()` is still just a name
ASSERT = re.compile(r"\b(assert|refute|expect|should|verify|must_|wont_)\w*\b|"
                    r"\b\w*Assert\w*\s*[.(]|\.(Should|Verify)\w*\s*[(<]|\b(Expect|Verify)\(|\brequire\.[A-Z]|"
                    r"\bt\.(Error|Fatal|Fail)|"
                    # v7.8: the macros of googletest, Catch2, doctest and Boost
                    r"\b(ASSERT|EXPECT|REQUIRE|CHECK|BOOST_(CHECK|REQUIRE|TEST|WARN)|(ADD_)?FAIL(URE)?|SUCCEED)(_\w+)?\s*\(|"
                    # TAEF, MSTest, CppUTest; Pester (not a C# test called ShouldAddNumbers)
                    r"\bVERIFY_[A-Z_]+\s*\(|\bAssert::|\b[A-Z]+_EQUAL\w*\s*\(|\bShould\s+-\w|\|\s*Should\b|\bShould-\w+|"
                    r"pytest\.raises|assertThat|\.to(_not)?\s*\(?\s*(eq|be|raise|match|include|have|change)\w*")
SKIP = re.compile(r"@pytest\.mark\.(skip|xfail)\b|@unittest\.skip\b|\b(xit|xdescribe|xtest)\s*\(|"
                  # v7.6: not Playwright's run-time condition: `test.skip(browserName === "webkit", "why")`
                  r"\b(it|describe|test)\.skip(?!\s*\(\s*(?!true\b)[^'\"`\s)].*,\s*['\"`][^'\"`]*['\"`]\s*\)\s*;?\s*$)"
                  r"(\.each)?\s*\(|\btest\.fixme\s*\(|\b(t|tb|b)\.Skip(f|Now)?\(|@Disabled\b|@Ignore\b|"
                  # v7.10: a skip with a condition still runs somewhere; a constant one does not
                  r"@pytest\.mark\.skipif\(\s*(?:True|1)\b|@unittest\.skip(?:If\(\s*(?:True|1)|Unless\(\s*(?:False|0))\b|@IgnoreIf\(\s*\{\s*true\b")
# v7.6: xUnit `[Fact(Skip = "...")]`, NUnit / MSTest `[Ignore]`, `[Test, Ignore("...")]`, `[Explicit]`. C# only: in
# other languages `[Ignore, x]` is a list, and a data table (`[p(0), p(1), ...]`) must not make the regex backtrack
CS_SKIP = re.compile(r"^\s*\[.*\b(?:Fact|Theory|Test|TestCase)\s*\(.*\b(?:Skip|Ignore|IgnoreReason)\s*=|"
                     r"^\s*\[(?:\w+(?:\([^()\]]*\))?\s*,\s*){0,5}(?:Ignore|Explicit)\s*[(\],]")
# v7.6: "should" in a JavaScript test title is not an assertion: `it('should retry', async () => { ... })`
JS_TITLE = re.compile(r"\b(it|test|describe|specify|context)(\.\w+)*\(\s*(['\"`])(?:\\.|(?!\3)[^\\])*\3")
# Testing Library queries and Go's helpers fail the test by themselves
IMPLICIT_ASSERT = re.compile(r"\b(find|get)(All)?By[A-Z]\w*\(|\b(waitFor|pumpUntil)\w*\(|\b(t|tb)\.Run\(|\bqt\.[A-Z]|\bis\.\w+\(|"
                             # AVA and tape
                             r"\bt\.(is|not|true|false|truthy|falsy|deepEqual|notDeepEqual|like|throws(Async)?|notThrows(Async)?|"
                             r"regex|notRegex|snapshot|equal|same|ok|plan|pass)\(|"
                             r"\b(must|check|test)\w*\(\s*t\b|"
                             # v7.10: NSubstitute, a shared test called on the parent class, Rust's `test((before, keys, after))`
                             r"\.(Received|DidNotReceive)\w*\s*[(<]|\bReceived\.InOrder\(|\bsuper\.test\w*\(|"
                             # MockK's coroutine forms, ScalaTest's `must be(`, Turbine, XCTest and Swift Testing waits, Awaitility
                             r"\bco(Verify|Exclude)\w*\s*[({]|"
                             r"\b(awaitError|awaitComplete|expectNoEvents|consumeItemsUntil\w+)\b|\bfulfillment\(of:|"
                             r"\bwaitForExpectations\(|\.fulfill\(\)|\bperform\w*Audit\(|\bawait\(\)\.|\.until(Asserted|True)?\(|"
                             r"^\s*(await\s+|try\s+)*(test|check)[A-Z]\w*\((?!.*\{)|^\s*(test|check|run_test|assert)\w*(::<[^>]*>)?!?\(\(")
# v7.10: what a language's own test helpers look like: busted's and Neovim's `eq(a, b)`, Julia's `@test x == y`,
# PHPStan's `$this->analyse([file], [errors])`. Only there: `@test` is an annotation elsewhere, `eq(` a filter
OWN_ASSERT = {"lua": re.compile(r"\b(?:eq|neq|ok|near|matches|is_true|is_false|is_nil|same|pcall_err|eq_exec_lua)\s*[({]"),
              # a Rust test that returns a Result fails on `?`
              "rust": re.compile(r"\?;?\s*$|\binsta::|_snapshot!"),
              "julia": re.compile(r"@(?:test|check|inferred)\w*\b"),
              "php": re.compile(r"(?:\$this->|self::)analy[sz]e\w*\(")}
OWN_ASSERT |= {"scala": re.compile(r"[\w)\]]\s+must\s+(?:be|not|equal|have|contain|include|startWith|endWith|matchPattern|===)(?!\w)"),
               "nim": re.compile(r"^\s*(check|require|doAssert|expect)\b"), "racket": re.compile(r"\(check-\w"),
               "odin": re.compile(r"\bexpect\w*\("), "objc": re.compile(r"\bOCM\w+\(|\bexpect\w*\(|\[self\s+(?:verify|assert|expect|check|wait)\w*"),
               "gherkin": re.compile(r"^\s*(?:Then|And|But|\*)\s"), "matlab": re.compile(r"\bverify\w+\(|\berror\(")}
# what a benchmark does is measure
BENCHMARK = re.compile(r"(^|/)bench(marks?)?/")
# mockery and gomock write these, for tests
GO_MOCK = re.compile(r"(^|/)mocks/[^/]+\.go$|(^|/)mock_\w+\.go$|_mock\.go$")
# googletest and TAEF helpers that hold the assertions: `TestDriver::Test(...)`, `CheckLayout(...)`
CPP_ASSERT = re.compile(r"::Test\(|\b(Check|Verify|Validate|Expect|Assert)[A-Z]\w*\(")
# Formats in which any line can fail the test (Bats, Tcl) or in which the file is its own expectation (PHP's .phpt)
SELF_CHECKING = re.compile(r"\.(bats|phpt|tcl|test|exp)$|(^|/)[^./]+$")
GO_SKIP = re.compile(r"\b(t|tb|b)\.Skip(f|Now)?\(")
GO_CONDITION = re.compile(r"^[\s}]*(if|else|case|default|switch)\b")
# v7.1: a PR that says it is cleaning up tests ("fold same-setup examples", "remove low-value tests",
# conventional `test:` type). On the top-200 replay TEST-REMOVED sent all 23 such PRs to REVIEW; none was
# troubled and reviewers raised nothing on them.
TEST_CLEANUP = re.compile(r"(?i)\b(remov|delet|drop|prun|consolidat|collaps|fold|merg|dedup|trim|squash|simplif|"
                          r"parametri[sz]|clean\w*\s*up)\w*\b[^.\n]{0,40}?\b(tests?|specs?|examples?|test\s+cases?)\b|"
                          r"^\s*test(\([^)]*\))?!?:|"
                          # v7.3: test speed-ups and tidy-ups naming the suite ("Speed up LeaderElectionCommandTest",
                          # "Reduce DescribeStreamsGroupTest execution time", "tidy up SocketServerMemoryPoolTest")
                          r"\b(speed\s*up|reduce|shorten|tidy\s*up)\b[^.\n]{0,50}?"
                          r"((?-i:[a-z0-9]Tests?)\b|\btests\b|\btest\s+(suite|time|execution|runtime)|\bspecs\b)")
# v7.1: build and tooling code: a fix there rarely has (or needs) a regression test
TOOLING = re.compile(r"(^|/)(setup|noxfile|fabfile|conftest|manage)\.py$|(^|/)(docs?|scripts?|tools|\.github|build|ci)/")
# v7.1: "Revert ..." after a conventional prefix only when what follows names what is reverted
# ("mods: revert two changes", 'chore: revert "add cache"', "fix: revert #123"), not "feat: revert button"
REVERT_TITLE = re.compile(r"(?i)^\s*(\[[^\]]{1,20}\]\s*)?revert\b|^\s*[\w\-/]+(\([^)]*\))?!?:\s*revert(s|ed|ing)?\s+"
                          r"([\"'“#]|[0-9a-f]{7,40}\b|(the\s+|last\s+|previous\s+)*(\w+\s+)?"
                          r"(changes?|commits?|prs?|pull\s+requests?)\b)")
# v7.11: a title that says code goes away, and one that says a check does
REMOVAL_TITLE = re.compile(r"(?i)^(?:\s*(?:\[[^\]]{1,40}\]|[\w./-]+(?:\([^)]*\))?!?:|:\w+:))*\s*(?:remov|delet|drop|retir|unship|eliminat|get\s+rid\s+of|rip\s+out)\w*\b(?!\s+(?:\w+\s+){0,2}(?:tests?|specs?)\b)")
REMOVED_CHECK = re.compile(r"(?i)\b(?:checks?|valid\w*|verif\w*|guards?|auth\w*|permissions?|limits?|sanit\w*|escap\w*|assert\w*|security|encrypt\w*|tests?|specs?|failing|flaky|broken)\b")
# v7.1: a title that declares a bug fix
FIX_TITLE = re.compile(r"(?i)^\s*(\[[^\]]{1,20}\]\s*)?((bug)?fix|hotfix)(\([^)]*\))?!?:|"
                       r"^\s*(\[[^\]]{1,20}\]\s*)?(fix(es|ed)?|bug\s*fix)\b|\bfix(es|ed)?\s+#\d+")
NO_BUG = re.compile(r"(?i)^\s*fix\((?:[\w-]*deps?|dependencies|docs?|ci|build|lint|typos?)\)|\btypos?\b")
# v7.1: + `assert True or f(x)` / `assert x or True` (always true; found by the false-positive hunt)
TRIVIAL = re.compile(r"assert\s+(True|not\s+False)\b|assert\s+[^\n#]*\bor\s+True\b|assert\s+1\s*==\s*1|"
                     r"expect\(\s*true\s*\)\.toBe\(\s*true\s*\)|assertTrue\(\s*True\s*\)|"
                     # v7.3: JVM / .NET / JS spellings (a suite swapped for @RepeatedTest stubs asserting true)
                     r"\bassert(True|That)\(\s*true\s*\)|\bassertFalse\(\s*false\s*\)|Assert\.(IsTrue|True)\(\s*true\s*\)|"
                     r"\bassertEquals\(\s*(?P<lit>\d+|true|false)\s*,\s*(?P=lit)\s*\)")

# v7.6: JavaScript and TypeScript files with no behaviour to test. On the replay they were counted as untested
# production code: tool configuration, declaration files, stories, bundles, and Qt translation files, which
# share the `.ts` extension and hold XML.
JS_LANGS = {"javascript", "typescript"}
JS_NO_BEHAVIOUR = re.compile(
    r"(^|/)\.?(next|vite|vitest|webpack|rollup|rspack|esbuild|tsup|babel|postcss|tailwind|eslint|prettier|"
    r"jest|playwright|cypress|commitlint|lint-staged|stylelint|metro|nuxt|astro|svelte|drizzle|knip|"
    r"turbo)(\.config|rc)\.[cm]?[jt]s$|\.d\.[cm]?ts$|\.stories\.[cm]?[jt]sx?$|\.(generated|gen)\.[cm]?[jt]sx?$", re.I)
JS_TYPES_FILE = re.compile(r"(^|/|\.)(types?|interfaces?)\.[cm]?ts$")
JS_VALUE = re.compile(r"=>\s*\{|\b(function|class|const|let|var|return|if|new|enum)\b")
JS_TEST_SUFFIX = re.compile(r"([._-](test|tests|spec|unit|e2e|integration|browser))+$")


def _no_behaviour(f) -> bool:
    if ctx.language(f.path) not in JS_LANGS:
        return False
    if JS_NO_BEHAVIOUR.search(f.path):
        return True
    text = sorted((l.text.strip() for l in f.added if l.text.strip()), key=len)
    if text and len(text[len(text) // 2]) > 500:           # a bundle: most lines, not one line of embedded data
        return True
    if f.path.endswith(".ts") and sum(t.startswith("<") for t in text) > len(text) / 2:
        return True
    return JS_TYPES_FILE.search(f.path) is not None and \
        not any(JS_VALUE.search(t) for t in ctx.code_only([l.text for l in f.added], "typescript"))


def _js_stem(path: str) -> str:
    """`Foo.test.tsx`, `foo.spec.js` and `src/foo/index.ts` all stand for `foo`."""
    stem = JS_TEST_SUFFIX.sub("", os.path.splitext(os.path.basename(path))[0].lower())
    if stem == "index":
        stem = os.path.basename(os.path.dirname(path)).lower()
    return re.sub(r"[-_.]", "", stem)


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Z]?[a-z]{3,}|[A-Z]{3,}(?![a-z])|[A-Z]{2,}(?=[A-Z][a-z])", text)}


def _subject(title: str) -> set[str]:
    """What a title says is removed, in words."""
    return _words(REMOVAL_TITLE.sub("", title)) - {
        "the", "and", "for", "from", "with", "that", "this", "its", "all", "not", "now", "old", "unused", "deprecated", "obsolete", "legacy",
        "feature", "flag", "flags", "code", "support", "some", "more", "test", "tests", "file", "files", "function", "functions", "class",
        "method", "methods", "use", "usage", "was", "are", "has", "def", "assert", "return", "dead", "import", "self", "expect", "should"}


def _skips(text: str, path: str) -> bool:
    if ctx.language(path) == "csharp":
        return CS_SKIP.search(langs.blank_strings(ctx.code_only([text], "csharp")[0])) is not None
    return SKIP.search(text) is not None


# v7.10: how other languages write a test. Only those whose assertions `_asserts` or OWN_ASSERT knows
MORE_TEST_DEFS = {"r": re.compile(r"^\s*(test_that|it)\("), "elisp": re.compile(r"^\(ert-deftest\s"),
                  "odin": re.compile(r"^@\(test\)|^@test\b"), "nim": re.compile(r"^\s*test\s+\""),
                  "racket": re.compile(r"^\s*\(test-case\s"),
                  # v7.11
                  "objc": re.compile(r"^-\s*\(void\)\s*test\w*"), "gherkin": re.compile(r"^\s*(?:Scenario|Example|Scenario Outline):"),
                  "matlab": re.compile(r"^\s*function\s+(?:\w+\s*=\s*)?test\w*")}


def _is_test_def(text: str, lang: str) -> bool:
    return TEST_DEF.search(text) is not None or lang in MORE_TEST_DEFS and MORE_TEST_DEFS[lang].search(text) is not None


def _asserts(text: str) -> bool:
    return ASSERT.search(JS_TITLE.sub("(", text)) is not None


FAMILY = {"javascript": "js", "typescript": "js", "vue": "js", "svelte": "js", "astro": "js", "c": "c", "cpp": "c", "objc": "c",
          "java": "jvm", "kotlin": "jvm", "scala": "jvm", "groovy": "jvm", "cython": "python"}


def _family(path: str) -> str:
    """Languages whose tests are usually written in one another."""
    lang = ctx.language(path)
    return FAMILY.get(lang, lang)


def _checks_nothing(t, moved: set[str]) -> bool:
    """v7.10: whether a whole new test is in the diff and none of its lines, changed or not, checks anything.

    A test that is only renamed, or whose end lies below the hunk, keeps its assertions where the diff does not show them."""
    lang = ctx.language(t.path)
    own = OWN_ASSERT.get(lang)
    for h in langs.FileView(t, lang, True, PullRequest(files=[t]), moved).hunks:
        after = [l for l in h if l.kind != "-"]
        heads = [i for i, l in enumerate(after) if _is_test_def(l.text, lang)
                 and not (lang == "go" and re.match(r"\s*func\s+test", l.text))]       # a helper: Go's tests begin with `Test`
        renamed = 0 if any(l.kind == "-" and _asserts(l.text) for l in h) else \
            sum(1 for l in h if l.kind == "-" and _is_test_def(l.text, lang))
        new = [i for i in heads if after[i].kind == "+"]
        for i in new[renamed:]:
            end = next((j for j in heads if j > i), len(after))
            body = after[i:end]
            if any(_asserts(l.text) or IMPLICIT_ASSERT.search(l.text) or own and own.search(l.text) for l in body):
                continue
            # the rest of the test is below the hunk when its last lines are unchanged code, still indented
            last = next((l for l in reversed(body) if l.text.strip()), None)
            deep = last is not None and len(last.raw) - len(last.raw.lstrip()) > len(after[i].raw) - len(after[i].raw.lstrip())
            if end == len(after) and last is not None and last.kind == " " and deep:
                continue
            return True
    return False


RUST_TEST = re.compile(r"^\s*#\[(\w+::)*(test|rstest|test_case|wasm_bindgen_test)\b")


INLINE_TEST = {"rust": RUST_TEST, "d": re.compile(r"^\s*(?:@\w+\s+|(?:pure|nothrow|private|version\s*\(\w+\))\s+)*unittest\b"),
               "zig": re.compile(r"^\s*test\s+(?:\"|[\w.]+\s*\{|\{)")}


def _inline_tests(f, side: str = "+") -> int:
    """Tests that a Rust source file holds next to its code (`#[cfg(test)] mod tests`), where the Rust Book puts them.
    v7.10: Zig's `test "name" {` blocks live there as well."""
    rx = INLINE_TEST.get(ctx.language(f.path))
    return sum(1 for l in (f.added if side == "+" else f.removed) if rx.search(l.text)) if rx else 0


# not `.expect("...")`, which production code calls too
RUST_ASSERT = re.compile(r"\bassert\w*!?\s*\(|\bprop_assert\w*!|\bpanic!|\bshould_panic\b|\bunreachable!|\bassert_\w*!|"
                         r"(?<!\.)\b(check|verify|expect)\w*!?\s*\(")


# git names the enclosing module or test after the second @@
IN_TESTS = {"rust": re.compile(r"^@@[^@]*@@.*\bmod\s+(?:\w+_)?tests?\b"), "zig": re.compile(r"^@@[^@]*@@ test\s+(?:\"|[\w.]+\s*\{)"),
            "d": re.compile(r"(?m)^ [^/\n]*\bunittest\b")}       # git does not name it in D: one in the unchanged lines
ZIG_ASSERT = re.compile(r"\btry\s+(?:std\.)?(?:testing\.)?expect\w*\(|\btesting\.(?:expect|refAll)\w*\(")


def _inline_asserts(f, side: str = "+") -> int:
    """Assertions from the first test attribute on: the code above it may assert as well, and that tests nothing."""
    lines = f.added if side == "+" else f.removed
    first = next((i for i, l in enumerate(lines) if INLINE_TEST[ctx.language(f.path)].search(l.text)), len(lines)) if _inline_tests(f, side) else len(lines)
    n = sum(1 for l in lines[first:] if RUST_ASSERT.search(l.text) or ZIG_ASSERT.search(l.text))
    inside = IN_TESTS.get(ctx.language(f.path))
    if not n and side == "+" and inside:        # added to a test that was there already
        n = sum(1 for h in f.hunks if inside.search(h) for t in h.split("\n")
                if t[:1] == "+" and (RUST_ASSERT.search(t[1:]) or ZIG_ASSERT.search(t[1:])))
    return n


def _conditional_go_skips(t, moved: set[str]) -> set[int]:
    """Lines that skip a Go test only under a condition (`if testing.Short() { t.Skip(...) }`): that is how Go
    tests declare what they need. 677 of 710 skips in 123 releases of 26 Go modules were of this kind."""
    if ctx.language(t.path) != "go":
        return set()
    out = set()
    for h in langs.FileView(t, "go", True, PullRequest(files=[t]), moved).new_hunks:
        above = ""
        for l in h:
            if GO_SKIP.search(l.bare) and (GO_CONDITION.match(above) or GO_CONDITION.match(l.bare)):
                out.add(l.number)
            if l.text.strip() and not GO_SKIP.search(l.bare):
                above = l.bare
    return out


class TestingPillar(Pillar):
    name = "testing"
    title = "Testing"
    default_weight = 0.20

    def analyze(self, pr: PullRequest) -> PillarResult:
        F = []
        # v3: migrations are verified by migration tooling, not unit tests
        src = [f for f in pr.files if ctx.asks_for_tests(f.path) and not ctx.is_test(f.path)
               and not ctx.is_generated(f.path) and not ctx.changes_schema(f) and f.status != "deleted"
               and not _no_behaviour(f) and not GO_MOCK.search(f.path)
               # v7.10: documentation in comments is not code without a test
               and (f.deletions or any(t.strip() for t in ctx.changed_code(f)))]
        deleted_src = {os.path.basename(f.path) for f in pr.files if f.status == "deleted" and not ctx.is_test(f.path)}
        # v6: only test *code* counts (a deleted .xctestplan or fixture is not a deleted test)
        tests = [f for f in pr.files if ctx.is_test_code(f.path)]
        # v7.8: a changed Rust source file that gains a test with an assertion brings its own tests
        inline = {f.path for f in src if _inline_asserts(f)}
        tested = bool(inline) or any(f.additions for f in tests) or any(f.additions and ctx.is_test_case(f.path) for f in pr.files)
        moved = ctx.moved_lines(pr.files)
        src_add = sum(ctx.new_line_count(f, moved) for f in src)   # v6: moved code is not new code
        test_add = sum(f.additions for f in tests if f.status != "deleted")
        min_lines = self.config.get("min_source_lines", 10)

        # v7: also "[13.x] Revert ..."; v7.1: also after a conventional prefix ("mods: revert two changes")
        revert = REVERT_TITLE.search(pr.title) or \
            re.search(r"This reverts commit [0-9a-f]{7,40}", pr.description)
        if revert:
            pass   # v6: a revert restores code that was already reviewed (and tested) before
        elif src_add >= min_lines and not tested:
            # v2: severity scales with the amount of untested code
            sev = Severity.MEDIUM if src_add < 40 else Severity.HIGH if src_add < 300 else Severity.CRITICAL
            msg = f"{src_add} lines of production code added with no test changes."
            # v6.1: on real history a big untested change is about as risky as any big change (it mostly
            # measures size), so by default it blocks only when the untested code is in a sensitive area
            # (auth, payments, crypto, ...). "always" restores the v6 behaviour, "never" makes it a review.
            policy = self.config.get("block_untested", "sensitive")
            if sev == Severity.CRITICAL:
                areas = sorted({a for f in src if (a := ctx.touches_sensitive_area(f))})
                if policy == "never" or (policy == "sensitive" and not areas):
                    sev = Severity.HIGH
                elif areas:
                    msg = msg[:-1] + f", including {', '.join(areas)} code."
            fix = bool(FIX_TITLE.search(pr.title))
            if fix:   # v7.1: what reviewers asked for most often on the replay
                msg += " This is a bug fix: a test that fails without it keeps the bug from coming back."
            F.append(self.finding("TEST-MISSING", sev, msg,
                                  suggestion="Add a regression test that fails before the fix." if fix else
                                  "Add unit tests covering the new/changed behaviour."))
        elif src_add < min_lines and FIX_TITLE.search(pr.title) and not NO_BUG.search(pr.title) and not tested and \
                sum(ctx.new_line_count(f, moved) + f.deletions for f in src if not TOOLING.search(f.path)) > 0:
            # v7.1: "please add a regression test" was the most common test request in the top-200 review
            # conversations, mostly on fixes too small for TEST-MISSING. Low: a nudge, never a gate.
            F.append(self.finding("TEST-NO-REGRESSION", Severity.LOW,
                                  "Bug fix with no test changes: nothing stops the bug from coming back.",
                                  suggestion="Add a regression test that fails without this fix."))
        elif src_add >= min_lines:
            touched = {os.path.basename(t.path) for t in tests}
            # Valkey tests src/rdb.c from tests/unit/rdb.tcl: without a test in the file's own language, names say nothing
            families = {_family(t.path) for t in tests} | {_family(p) for p in inline}
            js_stems = {_js_stem(t.path) for t in tests if ctx.language(t.path) in JS_LANGS}
            for f in src:
                if f.path in inline or _family(f.path) not in families:
                    continue
                if ctx.language(f.path) in JS_LANGS and _js_stem(f.path) in js_stems:
                    continue   # v7.6: foo.ts is covered by foo.test.tsx or foo.spec.js as well
                if ctx.new_line_count(f, moved) >= min_lines and not (ctx.test_counterpart_names(f.path) & touched):
                    F.append(self.finding("TEST-UNCOVERED-FILE", Severity.LOW,
                                          "Changed file has no matching test file in this PR.", file=f.path))

        # v7: tests moved to another file or rewritten are not erosion. Count test cases PR-wide: if the PR
        # adds at least as many as it removes, deletions are a reorganisation and only worth a note.
        removed_defs = sum(1 for t in tests for l in t.removed if _is_test_def(l.text, ctx.language(t.path)))
        added_defs = sum(1 for t in tests if t.status != "deleted" for l in t.added if _is_test_def(l.text, ctx.language(t.path)))
        removed_defs += sum(_inline_tests(f, "-") for f in src)
        added_defs += sum(_inline_tests(f) for f in src)
        # v7.3: assertions are counted PR-wide too: a move keeps them (at least half), cases that arrive
        # empty are not a move (found by hand: assert-free or assertTrue(true) stubs "replacing" a suite)
        pr_removed_asserts = sum(1 for t in tests for l in t.removed if ASSERT.search(l.text))
        pr_added_asserts = sum(1 for t in tests if t.status != "deleted" for l in t.added
                               if ASSERT.search(l.text) and not TRIVIAL.search(l.text))
        pr_removed_asserts += sum(_inline_asserts(f, "-") for f in src)
        pr_added_asserts += sum(_inline_asserts(f) for f in src)
        reorganised = removed_defs > 0 and added_defs >= removed_defs and pr_added_asserts * 2 >= pr_removed_asserts

        for f in src if not reorganised else ():        # tests that leave a Rust source file
            if (gone := _inline_tests(f, "-") - _inline_tests(f)) > 0:
                F.append(self.finding("TEST-REMOVED", Severity.HIGH, f"{gone} test case(s) removed.", file=f.path))

        for t in tests:
            if t.status == "deleted" and not any(_is_test_def(l.text, ctx.language(t.path)) for l in t.removed) and t.removed:
                F.append(self.finding("TEST-SUPPORT-DELETED", Severity.INFO,
                                      "Test support file (helper or fixture, no test cases) deleted.", file=t.path))
                continue
            if t.status == "deleted" and reorganised:
                F.append(self.finding("TEST-MOVED", Severity.LOW,
                                      f"Test file deleted; the PR adds {added_defs} test case(s) elsewhere "
                                      f"({removed_defs} removed in total).", file=t.path))
                continue
            if t.status == "deleted":
                # v3: deleting a test together with the code it covered is a feature removal, not erosion
                covers = set().union(*(ctx.test_counterpart_names(n) for n in deleted_src)) if deleted_src else set()
                subject_gone = os.path.basename(t.path) in covers
                if subject_gone:
                    F.append(self.finding("TEST-DELETED-WITH-CODE", Severity.INFO,
                                          "Test file deleted together with the code it covered.", file=t.path))
                else:
                    F.append(self.finding("TEST-DELETED-FILE", Severity.HIGH, "Test file deleted.", file=t.path))
                continue
            removed_tests = sum(1 for l in t.removed if _is_test_def(l.text, ctx.language(t.path)))
            added_tests = sum(1 for l in t.added if _is_test_def(l.text, ctx.language(t.path)))
            if removed_tests > added_tests and reorganised:
                F.append(self.finding("TEST-MOVED", Severity.LOW,
                                      f"{removed_tests - added_tests} test case(s) removed here; the PR adds at least "
                                      f"as many elsewhere.", file=t.path))
            elif removed_tests > added_tests:
                F.append(self.finding("TEST-REMOVED", Severity.HIGH,
                                      f"{removed_tests - added_tests} test case(s) removed.", file=t.path))
            removed_asserts = sum(1 for l in t.removed if ASSERT.search(l.text))
            added_asserts = sum(1 for l in t.added if ASSERT.search(l.text))
            # v7.6: renaming a test or changing its table (`it.each([...])`) leaves its assertions where they are
            only_renamed = 0 < added_tests <= removed_tests and removed_asserts == 0
            cpp = ctx.language(t.path) in ("c", "cpp")
            if added_tests and not only_renamed and not SELF_CHECKING.search(t.path) and not BENCHMARK.search(t.path) and \
                    not any(_asserts(l.text) or IMPLICIT_ASSERT.search(l.text) or cpp and CPP_ASSERT.search(l.text)
                            for l in t.added) and _checks_nothing(t, moved):
                F.append(self.finding("TEST-NO-ASSERT", Severity.MEDIUM,
                                      "New tests contain no assertions.", file=t.path,
                                      suggestion="Assert on observable behaviour."))
            elif removed_asserts >= 3 and added_asserts < removed_asserts / 2 and \
                    not (reorganised and removed_tests > added_tests):   # v7.3: the file they moved out of
                F.append(self.finding("TEST-WEAKENED", Severity.MEDIUM,
                                      f"Assertions reduced ({removed_asserts} removed, {added_asserts} added).",
                                      file=t.path))
            # v7: only *new* skips: a re-worded @Disabled("reason") line is removed and re-added
            new_skips = sum(_skips(l.text, t.path) for l in t.added) - sum(_skips(l.text, t.path) for l in t.removed)
            conditional = _conditional_go_skips(t, moved) if new_skips > 0 else set()
            for l in t.added:
                if l.number in conditional:
                    if t.status != "added":     # an existing test that now runs in fewer places
                        F.append(self.finding("TEST-SKIP-CONDITION", Severity.LOW,
                                              "Test is now skipped under a condition.", file=t.path, line=l.number,
                                              evidence=l.text.strip()[:120],
                                              suggestion="Check that CI still runs it somewhere."))
                elif new_skips > 0 and _skips(l.text, t.path):
                    F.append(self.finding("TEST-SKIPPED", Severity.MEDIUM, "Test disabled/skipped.",
                                          file=t.path, line=l.number, evidence=l.text.strip()[:120]))
                if TRIVIAL.search(l.text):
                    F.append(self.finding("TEST-TRIVIAL", Severity.MEDIUM, "Tautological assertion.",
                                          file=t.path, line=l.number, evidence=l.text.strip()[:120]))

        # v7.1: a test-only PR that says it consolidates tests: removals are the point of the PR, not erosion.
        # Only when no production code is added (deleting tests next to a code change still needs review)
        # and the PR still writes assertions: a PR that only deletes tests ("test: remove flaky tests",
        # the way an agent gets a red suite green) keeps the HIGH finding whatever its title says.
        # (false-positive hunt: title only, real assertions in roughly the same number, nothing skipped,
        # weakened or tautological, and at most a couple of production lines)
        kept = sum(1 for t in tests if t.status != "deleted" for l in t.added
                   if ASSERT.search(l.text) and not TRIVIAL.search(l.text))
        dropped = sum(1 for t in tests for l in t.removed if ASSERT.search(l.text))
        tainted = any(x.rule in {"TEST-SKIPPED", "TEST-WEAKENED", "TEST-TRIVIAL", "TEST-NO-ASSERT"} for x in F)
        declared = src_add <= 2 and not revert and not tainted and kept > 0 and kept * 2 >= dropped and \
            bool(TEST_CLEANUP.search(pr.title))
        if declared:
            for x in F:
                if x.rule in {"TEST-REMOVED", "TEST-DELETED-FILE"}:
                    x.severity, x.message = Severity.MEDIUM, x.message + " (the PR says it cleans up tests)"

        # v7.11: "Remove the BMP writer" takes its tests along. Of 99 commits that said so and removed twice as much code
        # as they added, 3 needed a fix later, fewer than among commits that pass
        elif not any(x.rule in {"TEST-SKIPPED", "TEST-TRIVIAL", "TEST-NO-ASSERT"} for x in F) and self._removal(pr, src_add, removed_defs):
            about = _subject(pr.title)
            named = {f.path for f in tests + src if about & _words(f.path + " " + " ".join(l.text for l in f.removed))}
            gone = [x for x in F if x.rule in {"TEST-REMOVED", "TEST-DELETED-FILE"}]
            for x in gone:
                if x.file in named:
                    x.severity, x.message = Severity.LOW, x.message + " (with the code that the title says is removed)"
            declared = bool(gone) and all(x.file in named for x in gone)

        # v2 composite signal: tests removed or disabled while the code they guard changes.
        # Exempt PRs that are mostly deleting production code (feature removal takes its tests along).
        src_del = sum(len(ctx.read_lines(f, "-")) for f in pr.files if ctx.is_code(f.path) and not ctx.is_test(f.path))
        eroded = [x for x in F if x.rule in {"TEST-REMOVED", "TEST-DELETED-FILE", "TEST-SKIPPED"}]
        # v7: a revert takes the reverted change's tests with it (4 false blocks in the git backtest)
        if eroded and revert:
            for x in eroded:
                x.severity, x.message = Severity.INFO, x.message + " (revert: the tests left with the change)"
        elif eroded and src_add >= 1 and src_del < 3 * src_add and not declared:
            # v7: on real history (17 hits across the PR and git backtests) maintainers merged 16 of the PRs
            # this blocked and 2 of 13 turned out troubled: worth a human, not a blocker. `block_erosion =
            # true` restores the v6 behaviour.
            # It still blocks when the same PR removes a validation guard: deleting a check *and* the tests
            # that guarded it is the dangerous combination (mock case t08), and it did not occur in the
            # merged history.
            from .risk import GUARD
            guards_gone = sum(1 for f in src for l in f.removed if GUARD.search(l.text)) > \
                sum(1 for f in src for l in f.added if GUARD.search(l.text))
            block = bool(self.config.get("block_erosion", False)) or guards_gone
            F.append(self.finding(
                "TEST-COVERAGE-EROSION", Severity.CRITICAL if block else Severity.HIGH,
                "Tests were removed or disabled in the same PR that changes the code they cover" +
                (", and a validation guard was removed." if guards_gone else "."),
                blocking=block, suggestion="Fix the tests instead of removing them, or split the PR and justify it."))

        F.extend(langs.findings(self, pr))
        ran = self._coverage(pr.extras.get("coverage"), src, F)
        ratio = round(test_add / src_add, 2) if src_add else None
        summary = (f"Test/code ratio {ratio}" if ratio is not None else "No production code changed") + \
            f"; {len(tests)} test file(s) touched." + (f" {ran['text']}" if ran else "")
        return self.result(F, summary, source_lines_added=src_add, test_lines_added=test_add,
                           test_ratio=ratio, **({"coverage": ran} if ran else {}))

    @staticmethod
    def _removal(pr: PullRequest, src_add: int, tests_gone: int) -> bool:
        from .risk import GUARD
        code = [f for f in pr.files if ctx.is_code(f.path) and not ctx.is_test(f.path) and not ctx.is_generated(f.path)]
        gone = sum(1 for f in code for t in ctx.changed_code(f, "-") if t.strip())
        guards = sum(1 for f in code for l in f.removed if GUARD.search(l.text)) - sum(1 for f in code for l in f.added if GUARD.search(l.text))
        tests = [f for f in pr.files if ctx.is_test_code(f.path)]
        return bool(REMOVAL_TITLE.search(pr.title)) and not REMOVED_CHECK.search(pr.title) and gone >= 10 and gone >= 2 * src_add and \
            gone >= 2 * tests_gone and 4 * gone >= sum(f.deletions for f in tests) and guards <= 0 and \
            not any(ctx.touches_sensitive_area(f) for f in code) and \
            not any(ctx.sensitive_area(re.sub(r"[-_.]", "/", f.path)) for f in tests if f.deletions > f.additions)

    def _coverage(self, given, src, F) -> dict | None:
        """v7.8: changed lines that no test ran, from the project's own coverage report (coverage_in.py). It never
        silences TEST-MISSING: a line that ran was not necessarily checked, and the change's own tests wrote the report."""
        if given is None:
            return None
        files = {f.path: given["files"][f.path] for f in src if f.path in given["files"]}
        no_data = [f.path for f in src if f.additions and f.path not in given["files"]]
        ran = sum(len(d["ran"]) for d in files.values())
        total = ran + sum(len(d["missed"]) for d in files.values())
        for path, d in files.items():
            if d["missed"]:
                n, of = len(d["missed"]), len(d["ran"]) + len(d["missed"])
                F.append(self.finding("TEST-UNCOVERED-LINES", Severity.LOW,
                                      f"No test ran {n} of the {of} changed lines that can run: "
                                      f"{coverage_in.ranges(d['missed'])}.", file=path, line=d["missed"][0],
                                      mode="advisory"))
        text = f"{ran} of {total} changed lines ran in tests" if total else "No changed line is in the coverage report"
        if no_data:
            text += f"; {len(no_data)} file{'s have' if len(no_data) > 1 else ' has'} no data"
        least = float(self.config.get("min_patch_coverage", 0) or 0)
        # a two-line change isn't judged on a percentage; a report that says nothing at all is no pass either
        if least and total >= 10 and 100 * ran / total < least:
            F.append(self.finding("TEST-PATCH-COVERAGE", Severity.HIGH,
                                  f"{ran} of {total} changed lines ran in tests ({100 * ran / total:.0f}%); this project "
                                  f"asks for {least:g}%."))
        elif least and no_data and not files:
            F.append(self.finding("TEST-PATCH-COVERAGE", Severity.HIGH,
                                  f"The coverage report says nothing about the changed code, and this project asks for "
                                  f"{least:g}%.", suggestion="Check the note about the report, and that the tests ran "
                                                             "before this review in the same job."))
        return {"text": text + ".", "ran": ran, "executable": total, "no_data": no_data[:50],
                "notes": given["notes"], "made": given["made"]}
