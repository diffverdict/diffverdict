"""Git-history backtest and calibration: labels, local repositories, comparison, and what happens on failure."""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
from test_integrations import GIT_ENV, needs_git  # noqa: E402

from diffverdict import backtest_git as bg  # noqa: E402
from diffverdict import calibrate, cli, jit  # noqa: E402

LONG = "".join(f"    total = compute_total(order, {i})\n" for i in range(60))


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["backtest", *argv])
    return code, out.getvalue(), err.getvalue()


@needs_git
class History(unittest.TestCase):
    """A repository with one commit per given day."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="dv-hist-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.git("init", "-q", "-b", "main")
        self.today = bg.dt.datetime.now(bg.dt.timezone.utc).replace(microsecond=0)

    def git(self, *args: str, when: str = "") -> str:
        env = {**GIT_ENV, **({"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when} if when else {})}
        return subprocess.run(["git", "-C", self.dir, *args], check=True, capture_output=True, text=True, env=env).stdout.strip()

    def commit(self, days_ago: float, message: str, **files: str) -> str:
        for name, text in files.items():
            Path(self.dir, name + ".py").write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, when=(self.today - bg.dt.timedelta(days=days_ago)).isoformat())
        return self.git("rev-parse", "HEAD")

    def start(self) -> None:
        self.commit(401, "Root", a="x = 0\n")            # has no parent, so the replay starts after it
        self.commit(400, "Start", a="x = 1\n")

    def rows(self, *extra: str) -> dict[str, dict]:
        save = os.path.join(self.dir, "..", os.path.basename(self.dir) + ".json")
        self.addCleanup(lambda: os.path.exists(save) and os.unlink(save))
        code, _, err = run("--path", self.dir, "--save", save, *extra)
        self.assertEqual(code, 0, err)
        self.report = json.loads(Path(save).read_text())
        return {r["title"]: r for r in self.report["prs"]}


class LabelTests(History):
    def test_reverts_that_github_writes_after_a_squash(self):
        self.start()
        self.commit(200, "Add totals (#12)", b="y = 2\n")
        self.commit(199, 'Revert "Add totals (#12)" (#15)', b="")
        self.commit(190, "Add names", c="z = 3\n")
        self.commit(189, 'Revert "Add names"', c="")
        self.commit(180, "Add labels (#20)", d="q = 4\n")
        self.commit(179, "Revert labels (#21)\n\nReverts acme/shop#20", d="")
        self.commit(170, "Mention a revert (#22)\n\nThis is not one. See #12", e="w = 5\n")
        self.commit(1, "Newest", a="x = 2\n")
        rows = self.rows()
        for title in ("Add totals (#12)", "Add names", "Add labels (#20)"):
            self.assertEqual((rows[title]["outcome"], rows[title]["days_to_fix"]), ("reverted", 1), title)
        self.assertEqual(rows["Mention a revert (#22)"]["outcome"], "clean")

    def test_the_right_commit_is_the_reverted_one(self):
        self.start()
        self.commit(200, "Add base (#9)", b="y = 2\n")
        self.commit(199, "Follow-up to #9 (#12)", c="z = 3\n")
        self.commit(198, 'Revert "Follow-up to #9 (#12)" (#13)', c="")
        self.commit(190, "Add names", d="z = 3\n")
        self.commit(189, 'Revert "Add names"', d="")
        self.commit(180, "Add names", e="z = 3\n")                     # landed again, and it stayed
        self.commit(170, 'Revert "Revert "Follow-up to #9 (#12)" (#13)" (#14)', c="z = 3\n")
        self.commit(1, "Newest", a="x = 2\n")
        self.rows()
        got = [(r["title"], r["outcome"]) for r in self.report["prs"]]
        self.assertIn(("Add base (#9)", "clean"), got)
        self.assertIn(("Follow-up to #9 (#12)", "reverted"), got)
        self.assertIn(('Revert "Follow-up to #9 (#12)" (#13)', "reverted"), got)
        self.assertEqual(sorted(o for t, o in got if t == "Add names"), ["clean", "reverted"])

    def test_time_zones_do_not_change_the_order(self):
        self.start()
        day = (self.today - bg.dt.timedelta(days=200)).strftime("%Y-%m-%d")
        for when, message, text in ((f"{day}T10:00:00+02:00", "Add names", "z = 3\n"), (f"{day}T09:00:00+00:00", 'Revert "Add names"', "")):
            Path(self.dir, "b.py").write_text(text)
            self.git("add", "-A")
            self.git("commit", "-q", "-m", message, when=when)
        self.commit(1, "Newest", a="x = 2\n")
        self.assertEqual(self.rows()["Add names"]["outcome"], "reverted")

    def test_a_backport_keeps_its_own_title(self):
        self.start()
        self.commit(200, "Backport PR #123: Fix the crash\n\nCo-authored-by: A <a@example.com>", b="y = 2\n")
        self.commit(1, "Newest", a="x = 2\n")
        self.assertEqual(self.rows()["Fix the crash"]["number"], 123)

    def test_every_commit_gets_the_same_time_to_go_wrong(self):
        self.start()
        self.commit(250, "Add soon", b="def soon(order):\n    return order.total * 2\n")
        self.commit(230, "Fix soon", b="def soon(order):\n    return order.total * 3\n")
        self.commit(220, "Add late", c="def late(order):\n    return order.total * 2\n")
        self.commit(100, "Fix late", c="def late(order):\n    return order.total * 3\n")
        self.commit(30, "Add young", d="def young(order):\n    return order.total * 2\n")
        self.commit(1, "Newest", a="x = 2\n")
        rows = self.rows()
        self.assertEqual((rows["Add soon"]["outcome"], rows["Add soon"]["days_to_fix"]), ("fix_induced", 20))
        self.assertEqual(rows["Add late"]["outcome"], "clean")
        self.assertNotIn("Add young", rows)
        self.assertEqual((self.report["label_version"], self.report["follow_up_days"]), (2, 60))
        self.assertEqual(self.rows("--follow-up-days", "200")["Add soon"]["outcome"], "fix_induced")

    def test_rows_keep_reasons_and_every_finding(self):
        self.start()
        self.commit(200, "Add totals", b="def total(order):\n" + LONG + "    return total\n")
        self.commit(1, "Newest", a="x = 2\n")
        row = self.rows()["Add totals"]
        self.assertTrue(row["reasons"])
        self.assertIn("high:TEST-MISSING", row["findings"])

    def test_backport_merges_get_their_title(self):
        self.start()
        self.commit(200, "Backport pull request #77 from acme/release\n\nKeep the order of names", b="y = 2\n")
        self.commit(1, "Newest", a="x = 2\n")
        self.assertEqual(self.rows()["Keep the order of names"]["number"], 77)

    def test_a_message_that_holds_the_separators_git_is_asked_to_write(self):
        self.start()
        self.commit(200, "Paste from a terminal\n\nbefore \x1e after \x1f end", b="y = 2\n")
        self.commit(1, "Newest", a="x = 2\n")
        self.assertIn("Paste from a terminal", self.rows())


class UseTests(History):
    def seed(self):
        self.start()
        self.commit(200, "Add totals", b="def total(order):\n" + LONG + "    return total\n")
        self.commit(195, "Fix totals", b="def total(order):\n" + LONG.replace("compute", "count") + "    return total\n")
        self.commit(1, "Newest", a="x = 2\n")

    def test_the_answer_comes_first(self):
        self.seed()
        code, out, _ = run("--path", self.dir)
        self.assertEqual(code, 0)
        self.assertRegex(out.strip().splitlines()[0], r"^Of the last \d+ changes, DiffVerdict would have passed \d+")
        self.assertIn("Flagged, and later fixed or reverted (1):", out)
        self.assertLess(out.index("Add totals"), len(out))
        self.assertNotIn("scored_prs", out)
        self.assertIn("scored_prs", run("--path", self.dir, "--stats")[1])

    def test_a_young_repository_gets_its_verdicts(self):
        for day in (20, 10, 1):
            self.commit(day, f"Change {day}", a=f"x = {day}\n")
        code, out, err = run("--path", self.dir)
        self.assertEqual(code, 0, err)
        self.assertIn("Of the last 2 changes", out)
        self.assertIn("too short to tell", out)
        self.assertNotIn("Fixed or reverted within", out)
        self.assertIs(json.loads(run("--path", self.dir, "--format", "json")[1])["outcomes_known"], False)

    def test_the_repository_s_own_configuration_counts(self):
        self.seed()
        self.assertEqual(self.rows()["Add totals"]["decision"], "review")
        Path(self.dir, "diffverdict.toml").write_text('[rules]\n"TEST-MISSING" = "off"\n')
        self.assertEqual(self.rows()["Add totals"]["decision"], "pass")

    def test_two_configurations_in_one_run(self):
        self.seed()
        other = Path(self.dir, "other.toml")
        other.write_text('[rules]\n"TEST-MISSING" = "off"\n')
        code, out, err = run("--path", self.dir, "--compare-config", str(other))
        self.assertEqual(code, 0, err)
        self.assertIn("NEW MISS", out)
        self.assertRegex(out, r"review -> pass .*-TEST-MISSING")
        self.assertEqual(run("--path", self.dir, "--compare-config", str(other) + ".missing")[0], 3)
        self.assertEqual(run("--repo", "a/b", "--compare-config", str(other))[0], 2)

    def test_failures_are_not_a_success(self):
        code, out, err = run("--path", tempfile.gettempdir())
        self.assertEqual((code, out), (3, ""))
        self.assertIn("could not read", err)
        gone = subprocess.CalledProcessError(128, "git", stderr=b"remote: Repository not found.")
        with mock.patch.object(bg, "clone", side_effect=gone):
            code, _, err = run("--clone", "nosuchowner/nosuchrepo")
            self.assertEqual(code, 3)
            self.assertIn("Repository not found", err)
            self.seed()
            code, _, err = run("--clone", "nosuchowner/nosuchrepo", "--path", self.dir)
            self.assertEqual(code, 0)
            self.assertIn("Not included", err)

    def test_two_young_repositories_say_why_nothing_was_scored(self):
        self.commit(5, "Start", a="x = 1\n")
        self.commit(1, "Newest", a="x = 2\n")
        code, _, err = run("--path", self.dir, "--path", self.dir)
        self.assertEqual(code, 3)
        self.assertIn("--follow-up-days", err)


class CalibrateTests(unittest.TestCase):
    def report(self, n: int, risky) -> str:
        """Changes in time order; `risky(size, rng)` says which were troubled."""
        rng, rows = random.Random(4), []
        for i in range(n):
            size = rng.choice((5, 20, 80, 300, 1200))
            feats = dict.fromkeys(jit.FEATURES, 0) | {k: size for k in jit.FEATURES if k in ("la", "additions", "size")}
            rows.append({"repo": "a/b", "number": i, "merged_at": f"{i:06d}", "additions": size, "jit_features": feats,
                         "label": "troubled" if risky(size, rng) else "clean"})
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        self.addCleanup(os.unlink, f.name)
        with f:
            json.dump({"prs": rows}, f)
        return f.name

    def calibrate(self, path: str) -> tuple[str, dict]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["calibrate", path])
        js = io.StringIO()
        with contextlib.redirect_stdout(js):
            cli.main(["calibrate", path, "--format", "json"])
        return out.getvalue(), json.loads(js.getvalue())

    def test_a_nearly_separable_history_does_not_run_away(self):
        # one far outlier and a steep edge: the plain Newton step overshoots here
        xs = [[float(i % 7), 0.0 if i % 40 else 60.0, float(i > 180)] for i in range(200)]
        ys = [int(x[2] > 0 or i in (3, 50)) for i, x in enumerate(xs)]
        w, b = calibrate.fit(xs, ys, l2=0.01)
        self.assertTrue(all(abs(v) < 100 for v in [*w, b]), (w, b))

    def test_noise_is_not_offered_for_pasting(self):
        text, res = self.calibrate(self.report(200, lambda size, rng: rng.random() < 0.3))
        self.assertIn("Keep the model that ships", text)
        self.assertNotIn("Paste into", text)
        self.assertTrue(res["keep_defaults"])
        self.assertIn("coefficients", res)

    def test_advice(self):
        test = [{"_y": 1}] * 12 + [{"_y": 0}] * 50
        self.assertEqual(calibrate.advice(test, 0.9, 0.8), "")
        self.assertIn("no better", calibrate.advice(test, 0.5, 0.845))
        self.assertIn("too few", calibrate.advice(test[8:], 0.9, 0.8))


if __name__ == "__main__":
    unittest.main()
