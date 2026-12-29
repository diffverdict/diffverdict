"""`diffverdict init` and `diffverdict doctor`: set up an integration in one command, then check it.

`init` looks at the repository (its CI files and the `origin` remote), writes the pipeline file for that
CI, and prints the few steps only a person can do (make the check required, add a token). It only ever
creates new files: a CI config that already exists is never edited, because YAML can't be merged safely
with the standard library. For those, `init` prints the exact snippet to paste and where.

`doctor` checks what usually goes wrong: a shallow clone, a base branch that isn't fetched, a config file
that doesn't parse or has a misspelt section, a missing token for the PR comment, a hosted-platform URL
without an API key. Every problem comes with the fix. It runs locally and inside CI.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from . import __version__, gitutil, rulebook
from .config import CONFIG_NAMES, DEFAULTS

REPO_SLUG = "diffverdict/diffverdict"
ACTION_SLUG = "diffverdict/action"   # thin action repo listed on GitHub Marketplace
REPO_URL = f"https://github.com/{REPO_SLUG}"
RELEASE_TAG = f"v{__version__}"                       # templates pin this; tests keep them in step
ACTION_REF = f"{ACTION_SLUG}@v{__version__.split('.')[0]}"   # the moving major tag GitHub Action users pin
PIP_SOURCE = f"git+{REPO_URL}.git@{RELEASE_TAG}"
RAW_URL = f"https://raw.githubusercontent.com/{REPO_SLUG}/{RELEASE_TAG}"

INIT_PLATFORMS = ("github", "gitea", "gitlab", "bitbucket", "azure", "jenkins", "circleci")
LABELS = {"github": "GitHub Actions", "gitea": "Gitea / Forgejo Actions", "gitlab": "GitLab CI",
          "bitbucket": "Bitbucket Pipelines", "azure": "Azure Pipelines", "jenkins": "Jenkins",
          "circleci": "CircleCI"}
# CI config files that give the platform away, most specific first
CI_MARKERS = (
    (".gitea/workflows", "gitea"), (".forgejo/workflows", "gitea"), (".github/workflows", "github"),
    (".gitlab-ci.yml", "gitlab"), ("bitbucket-pipelines.yml", "bitbucket"),
    ("azure-pipelines.yml", "azure"), (".azure-pipelines", "azure"),
    ("Jenkinsfile", "jenkins"), (".circleci/config.yml", "circleci"),
)


# -- detection --------------------------------------------------------------------------------
def platform_from_remote(url: str) -> str | None:
    u = url.lower()
    if "github.com" in u:
        return "github"
    if "bitbucket.org" in u:
        return "bitbucket"
    if "dev.azure.com" in u or "visualstudio.com" in u:
        return "azure"
    if "gitlab" in u:
        return "gitlab"
    if "gitea" in u or "forgejo" in u or "codeberg.org" in u:
        return "gitea"
    return None


def ci_platforms_in(root: Path) -> list[str]:
    found: list[str] = []
    for marker, platform in CI_MARKERS:
        if (root / marker).exists() and platform not in found:
            found.append(platform)
    return found


def detect_setup(root: Path) -> tuple[str | None, str]:
    """(platform, why) for the repository at `root`; platform is None when it can't be told."""
    remote = gitutil.run_git(["remote", "get-url", "origin"], str(root), check=False).strip()
    from_remote = platform_from_remote(remote) if remote else None
    in_files = ci_platforms_in(root)
    if len(in_files) == 1:
        return in_files[0], "found its CI config"
    if len(in_files) > 1:
        if from_remote in in_files:
            return from_remote, f"several CI configs; picked the one matching the remote {remote}"
        return None, "several CI configs found (" + ", ".join(LABELS[p] for p in in_files) + "); pass --platform"
    if from_remote:
        return from_remote, f"from the `origin` remote {remote}"
    return None, "no CI config and no recognisable `origin` remote; pass --platform"


def vendored_path(root: Path) -> str | None:
    """Path of a DiffVerdict copy inside the repository (so templates can be used from it), if any."""
    here = Path(__file__).resolve().parent.parent       # the folder that contains diffverdict/
    try:
        rel = here.relative_to(root.resolve())
    except ValueError:
        rel = None
    if rel is not None and str(rel) not in ("", ".") and (here / "integrations").is_dir():
        return rel.as_posix()
    cand = root / "tools" / "diffverdict"
    if (cand / "diffverdict").is_dir() and (cand / "integrations").is_dir():
        return "tools/diffverdict"
    return None


