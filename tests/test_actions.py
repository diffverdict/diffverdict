"""Verdict actions (`diffverdict ci --approve / --request-reviewers / --labels`): the planner in actions.py,
CODEOWNERS matching, and the forge calls against a local mock of the GitHub and GitLab APIs."""
from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(__file__))
from test_integrations import SQLI_PHP, ci_args, git, make_repo, needs_git  # noqa: E402

from diffverdict import actions, ci  # noqa: E402
from diffverdict.config import DEFAULTS  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.models import Decision  # noqa: E402

CLEAN = {"app/text.py": 'def slug(s: str) -> str:\n    """URL slug for a title."""\n    return s.lower().replace(" ", "-")\n',
         "tests/test_text.py": "from app.text import slug\n\n\ndef test_slug():\n    assert slug('A b') == 'a-b'\n"}
MSG = "feat: slug helper\n\nAdds a slug helper because the importer needs stable URLs. Closes #4."


def _write(d: str, files: dict[str, str]) -> None:
    for path, body in files.items():
        os.makedirs(os.path.join(d, os.path.dirname(path) or "."), exist_ok=True)
        with open(os.path.join(d, path), "w") as fh:
            fh.write(body)


def repo_with(base_files: dict[str, str], pr_files: dict[str, str], msg: str = MSG) -> tuple[str, str, str]:
    """`main` with base_files committed, a branch adding pr_files. Returns (dir, base, head)."""
    d, _, _ = make_repo({"seed.txt": "seed\n"})
    git(d, "checkout", "-q", "main")
    if base_files:
        _write(d, base_files)
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "base")
    base = git(d, "rev-parse", "HEAD")
    git(d, "checkout", "-q", "-b", "pr")
    _write(d, pr_files)
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", msg)
    return d, base, git(d, "rev-parse", "HEAD")


def _report(decision: str = "pass", risk: str = "low", adds: int = 20):
    r = ReviewEngine().review_diff("")
    r.decision, r.risk_level = Decision(decision), risk
    r.stats.update(additions=adds, deletions=0)
    return r


ACFG = {**DEFAULTS["actions"], "approve": True, "request_reviewers": True, "labels": True}


class PatternTests(unittest.TestCase):
    def test_codeowners_semantics(self):
        cases = [("*.py", "a/b/c.py", True), ("/docs/", "docs/x.md", True), ("/docs/", "src/docs/x.md", False),
                 ("docs/", "src/docs/x.md", True), ("apps/*/main.go", "apps/x/main.go", True),
                 ("apps/*/main.go", "apps/x/y/main.go", False), ("**/migrations/**", "db/migrations/1.sql", True),
                 ("**/migrations/**", "migrations/1.sql", True), (".github/", ".github/workflows/ci.yml", True),
                 ("CODEOWNERS", ".github/CODEOWNERS", True), ("Jenkinsfile", "Jenkinsfile.bak", False),
                 ("*", "anything/at/all", True), ("", "a", False)]
        for pattern, path, want in cases:
            self.assertEqual(actions.path_matches(path, pattern), want, (pattern, path))

    def test_last_match_wins_and_sections_are_skipped(self):
        text = ("# owners\n* @acme/everyone\n[Backend]\n/app/ @alice dev@example.com\n"
                "/app/auth/ @acme/security @bob\n/app/vendor/\n")
        rules = actions.parse_codeowners(text)
        self.assertEqual(actions.owners_for("README.md", rules), ["@acme/everyone"])
        self.assertEqual(actions.owners_for("app/x.py", rules), ["@alice"])          # email owner dropped
        self.assertEqual(actions.owners_for("app/auth/t.py", rules), ["@acme/security", "@bob"])
        self.assertEqual(actions.owners_for("app/vendor/lib.py", rules), [])          # un-owned


