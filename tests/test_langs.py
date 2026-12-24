"""The language-pack framework (diffverdict/langs): what a rule sees, and where its findings land."""
import re
import unittest
from unittest import mock

from diffverdict import langs
from diffverdict.diff_parser import parse_diff
from diffverdict.engine import ReviewEngine
from diffverdict.models import PullRequest, Severity

DIFF = """diff --git a/src/a.ts b/src/a.ts
--- a/src/a.ts
+++ b/src/a.ts
@@ -10,5 +10,6 @@ class A {
   run() {
-    /* old
-    oldCall();
+    // bad() in a comment
+    log("bad()");
+    bad();
   }
"""


def view(diff=DIFF, moved=()):
    f = parse_diff(diff)[0]
    return langs.FileView(f, "typescript", False, PullRequest(files=[f]), set(moved))


def rule(**kw):
    base = dict(id="QUAL-X", pillar="quality", langs=frozenset({"typescript"}), severity=Severity.LOW,
                message="m", pattern=re.compile(r"\bbad\("))
    return langs.LangRule(**{**base, **kw})


class ViewTests(unittest.TestCase):
    def test_line_numbers_and_sides(self):
        hunk = view().hunks[0]
        self.assertEqual([(l.kind, l.number) for l in hunk[:7]],
                         [(" ", 10), ("-", 11), ("-", 12), ("+", 11), ("+", 12), ("+", 13), (" ", 14)])

    def test_a_removed_open_comment_does_not_hide_new_code(self):
        self.assertIn("    bad();", [l.text for l in view().added])

    def test_comments_and_strings_never_match(self):
        self.assertEqual([h.line.number for h in rule().hits(view())], [13])

    def test_moved_lines_are_skipped(self):
        self.assertEqual(list(rule().hits(view(moved={"bad();"}))), [])


class FindingTests(unittest.TestCase):
    def rules_of(self, r, diff=DIFF):
        with mock.patch.object(langs, "_rules", return_value=[r]):
            rep = ReviewEngine().review_diff(diff, title="feat: x", description="Because #1 needs it.")
        return [(f.pillar, f.rule, f.line) for f in rep.findings if f.rule == r.id]

    def test_lands_in_the_pillar_it_names(self):
        for pillar in ("quality", "testing", "risk", "documentation", "ai_hygiene"):
            self.assertEqual(self.rules_of(rule(pillar=pillar)), [(pillar, "QUAL-X", 13)], pillar)

    def test_only_its_languages_and_kind_of_file(self):
        self.assertEqual(self.rules_of(rule(langs=frozenset({"csharp"}))), [])
        self.assertEqual(self.rules_of(rule(where="tests")), [])
        in_test = DIFF.replace("src/a.ts", "src/a.test.ts")
        self.assertEqual(self.rules_of(rule(), in_test), [])
        self.assertEqual(len(self.rules_of(rule(where="tests"), in_test)), 1)

    def test_a_rule_is_capped_per_file(self):
        many = "diff --git a/a.ts b/a.ts\nnew file mode 100644\n--- /dev/null\n+++ b/a.ts\n@@ -0,0 +1,30 @@\n" + \
            "".join(f"+bad({i});\n" for i in range(30))
        self.assertEqual(len(self.rules_of(rule(), many)), 10)

    def test_ids_are_unique_and_match_their_pillar(self):
        prefix = {"quality": "QUAL-", "testing": "TEST-", "risk": "RISK-", "documentation": "DOC-",
                  "ai_hygiene": "AI-"}
        for r in langs._rules():
            self.assertTrue(r.id.startswith(prefix[r.pillar]), r.id)
            self.assertTrue(r.pattern or r.check, r.id)


if __name__ == "__main__":
    unittest.main()
