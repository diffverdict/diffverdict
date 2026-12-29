"""What the pull request says against what it holds, and the comment that reports it (decision 0022)."""
from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_ci_platforms import ForgeAPI, run_ci  # noqa: E402
from test_integrations import SQLI_PHP, git, make_repo, needs_git  # noqa: E402

from diffverdict import lastrun  # noqa: E402
from diffverdict.config import DEFAULTS, _merge  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.reporters import review_kind, to_agent, to_json, to_markdown, to_text  # noqa: E402

ENGINE = ReviewEngine(DEFAULTS)


def edit(path: str, old: str = "x = 1", new: str = "x = compute(2)") -> str:
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,1 +1,1 @@\n-{old}\n+{new}\n"


def new_file(path: str, text: str) -> str:
    lines = text.splitlines()
    return f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n" \
           f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines)


def rules(diff: str, description: str, title: str = "fix: retry the upload") -> set[str]:
    return {f.rule for f in ENGINE.review_diff(diff, title=title, description=description).findings
            if f.rule.startswith(("DOC-CLAIM", "DOC-UNMENTIONED"))}


class ClaimedTests(unittest.TestCase):
    def test_contradicted(self):
        for text in ("Added a regression test for the timeout.", "This PR adds unit tests.", "- [x] I have added tests to cover my changes.",
                     "Fixes the timeout.\n\n* Adds new tests for the client", "Includes two integration tests."):
            self.assertEqual(rules(edit("app/client.py"), text), {"DOC-CLAIM-TESTS"}, text)

    def test_the_tests_are_there(self):
        text = "Added a regression test for the timeout."
        for path in ("tests/test_client.py", "src/client.test.ts", "examples/complete/main.tf", "bench/client.py"):
            self.assertEqual(rules(edit("app/client.py") + edit(path), text), set(), path)
        self.assertEqual(rules(edit("src/app.rs", new="#[test] fn adds() {}"), text), set())

    def test_not_a_claim_about_this_change(self):
        for text in ("Tests will follow in the next PR.", "I have not added tests.", "- [ ] I have added tests to cover my changes.",
                     "Add tests if possible.", "> Added a regression test", "<!-- Added unit tests -->", "Should I add a test?",
                     "```\nAdded unit tests\n```", "Added tests in the plugin repository.", "Adds a test plan.", "Add test IDs to buttons",
                     "Adds a test button to the settings page.", "#123 added tests for this.", "## Added tests\n\nNone yet."):
            self.assertEqual(rules(edit("app/client.py"), text), set(), text)


class IgnoredFiles(unittest.TestCase):
    def test_a_file_the_configuration_ignores_still_backs_the_claim(self):
        engine = ReviewEngine(_merge(DEFAULTS, {"ignore": {"paths": ["*.md", "tests/*"]}}))
        r = engine.review_diff(edit("app/client.py") + edit("CHANGELOG.md", "a", "b") + edit("tests/test_client.py"),
                               title="fix: retry", description="Added a regression test. Updates the changelog.")
        self.assertFalse([f.rule for f in r.findings if f.rule.startswith("DOC-CLAIM")])


class ClaimedScope(unittest.TestCase):
    def test_contradicted(self):
        for text in ("Docs-only change.", "This is a documentation-only PR.", "No code changes.", "Only updates the README."):
            self.assertEqual(rules(edit("README.md", "a", "b") + edit("app/client.py"), text), {"DOC-CLAIM-DOCS-ONLY"}, text)

    def test_only_comments_tests_or_the_docs_site_change(self):
        for diff in (edit("app/client.py", "x = 1  # sotred", "x = 1  # stored"), edit("tests/test_client.py"),
                     edit("docs/.vitepress/config.ts", "a: 1", "a: load(2)"), edit("app/client.py", "directily mensure", "directly measured")):
            self.assertEqual(rules(diff, "Docs-only change."), set(), diff)

    def test_about_something_else(self):
        for text in ("Docs-only PRs get their own label now.", "Set the flag to 0 to disable it with no code changes needed.",
                     "A comments-only config file no longer throws."):
            self.assertEqual(rules(edit("app/client.py"), text), set(), text)