class PlanTests(unittest.TestCase):
    def test_pass_low_risk_is_approved_and_labelled(self):
        p = actions.plan(_report(), ["app/x.py"], ACFG, author_association="MEMBER")
        self.assertIs(p.approve, True)
        self.assertEqual(p.labels, ["diffverdict/pass", "diffverdict/risk-low", "diffverdict/size-s"])
        self.assertEqual(p.reviewers, [])           # reviewers are only requested on REVIEW

    def test_reasons_not_to_approve(self):
        for report, files, assoc, why in [
            (_report("review"), ["a.py"], "MEMBER", "decision is REVIEW"),
            (_report(risk="medium"), ["a.py"], "MEMBER", "risk is medium"),
            (_report(), [".github/workflows/ci.yml"], "MEMBER", "protected path"),
            (_report(), ["diffverdict.toml"], "OWNER", "protected path"),
            (_report(), ["a.py"], "FIRST_TIME_CONTRIBUTOR", "first time contributor"),
            (_report(), ["a.py"], "BOT", "bot"),
        ]:
            p = actions.plan(report, files, ACFG, author_association=assoc)
            self.assertIs(p.approve, False, why)      # False = withdraw any earlier approval
            self.assertIn(why, p.approve_reason)

    def test_risk_cap_and_any_author_are_configurable(self):
        cfg = {**ACFG, "approve_max_risk": "medium", "approve_authors": "any"}
        self.assertTrue(actions.plan(_report(risk="medium"), ["a.py"], cfg, author_association="NONE").approve)
        self.assertFalse(actions.plan(_report(risk="high"), ["a.py"], cfg).approve)

    def test_review_routes_to_codeowners_and_route_table(self):
        cfg = {**ACFG, "route": {"app/auth/": ["@acme/security"], "*.sql": "dba"}}
        owners = "* @acme/core\n/app/auth/ @carol @dave\n"
        p = actions.plan(_report("review"), ["app/auth/t.py", "db/1.sql"], cfg, codeowners=owners, author="carol")
        self.assertEqual(p.reviewers, ["@dave", "@acme/core", "@acme/security", "@dba"])   # author left out
        self.assertEqual(actions.split_owners(p.reviewers), (["dave", "dba"], ["core", "security"]))
        self.assertEqual(actions.plan(_report("review"), ["a.py"], {**cfg, "max_reviewers": 1},
                                      codeowners=owners).reviewers, ["@acme/core"])

    def test_off_by_default_and_observe_mode_only_labels(self):
        self.assertTrue(actions.plan(_report(), ["a.py"], DEFAULTS["actions"]).empty)
        p = actions.plan(_report("review"), ["a.py"], ACFG, codeowners="* @x", observe=True)
        self.assertFalse(p.approve)                  # an approval from before observe mode is withdrawn
        self.assertEqual(p.reviewers, [])
        self.assertIsNotNone(p.labels)

    def test_size_labels(self):
        self.assertEqual([actions.size_label(n) for n in (0, 9, 10, 49, 50, 249, 250, 999, 1000)],
                         ["xs", "xs", "s", "s", "m", "m", "l", "l", "xl"])


class FakeForge:
    """GitHub (`/repos/...`) and GitLab (`/projects/...`) endpoints the actions use."""

    def __init__(self):
        self.requests: list[tuple[str, str, object]] = []
        self.reviews: list[dict] = []
        self.labels: list[str] = ["bug", "diffverdict/fail", "diffverdict/risk-high"]
        self.gl_approved = False
        self.gl_mr = {"labels": ["diffverdict/review"], "reviewers": [{"id": 9}], "title": "t", "description": "d"}
        api = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _handle(self):
                n = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(n)) if n else None
                api.requests.append((self.command, self.path, data))
                code, obj = api.route(self.command, urllib.parse.urlsplit(self.path).path, data)
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _handle

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def route(self, method, p, data):
        if p.endswith("/comments") or p.endswith("/notes"):
            return (200, []) if method == "GET" else (201, {"id": 1})
        if p.endswith("/reviews"):
            if method == "GET":
                return 200, self.reviews
            self.reviews.append({"id": len(self.reviews) + 1, "state": "APPROVED", "body": data["body"],
                                 "commit_id": data["commit_id"]})
            return 200, self.reviews[-1]
        m = re.search(r"/reviews/(\d+)/dismissals$", p)
        if m:
            self.reviews[int(m.group(1)) - 1]["state"] = "DISMISSED"
            return 200, {}
        if p.endswith("/requested_reviewers"):
            return 201, {}
        if p.endswith("/labels"):
            if method == "GET":
                return 200, [{"name": n} for n in self.labels]
            self.labels += data["labels"]
            return 200, []
        m = re.search(r"/labels/(.+)$", p)
        if m and method == "DELETE":
            self.labels.remove(urllib.parse.unquote(m.group(1)))
            return 200, []
        if p == "/api/v4/user":
            return 200, {"id": 7}
        if p.endswith("/approvals"):
            return 200, {"approved_by": [{"user": {"id": 7}}] if self.gl_approved else []}
        if p.endswith("/approve"):
            self.gl_approved = True
            return 201, {}
        if p.endswith("/unapprove"):
            self.gl_approved = False
            return 201, {}
        if p == "/api/v4/users":
            return 200, [{"id": 42}]
        if re.search(r"/merge_requests/\d+$", p):
            if method == "PUT":
                self.gl_mr.setdefault("updates", []).append(data)
            return 200, self.gl_mr
        return 404, {}

    def calls(self, method=None):
        return [(m, urllib.parse.urlsplit(u).path) for m, u, _ in self.requests if method in (None, m)]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def run(argv, env):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ci.run(ci_args(*argv), env=env)
    return code, out.getvalue(), err.getvalue()


