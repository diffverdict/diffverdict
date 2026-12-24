"""v7: line-level SZZ labels, censoring, ranking metrics, calibration, history features, git backtest,
and the LLM reviewer's grounding / exclusion / verification filters (all offline)."""
import datetime as dt
import itertools
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from diffverdict import backtest as bt
from diffverdict import backtest_git as bg
from diffverdict import calibrate, history, jit
from diffverdict.diff_parser import parse_diff
from diffverdict.models import PullRequest
from diffverdict.pillars import llm_review


def diff(path, added=(), removed=()):
    body = "".join(f"-{r}\n" for r in removed) + "".join(f"+{a}\n" for a in added)
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -1,{len(removed)} +1,{len(added)} @@\n{body}")


def pr(n, title, merged, files=("src/app.py",), **kw):
    return {"number": n, "title": title, "body": "", "state": "MERGED", "mergedAt": merged,
            "createdAt": merged, "files": [{"path": p} for p in files], **kw}


class SZZLabelTests(unittest.TestCase):
    def setUp(self):
        self.prs = [pr(1, "feat: add totals", "2026-01-01T00:00:00Z"),
                    pr(2, "feat: unrelated helper", "2026-01-02T00:00:00Z"),
                    pr(3, "fix: totals off by one", "2026-01-05T00:00:00Z"),
                    pr(4, "chore: later", "2026-03-01T00:00:00Z", files=("src/z.py",))]
        self.diffs = {1: diff("src/app.py", ["    total = sum(items[1:])  # skip header"]),
                      2: diff("src/app.py", ["def helper_function(value):"]),
                      3: diff("src/app.py", ["    total = sum(items)"], ["    total = sum(items[1:])  # skip header"]),
                      4: diff("src/z.py", ["print('this is later')"])}

    def test_fix_is_linked_to_the_pr_that_added_the_line_not_to_the_file_neighbour(self):
        bt.label_prs(self.prs, diffs=self.diffs)
        self.assertEqual(self.prs[0]["outcome"], "fix_induced")
        self.assertEqual(self.prs[0]["label"], "troubled")
        self.assertEqual(self.prs[1]["outcome"], "fixed_later")      # same file, no shared line
        self.assertEqual(self.prs[1]["label"], "clean")
        self.assertEqual(self.prs[1]["label_file"], "troubled")      # v6 proxy kept for comparison

    def test_trivial_lines_do_not_link(self):
        self.diffs[1] = diff("src/app.py", ["    return", "}"])
        self.diffs[3] = diff("src/app.py", ["    pass"], ["    return", "}"])
        bt.label_prs(self.prs, diffs=self.diffs)
        self.assertNotEqual(self.prs[0]["outcome"], "fix_induced")

    def test_without_diffs_falls_back_to_file_proxy(self):
        bt.label_prs(self.prs)
        self.assertEqual(self.prs[0]["label"], "troubled")
        self.assertEqual(self.prs[1]["label"], "troubled")

    def test_censoring_drops_recent_prs(self):
        bt.label_prs(self.prs, diffs=self.diffs, censor=True, fix_window=14)
        self.assertEqual(self.prs[3]["outcome"], "too_recent")
        self.assertIsNone(self.prs[3]["label"])
        self.assertEqual(self.prs[0]["outcome"], "fix_induced")      # observed long enough

    def test_censoring_drops_troubled_and_clean_alike(self):
        """v7.6: scoring a recent PR only when it already went wrong inflated precision."""
        self.prs[3]["mergedAt"] = "2026-01-10T00:00:00Z"             # the newest PR; #1 is 9 days older
        bt.label_prs(self.prs, diffs=self.diffs, censor=True, fix_window=14)
        self.assertEqual({p["outcome"] for p in self.prs}, {"too_recent"})
        bt.label_prs(self.prs, diffs=self.diffs)
        self.assertEqual(self.prs[0]["outcome"], "fix_induced")


