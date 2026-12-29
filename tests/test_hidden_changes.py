"""A change can't hide itself from its own review (decision 0028), and CI reviews the right commits."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_ci_platforms import SQLI_DIFF, _APITest, needs_templates, run_ci  # noqa: E402
from test_integrations import HOOK, git, make_repo, needs_git  # noqa: E402

from diffverdict import gitutil  # noqa: E402
from diffverdict.config import ConfigError, parse_config  # noqa: E402
from diffverdict.diff_parser import parse_diff  # noqa: E402
from diffverdict.mcp_server import MCPServer, ToolError  # noqa: E402

EVAL = "def f(a):\n    return eval(a)\n"


def write(d: str, path: str, body: str | bytes) -> None:
    os.makedirs(os.path.dirname(os.path.join(d, path)) or d, exist_ok=True)
    with open(os.path.join(d, path), "wb") as fh:
        fh.write(body if isinstance(body, bytes) else body.encode())


def commit(d: str, message: str, files: dict) -> str:
    for path, body in files.items():
        write(d, path, body)
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", message)
    return git(d, "rev-parse", "HEAD")


def rules(d: str, base: str = "main", **args) -> set[str]:
    out = json.loads(MCPServer().call_tool("review_git", {"repo": d, "base": base, "format": "json", **args}).split("\n\n", 1)[1])
    return {f["rule"] for p in out["pillars"] for f in p["findings"]}


@needs_git
class AttributeTests(unittest.TestCase):
    def test_marks_in_the_change_do_not_hide_it(self):
        for mark in ("*.py -diff", "*.py binary", "src/** diff=x"):
            d, _, _ = make_repo({"src/a.py": EVAL, ".gitattributes": mark + "\n"})
            if "=" in mark:
                git(d, "config", "diff.x.binary", "true")
            for kw in ({}, {"include_uncommitted": False}):
                self.assertIn("SEC-EVAL", rules(d, **kw), (mark, kw))

    def test_uncommitted_and_private_marks(self):
        d, _, _ = make_repo({"src/a.py": "x = 1\n"})
        write(d, "src/b.py", EVAL)
        write(d, ".gitattributes", "*.py -diff\n")
        self.assertIn("SEC-EVAL", rules(d))
        os.remove(os.path.join(d, ".gitattributes"))
        write(d, ".git/info/attributes", "*.py -diff\n")
        self.assertIn("SEC-EVAL", rules(d))

    def test_a_deleted_test_is_seen(self):
        d, _, _ = make_repo({"src/a.py": "x = 1\n"})
        git(d, "checkout", "-q", "main")
        commit(d, "test", {"tests/test_a.py": "def test_a():\n    assert f() == 1\n"})
        git(d, "checkout", "-q", "-b", "drop")
        os.remove(os.path.join(d, "tests/test_a.py"))
        commit(d, "drop", {".gitattributes": "tests/** -diff\n"})
        diff = gitutil.diff_range("main...HEAD", d)
        self.assertEqual(len(next(f for f in parse_diff(diff) if f.path == "tests/test_a.py").removed), 2)

    def test_marks_of_the_base_branch_count(self):
        d, _, _ = make_repo({"x.txt": "x\n"})
        git(d, "checkout", "-q", "main")
        commit(d, "attrs", {".gitattributes": "gen/** -diff\n*.dat2 -diff\n"})
        git(d, "checkout", "-q", "-b", "later")
        commit(d, "generated", {"gen/a.dat2": "a\n", "gen/b.py": EVAL})
        self.assertTrue(all(f.is_binary for f in parse_diff(gitutil.diff_range("main...HEAD", d))))

    def test_real_binaries_stay_binary_and_a_null_byte_hides_no_code(self):
        d, _, _ = make_repo({"x.txt": "x\n"})
        commit(d, "b", {"logo.png": bytes(range(256)) * 20, "clip.ts": bytes(range(8)) * 900,
                        "src/a.js": b"// \0 " + b"x" * 300 + b"\neval(req.body.code)\n"})
        files = {f.path: f for f in parse_diff(gitutil.diff_range("main...HEAD", d))}
        self.assertTrue(files["logo.png"].is_binary and files["clip.ts"].is_binary)
        self.assertFalse(files["src/a.js"].is_binary)

    def test_line_ends_inside_a_line(self):
        for end in ("\r", "\x0c", "\x0b", "\x85", "\u2028"):
            d, _, _ = make_repo({"x.txt": "x\n"})
            commit(d, "b", {"src/a.py": f"# a{end}b{end}c{end}d\n\n\n" + EVAL})
            self.assertIn("SEC-EVAL", rules(d), repr(end))
        added = parse_diff("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1,2 @@\n x\n+# note\r eval(y)\n")[0].added
        self.assertEqual([(ln.number, ln.text) for ln in added], [(2, "# note"), (2, " eval(y)")])

    def test_windows_line_ends(self):
        f, = parse_diff("diff --git a/a.py b/a.py\r\n--- a/a.py\r\n+++ b/a.py\r\n@@ -1 +1,2 @@\r\n x\r\n+y = 1\r\n")
        self.assertEqual((f.path, [ln.text for ln in f.added]), ("a.py", ["y = 1"]))


@needs_git
class SettingsTests(unittest.TestCase):
    OFF = '[rules]\nSEC-EVAL = "off"\n[ignore]\npaths = ["src/*"]\n'

    def hook(self, d: str) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DIFFVERDICT_", "CLAUDE_PLUGIN"))}
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(
            {"tool_name": "Bash", "cwd": d, "tool_input": {"command": "git push"}}), capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else {}

    def test_an_agents_own_settings_do_not_count(self):
        for toml in (self.OFF, "broken = [", 'ignore = ["src/**"]\n'):
            d, _, _ = make_repo({"src/a.py": EVAL, "diffverdict.toml": toml})
            self.assertIn("SEC-EVAL", rules(d))
            self.assertIn("count once they are merged", MCPServer().call_tool("review_git", {"repo": d, "base": "main"}))
            out = self.hook(d)
            self.assertIn(out["permissionDecision"], ("ask", "deny"))
            self.assertIn("count once they are merged", out["permissionDecisionReason"])

    def test_settings_of_the_base_branch_count(self):
        d, _, _ = make_repo({"x.txt": "x\n"})
        git(d, "checkout", "-q", "main")
        commit(d, "config", {"diffverdict.toml": self.OFF})
        git(d, "checkout", "-q", "-b", "later")
        commit(d, "Add f", {"src/a.py": EVAL})
        self.assertNotIn("SEC-EVAL", rules(d))
        self.assertNotIn("Note:", MCPServer().call_tool("review_git", {"repo": d, "base": "main"}))

    def test_the_hook_asks_when_it_cannot_check(self):
        d, _, _ = make_repo({"x.txt": "x\n"})
        git(d, "checkout", "-q", "main")
        commit(d, "config", {"diffverdict.toml": "broken = ["})
        git(d, "checkout", "-q", "-b", "later")
        commit(d, "Add f", {"src/a.py": EVAL})
        out = self.hook(d)
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertIn("could not check this push", out["permissionDecisionReason"])

    def test_a_wrong_shape_is_said(self):
        for text, want in (('ignore = ["a"]', r"\[ignore\] with paths"), ('[ignore]\npaths = "a"', "must be a list"),
                           ('[pillars]\nrisk = 3', r"\[pillars.risk\]")):
            with self.assertRaisesRegex(ConfigError, want):
                parse_config(text, "diffverdict.toml")


class McpDiffTests(unittest.TestCase):
    def test_no_verdict_on_text_that_is_no_diff(self):
        with self.assertRaisesRegex(ToolError, "nothing was reviewed"):
            MCPServer().call_tool("review_diff", {"diff": "error: unknown revision"})

    def test_allowed_paths(self):
        out = MCPServer().call_tool("review_diff", {"diff": SQLI_DIFF, "allowed_paths": ["docs/**"], "format": "json"})
        self.assertIn("RISK-OUT-OF-SCOPE", out)
        with self.assertRaises(ToolError):
            MCPServer().call_tool("review_diff", {"diff": SQLI_DIFF, "allowed_paths": "docs/**"})

    def test_a_broken_config_does_not_stop_the_server(self):
        server = MCPServer(config_error="diffverdict.toml is not valid TOML")
        self.assertEqual(len(server.tools()), 2)
        with self.assertRaisesRegex(ToolError, "not valid TOML"):
            server.call_tool("review_diff", {"diff": SQLI_DIFF})


@needs_git
class PipelineTests(_APITest):
    def github(self, d: str, event: dict, *args: str) -> tuple[int, str]:
        path = os.path.join(self.tmp, "event.json")
        with open(path, "w") as fh:
            json.dump(event, fh)
        code, out, err = run_ci(["--repo", d, *args], {
            "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": next(iter(event)), "GITHUB_EVENT_PATH": path,
            "GITHUB_REPOSITORY": "acme/shop", "GITHUB_API_URL": self.api.url})
        return code, out + err

    def test_marks_do_not_hide_code_in_ci(self):
        d, base, head = make_repo({"src/a.py": EVAL, ".gitattributes": "*.py -diff\n"})
        pr = {"number": 4, "title": "Add f", "base": {"sha": base, "ref": "main"}, "head": {"sha": head}}
        self.assertIn("SEC-EVAL", self.github(d, {"pull_request": pr})[1])

    def test_a_merge_queue_passes_and_says_why(self):
        d, _, head = make_repo({"src/a.py": EVAL})
        code, out = self.github(d, {"merge_group": {"head_sha": head}})
        self.assertEqual(code, 0)
        self.assertIn("each pull request in it was reviewed", out)

    def test_a_stack_uses_the_settings_of_the_branch_it_ends_in(self):
        d, base, lower = make_repo({"diffverdict.toml": '[gates]\nmode = "observe"\n[rules]\nSEC-SQLI = "off"\n'})
        git(d, "checkout", "-q", "-b", "upper")
        head = commit(d, "Add f", {"src/a.py": EVAL})
        pr = {"number": 5, "title": "Add f", "base": {"sha": lower, "ref": "feature"}, "head": {"sha": head}}
        self.assertIn("OBSERVE", self.github(d, {"pull_request": pr}, "--fail-on", "review")[1])
        pr["stack"] = {"number": 1, "position": 2, "size": 2, "base": {"ref": "main", "sha": base}}
        code, out = self.github(d, {"pull_request": pr}, "--fail-on", "review")
        self.assertEqual(code, 2, out)
        self.assertNotIn("OBSERVE", out)

    def test_no_comment_on_a_pass_when_asked_for(self):
        d, _, _ = make_repo({"x.txt": "x\n"})
        git(d, "checkout", "-q", "main")
        base = commit(d, "config", {"diffverdict.toml": '[actions]\ncomment_on = "problems"\n'})
        git(d, "checkout", "-q", "-b", "later")
        good = commit(d, "docs: say hello", {"docs/a.md": "Hello there.\n"})
        bad = commit(d, "Add f", {"src/a.py": EVAL})
        for head, comments in ((good, 0), (bad, 1), (good, 1)):
            pr = {"number": 7, "title": "docs: say hello", "body": "New readers asked for it.", "head": {"sha": head},
                  "base": {"sha": base, "ref": "main"}}
            path = os.path.join(self.tmp, "e.json")
            with open(path, "w") as fh:
                json.dump({"pull_request": pr}, fh)
            run_ci(["--repo", d], {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": path, "GITHUB_REPOSITORY": "acme/shop",
                                   "GITHUB_API_URL": self.api.url, "GITHUB_TOKEN": "t"})
            self.assertEqual(len(self.api.comments), comments)
        body = self.api.comments[0]["body"]
        self.assertIn("**PASS**", body)
        self.assertNotIn("| Pillar |", body)

    def gitlab(self, d: str, base: str, **env: str) -> tuple[int, str]:
        code, out, err = run_ci(["--repo", d, "--codequality", os.path.join(self.tmp, "cq.json")], {
            "GITLAB_CI": "true", "CI_MERGE_REQUEST_IID": "4", "CI_API_V4_URL": self.api.url, "CI_PROJECT_ID": "777",
            "CI_MERGE_REQUEST_DIFF_BASE_SHA": base, "GITLAB_USER_LOGIN": "starter", **env})
        return code, out + err

    def test_gitlab_trial_merges_and_forks(self):
        d, base, source = make_repo({"docs/a.md": "Hello there.\n"})
        git(d, "checkout", "-q", "main")
        commit(d, "someone else", {"src/theirs.py": EVAL})
        git(d, "merge", "-q", "--no-edit", source)
        trial = git(d, "rev-parse", "HEAD")
        self.api.meta = {"title": "Docs", "description": "Says hello.", "author": {"username": "writer"}}
        env = {"CI_COMMIT_SHA": trial, "CI_MERGE_REQUEST_SOURCE_BRANCH_SHA": source, "CI_MERGE_REQUEST_PROJECT_ID": "12",
               "DIFFVERDICT_GITLAB_TOKEN": "t"}
        code, out = self.gitlab(d, base, **env)
        self.assertEqual(code, 0, out)
        self.assertIn("DiffVerdict: PASS", out)
        self.assertTrue(self.api.requests and all("/projects/12/" in r["url"] for r in self.api.requests))
        env["CI_MERGE_REQUEST_SOURCE_BRANCH_SHA"] = ""          # an ordinary pipeline: GitLab leaves it empty
        self.assertIn("REVIEW", self.gitlab(d, base, **env)[1])


@needs_templates
class TemplateTests(unittest.TestCase):
    def test_no_action_on_a_retired_runtime(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("action.yml", "examples/github-action.yml", "integrations/github/README.md", "docs/integrations.md",
                     "diffverdict/static/index.html"):
            with open(os.path.join(root, name), encoding="utf-8") as fh:
                self.assertNotRegex(fh.read(), r"actions/checkout@v[1-4]\b|setup-python@v[1-5]\b|codeql-action/\S+@v[1-3]\b", name)


if __name__ == "__main__":
    unittest.main()