# -- what init writes -------------------------------------------------------------------------
@dataclass
class Plan:
    platform: str
    files: dict[str, str] = field(default_factory=dict)          # path -> content (new files only)
    snippets: list[tuple[str, str]] = field(default_factory=list)  # (where to paste it, text)
    steps: list[str] = field(default_factory=list)                # what only a person can do


def _github_workflow(hosted: bool, gitea: bool) -> str:
    env = ""
    if hosted:
        env = ("        env:   # DiffVerdict Cloud: the project's central policy applies and the review is recorded\n"
               "          DIFFVERDICT_SERVER: ${{ vars.DIFFVERDICT_SERVER }}\n"
               "          DIFFVERDICT_API_KEY: ${{ secrets.DIFFVERDICT_API_KEY }}\n")
    head = "# Written by `diffverdict init`." + (" Gitea / Forgejo run GitHub-style workflows." if gitea else "")
    # Forgejo resolves a short `uses: owner/repo` against its own action mirror (data.forgejo.org), which
    # doesn't carry the action; a full URL works on Gitea and Forgejo alike.
    action = f"https://github.com/{ACTION_REF}" if gitea else ACTION_REF
    runs_on = ("ubuntu-latest   # a label your runner has; its image needs python3 (3.11+) and git"
               if gitea else "ubuntu-latest")
    # Gitea's and Forgejo's runners may lack the Node 24 that v5 needs, and they have no merge queue
    checkout = "v4" if gitea else "v5"
    edited = "    types: [opened, synchronize, reopened, edited]   # edited: a new title or description is reviewed too"
    if not gitea:
        edited += "\n  merge_group:    # only if you use a merge queue: lets this check report there"
    return f"""{head}
# Gates every pull request: one PR comment kept up to date, annotations on the changed lines,
# and a red check on FAIL. Options: {REPO_URL}/blob/main/docs/integrations.md#github-actions
name: diffverdict
on:
  pull_request:   # not pull_request_target: that would run fork code with a write token
{edited}
permissions:
  contents: read
  pull-requests: write    # the PR comment

jobs:
  diffverdict:
    runs-on: {runs_on}
    steps:
      - uses: actions/checkout@{checkout}
        with:
          fetch-depth: 0  # DiffVerdict diffs base...head, so it needs the history
      - uses: {action}
        with:
          fail-on: fail   # fail | review | never
{env}"""


def _gitlab_include(vendored: str | None) -> str:
    if vendored:
        return f"include:\n  - local: {vendored}/integrations/gitlab/diffverdict.gitlab-ci.yml\n"
    return f"include:\n  - remote: {RAW_URL}/integrations/gitlab/diffverdict.gitlab-ci.yml\n"


def _install_sh(py: str = "python3") -> str:
    return f'{py} -m pip install --quiet --disable-pip-version-check "${{DIFFVERDICT_SOURCE:-{PIP_SOURCE}}}"'


def _bitbucket_step() -> str:
    return f"""definitions:
  steps:
    - step: &diffverdict
        name: DiffVerdict
        image: python:3.12
        clone:
          depth: full     # DiffVerdict diffs base...head, so it needs the history
        script:
          - {_install_sh()}
          - git fetch --no-tags origin "+refs/heads/$BITBUCKET_PR_DESTINATION_BRANCH:refs/remotes/origin/$BITBUCKET_PR_DESTINATION_BRANCH"
          - diffverdict ci --platform bitbucket --fail-on "${{DIFFVERDICT_FAIL_ON:-fail}}" --markdown diffverdict.md --junit test-results/diffverdict-junit.xml
        artifacts:
          - diffverdict.md
          - test-results/**
"""


