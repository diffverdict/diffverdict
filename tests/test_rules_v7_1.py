"""v7.1 rule changes from the top-200 repository backtest compared with each PR's review conversation.
Each change has the case it targets and a near-miss that must keep the old behaviour."""
import unittest

from tests.test_rules_v6 import added, changed, rules

TEST_RB = "spec/requests/reactions_spec.rb"


def spec_examples(n, prefix="works"):
    out = []
    for i in range(n):
        out += [f'  it "{prefix} {i}" do', f"    expect(call({i})).to eq({i})", "  end"]
    return out


class DeclaredTestCleanup(unittest.TestCase):
    """TEST-REMOVED fired HIGH (→ REVIEW) on all 23 PRs that removed test cases; none was troubled and
    reviewers raised nothing on them. Many were test-only PRs whose title said so ("fold same-setup
    examples", "remove low-value tests")."""

    def test_declared_test_only_cleanup_is_not_gated(self):
        diff = changed(TEST_RB, spec_examples(4), spec_examples(2))
        got, rep = rules(diff, title="test(perf): fold same-setup examples into one",
                         desc="Two examples shared the same setup; folding them halves the runtime.")
        self.assertIn("TEST-REMOVED", got)
        self.assertNotIn("TEST-COVERAGE-EROSION", got)
        self.assertEqual(next(f for f in rep.findings if f.rule == "TEST-REMOVED").severity.value, "medium")
        self.assertEqual(rep.decision.value, "pass")

    def test_undeclared_removal_still_needs_review(self):
        diff = changed(TEST_RB, spec_examples(4), spec_examples(2))
        got, rep = rules(diff, title="Update reactions spec", desc="Small update to the spec file.")
        self.assertEqual(next(f for f in rep.findings if f.rule == "TEST-REMOVED").severity.value, "high")
        self.assertNotEqual(rep.decision.value, "pass")

    def test_declared_cleanup_with_production_code_still_needs_review(self):
        # deleting tests while changing the code they cover is the dangerous combination, title or not
        src = added("app/models/reaction.rb", *[f"  def m{i}; @v = {i}; end" for i in range(15)], status="modified")
        diff = changed(TEST_RB, spec_examples(4), spec_examples(2)) + src
        got, rep = rules(diff, title="test: remove low-value tests", desc="Drops tests that never failed.")
        self.assertEqual(next(f for f in rep.findings if f.rule == "TEST-REMOVED").severity.value, "high")
        self.assertNotEqual(rep.decision.value, "pass")

    def test_pure_deletion_with_a_cleanup_title_still_needs_review(self):
        # an agent turning a red suite green by deleting the failing tests, with a tidy title
        diff = changed(TEST_RB, spec_examples(4), [])
        got, rep = rules(diff, title="test: remove flaky tests", desc="These tests fail intermittently.")
        self.assertEqual(next(f for f in rep.findings if f.rule == "TEST-REMOVED").severity.value, "high")
        self.assertNotEqual(rep.decision.value, "pass")

    def test_revert_after_a_conventional_prefix(self):
        src = changed("src/agents.ts", ["export const LIMIT = 100;"], ["export const LIMIT = 50;"])
        diff = changed("tests/register.test.ts", ['test("truncates long reads", () => {', "  expect(f()).toBe(1);",
                                                   "});"], []) + src
        got, rep = rules(diff, title="mods: revert two changes (truncated reads)", desc="Both caused regressions.")
        self.assertNotIn("TEST-COVERAGE-EROSION", got)
        self.assertEqual(next(f for f in rep.findings if f.rule == "TEST-REMOVED").severity.value, "info")


    def test_bypasses_from_the_false_positive_hunt(self):
        dropped = changed(TEST_RB, spec_examples(4), [])
        def gated(diff, title, desc="Cleanup."):
            rep = rules(diff, title=title, desc=desc)[1]
            return rep.decision.value != "pass", {f.rule: f.severity.value for f in rep.findings}
        # a tautology does not count as keeping the assertions
        taut = dropped + added("spec/keep_spec.rb", 'it "x" do', "  assert True or f(1)", "end")
        self.assertTrue(gated(taut, "test: remove flaky tests")[0])
        # the description alone doesn't declare it
        kept = changed(TEST_RB, spec_examples(4), spec_examples(2))
        self.assertTrue(gated(kept, "Update handler", "Prune tests that no longer apply; they were failing.")[0])
        # a skip added in a "cleanup" PR
        skip = changed("tests/test_api.py", ["def test_a():", "    assert f(1) == 1", "def test_b():",
                                             "    assert f(2) == 2"],
                       ["@pytest.mark.skip", "def test_a():", "    assert f(1) == 1"])
        self.assertTrue(gated(skip, "test: drop failing tests")[0])
        # a few lines of production logic next to the removal
        prod = kept + changed("app/utils.py", ["    return price"], ["    if qty > 10:", "        price *= 0.5",
                                                                    "    return max(price, 0)"])
        self.assertEqual(gated(prod, "test: consolidate tests")[1].get("TEST-REMOVED"), "high")

    def test_revert_lookalikes_are_not_reverts(self):
        src = added("src/drafts.py", *[f"x{i} = {i}" for i in range(12)], status="modified")
        gone = changed("tests/test_drafts.py", ["def test_old():", "    assert old() == 1"], [])
        for title in ("feat: revert button for drafts", "fix(core): revert state on failure", "feat: revert-able edits"):
            got = {f.rule: f.severity.value for f in rules(src + gone, title=title)[1].findings}
            self.assertNotEqual(got.get("TEST-REMOVED"), "info", title)
        for title in ('chore: revert "add draft cache"', "fix: revert #1234", "mods: revert two changes"):
            got = {f.rule: f.severity.value for f in rules(src + gone, title=title)[1].findings}
            self.assertEqual(got.get("TEST-REMOVED"), "info", title)


