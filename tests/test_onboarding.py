"""`diffverdict init` and `diffverdict doctor`: platform detection, the files init writes (and the ones it
must never touch), the git hooks it installs, doctor's checks locally and in CI, and that every pinned
DiffVerdict version in templates and docs matches the package version.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from test_integrations import GIT_ENV, ROOT, SQLI_PHP, git, make_repo, needs_git  # noqa: E402

from diffverdict import __version__, cli, onboarding  # noqa: E402
from diffverdict.config import load_config  # noqa: E402


def run(argv: list[str], env: dict | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    patch = {"GITHUB_ACTIONS": "", "GITLAB_CI": "", "BITBUCKET_BUILD_NUMBER": "", "TF_BUILD": "",
             "CIRCLECI": "", "JENKINS_URL": "", "JENKINS_HOME": "", "DIFFVERDICT_SERVER": "",
             **(env or {})}
    old = {k: os.environ.get(k) for k in patch}
    os.environ.update(patch)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return code, out.getvalue(), err.getvalue()


def empty_repo(remote: str = "") -> Path:
    d = Path(tempfile.mkdtemp(prefix="dv-init-"))
    git(str(d), "init", "-q", "-b", "main")
    if remote:
        git(str(d), "remote", "add", "origin", remote)
    return d


class DetectionTests(unittest.TestCase):
    def test_platform_from_remote(self):
        cases = {"git@github.com:a/b.git": "github", "https://github.com/a/b": "github",
                 "git@gitlab.com:g/s/p.git": "gitlab", "https://gitlab.example.com/a/b.git": "gitlab",
                 "git@bitbucket.org:w/r.git": "bitbucket", "https://dev.azure.com/o/p/_git/r": "azure",
                 "https://o.visualstudio.com/p/_git/r": "azure", "https://codeberg.org/a/b.git": "gitea",
                 "ssh://git@git.internal:2222/a/b.git": None}
        for url, want in cases.items():
            self.assertEqual(onboarding.platform_from_remote(url), want, url)

    @needs_git
    def test_ci_files_beat_the_remote_and_ambiguity_is_explained(self):
        d = empty_repo("git@github.com:a/b.git")
        self.assertEqual(onboarding.detect_setup(d)[0], "github")
        (d / ".circleci").mkdir()
        (d / ".circleci/config.yml").write_text("version: 2.1\n")
        self.assertEqual(onboarding.detect_setup(d)[0], "circleci")     # GitHub repo built on CircleCI
        (d / ".github/workflows").mkdir(parents=True)
        self.assertEqual(onboarding.detect_setup(d)[0], "github")       # both: the remote decides
        (d / "Jenkinsfile").write_text("")
        git(str(d), "remote", "remove", "origin")
        platform, why = onboarding.detect_setup(d)
        self.assertIsNone(platform)
        self.assertIn("--platform", why)


@needs_git
class InitTests(unittest.TestCase):
    EXPECT = {   # platform -> (file init writes in an empty repo, text it must contain)
        "github": (".github/workflows/diffverdict.yml", f"uses: {onboarding.ACTION_REF}"),
        # full URL: Forgejo resolves short action names against its own mirror, not github.com
        "gitea": (".gitea/workflows/diffverdict.yml", f"uses: https://github.com/{onboarding.ACTION_REF}"),
        "gitlab": (".gitlab-ci.yml", f"{onboarding.RAW_URL}/integrations/gitlab/diffverdict.gitlab-ci.yml"),
        "bitbucket": ("bitbucket-pipelines.yml", "diffverdict ci --platform bitbucket"),
        "azure": (".azure-pipelines/diffverdict.yml", "-m diffverdict ci --platform azure"),
        "jenkins": ("Jenkinsfile", "diffverdict(failOn: 'fail')"),
        "circleci": (".circleci/config.yml", "diffverdict ci --platform circleci --base-branch main"),
    }

    def test_every_platform_writes_a_working_file(self):
        known: set[str] = set()
        for sub in ("ci", "review"):
            out = io.StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit):
                cli.main([sub, "--help"])
            known |= set(re.findall(r"--[a-z][a-z-]+", out.getvalue()))
        known |= {"--quiet", "--disable-pip-version-check", "--no-tags"}
        for platform, (rel, needle) in self.EXPECT.items():
            with self.subTest(platform=platform):
                d = empty_repo()
                code, out, err = run(["init", "--platform", platform, "--repo", str(d)])
                self.assertEqual(code, 0, err)
                text = (d / rel).read_text()
                self.assertIn(needle, text)
                self.assertIn("Next steps", out)
                if platform not in ("gitlab", "jenkins"):      # those reuse the template's own clone settings
                    self.assertRegex(text, r"fetch-depth: 0|fetchDepth: 0|depth: full|git fetch")
                if onboarding.PIP_SOURCE in text:
                    self.assertIn("DIFFVERDICT_SOURCE", text)   # the source can be overridden
                code_lines = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(("#", "//")))
                used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", code_lines))
                self.assertFalse(used - known, f"{rel} uses flags DiffVerdict doesn't have")

    def test_detects_from_remote_and_hosted_wires_the_secrets(self):
        d = empty_repo("git@github.com:acme/app.git")
        code, out, _ = run(["init", "--hosted", "--repo", str(d)])
        self.assertEqual(code, 0)
        self.assertIn("GitHub Actions", out)
        wf = (d / ".github/workflows/diffverdict.yml").read_text()
        self.assertIn("${{ secrets.DIFFVERDICT_API_KEY }}", wf)
        self.assertIn("Make the `diffverdict` check required", out)

    def test_never_edits_an_existing_ci_config(self):
        d = empty_repo("git@gitlab.com:a/b.git")
        original = "stages: [build]\nbuild:\n  script: make\n"
        (d / ".gitlab-ci.yml").write_text(original)
        code, out, _ = run(["init", "--repo", str(d)])
        self.assertEqual(code, 0)
        self.assertEqual((d / ".gitlab-ci.yml").read_text(), original)
        self.assertIn("Add to .gitlab-ci.yml", out)
        self.assertIn("include:", out)
        self.assertNotIn("Commit the new file", out)

    def test_existing_file_is_kept_unless_forced(self):
        d = empty_repo()
        wf = d / ".github/workflows/diffverdict.yml"
        wf.parent.mkdir(parents=True)
        wf.write_text("name: something else\n")
        code, _, err = run(["init", "--platform", "github", "--repo", str(d)])
        self.assertEqual(code, 1)
        self.assertIn("--force", err)
        self.assertEqual(wf.read_text(), "name: something else\n")
        code, out, _ = run(["init", "--platform", "github", "--repo", str(d)] + ["--force"])
        self.assertEqual(code, 0)
        self.assertIn(onboarding.ACTION_REF, wf.read_text())
        code, out, _ = run(["init", "--platform", "github", "--repo", str(d)])     # rerun is a no-op
        self.assertEqual(code, 0)
        self.assertIn("already runs DiffVerdict", out)

    def test_dry_run_writes_nothing(self):
        d = empty_repo()
        code, out, _ = run(["init", "--platform", "bitbucket", "--dry-run", "--hooks", "--repo", str(d)])
        self.assertEqual(code, 0)
        self.assertIn("would write bitbucket-pipelines.yml", out)
        self.assertFalse((d / "bitbucket-pipelines.yml").exists())
        self.assertFalse((d / ".git/hooks/pre-commit").exists())

    def test_vendored_copy_is_used_by_reference(self):
        d = empty_repo()
        (d / "tools/diffverdict/diffverdict").mkdir(parents=True)
        (d / "tools/diffverdict/integrations").mkdir()
        run(["init", "--platform", "gitlab", "--repo", str(d)])
        self.assertIn("local: tools/diffverdict/integrations/gitlab/", (d / ".gitlab-ci.yml").read_text())
        run(["init", "--platform", "azure", "--repo", str(d)])
        self.assertIn("template: tools/diffverdict/integrations/azure-devops/diffverdict.yml",
                      (d / ".azure-pipelines/diffverdict.yml").read_text())

    def test_not_a_repository(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, err = run(["init", "--repo", d])
        self.assertEqual(code, 2)
        self.assertIn("not inside a git repository", err)


@needs_git
class HookTests(unittest.TestCase):
    def test_hooks_block_a_failing_commit(self):
        d, _, _ = make_repo({"docs/x.md": "# x\n"})
        code, out, _ = run(["init", "--platform", "github", "--hooks", "--repo", d])
        self.assertEqual(code, 0)
        hook = Path(d, ".git/hooks/pre-commit")
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertEqual(subprocess.run(["sh", "-n", str(hook)]).returncode, 0)
        Path(d, "public").mkdir()
        Path(d, "public/product.php").write_text(SQLI_PHP)
        git(d, "add", "-A")
        env = {**GIT_ENV, "PYTHONPATH": ROOT}
        blocked = subprocess.run(["git", "-C", d, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "x"],
                                 capture_output=True, text=True, env=env)
        self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
        self.assertIn("FAIL", blocked.stdout + blocked.stderr)
        allowed = subprocess.run(["git", "-C", d, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "x"],
                                 capture_output=True, text=True, env={**env, "DIFFVERDICT_HOOK_DISABLE": "1"})
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_a_hook_whose_diffverdict_is_gone_says_so(self):
        """`uv cache clean` or a deleted venv used to make every commit fail while doctor said "All good"."""
        d, _, _ = make_repo({"docs/x.md": "# x\n"})
        run(["init", "--platform", "github", "--hooks", "--repo", d])
        hook = Path(d, ".git/hooks/pre-commit")
        good = hook.read_text()
        self.assertEqual(onboarding.hook_problem(hook), "")
        hook.write_text(re.sub(r"(?m)^py=.*$", "py=/gone/bin/python", good))
        git_dir = os.path.dirname(shutil.which("git"))
        bare = tempfile.mkdtemp()               # a PATH with git and sh, without `diffverdict`
        for tool in ("git", "sh"):
            os.symlink(shutil.which(tool), os.path.join(bare, tool))
        Path(d, "public").mkdir()
        Path(d, "public/product.php").write_text(SQLI_PHP)
        git(d, "add", "-A")
        commit = ["git", "-C", d, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "x"]
        self.assertTrue(git_dir)
        with_path = {**GIT_ENV, "PATH": bare}
        done = subprocess.run(commit, capture_output=True, text=True, env=with_path)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("NOT CHECKED", done.stderr)
        code, out, _ = run(["doctor", "--repo", d], {"PATH": bare})
        self.assertEqual(code, 1, out)
        self.assertIn("is gone", out)
        self.assertIn(onboarding.REPAIR, out)

        # with the command installed, the hook uses it and still blocks
        Path(bare, "diffverdict").write_text(f'#!{shutil.which("sh")}\nPYTHONPATH={ROOT} exec {sys.executable} -m diffverdict "$@"\n')
        os.chmod(Path(bare, "diffverdict"), 0o755)
        Path(d, "public/other.php").write_text(SQLI_PHP)
        git(d, "add", "-A")
        done = subprocess.run(commit, capture_output=True, text=True, env=with_path)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(run(["doctor", "--repo", d], {"PATH": bare})[0], 0)

    def test_doctor_reads_hooks_of_older_versions(self):
        hook = Path(tempfile.mkdtemp(), "pre-commit")
        hook.write_text(f"#!/bin/sh\n{onboarding.HOOK_MARK}\nPYTHONPATH=/x${{PYTHONPATH:+:$PYTHONPATH}} exec /gone/python -m diffverdict review\n")
        self.assertIn("/gone/python", onboarding.hook_problem(hook))

    def test_hooks_without_any_ci(self):
        """`init --hooks` in a repository with no CI and no known remote installs the hooks alone."""
        d = empty_repo()
        code, out, err = run(["init", "--hooks", "--repo", str(d)])
        self.assertEqual(code, 0, err)
        self.assertIn("git hooks only", out)
        self.assertTrue(os.access(d / ".git/hooks/pre-commit", os.X_OK))
        self.assertTrue(os.access(d / ".git/hooks/pre-push", os.X_OK))
        self.assertEqual(sorted(p.name for p in d.iterdir() if p.name != ".git"), [])   # no CI file written
        code, _, err = run(["init", "--repo", str(d)])     # without --hooks it still asks for a platform
        self.assertEqual(code, 2)
        self.assertIn("--platform", err)

    def test_foreign_hooks_and_pre_commit_users(self):
        d = empty_repo()
        hooks = d / ".git/hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "pre-commit").write_text("#!/bin/sh\nmake lint\n")
        lines = onboarding.install_hooks(d, force=False, dry_run=False)
        self.assertIn("skipped", lines[0])
        self.assertEqual((hooks / "pre-commit").read_text(), "#!/bin/sh\nmake lint\n")
        self.assertIn(onboarding.HOOK_MARK, (hooks / "pre-push").read_text())
        (d / ".pre-commit-config.yaml").write_text("repos: []\n")
        lines = onboarding.install_hooks(d, force=False, dry_run=False)
        self.assertIn(f"rev: {onboarding.RELEASE_TAG}", "\n".join(lines))


@needs_git
class DoctorTests(unittest.TestCase):
    def test_healthy_local_repo(self):
        d, _, _ = make_repo({"docs/x.md": "# x\n"})
        git(d, "update-ref", "refs/remotes/origin/main", "main")
        code, out, _ = run(["doctor", "--repo", d])
        self.assertEqual(code, 0, out)
        self.assertIn("compare against origin/main", out)
        self.assertIn("no CI config runs DiffVerdict yet", out)
        self.assertIn("diffverdict init --hooks", out)          # `init` alone would ask for a platform here
        self.assertIn("diffverdict init", out)

    def test_config_problems(self):
        d, _, _ = make_repo({"docs/x.md": "# x\n"})
        cfg = Path(d, "diffverdict.toml")
        cfg.write_text("[gates\nfail_on = 1\n")
        code, out, _ = run(["doctor", "--repo", d])
        self.assertEqual(code, 1)
        self.assertIn("not valid TOML", out)
        cfg.write_text('[gate]\nfail_on = "high"\n[pillars.secruity]\nweight = 0.3\n[rules]\nQUAL-X = "loud"\n')
        code, out, _ = run(["doctor", "--repo", d])
        self.assertEqual(code, 0)              # warnings only
        self.assertIn("unknown section [gate]", out)
        self.assertIn("unknown pillar [pillars.secruity]", out)
        self.assertIn("rules.QUAL-X", out)

    def test_in_github_actions(self):
        d, base, head = make_repo({"docs/x.md": "# x\n"})
        event = Path(d, "..", Path(d).name + "-event.json")
        event.write_text(json.dumps({"pull_request": {"number": 7, "title": "t", "body": "",
                                                      "base": {"sha": base, "ref": "main"}, "head": {"sha": head}}}))
        env = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": str(event), "GITHUB_REPOSITORY": "a/b",
               "GITHUB_TOKEN": "", "DIFFVERDICT_GITHUB_TOKEN": ""}
        code, out, _ = run(["doctor", "--repo", d], env)
        self.assertEqual(code, 0, out)
        self.assertIn("running in GitHub Actions", out)
        self.assertIn("no token for the PR comment", out)
        event.write_text(json.dumps({"pull_request": {"number": 7, "title": "t", "body": "",
                                                      "base": {"sha": "0" * 40, "ref": "nope"}, "head": {"sha": head}}}))
        code, out, _ = run(["doctor", "--repo", d], env)
        self.assertEqual(code, 1)
        self.assertIn("fetch-depth: 0", out)
        event.write_text(json.dumps({"action": "push"}))
        code, out, _ = run(["doctor", "--repo", d], env)
        self.assertEqual(code, 1)
        self.assertIn("on: pull_request", out)

    def test_hosted_without_api_key(self):
        d, _, _ = make_repo({"docs/x.md": "# x\n"})
        code, out, _ = run(["doctor", "--repo", d], {"DIFFVERDICT_SERVER": "http://dv.example.com",
                                                     "DIFFVERDICT_API_KEY": ""})
        self.assertEqual(code, 1)
        self.assertIn("DIFFVERDICT_API_KEY is not", out)
        self.assertIn("not https", out)

    def test_ci_errors_point_at_doctor(self):
        from test_integrations import run_ci
        d, _, _ = make_repo({"docs/x.md": "# x\n"})
        code, _, err = run_ci(["--platform", "jenkins", "--repo", d], {"JENKINS_URL": "x", "GIT_COMMIT": "HEAD"})
        self.assertEqual(code, 3)
        self.assertIn("diffverdict doctor", err)


@needs_git
class IgnoreTests(unittest.TestCase):
    def run_in(self, d: str, *args: str) -> tuple[int, str]:
        out, old = io.StringIO(), os.getcwd()
        os.chdir(d)
        try:
            with redirect_stdout(out), redirect_stderr(out):
                return cli.main(["ignore", *args]), out.getvalue()
        finally:
            os.chdir(old)

    def test_writes_a_waiver_that_works(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        path = os.path.join(d, "diffverdict.toml")
        with open(path, "w") as fh:
            fh.write("# mine\n[gates]\npillar_floor = 50")
        code, out = self.run_in(d, "sec-sqli", "--path", "public/*", "--reason", 'the "id" is a constant')
        self.assertEqual(code, 0, out)
        self.assertIn("once it is merged", out)
        cfg = load_config(path)
        self.assertEqual((cfg["gates"]["pillar_floor"], cfg["suppress"]),
                         (50, [{"rule": "SEC-SQLI", "path": "public/*", "reason": 'the "id" is a constant'}]))
        with open(path) as fh:
            self.assertTrue(fh.read().startswith("# mine\n"))

    def test_refuses_what_would_have_no_effect(self):
        d, _, _ = make_repo({"public/product.php": SQLI_PHP})
        ok = {"rule": "SEC-SQLI", "--path": "public/*", "--reason": "r"}
        for change, want in (({"rule": "SEC-SQLL"}, "SEC-SQLI"), ({"--path": "nope/*"}, "matches"), ({"--reason": " "}, "why"),
                             ({"--expires": "2020-01-01"}, "past"), ({"--expires": "soon"}, "date")):
            a = {**ok, **change}
            code, out = self.run_in(d, a.pop("rule"), *(x for kv in a.items() for x in kv))
            self.assertEqual(code, 3, out)
            self.assertIn(want, out)
        self.assertFalse(os.path.exists(os.path.join(d, "diffverdict.toml")))


@needs_git
class FirstCommandTests(unittest.TestCase):
    def test_nothing_to_review_names_what_to_try(self):
        d, _, _ = make_repo({"a.py": "x = 1\n"})
        git(d, "checkout", "-q", "main")
        self.assertNotIn("Try instead", run(["review", "--worktree", "--base", "main", "--repo", d])[1])     # one commit
        Path(d, "b.md").write_text("text\n")
        git(d, "add", "-A")
        git(d, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "Second")
        code, out, _ = run(["review", "--worktree", "--base", "main", "--repo", d])
        self.assertEqual(code, 0)
        self.assertIn("--git HEAD~1..HEAD", out)
        self.assertIn("backtest --path .", out)
        self.assertNotIn("Try instead", run(["review", "--worktree", "--base", "main", "--repo", d, "--format", "json"])[1])

    def test_version(self):
        out = subprocess.run([sys.executable, "-m", "diffverdict", "--version"], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, f"diffverdict {__version__}"))


class PinnedVersionTests(unittest.TestCase):
    """Templates and docs pin a DiffVerdict release; after a version bump they must follow (see /release)."""
    PLACES = ["integrations", "examples", "docs/integrations.md", "docs/tutorial.md", "README.md",
              ".pre-commit-hooks.yaml"]

    def _files(self):
        for place in self.PLACES:
            p = Path(ROOT, place)
            if p.is_dir():
                yield from (f for f in p.rglob("*") if f.is_file() and f.suffix in (".yml", ".yaml", ".groovy", ".md"))
            elif p.exists():
                yield p

    def test_pins_match_the_package_version(self):
        major = __version__.split(".")[0]
        files = list(self._files())
        if not files:
            self.skipTest("integrations/ not present (e.g. Docker image)")
        for f in files:
            text = f.read_text(errors="replace")
            rel = f.relative_to(ROOT)
            self.assertNotIn("<your-org>", text, rel)
            for tag in re.findall(r"diffverdict/diffverdict(?:\.git)?[@/](v\d+\.\d+\.\d+)", text):
                self.assertEqual(tag, onboarding.RELEASE_TAG, f"{rel} pins {tag}; bump it to {onboarding.RELEASE_TAG}")
            for tag in re.findall(r"diffverdict/(?:action|diffverdict)@(v\d+)\b(?!\.)", text):
                self.assertEqual(tag, f"v{major}", f"{rel} pins the action at {tag}; use v{major}")
            for tag in re.findall(r"^\s*rev: (v[\d.]+)", text, re.M):
                self.assertEqual(tag, onboarding.RELEASE_TAG, f"{rel}: pre-commit rev {tag}")


if __name__ == "__main__":
    unittest.main()