def _azure_pipeline(vendored: str | None, hosted: bool) -> str:
    hosted_env = ("      DIFFVERDICT_SERVER: $(DIFFVERDICT_SERVER)\n"
                  "      DIFFVERDICT_API_KEY: $(DIFFVERDICT_API_KEY)   # secret variable\n") if hosted else ""
    if vendored:
        body = f"""  - template: {vendored}/integrations/azure-devops/diffverdict.yml
    parameters:
      diffverdictPath: {vendored}
      failOn: fail        # fail | review | never
"""
        if hosted:
            body = "  # DiffVerdict Cloud: map DIFFVERDICT_SERVER and DIFFVERDICT_API_KEY into the job's env\n" + body
    else:
        body = f"""  - task: UsePythonVersion@0
    inputs:
      versionSpec: "3.12"
  - bash: |
      set -eu
      case "${{DIFFVERDICT_GITHUB_TOKEN:-}}" in '$('*) unset DIFFVERDICT_GITHUB_TOKEN ;; esac
      {_install_sh('python')}
      python -m diffverdict ci --platform azure --fail-on fail \\
        --markdown "$AGENT_TEMPDIRECTORY/diffverdict.md" --junit "$AGENT_TEMPDIRECTORY/diffverdict-junit.xml"
    name: diffverdict
    displayName: DiffVerdict
    condition: and(succeeded(), eq(variables['Build.Reason'], 'PullRequest'))
    env:
      SYSTEM_ACCESSTOKEN: $(System.AccessToken)              # the PR thread on Azure Repos
      DIFFVERDICT_GITHUB_TOKEN: $(DIFFVERDICT_GITHUB_TOKEN)  # GitHub repositories only (secret variable)
{hosted_env}  - task: PublishTestResults@2
    condition: and(succeededOrFailed(), eq(variables['Build.Reason'], 'PullRequest'))
    inputs:
      testResultsFormat: JUnit
      testResultsFiles: $(Agent.TempDirectory)/diffverdict-junit.xml
      testRunTitle: DiffVerdict
"""
    return f"""# Written by `diffverdict init`: a pipeline of its own that gates pull requests with DiffVerdict.
# FAIL fails the build, REVIEW finishes "succeeded with issues" (orange).
# Options: {REPO_URL}/blob/main/docs/integrations.md#azure-pipelines
trigger: none
pr:
  branches:
    include: ["*"]

pool:
  vmImage: ubuntu-latest

steps:
  - checkout: self
    fetchDepth: 0         # DiffVerdict diffs base...head, so it needs the history
{body}"""


def _jenkins_stage() -> str:
    return """stage('DiffVerdict') {
  when { changeRequest() }
  steps { diffverdict(failOn: 'fail') }   // add tokenCredentialsId: '<credential id>' for the PR comment
}"""


def _circleci_job(branch: str) -> str:
    return f"""  diffverdict:
    docker:
      - image: cimg/python:3.12
    steps:
      - checkout
      - run:
          name: DiffVerdict
          command: |
            {_install_sh()}
            git fetch --no-tags origin "+refs/heads/{branch}:refs/remotes/origin/{branch}" || true
            mkdir -p diffverdict-report/junit
            diffverdict ci --platform circleci --base-branch {branch} --fail-on fail \\
              --markdown diffverdict-report/diffverdict.md --junit diffverdict-report/junit/diffverdict.xml
      - store_test_results:
          path: diffverdict-report/junit
      - store_artifacts:
          path: diffverdict-report
"""


def _hosted_step(where: str) -> str:
    return (f"DiffVerdict Cloud: add DIFFVERDICT_SERVER and DIFFVERDICT_API_KEY (secret) {where}. "
            "Create the key in the dashboard under Integrate -> API keys.")


WRITTEN_BY = "Written by `diffverdict init`: gate every pull request with DiffVerdict."


def _file_or_snippets(plan: Plan, root: Path, rel: str, whole: str, snippets: list[tuple[str, str]]) -> None:
    """Write `rel` when the repository has none; otherwise show what to paste into the existing one."""
    if (root / rel).exists():
        plan.snippets += snippets
    else:
        plan.files[rel] = whole


def _plan_github(plan: Plan, root: Path, vendored: str | None, hosted: bool) -> str:
    gitea = plan.platform == "gitea"
    folder = ".github/workflows"
    if gitea:
        folder = ".forgejo/workflows" if (root / ".forgejo").is_dir() else ".gitea/workflows"
    plan.files[f"{folder}/diffverdict.yml"] = _github_workflow(hosted, gitea)
    plan.steps.append("Gitea / Forgejo: enable Actions for the repository and make `diffverdict` a required "
                      "status check in the branch protection rule." if gitea else
                      "Make the `diffverdict` check required: Settings -> Rules -> Rulesets (or Branch "
                      "protection) -> Require status checks. Otherwise a red check doesn't stop the merge.")
    return "as an Actions variable and secret"


def _plan_gitlab(plan: Plan, root: Path, vendored: str | None, hosted: bool) -> str:
    include = _gitlab_include(vendored)
    _file_or_snippets(plan, root, ".gitlab-ci.yml", f"# {WRITTEN_BY}\nstages: [test]\n\n{include}",
                      [("Add to .gitlab-ci.yml (merge it into an `include:` list you already have; the job "
                        "runs in the `test` stage)", include)])
    plan.steps.append("Settings -> Merge requests -> turn on \"Pipelines must succeed\", so FAIL blocks the merge.")
    plan.steps.append("Optional, for the MR note: create a project access token (role Reporter, scope `api`) "
                      "and add it as a masked CI/CD variable DIFFVERDICT_GITLAB_TOKEN.")
    return "as masked CI/CD variables"


