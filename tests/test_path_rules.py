"""Rules that a person writes as paths: [[together]] and --allowed-paths (path_rules.py, decision 0025)."""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))
from test_ci_platforms import run_ci  # noqa: E402
from test_claims import edit, new_file  # noqa: E402
from test_integrations import git, make_repo, needs_git  # noqa: E402

from diffverdict import path_rules  # noqa: E402
from diffverdict.cli import main  # noqa: E402
from diffverdict.config import DEFAULTS, _merge  # noqa: E402
from diffverdict.diff_parser import parse_diff  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.mcp_server import MCPServer, ToolError  # noqa: E402
from diffverdict.reporters import to_agent  # noqa: E402
from diffverdict.rulebook import config_problems  # noqa: E402

PAIR = {"when": ["api/**/*.proto"], "expect": ["docs/api/**"], "message": "The API docs are written by hand"}
RENAME = "diff --git a/{0} b/{1}\nsimilarity index 100%\nrename from {0}\nrename to {1}\n"


def review(diff: str, **config):
    return ReviewEngine(_merge(DEFAULTS, config)).review_diff(diff, title="feat: add a field to orders",
                                                              description="Adds a field, because the shop needs it.")


def hits(diff: str, *pairs: dict, **config) -> list:
    return [f for f in review(diff, together=list(pairs or (PAIR,)), **config).findings if f.rule == "RISK-TOGETHER"]


class Together(unittest.TestCase):
    PROTO = edit("api/v1/orders.proto", "int32 a = 1;", "int64 a = 1;")

    def test_one_half(self):
        found = hits(self.PROTO)
        self.assertEqual([(f.file, f.mode) for f in found], [("api/v1/orders.proto", "advisory")])
        self.assertIn("The API docs are written by hand", found[0].message)
        self.assertEqual(review(self.PROTO, together=[PAIR]).score, review(self.PROTO).score)

    def test_every_kind_of_change_triggers(self):
        gone = self.PROTO.replace("+++ b/api/v1/orders.proto", "+++ /dev/null").replace("--- a", "deleted file mode 100644\n--- a", 1)
        for diff in (new_file("api/v2/x.proto", "a\n"), gone, RENAME.format("api/v1/a.proto", "old/a.proto"),
                     RENAME.format("old/a.proto", "api/v1/a.proto")):
            self.assertEqual(len(hits(diff)), 1, diff)

    def test_both_halves(self):
        for other in (edit("docs/api/orders.md", "a", "b"), new_file("docs/api/x.md", "a\n")):
            self.assertEqual(hits(self.PROTO + other), [])
        self.assertEqual(hits(self.PROTO + edit("docs/api/orders.md", "a", "b"), ignore={"paths": ["docs/*"]}), [])
        built = {"when": ["src/schema.graphql"], "expect": ["src/generated/"]}
        self.assertEqual(hits(edit("src/schema.graphql") + edit("src/generated/schema.ts"), built), [])

    def test_nothing_changed_in_it(self):
        self.assertEqual(hits(edit("app/x.py")), [])
        self.assertEqual(hits(edit("api/v1/orders.proto", "a  =  1", "a = 1")), [])
        self.assertEqual(hits("diff --git a/api/v1/a.proto b/api/v1/a.proto\nold mode 100644\nnew mode 100755\n"), [])

    def test_mode_review_asks_and_never_fails(self):
        many = [dict(PAIR, mode="review", expect=[f"docs/{i}/**"]) for i in range(8)]
        self.assertEqual(review(self.PROTO, together=many[:1]).decision.value, "review")
        self.assertEqual(review(self.PROTO, together=many).decision.value, "review")

    def test_a_waiver_works(self):
        waiver = [{"rule": "RISK-TOGETHER", "path": "api/v1/*"}]
        self.assertEqual(hits(self.PROTO, dict(PAIR, mode="review"), suppress=waiver), [])

    def test_problems_are_said_and_skipped(self):
        for pair, want in (({"when": ["a/"]}, "needs `expect`"), ({"when": [], "expect": ["b"]}, "needs `when`"),
                           (dict(PAIR, whn=["x"]), "unknown key whn"), (dict(PAIR, mode="block"), "mode must be"),
                           (dict(PAIR, when=["api/{a,b}/x"]), "don't have"), (dict(PAIR, when="api/"), "a list of paths"),
                           (dict(PAIR, when=["gone/**"]), "matches no file"), (3, "not a table")):
            said = config_problems({"together": [pair]}, ["api/v1/orders.proto", "docs/api/a.md"])
            self.assertTrue(any(want in p for p in said), (pair, said))
            hits(self.PROTO, pair)                           # and the review still works
        self.assertEqual(config_problems({"together": [PAIR]}, ["api/v1/orders.proto", "docs/api/a.md"]), [])
        self.assertIn("[[together]]", config_problems({"together": {"when": []}})[0])


