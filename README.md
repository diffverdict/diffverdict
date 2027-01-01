<p align="center">
  <img src="assets/banner.svg" alt="DiffVerdict: PASS / REVIEW / FAIL for every pull request" width="100%">
</p>

<p align="center">
  <a href="https://github.com/diffverdict/diffverdict/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/diffverdict/diffverdict/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/diffverdict/diffverdict/releases"><img alt="Release" src="https://img.shields.io/github/v/release/diffverdict/diffverdict?color=2ea043"></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776ab">
  <img alt="Dependencies: none" src="https://img.shields.io/badge/dependencies-none-2ea043">
  <a href="https://github.com/diffverdict/action"><img alt="GitHub Action: diffverdict/action@v7" src="https://img.shields.io/badge/action-diffverdict%2Faction%40v7-6f42c1?logo=github"></a>
</p>

# DiffVerdict

<p align="center">
  <b><a href="integrations/README.md">Set it up</a></b> ·
  <b><a href="docs/how-it-works.md">How it works</a></b> ·
  <a href="docs/tutorial.md">Tutorial</a> ·
  <a href="docs/integrations.md">Reference</a> ·
  <a href="benchmark/REPORT.md">Accuracy</a> ·
  <a href="https://diffverdict.com">DiffVerdict Cloud</a>
</p>

A pillar-based, risk-aware **pull request review gate**. Give it a diff plus the PR title and
description. It scores the change on six pillars (plus optional agent-eval and LLM-review pillars), applies explicit gates, and returns
**PASS**, **REVIEW** (a human must sign off) or **FAIL**, with every finding explained.

Built for the vibe-coding era: alongside classic security and quality checks it has an
**AI Hygiene** pillar that catches pasted chat transcripts, stub "implementations", placeholder
keys, narrating comments and fake tests.

