"""Tests for the integrations: CI runner (GitHub/GitLab), Code Quality reporter, git helpers,
MCP server (stdio + HTTP) and the Claude Code push hook. Stdlib only; uses temporary git
repositories and a local mock of the GitHub/GitLab REST APIs.
"""
from __future__ import annotations

import argparse
import atexit
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from diffverdict import ci, gitutil  # noqa: E402
from diffverdict.config import DEFAULTS  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.mcp_server import MCPServer, serve_stdio  # noqa: E402
from diffverdict.reporters import to_codequality  # noqa: E402

HOOK = os.path.join(ROOT, "integrations", "claude-code", "hooks", "pre_push_gate.py")
HAVE_GIT = shutil.which("git") is not None
needs_git = unittest.skipUnless(HAVE_GIT, "git is not installed (e.g. the slim Docker image)")
needs_integrations = unittest.skipUnless(os.path.exists(HOOK), "integrations/ not present (e.g. Docker image)")

SQLI_PHP = ('<?php\nfunction product($conn) {\n'
            '    return $conn->query("SELECT * FROM products WHERE id = " . $_GET["id"])->fetch();\n}\n')
AUTH_PY = 'def ttl(minutes: int) -> int:\n    """Token lifetime in seconds."""\n    return minutes * 60\n'
AUTH_TEST = "from app.auth.tokens import ttl\n\n\ndef test_ttl():\n    assert ttl(2) == 120\n"
GOOD_MSG = "feat: token ttl helper\n\nAdds a helper for token lifetimes because sessions need it. Closes #4."

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_NOSYSTEM": "1"}


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, "-c", "commit.gpgsign=false", *args], check=True,
                          capture_output=True, text=True, env=GIT_ENV).stdout.strip()