class ClaimedChangelog(unittest.TestCase):
    def test_both_ways(self):
        text = "Retries the upload. Updates the changelog."
        self.assertEqual(rules(edit("app/client.py"), text), {"DOC-CLAIM-CHANGELOG"})
        for path in ("CHANGELOG.md", "CHANGES.rst", ".changeset/brave-cats.md", "changelog.d/12.md", "docs/release-notes.md"):
            self.assertEqual(rules(edit("app/client.py") + edit(path, "a", "b"), text), set(), path)
        for text in ("Updates the changelog URL.", "Add changelog parser", "Add changelog command", "Add a changelog page."):
            self.assertEqual(rules(edit("app/client.py"), text), set(), text)
        for text in ("Added a changelog entry.", "Adds an entry to the changelog.", "Update changelog"):
            self.assertEqual(rules(edit("app/client.py"), text), {"DOC-CLAIM-CHANGELOG"}, text)


class Unmentioned(unittest.TestCase):
    TEXT = "Pages can redirect to another address, because editors asked for it."
    MIGRATION = new_file("db/migrate/20260309_add_redirect.rb", "add_column :pages, :redirect_to_url, :string")

    def test_migration(self):
        self.assertEqual(rules(edit("app/page.rb") + self.MIGRATION, self.TEXT), {"DOC-UNMENTIONED"})
        self.assertEqual(rules(edit("app/page.rb") + self.MIGRATION, self.TEXT + " Adds a column."), set())

    def test_ci_and_dependencies(self):
        workflow = edit(".github/workflows/ci.yml", "    timeout-minutes: 5", "    timeout-minutes: 9")
        self.assertEqual(rules(edit("app/page.py") + workflow, self.TEXT), {"DOC-UNMENTIONED"})
        self.assertEqual(rules(edit("app/page.py") + workflow, self.TEXT + " Raises the CI timeout."), set())
        package = edit("package.json", '    "a": "1.0.0",', '    "a": "1.0.0",\n+    "tldts": "7.0.0",').replace("+1,1", "+1,2")
        self.assertEqual(rules(edit("src/page.ts") + package, self.TEXT), {"DOC-UNMENTIONED"})
        self.assertEqual(rules(edit("src/page.ts") + package, self.TEXT + " Uses tldts."), set())
        bump = edit("package.json", '    "a": "1.0.0",', '    "a": "1.1.0",')
        self.assertEqual(rules(edit("src/page.ts") + bump, self.TEXT), set())

    def test_it_never_changes_the_verdict(self):
        diff = edit("app/page.rb") + self.MIGRATION
        silent, said = (ENGINE.review_diff(diff, title="feat: redirects", description=t) for t in (self.TEXT, self.TEXT + " Migration."))
        self.assertEqual((silent.decision, silent.score), (said.decision, said.score))

    def test_no_description_is_one_finding(self):
        self.assertEqual(rules(edit("app/page.rb") + self.MIGRATION, ""), set())


class NotReviewed(unittest.TestCase):
    DIFF = (edit("app/client.py") + edit("legacy/old.py") + new_file("api/user_pb2.py", "A = 1") + new_file("package-lock.json", "{}")
            + new_file("web/data.js", "x" * 5000)
            + "diff --git a/logo.png b/logo.png\nnew file mode 100644\nBinary files /dev/null and b/logo.png differ\n")

    def test_named_in_every_format(self):
        r = ReviewEngine(_merge(DEFAULTS, {"ignore": {"paths": ["legacy/*"]}})).review_diff(self.DIFF, title="feat: x")
        groups = {g["why"]: g["files"] for g in json.loads(to_json(r))["stats"]["not_reviewed"]}
        self.assertEqual(groups, {"ignored by the configuration": ["legacy/old.py"], "binary": ["logo.png"],
                                  "generated (security checks only)": ["api/user_pb2.py"],
                                  "read only in part (very long lines)": ["web/data.js"]})
        for text in (to_markdown(r), to_text(r), to_agent(r)):
            self.assertIn("1 binary", text)
        self.assertNotIn("package-lock.json`", to_markdown(r))

    def test_silent_when_all_was_read(self):
        self.assertNotIn("not reviewed", to_markdown(ENGINE.review_diff(edit("app/client.py"), title="feat: x")))


