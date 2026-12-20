# How DiffVerdict works

DiffVerdict reads one pull request (the diff, its title and description) and answers with one of three
words: **PASS**, **REVIEW** or **FAIL**. Every finding behind that answer comes with a message and a
concrete fix. This page explains how the answer is reached. For setup, see the
[integration guides](../integrations/README.md).

<p align="center"><img src="images/how-it-works.svg" alt="Input, understand, score six pillars, decide, verdict" width="100%"></p>

## 1. Input

The engine gets the same input wherever it runs (CLI, CI job, MCP tool, DiffVerdict Cloud):

* the **diff** between the PR's base and head (`base...head`, so only what the PR adds);
* the PR **title** and **description**, and the **commit messages**;
* optionally: the git history of the touched files (for the defect-risk estimate), agent eval results,
  and SARIF from other scanners such as Semgrep or CodeQL, which are merged into the report.

Nothing is uploaded anywhere. The engine is pure Python standard library and runs inside your job or on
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
| Security | 30% | ~60 rules: secrets, injection (SQL, command, template, NoSQL), unsafe deserialization, XSS, SSRF, path traversal, weak crypto, CI script injection, IAM wildcards, public cloud resources, risky dependency changes (install scripts, typosquats, git sources) |
| Risk & blast radius | 20% | Size, spread, sensitive areas (auth, payments, crypto), migrations, CI and infrastructure changes, removed validation or authorization checks |
| Testing | 20% | Untested code, removed or skipped tests, tests without assertions, coverage erosion |
| Code quality | 15% | Long or complex functions, deep nesting, swallowed exceptions, debug leftovers, duplication |
| AI hygiene | 10% | Pasted chat transcripts, stub "implementations", placeholder keys, narrating comments, fake tests |
| Documentation & intent | 5% | WIP titles, vague titles, a description that doesn't say *why* |

Two optional pillars join when enabled: **LLM review** (`--llm`: Claude reads the diff with the static
findings as context; it can ask for a human but never fails a PR on its own) and **Agent reliability**
(when a PR changes an AI agent: pass rate and regressions from [agent-eval-kit](agent-eval.md)).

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
from the **base** branch, so a pull request can't switch off the rules that judge it. To roll the gate out
without blocking anyone, set `[gates] mode = "observe"`: verdicts are reported but every exit code is 0.

## 5. Verdict

<p align="center"><img src="images/verdicts.svg" alt="PASS, REVIEW and FAIL" width="90%"></p>

The verdict goes wherever the integration puts it: a PR or MR comment that is updated in place, inline
annotations on the changed lines, SARIF for code scanning, GitLab Code Quality, JUnit for a Tests tab,
reviewdog, and the exit code (`0` pass, `1` fail, `2` review with `--fail-on review`, `3` could not run).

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
