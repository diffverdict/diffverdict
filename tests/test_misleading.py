"""v7.8: reports that sent people the wrong way. What a review compares, what the push gates look at, and findings
on ordinary code. Each false alarm has the dangerous neighbour that must still be reported."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from diffverdict import context as ctx  # noqa: E402
from diffverdict import gitutil, rulebook  # noqa: E402
from diffverdict.config import DEFAULTS  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.reporters import to_agent  # noqa: E402
from test_integrations import GIT_ENV, HOOK, SQLI_PHP, git, make_repo, needs_git, needs_integrations  # noqa: E402
from test_local_review import dv, new_file_diff, write  # noqa: E402

TEXT = dict(title="feat: change it", description="Changes it, because the old way was slow. See #4 for the numbers.")
ZERO = "0" * 40


def found(path: str, *lines: str) -> dict:
    r = ReviewEngine(DEFAULTS).review_diff(new_file_diff(path, "\n".join(lines)), **TEXT)
    return {f.rule: f for f in r.findings}


# -- what is compared -------------------------------------------------------------------------
@needs_git
class RangeTests(unittest.TestCase):
    def setUp(self):
        self.d, self.base, self.head = make_repo({"app/a.py": '"""A."""\nA = 1\n'})
        git(self.d, "checkout", "-q", "main")
        write(self.d, "tests/test_b.py", "def test_b():\n    assert 1 + 1 == 2\n")
        git(self.d, "add", "-A")
        git(self.d, "commit", "-qm", "test: b")
        git(self.d, "checkout", "-q", "feature")

    def test_two_dots_leave_out_what_the_base_gained(self):
        code, out, err = dv("review", "--repo", self.d, "--git", "main..HEAD", "--format", "json")
        report = json.loads(out)
        self.assertEqual((code, report["stats"]["files"], report["stats"]["deletions"]), (0, 1, 0))
        self.assertIn(self.base[:10], err)

    def test_no_note_when_both_forms_are_the_same(self):
        git(self.d, "merge", "-q", "--no-edit", "main")
        self.assertNotIn("branched off", dv("review", "--repo", self.d, "--git", "main..HEAD")[2])
        self.assertNotIn("branched off", dv("review", "--repo", self.d, "--git", "main...HEAD")[2])

    def test_an_unknown_name_is_still_an_error(self):
        self.assertEqual(dv("review", "--repo", self.d, "--git", "nope..HEAD")[0], 3)


@needs_git
class StandardInputTests(unittest.TestCase):
    """The real process: a mocked stdin has no descriptor that can stay open."""

    def start(self, stdin, cwd, *argv):
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("DIFFVERDICT_")}, "PYTHONPATH": ROOT}
        return subprocess.Popen([sys.executable, "-m", "diffverdict", "review", *argv], stdin=stdin, cwd=cwd, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_an_open_silent_socket_reviews_the_working_tree(self):
        d, _, _ = make_repo({"app/a.py": '"""A."""\nA = 1\n'})
        ours, theirs = socket.socketpair()
        with ours, theirs:
            out, err = self.start(theirs, d, "--no-fail").communicate(timeout=60)
        self.assertIn("main...working tree", out)
        self.assertIn("sent no diff", err)

    def test_a_silent_pipe_says_what_it_waits_for_and_a_late_diff_is_read(self):
        d, _, _ = make_repo({"app/a.py": '"""A."""\nA = 1\n'})
        p = self.start(subprocess.PIPE, d, "--no-fail", "--format", "json")
        self.assertIn("waiting for a diff", p.stderr.readline())
        out, _ = p.communicate(new_file_diff("late.py", "B = 2\n"), timeout=60)
        self.assertEqual(json.loads(out)["stats"]["files"], 1)
        self.assertNotIn("scope", json.loads(out)["stats"])

    def test_a_pipe_that_never_speaks_ends_with_an_error(self):
        from diffverdict import scope
        r, w = os.pipe()
        try:
            with os.fdopen(r) as fh, mock.patch.object(sys, "stdin", fh), \
                    mock.patch.multiple(scope, FIRST_BYTE=0.01, GIVE_UP=0.01), mock.patch("sys.stderr"):
                with self.assertRaises(scope.EmptyInput):
                    scope._piped_text(".")
                os.close(w)                 # ends the reader thread before its descriptor goes away
                w = -1
        finally:
            if w >= 0:
                os.close(w)


# -- the push gates ---------------------------------------------------------------------------
@needs_git
class PrePushTests(unittest.TestCase):
    def push(self, d, *refs):
        text = "".join(" ".join(r) + "\n" for r in refs)
        return dv("review", "--repo", d, "--pre-push", "--fail-on", "fail", "--brief", stdin=text)

    def test_the_pushed_branch_is_reviewed_not_the_one_checked_out(self):
        d, _, head = make_repo({"public/product.php": SQLI_PHP})
        git(d, "checkout", "-q", "main")
        code, out, _ = self.push(d, ("refs/heads/feature", head, "refs/heads/feature", ZERO))
        self.assertEqual(code, 1)
        self.assertIn("main...feature", out)

    def test_a_first_push_says_what_it_was_compared_with(self):
        d, base, _ = make_repo({"a.py": "A = 1\n"})
        code, out, err = self.push(d, ("refs/heads/main", base, "refs/heads/main", ZERO))
        self.assertEqual(code, 0)
        self.assertIn("every file of main", out)
        self.assertIn("no main to compare with", err)

    def test_a_push_to_the_default_branch_covers_the_new_commits_only(self):
        d, base, _ = make_repo({"public/product.php": SQLI_PHP})
        git(d, "checkout", "-q", "main")
        write(d, "b.py", '"""B."""\n')
        git(d, "add", "-A")
        git(d, "commit", "-qm", "feat: b")
        tip = git(d, "rev-parse", "HEAD")
        code, out, _ = self.push(d, ("refs/heads/main", tip, "refs/heads/main", base))
        self.assertEqual(code, 0)
        self.assertIn("1 file", out)

    def test_deletions_and_tags_send_no_branch(self):
        d, _, head = make_repo({"public/product.php": SQLI_PHP})
        code, out, _ = self.push(d, ("(delete)", ZERO, "refs/heads/old", head), ("refs/tags/v1", head, "refs/tags/v1", ZERO))
        self.assertEqual(code, 0)
        self.assertIn("Nothing to review", out)

    def test_two_branches_are_both_covered(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        git(d, "checkout", "-qb", "other", "main")
        write(d, "b.py", '"""B."""\n')
        git(d, "add", "-A")
        git(d, "commit", "-qm", "feat: b")
        tip = git(d, "rev-parse", "HEAD")
        code, out, _ = self.push(d, ("refs/heads/other", tip, "refs/heads/other", ZERO),
                                 ("refs/heads/feature", head, "refs/heads/feature", ZERO))
        self.assertEqual(code, 1)
        self.assertIn("2 files", out)


@needs_git
@needs_integrations
class ClaudeHookTests(unittest.TestCase):
    def hook(self, d, command):
        env = {**{k: v for k, v in GIT_ENV.items() if not k.startswith("DIFFVERDICT_")}}
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(
            {"tool_name": "Bash", "cwd": d, "tool_input": {"command": command}}), capture_output=True, text=True, env=env)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        return json.loads(p.stdout) if p.stdout.strip() else {}

    def verdict(self, d, command):
        return self.hook(d, command).get("hookSpecificOutput", {}).get("permissionDecision")

    def test_commit_and_push_in_one_command(self):
        d, _, _ = make_repo({"app/a.py": '"""A."""\nA = 1\n'})
        write(d, "public/product.php", SQLI_PHP)
        for command in ('git add -A && git commit -m "Tidy" && git push origin feature',
                        "git add -A\ngit commit -m \"$(cat <<'EOF'\nTidy; it's done\n\nBecause.\nEOF\n)\"\ngit push 2>&1 | tail -3",
                        f"cd {d} && git commit -am x; git push -u origin HEAD > log.txt"):
            self.assertEqual(self.verdict(d, command), "deny", command)
        self.assertIsNone(self.verdict(d, "git push origin feature"))        # what is committed is fine
        git(d, "add", "-A")
        git(d, "commit", "-qm", "Tidy")
        self.assertEqual(self.verdict(d, "git push origin feature"), "deny")

    def test_a_push_of_another_branch(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        git(d, "checkout", "-q", "main")
        for command in ("git push origin feature", "git push origin feature:refs/heads/x", "git checkout feature && git push",
                        "gh pr create --head feature --title x", f"git -C {d} push -o ci.skip origin +feature"):
            self.assertEqual(self.verdict(d, command), "deny", command)
        for command in ("git push origin --delete old && git push origin feature", "git switch main && git merge feature && git push",
                        "(cd /tmp && ls) && git push origin feature"):
            self.assertEqual(self.verdict(d, command), "deny", command)
        self.assertIn("git pull", self.hook(d, "git pull && git push")["systemMessage"])
        for command in ("git push", "git push origin --delete feature", "git push origin :feature", "git push --tags"):
            self.assertEqual(self.hook(d, command), {}, command)

    def test_a_folder_applies_to_its_own_command(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        parent, sub = os.path.split(d)
        self.assertEqual(self.verdict(parent, f"git -C {sub} commit --allow-empty -m x && git -C {sub} push"), "deny")

    def test_a_push_it_cannot_follow_says_so(self):
        d, _, _ = make_repo({"app/a.py": '"""A."""\nA = 1\n'})
        self.assertIn("may not be all of this push", self.hook(d, 'git push origin "$BRANCH"')["systemMessage"])


# -- false alarms on ordinary code, and what they must not hide -------------------------------
class PragmaTests(unittest.TestCase):
    def test_a_number_in_a_pragma(self):
        for line in ('c.execute(f"PRAGMA user_version = {version + 1}")', 'c.execute(f"PRAGMA user_version={int(v)}")',
                     'c.execute("PRAGMA user_version = %d" % v)', 'c.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")'):
            self.assertNotIn("SEC-SQLI", found("app/db.py", line), line)

    def test_other_values_are_still_reported(self):
        for line in ('c.execute(f"PRAGMA table_info({name})")', 'c.execute(f"PRAGMA key = {key}")',
                     'c.execute(f"PRAGMA {name} = {len(x)}")',
                     'c.execute(f"PRAGMA user_version = {v + 1}; DELETE FROM t WHERE n = {name}")',
                     'c.execute(f"SELECT * FROM t WHERE id = {i + 1}")'):
            self.assertIn("SEC-SQLI", found("app/db.py", line), line)


class InnerHtmlTests(unittest.TestCase):
    def test_a_cleared_element_followed_by_more_code(self):
        for line in ('el.innerHTML = ""; el.classList.add("x");', "if (x) { el.innerHTML = ''; }",
                     'el.innerHTML = "<b>;</b>"; render(name);'):
            self.assertNotIn("SEC-XSS", found("web/a.js", "const q = location.search;", line), line)

    def test_a_dynamic_value_on_the_same_line(self):
        for line in ('a.innerHTML = ""; b.innerHTML = name;', 'a.innerHTML = "" + name; done();',
                     'a.innerHTML = ""; document.write(name);', 'a.innerHTML = fn("x;y") + name;'):
            self.assertIn("SEC-XSS", found("web/a.js", line), line)


class EvalInTextTests(unittest.TestCase):
    def test_text_about_exec(self):
        self.assertNotIn("SEC-EVAL", found("app/a.py", 'RX = re.compile(r"exec(?:ute)?\\(")'))

    def test_a_call(self):
        for line in ('exec("x = " + code)', 'boot = "import sys;exec(sys.argv[1])"', 'print("eval(x)"); eval(x)', 'y = f"{eval(x)}"'):
            self.assertIn("SEC-EVAL", found("app/a.py", line), line)
        self.assertIn("SEC-EVAL", found("web/a.js", "const y = `${eval(x)}`;"))


class PathTests(unittest.TestCase):
    def test_security_pages_are_not_controls(self):
        for path in ("web/public/security.html", "site/security.css", "img/security-badge.svg"):
            self.assertIsNone(ctx.sensitive_area(path), path)
        for path in ("app/security.py", "src/security/SecurityConfig.java", "web/cors.ts", "config/security.yaml",
                     "templates/login.html"):
            self.assertIsNotNone(ctx.sensitive_area(path), path)

    def test_migrations(self):
        for path in ("shop/migrations.py", "results/x_migrations.json", "docs/migration-guide.md", "src/MigrationBanner.tsx",
                     "db/migrations/README.md"):
            self.assertFalse(ctx.is_migration(path), path)
        for path in ("app/migrations/0002_add.py", "db/migrate/20240101_add_x.rb", "Data/Migrations/2024_Init.cs",
                     "alembic/versions/ab12_x.py", "src/main/resources/db/migration/V3__x.sql", "sql/migration_12.sql",
                     "src/migration/1690000000-AddUser.ts", "database/migrations/2024_01_01_create_users_table.php",
                     "server/db_migrations/004.sql", "db/AddUserMigration.cs"):
            self.assertTrue(ctx.is_migration(path), path)

    def test_a_module_named_migrations_counts_when_it_changes_the_schema(self):
        self.assertIn("RISK-DESTRUCTIVE-MIGRATION", found("internal/db/migrations.go", "tx.Exec(`ALTER TABLE a DROP COLUMN b`)"))
        self.assertNotIn("RISK-MIGRATION", found("shop/migrations.py", 'MIGRATIONS = ["0001_init", "0002_carts"]'))


class PrintTests(unittest.TestCase):
    def test_the_output_of_a_command(self):
        self.assertNotIn("QUAL-DEBUG", found("tools/report.py", '"""Report."""', "def main() -> int:", '    """Run."""',
                                             "    for x in rows():", "        print(x)", "    return 0",
                                             'if __name__ == "__main__":', "    print(main())"))

    def test_prints_elsewhere_and_debuggers(self):
        self.assertIn("QUAL-DEBUG", found("app/a.py", "def main():", "    run()", "def total(cart):", "    print(cart)"))
        self.assertIn("QUAL-DEBUG", found("app/a.py", "def main():", "    breakpoint()"))
        self.assertIn("QUAL-DEBUG", found("app/a.py", "def main():", "    run()", "print(1)"))


# -- advice that works ------------------------------------------------------------------------
class AdviceTests(unittest.TestCase):
    DIFF = ("diff --git a/tests/test_a.py b/tests/test_a.py\n--- a/tests/test_a.py\n+++ b/tests/test_a.py\n"
            "@@ -1,5 +1,2 @@\n def test_a():\n     assert a() == 1\n-\n-def test_b():\n-    assert b() == 2\n")

    def test_removed_tests_are_for_a_person_and_the_gate_stays(self):
        r = ReviewEngine(DEFAULTS).review_diff(self.DIFF, title="refactor: tests", description="test_b is covered by the "
                                               "integration suite, because it checked the same thing. Verified by hand.")
        self.assertEqual(r.decision.value, "review")
        text = to_agent(r)
        self.assertIn("TEST-REMOVED", text.split("a person must decide")[1])
        self.assertNotIn("say in the PR what makes them unnecessary", text)
        self.assertTrue(rulebook.needs_human("TEST-DELETED-FILE"))

    def test_a_missing_description_is_one_finding(self):
        r = ReviewEngine(DEFAULTS).review_diff(new_file_diff("a.py", '"""A."""\n'), title="feat: a", description="")
        self.assertEqual([f.rule for f in r.findings if "description" in f.message.lower()], ["DOC-NO-DESC"])


if __name__ == "__main__":
    unittest.main()