class FixWithoutRegressionTest(unittest.TestCase):
    """Reviewers' most common test request on the replay was "add a regression test" on a bug fix that
    was too small for TEST-MISSING (under 10 new lines)."""

    def test_small_fix_without_test(self):
        diff = changed("src/search.py", ["    if idx is None:"], ["    if idx == -1:", "        return None"])
        got, rep = rules(diff, title="fix(binary_search): handle the not-found sentinel",
                         desc="The function returns -1, not None, when the key is missing.")
        self.assertIn("TEST-NO-REGRESSION", got)
        self.assertEqual(rep.decision.value, "pass")        # low severity: a nudge, not a gate

    def test_near_misses(self):
        diff = changed("src/search.py", ["    if idx is None:"], ["    if idx == -1:", "        return None"])
        # not a fix
        self.assertNotIn("TEST-NO-REGRESSION", rules(diff, title="refactor: simplify search")[0])
        # a fix that comes with a test
        with_test = diff + added("tests/test_search.py", "def test_not_found():", "    assert find([], 3) is None")
        self.assertNotIn("TEST-NO-REGRESSION", rules(with_test, title="fix: not-found sentinel")[0])
        # a fix to docs, CI or a typo in a string is not behaviour
        docs = changed("docs/usage.md", ["Teh search"], ["The search"])
        self.assertNotIn("TEST-NO-REGRESSION", rules(docs, title="fix: typo in usage docs")[0])
        ci = changed(".github/workflows/ci.yml", ["    runs-on: macos-13"], ["    runs-on: macos-14"])
        self.assertNotIn("TEST-NO-REGRESSION", rules(ci, title="fix(ci): macOS build job")[0])
        for path in ("setup.py", "scripts/build.py", "docs/conf.py", ".github/scripts/rel.py"):
            tool = changed(path, ['VERSION = "1.0"'], ['VERSION = "1.1"'])
            self.assertNotIn("TEST-NO-REGRESSION", rules(tool, title="fix: build version")[0], path)

    def test_big_fix_is_already_test_missing(self):
        body = [f"    total += step_{i}(x)" for i in range(14)]
        got, _ = rules(added("src/calc.py", *body, status="modified"), title="fix: rounding in totals")
        self.assertIn("TEST-MISSING", got)
        self.assertNotIn("TEST-NO-REGRESSION", got)


