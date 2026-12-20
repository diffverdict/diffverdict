"""Backtest harness: outcome labelling, reverse-applied fixes and metrics (no network)."""
import unittest

from diffverdict import backtest as bt
from diffverdict.diff_parser import parse_diff
from diffverdict.engine import ReviewEngine


def pr(n, title, merged="2026-01-01T00:00:00Z", files=("app/x.py",), **kw):
    return {"number": n, "title": title, "body": kw.pop("body", ""), "state": "MERGED" if merged else "CLOSED",
            "mergedAt": merged, "files": [{"path": p} for p in files], **kw}


class LabelTests(unittest.TestCase):
    def test_revert_by_title_and_reference(self):
        prs = [pr(1, "Add cache"), pr(2, "Add search", files=("app/s.py",)),
               pr(3, 'Revert "Add cache"', merged="2026-01-02T00:00:00Z", files=("z.py",)),
               pr(4, "Undo", merged="2026-01-03T00:00:00Z", files=("q.py",), body="This reverts #2")]
        prs[3]["title"] = "Revert search"
        bt.label_prs(prs)
        self.assertEqual(prs[0]["outcome"], "reverted")
        self.assertEqual(prs[1]["outcome"], "reverted")

    def test_revert_from_commit_message(self):
        prs = [pr(7, "feat: new pricing")]
        bt.label_prs(prs, ['Revert "feat: new pricing"\n\nThis reverts commit abc.'])
        self.assertEqual(prs[0]["label"], "troubled")

    def test_followup_fix_within_window_on_same_file(self):
        prs = [pr(1, "feat: parser", files=("src/p.py", "README.md")),
               pr(2, "fix: parser crash", merged="2026-01-05T00:00:00Z", files=("src/p.py",)),
               pr(3, "feat: other", merged="2026-01-06T00:00:00Z", files=("src/o.py",)),
               pr(4, "fix: other", merged="2026-03-01T00:00:00Z", files=("src/o.py",))]
        bt.label_prs(prs, fix_window=14)
        self.assertEqual(prs[0]["outcome"], "fixed_later")
        self.assertEqual(prs[2]["outcome"], "clean")         # fix came after the window

    def test_docs_overlap_does_not_count(self):
        prs = [pr(1, "feat", files=("README.md",)), pr(2, "fix typo", merged="2026-01-02T00:00:00Z",
                                                        files=("README.md",))]
        bt.label_prs(prs)
        self.assertEqual(prs[0]["outcome"], "clean")

    def test_unmerged_and_changes_requested(self):
        prs = [pr(1, "x", merged=None), pr(2, "y", reviewDecision="CHANGES_REQUESTED")]
        bt.label_prs(prs)
        self.assertEqual(prs[0]["outcome"], "unmerged")
        self.assertIsNone(prs[0]["label"])
        self.assertEqual(prs[1]["label"], "needed_review")


class MetricTests(unittest.TestCase):
    def test_auc_and_lift(self):
        rows = [{"label": "troubled", "decision": "review", "score": 50},
                {"label": "troubled", "decision": "pass", "score": 90},
                {"label": "clean", "decision": "pass", "score": 95},
                {"label": "clean", "decision": "pass", "score": 92},
                {"label": "clean", "decision": "review", "score": 70}]
        m = bt.metrics(rows)
        self.assertEqual(m["troubled_prs"], 2)
        self.assertEqual(m["recall"], 0.5)
        self.assertEqual(m["precision"], 0.5)
        self.assertEqual(m["lift"], 1.25)
        self.assertAlmostEqual(m["auc"], 5 / 6, places=3)   # 50 beats all three, 90 beats two

    def test_empty(self):
        self.assertIsNone(bt.metrics([])["auc"])


FIX = """diff --git a/app/db.py b/app/db.py
--- a/app/db.py
+++ b/app/db.py
@@ -1,3 +1,3 @@
 def find(cur, name):
-    cur.execute(f"SELECT * FROM users WHERE name = '{name}'")
+    cur.execute("SELECT * FROM users WHERE name = %s", (name,))
     return cur.fetchall()
diff --git a/tests/test_db.py b/tests/test_db.py
new file mode 100644
--- /dev/null
+++ b/tests/test_db.py
@@ -0,0 +1,2 @@
+def test_injection():
+    assert find(cur, "' OR 1=1") == []
"""


class ReverseFixTests(unittest.TestCase):
    def test_reverse_diff_swaps_direction(self):
        rev = bt._reverse_diff(FIX)
        files = parse_diff(rev)
        db = next(f for f in files if f.path == "app/db.py")
        self.assertIn("f\"SELECT", db.added[0].text)
        self.assertIn("%s", db.removed[0].text)
        test = next(f for f in files if f.path.endswith("test_db.py"))
        self.assertEqual(test.status, "deleted")

    def test_strip_test_files_and_engine_flags_reintroduced_sqli(self):
        rev = bt._strip_files(bt._reverse_diff(FIX), lambda p: "test" not in p)
        files = parse_diff(rev)
        self.assertEqual([f.path for f in files], ["app/db.py"])
        rep = ReviewEngine().review_diff(rev, title="Update db.py", description="Small refactor of the module.")
        self.assertEqual(rep.decision.value, "fail")


if __name__ == "__main__":
    unittest.main()
