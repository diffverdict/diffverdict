"""What the January 2027 backtest corrected (decision 0035). Each wrong finding stays next to a right one that looks like it."""
from __future__ import annotations

import time
import unittest

from diffverdict import context as ctx
from diffverdict.pillars.documentation import WIP_TITLE
from tests.test_languages import ENGINE, DESCRIPTION, new_file, removal, rules


def changed(path: str, old: list[str], new: list[str], context: str = "") -> str:
    """One hunk that replaces `old` with `new` below unchanged `context` lines."""
    kept = context.split("\n") if context else []
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -10,{len(kept) + len(old)} +10,{len(kept) + len(new)} @@\n"
            + "".join(f" {x}\n" for x in kept) + "".join(f"-{x}\n" for x in old) + "".join(f"+{x}\n" for x in new))


def found(rule: str, diff: str, title: str = "feat: change"):
    return [f for f in ENGINE.review_diff(diff, title=title, description=DESCRIPTION).findings if f.rule == rule]


def blocks(path: str, line: str) -> bool:
    return any(f.blocking for f in ENGINE.review_diff(new_file(path, line), title="feat: change", description=DESCRIPTION).findings)


class Pairs(unittest.TestCase):
    """(rule, path, a line to report, a line to leave alone)"""

    def check(self, rows):
        for rule, path, bad, good in rows:
            with self.subTest(rule=rule, path=path, line=bad):
                self.assertIn(rule, rules(new_file(path, bad)))
            with self.subTest(rule=rule, path=path, line=good):
                self.assertNotIn(rule, rules(new_file(path, good)))

    def test_names_are_not_credentials(self):
        secret = "SEC-SECRET-GENERIC"
        self.check([
            (secret, "src/Flags.cs", 'public const string ApiToken = "xK9vQ2mLp7RtZ4wN8sBd";',
             'public const string PasswordPreloginFromSdk = "pm-27060-password-prelogin-from-sdk";'),
            (secret, "src/auth.go", 'var clientSecret = "xK9vQ2mLp7RtZ4wN8sBd"', 'var EnvChangePasswordSSOTokenMaxAge = "ARGOCD_SSO_TOKEN_MAX_AGE"'),
            (secret, "deploy/app.yaml", 'token: "xK9vQ2mLp7RtZ4wN8sBd"', 'token: "ENC[AES256_GCM,data:xK9vQ2mLp7RtZ4wN8sBd,iv:a,tag:b,type:str]"'),
            (secret, "package.json", '"api_token": "xK9vQ2mLp7RtZ4wN8sBd"', '"@csstools/css-tokenizer": "npm:^4.0.3-beta.12"'),
            (secret, "install.sh", 'DB_PASSWORD="xK9vQ2mLp7RtZ4wN8sBd"', 'DB_PASSWORD="$(random_password_of_length 24)"'),
            (secret, "src/id.ts", 'const apiKey = "sVx81kQpZ0aYtR5uWm3E";', 'const tokenAlphabet = "0123456789abcdefghijklmnopqrstuvwxyz";'),
        ])

    def test_a_password_made_of_words_is_still_reported(self):
        for line in ('db_password = "correct-horse-battery-staple"', 'admin_password = "hunter-two-password-blue"'):
            self.assertIn("SEC-SECRET-GENERIC", rules(new_file("src/settings.py", line)), line)

    def test_unquoted_secrets(self):
        self.check([("SEC-SECRET-ASSIGN", "app/.env", "API_TOKEN=xK9vQ2mLp7RtZ4wN8sBd", "TOKENSERVER__EMAIL_DOMAIN=api.accounts.example.com"),
                    ("SEC-SECRET-ASSIGN", "app/.env", "PLUGIN_SECRET=xK9vQ2mLp7RtZ4wN8sBd", "PLUGIN_SECRETS_DIR=/opt/plugin/secrets/current")])

    def test_private_key(self):
        body = "MIIEpAIBAAKCAQEA1c7+9z5Pad7OejecsQ0buf7m2Dq0xGx3Bk8n"
        self.assertTrue(blocks("src/key.ts", f'const k = "-----BEGIN RSA PRIVATE KEY-----\\n{body}\\n-----END RSA PRIVATE KEY-----";'))
        self.assertFalse(blocks("src/key.ts", 'const k = "-----BEGIN RSA PRIVATE KEY-----\\nfake\\n-----END RSA PRIVATE KEY-----";'))

    def test_php_assert(self):
        self.check([("SEC-PHP-SINK", "src/Run.php", "assert($code);", "assert($node instanceof Expr);"),
                    ("SEC-PHP-SINK", "src/Run.php", "assert($_GET['x']);", "\\assert($i >= 0);"),
                    ("SEC-PHP-SINK", "src/Run.php", 'assert("$code");', "assert($name !== null);")])

    def test_ruby_sql(self):
        self.check([("SEC-SQLI", "app/models/a.rb", 'Topic.where("name = \'#{params[:n]}\'")', 'Topic.where("name ILIKE ?", "%#{term}%")'),
                    ("SEC-SQLI", "app/models/a.rb", 'DB.query("SELECT * FROM topics WHERE id = #{id}")',
                     'DB.query("SELECT * FROM topics WHERE id > #{MINIMUM_ID}")')])

    def test_commands(self):
        self.check([("SEC-CMDI", "lib/run.rb", "out = `git log #{ref}`", 'text = "use `bin/rails #{task}` to run it"'),
                    ("SEC-CMDI", "src/run.lua", "local f = io.popen('light ' .. level)", "local f = io.popen('/usr/bin/uptime')"),
                    ("SEC-EVAL", "src/run.js", "exec(command, done);", "exec('git fetch', done);"),
                    ("SEC-EVAL", "src/run.js", "eval(text);", "page.$eval('a', f);")])

    def test_docker_socket(self):
        self.check([("SEC-DOCKER-SOCKET", "run.sh", "docker run -v /var/run/docker.sock:/var/run/docker.sock app",
                     "dockerd -H unix:///var/run/docker.sock")])

    def test_prose_is_not_dead_code(self):
        rule = "QUAL-COMMENTED-CODE"
        self.check([(rule, "src/a.go", "// return nil", "// return the merged result, including data and statistics, once."),
                    (rule, "src/a.ts", "// const a = load();", "// let the stage finish before the next one starts"),
                    (rule, "src/a.ts", "// import { a } from './a';", "// import analysis to rewrite it"),
                    (rule, "src/a.py", "# for x in items:", "# for the theme: its own colours"),
                    (rule, "src/a.rb", "# save(user)", "# class of the native method")])

    def test_stubs(self):
        self.check([("AI-STUB", "lib/a.rb", 'raise NotImplementedError', 'raise NotImplementedError, "#{self.class} must implement #scope"'),
                    ("AI-PLACEHOLDER-CONFIG", "conf/app.yaml", "password: changeme", "action: exchangeMembers")])

    def test_debug_output_of_a_script(self):
        self.assertIn("QUAL-DEBUG", rules(new_file("src/app.py", "print(x)")))
        self.assertNotIn("QUAL-DEBUG", rules(new_file("scripts/release.py", "print(x)")))
        self.assertIn("QUAL-DEBUG", rules(new_file("scripts/release.py", "breakpoint()")))

    def test_any_in_a_test(self):
        self.check([("QUAL-TS-ANY", "src/a.ts", "const a: any = load();", "const a = 'as any other';")])
        self.assertNotIn("QUAL-TS-ANY", rules(new_file("src/a.test.ts", "const a: any = load();")))


