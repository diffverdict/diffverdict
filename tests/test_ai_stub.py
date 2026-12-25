"""AI-STUB: unfinished code, and not every line with the word "placeholder"."""
import unittest

from tests.test_rules_v6 import added, rules


def stubs(path, *lines):
    return sum(f.rule == "AI-STUB" for f in rules(added(path, *lines))[1].findings)


class Placeholder(unittest.TestCase):
    def test_the_code_says_it_is_unfinished(self):
        for path, line in (
            ("src/a.py", "    total = 0  # placeholder"),
            ("src/a.py", "# Placeholder implementation, replace before release"),
            ("src/a.ts", "// This is a placeholder until the API is ready"),
            ("src/a.ts", "// placeholder for the real tax implementation"),
            ("src/a.go", '\treturn "placeholder"'),
            ("src/a.java", "    /* placeholder */"),
            ("src/a.py", "    raise NotImplementedError"),
            ("src/a.ts", "  // TODO: add logic here"),
        ):
            with self.subTest(line=line):
                self.assertEqual(stubs(path, line), 1)

    def test_a_hint_or_a_slot_is_finished_code(self):
        for path, line in (
            ("src/Form.tsx", '      <input name="email" placeholder="you@example.com" />'),
            ("src/Form.vue", "  :placeholder=\"t('search.hint')\""),
            ("src/Form.tsx", "  placeholder={props.placeholder}"),
            ("src/form.css", ".field input::placeholder { color: gray; }"),
            ("src/Form.tsx", '  <img src="/placeholder.svg" alt="" />'),
            ("src/tpl.py", "PLACEHOLDER = re.compile(r'{(\\w+)}')"),
            ("src/tpl.py", "# Replace each placeholder with its value"),
            ("src/tpl.cs", "    var text = Placeholder().Replace(body, Fill);"),
            ("src/list.kt", "    // Show a loading placeholder when there is no data yet"),
        ):
            with self.subTest(line=line):
                self.assertEqual(stubs(path, line), 0)


if __name__ == "__main__":
    unittest.main()
