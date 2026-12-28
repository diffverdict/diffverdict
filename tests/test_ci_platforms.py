"""Tests for the CI plugins beyond GitHub/GitLab: Bitbucket Pipelines (comment + Code Insights),
Azure Pipelines (PR thread + logging commands), Jenkins and CircleCI (forge taken from the PR URL),
Gitea/Forgejo Actions, the JUnit and rdjson reporters, the pre-commit modes of `diffverdict review`,
and consistency checks for the shipped templates. Stdlib only, against a local mock REST API.
"""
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
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
from test_integrations import (AUTH_PY, AUTH_TEST, ROOT, SQLI_PHP, ci_args, git, make_repo,  # noqa: E402
                               needs_git)

from diffverdict import ci, cli  # noqa: E402
from diffverdict.config import DEFAULTS  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.reporters import to_junit, to_rdjson  # noqa: E402

needs_templates = unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "integrations", "azure-devops")),
                                      "integrations/ not present (e.g. Docker image)")
SQLI_DIFF = (
    "diff --git a/public/product.php b/public/product.php\nnew file mode 100644\n"
    "--- /dev/null\n+++ b/public/product.php\n@@ -0,0 +1,4 @@\n"
    + "".join("+" + line + "\n" for line in SQLI_PHP.splitlines())
)


class ForgeAPI:
    """A tiny stand-in for the GitHub, Gitea, Bitbucket and Azure DevOps REST APIs."""

    def __init__(self):
        self.requests: list[dict] = []
        self.comments: list[dict] = []
        self.threads: list[dict] = []
        self.meta: dict = {}
        api = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self):
                n = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(n)) if n else None
                api.requests.append({"method": self.command, "url": self.path,
                                     "headers": {k.lower(): v for k, v in self.headers.items()}, "body": data})
                self._reply(*api.route(self.command, urllib.parse.urlsplit(self.path).path, data))

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _handle

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def route(self, method: str, p: str, data):
        bitbucket = "/pullrequests/" in p
        if p.endswith("/threads"):
            if method == "GET":
                return 200, {"value": self.threads}
            t = {"id": len(self.threads) + 1, "status": data["status"],
                 "comments": [{"id": 1, "content": data["comments"][0]["content"]}]}
            self.threads.append(t)
            return 200, t
        if "/threads/" in p and method == "PATCH":
            tid = int(re.search(r"/threads/(\d+)", p).group(1))
            t = self.threads[tid - 1]
            if "/comments/" in p:
                t["comments"][0]["content"] = data["content"]
            else:
                t["status"] = data["status"]
            return 200, t
        if "/reports/" in p:
            return 200, {}
        if p.endswith(("/comments", "/notes")):
            if method == "GET":
                if bitbucket:
                    return 200, {"values": [{"id": c["id"], "content": {"raw": c["body"]}} for c in self.comments]}
                return 200, self.comments
            body = data["content"]["raw"] if bitbucket else data["body"]
            self.comments.append({"id": len(self.comments) + 1, "body": body})
            return 201, self.comments[-1]
        if method in ("PATCH", "PUT") and re.search(r"/comments/\d+$", p):
            cid = int(p.rsplit("/", 1)[-1])
            self.comments[cid - 1]["body"] = data["content"]["raw"] if bitbucket else data["body"]
            return 200, self.comments[cid - 1]
        if method == "GET" and re.search(r"/(pulls|pullrequests|pullRequests|merge_requests)/\d+$", p):
            return 200, self.meta
        return 404, {}

    def calls(self, method: str | None = None) -> list[tuple[str, str]]:
        return [(r["method"], urllib.parse.urlsplit(r["url"]).path) for r in self.requests
                if method in (None, r["method"])]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def run_ci(argv: list[str], env: dict) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ci.run(ci_args(*argv), env=env)
    return code, out.getvalue(), err.getvalue()


class _APITest(unittest.TestCase):
    def setUp(self):
        self.api = ForgeAPI()
        self.tmp = tempfile.mkdtemp(prefix="dv-ci-")

    def tearDown(self):
        self.api.close()


