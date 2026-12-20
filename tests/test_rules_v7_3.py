"""v7.3: test rewrites across languages and test frameworks. In the v7.2 git-holdout replay 21 clean
apache/kafka commits went PASS → REVIEW: Scala tests rewritten in Java with Kafka's `@ClusterTest`
(or JUnit 5's `@ParameterizedTest`), which the test-case counter did not count, so a straight rewrite
read as "tests deleted". Each change has the case it targets and a near-miss that keeps the old behaviour."""
import unittest

from diffverdict.pillars.testing import TEST_DEF
from tests.test_rules_v6 import added, changed, rules

SCALA = "core/src/test/scala/unit/kafka/server/ReplicaFetchTest.scala"
JAVA = "server/src/test/java/org/apache/kafka/server/ReplicaFetchTest.java"


def scala_tests(n):
    out = ["class ReplicaFetchTest {"]
    for i in range(n):
        out += ["  @Test", f"  def testFetch{i}(): Unit = {{", f"    assertEquals({i}, fetch({i}))",
                f"    assertTrue(ok({i}))", "  }"]
    return out + ["}"]


def java_tests(n, annotation="@ClusterTest", asserts=True):
    out = ["@ClusterTestDefaults(brokers = 2)", "public class ReplicaFetchTest {"]
    for i in range(n):
        out += [f"    {annotation}", f"    public void testFetch{i}(ClusterInstance cluster) {{"]
        if asserts:
            out += [f"        assertEquals({i}, fetch(cluster, {i}));", f"        assertTrue(ok({i}));"]
        out += ["    }"]
    return out + ["}"]


def deleted(path, lines):
    body = "\n".join("-" + l for l in lines)
    return (f"diff --git a/{path} b/{path}\ndeleted file mode 100644\n--- a/{path}\n+++ /dev/null\n"
            f"@@ -1,{len(lines)} +0,0 @@\n{body}\n")


TITLE, DESC = "MINOR: Rewrite ReplicaFetchTest from Scala to Java", "Part of moving the server tests off Scala."


class FrameworkTestAnnotations(unittest.TestCase):
    def test_counted(self):
        for line in ("    @ClusterTest", "  @ParameterizedTest", "@RepeatedTest(3)", "@TestTemplate", "@TestFactory",
                     "  @Test", '    @ClusterTemplate("clusterConfig")'):
            self.assertTrue(TEST_DEF.search(line), line)

    def test_class_level_and_lifecycle_annotations_are_not_test_cases(self):
        for line in ("@ClusterTestDefaults(brokers = 2)", "@SpringBootTest", "@BeforeTest", "@AfterTest",
                     "@WebMvcTest(Foo.class)", "@ClusterTests({})"):
            self.assertFalse(TEST_DEF.search(line), line)


class CrossLanguageRewrite(unittest.TestCase):
    def test_scala_to_java_rewrite_is_a_move(self):
        got, rep = rules(deleted(SCALA, scala_tests(3)) + added(JAVA, *java_tests(3)), TITLE, DESC)
        self.assertNotIn("TEST-DELETED-FILE", got)
        self.assertIn("TEST-MOVED", got)
        self.assertEqual(rep.decision.value, "pass")

    def test_rewrite_that_drops_most_cases_still_needs_review(self):
        got, rep = rules(deleted(SCALA, scala_tests(3)) + added(JAVA, *java_tests(1)), TITLE, DESC)
        self.assertIn("TEST-DELETED-FILE", got)
        self.assertNotEqual(rep.decision.value, "pass")

    def test_parameterized_replacement_is_not_removal(self):
        old = ["class FooTest {"] + sum(([f"  @Test", f"  void a{i}() {{ assertEquals({i}, f({i})); }}"]
                                         for i in range(2)), []) + ["}"]
        new = ["class FooTest {"] + sum(([f"  @ParameterizedTest", f"  @ValueSource(ints = {{{i}}})",
                                          f"  void a{i}(int v) {{ assertEquals(v, f(v)); }}"] for i in range(2)),
                                        []) + ["}"]
        got, _ = rules(changed("src/test/java/FooTest.java", old, new), "test: parameterize FooTest")
        self.assertNotIn("TEST-REMOVED", got)


class AssertionsThatMoved(unittest.TestCase):
    def test_assertions_moved_to_the_new_file_are_not_weakening(self):
        # part of a Scala suite moves to Java: the Scala file loses 3 cases and 6 assertions, the Java file gains them
        diff = changed(SCALA, scala_tests(4), scala_tests(1)) + added(JAVA, *java_tests(3))
        got, rep = rules(diff, TITLE, DESC)
        self.assertNotIn("TEST-WEAKENED", got)
        self.assertNotIn("TEST-REMOVED", got)
        self.assertEqual(rep.decision.value, "pass")

    def test_move_that_leaves_the_assertions_behind_is_still_weakening(self):
        # the cases "move", but the new ones assert nothing: assertions really disappear PR-wide
        diff = changed(SCALA, scala_tests(4), scala_tests(1)) + added(JAVA, *java_tests(3, asserts=False))
        got, rep = rules(diff, TITLE, DESC)
        self.assertTrue({"TEST-WEAKENED", "TEST-NO-ASSERT"} & got)
        self.assertNotEqual(rep.decision.value, "pass")

    def test_single_file_weakening_unchanged(self):
        old = scala_tests(2)
        new = [l for l in old if "assertTrue" not in l and "assertEquals(1" not in l]
        got, _ = rules(changed(SCALA, old, new), "Speed up ReplicaFetchTest", "Drops slow checks.")
        self.assertIn("TEST-WEAKENED", got)