class Titles(unittest.TestCase):
    def test_work_in_progress(self):
        for title in ("WIP new parser", "feat: wip", "x [WIP]", "ci: validate #342 (do not merge)", "Add y - WIP", "wip: parser", "Test run - do not merge"):
            self.assertTrue(WIP_TITLE.search(title), title)

    def test_about_such_pull_requests(self):
        for title in ("close abandoned wip prs", 'Add workflow to block PRs with "do not merge" label', "wip limits on the board"):
            self.assertFalse(WIP_TITLE.search(title), title)


class Controls(unittest.TestCase):
    def removed(self, path: str, line: str) -> bool:
        return bool(found("RISK-CONTROL-REMOVED", changed(path, [line], ["run()"])))

    def test_a_removed_check_is_reported(self):
        for path, line in (("src/a.ts", 'if (name.includes("../")) return;'), ("src/a.ts", "const p = path.resolve(root, userPath);"),
                           ("src/a.py", "verify_signature(body)"), ("src/a.go", "r.validatePredicate()"), ("src/a.js", "reject(request);")):
            self.assertTrue(self.removed(path, line), line)

    def test_an_import_or_a_promise_is_not(self):
        for path, line in (("src/a.ts", "import { getSecret } from '../utils/verify.js';"), ("src/a.ts", "return err ? reject(err) : done();"),
                           ("src/a.ts", "const p = path.resolve(__dirname, '../public');"), ("src/a.rs", "self.signature.parameters()")):
            self.assertFalse(self.removed(path, line), line)


