# How DiffVerdict works

DiffVerdict reads one pull request (the diff, its title and description) and answers with one of three
words: **PASS**, **REVIEW** or **FAIL**. Every finding behind that answer comes with a message and a
concrete fix. This page explains how the answer is reached. For setup, see the
[integration guides](../integrations/README.md).

<p align="center"><img src="images/how-it-works.svg" alt="Input, understand, score six pillars, decide, verdict" width="100%"></p>

## 1. Input

The engine gets the same input wherever it runs (CLI, CI job, MCP tool, DiffVerdict Cloud):

* the **diff** between the PR's base and head (`base...head`, so only what the PR adds);
* on your machine, `diffverdict review` takes everything since the base branch instead, uncommitted changes and
  new files included; the report's `Scope` line says what was compared;
* the PR **title** and **description**, and the **commit messages**;
* optionally: the git history of the touched files (for the defect-risk estimate), agent eval results,
  and SARIF from other scanners such as Semgrep or CodeQL, which are merged into the report.

By default nothing is uploaded anywhere. The engine is pure Python standard library and runs inside your job or on
your machine. The only network calls are opt-in: posting the PR comment through your forge's API,
`--osv` (vulnerability lookups at OSV.dev), `--llm` (the Claude review pillar) and DiffVerdict Cloud.

## 2. Understand

Plain regexes over a diff produce noise. Before any rule runs, DiffVerdict works out what it is looking at:

* every file is classified as **code, test, docs, config or generated** (lockfiles, minified bundles,
  snapshots), and each class gets its own rules: docs never trigger code rules, test code may use
  example keys, production config files are stricter;
* **comments and docstrings are masked**, so a comment that mentions `eval(` is not a finding;
* code that was only **moved** (deleted in one place, added in another) is not treated as new;
* **user input is traced to dangerous sinks**: an SQL query built with `%` is high; the same query fed by
  `request.args` is critical and blocks;
* **secrets are redacted** in every report format.

## 3. Score six pillars

Each pillar starts at 100 and loses points per finding (critical 45, high 20, medium 8, low 3). Repeats
of the same rule count less each time, so twenty TODOs can't sink a pillar but one critical issue dominates.

| Pillar | Weight | What it looks for |
|---|---:|---|
| Security | 30% | ~75 rules: secrets, injection (SQL, command, template, NoSQL), unsafe deserialization, XSS, SSRF, path traversal, weak crypto, CI script injection, IAM wildcards, public cloud resources, risky dependency changes (install scripts, typosquats, git sources) |
| Risk & blast radius | 20% | Size, spread, sensitive areas (auth, payments, crypto), migrations, CI and infrastructure changes, removed validation or authorization checks |
| Testing | 20% | Untested code, removed or skipped tests, tests without assertions, coverage erosion |
| Code quality | 15% | Long or complex functions, deep nesting, swallowed exceptions, debug leftovers, duplication |
| AI hygiene | 10% | Pasted chat transcripts, code left out behind a comment, stub "implementations", placeholder keys, narrating comments, fake tests |
| Documentation & intent | 5% | WIP titles, vague titles, a description that doesn't say *why* |

Two optional pillars join when enabled: **LLM review** (`--llm`, next section) and **Agent reliability**
(when a PR changes an AI agent: pass rate and regressions from [agent-eval-kit](agent-eval.md)).

### The LLM review and the code around the change

The model gets the diff and the static findings, and looks for what rules can't see, in this order: logic
errors, callers that the change breaks, tests that don't exercise it, descriptions and docs that say something
else than the code, unbounded work, missing access checks. A second, independent call re-judges each finding.
The pillar can ask for a human; with the default `max_severity` it never fails a PR on its own, and a model
that is silent or unavailable does not raise the score.

A diff alone does not show who calls a function. When the review runs in a git checkout (`review --git` or
`--staged`, `ci`, the MCP tool `review_git`), DiffVerdict also sends the code around the change:

