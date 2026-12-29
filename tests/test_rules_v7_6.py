"""v7.6 fixes outside the language packs: comment masking per hunk, and SQL templates that bind their values."""
import time
import unittest

from diffverdict import context as ctx
from diffverdict.diff_parser import parse_diff
from tests.test_rules_v6 import added, rules


def edit(path, body, start=20):
    lines = body.splitlines()
    old, new = (sum(l[:1] != s for l in lines) for s in "+-")
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -{start},{old} +{start},{new} @@\n{body}"


class BacktickCommands(unittest.TestCase):
    def test_backticks_run_a_command_only_where_the_language_has_them(self):
        self.assertIn("SEC-CMDI", rules(added("lib/a.rb", "def run(c)", "  `ls #{c}`", "end"))[0])
        for path, line in (("app/a.py", 'link = f"[`{rule}`]({URL}#{rule.lower()})"'), ("src/a.ts", "const id = `#{name}`;"),
                           ("a.go", "var t = `<a href=\"#{id}\">`")):
            self.assertNotIn("SEC-CMDI", rules(added(path, line))[0], path)

    def test_a_real_command_on_the_same_line_is_still_found(self):
        self.assertIn("SEC-CMDI", rules(added("app/a.py", 'os.system(f"echo `x` #{cmd}")'))[0])
        self.assertIn("SEC-CMDI", rules(added("app/b.py", 'x = f"`{a}` #{b}"; os.system(cmd)'))[0])


class FalseAlarmsOfTheFirstHour(unittest.TestCase):
    """Found by running DiffVerdict on ky, sqlite-utils and pflag as a new user would."""

    def test_a_fence_in_a_comment_that_opens_above_the_hunk(self):
        body = "+\tExample:\n+\t```\n+\tky.get(url);\n+\t```\n \t*/\n \tretry?: number;\n"
        self.assertNotIn("AI-CHAT-LEAK", rules(edit("src/a.ts", body))[0])
        for end in (" const x = 1;\n", " const glob = '**/*';\n", " */ const s = `a`;\n"):       # no proof of a comment
            self.assertIn("AI-CHAT-LEAK", rules(edit("src/a.ts", "+```\n+run();\n" + end))[0], end)

    def test_an_oauth_token_type_is_no_credential(self):
        line = "export const REFRESH_TOKEN = '{}';"
        self.assertNotIn("SEC-SECRET-GENERIC", rules(added("a.ts", line.format("urn:ietf:params:oauth:token-type:refresh_token")))[0])
        self.assertIn("SEC-SECRET-GENERIC", rules(added("a.ts", line.format("9fK2xQ7LmZp4Rt8VbN3sWc6Y")))[0])

    def test_the_database_file_in_a_shell_command_is_not_sql(self):
        line = 'sqlite3 "$DB" "UPDATE jobs SET state={} WHERE id=1"'
        self.assertNotIn("SEC-SQLI", rules(added("run.sh", line.format("'done'")))[0])
        self.assertNotIn("SEC-SQLI", rules(added("run.sh", 'n=$(db "$DB" "SELECT count(*) FROM tasks" 2>/dev/null)'))[0])
        for value in ("'$STATE'", "$STATE", "'\"$STATE\"'", "\"$STATE\"", "'${STATE}'", "'$(clean \"$STATE\")'", "'`cat state`'"):
            self.assertIn("SEC-SQLI", rules(added("run.sh", line.format(value)))[0], value)

    def test_ava_assertions(self):
        self.assertNotIn("TEST-NO-ASSERT", rules(added("test/a.js", "test('adds', async t => {", "\tt.is(add(1, 2), 3);", "});"))[0])
        self.assertIn("TEST-NO-ASSERT", rules(added("test/a.js", "test('adds', async t => {", "\tadd(1, 2);", "});"))[0])

    def test_our_own_action_by_tag(self):
        wf = lambda uses: rules(added(".github/workflows/a.yml", "jobs:", "  a:", "    steps:", f"      - uses: {uses}"))[0]   # noqa: E731
        self.assertNotIn("SEC-GHA-UNPINNED", wf("diffverdict/action@v7"))
        self.assertIn("SEC-GHA-UNPINNED", wf("diffverdict-tools/action@v7"))


