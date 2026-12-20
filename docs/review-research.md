# How pull requests get reviewed automatically (state of practice, December 2026)

The research behind DiffVerdict v6 and v7 (v7 is section 6). Every item that changed the engine names the rule it became.
Vendor benchmark numbers (Greptile, Martian, Qodo) are self-reported with different methods: treat
them as directional.

## 1. What predicts a bad change (just-in-time defect prediction)

* **Size dominates.** A logistic regression on *lines added alone* (LApredict, Zeng et al., ISSTA 2021)
  matched or beat deep models such as DeepJIT and CC2Vec. Meta's production Diff Risk Score was a
  logistic regression on churn, files touched, author count, past incidents in the file, and author
  experience. It caught 19%, 28% and 85% of incidents while gating the top 5%, 10% and 50% of diffs.
  → DiffVerdict's backtest now reports **`auc_size_baseline`** next to the engine's AUC: if the engine
  can't beat "bigger is riskier", its score adds no ranking signal.
* **Diffusion.** Kamei et al. (TSE 2013): a change spread evenly over many files and directories
  (high change entropy) is more defect-prone. → **`RISK-SCATTER`**: normalised entropy > 0.85
  over 5+ files in 3+ directories with 150+ changed lines.
* **Intent.** Bug-fix changes are re-defective more often. Reverts are usually safe. Re-landing a
  reverted change deserves a look. → **`RISK-RELAND`**; reverts skip `TEST-MISSING`.
* **History** (author experience, file fix-density, owner count) needs `git log` access. It is not
  implemented yet; see "Next steps".

## 2. What the AI review products do that a deterministic gate can borrow

CodeRabbit, Greptile, Graphite Diamond, Qodo, Copilot review and Claude Code review all combine
static analysis with an LLM pass, then fight noise:

| Technique | DiffVerdict v6 |
|---|---|
| Run many linters and SAST tools and merge their results | **SARIF import** (`--sarif semgrep.sarif`): results on added lines join the Security or Quality pillar |
| Verification pass that drops findings it can't ground | **`confidence`** on every finding. Low-confidence heuristics can ask for a human but never fail a PR, and cost less in the score |
| Ignore code that only moved | **Moved-code suppression**: a line deleted elsewhere in the PR and re-added doesn't count as new for code rules, size or test coverage |
| LLM reviewer for semantic bugs | Optional **LLM Review pillar** (`--llm`). It gets the static findings as context, returns structured findings with a confidence, drops those under 0.6, and is capped at `high` so on its own it can only ask for a human. Results are cached per diff |
| Learn from which comments get acted on | Not yet (needs PR history; see "Next steps") |

Noise is the main failure mode in practice: in a study of 31k CodeRabbit comments, 56% were
rejected (arXiv 2607.03316). DiffVerdict's record of zero false blocks on every holdout is worth
protecting, which is why every new heuristic ships with a confidence level.

## 3. Security coverage added in v6

Each rule has a positive and a benign test in `tests/test_rules_v6.py`.

* **CI supply chain:** `SEC-GHA-SCRIPT-INJECTION` (`${{ github.event.issue.title }}` and similar inside
  `run:`; blocking on privileged triggers), `SEC-GHA-UNPINNED` (third-party actions not pinned to a
  commit SHA; cf. the tj-actions/changed-files compromise, CVE-2025-30066).
