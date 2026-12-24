"""v7.6: risk ratios for the backtest. Lift is capped by the firing rate and credits a rule for PR size."""
import unittest

from diffverdict import backtest as bt
from diffverdict import conversation as cv
from diffverdict.stats import risk_ratio, size_band


def rows(size, fired_bad, fired, quiet_bad, quiet):
    return [{"additions": size, "fired": f, "bad": i < bad}
            for f, bad, n in ((True, fired_bad, fired), (False, quiet_bad, quiet)) for i in range(n)]


FIRED, BAD = (lambda r: r["fired"]), (lambda r: r["bad"])


class RiskRatio(unittest.TestCase):
    def test_against_the_rest_not_the_total(self):
        rr = rows(5, 8, 20, 1, 10)                                  # 40% against 10%; lift would be 1.33
        self.assertEqual(risk_ratio(rr, FIRED, BAD), 4.0)

    def test_size_alone_is_not_credited(self):
        # within each size the rule knows nothing, but it fires mostly on the big, risky PRs
        rr = rows(5, 1, 10, 9, 90) + rows(2000, 45, 90, 5, 10)
        self.assertGreater(risk_ratio(rr, FIRED, BAD), 3)
        self.assertEqual(risk_ratio(rr, FIRED, BAD, size_band), 1.0)

    def test_nothing_to_compare(self):
        self.assertIsNone(risk_ratio([], FIRED, BAD))
        self.assertIsNone(risk_ratio(rows(5, 2, 4, 0, 0), FIRED, BAD))
        self.assertIsNone(risk_ratio(rows(5, 2, 4, 0, 4), FIRED, BAD))      # no bad PR in the rest

    def test_bands(self):
        self.assertEqual([size_band({"additions": a, "deletions": d}) for a, d in
                          ((10, 0), (5, 6), (300, 0), (1000, 1), (None, None))], [0, 1, 3, 5, 0])


class Reported(unittest.TestCase):
    def test_backtest_metrics(self):
        rr = [{"label": lab, "decision": dec, "score": 80, "additions": 5, "rules": ["A"] if dec != "pass" else []}
              for lab, dec, n in (("troubled", "review", 4), ("clean", "review", 6),
                                  ("troubled", "pass", 1), ("clean", "pass", 9)) for _ in range(n)]
        m = bt.metrics(rr)
        self.assertEqual((m["lift"], m["risk_ratio"], m["risk_ratio_size_adjusted"]), (1.6, 4.0, 4.0))
        self.assertEqual(bt.rule_lift(rr)["A"]["rr_size_adjusted"], 4.0)

    def test_on_topic_recall_ignores_incidental_findings(self):
        def row(concern, findings):
            return {"repo": "o/r", "decision": "pass", "score": 90, "additions": 5, "pillar_findings": findings,
                    "conversation": {"friction": True, "changes_requested": False, "concerns": {concern: []},
                                     "inline_paths": [], "ai_reviewers": []}}
        m = cv.conversation_metrics([row("docs", {"documentation": ["DOC-NO-DESC"]}),
                                     row("docs", {"documentation": ["DOC-MISSING-DOCSTRING"]}),
                                     row("security", {"security": ["SEC-SQLI"]})])["concerns"]
        self.assertEqual((m["docs"]["recall"], m["docs"]["on_topic_recall"]), (1.0, 0.5))
        self.assertEqual(m["security"]["on_topic_recall"], 1.0)

    def test_every_concern_has_an_on_topic_entry(self):
        self.assertEqual(set(cv.CONCERNS) - set(cv.ON_TOPIC), {"security"})


if __name__ == "__main__":
    unittest.main()
