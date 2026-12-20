"""SARIF import: only results on added lines count; security tags route to the Security pillar."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from diffverdict.diff_parser import parse_diff
from diffverdict.engine import ReviewEngine
from diffverdict.sarif_in import load_sarif

DIFF = """diff --git a/app/db.py b/app/db.py
--- a/app/db.py
+++ b/app/db.py
@@ -1,2 +1,3 @@
 def q(cur, x):
+    cur.execute(build(x))
     return cur
"""
SARIF = {"version": "2.1.0", "runs": [{
    "tool": {"driver": {"name": "semgrep", "rules": [
        {"id": "sqli-builder", "properties": {"tags": ["CWE-89: SQL Injection", "security"]},
         "defaultConfiguration": {"level": "error"}},
        {"id": "style", "defaultConfiguration": {"level": "note"}}]}},
    "results": [
        {"ruleId": "sqli-builder", "message": {"text": "query built from input"},
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": "app/db.py"}, "region": {"startLine": 2}}}]},
        {"ruleId": "sqli-builder", "message": {"text": "old code"},
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": "app/db.py"}, "region": {"startLine": 1}}}]},
        {"ruleId": "style", "message": {"text": "nit"},
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": "./app/db.py"}, "region": {"startLine": 2}}}]}]}]}


class SarifTests(unittest.TestCase):
    def test_mapping(self):
        found = load_sarif([SARIF], parse_diff(DIFF))
        self.assertEqual(len(found), 2)                      # line 1 is not added -> dropped
        sec = next(f for f in found if f.pillar == "security")
        self.assertEqual(sec.severity.value, "high")
        self.assertEqual(next(f for f in found if f.pillar == "quality").severity.value, "low")

    def test_engine_uses_external_findings(self):
        rep = ReviewEngine().review_diff(DIFF, title="feat: q", description="Adds q because we need it.",
                                         extras={"external_findings": load_sarif([SARIF], parse_diff(DIFF))})
        self.assertTrue(any(f.rule.startswith("EXT-semgrep") for f in rep.findings))
        self.assertEqual(rep.decision.value, "review")

    def test_cli_flag(self):
        with tempfile.TemporaryDirectory() as d:
            dp, sp = os.path.join(d, "pr.diff"), os.path.join(d, "s.sarif")
            with open(dp, "w") as fh:
                fh.write(DIFF)
            with open(sp, "w") as fh:
                json.dump(SARIF, fh)
            out = subprocess.run([sys.executable, "-m", "diffverdict", "review", "--diff", dp, "--sarif", sp,
                                  "--format", "json", "--no-fail"], capture_output=True, text=True,
                                 cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            self.assertIn("EXT-semgrep-sqli-builder", out.stdout)


if __name__ == "__main__":
    unittest.main()
