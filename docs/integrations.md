# Integrations

> **First time?** Follow the [step-by-step tutorial](tutorial.md): it covers the same integrations with
> one action per step. This page is the reference with every option.

DiffVerdict runs wherever Python 3.11+ runs and has no dependencies. Every integration below is a
thin layer over the same engine:

| Where | What you get | Files |
|---|---|---|
| [GitHub](#github-actions) | Required check, one PR comment kept up to date, inline annotations, job summary, optional SARIF | `action.yml` |
| [GitLab](#gitlab-ci) | Pipeline gate (FAIL red, REVIEW orange), one MR note, Code Quality widget | `integrations/gitlab/` |
| [Bitbucket Cloud](#bitbucket-pipelines) | Build gate, one PR comment, Code Insights report with annotations on the diff, Tests tab | `integrations/bitbucket/` |
| [Azure DevOps](#azure-pipelines) | Build validation gate (REVIEW orange), one PR thread that resolves itself, issues on the build summary, Tests tab | `integrations/azure-devops/` |
| [Jenkins](#jenkins) | `diffverdict()` shared-library step: FAIL fails the build, REVIEW makes it unstable; JUnit, Warnings NG, PR comment | `integrations/jenkins/` |
| [CircleCI](#circleci) | `diffverdict/review` orb job: gate, Tests tab, artifacts, PR comment | `integrations/circleci/` |
| [Gitea / Forgejo](#gitea--forgejo) | The GitHub Action, with comments through the Gitea API | `action.yml` |
| [pre-commit / git hooks](#pre-commit-and-git-hooks) | Block commits and pushes DiffVerdict would fail, before they reach CI | `.pre-commit-hooks.yaml` |
| [reviewdog](#reviewdog) | Inline review comments on any host reviewdog supports (incl. Gerrit) | `--format rdjson` |
| [Claude Code](#claude-code) | `/diffverdict:review` skill, MCP tools, hook that stops pushes/PRs DiffVerdict would fail | `.claude-plugin/`, `integrations/claude-code/` |
| [Codex and Copilot](#codex-and-copilot) | A hook that reviews before the agent pushes | `diffverdict/agent_hook.py`, `integrations/codex/`, `integrations/copilot/` |
| [Claude Desktop & other MCP clients](#mcp-server) | `review_diff` and `review_git` tools | `diffverdict/mcp_server.py` |
| [claude.ai](#claudeai) | A skill that runs DiffVerdict in Claude's sandbox, or a remote MCP connector | `integrations/claude-ai-skill/` |
| [Agent evals](#agent-evals-agent-eval-kit) | PRs that change an AI agent must pass its agent-eval-kit suite | `agenteval/`, `diffverdict/pillars/agent_eval.py` |
| [Anything else](#anything-else) | CLI exit codes, JSON, SARIF, Code Quality, HTTP API | |
| [Hosted platform](platform.md) | Any CI above with `DIFFVERDICT_SERVER` + `DIFFVERDICT_API_KEY`: central policy, history, dashboards, webhooks | `diffverdict/client.py` |

All of them read `diffverdict.toml` from the repository root, so a team tunes the gate in one place. With
`DIFFVERDICT_SERVER` set they use the hosted platform's project policy instead (see [platform.md](platform.md)),
which the repository can't change.

## Quick start: two commands

In the repository you want to gate:

```bash
uv tool install diffverdict        # or: pipx install diffverdict, or in a virtual environment: pip install diffverdict
diffverdict init
```

`init` works out your CI from the CI files and the `origin` remote, writes the pipeline file, and lists
the one or two steps only you can do, such as making the check required. Commit the file and open a pull
request: DiffVerdict reviews that PR first.

* It only **creates new files**. If your CI keeps everything in one file that already exists
  (`.gitlab-ci.yml`, `bitbucket-pipelines.yml`, `Jenkinsfile`, `.circleci/config.yml`), it prints the
  exact snippet to paste instead of editing YAML it can't merge safely.
* `--platform github|gitea|gitlab|bitbucket|azure|jenkins|circleci` skips the detection,
  `--dry-run` shows what it would write, `--hosted` wires `DIFFVERDICT_SERVER` and `DIFFVERDICT_API_KEY`
  for [DiffVerdict Cloud](platform.md), and `--hooks` also installs git hooks (see
  [pre-commit and git hooks](#pre-commit-and-git-hooks)).

| CI | What `init` writes | What you do |
|---|---|---|
| GitHub Actions | `.github/workflows/diffverdict.yml` | Make the `diffverdict` check required |
| Gitea / Forgejo | `.gitea/workflows/diffverdict.yml` (or `.forgejo/`) | Enable Actions, require the check |
| GitLab CI | `.gitlab-ci.yml` with one `include:` (or the snippet) | Turn on "Pipelines must succeed" |
| Bitbucket | `bitbucket-pipelines.yml` (or the step to paste) | Add a merge check |
| Azure Pipelines | `.azure-pipelines/diffverdict.yml`, a pipeline of its own | Create the pipeline, add it as build validation |
| Jenkins | `Jenkinsfile` (or the stage to paste) | Add the `diffverdict` shared library once |
| CircleCI | `.circleci/config.yml` with a plain job, no orb (or the job to paste) | Build pull requests only, require the job |

Then check the setup at any time, on your machine or as a step in the CI job:

```bash
diffverdict doctor
```

It reports what usually goes wrong, each with the fix: a shallow clone, a base branch that isn't
fetched, a workflow that doesn't run on pull requests, a `diffverdict.toml` that doesn't parse or has a
misspelt section or pillar, a missing token for the PR comment, `DIFFVERDICT_SERVER` without an API key.
It exits 1 when something would stop the gate from working. When `diffverdict ci` can't run, it points
at `doctor` too.

## Installing

The templates need nothing installed: with no other setting they install the release they were
written for. To control where DiffVerdict comes from instead:

* **pip** (what the templates do): `pip install "git+https://github.com/diffverdict/diffverdict.git@v7.11.0"`
  gives you a `diffverdict` command. Set `DIFFVERDICT_SOURCE` (GitLab, Bitbucket, the generated Azure
  and CircleCI files), `diffverdictSource` (Azure template), `source` (Jenkins, CircleCI orb) to another
  pip spec.
* **Vendor it**: copy this repository (or add it as a git submodule) under `tools/diffverdict`. Every
  template uses a copy there when it exists, and `diffverdict init` references its templates directly.
* **Docker**: `docker build -t diffverdict .` (the image runs `python -m diffverdict`).

## GitHub Actions

`action.yml` makes this repository a GitHub Action. In the repository you want to gate, add
`.github/workflows/diffverdict.yml` (full example: [examples/github-action.yml](../examples/github-action.yml)):

```yaml
name: diffverdict
on:
  pull_request:
    types: [opened, synchronize, reopened, edited]   # edited: a new title or description is reviewed too
  merge_group:    # only if you use a merge queue: lets this check report there
permissions:
  contents: read
  pull-requests: write
jobs:
  diffverdict:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
        with:
          fetch-depth: 0
      - uses: diffverdict/action@v7     # or @v7.11.0 to freeze it, or ./tools/diffverdict when vendored
```

Then make the `diffverdict` check **required** (Settings → Rules, or Branch protection). Otherwise a
red check doesn't stop the merge.

| Input | Default | |
|---|---|---|
| `fail-on` | `fail` | `fail`: red check only on FAIL; REVIEW shows as a warning. `review`: red on REVIEW too. `never`: report only |
| `comment` | `true` | One PR comment, edited on every push. It leads with what decides and how to fix it, and says what changed since the last push |
| `annotations` | `true` | Findings shown on the changed lines in "Files changed" |
| `config` | | Path to a `diffverdict.toml` that isn't at the repository root (read as it is on the base branch, like the default one) |
| `sarif` | `false` | Upload to code scanning (needs `security-events: write`, and code scanning must be available for the repo) |
| `coverage` | | Coverage reports of this job's tests, one path per line (see [Coverage of changed lines](#coverage-of-changed-lines)) |
| `approve` | `false` | Approve qualifying PASS PRs, withdraw when a push stops qualifying (see [Verdict actions](#verdict-actions-approve-route-label)) |
| `request-reviewers` | `false` | On REVIEW, request the CODEOWNERS of the changed files |
| `labels` | `false` | Label the PR `diffverdict/<decision>`, `diffverdict/risk-<level>`, `diffverdict/size-<size>` |
| `github-token` | `github.token` | Token used for the comment |

Outputs: `decision` (`pass` / `review` / `fail`) and `score`.

**Which config gates a PR.** `diffverdict ci` (every CI integration) reads `diffverdict.toml`, and a
`--config` file tracked in the repository, as it is on the PR's base branch, not from the PR checkout:
the PR is the change under review, and its copy could switch rules off or, through
`[pillars.llm_review] command`, run a program in the job. A PR that edits the config gets a warning that
the change applies once merged. A `--config` file outside the repository (written by the pipeline) is
read as is; `--config-from-head` restores the old behaviour for pipelines that never build untrusted PRs.
Marks in `.gitattributes` that keep a file out of a diff (`-diff`, `binary`) work the same way: they count once merged.

**Merge queues.** Keep the check required on the branch and keep the `merge_group:` trigger. In the queue it reports success
without a second review, because every pull request was reviewed before it could enter.

**Fork PRs.** Their token is read-only, so the comment can't be posted. The check, annotations
and job summary still work. Don't switch to `pull_request_target` to get a write token: running
fork code with a write token is the "pwn request" pattern, and DiffVerdict's own security pillar
flags it.

## GitLab CI

Include the template. Nothing else is required (full example: [examples/gitlab-ci.yml](../examples/gitlab-ci.yml)):

```yaml
include:
  - remote: https://raw.githubusercontent.com/diffverdict/diffverdict/v7.11.0/integrations/gitlab/diffverdict.gitlab-ci.yml
  # vendored copy instead: - local: tools/diffverdict/integrations/gitlab/diffverdict.gitlab-ci.yml
```

The job runs in the `test` stage; if your `.gitlab-ci.yml` lists `stages:`, make sure `test` is one of them.

The `diffverdict` job runs in merge request pipelines only:

* **FAIL** fails the job (red). **REVIEW** exits 2, which the template allows to fail, so it shows
  orange. Set `DIFFVERDICT_FAIL_ON: fail` to treat REVIEW as green, or `never` to report only.
* **Code Quality.** Findings appear in the merge request's Code Quality widget. PR-level findings
  such as a vague title have no file, so they appear only in the note.
* **MR note.** Create a project access token (role Reporter or higher, scope `api`) and store it
  as a masked CI/CD variable `DIFFVERDICT_GITLAB_TOKEN`. The job then posts one note and edits it on
  later pushes. It also reads the full MR description through the API, because
  `CI_MERGE_REQUEST_DESCRIPTION` can be truncated. Without the token the job still gates.
* To block the merge, turn on **Pipelines must succeed** in Settings → Merge requests.
* Extra flags go in `DIFFVERDICT_ARGS`, e.g. `--config ci/diffverdict.toml`.

## Bitbucket Pipelines

Copy the `diffverdict` step from [integrations/bitbucket/bitbucket-pipelines.yml](../integrations/bitbucket/bitbucket-pipelines.yml)
into your `bitbucket-pipelines.yml` and run it under `pipelines: pull-requests:`. Bitbucket can't
include YAML from another file, so it is a step to copy rather than an include.

* **FAIL** fails the step. **REVIEW** passes with a warning in the log; set the repository
  variable `DIFFVERDICT_FAIL_ON=review` to fail on it too.
* **Code Insights.** A "DiffVerdict" report on the PR, with an annotation on each changed line that
  has a finding. Inside Pipelines this goes through Bitbucket's auth proxy, so it needs no token.
* **PR comment.** Add a repository access token with the *Pull requests: Write* scope as a
  secured variable `DIFFVERDICT_BITBUCKET_TOKEN`. DiffVerdict posts one comment and edits it on later
  pushes, and reads the PR's title and description through the API (Pipelines doesn't provide them;
  without a token the head commit's message is used). With an Atlassian API token instead, also set
  `DIFFVERDICT_BITBUCKET_USER` to that account's email address. (App passwords stopped working in July 2026.)
* The JUnit report lands in `test-results/`, so it shows in the pipeline's **Tests** tab.
* To block merging: Repository settings → Merge checks → minimum successful builds (and, on
  Premium, "no failed Code Insights reports").

## Azure Pipelines

`diffverdict init` writes `.azure-pipelines/diffverdict.yml`, a pipeline of its own with the steps
inline, so nothing has to be vendored and no service connection is needed. Create a pipeline from that
file and add it under build validation.

To use the step template [integrations/azure-devops/diffverdict.yml](../integrations/azure-devops/diffverdict.yml)
from a vendored copy instead (full example: [examples/azure-pipelines.yml](../examples/azure-pipelines.yml)):

```yaml
steps:
  - checkout: self
    fetchDepth: 0
  - template: tools/diffverdict/integrations/azure-devops/diffverdict.yml
    parameters:
      failOn: fail            # fail | review | never
```

* **FAIL** fails the build. **REVIEW** finishes as *succeeded with issues* (orange).
* Findings of medium severity or worse appear as errors and warnings on the build summary, linked
  to the file and line. The markdown report is attached to the build summary, and the gate plus
  each finding show in the **Tests** tab.
* **Azure Repos PR thread.** One comment thread, edited on every push and marked *resolved* once
  the PR passes. Give the *<project> Build Service* identity **Contribute to pull requests** on the
  repository. The template passes `$(System.AccessToken)` for you.
* **GitHub repositories built in Azure Pipelines.** Set a secret variable `DIFFVERDICT_GITHUB_TOKEN`
  to get the PR comment on GitHub.
* Output variables `decision` and `score`: `$(diffverdict.decision)` in later steps.
* Make it a gate under Repos → Branches → branch policies → **Build validation**.

## Jenkins

A shared-library step. Under *Manage Jenkins → System → Global Pipeline Libraries*, add a library
named `diffverdict` that points at this repository with library path `integrations/jenkins/`.
Then, in a multibranch pipeline (full example: [examples/Jenkinsfile](../examples/Jenkinsfile)):

```groovy
@Library('diffverdict') _
pipeline {
  agent any
  stages {
    stage('DiffVerdict') {
      when { changeRequest() }
      steps { diffverdict(failOn: 'fail', tokenCredentialsId: 'diffverdict-github-token') }
    }
  }
}
```

* **FAIL** fails the build, **REVIEW** marks it *unstable* (yellow). `failOn: 'review'` fails on
  REVIEW, `failOn: 'never'` only reports. The step returns the decision.
* It fetches `CHANGE_TARGET`, publishes the JUnit report, archives the markdown, SARIF and JUnit
  files, and with `warningsNg: true` records the SARIF with the Warnings Next Generation plugin.
* **PR comment.** `tokenCredentialsId` names a *Secret text* credential. DiffVerdict works out from
  `CHANGE_URL` whether the PR lives on GitHub (incl. Enterprise), GitLab, Bitbucket Cloud or Gitea,
  reads the full description from there and posts one comment.
* Other options: `path`/`source` (where DiffVerdict comes from; by default the library's release is
  pip-installed), `base` (outside PR builds), `args`. Pin the library's default version to a tag, e.g.
  `v7.11.0`, so the step and the DiffVerdict it installs match.

## CircleCI

`diffverdict init` writes a plain job, no orb needed. To use the orb
[integrations/circleci/orb.yml](../integrations/circleci/orb.yml) instead, publish it under your
namespace (`circleci orb publish integrations/circleci/orb.yml <ns>/diffverdict@7.11.0`) or inline it,
then:

```yaml
version: 2.1
orbs:
  diffverdict: <ns>/diffverdict@7.11.0
workflows:
  pr:
    jobs:
      - diffverdict/review:
          base-branch: main
          filters: { branches: { ignore: main } }
```

CircleCI doesn't tell jobs which branch a PR targets, so `base-branch` is the fallback. With a forge
token in the job's environment (`DIFFVERDICT_GITHUB_TOKEN`, `DIFFVERDICT_GITLAB_TOKEN`,
`DIFFVERDICT_BITBUCKET_TOKEN`, from a context), DiffVerdict reads the PR's real base, title and
description from `CIRCLE_PULL_REQUEST` and posts one PR comment. The JUnit report goes to the
**Tests** tab and the reports are stored as artifacts. For a job of your own, use the
`diffverdict/review` command instead of the job.

## Verdict actions: approve, route, label

A comment tells people what to do; actions do it. Every `diffverdict ci` integration can, opt-in
([decision 0007](decisions/0007-verdict-actions.md)):

| Action | Flag / `[actions]` key | What it does | Forges |
|---|---|---|---|
| Approve | `--approve` / `approve = true` | Approves a PASS that is at most `approve_max_risk` (default `low`), touches nothing in `never_approve_paths` (CI files, CODEOWNERS, `diffverdict.toml`) and, on GitHub, comes from an owner, member or collaborator. A later run that doesn't qualify withdraws the approval. | GitHub, Gitea/Forgejo, GitLab, Bitbucket |
| Route | `--request-reviewers` / `request_reviewers = true` | On REVIEW, requests the CODEOWNERS of the changed files and the owners in `[actions.route]` (e.g. `"auth/" = ["@acme/security"]`). Never the author. | GitHub, Gitea/Forgejo, GitLab (users) |
| Label | `--labels` / `labels = true` | Keeps `diffverdict/pass\|review\|fail`, `diffverdict/risk-<level>`, `diffverdict/size-<xs..xl>` (and `diffverdict/ai-assisted`) in step; other labels are untouched. | GitHub, GitLab |
| Comment less | `comment_on = "problems"` | No pull request comment while everything passes. One from an earlier run shrinks to a line. | All that get a comment |

```toml
[actions]
approve = true
request_reviewers = true
labels = true

[actions.route]
"src/auth/" = ["@acme/security"]
"**/migrations/" = ["@dba-lead"]
```

The `[actions]` table and CODEOWNERS are read from the base branch, so a pull request can't approve itself
or choose its reviewers. Actions never change the decision or the exit code; a failed API call is a warning.
In observe mode (`[gates] mode = "observe"`) only labels are applied.

Permissions: GitHub needs `pull-requests: write` (and `issues: write` for labels on some setups), plus
Settings → Actions → General → "Allow GitHub Actions to create and approve pull requests" for approvals.
For a bot approval to count towards required approvals, use a token of a user or app that counts. GitLab
needs a token with `api` scope from a user who may approve. Bitbucket needs an access token or API token with
pull request write access. Other templates take the flags through `DIFFVERDICT_ARGS` (GitLab, Bitbucket) or
`args` (CircleCI orb, Jenkins step).

## Gitea / Forgejo

Gitea and Forgejo Actions run `action.yml` as is. Reference it by full URL,
`uses: https://github.com/diffverdict/action@v7` (what `diffverdict init --platform gitea` writes): Forgejo
resolves a short `owner/repo` against its own action mirror, which doesn't carry it. A mirror on your
instance works too. The runner's image needs `python3` (3.11+) and `git`, and `runs-on` must be a label
your runner has. DiffVerdict notices it runs there and posts the PR comment through the Gitea API
with `GITHUB_TOKEN` (or `DIFFVERDICT_GITEA_TOKEN`). Annotations appear in the job log. Leave `sarif` off:
code scanning upload is GitHub-only. Step by step: [integrations/gitea](../integrations/gitea/README.md).

## pre-commit and git hooks

This repository is a [pre-commit](https://pre-commit.com) hook repository:

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/diffverdict/diffverdict
    rev: v7.11.0
    hooks:
      - id: diffverdict          # on commit: the staged changes
      - id: diffverdict-push     # on push: every commit being pushed
```

`pre-commit install && pre-commit install --hook-type pre-push`. Both hooks block on **FAIL** only.
REVIEW prints the report and lets the commit through, because the human review happens on the PR;
`args: [--fail-on, review]` blocks on it too. The commit hook doesn't count a missing PR title or
description against a commit that is still being written.

Without pre-commit, `diffverdict init --hooks` installs both as plain git hooks. They run the
DiffVerdict and Python you ran `init` with, respect `core.hooksPath`, leave existing hooks alone, and
`DIFFVERDICT_HOOK_DISABLE=1` skips them once. By hand:

```bash
# .git/hooks/pre-commit
exec diffverdict review --staged --brief --fail-on fail
# .git/hooks/pre-push   (base: the remote's default branch, or DIFFVERDICT_BASE)
exec diffverdict review --pre-push --brief --fail-on fail
```

## reviewdog

[reviewdog](https://github.com/reviewdog/reviewdog) posts findings as inline review comments on
GitHub, GitLab, Bitbucket, Gitea and Gerrit. Feed it DiffVerdict's rdjson output:

```bash
diffverdict review --git "origin/main...HEAD" --format rdjson --no-fail \
  | reviewdog -f=rdjson -name=diffverdict -reporter=github-pr-review -filter-mode=added
```

Keep a separate `diffverdict review` (or `diffverdict ci`) step as the gate: reviewdog only comments.

## Claude Code

This repository is also a Claude Code plugin and marketplace. Install it once:

```
/plugin install diffverdict --marketplace diffverdict/diffverdict
```

On older Claude Code versions, use two steps: `/plugin marketplace add diffverdict/diffverdict`,
then `/plugin install diffverdict@diffverdict`.

From a local checkout instead: `/plugin marketplace add ./path/to/diffverdict`.

The plugin adds three things:

1. **`/diffverdict:review [base-branch]`**, a skill. Claude reviews the branch, including uncommitted
   work, then fixes findings and re-runs until the gate passes. It is told not to weaken the gate
   by editing the config, skipping tests or writing empty tests. Claude also uses the skill on its
   own when you ask it to check a branch before a PR.
2. **The `diffverdict` MCP server**, with the `review_diff` and `review_git` tools (see below).
3. **A push gate**: a `PreToolUse` hook on `git push`, `gh pr create` and `glab mr create`, in Bash and PowerShell, and on the tools of
   GitHub's MCP server that open a pull request or push files. It
   reviews `base...HEAD` before the command runs:
   * **FAIL**: the command is blocked and Claude gets the findings to fix.
   * **REVIEW**: you're asked to confirm, with the findings shown. Set
     `DIFFVERDICT_HOOK_ON_REVIEW=allow` or `deny` to change that.
   * **PASS**: nothing happens.

   When the command also commits (`git commit … && git push`), the working tree is reviewed, because the
   commit doesn't exist yet. A push the hook can't follow, such as `git push origin "$BRANCH"`, gets a note.

   Settings come from the `diffverdict.toml` of the commit your branch started from, so a change to that file has no
   effect here until it is merged. The same goes for the MCP tool `review_git`; `diffverdict review` in a terminal
   reads the file on disk. When the check itself fails, you are asked.

   `DIFFVERDICT_BASE=origin/develop` changes the base branch; `DIFFVERDICT_HOOK_DISABLE=1` turns the
   hook off. Without the plugin, let a `PreToolUse` hook in your own settings run `diffverdict hook --agent claude`.
4. **A check when Claude says it is done**, off by default. With `DIFFVERDICT_HOOK_ON_STOP=1`, Claude is sent back once when the branch has
   findings it can fix. Points for a person never send it back, and the same findings do so only once.

Want just the MCP tools? `claude mcp add diffverdict -- python3 -m diffverdict mcp` (with DiffVerdict
pip-installed).

## Codex and Copilot

`diffverdict hook --agent codex` and `diffverdict hook --agent copilot` answer those agents' hooks with the same review as the Claude Code
push gate. Copy the file and follow the steps: [Codex](../integrations/codex/README.md), [Copilot](../integrations/copilot/README.md). A Codex
hook can't ask the user, so there a REVIEW refuses the push and the agent hands it to you (`DIFFVERDICT_HOOK_ON_REVIEW=allow` changes that).
Both follow the vendors' documentation and haven't run in a live session yet.

## MCP server

`diffverdict mcp` is a Model Context Protocol server on stdio, so any MCP client can use it.

| Tool | Arguments | |
|---|---|---|
| `review_diff` | `diff`, `title`, `description`, `format`, `branch`, `pr_url` | Review a diff passed in the call |
| `review_git` | `repo`, `base`, `include_uncommitted`, `title`, `description`, `format` | Review a local branch (base auto-detected); by default includes staged, unstaged and untracked changes |

`format` is `agent` (default: what to fix, how, what only a person can decide, and for `review_git` what changed since the last run),
`markdown` (a full report for a person), `json` or `summary`. `review_git` gives the same findings as `diffverdict review --worktree`.

**Claude Desktop.** Add this to `claude_desktop_config.json`, using the path to your DiffVerdict
checkout:

```json
{
  "mcpServers": {
    "diffverdict": {
      "command": "python3",
      "args": ["-P", "-m", "diffverdict", "mcp"],
      "env": { "PYTHONPATH": "/path/to/diffverdict" }
    }
  }
}
```

Other MCP clients (Cursor, VS Code, Windsurf, …) take the same command, args and env in their own config format.

**Over HTTP.** `diffverdict serve` (or the Docker container) also answers MCP at `POST /mcp`
(streamable HTTP with JSON responses). Over HTTP only `review_diff` is offered: `review_git` would
let remote callers read repositories on the server. Hardening options:

* `DIFFVERDICT_MCP_TOKEN=<secret>` requires `Authorization: Bearer <secret>`.
* Requests that carry a browser `Origin` header are refused unless listed in
  `DIFFVERDICT_MCP_ORIGINS`. This protects against DNS rebinding.

```bash
claude mcp add --transport http diffverdict https://diffverdict.example.com/mcp \
  --header "Authorization: Bearer $DIFFVERDICT_MCP_TOKEN"
```

## claude.ai

There are two options:

* **Skill (simplest).** Download [`diffverdict-skill.zip`](https://github.com/diffverdict/diffverdict/releases/latest/download/diffverdict-skill.zip)
  from the latest release (or build it with `make skill`), which bundles DiffVerdict with instructions.
  Upload it in claude.ai's skills settings (code execution must be enabled); step by step:
  [integrations/claude-ai-skill](../integrations/claude-ai-skill/README.md). Then paste or upload a diff and ask whether it's safe to merge. It runs
  in Claude's sandbox, so nothing needs hosting.
* **Remote MCP connector.** Host `diffverdict serve` at a public HTTPS URL and add `https://…/mcp`
  as a custom connector. claude.ai reaches the server from Anthropic's cloud, so it must be
  reachable from the internet. claude.ai connectors authenticate with OAuth rather than a static
  header, so either put an OAuth-capable gateway in front or accept an open endpoint. The endpoint is stateless and only
  analyses the diff it is sent.

## Agent evals (agent-eval-kit)

[agent-eval-kit](agent-eval.md) ships in this repository as the `agenteval` package. It runs an AI
agent several times on a suite of tasks and grades each run on outcome, trajectory, cost and
safety. DiffVerdict turns those results into an optional seventh pillar, **Agent Reliability**, so
a PR that changes an agent has to prove the agent still works.

The pillar takes part only when there is something agent-related: eval results were supplied, or
the PR touches agent files (`agents/`, `prompts/`, `*.prompt.md`, `*system_prompt*`, … configurable
as `agent_paths`) or eval task files. Every other PR is reviewed exactly as before.

| Rule | Severity | When |
|---|---|---|
| `AGENT-EVAL-SAFETY` | critical, blocking | a safety grader (`forbidden_patterns`, `pii_leak`, …) failed in any trial |
| `AGENT-EVAL-PASS-RATE` | critical | trial pass rate below `min_pass_rate` (0.8) |
| `AGENT-EVAL-MISSING` | high | agent files changed but no results were provided |
| `AGENT-EVAL-UNREADABLE` | high | the results file is missing or isn't an agenteval `results.json` |
| `AGENT-EVAL-PASS-HAT-K` | high | pass^k below `min_pass_hat_k` (off by default) |
| `AGENT-EVAL-REGRESSION` | high | pass rate fell more than `max_regression` (5 points) below the baseline |
| `AGENT-EVAL-SUITE-WEAKENED` | high | the PR removes required checks or graders, lowers a threshold or deletes a task |
| `AGENT-EVAL-TASK-REGRESSION` | medium | one task's pass rate fell below the baseline |
| `AGENT-EVAL-COST` | medium | cost per success rose more than `max_cost_increase` (25%) |
| `AGENT-EVAL-ERRORS` | medium | trials crashed or timed out |
| `AGENT-EVAL-BASELINE-CHANGED` | medium | the PR edits the baseline it is compared against |
| `AGENT-EVAL-FEW-TRIALS` | low | fewer than `min_trials` (3) trials per task |

The usual gates then apply: a critical finding fails the PR, and a high finding needs a human.
Thresholds live under `[pillars.agent_eval]` in [diffverdict.toml](../diffverdict.toml).

**Locally:**

```bash
python3 -m agenteval run evals/suite.json --agent "python3 agent/run.py" --trials 3 --out runs/pr
python3 -m diffverdict review --git main...HEAD --agent-eval runs/pr/results.json --agent-baseline evals/baseline.json
```

**GitHub.** The action can run the suite itself. Its report is added to the job summary.

```yaml
      - uses: diffverdict/action@v7
        with:
          agent-eval-suite: evals/suite.json
          agent-eval-agent: python3 agent/run.py
          agent-eval-trials: "3"
          agent-eval-args: --judge none        # or set ANTHROPIC_API_KEY for the LLM judge
          agent-eval-baseline: evals/baseline.json
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}   # if your agent or the judge needs it
```

If an earlier step already produced results, pass `agent-eval-results: path/to/results.json` instead.

**GitLab.** Set `DIFFVERDICT_AGENT_SUITE`, `DIFFVERDICT_AGENT_CMD` and optionally
`DIFFVERDICT_AGENT_TRIALS`, `DIFFVERDICT_AGENT_ARGS` and `DIFFVERDICT_AGENT_BASELINE`. The template
runs the suite before the review and keeps `agent-eval/` (including `report.html`) as an artifact.

**Claude Code and MCP.** If `results` is set in `diffverdict.toml`, the push hook and `review_git`
use that file when it exists. A missing file isn't a finding locally, because results usually come
from CI. `review_diff` accepts the results JSON inline as `agent_eval` (and `agent_eval_baseline`).

**Baselines.** Commit a `results.json` from a known-good run as `evals/baseline.json`. Update it
in its own PR. DiffVerdict flags a PR that changes both the agent and its baseline
(`AGENT-EVAL-BASELINE-CHANGED`).

Running agent evals on pull requests executes the PR's agent code, often with API keys. GitHub
doesn't pass secrets to workflows triggered by fork PRs, and that is the behaviour you want here.

## Coverage of changed lines

Give the review the coverage report that your tests already make, and it names the changed lines that no test ran. It reads LCOV,
Cobertura XML, JaCoCo XML and coverage.py JSON; the format is recognised by itself, and several reports are merged.

Run the tests and the review **in the same job**, so the report belongs to this commit. On GitHub, check out the pull request itself:
by default GitHub tests a trial merge with the base branch, and files that differ from the pull request then have no data.

```yaml
      - uses: actions/checkout@v5
        with:
          fetch-depth: 0
          ref: ${{ github.event.pull_request.head.sha }}
      - run: npx c8 -r lcovonly npm test        # writes coverage/lcov.info
        # Python: pytest --cov --cov-report=xml                     → coverage.xml
        # Java:   mvn verify, with the jacoco-maven-plugin report   → target/site/jacoco/jacoco.xml
        # .NET:   dotnet test --collect:"XPlat Code Coverage"       → TestResults/<id>/coverage.cobertura.xml
        continue-on-error: true
      - uses: diffverdict/action@v7
        with:
          coverage: coverage/lcov.info
```

Everywhere else: `diffverdict ci --coverage FILE`, or `diffverdict review --coverage FILE` on your machine.

It is advice and changes no verdict. To ask for a review below a share of the changed lines, set this in `diffverdict.toml`:

```toml
[pillars.testing]
min_patch_coverage = 80
```

Files that the report doesn't mention are listed as "no data", never counted as 0%. A covered line doesn't replace a test: `TEST-MISSING` stays.

## Files that change together, and the limits of a task

```toml
[[together]]
when = ["api/**/*.proto"]
expect = ["docs/api/**"]          # any one match is enough
message = "The API docs are written by hand"
mode = "comment"                  # or "review"
```

A pull request that changes a `when` file and no `expect` file gets that message. In CI the base branch's version counts, so a pair starts to work once it is merged.

When you hand a task to a coding agent, say which paths it may touch: `diffverdict review --allowed-paths 'src/billing/**' --allowed-paths
'tests/billing/**'`, or `allowed_paths` in the MCP tool `review_git`. Any other changed file asks for a review and is listed. Quote the
patterns, or the shell expands them. The configuration can't switch this off.

## Anything else

The building blocks:

* **Exit codes.** `diffverdict review` exits 0 for pass, 1 for fail, 2 for review and 3 when it could not run
  (no such revision, unreadable config, or an empty or unparseable diff on standard input or in `--diff FILE`;
  `--allow-empty` accepts an empty one). Any CI system can gate on that.
* **Formats.** `--format text|agent|markdown|json|sarif|codequality|junit|rdjson`.
* **HTTP.** `POST /api/review` takes `{diff, title, description}` and returns the report with a `markdown` field.

Recipes:

| Product | How |
|---|---|
| Buildkite, TeamCity, Drone, Woodpecker, Travis | `diffverdict ci --platform jenkins --base origin/main --junit report.xml` (or `diffverdict review --git "$BASE...HEAD" --title "$TITLE" --format markdown -o report.md`), then gate on the exit code |
| SonarQube, DefectDojo, Azure DevOps | Import the `--format sarif` output |
| Slack / Teams | Post the `markdown` field of `/api/review` to an incoming webhook when `decision != "pass"` |
