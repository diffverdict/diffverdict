"""Tests for the local command one developer runs all day: what `review` covers, its errors, the fix lines, the rule
catalogue, the agent format with its memory of the last run, and inline ignore comments."""
from __future__ import annotations

import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from diffverdict import cli, gitutil, lastrun, rulebook  # noqa: E402
from diffverdict.config import DEFAULTS, _merge, load_config  # noqa: E402
from diffverdict.diff_parser import parse_diff  # noqa: E402
from diffverdict.engine import ReviewEngine  # noqa: E402
from diffverdict.mcp_server import MCPServer  # noqa: E402
from diffverdict.models import Severity  # noqa: E402
from diffverdict.reporters import RENDERERS, nothing, to_agent, to_sarif, to_text  # noqa: E402
from test_integrations import GIT_ENV, git, make_repo, needs_git, run_ci  # noqa: E402

SWALLOW = "def load(p):\n    try:\n        return open(p).read()\n    except Exception:\n        pass\n"
FIXED = "def load(p):\n    return open(p).read()\n"


class Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def dv(*argv: str, stdin: str | None = "", env: dict | None = None) -> tuple[int, str, str]:
    """Run the CLI; stdin=None is a terminal, a string is piped input."""
    out, err = io.StringIO(), io.StringIO()
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("DIFFVERDICT_", "PRE_COMMIT_"))}
    with mock.patch.dict(os.environ, {**keep, "NO_COLOR": "1", **(env or {})}, clear=True), \
            mock.patch.object(sys, "stdin", Tty() if stdin is None else io.StringIO(stdin)), \
            redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def write(d: str, name: str, text: str) -> None:
    p = Path(d, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def new_file_diff(path: str, text: str) -> str:
    lines = text.splitlines()
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{ln}\n" for ln in lines))


def rules(out: str) -> set[str]:
    return {f["rule"] for p in json.loads(out)["pillars"] for f in p["findings"]}


# -- what `review` covers ---------------------------------------------------------------------
@needs_git
class ScopeTests(unittest.TestCase):
    def test_bare_review_in_a_terminal_covers_commits_edits_and_new_files(self):
        d, _, _ = make_repo({"committed.py": "A = 1\n"})
        write(d, "README.md", "# demo\nedited\n")
        write(d, "brand_new.py", SWALLOW)
        code, out, _ = dv("review", "--repo", d, stdin=None)
        self.assertEqual(code, 2, out)
        self.assertIn("Scope    : main...working tree, 3 files (1 untracked)", out)
        self.assertIn("brand_new.py:5", out)

    def test_uncommitted_leaves_commits_out_and_reads_new_files(self):
        d, _, _ = make_repo({"committed.py": SWALLOW})
        write(d, "new.py", "A = 1\n")
        _, out, _ = dv("review", "--repo", d, "--uncommitted", "--format", "json")
        self.assertEqual(json.loads(out)["stats"]["files"], 1)
        self.assertNotIn("QUAL-SWALLOW", rules(out))
        self.assertNotIn("DOC-NO-TITLE", rules(out))       # nothing committed yet: no title to judge

    def test_new_files_are_read_without_touching_the_index(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        names = ["b.py", "with space.py", "ü[1]*.py", "sub/c.py"]
        for name in names:
            write(d, name, SWALLOW)
        write(d, "a.py", "A = 2\n")
        git(d, "add", "a.py")
        before = git(d, "status", "--porcelain")
        fast = gitutil.diff_against_worktree("main", d)
        self.assertEqual(git(d, "status", "--porcelain"), before)
        real = gitutil.run_git

        def old_git(args, *a, **kw):
            if "add" in args:
                raise gitutil.GitError("unknown option")
            return real(args, *a, **kw)
        with mock.patch.object(gitutil, "run_git", old_git):
            slow = gitutil.diff_against_worktree("main", d)
        for diff in (fast, slow):
            got = {f.path: [l.text for l in f.added] for f in parse_diff(diff)}
            self.assertEqual(got, {"a.py": ["A = 2"], **{n: SWALLOW.splitlines() for n in names}})

    def test_repository_without_commits(self):
        with tempfile.TemporaryDirectory() as d:
            git(d, "init", "-q", "-b", "main")
            write(d, "a.py", SWALLOW)
            code, out, _ = dv("review", "--repo", d, stdin=None)
        self.assertEqual(code, 2, out)
        self.assertIn("no commits yet", out)

    def test_no_base_branch_is_said_and_base_can_be_named(self):
        d, _, _ = make_repo({"a.py": SWALLOW})
        git(d, "branch", "-m", "main", "trunk")
        code, out, err = dv("review", "--repo", d, stdin=None)
        self.assertEqual(code, 0)
        self.assertIn("Nothing to review", out)
        self.assertIn("--base", err)
        code, out, _ = dv("review", "--repo", d, "--base", "trunk")
        self.assertEqual(code, 2)
        self.assertIn("trunk...working tree", out)
        code, _, err = dv("review", "--repo", d, "--base", "nope")
        self.assertEqual((code, err.count("\n")), (3, 1))

    def test_git_head_warns_about_the_new_files_it_leaves_out(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        write(d, "new.py", SWALLOW)
        code, out, err = dv("review", "--repo", d, "--git", "HEAD")
        self.assertEqual(code, 0)
        self.assertNotIn("PASS", out)
        self.assertIn("--uncommitted", err)

    def test_nothing_to_review_has_no_verdict_in_any_format(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        for flags in (["--staged"], ["--uncommitted"], ["--git", "HEAD..HEAD"], ["--base", "HEAD"]):
            code, out, _ = dv("review", "--repo", d, *flags)
            self.assertEqual(code, 0, flags)
            self.assertIn("Nothing to review", out)
            self.assertNotIn("PASS", out)
            self.assertNotIn("/100", out)
        for fmt in RENDERERS:
            text = nothing(fmt, "x")
            self.assertNotIn("PASS", text)
            if fmt in ("json", "sarif", "codequality", "rdjson"):
                json.loads(text)
        self.assertIsNone(json.loads(nothing("json", "x"))["decision"])

    def test_personal_git_settings_do_not_hide_changes(self):
        d, _, _ = make_repo({"a.py": SWALLOW})
        for key, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.external", "true")):
            git(d, "config", key, value)
            code, out, _ = dv("review", "--repo", d, "--base", "main", "--format", "json")
            git(d, "config", "--unset", key)
            self.assertEqual(code, 2, key)
            files = {f["file"] for p in json.loads(out)["pillars"] for f in p["findings"] if f["file"]}
            self.assertEqual(files, {"a.py"}, key)

    def test_two_scopes_at_once_are_refused(self):
        self.assertEqual(dv("review", "--staged", "--uncommitted")[0], 3)


class InputTests(unittest.TestCase):
    def test_broken_pipe_or_file_is_never_a_pass(self):
        for text in ("", "\n \n", "garbage\n", "fatal: bad revision\n"):
            code, out, err = dv("review", stdin=text)
            self.assertEqual((code, out), (3, ""), repr(text))
            self.assertIn("nothing was reviewed", err)
            self.assertEqual(dv("review", "--no-fail", stdin=text)[0], 3)      # --no-fail is about verdicts
        with tempfile.TemporaryDirectory() as d:
            write(d, "e.diff", "")
            self.assertEqual(dv("review", "--diff", str(Path(d, "e.diff")))[0], 3)

    def test_allow_empty(self):
        self.assertEqual(dv("review", "--allow-empty", stdin="")[0], 0)
        self.assertEqual(dv("review", "--allow-empty", stdin="garbage")[0], 3)

    def test_piped_diff_still_works(self):
        code, out, _ = dv("review", "--format", "json", stdin=new_file_diff("a.py", SWALLOW))
        self.assertEqual(code, 2)
        self.assertIn("QUAL-SWALLOW", rules(out))


@needs_git
class HookScopeTests(unittest.TestCase):
    """The installed hooks must let a commit or push without changes through, and stop only on FAIL."""

    def test_hooks_with_nothing_to_review(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        self.assertEqual(dv("init", "--hooks", "--platform", "github", "--repo", d)[0], 0)
        env = {**GIT_ENV, "PYTHONPATH": ROOT}
        r = subprocess.run(["git", "-C", d, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "x"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        git(d, "checkout", "-q", "main")
        hook = subprocess.run([str(Path(d, ".git/hooks/pre-push"))], cwd=d, capture_output=True, text=True, env=env)
        self.assertEqual(hook.returncode, 0, hook.stdout + hook.stderr)
        self.assertIn("Nothing to review", hook.stdout)


class NothingHiddenTests(unittest.TestCase):
    @needs_git
    def test_diff_relative_does_not_hide_the_rest_of_the_repository(self):
        d, _, _ = make_repo({"a.py": "A = 1\n", "sub/b.py": "B = 1\n"})
        git(d, "config", "diff.relative", "true")
        write(d, "a.py", SWALLOW)
        self.assertIn("QUAL-SWALLOW", dv("review", "--uncommitted", "--repo", str(Path(d, "sub")))[1])

    @needs_git
    def test_an_empty_diff_does_not_hide_agent_eval_results(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        code, out, _ = dv("review", "--git", "HEAD..HEAD", "--repo", d, "--agent-eval", "missing.json")
        self.assertIn("missing.json", out)
        self.assertNotEqual(code, 0)

    @needs_git
    def test_an_edit_in_the_second_of_the_commit_is_seen_next_to_a_new_file(self):
        d, _, _ = make_repo({"a.py": "def f(a, b):\n    return a < b\n"})
        stamp = os.stat(Path(d, ".git/index"))
        write(d, "a.py", "def f(a, b):\n    return a > b\n")
        os.utime(Path(d, "a.py"), ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        write(d, "new.py", "X = 1\n")
        diff = gitutil.worktree_diff("HEAD", d, gitutil.untracked_files(d))
        self.assertIn("return a > b", diff)
        self.assertIn("new.py", diff)

    @needs_git
    def test_findings_of_another_scanner_are_not_fixed_by_leaving_it_out(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        write(d, "a.py", "A = 2\n")
        sarif = {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "x"}}, "results": [
            {"ruleId": "R1", "level": "error", "message": {"text": "bad"}, "locations": [{"physicalLocation": {
                "artifactLocation": {"uri": "a.py"}, "region": {"startLine": 1}}}]}]}]}
        with tempfile.TemporaryDirectory() as t:
            write(t, "s.sarif", json.dumps(sarif))
            self.assertIn("EXT-", dv("review", "--uncommitted", "--repo", d, "--sarif", str(Path(t, "s.sarif")))[1])
        self.assertNotIn("fixed 1", dv("review", "--uncommitted", "--repo", d)[1])

    def test_what_gates_follows_the_configuration(self):
        diff = new_file_diff("a.py", SWALLOW)
        cfg = _merge(DEFAULTS, {"gates": {"fail_on": "medium"}})
        r = ReviewEngine(cfg).review_diff(diff, title="Load a file", description="Loads it because it is needed.")
        self.assertIn("QUAL-BROAD-EXCEPT", to_text(r, brief=True))
        self.assertIn("QUAL-BROAD-EXCEPT [medium, gates]", to_agent(r))


# -- errors -----------------------------------------------------------------------------------
@needs_git
class ErrorTests(unittest.TestCase):
    def test_could_not_run_is_one_line_and_exit_3(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        with tempfile.TemporaryDirectory() as plain:
            write(plain, "bad.toml", "[gates\n")
            write(plain, "sev.toml", '[gates]\nfail_on = "terrible"\n')
            write(plain, "x.diff", new_file_diff("a.py", "A = 1\n"))
            x = ["--diff", str(Path(plain, "x.diff"))]
            for argv, stdin in ((["--repo", d, "--git", "nope..HEAD"], ""), (["--diff", "missing.diff"], ""),
                                (["--repo", plain, "--staged"], ""), (["--repo", plain], None),
                                ([*x, "--config", str(Path(plain, "bad.toml"))], ""),
                                ([*x, "--config", str(Path(plain, "sev.toml"))], ""),
                                ([*x, "--sarif", str(Path(plain, "x.diff"))], "")):
                with self.subTest(argv=argv):
                    code, out, err = dv("review", *argv, stdin=stdin)
                    self.assertEqual((code, out), (3, ""))
                    self.assertEqual(err.count("\n"), 1, err)
                    self.assertTrue(err.startswith("diffverdict: "))

    def test_config_is_found_from_a_subfolder(self):
        d, _, _ = make_repo({"sub/a.py": SWALLOW})
        write(d, "diffverdict.toml", '[rules]\n"QUAL-SWALLOW" = "off"\n')
        self.assertEqual(load_config(search_dir=os.path.join(d, "sub"))["rules"], {"QUAL-SWALLOW": "off"})
        _, out, _ = dv("review", "--repo", os.path.join(d, "sub"), "--git", "main...HEAD", "--format", "json")
        self.assertNotIn("QUAL-SWALLOW", rules(out))
        write(d, "sub/diffverdict.toml", "")              # the closer file wins, as before
        self.assertEqual(load_config(search_dir=os.path.join(d, "sub"))["rules"], {})

    def test_init_without_ci_mentions_hooks(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        code, _, err = dv("init", "--repo", d)
        self.assertEqual(code, 2)
        self.assertIn("init --hooks", err)


# -- the rule catalogue -----------------------------------------------------------------------
def emitted_ids() -> set[str]:
    """Every rule id in the source: the rule tables and all `finding(...)` / `Finding(...)` calls."""
    ids: set[str] = set()
    pkg = Path(ROOT, "diffverdict")
    for path in [*pkg.rglob("*.py")]:
        if "saas" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name.lower() in ("finding", "r", "rule", "langrule"):
                ids |= {a.value for a in [*node.args[:2], *(k.value for k in node.keywords if k.arg in ("id", "rule"))]
                        if isinstance(a, ast.Constant) and isinstance(a.value, str)
                        and re.fullmatch(r"(?:[A-Z][A-Z0-9]*-)+[A-Z0-9]+", a.value)}
    # and anything that looks like an id where findings are made, however the call is written
    for path in [*(pkg / "pillars").glob("*.py"), pkg / "deps.py", pkg / "inline_ignores.py"]:
        ids |= set(re.findall(r'"((?:SEC|QUAL|RISK|TEST|DOC|AI|AGENT-EVAL|LLM)(?:-[A-Z0-9]+)+)"', path.read_text()))
    return ids - {"SEC-SECRET"}                           # a prefix, not a rule


class CatalogueTests(unittest.TestCase):
    def test_every_emitted_rule_is_in_the_catalogue(self):
        ids = emitted_ids()
        self.assertGreater(len(ids), 130)
        self.assertEqual(ids - set(rulebook.catalogue()), set())

    def test_no_entry_outlives_its_rule(self):
        written = set(rulebook._parse(rulebook.SOURCE.read_text()))
        self.assertEqual(written - emitted_ids() - set(rulebook._generated()), set())

    def test_every_entry_is_complete(self):
        for e in rulebook._parse(rulebook.SOURCE.read_text()).values():
            for part in ("title", "severity", "matches", "why", "fix", "bad", "good"):
                self.assertTrue(getattr(e, part), f"{e.id} has no {part}")
        for e in rulebook.catalogue().values():
            self.assertTrue(e.fix, f"{e.id} has no fix")

    def test_language_packs_appear_by_themselves(self):
        from diffverdict.langs import LangRule
        rule = LangRule("QUAL-ZZ-DEMO", "quality", frozenset({"csharp"}), Severity.LOW, "Demo.", "Do it.")
        with mock.patch("diffverdict.langs._rules", return_value=[rule]):
            rulebook.catalogue.cache_clear()
            try:
                e = rulebook.get("QUAL-ZZ-DEMO")
            finally:
                rulebook.catalogue.cache_clear()
        self.assertEqual((e.fix, e.langs, e.pillar), ("Do it.", ("csharp",), "quality"))

    def test_severity_matches_the_rule_table(self):
        from diffverdict.pillars.security import RULES
        for r in RULES:
            if r.id != "SEC-PATH-TRAVERSAL":              # reported only once confirmed, as critical
                self.assertIn(r.severity.value, rulebook.get(r.id).severity + " medium to critical high", r.id)

    def test_rules_and_explain(self):
        code, out, _ = dv("rules", "--pillar", "testing")
        self.assertEqual(code, 0)
        self.assertIn("TEST-WEAKENED", out)
        self.assertNotIn("SEC-SQLI", out)
        listed = json.loads(dv("rules", "--format", "json")[1])
        self.assertEqual(len(listed), len(rulebook.catalogue()))
        for rid in rulebook.catalogue():
            self.assertEqual(dv("explain", rid)[0], 0, rid)
        out = dv("explain", "qual-swallow")[1]
        for part in ("What it matches", "Why it matters", "bad:", "good:", '"QUAL-SWALLOW" = "off"', "[[suppress]]"):
            self.assertIn(part, out)
        code, _, err = dv("explain", "SEC-EVLA")
        self.assertEqual(code, 3)
        self.assertIn("did you mean SEC-EVAL?", err)

    def test_misspelt_rules_are_reported(self):
        cfg = {"rules": {"SEC-EVLA": "off", "QUAL-TODO": "comment", "QUAL-*": "off", "EXT-Semgrep-x.y": "low"},
               "suppress": [{"rule": "QUAL-*"}, {"rule": "DOCS-*"}, {"rule": "TEST-MISING"}, {"path": "x"}]}
        got = "\n".join(rulebook.config_problems(cfg))
        for part in ("SEC-EVLA", "did you mean SEC-EVAL?", "exact rule ids", "DOCS-*", "did you mean TEST-MISSING?",
                     "no `rule`"):
            self.assertIn(part, got)
        self.assertEqual(len(got.splitlines()), 5)
        self.assertEqual(rulebook.config_problems(DEFAULTS), [])
        self.assertEqual(rulebook.config_problems(load_config(os.path.join(ROOT, "diffverdict.toml"))), [])

    @needs_git
    def test_review_and_doctor_warn(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        write(d, "diffverdict.toml", '[rules]\n"SEC-EVLA" = "off"\n"QUAL-TODO" = "monitor"\n')
        self.assertIn("did you mean SEC-EVAL?", dv("review", "--repo", d, "--git", "main...HEAD")[2])
        out = dv("doctor", "--repo", d)[1]
        self.assertIn("did you mean SEC-EVAL?", out)
        self.assertNotIn("QUAL-TODO", out)                # monitor is a valid mode


# -- reports ----------------------------------------------------------------------------------
class ReportTests(unittest.TestCase):
    def setUp(self):
        self.report = ReviewEngine(DEFAULTS).review_diff(
            new_file_diff("app/auth/x.py", SWALLOW + "# TODO later\nfrom os import path\n" + "x = eval(y)\n" * 12),
            title="wip", description="")

    def test_every_finding_shows_a_fix(self):
        self.assertTrue(all(f.suggestion for f in self.report.findings))
        text = to_text(self.report, max_findings=999)
        self.assertEqual(text.count("      fix: "), len(self.report.findings))

    def test_a_missing_catalogue_never_breaks_a_review(self):
        with mock.patch.object(rulebook, "SOURCE", Path("/nonexistent")):
            rulebook.catalogue.cache_clear()
            try:
                r = ReviewEngine(DEFAULTS).review_diff(new_file_diff("a.py", SWALLOW))
            finally:
                rulebook.catalogue.cache_clear()
        self.assertEqual(r.decision.value, "review")

    def test_brief(self):
        text = to_text(self.report, brief=True)
        self.assertIn("SEC-EVAL", text)
        self.assertIn("[FAIL]", text)
        self.assertNotIn("QUAL-TODO", text)
        self.assertNotIn("w=0.30", text)
        self.assertIn("more finding(s) that do not gate", text)

    def test_agent_format_separates_who_acts(self):
        text = to_agent(self.report)
        agent, _, person = text.partition("a person must decide")
        self.assertIn("SEC-EVAL [high, gates] x12 app/auth/x.py:8", agent)
        self.assertIn("  fix: Avoid eval/exec", agent)
        self.assertIn("RISK-SENSITIVE", person)
        self.assertNotIn("RISK-SENSITIVE [", agent)
        self.assertNotIn("x = eval(y)", text)             # no quoted code

    def test_agent_is_told_to_stop_when_only_a_person_can_clear_it(self):
        diff = new_file_diff("app/auth/x.py", "TTL = 1\n")
        text = to_agent(ReviewEngine(DEFAULTS).review_diff(
            diff, title="Shorten token lifetime", description="Tokens live too long, because of an old default."))
        self.assertIn("decision: REVIEW", text)
        self.assertIn("next: stop and tell the person", text)

    def test_sarif_help(self):
        driver = json.loads(to_sarif(self.report))["runs"][0]["tool"]["driver"]
        rule = next(r for r in driver["rules"] if r["id"] == "SEC-EVAL")
        self.assertIn("How to fix it", rule["help"]["text"])
        self.assertIn("literal_eval", rule["help"]["markdown"])
        self.assertTrue(rule["helpUri"].endswith("rules.md#sec-eval"))


# -- the previous run -------------------------------------------------------------------------
@needs_git
class LastRunTests(unittest.TestCase):
    def review(self, d: str, *argv: str) -> tuple[int, str]:
        code, out, _ = dv("review", "--repo", d, "--worktree", "--format", "agent", *argv)
        return code, out

    def test_fixed_left_new(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        write(d, "b.py", SWALLOW)
        code, out = self.review(d)
        self.assertEqual(code, 2)
        self.assertNotIn("since last run", out)
        write(d, "b.py", "# moved down\n\n" + FIXED + "# TODO close it\n")
        code, out = self.review(d)
        self.assertEqual(code, 0)
        self.assertRegex(out, r"since last run: fixed 2, left \d+, new 1 \(it was REVIEW")
        self.assertIn("new: QUAL-TODO b.py:5", out)
        self.assertNotIn("careful", out)
        self.assertEqual(git(d, "status", "--porcelain"), "?? b.py")     # nothing in the working tree
        self.assertTrue(Path(d, ".git/diffverdict/last.json").exists())

    def test_each_worktree_has_its_own(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        other = tempfile.mkdtemp()
        git(d, "worktree", "add", "-q", "-b", "side", other + "/w", "feature")
        self.review(other + "/w")
        self.assertFalse(Path(d, ".git/diffverdict/last.json").exists())
        self.assertTrue(list(Path(d, ".git/worktrees").glob("*/diffverdict/last.json")))

    def test_greener_by_shortcut_is_called_out(self):
        test = "def test_a():\n    assert load('a')\n\n\ndef test_b():\n    assert load('b')\n"
        d, _, _ = make_repo({"tests/test_b.py": test})
        write(d, "b.py", SWALLOW)
        self.review(d)
        write(d, "b.py", FIXED)
        write(d, "tests/test_b.py", test.split("\n\n\n")[0] + "\n")
        write(d, "diffverdict.toml", '[rules]\n"DOC-MISSING-DOCSTRING" = "off"\n')
        code, out = self.review(d)
        self.assertEqual(code, 0)                         # said, but never part of the verdict
        self.assertIn("careful:", out)
        self.assertIn("1 test case(s) went away", out)
        self.assertIn("configuration changed", out)

    def test_a_commit_does_not_count_as_a_fix(self):
        d, _, _ = make_repo({"a.py": "A = 1\n"})
        write(d, "b.py", SWALLOW)
        dv("review", "--repo", d, "--uncommitted")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "x")
        write(d, "c.py", "C = 1\n")
        self.assertNotIn("Last run", dv("review", "--repo", d, "--uncommitted")[1])
        self.review(d)                                    # committing does not change the configuration either
        self.assertNotIn("careful", self.review(d)[1])

    def test_machine_formats_do_not_depend_on_the_previous_run(self):
        d, _, _ = make_repo({"b.py": SWALLOW})
        first = dv("review", "--repo", d, "--worktree", "--format", "json")[1]
        self.assertEqual(first, dv("review", "--repo", d, "--worktree", "--format", "json")[1])

    def test_unreadable_memory_is_ignored(self):
        d, _, _ = make_repo({"b.py": SWALLOW})
        for junk in ("not json", "[]", '{"runs": {"feature worktree main...working tree": {"start": 1}}}'):
            write(d, ".git/diffverdict/last.json", junk)
            self.assertEqual(self.review(d)[0], 2)

    def test_compare_counts_repeats(self):
        sig = {"tests": 0, "skips": 0, "silenced": 0, "ignored": 0, "config": "c"}
        run = lambda n, s: {"decision": "review", "score": s, "signals": sig,      # noqa: E731
                            "findings": [{"id": "x", "at": f"R a:{i}"} for i in range(n)]}
        s = lastrun.compare(run(3, 70), run(1, 80))
        self.assertEqual((len(s.fixed), s.left, len(s.new)), (2, 1, 0))


# -- `diffverdict: ignore RULE -- reason` -----------------------------------------------------
def ignoring(path: str, text: str, config: dict | None = None):
    return ReviewEngine(_merge(DEFAULTS, config or {}), inline_ignores=True).review_diff(
        new_file_diff(path, text), title="Add a thing", description="Adds a thing because it is needed here today.")


class InlineIgnoreTests(unittest.TestCase):
    def found(self, r) -> set[str]:
        return {f.rule for f in r.findings}

    def test_on_the_line_or_the_one_above(self):
        for text in ("print(1)  # diffverdict: ignore QUAL-DEBUG -- prints its result\n",
                     "# diffverdict: ignore QUAL-DEBUG -- prints its result\nprint(1)\n",
                     "# diffverdict: ignore QUAL-DEBUG -- a\n# diffverdict: ignore QUAL-TODO -- b\n"
                     "print(1)  # TODO x\n",
                     "# diffverdict: ignore QUAL-DEBUG, QUAL-TODO -- both\nprint(1)  # TODO x\n"):
            r = ignoring("a.py", text)
            self.assertFalse(self.found(r) & {"QUAL-DEBUG", "QUAL-TODO", "QUAL-IGNORE-UNUSED", "QUAL-IGNORE-INVALID"})
            self.assertIn("QUAL-DEBUG", {i["rule"] for i in r.stats["ignored"]})
            for show in (to_text, to_agent, RENDERERS["markdown"]):
                self.assertIn("gnored by a comment", show(r))
        r = ignoring("a.js", "console.log(1) // diffverdict: ignore QUAL-DEBUG -- shown to the user\n")
        self.assertNotIn("QUAL-DEBUG", self.found(r))

    def test_code_after_the_comment_is_not_the_comment(self):
        code = "jwt.verify(t, k, {algorithms: ['" + "none']});"       # split: this repository's own gate reads it
        for path in ("a.js", "a.html"):
            text = f"/* diffverdict: ignore SEC-JWT-NONE -- ok */ {code}\nx();\n"
            r = ignoring(path, text)
            if path == "a.js":
                self.assertEqual(r.decision.value, "fail")
            self.assertEqual("SEC-JWT-NONE" in self.found(ignoring(path, code + "\n")), "SEC-JWT-NONE" in self.found(r))

    def test_reaches_no_further_than_its_line(self):
        r = ignoring("a.py", "print(1)  # diffverdict: ignore QUAL-DEBUG -- x\nprint(2)\n")
        self.assertEqual([f.line for f in r.findings if f.rule == "QUAL-DEBUG"], [2])

    def test_comments_without_effect_are_reported_and_cost_nothing(self):
        for text, why in (("print(1)  # diffverdict: ignore QUAL-DEBUG\n", "no reason"),
                          ("print(1)  # diffverdict: ignore\n", "names no rule"),
                          ("print(1)  # diffverdict: ignore QUAL-DEBG -- x\n", "did you mean QUAL-DEBUG?"),
                          ("print(1)  # diffverdict: ignore QUAL-* -- x\n", "not a rule")):
            r = ignoring("a.py", text)
            f = next(f for f in r.findings if f.rule == "QUAL-IGNORE-INVALID")
            self.assertIn(why, f.message)
            self.assertIn("QUAL-DEBUG", self.found(r))
            plain = ReviewEngine(DEFAULTS).review_diff(new_file_diff("a.py", text), title="Add a thing",
                                                       description="Adds a thing because it is needed here today.")
            self.assertEqual((r.score, r.decision), (plain.score, plain.decision))
        self.assertIn("QUAL-IGNORE-UNUSED", self.found(ignoring("a.py", "x = 1  # diffverdict: ignore QUAL-DEBUG -- x\n")))

    def test_never_for_secrets_risk_or_what_would_fail(self):
        token = "ghp_" + "a1B2" * 9
        r = ignoring("a.py", f't = "{token}"  # diffverdict: ignore SEC-SECRET-TOKEN -- old\n')
        self.assertEqual(r.decision.value, "fail")
        r = ignoring("a.py", "def f(request):\n    return eval(request.args['x'])"
                             "  # diffverdict: ignore SEC-EVAL -- trust me\n")
        self.assertEqual(r.decision.value, "fail")
        self.assertIn("would fail the change", next(f for f in r.findings if f.rule == "QUAL-IGNORE-INVALID").message)
        r = ignoring("a.py", "print(1)  # diffverdict: ignore QUAL-DEBUG -- x\n", {"rules": {"QUAL-DEBUG": "block"}})
        self.assertEqual(r.decision.value, "fail")
        r = ignoring("db/migrations/1.py", 'op.drop_column("a", "b")  # diffverdict: ignore RISK-DESTRUCTIVE-MIGRATION -- x\n')
        self.assertIn("RISK-DESTRUCTIVE-MIGRATION", self.found(r))

    def test_only_comments_count(self):
        r = ignoring("a.py", 'print("# diffverdict: ignore QUAL-DEBUG -- x")\n')
        self.assertIn("QUAL-DEBUG", self.found(r))
        self.assertEqual(r.stats["ignored"], [])
        r = ignoring("a.py", "print(1)  # noqa nosemgrep\n")
        self.assertIn("QUAL-DEBUG", self.found(r))

    def test_the_engine_does_not_honour_them_by_default(self):
        text = "print(1)  # diffverdict: ignore QUAL-DEBUG -- x\n"
        for cfg in (DEFAULTS, _merge(DEFAULTS, {"gates": {"inline_ignores": True}})):
            r = ReviewEngine(cfg).review_diff(new_file_diff("a.py", text), extras={"inline_ignores": True})
            self.assertIn("QUAL-DEBUG", self.found(r))
            self.assertNotIn("ignored", r.stats)

    @needs_git
    def test_who_honours_them(self):
        ignore = "x = eval(y)  # diffverdict: ignore SEC-EVAL -- y is a constant\n"
        d, base, _ = make_repo({"a.py": ignore})
        write(d, "diffverdict.toml", "[gates]\ninline_ignores = true\n")     # the change can't opt itself in
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "opt in")
        self.assertEqual(dv("review", "--repo", d, "--git", "main...HEAD")[0], 0)
        self.assertEqual(dv("review", "--repo", d, "--pre-push")[0], 2)
        self.assertIn("SEC-EVAL", MCPServer().call_tool("review_git", {"repo": d, "format": "agent"}))
        args = ["--platform", "jenkins", "--repo", d, "--no-comment", "--fail-on", "review", "--base"]
        env = {"JENKINS_URL": "x", "GIT_COMMIT": "HEAD"}
        self.assertEqual(run_ci([*args, base], env)[0], 2)
        self.assertEqual(run_ci([*args, base, "--config-from-head"], env)[0], 2)
        git(d, "checkout", "-q", "main")                                     # opted in on the base branch
        write(d, "diffverdict.toml", "[gates]\ninline_ignores = true\n")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "opt in on main")
        git(d, "checkout", "-q", "-b", "later")
        write(d, "b.py", ignore)
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "Add b\n\nAdds the loader because the export needs it now.")
        self.assertEqual(run_ci([*args, base], env)[0], 2)
        self.assertEqual(run_ci([*args, "main"], env)[0], 0)


if __name__ == "__main__":
    unittest.main()