class CommentLayout(unittest.TestCase):
    def test_the_answer_comes_first(self):
        text = to_markdown(ENGINE.review_diff(new_file("public/product.php", SQLI_PHP), title="feat: lookup", description="Adds a lookup."))
        verdict, finding, fix, table = (text.index(s) for s in ("**FAIL**", "`public/product.php:3`", "Fix: ", "| Pillar |"))
        self.assertTrue(verdict < finding < fix < text.index("<details>") < table)

    def test_a_pass_has_no_deciding_finding(self):
        r = ENGINE.review_diff(edit("README.md", "a", "b"), title="docs: fix a typo in the readme", description="The word was misspelled, so fix it.")
        self.assertEqual(r.decision.value, "pass")
        self.assertNotIn("Fix: ", to_markdown(r).split("<details>")[0])


class WhatAReviewAsksFor(unittest.TestCase):
    """fix, decide or read closely: said first, and once."""

    def top(self, r):
        return to_markdown(r).split("<details>")[0]

    def test_only_the_estimate(self):
        r = ENGINE.review_diff(new_file("app/a.py", "\n".join(f"x{i} = {i}" for i in range(150))) + new_file("tests/test_a.py", "def test_a():\n    assert x1 == 1"),
                               title="fix: handle the empty case", description="It failed on an empty list, see #12.")
        r.stats["decided_by"], r.decision = ["defect-risk"], type(r.decision)("review")
        for p in r.pillars:
            p.findings = [f for f in p.findings if f.severity.rank < 3]
        self.assertEqual(review_kind(r), "read")
        self.assertIn("Nothing has to be fixed", self.top(r))
        self.assertIn("1 in 5", self.top(r))
        self.assertNotIn("Fix:", self.top(r))
        self.assertIn("fixes won't change the verdict", to_agent(r))
        self.assertNotIn("run again", to_agent(r))
        del r.stats["defect_risk_measured"]             # another threshold or model: the measured share doesn't apply
        self.assertNotIn("1 in 5", self.top(r))

    def test_a_person_decides(self):
        r = ENGINE.review_diff(new_file("app/payments/refund.py", "def refund():\n    return 1") + new_file("tests/test_refund.py", "def test_r():\n    assert refund() == 1"),
                               title="feat: refunds", description="Support does this by hand today, so add it.")
        self.assertEqual((r.decision.value, review_kind(r)), ("review", "decide"))
        self.assertIn("For a person to decide", self.top(r))
        self.assertIn("Nothing to fix here", to_text(r))

    def test_each_reason_once_and_how_to_tune(self):
        r = ENGINE.review_diff(new_file("public/product.php", SQLI_PHP), title="feat: lookup", description="Adds a lookup.")
        self.assertEqual(self.top(r).count(r.blockers[0].message.rstrip(".")), 1)
        self.assertNotIn("[FAIL]", self.top(r))
        for text in (to_markdown(r), to_text(r)):
            self.assertIn(f"diffverdict explain {r.blockers[0].rule}", text)
        self.assertNotIn("explain", to_agent(r))
        self.assertIn(f"rules.md#{r.blockers[0].rule.lower()}", to_markdown(r))

    def test_waived_and_hosted_link(self):
        r = ReviewEngine(_merge(DEFAULTS, {"suppress": [{"rule": "SEC-SQLI"}]})).review_diff(new_file("public/product.php", SQLI_PHP), title="feat: x")
        r.stats["url"] = "https://dv.example/app#/reviews/rv_1"
        self.assertRegex(to_markdown(r), r"\d+ findings? waived")
        self.assertIn("(https://dv.example/app#/reviews/rv_1)", to_markdown(r))


