"""v7.6: false blocks from the documentation and AI-hygiene pillars that the top-200 replay found. Each fix has
the benign case and the dangerous twin that must keep blocking."""
import unittest

from tests.test_rules_v6 import added, rules


def hits(rep, rule):
    return [(f.severity.value, f.blocking) for f in rep.findings if f.rule == rule]


class WipTitle(unittest.TestCase):
    def check(self, title, expected):
        _, rep = rules(added("app/util.py", "LIMIT = 10"), title=title)
        self.assertEqual(bool(hits(rep, "DOC-WIP")), expected, title)
        self.assertEqual(rep.decision.value == "fail", expected, title)

    def test_draft_as_an_ordinary_word(self):
        for t in ("sampler: prefill and draft rounds", "feat(ui): fade the draft", "Fix crash when starting a draft",
                  "draft v7.1.0 notes", "feat: draft-model decoding", "Save drafts on blur",
                  "feat: add draft pull request support", "Add --draft flag to create a draft PR",
                  "Support RFC 9999 (draft 3)"):
            self.check(t, False)

    def test_work_in_progress_still_blocks(self):
        for t in ("Draft: new parser", "[Draft] new parser", "feat: draft: new parser", "New parser (draft)",
                  "New parser - draft", "draft", "Draft PR for the parser", "Draft - new parser", "WIP new parser",
                  "feat: parser [WIP]", "ci: validate #342 (do not merge)", "DNM: try this", "DRAFT add OAuth login",
                  "[JIRA-12] Draft: add OAuth login", "JIRA-12 Draft: add OAuth login",
                  "Add OAuth login (draft, not ready)", "Add OAuth login - draft, do not review",
                  "Draft | add OAuth login", "[draft v2] login", "[Draft/RFC] login"):
            self.check(t, True)


class CodeFence(unittest.TestCase):
    def leak(self, path, *lines):
        _, rep = rules(added(path, *lines))
        return hits(rep, "AI-CHAT-LEAK"), rep.decision.value

    def test_fence_inside_a_string_or_heredoc_is_text(self):
        cases = {
            "app/prompts.py": ('PROMPT = """Answer with a block:', "```json", '{"a": 1}', "```", '"""', "N = 1"),
            "tests/test_sdd.sh": ("#!/bin/bash", "cat > plan.md <<'EOF'", "```bash", "make", "```", "EOF", "run"),
            "src/test/java/PlannerTest.java": ("class PlannerTest {", '  String s = """', "      ```json",
                                               "      {}", "      ```", '      """;', "}"),
            "lib/render.rb": ("TEXT = <<~MD", "  ```ruby", "  x", "  ```", "MD", "puts TEXT"),
            "src/api.ts": ("/**", "```ts", "f()", "```", "*/", "export const a = 1;"),
        }
        for path, lines in cases.items():
            self.assertEqual(self.leak(path, *lines)[0], [], path)

    def test_fence_after_a_closed_string_is_not_text(self):
        got, decision = self.leak("app/a.py", 'X = """a', 'b"""', "```python", "y = 1", "z = 2")
        self.assertEqual(got, [("high", False)])
        self.assertEqual(decision, "review")

    def test_lookalikes_do_not_hide_a_pasted_fence(self):
        """Each context line looks as if it opened a string or heredoc, but didn't (or it can't be told)."""
        for path, before in {
            "lib/a.rb": "    items << item", "lib/b.rb": "MASK = 1 << BITS", "a.sh": 'grep x <<< "input"',
            "a.php": "$m = 1 << BITS;", "app/a.py": '    """', "app/b.py": '# docstrings use """ here',
            "app/c.py": "DELIM = '\"\"\"'", "A.java": '  int x; // a """ block',
        }.items():
            for tail in ("", ' """Doc."""', " BITS", ' """'):
                diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -10,3 +10,6 @@\n {before}\n \n"
                        f"+```python\n+x = 1\n+```\n{tail or ' '}\n")
                _, rep = rules(diff)
                self.assertNotEqual(rep.decision.value, "pass", (path, tail))

    def test_unexplained_fence_in_test_code_does_not_gate(self):
        got, decision = self.leak("tests/test_a.py", "x = 1", "```", "y = 1")
        self.assertEqual(got, [("medium", False)])
        self.assertNotEqual(decision, "fail")

    def test_pasted_answer_still_blocks(self):
        # the phrases are split so that DiffVerdict's own check on this repository doesn't read them as a paste
        for path, lines in {
            "app/util.py": ("```python", "def f():", "    return 1", "```"),            # whole file pasted
            "web/cart.ts": ("const a = 1;", "```typescript", "export class Cart {}", "```", "const b = 2;"),
            "app/b.py": ("x = 1", "# Here is " + "the updated code", "y = 2"),                # chat phrase, no fence
            "app/c.py": ('"""', "Certainly" + "! Here is " + "the full implementation", '"""'),    # phrase inside a string
        }.items():
            got, decision = self.leak(path, *lines)
            self.assertIn(("high", True), got, path)
            self.assertEqual(decision, "fail", path)


class NoWhy(unittest.TestCase):
    def test_missing_motivation_is_info(self):
        _, rep = rules(added("app/util.py", "LIMIT = 10"), title="Add a limit",
                       desc="Adds a constant called LIMIT to the util module and uses ten as value.")
        self.assertEqual(hits(rep, "DOC-NO-WHY"), [("info", False)])


if __name__ == "__main__":
    unittest.main()
