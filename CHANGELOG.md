# Changelog

Accuracy numbers for every engine version are in [benchmark/REPORT.md](benchmark/REPORT.md).
DiffVerdict was called MergeGuard up to and including 7.2.0.

## 7.3.0: first public release

The first release published in the [diffverdict](https://github.com/diffverdict) organization,
under the Apache License 2.0.

- **Integrations:** GitHub Action ([`diffverdict/action@v7`](https://github.com/diffverdict/action)),
  GitLab CI, Bitbucket Pipelines, Azure Pipelines, Jenkins, CircleCI, Gitea / Forgejo Actions,
  pre-commit and git hooks, reviewdog, Claude Code plugin, MCP server and a claude.ai skill.
- **`diffverdict init` and `diffverdict doctor`:** set up the integration for your CI in one command,
  and check it locally or inside a CI job.
- **Dependency checks:** new install scripts, git/URL sources, `--extra-index-url`, typosquats, and
  opt-in OSV.dev malware and vulnerability lookups (`--osv`).
- **Verdict actions:** approve low-risk PASS changes, request CODEOWNERS on REVIEW, label PRs
  (`--approve`, `--request-reviewers`, `--labels`; all opt-in, never change the decision).
- **Rule modes and observe mode:** `monitor`, `comment` and `block` per rule; `[gates] mode = "observe"`
  to roll the gate out without blocking anyone.
- **AI provenance:** reports record which coding agents a change declares (trailers, PR text, bot authors).
- **22 more languages treated as code**, and a fix for a regex that could stall on minified bundles.
- **DiffVerdict Cloud client:** `DIFFVERDICT_SERVER` + `DIFFVERDICT_API_KEY` send reviews to the hosted
  service ([docs/platform.md](docs/platform.md)).