# -- detection --------------------------------------------------------------------------------
class DetectionTests(unittest.TestCase):
    def test_detect_platform(self):
        cases = {"github": {"GITHUB_ACTIONS": "true"}, "gitlab": {"GITLAB_CI": "true"},
                 "bitbucket": {"BITBUCKET_BUILD_NUMBER": "4"}, "azure": {"TF_BUILD": "True"},
                 "circleci": {"CIRCLECI": "true"}, "jenkins": {"JENKINS_URL": "https://ci/"}}
        for want, env in cases.items():
            self.assertEqual(ci.detect_platform(env), want)
        self.assertIsNone(ci.detect_platform({}))

    def test_forge_from_url(self):
        f = ci.forge_from_url
        self.assertEqual(f("https://github.com/acme/shop/pull/7"),
                         ("github", "https://api.github.com", "acme/shop", "7"))
        self.assertEqual(f("https://ghe.corp/acme/shop/pull/7")[1], "https://ghe.corp/api/v3")
        self.assertEqual(f("https://gitlab.com/grp/sub/proj/-/merge_requests/5"),
                         ("gitlab", "https://gitlab.com/api/v4", "grp/sub/proj", "5"))
        self.assertEqual(f("https://bitbucket.org/ws/repo/pull-requests/3"),
                         ("bitbucket", ci.BITBUCKET_API, "ws/repo", "3"))
        self.assertEqual(f("https://gitea.corp/acme/shop/pulls/9"),
                         ("gitea", "https://gitea.corp/api/v1", "acme/shop", "9"))
        for bad in ("", "not a url", "https://github.com/acme/shop", "ftp://x/a/b/pull/1"):
            self.assertIsNone(f(bad))


# -- Bitbucket --------------------------------------------------------------------------------
@needs_git
class BitbucketTests(_APITest):
    def _env(self, head: str, **extra) -> dict:
        return {"BITBUCKET_BUILD_NUMBER": "12", "BITBUCKET_PR_ID": "3", "BITBUCKET_WORKSPACE": "acme",
                "BITBUCKET_REPO_SLUG": "shop", "BITBUCKET_COMMIT": head, "BITBUCKET_PR_DESTINATION_BRANCH": "main",
                "DIFFVERDICT_BITBUCKET_API": self.api.url + "/2.0", **extra}

    def test_comment_and_code_insights_with_token(self):
        d, _, head = make_repo({"public/product.php": SQLI_PHP})
        self.api.meta = {"title": "feat: product lookup", "description": "Adds the product endpoint."}
        env = self._env(head, DIFFVERDICT_BITBUCKET_TOKEN="bbtok")
        code, out, _ = run_ci(["--repo", d], env)
        self.assertEqual(code, 1)
        self.assertIn("on bitbucket PR #3", out)
        report = f"/2.0/repositories/acme/shop/commit/{head}/reports/diffverdict"
        calls = self.api.calls()
        self.assertIn(("GET", "/2.0/repositories/acme/shop/pullrequests/3"), calls)
        self.assertIn(("PUT", report), calls)
        self.assertIn(("POST", report + "/annotations"), calls)
        self.assertIn(("POST", "/2.0/repositories/acme/shop/pullrequests/3/comments"), calls)
        put = next(r for r in self.api.requests if r["method"] == "PUT")
        self.assertEqual(put["headers"]["authorization"], "Bearer bbtok")
        self.assertEqual(put["body"]["result"], "FAILED")
        anns = next(r["body"] for r in self.api.requests if r["url"].endswith("/annotations"))
        sqli = next(a for a in anns if a["summary"].startswith("SEC-SQLI"))
        self.assertEqual((sqli["path"], sqli["line"], sqli["severity"], sqli["annotation_type"]),
                         ("public/product.php", 3, "CRITICAL", "VULNERABILITY"))
        self.assertTrue(self.api.comments[0]["body"].startswith(ci.MARKER))

        run_ci(["--repo", d], env)   # next push edits the same comment
        self.assertEqual(len(self.api.comments), 1)
        self.assertIn(("PUT", "/2.0/repositories/acme/shop/pullrequests/3/comments/1"), self.api.calls())

    def test_without_token_uses_pipelines_proxy_and_skips_comment(self):
        d, _, head = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        env = self._env(head, DIFFVERDICT_BITBUCKET_PROXY=self.api.url)
        code, out, err = run_ci(["--repo", d], env)
        self.assertEqual(code, 0)           # REVIEW is a warning by default
        self.assertIn("DIFFVERDICT_BITBUCKET_TOKEN", err)
        put = next(r for r in self.api.requests if r["method"] == "PUT")
        self.assertTrue(put["url"].startswith("http://api.bitbucket.org/2.0/repositories/acme/shop/commit/"))
        self.assertNotIn("authorization", put["headers"])
        self.assertEqual(put["body"]["result"], "PASSED")
        self.assertEqual(self.api.comments, [])
        self.assertEqual(run_ci(["--repo", d, "--fail-on", "review", "--no-insights"], env)[0], 2)

    def test_not_a_pr_pipeline(self):
        code, _, err = run_ci(["--repo", ROOT], {"BITBUCKET_BUILD_NUMBER": "1"})
        self.assertEqual(code, 3)
        self.assertIn("pull-requests:", err)