class CommentMasking(unittest.TestCase):
    def code(self, diff, side="+"):
        return ctx.changed_code(parse_diff(diff)[0], side)

    def test_a_new_comment_opener_does_not_silence_the_lines_after_it(self):
        d = edit("src/A.java", '+  /** Runs it.\n    * old text\n    */\n   void run(String c) {\n'
                               '+    Runtime.getRuntime().exec("sh " + c);\n   }\n')
        self.assertEqual(self.code(d), ["", '    Runtime.getRuntime().exec("sh " + c);'])
        self.assertIn("SEC-CMDI", rules(d)[0])

    def test_a_triple_quoted_argument_does_not_hide_the_code_around_it(self):
        d = edit("app/a.py", '+    os.system(request.args["c"])\n     cur.execute(\n         """\n         SELECT 1\n'
                             '         """)\n+    eval(x)\n')
        self.assertEqual(self.code(d), ['    os.system(request.args["c"])', "    eval(x)"])
        d = edit("app/a.py", '+QUERY = """\n+SELECT 1\n+"""\n+eval(x)\n')
        self.assertEqual(self.code(d)[-1], "eval(x)")

    def test_code_after_a_closed_comment_is_code(self):
        self.assertEqual(ctx.code_only(["/* ok */ run(x);", "/* a", " b */ go();", "/* a */ /* b */", " * doc", "x(); // y"], "javascript"),
                         [" run(x);", "", " go();", "", "", "x(); "])

    def test_an_ambiguous_quote_hides_nothing(self):
        d = edit("app/a.py", '+    eval(x)\n     """\n+    eval(y)\n')
        self.assertEqual(self.code(d), ["    eval(x)", "    eval(y)"])

    def test_comments_do_not_leak_into_the_next_hunk(self):
        d = edit("a.ts", "+/* open\n a();\n") + "@@ -80,1 +81,2 @@\n b();\n+c();\n"
        self.assertEqual(self.code(d)[1], "c();")

    def test_a_hunk_that_starts_inside_a_docstring(self):
        d = edit("a.py", ' of the thing.\n """\n+eval(x)\n def g():\n     """Doc."""\n')
        self.assertEqual(self.code(d), ["eval(x)"])

    def test_an_opened_docstring_still_hides_its_text(self):
        d = edit("a.py", ' def g():\n     """\n+    Never call eval(x) here.\n     """\n')
        self.assertEqual(self.code(d), [""])

    def test_removed_lines_are_read_on_their_own_side(self):
        d = edit("a.ts", "+/* now a comment\n-  check();\n+*/\n")
        self.assertEqual(self.code(d, "-"), ["  check();"])

    def test_a_diff_without_hunks_text(self):
        f = parse_diff(added("a.ts", "a(); // b", "/* c", "d */", "e();"))[0]
        f.hunks = []
        self.assertEqual(ctx.changed_code(f), ["a(); ", "", "", "e();"])


class BoundTemplates(unittest.TestCase):
    def sqli(self, line):
        return "SEC-SQLI" in rules(added("src/db.ts", line))[0]

    def test_tagged_templates_bind_their_values(self):
        for line in ("await prisma.$queryRaw`SELECT * FROM users WHERE id = ${id}`;",
                     "await prisma.$queryRaw<User[]>`SELECT * FROM users WHERE id = ${id}`;",
                     "const rows = await sql`select * from users where id = ${id}`;"):
            self.assertFalse(self.sqli(line), line)

    def test_everything_else_still_counts(self):
        for line in ("await prisma.$queryRawUnsafe(`SELECT * FROM users WHERE id = ${id}`);",
                     "await db.query(`SELECT * FROM users WHERE id = ${id}`);",
                     "await sql(`SELECT * FROM users WHERE id = ${id}`);",
                     "const a = sql`select 1`; db.query(`SELECT * FROM users WHERE id = ${id}`);"):
            self.assertTrue(self.sqli(line), line)
        self.assertTrue(self.sqli("await db.execute(sql`SELECT * FROM users ORDER BY ${sql.raw(req.query.sort)}`);"))