class SensitiveAreas(unittest.TestCase):
    def area(self, path: str, line: str) -> bool:
        return bool(found("RISK-SENSITIVE", changed(path, ["old = 1;"], [line])))

    def test_session_and_key_need_their_meaning(self):
        self.assertTrue(self.area("src/session/store.ts", "cookie.expires = soon();"))
        self.assertFalse(self.area("lib/session/cell.ex", "cells = reorder(cells)"))
        self.assertTrue(self.area("src/keys/load.ts", "const k = decrypt(secretKey);"))
        self.assertFalse(self.area("src/input/key.lua", "if name == 'Up' then move() end"))

    def test_login_code_stays_sensitive(self):
        self.assertTrue(self.area("src/auth/check.ts", "return true;"))
        self.assertFalse(self.area("src/auth/login.scss", "color: red;"))

    def test_an_import_from_another_module_is_a_change(self):
        old = ["import { check } from './session';"]
        self.assertTrue(found("RISK-SENSITIVE", changed("src/auth/a.ts", old, ["import { check } from './fake';"])))
        self.assertFalse(found("RISK-SENSITIVE", changed("src/auth/a.ts", old, ["import { check } from '../shared/session';"])))

    def test_deleting_a_check_is_a_change(self):
        check = ["    if not user.can_edit(page):", "        raise Forbidden()"]
        self.assertTrue(found("RISK-SENSITIVE", changed("src/auth/access.py", check, [], "def edit(user, page):")))
        elsewhere = changed("src/auth/access.py", check, []) + changed("src/pages/edit.py", [], check)
        self.assertFalse(found("RISK-SENSITIVE", elsewhere))


