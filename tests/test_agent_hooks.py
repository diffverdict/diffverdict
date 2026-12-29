"""One answer for coding agents: the CLI, the MCP tool and the hooks see the same change the same way, and Codex and Copilot are gated."""
from __future__ import annotations

import io
import json
import os
import subprocess
import unittest
from unittest import mock

from diffverdict import agent_hook, agent_review
from diffverdict.engine import ReviewEngine
from diffverdict.mcp_server import MCPServer
from tests.test_integrations import AUTH_PY, AUTH_TEST, GOOD_MSG, ROOT, SQLI_PHP, git, make_repo, needs_git, needs_integrations

BROAD = "def load(path):\n    try:\n        return open(path).read()\n    except Exception:\n        pass\n"
PUSH = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git push"}}


def run(payload: dict, agent: str = "claude", **env: str):
    out = io.StringIO()
    with mock.patch.dict(os.environ, env), mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), mock.patch("sys.stdout", out):
        for k in [k for k in os.environ if k.startswith("DIFFVERDICT_") and k not in env]:
            del os.environ[k]
        assert agent_hook.main(agent) == 0          # Copilot refuses the call on any other exit code
    return json.loads(out.getvalue()) if out.getvalue() else None


def review_repo() -> str:
    return make_repo({"app/auth/tokens.py": AUTH_PY, "tests/test_tokens.py": AUTH_TEST})[0]