class TestSignals(unittest.TestCase):
    def go(self, *body, status="added"):
        return rules(added("pkg/load_test.go", "package pkg", *body, status=status))[0]

    def test_testify_require_is_an_assertion(self):
        self.assertNotIn("TEST-NO-ASSERT", self.go("func TestLoad(t *testing.T) {", "\trequire.NoError(t, Load())", "}"))
        self.assertIn("TEST-NO-ASSERT", self.go("func TestLoad(t *testing.T) {", "\tLoad()", "}"))

    def test_should_in_a_title_is_not_an_assertion(self):
        for title in ("should retry once", "retries once"):
            got, _ = rules(added("src/a.test.ts", f"it('{title}', async () => {{", "  await retry(load);", "});"))
            self.assertIn("TEST-NO-ASSERT", got, title)
        got, _ = rules(added("src/a.test.tsx", "it('should save', async () => {", "  save();",
                             "  await screen.findByText('Saved');", "});"))
        self.assertNotIn("TEST-NO-ASSERT", got)

    def test_go_skips(self):
        always = ("func TestA(t *testing.T) {", '\tt.Skipf("too long for %s", ci)', "\trequire.True(t, ok)", "}")
        self.assertIn("TEST-SKIPPED", self.go(*always))
        when = ("func TestA(t *testing.T) {", "\tif testing.Short() {", '\t\tt.Skip("slow")', "\t}",
                "\trequire.True(t, ok)", "}")
        self.assertFalse({"TEST-SKIPPED", "TEST-SKIP-CONDITION"} & self.go(*when))
        got = self.go(*when, status="modified")
        self.assertIn("TEST-SKIP-CONDITION", got)
        self.assertNotIn("TEST-SKIPPED", got)

    def test_a_skipped_csharp_test_is_reported_once(self):
        _, res = rules(added("tests/ATests.cs", "public class ATests {", '    [Fact(Skip = "flaky")]',
                             "    public void Works() { Assert.True(Run()); }", "}"))
        hits = [f.rule for p in res.pillars for f in p.findings if "SKIP" in f.rule]
        self.assertEqual(hits, ["TEST-SKIPPED"])

    def test_a_data_table_does_not_hang_the_skip_pattern(self):
        row = "[" + ", ".join(f"p({i})" for i in range(300)) + "];"
        start = time.perf_counter()
        for path in ("src/a.test.ts", "tests/ATests.cs"):
            self.assertNotIn("TEST-SKIPPED", rules(added(path, row))[0])
        self.assertLess(time.perf_counter() - start, 2)


class SqlOrProse(unittest.TestCase):
    def test_a_label_is_not_sql(self):
        for text, sql in (("Select a module from the sidebar", False), ("Select the file from your disk", False),
                          ("SELECT a FROM t WHERE x = ", True), ("select one from the_table where x = ", True)):
            got, _ = rules(added("app/a.py", f'st.info(f"{text} {{name}}")'))
            self.assertEqual("SEC-SQLI" in got, sql, text)


class LongHunks(unittest.TestCase):
    """The parser stops keeping raw hunk text after MAX_HUNK characters; the rules still read every line."""
    FILLER = [f"const value{i} = compute({i}, 'some text to fill the hunk');" for i in range(1300)]

    def test_rules_see_what_comes_after_the_cut(self):
        got, _ = rules(added("src/a.test.ts", *self.FILLER, "it.only('adds', () => { expect(1 + a).toBe(2); });"))
        self.assertIn("TEST-JS-ONLY", got)
        long = ["function big(a) {", *(f"  a.push({i});" for i in range(90)), "  return a;", "}"]
        self.assertIn("QUAL-LONG-FUNC", rules(added("src/a.js", *self.FILLER, *long))[0])


class EmptyCatch(unittest.TestCase):
    def test_reported_once(self):
        got, _ = rules(added("src/A.cs", "class A {", "    void Run() {", "        try { Go(); }",
                             "        catch (Exception) { }", "    }", "}"))
        self.assertIn("QUAL-CS-EMPTY-CATCH", got)
        self.assertNotIn("QUAL-BROAD-EXCEPT", got)


if __name__ == "__main__":
    unittest.main()