class SinceTheLastPush(unittest.TestCase):
    BAD, GOOD = new_file("public/product.php", SQLI_PHP), new_file("public/product.php", "<?php\necho 1;\n")

    def report(self, diff):
        return ENGINE.review_diff(diff, title="feat: lookup", description="Adds a lookup.")

    def test_counts(self):
        body = "text\n" + lastrun.pack_state(self.report(self.BAD), self.BAD, "c", "a" * 40)
        line = lastrun.since_push(body, self.report(self.GOOD), self.GOOD, "c", "b" * 40)
        self.assertRegex(line, r"^Since aaaaaaa \(FAIL [\d.]+\): [1-9]\d* no longer reported, \d+ still there, \d+ new\.")
        self.assertNotIn("fixed", line)
        self.assertEqual(lastrun.since_push(body, self.report(self.BAD), self.BAD, "c", "a" * 40), "")

    def test_a_finding_imported_from_another_tool_stays_the_same(self):
        from diffverdict.models import Finding, Severity
        r = self.report(self.GOOD)
        r.pillars[0].findings.append(Finding(rule="EXT-CodeQL-py/unused:import", pillar="security", severity=Severity.LOW, message="unused"))
        body = lastrun.pack_state(r, self.GOOD, "c", "a" * 40)
        self.assertIn(" 0 no longer reported, ", lastrun.since_push(body, r, self.GOOD, "c", "b" * 40))
        self.assertIn(" 0 new.", lastrun.since_push(body, r, self.GOOD, "c", "b" * 40))

    def test_a_changed_configuration_is_called_out(self):
        body = lastrun.pack_state(self.report(self.BAD), self.BAD, "c", "a" * 40)
        self.assertIn("Careful", lastrun.since_push(body, self.report(self.GOOD), self.GOOD, "other", "b" * 40))

    def test_an_edited_state_is_ignored(self):
        state = lastrun.pack_state(self.report(self.BAD), self.BAD, "c", "a" * 40)
        for body in ("", "no state", state.replace('"v":1', '"v":2'), state.replace('"fail"', '"[x](http://evil)"'),
                     state.replace("a" * 40, "@everyone"), state.replace('"signals"', '"other"'),
                     state.replace('"found":[', '"found":[1,'), "<!-- diffverdict-state: {" + "[" * 9000 + "} -->"):
            self.assertEqual(lastrun.since_push(body, self.report(self.GOOD), self.GOOD, "c", "b" * 40), "", body[:80])

    def test_the_state_quotes_nothing_from_the_change(self):
        state = lastrun.pack_state(self.report(self.BAD), self.BAD, "c", "a" * 40)
        self.assertNotIn("product", state)
        self.assertEqual(state.count("-->"), 1)


@needs_git
class SinceTheLastPushInCI(unittest.TestCase):
    def test_the_second_push_says_what_changed(self):
        api = ForgeAPI()
        self.addCleanup(api.close)
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        api.meta = {"title": "feat: lookup", "body": "Adds a lookup.", "base": {"sha": base, "ref": "main"}}
        env = {"JENKINS_URL": "https://ci/", "CHANGE_ID": "7", "CHANGE_TARGET": "main", "GIT_COMMIT": head,
               "CHANGE_TITLE": "feat: lookup", "CHANGE_URL": api.url + "/acme/shop/pull/7", "DIFFVERDICT_GITHUB_TOKEN": "ghp"}
        self.assertEqual(run_ci(["--repo", d], env)[0], 1)
        self.assertNotIn("Since ", api.comments[0]["body"])
        with open(os.path.join(d, "public", "product.php"), "w", encoding="utf-8") as fh:
            fh.write("<?php\necho 1;\n")
        git(d, "commit", "-qam", "use a constant")
        code = run_ci(["--repo", d], env | {"GIT_COMMIT": git(d, "rev-parse", "HEAD").strip()})[0]
        self.assertEqual(len(api.comments), 1)
        self.assertIn(f"Since {head[:7]} (FAIL", api.comments[0]["body"])
        self.assertIn("no longer reported", api.comments[0]["body"])
        # the state in the comment is information: with a forged one the verdict is the same
        api.comments[0]["body"] = api.comments[0]["body"].replace('"decision":"', '"decision":"fail","was":"')
        self.assertEqual(run_ci(["--repo", d], env | {"GIT_COMMIT": git(d, "rev-parse", "HEAD").strip()})[0], code)


if __name__ == "__main__":
    unittest.main()