def make_repo(files: dict[str, str], message: str = GOOD_MSG) -> tuple[str, str, str]:
    """Repo with `main` (one commit) and a `feature` branch adding `files`. Returns (dir, base, head)."""
    d = tempfile.mkdtemp(prefix="dv-repo-")
    atexit.register(shutil.rmtree, d, True)
    git(d, "init", "-q", "-b", "main")
    with open(os.path.join(d, "README.md"), "w") as fh:
        fh.write("# demo\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "init")
    base = git(d, "rev-parse", "HEAD")
    git(d, "checkout", "-q", "-b", "feature")
    for path, body in files.items():
        os.makedirs(os.path.join(d, os.path.dirname(path)), exist_ok=True)
        with open(os.path.join(d, path), "w") as fh:
            fh.write(body)
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", message)
    return d, base, git(d, "rev-parse", "HEAD")


# -- mock GitHub / GitLab API -----------------------------------------------------------------
class MockAPI:
    def __init__(self, status: int = 200):
        self.status = status
        self.requests: list[dict] = []
        self.comments: list[dict] = []
        self.pull: dict | None = None        # what GET /pulls/<n> answers (GitHub, Gitea)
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
                api.requests.append({"method": self.command, "path": self.path,
                                     "headers": dict(self.headers), "body": data})
                if api.status != 200:
                    return self._reply(api.status, {"message": "nope"})
                path = self.path.split("?")[0]
                if self.command == "GET" and path.endswith(("/comments", "/notes")):
                    return self._reply(200, api.comments)
                if self.command == "GET" and "/merge_requests/" in path:
                    return self._reply(200, {"title": "feat: from api", "description": "Full description from the API."})
                if self.command == "GET" and "/pulls/" in path and api.pull is not None:
                    return self._reply(200, api.pull)
                if self.command == "POST":
                    c = {"id": len(api.comments) + 1, "body": data["body"]}
                    api.comments.append(c)
                    return self._reply(201, c)
                if self.command in ("PATCH", "PUT"):
                    cid = int(path.rstrip("/").rsplit("/", 1)[-1])
                    for c in api.comments:
                        if c["id"] == cid:
                            c["body"] = data["body"]
                    return self._reply(200, {"id": cid})
                return self._reply(404, {})

            do_GET = do_POST = do_PATCH = do_PUT = _handle

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def ci_args(*argv: str) -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ci.add_parser(ap.add_subparsers())
    return ap.parse_args(["ci", *argv])


def run_ci(argv: list[str], env: dict) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ci.run(ci_args(*argv), env=env)
    return code, out.getvalue(), err.getvalue()


# -- tests ------------------------------------------------------------------------------------
@needs_git
class GitUtilTests(unittest.TestCase):
    def test_option_injection_is_refused(self):
        for bad in ("--output=/tmp/x", "-p", "main...--exec=x", "a;b", ""):
            with self.assertRaises(gitutil.GitError):
                gitutil.diff_range(bad, ROOT)

    def test_worktree_diff_includes_untracked_files(self):
        d, _, _ = make_repo({"app/a.py": "A = 1\n"})
        with open(os.path.join(d, "app", "new.py"), "w") as fh:
            fh.write("B = 2\n")
        diff = gitutil.diff_against_worktree("main", d)
        self.assertIn("+++ b/app/a.py", diff)
        self.assertIn("+++ b/app/new.py", diff)
        self.assertEqual(gitutil.default_base(d), "main")


@needs_git
class CodeQualityTests(unittest.TestCase):
    def test_shape_and_severity(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        report = ReviewEngine(DEFAULTS).review_diff(gitutil.diff_range(f"{base}...{head}", d))
        items = json.loads(to_codequality(report))
        sqli = next(i for i in items if i["check_name"] == "SEC-SQLI")
        self.assertEqual(sqli["severity"], "blocker")
        self.assertEqual(sqli["location"], {"path": "public/product.php", "lines": {"begin": 3}})
        self.assertEqual(len(sqli["fingerprint"]), 64)
        self.assertTrue(all(i["location"]["path"] for i in items))  # PR-level findings are left out


@needs_git
class GitHubCITests(unittest.TestCase):
    def setUp(self):
        self.api = MockAPI()
        self.tmp = tempfile.mkdtemp(prefix="dv-gh-")

    def tearDown(self):
        self.api.close()

    def _env(self, base: str, head: str, token: str = "t0ken") -> dict:
        event = os.path.join(self.tmp, "event.json")
        with open(event, "w") as fh:
            json.dump({"pull_request": {"number": 7, "title": "feat: product lookup", "body": None,
                                        "base": {"sha": base}, "head": {"sha": head}}}, fh)
        return {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": event, "GITHUB_REPOSITORY": "acme/shop",
                "GITHUB_API_URL": self.api.url, "DIFFVERDICT_GITHUB_TOKEN": token,
                "GITHUB_OUTPUT": os.path.join(self.tmp, "out"), "GITHUB_STEP_SUMMARY": os.path.join(self.tmp, "sum")}

    def test_fail_comments_annotates_and_updates_on_rerun(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        env = self._env(base, head)
        code, out, _ = run_ci(["--repo", d], env)
        self.assertEqual(code, 1)
        self.assertIn("::error file=public/product.php,line=3,title=DiffVerdict SEC-SQLI::", out)
        with open(env["GITHUB_OUTPUT"]) as fh:
            self.assertIn("decision=fail", fh.read())
        with open(env["GITHUB_STEP_SUMMARY"]) as fh:
            self.assertIn("DiffVerdict: **FAIL**", fh.read())
        post = [r for r in self.api.requests if r["method"] == "POST"]
        self.assertEqual(post[0]["path"], "/repos/acme/shop/issues/7/comments")
        self.assertEqual(post[0]["headers"]["Authorization"], "Bearer t0ken")
        self.assertTrue(post[0]["body"]["body"].startswith(ci.MARKER))

        run_ci(["--repo", d], env)  # second push: edit the same comment instead of adding one
        self.assertEqual(len(self.api.comments), 1)
        self.assertEqual([r["method"] for r in self.api.requests if r["method"] != "GET"], ["POST", "PATCH"])

    def test_review_is_a_warning_by_default_and_fails_with_fail_on_review(self):
        d, base, head = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        env = self._env(base, head)
        code, out, _ = run_ci(["--repo", d, "--no-comment"], env)
        self.assertEqual(code, 0)
        self.assertIn("::warning title=DiffVerdict::DiffVerdict asks for a human review", out)
        self.assertEqual(run_ci(["--repo", d, "--no-comment", "--fail-on", "review"], env)[0], 2)
        self.assertEqual(run_ci(["--repo", d, "--no-comment", "--fail-on", "never"], env)[0], 0)
        self.assertEqual({(r["method"], r["path"]) for r in self.api.requests}, {("GET", "/repos/acme/shop/pulls/7")})

    def test_a_rerun_reads_the_title_and_description_of_now(self):
        d, base, head = make_repo({"app/a.py": '"""A."""\nA = 1\n'})
        env = self._env(base, head)
        with open(env["GITHUB_EVENT_PATH"]) as fh:
            event = json.load(fh)
        event["pull_request"].update(title="WIP: product lookup", body="Old text that was there when it was opened.")
        with open(env["GITHUB_EVENT_PATH"], "w") as fh:
            json.dump(event, fh)
        self.assertEqual(run_ci(["--repo", d, "--no-comment"], env)[0], 1)      # the API answers 404: the event counts
        self.api.pull = {"title": "feat: product lookup", "body": None}
        code, out, _ = run_ci(["--repo", d, "--no-comment"], env)
        self.assertEqual(code, 0)
        self.assertEqual(ci.github_context(env).description, "")                # emptied since the event
        with mock.patch("diffverdict.ci.urllib.request.OpenerDirector.open", side_effect=ConnectionResetError("gone")):
            self.assertEqual(ci.github_context(env).title, "WIP: product lookup")     # the event's title is kept
        self.api.pull = {"title": "feat: product lookup", "body": "New text."}
        self.assertEqual(ci.github_context(env).description, "New text.")

    def test_read_only_token_only_warns(self):
        self.api.status = 403
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        code, out, _ = run_ci(["--repo", d], self._env(base, head))
        self.assertEqual(code, 1)  # the gate still applies
        self.assertIn("could not post the report comment", out)

    def test_missing_history_is_explained(self):
        d, base, _ = make_repo({"a.py": "A = 1\n"})
        code, _, err = run_ci(["--repo", d], self._env(base, "0" * 40))
        self.assertEqual(code, 3)
        self.assertIn("fetch-depth: 0", err)

    def test_non_pr_event(self):
        env = self._env("a", "b")
        with open(env["GITHUB_EVENT_PATH"], "w") as fh:
            json.dump({"push": {}}, fh)
        self.assertEqual(run_ci(["--repo", ROOT], env)[0], 3)

    def test_no_ci_environment(self):
        self.assertEqual(run_ci([], {})[0], 3)


@needs_git
class GitLabCITests(unittest.TestCase):
    def setUp(self):
        self.api = MockAPI()
        self.tmp = tempfile.mkdtemp(prefix="dv-gl-")

    def tearDown(self):
        self.api.close()

    def _env(self, base: str, head: str, token: str = "glpat") -> dict:
        return {"GITLAB_CI": "true", "CI_MERGE_REQUEST_IID": "12", "CI_PROJECT_ID": "99",
                "CI_API_V4_URL": self.api.url + "/api/v4", "CI_MERGE_REQUEST_DIFF_BASE_SHA": base,
                "CI_COMMIT_SHA": head, "CI_MERGE_REQUEST_TITLE": "feat: token ttl helper",
                "CI_MERGE_REQUEST_DESCRIPTION": "trunc", "DIFFVERDICT_GITLAB_TOKEN": token}

    def test_review_exit_2_note_and_codequality(self):
        d, base, head = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        cq = os.path.join(self.tmp, "cq.json")
        code, out, _ = run_ci(["--repo", d, "--fail-on", "review", "--codequality", cq,
                               "--markdown", os.path.join(self.tmp, "dv.md")], self._env(base, head))
        self.assertEqual(code, 2)
        with open(cq) as fh:
            self.assertEqual(json.load(fh)[0]["check_name"], "RISK-SENSITIVE")
        paths = [(r["method"], r["path"].split("?")[0]) for r in self.api.requests]
        self.assertIn(("GET", "/api/v4/projects/99/merge_requests/12"), paths)
        self.assertIn(("POST", "/api/v4/projects/99/merge_requests/12/notes"), paths)
        headers = {k.lower(): v for k, v in self.api.requests[0]["headers"].items()}
        self.assertEqual(headers["private-token"], "glpat")
        self.assertIn("MR #12", out)

    def test_without_token_still_gates_and_writes_report(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            code, _, err = run_ci(["--repo", d], self._env(base, head, token=""))
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 1)
        self.assertIn("DIFFVERDICT_GITLAB_TOKEN", err)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "gl-code-quality-report.json")))
        self.assertEqual(self.api.requests, [])