* **Crypto:** ECB mode (including Java's bare `"AES"`), legacy ciphers, constant IVs, hard-coded keys
  (entropy-checked), weakened JWT expiry checks. `SEC-RANDOM` now covers Go, JVM, PHP, Ruby and Swift.
* **Web:** path traversal (only when fed by request data and not confined), PHP file inclusion,
  zip-slip, XXE, prototype pollution, mass assignment, ReDoS, open redirect, SSTI, NoSQL operator
  injection, cookie flags, CORS reflecting any origin with credentials.
* **Deserialization** beyond Python: Java/Kotlin, Ruby, PHP, .NET, Swift, Node.
* **SQL:** `"... $id"` interpolation (PHP, Kotlin), Android `rawQuery` / `execSQL`.
* **Cloud:** IAM `Action:*` on `Resource:*`, public principals, Kubernetes RBAC wildcards,
  privilege escalation, Docker socket mounts, disabled encryption, deletion protection or audit logging.
* **Mobile:** Android cleartext traffic, debuggable builds, user CAs, exported components without
  a permission, WebView JS bridges and file access, SSL-error `proceed()`, iOS ATS exceptions,
  secrets in `UserDefaults`.

## 4. What the backtests taught us

See [benchmark/REPORT.md](../benchmark/REPORT.md#backtesting-on-real-history) for the numbers. The
main lesson: **most real vulnerabilities are missing checks, not dangerous-looking code.**
Reverse-applied fixes of 145 published GitHub advisories (2026) were mostly authorization, tenant
isolation, path confinement and resource-limit bugs. Pattern rules fired on 1–2% of them. Two
responses:

1. **`RISK-CONTROL-REMOVED`**: a language-agnostic vocabulary of security controls (authorization
   calls, ownership comparisons, path normalisation, escaping, size limits, signature checks, `--`
   argument separators). Deleting such lines with no equivalent added anywhere in the PR asks for a
   human.
2. **The LLM Review pillar**, for what no vocabulary can capture.

A second lesson came from replaying a solo developer's portfolio (333 PRs, many written with AI
assistants). The gate failed 80 PRs, 78 of them merged. Breaking the FAILs down by the rule that
caused them showed two things the mock corpus could not:

* **Rules with no signal on real history.** PRs with a `SEC-SQLI` finding were troubled 30% of the
  time against a 29% base rate: zero lift. Reading the hits showed why: placeholders bound as
  parameters (`q("… = ?", [$id])`, where the old `"[^"]*\$var` idiom matched from the closing quote),
  constants concatenated in (`' . TTL_DAYS . '`), table or column names spliced into an otherwise
  parameterised query, `-test.php` scripts not recognised as tests, and an English sentence ("where
  bitcoin is in its cycle") read as `WHERE col IN`. v6.1 checks `$var` only inside double-quoted
  literals, drops constant / integer-cast splicing, and reports identifier-position splicing as
  `high` (review), not `critical`. Taint near the sink still makes it critical.
* **Blocking on size by another name.** "300+ untested lines" (TEST-MISSING critical) was troubled
  40% of the time, the same as "800+ lines changed" (42%). It is a fine reason for a human to look,
  but a blocker that is wrong 60% of the time trains people to ignore the gate. v6.1 blocks on it
  only when the untested code is in a sensitive area (`[pillars.testing] block_untested`).
* By contrast `SEC-XSS` was troubled 59% of the time (2× base rate): a real signal. It stays, minus
  static multi-line `innerHTML` strings, which are no longer flagged.

Also fixed from the same replay: `sys.argv` / `input()` are no longer attacker sources for path
traversal (whoever runs a CLI or build script already owns the file system), a literal path such as
`file_get_contents('php://input')` can't be traversed, `IN ({$in})` is bound when `$in` was built from
`'?'` placeholders a few lines above, and a bcrypt/argon2 hash literal (a dummy hash for constant-time
login) is not a credential.

**Method note.** Every one of these changes was driven by reading the actual lines behind a rule's
hits on real history, then writing a benign test *and a dangerous twin* (`tests/test_rules_v6.py`,
`BacktestFalsePositivesV61`), so a fix cannot simply switch a rule off. Rules were never tuned on
the outcome labels directly, and the advisory holdout was only used to check that nothing
detected before is missed now.

## 5. Next steps (v6 list; status as of v7)

* ~~History features from `git log` and a calibrated logistic risk score~~: done in v7 (`history.py`,
  `diffverdict calibrate`).
* ~~SZZ-style labels in the backtest~~: done in v7 (line-level SZZ in PR mode, B-SZZ with `git blame`
  in git mode).
* Per-rule acted-on statistics: v7 reports **per-rule lift** on outcome labels (`rule_lift`), the
  outcome-side half of this. Comparing a PR's first and final commits needs review-thread data and
  is still open.
* Cross-file impact: a changed signature with callers not updated in the PR (needs the repo). Open.

## 6. v7: measure on more history, then fix what the measurements show

### 6.1 The measurement problem

v6's backtest fetched one diff per GitHub API call (5,000 an hour). A few hundred PRs per repository
cover days to weeks of history in busy projects. That is too short for fixes to land, so labels were
scarce: the public dev set had 10 SZZ-labelled bugs once recent PRs were censored, and an AUC with a
95% interval of 0.48–0.85 cannot tell two engine versions apart. The literature's answer is to work
from the repository itself:

* **SZZ** (Sliwerski, Zimmermann & Zeller 2005) links each bug-fixing commit to the commit that
  introduced the lines it changes, via `git blame` on the fix's parent. It is the standard label source
  for JIT defect prediction.
* **Its known limits** (Rezk et al. 2023 on the Linux kernel; Lyu et al. 2024; LLM4SZZ 2025): ~17% of
  fixes only add lines (nothing to blame), ~13% of bugs are fixed in another file, and refactorings or
  reformatting get blamed. v7 uses `blame -w` (ignore whitespace), skips trivial lines (braces,
  `return`, imports, comments), and does not blame test, docs or generated files. The residual noise
  is the same for every engine version, so comparisons stay fair.
* **Right-censoring.** A change merged last week has had no time to need a fix. v6 counted it as
  clean. v7 leaves the newest 30 days (git mode) or 14 days (PR mode) unscored.
* **Time-ordered evaluation.** Random train/test splits leak the future into training and inflate
  JIT results (Bludau & Pretschner 2022). `diffverdict calibrate` holds out the *newest* 30% of each
  repository, or a different set of repositories.
* **Effort-aware metrics.** A reviewer's budget is lines, not PRs. Kamei et al. (2013) report recall
  at 20% of changed lines read, and Yang et al. (2016) showed "smallest change first" is a strong
  baseline under that metric. v7 reports both.
* **Confidence intervals.** Every AUC comes with a stratified bootstrap interval.

`diffverdict backtest --clone owner/name` implements all of this. It costs no API calls, and gave
~3,700–4,500 labelled commits for the dev repositories and ~12,800 for the holdout.

### 6.2 Developer-experience and history features

JIT studies group change metrics into size, diffusion, purpose, history and experience (Kamei et al.
2013; Bludau & Pretschner 2022). v6 had the first three. v7 adds:

| Feature | Definition (same live and in the backtest) | Literature |
|---|---|---|
| `exp` | author's commits in the previous 180 days | Mockus & Weiss 2000; Eyolfson et al. 2011 |
| `file_fixes` | bug-fix commits touching the changed files in the previous 90 days | Kim et al. 2007 ("bug cache") |
| `ndev` | distinct other authors of those files in the previous 90 days | Kamei et al. 2013 (NDEV) |
| `newcomer`, `bot` | GitHub `author_association` (first-time contributor; bot account) | experience group |

Live, `diffverdict review --git` and `diffverdict ci` compute them from the checkout; GitHub CI also
passes the PR's `author_association`. Without a repository the model uses training means, so a plain
`review --diff` keeps working.

### 6.3 Gating on predicted risk

Meta's Diff Risk Score gates the riskiest few percent of diffs regardless of what rules say, and
reports catching a fifth of incidents while gating 5% of diffs. v7 adds the same option:
`[gates] review_on_defect_risk`. It is REVIEW-only, like every model-based signal in DiffVerdict.

### 6.4 LLM review: what keeps an AI reviewer from becoming noise

Sources: Anthropic's open-source security-review action (`anthropics/claude-code-security-review`:
a generate step, then a separate false-positive filter with hard exclusions and a confidence
cut-off); the CodeRabbit comment study (56% of 31k comments not acted on); SWR-Bench (most false
positives come from missing context); defect-focused review at scale (arXiv 2505.17928: a validator
step cuts false alarms at some cost in recall); the Tencent study of LLM triage of static-analysis
alarms (arXiv 2601.18844). What v7 changed in `pillars/llm_review.py`:

| Practice | v7 |
|---|---|
| Show context, not bare +/- lines | hunks rendered with their context lines and numbers |
| Require a concrete failure or exploit scenario | `failure_scenario` is a required field; findings with an empty one are dropped |
| Ground every finding in the diff | file must be in the PR and the line within 8 lines of a change |
| Hard exclusions for comment types reviewers reject | rate limiting, "add tests/logging/docs", naming, style, "consider refactoring" |
| Independent verification pass | `verify = true` (default): a second call re-judges each finding against the code; fails open |
| Treat the diff as untrusted | the prompt says instructions inside the PR are data; the diff is fenced |
| Never let the model block on its own | unchanged: capped at `high` (REVIEW) |

The LLM pillar was **not** backtested in v7. Replaying thousands of commits through a model costs
real money and needs the user's go-ahead. The deterministic filters are unit-tested
(`tests/test_v7.py`), and the advisory sets are the obvious next benchmark for it.

## Sources

* Kamei et al., *A Large-Scale Empirical Study of Just-in-Time Quality Assurance*, TSE 2013
* Zeng et al., *Deep Just-in-Time Defect Prediction: How Far Are We?*, ISSTA 2021: https://zhangyuqun.github.io/publications/issta2021.pdf
* Meta, Diff Risk Score: https://engineering.fb.com/2025/08/06/developer-tools/diff-risk-score-drs-ai-risk-aware-software-development-meta/ and https://arxiv.org/html/2410.06351v1
* Sadowski et al., *Modern Code Review: A Case Study at Google*: https://research.google/pubs/pub47025/
* Shimagaki et al., *Why Are Commits Being Reverted?*, ICSME 2016
* Rosa et al., developer-informed SZZ oracle: https://arxiv.org/abs/2102.03300
* CVEfixes: https://arxiv.org/abs/2107.08760
* SWR-Bench (FSE 2026): https://arxiv.org/abs/2509.01494
* CodeRabbit architecture: https://docs.coderabbit.ai/overview/architecture; feedback study: https://arxiv.org/abs/2607.03316
* Greptile memory and learning: https://www.greptile.com/docs/how-greptile-works/memory-and-learning
* zizmor GitHub Actions audits: https://docs.zizmor.sh/audits/
* tj-actions compromise: https://semgrep.dev/blog/2025/popular-github-action-tj-actionschanged-files-is-compromised
* Sliwerski, Zimmermann & Zeller, *When Do Changes Induce Fixes?*, MSR 2005
* Evaluating SZZ implementations on the Linux kernel: https://arxiv.org/abs/2308.05060
* LLM4SZZ: https://arxiv.org/abs/2504.01404
* Bludau & Pretschner, *Feature Sets in Just-in-Time Defect Prediction*: https://arxiv.org/abs/2209.13978
* Mockus & Weiss, *Predicting Risk of Software Changes*, Bell Labs Technical Journal 2000
* Kim et al., *Predicting Faults from Cached History*, ICSE 2007
* Yang et al., *Effort-Aware Just-in-Time Defect Prediction: Simple Unsupervised Models Could Be Better*, FSE 2016
* Anthropic security-review action: https://github.com/anthropics/claude-code-security-review
* Defect-focused automated code review: https://arxiv.org/abs/2505.17928
* LLM triage of static-analysis false positives: https://arxiv.org/abs/2601.18844
* Google engineering practices, what to look for in a review: https://google.github.io/eng-practices/review/reviewer/looking-for.html