def _plan_bitbucket(plan: Plan, root: Path, vendored: str | None, hosted: bool) -> str:
    step = _bitbucket_step()
    run_it = "pipelines:\n  pull-requests:\n    '**':\n      - step: *diffverdict\n"
    _file_or_snippets(plan, root, "bitbucket-pipelines.yml", f"# {WRITTEN_BY}\n{step}\n{run_it}",
                      [("Add to bitbucket-pipelines.yml (merge `definitions:` with yours)", step),
                       ("...and run it on pull requests", run_it)])
    plan.steps.append("Enable Pipelines (Repository settings -> Pipelines -> Settings) if it isn't on yet.")
    plan.steps.append("Repository settings -> Merge checks -> require a minimum of 1 successful build.")
    plan.steps.append("Optional, for the PR comment: a repository access token with \"Pull requests: Write\" "
                      "as a secured repository variable DIFFVERDICT_BITBUCKET_TOKEN.")
    return "as secured repository variables"


def _plan_azure(plan: Plan, root: Path, vendored: str | None, hosted: bool) -> str:
    name = ".azure-pipelines/diffverdict.yml"
    plan.files[name] = _azure_pipeline(vendored, hosted)
    plan.steps.append(f"Pipelines -> New pipeline -> your repository -> Existing YAML file -> {name}.")
    plan.steps.append("Repos -> Branches -> (target branch) -> Branch policies -> Build validation -> add that "
                      "pipeline as required.")
    plan.steps.append("Azure Repos: give the \"<project> Build Service\" identity \"Contribute to pull "
                      "requests\" on the repository, for the PR thread. GitHub repositories: a secret variable "
                      "DIFFVERDICT_GITHUB_TOKEN instead.")
    return "as pipeline variables"


def _plan_jenkins(plan: Plan, root: Path, vendored: str | None, hosted: bool) -> str:
    stage = _jenkins_stage()
    indented = "\n".join("    " + line for line in stage.splitlines())
    whole = (f"// {WRITTEN_BY}\n@Library('diffverdict') _\n\npipeline {{\n  agent any\n  stages {{\n"
             f"{indented}\n  }}\n}}\n")
    _file_or_snippets(plan, root, "Jenkinsfile", whole,
                      [("Add this stage to your Jenkinsfile (and `@Library('diffverdict') _` at the top)", stage)])
    plan.steps.append(f"Manage Jenkins -> System -> Global Pipeline Libraries: add `diffverdict`, Git "
                      f"{REPO_URL}.git, default version {RELEASE_TAG}, library path `integrations/jenkins/`.")
    plan.steps.append("Use a Multibranch Pipeline job so pull requests build. Optional, for the PR comment: a "
                      "\"Secret text\" credential with a forge token, passed as tokenCredentialsId in the stage.")
    return "as credentials exposed to the stage with withCredentials"


def _plan_circleci(plan: Plan, root: Path, vendored: str | None, hosted: bool) -> str:
    branch = (gitutil.default_base(str(root)) or "origin/main").removeprefix("origin/")
    job = _circleci_job(branch)
    workflow = f"  pr:\n    jobs:\n      - diffverdict:\n          filters: {{ branches: {{ ignore: {branch} }} }}\n"
    _file_or_snippets(plan, root, ".circleci/config.yml",
                      f"# {WRITTEN_BY}\nversion: 2.1\n\njobs:\n{job}\nworkflows:\n{workflow}",
                      [(f"Add under `jobs:` in .circleci/config.yml ({branch} is the branch pull requests "
                        "target)", job), ("...and under `workflows:`", workflow)])
    plan.steps.append("Project settings -> Advanced -> turn on \"Only build pull requests\", and make the "
                      "`diffverdict` job a required status check on your forge.")
    plan.steps.append("Recommended: a forge token (DIFFVERDICT_GITHUB_TOKEN, ..._GITLAB_TOKEN or "
                      "..._BITBUCKET_TOKEN) in a context, so DiffVerdict reads the PR's real base and comments.")
    return "to a context used by the job"


PLANNERS = {"github": _plan_github, "gitea": _plan_github, "gitlab": _plan_gitlab, "bitbucket": _plan_bitbucket,
            "azure": _plan_azure, "jenkins": _plan_jenkins, "circleci": _plan_circleci}