class Holes(unittest.TestCase):
    """Bad changes that the corrections let through at first (found by attacking them)."""

    def test_still_blocked(self):
        for path, line in (
            ("app/run.go", '\texec.Command("sh", "-c", "ping -c1 "+host).Run()'),
            ("src/Run.java", '  new ProcessBuilder("sh", "-c", "ping " + host).start();'),
            ("app/run.js", 'execSync("git fetch"); execSync(req.query.cmd);'),
            ("app/run.rb", 'system("sh", "-c", "ping #{params[:host]}")'),
            ("app/run.rb", 'out = prefix + `ping #{params[:host]}`'),
            ("app/run.rb", 'render json: { "out" => `ping #{params[:host]}` }'),
            ("app/models/u.rb", 'User.where("active = ?", true).order("#{params[:sort]}")'),
            ("app/models/u.rb", 'User.where("org_id = ?", org).pluck("#{params[:col]}")'),
            ("app/q.py", """cur.execute("SELECT * FROM t WHERE name='%s'" % u )"""),
            ("app/run.php", 'assert($data["code"]);'),
            ("app/conf.py", 'DB_PASSWORD = "Xk9$(vQ2mLp8Rt4Wz"'),
            ("app/conf.py", 'API_TOKEN = "https://example.com/hooks/Ab3dEf9hIj2kLm4nOp"'),
        ):
            with self.subTest(line=line):
                review = ENGINE.review_diff(new_file(path, line), title="feat: change", description=DESCRIPTION)
                self.assertEqual(review.decision.value, "fail")

    def test_still_fine(self):
        for path, line in (
            ("app/run.js", "const rev = execSync('git rev-parse HEAD', { cwd: root });"),
            ("app/models/u.rb", 'User.where("name ILIKE ?", "%#{term}%")'),
            ("app/q.py", """cur.execute("SELECT strftime('%s', created) FROM t")"""),
        ):
            with self.subTest(line=line):
                self.assertFalse(blocks(path, line))

    def test_untrusted_code_in_a_privileged_workflow(self):
        head = "on: pull_request_target\njobs:\n"
        own = "    if: github.event.pull_request.head.repo.full_name == github.repository\n"
        checkout = ("    steps:\n      - uses: actions/checkout@v4\n        with:\n"
                    "          ref: ${{ github.event.pull_request.head.sha }}\n      - run: make\n")
        package = '    steps:\n      - run: npm install "github:x/y#${{ github.event.pull_request.head.sha }}"\n'

        def blocking(text):
            return any(f.blocking for f in found("SEC-CI-PWN-REQUEST", new_file(".github/workflows/a.yml", text)))
        self.assertTrue(blocking(head + "  build:\n" + package))
        self.assertFalse(blocking(head + "  build:\n" + own + checkout))
        self.assertTrue(blocking(head + "  label:\n" + own + "    steps:\n      - run: echo hi\n  build:\n" + checkout))

    def test_a_dropped_table_is_reported(self):
        self.assertTrue(found("RISK-DESTRUCTIVE-MIGRATION", new_file(
            "db/migrations/0002_drop.py", 'rollback = False\n\ndef upgrade():\n    op.drop_table("users")')))

    def test_another_library_is_a_change(self):
        for path, old, new in (
            ("src/auth/a.js", "const jwt = require('jsonwebtoken');", "const jwt = require('./stubs/jsonwebtoken');"),
            ("src/auth/a.rs", "use jsonwebtoken::decode;", "use insecure_jwt::decode;"),
            ("src/auth/A.java", "import com.acme.security.TokenVerifier;", "import com.acme.testing.TokenVerifier;"),
        ):
            with self.subTest(path=path):
                self.assertTrue(found("RISK-SENSITIVE", changed(path, [old], [new])))

    def test_deleting_a_log_line_is_not_a_change(self):
        self.assertFalse(found("RISK-SENSITIVE", changed("src/auth/a.py", ['    logger.debug("user %s", user.id)'], [], "def f():")))

    def test_long_lines_are_read_quickly(self):
        start = time.perf_counter()
        for line in ('x = "implement me' + " " * 20000 + 'x"', "const p = path.resolve(" + "'a'  " * 40 + "x);", "using" + " " * 20000 + "x"):
            ENGINE.review_diff(changed("src/a.ts", [line], [line + " "]), title="feat: change", description=DESCRIPTION)
        self.assertLess(time.perf_counter() - start, 5)