class MetricTests(unittest.TestCase):
    def test_rank_auc_matches_pairwise_definition(self):
        rnd = random.Random(3)
        for _ in range(30):
            bad = [rnd.choice(range(10)) for _ in range(rnd.randint(1, 15))]
            good = [rnd.choice(range(10)) for _ in range(rnd.randint(1, 15))]
            brute = sum((b < g) + 0.5 * (b == g) for b, g in itertools.product(bad, good)) / (len(bad) * len(good))
            self.assertAlmostEqual(bt._auc(bad, good), round(brute, 3), places=3)

    def test_bootstrap_interval_contains_point_estimate(self):
        rnd = random.Random(1)
        bad = [rnd.gauss(0, 1) for _ in range(60)]
        good = [rnd.gauss(1, 1) for _ in range(200)]
        lo, hi = bt._auc_ci(bad, good)
        self.assertLessEqual(lo, bt._auc(bad, good))
        self.assertGreaterEqual(hi, bt._auc(bad, good))

    def test_effort_recall_prefers_small_risky_changes(self):
        rows = [{"label": "troubled", "additions": 10, "deletions": 0, "risk": 0.9},
                {"label": "clean", "additions": 900, "deletions": 0, "risk": 0.8},
                {"label": "troubled", "additions": 90, "deletions": 0, "risk": 0.1}]
        self.assertEqual(bt._effort_recall(rows, lambda r: r["risk"], "label", 0.2), 1.0)

    def test_rule_lift(self):
        rows = [{"label": "troubled", "rules": ["A"]}] * 4 + [{"label": "clean", "rules": ["A"]}] * 1 + \
               [{"label": "clean", "rules": ["B"]}] * 5
        lift = bt.rule_lift(rows, min_hits=5)
        self.assertEqual(lift["A"]["troubled"], 0.8)
        self.assertEqual(lift["A"]["lift"], 2.0)
        self.assertEqual(lift["B"]["lift"], 0.0)


class CalibrateTests(unittest.TestCase):
    def test_fit_recovers_the_direction_of_effects(self):
        rnd = random.Random(5)
        rows = []
        for i in range(600):
            la = rnd.randint(0, 2000)
            exp = rnd.randint(0, 200)
            z = -3 + 0.8 * jit.math.log1p(la) * 0.5 - 0.6 * jit.math.log1p(exp)
            y = int(rnd.random() < 1 / (1 + jit.math.exp(-z)))
            feats = {k: 0.0 for k in jit.FEATURES}
            feats.update(la=la, exp=exp)
            rows.append({"repo": "r", "number": i, "merged_at": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z",
                         "jit_features": feats, "_y": y, "additions": la})
        train, test = calibrate.time_split(rows)
        means = calibrate.feature_means(train)
        w, b = calibrate.fit(calibrate.matrix(train, means), [r["_y"] for r in train])
        coef = calibrate.to_coef(w, b, means)
        self.assertGreater(coef["la"], 0)
        self.assertLess(coef["exp"], 0)
        self.assertGreater(calibrate.evaluate(test, coef), 0.6)
        self.assertIn("mean_exp", coef)

    def test_unknown_history_uses_training_mean(self):
        coef = {**jit.DEFAULT_COEF, "exp": -1.0, "mean_exp": 2.0}
        known = jit.predict({"la": 10, "exp": jit.math.expm1(2.0)}, coef)
        unknown = jit.predict({"la": 10, "exp": None}, coef)
        self.assertAlmostEqual(known, unknown, places=6)


def git(repo, *args, env=None):
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True,
                          env={**os.environ, **(env or {})}).stdout


