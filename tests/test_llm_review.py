"""LLM Review pillar: opt-in, confidence filter, severity cap, caching, graceful failure (offline)."""
import copy
import json
import os
import shlex
import sys
import tempfile
import unittest
from unittest import mock

from diffverdict.config import DEFAULTS
from diffverdict.engine import ReviewEngine
from diffverdict.pillars import llm_review

DIFF = """diff --git a/app/views.py b/app/views.py
--- a/app/views.py
+++ b/app/views.py
@@ -1,6 +1,4 @@
 def get_invoice(request, invoice_id):
     invoice = Invoice.objects.get(id=invoice_id)
-    if invoice.owner_id != request.user.id:
-        raise PermissionDenied()
     return render(request, "invoice.html", {"invoice": invoice})
"""

ANSWER = {"summary": "Ownership check removed.", "findings": [
    {"file": "app/views.py", "line": 3, "severity": "critical", "category": "access-control",
     "title": "IDOR", "explanation": "Any user can read any invoice.", "suggestion": "Restore the check.",
     "confidence": 0.95},
    {"file": "app/views.py", "line": 1, "severity": "medium", "category": "correctness",
     "title": "Maybe", "explanation": "Unsure.", "suggestion": "", "confidence": 0.3}]}


def engine_with(**over):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["pillars"]["llm_review"].update(over)
    return ReviewEngine(cfg)


class LLMReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(llm_review, "CACHE", llm_review.Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.script = os.path.join(self.tmp.name, "fake_llm.py")
        with open(self.script, "w") as fh:
            fh.write("import sys, json\nprompt = sys.stdin.read()\n"
                     "assert 'PermissionDenied' in prompt and 'Static-analysis findings' in prompt\n"
                     f"print('here you go: ' + json.dumps({ANSWER!r}))\n")
        self.cmd = f"{shlex.quote(sys.executable)} {shlex.quote(self.script)}"

    def test_off_by_default(self):
        rep = ReviewEngine().review_diff(DIFF, title="x", description="y")
        self.assertNotIn("llm_review", [p.name for p in rep.pillars])

    def test_findings_filtered_and_capped(self):
        rep = engine_with(enabled=True, backend="command", command=self.cmd).review_diff(
            DIFF, title="Simplify invoice view", description="Cleanup of the invoice view code.")
        p = next(p for p in rep.pillars if p.name == "llm_review")
        self.assertEqual(len(p.findings), 1)                      # low-confidence one dropped
        self.assertEqual(p.findings[0].severity.value, "high")    # critical capped to high
        self.assertEqual(p.metrics["low_confidence_dropped"], 1)
        self.assertNotEqual(rep.decision.value, "pass")

    def test_critical_allowed_when_configured(self):
        rep = engine_with(enabled=True, backend="command", command=self.cmd, max_severity="critical").review_diff(
            DIFF, title="Simplify invoice view", description="Cleanup of the invoice view code.")
        self.assertEqual(rep.decision.value, "fail")

    def test_cached_second_run_does_not_call_backend(self):
        eng = engine_with(enabled=True, backend="command", command=self.cmd)
        eng.review_diff(DIFF, title="t", description="d")
        os.remove(self.script)                                    # backend gone: must come from cache
        rep = eng.review_diff(DIFF, title="t", description="d")
        p = next(p for p in rep.pillars if p.name == "llm_review")
        self.assertTrue(p.metrics["available"])

    def test_backend_failure_is_info_only(self):
        rep = engine_with(enabled=True, backend="command", command="false").review_diff(
            DIFF, title="t", description="d")
        p = next(p for p in rep.pillars if p.name == "llm_review")
        self.assertEqual(p.findings[0].rule, "LLM-UNAVAILABLE")
        self.assertEqual(p.score, 100.0)

    def test_render_diff_reports_skipped_files(self):
        from diffverdict.diff_parser import parse_diff
        from diffverdict.models import PullRequest
        text, skipped = llm_review.render_diff(PullRequest(files=parse_diff(DIFF)), budget=10)
        self.assertEqual(skipped, ["app/views.py"])


if __name__ == "__main__":
    unittest.main()