def build_plan(root: Path, platform: str, hosted: bool = False) -> Plan:
    plan = Plan(platform)
    secrets_where = PLANNERS[platform](plan, root, vendored_path(root), hosted)
    if hosted:
        plan.steps.append(_hosted_step(secrets_where))
    return plan


# -- git hooks --------------------------------------------------------------------------------
HOOK_MARK = "# diffverdict-hook"
PRE_COMMIT_SNIPPET = f"""repos:
  - repo: {REPO_URL}
    rev: {RELEASE_TAG}
    hooks:
      - id: diffverdict          # every commit: the staged changes
      - id: diffverdict-push     # every push (pre-commit install --hook-type pre-push)
"""


def hook_script(mode: str) -> str:
    """A git hook that runs this DiffVerdict with this interpreter, so it works from a venv or a vendored copy.
    When that copy is gone (`uv cache clean`, a deleted venv) it tries the installed command, and without one lets
    the commit through and says so: a missing tool is no verdict (decision 0030)."""
    pkg_parent = str(Path(__file__).resolve().parent.parent)
    flag = "--staged" if mode == "pre-commit" else "--pre-push"
    return (f"#!/bin/sh\n{HOOK_MARK} (written by `diffverdict init --hooks`; DIFFVERDICT_HOOK_DISABLE=1 skips it)\n"
            '[ "${DIFFVERDICT_HOOK_DISABLE:-}" = "1" ] && exit 0\n'
            f"py={shlex.quote(sys.executable)}\nlib={shlex.quote(pkg_parent)}\n"
            'if [ -x "$py" ] && [ -f "$lib/diffverdict/__init__.py" ]; then\n'
            f'  PYTHONPATH="$lib${{PYTHONPATH:+:$PYTHONPATH}}" exec "$py" -m diffverdict review {flag} --brief --fail-on fail\n'
            "elif command -v diffverdict >/dev/null 2>&1; then\n"
            f"  exec diffverdict review {flag} --brief --fail-on fail\n"
            "fi\n"
            'echo "diffverdict: NOT CHECKED: the DiffVerdict this hook was installed with is gone." >&2\n'
            f'echo "diffverdict: install it again, then run: {REPAIR}" >&2\n')


REPAIR = "diffverdict init --hooks --force"


def _in_uv_cache() -> bool:
    """`uvx diffverdict` runs from uv's cache, which `uv cache clean` empties."""
    return "archive-v" in str(Path(__file__).resolve()) or "/uv/environments-v" in str(Path(sys.executable)).replace("\\", "/")


def hook_problem(path: Path) -> str:
    """Why an installed DiffVerdict hook can't run the check, or "" when it can."""
    text = path.read_text(errors="replace") if path.is_file() else ""
    if HOOK_MARK not in text:
        return ""               # written by hand or by another tool: nothing recorded to test
    m = re.search(r"^py=(.+)$", text, re.M) or re.search(r"exec (\S+|'[^']+') -m diffverdict", text)
    lib = re.search(r"^lib=(.+)$", text, re.M) or re.search(r"^PYTHONPATH=('[^']*'|[^$\s]*)", text, re.M)
    if not m:
        return ""
    py, where = shlex.split(m.group(1))[0], (shlex.split(lib.group(1)) or [""])[0] if lib else ""
    try:
        if subprocess.run([py, "-c", "import diffverdict"], capture_output=True, timeout=20,
                          env={**os.environ, "PYTHONPATH": where}, cwd="/").returncode == 0:
            return ""
    except (OSError, subprocess.TimeoutExpired):
        pass
    if re.search(r"^py=", text, re.M) and shutil.which("diffverdict"):
        return ""               # the hook falls back to the installed command
    return f"the DiffVerdict that {path.name} was installed with ({py}) is gone or can't start"


def hooks_dir(root: Path) -> Path:
    custom = gitutil.run_git(["config", "--get", "core.hooksPath"], str(root), check=False).strip()
    if custom:
        return (root / custom) if not os.path.isabs(custom) else Path(custom)
    git_dir = gitutil.run_git(["rev-parse", "--git-common-dir"], str(root)).strip()
    return (Path(git_dir) if os.path.isabs(git_dir) else root / git_dir) / "hooks"