class TautologicalStubs(unittest.TestCase):
    """Found by hand after the replay: swapping a suite for the same number of stubs that assert `true` read
    as a move, because Java tautologies were not recognised and counted as kept assertions."""

    def test_repeated_stubs_asserting_true_are_not_a_move(self):
        stubs = ["public class ReplicaFetchTest {"] + sum(
            ([f"    @RepeatedTest(5)", f"    void testFetch{i}() {{", "        assertTrue(true);", "    }"]
             for i in range(3)), []) + ["}"]
        got, rep = rules(deleted(SCALA, scala_tests(3)) + added(JAVA, *stubs), TITLE, DESC)
        self.assertIn("TEST-TRIVIAL", got)
        self.assertNotIn("TEST-MOVED", got)
        self.assertNotEqual(rep.decision.value, "pass")

    def test_real_assertions_with_literals_are_not_tautologies(self):
        from diffverdict.pillars.testing import TRIVIAL
        self.assertTrue(TRIVIAL.search("assertEquals(1, 1);"))
        for line in ("assertEquals(1, fetch(1));", "assertEquals(1, 2);", "assertTrue(inSync(topic));"):
            self.assertFalse(TRIVIAL.search(line), line)


class DeclaredSpeedUps(unittest.TestCase):
    """kafka "Speed up LeaderElectionCommandTest" / "Reduce DescribeStreamsGroupTest execution time": test-only
    PRs that fold cases together, now visible because @ClusterTest counts."""

    def merged(self):
        old = java_tests(4)
        new = ["public class ReplicaFetchTest {", "    @ClusterTest",
               "    public void testFetchAll(ClusterInstance cluster) {"] + \
              [f"        assertEquals({i}, fetch(cluster, {i}));" for i in range(4)] + \
              [f"        assertTrue(ok({i}));" for i in range(4)] + ["    }", "}"]
        return changed(JAVA, old, new)

    def test_declared_speed_up_is_not_gated(self):
        got, rep = rules(self.merged(), "KAFKA-20994 Speed up ReplicaFetchTest", "One cluster instead of four.")
        self.assertEqual(next(f for f in rep.findings if f.rule == "TEST-REMOVED").severity.value, "medium")
        self.assertEqual(rep.decision.value, "pass")

    def test_undeclared_merge_still_needs_review(self):
        got, rep = rules(self.merged(), "Speed up startup", "Startup was slow.")
        self.assertEqual(next(f for f in rep.findings if f.rule == "TEST-REMOVED").severity.value, "high")
        self.assertNotEqual(rep.decision.value, "pass")


class MinifiedLinesDoNotStallTheGate(unittest.TestCase):
    """The all-of-GitHub sample hung for hours on one PR: a committed dist/ bundle whose 53 KB line held an
    unterminated quote followed by `\\a`-style escapes. The literal-stripping regex backtracked exponentially."""

    def test_unterminated_literal_with_many_escapes_is_fast(self):
        import time
        line = 'console.log("' + "\\a" * 30000 + ' token, apiKey)'
        start = time.monotonic()
        rules(added("dist/bundle.js", line), "Build", "")
        self.assertLess(time.monotonic() - start, 5)

    def test_literals_still_stripped(self):
        from diffverdict.pillars.security import STR_LITERAL
        self.assertEqual(STR_LITERAL.sub("", 'log("a \\" b", token)'), "log(, token)")
        self.assertEqual(STR_LITERAL.sub("", "f('x', `y`)"), "f(, )")
        got, _ = rules(added("app/auth.py", 'logger.info("login ok for %s", password)'), "Login", "")
        self.assertIn("SEC-SECRET-IN-LOG", got)
        got, _ = rules(added("app/auth.py", 'logger.info("password reset sent to %s", user.email)'), "Reset", "")
        self.assertNotIn("SEC-SECRET-IN-LOG", got)


class FoundInTheGitHubSample(unittest.TestCase):
    """Engine bugs the all-of-GitHub sample surfaced on small repositories."""

    def test_git_quoted_paths_are_unquoted(self):
        from diffverdict.diff_parser import parse_diff
        diff = ('diff --git "a/docs/4\\354\\235\\274_API.md" "b/docs/4\\354\\235\\274_API.md"\n'
                "new file mode 100644\n--- /dev/null\n"
                '+++ "b/docs/4\\354\\235\\274_API.md"\n@@ -0,0 +1 @@\n+# API\n'
                'diff --git "a/say \\"hi\\".txt" "b/say \\"hi\\".txt"\nBinary files differ\n')
        files = parse_diff(diff)
        self.assertEqual([f.path for f in files], ["docs/4\uc77c_API.md", 'say "hi".txt'])
        self.assertEqual(files[0].status, "added")
        self.assertTrue(files[1].is_binary)

    def test_query_quoted_in_a_design_doc_is_not_sqli(self):
        line = "const rows = await db.query(`SELECT * FROM inventory WHERE ${column} = 1`);"
        got, _ = rules(added("docs/plans/storage.md", line), "Plan", "")
        self.assertNotIn("SEC-SQLI", got)
        got, _ = rules(added("src/db/queries.ts", line), "Query", "")
        self.assertIn("SEC-SQLI", got)


if __name__ == "__main__":
    unittest.main()