@needs_git
class SameAnswerTests(unittest.TestCase):
    def test_cli_mcp_and_hook_report_the_same(self):
        d, _, _ = make_repo({"app/load.py": BROAD, "app/auth/tokens.py": AUTH_PY}, GOOD_MSG + "\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
        cli = subprocess.run(["python3", "-m", "diffverdict", "review", "--worktree", "--format", "json", "--no-fail"], cwd=d,
                             env={**os.environ, "PYTHONPATH": ROOT}, capture_output=True, text=True)
        cli = json.loads(cli.stdout)
        mcp = json.loads(MCPServer().call_tool("review_git", {"repo": d, "format": "json"}).split("\n\n", 1)[1])
        for key in ("decision", "score", "pillars"):
            self.assertEqual(cli[key], mcp[key], key)
        self.assertEqual(cli["stats"]["jit_risk"], mcp["stats"]["jit_risk"])
        self.assertEqual(mcp["stats"]["provenance"]["agents"], ["claude-code"])
        reason = run({**PUSH, "cwd": d})["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn(f"score: {cli['score']:.1f}/100", reason)
        self.assertIn("a person must decide", reason)

    def test_mcp_says_what_changed_since_the_last_run(self):
        d, _, _ = make_repo({"app/load.py": BROAD})
        self.assertNotIn("since last run", MCPServer().call_tool("review_git", {"repo": d}))
        with open(os.path.join(d, "app/load.py"), "w") as fh:
            fh.write("def load(path):\n    return open(path).read()\n")
        self.assertRegex(MCPServer().call_tool("review_git", {"repo": d}), r"since last run: fixed [1-9]")

    def test_uncommitted_work_is_not_blamed_for_a_missing_description(self):
        d, _, _ = make_repo({"a.py": "x = 1\n"})
        git(d, "checkout", "-q", "main")
        with open(os.path.join(d, "b.py"), "w") as fh:
            fh.write("y = 2\n")
        self.assertNotIn("DOC-", MCPServer().call_tool("review_git", {"repo": d}))


@needs_git
class PushTests(unittest.TestCase):
    def test_codex_cannot_ask_so_the_push_is_refused(self):
        d = review_repo()
        out = run({**PUSH, "cwd": d}, "codex")["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("needs a person's yes", out["permissionDecisionReason"])
        self.assertEqual(run({**PUSH, "cwd": d}, "codex", DIFFVERDICT_HOOK_ON_REVIEW="allow")["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_copilot_has_its_own_shape_and_may_send_arguments_as_text(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        for args in ({"command": "git push"}, json.dumps({"command": "git push"})):
            out = run({"toolName": "bash", "toolArgs": args, "cwd": d}, "copilot")
            self.assertEqual(out["permissionDecision"], "deny")
        self.assertIsNone(run({"toolName": "bash", "toolArgs": {"command": "ls"}, "cwd": d}, "copilot"))
        self.assertIsNone(run({"toolName": "view", "toolArgs": {"path": "x"}, "cwd": d}, "copilot"))
        self.assertEqual(run({"toolName": "bash", "toolArgs": {"command": "git push"}, "cwd": review_repo()}, "copilot")["permissionDecision"], "ask")

    def test_powershell_is_a_shell_too(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        self.assertEqual(run({**PUSH, "tool_name": "PowerShell", "cwd": d})["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_a_check_that_breaks_does_not_open_the_gate(self):
        with mock.patch.object(agent_hook, "_shell", side_effect=RuntimeError("boom")):
            for agent, want in (("claude", "ask"), ("codex", "deny")):
                out = run({**PUSH, "cwd": "."}, agent)["hookSpecificOutput"]
                self.assertEqual(out["permissionDecision"], want)
                self.assertIn("boom", out["permissionDecisionReason"])

    def test_ignore_comments_of_the_change_do_not_count(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP.replace("fetch();", "fetch(); // diffverdict: ignore SEC-SQLI")})
        self.assertEqual(run({**PUSH, "cwd": d})["hookSpecificOutput"]["permissionDecision"], "deny")


@needs_git
class GitHubToolTests(unittest.TestCase):
    def setUp(self):
        self.d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        git(self.d, "remote", "add", "origin", "git@github.com:acme/shop.git")

    def call(self, tool, **args):
        return run({"tool_name": f"mcp__github__{tool}", "tool_input": {"owner": "acme", "repo": "shop", **args}, "cwd": self.d})

    def test_opening_a_pull_request(self):
        out = self.call("create_pull_request", head="feature", base="main", title="Add product", body="x")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIsNone(self.call("create_pull_request", repo="other", head="feature", base="main", title="t"))
        self.assertIsNone(self.call("create_pull_request", repo="sho", head="feature", base="main", title="t"))

    def test_files_sent_without_git(self):
        git(self.d, "checkout", "-q", "main")
        files = [{"path": "public/p.php", "content": SQLI_PHP}, {"path": "README.md", "content": "# demo\n\nMore.\n"}]
        out = self.call("push_files", branch="x", message="Add page\n\nwhy", files=files)
        self.assertIn("public/p.php", out["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIsNotNone(self.call("create_or_update_file", branch="x", message="m", path="public/p.php", content=SQLI_PHP))
        self.assertIsNone(self.call("create_or_update_file", branch="x", message="docs: say more\n\nBecause people asked for it.", **files[1]))
        self.assertIsNone(self.call("get_file_contents", path="README.md"))


@needs_git
class StopTests(unittest.TestCase):
    ON = {"DIFFVERDICT_HOOK_ON_STOP": "1"}

    def stop(self, d, agent="claude", env=None, **more):
        return run({"hook_event_name": "Stop", "cwd": d, **more}, agent, **(self.ON if env is None else env))

    def test_it_sends_the_agent_back_once(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        self.assertIsNone(self.stop(d, env={}))                          # off unless asked for
        self.assertIsNone(self.stop(d, stop_hook_active=True))
        out = self.stop(d)
        self.assertEqual(out["decision"], "block")
        self.assertIn("SEC-SQLI", out["reason"])
        self.assertIsNone(self.stop(d))                                  # the same findings again: said once

    def test_it_leaves_a_persons_decision_alone(self):
        self.assertIsNone(self.stop(review_repo()))

    def test_copilot_names_the_event_differently(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        self.assertEqual(run({"stopReason": "end_turn", "cwd": d}, "copilot", **self.ON)["decision"], "block")

    def test_a_broken_check_lets_the_agent_finish(self):
        with mock.patch.object(agent_review, "branch", side_effect=RuntimeError("boom")):
            self.assertIsNone(self.stop(review_repo()))


@needs_integrations
class TemplateTests(unittest.TestCase):
    def test_the_copilot_file_never_fails_a_call(self):
        """Copilot refuses every tool call whose hook exits with an error, so a missing DiffVerdict must exit 0."""
        with open(os.path.join(ROOT, "integrations/copilot/diffverdict.json"), encoding="utf-8") as fh:
            hooks = json.load(fh)["hooks"]
        for event in ("preToolUse", "agentStop"):
            got = subprocess.run(["/bin/sh", "-c", hooks[event][0]["bash"]], input="{}", env={"PATH": "/nonexistent"}, capture_output=True, text=True)
            self.assertEqual((got.returncode, got.stdout), (0, ""))

    def test_the_commands_in_the_files_exist(self):
        from diffverdict.cli import build_parser
        for path, agent in (("codex/hooks.json", "codex"), ("copilot/diffverdict.json", "copilot")):
            with open(os.path.join(ROOT, "integrations", path), encoding="utf-8") as fh:
                self.assertIn(f"diffverdict hook --agent {agent}", fh.read())
            self.assertEqual(build_parser().parse_args(["hook", "--agent", agent]).agent, agent)


class ClaimTests(unittest.TestCase):
    ONLY_REMOVED = ("diff --git a/app/x.py b/app/x.py\n--- a/app/x.py\n+++ b/app/x.py\n@@ -1 +1,2 @@\n x = 1\n+y = 2\n"
                    "diff --git a/tests/test_x.py b/tests/test_x.py\n--- a/tests/test_x.py\n+++ b/tests/test_x.py\n@@ -1,3 +1 @@\n import x\n"
                    "-def test_a():\n-    assert x\n")

    def rules(self, description, diff=ONLY_REMOVED):
        return {f.rule for f in ReviewEngine().review_diff(diff, title="Set y", description=description).findings}

    def test_removed_tests_are_not_added_tests(self):
        self.assertIn("DOC-CLAIM-TESTS", self.rules("Added tests for every new path."))
        grew = self.ONLY_REMOVED.replace("@@ -1,3 +1 @@", "@@ -1,3 +1,3 @@") + "+def test_b():\n+    assert not x\n"
        self.assertNotIn("DOC-CLAIM-TESTS", self.rules("Added tests for every new path.", grew))

    def test_two_claims_in_one_sentence(self):
        self.assertLessEqual({"DOC-CLAIM-TESTS", "DOC-CLAIM-CHANGELOG"}, self.rules("Added tests for every new path and updated the changelog."))
        self.assertIn("DOC-CLAIM-CHANGELOG", self.rules("This sets y, adds a retry and updates the changelog."))
        for fine in ("If CI agrees, this sets y and updates the changelog.", "Sets y and updates the changelog parser.",
                     "We will set y and update the changelog."):
            self.assertNotIn("DOC-CLAIM-CHANGELOG", self.rules(fine), fine)


if __name__ == "__main__":
    unittest.main()
