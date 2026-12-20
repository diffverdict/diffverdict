"""Contributor tooling: the Claude Code hooks in .claude/hooks and scripts/backtest_diff.py.

Skipped where those folders aren't shipped (the Docker images copy only the package, tests and corpus)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(ROOT, ".claude", "hooks")
DIFF = os.path.join(ROOT, "scripts", "backtest_diff.py")
needs_hooks = unittest.skipUnless(os.path.isdir(HOOKS), ".claude/hooks not present")
needs_scripts = unittest.skipUnless(os.path.exists(DIFF), "scripts/ not present")


def run(script, payload=None, args=(), root=ROOT):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=root)
    return subprocess.run([sys.executable, script, *args], input=json.dumps(payload) if payload else None,
                          capture_output=True, text=True, env=env, timeout=30)


@needs_hooks
class GuardEditsTests(unittest.TestCase):
    hook = os.path.join(HOOKS, "guard_edits.py")

    def decision(self, path):
        out = run(self.hook, {"tool_name": "Edit", "tool_input": {"file_path": path}}).stdout.strip()
        return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out else None

    def test_generated_cases_are_refused(self):
        self.assertEqual(self.decision("benchmark/cases/t02_docs_readme/meta.json"), "deny")

    def test_existing_measurements_are_refused_new_ones_allowed(self):
        self.assertEqual(self.decision("benchmark/results/v5_final.json"), "deny")
        self.assertIsNone(self.decision("benchmark/results/v999_not_there_yet.json"))

    def test_holdout_builders_ask(self):
        self.assertEqual(self.decision("benchmark/build_holdout3.py"), "ask")

    def test_normal_files_pass_silently(self):
        self.assertIsNone(self.decision("diffverdict/engine.py"))
        self.assertIsNone(self.decision("/somewhere/else/entirely.py"))


@needs_hooks
class CheckPythonTests(unittest.TestCase):
    hook = os.path.join(HOOKS, "check_python.py")

    def check(self, rel, src):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(src)
            return run(self.hook, {"tool_input": {"file_path": path}}, root=root)

    def test_stdlib_and_lazy_optional_imports_are_fine(self):
        r = self.check("diffverdict/x.py", "import json\nfrom . import y\n\ndef f():\n    import anthropic\n")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_module_level_third_party_import_is_reported(self):
        r = self.check("agenteval/x.py", "import requests\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("requests", r.stderr)

    def test_third_party_allowed_outside_the_packages(self):
        self.assertEqual(self.check("examples/x.py", "import requests\n").returncode, 0)

    def test_syntax_newer_than_311_is_reported(self):
        r = self.check("tests/x.py", "type Alias = int\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("3.11", r.stderr)


@needs_scripts
class BacktestDiffTests(unittest.TestCase):
    def report(self, d, name, prs):
        path = os.path.join(d, name)
        with open(path, "w") as f:
            json.dump({"prs": prs}, f)
        return path

    def test_flips_are_classified_worst_first(self):
        old = [{"repo": "o/r", "number": 1, "url": "u1", "decision": "review", "label": "clean", "rules": []},
               {"repo": "o/r", "number": 2, "url": "u2", "decision": "review", "label": "troubled", "rules": []},
               {"repo": "o/r", "number": 3, "url": "u3", "decision": "pass", "label": None, "rules": []},
               {"repo": "o/r", "number": 4, "url": "u4", "decision": "pass", "label": "clean", "rules": []}]
        new = [dict(old[0], decision="fail", rules=["SEC-X"]), dict(old[1], decision="pass"),
               dict(old[2], decision="review"), old[3]]
        with tempfile.TemporaryDirectory() as d:
            r = run(DIFF, args=(self.report(d, "a.json", old), self.report(d, "b.json", new)))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("decision changes: 3", out)
        self.assertLess(out.index("NEW FALSE BLOCK"), out.index("NEW MISS"))
        self.assertIn("+SEC-X", out)
        self.assertIn("stricter (unlabelled)", out)

    def test_advisories_sharing_number_zero_are_kept_apart(self):
        prs = [{"repo": "o/r", "number": 0, "url": f"https://github.com/advisories/GHSA-{i}", "decision": "pass",
                "label": "vulnerable"} for i in range(3)]
        with tempfile.TemporaryDirectory() as d:
            a = self.report(d, "a.json", prs)
            r = run(DIFF, args=(a, a))
        self.assertIn("PRs compared: 3", r.stdout)


if __name__ == "__main__":
    unittest.main()
