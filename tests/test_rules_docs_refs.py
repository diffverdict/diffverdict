"""Two false positives found when DiffVerdict reviewed its own integrations tutorial (PR #4):

- SEC-SQLI fired, blocking, on a vulnerable query quoted as an example in a Markdown file. The SQL check runs
  outside the rule table, so it missed the documentation skip the code rules got in v5. It now skips prose
  documentation only: a code file under `docs/` is still checked.
- SEC-SECRET-GENERIC treated `tokenCredentialsId: 'diffverdict-token'` as a credential. Reference names
  (`token_id`, `secret_name`, `api_key_path`) were recognised in snake_case only, not in camelCase.

Each fix has the case it targets and a near-miss that must keep the old behaviour."""
import unittest

from tests.test_rules_v6 import added, rules

VULNERABLE_QUERY = """cur.execute("SELECT * FROM users WHERE name = '" + name + "'")"""


def severities(rule, diff):
    return [f.severity.value for f in rules(diff)[1].findings if f.rule == rule]


class SqlInjectionInDocs(unittest.TestCase):
    def test_example_in_markdown_is_not_a_finding(self):
        for path in ("docs/tutorial.md", "README.md", "guide/security.rst", "docs/api/queries.md"):
            diff = added(path, "The scanner flags lines like this:", "", "    " + VULNERABLE_QUERY)
            self.assertEqual(severities("SEC-SQLI", diff), [], path)

    def test_same_line_in_code_still_blocks(self):
        diff = added("app/db.py", "def find(cur, name):", "    " + VULNERABLE_QUERY)
        self.assertEqual(severities("SEC-SQLI", diff), ["critical"])
        _, rep = rules(diff)
        self.assertEqual(rep.decision.value, "fail")

    def test_code_files_still_block_wherever_they_live(self):
        # a docs-site server or a Django `docs` app is code; `documents/`, `docstore/` are not docs folders
        for path in ("docs/app/views.py", "website/docs/server.js", "app/documents/repo.py", "src/docstore/db.py"):
            diff = added(path, "def find(cur, name):", "    " + VULNERABLE_QUERY)
            self.assertEqual(severities("SEC-SQLI", diff), ["critical"], path)

    def test_sql_files_under_docs_are_still_checked(self):
        line = """cur.execute("SELECT * FROM users WHERE name = '" + name + "'")"""
        self.assertNotEqual(severities("SEC-SQLI", added("docs/migrations/0003.sql", line)), [])


class CamelCaseReferenceNames(unittest.TestCase):
    def test_camel_case_references_are_not_secrets(self):
        for line in ("        tokenCredentialsId: 'diffverdict-token'",
                     'const apiKeyName = "billing-prod-key";',
                     'String clientSecretPath = "/etc/app/client.secret";',
                     'passwordHeader: "X-Admin-Password"',
                     'const githubTokenID = "ci-github-token";'):
            diff = added("src/config.js", line)
            self.assertEqual(severities("SEC-SECRET-GENERIC", diff), [], line)

    def test_jenkinsfile_credentials_id(self):
        diff = added("Jenkinsfile", "pipeline {", "  stages {", "    stage('gate') {", "      steps {",
                     "        diffverdict(failOn: 'fail', tokenCredentialsId: 'diffverdict-token')",
                     "      }", "    }", "  }", "}")
        self.assertNotIn("SEC-SECRET-GENERIC", rules(diff)[0])

    def test_camel_case_secrets_still_fire(self):
        for line in ('const apiToken = "Zq8vR2mXc4LkT9pWb7Hs";',
                     'clientSecret: "9fK2xQ7vLm3RtB8wYp4Z"',
                     'String dbPassword = "Hunter2Hunter2Hunter2";'):
            diff = added("src/config.js", line)
            self.assertIn("SEC-SECRET-GENERIC", rules(diff)[0], line)

    def test_lowercase_run_on_names_are_not_split(self):
        # with no case boundary there is no way to tell `apisecretid` from a secret: keep reporting it
        diff = added("src/config.js", 'const apisecretid = "Zq8vR2mXc4LkT9pWb7Hs";')
        self.assertIn("SEC-SECRET-GENERIC", rules(diff)[0])

    def test_snake_case_unchanged(self):
        self.assertNotIn("SEC-SECRET-GENERIC", rules(added("src/c.py", 'token_id = "diffverdict-token"'))[0])
        self.assertIn("SEC-SECRET-GENERIC",
                      rules(added("src/c.py", 'api_token = "Zq8vR2mXc4LkT9pWb7Hs"'))[0])


if __name__ == "__main__":
    unittest.main()
