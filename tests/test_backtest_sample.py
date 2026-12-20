"""Sampling merged PRs from all of public GitHub (diffverdict/backtest_sample.py), offline with a fake `gh`."""
from __future__ import annotations

import datetime as dt
import json
import unittest
from unittest import mock

from diffverdict import backtest as bt
from diffverdict import backtest_sample as bs
from diffverdict.engine import ReviewEngine

TODAY = dt.date(2026, 12, 14)


def node(repo, n, stars=3, reviewer_says=None, decision=None):
    comments = [{"body": reviewer_says, "author": {"login": "rev", "__typename": "User"}}] if reviewer_says else []
    return {"number": n, "title": f"Change {n}", "body": "Because the issue asked.", "state": "MERGED",
            "mergedAt": "2026-06-01T10:00:00Z", "url": f"https://github.com/{repo}/pull/{n}", "additions": 3,
            "author": {"login": "dev", "__typename": "User"}, "authorAssociation": "OWNER",
            "reviewDecision": decision, "repository": {"nameWithOwner": repo, "stargazerCount": stars,
                                                       "isFork": False, "primaryLanguage": {"name": "Python"}},
            "reviews": {"nodes": []}, "reviewThreads": {"nodes": []}, "comments": {"nodes": comments}}


def fake_gh(by_stratum):
    """Answer each search with the nodes listed for the stratum its query belongs to."""
    def gh(args, timeout=0):
        q = args[-1]
        key = "changes_requested" if "review:changes_requested" in q else "merged"
        return json.dumps({"data": {"search": {"nodes": by_stratum[key]}}})
    return mock.Mock(side_effect=gh)


class Windows(unittest.TestCase):
    def test_seeded_distinct_and_settled(self):
        a = bs.windows(50, seed=3, today=TODAY)
        self.assertEqual(a, bs.windows(50, seed=3, today=TODAY))
        self.assertNotEqual(a, bs.windows(50, seed=4, today=TODAY))
        self.assertEqual(len(set(a)), 50)
        newest = dt.datetime.combine(TODAY - dt.timedelta(days=14), dt.time(), dt.timezone.utc)
        self.assertTrue(all(w < newest and w >= newest - dt.timedelta(days=351) for w in a))

    def test_window_strings(self):
        t = dt.datetime(2026, 5, 3, 14, tzinfo=dt.timezone.utc)
        self.assertEqual(bs._window(t, "hour"), "2026-05-03T14:00:00Z..2026-05-03T14:59:59Z")
        self.assertEqual(bs._window(t, "day"), "2026-05-03T00:00:00Z..2026-05-03T23:59:59Z")

    def test_bands(self):
        self.assertEqual([bs.band(s) for s in (None, 9, 10, 999, 1000)], ["0-9", "0-9", "10-99", "100-999", "1000+"])


class Sampling(unittest.TestCase):
    def test_one_pr_per_repo_dedupe_and_conversation_cache(self):
        merged = [node("a/x", 1), node("a/x", 2), node("b/y", 3), node("c/z", 4)]
        cr = [node("b/y", 3), node("d/w", 5, decision="CHANGES_REQUESTED")]
        store: dict = {}
        gh = fake_gh({"merged": merged, "changes_requested": cr})
        prs = bs.sample(1, 2, gh, store.get, store.__setitem__, today=TODAY, log=lambda *a: None)
        got = [(p["sample"], p["repo"], p["number"]) for p in prs]
        # a/x once, per_window=2 stops at b/y; b/y#3 is not counted twice (it stays in the unbiased stratum)
        self.assertEqual(got, [("merged", "a/x", 1), ("merged", "b/y", 3), ("changes_requested", "d/w", 5)])
        self.assertEqual(prs[2]["_conversation"]["reviewDecision"], "CHANGES_REQUESTED")
        self.assertFalse(any("__conv_" in k for k in store))    # not mixed into the repo backtest's cache
        self.assertEqual(gh.call_count, 2)
        bs.sample(1, 2, gh, store.get, store.__setitem__, today=TODAY, log=lambda *a: None)
        self.assertEqual(gh.call_count, 2)                     # served from the cache

    def test_failed_search_is_skipped_and_not_cached(self):
        store: dict = {}
        gh = mock.Mock(side_effect=RuntimeError("HTTP 502"))
        self.assertEqual(bs.sample(2, 3, gh, store.get, store.__setitem__, today=TODAY, log=lambda *a: None), [])
        self.assertEqual(store, {})

    def test_hours_on_one_day_search_the_day_once(self):
        store: dict = {}
        gh = fake_gh({"merged": [node("a/x", 1)], "changes_requested": [node("d/w", 5)]})
        with mock.patch.object(bs, "windows", return_value=[
                dt.datetime(2026, 5, 3, h, tzinfo=dt.timezone.utc) for h in (2, 9)]):
            bs.sample(2, 2, gh, store.get, store.__setitem__, today=TODAY, log=lambda *a: None)
        queries = [c.args[0][-1] for c in gh.call_args_list]
        self.assertEqual(sum("review:changes_requested" in q for q in queries), 1)
        self.assertEqual(len(queries), 3)          # two hour windows, one day window