class MCPTests(unittest.TestCase):
    def rpc(self, server: MCPServer, method: str, params: dict | None = None, mid: int = 1) -> dict:
        return server.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})

    def test_handshake_and_tools(self):
        s = MCPServer(DEFAULTS)
        init = self.rpc(s, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})["result"]
        self.assertEqual(init["protocolVersion"], "2025-03-26")
        self.assertEqual(self.rpc(s, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"],
                         "2025-06-18")
        self.assertIsNone(s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = [t["name"] for t in self.rpc(s, "tools/list")["result"]["tools"]]
        self.assertEqual(names, ["review_diff", "review_git"])
        self.assertEqual(self.rpc(s, "nope")["error"]["code"], -32601)
        self.assertEqual(self.rpc(s, "tools/call", {"name": "rm_rf"})["error"]["code"], -32602)
        self.assertEqual(json.loads(s.handle_raw("{not json"))["error"]["code"], -32700)

    @needs_git
    def test_review_diff(self):
        d, base, head = make_repo({"public/product.php": SQLI_PHP})
        diff = gitutil.diff_range(f"{base}...{head}", d)
        s = MCPServer(DEFAULTS)
        res = self.rpc(s, "tools/call", {"name": "review_diff", "arguments": {"diff": diff, "format": "summary"}})
        self.assertFalse(res["result"]["isError"])
        text = res["result"]["content"][0]["text"]
        self.assertIn("Decision: FAIL", text)
        self.assertIn("SEC-SQLI public/product.php:3", text)
        js = self.rpc(s, "tools/call", {"name": "review_diff", "arguments": {"diff": diff, "format": "json"}})
        self.assertEqual(json.loads(js["result"]["content"][0]["text"])["decision"], "fail")
        bad = self.rpc(s, "tools/call", {"name": "review_diff", "arguments": {"diff": ""}})
        self.assertTrue(bad["result"]["isError"])

    @needs_git
    def test_review_git_with_uncommitted_work(self):
        d, _, _ = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        with open(os.path.join(d, "public.php"), "w") as fh:  # untracked, uncommitted
            fh.write(SQLI_PHP)
        s = MCPServer(DEFAULTS)
        call = {"name": "review_git", "arguments": {"repo": d, "format": "summary"}}
        self.assertIn("Decision: FAIL", self.rpc(s, "tools/call", call)["result"]["content"][0]["text"])
        call["arguments"]["include_uncommitted"] = False
        self.assertIn("Decision: REVIEW", self.rpc(s, "tools/call", call)["result"]["content"][0]["text"])
        bad = self.rpc(s, "tools/call", {"name": "review_git", "arguments": {"repo": d, "base": "--output=/tmp/x"}})
        self.assertTrue(bad["result"]["isError"])

    def test_stdio_loop(self):
        lines = "\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        ]) + "\n"
        out = io.StringIO()
        with redirect_stderr(io.StringIO()):
            serve_stdio(DEFAULTS, stdin=io.StringIO(lines), stdout=out)
        replies = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2])

    def test_http_transport(self):
        from diffverdict.server import FastHTTPServer, make_handler
        os.environ["DIFFVERDICT_MCP_TOKEN"] = "s3cret"
        try:
            srv = FastHTTPServer(("127.0.0.1", 0), make_handler(DEFAULTS))
        finally:
            del os.environ["DIFFVERDICT_MCP_TOKEN"]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/mcp"

        def post(msg, **headers):
            req = urllib.request.Request(url, method="POST", data=json.dumps(msg).encode(),
                                         headers={"Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.read()

        try:
            auth = {"Authorization": "Bearer s3cret"}
            listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            self.assertEqual(post(listing)[0], 401)
            self.assertEqual(post(listing, Origin="https://evil.example", **auth)[0], 403)
            code, body = post(listing, **auth)
            self.assertEqual(code, 200)
            self.assertEqual([t["name"] for t in json.loads(body)["result"]["tools"]], ["review_diff"])
            self.assertEqual(post({"jsonrpc": "2.0", "method": "notifications/initialized"}, **auth)[0], 202)
            git_call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "review_git", "arguments": {"repo": "/"}}}
            self.assertEqual(json.loads(post(git_call, **auth)[1])["error"]["code"], -32602)
        finally:
            srv.shutdown()
            srv.server_close()