@needs_git
class GitHubActionTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeForge()
        self.tmp = tempfile.mkdtemp(prefix="dv-act-")

    def tearDown(self):
        self.api.close()

    def _env(self, base, head, assoc="MEMBER", login="erin"):
        event = os.path.join(self.tmp, "event.json")
        with open(event, "w") as fh:
            json.dump({"pull_request": {"number": 3, "title": "feat: token ttl helper",
                                        "body": "Adds a helper for token lifetimes because sessions need it.",
                                        "base": {"sha": base, "ref": "main"}, "head": {"sha": head},
                                        "author_association": assoc, "user": {"login": login, "type": "User"}}}, fh)
        return {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": event, "GITHUB_REPOSITORY": "acme/shop",
                "GITHUB_API_URL": self.api.url, "GITHUB_TOKEN": "t"}

    def test_pass_is_approved_once_and_labels_are_synced(self):
        d, base, head = repo_with({}, CLEAN)
        argv = ["--repo", d, "--no-annotations", "--approve", "--labels"]
        code, out, _ = run(argv, self._env(base, head))
        self.assertEqual(code, 0, out)
        self.assertIn("DiffVerdict: PASS", out)
        self.assertEqual(len(self.api.reviews), 1)
        self.assertEqual(self.api.reviews[0]["commit_id"], head)
        self.assertIn(ci.APPROVE_MARKER, self.api.reviews[0]["body"])
        self.assertEqual(sorted(self.api.labels), ["bug", "diffverdict/pass", "diffverdict/risk-low",
                                                   "diffverdict/size-xs"])
        run(argv, self._env(base, head))                 # a re-run on the same commit doesn't approve twice
        self.assertEqual(len(self.api.reviews), 1)

    def test_approval_is_withdrawn_when_a_push_stops_qualifying(self):
        d, base, head = repo_with({}, CLEAN)
        run(["--repo", d, "--no-annotations", "--approve"], self._env(base, head))
        self.assertEqual(self.api.reviews[0]["state"], "APPROVED")
        os.makedirs(os.path.join(d, "public"))
        with open(os.path.join(d, "public", "p.php"), "w") as fh:
            fh.write(SQLI_PHP)
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "feat: product page")
        head2 = git(d, "rev-parse", "HEAD")
        code, out, _ = run(["--repo", d, "--no-annotations", "--approve"], self._env(base, head2))
        self.assertEqual(code, 1)
        self.assertIn("approval withdrawn", out)
        self.assertEqual(self.api.reviews[0]["state"], "DISMISSED")
        self.assertIn(("PUT", "/repos/acme/shop/pulls/3/reviews/1/dismissals"), self.api.calls())

    def test_untrusted_author_is_not_approved(self):
        d, base, head = repo_with({}, CLEAN)
        _, out, _ = run(["--repo", d, "--no-annotations", "--approve"], self._env(base, head, "CONTRIBUTOR"))
        self.assertEqual(self.api.reviews, [])
        self.assertIn("no approval: the author is contributor", out)

    def test_review_requests_codeowners_from_the_base_branch(self):
        big = "".join(f"def f{i}(x):\n    return x + {i}\n\n" for i in range(200))   # large, untested: REVIEW
        d, base, head = repo_with({".github/CODEOWNERS": "* @acme/core\n/app/ @erin @frank\n"},
                                  {"app/big.py": big, ".github/CODEOWNERS": "* @mallory\n"})  # PR's edit ignored
        code, out, _ = run(["--repo", d, "--no-annotations", "--request-reviewers"], self._env(base, head))
        self.assertIn("DiffVerdict: REVIEW", out)
        req = [b for m, u, b in self.api.requests if u.endswith("/requested_reviewers")]
        self.assertEqual(req, [{"reviewers": ["frank"], "team_reviewers": ["core"]}])   # author erin left out

    def test_actions_never_change_the_exit_code(self):
        d, base, head = repo_with({}, CLEAN)
        env = {**self._env(base, head), "GITHUB_API_URL": "http://127.0.0.1:9"}   # nothing listens there
        code, out, _ = run(["--repo", d, "--no-annotations", "--no-comment", "--approve", "--labels"], env)
        self.assertEqual(code, 0)
        self.assertIn("could not update the approval", out)

    def test_config_from_base_branch_turns_actions_on(self):
        d, base, head = repo_with({"diffverdict.toml": "[actions]\nlabels = true\n"}, CLEAN)
        run(["--repo", d, "--no-annotations"], self._env(base, head))
        self.assertIn("diffverdict/pass", self.api.labels)

    def test_config_in_the_pr_itself_does_not_turn_actions_on(self):
        d, base, head = repo_with({}, {**CLEAN, "diffverdict.toml": "[actions]\napprove = true\n"})
        run(["--repo", d, "--no-annotations"], self._env(base, head))
        self.assertEqual(self.api.reviews, [])


