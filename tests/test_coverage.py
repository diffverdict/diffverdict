"""Changed lines that no test ran (coverage_in.py, decision 0024). The reports in fixtures/coverage were written by
coverage.py 7.18, c8 and JaCoCo 0.8.12 for one small repository with a Python, a JavaScript and a Java package."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))
from test_ci_platforms import run_ci  # noqa: E402
from test_claims import new_file  # noqa: E402
from test_integrations import git, make_repo, needs_git  # noqa: E402

from diffverdict import coverage_in  # noqa: E402
from diffverdict.cli import main  # noqa: E402
from diffverdict.config import DEFAULTS, _merge  # noqa: E402
from diffverdict.diff_parser import parse_diff  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.reporters import to_agent, to_markdown, to_text  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "coverage")
TEN = "def f(a):\n" + "".join(f"    a += {i}\n" for i in range(18)) + "    return a\n"      # 20 lines
CART, PRICE, TAX = "py/shop/cart.py", "web/src/price.js", "api/src/main/java/com/acme/Tax.java"


class _Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="dv-cov-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def load(self, reports: list[str], paths: list[str], tracked: tuple[str, ...] = (), lines: int = 20, **kw) -> dict:
        files = parse_diff("".join(new_file(p, "x\n" * lines) for p in paths))
        return coverage_in.load(reports, files, self.dir, tracked, **kw)


class RealReports(_Case):
    WANT = {CART: ([1, 2, 3, 7, 10], [4, 5, 6, 11]), PRICE: ([1, 2, 6, 7], [3, 4, 5]), TAX: ([5, 8], [3, 6])}

    def check(self, fixture: str, at: str, path: str, swap: tuple[str, str] = ("", "")):
        with open(os.path.join(FIXTURES, fixture), encoding="utf-8") as fh:
            got = self.load([self.write(at, fh.read().replace(*swap) if swap[0] else fh.read())], list(self.WANT))
        self.assertEqual({p: (f["ran"], f["missed"]) for p, f in got["files"].items() if p == path},
                         {path: self.WANT[path]}, (fixture, got["notes"]))
        self.assertEqual(set(got["files"]), {path})                  # the other packages have no data, not 0%

    def test_each_tool_in_a_monorepo(self):
        self.check("coverage-py.json", "py/coverage.json", CART)
        self.check("coverage-py.lcov", "py/coverage.lcov", CART)
        self.check("coverage-py.xml", "py/coverage.xml", CART)
        self.check("c8.lcov", "web/coverage/lcov.info", PRICE)
        self.check("c8.xml", "web/coverage/cobertura-coverage.xml", PRICE)
        self.check("jacoco.xml", "api/target/site/jacoco/jacoco.xml", TAX)

    def test_made_in_a_container_or_on_windows(self):
        self.check("coverage-py.xml", "out/coverage.xml", CART, ("/tmp/cov/py/shop", "/usr/src/app/py/shop"))
        self.check("coverage-py.xml", "out/coverage.xml", CART, ("/tmp/cov/py/shop", "D:\\a\\1\\s\\py\\shop"))
        self.check("c8.lcov", "out/lcov.info", PRICE, ("SF:src/", "SF:/builds/acme/shop/web/src/"))


class Matching(_Case):
    def lcov(self, *names: str, line: str = "DA:1,1") -> str:
        return "".join(f"SF:{n}\n{line}\nend_of_record\n" for n in names)

    def test_a_package_of_a_monorepo_means_its_own_file(self):
        both = ["packages/a/src/index.ts", "packages/b/src/index.ts"]
        got = self.load([self.write("packages/a/coverage/lcov.info", self.lcov("src/index.ts"))], both, tuple(both))
        self.assertEqual(list(got["files"]), both[:1])
        # from a folder that says nothing, two files fit: no data, and it says so
        got = self.load([self.write("lcov.info", self.lcov("src/index.ts"))], both, tuple(both))
        self.assertEqual(got["files"], {})
        self.assertIn("no file of this repository", got["notes"][0])

    def test_a_file_that_did_not_change_can_be_the_one_that_is_meant(self):
        got = self.load([self.write("lcov.info", self.lcov("src/index.ts"))], ["b/src/index.ts"],
                        ("src/index.ts", "b/src/index.ts"))
        self.assertEqual(got["files"], {})

    def test_two_source_roots_with_the_same_file(self):
        xml = "<coverage><sources><source>/r/a</source><source>/r/b</source></sources><class filename='{}'><line number='1' hits='1'/></class></coverage>"
        both = ["a/utils.py", "b/utils.py"]
        self.assertEqual(self.load([self.write("c.xml", xml.format("utils.py"))], both)["files"], {})
        self.assertEqual(list(self.load([self.write("c.xml", xml.format("utils.py"))], ["b/utils.py"])["files"]), ["b/utils.py"])

    def test_installed_packages_are_not_ours(self):
        got = self.load([self.write("lcov.info", self.lcov("/app/node_modules/x/src/index.ts"))], ["src/index.ts"])
        self.assertEqual(got["files"], {})

    def test_any_run_counts(self):
        a = self.write("a.info", self.lcov("app/x.py", line="DA:1,0\nDA:2,3"))
        b = self.write("b.info", self.lcov("app/x.py", line="DA:1,2\nDA:3,0"))
        self.assertEqual(self.load([a, b], ["app/x.py"])["files"], {"app/x.py": {"ran": [1, 2], "missed": [3]}})

    def test_a_file_that_differs_from_the_reviewed_commit_has_no_data(self):
        got = self.load([self.write("a.info", self.lcov("app/x.py"))], ["app/x.py"], moved_on=["app/x.py"])
        self.assertEqual(got["files"], {})
        self.assertIn("another version of app/x.py", got["notes"][0])


class BadReports(_Case):
    def note(self, text: str) -> str:
        got = self.load([self.write("cov", text)], ["app/x.py"])
        self.assertEqual(got["files"], {})
        self.assertEqual(len(got["notes"]), 1)
        return got["notes"][0]

    def test_each_is_a_warning(self):
        for text, want in (("", "is empty"), ("hello", "no format we know"), ("{}", "not coverage.py"), ("{", "not valid JSON"),
                           ("[" * 9, "no format"), ("<coverage/>", "not a coverage report"), ("<a", "not valid XML"),
                           ("SF:app/x.py\nend_of_record", "no executable lines"), ('{"files": {"a.py": 3}}', "no executable"),
                           ("SF:app/x.py\nDA:x,1\nDA:-1,1\nDA:,", "no executable")):
            self.assertIn(want, self.note(text), text)
        self.assertIn("could not be read", self.load(["/nowhere/x"], ["app/x.py"])["notes"][0])

    def test_entities_are_refused(self):
        bomb = '<!DOCTYPE c [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><coverage><class filename="&b;"/></coverage>'
        self.assertIn("entities", self.note(bomb))
        with self.assertRaises(coverage_in.CoverageError):
            coverage_in.parse(bomb.encode("utf-16"))

    def test_size_is_capped(self):
        with self.assertRaises(coverage_in.CoverageError):
            coverage_in.parse(b" " * (coverage_in.MAX_BYTES + 1))

    def test_a_path_can_not_write_into_the_comment(self):
        note = self.note("SF:/x/<img src=x>](http://evil)\nDA:1,1")
        self.assertNotRegex(note, r"[<>\]\[()]")

    def test_payload(self):
        good = {"files": {"a.py": {"ran": [1], "missed": []}}, "notes": ["n"], "made": []}
        self.assertEqual(coverage_in.from_payload(good), good)
        for bad in (3, {}, {"files": []}, {"files": {"a": {"ran": [1]}}}, {"files": {"a": {"ran": ["1"], "missed": []}}},
                    {"files": {"a": {"ran": [True], "missed": []}}}, {"files": {}, "notes": "x"}):
            with self.assertRaises(coverage_in.CoverageError, msg=str(bad)):
                coverage_in.from_payload(bad)


class InTheReview(unittest.TestCase):
    DIFF = new_file("app/x.py", TEN) + new_file("tests/test_x.py", "def test_f():\n    assert f(1) == 154\n")

    def review(self, ran: int, missed: int, least: float = 0, path: str = "app/x.py", rules: dict | None = None, notes=()):
        cfg = _merge(DEFAULTS, {"pillars": {"testing": {"min_patch_coverage": least}}, "rules": rules or {}})
        given = {"files": {path: {"ran": list(range(1, ran + 1)), "missed": list(range(ran + 1, ran + missed + 1))}},
                 "notes": list(notes), "made": []}
        return ReviewEngine(cfg).review_diff(self.DIFF, title="feat: add f", extras={"coverage": given},
                                             description="Adds f, because the totals need it. Checked by a test.")

    def rules(self, r) -> dict[str, str]:
        return {f.rule: f.severity.value for f in r.findings if f.rule in ("TEST-UNCOVERED-LINES", "TEST-PATCH-COVERAGE")}

    def test_advice_changes_nothing(self):
        plain = ReviewEngine(DEFAULTS).review_diff(self.DIFF, title="feat: add f",
                                                   description="Adds f, because the totals need it. Checked by a test.")
        r = self.review(2, 18)
        self.assertEqual((r.decision, r.score), (plain.decision, plain.score))
        self.assertEqual(self.rules(r), {"TEST-UNCOVERED-LINES": "low"})
        for text in (to_text(r), to_markdown(r), to_agent(r)):
            self.assertIn("2 of 20 changed lines ran in tests", text)
            self.assertIn("3-20", text)
        self.assertNotIn("overage", to_text(plain) + to_markdown(plain) + to_agent(plain))

    def test_a_minimum_asks_for_a_review_and_never_fails(self):
        self.assertEqual(self.review(16, 4, least=80).decision.value, "pass")
        low = self.review(0, 20, least=80)
        self.assertEqual((low.decision.value, self.rules(low)["TEST-PATCH-COVERAGE"]), ("review", "high"))
        self.assertEqual(self.review(1, 8, least=80).decision.value, "pass")             # too few lines for a percentage

    def test_a_minimum_and_a_report_that_says_nothing(self):
        r = self.review(5, 5, least=80, path="other.py", notes=["cov is empty"])
        self.assertEqual(r.decision.value, "review")
        self.assertIn("Note: cov is empty.", to_text(r))

    def test_coverage_does_not_replace_tests(self):
        diff = new_file("app/x.py", TEN)
        r = ReviewEngine(DEFAULTS).review_diff(diff, title="feat: add f", description="Adds f.", extras={
            "coverage": {"files": {"app/x.py": {"ran": list(range(1, 21)), "missed": []}}, "notes": [], "made": []}})
        self.assertIn("TEST-MISSING", {f.rule for f in r.findings})

    def test_a_rule_setting_makes_it_count(self):
        r = self.review(2, 18, rules={"TEST-UNCOVERED-LINES": "high"})
        self.assertEqual(r.decision.value, "review")
        self.assertEqual(self.review(2, 18, rules={"TEST-UNCOVERED-LINES": "block"}).decision.value, "fail")

    def test_ranges(self):
        self.assertEqual(coverage_in.ranges([5, 3, 4, 9]), "3-5, 9")
        self.assertTrue(coverage_in.ranges(list(range(1, 40, 2))).endswith("and 12 more places"))


@needs_git
class CommandLine(unittest.TestCase):
    def setUp(self):
        self.repo, self.base, self.head = make_repo({"app/x.py": TEN, "tests/test_x.py": "def test_f():\n    assert f(1)\n"})
        self.report = os.path.join(self.repo, "lcov.info")
        with open(self.report, "w", encoding="utf-8") as fh:
            fh.write("SF:app/x.py\n" + "".join(f"DA:{n},{int(n < 5)}\n" for n in range(1, 21)) + "end_of_record\n")

    def cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["review", "--repo", self.repo, "--git", "main...feature", *args])
        return code, out.getvalue(), err.getvalue()

    def test_review(self):
        self.assertIn("4 of 20 changed lines ran in tests.", self.cli("--coverage", self.report)[1])
        code, out, err = self.cli("--coverage", "/nowhere.xml")
        self.assertIn("warning: coverage: nowhere.xml could not be read", err)
        self.assertIn("nowhere.xml could not be read", out)
        metrics = json.loads(self.cli("--coverage", self.report, "--format", "json")[1])["pillars"]
        self.assertEqual(next(p for p in metrics if p["name"] == "testing")["metrics"]["coverage"]["ran"], 4)

    def test_review_knows_when_the_files_on_disk_are_others(self):
        with open(os.path.join(self.repo, "app/x.py"), "a", encoding="utf-8") as fh:
            fh.write("y = 1\n")
        self.assertIn("another version of app/x.py", self.cli("--coverage", self.report)[1])

    def test_ci_knows_when_another_version_was_tested(self):
        env = {"JENKINS_URL": "https://ci/", "CHANGE_ID": "7", "CHANGE_TARGET": "main", "GIT_COMMIT": self.head}
        args = ["--repo", self.repo, "--base", self.base, "--head", self.head, "--no-comment",
                "--markdown", os.path.join(self.repo, "out.md"), "--coverage", self.report]
        run_ci(args, env)
        with open(os.path.join(self.repo, "out.md"), encoding="utf-8") as fh:
            self.assertIn("**Coverage:** 4 of 20 changed lines ran in tests.", fh.read())
        with open(os.path.join(self.repo, "app/x.py"), "w", encoding="utf-8") as fh:
            fh.write("import os\n" + TEN)
        git(self.repo, "commit", "-qam", "what a trial merge would add")
        out = run_ci(args, env)
        self.assertIn("another version of app/x.py", out[1] + out[2])


if __name__ == "__main__":
    unittest.main()
