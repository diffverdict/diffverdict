# Integrations

DiffVerdict runs wherever a pull request is reviewed. Pick your tool; each guide is a step-by-step setup
with what you'll see when it works and the fixes for what usually goes wrong. All of them are free, run
the open-source engine in your own pipeline or on your machine, and **need no account**.

| I use… | Guide | Setup | What you get |
|---|---|---|---|
| **GitHub** | [GitHub Actions](github/README.md) | 5 min | Required check, PR comment, inline annotations, SARIF |
| **GitLab** (gitlab.com or self-managed) | [GitLab CI](gitlab/README.md) | 5 min | MR note, Code Quality widget, orange on REVIEW |
| **Bitbucket Cloud** | [Bitbucket Pipelines](bitbucket/README.md) | 10 min | Code Insights report, PR comment, Tests tab |
| **Azure DevOps** | [Azure Pipelines](azure-devops/README.md) | 10 min | Required build, PR thread that resolves itself, Tests tab |
| **Jenkins** | [Jenkins shared library](jenkins/README.md) | 15 min | `diffverdict()` step, unstable on REVIEW, JUnit, PR comment |
| **CircleCI** | [CircleCI](circleci/README.md) | 10 min | Job with Tests tab and artifacts, PR comment |
| **Gitea, Forgejo, Codeberg** | [Gitea / Forgejo Actions](gitea/README.md) | 5 min | Status check, PR comment |
| **My own machine** | [git hooks / pre-commit](git-hooks/README.md) | 2 min | Stop a commit or push that would FAIL |
| **Claude Code** | [Claude Code plugin](claude-code/README.md) | 2 min | `/diffverdict:review`, a push gate, MCP tools |
| **Codex** | [Codex hook](codex/README.md) | 3 min | Stops a push that needs a fix or your decision |
| **GitHub Copilot** (CLI, cloud agent) | [Copilot hook](copilot/README.md) | 3 min | Stops a push that needs a fix or your decision |
| **Claude Desktop, Cursor, VS Code…** | [MCP server](mcp/README.md) | 3 min | Ask "is this branch safe to merge?" |
| **claude.ai** | [claude.ai skill](claude-ai-skill/README.md) | 3 min | Paste a diff, get the verdict; [download the zip](https://github.com/diffverdict/diffverdict/releases/latest/download/diffverdict-skill.zip) |
| **Anything else** (Buildkite, TeamCity, Drone…) | [Any other CI](../docs/tutorial.md#any-other-ci) | 10 min | Exit code, JUnit and markdown report |

## The fastest way: let DiffVerdict set itself up

In the repository you want to gate:

```bash
uv tool install diffverdict        # or: pipx install diffverdict, or in a virtual environment: pip install diffverdict
diffverdict init      # detects your CI, writes the pipeline file, lists what's left for you to do
diffverdict doctor    # checks the setup, here or inside a CI job, with a fix for each problem
```

`init` only creates new files. When your CI file already exists it prints the snippet to paste instead.
`init --hooks` also installs local git hooks (it works in a repository with no CI at all).

## What every integration has in common

* **The same verdict.** PASS, REVIEW (a human should look) or FAIL, from the same engine: see
  [how DiffVerdict decides](../docs/how-it-works.md).
* **One comment, kept up to date.** Later pushes edit it instead of adding new ones (where the forge
  gives the job a token).
* **Config from the base branch.** `diffverdict.toml` ([reference](../diffverdict.toml)) is read from the
  branch the PR targets, so a pull request can't loosen the rules that judge it.
* **Pinned releases.** Templates install the DiffVerdict release they were written for
  (`git+https://github.com/diffverdict/diffverdict.git@v7.11.0`), or a copy you vendor under
  `tools/diffverdict` for runners without internet access.
* **Gentle rollout.** `--fail-on never` (or `[gates] mode = "observe"`) reports without blocking anyone.
* **DiffVerdict Cloud, optional.** Set `DIFFVERDICT_SERVER` and `DIFFVERDICT_API_KEY` and any integration
  uses one central policy per project and records every review; see [docs/platform.md](../docs/platform.md).

Every option of every integration: [docs/integrations.md](../docs/integrations.md). All the setups in one
long walk-through: [docs/tutorial.md](../docs/tutorial.md).

## For contributors

| Folder | Contents |
|---|---|
| `github/`, `gitea/`, `git-hooks/`, `mcp/` | Guides only: the action is `action.yml` at the repository root (published as [diffverdict/action](https://github.com/diffverdict/action)), the hooks are `.pre-commit-hooks.yaml`, the MCP server is `diffverdict mcp` |
| `gitlab/` | GitLab CI include, `diffverdict.gitlab-ci.yml` |
| `bitbucket/` | Bitbucket Pipelines step |
| `azure-devops/` | Azure Pipelines step template |
| `jenkins/` | Shared-library step `vars/diffverdict.groovy` |
| `circleci/` | CircleCI orb |
| `claude-code/` | What Claude Code plugin users get: the `/diffverdict:review` skill and the push-gate hook (manifest: `.claude-plugin/plugin.json`) |
| `claude-ai-skill/` | The claude.ai skill, built with `make skill` and attached to each release |

All of them are thin layers over `diffverdict ci`. The platform logic (detecting the CI, reading the PR,
posting one comment and updating it) lives in `diffverdict/ci.py` and is tested in
`tests/test_ci_platforms.py` against a fake API server. `tests/test_onboarding.py` fails when a pinned
version in these files lags the package version. Don't confuse `integrations/claude-code/` (shipped to
users) with `.claude/` (the contributor setup for this repository).