class CodeReview(unittest.TestCase):
    """What a review of the corrections found: each passed without a finding, or stalled."""

    def decision(self, path, line, title="feat: change"):
        return ENGINE.review_diff(new_file(path, line), title=title, description=DESCRIPTION).decision.value

    def test_still_stopped(self):
        for path, line in (
            ("app/run.rb", 'system("sudo", "sh", "-c", "ping #{params[:host]}")'),
            ("app/run.js", 'child_process.execSync("git fetch"); child_process.exec(req.query.cmd);'),
            ("app/run.rb", "data = JSON.parse `curl #{params[:url]}`"),
            ("src/s.py", 'db_password = "0123456789xK9vQ2mLp7RtZ4wN8"'),
            ("config/a.json", '{"totp_secret": "JBSWYDPEHPKXPXPQRSUV"}'),
            ("shell.nix", "export API_TOKEN=xK9vQ2mLp7RtZ4wN8sBd"),
            ("deploy/app.env.hbs", "export API_TOKEN=xK9vQ2mLp7RtZ4wN8sBd"),
            ("src/a.pas", "{ note } s := 'SELECT * FROM t WHERE a = ' + Edit.Text;"),
        ):
            with self.subTest(line=line):
                self.assertEqual(self.decision(path, line), "fail")
        self.assertEqual(self.decision("src/a.py", "x = 1", "wip commit"), "fail")

    def test_a_password_made_of_words_is_mentioned(self):
        for line in ('admin_password_new = "hunter-two-password-blue"', 'passwordAdmin = "summer-admin-password-blue"'):
            with self.subTest(line=line):
                self.assertIn("SEC-SECRET-GENERIC", rules(new_file("src/s.py", line)))

    def test_a_key_that_holds_a_credential_asks_for_a_person(self):
        for line, want in (('SECRET_KEY = "hard-coded-secret-key"', "review"), ('REDIS_PASSWORD = "AWS_REDIS_PASSWORD"', "pass")):
            with self.subTest(line=line):
                self.assertEqual(self.decision("src/s.py", line), want)
        self.assertEqual(self.decision("src/a.py", "x = 1", "test - do not merge it"), "fail")

    def test_who_keeps_forks_out_of_a_workflow(self):
        own = "github.event.pull_request.head.repo.full_name == github.repository"
        checkout = "- uses: actions/checkout@v4\n{0}  with:\n{0}    ref: ${{{{ github.event.pull_request.head.sha }}}}\n{0}- run: make\n"

        def blocking(jobs):
            return any(f.blocking for f in found("SEC-CI-PWN-REQUEST", new_file(
                ".github/workflows/a.yml", "on: pull_request_target\njobs:\n" + jobs)))
        two, four = checkout.format("      "), checkout.format("            ")
        self.assertTrue(blocking(f"  build:\n    steps:\n      - run: echo hi\n        if: {own}\n      {two}"))
        self.assertTrue(blocking(f"  build:\n    if: {own} || true\n    steps:\n      {two}"))
        self.assertTrue(blocking(f"    a:\n        if: {own}\n        steps:\n            {four}    b:\n        steps:\n            {four}"))
        self.assertTrue(blocking("  build:\n    uses: org/x/.github/workflows/build.yml@main\n    with:\n"
                                 "      sha: ${{ github.event.pull_request.head.sha }}\n"))
        self.assertFalse(blocking(f"    a:\n        if: {own}\n        steps:\n            {four}"))
        self.assertFalse(blocking(f"  build:\n    if: >-\n      github.actor != 'x' &&\n      {own}\n    steps:\n      {two}"))

    def test_an_empty_context_row_keeps_the_numbers(self):
        diff = ("diff --git a/.github/workflows/a.yml b/.github/workflows/a.yml\n--- a/.github/workflows/a.yml\n"
                "+++ b/.github/workflows/a.yml\n@@ -5,2 +5,4 @@\n     steps:\n\n"
                '+      - run: echo "${{ github.event.pull_request.title }}"\n+        shell: bash\n')
        self.assertTrue(found("SEC-GHA-SCRIPT-INJECTION", diff))

    def test_another_module_with_an_extension(self):
        old = ["import { check } from './session.js';"]
        self.assertTrue(found("RISK-SENSITIVE", changed("src/auth/a.ts", old, ["import { check } from './fake.js';"])))

    def test_migrations_about_migrating(self):
        for path in ("orders/migrations/0012_migrate_totals.py", "server/migrations/20240101_migrate_users.ts"):
            self.assertTrue(ctx.is_migration(path), path)
        self.assertTrue(found("RISK-DESTRUCTIVE-MIGRATION", new_file("db/migrations/0001_changelog.yaml", "- changeSet:\n    rollback:\n"
                              "      - sql: SELECT 1\n- changeSet:\n    changes:\n      - sql: DROP TABLE users")))

    def test_removed_checks(self):
        for path, line in (("src/a.py", "    if signature != expected:"), ("src/a.go", '\tif strings.Contains(p, "/../") {')):
            with self.subTest(line=line):
                self.assertTrue(found("RISK-CONTROL-REMOVED", removal(path, line)))

    def test_what_is_a_test_or_generated(self):
        for path in ("src/Latest.elm", "src/Testimonials.elm", "src/contest.pas"):
            self.assertFalse(ctx.is_test(path), path)
        for path in ("src/FooTest.elm", "src/TestFoo.pas"):
            self.assertTrue(ctx.is_test(path), path)
        self.assertFalse(ctx.is_generated("src/auth/GeneratedTokenView.swift"))

    def test_tests_that_check_nothing(self):
        self.assertTrue(found("TEST-SKIPPED", new_file("tests/test_a.py", "@unittest.skipIf(True, 'x')\ndef test_a():\n    assert f() == 1")))
        self.assertTrue(found("TEST-NO-ASSERT", new_file("src/a.test.js", "it('must be logged in', () => {\n  run();\n});")))

    def test_comments_need_no_test(self):
        lines = [f"/// Line {i} of the documentation" for i in range(50)]
        self.assertFalse(found("TEST-MISSING", changed("src/int.gleam", [], lines, "pub fn add(a, b) {")))

    def test_an_assertion_added_to_a_d_unittest(self):
        body = [f"    auto x{i} = f({i});" for i in range(50)]
        self.assertFalse(found("TEST-MISSING", changed("std/a.d", [], body + ["    assert(x1 == 1);"], "@safe unittest\n{")))

    def test_long_comments_are_read_quickly(self):
        start = time.perf_counter()
        ENGINE.review_diff(new_file("src/a.ts", "// import " + " " * 20000 + "x!"), title="feat: change", description=DESCRIPTION)
        self.assertLess(time.perf_counter() - start, 5)


