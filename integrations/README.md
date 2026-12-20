# Integrations

Templates that run DiffVerdict in other systems. Most users don't need to copy anything from here:
`diffverdict init` writes the right file for their CI and `diffverdict doctor` checks it. A step-by-step
walk-through for each one is in [docs/tutorial.md](../docs/tutorial.md). Setup by hand,
required permissions and what PASS / REVIEW / FAIL looks like on each platform are in
[docs/integrations.md](../docs/integrations.md).

Every template installs the DiffVerdict release it pins (`v<version>` of `diffverdict/__init__.py`) unless
a vendored copy exists at `tools/diffverdict` or another source is set. `tests/test_onboarding.py` fails
when a pin lags the package version.

| Folder | Platform | Example that uses it |
|---|---|---|
| `azure-devops/` | Azure Pipelines template | `examples/azure-pipelines.yml` |
| `bitbucket/` | Bitbucket Pipelines step | |
| `circleci/` | CircleCI orb | |
| `gitlab/` | GitLab CI include | `examples/gitlab-ci.yml` |
| `jenkins/` | Jenkins shared-library step `diffverdict()` | `examples/Jenkinsfile` |
| `claude-code/` | What end users get from the Claude Code plugin: the `/diffverdict:review` skill and the pre-push hook | `.claude-plugin/plugin.json` |
| `claude-ai-skill/` | A skill for claude.ai, built with `make skill` | |

GitHub and Gitea/Forgejo use the action at the repository root (`action.yml`, example in
`examples/github-action.yml`); pre-commit uses `.pre-commit-hooks.yaml`.

All of them are thin layers over `diffverdict ci`. The platform-specific logic (detecting the CI,
reading the PR, posting one comment and updating it in place) lives in `diffverdict/ci.py` and is
tested in `tests/test_ci_platforms.py` against a fake API server.

Don't confuse `integrations/claude-code/` (shipped to users) with `.claude/` (the contributor setup for
this repository). To add a platform, use the `add-ci-platform` skill.