@needs_git
class TogetherInCI(unittest.TestCase):
    def test_a_pair_added_by_the_pull_request_waits_for_the_merge(self):
        pair = '[[together]]\nwhen = ["app/"]\nexpect = ["docs/"]\nmode = "review"\n'
        d, base, head = make_repo({"app/x.py": "x = 1\n", "docs/a.md": "a\n", "diffverdict.toml": pair})
        args = ["--repo", d, "--no-comment"]
        env = {"JENKINS_URL": "https://ci/", "CHANGE_ID": "7", "CHANGE_TARGET": "main", "GIT_COMMIT": head}
        with open(os.path.join(d, "app", "x.py"), "w", encoding="utf-8") as fh:
            fh.write("x = 2\n")
        git(d, "rm", "-q", "docs/a.md")
        git(d, "commit", "-qam", "fix: use two, because one is too few")
        os.makedirs(os.path.join(d, "docs"), exist_ok=True)
        now = git(d, "rev-parse", "HEAD")
        out = run_ci([*args, "--base", base, "--head", now], env)
        self.assertNotIn("RISK-TOGETHER", "".join(map(str, out)))
        self.assertNotIn("nothing in docs/", "".join(map(str, out)))
        with open(os.path.join(d, "app", "x.py"), "w", encoding="utf-8") as fh:
            fh.write("x = 3\n")
        git(d, "commit", "-qam", "fix: use three, because two is too few")
        out = run_ci([*args, "--base", now, "--head", git(d, "rev-parse", "HEAD")], env)
        self.assertIn("nothing in docs/", "".join(map(str, out)))


class Outside(unittest.TestCase):
    def test_what_is_listed(self):
        diff = edit("src/billing/a.py") + edit("src/auth/b.py") + edit("package-lock.json", "a", "b") + \
            RENAME.format("src/auth/c.py", "src/billing/c.py")
        self.assertEqual(path_rules.outside(parse_diff(diff), ["src/billing/**"]),
                         ["package-lock.json (lockfile)", "src/auth/b.py", "src/auth/c.py"])

    def test_the_configuration_can_not_turn_it_off(self):
        cfg = _merge(DEFAULTS, {"rules": {"RISK-OUT-OF-SCOPE": "off"}, "suppress": [{"rule": "RISK-*"}]})
        r = ReviewEngine(cfg).review_diff(edit("src/auth/b.py"), extras={"outside": ["src/auth/b.py"]})
        self.assertIn("RISK-OUT-OF-SCOPE", {f.rule for f in r.findings})
        self.assertEqual(r.decision.value, "review")
        self.assertIn("RISK-OUT-OF-SCOPE", "".join(config_problems(cfg)))
        for gates in ({"review_on": "critical"}, {"mode": "observe"}, {"review_on": "critical", "mode": "observe"}):
            r = ReviewEngine(_merge(DEFAULTS, {"gates": gates})).review_diff(
                edit("src/auth/b.py"), title="fix: read the token once", description="One read is enough, and faster.",
                extras={"outside": ["src/auth/b.py"]})
            self.assertEqual((r.decision.value, r.stats["mode"]), ("review", "enforce"), gates)
            self.assertIn("RISK-OUT-OF-SCOPE [high, gates]", to_agent(r))


@needs_git
class AllowedPaths(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo({"src/billing/a.py": "x = 1\n", "src/auth/b.py": "y = 1\n"})[0]

    def cli(self, *globs: str, fmt: str = "agent") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["review", "--repo", self.repo, "--base", "main", "--format", fmt,
                         *(x for g in globs for x in ("--allowed-paths", g))])
        return code, out.getvalue(), err.getvalue()

    def mcp(self, *globs: str) -> str:
        return MCPServer(DEFAULTS).call_tool("review_git", {"repo": self.repo, "base": "main", "format": "json",
                                                            **({"allowed_paths": list(globs)} if globs else {})})

    def test_cli_and_mcp_agree(self):
        code, out, _ = self.cli("src/billing/**", fmt="json")
        want = "1 changed file is outside the paths allowed for this task: src/auth/b.py."
        self.assertEqual(code, 2)
        for text in (out, self.mcp("src/billing/**").split("\n\n", 1)[1]):
            self.assertEqual([f["message"] for p in json.loads(text)["pillars"] for f in p["findings"]
                              if f["rule"] == "RISK-OUT-OF-SCOPE"], [want])

    def test_untracked_files_count(self):
        with open(os.path.join(self.repo, "notes.txt"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        self.assertIn("notes.txt", self.cli("src/**")[1])

    def test_the_agent_is_told_to_undo_or_ask(self):
        self.assertIn("Undo the edits outside those paths, or ask the person", self.cli("src/billing/**")[1])

    def test_no_limit_no_mention(self):
        self.assertNotIn("SCOPE", self.cli()[1] + self.mcp())
        self.assertNotIn("SCOPE", self.cli("src/**")[1])

    def test_dropping_the_limit_does_not_look_like_a_fix(self):
        self.cli("src/billing/**")
        self.assertNotIn("fixed: RISK-OUT-OF-SCOPE", self.cli()[1])

    def test_an_empty_list_is_not_no_limit(self):
        for bad in ([], "", 0):
            with self.assertRaises(ToolError):
                MCPServer(DEFAULTS).call_tool("review_git", {"repo": self.repo, "base": "main", "allowed_paths": bad})

    def test_a_limit_that_can_not_work_is_an_error(self):
        for bad in ("src/biling/**", "src/{a,b}/", "", "../x", "/etc/passwd"):
            code, _, err = self.cli(bad)
            self.assertEqual(code, 3, bad)
            self.assertIn("allowed path", err)
            with self.assertRaises(ToolError):
                self.mcp(bad)


if __name__ == "__main__":
    unittest.main()