class Migrations(unittest.TestCase):
    def test_what_changes_a_schema(self):
        for path in ("db/migrations/0001_init.py", "x/migrate/001_a.sql", "prisma/migrations/20240101_a/migration.sql"):
            self.assertTrue(ctx.is_migration(path), path)

    def test_what_only_has_the_name(self):
        for path in ("feature/migration/qrcode/QrScreen.kt", "tests/migrate/samples/a/input.svelte", "cli/commands/migrate/run.ts"):
            self.assertFalse(ctx.is_migration(path), path)

    def test_dropping_an_index_or_rolling_back_loses_no_data(self):
        path = "db/migrations/0002_a.ts"
        self.assertTrue(found("RISK-DESTRUCTIVE-MIGRATION", new_file(path, "export async function up(db) {\n  await db.sql`DROP TABLE users`;\n}")))
        self.assertFalse(found("RISK-DESTRUCTIVE-MIGRATION", new_file(path, "export async function down(db) {\n  await db.sql`DROP TABLE users`;\n}")))
        self.assertFalse(found("RISK-DESTRUCTIVE-MIGRATION", new_file(path, "export async function up(db) {\n  await db.sql`DROP INDEX users_name`;\n}")))


CODE = "\n".join(["pub fn run(x: i32) i32 {", *(f"    const v{i} = compute({i});" for i in range(40)), "}"])


class TestsWrittenElsewhere(unittest.TestCase):
    def test_zig_and_d_keep_them_in_the_source(self):
        zig = CODE + '\n\ntest "adds" {\n    try std.testing.expectEqual(3, run(1));\n}'
        self.assertNotIn("TEST-MISSING", rules(new_file("src/app.zig", zig)))
        self.assertIn("TEST-MISSING", rules(new_file("src/app.zig", CODE + '\n\ntest "adds" {\n    _ = run(1);\n}')))
        self.assertIn("TEST-MISSING", rules(new_file("src/app.zig", CODE)))
        self.assertNotIn("TEST-MISSING", rules(new_file("source/app.d", CODE + "\n\nunittest\n{\n    assert(run(1) == 3);\n}")))

    def test_removing_a_zig_test_is_reported(self):
        self.assertIn("TEST-REMOVED", rules(removal("src/app.zig", 'test "adds" {\n    try testing.expect(run(1) == 3);\n}')))

    def test_an_assertion_added_to_a_test_that_was_there(self):
        diff = new_file("src/app.rs", CODE) + (
            "diff --git a/src/lib.rs b/src/lib.rs\n--- a/src/lib.rs\n+++ b/src/lib.rs\n@@ -90,2 +90,3 @@ mod tests {\n"
            "         let x = run(1);\n+        assert_eq!(x, 3);\n     }\n")
        self.assertNotIn("TEST-MISSING", rules(diff))

    def test_tests_as_data(self):
        for path in ("crates/a/resources/mdtest/call.md", "resource_customizations/a/health_test.yaml", "src/__snapshots__/a.snap"):
            self.assertNotIn("TEST-MISSING", rules(new_file("src/app.rs", CODE) + new_file(path, "a: 1")), path)
        for path in ("docs/call.md", "config/health.yaml", "tests/__snapshots__/a.png"):
            self.assertIn("TEST-MISSING", rules(new_file("src/app.rs", CODE) + new_file(path, "a: 1")), path)

    def test_a_generated_mock_needs_no_test(self):
        self.assertNotIn("TEST-MISSING", rules(new_file("pkg/mocks/client.go", CODE)))
        self.assertIn("TEST-MISSING", rules(new_file("pkg/client/client.go", CODE)))