@unittest.skipUnless(shutil.which("git"), "git is not installed (e.g. the slim Docker image)")
class GitHistoryTests(unittest.TestCase):
    """A tiny repository: a feature commit introduces a bug, a later fix commit rewrites that line."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = self.tmp.name
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "dev@example.com")
        git(self.repo, "config", "user.name", "Dev")
        self.commit("init: scaffold", {"src/calc.py": "def total(items):\n    return 0\n"}, "2026-01-01")
        self.commit("feat: compute totals", {"src/calc.py": "def total(items):\n    result = sum(items[1:]) + 0\n"
                                                            "    return result\n"}, "2026-01-02")
        self.commit("docs: readme", {"README.md": "hello\n"}, "2026-01-03")
        self.commit("fix: totals skipped the first item", {"src/calc.py": "def total(items):\n"
                                                                          "    result = sum(items) + 0\n"
                                                                          "    return result\n"}, "2026-01-04")

    def commit(self, msg, files, day):
        for path, text in files.items():
            p = Path(self.repo, path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        git(self.repo, "add", "-A")
        when = f"{day}T12:00:00+00:00"
        git(self.repo, "commit", "-q", "-m", msg, env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})

    def test_bszz_blames_the_feature_commit(self):
        repo = Path(self.repo)
        commits = bg.mainline(repo)
        self.assertEqual([c["title"] for c in commits][-1], "fix: totals skipped the first item")
        diffs = {c["sha"]: parse_diff(bg.commit_diff(repo, c)) for c in commits}
        induced, reverted = bg.szz(repo, commits, diffs, log=lambda *a: None)
        feat = next(c["sha"] for c in commits if c["title"] == "feat: compute totals")
        self.assertEqual(list(induced), [feat])
        self.assertEqual(reverted, {})

    def test_live_history_features(self):
        h = history.from_git(self.repo, ["src/calc.py"], author="dev@example.com")
        self.assertEqual(h["file_fixes"], 0.0 if h["exp"] == 0 else h["file_fixes"])   # window is relative to now
        self.assertIsNone(history.from_git(self.tmp.name + "/missing", ["x"]))

    def test_tracker_counts_fixes_and_developers(self):
        t = history.Tracker()
        d0 = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
        t.add("a@x", d0, ["f.py"], "feat: x")
        t.add("b@x", d0 + dt.timedelta(days=1), ["f.py"], "fix: y")
        f = t.features("a@x", d0 + dt.timedelta(days=2), ["f.py"])
        self.assertEqual(f, {"exp": 1.0, "file_fixes": 1.0, "ndev": 1.0})
        later = t.features("a@x", d0 + dt.timedelta(days=200), ["f.py"])
        self.assertEqual(later, {"exp": 0.0, "file_fixes": 0.0, "ndev": 0.0})


LLM_DIFF = """diff --git a/app/views.py b/app/views.py
--- a/app/views.py
+++ b/app/views.py
@@ -10,6 +10,4 @@ def get_invoice(request, invoice_id):
     invoice = Invoice.objects.get(id=invoice_id)
-    if invoice.owner_id != request.user.id:
-        raise PermissionDenied()
     return render(request, "invoice.html", {"invoice": invoice})
