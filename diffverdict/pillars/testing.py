"""Testing pillar: are behaviour changes backed by meaningful tests?"""
from __future__ import annotations

import os
import re

from .. import context as ctx
from ..models import PillarResult, PullRequest, Severity
from .base import Pillar

# v7: + PHPUnit `function testX(` / `@test` / `#[Test]`, RSpec `it "..." do`, XCTest `func testX(`,
# Rust `#[test]`, .NET `[Fact]` / `[Test]` / `[TestMethod]` (the git backtest found PHP and Ruby test
# deletions that were never recognised as tests, and support files that were counted as tests)
TEST_DEF = re.compile(r"^\s*(async\s+)?def\s+test_\w*|^\s*(it|test)\s*\(\s*['\"`]|^\s*func\s+Test\w+\(|"
                      r"@Test\b|^\s*(public\s+|protected\s+)?function\s+test\w*\s*\(|@test\b|#\[Test\]|"
                      r"^\s*(it|specify|scenario)\s+['\"]|^\s*func\s+test\w+\s*\(|#\[(tokio::)?test\]|"
                      r"\[(Fact|Theory|Test|TestMethod)\]|"
                      # v7.3: JUnit 5 and framework test annotations (Kafka's @ClusterTest). Without them a Scala
                      # suite rewritten in Java read as "tests deleted" (21 clean kafka commits sent to REVIEW).
                      # Not class-level or lifecycle ones: @ClusterTestDefaults, @SpringBootTest, @BeforeTest.
                      r"@(Parameterized|Repeated|Cluster)Test\b|@Test(Template|Factory)\b|@ClusterTemplate\b")
# v7: custom matchers count (RSpec `expect_offense(`, `expect { }.to raise_error`, PHPUnit `expectException`,
# `refute_*`); without them every new rubocop spec looked assertion-less (971 hits in the git backtest)
ASSERT = re.compile(r"\b(assert|refute|expect|should|verify|must_|wont_)\w*\b|\bt\.(Error|Fatal|Fail)|"
                    r"pytest\.raises|assertThat|\.to(_not)?\s*\(?\s*(eq|be|raise|match|include|have|change)\w*")
SKIP = re.compile(r"@pytest\.mark\.(skip|xfail)|@unittest\.skip|\b(xit|xdescribe|xtest)\s*\(|"
                  r"\b(it|describe|test)\.skip\s*\(|\bt\.Skip\(|@Disabled|@Ignore")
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
# v7.1: a title that declares a bug fix
FIX_TITLE = re.compile(r"(?i)^\s*(\[[^\]]{1,20}\]\s*)?((bug)?fix|hotfix)(\([^)]*\))?!?:|"
                       r"^\s*(\[[^\]]{1,20}\]\s*)?(fix(es|ed)?|bug\s*fix)\b|\bfix(es|ed)?\s+#\d+")
# v7.1: + `assert True or f(x)` / `assert x or True` (always true; found by the false-positive hunt)
TRIVIAL = re.compile(r"assert\s+(True|not\s+False)\b|assert\s+[^\n#]*\bor\s+True\b|assert\s+1\s*==\s*1|"
                     r"expect\(\s*true\s*\)\.toBe\(\s*true\s*\)|assertTrue\(\s*True\s*\)|"
                     # v7.3: JVM / .NET / JS spellings (a suite swapped for @RepeatedTest stubs asserting true)
                     r"\bassert(True|That)\(\s*true\s*\)|\bassertFalse\(\s*false\s*\)|Assert\.(IsTrue|True)\(\s*true\s*\)|"
                     r"\bassertEquals\(\s*(?P<lit>\d+|true|false)\s*,\s*(?P=lit)\s*\)")