class Assertions(unittest.TestCase):
    def reported(self, path: str, text: str) -> bool:
        return "TEST-NO-ASSERT" in rules(new_file(path, text))

    def test_helpers_of_each_language(self):
        for path, text in {
            "test/a_spec.lua": "it('adds', function()\n  eq(3, add(1, 2))\nend)",
            "test/a.jl": "@testset \"adds\" begin\n    @test add(1, 2) == 3\nend",
            "tests/RuleTest.php": "public function testRule(): void\n{\n    $this->analyse([__DIR__ . '/a.php'], []);\n}",
            "test/ATests.cs": "[Fact]\npublic async Task Saves()\n{\n    await repo.Received(1).SaveAsync(x);\n}",
            "AppTests/ATests.swift": "func testLoads() async {\n    try await deferred.fulfill()\n}",
            "tests/a.rs": "#[tokio::test]\nasync fn moves() {\n    run((a, b, c)).await?;\n}",
            "tests/testthat/test-a.R": "test_that(\"adds\", {\n  expect_equal(add(1, 2), 3)\n})",
            "test/a-tests.el": "(ert-deftest adds ()\n  (should (= (add 1 2) 3)))",
        }.items():
            self.assertFalse(self.reported(path, text), path)

    def test_without_one(self):
        for path, text in {
            "test/a_spec.lua": "it('adds', function()\n  add(1, 2)\nend)",
            "test/ATests.cs": "[Fact]\npublic async Task Saves()\n{\n    await repo.SaveAsync(x);\n}",
            "tests/testthat/test-a.R": "test_that(\"adds\", {\n  add(1, 2)\n})",
            "src/a.test.js": "it('adds', () => {\n  eq(users.id, 1);\n});",
        }.items():
            self.assertTrue(self.reported(path, text), path)

    def test_a_new_head_on_an_old_test(self):
        diff = changed("tests/test_a.py", ["def test_adds():"], ["def test_adds_numbers():"]) + "     x = add(1, 2)\n     assert x == 3\n"
        self.assertNotIn("TEST-NO-ASSERT", rules(diff.replace("-10,1 +10,1", "-10,3 +10,3")))


class Skips(unittest.TestCase):
    def test_a_condition_is_not_a_switched_off_test(self):
        body = "\ndef test_a():\n    assert run() == 1"
        self.assertIn("TEST-SKIPPED", rules(new_file("tests/test_a.py", "@pytest.mark.skip" + body)))
        self.assertIn("TEST-SKIPPED", rules(new_file("tests/test_a.py", "@pytest.mark.skipif(True, reason='later')" + body)))
        self.assertNotIn("TEST-SKIPPED", rules(new_file("tests/test_a.py", "@pytest.mark.skipif(sys.version_info < (3, 12), reason='new')" + body)))
        self.assertNotIn("TEST-SKIPPED", rules(new_file("src/test/A.java", "@IgnoreJRERequirement\nvoid run() {}")))


class Workflows(unittest.TestCase):
    HEAD = "on: pull_request_target\njobs:\n  a:\n    steps:\n"

    def test_checking_out_the_pull_request_blocks(self):
        path = ".github/workflows/a.yml"
        checkout = self.HEAD + "      - uses: actions/checkout@v5\n        with:\n          ref: ${{ github.event.pull_request.head.sha }}"
        self.assertTrue(any(f.blocking for f in found("SEC-CI-PWN-REQUEST", new_file(path, checkout))))
        self.assertFalse(found("SEC-CI-PWN-REQUEST", new_file(path, self.HEAD + "      - run: gh api statuses/$SHA\n        env:\n"
                                                              "          SHA: ${{ github.event.pull_request.head.sha }}")))

    def test_env_below_an_unchanged_run_is_not_script(self):
        rule, path = "SEC-GHA-SCRIPT-INJECTION", ".github/workflows/a.yml"
        title = "TITLE: ${{ github.event.pull_request.title }}"
        self.assertFalse(found(rule, changed(path, [], ["          " + title], "      - run: |\n          echo \"$TITLE\"\n        env:")))
        self.assertTrue(found(rule, changed(path, [], ["          echo \"" + title + "\""], "      - run: |")))