def install_hooks(root: Path, force: bool, dry_run: bool) -> list[str]:
    """Install pre-commit and pre-push hooks; returns lines describing what happened."""
    if (root / ".pre-commit-config.yaml").exists():
        return ["This repository uses pre-commit; add to .pre-commit-config.yaml instead:",
                *("    " + line for line in PRE_COMMIT_SNIPPET.splitlines()),
                "  then: pre-commit install && pre-commit install --hook-type pre-push"]
    out = []
    folder = hooks_dir(root)
    for mode in ("pre-commit", "pre-push"):
        path = folder / mode
        if path.exists() and not force and HOOK_MARK not in path.read_text(errors="replace"):
            out.append(f"skipped {path}: a {mode} hook already exists (add "
                       f"`diffverdict review {'--staged' if mode == 'pre-commit' else '--pre-push'} --fail-on fail` "
                       "to it, or rerun with --force to replace it)")
            continue
        if not dry_run:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(hook_script(mode), encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        out.append(f"{'would install' if dry_run else 'installed'} {path} (blocks on FAIL)")
    if _in_uv_cache():
        out.append("note: this DiffVerdict runs from uv's cache, and the hooks stop checking when that is cleaned. "
                   "To keep them working: uv tool install diffverdict")
    return out


# -- `diffverdict init` -----------------------------------------------------------------------
def _write_files(plan: Plan, root: Path, force: bool, dry_run: bool) -> tuple[bool, int]:
    """Write the plan's new files; returns (an unrelated file was in the way, files written)."""
    blocked, written = False, 0
    for rel, content in plan.files.items():
        path = root / rel
        if path.exists() and not force:
            if "diffverdict" in path.read_text(errors="replace").lower():
                print(f"  = {rel} already runs DiffVerdict; left as it is (--force rewrites it)")
            else:
                print(f"  ! {rel} exists; not touching it (--force replaces it)", file=sys.stderr)
                blocked = True
            continue
        if dry_run:
            print(f"  would write {rel}:\n" + "".join(f"      {ln}\n" for ln in content.splitlines()))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            print(f"  + wrote {rel}")
            written += 1
    return blocked, written


def cmd_init(a: argparse.Namespace) -> int:
    repo = a.repo or "."
    if not gitutil.is_repo(repo):
        print("diffverdict init: not inside a git repository (run it from the repository you want to gate, "
              "or pass --repo)", file=sys.stderr)
        return 2
    root = Path(gitutil.toplevel(repo))
    if a.platform == "auto":
        platform, why = detect_setup(root)
        if platform is None and a.hooks:
            # local checks only (no CI yet): the hooks need no platform, so install them instead of refusing
            print(f"DiffVerdict {__version__}: installing git hooks only (no CI found; "
                  f"`diffverdict init --platform <ci>` sets up one of {', '.join(INIT_PLATFORMS)} later)\n")
            for line in install_hooks(root, a.force, a.dry_run):
                print(f"  {line}")
            return 0
        if platform is None:
            print(f"diffverdict init: {why}: one of {', '.join(INIT_PLATFORMS)}", file=sys.stderr)
            print("diffverdict init: no CI? `diffverdict init --hooks` checks every commit and push on this machine, "
                  "and `diffverdict review` checks what you have right now", file=sys.stderr)
            return 2
    else:
        platform, why = a.platform, "chosen with --platform"
    print(f"DiffVerdict {__version__}: setting up {LABELS[platform]}: {why}\n")
    plan = build_plan(root, platform, hosted=a.hosted)

    blocked, written = _write_files(plan, root, a.force, a.dry_run)
    for where, text in plan.snippets:
        print(f"\n  {where}:\n" + "".join(f"      {ln}\n" for ln in text.splitlines()))

    if a.hooks:
        print()
        for line in install_hooks(root, a.force, a.dry_run):
            print(f"  {line}")

    steps = []
    if written:
        steps.append("Commit the new file(s) and open a pull request: DiffVerdict reviews that PR first.")
    steps += plan.steps
    steps.append("Optional: copy diffverdict.toml from the DiffVerdict repository to tune the gate "
                 f"({REPO_URL}/blob/main/diffverdict.toml); `diffverdict doctor` checks it.")
    print("\nNext steps:")
    for i, step in enumerate(steps, 1):
        print(f"  {i}. {step}")
    print("\nSee what it would have said about your recent history: `diffverdict backtest --path .`")
    if not a.hooks:
        print("Catch problems before they reach CI: `diffverdict init --hooks` installs commit and push hooks.")
    return 1 if blocked else 0


# -- `diffverdict doctor` ---------------------------------------------------------------------
OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    status: str
    what: str
    fix: str = ""


def _config_checks(root: Path, explicit: str | None) -> list[Check]:
    path = Path(explicit) if explicit else next((root / n for n in CONFIG_NAMES if (root / n).exists()), None)
    if path is None:
        return [Check(OK, "no diffverdict.toml: using the built-in defaults")]
    if not path.exists():
        return [Check(FAIL, f"config {path} does not exist", "fix the --config path")]
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as e:
        return [Check(FAIL, f"{path.name} is not valid TOML: {e}", "fix the syntax; every run would fail on it")]
    out = [Check(OK, f"config {path.name} parses")]
    known = set(DEFAULTS) | {"suppress"}
    for key in sorted(set(data) - known):
        out.append(Check(WARN, f"{path.name}: unknown section [{key}] is ignored",
                         "known sections: " + ", ".join(sorted(known))))
    pillars = data.get("pillars") if isinstance(data.get("pillars"), dict) else {}
    for key in sorted(set(pillars) - set(DEFAULTS["pillars"])):
        out.append(Check(WARN, f"{path.name}: unknown pillar [pillars.{key}] is ignored",
                         "pillars: " + ", ".join(DEFAULTS["pillars"])))
    for problem in rulebook.config_problems(data, gitutil.tracked_files(str(root))):
        out.append(Check(WARN, f"{path.name}: {problem}", "`diffverdict rules` lists the ids, `diffverdict explain "
                                                          "RULE` shows the settings one accepts"))
    return out


def _ci_checks(platform: str, root: Path, env: Mapping[str, str]) -> list[Check]:
    from .ci import CONTEXTS, FETCH_HINT, TOKEN_VARS, CIError, resolve_base
    out = [Check(OK, f"running in {LABELS.get(platform, platform)}")]
    try:
        ctx = CONTEXTS[platform](env)
    except CIError as e:
        return out + [Check(FAIL, f"no pull request to review: {e}")]
    try:
        base = resolve_base(ctx, str(root))
        out.append(Check(OK, f"base {base} is in the clone"))
    except (CIError, gitutil.GitError) as e:
        out.append(Check(FAIL, str(e), f"use {FETCH_HINT.get(platform, 'a full clone')}"))
    if not gitutil.rev_exists(ctx.head, str(root)):
        out.append(Check(FAIL, f"head commit {ctx.head} is not in the clone",
                         f"use {FETCH_HINT.get(platform, 'a full clone')}"))
    if not ctx.forge:
        out.append(Check(WARN, "can't tell where the pull request lives, so no PR comment",
                         "Jenkins: build from a multibranch PR job; CircleCI: build pull requests only"))
    elif ctx.token:
        out.append(Check(OK, f"token for the {ctx.pr_word} comment found ({ctx.forge})"))
    else:
        names = " or ".join(TOKEN_VARS.get(ctx.forge, ())[:1]) or "a forge token"
        out.append(Check(WARN, f"no token for the {ctx.pr_word} comment: the gate works, it just won't comment",
                         f"set {names} (docs/integrations.md lists the scope per platform)"))
    return out


def _local_checks(root: Path, env: Mapping[str, str]) -> list[Check]:
    """Outside CI: what local reviews compare against, and whether CI and hooks are wired up."""
    out = []
    base = env.get("DIFFVERDICT_BASE") or gitutil.default_base(str(root))
    out.append(Check(OK, f"local reviews compare against {base}") if base else
               Check(WARN, "no base branch found for local reviews",
                     "git fetch origin, or set DIFFVERDICT_BASE=origin/<branch>"))
    wired = [LABELS[plat] for marker, plat in CI_MARKERS if _mentions_diffverdict(root / marker)]
    if wired:
        out.append(Check(OK, "CI runs DiffVerdict: " + ", ".join(dict.fromkeys(wired))))
    else:
        found = ci_platforms_in(root)
        hint = f" ({', '.join(LABELS[p] for p in found)} found)" if found else ""
        # without a CI or a known remote `init` asks for a platform, so name the command that works
        platform = detect_setup(root)[0]
        out.append(Check(WARN, f"no CI config runs DiffVerdict yet{hint}", "run `diffverdict init` to add it" if platform else
                         "no CI? `diffverdict init --hooks` checks every commit and push here; "
                         "otherwise `diffverdict init --platform <ci>`"))
    try:
        hooks = hooks_dir(root)
        have = [m for m in ("pre-commit", "pre-push") if _mentions_diffverdict(hooks / m)]
    except gitutil.GitError:
        have = []
    if have or _mentions_diffverdict(root / ".pre-commit-config.yaml"):
        broken = [p for m in have if (p := hook_problem(hooks / m))]
        out += [Check(FAIL, p, f"install DiffVerdict again, then `{REPAIR}`") for p in broken]
        if not broken:
            out.append(Check(OK, "git hooks run DiffVerdict" + (f" ({', '.join(have)})" if have else "")))
    return out


def _mentions_diffverdict(path: Path) -> bool:
    """True if the file (or a workflow file in the folder) runs DiffVerdict."""
    files = sorted(path.glob("*.y*ml")) if path.is_dir() else [path] if path.is_file() else []
    try:
        return any("diffverdict" in f.read_text(errors="replace").lower() for f in files)
    except OSError:
        return False


def _hosted_checks(env: Mapping[str, str]) -> list[Check]:
    server = env.get("DIFFVERDICT_SERVER", "")
    if not server:
        return []
    out = []
    if not server.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        out.append(Check(WARN, f"DIFFVERDICT_SERVER {server} is not https",
                         "use the https URL so the API key isn't sent in clear text"))
    if env.get("DIFFVERDICT_API_KEY"):
        out.append(Check(OK, f"hosted platform {server} with an API key"))
    else:
        out.append(Check(FAIL, "DIFFVERDICT_SERVER is set but DIFFVERDICT_API_KEY is not",
                         "create a key in the dashboard (Integrate -> API keys) and add it as a secret"))
    return out


def run_doctor(repo: str, config: str | None, env: Mapping[str, str]) -> list[Check]:
    from .ci import detect_platform
    v = sys.version_info
    checks = [Check(OK if v >= (3, 11) else FAIL, f"Python {v.major}.{v.minor}",
                    "" if v >= (3, 11) else "DiffVerdict needs Python 3.11 or newer")]
    try:
        gitutil.run_git(["--version"], repo)
    except gitutil.GitError:
        return checks + [Check(FAIL, "git is not installed", "install git; DiffVerdict diffs with it")]
    if not gitutil.is_repo(repo):
        return checks + [Check(FAIL, f"{os.path.abspath(repo)} is not a git repository",
                               "run doctor inside the repository, or pass --repo")]
    root = Path(gitutil.toplevel(repo))
    checks.append(Check(OK, f"git repository {root}"))
    platform = detect_platform(env)
    if gitutil.run_git(["rev-parse", "--is-shallow-repository"], str(root), check=False).strip() == "true":
        checks.append(Check(FAIL if platform else WARN, "the clone is shallow: base...head may not resolve",
                            "fetch full history (GitHub: fetch-depth: 0; GitLab: GIT_DEPTH: \"0\"; "
                            "locally: git fetch --unshallow)"))
    checks += _config_checks(root, config)
    checks += _ci_checks(platform, root, env) if platform else _local_checks(root, env)
    return checks + _hosted_checks(env)


def cmd_doctor(a: argparse.Namespace) -> int:
    checks = run_doctor(a.repo or ".", a.config, os.environ)
    width = max(len(c.status) for c in checks)
    print(f"DiffVerdict {__version__} doctor")
    for c in checks:
        print(f"  [{c.status:<{width}}] {c.what}")
        if c.fix and c.status != OK:
            print(f"  {' ' * (width + 2)} -> {c.fix}")
    fails = sum(c.status == FAIL for c in checks)
    warns = sum(c.status == WARN for c in checks)
    print(f"\n{fails} problem(s), {warns} warning(s)" if fails or warns else "\nAll good.")
    return 1 if fails else 0


def add_parsers(sub: argparse._SubParsersAction) -> None:
    i = sub.add_parser("init", help="set up DiffVerdict in this repository's CI (writes the pipeline file)",
                       description="Detects the CI from the repository, writes the pipeline file and prints "
                                   "the remaining manual steps. Never edits an existing CI config: it prints "
                                   "the snippet to paste instead.")
    i.add_argument("--platform", choices=["auto", *INIT_PLATFORMS], default="auto")
    i.add_argument("--repo", help="repository path (default: cwd)")
    i.add_argument("--hooks", action="store_true", help="also install git pre-commit and pre-push hooks")
    i.add_argument("--hosted", action="store_true",
                   help="wire DIFFVERDICT_SERVER / DIFFVERDICT_API_KEY for DiffVerdict Cloud")
    i.add_argument("--dry-run", action="store_true", help="show what would be written, write nothing")
    i.add_argument("--force", action="store_true", help="replace files init would write if they already exist")
    i.set_defaults(func=cmd_init)

    d = sub.add_parser("doctor", help="check the DiffVerdict setup here or in a CI job, with fixes")
    d.add_argument("--repo", help="repository path (default: cwd)")
    d.add_argument("--config", help="path to diffverdict.toml (default: found in the repository)")
    d.set_defaults(func=cmd_doctor)
