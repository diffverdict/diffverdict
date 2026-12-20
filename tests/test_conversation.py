"""PR conversation labels (diffverdict/conversation.py): classification, attribution and agreement metrics."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from diffverdict import backtest as bt
from diffverdict import conversation as cv


def _conv(*comments, author="alice", decision="APPROVED", reviews=()):
    """comments: (login, typename, body, path or None)."""
    inline = [{"comments": {"nodes": [{"author": {"login": a, "__typename": t}, "body": b, "path": p}]}}
              for a, t, b, p in comments if p]
    plain = [{"author": {"login": a, "__typename": t}, "body": b} for a, t, b, p in comments if not p]
    return {"author": {"login": author}, "reviewDecision": decision,
            "reviews": {"nodes": [{"state": s, "body": b, "author": {"login": a, "__typename": "User"}}
                                  for a, s, b in reviews]},
            "reviewThreads": {"nodes": inline}, "comments": {"nodes": plain}}


class ClassifyTests(unittest.TestCase):
    def test_categories(self):
        self.assertIn("tests", cv.classify("Could you add a regression test for the empty list case?"))
        self.assertIn("security", cv.classify("This lets untrusted input reach the shell, which is a security hole."))
        self.assertIn("docs", cv.classify("Please add a CHANGELOG entry."))
        self.assertIn("compatibility", cv.classify("Renaming this is a breaking change for plugin authors."))
        self.assertIn("error_handling", cv.classify("We silently ignore the error here; handle the error instead."))
        self.assertIn("style", cv.classify("nit: typo in the variable name"))

    def test_near_misses_do_not_match(self):
        # "latest", "contest", "attestation" must not read as tests; "secure" alone does, "insecurely" too
        self.assertNotIn("tests", cv.classify("Bumped to the latest version after the contest attestation."))
        self.assertNotIn("security", cv.classify("The keyboard shortcut works now on macOS."))
        self.assertEqual(cv.classify("Looks good, merging once CI is green, thanks for the quick turnaround!"),
                         set())

    def test_approvals_that_mention_a_topic_are_not_concerns(self):
        for text in ("A regression test was added and CI is green.", "The new e2e test covers it.",
                     "No security concerns here.", "This is not a breaking change.",
                     "I don't see any performance impact.", "LGTM, docs look great."):
            self.assertEqual(cv.classify(text), set(), text)
        self.assertEqual(cv.classify("There are no tests for this change."), {"tests"})


class SummarizeTests(unittest.TestCase):
    def test_bots_author_and_chatter_are_not_human_concerns(self):
        s = cv.summarize(_conv(
            ("coderabbitai", "Bot", "Potential security issue: SQL built from input; add a test.", "app/db.py"),
            ("github-actions", "Bot", "Coverage dropped by 2%, please add tests for the new branch.", None),
            ("alice", "User", "I will add a unit test for this tomorrow, good point overall.", None),   # the author
            ("bob", "User", "LGTM", None),
        ))
        self.assertEqual(s["human_comments"], 0)
        self.assertFalse(s["friction"])
        self.assertEqual(s["concerns"], {})
        self.assertEqual(s["ai_reviewers"], ["CodeRabbit"])
        self.assertIn("security", s["ai_concerns"])

    def test_human_inline_concern_keeps_the_path(self):
        s = cv.summarize(_conv(("bob", "User", "Please add a unit test covering the timeout branch here.",
                                "src/net.go"), decision="CHANGES_REQUESTED"))
        self.assertTrue(s["friction"] and s["changes_requested"])
        self.assertEqual(s["concerns"], {"tests": ["src/net.go"]})
        self.assertEqual(s["inline_paths"], ["src/net.go"])

    def test_quoted_text_and_code_blocks_are_ignored(self):
        body = "> please add a test\n```suggestion\nassert secure_token(x)\n```\nok"
        self.assertEqual(cv.summarize(_conv(("bob", "User", body, None)))["human_comments"], 0)


class MetricsTests(unittest.TestCase):
    @staticmethod
    def _row(friction, concerns, pillars, decision, score, repo="o/r", ai=()):
        return {"repo": repo, "decision": decision, "score": score, "additions": 10,
                "pillar_findings": {p: ["X"] for p in pillars}, "pillar_findings_medium": {p: ["X"] for p in pillars},
                "finding_files": ["a.py"] if pillars else [],
                "conversation": {"friction": friction, "changes_requested": False, "human_comments": int(friction),
                                 "concerns": {c: ["a.py"] for c in concerns}, "inline_paths": ["a.py"] if friction else [],
                                 "ai_reviewers": list(ai), "ai_concerns": []}}

    def test_recall_lift_and_auc(self):
        rows = [self._row(True, ["tests"], ["testing"], "review", 60, ai=["CodeRabbit"]),
                self._row(True, ["tests"], [], "pass", 90),
                self._row(False, [], ["testing"], "review", 70),
                self._row(False, [], [], "pass", 95)]
        m = cv.conversation_metrics(rows)
        self.assertEqual(m["prs"], 4)
        self.assertEqual(m["friction_rate"], 0.5)
        self.assertEqual(m["concerns"]["tests"]["recall"], 0.5)
        self.assertEqual(m["concerns"]["tests"]["lift"], 1.0)     # fired on 2 PRs, 1 raised; base 2/4
        self.assertEqual(m["auc_friction"], 0.75)
        self.assertEqual(m["inline_file_agreement"], 0.5)
        self.assertEqual(m["ai_reviewers"], {"CodeRabbit": {"repos": 1, "prs": 1}})
        self.assertEqual(m["medium_findings_on_quiet_prs"], {"testing": 1})

    def test_no_conversations(self):
        self.assertEqual(cv.conversation_metrics([{"repo": "o/r"}]), {})


class KnowledgeTests(unittest.TestCase):
    def test_summary_keeps_the_phrase_not_the_comment(self):
        s = cv.summarize(_conv(("bob", "User", "Thanks! Could you add a regression test for the empty list case?",
                                "lib/list.py")))
        self.assertEqual(s["phrases"], {"tests": ["could you add a regression test"]})
        self.assertEqual(cv.classify_spans("No security concerns, but this is a breaking change for users."),
                         {"compatibility": "this is a breaking"})

    def test_review_knowledge_lists_silent_pillars(self):
        row = MetricsTests._row(True, ["tests"], [], "pass", 90)
        row.update(url="https://github.com/o/r/pull/1", rules=[])
        row["conversation"]["phrases"] = {"tests": ["please add a test"]}
        flagged = MetricsTests._row(True, ["tests"], ["testing"], "review", 60)
        flagged["conversation"]["phrases"] = {"tests": ["please add a test"]}
        k = cv.review_knowledge([row, flagged])["tests"]
        self.assertEqual((k["prs_raised"], k["pillar_silent"]), (2, 1))
        self.assertEqual(k["top_phrases"], {"please add a test": 2})
        self.assertEqual(k["silent_by_extension"], {"py": 1})
        self.assertEqual(k["silent_examples"][0]["url"], "https://github.com/o/r/pull/1")

    def test_rule_friction_lift(self):
        rows = [MetricsTests._row(i < 6, [], [], "pass", 90) for i in range(20)]
        for r in rows[:10]:
            r["rules"] = ["RISK-SIZE"]
        m = cv.conversation_metrics(rows)["rule_friction_lift"]
        self.assertEqual(m["RISK-SIZE"], {"prs": 10, "friction": 0.6, "lift": 2.0})

    def test_fetch_discussed_interleaves_dedupes_and_caches(self):
        node = lambda n: {"number": n, "title": f"t{n}", "mergedAt": "2026-01-01T00:00:00Z",   # noqa: E731
                          "files": {"nodes": [{"path": "a.py"}]}, "labels": {"nodes": []}}
        data = {"data": {"q0": {"nodes": [node(1), node(2), {}]}, "q1": {"nodes": [node(2), node(3)]}}}
        store: dict = {}
        gh = mock.Mock(return_value=json.dumps(data))
        out = cv.fetch_discussed("o/r", 3, gh, store.get, store.__setitem__, "2025-01-01")
        self.assertEqual([p["number"] for p in out], [1, 2, 3])
        self.assertEqual(out[0]["files"], [{"path": "a.py"}])
        self.assertIn("merged:>2025-01-01", gh.call_args[0][0][-1])
        cv.fetch_discussed("o/r", 3, gh, store.get, store.__setitem__, "2025-01-01")
        gh.assert_called_once()                                            # second call served from cache
        failing = mock.Mock(side_effect=RuntimeError("boom"))
        self.assertEqual(cv.fetch_discussed("o/x", 3, failing, store.get, store.__setitem__, "2025-01-01"), [])
        self.assertNotIn("o/x__discussed_3_2025-01-01", store)              # errors are not cached

    def test_discussed_rows_stay_out_of_the_unbiased_rates(self):
        recent = MetricsTests._row(False, [], [], "pass", 95)
        recent.update(number=1, outcome="clean", label="clean", rules=[])
        disc = MetricsTests._row(True, ["security"], [], "fail", 20)
        disc.update(number=2, outcome="discussed_sample", label=None, rules=["SEC-X"], sample="discussed")
        rep = bt.build_report("t", "d", [recent, disc])
        self.assertEqual(rep["summary"]["prs"], 1)
        self.assertEqual(rep["summary"]["decisions"], {"pass": 1, "review": 0, "fail": 0})
        self.assertEqual(rep["summary"]["discussed_decisions"], {"pass": 0, "review": 0, "fail": 1})
        self.assertEqual(rep["conversation"]["friction_rate"], 0.0)
        self.assertEqual(rep["conversation_discussed"]["prs"], 1)
        self.assertIn("security", rep["review_knowledge"])
        self.assertEqual(len(rep["prs"]), 2)
        self.assertNotIn("SEC-X", rep["rule_hits"])


class RateLimitCacheTests(unittest.TestCase):
    def test_cached_rate_limit_error_is_fetched_again(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bt, "CACHE", Path(d)):
            bt._cache_store("o/r__diff_1", {"error": "gh: API rate limit exceeded for user"})
            self.assertEqual(bt._cached("o/r__diff_1", lambda: {"diff": "x"}), {"diff": "x"})
            self.assertEqual(json.loads((Path(d) / "o_r__diff_1.json").read_text()), {"diff": "x"})
            bt._cache_store("o/r__diff_2", {"error": "diff too large"})          # a real answer: kept
            self.assertEqual(bt._cached("o/r__diff_2", lambda: {"diff": "y"}), {"error": "diff too large"})

    def test_gh_waits_and_retries_on_rate_limit(self):
        fail = mock.Mock(returncode=1, stderr="API rate limit exceeded", stdout="")
        ok = mock.Mock(returncode=0, stderr="", stdout="done")
        with mock.patch.object(bt.subprocess, "run", side_effect=[fail, ok]), \
                mock.patch.object(bt, "_rate_wait") as wait:
            self.assertEqual(bt._gh(["api", "x"]), "done")
            wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