@needs_git
@needs_integrations
class ClaudeCodeHookTests(unittest.TestCase):
    def hook(self, cwd: str, command: str, tool: str = "Bash", **env: str) -> dict | None:
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": cwd,
                   "tool_input": {"command": command}}
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("DIFFVERDICT_", "CLAUDE_PLUGIN"))}
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True,
                           text=True, env={**clean, **env}, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def test_trigger_patterns(self):
        sys.path.insert(0, os.path.dirname(HOOK))
        from pre_push_gate import pr_text, triggered
        for cmd in ("git push", "git push -u origin feat", "git -C /x push", "git --no-pager push",
                    "npm test && git push origin HEAD", 'gh pr create --title "x"', "glab mr create"):
            self.assertTrue(triggered(cmd), cmd)
        for cmd in ("git status", "git log --grep=push", "gh pr view", "echo pushing", "git stash push"):
            self.assertFalse(triggered(cmd), cmd)
        self.assertEqual(pr_text('gh pr create --title "feat: x" --body "why"'), ("feat: x", "why"))

    def test_fail_denies_push(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        out = self.hook(d, "git push -u origin feature")["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("SEC-SQLI", out["permissionDecisionReason"])

    def test_review_asks_and_is_configurable(self):
        d, _, _ = make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})
        self.assertEqual(self.hook(d, "gh pr create --fill")["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertEqual(self.hook(d, "git push", DIFFVERDICT_HOOK_ON_REVIEW="allow")
                         ["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_silent_cases(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        self.assertIsNone(self.hook(d, "git status"))
        self.assertIsNone(self.hook(d, "git push", tool="Edit"))
        self.assertIsNone(self.hook(d, "git push", DIFFVERDICT_HOOK_DISABLE="1"))
        self.assertIsNone(self.hook(tempfile.mkdtemp(), "git push"))  # not a repository


@needs_integrations
class PackagingTests(unittest.TestCase):
    def test_plugin_manifests(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json")) as fh:
            plugin = json.load(fh)
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json")) as fh:
            market = json.load(fh)
        from diffverdict import __version__
        self.assertEqual(plugin["version"], __version__)
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        for key in ("skills", "hooks"):
            paths = plugin[key] if isinstance(plugin[key], list) else [plugin[key]]
            for p in paths:
                self.assertTrue(os.path.exists(os.path.join(ROOT, p)), p)
        with open(os.path.join(ROOT, plugin["hooks"])) as fh:
            self.assertIn("PreToolUse", json.load(fh)["hooks"])

    def test_skill_zip(self):
        sys.path.insert(0, os.path.join(ROOT, "integrations", "claude-ai-skill"))
        import zipfile
        from build import build
        out = build(__import__("pathlib").Path(tempfile.mkdtemp()) / "skill.zip")
        names = zipfile.ZipFile(out).namelist()
        self.assertIn("diffverdict/SKILL.md", names)
        self.assertIn("diffverdict/diffverdict/engine.py", names)
        self.assertFalse([n for n in names if "__pycache__" in n])


if __name__ == "__main__":
    unittest.main()