@needs_git
class GitLabActionTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeForge()
        # `ci` on GitLab always writes a Code Quality report (default: the current directory)
        self.cq = os.path.join(tempfile.mkdtemp(prefix="dv-act-gl-"), "gl-code-quality-report.json")

    def tearDown(self):
        self.api.close()

    def _env(self, base, head):
        return {"GITLAB_CI": "true", "CI_MERGE_REQUEST_IID": "4", "CI_MERGE_REQUEST_DIFF_BASE_SHA": base,
                "CI_COMMIT_SHA": head, "CI_PROJECT_ID": "12", "CI_API_V4_URL": self.api.url + "/api/v4",
                "GITLAB_TOKEN": "t", "CI_MERGE_REQUEST_TARGET_BRANCH_NAME": "main", "GITLAB_USER_LOGIN": "erin"}

    def test_approve_and_relabel(self):
        d, base, head = repo_with({}, CLEAN)
        code, out, _ = run(["--repo", d, "--codequality", self.cq, "--approve", "--labels"], self._env(base, head))
        self.assertEqual(code, 0, out)
        self.assertTrue(self.api.gl_approved)
        self.assertIn(("POST", "/api/v4/projects/12/merge_requests/4/approve"), self.api.calls())
        update = self.api.gl_mr["updates"][-1]
        self.assertEqual(update["remove_labels"], "diffverdict/review")
        self.assertIn("diffverdict/pass", update["add_labels"])
        run(["--repo", d, "--codequality", self.cq, "--approve"], self._env(base, head))
        self.assertEqual(self.api.calls("POST").count(("POST", "/api/v4/projects/12/merge_requests/4/approve")), 1)

    def test_unapprove_on_fail(self):
        self.api.gl_approved = True
        d, base, head = repo_with({}, {"public/product.php": SQLI_PHP})
        code, out, _ = run(["--repo", d, "--codequality", self.cq, "--approve"], self._env(base, head))
        self.assertEqual(code, 1)
        self.assertFalse(self.api.gl_approved)
        self.assertIn("approval withdrawn", out)


if __name__ == "__main__":
    unittest.main()