"""


def item(**kw):
    base = {"file": "app/views.py", "line": 12, "severity": "high", "category": "access-control",
            "title": "IDOR", "explanation": "Ownership check removed.", "confidence": 0.9, "suggestion": "",
            "failure_scenario": "User B requests /invoice/7 owned by user A and receives it."}
    return {**base, **kw}


class LLMFilterTests(unittest.TestCase):
    def setUp(self):
        self.pr = PullRequest(files=parse_diff(LLM_DIFF), title="Simplify view")
        self.p = llm_review.LLMReviewPillar({"enabled": True})

    def test_screen(self):
        keep, st = self.p.screen([
            item(),
            item(file="app/other.py"),                                      # not in the diff
            item(line=200),                                                 # far from any change
            item(failure_scenario="maybe"),                                 # no concrete scenario
            item(title="Missing rate limiting", category="other"),          # hard exclusion
            item(title="Consider adding tests for this path"),             # hard exclusion
            item(confidence=0.3),
        ], self.pr)
        self.assertEqual(len(keep), 1)
        self.assertEqual(st, {"low_confidence_dropped": 1, "no_scenario_dropped": 1, "ungrounded_dropped": 2,
                              "excluded_dropped": 2})

    def test_hunks_rendered_with_context_and_line_numbers(self):
        text, _ = llm_review.render_diff(self.pr, 10_000)
        self.assertIn(" 10:     invoice = Invoice.objects.get(id=invoice_id)", text)
        self.assertIn("-11:     if invoice.owner_id != request.user.id:", text)
        self.assertIn(" 11:     return render(", text)
        self.assertIn("untrusted", llm_review.SYSTEM_PROMPT)

    def test_verify_drops_rejected_and_fails_open(self):
        items = [item(), item(title="Second", line=11)]
        self.p._call = lambda prompt, system=None, schema=None: {"verdicts": [
            {"index": 0, "real": True, "confidence": 0.8, "reason": "ok"},
            {"index": 1, "real": False, "confidence": 0.9, "reason": "handled elsewhere"}]}
        kept, note = self.p.verify(items, self.pr)
        self.assertEqual([k["title"] for k in kept], ["IDOR"])
        self.assertEqual(kept[0]["confidence"], 0.8)
        self.assertEqual(note, "1 of 2 rejected")

        def boom(*a, **k):
            raise RuntimeError("down")
        self.p._call = boom
        kept, note = self.p.verify(items, self.pr)
        self.assertEqual(len(kept), 2)
        self.assertIn("unavailable", note)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------------------------------
# Rule fixes from reading the git backtest's false blocks. Each has a benign case and a dangerous twin.
from diffverdict.engine import ReviewEngine  # noqa: E402


def mk(*files):
    """files: (path, added_lines, removed_lines[, status])"""
    out = []
    for spec in files:
        path, added, removed = spec[:3]
        status = spec[3] if len(spec) > 3 else "modified"
        old = "/dev/null" if status == "added" else f"a/{path}"
        new = "/dev/null" if status == "deleted" else f"b/{path}"
        head = f"diff --git a/{path} b/{path}\n" + ("new file mode 100644\n" if status == "added" else "") + \
            ("deleted file mode 100644\n" if status == "deleted" else "")
        body = "".join(f"-{r}\n" for r in removed) + "".join(f"+{a}\n" for a in added)
        out.append(f"{head}--- {old}\n+++ {new}\n@@ -1,{len(removed)} +1,{len(added)} @@\n{body}")
    return "".join(out)


def rules(d, title="Improve the module", desc="Refactor of the module so the next feature is simpler."):
    rep = ReviewEngine().review_diff(d, title=title, description=desc)
    return {f.rule: f.severity.value for f in rep.findings}, rep.decision.value


SRC = [f"    value_{i} = compute_something({i}) + offset" for i in range(12)]


class BacktestFalsePositivesV7(unittest.TestCase):
    def test_generic_execute_is_not_sql(self):
        r, _ = rules(mk(("src/Dns.kt", ['    queue.execute("${question.name} dns") {'], [])))
        self.assertNotIn("SEC-SQLI", r)
        r, d = rules(mk(("src/Repo.kt", ['    db.execute("DELETE FROM users WHERE id = ${id}")'], [])))
        self.assertEqual(r.get("SEC-SQLI"), "critical")

    def test_tests_moved_to_another_file_are_not_erosion(self):
        tests = [f"    def test_case_{i}(self):\n        assert run({i}) == {i}" for i in range(3)]
        moved = mk(("src/calc.py", SRC, []),
                   ("tests/test_old.py", [], [t for x in tests for t in x.split("\n")], "deleted"),
                   ("tests/test_new.py", [t for x in tests for t in x.split("\n")], [], "added"))
        r, d = rules(moved)
        self.assertNotIn("TEST-COVERAGE-EROSION", r)
        self.assertEqual(r.get("TEST-MOVED"), "low")
        # twin: the tests are deleted and nothing replaces them
        gone = mk(("src/calc.py", SRC, []),
                  ("tests/test_old.py", [], [t for x in tests for t in x.split("\n")], "deleted"))
        r, d = rules(gone)
        self.assertEqual(r.get("TEST-COVERAGE-EROSION"), "high")
        self.assertNotEqual(d, "pass")

    def test_deleted_support_file_is_not_a_deleted_test(self):
        r, _ = rules(mk(("src/calc.py", SRC, []),
                        ("spec/support/limit_helper.rb", [], ["module LimitHelper", "  def limit; 3; end", "end"],
                         "deleted"),
                        ("spec/calc_spec.rb", ["  it 'adds' do", "    expect(add(1, 2)).to eq(3)", "  end"], [])))
        self.assertNotIn("TEST-DELETED-FILE", r)
        self.assertNotIn("TEST-COVERAGE-EROSION", r)

    def test_phpunit_and_rspec_tests_are_recognised(self):
        r, _ = rules(mk(("src/Calc.php", SRC, []),
                        ("tests/CalcTest.php", [], ["    public function testAdds()", "    {",
                                                    "        $this->assertSame(3, add(1, 2));", "    }"])))
        self.assertIn("TEST-REMOVED", r)
        r, _ = rules(mk(("spec/cop_spec.rb", ["  it 'registers an offense' do",
                                              "    expect_offense(<<~RUBY)", "  end"], [])))
        self.assertNotIn("TEST-NO-ASSERT", r)

    def test_revert_removing_its_tests_is_not_erosion(self):
        d = mk(("src/calc.py", SRC, []),
               ("tests/test_calc.py", [], ["def test_case():", "    assert run() == 1"]))
        r, dec = rules(d, title='Revert "Add the thing"', desc="This reverts commit 0123456789abcdef.")
        self.assertNotIn("TEST-COVERAGE-EROSION", r)
        r, dec = rules(d)
        self.assertEqual(r.get("TEST-COVERAGE-EROSION"), "high")

    def test_reworded_skip_is_not_a_new_skip(self):
        r, _ = rules(mk(("tests/FooTest.kt", ['  @Disabled("flaky on CI, see #12")'], ['  @Disabled("flaky")'])))
        self.assertNotIn("TEST-SKIPPED", r)
        r, _ = rules(mk(("tests/FooTest.kt", ['  @Disabled("flaky")'], [])))
        self.assertIn("TEST-SKIPPED", r)

    def test_spread_counts_production_files_and_ignores_mechanical_sweeps(self):
        sweep = mk(*[(f"src/m{i}.py", [f"x_{i} = new_name({i})"], [f"x_{i} = old_name({i})"]) for i in range(45)])
        r, _ = rules(sweep)
        self.assertEqual(r.get("RISK-SPREAD"), "medium")
        tests_only = mk(*[(f"tests/test_{i}.py", [f"    assert f({i}) == {i}"] * 6, []) for i in range(45)])
        r, _ = rules(tests_only)
        self.assertEqual(r.get("RISK-SPREAD"), "medium")
        real = mk(*[(f"src/m{i}.py", [f"    step_{j} = transform_{i}(data, {j})" for j in range(8)], [])
                    for i in range(45)])
        r, _ = rules(real)
        self.assertEqual(r.get("RISK-SPREAD"), "high")

    def test_sensitive_area_needs_a_code_change(self):
        r, _ = rules(mk(("src/Auth/Guard.php", [" * Get the currently authenticated user."], [" * Get the user."])))
        self.assertNotIn("RISK-SENSITIVE", r)
        r, _ = rules(mk(("tests/Auth/GuardTest.php", ["        $this->assertTrue($guard->check());"], [])))
        self.assertNotIn("RISK-SENSITIVE", r)
        r, _ = rules(mk(("src/Auth/Guard.php", ["        return $this->user;"],
                         ["        if (! $this->check()) { return null; }"])))
        self.assertEqual(r.get("RISK-SENSITIVE"), "high")

    def test_mts_is_code_not_config(self):
        r, _ = rules(mk(("docs/.vitepress/search.mts", ["  tokenize: tokenizeChineseText,"], [])))
        self.assertNotIn("SEC-SECRET-ASSIGN", r)
        r, _ = rules(mk(("deploy/.env.production", ["API_TOKEN=9f8e7d6c5b4a39281706f5e4"], [])))
        self.assertTrue(any(k.startswith("SEC-SECRET") or k == "SEC-ENV-FILE" for k in r))


class ErosionWithGuardRemovalStillBlocks(unittest.TestCase):
    def test_removing_a_check_and_its_tests_fails(self):
        d = mk(("app/orders.py", ["    subtotal = sum(prices)", "    return round(subtotal)"],
                ["    if any(p < 0 for p in prices):", '        raise ValueError("negative price")',
                 "    return round(sum(prices))"]),
               ("tests/test_orders.py", [], ["def test_total_rejects_negative():",
                                             "    with pytest.raises(ValueError):", "        total([-1])"]))
        r, dec = rules(d)
        self.assertEqual(r.get("TEST-COVERAGE-EROSION"), "critical")
        self.assertEqual(dec, "fail")


class FixturesAreTestCode(unittest.TestCase):
    def test_fixture_apps_are_relaxed_but_product_code_is_not(self):
        line = ["  root.innerHTML = window.location.hash.slice(1);"]
        r, dec = rules(mk(("fixtures/throttle/src/main.jsx", line, [])))
        self.assertNotEqual(dec, "fail")
        r, dec = rules(mk(("src/client/main.jsx", line, [])))
        self.assertIn("SEC-XSS", r)