# -- Azure Pipelines --------------------------------------------------------------------------
@needs_git
class AzureTests(_APITest):
    def _env(self, head: str, **extra) -> dict:
        return {"TF_BUILD": "True", "SYSTEM_PULLREQUEST_PULLREQUESTID": "41", "BUILD_REPOSITORY_PROVIDER": "TfsGit",
                "SYSTEM_PULLREQUEST_TARGETBRANCH": "refs/heads/main", "SYSTEM_PULLREQUEST_SOURCECOMMITID": head,
                "SYSTEM_COLLECTIONURI": self.api.url + "/acme/", "SYSTEM_TEAMPROJECT": "Web Shop",
                "BUILD_REPOSITORY_ID": "r-1", "SYSTEM_ACCESSTOKEN": "azt",
                "AGENT_TEMPDIRECTORY": self.tmp, **extra}

    def test_review_thread_logging_commands_and_resolution(self):
        d, _, head = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        self.api.meta = {"title": "feat: token ttl helper", "description": "Adds a helper because sessions need it."}
        env = self._env(head)
        code, out, _ = run_ci(["--repo", d], env)
        self.assertEqual(code, 0)
        self.assertIn("##vso[task.logissue type=error;sourcepath=app/auth/tokens.py;", out)
        self.assertIn(f"##vso[task.uploadsummary]{os.path.join(self.tmp, 'diffverdict.md')}", out)
        self.assertIn("##vso[task.setvariable variable=decision;isOutput=true]review", out)
        self.assertIn("##vso[task.complete result=SucceededWithIssues;]", out)
        base = "/acme/Web%20Shop/_apis/git/repositories/r-1/pullRequests/41"
        self.assertIn(("GET", base), self.api.calls())
        self.assertIn(("POST", base + "/threads"), self.api.calls())
        req = next(r for r in self.api.requests if r["method"] == "POST")
        self.assertIn("api-version=7.1", req["url"])
        self.assertEqual(req["headers"]["authorization"], "Bearer azt")
        self.assertEqual(self.api.threads[0]["status"], 1)    # active

        # the PR is fixed: the same thread is edited and resolved
        git(d, "checkout", "-q", "main")
        git(d, "checkout", "-q", "-b", "docs")
        with open(os.path.join(d, "README.md"), "a") as fh:
            fh.write("More docs.\n")
        git(d, "commit", "-qam", "docs: explain setup\n\nDocuments the setup because people asked.")
        code, out, _ = run_ci(["--repo", d], self._env(git(d, "rev-parse", "HEAD")))
        self.assertEqual(code, 0)
        self.assertNotIn("task.complete", out)
        self.assertEqual(len(self.api.threads), 1)
        self.assertEqual(self.api.threads[0]["status"], 2)    # fixed

    def test_fail_exits_1_and_github_repos_use_the_github_api(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        self.api.meta = {"title": "feat: lookup", "body": "Adds lookup.", "base": {"sha": base, "ref": "main"}}
        env = self._env(head, BUILD_REPOSITORY_PROVIDER="GitHub", SYSTEM_PULLREQUEST_PULLREQUESTNUMBER="8",
                        BUILD_REPOSITORY_URI=self.api.url + "/acme/shop", DIFFVERDICT_GITHUB_TOKEN="ghp")
        code, out, _ = run_ci(["--repo", d], env)
        self.assertEqual(code, 1)
        self.assertNotIn("task.complete", out)
        self.assertIn(("POST", "/api/v3/repos/acme/shop/issues/8/comments"), self.api.calls())


# -- Jenkins / CircleCI -----------------------------------------------------------------------
@needs_git
class JenkinsCircleTests(_APITest):
    def test_jenkins_pr_comments_on_github_and_writes_junit(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        self.api.meta = {"title": "feat: lookup", "body": "Adds a lookup.", "base": {"sha": base, "ref": "main"}}
        junit = os.path.join(self.tmp, "junit.xml")
        env = {"JENKINS_URL": "https://ci/", "CHANGE_ID": "7", "CHANGE_TARGET": "main", "GIT_COMMIT": head,
               "CHANGE_TITLE": "feat: lookup", "CHANGE_URL": self.api.url + "/acme/shop/pull/7",
               "DIFFVERDICT_GITHUB_TOKEN": "ghp"}
        code, out, _ = run_ci(["--repo", d, "--junit", junit], env)
        self.assertEqual(code, 1)
        self.assertIn("on jenkins PR #7", out)
        self.assertIn(("GET", "/api/v3/repos/acme/shop/pulls/7"), self.api.calls())
        self.assertIn(("POST", "/api/v3/repos/acme/shop/issues/7/comments"), self.api.calls())
        suite = ET.parse(junit).getroot().find("testsuite")
        self.assertGreater(int(suite.get("failures")), 0)
        self.assertTrue(any(tc.get("file") == "public/product.php" for tc in suite.iter("testcase")))

    def test_jenkins_without_pr_needs_a_base(self):
        d, _, head = make_repo({"a.py": "A = 1\n"})
        env = {"JENKINS_URL": "https://ci/", "GIT_COMMIT": head}
        code, _, err = run_ci(["--repo", d], env)
        self.assertEqual(code, 3)
        self.assertIn("--base", err)
        self.assertNotEqual(run_ci(["--repo", d, "--base", "main"], env)[0], 3)

    def test_circleci_base_branch_fallback_and_unknown_forge(self):
        d, _, head = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        env = {"CIRCLECI": "true", "CIRCLE_SHA1": head}
        code, out, err = run_ci(["--repo", d, "--base-branch", "main", "--fail-on", "review"], env)
        self.assertEqual(code, 2)
        self.assertIn("main...", out)
        self.assertEqual(self.api.requests, [])

    def test_missing_target_branch_explains_fetch(self):
        d, _, head = make_repo({"a.py": "A = 1\n"})
        env = {"JENKINS_URL": "https://ci/", "CHANGE_ID": "2", "CHANGE_TARGET": "release", "GIT_COMMIT": head}
        code, _, err = run_ci(["--repo", d], env)
        self.assertEqual(code, 3)
        self.assertIn("git fetch origin <target branch>", err)


# -- Gitea / Forgejo --------------------------------------------------------------------------
@needs_git
class GiteaTests(_APITest):
    def test_gitea_actions_use_token_auth(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        event = os.path.join(self.tmp, "event.json")
        with open(event, "w") as fh:
            json.dump({"pull_request": {"number": 5, "title": "feat: x", "body": "y",
                                        "base": {"sha": base, "ref": "main"}, "head": {"sha": head}}}, fh)
        env = {"GITHUB_ACTIONS": "true", "GITEA_ACTIONS": "true", "GITHUB_EVENT_PATH": event,
               "GITHUB_REPOSITORY": "acme/shop", "GITHUB_API_URL": self.api.url + "/api/v1", "GITHUB_TOKEN": "gt"}
        self.assertEqual(run_ci(["--repo", d, "--no-annotations"], env)[0], 1)
        self.assertEqual({r["headers"]["authorization"] for r in self.api.requests}, {"token gt"})
        self.assertIn("limit=50", next(r["url"] for r in self.api.requests if "/comments" in r["url"]))
        self.assertIn(("POST", "/api/v1/repos/acme/shop/issues/5/comments"), self.api.calls())


# -- reporters --------------------------------------------------------------------------------
class ReporterTests(unittest.TestCase):
    def setUp(self):
        self.report = ReviewEngine(DEFAULTS).review_diff(SQLI_DIFF, title="feat: lookup", description="Adds it.")

    def test_junit(self):
        root = ET.fromstring(to_junit(self.report))
        suite = root.find("testsuite")
        cases = list(suite.iter("testcase"))
        self.assertEqual(int(suite.get("tests")), len(cases))
        self.assertEqual(int(suite.get("failures")), sum(tc.find("failure") is not None for tc in cases))
        gate = cases[0]
        self.assertTrue(gate.get("name").startswith("gate: FAIL"))
        sqli = next(tc for tc in cases if tc.get("name").startswith("SEC-SQLI"))
        self.assertEqual((sqli.get("file"), sqli.get("line")), ("public/product.php", "3"))
        self.assertEqual(sqli.find("failure").get("type"), "critical")

    def test_rdjson(self):
        doc = json.loads(to_rdjson(self.report))
        self.assertEqual(doc["source"]["name"], "diffverdict")
        sqli = next(x for x in doc["diagnostics"] if x["code"]["value"] == "SEC-SQLI")
        self.assertEqual(sqli["severity"], "ERROR")
        self.assertEqual(sqli["location"], {"path": "public/product.php", "range": {"start": {"line": 3}}})
        self.assertTrue(all(x["location"]["path"] for x in doc["diagnostics"]))


# -- pre-commit modes -------------------------------------------------------------------------
@needs_git
class PreCommitTests(unittest.TestCase):
    def _review(self, d: str, *argv: str, env: dict | None = None) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.dict(os.environ, env or {}), redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cli.main(["review", "--repo", d, "--format", "json", *argv])
        return code, out.getvalue()

    def test_staged_reviews_the_index_only(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        with open(os.path.join(d, "public.php"), "w") as fh:
            fh.write(SQLI_PHP)
        git(d, "add", "public.php")
        with open(os.path.join(d, "unstaged.py"), "w") as fh:
            fh.write("B = 2\n")
        code, out = self._review(d, "--staged", "--fail-on", "fail")
        self.assertEqual(code, 1)
        report = json.loads(out)
        rules = {f["rule"] for p in report["pillars"] for f in p["findings"]}
        self.assertIn("SEC-SQLI", rules)
        self.assertFalse(rules & {"DOC-NO-TITLE", "DOC-NO-DESC"})   # no PR text yet: not a finding
        self.assertEqual(report["stats"]["files"], 1)

    def test_fail_on_controls_review_exit(self):
        d, _, _ = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        self.assertEqual(self._review(d, "--git", "main...feature")[0], 2)
        self.assertEqual(self._review(d, "--git", "main...feature", "--fail-on", "fail")[0], 0)
        self.assertEqual(self._review(d, "--git", "main...feature", "--no-fail")[0], 0)

    def test_pre_push_range(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        env = {"PRE_COMMIT_FROM_REF": base, "PRE_COMMIT_TO_REF": head}
        self.assertEqual(self._review(d, "--pre-push", "--fail-on", "fail", env=env)[0], 1)
        # a new branch (remote sha all zeros) falls back to <default base>...HEAD
        env = {"PRE_COMMIT_FROM_REF": "0" * 40, "PRE_COMMIT_TO_REF": head, "DIFFVERDICT_BASE": "main"}
        self.assertEqual(self._review(d, "--pre-push", "--fail-on", "fail", env=env)[0], 1)

    def test_triple_dot_range_reads_the_head_commit_message(self):
        d, _, _ = make_repo({"a.py": '"""A."""\nA = 1\n'})
        report = json.loads(self._review(d, "--git", "main...feature")[1])
        doc = next(p for p in report["pillars"] if p["name"] == "documentation")
        self.assertNotIn("DOC-NO-TITLE", {f["rule"] for f in doc["findings"]})


# -- shipped templates ------------------------------------------------------------------------
@needs_templates
class TemplateTests(unittest.TestCase):
    FILES = ["integrations/bitbucket/bitbucket-pipelines.yml", "integrations/azure-devops/diffverdict.yml",
             "integrations/jenkins/vars/diffverdict.groovy", "integrations/circleci/orb.yml",
             "integrations/gitlab/diffverdict.gitlab-ci.yml", "action.yml", ".pre-commit-hooks.yaml"]

    # flags in the templates that belong to pip, git or `agenteval run`, not to diffverdict
    OTHER_TOOLS = {"--quiet", "--disable-pip-version-check", "--user", "--no-tags",
                   "--agent", "--name", "--out", "--trials", "--judge", "--workers"}

    def _flags(self, subcommand: str) -> set[str]:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main([subcommand, "--help"])
        return set(re.findall(r"--[a-z][a-z-]+", out.getvalue()))

    def test_templates_only_use_flags_that_exist(self):
        known = self._flags("ci") | self._flags("review") | self.OTHER_TOOLS
        for rel in self.FILES:
            with open(os.path.join(ROOT, rel)) as fh:
                code = "\n".join(line for line in fh if not line.lstrip().startswith(("#", "//")))
            used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", code))
            self.assertFalse(used - known, f"{rel} uses flags DiffVerdict doesn't have")

    def test_pre_commit_hooks(self):
        with open(os.path.join(ROOT, ".pre-commit-hooks.yaml")) as fh:
            text = fh.read()
        ids = re.findall(r"^- id: (\S+)", text, re.M)
        self.assertEqual(ids, ["diffverdict", "diffverdict-push"])
        for entry in re.findall(r"^\s+entry: (.+)$", text, re.M):
            argv = entry.split()
            self.assertEqual(argv[:2], ["diffverdict", "review"])
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                # parse only: an unknown flag would exit 2 here
                with mock.patch.object(cli, "cmd_review", return_value=0):
                    self.assertEqual(cli.main(argv[1:]), 0)


class PrUrlTests(unittest.TestCase):
    def test_every_forge_sends_a_pr_url(self):
        """A server recognises a pull request by its URL: without one, every push would look like a new PR."""
        def url(platform, forge, env, project="acme/web", number="7"):
            return ci._pr_url(ci.CIContext(platform=platform, base="b", head="h", title="", description="",
                                           number=number, project=project, api_url="", token="", forge=forge), env)
        self.assertEqual(url("github", "github", {}), "https://github.com/acme/web/pull/7")
        self.assertEqual(url("github", "github", {"GITHUB_SERVER_URL": "https://ghe.test"}), "https://ghe.test/acme/web/pull/7")
        self.assertEqual(url("github", "gitea", {"GITHUB_SERVER_URL": "https://git.test/"}), "https://git.test/acme/web/pulls/7")
        self.assertEqual(url("github", "gitea", {}), "")           # never guess github.com for a Gitea repository
        self.assertEqual(url("gitlab", "gitlab", {"CI_MERGE_REQUEST_PROJECT_URL": "https://gitlab.com/a/b"}, project="42"),
                         "https://gitlab.com/a/b/-/merge_requests/7")
        self.assertEqual(url("bitbucket", "bitbucket", {}), "https://bitbucket.org/acme/web/pull-requests/7")
        self.assertEqual(url("azure", "azure", {"BUILD_REPOSITORY_URI": "https://org@dev.azure.com/org/p/_git/web"}, project="id"),
                         "https://dev.azure.com/org/p/_git/web/pullrequest/7")
        self.assertEqual(url("azure", "github", {}), "https://github.com/acme/web/pull/7")
        self.assertEqual(url("jenkins", "gitlab", {"CHANGE_URL": "https://gl.test/a/b/-/merge_requests/7"}),
                         "https://gl.test/a/b/-/merge_requests/7")
        self.assertEqual(url("circleci", "github", {"CIRCLE_PULL_REQUESTS": "https://github.com/a/b/pull/3,x"}),
                         "https://github.com/a/b/pull/3")


if __name__ == "__main__":
    unittest.main()