class TestingPillar(Pillar):
    name = "testing"
    title = "Testing"
    default_weight = 0.20

    def analyze(self, pr: PullRequest) -> PillarResult:
        F = []
        # v3: migrations are verified by migration tooling, not unit tests
        src = [f for f in pr.files if ctx.is_code(f.path) and not ctx.is_test(f.path)
               and not ctx.is_generated(f.path) and not ctx.is_migration(f.path) and f.status != "deleted"]
        deleted_src = {os.path.basename(f.path) for f in pr.files if f.status == "deleted" and not ctx.is_test(f.path)}
        # v6: only test *code* counts (a deleted .xctestplan or fixture is not a deleted test)
        tests = [f for f in pr.files if ctx.is_test(f.path) and ctx.is_code(f.path)]
        moved = ctx.moved_lines(pr.files)
        src_add = sum(ctx.new_line_count(f, moved) for f in src)   # v6: moved code is not new code
        test_add = sum(f.additions for f in tests if f.status != "deleted")
        min_lines = self.config.get("min_source_lines", 10)

        # v7: also "[13.x] Revert ..."; v7.1: also after a conventional prefix ("mods: revert two changes")
        revert = REVERT_TITLE.search(pr.title) or \
            re.search(r"This reverts commit [0-9a-f]{7,40}", pr.description)
        if revert:
            pass   # v6: a revert restores code that was already reviewed (and tested) before
        elif src_add >= min_lines and not any(f.additions for f in tests):
            # v2: severity scales with the amount of untested code
            sev = Severity.MEDIUM if src_add < 40 else Severity.HIGH if src_add < 300 else Severity.CRITICAL
            msg = f"{src_add} lines of production code added with no test changes."
            # v6.1: on real history a big untested change is about as risky as any big change (it mostly
            # measures size), so by default it blocks only when the untested code is in a sensitive area
            # (auth, payments, crypto, ...). "always" restores the v6 behaviour, "never" makes it a review.
            policy = self.config.get("block_untested", "sensitive")
            if sev == Severity.CRITICAL:
                areas = sorted({a for f in src if (a := ctx.sensitive_area(f.path))})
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
        elif src_add < min_lines and FIX_TITLE.search(pr.title) and not any(f.additions for f in tests) and \
                sum(ctx.new_line_count(f, moved) + f.deletions for f in src if not TOOLING.search(f.path)) > 0:
            # v7.1: "please add a regression test" was the most common test request in the top-200 review
            # conversations, mostly on fixes too small for TEST-MISSING. Low: a nudge, never a gate.
            F.append(self.finding("TEST-NO-REGRESSION", Severity.LOW,
                                  "Bug fix with no test changes: nothing stops the bug from coming back.",
                                  suggestion="Add a regression test that fails without this fix."))
        elif src_add >= min_lines:
            touched = {os.path.basename(t.path) for t in tests}
            for f in src:
                if ctx.new_line_count(f, moved) >= min_lines and not (ctx.test_counterpart_names(f.path) & touched):
                    F.append(self.finding("TEST-UNCOVERED-FILE", Severity.LOW,
                                          "Changed file has no matching test file in this PR.", file=f.path))

        # v7: tests moved to another file or rewritten are not erosion. Count test cases PR-wide: if the PR
        # adds at least as many as it removes, deletions are a reorganisation and only worth a note.
        removed_defs = sum(1 for t in tests for l in t.removed if TEST_DEF.search(l.text))
        added_defs = sum(1 for t in tests if t.status != "deleted" for l in t.added if TEST_DEF.search(l.text))
        # v7.3: assertions are counted PR-wide too: a move keeps them (at least half), cases that arrive
        # empty are not a move (found by hand: assert-free or assertTrue(true) stubs "replacing" a suite)
        pr_removed_asserts = sum(1 for t in tests for l in t.removed if ASSERT.search(l.text))
        pr_added_asserts = sum(1 for t in tests if t.status != "deleted" for l in t.added
                               if ASSERT.search(l.text) and not TRIVIAL.search(l.text))
        reorganised = removed_defs > 0 and added_defs >= removed_defs and pr_added_asserts * 2 >= pr_removed_asserts

        for t in tests:
            if t.status == "deleted" and not any(TEST_DEF.search(l.text) for l in t.removed) and t.removed:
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
                    F.append(self.finding("TEST-DELETED-FILE", Severity.HIGH, "Test file deleted.", file=t.path,
                                          suggestion="Explain why coverage is no longer needed."))
                continue
            removed_tests = sum(1 for l in t.removed if TEST_DEF.search(l.text))
            added_tests = sum(1 for l in t.added if TEST_DEF.search(l.text))
            if removed_tests > added_tests and reorganised:
                F.append(self.finding("TEST-MOVED", Severity.LOW,
                                      f"{removed_tests - added_tests} test case(s) removed here; the PR adds at least "
                                      f"as many elsewhere.", file=t.path))
            elif removed_tests > added_tests:
                F.append(self.finding("TEST-REMOVED", Severity.HIGH,
                                      f"{removed_tests - added_tests} test case(s) removed.", file=t.path))
            removed_asserts = sum(1 for l in t.removed if ASSERT.search(l.text))
            added_asserts = sum(1 for l in t.added if ASSERT.search(l.text))
            if added_tests and added_asserts == 0:
                F.append(self.finding("TEST-NO-ASSERT", Severity.MEDIUM,
                                      "New tests contain no assertions.", file=t.path,
                                      suggestion="Assert on observable behaviour."))
            elif removed_asserts >= 3 and added_asserts < removed_asserts / 2 and \
                    not (reorganised and removed_tests > added_tests):   # v7.3: the file they moved out of
                F.append(self.finding("TEST-WEAKENED", Severity.MEDIUM,
                                      f"Assertions reduced ({removed_asserts} removed, {added_asserts} added).",
                                      file=t.path))
            # v7: only *new* skips: a re-worded @Disabled("reason") line is removed and re-added
            new_skips = sum(1 for l in t.added if SKIP.search(l.text)) - sum(1 for l in t.removed if SKIP.search(l.text))
            for l in t.added:
                if SKIP.search(l.text) and new_skips > 0:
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

        # v2 composite signal: tests removed or disabled while the code they guard changes.
        # Exempt PRs that are mostly deleting production code (feature removal takes its tests along).
        src_del = sum(f.deletions for f in pr.files if ctx.is_code(f.path) and not ctx.is_test(f.path))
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

        ratio = round(test_add / src_add, 2) if src_add else None
        summary = (f"Test/code ratio {ratio}" if ratio is not None else "No production code changed") + \
            f"; {len(tests)} test file(s) touched."
        return self.result(F, summary, source_lines_added=src_add, test_lines_added=test_add,
                           test_ratio=ratio)
