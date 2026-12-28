"""v7.8.1: findings that blocked good commits in the December 2026 panel (98 blocked, 8 later caused trouble).
Each false alarm sits next to the dangerous line that looks like it and must still be reported."""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from diffverdict import context as ctx  # noqa: E402
from diffverdict.config import DEFAULTS  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from test_local_review import new_file_diff  # noqa: E402

BEGIN, END = "-----BEGIN PRIV" "ATE KEY-----", "-----END PRIV" "ATE KEY-----"
KEY = "MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQCrd1qPP5GBj5VR"
RANDOM = "q8Zr2LxV" "7nKp4TwYb9Hd"
SINK = 'const q = location.search; document.body.innerHTML = "<b>" + q + "</b>";'


def review(path: str, *lines: str):
    return ReviewEngine(DEFAULTS).review_diff(new_file_diff(path, "\n".join(lines)), title="feat: change it",
                                              description="Changes it, because the old way was slow.")


class FalseBlockTests(unittest.TestCase):
    def level(self, rule: str, path: str, *lines: str) -> str:
        """`none`, `block`, or the severity of the worst finding of `rule` that doesn't block."""
        hits = [f for f in review(path, *lines).findings if f.rule == rule]
        if not hits:
            return "none"
        return "block" if any(f.blocking for f in hits) else max(hits, key=lambda f: f.severity.rank).severity.value

    def check(self, rule: str, want: str, *cases: tuple):
        for path, *lines in cases:
            with self.subTest(path=path, line=lines[-1]):
                self.assertEqual(self.level(rule, path, *lines), want)

    # -- minified and installed code ---------------------------------------------------------
    def test_a_minified_file_does_not_block_on_a_pattern(self):
        self.check("SEC-XSS", "medium", ("web/dist/app.umd.min.js", SINK), ("node_modules/x/src/a.js", SINK))
        self.check("SEC-XSS", "block", ("web/src/app.js", SINK), ("src/build/app.js", SINK), ("web/dist/app.js", SINK))

    def test_a_secret_in_a_minified_file_still_blocks(self):
        self.check("SEC-SECRET-GENERIC", "block", ("web/app.min.js", f'var a={{apiKey:"{RANDOM}"}};'))

        self.check("SEC-SECRET-IN-LOG", "medium", ("web/app.min.js", 'console.log("p", password)'))

    def test_bundle_paths(self):
        for path, want in {"a/b.min.js": True, "node_modules/x/i.js": True, "src/build/plugin.ts": False,
                           "dist/a.js": False, "my_node_modules.js": False}.items():
            self.assertEqual(ctx.is_bundle(path), want, path)

    # -- private keys ------------------------------------------------------------------------
    def test_an_empty_key_is_not_a_key(self):
        self.check("SEC-SECRET-PRIVKEY", "none",
                   ("src/a.go", f'k := "{BEGIN}\\n{END}"'), ("src/a.txt", BEGIN, END), ("src/a.txt", BEGIN, "...", END))

    def test_a_key_blocks_and_one_in_tests_or_docs_asks(self):
        self.check("SEC-SECRET-PRIVKEY", "block", ("deploy/id", BEGIN, KEY, END), ("src/a.go", f'k := "{BEGIN}\\n{KEY}\\n{END}"'),
                   ("deploy/id", BEGIN), ("docs/server.key", BEGIN, KEY, END))
        self.check("SEC-SECRET-PRIVKEY", "high", ("pkg/a_test.go", f"var k = `{BEGIN}", KEY, END + "`"),
                   ("docs/tls.md", BEGIN, KEY, END))
        self.assertNotEqual(review("pkg/fixtures/ca.key", BEGIN, KEY, END).decision.value, "pass")

    # -- values that are no credentials --------------------------------------------------------
    def test_placeholders_references_and_translations(self):
        self.check("SEC-SECRET-GENERIC", "none",
                   (".github/workflows/a.yml", "SA_PASSWORD: 'PLACEHOLDERPass$$w0rd'"),
                   ("ci/run.sh", 'export SYSTEM_TOKEN="$HELIX_AZDO_ACCESSTOKEN"'),
                   ("app/m.yaml", 'bindPassword: "urn:k8s:secret:my-secret:bindpassword"'),
                   ("app/a.py", 'api_key="dbc_your_api_key_here"'),
                   ("lang/ja.json", '"TokenAuthenticationFailed": "指定されたトークンでの認証に失敗しました。トークンが無効です。"'))
        self.check("SEC-SECRET-GENERIC", "medium", ("lang/de.json", '"TokenAuth": "API-Authentifizierungs-Token",'))
        self.check("SEC-SECRET-GENERIC", "block",
                   ("app/a.py", f'api_key = "{RANDOM}"'), ("app/a.py", f'api_key = "${RANDOM}"'),
                   ("app/a.py", f'api_key = "dbc_{RANDOM}"'), ("app/a.py", f'password = "é{RANDOM}"'),
                   ("src/i18n/client.ts", f'const apiKey = "{RANDOM}"'), ("app/a.py", f'password = "yourA{RANDOM}"'),
                   ("app/language.json", f'"token": "{RANDOM}"'))

    def test_unquoted_values_that_name_a_secret(self):
        self.check("SEC-SECRET-ASSIGN", "none",
                   ("pnpm-lock.yaml", "      secretlint: 10.2.2(supports-color@8.1.1)"),
                   ("a/index.twig", "token_auth: piwik.token_auth"),
                   ("a/fix.patch", "secret_name = entry.second.ToString();"))
        self.check("SEC-SECRET-ASSIGN", "block",
                   ("app/config.yaml", f"token_auth: {RANDOM}"), ("app/config.yaml", f"token_auth: abc.{RANDOM}"),
                   ("app/config.yaml", f"secretlint: {RANDOM}"))

    def test_development_login(self):
        self.check("SEC-SECRET-URL", "medium", ("ci/a.yml", "url: postgresql+asyncpg://prefect:prefect@postgres:5432/p"),
                   ("ci/a.yml", "url: postgres://bench:bench@localhost/b"))
        self.check("SEC-SECRET-URL", "none", ("ci/a.yml", "url: postgres://app:yourTopSecretPassword@localhost/b"))
        self.check("SEC-SECRET-URL", "block", ("ci/a.yml", "url: postgres://admin:admin@db.example-corp.com/b"),
                   ("ci/a.yml", "url: postgres://admin:admin@10.0.0.7/b"),
                   ("a/b.py", 'DB = "postgres://admin:admin@db.example-corp.com/x"  # owner @alice'), ("ci/a.yml", f"url: postgres://app:{RANDOM}@localhost/b"))

    # -- SQL -----------------------------------------------------------------------------------
    def test_dollar_names_are_bound_where_the_language_has_no_such_interpolation(self):
        sql = '"SELECT id FROM t WHERE name = $name"'
        self.check("SEC-SQLI", "none", ("a/R.cs", f"cmd.CommandText = {sql};"), ("a/r.go", f"rows := db.Query({sql}, n)"))
        self.check("SEC-SQLI", "high", ("a/R.cs", 'cmd.CommandText = $"SELECT id FROM {table} WHERE name = $name";'))
        self.check("SEC-SQLI", "block", ("a/R.cs", 'cmd.CommandText = $"SELECT id FROM t WHERE id = {id} AND name = $name";'),
                   ("a/R.cs", 'cmd.CommandText = $"INSERT INTO t (a, b) VALUES ($a, {req.Name})";'),
                   ("a/R.cs", 'cmd.CommandText = $"SELECT id FROM t WHERE a = $a AND id IN ($a, {b})";'),
                   ("a/r.php", f"$db->query({sql});"),
                   ("a/r.go", 'rows := db.Query("SELECT id FROM t WHERE name = \'" + name + "\'")'))

    def test_an_index_name_in_a_schema_statement(self):
        self.check("SEC-SQLI", "high", ("m/v1.py", 'op.execute(f"REINDEX INDEX CONCURRENTLY {index[0]}")'),
                   ("m/v1.py", 'op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")'))
        self.check("SEC-SQLI", "block", ("m/v1.py", 'op.execute(f"DROP TABLE {request.args[\'t\']}")'),
                   ("m/v1.py", 'db.execute(f"SELECT * FROM t WHERE name = \'{name}\'")'),
                   ("m/v1.py", 'db.execute(f"DROP TABLE {t}; DELETE FROM u WHERE id = {uid}")'))

    # -- chat text -----------------------------------------------------------------------------
    def test_what_people_write_too(self):
        ai, free, know, hope = "as an A" "I", "Feel fr" "ee to adjust", "Let me kn" "ow if you need more!", "I hope th" "is helps"
        self.check("AI-CHAT-LEAK", "none", ("a/b.py", f"# what counts {ai} chatbot request"))
        self.check("AI-CHAT-LEAK", "high", ("a/b.py", f"# {free} the limit for the CI."))
        self.check("AI-CHAT-LEAK", "block", ("a/b.py", f"# {ai}, I cannot run this."), ("a/b.py", f"# {ai} language model I cannot"),
                   ("a/b.py", f"# {ai} developed by a company, I cannot do this"), ("a/b.py", f"# {know} {hope}"),
                   ("a/b.py", "# Certai" "nly! Here is the new code"))


if __name__ == "__main__":
    unittest.main()