class AIChangeRequests(unittest.TestCase):
    """Most change requests on GitHub at large come from AI reviewers: they are not human review."""

    def review(self, login, typename="User"):
        return {"state": "CHANGES_REQUESTED", "body": "", "author": {"login": login, "__typename": typename}}

    def test_ai_and_human_change_requests(self):
        from diffverdict.conversation import summarize
        ai = summarize({"author": {"login": "dev"}, "reviewDecision": "CHANGES_REQUESTED",
                        "reviews": {"nodes": [self.review("coderabbitai", "Bot")]}})
        self.assertTrue(ai["changes_requested"])
        self.assertFalse(ai["human_changes_requested"])
        human = summarize({"author": {"login": "dev"}, "reviews": {"nodes": [self.review("maintainer")]}})
        self.assertTrue(human["human_changes_requested"])
        rates = bs._rates([{"repo": "a/b", "decision": "pass", "additions": 1, "conversation": dict(ai)},
                           {"repo": "c/d", "decision": "pass", "additions": 1, "conversation": dict(human)}])
        self.assertEqual(rates["human_reviewed"], 0.5)
        self.assertEqual(rates["ai_only_changes_requested"], 0.5)


DIFF = ("diff --git a/app/api.py b/app/api.py\n--- a/app/api.py\n+++ b/app/api.py\n@@ -1,1 +1,2 @@\n"
        " x = 1\n+y = compute(x)\n")


class Report(unittest.TestCase):
    def rows(self):
        prs = [dict(node("a/x", 1, stars=5), repo="a/x", stars=5, language="Python", is_fork=False, sample="merged",
                    _conversation=node("a/x", 1)),
               dict(node("b/y", 2, stars=4000), repo="b/y", stars=4000, language="Go", is_fork=False,
                    sample="changes_requested",
                    _conversation=node("b/y", 2, reviewer_says="Please add a regression test for this case.",
                                       decision="CHANGES_REQUESTED"))]
        return bs.backtest_sample(prs, ReviewEngine(), lambda repo, n, refresh=False: DIFF, bt._review_row,
                                  bt.parse_diff, log=lambda *a: None)

    def test_rows_and_flat_summary(self):
        rows = self.rows()
        self.assertEqual([r["sample"] for r in rows], ["merged", "changes_requested"])
        self.assertEqual(rows[0]["title"], "")                  # personal project: no title kept
        self.assertEqual(rows[1]["title"], "Change 2")
        self.assertEqual(rows[1]["conversation"]["concerns"], {"tests": []})
        rep = bs.build_sample_report("t", rows, {"windows": 1}, "0")
        self.assertEqual(rep["summary"]["decisions"], {"pass": 1, "review": 0, "fail": 0})   # merged stratum only
        self.assertEqual(rep["summary"]["metrics"]["friction_rate"], 0.0)
        self.assertEqual(rep["summary"]["by_stratum"]["changes_requested"]["friction_rate"], 1.0)
        self.assertEqual(rep["by_stars"]["changes_requested"]["1000+"]["prs"], 1)
        self.assertIn("tests", rep["review_knowledge"])


if __name__ == "__main__":
    unittest.main()
