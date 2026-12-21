# Changelog

Accuracy numbers for every engine version are in [benchmark/REPORT.md](benchmark/REPORT.md).
DiffVerdict was called MergeGuard up to and including 7.2.0.

## 7.5.0 (2026-12-21)

There is no 7.4.0: the version follows the engine's measurement name in `benchmark/REPORT.md` (v7.5).

- **Terraform-aware engine (v7.5).** Measured on 546 PRs from 15 leading Terraform module repositories
  (`benchmark/terraform-repos.txt`): FAILs on that set went from 16 (all false blocks) to 1.
  - **Fewer false blocks.** An unquoted HCL value (`password = var.password`, `token = optional(string)`) is an
    expression, not a secret; values that echo their key (`client_secret = "client_secret"`), settings
    (`http_tokens = "required"`) and ARNs are not credentials; mostly-demo values (`"UberSecretPassword"`) and
    credentials in `examples/` configurations are reported at medium instead of failing.
  - **0.0.0.0/0 in context.** Default routes, route destinations and egress rules (`egress {}`,
    `type = "egress"`, `direction = "EGRESS"`, YAML `egress:`) no longer count as open ingress; an inbound rule
    is still caught even when an egress rule follows it. `map_public_ip_on_launch` / `associate_public_ip_address`
    ask for a review instead of failing.
  - **New: RISK-TF-ADDRESS** (high): a resource renamed, or `count` swapped for `for_each`, without a `moved` (or
    `import`) block, so Terraform would destroy and recreate it. **New: RISK-TF-INTERFACE** (medium): a module
    `variable` or `output` removed in a PR that doesn't declare a breaking change (`feat!:`).
  - `SEC-INFRA-WEAKENED` also catches IMDSv1 (`http_tokens = "optional"`). Version-only edits no longer count as
    sensitive-area changes, and a module source that changes host is no longer mistaken for a version bump.
  - `.tfvars`, `.hcl` (Terragrunt, Packer), `.tofu` and `*.tf.example` are read as Terraform; `.terraform.lock.hcl`
    as a lockfile; `*.tftest.hcl` as tests.
- IaC exposure findings (`SEC-PUBLIC-EXPOSURE`, `SEC-OPEN-INGRESS`, `SEC-INFRA-WEAKENED`) in test code are low,
  like the other test-relaxed rules: test fixtures and `*.tftest.hcl` are not deployed.
- A markdown code fence inside a YAML or JSON file (e.g. a `README.yaml`) is no longer reported as pasted chat
  (AI-CHAT-LEAK); in code files it still is.

## 7.3.1

Fixes for `diffverdict init` and step-by-step guides; the engine's decisions are unchanged.

- **`diffverdict init --hooks` works without CI.** In a repository with no CI config and no recognisable
  remote it now installs the git hooks alone, instead of asking for a `--platform`.
- **Gitea / Forgejo: the action by full URL.** `init --platform gitea` writes
  `uses: https://github.com/diffverdict/action@v7`, because Forgejo resolves short action names against its
  own mirror, where the action isn't.
- **Integration guides.** A step-by-step README for every integration in [integrations/](integrations/README.md),
  [docs/how-it-works.md](docs/how-it-works.md) with diagrams and an example report, and the claude.ai skill
  as a download on each release.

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