Pure Python standard library: no dependencies, runs anywhere Python 3.11+ or Docker runs.
(`pip install anthropic` is optional: only for the opt-in LLM review pillar and agent-eval-kit's LLM judge.)

## Quick start

In any git repository, with [uv](https://docs.astral.sh/uv/) installed:

```bash
uvx diffverdict review               # everything you have that isn't on the main branch yet
uvx diffverdict backtest --path .    # what it would have said about your recent history, offline
```

To keep it: `uv tool install diffverdict` or `pipx install diffverdict`. In a virtual environment: `pip install diffverdict`.
It needs Python 3.11 or newer and has no dependencies.

## Use it in 60 seconds (GitHub)

```yaml
# .github/workflows/diffverdict.yml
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
      - uses: diffverdict/action@v7
```

Then make the `diffverdict` check required (Settings → Rules) so a FAIL blocks the merge. Or run `diffverdict init`, which writes this file for you.

**GitLab, Bitbucket, Azure DevOps, Jenkins, CircleCI, Gitea, git hooks, Claude Code, MCP clients and claude.ai:**
one step-by-step guide each in **[integrations/](integrations/README.md)**. No account is needed for any of them.

<p align="center"><img src="docs/images/how-it-works.svg" alt="How DiffVerdict reviews a pull request" width="100%"></p>

<p align="center"><img src="assets/web-ui.png" alt="The DiffVerdict web UI reviewing a pull request" width="90%"></p>

## DiffVerdict Cloud

Everything in this repository is free and open source (Apache-2.0) and runs on your own CI.
**DiffVerdict Cloud** ([diffverdict.com](https://diffverdict.com)) is the hosted service on top of it:
central per-project policies a pull request can't loosen, waivers with expiry dates, review history and
analytics (AI-assisted vs human-written changes), signed webhooks and Slack alerts, README badges, SSO and
an audit log. It is open: [create a free account](https://diffverdict.com/app#/signup). Slack alerts, SSO and the
audit log aren't part of the free plan. Point any integration below at it with `DIFFVERDICT_SERVER` and
`DIFFVERDICT_API_KEY`; see [docs/platform.md](docs/platform.md).

## Integrations

| Tool | What you get | Step-by-step guide |
|---|---|---|
| GitHub Actions | `uses: diffverdict/action@v7`: required check, PR comment, inline annotations, SARIF | [integrations/github](integrations/github/README.md) |
| GitLab CI | `include:` template: MR note, Code Quality widget, REVIEW shows orange | [integrations/gitlab](integrations/gitlab/README.md) |
| Bitbucket Pipelines | step: PR comment, Code Insights report and annotations, Tests tab | [integrations/bitbucket](integrations/bitbucket/README.md) |
| Azure Pipelines | pipeline or step template: PR thread that resolves itself, build issues, Tests tab, output variables | [integrations/azure-devops](integrations/azure-devops/README.md) |
| Jenkins | shared-library step `diffverdict()`: REVIEW marks the build unstable; JUnit, Warnings NG | [integrations/jenkins](integrations/jenkins/README.md) |
| CircleCI | a plain job (or the orb `diffverdict/review`): Tests tab, artifacts, PR comment | [integrations/circleci](integrations/circleci/README.md) |
| Gitea / Forgejo Actions | the GitHub Action, commenting through the Gitea API | [integrations/gitea](integrations/gitea/README.md) |
| pre-commit / git hooks | `diffverdict` (staged changes) and `diffverdict-push` hooks | [integrations/git-hooks](integrations/git-hooks/README.md) |
| reviewdog | `--format rdjson`: inline comments anywhere reviewdog runs, Gerrit included | [docs/integrations.md](docs/integrations.md#reviewdog) |
| Claude Code | plugin: `/diffverdict:review` skill, MCP tools, push gate | [integrations/claude-code](integrations/claude-code/README.md) |
| Codex, GitHub Copilot | hook: reviews before the agent pushes | [integrations/codex](integrations/codex/README.md), [integrations/copilot](integrations/copilot/README.md) |
| Claude Desktop, Cursor, VS Code | MCP server (`diffverdict mcp`) | [integrations/mcp](integrations/mcp/README.md) |
| claude.ai | skill: [download the zip](https://github.com/diffverdict/diffverdict/releases/latest/download/diffverdict-skill.zip) | [integrations/claude-ai-skill](integrations/claude-ai-skill/README.md) |
| Hosted platform | any of the above with `DIFFVERDICT_SERVER` + `DIFFVERDICT_API_KEY`; REST API, webhooks, Slack, badges | [docs/platform.md](docs/platform.md) |

Set it up from the repository you want to gate:

```bash
uv tool install diffverdict        # or: pipx install diffverdict, or in a virtual environment: pip install diffverdict
diffverdict init      # detects your CI, writes the pipeline file, lists what's left (e.g. make the check required)
diffverdict doctor    # checks the setup here or inside a CI job, with a fix for each problem
```

How a verdict is reached, in one page with diagrams: **[docs/how-it-works.md](docs/how-it-works.md)**.
New to it? The **[step-by-step tutorial](docs/tutorial.md)** walks through every integration, one click at a
time. Full reference: **[docs/integrations.md](docs/integrations.md)**.

**Agent evals.** The repository also contains [agent-eval-kit](docs/agent-eval.md) (`python3 -m agenteval`),
which evaluates AI agents with pass@k / pass^k. DiffVerdict can require that a PR changing an agent
passes its eval suite: `diffverdict review --agent-eval runs/pr/results.json --agent-baseline evals/baseline.json`.

```
/plugin install diffverdict --marketplace diffverdict/diffverdict   # Claude Code
```

## More commands

```bash
python3 -m diffverdict review --git main...HEAD         # review the current branch
python3 -m diffverdict review --diff pr.diff --format json
python3 -m diffverdict serve --port 8080
python3 -m diffverdict mcp                              # MCP server on stdio
python3 -m diffverdict benchmark -v
python3 -m diffverdict review --git main...HEAD --sarif semgrep.sarif   # merge another scanner's findings
python3 -m diffverdict review --coverage coverage.xml    # which changed lines no test ran (LCOV, Cobertura, JaCoCo, coverage.py)
python3 -m diffverdict review --allowed-paths 'src/billing/**'   # what a coding agent may touch; anything else asks for a review
python3 -m diffverdict review --git main...HEAD --llm   # + Claude review pillar (ant auth login / ANTHROPIC_API_KEY)
python3 -m diffverdict backtest --repo owner/name      # replay a repo's merged PRs (needs gh auth login)
python3 -m diffverdict backtest --repos-file repos.txt --conversation --workers 6   # + what reviewers said on each PR
python3 -m diffverdict backtest --path . --save me.json   # what it would have done on your own history: offline, any host
python3 -m diffverdict backtest --path . --compare-config new.toml   # the same history with other settings: every changed verdict
python3 -m diffverdict backtest --clone owner/name --save me.json   # the same for a repository on GitHub (no API limit)
python3 -m diffverdict backtest --sample-github 300 --save gh.json   # merged PRs sampled from all of public GitHub + reviews
python3 -m diffverdict calibrate me.json               # fit the defect-risk model to your own history
make test
```

Exit codes for `review`: **0** pass, **1** fail, **2** needs human review, so it works as a CI gate.
Output formats: `text`, `markdown` (PR comment), `json`, `sarif` (GitHub code scanning),
`codequality` (GitLab), `junit` (any CI's test report), `rdjson` (reviewdog),
`agent` (what a coding agent can fix, and what a person must decide).

## In a container

From a clone of this repository:

```bash
docker compose up --build -d     # web UI → http://localhost:8090  (DIFFVERDICT_PORT=… to change)
```

The UI lets you paste any `git diff` or load one of the 112 bundled mock PRs. The **Benchmark** tab
re-runs the whole evaluation live, and the **Backtest** tab shows how the gate did on real GitHub history
(any `benchmark/backtest/*.json` report).

```bash
docker run --rm diffverdict:latest benchmark                                       # evaluation table
git diff main...HEAD | docker run --rm -i diffverdict:latest review --title "feat: x"   # review a branch
docker run --rm -i diffverdict:latest review --format markdown < pr.diff           # PR-comment output
```

## The pillars

| Pillar | Weight | Looks for |
|---|---:|---|
| **Security** | 0.30 | ~75 rules. Secrets (provider tokens, private keys, URL creds, entropy-checked literals, webhooks), SQL / command injection (language-agnostic, aware of bound parameters and identifier positions), unsafe deserialization (Python, JVM, Ruby, PHP, .NET, Node), XSS, SSRF, path traversal, zip slip, XXE, SSTI, NoSQL injection, prototype pollution, open redirects, ReDoS, weak crypto (ECB, static IVs, hard-coded keys), JWT/TLS/CSRF switched off, GitHub Actions script injection and unpinned actions, IAM / RBAC wildcards, CORS with credentials, Android/iOS manifest and ATS weaknesses, public cloud resources, admin ports open to the internet (Terraform/YAML egress rules and default routes told apart from ingress; `examples/` configurations reviewed but never blocked), privileged containers. **Dependency changes** in manifests and lockfiles (npm, PyPI, Go, crates.io, RubyGems, Packagist): new install scripts, git/URL sources, `--extra-index-url` (dependency confusion), typosquats of popular packages, and opt-in (`--osv`) known malware and vulnerabilities from OSV.dev |
| **Risk & Blast Radius** | 0.20 | Size (lockfiles/generated/moved code excluded, tests count half), spread and change entropy, sensitive areas (auth, payments, crypto), migrations (destructive vs. rollback-aware), CI/infra/dependency changes, **Terraform resource address changes without a `moved` block and removed module inputs/outputs**, **EF Core migrations that drop data, removed HTTP routes, shifted enum values, `package.json` contract changes**, **removed validation/authorisation guards and security controls**, re-landed reverts, missing context, **your own pairs of files that change together** (`[[together]]`), files outside the paths allowed for a task (`--allowed-paths`) |
| **Code Quality** | 0.15 | Long or complex functions, deep nesting, broad or silent exception handling, debug leftovers, linter suppressions, commented-out code, copy-paste duplication. **C#**: unawaited tasks, `async void`, sync-over-async, dropped cancellation tokens, undisposed resources. **JavaScript / TypeScript / React**: effects without cleanup, state mutation, conditional hooks, responses used without checking `ok` |
| **Testing** | 0.20 | Untested code (severity scales with size; blocks only for sensitive code by default, `block_untested`), removed/skipped/assertion-less/tautological tests, **coverage erosion** (tests removed alongside the code they guard; feature removal exempt), **a forgotten `.only`**, assertions that are never awaited or always pass, fixed waits, **changed lines that no test ran** (from your coverage report, `--coverage`) |
| **Documentation & Intent** | 0.05 | WIP titles (blocking), vague titles, missing description or *why*, undocumented public symbols, C# XML comments and JSDoc that disagree with the signature |
| **AI Hygiene** | 0.10 | Chat transcripts / markdown fences in source (blocking), stubs and placeholders, placeholder credentials, narrating comments, over-commenting, unused imports |
| **LLM Review** *(optional, `--llm`)* | 0.20 | Claude reads the diff, the static findings and, in a git checkout, the code around the change (callers, definitions, tests, your review rules). It reports what rules can't see: logic errors, broken callers, tests that don't test the change, misleading docs, missing checks. Opt-in, cached, capped at `high` (never blocks on its own), low-confidence items dropped |
| **Agent Reliability** *(optional)* | 0.20 | Only when a PR changes an AI agent or eval results are given: [agent-eval-kit](docs/agent-eval.md) pass rate, pass^k, safety failures, regressions against a baseline, weakened eval suites ([details](docs/integrations.md#agent-evals-agent-eval-kit)) |

## How the decision is made

1. Each pillar starts at 100 and loses points per finding (critical 45, high 20, medium 8, low 3).
   Repeats of the same rule decay by half, so twenty TODOs can't sink a pillar but one critical dominates.
2. Composite score = weighted mean of pillar scores.
3. **Gates** (each can only make the decision stricter):
   * **FAIL:** any blocking finding, any `critical` finding, or score < 55 (low-confidence
     findings go to REVIEW instead of failing)
   * **REVIEW:** any `high` finding, any pillar < 60, or score below the **risk-adjusted pass
     threshold** (low 75 · medium 80 · high 88 · critical: always needs a human)
   * **PASS:** otherwise

Context makes findings smarter than plain regexes:
* comments and docstrings are masked before code rules run;
* sinks fed by request data (`request.args`, `req.query`, `$_GET`, `getParameter`, …) escalate to critical;
* test code is relaxed (example keys, `verify=False` against a stub, pickle round-trips);
* docs never trigger code rules; production config files escalate debug/CORS issues;
* secrets in reports are redacted;
* code that was only moved (deleted in one place, added in another) is not treated as new;
* every finding carries a confidence (`high`/`medium`/`low`) that scales its weight;
* reports include a **defect-risk estimate** (a just-in-time defect-prediction model: size, files,
  change entropy, fix intent, sensitive areas, and, when run inside a checkout, author experience,
  recent fixes to the same files and the number of developers on them). Its default coefficients
  were fitted on 20 public repositories; `diffverdict calibrate` refits them on your own history.
  With `[gates] review_on_defect_risk` the riskiest changes get a human even when no rule fired
  (Meta's Diff Risk Score approach); it can only ask for a review, never fail a PR.

Everything is tunable in [`diffverdict.toml`](diffverdict.toml): weights, thresholds, gates,
per-rule overrides (`off`, a severity, or a mode: `monitor` to measure a rule before it gates, `comment` for
advice that never changes the verdict, `block` to always fail), ignored paths and allow-listed test secrets.
To roll the gate out without blocking anyone, set `[gates] mode = "observe"`: the real verdict is reported,
labelled and recorded, but every exit code is 0.

## How well does it work?

See **[benchmark/REPORT.md](benchmark/REPORT.md)**. Short version:

* 112 labelled mock PRs across 9+ languages/formats, split into a training set and **three holdout
  sets written only after each engine version was frozen**.
* v1 (weighted average only) auto-approved **10 of 15** dangerous training PRs.
* Honest first-sight scores improved to **86% tolerant accuracy with zero false blocks** (v4 on holdout #3).
* The newest blind sets are harder: 56 PRs on correctness, API changes, tests and unfinished code in C#, JS/TS, Java, Go,
  Python and SQL. v7.6 decided **19 of 56 as a senior reviewer would**. It blocked no good PR, and none of the 17 that must
  not merge for its real defect. The new v7.7 rules did not change that on first sight.
* The current engine (language packs, public API and migration rules) on all 112 cases: 95% exact, 100% tolerant, 0 false passes, 0 false blocks (an upper
  bound, since every set has now influenced the rules).
* Main lesson: the gating architecture generalises well; detection recall is bounded by rule coverage.
* **Backtested on real history** (`diffverdict backtest`): 919 PRs from 10 public repositories,
  ~290 reconstructed vulnerabilities from GitHub security advisories, and a private portfolio.
  See [REPORT.md#backtesting-on-real-history](benchmark/REPORT.md#backtesting-on-real-history)
  and the research notes in [docs/review-research.md](docs/review-research.md).
* **v7.1, review conversations** (`diffverdict backtest --conversation`): 3,387 recent PRs from the
  10 most-starred repositories in each of 20 languages, compared with what their reviewers actually
  said. The gate ranked defect-prone PRs well (outcome AUC 0.80, flagged PRs 3.8× likelier to need a fix; labels
  corrected in v7.6 give a smaller effect, see [the correction](benchmark/REPORT.md#correction-earlier-top-200-precision-was-too-high-v76-measurement))
  but does not predict which PRs draw reviewer pushback (AUC 0.50); 38% of those repositories already
  run an AI reviewer. v7.1 sends 19 benign PRs (test consolidations, a revert, UI deletions) back to
  PASS with no stricter decision anywhere. See [REPORT.md#v71](benchmark/REPORT.md#v71-what-reviewers-said-on-3387-pull-requests-in-20-languages).
* **v7.2–7.3, more languages and all of GitHub**: 22 more languages are treated as code (a quarter
  of recent top-200 PRs touched only such files). A random sample of 2,482 merged PRs from all of
  public GitHub (`backtest --sample-github`) shows that 0.1% of merged PRs get a human review and that
  74% of change requests come from AI reviewers alone. On security, DiffVerdict agrees with those AI
  reviewers 3.4× more often than chance. The sample also exposed a regex that could stall a review for
  hours on a minified bundle; it is fixed. See [REPORT.md#v72-and-v73](benchmark/REPORT.md#v72-and-v73-where-reviewers-push-back-and-the-languages-the-engine-could-not-see).
* **v7.5, Terraform**: 546 PRs (with their review conversations) from 15 leading Terraform module repositories
  (terraform-aws-modules, Google Cloud Foundation Fabric, Azure Verified Modules, ...). v7.4 failed 16 of them,
  none for a real problem: HCL references read as secrets, demo passwords in `examples/`, default routes and
  egress rules read as open ingress. v7.5 fails 1 (a PR titled "do not merge") and newly flags 2 unmerged PRs
  that would have destroyed and recreated resources. See [REPORT.md#v75](benchmark/REPORT.md#v75-terraform).
* **v7.10, 136 more repositories**: 52,559 mainline commits in 49 languages, 13 repositories of them kept unread until the rules were final. No new rule was
  worth adding; wrong findings were corrected and eleven more languages are read. FAILs on merged code drop from 270 to 182. On the unread repositories 32 of
  6,448 verdicts change, one of them a PASS that needed a fix later. See [REPORT.md#v710](benchmark/REPORT.md#v710-136-more-repositories-and-what-the-engine-got-wrong-in-them).
* **v7.11, the languages most people push**: Jupyter notebooks, Objective-C, MATLAB, Verilog, Assembly, shaders, Makefile, CMake, templates and more are read as
  code, measured on 17,820 commits in 64 more repositories. On the 14 kept unread 100 of 5,055 verdicts change, 66 of them stricter; 5 of the 34 that now pass
  needed a fix later. See [REPORT.md#v711](benchmark/REPORT.md#v711-the-languages-most-people-push-and-64-more-repositories).
* **v7.7, more languages**: 24 rules for Java, Kotlin and Python, migrations on live tables, public API changes, and a
  review when several likely defects add up.
* **v7.6, language packs**: 51 rules for C# and JavaScript / TypeScript / React, and general rules that say less.
  On 10,377 public PRs it reports a third fewer findings at medium or above (35,586 to 24,212), fails 148 PRs instead
  of 163, and newly flags 2. See [REPORT.md#v76](benchmark/REPORT.md#v76-language-packs-and-a-quality-pillar-that-says-less).
* **v7, git-history backtest** (`diffverdict backtest --clone`): 16,492 mainline commits of 20 public
  repositories, bugs labelled by SZZ (`git blame` of later fixes). On 10 repositories never used
  during development, v7 cut FAILs on merged code from 249 to 39 and raised flag precision
  (lift 2.99 → 3.29). The new defect-risk gate lifts recall of buggy commits from 38% to 49% with
  precision also rising. See [REPORT.md#v7](benchmark/REPORT.md#v7-more-history-real-szz-labels-and-fixes-driven-by-what-they-showed).

## Project layout

```
diffverdict/
  diff_parser.py      unified diff → FileChange objects
  context.py          file classification, comment masking, entropy
  pillars/            security (+ security_config), risk, quality, testing, documentation, ai_hygiene,
                      agent_eval, llm_review
  langs/              rules for one language: C#, Go, Java / Kotlin, JavaScript / TypeScript / React, Python; api.py and
                      compat.py: what breaks callers, stored data and installed packages; migrations.py; stubs.py
  related.py          the code around a change, for the optional AI review
  scope.py, lastrun.py, inline_ignores.py   the local review: what it covers, what changed since the last run
  rulebook.py         every rule explained (rules.md): `diffverdict rules` and `explain`
  deps.py             dependency checks: manifests and lockfiles, install scripts, typosquats, OSV
  provenance.py       which coding agents a change declares (trailers, PR text, bot authors, git notes)
  actions.py          verdict actions: approve PASS, route REVIEW to CODEOWNERS, labels
  jit.py              defect-risk estimate (just-in-time defect prediction)
  sarif_in.py         import findings from other scanners (SARIF)
  backtest.py         `diffverdict backtest`: replay GitHub PRs / security advisories with outcome labels
  backtest_git.py     `diffverdict backtest --clone`: replay git history with B-SZZ labels and history features
  conversation.py     `backtest --conversation`: what reviewers said on each PR, compared with the gate
  history.py          author experience / file fix density / developer count (live and in the backtest)
  calibrate.py        `diffverdict calibrate`: fit the defect-risk model to backtest reports
  engine.py           aggregation + gates + risk-adjusted thresholds
  reporters.py        text / markdown / json / sarif / codequality / junit / rdjson
  server.py           web UI + JSON API (POST /api/review) + MCP over HTTP (POST /mcp)
  client.py           client for a hosted DiffVerdict (used by `review --server` and `ci` when DIFFVERDICT_SERVER is set)
  ci.py               `diffverdict ci`: CI runner for GitHub, GitLab, Bitbucket, Azure, Jenkins, CircleCI
  onboarding.py       `diffverdict init` (writes the CI setup) and `diffverdict doctor` (checks it)
  mcp_server.py       MCP server (stdio + HTTP)
  gitutil.py          safe git helpers
  benchmark.py        evaluation harness and metrics
  static/             index.html (web UI / playground)
benchmark/
  build_*.py          generators for the mock PR corpus (real diffs from before/after files)
  cases/              112 generated cases (pr.diff + meta.json)
  results/            per-version benchmark results (JSON)
  backtest/           backtest reports on real history (private-*.json is gitignored, kept out of the
                      Docker image and off /api/backtest unless DIFFVERDICT_BACKTEST_PRIVATE=1 on `serve`)
  REPORT.md           methodology, results, what changed per version
agenteval/            agent-eval-kit: evaluate AI agents (python3 -m agenteval); docs/agent-eval.md
examples/agent-eval/  demo suite, tasks, scripted demo agent and judge for agent-eval-kit
Dockerfile.agenteval  agent-eval demo image (docker compose --profile agent-eval up --build agent-eval)
tests/                unit, integration and regression tests (stdlib unittest)
action.yml            GitHub Action
.claude-plugin/       Claude Code plugin + marketplace manifests
integrations/         GitLab, Bitbucket, Azure DevOps, Jenkins, CircleCI templates; Claude Code skill + hook; claude.ai skill
.pre-commit-hooks.yaml pre-commit hooks (staged changes, pre-push)
docs/integrations.md  setup for every integration
docs/platform.md      DiffVerdict Cloud, the hosted service
docs/decisions/       decision records: why things are the way they are
scripts/              backtest diff, top-repo picker (scripts/README.md)
examples/             GitHub and GitLab workflows
AGENTS.md, CLAUDE.md  instructions for coding agents (plus folder-level AGENTS.md files)
CONTRIBUTING.md       how to contribute; SECURITY.md: reporting vulnerabilities; CHANGELOG.md
```

## HTTP API

```bash
curl -s localhost:8090/api/review -H 'content-type: application/json' \
  -d "$(jq -n --rawfile diff pr.diff '{diff:$diff, title:"feat: x", description:"why…"}')"
```

Returns the full report as JSON plus a ready-to-post `markdown` field.
MCP clients can use `POST /mcp` (see [docs/integrations.md](docs/integrations.md#mcp-server)).
Other endpoints: `GET /healthz`, `GET /api/samples`, `GET /api/samples/<id>`, `GET /api/benchmark`,
`GET /api/backtest`.

## Extending

Add a rule to `RULES` in `diffverdict/pillars/security.py` (regex, severity, languages, whether
it's blocking or taint-escalated), or add a pillar by subclassing `Pillar` and registering it in
`diffverdict/pillars/__init__.py`. Then add a labelled case under `benchmark/` and run
`make benchmark`. The regression test fails CI if any dangerous PR starts passing. Before trusting a
rule change, replay real history with `diffverdict backtest` and compare against the saved reports:
the mock corpus can't show you false blocks on code you didn't think of.

## Community

* Questions and ideas: [Discussions](https://github.com/diffverdict/diffverdict/discussions)
* A rule fired on code that is fine, or missed something real: [open an issue](https://github.com/diffverdict/diffverdict/issues/new/choose)
* Security problems: privately, as described in [SECURITY.md](SECURITY.md)
* Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)

## License

[Apache License 2.0](LICENSE). DiffVerdict Cloud, the hosted service at diffverdict.com, is a separate
commercial product built on this engine.