1. callers of functions that were removed or whose declaration changed;
2. the rest of the functions that the diff edits;
3. definitions of what the added lines call or import, when they live in the repository;
4. callers of functions whose body changed;
5. existing tests that use the changed functions;
6. the review rules in `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md` (sections about reviews, conventions,
   style, testing), read from the **base** branch so that a PR can't rewrite them.

It is a text search over git (Python, JavaScript/TypeScript, C#, Java, Kotlin, Go, Ruby, PHP, Rust), not a type
checker: names that could mean several things are left out, and calls through interfaces or reflection are not
found. The same commits always give the same context. The report's metrics list the files that were consulted
(`context_files`) and the size (`context_chars`).

**What leaves your machine** with `--llm`: the title, description, diff and the excerpts above, sent to the
Anthropic API or to the command you configured. Credentials are blanked first, using the same patterns as the
secret rules; key and `.env` files, generated and vendored code and your `[ignore] paths` are never excerpted.
Excerpts are at most 40,000 characters, and at most twice the size of the diff (12,000 for small changes). Set
`max_context_chars = 0` under `[pillars.llm_review]` to send the diff only. A piped diff, the self-hosted web UI
and DiffVerdict Cloud have no checkout, so there the model sees the diff only.

## 4. Decide

1. The **score** is the weighted mean of the pillars, 0 to 100.
2. **Gates** then apply. A gate can only make the decision stricter, never looser:
   * **FAIL** on any blocking finding (a committed secret, injection from user input, a pasted chat
     transcript, a WIP title…), any critical finding, or a score under 55;
   * **REVIEW** on any high finding, any pillar under 60, or a score under the **risk-adjusted pass
     threshold** (75 for a low-risk change, 80 medium, 88 high; a critical-risk change always gets a human);
   * **PASS** otherwise.
3. Low-confidence heuristics go to REVIEW instead of failing, so the gate does not block on a guess.

Everything is tunable in [`diffverdict.toml`](../diffverdict.toml): weights, thresholds, per-rule
overrides (`off`, a severity, `monitor`, `comment` or `block`) and ignored paths. In CI the config is read
from the **base** branch, so a pull request can't switch off the rules that judge it. For the same reason the
comment `diffverdict: ignore RULE -- reason` works in a local `diffverdict review` only, unless the base branch's
config allows it ([decision 0016](decisions/0016-inline-ignores.md)). To roll the gate out
without blocking anyone, set `[gates] mode = "observe"`: verdicts are reported but every exit code is 0.

## 5. Verdict

<p align="center"><img src="images/verdicts.svg" alt="PASS, REVIEW and FAIL" width="90%"></p>

The verdict goes wherever the integration puts it: a PR or MR comment that is updated in place, inline
annotations on the changed lines, SARIF for code scanning, GitLab Code Quality, JUnit for a Tests tab,
reviewdog, and the exit code (`0` pass, `1` fail, `2` review with `--fail-on review`, `3` could not run).

A change without any files gets no verdict and no score: DiffVerdict says there is nothing to review and exits 0.
Input that should hold a diff but is empty or is not one exits 3, so a broken pipeline never looks like a pass.

Every rule is described in [rules.md](../diffverdict/rules.md): what it matches, why it matters, an example of each
and how to fix it. `diffverdict explain RULE` prints the same text in a terminal.

This is what the PR comment looks like for a change that builds an SQL query from user input and commits
an API key (real output, rendered):

<p align="center"><img src="images/example-report.png" alt="Example DiffVerdict PR comment: FAIL with two blocking findings" width="90%"></p>

## How accurate is it?

Measured on labelled pull requests (including holdout sets written after each engine version was frozen)
and replayed on thousands of real pull requests and commits from public repositories. The numbers, and
where the engine is weak, are in [benchmark/REPORT.md](../benchmark/REPORT.md).

## Open source and DiffVerdict Cloud

The engine and every integration are free and open source (Apache-2.0) and need no account.
**DiffVerdict Cloud** ([diffverdict.com](https://diffverdict.com)) is the hosted service on top of the same
engine: central per-project policies a pull request can't loosen, waivers that expire, review history and
analytics, webhooks and Slack alerts, badges, SSO and an audit log. Any integration switches to it with two
variables; see [platform.md](platform.md).