class AgentEvalScope(unittest.TestCase):
    """AGENT-EVAL-MISSING fired HIGH on a front-end page that lives under `pages/agents/` and on pure
    deletions of agent files: neither changes an agent's behaviour."""

    def test_frontend_page_and_deletions_are_not_agent_changes(self):
        ui = changed("ui/src/pages/agents/agent-config-actions.ts", ["// old"], ["export const save = () => 1;"])
        self.assertNotIn("AGENT-EVAL-MISSING", rules(ui)[0])
        gone = (f"diff --git a/agents/old_prompt.md b/agents/old_prompt.md\ndeleted file mode 100644\n"
                f"--- a/agents/old_prompt.md\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-You are a helpful bot.\n-Be brief.\n")
        self.assertNotIn("AGENT-EVAL-MISSING", rules(gone)[0])
        tst = changed("agents/tests/test_planner.py", ["    assert 1"], ["    assert plan() == []"])
        self.assertNotIn("AGENT-EVAL-MISSING", rules(tst)[0])

    def test_agent_files_in_static_or_components_dirs_still_count(self):
        for path in ("prompts/static/system.txt", "agents/public/system.md", "agents/static/tools.json",
                     "agents/support.html", "agents/components/planner.py", "agents/views/router.py"):
            self.assertIn("AGENT-EVAL-MISSING", rules(changed(path, ["a = 1"], ["a = 2"]))[0], path)

    def test_prompt_and_agent_code_still_need_evals(self):
        self.assertIn("AGENT-EVAL-MISSING",
                      rules(changed("agents/code-reviewer.md", ["Be brief."], ["Be thorough."]))[0])
        self.assertIn("AGENT-EVAL-MISSING",
                      rules(changed("src/agents/planner.py", ["MAX = 3"], ["MAX = 9"]))[0])


class SmallCiEdit(unittest.TestCase):
    """RISK-CI (medium on every workflow edit) had outcome lift 0.16 over 78 scored PRs; most hits were
    one-line runner or version bumps. Dangerous workflow content has its own SEC-GHA rules."""

    def test_one_line_bump_is_low(self):
        ci = changed(".github/workflows/build.yml", ["      - uses: actions/setup-node@v4"],
                     ["      - uses: actions/setup-node@v5"])
        _, rep = rules(ci, title="ci: bump setup-node")
        self.assertEqual(next(f for f in rep.findings if f.rule == "RISK-CI").severity.value, "low")

    def test_one_bigger_workflow_keeps_every_ci_finding_medium(self):
        # mixed LOW/MEDIUM hits of one rule would restart the score's repeat decay (react#36752)
        bumps = "".join(changed(f".github/workflows/w{i}.yml", ["      - uses: a/b@v1"], ["      - uses: a/b@v2"])
                        for i in range(5))
        big = added(".github/workflows/release.yml", "jobs:", *[f"      - run: make s{i}" for i in range(12)])
        _, rep = rules(bumps + big, title="ci: bump actions and add release")
        self.assertEqual({f.severity.value for f in rep.findings if f.rule == "RISK-CI"}, {"medium"})
        _, rep = rules(bumps, title="ci: bump actions")
        self.assertEqual({f.severity.value for f in rep.findings if f.rule == "RISK-CI"}, {"low"})

    def test_small_edits_to_control_keys_stay_medium(self):
        for old, new in ((["    if: github.ref == 'refs/heads/main'"], ["    if: always()"]),
                         ([], ["    continue-on-error: true"]), (["      contents: read"], ["      contents: write"]),
                         (["    runs-on: ubuntu-latest"], ["    runs-on: self-hosted"]),
                         (["  pull_request:"], ["  pull_request_target:"]), (["      - run: pytest -q"], []),
                         (["      - run: npm ci && npx jest"], ["      - run: npm ci"])):
            _, rep = rules(changed(".github/workflows/ci.yml", old, new), title="ci: tweak")
            self.assertEqual(next(f for f in rep.findings if f.rule == "RISK-CI").severity.value, "medium", new)

    def test_larger_rewrite_stays_medium(self):
        steps = [f"      - run: make step{i}" for i in range(12)]
        ci = added(".github/workflows/release.yml", "jobs:", "  release:", "    runs-on: ubuntu-latest",
                   "    steps:", *steps)
        _, rep = rules(ci, title="ci: new release workflow")
        self.assertEqual(next(f for f in rep.findings if f.rule == "RISK-CI").severity.value, "medium")

    def test_removing_a_check_stays_medium(self):
        ci = changed(".github/workflows/ci.yml", ["      - run: npm test"], [])
        _, rep = rules(ci, title="ci: speed up")
        self.assertEqual(next(f for f in rep.findings if f.rule == "RISK-CI").severity.value, "medium")


if __name__ == "__main__":
    unittest.main()