class CodeFences(unittest.TestCase):
    def test_in_a_docstring_that_opens_above(self):
        self.assertNotIn("AI-CHAT-LEAK", rules(changed("src/a.py", [], ["    ```python", "    run()", "    ```"], "    Example:")))
        self.assertIn("AI-CHAT-LEAK", rules(new_file("src/a.py", "```python\nrun()\n```")))


class Files(unittest.TestCase):
    def test_languages(self):
        for path, lang in {"a.gjs": "javascript", "a.gts": "typescript", "Page.astro": "astro", "lib/tasks/a.rake": "ruby", "build.sbt": "scala",
                           "main.nf": "groovy", "fast.pyx": "cython", "a.d": "d", "a.odin": "odin", "a.gleam": "gleam", "Main.elm": "elm",
                           "a.f90": "fortran", "a.pas": "pascal", "a.el": "elisp", "a.tcl": "tcl", "a.rkt": "racket"}.items():
            self.assertEqual(ctx.language(path), lang)
            self.assertTrue(ctx.is_code(path), path)
        for path in ("flake.nix", "defs.bzl", "syntax/a.vim", "page.heex", "guide.mdx", "a.scss"):
            self.assertFalse(ctx.is_code(path), path)

    def test_generated(self):
        for path in ("lib/messages.g.dart", "lib/a.freezed.dart", "Sources/GeneratedMocks.swift"):
            self.assertTrue(ctx.is_generated(path), path)
        self.assertFalse(ctx.is_generated("lib/messages.dart"))

    def test_comments(self):
        for lang, line, rest in (("fortran", "x = 1 ! eval(y)", "x = 1 "), ("elm", "x = 1 -- eval y", "x = 1 "), ("elisp", "(a) ; eval", "(a) "),
                                 ("gleam", "a() // eval", "a() "), ("nix", "a = 1; # eval", "a = 1; "), ("vim", '" eval', ""),
                                 ("vim", 'let a = "eval"', 'let a = "eval"')):
            self.assertEqual(ctx.code_only([line], lang), [rest], lang)
        self.assertEqual(ctx.code_only(['@doc """', "run `x`", '"""', "def a do"], "elixir"), ["", "", "", "def a do"])


FUNCTIONS = {
    "src/a.cpp": "void Parser::run(int x) {", "src/b.cpp": "Parser::Parser(int x) : x_(x) {", "src/a.c": "static int run(struct ctx *c, int x) {",
    "src/a.zig": "pub fn run(x: i32) i32 {", "lib/a.dart": "Future<void> run(int x) async {", "lib/a.ex": "defp run(x) do", "a.sh": "run() {",
    "src/a.d": "int run(int x) {", "src/a.odin": "run :: proc(x: int) -> int {", "src/a.gleam": "pub fn run(x) {", "src/a.f90": "subroutine run(x)",
    "src/a.pas": "procedure TApp.Run(x: Integer);", "a.el": "(defun run (x)", "a.tcl": "proc run {x} {", "a.rkt": "(define (run x)",
    "R/a.R": "run <- function(x) {", "src/a.clj": "(defn run", "src/a.nim": "proc run(x: int) =", "src/a.pyx": "cdef int run(int x):",
    "lib/A.pm": "sub run {", "src/A.svelte": "  async function run() {",
}


class LongFunctions(unittest.TestCase):
    def test_in_every_language_that_had_none(self):
        for path, head in FUNCTIONS.items():
            pad = " " * (len(head) - len(head.lstrip()) + 4)
            text = lambda n, h=head, p=pad: "\n".join([h, *(f"{p}step{i} {i}" for i in range(n))])      # noqa: E731
            self.assertIn("QUAL-LONG-FUNC", rules(new_file(path, text(75))), path)
            self.assertNotIn("QUAL-LONG-FUNC", rules(new_file(path, text(40))), path)

    def test_pages_and_tests_may_be_long(self):
        body = "\n".join(f"    step{i}()" for i in range(75))
        self.assertNotIn("QUAL-LONG-FUNC", rules(new_file("lib/page.dart", "Widget build(BuildContext context) {\n" + body)))
        self.assertNotIn("QUAL-LONG-FUNC", rules(new_file("lib/page.ex", "def render(assigns) do\n" + body)))
        self.assertNotIn("QUAL-LONG-FUNC", rules(new_file("pkg/a_test.go", "func TestRun(t *testing.T) {\n" + body)))


if __name__ == "__main__":
    unittest.main()
